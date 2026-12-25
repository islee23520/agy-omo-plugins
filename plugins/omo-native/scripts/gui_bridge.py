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

import full_permissions as fp  # noqa: E402
import gui_handoff  # noqa: E402
import gui_hub_proc  # noqa: E402
from gui_handoff import (  # noqa: E402, F401
    MIN_SIDEBAR_APP_STR,
    MIN_SIDEBAR_APP_VERSION,
    DesktopAppInfo,
    HandoffResult,
    build_handoff_payload,
    detect_desktop_app,
    fetch_current_conversation_meta,
    open_target,
    parse_semver,
)

DEFAULT_HUB_PORT: Final[int] = 4400
VALID_SHARED_SERVER: Final[Tuple[str, ...]] = ("off", "attach", "auto-start")


class ServerStatusInfo(TypedDict):
    status: str
    mode: str
    pid: int
    activeTurns: int
    raw: str


class RemoteControlInfo(TypedDict):
    running: bool
    state: str
    instanceName: str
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
        hit = shutil.which(nm)
        if hit:
            return hit
        for d in extra:
            cand = os.path.join(d, nm)
            if os.path.isfile(cand):
                return cand
    return ""


def run_agy(args: List[str], timeout: float = 12.0, agy_bin: str = "") -> Tuple[int, str, str]:
    """Run unmodified official `agy` CLI with bounded timeout and UTF-8 capture."""
    exe = agy_bin or find_agy_bin()
    if not exe:
        return 127, "", "agy binary not found"
    try:
        proc = subprocess.run([exe, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def parse_server_status(text: str) -> ServerStatusInfo:
    """Parse `agy server status` plain-text output."""
    st_m = re.search(r"(?im)^\s*Status:\s*([A-Za-z0-9_-]+)", text or "")
    md_m = re.search(r"(?im)^\s*Mode:\s*([A-Za-z0-9_-]+)", text or "")
    pid_m = re.search(r"(?im)^\s*PID:\s*(\d+)", text or "")
    act_m = re.search(r"(?im)^\s*Active\s+turns?:\s*(\d+)", text or "")
    return {"status": st_m.group(1).lower() if st_m else "unknown", "mode": md_m.group(1).lower() if md_m else "", "pid": int(pid_m.group(1)) if pid_m else 0, "activeTurns": int(act_m.group(1)) if act_m else 0, "raw": (text or "").strip()}


def parse_remote_control_status(text: str) -> RemoteControlInfo:
    """Parse physical daemon-state lines from `agy remote-control status` with exact state matching."""
    states: set[str] = set()
    name = ""
    for line in (text or "").splitlines():
        m = re.match(r"^\s*Daemon\s+(?:status|state)\s*[:=][ \t]*(.*)$", line, re.IGNORECASE)
        if m:
            d_val = m.group(1).strip().lower()
            if d_val in ("running", "active"):
                states.add("running")
            elif d_val in ("not running", "stopped", "inactive"):
                states.add("stopped")
            else:
                states.add("unknown")
            continue
        im = re.match(r"^\s*Instance\s+name\s*[:=][ \t]*(.*)$", line, re.IGNORECASE)
        if im and not name:
            raw_name = im.group(1).strip()
            if raw_name and not raw_name.lower().startswith("not assigned"):
                name = raw_name
    state = "running" if states == {"running"} else ("stopped" if states == {"stopped"} else "unknown")
    return {"running": "running" in states, "state": state, "instanceName": name, "raw": (text or "").strip()}


def read_live_hub_state(settings_override: Optional[str] = None) -> HubStatusInfo:
    """Non-mutating read of managed `agy --hub` state verifying live process identity."""
    sp = hub_state_path(settings_override)
    empty: HubStatusInfo = {"running": False, "pid": 0, "port": 0, "urlRedacted": "", "serverVersion": "", "cliVersion": "", "startedAt": 0.0}
    if not os.path.isfile(sp):
        return empty
    try:
        doc = json.load(open(sp, "r", encoding="utf-8", errors="ignore"))
    except (OSError, ValueError):
        return empty
    if not isinstance(doc, dict):
        return empty
    pid = int(doc["pid"]) if isinstance(doc.get("pid"), int) and not isinstance(doc.get("pid"), bool) else 0
    port = int(doc["port"]) if isinstance(doc.get("port"), int) and not isinstance(doc.get("port"), bool) else 0
    cmd_hint = str(doc.get("cmdHint") or "")
    if pid > 0 and gui_hub_proc.verify_hub_process(pid, port, cmd_hint) == "verified":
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
    _, s_out, s_err = run_agy(["server", "status"], timeout=6.0, agy_bin=agy_bin) if agy_bin else (127, "", "")
    _, r_out, r_err = run_agy(["remote-control", "status"], timeout=6.0, agy_bin=agy_bin) if agy_bin else (127, "", "")
    app_info, srv_info, rc_info = detect_desktop_app(), parse_server_status(s_out or s_err), parse_remote_control_status(r_out or r_err)
    hub_info, sess_info = read_live_hub_state(settings_override), probe_current_session(settings_override)
    recs: List[str] = []
    sb_st = app_info["sidebarStatus"]
    if rc_info["running"] and shared_srv in ("attach", "auto-start") and sb_st in ("supported", "unknown"):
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
    res: BridgeStatus = {"ok": bool(agy_bin), "agyBin": agy_bin, "cliVersion": v_out.strip(), "settingsPath": s_path, "sharedServer": shared_srv, "desktopApp": app_info, "server": srv_info, "remoteControl": rc_info, "hub": hub_info, "currentSession": sess_info, "recommendedAction": rec_action, "recommendations": recs}
    if persist_cache and (not os.environ.get("PYTEST_CURRENT_TEST", "").strip() or os.environ.get("OMO_GUI_BRIDGE_STATE_PATH", "").strip()):
        _write_private_json(bridge_state_path(settings_override), {"ts": time.time(), "sharedServer": shared_srv, "remoteControlRunning": rc_info["running"], "instanceName": rc_info["instanceName"], "serverMode": srv_info["mode"], "hubRunning": hub_info["running"], "hubPort": hub_info["port"], "hubPid": hub_info["pid"]})
    return res


def enable_live_sync(
    name: Optional[str] = None, start_daemon: bool = True, restart_local_server: bool = False, settings_override: Optional[str] = None
) -> Dict[str, Union[bool, str, BridgeStatus]]:
    """Configure `sharedServer=auto-start` and start official `agy remote-control` daemon safely."""
    s_path, agy_bin = settings_path(settings_override), find_agy_bin()
    if start_daemon and not agy_bin:
        return {"ok": False, "message": "agy binary not found", "status": probe_bridge_status(settings_override)}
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
