#!/usr/bin/env python3
"""Offline HTML snapshot generator and live loopback server for Statusline Studio."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import time
from typing import Callable, Dict, Optional, Tuple, Union
import webbrowser

import statusline_dash
import statusline_dynamic
import statusline_prefs
import statusline_quota_probes as qp
import statusline_web_tpl

JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]


def _clean_state(state: JsonMap) -> JsonMap:
    out = dict(state)
    out["preview"] = statusline_prefs.strip_ansi(str(state.get("preview") or ""))
    return out


def generate_html(out_path: Optional[str] = None, cwd: Optional[str] = None, open_browser: bool = False) -> str:
    """Write a self-contained offline HTML5/SVG Statusline & Pipeline Studio snapshot."""
    target = out_path or os.path.join(os.path.dirname(statusline_prefs.prefs_path()), "cache", "statusline-studio.html")
    os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
    html = statusline_web_tpl.render_studio_html(statusline_dash.collect_live_state(cwd), live_mode=False)
    tmp = f"{target}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(html)
    os.replace(tmp, target)
    if open_browser:
        webbrowser.open(Path(target).resolve().as_uri())
    return target


def handle_api_action(payload: JsonMap, cwd: Optional[str] = None) -> Tuple[int, JsonMap]:
    """Validate and apply an interactive studio control mutation."""
    import statusline_ctl  # noqa: PLC0415

    act = str(payload.get("action") or "").strip().lower()
    if act == "set_pref":
        key, val = str(payload.get("key") or "").strip(), payload.get("value")
        ok, _, msg = statusline_ctl.apply_action("set", f"{key}={str(val).lower()}")
        if not ok:
            return 400, {"ok": False, "error": msg}
    elif act in ("pipeline", "anim"):
        ok, _, msg = statusline_ctl.apply_action(act, str(payload.get("value") or ""))
        if not ok:
            return 400, {"ok": False, "error": msg}
    elif act == "focus":
        st = statusline_dash.collect_live_state(cwd)
        cid = str((st.get("payload") or {}).get("conversation_id") or "")
        statusline_dynamic.save_focus(str(payload.get("target") or ""), cid)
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
            hdr_tok = str(self.headers.get("X-SL-Token") or "")
            if not secrets.compare_digest(hdr_tok, token):
                self._send(403, b'{"error":"forbidden"}', "application/json")
                return
            try:
                clen = min(65536, max(0, int(self.headers.get("Content-Length") or "0")))
                raw = self.rfile.read(clen) if clen > 0 else b"{}"
                payload = json.loads(raw.decode("utf-8"))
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
    return 0
