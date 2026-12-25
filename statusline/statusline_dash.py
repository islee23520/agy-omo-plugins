#!/usr/bin/env python3
"""Flicker-free 25-FPS interactive TUI cockpit for statusline & workflow pipelines."""
from __future__ import annotations

import json
import os
import select
import shutil
import sys
import tempfile
import time
from typing import Dict, List, Optional, Tuple, Union

import statusline
import statusline_anim
import statusline_dynamic
import statusline_graph
import statusline_hc_format
import statusline_hc_lanes, statusline_native_dedupe, statusline_omo, statusline_prefs  # noqa: E401
import statusline_quota_probes as qp
from statusline_prefs import CYAN, DIM, RESET, YELLOW

JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]
SPINNERS: Tuple[str, ...] = statusline_omo.SPINNERS
FLAG_KEYS: Tuple[str, ...] = ("account", "gui", "dedupe", "gemini", "3p", "codex", "claude", "other", "agents", "omo", "mem", "ctx", "tok", "cost", "reset", "state", "vcs", "topology")
SNAP_KEYS: Tuple[str, ...] = ("agent_state", "cycle_mode", "vcs", "sandbox", "artifact_count", "task_count", "pending_input_count", "tool_confirmation_pending", "exceeds_200k_tokens", "subagents", "cwd", "conversation_id", "model")


def _read_json(path: str) -> Optional[JsonMap]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def invalidate_dag_node(dag_path: str, node_id: str) -> Tuple[bool, str]:
    """Atomically remove `node_id` from a DAG run JSON so `DagCache` re-runs it."""
    doc = _read_json(dag_path)
    nodes = doc.get("nodes") if doc else None
    if not doc or not isinstance(nodes, dict) or node_id not in nodes:
        return False, f"node {node_id!r} not found"
    nodes.pop(node_id, None)
    statusline_prefs._atomic_write_json(dag_path, doc)
    return True, f"invalidated {node_id} for retry"


def collect_live_state(cwd: Optional[str] = None) -> JsonMap:
    """Collect current snapshot, prefs, focus, DAG runs, workflows, and `hc` lanes."""
    now, prefs, payload = time.time(), statusline_prefs.load_prefs(), qp.preview_payload()
    snap = _read_json(statusline_prefs.snapshot_path()) or {}
    payload.update({k: snap[k] for k in SNAP_KEYS if snap.get(k) is not None})
    payload["cwd"] = cwd or payload.get("cwd") or os.getcwd()
    cid = statusline_omo._conv_id(payload)
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
    dags: List[JsonMap] = []
    for r in statusline_omo._find_roots(payload):
        rdir = os.path.join(r, ".omo", "dags", "runs")
        for fn in (sorted(os.listdir(rdir)) if os.path.isdir(rdir) else []):
            fpath = os.path.join(rdir, fn)
            doc = _read_json(fpath) if fn.endswith(".json") else None
            nodes = doc.get("nodes") if doc else None
            owner = str(doc.get("conv_id") or doc.get("conversation_id") or "").strip() if doc else ""
            if not doc or not isinstance(nodes, dict) or (cid and owner and not statusline_omo._sid_matches(owner, cid)):
                continue
            dkey = str(doc.get("key") or fn[:-5])
            dags.append({"key": dkey, "name": str(doc.get("name") or dkey), "status": str(doc.get("status") or "running"), "path": fpath, "nodes": nodes, "updated_at": doc.get("updated_at")})
    raw_wfs = (_read_json(os.path.join(base, "_active_workflows.json")) or {}).get("workflows")
    wfs = [v for v in (raw_wfs.values() if isinstance(raw_wfs, dict) else ()) if isinstance(v, dict) and (now - float(v.get("ts") or 0)) < 1800 and (not cid or not v.get("conv_id") or statusline_omo._sid_matches(str(v.get("conv_id")), cid))]
    raw_hc = (_read_json(os.path.join(base, "_hc_lanes.json")) or {}).get("lanes")
    hc_file = [v for v in (raw_hc.values() if isinstance(raw_hc, dict) else ()) if isinstance(v, dict) and (now - float(v.get("ts") or 0)) < 1800 and (not cid or not v.get("conv_id") or statusline_omo._sid_matches(str(v.get("conv_id")), cid))]
    live_hc = statusline_hc_lanes.load_live_hc_lanes(base, now=now, trigger_refresh=False) if cid else []
    hc_lanes = statusline_hc_format.merge_hc_lanes(hc_file, live_hc, now)
    return {"ts": now, "payload": payload, "prefs": prefs, "focus": statusline_dynamic.load_focus(cid, now), "dags": dags, "workflows": wfs, "hc_lanes": hc_lanes, "preview": statusline.render(payload)}


