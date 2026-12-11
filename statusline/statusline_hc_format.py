#!/usr/bin/env python3
"""Formatting and merge helpers for live `hc` child lanes and native subagents."""
from __future__ import annotations

import hashlib
import json
import os
import sys
from typing import Dict, List, Tuple, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
from statusline_prefs import CYAN, DIM, DOT_SEP, GREEN, MAGENTA, RED, RESET, YELLOW  # noqa: E402

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

INACTIVE_STATUSES = frozenset({"done", "completed", "failed", "blocked", "idle"})
DONE_RETAIN_SEC = 1800.0
SPIN_DEBOUNCE_SEC = 0.16
ULW_DEBOUNCE_SEC = 0.32


def _step_channel(val: int, last_ts: float, now: float, debounce: float, mod: int) -> Tuple[int, float, bool]:
    if last_ts <= 0.0:
        return 0, now, True
    if now < last_ts or (now - last_ts) >= debounce:
        return (val + 1) % mod, now, True
    return val % mod, last_ts, False


def next_anim_frames(
    base: str,
    conv_id: str,
    now: float,
    need_spin: bool = True,
    need_ulw: bool = False,
    spin_mod: int = 10,
    ulw_mod: int = 4,
) -> Tuple[int, int]:
    """Return monotonic sequential animation frame indices with per-channel debounce."""
    sm, um = max(1, int(spin_mod)), max(1, int(ulw_mod))
    if not (need_spin or need_ulw):
        return 0, 0
    if not conv_id:
        return int(now * 4) % sm, int(now * 3.125) % um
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
    spin = int(doc.get("spin") or 0) if isinstance(doc.get("spin"), (int, float)) else 0
    spin_ts = float(doc.get("spin_ts") or 0.0) if isinstance(doc.get("spin_ts"), (int, float)) else 0.0
    ulw = int(doc.get("ulw") or 0) if isinstance(doc.get("ulw"), (int, float)) else 0
    ulw_ts = float(doc.get("ulw_ts") or 0.0) if isinstance(doc.get("ulw_ts"), (int, float)) else 0.0
    dirty = False
    if need_spin:
        spin, spin_ts, s_chg = _step_channel(spin, spin_ts, now, SPIN_DEBOUNCE_SEC, sm)
        dirty = dirty or s_chg
    if need_ulw:
        ulw, ulw_ts, u_chg = _step_channel(ulw, ulw_ts, now, ULW_DEBOUNCE_SEC, um)
        dirty = dirty or u_chg
    if dirty:
        try:
            statusline_prefs._atomic_write_json(path, {"spin": spin, "spin_ts": spin_ts, "ulw": ulw, "ulw_ts": ulw_ts})
        except OSError:
            return spin % sm, ulw % um
    return spin % sm, ulw % um


def vis_short(text: str, max_cols: int) -> str:
    """Truncate plain text to `max_cols` terminal display columns."""
    clean = " ".join(str(text or "").split())
    limit = max(2, int(max_cols))
    if statusline_prefs.vis_width(clean) <= limit:
        return clean
    out: List[str] = []
    vis = 0
    for ch in clean:
        cw = statusline_prefs._char_width(ch)
        if vis + cw > limit - 1:
            break
        out.append(ch)
        vis += cw
    raw = "".join(out)
    return (raw.rstrip("-_ .…") or raw) + "…"


_short = vis_short


def wrap_text_row(prefix: str, text: str, avail: int, cont_indent: str = "  ", max_lines: int = 2) -> List[str]:
    """Wrap plain `text` onto at most `max_lines` lines within `avail` display columns."""
    clean = " ".join(str(text or "").split())
    limit = max(20, int(avail))
    if not clean:
        return [statusline_prefs.vis_trunc(prefix.rstrip(), limit)] if prefix.strip() else []
    if statusline_prefs.vis_width(prefix) + statusline_prefs.vis_width(clean) <= limit:
        return [prefix + clean]
    lines: List[str] = []
    rem = clean
    for line_idx in range(max(1, max_lines)):
        cur_pre = prefix if line_idx == 0 else cont_indent
        cap = max(6, limit - statusline_prefs.vis_width(cur_pre))
        if statusline_prefs.vis_width(rem) <= cap:
            lines.append(cur_pre + rem)
            rem = ""
            break
        if line_idx == max(1, max_lines) - 1:
            lines.append(cur_pre + vis_short(rem, cap))
            rem = ""
            break
        vis, last_fit, last_sp, sp_vis = 0, 0, -1, 0
        for idx, ch in enumerate(rem):
            cw = statusline_prefs._char_width(ch)
            if vis + cw > cap:
                break
            if ch == " ":
                last_sp, sp_vis = idx, vis
            vis += cw
            last_fit = idx + 1
        if last_sp > 0 and sp_vis >= cap // 2:
            chunk, rem = rem[:last_sp].rstrip(), rem[last_sp:].lstrip()
        else:
            raw_chunk = rem[: max(1, last_fit)]
            chunk = raw_chunk.rstrip() or raw_chunk
            rem = rem[len(chunk) :].lstrip()
        lines.append(cur_pre + chunk)
        if not rem:
            break
    return lines


