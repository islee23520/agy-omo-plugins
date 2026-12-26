#!/usr/bin/env python3
"""Dynamic telemetry chips, fine-grain bars, focus pin, and window title helpers."""
from __future__ import annotations

import json
import math
import os
import re
import tempfile
import time
from typing import Dict, List, Mapping, Optional, Tuple, Union

import statusline_anim
import statusline_prefs
from statusline_prefs import CYAN, DIM, GREEN, MAGENTA, RED, RESET, YELLOW

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

ACTIVE_AGENT_STATES = frozenset({"working", "tool_use", "initializing", "authenticating"})
FOCUS_TTL_SEC = 21600.0
CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")


def render_fine_bar(used_pct: float, width: int = 8) -> str:
    """Render a 5-level Unicode fractional bar (`█▓▒░·`) for context usage."""
    w = max(3, int(width))
    clamped = max(0.0, min(100.0, float(used_pct)))
    raw = clamped * w / 100.0
    filled = int(math.floor(raw))
    rem = int(math.floor((raw - filled) * 100.0))
    cells: List[str] = []
    for i in range(w):
        if i < filled:
            cells.append("█")
        elif i == filled:
            cells.append("▓" if rem >= 75 else ("▒" if rem >= 50 else ("░" if rem >= 25 else "·")))
        else:
            cells.append("·")
    bar = "".join(cells)
    if statusline_prefs.no_color():
        return bar
    col = RED if clamped >= 85 else (YELLOW if clamped >= 60 else GREEN)
    return f"{col}{bar}{RESET}"


def is_active_state(data: JsonMap) -> bool:
    """Return True when official `agent_state` or confirmation state is actively running."""
    if not isinstance(data, dict):
        return False
    st = str(data.get("agent_state") or "").strip().lower()
    return st in ACTIVE_AGENT_STATES or bool(data.get("tool_confirmation_pending"))


def _state_badge(
    st: str, spin: str, anim_style: str, smooth_phase: int
) -> Optional[str]:
    sp = "▶" if anim_style == "off" else spin
    if st == "idle":
        return f"{GREEN}● READY{RESET}"
    if st == "reviewing":
        return f"{CYAN}◎ REVIEW{RESET}"
    if st == "error":
        return f"{RED}✗ ERROR{RESET}"
    if st == "working":
        txt = f"{sp} WORKING"
        return statusline_anim.shimmer_text(txt, smooth_phase, (55, 200, 235), (175, 250, 255), bold=True) if anim_style == "smooth" else f"{CYAN}{txt}{RESET}"
    if st == "tool_use":
        txt = f"{sp} TOOL"
        return statusline_anim.shimmer_text(txt, smooth_phase, (195, 95, 235), (255, 190, 255), bold=True) if anim_style == "smooth" else f"{MAGENTA}{txt}{RESET}"
    if st in ("initializing", "authenticating"):
        lbl = "INIT" if st == "initializing" else "AUTH"
        return f"{YELLOW}{sp} {lbl}{RESET}"
    return f"{CYAN}{st.upper()}{RESET}" if st else None


def _read_git_branch(cwd: str) -> str:
    cur = os.path.abspath(cwd) if cwd else ""
    for _ in range(6):
        if not cur:
            return ""
        dot_git = os.path.join(cur, ".git")
        head_p = ""
        if os.path.isdir(dot_git):
            head_p = os.path.join(dot_git, "HEAD")
        elif os.path.isfile(dot_git):
            try:
                with open(dot_git, "r", encoding="utf-8", errors="ignore") as f:
                    line = f.readline().strip()
                if line.startswith("gitdir:"):
                    gd = line[7:].strip()
                    head_p = os.path.join(gd if os.path.isabs(gd) else os.path.abspath(os.path.join(cur, gd)), "HEAD")
            except OSError:
                return ""
        if head_p and os.path.isfile(head_p):
            try:
                with open(head_p, "r", encoding="utf-8", errors="ignore") as f:
                    raw = f.read().strip()
                if raw.startswith("ref: "):
                    ref = raw[5:].strip()
                    return ref[11:] if ref.startswith("refs/heads/") else ref.rsplit("/", 1)[-1]
                return raw[:7] if raw else ""
            except OSError:
                return ""
        par = os.path.dirname(cur)
        if par == cur:
            break
        cur = par
    return ""


