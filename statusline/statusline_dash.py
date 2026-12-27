#!/usr/bin/env python3
"""Flicker-free pure-TUI interactive cockpit for statusline & workflow pipelines."""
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
import statusline_dash_ui
import statusline_dynamic
import statusline_hc_format
import statusline_hc_lanes
import statusline_omo
import statusline_prefs
import statusline_quota_probes as qp

JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]
SPINNERS: Tuple[str, ...] = statusline_omo.SPINNERS
SNAP_KEYS: Tuple[str, ...] = (
    "agent_state", "cycle_mode", "vcs", "sandbox", "artifact_count", "task_count",
    "pending_input_count", "tool_confirmation_pending", "exceeds_200k_tokens",
    "subagents", "cwd", "conversation_id", "model",
)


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


def build_dashboard_lines(
    state: JsonMap, tab: int = 0, cursor: int = 0, show_detail: bool = False, msg: str = "",
    cols: int = 100, anim_phase: int = 0, rows: int = 24,
) -> Tuple[List[str], List[JsonMap]]:
    """Build width- and height-bounded ANSI lines and selectable items for the 3-tab TUI cockpit."""
    return statusline_dash_ui.render_dashboard_frame(
        state, tab=tab, cursor=cursor, show_detail=show_detail, msg=msg, cols=cols, rows=rows, anim_phase=anim_phase
    )


