#!/usr/bin/env python3
"""Width-adaptive DAG & Dynamic Workflow pipeline graph renderer."""
from __future__ import annotations

import datetime
import os
from typing import Dict, List, Optional, Tuple, Union

import statusline_anim
import statusline_hc_format
import statusline_prefs
from statusline_prefs import CYAN, DIM, GREEN, MAGENTA, RED, RESET, YELLOW

ADE: Dict[str, str] = {
    "running": "▶", "pending": "◌", "scheduled": "◔", "blocked": "⊟",
    "completed": "✓", "failed": "✗", "skipped": "⊘", "cancelled": "⊘", "paused": "⏸",
}
NODE_PRIO: Dict[str, int] = {
    "running": 0, "pending": 1, "scheduled": 1, "blocked": 1, "paused": 1,
    "failed": 2, "completed": 3, "skipped": 4, "cancelled": 4,
}
JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]
DagTuple = Tuple[str, str, List[Tuple[str, JsonMap]], int, int, int, str]


def _iso_ts(raw: object) -> Optional[float]:  # noqa: OBJECT_OK
    try:
        dt = datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00")) if isinstance(raw, str) and raw.strip() else None
        return (dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt).timestamp() if dt else None
    except ValueError:
        return None


def _fmt_dur(sec: float, exact: bool = False) -> str:
    return statusline_hc_format._fmt_dur(sec, exact=exact)


def _short(text: str, max_len: int) -> str:
    return statusline_hc_format.vis_short(text, max_len)


def _node_deps(v: JsonMap) -> List[str]:
    raw = v.get("deps")
    return [str(d).strip() for d in raw if str(d).strip()] if isinstance(raw, list) else []


def compute_waves(vals: List[Tuple[str, JsonMap]]) -> List[Tuple[int, List[Tuple[str, JsonMap]]]]:
    """Group DAG nodes into topological waves from explicit `wave` or `deps` with cycle guard."""
    if not vals:
        return []
    if any(isinstance(v.get("wave"), int) for _, v in vals):
        buckets: Dict[int, List[Tuple[str, JsonMap]]] = {}
        for nid, v in vals:
            w = int(v["wave"]) if isinstance(v.get("wave"), int) else 1
            buckets.setdefault(w, []).append((nid, v))
        return [(w, sorted(buckets[w], key=lambda kv: (NODE_PRIO.get(str(kv[1].get("status") or "pending"), 1), kv[0]))) for w in sorted(buckets)]
    nmap = {nid: v for nid, v in vals}
    memo: Dict[str, int] = {}
    visiting: set[str] = set()

    def depth(nid: str) -> int:
        if nid in memo:
            return memo[nid]
        if nid in visiting or nid not in nmap:
            return 1
        visiting.add(nid)
        deps = [d for d in _node_deps(nmap[nid]) if d in nmap and d != nid]
        w = (1 + max(depth(d) for d in deps)) if deps else 1
        visiting.discard(nid)
        memo[nid] = w
        return w

    buckets = {}
    for nid, v in vals:
        buckets.setdefault(depth(nid), []).append((nid, v))
    return [(w, sorted(buckets[w], key=lambda kv: (NODE_PRIO.get(str(kv[1].get("status") or "pending"), 1), kv[0]))) for w in sorted(buckets)]


def render_progress_bar(
    done: int, total: int, width: int = 6, phase: int = 0, active: bool = False, anim_style: str = "smooth", fail_c: int = 0
) -> str:
    """Render compact `[████░░]` pipeline progress bar."""
    tot = max(1, int(total))
    filled = max(0, min(width, int(round(max(0, done) * width / float(tot)))))
    col = (225, 85, 85) if (fail_c > 0 and not active) else ((240, 190, 65) if active else (85, 215, 130))
    peak = (255, 175, 175) if (fail_c > 0 and not active) else ((255, 248, 185) if active else (165, 255, 200))
    return statusline_anim.shimmer_bar(filled, width, phase, col, peak, active=active, anim_style=anim_style)


def _node_glyph(st: str, spin: str, phase: int, anim_style: str, use_spin: bool = False) -> str:
    if st == "running":
        g = spin if (use_spin and anim_style != "off") else "▶"
        return statusline_anim.pulse_glyph(g, phase, (220, 165, 45), (255, 245, 155), bold=True) if anim_style == "smooth" else f"{YELLOW}{g}{RESET}"
    col = RED if st == "failed" else (GREEN if st == "completed" else (CYAN if st == "paused" else DIM))
    return f"{col}{ADE.get(st, '◌')}{RESET}"


