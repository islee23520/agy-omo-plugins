#!/usr/bin/env python3
"""Managed `agy --hub` Web GUI daemon, `agy-omo gui` CLI, and `/gui` PreInvocation hook."""
from __future__ import annotations

import json, os, re, shlex, signal, socket, subprocess, sys, time, webbrowser  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import gui_bridge as gb, gui_hub_proc as ghp, gui_sync_ops as gso  # noqa: E401, E402

GUI_CMD_RE: Final[re.Pattern[str]] = re.compile(r"^\s*/(?:(?:omo-native|skill):)?(gui|gui-connect|app-connect)(?:\s+(.*))?$", re.IGNORECASE)
_HUB_URL_RE: Final[re.Pattern[str]] = re.compile(r"(?i)Open\s+in\s+your\s+browser:\s*(http://(?:localhost|127\.0\.0\.1):(\d+)(?:/#t=[^\s]+)?)")
_HUB_SRV_VER_RE: Final[re.Pattern[str]] = re.compile(r"(?i)Server\s+version:\s*([^\s]+)")
_HUB_CLI_VER_RE: Final[re.Pattern[str]] = re.compile(r"(?i)CLI\s+version:\s*([^\s]+)")
_TOKEN_FRAG_RE: Final[re.Pattern[str]] = re.compile(r"(#t=)[^\s\"'<>]+")

JsonVal = Union[None, bool, int, float, str, list, dict]
JsonMap = Dict[str, JsonVal]


def redact_hub_url(url: str) -> str:
    """Replace any `#t=<token>` fragment in URLs or error text with `#t=<redacted>`."""
    return _TOKEN_FRAG_RE.sub(r"\1<redacted>", str(url or ""))


def _extract_url_from_file(log_path: str, expected_port: int = 0) -> Tuple[str, str, str]:
    try:
        raw = open(log_path, "r", encoding="utf-8", errors="replace").read() if os.path.isfile(log_path) else ""
    except OSError:
        return "", "", ""
    u_m, sv_m, cv_m = _HUB_URL_RE.search(raw), _HUB_SRV_VER_RE.search(raw), _HUB_CLI_VER_RE.search(raw)
    url = u_m.group(1) if (u_m and (expected_port <= 0 or int(u_m.group(2)) == expected_port)) else ""
    return url, (sv_m.group(1) if sv_m else ""), (cv_m.group(1) if cv_m else "")


def _is_port_listening(port: int) -> bool:
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=0.2): return True
        except OSError: continue
    return False


def _ssh_hint(port: int) -> str:
    return f"ssh -L {port}:localhost:{port} <user>@<host>" if any(os.environ.get(k) for k in ("SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY")) else ""


def _read_hub_doc(settings_override: Optional[str] = None) -> Optional[JsonMap]:
    sp = gb.hub_state_path(settings_override)
    try:
        doc = json.load(open(sp, "r", encoding="utf-8", errors="ignore")) if os.path.isfile(sp) else None
        return doc if isinstance(doc, dict) else None
    except (OSError, ValueError):
        return None


def _open_hub_browser(url: str) -> Tuple[bool, str]:
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip(): return False, "skipped in pytest"
    if _ssh_hint(gb.DEFAULT_HUB_PORT): return False, "SSH session detected; forward port with ssh -L"
    try: return bool(webbrowser.open(url)), "browser opened"
    except (OSError, webbrowser.Error, RuntimeError, ValueError) as exc: return False, redact_hub_url(str(exc))


def _doc_pid_port_hint(doc: JsonMap) -> Tuple[int, int, str]:
    pid = int(doc["pid"]) if isinstance(doc.get("pid"), int) and not isinstance(doc.get("pid"), bool) else 0
    port = int(doc["port"]) if isinstance(doc.get("port"), int) and not isinstance(doc.get("port"), bool) else 0
    return pid, port, str(doc.get("cmdHint") or "")


def _remove_paths(*paths: str) -> None:
    for p in paths:
        if p and os.path.isfile(p):
            try: os.remove(p)
            except OSError as exc: sys.stderr.write(f"hub cleanup warning: {exc}\n")


