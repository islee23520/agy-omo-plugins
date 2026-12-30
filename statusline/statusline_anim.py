#!/usr/bin/env python3
"""Perceptual 24-bit cosine-eased animation engine for Antigravity CLI statusline."""
from __future__ import annotations

import hashlib, json, math, os, sys, time  # noqa: E401
from typing import Dict, List, Optional, Tuple, Union


def surface_base() -> str:
    """Resolve `omo-native-surface` temp dir without importing `tempfile` on the hot path."""
    b = os.environ.get("OMO_SURFACE_BASE", "").strip()
    if b:
        return b
    tdir = next((os.environ.get(k, "").strip() for k in ("TMPDIR", "TEMP", "TMP") if os.environ.get(k, "").strip()), "")
    if not tdir:
        import tempfile  # noqa: PLC0415
        tdir = tempfile.gettempdir()
    return os.path.join(tdir, "omo-native-surface")


def silence_broken_stdout() -> None:
    """Redirect a broken non-TTY stdout fd to devnull without importing log redactors."""
    try:
        fd = sys.stdout.fileno()
        if isinstance(fd, int) and fd >= 0 and not os.isatty(fd):
            dn = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(dn, fd)
            finally:
                os.close(dn)
    except (AttributeError, OSError, ValueError):
        return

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
    "ULW-RESEARCH": (CYAN, "◎ researching"), "ULW-CHEAT": (MAGENTA, "★ ulw-cheat"), "HYPERPLAN": (MAGENTA, "◈ hyperplan"),
    "TEAMMODE": (CYAN, "◉ team"), "TEAMWORK": (CYAN, "◉ team"), "SWARM": (CYAN, "◉ team"), "TEAM": (CYAN, "◉ team"),
    "REVIEW-WORK": (GREEN, "✓ reviewing"), "BOOST": (MAGENTA, "✦ boost"),
}

PHASE_MOD = 8
PHASE_DEBOUNCE_SEC = 0.06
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


def atomic_replace(tmp: str, dst: str, retries: int = 6) -> None:
    """Replace `dst` with `tmp`, retrying transient Windows `WinError 5/32` locks."""
    tries = max(1, int(retries))
    for attempt in range(tries):
        try:
            os.replace(tmp, dst)
            return
        except OSError as exc:
            if os.name != "nt" or not (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32)) or attempt >= tries - 1:
                raise
            time.sleep(0.015 * (attempt + 1))


def _atomic_write_json(path: str, payload: JsonMap, retries: int = 6) -> None:
    import tempfile  # noqa: PLC0415
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=parent)
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
        atomic_replace(tmp, path, retries=retries)
        replaced = True
    finally:
        if not replaced and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                _ = tmp


def advance_all(
    base: str, conv_id: str, now: float, need_phase: bool = False, need_spin: bool = False, need_ulw: bool = False,
    anim_style: str = "smooth", spin_mod: int = 4, ulw_mod: int = 4, spin_debounce: float = 0.06, ulw_debounce: float = 0.10,
) -> Tuple[int, int, int]:
    """Advance active animation channels (`phase`, `spin`, `ulw`) in a single `anim_state.json` write."""
    sm, um = max(1, int(spin_mod)), max(1, int(ulw_mod))
    use_phase = need_phase and anim_style != "off"
    if not (use_phase or need_spin or need_ulw):
        return 0, 0, 0
    if not conv_id or (os.name == "nt" and not os.environ.get("PYTEST_CURRENT_TEST", "").strip()):
        return (int(now / PHASE_DEBOUNCE_SEC) % PHASE_MOD if use_phase else 0), (int(now / spin_debounce) % sm if need_spin else 0), (int(now / ulw_debounce) % um if need_ulw else 0)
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

    def _step(vk: str, tk: str, mod: int, deb: float, active: bool) -> Tuple[int, float, bool]:
        v = int(doc.get(vk) or 0) if isinstance(doc.get(vk), (int, float)) else 0
        ts = float(doc.get(tk) or 0.0) if isinstance(doc.get(tk), (int, float)) else 0.0
        if not active:
            return v % mod, ts, False
        if ts <= 0.0:
            return 0, now, True
        if now < ts or (now - ts) >= deb:
            return (v + 1) % mod, now, True
        return v % mod, ts, False

    ph, ph_ts, d_ph = _step("phase", "phase_ts", PHASE_MOD, PHASE_DEBOUNCE_SEC, use_phase)
    sp, sp_ts, d_sp = _step("spin", "spin_ts", sm, spin_debounce, need_spin)
    uw, uw_ts, d_uw = _step("ulw", "ulw_ts", um, ulw_debounce, need_ulw)
    if d_ph or d_sp or d_uw:
        updated = dict(doc)
        if d_ph:
            updated.update({"phase": ph, "phase_ts": ph_ts})
        if d_sp:
            updated.update({"spin": sp, "spin_ts": sp_ts})
        if d_uw:
            updated.update({"ulw": uw, "ulw_ts": uw_ts})
        try:
            _atomic_write_json(path, updated, retries=1)
        except OSError:
            return ph, sp, uw
    return ph, sp, uw


def next_smooth_phase(
    base: str, conv_id: str, now: float, active: bool = True, anim_style: str = "smooth"
) -> int:
    """Return monotonic `0..23` phase stored alongside `anim_state.json` (zero disk write when idle/off)."""
    return advance_all(base, conv_id, now, need_phase=active, anim_style=anim_style)[0]


def shimmer_text(text: str, phase: int, base_rgb: RGB, peak_rgb: RGB, bold: bool = False) -> str:
    """Sweep a cosine-eased 24-bit highlight across `text` while preserving exact column width."""
    if not text or not supports_truecolor():
        return text
    vis = [idx for idx, ch in enumerate(text) if not ch.isspace()]
    if not vis:
        return text
    center = ((phase % PHASE_MOD) / float(PHASE_MOD)) * max(1.0, float(len(vis) + 4)) - 2.0
    prefix = "1;" if bold else ""
    out: List[str] = []
    pos = 0
    for ch in text:
        if ch.isspace():
            out.append(ch)
            continue
        dist = abs(pos - center)
        pos += 1
        weight = 0.5 * (1.0 + math.cos(math.pi * min(1.0, dist / 4.2)))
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
        weight = 0.5 * (1.0 + math.cos(math.pi * min(1.0, abs(i - center) / 2.8)))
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
