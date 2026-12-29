#!/usr/bin/env python3
"""Classified edit-error recovery and advisory-only doom-loop breaker."""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Dict, Final, List, Optional, Tuple

import hook_state
import omo_config

MAX_RING: Final[int] = 16
STRIKE_THRESHOLD: Final[int] = 3
EXEMPT_TOOLS: Final[frozenset[str]] = frozenset({
    "read_file", "view_file", "list_dir", "grep_search", "find_by_name",
    "hc_wait", "manage_task", "manage_subagents", "mcp_omo-native_agents_hc_wait",
})
_FILE_TOOLS: Final[frozenset[str]] = frozenset({
    "write_file", "write_to_file", "edit_file", "replace_file_content", "multi_replace_file_content",
})
_ANSI_RE: Final[re.Pattern[str]] = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_HEX_RE: Final[re.Pattern[str]] = re.compile(r"\b0x[0-9a-f]+\b", re.IGNORECASE)
_NUM_RE: Final[re.Pattern[str]] = re.compile(r"\b\d+\b")
_WS_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
_EDIT_ERR_RULES: Final[Tuple[Tuple[str, re.Pattern[str], str], ...]] = (
    ("permission", re.compile(r"permission\s+denied|eacces|eperm|read[\s-]?only|access\s+is\s+denied|operation\s+not\s+permitted", re.IGNORECASE), "Check file/directory permissions or ownership before retrying."),
    ("not_found", re.compile(r"target\s+not\s+found|search\s+block\s+not\s+found|did\s+not\s+match|no\s+match|does\s+not\s+match", re.IGNORECASE), "Call `read_file` to re-verify exact lines and whitespace before retrying."),
    ("missing_file", re.compile(r"no\s+such\s+file|enoent|does\s+not\s+exist|file\s+not\s+found|cannot\s+find\s+the\s+path|not\s+a\s+directory|parent\s+directory", re.IGNORECASE), "Verify the file or parent path exists (or create it with `write_file`) before retrying."),
    ("ambiguous", re.compile(r"ambiguous|multiple\s+(?:matches|occurrences)|matched\s+\d+\s+times|more\s+than\s+once|not\s+unique", re.IGNORECASE), "Add more surrounding context lines in `Target` to make the match unique."),
    ("stale", re.compile(r"stale|modified\s+since|changed\s+since|out\s+of\s+date|hash\s+mismatch|version\s+mismatch|concurrent", re.IGNORECASE), "Call `read_file` to load the latest file content before retrying."),
)


def editerr_tag(abs_path: str) -> str:
    """Return canonical 10-hex `editerr_<sha256(realpath)[:10]>` advisory tag."""
    return f"editerr_{hook_state.path_hash16(abs_path)[:10]}"


def classify_edit_error(err_msg: str) -> Tuple[str, str]:
    """Classify a failed edit error into `(kind, recovery_guidance)`."""
    msg = (err_msg or "").strip()
    for kind, pat, guidance in _EDIT_ERR_RULES:
        if pat.search(msg):
            return kind, guidance
    return "not_found", "Call `read_file` to re-verify exact content before retrying."


def queue_edit_recovery(conv_id: str, target: str, err_msg: str, cwd: str) -> Optional[str]:
    """Queue classified `[omo-native edit-recovery]` advisory unless disabled."""
    if not conv_id or not target or omo_config.is_hook_disabled("edit-error-recovery", cwd=cwd):
        return None
    kind, guidance = classify_edit_error(err_msg)
    short = _WS_RE.sub(" ", (err_msg or "edit rejected").strip())[:140]
    text = f"[omo-native edit-recovery] `{os.path.basename(target)}` failed ({kind}: {short}). {guidance}"
    hook_state.queue_advisory(conv_id, editerr_tag(target), text)
    return text


def clear_edit_recovery(conv_id: str, target: str) -> None:
    """Clear pending `editerr_<hash10>` advisory after a clean read or edit."""
    if conv_id and target:
        hook_state.clear_advisories_for_tag(conv_id, editerr_tag(target))


def _ring_path(conv_id: str) -> str:
    return os.path.join(hook_state.conv_dir(conv_id), "tool_fail_ring.json")


