#!/usr/bin/env python3
"""Opt-in Dori (`dori-superagent`) macro-orchestration & `agy acp` surface handshake."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
from typing import Dict, Final, List, Mapping, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402

_PARENT_ARGV_CACHE: Optional[Tuple[str, ...]] = None


def anonymize_host(raw_host: Optional[str] = None) -> str:
    """Return a public-safe one-way anonymized host identifier (`host-<8hex>`)."""
    src = (raw_host if raw_host is not None else (platform.node() or "unknown")).strip() or "unknown"
    return "host-" + hashlib.sha256(src.encode("utf-8", errors="replace")).hexdigest()[:8]


def _parent_argv_tokens() -> Tuple[str, ...]:
    global _PARENT_ARGV_CACHE
    if _PARENT_ARGV_CACHE is not None:
        return _PARENT_ARGV_CACHE
    if os.name == "nt":
        _PARENT_ARGV_CACHE = ()
        return _PARENT_ARGV_CACHE
    try:
        proc = subprocess.run(
            ["ps", "-o", "args=", "-p", str(os.getppid())],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=0.5,
        )
        _PARENT_ARGV_CACHE = tuple((proc.stdout or "").strip().split()) if proc.returncode == 0 else ()
    except (OSError, subprocess.SubprocessError):
        _PARENT_ARGV_CACHE = ()
    return _PARENT_ARGV_CACHE


_ROOT_ROLES: Final[frozenset[str]] = frozenset({"", "main", "root", "default", "primary", "orchestrator", "interactive"})


def is_subagent_session(
    payload: Optional[Mapping[str, object]] = None,  # noqa: OBJECT_OK
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Return True when the invocation is a child/subagent session rather than a root interactive session."""
    src_env = os.environ if env is None else env
    if any(src_env.get(k, "").strip().lower() in ("1", "true", "yes") for k in ("OMO_SUBAGENT", "AGY_SUBAGENT")) or (src_env.get("FAP_DRIVERS_THREAD") or "").strip():
        return True
    if not isinstance(payload, Mapping): return False
    if any(payload.get(k) is True for k in ("isSubagent", "is_subagent", "nonInteractive", "non_interactive")): return True
    if any(str(payload.get(k) or "").strip() for k in ("parentConversationId", "parent_conversation_id")): return True
    raw_sub = payload.get("subagent")
    if (isinstance(raw_sub, bool) and raw_sub) or (not isinstance(raw_sub, bool) and raw_sub and str(raw_sub).strip().lower() not in ("false", "0", "no")):
        return True
    if any(str(payload.get(k) or "").strip().lower() not in _ROOT_ROLES for k in ("agentRole", "agent_role", "agentType", "agent_type", "subagentType", "subagent_type")):
        return True
    if str(payload.get("surface") or "").strip().lower() in ("subagent", "child", "fap-thread"): return True
    root_cid, cid = str(payload.get("rootConversationId") or payload.get("root_conversation_id") or "").strip(), str(payload.get("conversationId") or "").strip()
    return bool(root_cid and cid and root_cid != cid)


