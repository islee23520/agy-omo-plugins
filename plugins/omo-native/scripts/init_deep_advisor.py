#!/usr/bin/env python3
"""Startup `init-deep` advisor with OmO 5.1 coverage-gap, drift, cooldown, and decline parity."""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from typing import Dict, Final, List, Optional, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import init_deep_drift as drift  # noqa: E402

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
DEFAULT_CACHE_PATH: Final[str] = os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "init-deep-advised.json")
CACHE_PATH: str = DEFAULT_CACHE_PATH
STATE_DIR: Optional[str] = None
COOLDOWN_SECONDS: Final[int] = 7 * 86400
COOLDOWN_MS: Final[int] = COOLDOWN_SECONDS * 1000

_find_git_root = drift.find_git_root
StateMap = Dict[str, Union[str, int, float, bool, None]]


def _resolve_state_dir() -> str:
    if STATE_DIR:
        return STATE_DIR
    if CACHE_PATH != DEFAULT_CACHE_PATH:
        return os.path.join(os.path.dirname(os.path.abspath(CACHE_PATH)), "init-deep-advisor-state")
    return os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "init-deep-advisor-state")


def _read_json(path: str) -> Optional[StateMap]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path: str, data: StateMap) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError as exc:
                sys.stderr.write(f"warning: failed to clean temp file {tmp}: {exc}\n")
        raise


def _global_decline_path(state_dir: str) -> str:
    return os.path.join(state_dir, "declined-global.json")


def _project_decline_path(state_dir: str, repo_hash: str) -> str:
    return os.path.join(state_dir, "declined-projects", f"{repo_hash}.json")


def _cooldown_path(state_dir: str, repo_hash: str) -> str:
    return os.path.join(state_dir, "cooldowns", f"{repo_hash}.json")


def _proposal_path(state_dir: str, repo_hash: str) -> str:
    return os.path.join(state_dir, "proposals", f"{repo_hash}.json")


def _script_cmd(args: str) -> str:
    if IS_WIN:
        return f'python -X utf8 -I "%USERPROFILE%\\.gemini\\config\\plugins\\omo-native\\scripts\\init_deep_advisor.py" {args}'
    return f"python3 -X utf8 -I ~/.gemini/config/plugins/omo-native/scripts/init_deep_advisor.py {args}"


def _format_trigger_summary(res: drift.TriggerResult) -> str:
    trig = str(res.get("trigger") or "coverage-gap")
    if trig == "coverage-gap":
        cov = res.get("coverage") if isinstance(res.get("coverage"), dict) else {}
        cand = int(cov.get("candidateDirs") or 0)
        covered = int(cov.get("coveredDirs") or 0)
        missing_pct = int(round(float(cov.get("missingRatio") or 1.0) * 100))
        return f"coverage-gap ({covered}/{cand} candidate source dirs covered; {missing_pct}% uncovered)"
    if trig == "snapshot-invalid":
        return "snapshot-invalid (`.omo/init-deep.json` is corrupt or references a missing/rebased commit)"
    dinfo = res.get("drift") if isinstance(res.get("drift"), dict) else {}
    if trig == "commit-and-touch":
        commits = int(dinfo.get("commitsSince") or 0)
        touched_pct = int(round(float(dinfo.get("touchedRatio") or 0.0) * 100))
        return f"commit-and-touch ({commits} commits since snapshot, {touched_pct}% tracked files touched)"
    if trig == "loc-churn":
        churn_pct = int(round(float(dinfo.get("churnLocRatio") or 0.0) * 100))
        return f"loc-churn ({churn_pct}% LOC churn since `.omo/init-deep.json` snapshot)"
    if trig == "snapshot-age":
        days = int(round(float(dinfo.get("daysSince") or 0.0)))
        return f"snapshot-age (`.omo/init-deep.json` is {days} days old)"
    return trig


def record_skip(root: str, now_ms: Optional[float] = None) -> str:
    """Persist a 7-day cooldown for `root` ('Skip this time')."""
    git_root = drift.find_git_root(root) or os.path.abspath(root)
    repo_hash = drift.repo_common_hash(git_root)
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    path = _cooldown_path(_resolve_state_dir(), repo_hash)
    _write_json(path, {"until": cur_ms + COOLDOWN_MS, "skippedAt": cur_ms, "root": git_root})
    return path


