#!/usr/bin/env python3
"""Shared concurrent, crash-isolated JSON-RPC 2.0 stdio server for `omo-native` MCP servers."""
from __future__ import annotations

import concurrent.futures
import json
import os
import sys
import threading
from typing import Callable, Dict, Final, List, Optional, Sequence, Set, Tuple, Union

import hook_state

MCP_DEFAULT_WAIT_SECONDS: Final[int] = 120
MCP_HARD_CAP_SECONDS: Final[int] = 150
JsonId = Union[str, int]
ToolPayload = Dict[str, object]  # noqa: OBJECT_OK
ToolHandler = Callable[[str, ToolPayload, str], Tuple[bool, ToolPayload]]
AsyncPredicate = Callable[[str, ToolPayload], bool]
ConvExtractor = Callable[[ToolPayload], str]


def clamp_mcp_timeout(
    raw_value: object,  # noqa: OBJECT_OK
    default_sec: int = MCP_DEFAULT_WAIT_SECONDS,
    max_sec: int = MCP_HARD_CAP_SECONDS,
) -> int:
    """Clamp an MCP wait timeout below Antigravity's 3m0s client deadline."""
    env_cap_raw = os.environ.get("OMO_MCP_MAX_WAIT_SECONDS", "").strip()
    effective_max = max(1, int(max_sec))
    if env_cap_raw:
        try:
            effective_max = max(1, min(effective_max, int(env_cap_raw)))
        except ValueError:
            sys.stderr.write(f"[mcp] ignoring invalid OMO_MCP_MAX_WAIT_SECONDS={env_cap_raw!r}\n")
    parsed = default_sec
    if raw_value is not None and str(raw_value).strip() != "":
        try:
            parsed = int(float(str(raw_value).strip()))
        except ValueError:
            parsed = default_sec
    return max(1, min(parsed, effective_max))


def _write_frame(
    payload: ToolPayload,
    write_lock: threading.Lock,
    stop_event: threading.Event,
) -> bool:
    raw = json.dumps(payload, ensure_ascii=False) + "\n"
    with write_lock:
        if stop_event.is_set():
            return False
        try:
            sys.stdout.write(raw)
            sys.stdout.flush()
            return True
        except (BrokenPipeError, OSError):
            stop_event.set()
            return False


def _is_cancelled(mid: JsonId, cancelled: Set[JsonId], cancel_lock: threading.Lock) -> bool:
    with cancel_lock:
        if mid in cancelled:
            cancelled.discard(mid)
            return True
    return False


def _invoke_tool(
    server_name: str,
    tname: str,
    targs: ToolPayload,
    conv_id: str,
    handle_call: ToolHandler,
) -> ToolPayload:
    try:
        is_err, payload = handle_call(tname, targs, conv_id)
        return {
            "isError": bool(is_err),
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
        }
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        sys.stderr.write(f"[{server_name}] tool {tname} raised {type(exc).__name__}: {exc}\n")
        sys.stderr.flush()
        err_body = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        return {"isError": True, "content": [{"type": "text", "text": json.dumps(err_body, ensure_ascii=False)}]}


def serve_stdio(
    server_name: str,
    server_version: str,
    tools: Sequence[ToolPayload],
    handle_call: ToolHandler,
    is_async_tool: Optional[AsyncPredicate] = None,
    extract_conv_id: Optional[ConvExtractor] = None,
    max_workers: int = 8,
) -> None:
    """Serve stdio MCP JSON-RPC with concurrent slow-tool dispatch and crash isolation."""
    hook_state.configure_stdio()
    write_lock = threading.Lock()
    cancel_lock = threading.Lock()
    stop_event = threading.Event()
    cancelled: Set[JsonId] = set()
    futures: List[concurrent.futures.Future[None]] = []
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, int(max_workers)))

    def dispatch_async(mid: JsonId, tname: str, targs: ToolPayload, conv_id: str) -> None:
        res = _invoke_tool(server_name, tname, targs, conv_id, handle_call)
        if not stop_event.is_set() and not _is_cancelled(mid, cancelled, cancel_lock):
            _write_frame({"jsonrpc": "2.0", "id": mid, "result": res}, write_lock, stop_event)

    try:
        for raw in sys.stdin:
            if stop_event.is_set():
                break
            line = raw.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if not isinstance(msg, dict):
                continue
            method = msg.get("method")
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            mid_raw = msg.get("id")
            if mid_raw is None:
                if method == "notifications/cancelled":
                    req_id = params.get("requestId")
                    if isinstance(req_id, (str, int)) and not isinstance(req_id, bool):
                        with cancel_lock:
                            cancelled.add(req_id)
                continue
            if not isinstance(mid_raw, (str, int)) or isinstance(mid_raw, bool):
                continue
            mid: JsonId = mid_raw

            if method == "initialize":
                res: ToolPayload = {
                    "protocolVersion": str(params.get("protocolVersion") or "2025-06-18"),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": server_name, "version": server_version},
                }
            elif method == "ping":
                res = {}
            elif method == "tools/list":
                res = {"tools": list(tools)}
            elif method == "tools/call":
                tname = str(params.get("name") or "")
                raw_args = params.get("arguments")
                targs: ToolPayload = raw_args if isinstance(raw_args, dict) else {}
                conv_id = extract_conv_id(params) if extract_conv_id else ""
                if is_async_tool is not None and is_async_tool(tname, targs):
                    futures = [f for f in futures if not f.done()]
                    futures.append(pool.submit(dispatch_async, mid, tname, targs, conv_id))
                    continue
                res = _invoke_tool(server_name, tname, targs, conv_id, handle_call)
            else:
                _write_frame(
                    {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}},
                    write_lock,
                    stop_event,
                )
                continue

            if not _is_cancelled(mid, cancelled, cancel_lock):
                _write_frame({"jsonrpc": "2.0", "id": mid, "result": res}, write_lock, stop_event)
    finally:
        if stop_event.is_set():
            pool.shutdown(wait=False)
        else:
            for fut in futures:
                fut.result()
            pool.shutdown(wait=True)