def detect_surface(
    payload: Optional[Mapping[str, object]] = None,  # noqa: OBJECT_OK
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Classify the active invocation surface (`interactive` | `dori-lane` | `acp` | `fap-thread` | `headless`)."""
    src_env = os.environ if env is None else env
    dori_lane = (src_env.get("DORI_LANE") or src_env.get("DORI_LANE_KEY") or "").strip()
    fap_thread = (src_env.get("FAP_DRIVERS_THREAD") or "").strip()
    argv = _parent_argv_tokens() if env is None else ()
    is_acp = (
        src_env.get("AGY_ACP", "").strip() == "1"
        or src_env.get("AGY_CLI_DISABLE_AUTO_UPDATE", "").strip() == "1"
        or ("acp" in argv[:3])
    )
    is_sub = is_subagent_session(payload=payload, env=src_env)
    is_headless_flag = (
        any(src_env.get(k, "").strip() == "1" for k in ("AGY_NON_INTERACTIVE", "AGY_HEADLESS", "OMO_SUBAGENT", "AGY_SUBAGENT"))
        or src_env.get("CI", "").strip().lower() in ("1", "true")
        or ("-p" in argv or "--print" in argv)
    )
    payload_non_int = is_sub or (isinstance(payload, Mapping) and str(payload.get("clientName") or "").strip().lower() == "acp")
    is_managed = bool(dori_lane or fap_thread or src_env.get("DORI_LEAD_PANE", "").strip())
    is_interactive = not (is_managed or is_acp or is_headless_flag or payload_non_int)
    surface = "dori-lane" if dori_lane else ("acp" if is_acp else ("fap-thread" if fap_thread else ("headless" if not is_interactive else "interactive")))
    return {
        "surface": surface,
        "isInteractive": is_interactive,
        "isSubagent": is_sub,
        "isDoriLane": bool(dori_lane),
        "doriLaneKey": dori_lane or None,
        "isAcp": is_acp,
        "isFapChild": bool(fap_thread),
        "terminal": "redacted",
        "hostId": anonymize_host(),
    }


def is_interactive_session(
    payload: Optional[Mapping[str, object]] = None,  # noqa: OBJECT_OK
    env: Optional[Mapping[str, str]] = None,
) -> bool:
    """Return True only when running inside a human-interactive session."""
    return bool(detect_surface(payload=payload, env=env)["isInteractive"])


_UUID_ANY_RE: Final[str] = r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}"


def _git_cmd(cwd: str, args: List[str]) -> Tuple[bool, str]:
    try:
        proc = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        return (proc.returncode == 0), (proc.stdout or "").strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return False, ""


def _scrub_uuid(text: str) -> str:
    import re

    return re.sub(_UUID_ANY_RE, lambda m: "id-" + hashlib.sha256(m.group(0).encode("utf-8", "replace")).hexdigest()[:8], text, flags=re.IGNORECASE)


def _rel_artifact_path(cwd: str, raw: str) -> str:
    txt = str(raw or "").strip()
    if not txt:
        return ""
    root_real = os.path.realpath(cwd)
    cand = os.path.realpath(txt if os.path.isabs(txt) else os.path.join(root_real, txt))
    try:
        rel = os.path.relpath(cand, root_real).replace("\\", "/")
    except ValueError:
        return f"external:{hashlib.sha256(cand.encode('utf-8', 'replace')).hexdigest()[:8]}"
    if rel == ".." or rel.startswith("../") or os.path.isabs(rel):
        return f"external:{hashlib.sha256(cand.encode('utf-8', 'replace')).hexdigest()[:8]}"
    parts = rel.split("/")
    if len(parts) >= 3 and parts[0] == ".omo" and parts[1] == "ulw-loop":
        parts[2] = "sess-" + hashlib.sha256(parts[2].encode("utf-8", "replace")).hexdigest()[:8]
        rel = "/".join(parts)
    return _scrub_uuid(rel)


def anonymize_receipt_path(cwd: str, path: str) -> str:
    """Return a workspace-relative receipt path with its `<session>` segment always hashed."""
    return _rel_artifact_path(cwd, path)


def _safe_lane_key(raw: Optional[str]) -> Optional[str]:
    import re

    if not raw:
        return None
    clean = raw.strip()
    if not clean:
        return None
    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", clean) or re.search(_UUID_ANY_RE, clean, re.IGNORECASE):
        return f"lane-{hashlib.sha256(clean.encode('utf-8', 'replace')).hexdigest()[:8]}"
    return clean


def build_dori_receipt(
    cwd: str,
    session: str,
    doc: Mapping[str, object],  # noqa: OBJECT_OK
    conv_id: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Build an anonymized machine-readable proof-of-done receipt for Dori's done-claim gate."""
    root = os.path.abspath(cwd or os.getcwd())
    surface = detect_surface(env=env)
    ok_head, head_sha = _git_cmd(root, ["rev-parse", "--short", "HEAD"])
    import ulw_loop_store as store  # noqa: PLC0415

    tree_sha = store.git_tree_sha(root)
    ok_status, dirty_raw = _git_cmd(root, ["status", "--porcelain", "--untracked-files=all"])
    git_ok = bool(ok_head and head_sha and ok_status and tree_sha)
    dirty_lines = [ln for ln in dirty_raw.splitlines() if ln.strip()] if ok_status else []

    goals = doc.get("goals") if isinstance(doc.get("goals"), list) else []
    essential_total, essential_passed = 0, 0
    stale_criteria: List[str] = []
    artifacts: List[str] = []
    for g in goals:
        if not isinstance(g, dict):
            continue
        for c in store.goal_criteria(g):
            if not isinstance(c, dict):
                continue
            is_ess = bool(c.get("essential", True))
            if is_ess:
                essential_total += 1
                if c.get("status") == "pass":
                    essential_passed += 1
            c_sha = str(c.get("treeSha") or c.get("tree_sha") or "").strip()
            if c.get("status") == "pass" and (not tree_sha or (is_ess and not c_sha) or (c_sha and c_sha != tree_sha)):
                stale_criteria.append(_scrub_uuid(f"{g.get('id')}:{c.get('id')}"))
            for art in (c.get("artifacts") if isinstance(c.get("artifacts"), list) else []):
                rel = _rel_artifact_path(root, str(art))
                if rel and rel not in artifacts:
                    artifacts.append(rel)

    receipts = hook_state.load_receipts(conv_id or session)
    latest_edit_ts = max(
        (float(r.get("ts") or 0.0) for r in receipts if r.get("kind") == "edit" and r.get("relevant")),
        default=0.0,
    )
    passing_checks = [
        {"checkId": "chk-" + hashlib.sha256(str(r.get("command") or "").encode("utf-8", "replace")).hexdigest()[:8], "categories": sorted(set(str(x) for x in (r.get("categories") or [])))}
        for r in receipts
        if r.get("kind") == "check" and not r.get("errored") and float(r.get("ts") or 0.0) >= latest_edit_ts
    ]
    all_passed = essential_total > 0 and essential_passed == essential_total
    ready = bool(git_ok and all_passed and not dirty_lines and not stale_criteria)
    lane_key = _safe_lane_key(surface["doriLaneKey"])
    hint = f'dori claim-done {lane_key} --evidence "{head_sha} verified"' if (ready and lane_key and head_sha) else None
    return {
        "schemaVersion": 1,
        "generatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "hostId": surface["hostId"],
        "terminal": "redacted",
        "surface": surface["surface"],
        "doriLaneKey": lane_key,
        "gitStatusOk": git_ok,
        "headSha": head_sha or None,
        "dirtyTrackedCount": len(dirty_lines) if ok_status else None,
        "essentialTotal": essential_total,
        "essentialPassed": essential_passed,
        "allEssentialPassed": all_passed,
        "staleCriteria": stale_criteria,
        "artifacts": artifacts,
        "verifiedChecksAfterEdit": passing_checks[-20:],
        "readyToClaimDone": ready,
        "doriCommandHint": hint,
    }


def write_dori_receipt(
    cwd: str,
    session: str,
    doc: Mapping[str, object],  # noqa: OBJECT_OK
    conv_id: Optional[str] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Tuple[str, Dict[str, object]]:  # noqa: OBJECT_OK
    """Persist `dori-receipt.json` atomically inside `.omo/ulw-loop/<safe_session>/`."""
    import ulw_loop_store as store  # noqa: PLC0415

    receipt = build_dori_receipt(cwd, session, doc, conv_id=conv_id, env=env)
    sdir, _, _, _, _ = store.session_paths(os.path.abspath(cwd or os.getcwd()), session)
    out_path = os.path.join(sdir, "dori-receipt.json")
    store.atomic_write_text(out_path, json.dumps(receipt, indent=2, ensure_ascii=False) + "\n")
    return out_path, receipt


def maybe_refresh_win_statusline_caches() -> bool:
    """Spawn at most one stale statusline probe on Windows via `close_fds=True` (zero pipe inheritance)."""
    if os.name != "nt" or os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return False
    cli = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli")
    probe = os.path.join(cli, "statusline_quota_probes.py")
    if not os.path.isfile(probe):
        return False
    cdir, now = os.path.join(cli, "cache"), time.time()
    specs = (("codex-rate-limits.json", "--codex", 120.0, 60.0), ("agy-account.json", "--agy-account", 300.0, 120.0), ("agy-usage.json", "--agy", 300.0, 120.0))
    flags = 0x08000000 | 0x00000008 | 0x00000200
    for fname, arg, ttl, cd in specs:
        cpath, lpath = os.path.join(cdir, fname), os.path.join(cdir, fname + ".lock")
        try:
            if os.path.isfile(lpath) and (now - os.path.getmtime(lpath)) < cd:
                continue
            if os.path.isfile(cpath):
                with open(cpath, "r", encoding="utf-8", errors="ignore") as fh:
                    ts = float((json.load(fh) or {}).get("ts") or 0.0)
                if ts > 0.0 and (now - ts) < ttl:
                    continue
            os.makedirs(cdir, exist_ok=True)
            with open(lpath, "w", encoding="utf-8") as fh:
                fh.write(f"{now:.0f}\n")
            subprocess.Popen([sys.executable, "-X", "utf8", "-I", "-S", probe, arg], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)
            return True
        except (OSError, ValueError, TypeError):
            continue
    return False