def record_decline_project(root: str, now_ms: Optional[float] = None) -> str:
    """Permanently disable `init-deep` proposals for `root` ('Never in this project')."""
    git_root = drift.find_git_root(root) or os.path.abspath(root)
    repo_hash = drift.repo_common_hash(git_root)
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    path = _project_decline_path(_resolve_state_dir(), repo_hash)
    _write_json(path, {"declinedAt": cur_ms, "root": git_root})
    return path


def record_decline_global(now_ms: Optional[float] = None) -> str:
    """Permanently disable `init-deep` proposals across all projects ('Never anywhere')."""
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    path = _global_decline_path(_resolve_state_dir())
    _write_json(path, {"declinedAt": cur_ms})
    return path


def reset_repo_state(root: str) -> None:
    """Clear cooldown, project decline, and last proposal records for `root`."""
    git_root = drift.find_git_root(root) or os.path.abspath(root)
    repo_hash = drift.repo_common_hash(git_root)
    sdir = _resolve_state_dir()
    for p in (_project_decline_path(sdir, repo_hash), _cooldown_path(sdir, repo_hash), _proposal_path(sdir, repo_hash)):
        if os.path.isfile(p):
            try:
                os.remove(p)
            except OSError as exc:
                sys.stderr.write(f"warning: could not remove {p}: {exc}\n")


def is_interactive_session(payload: Optional[Dict[str, object]] = None) -> bool:  # noqa: OBJECT_OK
    """Return False when running headless, in CI, or inside a subordinate subagent."""
    for var in ("AGY_NON_INTERACTIVE", "AGY_HEADLESS", "OMO_SUBAGENT"):
        if os.environ.get(var, "").strip() == "1":
            return False
    if os.environ.get("CI", "").strip().lower() in ("1", "true"):
        return False
    if isinstance(payload, dict) and (payload.get("isSubagent") is True or payload.get("nonInteractive") is True):
        return False
    return True


def mark_proposed(root: str, confirmed: bool = True, now_ms: Optional[float] = None) -> Optional[str]:
    """Record that an `init-deep` proposal was surfaced (`confirmed=True` after `ask_question` ran)."""
    git_root = drift.find_git_root(root)
    if not git_root:
        return None
    head_sha = drift.git_head_sha(git_root)
    repo_hash = drift.repo_common_hash(git_root)
    cur_ms = int(now_ms if now_ms is not None else time.time() * 1000)
    path = _proposal_path(_resolve_state_dir(), repo_hash)
    _write_json(path, {"lastProposedHead": head_sha, "lastProposedAt": cur_ms, "confirmedAsked": bool(confirmed)})
    return path


