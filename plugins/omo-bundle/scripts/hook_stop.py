#!/usr/bin/env python3
"""Stop hook: ulw-execute boulder continuation ported from OmO.

Short-circuits cleanly when `omo-native` is enabled so `omo-native/scripts/hook_stop.py`
acts as the single session-bound Goal/Boulder/Claim-Receipt driver without conflicts.
"""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Dict, Final, List, Optional, Tuple, Union

HOME: Final[str] = os.path.expanduser("~")
UNCHECKED_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s*\[\s\]\s+", re.MULTILINE)
DONE_STATUSES: Final[frozenset[str]] = frozenset({"completed", "done", "paused", "cancelled", "canceled"})


def is_omo_native_enabled() -> bool:
    """Return True when `omo-native` is active on this machine."""
    env_flag = os.environ.get("OMO_NATIVE_ENABLED", "").strip().lower()
    if env_flag in ("1", "true", "yes"):
        return True
    if env_flag in ("0", "false", "no"):
        return False
    cfg_path = os.path.join(HOME, ".gemini", "config", "config.json")
    native_dir = os.path.join(HOME, ".gemini", "config", "plugins", "omo-native")
    try:
        if os.path.isfile(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            plugins = cfg.get("plugins") if isinstance(cfg, dict) else None
            entry = plugins.get("omo-native") if isinstance(plugins, dict) else None
            if isinstance(entry, dict) and isinstance(entry.get("enabled"), bool):
                return bool(entry["enabled"])
    except (OSError, json.JSONDecodeError):
        return os.path.isfile(os.path.join(native_dir, "plugin.json"))
    return os.path.isfile(os.path.join(native_dir, "plugin.json"))


def find_boulder(roots: List[str]) -> Tuple[Optional[str], Optional[str]]:
    for root in roots:
        if not root:
            continue
        p = os.path.join(root, ".omo", "boulder.json")
        if os.path.isfile(p):
            return root, p
    return None, None


def evaluate_stop_payload(payload: Dict[str, Union[str, int, bool, List[str]]]) -> Dict[str, str]:
    """Evaluate standalone boulder continuation when `omo-native` is disabled."""
    if is_omo_native_enabled():
        return {}
    if payload.get("continuationActive"):
        return {}
    if payload.get("terminationReason") not in ("NO_TOOL_CALL", None, ""):
        return {}

    roots: List[str] = []
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd:
        roots.append(cwd)
    wp_raw = payload.get("workspacePaths")
    if isinstance(wp_raw, list):
        for wp in wp_raw:
            if isinstance(wp, str) and wp and wp not in roots:
                roots.append(wp)

    root, boulder_path = find_boulder(roots)
    if not boulder_path or not root:
        return {}
    try:
        with open(boulder_path, "r", encoding="utf-8") as f:
            boulder = json.load(f)
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(boulder, dict) or str(boulder.get("status") or "").lower() in DONE_STATUSES:
        return {}

    active_plan = boulder.get("active_plan") or boulder.get("activePlan") or boulder.get("plan_path")
    if not isinstance(active_plan, str) or not active_plan.strip():
        return {}
    plan_path = active_plan if os.path.isabs(active_plan) else os.path.join(root, active_plan)
    if not os.path.isfile(plan_path):
        return {}
    try:
        with open(plan_path, "r", encoding="utf-8", errors="ignore") as f:
            remaining = len(UNCHECKED_RE.findall(f.read()))
    except OSError:
        return {}
    if remaining <= 0:
        return {}

    plan_name = boulder.get("plan_name") or os.path.basename(plan_path)
    return {
        "decision": "continue",
        "reason": f"[omo-bundle ulw-execute] Active boulder plan '{plan_name}' still has {remaining} unchecked task(s). Continue completing the remaining tasks or explain concrete blockers.",
    }


def main() -> None:
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError) as exc:
                sys.stderr.write(f"warning: reconfigure {stream_name}: {exc}\n")
    try:
        payload = json.load(sys.stdin)
        out = evaluate_stop_payload(payload) if isinstance(payload, dict) else {}
        print(json.dumps(out, ensure_ascii=False))
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        sys.stderr.write(f"omo-bundle hook_stop warning: {exc}\n")
        print("{}")


if __name__ == "__main__":
    main()
