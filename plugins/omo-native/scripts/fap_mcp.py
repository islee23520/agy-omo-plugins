#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for FAP (`sisyphuslabs/fap-drivers`)."""
from __future__ import annotations

import collections
import json
import os
import queue
import subprocess
import sys
import threading
from typing import Callable, Deque, Dict, Final, List, Optional, Sequence, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import fap_installer  # noqa: E402
import hook_state  # noqa: E402
import mcp_stdio_proxy  # noqa: E402


def _handle_fallback_line(raw_bytes: bytes, reason: str) -> None:
    text = raw_bytes.decode("utf-8", errors="replace").strip()
    if not text:
        return
    try:
        msg = json.loads(text)
    except ValueError:
        return
    mid = msg.get("id") if isinstance(msg, dict) else None
    if mid is None:
        return
    method = msg.get("method")
    if method == "initialize":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        res: Dict[str, object] = {  # noqa: OBJECT_OK
            "protocolVersion": str(params.get("protocolVersion") or "2025-06-18"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "omo-native-fap-fallback", "version": "1.0.0"},
        }
    elif method == "ping":
        res = {}
    elif method == "tools/list":
        res = {"tools": [{"name": "fap_status", "description": "Reports why FAP (`fap-drivers`) MCP is unavailable and how to proceed.", "inputSchema": {"type": "object", "properties": {}}}]}
    elif method == "tools/call":
        res = {"isError": True, "content": [{"type": "text", "text": reason}]}
    else:
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
        sys.stdout.flush()
        return
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
    sys.stdout.flush()


def serve_fallback(
    reason: str,
    initial_lines: Optional[List[bytes]] = None,
    line_queue: Optional[queue.Queue] = None,
) -> None:
    """Serve a minimal MCP fallback when `bun`/`fap-drivers` is missing, unsupported, or crashes."""
    hook_state.configure_stdio()
    for raw in initial_lines or []:
        _handle_fallback_line(raw, reason)
    if line_queue is not None:
        while True:
            item = line_queue.get()
            if item is None:
                return
            _handle_fallback_line(item, reason)
    while True:
        raw_line = sys.stdin.buffer.readline()
        if not raw_line:
            return
        _handle_fallback_line(raw_line, reason)


def _is_response_with_id(filtered_line: bytes) -> bool:
    stripped = filtered_line.strip()
    if not stripped.startswith(b"{"):
        return False
    try:
        obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return False
    return isinstance(obj, dict) and obj.get("id") is not None


def _start_stdio_threads(
    proc: subprocess.Popen,
    line_queue: queue.Queue,
    initialized_evt: threading.Event,
    fallback_evt: threading.Event,
    buffered: List[bytes],
    buf_lock: threading.Lock,
    stderr_lines: Deque[str],
) -> Tuple[threading.Thread, threading.Thread, threading.Thread]:
    assert proc.stdin is not None and proc.stderr is not None
    child_stdin, child_stderr = proc.stdin, proc.stderr
    in_buf, err_buf = sys.stdin.buffer, sys.stderr.buffer

    def read_stdin() -> None:
        try:
            for line in iter(in_buf.readline, b""):
                line_queue.put(line)
        except (BrokenPipeError, OSError):
            sys.stderr.flush()
        finally:
            line_queue.put(None)

    def write_child_stdin() -> None:
        try:
            while not fallback_evt.is_set():
                try:
                    item = line_queue.get(timeout=0.05)
                except queue.Empty:
                    continue
                if item is None:
                    line_queue.put(None)
                    break
                if not initialized_evt.is_set():
                    with buf_lock:
                        if fallback_evt.is_set():
                            line_queue.put(item)
                            break
                        if len(buffered) < 32:
                            buffered.append(item)
                try:
                    child_stdin.write(item)
                    child_stdin.flush()
                except (BrokenPipeError, OSError):
                    break
        finally:
            try:
                child_stdin.close()
            except OSError:
                sys.stderr.flush()

    def read_stderr() -> None:
        try:
            for line in iter(child_stderr.readline, b""):
                decoded = line.decode("utf-8", errors="replace").rstrip("\r\n")
                if decoded:
                    stderr_lines.append(decoded)
                if initialized_evt.is_set():
                    try:
                        err_buf.write(line)
                        err_buf.flush()
                    except (BrokenPipeError, OSError):
                        sys.stderr.flush()
        except (BrokenPipeError, OSError):
            sys.stderr.flush()

    threads = (
        threading.Thread(target=read_stdin, daemon=True),
        threading.Thread(target=write_child_stdin, daemon=True),
        threading.Thread(target=read_stderr, daemon=True),
    )
    for t in threads:
        t.start()
    return threads


def _wait_proc(proc: subprocess.Popen) -> int:
    try:
        return proc.wait(timeout=2.0)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            return proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            return proc.wait()


def run_proxy_or_fallback(cmd: Sequence[str], server_prefix: str, fallback_fn: Callable[..., None]) -> int:
    """Spawn FAP MCP and fall back cleanly if the child fails before answering its first request."""
    try:
        proc = subprocess.Popen(list(cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        fallback_fn(f"Failed to start FAP MCP: {exc}", [], None)
        return 0
    assert proc.stdout is not None
    out_buf = sys.stdout.buffer
    line_queue: queue.Queue = queue.Queue()
    initialized_evt, fallback_evt = threading.Event(), threading.Event()
    buffered: List[bytes] = []
    buf_lock = threading.Lock()
    stderr_lines: Deque[str] = collections.deque(maxlen=32)
    _t_in, t_wr, t_err = _start_stdio_threads(proc, line_queue, initialized_evt, fallback_evt, buffered, buf_lock, stderr_lines)

    for line in iter(proc.stdout.readline, b""):
        filtered = mcp_stdio_proxy.filter_server_line(line, drop_null_id_errors=True, server_prefix=server_prefix)
        if filtered is None:
            continue
        if not initialized_evt.is_set() and _is_response_with_id(filtered):
            initialized_evt.set()
            with buf_lock:
                buffered.clear()
        try:
            out_buf.write(filtered)
            out_buf.flush()
        except (BrokenPipeError, OSError):
            break

    if not initialized_evt.is_set():
        with buf_lock:
            fallback_evt.set()
            replay = list(buffered)
            buffered.clear()
        rc = _wait_proc(proc)
        t_wr.join(timeout=0.5)
        t_err.join(timeout=0.5)
        tail = "\n".join(stderr_lines).strip()[-400:]
        fallback_fn(f"FAP MCP exited prematurely before initialize (rc={rc}). {tail}".strip(), replay, line_queue)
        return 0
    return _wait_proc(proc)


def main() -> None:
    """Launch `fap-drivers` `cli.ts mcp` or fall back gracefully on Windows/errors."""
    hook_state.configure_stdio()
    if not fap_installer.is_local_fap_supported():
        serve_fallback(fap_installer.platform_unsupported_reason())
        return
    bun = fap_installer.find_bun()
    root = fap_installer.find_fap_drivers_root()
    if not bun or not root:
        missing = [name for name, ok in (("bun", bun), ("fap-drivers", root)) if not ok]
        serve_fallback(f"FAP MCP unavailable (missing: {', '.join(missing)}). Install Bun (https://bun.sh) and run: agy-omo fap install")
        return
    sys.exit(run_proxy_or_fallback([bun, os.path.join(root, "scripts", "cli.ts"), "mcp"], "omo-native_fap", serve_fallback))


if __name__ == "__main__":
    main()
