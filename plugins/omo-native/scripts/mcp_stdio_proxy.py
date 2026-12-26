#!/usr/bin/env python3
"""JSON-RPC 2.0 stdio proxy for OmO MCP launchers (notification & tool-name hygiene)."""
from __future__ import annotations

import collections, json, os, queue, re, shutil, subprocess, sys, threading, time
from typing import Deque, Dict, Final, List, Optional, Sequence

VALID_TOOL_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[a-zA-Z0-9_-]{1,64}$"); SAFE_CLIENT_NOTIFICATIONS: Final[frozenset[str]] = frozenset({"notifications/initialized"}); MAX_OUT_BYTES: Final[int] = 4 * 1024 * 1024; OUT_CHUNK_BYTES: Final[int] = 262144


def is_valid_agy_tool_name(tool_name: str, server_prefix: str = "") -> bool:
    """Return True when `tool_name` (and its `mcp_<server>_<tool>` full name) fits agy's regex."""
    return bool(tool_name and VALID_TOOL_NAME_RE.match(tool_name) and (not server_prefix or VALID_TOOL_NAME_RE.match(f"mcp_{server_prefix}_{tool_name}")))


def should_forward_client_line(raw_line: bytes, drop_unknown_notifications: bool = False) -> bool:
    """Drop non-standard client notifications (e.g. `notifications/roots/list_changed`) when requested."""
    if not drop_unknown_notifications: return True
    stripped = raw_line.strip()
    if not stripped: return False
    try: obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError, RecursionError): return True
    if isinstance(obj, dict) and "id" not in obj and isinstance(obj.get("method"), str): return obj["method"] in SAFE_CLIENT_NOTIFICATIONS
    return True


def filter_server_line(raw_line: bytes, drop_null_id_errors: bool = False, server_prefix: str = "") -> Optional[bytes]:
    """Filter unsolicited `id: null` error frames and invalid tool names from MCP server stdout."""
    stripped = raw_line.strip()
    if not stripped or not stripped.startswith(b"{"): return raw_line
    try: obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError, RecursionError): return raw_line
    if not isinstance(obj, dict): return raw_line
    if drop_null_id_errors and "id" in obj and obj.get("id") is None and "error" in obj: return None
    res = obj.get("result")
    if isinstance(res, dict) and isinstance(res.get("tools"), list):
        tools = res["tools"]
        filtered = [t for t in tools if isinstance(t, dict) and is_valid_agy_tool_name(str(t.get("name") or ""), server_prefix)]
        if len(filtered) != len(tools):
            new_obj = dict(obj); new_obj["result"] = {**res, "tools": filtered}
            return (json.dumps(new_obj, ensure_ascii=False) + "\n").encode("utf-8", errors="replace")
    return raw_line


def _attach_win_job(proc: subprocess.Popen[bytes]) -> Optional[int]:
    if os.name != "nt": return None
    try:
        import ctypes  # noqa: PLC0415
        from ctypes import wintypes  # noqa: PLC0415

        class _Basic(ctypes.Structure): _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("flags", wintypes.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD), ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]
        class _Io(ctypes.Structure): _fields_ = [(f"c{i}", ctypes.c_uint64) for i in range(6)]
        class _Ext(ctypes.Structure): _fields_ = [("basic", _Basic), ("io", _Io), ("pm", ctypes.c_size_t), ("jm", ctypes.c_size_t), ("ppm", ctypes.c_size_t), ("pjm", ctypes.c_size_t)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.argtypes, k32.CreateJobObjectW.restype = [wintypes.LPVOID, wintypes.LPCWSTR], wintypes.HANDLE
        k32.SetInformationJobObject.argtypes, k32.SetInformationJobObject.restype = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD], wintypes.BOOL
        k32.AssignProcessToJobObject.argtypes, k32.AssignProcessToJobObject.restype = [wintypes.HANDLE, wintypes.HANDLE], wintypes.BOOL
        k32.CloseHandle.argtypes, k32.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
        job = k32.CreateJobObjectW(None, None)
        if not job: return None
        info = _Ext(); info.basic.flags = 0x2000; raw_h = getattr(proc, "_handle", None); ph = int(raw_h) if raw_h is not None else 0
        if not ph or not k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)) or not k32.AssignProcessToJobObject(job, ph): k32.CloseHandle(job); return None
        return int(job)
    except (OSError, AttributeError, ValueError, TypeError): return None


