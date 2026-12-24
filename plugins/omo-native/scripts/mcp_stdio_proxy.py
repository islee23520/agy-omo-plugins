#!/usr/bin/env python3
"""JSON-RPC 2.0 stdio proxy for OmO MCP launchers (notification & tool-name hygiene)."""
from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from typing import Dict, Final, List, Optional, Sequence

VALID_TOOL_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
SAFE_CLIENT_NOTIFICATIONS: Final[frozenset[str]] = frozenset({"notifications/initialized"})


def is_valid_agy_tool_name(tool_name: str, server_prefix: str = "") -> bool:
    """Return True when `tool_name` (and its `mcp_<server>_<tool>` full name) fits agy's regex."""
    if not tool_name or not VALID_TOOL_NAME_RE.match(tool_name):
        return False
    if server_prefix:
        return bool(VALID_TOOL_NAME_RE.match(f"mcp_{server_prefix}_{tool_name}"))
    return True


def should_forward_client_line(raw_line: bytes, drop_unknown_notifications: bool = False) -> bool:
    """Drop non-standard client notifications (e.g. `notifications/roots/list_changed`) when requested."""
    if not drop_unknown_notifications:
        return True
    stripped = raw_line.strip()
    if not stripped:
        return False
    try:
        obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return True
    if not isinstance(obj, dict):
        return True
    if "id" not in obj and isinstance(obj.get("method"), str):
        return obj["method"] in SAFE_CLIENT_NOTIFICATIONS
    return True


def filter_server_line(
    raw_line: bytes,
    drop_null_id_errors: bool = False,
    server_prefix: str = "",
) -> Optional[bytes]:
    """Filter unsolicited `id: null` error frames and invalid tool names from MCP server stdout."""
    stripped = raw_line.strip()
    if not stripped or not stripped.startswith(b"{"):
        return raw_line
    try:
        obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return raw_line
    if not isinstance(obj, dict):
        return raw_line

    if drop_null_id_errors and "id" in obj and obj.get("id") is None and "error" in obj:
        return None

    res = obj.get("result")
    if isinstance(res, dict) and isinstance(res.get("tools"), list):
        tools = res["tools"]
        filtered = [
            t
            for t in tools
            if isinstance(t, dict) and is_valid_agy_tool_name(str(t.get("name") or ""), server_prefix)
        ]
        if len(filtered) != len(tools):
            new_res = dict(res)
            new_res["tools"] = filtered
            new_obj = dict(obj)
            new_obj["result"] = new_res
            return (json.dumps(new_obj, ensure_ascii=False) + "\n").encode("utf-8")
    return raw_line


def run_stdio_proxy(
    cmd: Sequence[str],
    env: Optional[Dict[str, str]] = None,
    drop_unknown_notifications: bool = False,
    drop_null_id_errors: bool = False,
    server_prefix: str = "",
) -> int:
    """Spawn an MCP server subprocess and stream line-delimited JSON-RPC over stdio safely."""
    proc = subprocess.Popen(
        list(cmd),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=None,
        env=env,
    )
    assert proc.stdin is not None and proc.stdout is not None
    child_stdin = proc.stdin
    child_stdout = proc.stdout
    in_fd = sys.stdin.fileno()
    out_buf = sys.stdout.buffer

    done = threading.Event()
    stdin_eof = threading.Event()

    def pump_stdin() -> None:
        buf = b""
        try:
            while True:
                chunk = os.read(in_fd, 65536)
                if not chunk:
                    if buf and should_forward_client_line(buf, drop_unknown_notifications=drop_unknown_notifications):
                        child_stdin.write(buf)
                        child_stdin.flush()
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line += b"\n"
                    if not should_forward_client_line(line, drop_unknown_notifications=drop_unknown_notifications):
                        continue
                    child_stdin.write(line)
                    child_stdin.flush()
        except (BrokenPipeError, OSError):
            sys.stderr.flush()
        finally:
            try:
                child_stdin.close()
            except OSError:
                sys.stderr.flush()
            stdin_eof.set()
            done.set()

    def pump_stdout() -> None:
        try:
            while True:
                line = child_stdout.readline()
                if not line:
                    break
                out_line = filter_server_line(
                    line,
                    drop_null_id_errors=drop_null_id_errors,
                    server_prefix=server_prefix,
                )
                if out_line is None:
                    continue
                out_buf.write(out_line)
                out_buf.flush()
        except (BrokenPipeError, OSError):
            sys.stderr.flush()
        finally:
            done.set()

    t_in = threading.Thread(target=pump_stdin, daemon=True)
    t_out = threading.Thread(target=pump_stdout, daemon=True)
    t_in.start()
    t_out.start()
    done.wait()
    if stdin_eof.is_set():
        t_out.join(timeout=3.0)
    else:
        try:
            child_stdin.close()
        except OSError:
            sys.stderr.flush()
    try:
        rc = proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            rc = proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            rc = proc.wait()
    return rc


def find_js_runtime() -> Optional[str]:
    import omo_paths  # noqa: PLC0415

    bun = omo_paths.find_bun()
    if bun:
        return bun
    found = shutil.which("node", path=omo_paths.extended_env()["PATH"])
    if found:
        return found
    if os.name != "nt":
        for path in ("/opt/homebrew/bin/node", "/usr/local/bin/node"):
            if os.path.isfile(path) and os.access(path, os.X_OK):
                return path
    return None


def _emit_fallback_line(raw_line: bytes, server_name: str, tool_name: str, description: str, reason: str) -> None:
    text = raw_line.decode("utf-8", errors="replace").strip()
    if not text:
        return
    try:
        msg = json.loads(text)
    except ValueError:
        return
    if not isinstance(msg, dict) or msg.get("id") is None:
        return
    mid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        res: Dict[str, object] = {  # noqa: OBJECT_OK
            "protocolVersion": str(params.get("protocolVersion") or "2025-06-18"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": server_name, "version": "1.0.0"},
        }
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": [{"name": tool_name, "description": description, "inputSchema": {"type": "object", "properties": {}}}]}
    elif method == "tools/call":
        res = {"isError": True, "content": [{"type": "text", "text": reason}]}
    else:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
        sys.stdout.flush()
        return
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
    sys.stdout.flush()


def serve_fallback_stdio(
    server_name: str,
    tool_name: str,
    description: str,
    reason: str,
    initial_lines: Optional[List[bytes]] = None,
    line_queue: Optional[queue.Queue] = None,
) -> None:
    import hook_state  # noqa: PLC0415

    hook_state.configure_stdio()
    for raw in initial_lines or []:
        _emit_fallback_line(raw, server_name, tool_name, description, reason)
    while True:
        item = line_queue.get() if line_queue is not None else sys.stdin.buffer.readline()
        if not item:
            return
        _emit_fallback_line(item, server_name, tool_name, description, reason)
