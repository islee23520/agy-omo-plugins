#!/usr/bin/env python3
"""Preferences store, display-width packer, and quota bar renderer for statusline."""
from __future__ import annotations

import json
import os
import re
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
TOGGLE_KEYS: Tuple[str, ...] = ("quota", "agents", "omo", "mem", "ctx", "tok")

PrefVal = Union[str, bool]
PrefsMap = Dict[str, PrefVal]
Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

DEFAULTS: PrefsMap = {
    "quota_mode": "bars",
    "show_ctx": False,
    "show_tok": False,
    "show_agents": True,
    "show_omo": True,
    "show_mem": True,
}


def no_color() -> bool:
    """Return True when ANSI colors should be omitted."""
    return bool(os.environ.get("NO_COLOR", "").strip()) or os.environ.get("TERM", "") == "dumb"


def strip_ansi(text: str) -> str:
    """Remove ANSI SGR escape sequences from text."""
    return ANSI_RE.sub("", text)


def _char_width(ch: str) -> int:
    if unicodedata.combining(ch):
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


def bar_width_for(mode: str, avail: int) -> int:
    """Choose visual quota bar width dynamically for the active mode and terminal width."""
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


def format_mode_chips(active_kws: List[str], now: float, has_loop: bool, is_armed: bool, has_dag: bool, has_plan: bool) -> List[str]:
    """Render `omo.dev`-native mode chips (`⚡ ultraworking...`, `◇ planning`, `◎ goal`, `◌ dag`, etc.)."""
    chips: List[str] = []
    seen_labels: set[str] = set()
    ulw_active = has_loop or is_armed or any(k in ("ULW", "ULTRAWORK", "ULW-LOOP") for k in active_kws)
    if ulw_active:
        chips.append(f"{YELLOW}{ULW_FRAMES[int(now * 3.125) % 4]}{RESET}")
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
    for k in ("show_ctx", "show_tok", "show_agents", "show_omo", "show_mem"):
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
    """Apply a `mode`, `toggle`, `reset`, or `show` control action to saved prefs."""
    act = (action or "show").strip().lower()
    prefs = load_prefs()
    if act == "show":
        return True, prefs, "ok"
    if act == "reset":
        return True, save_prefs(DEFAULTS), "reset to defaults"
    if act == "mode":
        val = value.strip().lower()
        if val not in VALID_MODES:
            return False, prefs, f"invalid mode {value!r}; expected one of: {', '.join(VALID_MODES)}"
        prefs["quota_mode"] = val
        return True, save_prefs(prefs), f"quota_mode={val}"
    if act == "toggle":
        key = value.strip().lower()
        if key == "quota":
            nxt = "bars" if prefs.get("quota_mode") == "off" else "off"
            prefs["quota_mode"] = nxt
            return True, save_prefs(prefs), f"quota_mode={nxt}"
        if key in ("agents", "omo", "mem", "ctx", "tok"):
            field = f"show_{key}"
            prefs[field] = not bool(prefs.get(field, True))
            saved = save_prefs(prefs)
            return True, saved, f"{field}={saved[field]}"
        return False, prefs, f"invalid toggle {value!r}; expected one of: {', '.join(TOGGLE_KEYS)}"
    return False, prefs, f"unknown action {action!r}"
