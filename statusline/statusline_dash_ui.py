#!/usr/bin/env python3
"""Width- and height-bounded pure TUI frame renderer for the Statusline Cockpit."""
from __future__ import annotations

import os
from typing import Dict, List, Tuple, Union

import statusline
import statusline_anim
import statusline_graph
import statusline_hc_format
import statusline_native_dedupe
import statusline_omo
import statusline_prefs
from statusline_prefs import CYAN, DIM, GREEN, RED, RESET, YELLOW

JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]
PreviewKey = Tuple[Union[float, int, bool, str], ...]
BOLD, SPINNERS = "\u001b[1m", statusline_omo.SPINNERS
_PREVIEW_CACHE: Tuple[Optional[PreviewKey], List[str]] = (None, [])

SETTING_ROWS: Tuple[Tuple[str, str, str], ...] = (
    ("quota_mode", "Quota Mode", "cycle"), ("quota_window", "Quota Window", "cycle"),
    ("pipeline_style", "Pipeline Style", "cycle"), ("anim_style", "Animation", "cycle"),
    ("bar_width", "Bar Width", "cycle"), ("dedupe", "Native Dedupe", "bool"),
    ("account", "Account Chip", "bool"), ("state", "Agent State", "bool"),
    ("vcs", "Git Branch", "bool"), ("topology", "Pipeline Graph", "bool"),
    ("subagents", "Subagent Rows", "bool"), ("ctx", "Context Window", "bool"),
    ("tok", "Token Counts", "bool"), ("cost", "Session Cost", "bool"),
    ("reset", "Reset Countdown", "bool"), ("omo", "OmO Status", "bool"),
    ("mem", "Memory Status", "bool"), ("gemini", "Gemini Quota", "bool"),
    ("3p", "3P Quota", "bool"), ("codex", "Codex Quota", "bool"),
    ("claude", "Claude Quota", "bool"), ("agents", "Agent Quotas", "bool"),
    ("other", "Other Agents", "bool"), ("gui", "GUI Bridge Chip", "bool"),
)


def _pad(text: str, width: int) -> str:
    clipped = statusline_prefs.vis_trunc(text, width) if statusline_prefs.vis_width(text) > width else text
    return clipped + (" " * max(0, width - statusline_prefs.vis_width(clipped)))


def _box_edge(left_ch: str, right_ch: str, label: str, right: str, width: int) -> str:
    if not label and not right:
        return f"{DIM}{left_ch}{'─' * (width - 2)}{right_ch}{RESET}"
    l_w, r_w = statusline_prefs.vis_width(label), statusline_prefs.vis_width(right)
    if right and r_w + 15 <= width:
        l_max = max(1, width - 9 - r_w)
        l_txt = statusline_prefs.vis_trunc(label, l_max) if l_w > l_max else label
        fill = "─" * max(1, width - 8 - statusline_prefs.vis_width(l_txt) - r_w)
        return f"{DIM}{left_ch}─{RESET} {l_txt} {DIM}{fill}{RESET} {right} {DIM}─{right_ch}{RESET}"
    l_max = max(1, width - 7)
    l_txt = statusline_prefs.vis_trunc(label, l_max) if l_w > l_max else label
    fill = "─" * max(1, width - 6 - statusline_prefs.vis_width(l_txt))
    return f"{DIM}{left_ch}─{RESET} {l_txt} {DIM}{fill}─{right_ch}{RESET}"


def _box_row(content: str, width: int) -> str:
    return f"{DIM}│{RESET} {_pad(content, max(8, width - 4))} {DIM}│{RESET}"


def _box_bottom(right: str, width: int) -> str:
    r_max = max(8, width - 6)
    r_txt = (statusline_prefs.vis_trunc(right, r_max) if statusline_prefs.vis_width(right) > r_max else right) if right else ""
    if not r_txt:
        return f"{DIM}╰{'─' * (width - 2)}╯{RESET}"
    fill = "─" * max(1, width - 5 - statusline_prefs.vis_width(r_txt))
    return f"{DIM}╰{fill}{RESET} {r_txt} {DIM}─╯{RESET}"


