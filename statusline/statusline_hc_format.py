#!/usr/bin/env python3
"""Formatting and merge helpers for live `hc` child lanes and native subagents."""
from __future__ import annotations

import os
import sys
from typing import Dict, List, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from statusline_prefs import CYAN, DIM, GREEN, MAGENTA, RED, RESET, YELLOW  # noqa: E402

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

INACTIVE_STATUSES = frozenset({"done", "completed", "failed", "blocked", "idle"})
DONE_RETAIN_SEC = 1800.0


def _short(text: str, max_len: int) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= max_len else (clean[: max(1, max_len - 1)].rstrip("-_ ") or clean[: max_len - 1]) + "…"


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


def fmt_hc_row(ln: JsonMap, spin: str, now: float, avail: int = 120) -> str:
    """Format an `hc` child-lane statusline row with exact category, exact model, status, and duration."""
    raw_st = str(ln.get("status") or "running").lower()
    st_lbl = "done" if raw_st == "completed" else raw_st
    col = GREEN if st_lbl == "done" else (RED if st_lbl in ("failed", "blocked") else (DIM if st_lbl == "idle" else YELLOW))
    icon = {"done": "✓", "failed": "✗", "blocked": "⊟", "idle": "·"}.get(st_lbl, spin)
    cat = str(ln.get("category") or "").strip()
    mdl, mach = str(ln.get("model") or ln.get("template") or "hc"), str(ln.get("machine") or "local")
    agent = f"{mdl}@{mach}" if mach and mach != "local" else mdl
    nm, act, raw_tsk = str(ln.get("name") or "").strip(), str(ln.get("activity") or "").strip(), str(ln.get("task") or "").strip()
    desc = f"{nm}: {act}" if (nm and act and nm.lower() not in act.lower()) else (act or raw_tsk or nm)
    tsk_lim = max(24, min(64, avail - 62)) if cat else max(28, min(72, avail - 46))
    tsk, lid = _short(desc, tsk_lim), _short(str(ln.get("lane_id") or ""), 14)
    if ln.get("live"):
        dur = _fmt_dur(now - float(ln.get("status_at") or ln.get("ts") or now), exact=False) if st_lbl in ("done", "failed", "blocked", "idle") else _fmt_dur(now - float(ln.get("status_at") or ln.get("started_at") or now), exact=True)
    else:
        dur = _fmt_dur((float(ln.get("completed_at") or now) if st_lbl in ("done", "failed", "blocked") else now) - float(ln.get("started_at") or now), exact=True)
    indent = "  " if int(ln.get("depth") or 1) > 1 else ""
    head = f"{indent}{col}{icon}{RESET} {tsk}" if tsk else f"{indent}{col}{icon}{RESET} {CYAN}{_short(agent, 36)}{RESET}"
    rest = [
        p for p in (
            f"{MAGENTA}{_short(cat, 26)}{RESET}" if cat else "",
            f"{CYAN}{_short(agent, 36)}{RESET}" if tsk else "",
            f"{col}{st_lbl}{RESET}",
            f"{DIM}{lid}{RESET}" if lid else "",
            f"{DIM}{dur}{RESET}",
        ) if p
    ]
    return f"{head} {DIM}·{RESET} " + f" {DIM}·{RESET} ".join(rest)


def fmt_sub_row(s: JsonMap, spin: str, avail: int = 120) -> str:
    """Format a native subagent row showing full category/subagent name and full model name."""
    st = str(s.get("status") or "running").lower()
    col, icon = (DIM, "‖") if st == "paused" else (YELLOW, spin)
    nm = _short(str(s.get("name") or "subagent"), 28)
    mdl = _short(str(s.get("model") or ""), 36) if s.get("model") else ""
    role_raw = str(s.get("role") or st)
    role_txt = _short(role_raw, max(18, min(48, avail - len(nm) - len(mdl) - 22)))
    parts = [p for p in (f"{CYAN}{mdl}{RESET}" if mdl else "", role_txt, st if s.get("role") else "") if p]
    return f"{col}{icon}{RESET} {MAGENTA}{nm}{RESET} {DIM}·{RESET} " + f" {DIM}·{RESET} ".join(parts)