def _reap_failed_proc(proc: subprocess.Popen[bytes], *paths: str) -> None:
    if proc.poll() is None:
        try:
            proc.terminate(); proc.wait(timeout=2.0)
        except (OSError, subprocess.SubprocessError):
            try:
                proc.kill(); proc.wait(timeout=2.0)
            except (OSError, subprocess.SubprocessError) as exc:
                sys.stderr.write(f"hub reap warning: {exc}\n")
    _remove_paths(*paths)


def hub_start(
    port: int = gb.DEFAULT_HUB_PORT, open_browser: bool = True, remote_control: bool = False,
    add_dirs: Optional[List[str]] = None, settings_override: Optional[str] = None, print_token_url: bool = False,
) -> JsonMap:
    """Start or reuse a managed background `agy --hub` server with strict `0600` token hygiene."""
    sp = gb.hub_state_path(settings_override)
    with ghp.hub_lock(sp) as (locked, lock_err):
        if not locked:
            return {"ok": False, "running": False, "error": redact_hub_url(lock_err)}
        doc = _read_hub_doc(settings_override)
        if isinstance(doc, dict):
            r_pid, r_port, r_hint = _doc_pid_port_hint(doc)
            id_st = ghp.verify_hub_process(r_pid, r_port, r_hint) if r_pid > 0 else "mismatch"
            if id_st == "unknown":
                return {"ok": False, "running": True, "pid": r_pid, "port": r_port, "error": f"cannot verify existing hub pid {r_pid}; refusing to overwrite state/token log"}
            if id_st == "verified":
                live_url, _, _ = _extract_url_from_file(str(doc.get("logPath") or ""), r_port)
                opened, omsg = (_open_hub_browser(live_url) if (open_browser and live_url) else (False, "not opened"))
                out: JsonMap = {"ok": True, "reused": True, "running": True, "pid": r_pid, "port": r_port, "urlRedacted": f"http://localhost:{r_port}/#t=<redacted>" if r_port else "", "serverVersion": str(doc.get("serverVersion") or ""), "cliVersion": str(doc.get("cliVersion") or ""), "startedAt": float(doc.get("startedAt") or 0.0), "opened": opened, "openMessage": redact_hub_url(omsg), "sshForward": _ssh_hint(r_port)}
                return {**out, "url": live_url} if (print_token_url and live_url) else out
            try:
                os.remove(sp)
            except OSError as exc:
                return {"ok": False, "running": False, "error": f"failed to clear stale hub state: {exc}"}
        agy_bin = gb.find_agy_bin()
        if not agy_bin:
            return {"ok": False, "running": False, "error": "agy binary not found"}
        target_port = int(port) if int(port) > 0 else gb.DEFAULT_HUB_PORT
        if _is_port_listening(target_port):
            return {"ok": False, "running": False, "port": target_port, "error": f"port {target_port} is already in use"}
        ok_dir, hub_dir, dir_err = ghp.ensure_private_hub_dir(sp)
        if not ok_dir:
            return {"ok": False, "running": False, "port": target_port, "error": dir_err}
        log_p = os.path.join(hub_dir, f"agy-hub-{target_port}.log")
        fd, fd_err = ghp.open_private_log(log_p)
        if fd is None:
            return {"ok": False, "running": False, "port": target_port, "error": fd_err}
        cmd = [agy_bin, "--hub", "--hub-port", str(target_port), *(["--remote-control"] if remote_control else []), *(x for d in (add_dirs or ()) if d.strip() for x in ("--add-dir", d.strip()))]
        kw: Dict[str, Union[bool, int]] = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)} if os.name == "nt" else {"start_new_session": True}
        with os.fdopen(fd, "wb") as lf:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=lf, stderr=subprocess.STDOUT, close_fds=True, **kw)
        url, srv_v, cli_v, ready, deadline = "", "", "", False, time.monotonic() + 8.0
        while time.monotonic() < deadline and proc.poll() is None:
            url, srv_v, cli_v = _extract_url_from_file(log_p, target_port)
            if url and _is_port_listening(target_port) and proc.poll() is None:
                ready = True; break
            time.sleep(0.08)
        if not ready or proc.poll() is not None:
            raw_full = open(log_p, "r", encoding="utf-8", errors="replace").read().strip() if os.path.isfile(log_p) else ""
            safe_err = redact_hub_url(raw_full)[-300:]
            _reap_failed_proc(proc, log_p)
            return {"ok": False, "running": False, "port": target_port, "error": safe_err or f"agy --hub failed to start (rc={proc.poll()})"}
        ok_w, w_err = ghp.write_private_json_strict(sp, {"pid": proc.pid, "port": target_port, "logPath": log_p, "cmdHint": os.path.basename(agy_bin), "serverVersion": srv_v, "cliVersion": cli_v, "startedAt": time.time()})
        if not ok_w:
            _reap_failed_proc(proc, log_p, sp)
            return {"ok": False, "running": False, "port": target_port, "error": f"failed to write hub state: {w_err}"}
        gb.probe_bridge_status(settings_override, persist_cache=True)
        if proc.poll() is not None or not _is_port_listening(target_port):
            _reap_failed_proc(proc, log_p, sp)
            gb.probe_bridge_status(settings_override, persist_cache=True)
            return {"ok": False, "running": False, "port": target_port, "error": f"agy --hub exited before readiness confirmed (rc={proc.poll()})"}
        opened, omsg = _open_hub_browser(url) if open_browser else (False, "not opened (--no-open)")
        res: JsonMap = {"ok": True, "reused": False, "running": True, "pid": proc.pid, "port": target_port, "urlRedacted": redact_hub_url(url), "serverVersion": srv_v, "cliVersion": cli_v, "opened": opened, "openMessage": redact_hub_url(omsg), "sshForward": _ssh_hint(target_port)}
        return {**res, "url": url} if print_token_url else res