def _poll_key(timeout: float = 0.04) -> str:
    if os.name == "nt":
        import msvcrt  # noqa: PLC0415
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if msvcrt.kbhit():
                ch = str(msvcrt.getwch())
                return {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}.get(str(msvcrt.getwch()), "") if (ch in ("\x00", "\xe0") and msvcrt.kbhit()) else ch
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
        return {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(code, "")
    return "ESC"


def _apply_setting_item(sel: JsonMap) -> Tuple[str, bool]:
    import statusline_ctl  # noqa: PLC0415

    key, kind = str(sel.get("key") or ""), str(sel.get("setting_kind") or "")
    cur_p = statusline_prefs.load_prefs()
    if kind == "bool":
        return statusline_ctl.apply_action(key, "")[2], True
    if key == "quota_mode":
        nxt = statusline_prefs.CYCLE_MODES[(statusline_prefs.CYCLE_MODES.index(str(cur_p.get("quota_mode") or "bars")) + 1) % len(statusline_prefs.CYCLE_MODES)]
        return statusline_ctl.apply_action("mode", nxt)[2], True
    if key == "quota_window":
        return statusline_ctl.apply_action("window", "cycle")[2], True
    if key == "pipeline_style":
        return statusline_ctl.apply_action("pipeline", "cycle")[2], True
    if key == "anim_style":
        return statusline_ctl.apply_action("anim", "cycle")[2], True
    if key == "bar_width":
        cur_bw = int(cur_p.get("bar_width") or 0)
        nxt_bw = statusline_ctl.BAR_CYCLE[(statusline_ctl.BAR_CYCLE.index(cur_bw) + 1) % len(statusline_ctl.BAR_CYCLE)] if cur_bw in statusline_ctl.BAR_CYCLE else 0
        return statusline_ctl.apply_action("set", f"bar_width={nxt_bw}")[2], True
    return f"unknown setting {key!r}", False


def _handle_key(key: str, tab: int, cursor: int, show_detail: bool, sels: List[JsonMap], state: JsonMap) -> Tuple[int, int, bool, str, bool]:
    import statusline_ctl  # noqa: PLC0415

    low = key.lower()
    if key in ("1", "2", "3"):
        return int(key) - 1, 0, show_detail, f"tab {key}", False
    if key in ("\t", "RIGHT", "l"):
        return (tab + 1) % 3, 0, show_detail, "switched tab", False
    if key in ("LEFT", "h"):
        return (tab - 1) % 3, 0, show_detail, "switched tab", False
    if key in ("UP", "k"):
        return tab, max(0, cursor - 1), show_detail, "", False
    if key in ("DOWN", "j"):
        return tab, min(max(0, len(sels) - 1), cursor + 1), show_detail, "", False
    if low == "d":
        return tab, cursor, not show_detail, "toggled inspector", False
    if key in ("\r", "\n", " ") and sels and 0 <= cursor < len(sels):
        cur_sel = sels[cursor]
        if cur_sel.get("kind") == "setting":
            msg, dirty = _apply_setting_item(cur_sel)
            return tab, cursor, show_detail, msg, dirty
        tgt = str(cur_sel.get("target") or "")
        statusline_dynamic.save_focus(tgt, str((state.get("payload") or {}).get("conversation_id") or ""))
        return tab, cursor, show_detail, f"focused {tgt}", True
    if low == "x":
        statusline_dynamic.clear_focus()
        return tab, cursor, show_detail, "cleared focus", True
    if low == "i" and sels and 0 <= cursor < len(sels) and sels[cursor].get("kind") == "dag_node":
        return tab, cursor, show_detail, invalidate_dag_node(str(sels[cursor].get("path") or ""), str(sels[cursor].get("node") or ""))[1], True
    if low == "u":
        qp.refresh_all()
        return tab, cursor, show_detail, "refreshed quotas", True
    if low == "f":
        res = statusline_ctl._sync_prefs_to_fleet(include_native_settings=True)
        return tab, cursor, show_detail, (f"fleet synced ({sum(1 for r in res if r.get('synced'))}/{len(res)})" if res else "no connected hc machines"), False
    if key == "T":
        return tab, cursor, show_detail, statusline_ctl.apply_action("title", "toggle")[2], False
    if key == "A":
        return tab, cursor, show_detail, statusline_ctl.apply_action("anim", "cycle")[2], True
    cur_p = statusline_prefs.load_prefs()
    act_map = {
        "g": ("pipeline", "cycle"), "w": ("window", "cycle"), "r": ("reset", ""),
        "m": ("mode", statusline_prefs.CYCLE_MODES[(statusline_prefs.CYCLE_MODES.index(str(cur_p.get("quota_mode") or "bars")) + 1) % len(statusline_prefs.CYCLE_MODES)]),
        "b": ("set", f"bar_width={statusline_ctl.BAR_CYCLE[(statusline_ctl.BAR_CYCLE.index(int(cur_p.get('bar_width') or 0)) + 1) % len(statusline_ctl.BAR_CYCLE)] if int(cur_p.get('bar_width') or 0) in statusline_ctl.BAR_CYCLE else 0}"),
    }
    if low in act_map:
        return tab, cursor, show_detail, statusline_ctl.apply_action(*act_map[low])[2], True
    return tab, cursor, show_detail, "", False


def render_once(tab: int = 0, cwd: Optional[str] = None, show_detail: bool = True) -> int:
    """Render one static width-fitted TUI cockpit frame to stdout and exit."""
    sz = shutil.get_terminal_size((100, 24))
    lines, _ = build_dashboard_lines(
        collect_live_state(cwd), tab=max(0, min(2, int(tab))), cursor=0,
        show_detail=show_detail, msg="snapshot", cols=sz.columns, anim_phase=0, rows=sz.lines,
    )
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()
    return 0


def run_dashboard(initial_tab: int = 0) -> int:
    """Run flicker-free ~25 FPS pure-TUI interactive cockpit."""
    tab, cursor, show_detail, tick, anim_phase = max(0, min(2, int(initial_tab))), 0, False, 0, 0
    msg, last_collect, state, old_tty, last_frame = "ready", 0.0, collect_live_state(), None, ""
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
            sz = shutil.get_terminal_size((100, 24))
            lines, sels = build_dashboard_lines(state, tab=tab, cursor=cursor, show_detail=show_detail, msg=msg, cols=sz.columns, anim_phase=anim_phase, rows=sz.lines)
            cursor = max(0, min(cursor, len(sels) - 1)) if sels else 0
            frame = ("\u001b[H" + "\n".join(f"{ln}\u001b[K" for ln in lines) + "\u001b[J") if is_tty else ("\n".join(lines) + "\n")
            if frame != last_frame:
                sys.stdout.write(frame)
                sys.stdout.flush()
                last_frame = frame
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