def _tab_bar(tab: int, width: int) -> str:
    labels = ("1:Overview", "2:Pipeline", "3:Settings") if width >= 74 else ("1:Over", "2:Pipe", "3:Set")
    return "  ".join(f"{CYAN}{BOLD}[{nm}]{RESET}" if idx == tab else f"{DIM} {nm} {RESET}" for idx, nm in enumerate(labels))


def _preview_lines(state: JsonMap, inner_w: int) -> List[str]:
    global _PREVIEW_CACHE
    payload = state.get("payload")
    if isinstance(payload, dict) and payload:
        prefs = state.get("prefs") if isinstance(state.get("prefs"), dict) else {}
        cache_key: PreviewKey = (
            float(state.get("ts") or 0.0), inner_w, statusline_prefs.no_color(),
            *(f"{k}={prefs[k]}" for k in sorted(prefs)),
        )
        if _PREVIEW_CACHE[0] == cache_key and _PREVIEW_CACHE[1]:
            return list(_PREVIEW_CACHE[1])
        rendered = statusline.render({**payload, "terminal_width": max(32, inner_w + 2)}, persist_snapshot=False)
        if rendered.strip():
            out = rendered.splitlines()
            _PREVIEW_CACHE = (cache_key, out)
            return list(out)
    return str(state.get("preview") or "(empty)").splitlines() or ["(empty)"]


def _overview_rows(state: JsonMap, width: int, body_h: int) -> List[str]:
    inner_w = max(20, width - 4)
    prefs = state.get("prefs") if isinstance(state.get("prefs"), dict) else {}
    dags, wfs, lanes = state.get("dags") or [], state.get("workflows") or [], state.get("hc_lanes") or []
    foc = state.get("focus")
    f_txt = str(foc.get("target") or "none") if isinstance(foc, dict) else "none"
    dp = statusline_native_dedupe.compute_dedupe_plan(state.get("payload") if isinstance(state.get("payload"), dict) else {}, prefs)

    rows: List[str] = [_box_edge("├", "┤", f"{BOLD}Live Statusline Preview{RESET}", f"{DIM}{inner_w} cols{RESET}", width)]
    rows.extend(_box_row(ln, width) for ln in _preview_lines(state, inner_w)[:max(2, body_h - 6)])
    rows.append(_box_edge("├", "┤", f"{BOLD}Workspace Pulse{RESET}", f"{DIM}dedupe:{'on' if dp['enabled'] else 'off'}{RESET}", width))
    rows.append(_box_row(f"DAGs {CYAN}{len(dags)}{RESET}  ·  Workflows {CYAN}{len(wfs)}{RESET}  ·  hc Lanes {CYAN}{len(lanes)}{RESET}  ·  Focus {CYAN}{f_txt}{RESET}", width))
    rows.append(_box_row(f"{DIM}mode{RESET} {prefs.get('quota_mode')}  ·  {DIM}win{RESET} {prefs.get('quota_window')}  ·  {DIM}pipe{RESET} {prefs.get('pipeline_style')}  ·  {DIM}anim{RESET} {prefs.get('anim_style')}  ·  {DIM}bar{RESET} {prefs.get('bar_width') or 'auto'}", width))
    if isinstance(dags, list) and dags and len(rows) + 2 <= body_h:
        max_show = min(4, max(1, body_h - len(rows) - 1))
        rows.append(_box_edge("├", "┤", f"{BOLD}Active Pipelines{RESET}", f"{DIM}press 2 to inspect{RESET}", width))
        for d in dags[:max_show]:
            if not isinstance(d, dict):
                continue
            nodes = d.get("nodes") if isinstance(d.get("nodes"), dict) else {}
            done = sum(1 for v in nodes.values() if isinstance(v, dict) and v.get("status") == "completed")
            run = sum(1 for v in nodes.values() if isinstance(v, dict) and v.get("status") == "running")
            fail = sum(1 for v in nodes.values() if isinstance(v, dict) and v.get("status") == "failed")
            st_col = RED if fail else (YELLOW if run else GREEN)
            rows.append(_box_row(f"{st_col}●{RESET} {d.get('name')}  {DIM}{done}/{len(nodes)} done ({d.get('status')}){RESET}", width))
        if len(dags) > max_show and len(rows) < body_h:
            rows.append(_box_row(f"{DIM}+{len(dags) - max_show} more in [2:Pipeline]{RESET}", width))
    return rows