def _cleanup_win_tree(job: Optional[int], pid: int) -> None:
    if os.name != "nt": return
    term_ok, close_ok = False, False
    if job:
        k32 = None
        try:
            import ctypes  # noqa: PLC0415
            from ctypes import wintypes  # noqa: PLC0415

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.TerminateJobObject.argtypes, k32.TerminateJobObject.restype = [wintypes.HANDLE, wintypes.UINT], wintypes.BOOL
            k32.CloseHandle.argtypes, k32.CloseHandle.restype = [wintypes.HANDLE], wintypes.BOOL
            term_ok = bool(k32.TerminateJobObject(job, 1))
        except (OSError, AttributeError, ValueError, TypeError): term_ok = False
        finally:
            if k32 is not None:
                try: close_ok = bool(k32.CloseHandle(job))
                except (OSError, AttributeError, ValueError, TypeError): close_ok = False
    if not (term_ok and close_ok):
        try: subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3.0, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000))
        except (OSError, subprocess.SubprocessError): sys.stderr.flush()


def run_stdio_proxy(
    cmd: Sequence[str], env: Optional[Dict[str, str]] = None, drop_unknown_notifications: bool = False,
    drop_null_id_errors: bool = False, server_prefix: str = "",
) -> int:
    """Spawn an MCP server subprocess and stream line-delimited JSON-RPC over stdio safely."""
    proc = subprocess.Popen(list(cmd), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None, env=env)
    job = _attach_win_job(proc)
    assert proc.stdin is not None and proc.stdout is not None
    child_stdin, child_stdout, in_fd = proc.stdin, proc.stdout, sys.stdin.fileno()
    try: child_out_fd: Optional[int] = child_stdout.fileno()
    except (AttributeError, OSError, ValueError): child_out_fd = None
    try:
        out_fd: Optional[int] = sys.stdout.fileno()
        if os.name == "nt":
            import msvcrt  # noqa: PLC0415

            msvcrt.setmode(out_fd, os.O_BINARY)
    except (AttributeError, OSError, ValueError): out_fd = None
    out_buf = None if out_fd is not None else sys.stdout.buffer
    done, stdin_eof, stdout_done, drained_clean, out_writing, stalled = threading.Event(), threading.Event(), threading.Event(), threading.Event(), threading.Event(), threading.Event()
    out_tick: List[float] = [0.0]; write_tick: List[float] = [0.0]; write_start: List[float] = [0.0]; out_q: Deque[Optional[bytes]] = collections.deque(); out_cond = threading.Condition(); q_bytes: List[int] = [0]

    def _write_out(data: bytes) -> None:
        if out_fd is None: assert out_buf is not None; out_buf.write(data); out_buf.flush(); write_tick[0] = time.monotonic(); return
        mv, off, total = memoryview(data), 0, len(data)
        while off < total:
            n = os.write(out_fd, mv[off:off + 4096])
            if n <= 0: raise BrokenPipeError("stdout write returned 0")
            off += n; write_tick[0] = time.monotonic()

    def pump_stdin() -> None:
        buf = b""
        try:
            while True:
                chunk = os.read(in_fd, 65536)
                if not chunk:
                    if buf and should_forward_client_line(buf, drop_unknown_notifications=drop_unknown_notifications): child_stdin.write(buf); child_stdin.flush()
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1); line += b"\n"
                    if should_forward_client_line(line, drop_unknown_notifications=drop_unknown_notifications): child_stdin.write(line); child_stdin.flush()
        except (BrokenPipeError, OSError): sys.stderr.flush()
        finally:
            try: child_stdin.close()
            except OSError: sys.stderr.flush()
            stdin_eof.set(); done.set()

    def _enq_line(line: bytes) -> bool:
        out_line = filter_server_line(line, drop_null_id_errors=drop_null_id_errors, server_prefix=server_prefix)
        if out_line is None: return True
        for off in range(0, len(out_line), OUT_CHUNK_BYTES):
            chunk = out_line if (off == 0 and len(out_line) <= OUT_CHUNK_BYTES) else out_line[off:off + OUT_CHUNK_BYTES]
            with out_cond:
                wait_s = time.monotonic()
                while q_bytes[0] + len(chunk) > MAX_OUT_BYTES and not stalled.is_set():
                    rem = 3.0 - (time.monotonic() - max(wait_s, write_tick[0]))
                    if rem <= 0: stalled.set(); done.set(); return False
                    out_cond.wait(min(0.1, rem))
                if stalled.is_set(): return False
                out_q.append(chunk); q_bytes[0] += len(chunk); out_cond.notify()
        return True

    def pump_read_stdout() -> None:
        buf, read_ok = b"", False
        try:
            if child_out_fd is None:
                while (line := child_stdout.readline()):
                    out_tick[0] = time.monotonic()
                    if not _enq_line(line): return
            else:
                while (chunk := os.read(child_out_fd, 65536)):
                    out_tick[0] = time.monotonic()
                    if stalled.is_set(): return
                    buf += chunk
                    if b"\n" in chunk:
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            if not _enq_line(line + b"\n"): return
                if buf and not stalled.is_set() and not _enq_line(buf): return
            read_ok = True
        except (BrokenPipeError, OSError): sys.stderr.flush()
        finally:
            with out_cond: (out_q.append(None) if read_ok else stalled.set()); out_cond.notify_all()
            done.set()

    def pump_write_stdout() -> None:
        write_ok = False
        try:
            while True:
                with out_cond:
                    while not out_q and not stalled.is_set(): out_cond.wait(0.1)
                    if stalled.is_set(): break
                    item = out_q.popleft()
                    if item is not None: q_bytes[0] = max(0, q_bytes[0] - len(item)); out_cond.notify_all()
                if item is None: drained_clean.set(); break
                write_start[0] = time.monotonic(); out_writing.set()
                try: _write_out(item)
                finally: out_tick[0] = time.monotonic(); out_writing.clear()
            write_ok = True
        except (BrokenPipeError, OSError): stalled.set(); sys.stderr.flush()
        finally:
            with out_cond: (None if write_ok else stalled.set()); out_cond.notify_all()
            stdout_done.set(); done.set()

    def watch_proc() -> None:
        poll_fn = getattr(proc, "poll", None)
        while not done.is_set():
            if out_writing.is_set() and (time.monotonic() - max(write_start[0], write_tick[0])) >= 3.0: stalled.set(); done.set(); return
            if callable(poll_fn):
                try:
                    if poll_fn() is not None: done.set(); return
                except OSError: done.set(); return
            done.wait(0.02)

    for fn in (pump_stdin, pump_read_stdout, pump_write_stdout, watch_proc): threading.Thread(target=fn, daemon=True).start()
    cleaned, incomplete, forced_kill = False, False, False

    def _cleanup_once() -> None:
        nonlocal cleaned, job
        if cleaned: return
        cleaned = True; j, job = job, None; _cleanup_win_tree(j, proc.pid)

    try:
        done.wait()
        wait_s, rc = time.monotonic(), None
        while rc is None:
            if out_writing.is_set() and (time.monotonic() - max(write_start[0], write_tick[0])) >= 3.0: stalled.set()
            lim = 0.2 if stalled.is_set() else 3.0
            rem = lim - (time.monotonic() - (wait_s if stalled.is_set() else max(wait_s, out_tick[0], write_tick[0])))
            if rem > 0:
                try: rc = proc.wait(timeout=min(0.1, rem)); break
                except subprocess.TimeoutExpired:
                    if (time.monotonic() - (wait_s if stalled.is_set() else max(wait_s, out_tick[0], write_tick[0]))) < (0.2 if stalled.is_set() else 3.0): continue
            forced_kill = True; (_cleanup_once() if os.name == "nt" else proc.terminate())
            try: rc = proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired: proc.kill(); rc = proc.wait()
        if os.name == "nt": _cleanup_once()
        if not stdout_done.is_set() and not stalled.is_set():
            start_drain = time.monotonic()
            while not stdout_done.is_set() and not stalled.is_set():
                now = time.monotonic()
                if now - max(start_drain, write_tick[0]) >= 3.0 or (not out_writing.is_set() and not out_q and (now - max(start_drain, out_tick[0])) >= 0.25): break
                stdout_done.wait(0.05)
        with out_cond: incomplete = forced_kill or ((not drained_clean.is_set()) and (out_writing.is_set() or bool(out_q) or stalled.is_set()))
        diag = "forced shutdown after idle timeout; RPC output may be incomplete" if (forced_kill and not stalled.is_set() and drained_clean.is_set()) else "stdout drain stalled or read failed; RPC output may be incomplete"
    finally:
        stalled.set(); done.set()
        with out_cond: out_cond.notify_all()
        _cleanup_once()
    if incomplete:
        try: sys.stderr.write(f"omo mcp proxy ({server_prefix or 'proxy'}): {diag}\n"); sys.stderr.flush()
        except OSError: incomplete = True
        if rc == 0: rc = 1
    if rc != 0 and not stdin_eof.is_set():
        try:
            import plugin_error_log as pel  # noqa: PLC0415

            pel.log_event(f"mcp:{server_prefix or 'proxy'}", "mcp_proxy_exit", f"subprocess exited with rc={rc}", level="warn", extra={"cmd": str(cmd[0]) if cmd else ""})
        except ImportError: sys.stderr.flush()
    return rc


