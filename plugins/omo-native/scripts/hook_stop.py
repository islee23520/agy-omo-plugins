#!/usr/bin/env python3
"""Stop hook for `omo-native`: Goal Loop, Boulder, and `claim-receipt` driver."""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Dict, Final, List, Optional, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import claim_receipt  # noqa: E402
import hook_state  # noqa: E402
import omo_config  # noqa: E402

UNCHECKED_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s*\[\s\]\s+", re.MULTILINE)
DONE_STATUSES: Final[frozenset[str]] = frozenset({"completed", "done", "paused", "cancelled", "canceled"})
LOOP_STOP_STATUSES: Final[frozenset[str]] = frozenset({"paused", "stopped", "completed"})

JsonMap = Dict[str, Union[str, int, float, bool, List[str]]]


def _safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "default").strip()).strip("._") or "default"
    return cleaned[:120]


def _stop_state_path(conv_id: str) -> str:
    return os.path.join(hook_state.conv_dir(conv_id), "stop_state.json")


def _load_json(path: str) -> Dict[str, Union[str, int, bool, List[str], Dict[str, str]]]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_json(path: str, data: Dict[str, Union[str, int]]) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def allow_continue(conv_id: str, source: str, progress_token: str) -> bool:
    """Anti-spin gate allowing up to 2 stagnant stops before yielding."""
    sp = _stop_state_path(conv_id)
    state = _load_json(sp)
    if state.get("source") == source and state.get("progress_token") == progress_token:
        stagnant = int(state.get("stagnant") or 0) + 1
        if stagnant >= 2:
            try:
                _save_json(sp, {"source": source, "progress_token": progress_token, "stagnant": stagnant})
            except OSError as exc:
                sys.stderr.write(f"warning: stop state write: {exc}\n")
            return False
    else:
        stagnant = 0

    try:
        _save_json(sp, {"source": source, "progress_token": progress_token, "stagnant": stagnant})
    except OSError as exc:
        sys.stderr.write(f"warning: stop state write: {exc}\n")
    return True


def _candidate_roots(payload: Dict[str, Union[str, int, bool, List[str]]]) -> List[str]:
    roots: List[str] = []
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd:
        roots.append(cwd)
    wp_list = payload.get("workspacePaths")
    if isinstance(wp_list, list):
        for wp in wp_list:
            if isinstance(wp, str) and wp and wp not in roots:
                roots.append(wp)
    return roots


def _check_goal_loop(roots: List[str], conv_id: str) -> Optional[Dict[str, str]]:
    safe_sid = _safe_name(conv_id)
    for root in roots:
        gp = os.path.join(root, ".omo", "ulw-loop", safe_sid, "goals.json")
        if not os.path.isfile(gp):
            continue
        doc = _load_json(gp)
        if not doc:
            continue
        driver_status = str(doc.get("driverStatus") or "").strip().lower()
        if driver_status in LOOP_STOP_STATUSES:
            continue
        raw_goals = doc.get("goals")
        goals = [g for g in raw_goals if isinstance(g, dict)] if isinstance(raw_goals, list) else []
        unfinished = [g for g in goals if g.get("status") in ("pending", "in_progress")]
        if not unfinished:
            continue
        active_goal = next((g for g in unfinished if g.get("status") == "in_progress"), unfinished[0])
        active_id = str(active_goal.get("id") or "G001")
        rev = int(doc.get("revision") or 0)
        token = f"rev:{rev}:rem:{len(unfinished)}"
        if not allow_continue(conv_id, "ulw-loop", token):
            return None
        return {
            "decision": "continue",
            "reason": (
                f"[omo-native goal-driver] Active goal loop '{conv_id}' (rev {rev}) has "
                f"{len(unfinished)} unfinished goal(s) (active: {active_id}). Keep executing, "
                f"record real-surface evidence via ulw_loop.py, and checkpoint complete — "
                f"or run `ulw_loop.py stop --session {conv_id}` if blocked."
            ),
        }
    return None


