#!/usr/bin/env python3
"""Zero-latency `PreInvocation` controller for `/sl`, `/omo-native:sl`, and `/pipeline`."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Dict, List, Optional, Tuple, Union

SL_CMD_RE = re.compile(r"^\s*/(?:(?:omo-native|skill):)?(sl|quota-bar|pipeline)(?:\s+(.*))?$", re.IGNORECASE)
JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]


def _import_mods() -> Optional[Tuple[object, object, object, object, object]]:  # noqa: OBJECT_OK
    repo_sl = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))), "statusline")
    cli_dir = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli")
    ov = os.environ.get("OMO_STATUSLINE_PREFS_PATH", "").strip()
    candidates = ([os.path.dirname(os.path.abspath(ov))] if ov else []) + [repo_sl, cli_dir]
    for cand in candidates:
        if cand and os.path.isfile(os.path.join(cand, "statusline_ctl.py")):
            if cand not in sys.path:
                sys.path.insert(0, cand)
            break
    else:
        return None
    import statusline_ctl  # noqa: PLC0415
    import statusline_dash  # noqa: PLC0415
    import statusline_dynamic  # noqa: PLC0415
    import statusline_prefs  # noqa: PLC0415
    import statusline_web  # noqa: PLC0415
    return statusline_ctl, statusline_dash, statusline_dynamic, statusline_prefs, statusline_web


def _read_json(path: str) -> Optional[JsonMap]:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _session_targets(conv_id: str, roots: List[str]) -> Tuple[List[Tuple[str, str, str]], List[str]]:
    dag_nodes: List[Tuple[str, str, str]] = []
    for r in roots:
        rdir = os.path.join(r, ".omo", "dags", "runs")
        for fn in (sorted(os.listdir(rdir)) if os.path.isdir(rdir) else []):
            fpath = os.path.join(rdir, fn)
            doc = _read_json(fpath) if fn.endswith(".json") else None
            nodes = doc.get("nodes") if doc else None
            if not doc or not isinstance(nodes, dict):
                continue
            owner = str(doc.get("conv_id") or doc.get("conversation_id") or "").strip()
            if conv_id and owner and owner != conv_id:
                continue
            dkey = str(doc.get("key") or fn[:-5])
            for nid, nv in nodes.items():
                if isinstance(nv, dict) and nv.get("status") in ("running", "failed", "pending"):
                    dag_nodes.append((f"{dkey}:{nid}", fpath, str(nv.get("status") or "")))
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
    hdoc = _read_json(os.path.join(base, "_hc_lanes.json")) or {}
    lanes_raw = hdoc.get("lanes") if isinstance(hdoc.get("lanes"), dict) else {}
    now = time.time()
    lanes = [
        f"lane:{lid}"
        for lid, v in lanes_raw.items()
        if isinstance(v, dict) and (not conv_id or v.get("conv_id") == conv_id) and (now - float(v.get("ts") or 0)) < 1800
    ]
    return dag_nodes[:6], lanes[:4]


def _interactive_panel(conv_id: str, roots: List[str], mods: Tuple[object, ...]) -> str:  # noqa: OBJECT_OK
    _, _, dyn, prefs_m, web = mods
    import statusline_native_dedupe as nd  # noqa: PLC0415

    p = prefs_m.load_prefs()
    dp = nd.compute_dedupe_plan({}, p)
    foc = dyn.load_focus(conv_id)
    st = web.studio_status()
    nodes, lanes = _session_targets(conv_id, roots)
    foc_txt = str(foc.get("target") or "none") if isinstance(foc, dict) else "none"
    st_txt = f"running ({st.get('url')})" if st.get("running") else "off"
    sup_txt = ",".join(dp["suppressed"]) or "none"
    tgt_list = [t for t, _, _ in nodes] + lanes
    tgt_line = f"\n- Live targets in this session: {', '.join(tgt_list[:6])}" if tgt_list else ""
    return (
        "[omo-native /sl interactive-panel] Current live statusline state:\n"
        f"- mode={p.get('quota_mode')} | window={p.get('quota_window')} | pipeline={p.get('pipeline_style')} | anim={p.get('anim_style')} | dedupe={'on' if dp['enabled'] else 'off'} (native=[{','.join(dp['native_indicators'])}], suppressed={sup_txt}) | focus={foc_txt} | studio={st_txt}"
        f"{tgt_line}\n"
        "- Call `ask_question` immediately (1 focused question) offering live actions tailored to this state "
        "(e.g., `dedupe apply` to delegate ctx/quota/reset to native Antigravity settings with zero duplication, toggle `pipeline graph`/`flow`, launch/stop live Web Studio `web --bg --open`, toggle `anim smooth`/`minimal`, toggle `title on/off`, or `focus <target>` / `retry <node>` if live targets exist), "
        "then apply the selection via `agy-omo statusline <args>` (add `--no-fleet` only if requested)."
    )


def _apply_instant(cmd_name: str, rest: str, conv_id: str, cwd: str, roots: List[str], mods: Tuple[object, ...]) -> str:  # noqa: OBJECT_OK
    ctl, dash, dyn, prefs_m, web = mods
    tokens = rest.split()
    head, tail = tokens[0].lower(), tokens[1:]
    if head in ("web", "studio"):
        if "stop" in tail:
            res = web.stop_live_bg()
            summary = f"studio stopped={res.get('stopped')}"
        elif "status" in tail:
            res = web.studio_status()
            summary = f"studio running={res.get('running')} url={res.get('url', '-')}"
        else:
            do_open = "--no-open" not in tail and not os.environ.get("PYTEST_CURRENT_TEST", "").strip()
            res = web.start_live_bg(cwd=cwd, open_browser=do_open)
            summary = f"studio running={res.get('running')} url={res.get('url', '-')}"
        return f"[omo-native /sl instant-applied] {summary}. Reply in 1 concise line without extra tools."
    if head in ("dash", "cockpit"):
        hc_bin = shutil.which("hc")
        if os.environ.get("HC_TERMINAL_ID") and hc_bin and not os.environ.get("PYTEST_CURRENT_TEST", "").strip():
            cmd = ["hc", "run", "--bg", "--name", "sl-cockpit", "agy-omo", "sl", "dash", *tail]
            kw: Dict[str, Union[bool, int]] = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)} if os.name == "nt" else {"start_new_session": True}
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
            return "[omo-native /sl instant-applied] Launched live TUI cockpit in a background `hc` pane (`sl-cockpit`). Confirm in 1 line."
        return "[omo-native /sl instant-applied] Run `agy-omo sl dash` in a terminal (or `hc` session) to open the 10-FPS cockpit."
    if head == "focus":
        tgt = " ".join(tail).strip()
        if not tgt or tgt.lower() in ("clear", "off", "none"):
            dyn.clear_focus()
            return "[omo-native /sl instant-applied] focus cleared — bottom statusline updated (~300ms). Confirm in 1 line without extra tools."
        dyn.save_focus(tgt, conv_id)
        return f"[omo-native /sl instant-applied] focus={tgt} — bottom statusline updated (~300ms). Confirm in 1 line without extra tools."
    if head in ("retry", "invalidate") and tail:
        raw_t = tail[0]
        if ":" not in raw_t:
            return "[omo-native /sl instant-error] Expected `retry <dag_key>:<node_id>`. Report cleanly."
        dkey, nid = raw_t.split(":", 1)
        nodes, _ = _session_targets(conv_id, roots)
        match = next((fp for t, fp, _ in nodes if t == raw_t or (t.startswith(dkey + ":") and t.endswith(":" + nid))), "")
        if not match:
            return f"[omo-native /sl instant-error] Active DAG node `{raw_t}` not found in this session. Report cleanly."
        ok, msg = dash.invalidate_dag_node(match, nid)
        tag = "instant-applied" if ok else "instant-error"
        return f"[omo-native /sl {tag}] {msg}. Reply in 1 concise line without extra tools."
    if head == "refresh":
        msg, _ = ctl._refresh_all_data()
        return f"[omo-native /sl instant-applied] {msg}. Confirm in 1 concise line without extra tools."
    if head == "sync":
        if "--no-fleet" in tail or "--local-only" in tail:
            return "[omo-native /sl instant-applied] fleet sync skipped (--no-fleet). Confirm in 1 line."
        res = ctl._sync_prefs_to_fleet(include_native_settings=True)
        return f"[omo-native /sl instant-applied] fleet synced ({sum(1 for r in res if r.get('synced'))}/{len(res)}). Confirm in 1 line without extra tools."
    if head in ("dedupe", "native"):
        no_fleet = "--no-fleet" in tail or "--local-only" in tail
        explicit_fleet = "--fleet" in tail
        clean_tail = [t for t in tail if t not in ("--no-fleet", "--local-only", "--fleet")]
        ok, p, msg = ctl.apply_action(head, " ".join(clean_tail))
        if not ok:
            return f"[omo-native /sl instant-error] {msg}. Report this error concisely to the user."
        is_status_only = not clean_tail or clean_tail[0].lower() == "status"
        do_sync = not is_status_only and not no_fleet and (explicit_fleet or (bool(shutil.which("hc")) and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1" and not os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not os.environ.get("OMO_STATUSLINE_PREFS_PATH", "").strip()))
        fres = ctl._sync_prefs_to_fleet(include_native_settings=True) if do_sync else []
        ftxt = f" (fleet {sum(1 for r in fres if r.get('synced'))}/{len(fres)})" if fres else ""
        return f"[omo-native /sl instant-applied] Applied `{msg}`{ftxt} — bottom statusline updated (~300ms). Confirm in 1 concise line without calling extra tools."
    if len(tokens) == 1:
        if head in ("graph", "flow", "tree") or (cmd_name == "pipeline" and head in ("compact", "off")):
            ok, p, msg = ctl.apply_action("pipeline", head)
        elif head in ("smooth", "minimal"):
            ok, p, msg = ctl.apply_action("anim", head)
        elif head in ("bars", "compact", "detail", "off"):
            ok, p, msg = ctl.apply_action("mode", head)
        elif head in ("weekly", "all", "5h"):
            ok, p, msg = ctl.apply_action("window", head)
        elif "=" in head:
            ok, p, msg = ctl.apply_action("set", rest)
        else:
            ok, p, msg = ctl.apply_action(head, "")
    elif "=" in head and head != "set":
        ok, p, msg = ctl.apply_action("set", rest)
    else:
        ok, p, msg = ctl.apply_action(head, " ".join(tail))
    if not ok:
        return f"[omo-native /sl instant-error] {msg}. Report this error concisely to the user."
    state_s = f"mode={p['quota_mode']}, window={p['quota_window']}, pipeline={p['pipeline_style']}, anim={p['anim_style']}"
    return f"[omo-native /sl instant-applied] Applied `{msg}` ({state_s}) — bottom statusline updated (~300ms). Confirm in 1 concise line without calling extra tools."


def maybe_handle_sl_command(last_input: str, conv_id: str, cwd: str, roots: List[str]) -> Optional[str]:
    """Execute `/sl` / `/omo-native:sl` / `/pipeline` instantly in PreInvocation or build interactive panel."""
    m = SL_CMD_RE.match(last_input or "")
    if not m:
        return None
    mods = _import_mods()
    if mods is None:
        return None
    cmd_name = m.group(1).lower()
    rest = (m.group(2) or "").strip()
    if not rest:
        return _interactive_panel(conv_id, roots, mods)
    return _apply_instant(cmd_name, rest, conv_id, cwd, roots, mods)