def _pipeline_entries(state: JsonMap, inner_w: int, anim_phase: int, cursor: int) -> Tuple[List[Tuple[int, str]], List[JsonMap]]:
    entries, items = [], []
    dags, wfs, lanes = state.get("dags") or [], state.get("workflows") or [], state.get("hc_lanes") or []
    focus = state.get("focus") if isinstance(state.get("focus"), dict) else {}
    prefs = state.get("prefs") if isinstance(state.get("prefs"), dict) else {}
    astyle = str(prefs.get("anim_style") or "smooth")
    spin, now = ("▶" if astyle == "off" else SPINNERS[anim_phase % len(SPINNERS)]), float(state.get("ts") or 0.0)
    for d in (dags if isinstance(dags, list) else ()):
        if not isinstance(d, dict) or not isinstance(d.get("nodes"), dict):
            continue
        vals = [(k, v) for k, v in d["nodes"].items() if isinstance(v, dict)]
        waves = statusline_graph.compute_waves(vals)
        comp, run_c = sum(1 for _, v in vals if v.get("status") == "completed"), sum(1 for _, v in vals if v.get("status") == "running")
        pbar = statusline_graph.render_progress_bar(comp, len(vals), 8, anim_phase, active=run_c > 0, anim_style=astyle)
        flow = statusline_graph.render_flow_strip(waves, spin, anim_phase, max(16, inner_w - 28), focus_node=str(focus.get("node") or ""), anim_style=astyle)
        entries.append((-1, f"{CYAN}{BOLD}DAG{RESET} {d.get('name')} {pbar} {comp}/{len(vals)}  {flow}"))
        for w, witems in waves:
            for nid, nv in witems:
                idx, st = len(items), str(nv.get("status") or "pending")
                active = idx == cursor
                sel = f"{CYAN}{BOLD}▸{RESET}" if active else " "
                pinned = f"{CYAN}★{RESET}" if (focus.get("dag") in (d.get("key"), d.get("name")) and focus.get("node") == nid) else ""
                items.append({"kind": "dag_node", "dag": str(d.get("key") or ""), "node": nid, "path": str(d.get("path") or ""), "target": f"{d.get('key')}:{nid}", "info": nv})
                glyph = statusline_graph._node_glyph(st, spin, anim_phase, astyle, use_spin=True)
                entries.append((idx, f"{sel} {DIM}W{w}{RESET} {glyph} {pinned}{BOLD + nid + RESET if active else nid}  {DIM}{nv.get('route') or '-'} · {nv.get('model') or '-'} · {st}{RESET}"))
    for wf in (wfs if isinstance(wfs, list) else ()):
        if isinstance(wf, dict):
            idx, nm = len(items), str(wf.get("name") or "workflow")
            items.append({"kind": "wf", "name": nm, "target": f"wf:{nm}", "info": wf})
            entries.append((idx, f"{CYAN + BOLD + '▸' + RESET if idx == cursor else ' '} {statusline_graph.render_workflow_row(wf, now, spin, anim_phase, max(20, inner_w - 2), style='graph', anim_style=astyle)[0]}"))
    for ln in (lanes if isinstance(lanes, list) else ()):
        if isinstance(ln, dict):
            idx, lid = len(items), str(ln.get("lane_id") or "")
            items.append({"kind": "hc", "lane_id": lid, "target": f"lane:{lid}", "info": ln})
            entries.append((idx, f"{CYAN + BOLD + '▸' + RESET if idx == cursor else ' '} {statusline_hc_format.fmt_hc_row(ln, spin, now, max(20, inner_w - 2))}"))
    return entries, items


