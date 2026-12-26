#!/usr/bin/env python3
"""Shared concurrent, crash-isolated JSON-RPC 2.0 stdio server for `omo-native` MCP servers."""
from __future__ import annotations

import collections, json, os, sys, threading, time
from typing import Callable, Dict, Final, List, Optional, Sequence, Set, Tuple, Union

import hook_state
import plugin_error_log as pel

MCP_DEFAULT_WAIT_SECONDS: Final[int] = 120
MCP_HARD_CAP_SECONDS: Final[int] = 150
JsonId = Union[str, int]
ToolPayload = Dict[str, object]  # noqa: OBJECT_OK
ToolHandler = Callable[[str, ToolPayload, str], Tuple[bool, ToolPayload]]
AsyncPredicate = Callable[[str, ToolPayload], bool]
ConvExtractor = Callable[[ToolPayload], str]
_REQ_CTX = threading.local()


def current_cancel_event() -> Optional[threading.Event]:
    """Return the active request's cancellation event inside an async tool worker, if any."""
    ev = getattr(_REQ_CTX, "cancel_event", None); return ev if isinstance(ev, threading.Event) else None


def is_request_cancelled() -> bool:
    """Return True if the current MCP tool request or server shutdown was cancelled."""
    ev = current_cancel_event(); return bool(ev is not None and ev.is_set())


def clamp_mcp_timeout(raw_value: object, default_sec: int = MCP_DEFAULT_WAIT_SECONDS, max_sec: int = MCP_HARD_CAP_SECONDS) -> int:  # noqa: OBJECT_OK
    """Clamp an MCP wait timeout below Antigravity's 3m0s client deadline."""
    env_cap_raw, effective_max = os.environ.get("OMO_MCP_MAX_WAIT_SECONDS", "").strip(), max(1, int(max_sec))
    if env_cap_raw:
        try: effective_max = max(1, min(effective_max, int(env_cap_raw)))
        except ValueError: sys.stderr.write(f"[mcp] ignoring invalid OMO_MCP_MAX_WAIT_SECONDS={env_cap_raw!r}\n")
    parsed = default_sec
    if raw_value is not None and str(raw_value).strip() != "":
        try: parsed = int(float(str(raw_value).strip()))
        except ValueError: parsed = default_sec
    return max(1, min(parsed, effective_max))


def _silence_broken_stdout() -> None:
    try:
        fd = sys.stdout.fileno()
        if isinstance(fd, int) and fd >= 0 and not os.isatty(fd):
            dn = os.open(os.devnull, os.O_WRONLY)
            try: os.dup2(dn, fd)
            finally: os.close(dn)
    except (AttributeError, OSError, ValueError): return


def _write_frame(payload: ToolPayload, write_lock: threading.Lock, stop_event: threading.Event, on_broken: Optional[Callable[[], None]] = None) -> bool:
    raw = json.dumps(payload, ensure_ascii=False) + "\n"
    if not raw.isascii(): raw = raw.encode("utf-8", errors="replace").decode("utf-8")
    with write_lock:
        if stop_event.is_set(): return False
        try: sys.stdout.write(raw); sys.stdout.flush(); return True
        except (BrokenPipeError, OSError):
            _silence_broken_stdout(); stop_event.set()
            if on_broken is not None: on_broken()
            return False


def _is_cancelled(mid: JsonId, cancelled: Dict[JsonId, bool], cancel_lock: threading.Lock) -> bool:
    with cancel_lock: return bool(cancelled.pop(mid, False))


def _invoke_tool(server_name: str, tname: str, targs: ToolPayload, conv_id: str, handle_call: ToolHandler) -> ToolPayload:
    try:
        is_err, payload = handle_call(tname, targs, conv_id)
        return {"isError": bool(is_err), "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}]}
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        pel.log_event(f"mcp:{server_name}", "mcp_tool_exception", f"{tname}: {type(exc).__name__}: {exc}", exc=exc, extra={"tool": tname})
        sys.stderr.write(f"[{server_name}] tool {tname} raised {type(exc).__name__}: {exc}\n"); sys.stderr.flush()
        return {"isError": True, "content": [{"type": "text", "text": json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False)}]}