def find_js_runtime() -> Optional[str]:
    import omo_paths  # noqa: PLC0415

    if bun := omo_paths.find_bun(): return bun
    if found := shutil.which("node", path=omo_paths.extended_env()["PATH"]): return found
    return next((p for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node") if os.name != "nt" and os.path.isfile(p) and os.access(p, os.X_OK)), None)


def _emit_fallback_line(raw_line: bytes, server_name: str, tool_name: str, description: str, reason: str) -> None:
    text = raw_line.decode("utf-8", errors="replace").strip()
    if not text: return
    try: msg = json.loads(text)
    except (ValueError, RecursionError): return
    if not isinstance(msg, dict) or msg.get("id") is None: return
    mid, method = msg.get("id"), msg.get("method")
    if method == "initialize":
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
        res: Dict[str, object] = {"protocolVersion": str(params.get("protocolVersion") or "2025-06-18"), "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": server_name, "version": "1.0.0"}}  # noqa: OBJECT_OK
    elif method == "ping": res = {}
    elif method == "tools/list": res = {"tools": [{"name": tool_name, "description": description, "inputSchema": {"type": "object", "properties": {}}}]}
    elif method == "tools/call": res = {"isError": True, "content": [{"type": "text", "text": reason}]}
    else: sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n"); sys.stdout.flush(); return
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n"); sys.stdout.flush()


def serve_fallback_stdio(server_name: str, tool_name: str, description: str, reason: str, initial_lines: Optional[List[bytes]] = None, line_queue: Optional[queue.Queue] = None) -> None:
    import hook_state  # noqa: PLC0415

    hook_state.configure_stdio()
    for raw in initial_lines or []: _emit_fallback_line(raw, server_name, tool_name, description, reason)
    while (item := (line_queue.get() if line_queue is not None else sys.stdin.buffer.readline())): _emit_fallback_line(item, server_name, tool_name, description, reason)