def _edge_state(prev_items: List[Tuple[str, JsonMap]], next_items: List[Tuple[str, JsonMap]]) -> str:
    if any(str(v.get("status") or "") == "failed" for _, v in prev_items):
        return "failed"
    if any(str(v.get("status") or "") == "running" for _, v in next_items) or (all(str(v.get("status") or "") == "completed" for _, v in prev_items) and any(str(v.get("status") or "") in ("running", "pending", "scheduled") for _, v in next_items)):
        return "running"
    if all(str(v.get("status") or "") == "completed" for _, v in next_items):
        return "completed"
    return "pending"


def _wave_box(w: int, items: List[Tuple[str, JsonMap]], spin: str, phase: int, anim_style: str, focus_node: str, compact_box: bool) -> str:
    if compact_box or len(items) > 3:
        done = sum(1 for _, v in items if v.get("status") == "completed")
        run = sum(1 for _, v in items if v.get("status") == "running")
        fail = sum(1 for _, v in items if v.get("status") == "failed")
        st = "failed" if fail else ("running" if run else ("completed" if done == len(items) else "pending"))
        g = _node_glyph(st, spin, phase, anim_style, use_spin=True)
        return f"[{g} W{w} {done}/{len(items)}]"
    segs: List[str] = []
    for nid, v in items:
        st = str(v.get("status") or "pending")
        star = f"{CYAN}★{RESET}" if (focus_node and nid == focus_node) else ""
        segs.append(f"{_node_glyph(st, spin, phase, anim_style, use_spin=True)} {star}{_short(nid, 12)}")
    return "[" + f" {DIM}·{RESET} ".join(segs) + "]"


def render_flow_strip(
    waves: List[Tuple[int, List[Tuple[str, JsonMap]]]], spin: str, phase: int, avail: int,
    focus_node: str = "", anim_style: str = "smooth",
) -> str:
    """Render horizontal stage flow `[✓ n1] ━━▶ [⠋ n2 · ◌ n3]` fitted within `avail`."""
    if not waves:
        return ""
    for compact_box in (False, True):
        parts: List[str] = []
        for idx, (w, items) in enumerate(waves[:4]):
            parts.append(_wave_box(w, items, spin, phase, anim_style, focus_node, compact_box))
            if idx + 1 < min(len(waves), 4):
                parts.append(" " + statusline_anim.flow_edge(phase, _edge_state(items, waves[idx + 1][1]), anim_style=anim_style) + " ")
        if len(waves) > 4:
            parts.append(f" {DIM}+{len(waves) - 4}w{RESET}")
        cand = "".join(parts)
        if statusline_prefs.vis_width(cand) <= max(16, avail):
            return cand
    return statusline_prefs.vis_trunc("".join(parts), max(16, avail))


def _dag_elapsed(vals: List[Tuple[str, JsonMap]], now: float) -> str:
    starts = [t for _, v in vals for t in (_iso_ts(v.get("started_at")),) if t is not None]
    return _fmt_dur(now - min(starts), exact=True) if starts else ""


def _fmt_node_line(
    prefix: str, nid: str, v: JsonMap, now: float, spin: str, phase: int, avail: int,
    anim_style: str, focused: bool, cont_indent: str = "    ", use_spin: bool = False,
) -> List[str]:
    st = str(v.get("status") or "pending")
    rt, mdl = str(v.get("route") or ""), str(v.get("model") or "")
    deps = _node_deps(v)
    att = f"x{v['attempt']}" if isinstance(v.get("attempt"), int) and v["attempt"] > 1 else ""
    ts0, ts1 = _iso_ts(v.get("started_at")), _iso_ts(v.get("completed_at"))
    tail = _fmt_dur((ts1 or now) - ts0, exact=True) if ts0 else ("waiting" if st in ("pending", "scheduled") else ("done" if st == "completed" else st))
    st_tag = st if (ts0 and st in ("running", "failed")) else ""
    star = f"{CYAN}★{RESET}" if focused else ""
    n_head = f"{prefix}{_node_glyph(st, spin, phase, anim_style, use_spin=use_spin)}{RESET} {star}{_short(nid, min(16, max(8, avail - 8)))}"
    dep_txt = f"←{','.join(_short(d, 8) for d in deps[:2])}" if deps else ""
    mode_raw = str(v.get("mode") or "")
    mode_tag = "swarm" if mode_raw == "swarm_group" else ("hc" if mode_raw == "hc_lane" else "")
    cache_tag = "⚡cache" if v.get("cached") is True else ""
    err_txt = _short(str(v.get("error") or ""), 28) if (focused and v.get("error")) else ""
    n_parts = [p for p in (_short(rt, 24) if rt else "", _short(mdl, 30) if mdl else "", mode_tag, cache_tag, dep_txt, att, st_tag, tail, err_txt) if p]
    return statusline_hc_format.pack_row_parts(n_head, n_parts, avail, cont_indent=cont_indent)