def serve_stdio(
    server_name: str,
    server_version: str,
    tools: Sequence[ToolPayload],
    handle_call: ToolHandler,
    is_async_tool: Optional[AsyncPredicate] = None,
    extract_conv_id: Optional[ConvExtractor] = None,
    max_workers: int = 8,
    on_shutdown: Optional[Callable[[], None]] = None,
    max_pending: int = 0,
    eof_drain_grace_sec: float = 0.25,
) -> None:
    """Serve stdio MCP JSON-RPC with bounded daemon async workers, cancellation, and prompt exit."""
    hook_state.configure_stdio()
    write_lock, cancel_lock = threading.Lock(), threading.Lock()
    drain_cond, line_cond = threading.Condition(cancel_lock), threading.Condition()
    stop_event = threading.Event()
    cancelled: "collections.OrderedDict[JsonId, bool]" = collections.OrderedDict()
    active_cancels: Dict[JsonId, threading.Event] = {}
    running: Set[threading.Event] = set()
    worker_limit = max(1, int(max_workers))
    pending_limit = max(1, int(max_pending)) if max_pending > 0 else max(64, worker_limit * 16)
    cancel_limit = max(256, pending_limit * 4)
    line_limit = max(128, pending_limit * 2)
    pending: collections.deque[Tuple[JsonId, str, ToolPayload, str, threading.Event]] = collections.deque()
    line_buf: collections.deque[object] = collections.deque()  # noqa: OBJECT_OK
    eof_reached, line_eof, alive_workers = False, False, 0

    def trigger_stop() -> None:
        stop_event.set()
        with line_cond: line_cond.notify_all()
        with drain_cond: drain_cond.notify_all()

    def read_stdin() -> None:
        nonlocal line_eof
        try:
            for raw in sys.stdin:
                with line_cond:
                    while not stop_event.is_set() and len(line_buf) >= line_limit: line_cond.wait(0.05)
                    if stop_event.is_set(): break
                    line_buf.append(raw); line_cond.notify()
        except (OSError, BrokenPipeError, ValueError, KeyboardInterrupt) as exc:
            with line_cond: line_buf.append(exc); line_cond.notify()
        finally:
            with line_cond: line_eof = True; line_cond.notify_all()

    def worker_loop(first_task: Optional[Tuple[JsonId, str, ToolPayload, str, threading.Event]] = None) -> None:
        nonlocal alive_workers
        task = first_task
        try:
            while True:
                if task is None:
                    with drain_cond:
                        while not stop_event.is_set() and not pending:
                            if eof_reached: return
                            drain_cond.wait(0.05)
                        if stop_event.is_set() or not pending: return
                        task = pending.popleft()
                        if task[4].is_set():
                            if active_cancels.get(task[0]) is task[4]: active_cancels.pop(task[0], None)
                            cancelled.pop(task[0], None)
                            task = None; drain_cond.notify_all(); continue
                        running.add(task[4])
                mid, tname, targs, conv_id, req_cancel = task; task = None
                try:
                    _REQ_CTX.cancel_event = req_cancel
                    res = _invoke_tool(server_name, tname, targs, conv_id, handle_call)
                    with drain_cond: send_res = not stop_event.is_set() and not req_cancel.is_set() and not cancelled.pop(mid, False)
                    if send_res: _write_frame({"jsonrpc": "2.0", "id": mid, "result": res}, write_lock, stop_event, trigger_stop)
                finally:
                    _REQ_CTX.cancel_event = None
                    with drain_cond:
                        if active_cancels.get(mid) is req_cancel: active_cancels.pop(mid, None)
                        if req_cancel.is_set(): cancelled.pop(mid, None)
                        running.discard(req_cancel); drain_cond.notify_all()
        finally:
            with drain_cond: alive_workers = max(0, alive_workers - 1); drain_cond.notify_all()

    threading.Thread(target=read_stdin, daemon=True).start()
    try:
        while not stop_event.is_set():
            with line_cond:
                while not stop_event.is_set() and not line_buf and not line_eof: line_cond.wait(0.05)
                if stop_event.is_set() or (not line_buf and line_eof): break
                item = line_buf.popleft(); line_cond.notify()
            if isinstance(item, BaseException): raise item
            if not isinstance(item, str) or not (line := item.strip()): continue
            try: msg = json.loads(line)
            except (ValueError, RecursionError): continue
            if not isinstance(msg, dict): continue
            method = msg.get("method")
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            mid_raw = msg.get("id")
            if mid_raw is None:
                if method == "notifications/cancelled":
                    req_id = params.get("requestId")
                    if isinstance(req_id, (str, int)) and not isinstance(req_id, bool):
                        with drain_cond:
                            ev = active_cancels.get(req_id)
                            if ev is not None:
                                ev.set(); cancelled.pop(req_id, None)
                                if pending:
                                    kept = [t for t in pending if t[4] is not ev]
                                    if len(kept) != len(pending):
                                        pending.clear(); pending.extend(kept)
                                        if active_cancels.get(req_id) is ev: active_cancels.pop(req_id, None)
                                drain_cond.notify_all()
                            else:
                                cancelled[req_id] = True; cancelled.move_to_end(req_id)
                                while len(cancelled) > cancel_limit: cancelled.popitem(last=False)
                continue
            if not isinstance(mid_raw, (str, int)) or isinstance(mid_raw, bool): continue
            mid: JsonId = mid_raw

            if method == "initialize":
                res: ToolPayload = {"protocolVersion": str(params.get("protocolVersion") or "2025-06-18"), "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": server_name, "version": server_version}}
            elif method == "ping": res = {}
            elif method == "tools/list": res = {"tools": list(tools)}
            elif method == "tools/call":
                tname, raw_args = str(params.get("name") or ""), params.get("arguments")
                targs: ToolPayload = raw_args if isinstance(raw_args, dict) else {}
                conv_id = extract_conv_id(params) if extract_conv_id else ""
                if is_async_tool is not None and is_async_tool(tname, targs):
                    req_cancel, overloaded, spawn_wt = threading.Event(), False, None
                    with drain_cond:
                        if cancelled.pop(mid, False): continue
                        if alive_workers < worker_limit and len(running) + len(pending) >= alive_workers:
                            active_cancels[mid] = req_cancel; running.add(req_cancel); alive_workers += 1
                            spawn_wt = threading.Thread(target=worker_loop, args=((mid, tname, targs, conv_id, req_cancel),), daemon=True)
                        elif len(pending) >= pending_limit: overloaded = True
                        else: active_cancels[mid] = req_cancel; pending.append((mid, tname, targs, conv_id, req_cancel)); drain_cond.notify()
                    if spawn_wt is not None: spawn_wt.start()
                    elif overloaded: _write_frame({"jsonrpc": "2.0", "id": mid, "error": {"code": -32001, "message": "Server overloaded"}}, write_lock, stop_event, trigger_stop)
                    continue
                res = _invoke_tool(server_name, tname, targs, conv_id, handle_call)
            else:
                _write_frame({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}, write_lock, stop_event, trigger_stop); continue

            if not _is_cancelled(mid, cancelled, cancel_lock):
                _write_frame({"jsonrpc": "2.0", "id": mid, "result": res}, write_lock, stop_event, trigger_stop)
    except (OSError, BrokenPipeError, ValueError, KeyboardInterrupt) as exc:
        stop_event.set()
        if not isinstance(exc, (BrokenPipeError, KeyboardInterrupt)):
            pel.log_event(f"mcp:{server_name}", "mcp_stdio_closed", f"{type(exc).__name__}: {exc}", level="warn", exc=exc)
    finally:
        if not stop_event.is_set():
            stalled_since: Optional[float] = None
            with drain_cond:
                eof_reached = True
                to_spawn: List[threading.Thread] = []
                while pending and alive_workers < worker_limit and len(running) + len(pending) > alive_workers:
                    alive_workers += 1; to_spawn.append(threading.Thread(target=worker_loop, daemon=True))
                drain_cond.notify_all()
            for wt in to_spawn: wt.start()
            with drain_cond:
                while not stop_event.is_set():
                    has_live_run, has_live_pend = any(not ev.is_set() for ev in running), any(not t[4].is_set() for t in pending)
                    if not has_live_run and not has_live_pend: break
                    if has_live_pend and not has_live_run and sum(1 for ev in running if ev.is_set()) >= alive_workers:
                        now = time.monotonic()
                        if stalled_since is None: stalled_since = now
                        rem = max(0.0, float(eof_drain_grace_sec)) - (now - stalled_since)
                        if rem <= 0.0:
                            for t in pending: t[4].set()
                            pending.clear(); break
                        drain_cond.wait(min(0.05, rem))
                    else: stalled_since = None; drain_cond.wait(0.05)
        stop_event.set()
        with line_cond: line_cond.notify_all()
        with drain_cond:
            eof_reached = True
            for ev in list(running): ev.set()
            for t in pending: t[4].set()
            pending.clear(); drain_cond.notify_all()
        if on_shutdown is not None:
            try: on_shutdown()
            except Exception as sd_exc: pel.log_event(f"mcp:{server_name}", "mcp_shutdown_error", str(sd_exc), exc=sd_exc)  # noqa: BROAD_EXCEPT_OK