def hub_stop(settings_override: Optional[str] = None) -> JsonMap:
    """Terminate managed `agy --hub` only after confirmed identity; retain state if indeterminate or alive."""
    sp = gb.hub_state_path(settings_override)
    with ghp.hub_lock(sp) as (locked, lock_err):
        if not locked:
            return {"ok": False, "running": True, "stopped": False, "error": redact_hub_url(lock_err)}
        doc = _read_hub_doc(settings_override) or {}
        pid, port, cmd_hint = _doc_pid_port_hint(doc)
        stopped, err_msg = False, ""
        id_state = ghp.verify_hub_process(pid, port, cmd_hint) if pid > 0 else "mismatch"
        if id_state == "unknown":
            return {"ok": False, "running": True, "pid": pid, "port": port, "stopped": False, "error": f"cannot verify hub process identity for pid {pid}; retaining state"}
        if id_state == "verified":
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=8)
                else:
                    os.kill(pid, signal.SIGTERM)
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline and ghp.verify_hub_process(pid, port, cmd_hint) == "verified":
                        time.sleep(0.05)
                    if ghp.verify_hub_process(pid, port, cmd_hint) == "verified":
                        os.kill(pid, signal.SIGKILL)
                        time.sleep(0.05)
            except (OSError, subprocess.SubprocessError) as exc:
                err_msg = str(exc)
            if ghp.verify_hub_process(pid, port, cmd_hint) != "mismatch":
                return {"ok": False, "running": True, "pid": pid, "port": port, "stopped": False, "error": err_msg or f"hub process {pid} still running after stop"}
            stopped = True
        _remove_paths(sp, str(doc.get("logPath") or ""))
        gb.probe_bridge_status(settings_override, persist_cache=True)
        return {"ok": True, "running": False, "stopped": stopped}


def _parse_flag_val(tokens: List[str], flag: str, default: str = "") -> str:
    for i, tok in enumerate(tokens):
        if tok == flag and i + 1 < len(tokens): return tokens[i + 1]
        if tok.startswith(flag + "="): return tok.split("=", 1)[1]
    return default