def render_state_chips(
    data: JsonMap, spin: str, show_state: bool = True, show_vcs: bool = False,
    anim_style: str = "smooth", smooth_phase: int = 0, show_meta: bool = False, suppress_native_meta: bool = False,
) -> List[str]:
    """Render chips strictly for official Antigravity payload fields present in `data`."""
    if not isinstance(data, dict):
        return []
    chips: List[str] = []
    if show_state:
        st_raw = data.get("agent_state")
        if isinstance(st_raw, str) and st_raw.strip():
            badge = _state_badge(st_raw.strip().lower(), spin, anim_style, smooth_phase)
            if badge:
                chips.append(badge)
        if data.get("tool_confirmation_pending") is True:
            glyph = statusline_anim.pulse_glyph("⚠", smooth_phase, (215, 70, 70), (255, 195, 95), bold=True) if anim_style == "smooth" else "⚠"
            chips.append(f"{RED}{glyph} CONFIRM{RESET}")
        pend = data.get("pending_input_count")
        if isinstance(pend, int) and not isinstance(pend, bool) and pend > 0:
            chips.append(f"{YELLOW}queued:{pend}{RESET}")
        if show_meta:
            if not suppress_native_meta:
                cm = data.get("cycle_mode")
                if isinstance(cm, str) and cm.strip():
                    chips.append(f"{CYAN}mode:{cm.strip()}{RESET}")
                vim = data.get("vim")
                if isinstance(vim, dict) and isinstance(vim.get("mode"), str) and vim["mode"].strip():
                    chips.append(f"{MAGENTA}VIM:{vim['mode'].strip()}{RESET}")
                sb = data.get("sandbox")
                if isinstance(sb, dict) and sb.get("enabled") is True:
                    chips.append(f"{GREEN}sandbox:ON{RESET}")
            if data.get("exceeds_200k_tokens") is True:
                chips.append(f"{YELLOW}>200k{RESET}")
            art = data.get("artifact_count")
            if isinstance(art, int) and not isinstance(art, bool) and art > 0:
                chips.append(f"{DIM}art:{art}{RESET}")
    if show_vcs:
        vcs = data.get("vcs")
        if isinstance(vcs, dict):
            br = str(vcs.get("branch") or "").strip()
            vtype = str(vcs.get("type") or "").strip()
            if not br and vtype.lower() == "git":
                br = _read_git_branch(str(data.get("cwd") or ""))
            lbl = br or vtype
            if lbl:
                star = f"{YELLOW}*{RESET}" if vcs.get("dirty") is True else ""
                chips.append(f"{CYAN}⎇ {lbl}{RESET}{star}")
    return chips


def prepare_state_section(
    data: JsonMap, prefs: Mapping[str, Union[str, bool, int]], spinners: Tuple[str, ...],
    smooth_phase: Optional[int] = None, spin_idx: Optional[int] = None, suppress_native_meta: bool = False,
) -> Tuple[List[str], str, Optional[int]]:
    """Advance smooth phase if active and build official state/VCS chips for `statusline.render`."""
    anim_style = str(prefs.get("anim_style") or "smooth")
    conv_id = next((str(data[k]).strip() for k in ("conversation_id", "conversationId", "session_id", "sessionId") if isinstance(data.get(k), str) and str(data[k]).strip()), "")
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
    if smooth_phase is None and is_active_state(data):
        smooth_phase, spin_idx, _ = statusline_anim.advance_all(base, conv_id, time.time(), need_phase=True, need_spin=True, anim_style=anim_style, spin_mod=len(spinners))
    spin = "▶" if anim_style == "off" else spinners[(spin_idx if spin_idx is not None else (smooth_phase or 0)) % len(spinners)]
    chips = render_state_chips(
        data, spin, show_state=bool(prefs.get("show_state", True)), show_vcs=bool(prefs.get("show_vcs", False)),
        anim_style=anim_style, smooth_phase=(smooth_phase or 0), show_meta=bool(prefs.get("show_meta", False)), suppress_native_meta=suppress_native_meta,
    )
    return chips, anim_style, smooth_phase