def _match_focus(name: str, key: str, focus: Optional[JsonMap]) -> Tuple[bool, str]:
    if not isinstance(focus, dict):
        return False, ""
    fd, fn = str(focus.get("dag") or ""), str(focus.get("node") or "")
    return (bool(fd) and fd in (name, key)), fn


def render_dag_rows(
    dags: List[DagTuple], empty_cnt: int, now: float, spin: str, phase: int, avail: int,
    style: str = "flow", focus: Optional[JsonMap] = None, anim_style: str = "smooth",
) -> Tuple[bool, bool, List[List[str]]]:
    """Render active DAG runs according to `style` (`flow`, `graph`, `compact`, `tree`, `off`)."""
    any_run = any(d[4] > 0 for d in dags)
    any_fail = any(d[5] > 0 for d in dags)
    if style == "off":
        return any_run, any_fail, []
    ordered = sorted(dags, key=lambda d: (0 if _match_focus(d[0], d[6], focus)[0] else 1))
    rows: List[List[str]] = []
    for name, dst, vals, comp, run_c, fail_c, dkey in ordered[:2]:
        waves = compute_waves(vals)
        has_struct = len(waves) > 1 or any(isinstance(v.get("wave"), int) or _node_deps(v) for _, v in vals)
        w_idx = next((i + 1 for i, (_, wv) in enumerate(waves) if any(v.get("status") not in ("completed", "failed", "skipped", "cancelled") for _, v in wv)), len(waves))
        w_txt = f" wave {w_idx}/{len(waves)}" if (waves and has_struct) else ""
        icon = "·" if dst == "paused" else (_node_glyph("running", spin, phase, anim_style, use_spin=(style in ("graph", "compact"))) if run_c else (f"{RED}✗{RESET}" if fail_c else f"{CYAN}◌{RESET}"))
        st_lbl = f"{DIM}paused{RESET}" if dst == "paused" else (f"{RED}failed{RESET}" if fail_c and not run_c else (f"{YELLOW}running{RESET}" if run_c else f"{CYAN}pending{RESET}"))
        counts = f"{comp}/{len(vals)} done" + (f", {run_c} running" if run_c else "") + (f", {RED}{fail_c} failed{RESET}" if fail_c else "")
        h_col = RED if fail_c and not run_c else (YELLOW if run_c else CYAN)
        is_f_dag, f_node = _match_focus(name, dkey, focus)
        f_star = f"{CYAN}★{RESET}" if is_f_dag else ""
        if style == "compact":
            pbar = render_progress_bar(comp, len(vals), 5, phase, active=run_c > 0, anim_style=anim_style, fail_c=fail_c)
            flow = render_flow_strip(waves, spin, phase, max(16, avail - 28), focus_node=(f_node if is_f_dag else ""), anim_style=anim_style)
            rows.append(statusline_hc_format.pack_row_parts(f"{icon} {f_star}{_short(name, 20)}", [pbar, f"{comp}/{len(vals)}", flow], avail, cont_indent="  "))
            continue
        if style == "graph":
            pbar = render_progress_bar(comp, len(vals), 6, phase, active=run_c > 0, anim_style=anim_style, fail_c=fail_c)
            el = _dag_elapsed(vals, now)
            grp0 = statusline_hc_format.pack_row_parts(f"{h_col}{icon}{RESET} {f_star}{_short(name, 22)}", [pbar, f"{st_lbl}{w_txt}", counts, el], avail, cont_indent="  ", sep=" ")
            flow = render_flow_strip(waves, spin, phase, max(16, avail - 4), focus_node=(f_node if is_f_dag else ""), anim_style=anim_style)
            if flow:
                grp0.append("  " + flow)
            rows.append(grp0)
            for w, witems in waves[:3]:
                for idx, (nid, v) in enumerate(witems[:3]):
                    conn = "── " if len(witems) == 1 else ("┬─ " if idx == 0 else ("└─ " if idx == min(len(witems), 3) - 1 else "├─ "))
                    pad = " " * len(f"W{w} ")
                    pre = f"  {DIM}W{w} {conn}{RESET}" if idx == 0 else f"  {DIM}{pad}{conn}{RESET}"
                    rows.append(_fmt_node_line(pre, nid, v, now, spin, phase, avail, anim_style, is_f_dag and nid == f_node, cont_indent="       ", use_spin=True))
            continue
        grp0 = statusline_hc_format.pack_row_parts(f"{h_col}{icon}{RESET} {f_star}{_short(name, min(26, max(12, avail - 4)))}", [f"{st_lbl}{w_txt}", counts], avail, cont_indent="  ", sep=" ")
        has_deps = any(_node_deps(v) for _, v in vals)
        if style == "flow" and (len(waves) >= 2 or has_deps or is_f_dag):
            flow = render_flow_strip(waves, spin, phase, max(16, avail - 4), focus_node=(f_node if is_f_dag else ""), anim_style=anim_style)
            if flow:
                grp0.append("  " + flow)
        rows.append(grp0)
        ordered_vals = sorted(vals, key=lambda kv: (0 if (is_f_dag and kv[0] == f_node) else 1, NODE_PRIO.get(str(kv[1].get("status") or "pending"), 1), kv[0]))
        for nid, v in ordered_vals[:4]:
            rows.append(_fmt_node_line("  ", nid, v, now, spin, phase, avail, anim_style, is_f_dag and nid == f_node))
        if len(vals) > 4:
            rows.append([f"  {DIM}+{len(vals) - 4} more{RESET}"])
    if not rows and empty_cnt > 0:
        rows.append([f"{CYAN}◌ tracking {empty_cnt} dag {'run' if empty_cnt == 1 else 'runs'}{RESET}"])
    return any_run, any_fail, rows


