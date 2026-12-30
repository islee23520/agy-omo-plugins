#!/usr/bin/env python3
"""Extended official Antigravity CLI <-> GUI sync ops: restart, pair, settings, metadata, links & fleet."""
from __future__ import annotations

import hashlib, json, os, re, subprocess, sys, urllib.parse  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import full_permissions as fp, gui_bridge as gb, gui_handoff as gh  # noqa: E401, E402

JsonVal = Union[None, bool, int, float, str, list, dict]
JsonMap = Dict[str, JsonVal]
_HOSTNAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$")


def config_json_path(override: Optional[str] = None) -> str:
    """Resolve `~/.gemini/config/config.json` path (honoring `OMO_GEMINI_CONFIG_PATH`)."""
    raw = (override or "").strip() or os.environ.get("OMO_GEMINI_CONFIG_PATH", "").strip()
    return os.path.expanduser(raw) if raw else os.path.join(os.path.expanduser("~"), ".gemini", "config", "config.json")


def _parse_bool_arg(raw: Optional[str]) -> Optional[bool]:
    if raw is None: return None
    low = raw.strip().lower()
    return True if low in ("1", "true", "on", "yes") else (False if low in ("0", "false", "off", "no") else None)


def restart_shared_server(wait: bool = False, force: bool = False, settings_override: Optional[str] = None) -> JsonMap:
    """Safely restart the confirmed shared CLI server or `agy remote-control` daemon to clear binary skew."""
    if wait and force: return {"ok": False, "error": "`--wait` and `--force` are mutually exclusive"}
    if not (agy_bin := gb.find_agy_bin()): return {"ok": False, "error": "agy binary not found"}
    st = gb.probe_bridge_status(settings_override, persist_cache=False)
    srv, rc = st["server"], st["remoteControl"]
    if srv["status"] != "running":
        hint = "run `agy-omo gui connect` (remote-control) or `agy server start` (local)" if srv["status"] == "stopped" else "refusing blind restart/start"
        return {"ok": False, "error": f"shared CLI server status is {srv['status']!r}; {hint}", "status": st}
    if srv["activeTurns"] > 0 and not force and not wait:
        return {"ok": False, "blockedByActiveTurns": True, "activeTurns": srv["activeTurns"], "activeTurnTitles": srv["activeTurnTitles"], "error": f"{srv['activeTurns']} active turn(s) running on shared server; re-run with `--wait` or `--force`", "status": st}
    if srv["mode"] == "remote-control":
        if wait: return {"ok": False, "error": "`--wait` is only supported for local mode (`agy server restart --wait`); wait for active turns to finish or pass `--force`", "activeTurns": srv["activeTurns"], "status": st}
        st_rc, st_out, st_err = gb.run_agy(["remote-control", "stop"], timeout=15.0, agy_bin=agy_bin)
        if st_rc != 0: return {"ok": False, "mode": "remote-control", "error": (st_err or st_out).strip() or f"remote-control stop rc={st_rc}", "status": gb.probe_bridge_status(settings_override)}
        up_rc, up_out, up_err = gb.run_agy(["remote-control", "start"] + (["--name", rc["instanceName"]] if rc["instanceName"] else []), timeout=20.0, agy_bin=agy_bin)
        after = gb.probe_bridge_status(settings_override)
        return {"ok": up_rc == 0 and not after["server"]["versionSkew"], "mode": "remote-control", "message": (up_out or up_err).strip() or "remote-control restarted", "status": after}
    if srv["mode"] == "local":
        code, out, err = gb.run_agy(["server", "restart"] + (["--force"] if force else (["--wait"] if wait else [])), timeout=(120.0 if wait else 20.0), agy_bin=agy_bin)
        after = gb.probe_bridge_status(settings_override)
        return {"ok": code == 0 and not after["server"]["versionSkew"], "mode": "local", "message": (out or err).strip() or "server restarted", "status": after}
    return {"ok": False, "error": f"unrecognized shared server mode {srv['mode']!r}; refusing to restart wrong daemon", "status": st}


def pair_remote_control(no_qr: bool = True) -> JsonMap:
    """Run official `agy remote-control pair` (for Business / paired devices)."""
    agy_bin = gb.find_agy_bin()
    if not agy_bin:
        return {"ok": False, "error": "agy binary not found"}
    args = ["remote-control", "pair"] + (["--no-qr"] if no_qr else [])
    code, out, err = gb.run_agy(args, timeout=15.0, agy_bin=agy_bin)
    return {"ok": code == 0, "output": (out or err).strip(), **({} if code == 0 else {"error": (err or out).strip() or f"pair rc={code}"})}


