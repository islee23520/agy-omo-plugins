#!/usr/bin/env python3
"""Flicker-free pure-TUI interactive cockpit for statusline & workflow pipelines."""
from __future__ import annotations

import json, os, queue, shutil, subprocess, sys, tempfile, threading, time  # noqa: E401
from typing import Callable, Dict, List, Optional, Set, Tuple, Union

import statusline_anim
import statusline_dash_tty
import statusline_dash_ui
import statusline_dynamic
import statusline_hc_format
import statusline_hc_lanes
import statusline_omo
import statusline_prefs
import statusline_quota_probes as qp

JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]
BgRunner = Callable[[str, Callable[[], Tuple[str, bool]]], bool]
_poll_key = statusline_dash_tty.poll_key
SNAP_KEYS: Tuple[str, ...] = (
    "agent_state", "cycle_mode", "vcs", "sandbox", "artifact_count", "task_count",
    "pending_input_count", "tool_confirmation_pending", "exceeds_200k_tokens",
    "subagents", "cwd", "conversation_id", "model",
)
_CYCLE_ACTIONS: Dict[str, str] = {
    "quota_mode": "mode", "quota_window": "window", "pipeline_style": "pipeline",
    "anim_style": "anim", "bar_width": "bar_width",
}
_KEY_ACTIONS: Dict[str, Tuple[str, str]] = {
    "g": ("pipeline", "cycle"), "w": ("window", "cycle"), "r": ("reset", ""),
    "m": ("mode", "cycle"), "b": ("bar_width", "cycle"),
}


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


def collect_live_state(cwd: Optional[str] = None, tab: int = 0) -> JsonMap:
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
    live_hc = statusline_hc_lanes.load_live_hc_lanes(base, now=now, trigger_refresh=(tab == 1)) if cid else []
    hc_lanes = statusline_hc_format.merge_hc_lanes(hc_file, live_hc, now)
    return {"ts": now, "payload": payload, "prefs": prefs, "focus": statusline_dynamic.load_focus(cid, now), "dags": dags, "workflows": wfs, "hc_lanes": hc_lanes}


def build_dashboard_lines(
    state: JsonMap, tab: int = 0, cursor: int = 0, show_detail: bool = False, msg: str = "",
    cols: int = 100, anim_phase: int = 0, rows: int = 24,
) -> Tuple[List[str], List[JsonMap]]:
    """Build width- and height-bounded ANSI lines and selectable items for the 3-tab TUI cockpit."""
    return statusline_dash_ui.render_dashboard_frame(
        state, tab=tab, cursor=cursor, show_detail=show_detail, msg=msg, cols=cols, rows=rows, anim_phase=anim_phase
    )


def _apply_setting_item(sel: JsonMap) -> Tuple[str, bool]:
    import statusline_ctl  # noqa: PLC0415

    key, kind = str(sel.get("key") or ""), str(sel.get("setting_kind") or "")
    if kind == "bool":
        return f"{statusline_ctl.apply_action('toggle', key)[2]} (local — f to sync)", True
    act = _CYCLE_ACTIONS.get(key)
    if act:
        return f"{statusline_ctl.apply_action(act, 'cycle')[2]} (local — f to sync)", True
    return f"unknown setting {key!r}", False


def _do_refresh() -> Tuple[str, bool]:
    qp.refresh_all()
    return "refreshed quotas", True


def _do_fleet_sync() -> Tuple[str, bool]:
    import statusline_ctl  # noqa: PLC0415

    res = statusline_ctl._sync_prefs_to_fleet(include_native_settings=True)
    return (f"fleet synced ({sum(1 for r in res if r.get('synced'))}/{len(res)})" if res else "no connected hc machines"), False