def _session_matches(entry: Dict[str, Union[str, List[str]]], conv_id: str) -> bool:
    sids = entry.get("session_ids")
    if not isinstance(sids, list):
        return False
    return f"agy:{conv_id}" in sids or conv_id in sids


def _matched_boulder_work(
    boulder: Dict[str, Union[str, int, bool, List[str], Dict[str, str]]], conv_id: str
) -> Optional[Dict[str, str]]:
    works = boulder.get("works")
    if isinstance(works, dict) and works:
        active_id = boulder.get("active_work_id") or boulder.get("activeWorkId")
        ordered: List[Dict[str, str]] = []
        if active_id and isinstance(works.get(active_id), dict):
            ordered.append(works[active_id])
        for wid, entry in works.items():
            if wid != active_id and isinstance(entry, dict):
                ordered.append(entry)
        for entry in ordered:
            if _session_matches(entry, conv_id):
                return entry
        return None
    if _session_matches(boulder, conv_id):
        return boulder
    return None


def _check_boulder(roots: List[str], conv_id: str) -> Optional[Dict[str, str]]:
    for root in roots:
        bp = os.path.join(root, ".omo", "boulder.json")
        if not os.path.isfile(bp):
            continue
        boulder = _load_json(bp)
        work = _matched_boulder_work(boulder, conv_id) if boulder else None
        if not work or str(work.get("status") or "").lower() in DONE_STATUSES:
            continue
        active_plan = work.get("active_plan") or work.get("activePlan") or work.get("plan_path")
        if not isinstance(active_plan, str) or not active_plan.strip():
            continue
        plan_path = active_plan if os.path.isabs(active_plan) else os.path.join(root, active_plan)
        if not os.path.isfile(plan_path):
            continue
        try:
            with open(plan_path, "r", encoding="utf-8", errors="ignore") as f:
                rem = len(UNCHECKED_RE.findall(f.read()))
        except OSError:
            continue
        if rem <= 0:
            continue
        plan_name = work.get("plan_name") or os.path.basename(plan_path)
        if not allow_continue(conv_id, "boulder", f"plan:{plan_name}:rem:{rem}"):
            return None
        return {
            "decision": "continue",
            "reason": (
                f"[omo-native boulder-driver] Bound plan '{plan_name}' still has {rem} "
                "unchecked task(s). Continue or unbind/pause boulder if blocked."
            ),
        }
    return None


def evaluate_stop(payload: Dict[str, Union[str, int, bool, List[str]]]) -> Dict[str, str]:
    """Evaluate Stop payload across Goal Loop, Boulder, and Claim Receipt."""
    conv_id = str(payload.get("conversationId") or "").strip()
    if not conv_id or payload.get("terminationReason") not in ("NO_TOOL_CALL", None, ""):
        return {}
    if payload.get("fullyIdle") is False:
        return {}
    try:
        if int(payload.get("executionNum") or 0) >= 15:
            return {}
    except (TypeError, ValueError):
        return {}

    roots = _candidate_roots(payload)
    res: Optional[Dict[str, str]] = None
    if roots:
        if not omo_config.is_hook_disabled("goal-driver"):
            res = _check_goal_loop(roots, conv_id)
        if res is None and not omo_config.is_hook_disabled("boulder-driver"):
            res = _check_boulder(roots, conv_id)
    if res is None and not omo_config.is_hook_disabled("claim-receipt"):
        cr = claim_receipt.check_stop_claim(payload)
        if cr is not None:
            return dict(cr)
    return res or {}


def main() -> None:
    hook_state.configure_stdio()
    try:
        payload = json.load(sys.stdin)
        out = evaluate_stop(payload) if isinstance(payload, dict) else {}
        print(json.dumps(out, ensure_ascii=False))
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        sys.stderr.write(f"omo-native hook_stop warning: {exc}\n")
        print("{}")


if __name__ == "__main__":
    main()