def _window_slice(entries: List[Tuple[int, str]], cursor: int, max_lines: int) -> Tuple[List[str], str]:
    if len(entries) <= max_lines:
        return [txt for _, txt in entries], ""
    cur_pos = next((i for i, (idx, _) in enumerate(entries) if idx == cursor), 0)
    start = max(0, min(cur_pos - max_lines // 2, len(entries) - max_lines))
    end = min(len(entries), start + max_lines)
    return [txt for _, txt in entries[start:end]], f"{start + 1}-{end}/{len(entries)}"


def _pipeline_rows(state: JsonMap, width: int, body_h: int, anim_phase: int, cursor: int, show_detail: bool) -> Tuple[List[str], List[JsonMap]]:
    entries, items = _pipeline_entries(state, max(20, width - 4), anim_phase, cursor)
    c_idx = max(0, min(cursor, len(items) - 1)) if items else 0
    want_insp = bool(items and (show_detail or body_h >= 12))
    visible, scroll_lbl = _window_slice(entries, c_idx, max(3, body_h - (4 if want_insp else 1)))
    right = f"{DIM}{len(items)} items{(' · ' + scroll_lbl) if scroll_lbl else ''}{RESET}"
    rows: List[str] = [_box_edge("├", "┤", f"{BOLD}Pipeline & Lanes{RESET}", right, width)]
    rows.extend([_box_row(ln, width) for ln in visible] if visible else [_box_row(f"{DIM}No active DAGs, workflows, or hc lanes in this workspace.{RESET}", width)])
    if want_insp and 0 <= c_idx < len(items):
        sel_obj = items[c_idx]
        info = sel_obj.get("info") if isinstance(sel_obj.get("info"), dict) else {}
        deps = ", ".join(str(x) for x in (info.get("deps") or [])) if isinstance(info.get("deps"), list) else ""
        detail = str(info.get("error") or info.get("result") or "(no output yet)").replace("\n", " ")
        rows.append(_box_edge("├", "┤", f"{BOLD}Inspector{RESET}", f"{CYAN}{sel_obj.get('target')}{RESET}", width))
        rows.append(_box_row(f"{DIM}status{RESET} {info.get('status') or '-'}  ·  {DIM}route{RESET} {info.get('route') or '-'}  ·  {DIM}deps{RESET} {deps or 'none'}", width))
        rows.append(_box_row(f"{DIM}output{RESET} {detail}", width))
    return rows, items


def _settings_rows(state: JsonMap, width: int, body_h: int, cursor: int) -> Tuple[List[str], List[JsonMap]]:
    prefs = state.get("prefs") if isinstance(state.get("prefs"), dict) else {}
    dp = statusline_native_dedupe.compute_dedupe_plan(state.get("payload") if isinstance(state.get("payload"), dict) else {}, prefs)
    items, entries, c_idx = [], [], max(0, min(cursor, len(SETTING_ROWS) - 1))
    for idx, (key, label, kind) in enumerate(SETTING_ROWS):
        active = idx == c_idx
        sel = f"{CYAN}{BOLD}▸{RESET}" if active else " "
        if kind == "cycle":
            raw = prefs.get(key)
            badge = f"{CYAN}{BOLD}[{'auto' if (key == 'bar_width' and not raw) else raw}]{RESET}"
        else:
            is_on = bool(prefs.get(statusline_prefs.resolve_bool_field(key)))
            badge = f"{GREEN}[● ON ]{RESET}" if is_on else f"{DIM}[○ off]{RESET}"
        extra = f"  {DIM}native:[{','.join(dp['native_indicators'])}]{RESET}" if key == "dedupe" else ""
        items.append({"kind": "setting", "key": key, "setting_kind": kind, "target": f"pref:{key}"})
        lbl = f"{label:<17}"
        lbl_styled = f"{BOLD}{lbl}{RESET}" if active else lbl
        entries.append((idx, f"{sel} {lbl_styled} {badge}{extra}"))
    visible, scroll_lbl = _window_slice(entries, c_idx, max(4, body_h - 2))
    right = f"{DIM}{c_idx + 1}/{len(items)}{(' · ' + scroll_lbl) if scroll_lbl else ''}{RESET}"
    raw_p, home = statusline_prefs.prefs_path(), os.path.expanduser("~")
    short_p = ("~" + raw_p[len(home):]) if (home and raw_p.startswith(home)) else raw_p
    return [_box_edge("├", "┤", f"{BOLD}Interactive Preferences{RESET}", right, width), *(_box_row(ln, width) for ln in visible), _box_row(f"{DIM}Prefs: {short_p}{RESET}", width)], items


def _footer_keys(tab: int, inner_w: int) -> str:
    wide = inner_w >= 92
    if tab == 1:
        return "[1-3/Tab] tabs · [↑↓] move · [Enter] focus · [d] detail · [i] retry · [x] clear · [g] pipe · [q] quit" if wide else "[↑↓] move · [Enter] focus · [d] detail · [i] retry · [x] clear · [q] quit"
    if tab == 2:
        return "[1-3/Tab] tabs · [↑↓] select · [Enter/Space] toggle · [T] title · [f] sync · [r] reset · [q] quit" if wide else "[↑↓] select · [Enter/Space] toggle · [f] sync · [r] reset · [q] quit"
    return "[1-3/Tab/←→] tabs · [m] mode · [w] win · [g] pipe · [A] anim · [u] refresh · [f] sync · [q] quit" if wide else "[1-3/Tab] view · [m/w/g/A] style · [u] refresh · [f] sync · [q] quit"


def render_dashboard_frame(
    state: JsonMap, tab: int = 0, cursor: int = 0, show_detail: bool = False, msg: str = "",
    cols: int = 100, rows: int = 24, anim_phase: int = 0,
) -> Tuple[List[str], List[JsonMap]]:
    """Build width- and height-bounded ANSI frame lines and selectable rows for the TUI cockpit."""
    raw_cols, raw_rows = int(cols), int(rows)
    if raw_cols < 44 or raw_rows < 12:
        lim = max(1, raw_cols)
        tiny = [statusline_prefs.vis_trunc("Resize >= 44x12 (q to quit)", lim)]
        if raw_rows >= 2:
            tiny.append(statusline_prefs.vis_trunc(f"Current: {raw_cols}x{raw_rows}", lim))
        return ([statusline_prefs.strip_ansi(ln) for ln in tiny] if statusline_prefs.no_color() else tiny[:max(1, raw_rows)]), []
    width = max(44, min(raw_cols, 120))
    prefs = state.get("prefs") if isinstance(state.get("prefs"), dict) else {}
    title = statusline_anim.shimmer_text("Antigravity Cockpit", anim_phase, (110, 200, 255), (235, 250, 255), bold=True) if str(prefs.get("anim_style")) == "smooth" else f"{BOLD}Antigravity Cockpit{RESET}"
    meta = f"{DIM}{prefs.get('quota_mode')}/{prefs.get('quota_window')} · {prefs.get('pipeline_style')}{RESET}"
    body_h = max(6, raw_rows - 6)
    selectables: List[JsonMap] = []
    if tab == 0:
        body = _overview_rows(state, width, body_h)
    elif tab == 1:
        body, selectables = _pipeline_rows(state, width, body_h, anim_phase, cursor, show_detail)
    else:
        body, selectables = _settings_rows(state, width, body_h, cursor)
    body = body[:max(1, raw_rows - 5)]
    lines: List[str] = [
        _box_edge("╭", "╮", title, meta, width),
        _box_row(_tab_bar(tab, width), width),
        *body,
        _box_edge("├", "┤", f"{DIM}Status:{RESET} {msg or 'ready'}", "", width),
        _box_row(f"{DIM}{_footer_keys(tab, width - 4)}{RESET}", width),
        _box_bottom(f"{DIM}TUI · {width}×{raw_rows}{RESET}", width),
    ]
    bounded = [statusline_prefs.vis_trunc(ln, width) if statusline_prefs.vis_width(ln) > width else ln for ln in lines]
    return ([statusline_prefs.strip_ansi(ln) for ln in bounded] if statusline_prefs.no_color() else bounded), selectables
