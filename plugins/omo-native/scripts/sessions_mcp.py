#!/usr/bin/env python3
"""Pure-Python JSON-RPC 2.0 stdio MCP server for `omo-native_sessions` (core 6 harnesses)."""
from __future__ import annotations

import os, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

import mcp_jsonrpc_server as rpc  # noqa: E402
import sessions_cli  # noqa: E402
import sessions_reader as sr  # noqa: E402

JsonDict = Dict[str, object]  # noqa: OBJECT_OK


class UnknownToolError(Exception):
    """Raised when an MCP client invokes an unsupported tool name."""


TOOLS: Final[List[JsonDict]] = [
    {
        "name": "sources_list",
        "description": "List the 6 supported coding-agent session sources (agy, codex, claude, opencode, hc, fap-drivers) with availability and counts.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "sessions_list",
        "description": "List recent sessions across one or all 6 core harnesses, sorted newest-first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "source": {"type": "string", "enum": list(sr.CORE_SOURCES)},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "offset": {"type": "integer", "minimum": 0},
                "cwd": {"type": "string"},
                "query": {"type": "string"},
            },
        },
    },
    {
        "name": "sessions_search",
        "description": "Search session metadata and secret-redacted transcripts across the 6 core harnesses.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "source": {"type": "string", "enum": list(sr.CORE_SOURCES)},
                "limit": {"type": "integer", "minimum": 1, "maximum": 200},
                "cwd": {"type": "string"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "sessions_get",
        "description": "Fetch metadata for a single session by sessionId (and optional source).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sessionId": {"type": "string"},
                "source": {"type": "string", "enum": list(sr.CORE_SOURCES)},
            },
            "required": ["sessionId"],
        },
    },
    {
        "name": "transcript_read",
        "description": "Read a multibyte-safe UTF-8 head/tail slice of a session transcript with secret redaction.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sessionId": {"type": "string"},
                "source": {"type": "string", "enum": list(sr.CORE_SOURCES)},
                "path": {"type": "string"},
                "fromEnd": {"type": "boolean"},
                "offset": {"type": "integer", "minimum": 0},
                "maxBytes": {"type": "integer", "minimum": 1, "maximum": 262144},
            },
        },
    },
]


def _opt_str(val: object) -> Optional[str]:  # noqa: OBJECT_OK
    return val if isinstance(val, str) and val.strip() else None


def _opt_int(val: object, default: int) -> int:  # noqa: OBJECT_OK
    if val is None or isinstance(val, bool): return default
    try: return int(str(val).strip())
    except ValueError: return default


def _handle_call(name: str, args: JsonDict, _conv_id: str = "") -> Tuple[bool, JsonDict]:
    if name == "sources_list":
        res = sessions_cli.sources_list()
        return not bool(res.get("ok")), res
    if name == "sessions_list":
        res = sessions_cli.sessions_list(
            source=_opt_str(args.get("source")),
            limit=_opt_int(args.get("limit"), sessions_cli.DEFAULT_LIMIT),
            offset=_opt_int(args.get("offset"), 0),
            cwd=_opt_str(args.get("cwd")),
            query=_opt_str(args.get("query")),
        )
        return not bool(res.get("ok")), res
    if name == "sessions_search":
        res = sessions_cli.sessions_search(
            query=str(args.get("query") or ""),
            source=_opt_str(args.get("source")),
            limit=_opt_int(args.get("limit"), sessions_cli.DEFAULT_LIMIT),
            cwd=_opt_str(args.get("cwd")),
        )
        return not bool(res.get("ok")), res
    if name == "sessions_get":
        sid = _opt_str(args.get("sessionId")) or _opt_str(args.get("id")) or ""
        res = sessions_cli.sessions_get(session_id=sid, source=_opt_str(args.get("source")))
        return not bool(res.get("ok")), res
    if name == "transcript_read":
        raw_from_end = args.get("fromEnd")
        from_end = True if raw_from_end is None else bool(raw_from_end)
        res = sessions_cli.transcript_read(
            session_id=_opt_str(args.get("sessionId")) or _opt_str(args.get("id")),
            source=_opt_str(args.get("source")),
            path=_opt_str(args.get("path")),
            from_end=from_end,
            offset=_opt_int(args.get("offset"), 0),
            max_bytes=_opt_int(args.get("maxBytes"), sessions_cli.DEFAULT_MAX_BYTES),
        )
        return not bool(res.get("ok")), res
    raise UnknownToolError(f"Unknown tool: {name}")


def main() -> None:
    """Serve JSON-RPC 2.0 MCP requests over stdio without `bun` or `omo-ai`."""
    rpc.serve_stdio("omo-native-sessions", "4.0.0", TOOLS, _handle_call)


if __name__ == "__main__":
    main()
