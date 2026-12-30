#!/usr/bin/env python3
"""Official Antigravity CLI <-> GUI App bridge (`agy remote-control` + `sharedServer` + status)."""
from __future__ import annotations

import json, os, re, shutil, subprocess, sys, time  # noqa: E401
from typing import Dict, Final, List, Mapping, Optional, Tuple, Union

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import full_permissions as fp, gui_handoff, gui_hub_proc  # noqa: E401, E402
from gui_handoff import MIN_SIDEBAR_APP_STR, MIN_SIDEBAR_APP_VERSION, DesktopAppInfo, HandoffResult, build_handoff_payload, detect_desktop_app, fetch_current_conversation_meta, open_target, parse_semver  # noqa: E402, F401

DEFAULT_HUB_PORT: Final[int] = 4400
VALID_SHARED_SERVER: Final[Tuple[str, ...]] = ("off", "attach", "auto-start")


class ServerStatusInfo(TypedDict):
    status: str
    mode: str
    pid: int
    activeTurns: int
    activeTurnTitles: List[str]
    version: str
    binaryId: str
    address: str
    auth: str
    updateAvailable: bool
    updateHint: str
    versionSkew: bool
    raw: str


class RemoteControlInfo(TypedDict):
    running: bool
    state: str
    instanceName: str
    signedIn: bool
    raw: str


class HubStatusInfo(TypedDict):
    running: bool
    pid: int
    port: int
    urlRedacted: str
    serverVersion: str
    cliVersion: str
    startedAt: float


class SessionLinkInfo(TypedDict):
    inSession: bool
    conversationId: str
    projectId: str
    lsAddress: str
    attachment: str


class BridgeStatus(TypedDict):
    ok: bool
    agyBin: str
    cliVersion: str
    settingsPath: str
    sharedServer: str
    desktopApp: DesktopAppInfo
    server: ServerStatusInfo
    remoteControl: RemoteControlInfo
    hub: HubStatusInfo
    currentSession: SessionLinkInfo
    recommendedAction: str
    recommendations: List[str]


def settings_path(override: Optional[str] = None) -> str:
    """Resolve Antigravity CLI `settings.json` path (honoring `OMO_AGY_SETTINGS_PATH`)."""
    raw = (override or "").strip() or os.environ.get("OMO_AGY_SETTINGS_PATH", "").strip()
    return os.path.expanduser(raw) if raw else os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")


def cache_dir(settings_override: Optional[str] = None) -> str:
    """Return private cache directory beside `settings.json`."""
    return os.path.join(os.path.dirname(os.path.abspath(settings_path(settings_override))), "cache")


def bridge_state_path(settings_override: Optional[str] = None) -> str:
    """Return path to non-secret `gui-bridge-state.json` read by statusline."""
    ov = os.environ.get("OMO_GUI_BRIDGE_STATE_PATH", "").strip()
    return os.path.expanduser(ov) if ov else os.path.join(cache_dir(settings_override), "gui-bridge-state.json")


def hub_state_path(settings_override: Optional[str] = None) -> str:
    """Return owner-only (`0600`) state path for managed `agy --hub` background server."""
    ov = os.environ.get("OMO_GUI_HUB_STATE_PATH", "").strip()
    return os.path.expanduser(ov) if ov else os.path.join(cache_dir(settings_override), "agy-hub-state.json")


