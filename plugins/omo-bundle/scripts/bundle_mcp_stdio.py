#!/usr/bin/env python3
"""Shared stdio framing, JS runtime lookup, and filtered MCP proxy for `omo-bundle`."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from typing import Dict, Final, Optional, Sequence

VALID_TOOL_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
SAFE_NOTIFICATIONS: Final[frozenset[str]] = frozenset({"notifications/initialized"})


def configure_stdio() -> None:
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError) as exc:
                sys.stderr.write(f"omo-bundle stdio reconfigure skipped ({stream_name}): {exc}\n")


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


def serve_fallback_stdio(
    server_name: str,
    tool_name: str,
    description: str,
    reason: str,
) -> None:
    configure_stdio()
    tools = [{
        "name": tool_name,
        "description": description,
        "inputSchema": {"type": "object", "properties": {}},
    }]
    for raw in sys.stdin:
        text = raw.strip()
        if not text:
            continue
        try:
            msg = json.loads(text)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        mid = msg.get("id")
        if mid is None:
            continue
        method = msg.get("method")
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
            res = {"tools": tools}
        elif method == "tools/call":
            res = {"isError": True, "content": [{"type": "text", "text": reason}]}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


def _should_forward_client(raw_line: bytes) -> bool:
    stripped = raw_line.strip()
    if not stripped:
        return False
    try:
        obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return True
    if isinstance(obj, dict) and "id" not in obj and isinstance(obj.get("method"), str):
        return obj["method"] in SAFE_NOTIFICATIONS
    return True


def _filter_server(raw_line: bytes, server_prefix: str) -> Optional[bytes]:
    stripped = raw_line.strip()
    if not stripped or not stripped.startswith(b"{"):
        return raw_line
    try:
        obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return raw_line
    if not isinstance(obj, dict):
        return raw_line
    if "id" in obj and obj.get("id") is None and "error" in obj:
        return None
    res = obj.get("result")
    if isinstance(res, dict) and isinstance(res.get("tools"), list):
        tools = res["tools"]
        filtered = [
            t for t in tools
            if isinstance(t, dict)
            and isinstance(t.get("name"), str)
            and VALID_TOOL_NAME_RE.match(t["name"])
            and VALID_TOOL_NAME_RE.match(f"mcp_{server_prefix}_{t['name']}")
        ]
        if len(filtered) != len(tools):
            new_res = dict(res)
            new_res["tools"] = filtered
            new_obj = dict(obj)
            new_obj["result"] = new_res
            return (json.dumps(new_obj, ensure_ascii=False) + "\n").encode("utf-8")
    return raw_line


def run_filtered_stdio_proxy(cmd: Sequence[str], env: Dict[str, str], server_prefix: str) -> int:
    proc = subprocess.Popen(list(cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None, env=env)
    assert proc.stdin is not None and proc.stdout is not None
    child_in, child_out = proc.stdin, proc.stdout
    in_fd, out_buf = sys.stdin.fileno(), sys.stdout.buffer
    done, stdin_eof = threading.Event(), threading.Event()

    def pump_in() -> None:
        buf = b""
        try:
            while True:
                chunk = os.read(in_fd, 65536)
                if not chunk:
                    if buf and _should_forward_client(buf):
                        child_in.write(buf)
                        child_in.flush()
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line += b"\n"
                    if _should_forward_client(line):
                        child_in.write(line)
                        child_in.flush()
        except (BrokenPipeError, OSError):
            sys.stderr.flush()
        finally:
            try:
                child_in.close()
            except OSError:
                sys.stderr.flush()
            stdin_eof.set()
            done.set()

    def pump_out() -> None:
        try:
            while True:
                line = child_out.readline()
                if not line:
                    break
                out_line = _filter_server(line, server_prefix)
                if out_line is not None:
                    out_buf.write(out_line)
                    out_buf.flush()
        except (BrokenPipeError, OSError):
            sys.stderr.flush()
        finally:
            done.set()

    t_in = threading.Thread(target=pump_in, daemon=True)
    t_out = threading.Thread(target=pump_out, daemon=True)
    t_in.start()
    t_out.start()
    done.wait()
    if stdin_eof.is_set():
        t_out.join(timeout=3.0)
    else:
        try:
            child_in.close()
        except OSError:
            sys.stderr.flush()
    try:
        return proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            return proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            return proc.wait()
