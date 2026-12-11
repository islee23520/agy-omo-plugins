#!/usr/bin/env python3
"""Preferences store, display-width packer, and quota bar renderer for statusline."""
from __future__ import annotations

import json
import os
import re
import sys
import time
import unicodedata
from typing import Dict, List, Mapping, Optional, Tuple, Union

ESC = "\u001b["
RESET, DIM, GREEN, YELLOW, RED, CYAN, MAGENTA = ESC + "0m", ESC + "2m", ESC + "32m", ESC + "33m", ESC + "31m", ESC + "36m", ESC + "35m"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
PIPE_SEP, DOT_SEP = f" {DIM}│{RESET} ", f" {DIM}·{RESET} "

ULW_FRAMES: Tuple[str, ...] = ("⚡ ultraworking\u2800\u2800\u2800", "⚡ ultraworking.\u2800\u2800", "⚡ ultraworking..\u2800", "⚡ ultraworking...")
MODE_BADGES: Dict[str, Tuple[str, str]] = {
    "ULW-PLAN": (CYAN, "◇ planning"), "PLAN": (CYAN, "◇ planning"), "GRILL-ME": (CYAN, "◇ planning"),
    "ULW-RESEARCH": (CYAN, "◎ researching"), "HYPERPLAN": (MAGENTA, "◈ hyperplan"),
    "TEAMMODE": (CYAN, "◉ team"), "TEAMWORK": (CYAN, "◉ team"), "SWARM": (CYAN, "◉ team"), "TEAM": (CYAN, "◉ team"),
    "REVIEW-WORK": (GREEN, "✓ reviewing"), "BOOST": (MAGENTA, "✦ boost"),
}

VALID_MODES: Tuple[str, ...] = ("bars", "compact", "detail", "off")
CYCLE_MODES: Tuple[str, ...] = ("bars", "detail", "compact", "off")
VALID_WINDOWS: Tuple[str, ...] = ("weekly", "all", "5h")
CYCLE_WINDOWS: Tuple[str, ...] = ("weekly", "all", "5h")
BOOL_PREF_KEYS: Tuple[str, ...] = (
    "show_gemini", "show_3p", "show_codex", "show_claude", "show_other_agents", "show_agents",
    "show_copilot", "show_gemini_cli", "show_cursor", "show_opencode", "show_amp",
    "show_cost", "show_reset", "show_ctx", "show_tok", "show_omo", "show_mem",
)
TOGGLE_KEYS: Tuple[str, ...] = (
    "quota", "window", "gemini", "3p", "codex", "claude", "other", "agents",
    "copilot", "gcli", "cursor", "opencode", "amp", "cost", "reset", "omo", "mem", "ctx", "tok",
)
PREF_ALIASES: Dict[str, str] = {
    "other": "show_other_agents", "other_agents": "show_other_agents", "other-agents": "show_other_agents",
    "gcli": "show_gemini_cli", "gemini-cli": "show_gemini_cli", "cursor-agent": "show_cursor",
}

PrefVal = Union[str, bool, int]
PrefsMap = Dict[str, PrefVal]
Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

DEFAULTS: PrefsMap = {
    "quota_mode": "bars", "quota_window": "weekly", "bar_width": 0,
    "show_gemini": True, "show_3p": True, "show_codex": True, "show_claude": True,
    "show_other_agents": True, "show_agents": True,
    "show_copilot": True, "show_gemini_cli": True, "show_cursor": True, "show_opencode": True, "show_amp": True,
    "show_cost": True, "show_reset": True, "show_ctx": False, "show_tok": False, "show_omo": True, "show_mem": True,
}


def resolve_bool_field(key: str) -> str:
    """Resolve a short toggle/setting name or alias to its canonical `show_*` key."""
    k = key.strip().lower()
    if k in PREF_ALIASES:
        return PREF_ALIASES[k]
    return k if k in BOOL_PREF_KEYS else (f"show_{k}" if f"show_{k}" in BOOL_PREF_KEYS else "")


def no_color() -> bool:
    """Return True when ANSI colors should be omitted."""
    return bool(os.environ.get("NO_COLOR", "").strip()) or os.environ.get("TERM", "") == "dumb"