def load_focus(conv_id: str = "", now: Optional[float] = None) -> Optional[JsonMap]:
    """Load active pinned focus target (`dag`, `node`, `lane`, `wf`) if fresh and session-compatible."""
    path = statusline_prefs.focus_path()
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            doc = json.load(f)
    except (OSError, ValueError, TypeError):
        return None
    if not isinstance(doc, dict):
        return None
    ts_raw = doc.get("ts")
    ts = float(ts_raw) if isinstance(ts_raw, (int, float)) else 0.0
    cur_now = time.time() if now is None else float(now)
    if ts <= 0.0 or (cur_now - ts) > FOCUS_TTL_SEC:
        return None
    fcid = str(doc.get("conv_id") or "").strip()
    if fcid and conv_id and fcid != conv_id:
        return None
    return doc


def save_focus(target: str, conv_id: str = "") -> JsonMap:
    """Persist a focus target (`dag:node`, `dag`, `lane:id`, or `wf:name`) atomically."""
    raw = str(target or "").strip()
    doc: JsonMap = {"ts": time.time(), "conv_id": str(conv_id or "").strip(), "target": raw}
    if raw.startswith("lane:"):
        doc["lane"] = raw[5:].strip()
    elif raw.startswith("wf:"):
        doc["wf"] = raw[3:].strip()
    elif ":" in raw:
        dag_k, node_k = raw.split(":", 1)
        doc["dag"] = dag_k.strip()
        doc["node"] = node_k.strip()
    elif raw:
        doc["dag"] = raw
    statusline_prefs._atomic_write_json(statusline_prefs.focus_path(), doc)
    return doc


def clear_focus() -> None:
    """Clear any pinned focus file."""
    path = statusline_prefs.focus_path()
    if os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            return


def format_window_title(data: JsonMap, extra_chips: Optional[List[str]] = None) -> str:
    """Format a plain-text single-line terminal window title (zero ANSI or control chars)."""
    if not isinstance(data, dict):
        return "Antigravity"
    st = str(data.get("agent_state") or "idle").strip().lower()
    icon = {"idle": "●", "working": "⚙", "tool_use": "🔧", "reviewing": "◎", "error": "✗", "initializing": "⏳", "authenticating": "⏳"}.get(st, "●")
    if data.get("tool_confirmation_pending") is True:
        icon = "⚠"
    ws = data.get("workspace") if isinstance(data.get("workspace"), dict) else {}
    raw_dir = str(ws.get("project_dir") or ws.get("current_dir") or data.get("cwd") or "").strip()
    proj = os.path.basename(raw_dir.rstrip("/\\")) or "agy"
    title_raw = str(data.get("conversation_title") or "").strip()
    parts = [f"{icon} {proj}"]
    if title_raw:
        parts.append(title_raw[:36])
    mdl = data.get("model")
    if isinstance(mdl, dict) and str(mdl.get("display_name") or "").strip():
        parts.append(str(mdl["display_name"]).strip()[:26])
    for ch in extra_chips or ():
        plain = statusline_prefs.strip_ansi(str(ch)).strip()
        if plain:
            parts.append(plain)
    joined = " · ".join(parts)
    return CTRL_RE.sub(" ", statusline_prefs.strip_ansi(joined)).strip()[:120]
