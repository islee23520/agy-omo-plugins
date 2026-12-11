#!/usr/bin/env python3
"""Perceptual 24-bit cosine-eased animation engine for Antigravity CLI statusline."""
from __future__ import annotations

import hashlib
import json
import math
import os
import time
from typing import Dict, List, Optional, Tuple, Union

ESC = "\u001b["
RESET = ESC + "0m"
DIM = ESC + "2m"
GREEN = ESC + "32m"
RED = ESC + "31m"
CYAN = ESC + "36m"
YELLOW = ESC + "33m"
MAGENTA = ESC + "35m"

ULW_FRAMES: Tuple[str, ...] = ("⚡ ultraworking\u2800\u2800\u2800", "⚡ ultraworking.\u2800\u2800", "⚡ ultraworking..\u2800", "⚡ ultraworking...")
MODE_BADGES: Dict[str, Tuple[str, str]] = {
    "ULW-PLAN": (CYAN, "◇ planning"), "PLAN": (CYAN, "◇ planning"), "GRILL-ME": (CYAN, "◇ planning"),
    "ULW-RESEARCH": (CYAN, "◎ researching"), "HYPERPLAN": (MAGENTA, "◈ hyperplan"),
    "TEAMMODE": (CYAN, "◉ team"), "TEAMWORK": (CYAN, "◉ team"), "SWARM": (CYAN, "◉ team"), "TEAM": (CYAN, "◉ team"),
    "REVIEW-WORK": (GREEN, "✓ reviewing"), "BOOST": (MAGENTA, "✦ boost"),
}

PHASE_MOD = 24
PHASE_DEBOUNCE_SEC = 0.08
RGB = Tuple[int, int, int]
JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]


def no_color() -> bool:
    """Return True when ANSI colors should be omitted."""
    return bool(os.environ.get("NO_COLOR", "").strip()) or os.environ.get("TERM", "") == "dumb"


def supports_truecolor() -> bool:
    """Return True when 24-bit ANSI SGR escapes are allowed."""
    if no_color():
        return False
    term = os.environ.get("TERM", "").strip().lower()
    return term not in ("dumb", "vt100", "vt220", "cons25")


def _lerp_rgb(lo: RGB, hi: RGB, t: float) -> RGB:
    clamped = max(0.0, min(1.0, float(t)))
    return (
        int(lo[0] + (hi[0] - lo[0]) * clamped + 0.5),
        int(lo[1] + (hi[1] - lo[1]) * clamped + 0.5),
        int(lo[2] + (hi[2] - lo[2]) * clamped + 0.5),
    )


def atomic_replace(tmp: str, dst: str) -> None:
    """Replace `dst` with `tmp`, retrying transient Windows `PermissionError` locks."""
    for attempt in range(5):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 4:
                raise
            time.sleep(0.02 * (attempt + 1))


def _atomic_write_json(path: str, payload: JsonMap) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
        atomic_replace(tmp, path)
    except OSError as exc:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                raise exc
        raise


def next_smooth_phase(
    base: str, conv_id: str, now: float, active: bool = True, anim_style: str = "smooth"
) -> int:
    """Return monotonic `0..23` phase stored alongside `anim_state.json` (zero disk write when idle/off)."""
    if not active or anim_style == "off":
        return 0
    if not conv_id:
        return int(now / PHASE_DEBOUNCE_SEC) % PHASE_MOD
    ch = hashlib.sha256(conv_id.encode("utf-8", errors="replace")).hexdigest()[:24]
    path = os.path.join(base, ch, "anim_state.json")
    doc: JsonMap = {}
    try:
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                doc = raw
    except (OSError, ValueError, TypeError):
        doc = {}
    phase = int(doc.get("phase") or 0) if isinstance(doc.get("phase"), (int, float)) else 0
    phase_ts = float(doc.get("phase_ts") or 0.0) if isinstance(doc.get("phase_ts"), (int, float)) else 0.0
    if phase_ts <= 0.0:
        next_p, next_ts, dirty = 0, now, True
    elif now < phase_ts or (now - phase_ts) >= PHASE_DEBOUNCE_SEC:
        next_p, next_ts, dirty = (phase + 1) % PHASE_MOD, now, True
    else:
        next_p, next_ts, dirty = phase % PHASE_MOD, phase_ts, False
    if dirty:
        updated = dict(doc)
        updated["phase"] = next_p
        updated["phase_ts"] = next_ts
        try:
            _atomic_write_json(path, updated)
        except OSError:
            return next_p
    return next_p


def shimmer_text(text: str, phase: int, base_rgb: RGB, peak_rgb: RGB, bold: bool = False) -> str:
    """Sweep a cosine-eased 24-bit highlight across `text` while preserving exact column width."""
    if not text or not supports_truecolor():
        return text
    vis = [idx for idx, ch in enumerate(text) if not ch.isspace()]
    if not vis:
        return text
    center = ((phase % PHASE_MOD) / float(PHASE_MOD)) * max(1.0, float(len(vis) + 3)) - 1.5
    prefix = "1;" if bold else ""
    out: List[str] = []
    pos = 0
    for ch in text:
        if ch.isspace():
            out.append(ch)
            continue
        dist = abs(pos - center)
        pos += 1
        weight = 0.5 * (1.0 + math.cos(math.pi * min(1.0, dist / 3.0)))
        r, g, b = _lerp_rgb(base_rgb, peak_rgb, weight)
        out.append(f"{ESC}{prefix}38;2;{r};{g};{b}m{ch}")
    out.append(RESET)
    return "".join(out)