def _handle_key(
    key: str, tab: int, cursor: int, show_detail: bool, sels: List[JsonMap], state: JsonMap,
    bg_runner: Optional[BgRunner] = None,
) -> Tuple[int, int, bool, str, bool]:
    import statusline_ctl  # noqa: PLC0415

    low = key.lower()
    if key in ("1", "2", "3"):
        nxt = int(key) - 1
        return nxt, 0, show_detail, f"tab {key}", nxt == 1
    if key in ("\t", "RIGHT", "l"):
        nxt = (tab + 1) % 3
        return nxt, 0, show_detail, "switched tab", nxt == 1
    if key in ("LEFT", "h"):
        nxt = (tab - 1) % 3
        return nxt, 0, show_detail, "switched tab", nxt == 1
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
        if bg_runner is not None:
            return tab, cursor, show_detail, ("refreshing quotas..." if bg_runner("refresh", _do_refresh) else "refresh already running"), False
        msg, dirty = _do_refresh()
        return tab, cursor, show_detail, msg, dirty
    if low == "f":
        if bg_runner is not None:
            return tab, cursor, show_detail, ("syncing fleet..." if bg_runner("sync", _do_fleet_sync) else "sync already running"), False
        msg, dirty = _do_fleet_sync()
        return tab, cursor, show_detail, msg, dirty
    if key == "T":
        return tab, cursor, show_detail, statusline_ctl.apply_action("title", "toggle")[2], False
    if key == "A":
        return tab, cursor, show_detail, f"{statusline_ctl.apply_action('anim', 'cycle')[2]} (local — f to sync)", True
    if low in _KEY_ACTIONS:
        return tab, cursor, show_detail, f"{statusline_ctl.apply_action(*_KEY_ACTIONS[low])[2]} (local — f to sync)", True
    return tab, cursor, show_detail, "", False


def render_once(tab: int = 0, cwd: Optional[str] = None, show_detail: bool = True) -> int:
    """Render one static width-fitted TUI cockpit frame to stdout and exit."""
    t_idx = max(0, min(2, int(tab)))
    sz = shutil.get_terminal_size((100, 24))
    lines, _ = build_dashboard_lines(
        collect_live_state(cwd, tab=t_idx), tab=t_idx, cursor=0,
        show_detail=show_detail, msg="snapshot", cols=sz.columns, anim_phase=0, rows=sz.lines,
    )
    sys.stdout.write("\n".join(lines) + "\n")
    sys.stdout.flush()
    return 0


def run_dashboard(initial_tab: int = 0) -> int:
    """Run flicker-free ~25 FPS pure-TUI interactive cockpit with non-blocking `u`/`f`."""
    tab, cursor, show_detail, tick, anim_phase = max(0, min(2, int(initial_tab))), 0, False, 0, 0
    state, last_collect, msg, last_frame = collect_live_state(tab=tab), time.time(), "ready", ""
    inflight: Set[str] = set()
    events: "queue.Queue[Tuple[str, str, bool]]" = queue.Queue()

    def _spawn_bg(slot: str, fn: Callable[[], Tuple[str, bool]]) -> bool:
        if slot in inflight:
            return False
        inflight.add(slot)

        def _worker() -> None:
            out_msg, out_dirty = f"{slot} failed", False
            try:
                out_msg, out_dirty = fn()
            except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as exc:
                out_msg, out_dirty = f"{slot} error: {exc}", False
            finally:
                events.put((slot, out_msg, out_dirty))

        threading.Thread(target=_worker, daemon=True).start()
        return True

    is_tty, restored = sys.stdout.isatty() and not statusline_prefs.no_color(), [False]
    prev_sigs = statusline_dash_tty.install_exit_signals()
    old_tty = statusline_dash_tty.enter_tty(is_tty)
    try:
        while True:
            while True:
                try:
                    done_slot, done_msg, done_dirty = events.get_nowait()
                except queue.Empty:
                    break
                inflight.discard(done_slot)
                msg = done_msg
                if done_dirty:
                    last_collect = 0.0
            now = time.time()
            if (now - last_collect) >= 0.5:
                state, last_collect = collect_live_state(tab=tab), now
            sz = shutil.get_terminal_size((100, 24))
            lines, sels = build_dashboard_lines(state, tab=tab, cursor=cursor, show_detail=show_detail, msg=msg, cols=sz.columns, anim_phase=anim_phase, rows=sz.lines)
            if sz.columns >= 44 and sz.lines >= 12:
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
            tab, cursor, show_detail, new_msg, dirty = _handle_key(key, tab, cursor, show_detail, sels, state, bg_runner=_spawn_bg)
            if new_msg:
                msg = new_msg
            if dirty:
                last_collect = 0.0
    except KeyboardInterrupt:
        return 0
    finally:
        statusline_dash_tty.restore_tty(old_tty, is_tty, restored)
        statusline_dash_tty.restore_exit_signals(prev_sigs)