def pack_row_parts(head: str, parts: List[str], avail: int, cont_indent: str = "  ", sep: str = DOT_SEP) -> List[str]:
    """Pack `head` and metadata `parts` across lines without clipping at narrow widths."""
    items = [p for p in parts if p]
    limit = max(20, int(avail))
    if not items:
        return [statusline_prefs.vis_trunc(head, limit)]
    full = head + sep + sep.join(items)
    if statusline_prefs.vis_width(full) <= limit:
        return [full]
    lines: List[str] = []
    cur = statusline_prefs.vis_trunc(head, limit)
    c_cap = max(12, limit - statusline_prefs.vis_width(cont_indent))
    for item in items:
        cand = cur + sep + item
        if statusline_prefs.vis_width(cand) <= limit:
            cur = cand
        else:
            lines.append(cur)
            cur = cont_indent + statusline_prefs.vis_trunc(item, c_cap)
    lines.append(cur)
    return lines


def _fmt_dur(sec: float, exact: bool = False) -> str:
    s = max(0, int(sec))
    return (f"{s}s" if s < 60 else f"{s // 60}m {s % 60}s") if exact else ((f"{s}s" if s < 60 else f"{s // 60}m") if s < 3600 else (f"{s // 3600}h" if s < 86400 else f"{s // 86400}d"))


def _lane_key(ln: JsonMap) -> str:
    lid, mach = str(ln.get("lane_id") or "").strip(), str(ln.get("machine") or "local").strip()
    return lid if ("/" in lid or not mach or mach == "local") else f"{mach}/{lid}"


def merge_hc_lanes(file_lanes: List[JsonMap], live_lanes: List[JsonMap], now: float) -> List[JsonMap]:
    """Merge `_hc_lanes.json` records with live `hc` children, preserving exact category & model."""
    merged: Dict[str, JsonMap] = {_lane_key(ln): dict(ln) for ln in file_lanes if isinstance(ln, dict) and ln.get("lane_id")}
    for lv in live_lanes:
        if not isinstance(lv, dict) or not lv.get("lane_id"):
            continue
        st, sat = str(lv.get("status") or "idle").lower(), float(lv.get("status_at") or lv.get("ts") or 0.0)
        if st in ("done", "completed", "idle") and sat > 0.0 and (now - sat) > DONE_RETAIN_SEC:
            continue
        k = _lane_key(lv)
        prev = merged.get(k) or {}
        entry = dict(prev)
        entry.update({fld: lv[fld] for fld in ("lane_id", "name", "template", "model", "machine", "status", "activity", "cwd", "status_at", "ts", "depth", "live") if lv.get(fld) not in (None, "")})
        cat = str(lv.get("category") or prev.get("category") or "").strip()
        if cat:
            entry["category"] = cat
        entry["task"] = str(lv.get("activity") or prev.get("task") or lv.get("name") or "")
        entry["started_at"] = min(float(prev.get("started_at") or now), float(lv.get("started_at") or now)) if prev.get("started_at") else float(lv.get("started_at") or now)
        merged[k] = entry
    rank = lambda v: 0 if str(v.get("status") or "").lower() not in INACTIVE_STATUSES else (1 if str(v.get("status") or "").lower() in ("failed", "blocked") else 2)
    return sorted(merged.values(), key=lambda v: (rank(v), int(v.get("depth") or 1), -float(v.get("status_at") or v.get("ts") or 0.0)))