def unpair_remote_control(device_num: str) -> JsonMap:
    """Run official `agy remote-control unpair <num>`."""
    num = (device_num or "").strip()
    if not num.isdigit():
        return {"ok": False, "error": "unpair requires a numeric device index from `agy remote-control status`"}
    agy_bin = gb.find_agy_bin()
    if not agy_bin:
        return {"ok": False, "error": "agy binary not found"}
    code, out, err = gb.run_agy(["remote-control", "unpair", num], timeout=15.0, agy_bin=agy_bin)
    return {"ok": code == 0, "message": (out or err).strip() or f"unpaired #{num}", **({} if code == 0 else {"error": (err or out).strip()})}


def update_gui_settings(
    shared_server: Optional[str] = None,
    agent_view_on_start: Optional[str] = None,
    show_headless: Optional[str] = None,
    hostname: Optional[str] = None,
    settings_override: Optional[str] = None,
    config_override: Optional[str] = None,
) -> JsonMap:
    """Read or update official Antigravity sync settings (`settings.json` + `~/.gemini/config/config.json`)."""
    s_path, c_path = gb.settings_path(settings_override), config_json_path(config_override)
    s_updates: Dict[str, Union[str, bool]] = {}
    if shared_server is not None:
        sv = shared_server.strip().lower()
        if sv not in gb.VALID_SHARED_SERVER:
            return {"ok": False, "error": f"invalid --shared-server {shared_server!r}; expected off|attach|auto-start"}
        s_updates["sharedServer"] = sv
    for key, raw in (("agentViewOnStart", agent_view_on_start), ("showHeadlessSessions", show_headless)):
        if raw is not None:
            parsed = _parse_bool_arg(raw)
            if parsed is None:
                return {"ok": False, "error": f"invalid boolean for {key}: {raw!r}; use on|off|true|false"}
            s_updates[key] = parsed
    c_updates: Dict[str, str] = {}
    if hostname is not None:
        hn = hostname.strip()
        if hn and not _HOSTNAME_RE.match(hn):
            return {"ok": False, "error": f"invalid cliRemoteControlHostname {hn!r}"}
        c_updates["cliRemoteControlHostname"] = hn
    if s_updates:
        fp.update_json_file(s_path, lambda obj: {**obj, **s_updates})
    if c_updates:
        fp.update_json_file(c_path, lambda obj: ({**obj, **c_updates} if c_updates["cliRemoteControlHostname"] else {k: v for k, v in obj.items() if k != "cliRemoteControlHostname"}))
    cur_s, cur_c = gb._read_settings_dict(s_path), gb._read_settings_dict(c_path)
    return {
        "ok": True, "settingsPath": s_path, "configPath": c_path,
        "sharedServer": str(cur_s.get("sharedServer") or "off"),
        "agentViewOnStart": bool(cur_s.get("agentViewOnStart", False)),
        "showHeadlessSessions": bool(cur_s.get("showHeadlessSessions", False)),
        "cliRemoteControlHostname": str(cur_c.get("cliRemoteControlHostname") or ""),
        "updated": list(s_updates.keys()) + list(c_updates.keys()),
    }


def _git_repo_and_branch(cwd: str) -> Tuple[str, str]:
    repo = os.path.basename(os.path.abspath(cwd or os.getcwd())) or "workspace"
    try:
        res = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=2.0)
        branch = res.stdout.strip() if res.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        branch = ""
    return repo, branch