def find_agy_bin() -> str:
    """Locate the official `agy` binary across standard user and OS paths."""
    home = os.path.expanduser("~")
    names = ("agy.exe", "agy.cmd", "agy") if os.name == "nt" else ("agy",)
    extra = [os.path.join(home, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin"] if os.name != "nt" else [os.path.join(home, ".local", "bin"), os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), "Microsoft", "WinGet", "Links")]
    for nm in names:
        if hit := shutil.which(nm): return hit
        for d in extra:
            if os.path.isfile(cand := os.path.join(d, nm)): return cand
    return ""


def run_agy(args: List[str], timeout: float = 12.0, agy_bin: str = "") -> Tuple[int, str, str]:
    """Run unmodified official `agy` CLI with bounded timeout and UTF-8 capture."""
    exe = agy_bin or find_agy_bin()
    if not exe: return 127, "", "agy binary not found"
    try:
        proc = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except (OSError, subprocess.SubprocessError) as exc: return 1, "", str(exc)


def parse_server_status(text: str) -> ServerStatusInfo:
    """Parse `agy server status` plain-text output including version skew, auth, and active turns."""
    raw = (text or "").strip()
    def _rx(pat: str) -> str: return m.group(1).strip() if (m := re.search(pat, raw, re.IGNORECASE | re.MULTILINE)) else ""
    st, md, pid_s, act_s, ver, bid, addr, auth, upd_val = (_rx(p) for p in (r"^\s*Status:\s*([A-Za-z0-9_-]+)", r"^\s*Mode:\s*([A-Za-z0-9_-]+)", r"^\s*PID:\s*(\d+)", r"^\s*Active\s+turns?:\s*(\d+)", r"^\s*Version:\s*([^\s]+)", r"^\s*Binary\s+ID:\s*([A-Za-z0-9_-]+)", r"^\s*Address:\s*(https?://[^\s]+)", r"^\s*Auth:\s*([^\r\n]+)", r"^\s*Update:\s*([^\r\n]+)"))
    upd_avail = bool(upd_val and upd_val.lower().startswith("available"))
    titles, in_turns = [], False
    for line in raw.splitlines():
        if re.match(r"^\s*Active\s+turns?:", line, re.IGNORECASE): in_turns = True; continue
        if in_turns:
            if tm := re.match(r"^\s+-\s+(.+?)\s*$", line): titles.append(tm.group(1)[:120])
            elif line.strip(): in_turns = False
    return {"status": st.lower() or "unknown", "mode": md.lower(), "pid": int(pid_s) if pid_s else 0, "activeTurns": int(act_s) if act_s else 0, "activeTurnTitles": titles[:10], "version": ver, "binaryId": bid, "address": addr, "auth": auth, "updateAvailable": upd_avail, "updateHint": upd_val if upd_avail else "", "versionSkew": upd_avail, "raw": raw}


def parse_remote_control_status(text: str) -> RemoteControlInfo:
    """Parse physical daemon-state lines from `agy remote-control status` with clean instanceName."""
    states: set[str] = set()
    name, signed_in = "", False
    for line in (text or "").splitlines():
        if m := re.match(r"^\s*Daemon\s+(?:status|state)\s*[:=][ \t]*(.*)$", line, re.IGNORECASE):
            d_val = m.group(1).strip().lower()
            states.add("running" if d_val in ("running", "active") else ("stopped" if d_val in ("not running", "stopped", "inactive") else "unknown"))
        elif (im := re.match(r"^\s*Instance\s+name\s*[:=][ \t]*(.*)$", line, re.IGNORECASE)) and not name:
            raw_name = re.sub(r"\s*\(find it at\s+https?://[^)]+\)\s*$", "", im.group(1).strip(), flags=re.IGNORECASE).strip()
            if raw_name and not raw_name.lower().startswith("not assigned"): name = raw_name
        elif (sm := re.match(r"^\s*Signed\s+in\s+as\s*[:=][ \t]*(.+)$", line, re.IGNORECASE)) and sm.group(1).strip() and not sm.group(1).strip().lower().startswith("not "):
            signed_in = True
    state = "running" if states == {"running"} else ("stopped" if states == {"stopped"} else "unknown")
    return {"running": "running" in states, "state": state, "instanceName": name, "signedIn": signed_in, "raw": (text or "").strip()}


def read_live_hub_state(settings_override: Optional[str] = None) -> HubStatusInfo:
    """Non-mutating read of managed `agy --hub` state verifying live process identity."""
    sp = hub_state_path(settings_override)
    empty: HubStatusInfo = {"running": False, "pid": 0, "port": 0, "urlRedacted": "", "serverVersion": "", "cliVersion": "", "startedAt": 0.0}
    if not os.path.isfile(sp): return empty
    try: doc = json.load(open(sp, "r", encoding="utf-8", errors="ignore"))
    except (OSError, ValueError): return empty
    if not isinstance(doc, dict): return empty
    pid = int(doc["pid"]) if isinstance(doc.get("pid"), int) and not isinstance(doc.get("pid"), bool) else 0
    port = int(doc["port"]) if isinstance(doc.get("port"), int) and not isinstance(doc.get("port"), bool) else 0
    if pid > 0 and gui_hub_proc.verify_hub_process(pid, port, str(doc.get("cmdHint") or "")) == "verified":
        return {"running": True, "pid": pid, "port": port, "urlRedacted": f"http://localhost:{port}/#t=<redacted>" if port else "", "serverVersion": str(doc.get("serverVersion") or ""), "cliVersion": str(doc.get("cliVersion") or ""), "startedAt": float(doc.get("startedAt") or 0.0)}
    return empty


def probe_current_session(settings_override: Optional[str] = None) -> SessionLinkInfo:
    """Inspect active Antigravity session env vars and whether it uses the shared CLI server."""
    cid, pid, addr = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip(), os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip(), os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    attach = "none"
    if cid or addr:
        attach = "standalone"
        srv_file = os.path.join(os.path.dirname(os.path.abspath(settings_path(settings_override))), "daemon", "cli-server.json")
        if os.path.isfile(srv_file) and addr:
            try:
                sdoc = json.load(open(srv_file, "r", encoding="utf-8", errors="ignore"))
                sport = str(sdoc.get("httpPort") or sdoc.get("port") or "") if isinstance(sdoc, dict) else ""
                if sport and addr.endswith(f":{sport}"):
                    attach = "shared-server"
            except (OSError, ValueError):
                attach = "standalone"
    return {"inSession": bool(cid), "conversationId": cid, "projectId": pid, "lsAddress": addr, "attachment": attach}


def _read_settings_dict(s_path: str) -> Dict[str, Union[str, int, float, bool, list, dict, None]]:
    try:
        obj = json.load(open(s_path, "r", encoding="utf-8-sig")) if os.path.isfile(s_path) else None
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_private_json(path: str, payload: Mapping[str, Union[str, int, float, bool, list, dict, None]]) -> Tuple[bool, str]:
    return gui_hub_proc.write_private_json_strict(path, payload)


def probe_bridge_status(settings_override: Optional[str] = None, persist_cache: bool = True) -> BridgeStatus:
    """Collect full official CLI <-> GUI bridge diagnostics and persist statusline summary."""
    s_path = settings_path(settings_override)
    shared_srv = str(_read_settings_dict(s_path).get("sharedServer") or "off").strip().lower()
    agy_bin = find_agy_bin()
    _, v_out, _ = run_agy(["--version"], timeout=5.0, agy_bin=agy_bin) if agy_bin else (127, "", "")
    s_rc, s_out, s_err = run_agy(["server", "status"], timeout=6.0, agy_bin=agy_bin) if agy_bin else (127, "", "")
    _, r_out, r_err = run_agy(["remote-control", "status"], timeout=6.0, agy_bin=agy_bin) if agy_bin else (127, "", "")
    app_info, srv_info, rc_info = detect_desktop_app(), parse_server_status(s_out or s_err), parse_remote_control_status(r_out or r_err)
    if s_rc != 0 and srv_info["status"] != "stopped":
        srv_info["status"] = "unknown"
    cli_ver_str = v_out.strip()
    cli_sem, srv_sem = parse_semver(cli_ver_str), parse_semver(srv_info["version"])
    if srv_info["status"] == "running" and (srv_info["updateAvailable"] or (cli_sem and srv_sem and cli_sem != srv_sem)):
        srv_info["versionSkew"] = True
    hub_info, sess_info = read_live_hub_state(settings_override), probe_current_session(settings_override)
    recs: List[str] = []
    sb_st = app_info["sidebarStatus"]
    if srv_info["versionSkew"]:
        rec_action = "restart_required"
        recs.append(f"Shared server binary skew detected (daemon v{srv_info['version'] or '?'} vs CLI {cli_ver_str or '?'}); run `agy-omo gui restart` (or `--force` / `--wait`) when active turns finish.")
    elif rc_info["running"] and shared_srv in ("attach", "auto-start") and sb_st in ("supported", "unknown"):
        rec_action = "ready"
        recs.append("Remote Control shared server is ready locally (`sharedServer` + `agy remote-control` running); confirm pairing in Antigravity Desktop App v2.43.0+ sidebar or antigravity.google.com.")
        if sb_st == "unknown":
            recs.append(app_info["updateHint"])
    elif sb_st == "unsupported":
        rec_action = "hub_and_update_app"
        recs.extend([app_info["updateHint"], "Run `agy-omo gui hub` to open Antigravity 2.43+ visual Web GUI immediately over local CLI conversations."])
        if not rc_info["running"] or shared_srv == "off":
            recs.append("Run `agy-omo gui connect` to pre-enable `sharedServer: auto-start` + `agy remote-control` for future sessions & Web/Mobile/v2.43+ Desktop sidebar.")
    elif not rc_info["running"] or shared_srv == "off":
        rec_action = "connect"
        recs.extend(["Run `agy-omo gui connect` to enable `sharedServer: auto-start` + `agy remote-control` live sync.", "Or run `agy-omo gui hub` for zero-cloud local browser GUI on http://localhost:4400."])
    else:
        rec_action = "hub" if not app_info["installed"] else "ready"
        recs.append("Remote Control shared server is ready locally; open Antigravity App or antigravity.google.com, or run `agy-omo gui hub`.")
    if sess_info["attachment"] == "standalone":
        recs.append("Current session is standalone: run `/remote-control` inside this TUI for a live link now, or `/gui handoff` to open Desktop App with context.")
    res: BridgeStatus = {"ok": bool(agy_bin), "agyBin": agy_bin, "cliVersion": cli_ver_str, "settingsPath": s_path, "sharedServer": shared_srv, "desktopApp": app_info, "server": srv_info, "remoteControl": rc_info, "hub": hub_info, "currentSession": sess_info, "recommendedAction": rec_action, "recommendations": recs}
    if persist_cache and (not os.environ.get("PYTEST_CURRENT_TEST", "").strip() or os.environ.get("OMO_GUI_BRIDGE_STATE_PATH", "").strip()):
        _write_private_json(bridge_state_path(settings_override), {"ts": time.time(), "sharedServer": shared_srv, "remoteControlRunning": rc_info["running"], "instanceName": rc_info["instanceName"], "serverMode": srv_info["mode"], "serverSkew": srv_info["versionSkew"], "serverVersion": srv_info["version"], "cliVersion": cli_ver_str, "activeTurns": srv_info["activeTurns"], "hubRunning": hub_info["running"], "hubPort": hub_info["port"], "hubPid": hub_info["pid"]})
    return res


def enable_live_sync(
    name: Optional[str] = None, start_daemon: bool = True, restart_local_server: bool = False, settings_override: Optional[str] = None
) -> Dict[str, Union[bool, str, BridgeStatus]]:
    """Configure `sharedServer=auto-start` and start official `agy remote-control` daemon safely (rolling back on failure)."""
    s_path, agy_bin = settings_path(settings_override), find_agy_bin()
    if start_daemon and not agy_bin:
        return {"ok": False, "message": "agy binary not found", "status": probe_bridge_status(settings_override)}
    prev_shared = _read_settings_dict(s_path).get("sharedServer")
    fp.update_json_file(s_path, lambda obj: {**obj, "sharedServer": "auto-start"})
    if not start_daemon:
        return {"ok": True, "message": "sharedServer=auto-start saved (daemon skipped)", "status": probe_bridge_status(settings_override)}
    _, s_out, s_err = run_agy(["server", "status"], timeout=6.0, agy_bin=agy_bin)
    srv = parse_server_status(s_out or s_err)
    if srv["status"] == "running" and srv["mode"] == "local":
        if srv["activeTurns"] > 0 and not restart_local_server:
            return {"ok": False, "message": f"local shared server has {srv['activeTurns']} active turn(s); re-run with `--restart-server` after turns finish", "status": probe_bridge_status(settings_override)}
        run_agy(["server", "stop"], timeout=10.0, agy_bin=agy_bin)
    rc_args = ["remote-control", "start"] + (["--name", name.strip()] if (name and name.strip()) else [])
    rc_code, rc_out, rc_err = run_agy(rc_args, timeout=20.0, agy_bin=agy_bin)
    if rc_code != 0:
        fp.update_json_file(s_path, lambda obj: (obj if obj.get("sharedServer") != "auto-start" else ({**obj, "sharedServer": prev_shared} if prev_shared is not None else {k: v for k, v in obj.items() if k != "sharedServer"})))
    msg = (rc_out or rc_err).strip() or ("remote-control started" if rc_code == 0 else "remote-control start failed")
    return {"ok": rc_code == 0, "message": msg, "status": probe_bridge_status(settings_override)}


def disable_live_sync(stop_daemon: bool = True, settings_override: Optional[str] = None) -> Dict[str, Union[bool, str, BridgeStatus]]:
    """Stop official `agy remote-control` daemon, confirm stopped state, and reset `sharedServer=off`."""
    s_path, msg_parts, ok = settings_path(settings_override), [], True
    if stop_daemon:
        agy_bin = find_agy_bin()
        if not agy_bin:
            return {"ok": False, "message": "agy binary not found", "status": probe_bridge_status(settings_override)}
        rc_code, rc_out, rc_err = run_agy(["remote-control", "stop"], timeout=15.0, agy_bin=agy_bin)
        msg_parts.append((rc_out or rc_err).strip() or f"remote-control stop rc={rc_code}")
        st_rc, st_out, st_err = run_agy(["remote-control", "status"], timeout=6.0, agy_bin=agy_bin)
        st_info = parse_remote_control_status((st_out or st_err or "").strip())
        if st_rc != 0 or st_info["state"] != "stopped":
            ok = False
            msg_parts.append("remote-control daemon is still running" if st_info["running"] else "daemon stop not confirmed")
    if ok:
        fp.update_json_file(s_path, lambda obj: {**obj, "sharedServer": "off"})
        msg_parts.append("sharedServer=off")
    return {"ok": ok, "message": "; ".join(p for p in msg_parts if p), "status": probe_bridge_status(settings_override)}