def strip_ansi(text: str) -> str:
    """Remove ANSI SGR escape sequences from text."""
    return ANSI_RE.sub("", text)


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def vis_width(text: str) -> int:
    """Measure terminal display columns, treating wide CJK chars as 2 columns."""
    return sum(_char_width(ch) for ch in strip_ansi(text))


def vis_trunc(text: str, max_cols: int) -> str:
    """Truncate ANSI-styled text to `max_cols` display columns without breaking escapes."""
    limit = max(8, int(max_cols))
    if vis_width(text) <= limit:
        return text
    out: List[str] = []
    vis, i, n = 0, 0, len(text)
    while i < n:
        m = ANSI_RE.match(text, i) if text[i] == "\x1b" else None
        if m:
            out.append(m.group(0))
            i = m.end()
            continue
        cw = _char_width(text[i])
        if vis + cw > limit - 1:
            break
        out.append(text[i])
        vis += cw
        i += 1
    out.append("…" + (RESET if "\x1b[" in "".join(out) else ""))
    return "".join(out)


def bar_width_for(mode: str, avail: int, override: int = 0) -> int:
    """Choose visual quota bar width dynamically for the active mode and terminal width."""
    if mode in ("bars", "detail") and override > 0:
        return max(1, min(12, int(override)))
    if mode == "bars":
        return 5 if avail >= 92 else (4 if avail >= 74 else (3 if avail >= 52 else 0))
    if mode == "detail":
        return 8 if avail >= 92 else (6 if avail >= 68 else (4 if avail >= 48 else 3))
    return 0


def render_bar(rem_pct: int, width: int = 5) -> str:
    """Render a compact remaining-quota bar (`████░`) colored by remaining percentage."""
    if width <= 0:
        return ""
    clamped = max(0, min(100, int(rem_pct)))
    filled = max(0, min(width, int(round(clamped * width / 100.0))))
    f_str, e_str = "█" * filled, "░" * (width - filled)
    if no_color():
        return f_str + e_str
    col = RED if clamped < 20 else (YELLOW if clamped < 50 else GREEN)
    return (f"{col}{f_str}{RESET}" if f_str else "") + (f"{DIM}{e_str}{RESET}" if e_str else "")


def format_mode_chips(
    active_kws: List[str], now: float, has_loop: bool, is_armed: bool, has_dag: bool, has_plan: bool, ulw_frame: Optional[int] = None
) -> List[str]:
    """Render `omo.dev`-native mode chips (`⚡ ultraworking...`, `◇ planning`, `◎ goal`, `◌ dag`, etc.)."""
    chips: List[str] = []
    seen_labels: set[str] = set()
    ulw_active = has_loop or is_armed or any(k in ("ULW", "ULTRAWORK", "ULW-LOOP") for k in active_kws)
    if ulw_active:
        ulw_idx = (int(ulw_frame) % len(ULW_FRAMES)) if ulw_frame is not None else (int(now * 3.125) % len(ULW_FRAMES))
        chips.append(f"{YELLOW}{ULW_FRAMES[ulw_idx]}{RESET}")
    if not has_loop and "GOAL" in active_kws:
        chips.append(f"{CYAN}◎ goal{RESET}")
    if not has_dag and any(k in ("MASS-ULW", "DAG") for k in active_kws):
        chips.append(f"{CYAN}◌ dag{RESET}")
    if not has_plan and "ULW-EXECUTE" in active_kws:
        chips.append(f"{CYAN}▸ executing{RESET}")
    skip = {"ULW", "ULTRAWORK", "ULW-LOOP", "GOAL", "MASS-ULW", "DAG", "ULW-EXECUTE"}
    for kw in active_kws:
        if kw in skip:
            continue
        col, lbl = MODE_BADGES.get(kw, (CYAN, f"✦ {kw.lower()}"))
        if lbl not in seen_labels:
            seen_labels.add(lbl)
            chips.append(f"{col}{lbl}{RESET}")
    return chips