def execute_gui_action(argv: List[str], cwd: Optional[str] = None, settings_override: Optional[str] = None) -> JsonMap:
    """Execute an `agy-omo gui ...` action and return structured JSON result."""
    clean = [a for a in argv if a != "--json"]
    head, tail = (clean[0].lower() if clean else "status"), clean[1:]
    if head in ("status", "show"):
        return dict(gb.probe_bridge_status(settings_override))
    if head in ("connect", "enable", "on"):
        res = gb.enable_live_sync(name=_parse_flag_val(tail, "--name") or None, start_daemon="--no-daemon" not in tail, restart_local_server="--restart-server" in tail, settings_override=settings_override)
        if "--open-app" in tail and not os.environ.get("PYTEST_CURRENT_TEST", "").strip():
            res["appOpened"], res["appOpenMessage"] = gb.open_target(app_only=True)
        return dict(res)
    if head in ("disconnect", "disable", "off"):
        return dict(gb.disable_live_sync(stop_daemon="--keep-daemon" not in tail, settings_override=settings_override))
    if head == "hub":
        sub = tail[0].lower() if (tail and not tail[0].startswith("-")) else "start"
        if sub == "stop": return hub_stop(settings_override)
        if sub == "status": return {"ok": True, **gb.read_live_hub_state(settings_override)}
        raw_port = _parse_flag_val(tail, "--port", str(gb.DEFAULT_HUB_PORT))
        return hub_start(port=int(raw_port) if raw_port.isdigit() else gb.DEFAULT_HUB_PORT, open_browser="--no-open" not in tail, remote_control="--remote-control" in tail, settings_override=settings_override, print_token_url="--print-url" in tail)
    if head == "handoff":
        prompt = _parse_flag_val(tail, "--prompt") or " ".join(t for t in tail if not t.startswith("-")).strip()
        return dict(gb.build_handoff_payload(custom_prompt=prompt, cwd=cwd, open_app="--no-open" not in tail and not os.environ.get("PYTEST_CURRENT_TEST", "").strip()))
    if head == "app":
        st = gb.probe_bridge_status(settings_override)
        opened, omsg = (False, "skipped (--no-open)") if ("--no-open" in tail or os.environ.get("PYTEST_CURRENT_TEST", "").strip()) else gb.open_target(app_only=True)
        return {"ok": bool(st["desktopApp"]["installed"]), "opened": opened, "openMessage": omsg, "desktopApp": st["desktopApp"], "status": st}
    ext = gso.dispatch_sync_action(head, tail, cwd=cwd, settings_override=settings_override)
    if ext is not None:
        return ext
    return {"ok": False, "error": f"unknown gui action {head!r}; use status|connect|disconnect|restart|pair|unpair|settings|sync-meta|link|fleet|hub|handoff|app"}


def maybe_handle_gui_command(last_input: str, _conv_id: str, cwd: str) -> Optional[str]:
    """Handle `/gui` instantly in `PreInvocation` or emit tailored `ask_question` panel."""
    m = GUI_CMD_RE.match(last_input or "")
    if not m: return None
    rest = (m.group(2) or "").strip()
    if not rest:
        st = gb.probe_bridge_status()
        app, rc, hub = st["desktopApp"], st["remoteControl"], st["hub"]
        app_txt = f"v{app['version']} ({app['sidebarStatus']})" if app["installed"] and app["versionKnown"] else (f"installed ({app['sidebarStatus']})" if app["installed"] else "not installed")
        rc_txt, hub_txt = (f"running ({rc['instanceName'] or 'active'})" if rc["running"] else "off"), (f"running (:{hub['port']})" if hub["running"] else "off")
        return (
            f"[omo-native /gui interactive-panel] Current Antigravity CLI <-> GUI bridge state:\n"
            f"- Desktop App: {app_txt} | sharedServer={st['sharedServer']} | Remote Control={rc_txt} | Local Hub={hub_txt} | Session={st['currentSession']['attachment']}\n"
            f"- Recommended: {st['recommendedAction']} — " + (" ".join(st["recommendations"][:2])) + "\n"
            "- Call `ask_question` immediately (1 focused question) offering: "
            "`(Recommended) hub — 로컬 Antigravity Web GUI 즉시 열기 (agy --hub, 동일 CLI 세션 DB)` (or `connect` first when Desktop App >= 2.43.0), "
            "`connect — 영속 양방향 CLI↔GUI 동기화 켜기 (sharedServer=auto-start + agy remote-control start)`, "
            "`handoff — 현재 CLI 세션 맥락을 Antigravity Desktop App으로 즉시 넘기기 (antigravity://)`, "
            "`app — Antigravity Desktop App 열기/포커스`, `disconnect — 영속 동기화 끄기`, then run `agy-omo gui <choice>`."
        )
    try: tokens = shlex.split(rest)
    except ValueError: tokens = rest.split()
    res = execute_gui_action(tokens, cwd=cwd)
    if not res.get("ok"):
        return f"[omo-native /gui instant-error] {redact_hub_url(str(res.get('error') or res.get('message') or 'failed'))}. Report concisely."
    summary = json.dumps({k: v for k, v in res.items() if k not in ("raw", "url", "prompt", "recommendations")}, ensure_ascii=False)[:420]
    return f"[omo-native /gui instant-applied] {summary}. Confirm concisely in 1-2 lines without extra tools."