def _load_ring(conv_id: str) -> Tuple[int, str, List[Dict[str, str]]]:
    try:
        with open(_ring_path(conv_id), "r", encoding="utf-8", errors="replace") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return 0, "", []
    if not isinstance(raw, dict):
        return 0, "", []
    step = raw["last_edit_step"] if isinstance(raw.get("last_edit_step"), int) else 0
    items = raw.get("entries")
    entries = [{str(k): str(v) for k, v in it.items()} for it in (items if isinstance(items, list) else []) if isinstance(it, dict)]
    return step, str(raw.get("advised_fp") or ""), entries[-MAX_RING:]


def _save_ring(conv_id: str, last_edit_step: int, advised_fp: str, entries: List[Dict[str, str]]) -> None:
    body = json.dumps({"last_edit_step": last_edit_step, "advised_fp": advised_fp, "entries": entries[-MAX_RING:]}, ensure_ascii=False)
    hook_state.atomic_write_text(_ring_path(conv_id), body)


def _effective_edit_step(conv_id: str, ring_step: int) -> int:
    ev = hook_state.read_turn_state(conv_id, "edit_verify_state") or {}
    ev_step = ev["last_edit_step"] if isinstance(ev.get("last_edit_step"), int) else 0
    return max(ring_step, ev_step)


def _normalize_err_sig(err_msg: str) -> str:
    clean = _WS_RE.sub(" ", _NUM_RE.sub("<n>", _HEX_RE.sub("<hex>", _ANSI_RE.sub("", (err_msg or "").strip()).lower()))).strip()[:160]
    return hashlib.sha256(clean.encode("utf-8", errors="replace")).hexdigest()[:12]


def _target_hash(tool_name: str, target_or_cmd: str) -> str:
    raw = (target_or_cmd or "").strip()
    if not raw:
        return "none"
    if tool_name in _FILE_TOOLS or (os.path.isabs(raw) and "\n" not in raw and " " not in raw):
        return hook_state.path_hash16(raw)[:12]
    return hashlib.sha256(_WS_RE.sub(" ", raw)[:240].encode("utf-8", errors="replace")).hexdigest()[:12]


def record_edit_progress(conv_id: str, step_idx: int = 0) -> None:
    """Advance `last_edit_step` on any successful code or non-code edit to break failure streaks."""
    if not conv_id or not os.path.isfile(_ring_path(conv_id)):
        return
    ring_step, _, entries = _load_ring(conv_id)
    eff = _effective_edit_step(conv_id, ring_step)
    _save_ring(conv_id, max(eff + 1, step_idx if isinstance(step_idx, int) else 0), "", entries)


def record_tool_outcome(
    conv_id: str, tool_name: str, target_or_cmd: str, error_msg: str, cwd: str, step_idx: int = 0, mcp_tool: str = ""
) -> Optional[str]:
    """Track non-exempt tool failures in bounded ring and queue advisory at 3 consecutive strikes."""
    if not conv_id or not tool_name or tool_name in EXEMPT_TOOLS or mcp_tool in EXEMPT_TOOLS or omo_config.is_hook_disabled("doom-loop", cwd=cwd):
        return None
    t_hash = _target_hash(tool_name, target_or_cmd)
    if not (error_msg or "").strip():
        if not os.path.isfile(_ring_path(conv_id)):
            return None
        ring_step, advised_fp, entries = _load_ring(conv_id)
        kept = [e for e in entries if e.get("tool") != tool_name and (t_hash == "none" or e.get("target") != t_hash)]
        if len(kept) != len(entries):
            _save_ring(conv_id, ring_step, "", kept)
        return None
    ring_step, advised_fp, entries = _load_ring(conv_id)
    eff_step = _effective_edit_step(conv_id, ring_step)
    err_sig = _normalize_err_sig(error_msg)
    fp = f"{tool_name}|{t_hash}|{err_sig}|{eff_step}"
    entries = (entries + [{"tool": tool_name, "target": t_hash, "err": err_sig, "edit_step": str(eff_step), "fp": fp}])[-MAX_RING:]
    streak = 0
    for item in reversed(entries):
        if item.get("fp") != fp:
            break
        streak += 1
    advisory: Optional[str] = None
    if streak >= STRIKE_THRESHOLD and advised_fp != fp:
        advised_fp = fp
        advisory = (
            f"[omo-native doom-loop] `{tool_name}` failed {streak} times consecutively with the same error "
            "(no intervening edit progress). Stop repeating this call; inspect the root cause, re-read target state, or change approach."
        )
        hook_state.queue_advisory(conv_id, "doom_loop", advisory)
    _save_ring(conv_id, eff_step, advised_fp, entries)
    return advisory
