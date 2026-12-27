#!/usr/bin/env python3
"""Stale server-restart zombie wakeup detector and guard for `omo-native` hooks."""
from __future__ import annotations

import datetime
import os
import time
from typing import Dict, Final, Optional, Tuple, Union

import agy_print_runner
import hook_state
import transcript_scan

DEFAULT_STALE_GAP_SEC: Final[float] = 1800.0
RESTART_BURST_WINDOW_SEC: Final[float] = 120.0
RESTART_NOTICE_NEEDLE: Final[str] = "stopped due to server restart"
GuardHit = Dict[str, Union[int, float, str]]


def stale_gap_sec() -> float:
    """Return configured minimum idle gap (seconds) for classifying a server-restart wakeup as stale."""
    raw = os.environ.get("OMO_STALE_RESTART_GAP_SEC", "").strip()
    if raw:
        try:
            val = float(raw)
            if val > 0:
                return val
        except ValueError:
            return DEFAULT_STALE_GAP_SEC
    return DEFAULT_STALE_GAP_SEC


def _parse_iso_epoch(raw: object) -> Optional[float]:  # noqa: OBJECT_OK
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(text)
        return (dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt).timestamp()
    except ValueError:
        return None


def _is_user_record(obj: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    return str(obj.get("type") or "").upper() == "USER_INPUT" or str(obj.get("source") or "").upper() in ("USER", "USER_EXPLICIT")


def _is_restart_notice(obj: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    return str(obj.get("type") or "").upper() == "SYSTEM_MESSAGE" and RESTART_NOTICE_NEEDLE in str(obj.get("content") or "").lower()


def _is_hook_burst_msg(obj: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    if str(obj.get("type") or "").upper() != "SYSTEM_MESSAGE":
        return False
    src = str(obj.get("source") or "").upper()
    content = str(obj.get("content") or "")
    return src == "SYSTEM_SDK" or "SessionStart hook:" in content or "PreInvocation hook:" in content


def _read_tail_dicts(transcript_path: str) -> Tuple[int, list]:
    offset, raw_lines = transcript_scan.read_aligned_tail_lines(transcript_path, transcript_scan.COMPACT_TAIL_BYTES)
    return offset, list(transcript_scan._iter_rev_dicts(raw_lines))


def detect_stale_server_restart(
    transcript_path: str,
    *,
    fresh_session_start: bool = False,
    now: Optional[float] = None,
    min_gap_sec: Optional[float] = None,
    conv_id: str = "",
) -> Optional[GuardHit]:
    """Detect a stale server-restart recovery wakeup with no newer explicit user input."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return None
    gap_lim = stale_gap_sec() if min_gap_sec is None else float(min_gap_sec)
    cur_now = time.time() if now is None else float(now)
    aborted_rec = agy_print_runner.get_aborted_conversation(conv_id, now=cur_now) if conv_id else None
    aborted_ts = float(aborted_rec.get("ts") or 0.0) if isinstance(aborted_rec, dict) and isinstance(aborted_rec.get("ts"), (int, float)) else 0.0
    try:
        _, objs = _read_tail_dicts(transcript_path)
    except OSError:
        return None
    if not objs:
        return None

    restart_idx, restart_step, restart_ts = -1, -1, 0.0
    for idx, obj in enumerate(objs):
        if _is_user_record(obj):
            u_ts = _parse_iso_epoch(obj.get("created_at"))
            if aborted_ts > 0.0 and u_ts is not None and u_ts > (aborted_ts + 2.0):
                agy_print_runner.clear_aborted_conversation(conv_id)
                return None
            if aborted_ts > 0.0 and fresh_session_start:
                break
            if not fresh_session_start or (u_ts is not None and (cur_now - u_ts) < gap_lim):
                return None
            break
        if _is_restart_notice(obj):
            restart_idx = idx
            sidx = obj.get("step_index")
            restart_step = int(sidx) if isinstance(sidx, int) else -1
            restart_ts = _parse_iso_epoch(obj.get("created_at")) or cur_now
            break

    if restart_idx < 0:
        if not fresh_session_start:
            return None
        anchor_ts = cur_now
        start_scan = 0
        reason = "aborted-print-restart" if aborted_ts > 0.0 else "stale-session-restart"
    else:
        anchor_ts = restart_ts
        start_scan = restart_idx + 1
        reason = "aborted-print-restart" if aborted_ts > 0.0 else "stale-server-restart"

    prior_ts: Optional[float] = None
    prior_step = -1
    for obj in objs[start_scan:]:
        ts = _parse_iso_epoch(obj.get("created_at"))
        if _is_hook_burst_msg(obj) and (ts is None or (anchor_ts - ts) <= RESTART_BURST_WINDOW_SEC):
            continue
        if _is_restart_notice(obj) and (ts is None or (anchor_ts - ts) <= RESTART_BURST_WINDOW_SEC):
            continue
        if ts is not None:
            prior_ts = ts
            sidx = obj.get("step_index")
            prior_step = int(sidx) if isinstance(sidx, int) else -1
            break

    if prior_ts is None:
        return None
    gap = max(0.0, anchor_ts - prior_ts)
    if aborted_ts <= 0.0 and gap < gap_lim:
        return None
    return {
        "reason": reason,
        "restart_step": restart_step if restart_step >= 0 else max(0, prior_step),
        "prior_step": prior_step,
        "gap_sec": int(gap),
        "anchor_ts": round(anchor_ts, 3),
        "prior_ts": round(prior_ts, 3),
    }


def is_guard_active(conv_id: str, transcript_path: str = "", now: Optional[float] = None) -> bool:
    """Return True if a stale-restart guard is active for `conv_id` with no newer user input."""
    rec = hook_state.read_turn_state(conv_id, "stale_restart_guard")
    if isinstance(rec, dict) and rec.get("active") is True:
        p_step = int(rec.get("prior_step") or 0) if isinstance(rec.get("prior_step"), (int, float)) else 0
        r_step = int(rec.get("restart_step") or 0) if isinstance(rec.get("restart_step"), (int, float)) else 0
        floor_step = max(p_step, r_step)
        r_ts = float(rec.get("ts") or 0.0) if isinstance(rec.get("ts"), (int, float)) else 0.0
        p_ts = float(rec.get("prior_ts") or 0.0) if isinstance(rec.get("prior_ts"), (int, float)) else 0.0
        cur_now = time.time() if now is None else float(now)
        gap_lim = stale_gap_sec()
        if transcript_path and os.path.isfile(transcript_path):
            u_step = transcript_scan.latest_user_input_step(transcript_path)
            if u_step is not None and floor_step > 0 and u_step > floor_step:
                clear_guard(conv_id)
                return False
            try:
                _, objs = _read_tail_dicts(transcript_path)
                for obj in objs:
                    if _is_user_record(obj):
                        u_ts = _parse_iso_epoch(obj.get("created_at"))
                        if u_ts is not None and ((r_ts > 0 and u_ts > (r_ts - 2.0)) or (p_ts > 0 and u_ts > p_ts and (cur_now - u_ts) < gap_lim)):
                            clear_guard(conv_id)
                            return False
                        break
            except OSError:
                return True
        return True
    return bool(transcript_path and detect_stale_server_restart(transcript_path, now=now, conv_id=conv_id))


def activate_guard(conv_id: str, hit: GuardHit) -> None:
    """Persist active stale-restart guard state for `conv_id`."""
    hook_state.write_turn_state(
        conv_id,
        "stale_restart_guard",
        {
            "active": True,
            "reason": str(hit.get("reason") or "stale-server-restart"),
            "prior_step": int(hit.get("prior_step") or 0),
            "restart_step": int(hit.get("restart_step") or 0),
            "prior_ts": float(hit.get("prior_ts") or 0.0),
            "gap_sec": int(hit.get("gap_sec") or 0),
            "ts": time.time(),
        },
    )


def clear_guard(conv_id: str) -> None:
    """Clear any stale-restart guard state when explicit user input resumes the session."""
    hook_state.write_turn_state(conv_id, "stale_restart_guard", {})
    agy_print_runner.clear_aborted_conversation(conv_id)


def format_guard_message(hit: GuardHit) -> str:
    """Format a concise stop directive instructing the model not to auto-resume stale zombie work."""
    sec = max(0, int(hit.get("gap_sec") or 0))
    dur = f"{sec // 86400}d{(sec % 86400) // 3600}h" if sec >= 86400 else (f"{sec // 3600}h{(sec % 3600) // 60}m" if sec >= 3600 else f"{max(1, sec // 60)}m")
    return (
        f"[omo-native stale-restart-guard] This session was idle for {dur} before an Antigravity server restart "
        "automatically woke it up without any new user message. Do NOT resume previous tasks, do NOT run tools, "
        "do NOT read files, and do NOT spawn subagents or background commands. Reply with one brief sentence noting "
        "that this stale session is paused until the user explicitly asks to continue, then stop immediately."
    )