def _format_human(res: JsonMap) -> str:
    if not res.get("ok"): return f"[agy-omo gui] ERROR: {redact_hub_url(str(res.get('error') or res.get('message') or 'failed'))}\n"
    if "desktopApp" in res and "remoteControl" in res and "hub" in res:
        app, rc, hub, srv = res["desktopApp"], res["remoteControl"], res["hub"], res["server"]
        app_lbl = f"v{app.get('version')}" if app.get("versionKnown") else ("installed (version unknown)" if app.get("installed") else "not found")
        skew_txt = " | SKEW:restart_required" if srv.get("versionSkew") else ""
        lines = [
            f"[agy-omo gui] cli={res.get('cliVersion') or '?'} | sharedServer={res.get('sharedServer')} | server={srv.get('status')}/{srv.get('mode') or '-'}(v{srv.get('version') or '?'}{skew_txt}) | remote-control={'on' if rc.get('running') else 'off'}({rc.get('instanceName') or '-'}) | hub={'on:' + str(hub.get('port')) if hub.get('running') else 'off'}",
            f"  Desktop App: {app_lbl} (sidebar >= {app.get('minSidebarVersion')}: {app.get('sidebarStatus')})",
            *(f"  -> {rec}" for rec in (res.get("recommendations") or [])),
        ]
        return "\n".join(lines) + "\n"
    if "urlRedacted" in res:
        extra = f" | ssh: {res['sshForward']}" if res.get("sshForward") else ""
        return f"[agy-omo gui hub] running={res.get('running')} pid={res.get('pid')} {res.get('url') or res.get('urlRedacted') or ''} (server={res.get('serverVersion') or '?'}){extra}\n"
    if "url" in res and str(res["url"]).startswith("antigravity://"):
        return f"[agy-omo gui handoff] opened={res.get('opened')} ({res.get('openMessage')}) title={res.get('title') or '-'} url={str(res['url'])[:120]}\n"
    if "desktopDeepLink" in res: return f"[agy-omo gui link] attachment={res.get('attachment')} liveSyncReady={res.get('liveSyncReady')} skew={res.get('versionSkew')}\n  remote: {res.get('remoteControlUrl') or '-'}\n  desktop: {res.get('desktopDeepLink') or ''}\n"
    if "agentViewOnStart" in res: return f"[agy-omo gui settings] sharedServer={res.get('sharedServer')} agentViewOnStart={res.get('agentViewOnStart')} showHeadlessSessions={res.get('showHeadlessSessions')} hostname={res.get('cliRemoteControlHostname') or '-'}\n"
    if "hosts" in res and isinstance(res.get("hosts"), list):
        rows = [f"  - {h.get('host')}: cli={h.get('cliVersion') or '?'} srv={h.get('serverVersion') or '-'} rc={h.get('remoteControlRunning')} skew={h.get('versionSkew')}" + (f" err={h.get('error')}" if h.get("error") else "") for h in res["hosts"] if isinstance(h, dict)]
        d_err = f" discoveryError={res['discoveryError']}" if res.get("discoveryError") else ""
        return f"[agy-omo gui fleet] hosts={res.get('count')} skewed={res.get('skewedHosts')}{d_err}\n" + "\n".join(rows) + "\n"
    if "output" in res and str(res.get("output") or "").strip(): return f"{res['output']}\n"
    if "annotations" in res: return f"[agy-omo gui sync-meta] updated {res.get('conversationId') or '-'}: {json.dumps(res['annotations'], ensure_ascii=False)}\n"
    return f"[agy-omo gui] {res.get('message') or 'ok'}\n"


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for `agy-omo gui`."""
    args = sys.argv[1:] if argv is None else list(argv)
    res = execute_gui_action(args)
    print(json.dumps(res, indent=2, ensure_ascii=False)) if "--json" in args else sys.stdout.write(_format_human(res))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