def pulse_glyph(glyph: str, phase: int, lo_rgb: RGB, hi_rgb: RGB, bold: bool = False) -> str:
    """Apply smooth breathing 24-bit color to a single glyph with zero width change."""
    if not glyph or not supports_truecolor():
        return glyph
    theta = (2.0 * math.pi * (phase % PHASE_MOD)) / float(PHASE_MOD)
    weight = 0.5 * (1.0 - math.cos(theta))
    r, g, b = _lerp_rgb(lo_rgb, hi_rgb, weight)
    prefix = "1;" if bold else ""
    return f"{ESC}{prefix}38;2;{r};{g};{b}m{glyph}{RESET}"


def flow_edge(phase: int, state: str, anim_style: str = "smooth") -> str:
    """Render a constant-3-column pipeline connector (`━━▶` / `╌╌▶`) with smooth traveling pulse."""
    st = str(state or "pending").lower()
    if st in ("completed", "done"):
        return "━━▶" if no_color() else f"{GREEN}━━▶{RESET}"
    if st in ("failed", "blocked"):
        return "━✗▶" if no_color() else f"{RED}━✗▶{RESET}"
    if st not in ("running", "working", "active"):
        return "╌╌▶" if no_color() else f"{DIM}╌╌▶{RESET}"
    if anim_style == "off":
        return "━━▶" if no_color() else f"{CYAN}━━▶{RESET}"
    if anim_style == "minimal" or not supports_truecolor():
        glyph = ("━▸▶", "▸━▶", "━━▸")[phase % 3]
        return glyph if no_color() else f"{YELLOW}{glyph}{RESET}"
    pos = ((phase % PHASE_MOD) / float(PHASE_MOD)) * 3.0
    chars = ("━", "━", "▶")
    out: List[str] = []
    for i, ch in enumerate(chars):
        dist = min(abs(i - pos), abs(i - pos + 3.0), abs(i - pos - 3.0))
        weight = 0.5 * (1.0 + math.cos(math.pi * min(1.0, dist / 1.1)))
        r, g, b = _lerp_rgb((70, 145, 195), (255, 225, 110), weight)
        out.append(f"{ESC}38;2;{r};{g};{b}m{ch}")
    out.append(RESET)
    return "".join(out)


def shimmer_bar(
    filled: int, width: int, phase: int, color_rgb: RGB, peak_rgb: RGB, active: bool = False, anim_style: str = "smooth"
) -> str:
    """Render `[████░░]` progress bar with smooth cosine shimmer across filled cells when active."""
    w = max(1, int(width))
    f_cnt = max(0, min(w, int(filled)))
    e_cnt = w - f_cnt
    if no_color():
        return "[" + ("█" * f_cnt) + ("░" * e_cnt) + "]"
    if not (active and anim_style == "smooth" and supports_truecolor()) or f_cnt <= 0:
        r, g, b = color_rgb
        f_part = f"{ESC}38;2;{r};{g};{b}m{'█' * f_cnt}{RESET}" if f_cnt else ""
        e_part = f"{DIM}{'░' * e_cnt}{RESET}" if e_cnt else ""
        return f"[{f_part}{e_part}]"
    center = ((phase % PHASE_MOD) / float(PHASE_MOD)) * float(f_cnt + 2) - 1.0
    cells: List[str] = []
    for i in range(f_cnt):
        weight = 0.5 * (1.0 + math.cos(math.pi * min(1.0, abs(i - center) / 2.2)))
        r, g, b = _lerp_rgb(color_rgb, peak_rgb, weight)
        cells.append(f"{ESC}38;2;{r};{g};{b}m█")
    f_part = "".join(cells) + RESET
    e_part = f"{DIM}{'░' * e_cnt}{RESET}" if e_cnt else ""
    return f"[{f_part}{e_part}]"


def format_mode_chips(
    active_kws: List[str], now: float, has_loop: bool, is_armed: bool, has_dag: bool, has_plan: bool,
    ulw_frame: Optional[int] = None, anim_style: str = "smooth", smooth_phase: int = 0,
) -> List[str]:
    """Render `omo.dev`-native mode chips with smooth 24-bit shimmer on `⚡ ultraworking...`."""
    chips: List[str] = []
    seen_labels: set[str] = set()
    ulw_active = has_loop or is_armed or any(k in ("ULW", "ULTRAWORK", "ULW-LOOP") for k in active_kws)
    if ulw_active:
        ulw_idx = (len(ULW_FRAMES) - 1) if anim_style == "off" else ((int(ulw_frame) % len(ULW_FRAMES)) if ulw_frame is not None else (int(now * 3.125) % len(ULW_FRAMES)))
        txt = ULW_FRAMES[ulw_idx]
        if anim_style == "smooth" and not no_color():
            chips.append(shimmer_text(txt, smooth_phase, (245, 180, 45), (255, 250, 185), bold=True))
        else:
            chips.append(f"{YELLOW}{txt}{RESET}")
    if not has_loop and "GOAL" in active_kws:
        chips.append(f"{CYAN}◎ goal{RESET}")
    if not has_dag and any(k in ("MASS-ULW", "DAG") for k in active_kws):
        chips.append(f"{CYAN}◌ dag{RESET}")
    if not has_plan and "ULW-EXECUTE" in active_kws:
        chips.append(f"{CYAN}▸ executing{RESET}")
    skip = {"ULW", "ULTRAWORK", "ULW-LOOP", "GOAL", "MASS-ULW", "DAG", "ULW-EXECUTE"}
    for kw in active_kws:
        if kw not in skip:
            col, lbl = MODE_BADGES.get(kw, (CYAN, f"✦ {kw.lower()}"))
            if lbl not in seen_labels:
                seen_labels.add(lbl)
                chips.append(f"{col}{lbl}{RESET}")
    return chips