def render_workflow_row(
    wf: JsonMap, now: float, spin: str, phase: int, avail: int, style: str = "flow", anim_style: str = "smooth"
) -> List[str]:
    """Render an active `/run-workflow` row with optional `phase_meta` parallel/pipeline badges."""
    nm = _short(str(wf.get("name") or "workflow"), min(24, max(12, avail - 12)))
    wf_head = f"{_node_glyph('running', spin, phase, anim_style)} {nm} {YELLOW}running{RESET}" if style == "graph" else f"{YELLOW}▶{RESET} {nm} {YELLOW}running{RESET}"
    dur = _fmt_dur(now - float(wf.get("started_at") or now), exact=True)
    pmeta = wf.get("phase_meta")
    has_rich = isinstance(pmeta, list) and any(isinstance(pm, dict) and pm.get("mode") in ("parallel", "pipeline") for pm in pmeta)
    if isinstance(pmeta, list) and pmeta and (has_rich or style in ("graph", "compact")):
        chips: List[str] = []
        for pm in pmeta[:4]:
            if not isinstance(pm, dict):
                continue
            pname = _short(str(pm.get("name") or "step"), 14)
            suffix = " ⇉" if pm.get("mode") == "parallel" else (" →" if pm.get("mode") == "pipeline" else "")
            chips.append(f"[{pname}{suffix}]")
        flow = f" {statusline_anim.flow_edge(phase, 'running', anim_style=anim_style)} ".join(chips)
        return statusline_hc_format.pack_row_parts(wf_head, [flow, dur], avail, cont_indent="  ")
    wf_ph = _short(" → ".join(str(p) for p in (wf.get("phases") or [])[:4]), min(36, max(16, avail - 4))) if wf.get("phases") else ""
    return statusline_hc_format.pack_row_parts(wf_head, [wf_ph, dur], avail, cont_indent="  ")


def render_topology_groups(
    subs: List[JsonMap], hc_lanes: List[JsonMap], spin: str, now: float, avail: int, phase: int = 0, anim_style: str = "smooth"
) -> List[List[str]]:
    """Render Orchestrator → Subagent / HC child lane hierarchy when `pipeline_style == 'graph'`."""
    items: List[List[str]] = [statusline_hc_format.fmt_sub_row_lines(s, spin, avail) for s in subs]
    items.extend(statusline_hc_format.fmt_hc_row_lines(ln, spin, now, avail) for ln in hc_lanes)
    if not items:
        return []
    head_icon = statusline_anim.pulse_glyph("◉", phase, (65, 185, 225), (165, 245, 255), bold=True) if anim_style == "smooth" else f"{CYAN}◉{RESET}"
    sub_part = f"{len(subs)} sub · " if subs else ""
    groups: List[List[str]] = [[f"{head_icon} {CYAN}orch{RESET} {DIM}({sub_part}{len(hc_lanes)} hc){RESET}"]]
    for idx, grp in enumerate(items):
        conn = "└─ " if idx == len(items) - 1 else "├─ "
        pre = f"  {DIM}{conn}{RESET}"
        groups.append([statusline_prefs.vis_trunc(pre + ln if j == 0 else "     " + ln, avail) for j, ln in enumerate(grp)])
    return groups