def sync_conversation_metadata(
    title: Optional[str] = None,
    tags: Optional[List[str]] = None,
    pinned: Optional[bool] = None,
    starred: Optional[bool] = None,
    archived: Optional[bool] = None,
    auto: bool = False,
    cwd: Optional[str] = None,
) -> JsonMap:
    """Sync active CLI conversation title/tags/flags to Desktop App sidebar & Agent View via `ConversationService`."""
    work_dir = os.path.abspath(cwd or os.getcwd())
    ann: Dict[str, Union[str, bool, List[str]]] = {}
    if auto:
        existing = gh.fetch_current_conversation_meta()
        if not existing.get("_loaded"):
            return {"ok": False, "error": "failed to read current conversation metadata; refusing to overwrite existing tags/title"}
        repo, branch = _git_repo_and_branch(work_dir)
        cur_tags = list(existing.get("tags") or []) if isinstance(existing.get("tags"), list) else []
        auto_tags = [t for t in (f"repo:{repo}", (f"branch:{branch}" if branch and branch != "HEAD" else ""), "cli-sync") if t]
        merged = list(dict.fromkeys([*cur_tags, *auto_tags, *(t.strip() for t in (tags or []) if t.strip())]))
        if merged:
            ann["tags"] = merged
        if title:
            ann["title"] = title.strip()[:140]
        elif not existing.get("title"):
            summ = str(existing.get("summary") or "").strip()
            ann["title"] = f"[{repo}] {summ[:90]}" if summ else f"[{repo}] CLI session"
    else:
        if title is not None and title.strip():
            ann["title"] = title.strip()[:140]
        if tags:
            ann["tags"] = list(dict.fromkeys(t.strip() for t in tags if t.strip()))
    for k, v in (("pinned", pinned), ("starred", starred), ("archived", archived)):
        if v is not None:
            ann[k] = v
    return dict(gh.update_conversation_annotations(ann))


def build_session_links(cwd: Optional[str] = None, settings_override: Optional[str] = None) -> JsonMap:
    """Return official Desktop App `antigravity://` handoff link + Web/Mobile Remote Control URL."""
    st = gb.probe_bridge_status(settings_override, persist_cache=False)
    cid, inst = st["currentSession"]["conversationId"], st["remoteControl"]["instanceName"]
    handoff = gh.build_handoff_payload(cwd=cwd, open_app=False)
    rc_url = (f"https://antigravity.google.com/r/{urllib.parse.quote(inst, safe='')}?p={urllib.parse.quote(f'c/{cid}', safe='')}" if (inst and cid) else (f"https://antigravity.google.com/r/{urllib.parse.quote(inst, safe='')}" if inst else ""))
    return {
        "ok": True, "conversationId": cid, "attachment": st["currentSession"]["attachment"],
        "liveSyncReady": bool(st["remoteControl"]["running"] and st["currentSession"]["attachment"] == "shared-server" and not st["server"]["versionSkew"]),
        "versionSkew": st["server"]["versionSkew"],
        "desktopDeepLink": handoff["url"], "remoteControlUrl": rc_url,
        "hubUrlRedacted": st["hub"]["urlRedacted"],
    }


_REMOTE_PROBE_PY: Final[str] = (
    "import json,os,re,shutil,subprocess;"
    "p=os.path.expanduser('~/.gemini/antigravity-cli/settings.json');"
    "s=json.load(open(p,encoding='utf-8-sig')) if os.path.isfile(p) else {};"
    "b=shutil.which('agy') or os.path.expanduser('~/.local/bin/agy');"
    "run=lambda a: subprocess.run([b,*a],capture_output=True,text=True,timeout=8).stdout if (b and os.path.isfile(b)) else '';"
    "v=run(['--version']).strip(); sv=run(['server','status']); rc=run(['remote-control','status']);"
    "sm=re.search(r'(?im)^\\s*Version:\\s*(\\S+)',sv); um=re.search(r'(?im)^\\s*Update:\\s*available',sv);"
    "rm=re.search(r'(?im)^\\s*Daemon\\s+(?:status|state)\\s*[:=]\\s*(running|active)',rc);"
    "print(json.dumps({'cliVersion':v,'serverVersion':sm.group(1) if sm else '','sharedServer':s.get('sharedServer','off'),'remoteControlRunning':bool(rm),'versionSkew':bool(um or (sm and v and sm.group(1) not in v))}))"
)