def _pipeline_items(state: JsonMap, cols: int, anim_phase: int, cursor: int) -> Tuple[List[str], List[JsonMap]]:
    lines, items = [], []
    dags, wfs, hc_lanes = state.get("dags") or [], state.get("workflows") or [], state.get("hc_lanes") or []
    focus = state.get("focus") if isinstance(state.get("focus"), dict) else {}
    prefs = state.get("prefs") if isinstance(state.get("prefs"), dict) else {}
    astyle = str(prefs.get("anim_style") or "smooth")
    spin, now = ("▶" if astyle == "off" else SPINNERS[anim_phase % len(SPINNERS)]), float(state.get("ts") or time.time())
    for d in (dags if isinstance(dags, list) else ()):
        if not isinstance(d, dict) or not isinstance(d.get("nodes"), dict):
            continue
        vals = [(k, v) for k, v in d["nodes"].items() if isinstance(v, dict)]
        waves = statusline_graph.compute_waves(vals)
        comp, run_c = sum(1 for _, v in vals if v.get("status") == "completed"), sum(1 for _, v in vals if v.get("status") == "running")
        pbar = statusline_graph.render_progress_bar(comp, len(vals), 8, anim_phase, active=run_c > 0, anim_style=astyle)
        flow = statusline_graph.render_flow_strip(waves, spin, anim_phase, max(20, cols - 4), focus_node=str(focus.get("node") or ""), anim_style=astyle)
        lines.append(statusline_prefs.vis_trunc(f"{CYAN}DAG:{RESET} {d.get('name')} {pbar} {comp}/{len(vals)}  {flow}", cols))
        for w, witems in waves:
            for nid, nv in witems:
                sel = f"{YELLOW}▸{RESET}" if len(items) == cursor else " "
                pinned = f"{CYAN}★{RESET}" if (focus.get("dag") in (d.get("key"), d.get("name")) and focus.get("node") == nid) else ""
                st = str(nv.get("status") or "pending")
                items.append({"kind": "dag_node", "dag": str(d.get("key") or ""), "node": nid, "path": str(d.get("path") or ""), "target": f"{d.get('key')}:{nid}", "info": nv})
                lines.append(statusline_prefs.vis_trunc(f" {sel} W{w} {statusline_graph._node_glyph(st, spin, anim_phase, astyle, use_spin=True)} {pinned}{nid} · {nv.get('route') or '-'} · {nv.get('model') or '-'} · {st}", cols))
    for wf in (wfs if isinstance(wfs, list) else ()):
        if isinstance(wf, dict):
            sel, nm = (f"{YELLOW}▸{RESET}" if len(items) == cursor else " "), str(wf.get("name") or "workflow")
            items.append({"kind": "wf", "name": nm, "target": f"wf:{nm}", "info": wf})
            lines.append(statusline_prefs.vis_trunc(f" {sel} {statusline_graph.render_workflow_row(wf, now, spin, anim_phase, max(24, cols - 4), style='graph', anim_style=astyle)[0]}", cols))
    for ln in (hc_lanes if isinstance(hc_lanes, list) else ()):
        if isinstance(ln, dict):
            sel, lid = (f"{YELLOW}▸{RESET}" if len(items) == cursor else " "), str(ln.get("lane_id") or "")
            items.append({"kind": "hc", "lane_id": lid, "target": f"lane:{lid}", "info": ln})
            lines.append(statusline_prefs.vis_trunc(f" {sel} {statusline_hc_format.fmt_hc_row(ln, spin, now, max(24, cols - 4))}", cols))
    if not items:
        lines.append(f"{DIM}(no active DAGs, workflows, or hc lanes in this workspace){RESET}")
    return lines, items