def should_advise(
    roots: List[str],
    now_ms: Optional[float] = None,
    mark_proposed: bool = True,
    require_confirmed: bool = False,
) -> Optional[str]:
    """Return an interactive `/init-deep` advisory if coverage-gap or snapshot drift triggers."""
    if not roots:
        return None
    git_root = drift.find_git_root(roots[0])
    if not git_root:
        return None
    if os.path.normcase(os.path.realpath(git_root)) == os.path.normcase(os.path.realpath(os.path.join(HOME, ".gemini"))):
        return None

    sdir = _resolve_state_dir()
    if os.path.isfile(_global_decline_path(sdir)):
        return None
    repo_hash = drift.repo_common_hash(git_root)
    if os.path.isfile(_project_decline_path(sdir, repo_hash)):
        return None

    cur_ms = float(now_ms) if now_ms is not None else time.time() * 1000.0
    cd = _read_json(_cooldown_path(sdir, repo_hash)) or {}
    until_raw = cd.get("until")
    cooldown_until = float(until_raw) if isinstance(until_raw, (int, float)) and until_raw >= 0 else 0.0
    if cur_ms < cooldown_until:
        return None

    prop = _read_json(_proposal_path(sdir, repo_hash)) or {}
    confirmed = prop.get("confirmedAsked") is True
    raw_head = prop.get("lastProposedHead")
    last_head = str(raw_head) if isinstance(raw_head, str) and (not require_confirmed or confirmed) else None
    last_at_raw = prop.get("lastProposedAt")
    last_at = float(last_at_raw) if isinstance(last_at_raw, (int, float)) and (not require_confirmed or confirmed) else 0.0

    head_sha = drift.git_head_sha(git_root)
    if head_sha is None and last_at > 0 and (cur_ms - last_at) < COOLDOWN_MS:
        return None

    res = drift.evaluate_trigger(git_root, head_sha, last_head, cooldown_until, now_ms=cur_ms)
    if res is None:
        return None

    if mark_proposed:
        try:
            _write_json(_proposal_path(sdir, repo_hash), {"lastProposedHead": head_sha, "lastProposedAt": int(cur_ms), "confirmedAsked": False})
        except OSError:
            return None

    repo_name = os.path.basename(git_root) or git_root
    summary = _format_trigger_summary(res)
    mode = drift.suggested_mode(git_root)
    quoted_root = f'"{git_root}"'
    return (
        f"[omo-native init-deep-advisor] Repository `{repo_name}` triggered `{res['trigger']}`: {summary} "
        f"(suggested mode: `{mode}`).\n"
        "ACTION REQUIRED (interactive sessions — skip only if headless `-p` without user interaction): "
        "Before or alongside starting the user's request on this turn, call `ask_question` to offer `/init-deep` with these 4 options:\n"
        f"1. `(Recommended) 지금 /init-deep 실행 (AGENTS.md 계층 인덱스 생성/갱신)` -> follow the `init-deep` skill (`~/.gemini/config/plugins/omo-bundle/skills/init-deep/SKILL.md`), then run `agy-omo init-deep record-snapshot --root {quoted_root} --mode {mode}`\n"
        f"2. `이번만 건너뛰기 (7일 쿨다운)` -> run `agy-omo init-deep skip --root {quoted_root}`\n"
        f"3. `이 프로젝트에서는 다시 묻지 않기` -> run `agy-omo init-deep decline-project --root {quoted_root}`\n"
        "4. `모든 프로젝트에서 다시 묻지 않기` -> run `agy-omo init-deep decline-global`"
    )


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for recording user choices, inspecting status, or writing `.omo/init-deep.json`."""
    parser = argparse.ArgumentParser(description="OmO init-deep advisor state and drift inspector.")
    parser.add_argument("action", choices=("status", "skip", "decline-project", "decline-global", "reset", "record-snapshot", "mark-proposed"))
    parser.add_argument("--root", default=os.getcwd(), help="Repository path (defaults to current working directory).")
    parser.add_argument("--mode", choices=("local", "committed"), default=None, help="Mode for record-snapshot.")
    args = parser.parse_args(argv)

    git_root = drift.find_git_root(args.root) or os.path.abspath(args.root)
    if args.action == "mark-proposed":
        p = mark_proposed(git_root, confirmed=True)
        print(json.dumps({"ok": bool(p), "action": "mark-proposed", "path": p}))
        return 0 if p else 1
    if args.action == "skip":
        p = record_skip(git_root)
        print(json.dumps({"ok": True, "action": "skip", "path": p}))
        return 0
    if args.action == "decline-project":
        p = record_decline_project(git_root)
        print(json.dumps({"ok": True, "action": "decline-project", "path": p}))
        return 0
    if args.action == "decline-global":
        p = record_decline_global()
        print(json.dumps({"ok": True, "action": "decline-global", "path": p}))
        return 0
    if args.action == "reset":
        reset_repo_state(git_root)
        print(json.dumps({"ok": True, "action": "reset", "root": git_root}))
        return 0
    if args.action == "record-snapshot":
        doc = drift.write_snapshot(git_root, mode=args.mode)
        if doc is None:
            print(json.dumps({"ok": False, "error": "git HEAD not found"}))
            return 1
        print(json.dumps({"ok": True, "snapshot": doc}))
        return 0

    head_sha = drift.git_head_sha(git_root)
    trig = drift.evaluate_trigger(git_root, head_sha, None, 0.0)
    print(json.dumps({"root": git_root, "head": head_sha, "suggestedMode": drift.suggested_mode(git_root), "trigger": trig}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