def pack_sections(sections: List[Tuple[List[str], str]], avail: int) -> List[str]:
    """Pack section chip groups onto lines within `avail` columns, wrapping cleanly at separators."""
    limit = max(20, int(avail))
    lines: List[str] = []
    cur = ""
    prev_sec: Optional[int] = None
    for sec_idx, (items, inner_sep) in enumerate(sections):
        for item in items:
            if not item:
                continue
            if not cur:
                cur = vis_trunc(item, limit)
                prev_sec = sec_idx
                continue
            sep = inner_sep if prev_sec == sec_idx else PIPE_SEP
            cand = cur + sep + item
            if vis_width(cand) <= limit:
                cur = cand
                prev_sec = sec_idx
            else:
                lines.append(cur)
                cur = vis_trunc(item, limit)
                prev_sec = sec_idx
    if cur:
        lines.append(cur)
    return lines


def prefs_path() -> str:
    """Return path to `statusline-prefs.json`."""
    override = os.environ.get("OMO_STATUSLINE_PREFS_PATH", "").strip()
    return override or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "statusline-prefs.json")


def snapshot_path() -> str:
    """Return path to `statusline-last.json` used for live preview."""
    override = os.environ.get("OMO_STATUSLINE_SNAPSHOT_PATH", "").strip()
    return override or os.path.join(os.path.dirname(prefs_path()), "statusline-last.json")


def _atomic_write_json(path: str, payload: Mapping[str, JsonVal]) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dict(payload), f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _normalize_prefs(raw: Optional[Mapping[str, JsonVal]]) -> PrefsMap:
    out: PrefsMap = dict(DEFAULTS)
    if not isinstance(raw, Mapping):
        return out
    qm = str(raw.get("quota_mode") or "").strip().lower()
    if qm in VALID_MODES:
        out["quota_mode"] = qm
    qw = str(raw.get("quota_window") or "").strip().lower()
    if qw in VALID_WINDOWS:
        out["quota_window"] = qw
    bw = raw.get("bar_width")
    if isinstance(bw, int) and not isinstance(bw, bool):
        out["bar_width"] = max(0, min(12, bw))
    elif isinstance(bw, str) and bw.strip().lower() == "auto":
        out["bar_width"] = 0
    for k in BOOL_PREF_KEYS:
        val = raw.get(k)
        if isinstance(val, bool):
            out[k] = val
    return out


def load_prefs() -> PrefsMap:
    """Load statusline display preferences, falling back cleanly to `DEFAULTS`."""
    path = prefs_path()
    if not os.path.isfile(path):
        return dict(DEFAULTS)
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        return _normalize_prefs(obj if isinstance(obj, dict) else None)
    except (OSError, ValueError, TypeError):
        return dict(DEFAULTS)


def save_prefs(prefs: Mapping[str, JsonVal]) -> PrefsMap:
    """Validate and atomically persist statusline display preferences."""
    clean = _normalize_prefs(prefs)
    _atomic_write_json(prefs_path(), clean)
    return clean


def maybe_save_snapshot(data: Mapping[str, JsonVal]) -> None:
    """Persist a throttled non-secret quota snapshot for live `agy-omo sl` previews."""
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not os.environ.get("OMO_STATUSLINE_SNAPSHOT_PATH", "").strip():
        return
    q = data.get("quota")
    if not isinstance(q, dict) or not q:
        return
    sp = snapshot_path()
    now = time.time()
    try:
        if os.path.isfile(sp) and (now - os.path.getmtime(sp)) < 15.0:
            return
        cw = data.get("context_window")
        snap: JsonMap = {"ts": now, "quota": q}
        if isinstance(cw, dict):
            snap["context_window"] = {k: cw[k] for k in ("used_percentage", "context_window_size", "total_input_tokens", "total_output_tokens") if k in cw}
        _atomic_write_json(sp, snap)
    except OSError:
        return


def apply_action(action: str, value: str = "") -> Tuple[bool, PrefsMap, str]:
    """Apply a `mode`, `window`, `toggle`, `set`, `reset`, or `show` control action to saved prefs."""
    d = os.path.dirname(os.path.abspath(__file__))
    if d not in sys.path:
        sys.path.insert(0, d)
    import statusline_ctl  # noqa: PLC0415

    return statusline_ctl.apply_action(action, value)