def build_dashboard_lines(
    state: JsonMap, tab: int = 0, cursor: int = 0, show_detail: bool = False, msg: str = "", cols: int = 100, anim_phase: int = 0
) -> Tuple[List[str], List[JsonMap]]:
    """Build pure ANSI lines and selectable items for the 3-tab interactive cockpit."""
    prefs = state.get("prefs") if isinstance(state.get("prefs"), dict) else {}
    pills = " ".join(f"{CYAN}[{nm}]{RESET}" if i == tab else f"{DIM} {nm} {RESET}" for i, nm in enumerate(("1:Overview", "2:Pipeline Graph", "3:Settings & Fleet")))
    meta = f"mode={prefs.get('quota_mode')} win={prefs.get('quota_window')} pipe={prefs.get('pipeline_style')} anim={prefs.get('anim_style')}"
    title = statusline_anim.shimmer_text("Antigravity Statusline Cockpit", anim_phase, (110, 200, 255), (235, 250, 255), bold=True) if str(prefs.get("anim_style")) == "smooth" else "Antigravity Statusline Cockpit"
    sep = "─" * max(20, min(cols, 96))
    lines: List[str] = [statusline_prefs.vis_trunc(f"{title}  {DIM}{meta}{RESET}", cols), pills, sep]
    selectables: List[JsonMap] = []
    if tab == 0:
        lines.extend(str(state.get("preview") or "(empty)").splitlines())
        foc = state.get("focus")
        f_txt = str(foc.get("target") or "none") if isinstance(foc, dict) else "none"
        lines.extend([sep, f"Active: {len(state.get('dags') or [])} DAGs · {len(state.get('workflows') or [])} workflows · {len(state.get('hc_lanes') or [])} hc lanes · Focus: {CYAN}{f_txt}{RESET}"])
    elif tab == 1:
        plines, selectables = _pipeline_items(state, cols, anim_phase, cursor)
        lines.extend(plines)
        if show_detail and selectables and 0 <= cursor < len(selectables):
            sel_obj = selectables[cursor]
            info = sel_obj.get("info") if isinstance(sel_obj.get("info"), dict) else {}
            lines.extend([sep, statusline_prefs.vis_trunc(f"Inspect: {sel_obj.get('target')} | deps={info.get('deps')} | err={info.get('error') or '-'} | res={str(info.get('result') or '-')[:48]}", cols)])
    else:
        flags = " ".join(f"{k}={'on' if prefs.get(statusline_prefs.resolve_bool_field(k)) else 'off'}" for k in FLAG_KEYS)
        dp = statusline_native_dedupe.compute_dedupe_plan(state.get("payload") if isinstance(state.get("payload"), dict) else {}, prefs)
        sup_s = ", ".join(dp["suppressed"]) or "none"
        lines.extend([f"Prefs: {statusline_prefs.prefs_path()}", statusline_prefs.vis_trunc(f"Flags: {flags}", cols), statusline_prefs.vis_trunc(f"Native Dedupe: {'on' if dp['enabled'] else 'off'} | indicators=[{','.join(dp['native_indicators'])}] | suppressed=({sup_s})", cols), f"Pipeline: {prefs.get('pipeline_style')} | Anim: {prefs.get('anim_style')} | Mode: {prefs.get('quota_mode')} | Win: {prefs.get('quota_window')} | Bar: {prefs.get('bar_width') or 'auto'}"])
    lines.extend([sep, f"{DIM}Status:{RESET} {msg}", f"{DIM}[1/2/3] tab [↑↓] select [Enter] focus [d] detail [i] retry [x] clear [g] pipeline [A] anim [o] studio [T] title [m/w/b/u/f/r/q]{RESET}"])
    return [statusline_prefs.strip_ansi(ln) for ln in lines] if statusline_prefs.no_color() else lines, selectables


def _poll_key(timeout: float = 0.04) -> str:
    if os.name == "nt":
        import msvcrt  # noqa: PLC0415
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if msvcrt.kbhit():
                ch = str(msvcrt.getwch())
                return {"H": "UP", "P": "DOWN"}.get(str(msvcrt.getwch()), "") if (ch in ("\x00", "\xe0") and msvcrt.kbhit()) else ch
            time.sleep(0.01)
        return ""
    if not sys.stdin.isatty():
        return "q"
    if not select.select([sys.stdin], [], [], timeout)[0]:
        return ""
    ch = sys.stdin.read(1)
    if ch != "\x1b":
        return ch
    if select.select([sys.stdin], [], [], 0.02)[0] and sys.stdin.read(1) == "[":
        code = sys.stdin.read(1) if select.select([sys.stdin], [], [], 0.02)[0] else ""
        return {"A": "UP", "B": "DOWN"}.get(code, "")
    return "ESC"