def probe_fleet_sync_status(anonymize: bool = False) -> JsonMap:
    """Inspect Antigravity CLI <-> GUI sync health across local and connected `hc` fleet hosts."""
    local_st = gb.probe_bridge_status(persist_cache=False)
    hosts: List[JsonMap] = [{
        "host": "local", "ok": local_st["ok"], "cliVersion": local_st["cliVersion"],
        "serverVersion": local_st["server"]["version"], "sharedServer": local_st["sharedServer"],
        "remoteControlRunning": local_st["remoteControl"]["running"], "versionSkew": local_st["server"]["versionSkew"],
    }]
    machines: List[JsonMap] = []
    disc_err = ""
    try:
        import hc_fleet_transport as tr  # noqa: PLC0415

        try:
            machines = tr.list_machines()
        except (tr.FleetDeployError, OSError, ValueError, subprocess.SubprocessError) as exc:
            disc_err = type(exc).__name__
    except ImportError as exc:
        disc_err = type(exc).__name__
    for m in machines:
        name = str(m.get("name") or "")
        if not name or m.get("state") != "connected":
            continue
        label = f"host-{hashlib.sha256(name.encode('utf-8')).hexdigest()[:8]}" if anonymize else name
        try:
            proc = subprocess.run(["hc", "exec", "--on", name, "--", "python3", "-c", _REMOTE_PROBE_PY], capture_output=True, text=True, timeout=15.0)
            if proc.returncode != 0:
                proc = subprocess.run(["hc", "exec", "--on", name, "--", "python", "-c", _REMOTE_PROBE_PY], capture_output=True, text=True, timeout=15.0)
            doc = json.loads((proc.stdout or "").strip().splitlines()[-1]) if proc.returncode == 0 and (proc.stdout or "").strip() else None
            hosts.append({"host": label, "ok": isinstance(doc, dict), **(doc if isinstance(doc, dict) else {"error": f"probe exit={proc.returncode}"})})
        except subprocess.TimeoutExpired:
            hosts.append({"host": label, "ok": False, "error": "probe timeout"})
        except subprocess.SubprocessError:
            hosts.append({"host": label, "ok": False, "error": "probe subprocess error"})
        except OSError:
            hosts.append({"host": label, "ok": False, "error": "probe os error"})
        except ValueError:
            hosts.append({"host": label, "ok": False, "error": "probe json parse error"})
    skewed = [str(h["host"]) for h in hosts if h.get("versionSkew")]
    return {"ok": True, "count": len(hosts), "skewedHosts": skewed, "hosts": hosts, **({"discoveryError": disc_err} if disc_err else {})}


def _flag_val(tokens: List[str], flag: str) -> str:
    for i, tok in enumerate(tokens):
        if tok == flag and i + 1 < len(tokens): return tokens[i + 1]
        if tok.startswith(flag + "="): return tok.split("=", 1)[1]
    return ""


def dispatch_sync_action(head: str, tail: List[str], cwd: Optional[str] = None, settings_override: Optional[str] = None) -> Optional[JsonMap]:
    """Dispatch extended v4.7.0 `agy-omo gui` actions (`restart|pair|unpair|settings|sync-meta|link|fleet`)."""
    if head == "restart":
        return restart_shared_server(wait="--wait" in tail, force="--force" in tail, settings_override=settings_override)
    if head == "pair":
        return pair_remote_control(no_qr="--qr" not in tail)
    if head == "unpair":
        return unpair_remote_control(next((t for t in tail if not t.startswith("-")), ""))
    if head == "settings":
        has_hn = any(t == "--hostname" or t.startswith("--hostname=") for t in tail)
        return update_gui_settings(
            shared_server=_flag_val(tail, "--shared-server") or None,
            agent_view_on_start=_flag_val(tail, "--agent-view-on-start") or None,
            show_headless=_flag_val(tail, "--show-headless") or None,
            hostname=(_flag_val(tail, "--hostname") if has_hn else None),
            settings_override=settings_override,
        )
    if head in ("sync-meta", "tag"):
        raw_tags = _flag_val(tail, "--tags")
        tlist = [t.strip() for t in raw_tags.split(",") if t.strip()] if raw_tags else None
        pin = True if "--pin" in tail else (False if "--unpin" in tail else None)
        star = True if "--star" in tail else (False if "--unstar" in tail else None)
        arch = True if "--archive" in tail else (False if "--unarchive" in tail else None)
        title = _flag_val(tail, "--title") or None
        auto = "--auto" in tail or not (raw_tags or title or pin is not None or star is not None or arch is not None)
        return sync_conversation_metadata(title=title, tags=tlist, pinned=pin, starred=star, archived=arch, auto=auto, cwd=cwd)
    if head == "link":
        return build_session_links(cwd=cwd, settings_override=settings_override)
    if head == "fleet":
        return probe_fleet_sync_status(anonymize="--anonymize" in tail)
    return None
