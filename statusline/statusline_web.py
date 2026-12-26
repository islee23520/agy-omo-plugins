#!/usr/bin/env python3
"""Offline HTML snapshot generator and live loopback server for Statusline Studio."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from typing import Callable, Dict, Optional, Tuple, Union
import webbrowser

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_dash  # noqa: E402
import statusline_dynamic  # noqa: E402
import statusline_prefs  # noqa: E402
import statusline_quota_probes as qp  # noqa: E402
import statusline_web_tpl  # noqa: E402

JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]


def _clean_state(state: JsonMap) -> JsonMap:
    return {**state, "preview": statusline_prefs.strip_ansi(str(state.get("preview") or ""))}


def studio_state_path() -> str:
    return os.environ.get("OMO_STATUSLINE_STUDIO_STATE_PATH", "").strip() or os.path.join(os.path.dirname(statusline_prefs.prefs_path()), "cache", "statusline-studio.json")


def _rm_quiet(path: str) -> None:
    if os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            return


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes  # noqa: PLC0415
        k32, h = ctypes.windll.kernel32, ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong(0)
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok and code.value == 259)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def studio_status() -> JsonMap:
    """Inspect active background live studio daemon status, pruning stale PID files."""
    sp = studio_state_path()
    try:
        if os.path.isfile(sp):
            with open(sp, "r", encoding="utf-8", errors="ignore") as f: doc = json.load(f)
        else: doc = None
    except (OSError, ValueError, TypeError):
        doc = None
    pid, url = (doc.get("pid"), doc.get("url")) if isinstance(doc, dict) else (None, None)
    if isinstance(pid, int) and not isinstance(pid, bool) and isinstance(url, str) and url and _pid_alive(pid):
        return {"running": True, "pid": pid, "url": url, "cwd": str(doc.get("cwd") or "")}
    _rm_quiet(sp)
    return {"running": False}


def stop_live_bg() -> JsonMap:
    """Stop any running background live studio daemon and clear its state file."""
    st, sp, stopped = studio_status(), studio_state_path(), False
    if st.get("running") and isinstance(st.get("pid"), int):
        pid = int(st["pid"])
        try:
            if os.name == "nt":
                import ctypes  # noqa: PLC0415
                h = ctypes.windll.kernel32.OpenProcess(1, False, pid)
                if h:
                    ctypes.windll.kernel32.TerminateProcess(h, 0)
                    ctypes.windll.kernel32.CloseHandle(h)
                    stopped = True
            else:
                os.kill(pid, signal.SIGTERM)
                stopped = True
        except OSError:
            stopped = False
    _rm_quiet(sp)
    return {"running": False, "stopped": stopped}


def start_live_bg(port: int = 0, cwd: Optional[str] = None, open_browser: bool = True) -> JsonMap:
    """Start or reuse a detached background live studio HTTP server on `127.0.0.1`."""
    cur = studio_status()
    if cur.get("running"):
        if open_browser and isinstance(cur.get("url"), str):
            webbrowser.open(cur["url"])
        return {**cur, "reused": True}
    cmd = [sys.executable, "-X", "utf8", "-I", os.path.abspath(__file__), "--serve-bg", "--port", str(int(port)), "--cwd", cwd or os.getcwd()]
    if open_browser:
        cmd.append("--open")
    kw: Dict[str, Union[bool, int]] = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)} if os.name == "nt" else {"start_new_session": True}
    subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
    deadline = time.monotonic() + 2.5
    while time.monotonic() < deadline:
        st = studio_status()
        if st.get("running"):
            return {**st, "reused": False}
        time.sleep(0.05)
    return {"running": False, "reused": False}


def generate_html(out_path: Optional[str] = None, cwd: Optional[str] = None, open_browser: bool = False) -> str:
    """Write a self-contained offline HTML5/SVG Statusline & Pipeline Studio snapshot."""
    target = out_path or os.path.join(os.path.dirname(statusline_prefs.prefs_path()), "cache", "statusline-studio.html")
    parent = os.path.dirname(os.path.abspath(target)); os.makedirs(parent, exist_ok=True)
    html = statusline_web_tpl.render_studio_html(statusline_dash.collect_live_state(cwd), live_mode=False)
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(target)}.", suffix=".tmp", dir=parent)
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(html)
        import statusline_anim  # noqa: PLC0415

        statusline_anim.atomic_replace(tmp, target); replaced = True
    finally:
        if not replaced and os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                _ = tmp
    if open_browser:
        webbrowser.open(Path(target).resolve().as_uri())
    return target


def handle_api_action(payload: JsonMap, cwd: Optional[str] = None) -> Tuple[int, JsonMap]:
    import statusline_ctl  # noqa: PLC0415

    act = str(payload.get("action") or "").strip().lower()
    if act == "set_pref":
        ok, _, msg = statusline_ctl.apply_action("set", f"{str(payload.get('key') or '').strip()}={str(payload.get('value')).lower()}")
        if not ok:
            return 400, {"ok": False, "error": msg}
    elif act in ("pipeline", "anim"):
        ok, _, msg = statusline_ctl.apply_action(act, str(payload.get("value") or ""))
        if not ok:
            return 400, {"ok": False, "error": msg}
    elif act == "focus":
        statusline_dynamic.save_focus(str(payload.get("target") or ""), str((statusline_dash.collect_live_state(cwd).get("payload") or {}).get("conversation_id") or ""))
    elif act == "clear_focus":
        statusline_dynamic.clear_focus()
    elif act == "invalidate_node":
        ok, msg = statusline_dash.invalidate_dag_node(str(payload.get("path") or ""), str(payload.get("node") or ""))
        if not ok:
            return 400, {"ok": False, "error": msg}
    elif act == "refresh":
        qp.refresh_all()
    else:
        return 400, {"ok": False, "error": f"unknown action {act!r}"}
    return 200, _clean_state(statusline_dash.collect_live_state(cwd))


def serve_live(
    port: int = 0, cwd: Optional[str] = None, open_browser: bool = True,
    duration_sec: Optional[float] = None, ready_cb: Optional[Callable[[str, str], None]] = None,
    write_state: bool = False,
) -> int:
    """Run a localhost-only live sync HTTP server (`X-SL-Token`-protected POST mutations)."""
    token = secrets.token_urlsafe(16)

    class StudioHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: object) -> None:  # noqa: OBJECT_OK
            return

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                html = statusline_web_tpl.render_studio_html(statusline_dash.collect_live_state(cwd), live_mode=True, api_token=token)
                self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            elif self.path == "/api/state":
                blob = json.dumps(_clean_state(statusline_dash.collect_live_state(cwd)), ensure_ascii=False).encode("utf-8")
                self._send(200, blob, "application/json; charset=utf-8")
            else:
                self._send(404, b'{"error":"not found"}', "application/json")

        def do_POST(self) -> None:
            if self.path != "/api/action":
                self._send(404, b'{"error":"not found"}', "application/json")
                return
            if not secrets.compare_digest(str(self.headers.get("X-SL-Token") or ""), token):
                self._send(403, b'{"error":"forbidden"}', "application/json")
                return
            try:
                clen = min(65536, max(0, int(self.headers.get("Content-Length") or "0")))
                payload = json.loads((self.rfile.read(clen) if clen > 0 else b"{}").decode("utf-8"))
            except (ValueError, TypeError):
                self._send(400, b'{"error":"invalid json"}', "application/json")
                return
            if not isinstance(payload, dict):
                self._send(400, b'{"error":"invalid json"}', "application/json")
                return
            code, resp = handle_api_action(payload, cwd=cwd)
            self._send(code, json.dumps(resp, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    srv = ThreadingHTTPServer(("127.0.0.1", int(port)), StudioHandler)
    srv.timeout = 0.25
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    sp = studio_state_path() if write_state else ""
    if sp:
        statusline_prefs._atomic_write_json(sp, {"pid": os.getpid(), "url": url, "cwd": cwd or os.getcwd(), "ts": time.time()})
    else:
        sys.stdout.write(f"[agy-omo statusline] live studio listening at {url} (Ctrl+C to stop)\n")
        sys.stdout.flush()
    if ready_cb is not None:
        ready_cb(url, token)
    if open_browser:
        webbrowser.open(url)
    deadline = (time.monotonic() + float(duration_sec)) if duration_sec is not None else None
    try:
        while deadline is None or time.monotonic() < deadline:
            srv.handle_request()
    except KeyboardInterrupt:
        return 0
    finally:
        srv.server_close()
        if sp and os.path.isfile(sp):
            try:
                with open(sp, "r", encoding="utf-8") as f: cur_doc = json.load(f)
                if isinstance(cur_doc, dict) and cur_doc.get("pid") == os.getpid(): os.remove(sp)
            except (OSError, ValueError, TypeError) as exc:
                sys.stderr.write(f"studio cleanup note: {exc}\n")
    return 0


def run_web_cli(args: list) -> int:
    """Handle `agy-omo sl web ...` CLI invocation cleanly."""
    if "stop" in args:
        st = stop_live_bg()
        sys.stdout.write(f"[agy-omo statusline] studio stopped={st.get('stopped')}\n")
        return 0
    if "status" in args:
        st = studio_status()
        sys.stdout.write(f"[agy-omo statusline] studio running={st.get('running')} url={st.get('url', '-')}\n")
        return 0
    live, bg, do_open = "--live" in args, "--bg" in args, "--open" in args
    port = int(args[args.index("--port") + 1]) if ("--port" in args and args.index("--port") + 1 < len(args)) else 0
    out_p = args[args.index("--out") + 1] if ("--out" in args and args.index("--out") + 1 < len(args)) else None
    if bg:
        st = start_live_bg(port=port, open_browser=do_open)
        sys.stdout.write(f"[agy-omo statusline] studio bg running={st.get('running')} url={st.get('url', '-')}\n")
        return 0 if st.get("running") else 1
    if live:
        return serve_live(port=port, open_browser=do_open)
    dest = generate_html(out_path=out_p, open_browser=do_open)
    sys.stdout.write(f"[agy-omo statusline] generated studio HTML: {dest}\n")
    return 0


if __name__ == "__main__":
    argv = sys.argv[1:]
    if "--serve-bg" in argv:
        p = int(argv[argv.index("--port") + 1]) if ("--port" in argv and argv.index("--port") + 1 < len(argv)) else 0
        c = argv[argv.index("--cwd") + 1] if ("--cwd" in argv and argv.index("--cwd") + 1 < len(argv)) else None
        sys.exit(serve_live(port=p, cwd=c, open_browser=("--open" in argv), write_state=True))