def _handle_key(key: str, tab: int, cursor: int, show_detail: bool, sels: List[JsonMap], state: JsonMap) -> Tuple[int, int, bool, str, bool]:
    import statusline_ctl  # noqa: PLC0415
    import statusline_web  # noqa: PLC0415

    low, dirty, msg = key.lower(), False, ""
    if key in ("1", "2", "3"):
        return int(key) - 1, cursor, show_detail, f"tab {key}", False
    if key == "\t":
        return (tab + 1) % 3, cursor, show_detail, "switched tab", False
    if key in ("UP", "k"):
        return tab, max(0, cursor - 1), show_detail, "", False
    if key in ("DOWN", "j"):
        return tab, min(max(0, len(sels) - 1), cursor + 1), show_detail, "", False
    if low == "d":
        return tab, cursor, not show_detail, "toggled inspector", False
    if key in ("\r", "\n", " ") and sels:
        tgt = str(sels[cursor].get("target") or "")
        statusline_dynamic.save_focus(tgt, str((state.get("payload") or {}).get("conversation_id") or ""))
        return tab, cursor, show_detail, f"focused {tgt}", True
    if low == "x":
        statusline_dynamic.clear_focus()
        return tab, cursor, show_detail, "cleared focus", True
    if low == "i" and sels and sels[cursor].get("kind") == "dag_node":
        return tab, cursor, show_detail, invalidate_dag_node(str(sels[cursor].get("path") or ""), str(sels[cursor].get("node") or ""))[1], True
    if low == "u":
        qp.refresh_all()
        return tab, cursor, show_detail, "refreshed quotas", True
    if low == "f":
        res = statusline_ctl._sync_prefs_to_fleet()
        return tab, cursor, show_detail, (f"fleet synced ({sum(1 for r in res if r.get('synced'))}/{len(res)})" if res else "no connected hc machines"), False
    if low == "o":
        return tab, cursor, show_detail, f"opened {os.path.basename(statusline_web.generate_html(open_browser=True))}", False
    if key == "T":
        return tab, cursor, show_detail, statusline_ctl.apply_action("title", "toggle")[2], False
    if key == "A":
        return tab, cursor, show_detail, statusline_ctl.apply_action("anim", "cycle")[2], True
    cur_p = statusline_prefs.load_prefs()
    act_map = {"g": ("pipeline", "cycle"), "w": ("window", "cycle"), "r": ("reset", ""), "m": ("mode", statusline_prefs.CYCLE_MODES[(statusline_prefs.CYCLE_MODES.index(str(cur_p.get("quota_mode") or "bars")) + 1) % len(statusline_prefs.CYCLE_MODES)]), "b": ("set", f"bar_width={statusline_ctl.BAR_CYCLE[(statusline_ctl.BAR_CYCLE.index(int(cur_p.get('bar_width') or 0)) + 1) % len(statusline_ctl.BAR_CYCLE)] if int(cur_p.get('bar_width') or 0) in statusline_ctl.BAR_CYCLE else 0}")}
    if low in act_map:
        return tab, cursor, show_detail, statusline_ctl.apply_action(*act_map[low])[2], True
    return tab, cursor, show_detail, f"ignored {key!r}", dirty


def run_dashboard(initial_tab: int = 0) -> int:
    """Run flicker-free ~25 FPS interactive terminal cockpit."""
    tab, cursor, show_detail, tick, anim_phase = max(0, min(2, int(initial_tab))), 0, False, 0, 0
    msg, last_collect, state, old_tty = "ready (live ~25 FPS)", 0.0, collect_live_state(), None
    if os.name != "nt" and sys.stdin.isatty():
        import termios  # noqa: PLC0415
        import tty  # noqa: PLC0415
        old_tty = termios.tcgetattr(sys.stdin.fileno())
        tty.setcbreak(sys.stdin.fileno())
    is_tty = sys.stdout.isatty() and not statusline_prefs.no_color()
    if is_tty:
        sys.stdout.write("\u001b[?25l\u001b[2J")
    try:
        while True:
            now = time.time()
            if (now - last_collect) >= 0.5:
                state, last_collect = collect_live_state(), now
            cols = shutil.get_terminal_size((100, 24)).columns
            lines, sels = build_dashboard_lines(state, tab=tab, cursor=cursor, show_detail=show_detail, msg=msg, cols=cols, anim_phase=anim_phase)
            cursor = max(0, min(cursor, len(sels) - 1)) if sels else 0
            sys.stdout.write(("\u001b[H" + "\n".join(f"{ln}\u001b[K" for ln in lines) + "\u001b[J") if is_tty else ("\n".join(lines) + "\n"))
            sys.stdout.flush()
            key = _poll_key(0.04)
            tick += 1
            anim_phase = (tick // 2) % statusline_anim.PHASE_MOD
            if not key:
                continue
            if key in ("ESC", "\x03", "\x04") or key.lower() == "q":
                return 0
            tab, cursor, show_detail, new_msg, dirty = _handle_key(key, tab, cursor, show_detail, sels, state)
            if new_msg:
                msg = new_msg
            if dirty:
                last_collect = 0.0
    finally:
        if is_tty:
            sys.stdout.write("\u001b[?25h")
            sys.stdout.flush()
        if old_tty is not None:
            import termios  # noqa: PLC0415
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, old_tty)