def fmt_hc_row_lines(ln: JsonMap, spin: str, now: float, avail: int = 120) -> List[str]:
    """Format an `hc` child-lane entry into width-aware lines preserving category, model, and status."""
    raw_st = str(ln.get("status") or "running").lower()
    st_lbl = "done" if raw_st == "completed" else raw_st
    col = GREEN if st_lbl == "done" else (RED if st_lbl in ("failed", "blocked") else (DIM if st_lbl == "idle" else YELLOW))
    icon = {"done": "✓", "failed": "✗", "blocked": "⊟", "idle": "·"}.get(st_lbl, spin)
    cat = str(ln.get("category") or "").strip()
    mdl, mach = str(ln.get("model") or ln.get("template") or "hc"), str(ln.get("machine") or "local")
    agent = f"{mdl}@{mach}" if mach and mach != "local" else mdl
    nm, act, raw_tsk = str(ln.get("name") or "").strip(), str(ln.get("activity") or "").strip(), str(ln.get("task") or "").strip()
    desc = f"{nm}: {act}" if (nm and act and nm.lower() not in act.lower()) else (act or raw_tsk or nm)
    if ln.get("live"):
        dur = _fmt_dur(now - float(ln.get("status_at") or ln.get("ts") or now), exact=False) if st_lbl in ("done", "failed", "blocked", "idle") else _fmt_dur(now - float(ln.get("status_at") or ln.get("started_at") or now), exact=True)
    else:
        dur = _fmt_dur((float(ln.get("completed_at") or now) if st_lbl in ("done", "failed", "blocked") else now) - float(ln.get("started_at") or now), exact=True)
    limit = max(20, int(avail))
    indent = "  " if int(ln.get("depth") or 1) > 1 else ""
    cont = indent + "  "
    c_lim = max(12, limit - statusline_prefs.vis_width(cont))
    lid = vis_short(str(ln.get("lane_id") or ""), min(24, c_lim))
    rest = [
        p for p in (
            f"{MAGENTA}{vis_short(cat, min(26, c_lim))}{RESET}" if cat else "",
            f"{CYAN}{vis_short(agent, min(36, c_lim))}{RESET}" if desc else "",
            f"{col}{st_lbl}{RESET}",
            f"{DIM}{lid}{RESET}" if lid else "",
            f"{DIM}{dur}{RESET}",
        ) if p
    ]
    if desc:
        lead = f"{indent}{col}{icon}{RESET} "
        rest_w = statusline_prefs.vis_width(DOT_SEP + DOT_SEP.join(rest)) if rest else 0
        if statusline_prefs.vis_width(lead) + statusline_prefs.vis_width(desc) + rest_w <= limit:
            return [f"{lead}{desc}{DOT_SEP}" + DOT_SEP.join(rest)] if rest else [f"{lead}{desc}"]
        head_lines = wrap_text_row(lead, vis_short(desc, max(32, c_lim * 2)), limit, cont_indent=cont, max_lines=2)
        packed = pack_row_parts(head_lines[-1], rest, limit, cont_indent=cont)
        return [*head_lines[:-1], *packed]
    head = f"{indent}{col}{icon}{RESET} {CYAN}{vis_short(agent, min(36, max(12, limit - statusline_prefs.vis_width(indent) - 2)))}{RESET}"
    return pack_row_parts(head, rest, limit, cont_indent=cont)


def fmt_hc_row(ln: JsonMap, spin: str, now: float, avail: int = 120) -> str:
    """Format an `hc` child-lane statusline row with exact category, exact model, status, and duration."""
    return "\n".join(fmt_hc_row_lines(ln, spin, now, avail))


def fmt_sub_row_lines(s: JsonMap, spin: str, avail: int = 120) -> List[str]:
    """Format a native subagent entry into width-aware lines preserving model, role, and status."""
    st = str(s.get("status") or "running").lower()
    col, icon = (DIM, "‖") if st == "paused" else (YELLOW, spin)
    limit = max(20, int(avail))
    c_lim = max(12, limit - 2)
    nm = vis_short(str(s.get("name") or "subagent"), min(28, c_lim))
    mdl = vis_short(str(s.get("model") or ""), min(36, c_lim)) if s.get("model") else ""
    role_raw = str(s.get("role") or st)
    role_txt = vis_short(role_raw, min(56, c_lim))
    head = f"{col}{icon}{RESET} {MAGENTA}{nm}{RESET}"
    parts = [p for p in (f"{CYAN}{mdl}{RESET}" if mdl else "", role_txt, st if s.get("role") else "") if p]
    return pack_row_parts(head, parts, limit, cont_indent="  ")


def fmt_sub_row(s: JsonMap, spin: str, avail: int = 120) -> str:
    """Format a native subagent row showing full category/subagent name and full model name."""
    return "\n".join(fmt_sub_row_lines(s, spin, avail))
