#!/usr/bin/env python3
"""Strictly read-only harness telemetry aggregated from existing local hook state files."""
from __future__ import annotations

import json, os  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple

import hook_state

MAX_CONV_DIRS: Final[int] = 50


def _read_json_dict(path: str) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    if not os.path.isfile(path) or os.path.islink(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _has_nonempty_files(dirpath: str) -> bool:
    if not os.path.isdir(dirpath) or os.path.islink(dirpath):
        return False
    try:
        with os.scandir(dirpath) as it:
            for entry in it:
                if entry.name.endswith(".json") and not entry.is_symlink() and entry.is_file():
                    return True
    except OSError:
        return False
    return False


def collect_harness_telemetry(surface_base: Optional[str] = None, max_convs: int = MAX_CONV_DIRS) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Aggregate privacy-safe numeric health counters across recent conversation state directories."""
    base = (surface_base or "").strip() or os.environ.get("OMO_SURFACE_BASE", "").strip() or hook_state.SURFACE_BASE
    if not os.path.isdir(base) or os.path.islink(base):
        return {
            "available": False,
            "scope": "bounded_local_surface_snapshot",
            "conversations_scanned": 0,
            "compaction_epochs_total": 0,
            "edit_verify_pending": 0,
            "claim_receipt_sessions": 0,
            "stale_guard_active_sessions": 0,
        }
    dirs: List[Tuple[float, str]] = []
    try:
        with os.scandir(base) as it:
            for entry in it:
                if entry.name.startswith((".", "_")) or entry.is_symlink() or not entry.is_dir():
                    continue
                try:
                    dirs.append((entry.stat().st_mtime, entry.path))
                except OSError:
                    continue
    except OSError:
        return {
            "available": False,
            "scope": "bounded_local_surface_snapshot",
            "conversations_scanned": 0,
            "compaction_epochs_total": 0,
            "edit_verify_pending": 0,
            "claim_receipt_sessions": 0,
            "stale_guard_active_sessions": 0,
        }
    dirs.sort(key=lambda pair: pair[0], reverse=True)
    compactions = 0
    edit_pending = 0
    claim_sessions = 0
    stale_active = 0
    scanned = 0
    for _, cpath in dirs[:max(1, int(max_convs))]:
        scanned += 1
        rs = _read_json_dict(os.path.join(cpath, "resume_state.json")) or {}
        ep = rs.get("compactionEpoch")
        if isinstance(ep, int) and not isinstance(ep, bool) and ep > 0:
            compactions += ep
        ev = _read_json_dict(os.path.join(cpath, "edit_verify_state.json")) or {}
        ce_step, ver_step = ev.get("code_edit_step"), ev.get("last_verified_step")
        if isinstance(ce_step, int) and not isinstance(ce_step, bool) and ce_step > (ver_step if isinstance(ver_step, int) and not isinstance(ver_step, bool) else 0):
            edit_pending += 1
        if _has_nonempty_files(os.path.join(cpath, "receipts")):
            claim_sessions += 1
        sg = _read_json_dict(os.path.join(cpath, "stale_restart_guard.json")) or {}
        if sg.get("active") is True:
            stale_active += 1
    return {
        "available": True,
        "scope": "bounded_local_surface_snapshot",
        "conversations_scanned": scanned,
        "compaction_epochs_total": compactions,
        "edit_verify_pending": edit_pending,
        "claim_receipt_sessions": claim_sessions,
        "stale_guard_active_sessions": stale_active,
    }
