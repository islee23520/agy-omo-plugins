#!/usr/bin/env python3
"""Pure-stdlib stdio MCP server exposing native OmO-relay over `hc` (`omo-native_relay`)."""
from __future__ import annotations

import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import relay_core as relay  # noqa: E402


class UnknownToolError(Exception):
    """Raised when an MCP client calls an unknown tool name."""


TOOLS = [
    {
        "name": "relay_list_machines",
        "description": "List local machine and all connected/known `hc` (`doriface-host`) mesh machines.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "relay_shell",
        "description": "Execute a shell command on `local` or a named `hc` machine and return a structured OmO-relay outcome.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "machine": {"type": "string", "description": "Target machine name (`local` or `hc` peer name)."},
                "command": {"type": "string"},
                "cwd": {"type": "string"},
                "timeoutSeconds": {"type": "integer"},
            },
            "required": ["machine", "command"],
        },
    },
    {
        "name": "relay_fanout",
        "description": "Execute one shell command across all (`'all'`) or selected `hc` machines in parallel with per-target outcomes.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "machines": {
                    "oneOf": [{"type": "string"}, {"type": "array", "items": {"type": "string"}}],
                    "description": "'all' (default) or list of machine names.",
                },
                "cwd": {"type": "string"},
                "timeoutSeconds": {"type": "integer"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "relay_read_file",
        "description": "Read a file on `local` or any connected `hc` machine with optional 1-based line bounds.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "machine": {"type": "string"},
                "path": {"type": "string"},
                "startLine": {"type": "integer"},
                "endLine": {"type": "integer"},
                "maxBytes": {"type": "integer"},
            },
            "required": ["machine", "path"],
        },
    },
    {
        "name": "relay_write_file",
        "description": "Write UTF-8 text to a file on `local` or any connected `hc` machine.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "machine": {"type": "string"},
                "path": {"type": "string"},
                "content": {"type": "string"},
                "createParentDirs": {"type": "boolean"},
            },
            "required": ["machine", "path", "content"],
        },
    },
    {
        "name": "relay_edit_file",
        "description": "Replace an exact unique string in a file on `local` or any connected `hc` machine.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "machine": {"type": "string"},
                "path": {"type": "string"},
                "exact": {"type": "string"},
                "replacement": {"type": "string"},
            },
            "required": ["machine", "path", "exact", "replacement"],
        },
    },
    {
        "name": "relay_grep",
        "description": "Search files under a directory by regex pattern on `local` or any connected `hc` machine.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "machine": {"type": "string"},
                "directory": {"type": "string"},
                "pattern": {"type": "string"},
                "maxMatches": {"type": "integer"},
            },
            "required": ["machine", "directory", "pattern"],
        },
    },
    {
        "name": "relay_thread_list",
        "description": "List persistent `hc` terminal threads across local and remote machines.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "machine": {"type": "string"},
                "includeAll": {"type": "boolean"},
            },
        },
    },
    {
        "name": "relay_thread_create",
        "description": "Create a persistent background `hc` thread (`codex-*` / `claude-*` templates; blocks subordinate `agy-orch`/`agy-neon` unless justified).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "template": {"type": "string"},
                "prompt": {"type": "string"},
                "cwd": {"type": "string"},
                "name": {"type": "string"},
                "machine": {"type": "string"},
                "allowAgyOrchestrator": {"type": "boolean"},
                "orchestratorReason": {"type": "string"},
            },
            "required": ["template", "prompt"],
        },
    },
    {
        "name": "relay_thread_read",
        "description": "Read metadata and recent terminal output from a persistent `hc` thread.",
        "inputSchema": {
            "type": "object",
            "properties": {"address": {"type": "string"}, "lines": {"type": "integer"}},
            "required": ["address"],
        },
    },
    {
        "name": "relay_thread_send",
        "description": "Send a message to a persistent `hc` thread via `hc send`.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "address": {"type": "string"},
                "message": {"type": "string"},
                "force": {"type": "boolean"},
                "wait": {"type": "boolean"},
                "timeout": {"type": "integer"},
            },
            "required": ["address", "message"],
        },
    },
    {
        "name": "relay_thread_close",
        "description": "Terminate a persistent `hc` thread via `hc kill`.",
        "inputSchema": {
            "type": "object",
            "properties": {"address": {"type": "string"}},
            "required": ["address"],
        },
    },
]


def _handle_call(name: str, args: dict[str, object]) -> tuple[bool, dict[str, object]]:  # noqa: OBJECT_OK
    if name == "relay_list_machines":
        res = relay.list_machines()
        return not bool(res.get("ok")), res
    if name == "relay_shell":
        res = relay.run_shell(
            machine=str(args.get("machine") or "local"),
            command=str(args.get("command") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            timeout_seconds=int(str(args.get("timeoutSeconds") or 30)),
        )
        return res.get("kind") == "rejected", res
    if name == "relay_fanout":
        raw_machines = args.get("machines")
        machines_arg = raw_machines if isinstance(raw_machines, (str, list)) else None
        res = relay.fanout_shell(
            command=str(args.get("command") or ""),
            machines=machines_arg,
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            timeout_seconds=int(str(args.get("timeoutSeconds") or 30)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_read_file":
        res = relay.read_file(
            machine=str(args.get("machine") or "local"),
            path=str(args.get("path") or ""),
            start_line=int(str(args["startLine"])) if args.get("startLine") is not None else None,
            end_line=int(str(args["endLine"])) if args.get("endLine") is not None else None,
            max_bytes=int(str(args.get("maxBytes") or relay.MAX_FILE_BYTES)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_write_file":
        res = relay.write_file(
            machine=str(args.get("machine") or "local"),
            path=str(args.get("path") or ""),
            content=str(args.get("content") or ""),
            create_parent_dirs=bool(args.get("createParentDirs", True)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_edit_file":
        res = relay.edit_file(
            machine=str(args.get("machine") or "local"),
            path=str(args.get("path") or ""),
            exact=str(args.get("exact") or ""),
            replacement=str(args.get("replacement") or ""),
        )
        return not bool(res.get("ok")), res
    if name == "relay_grep":
        res = relay.grep_files(
            machine=str(args.get("machine") or "local"),
            directory=str(args.get("directory") or ""),
            pattern=str(args.get("pattern") or ""),
            max_matches=int(str(args.get("maxMatches") or 100)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_thread_list":
        res = relay.thread_list(
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            include_all=bool(args.get("includeAll", False)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_thread_create":
        res = relay.thread_create(
            template=str(args.get("template") or ""),
            prompt=str(args.get("prompt") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            name=args.get("name") if isinstance(args.get("name"), str) else None,
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            allow_agy_orchestrator=bool(args.get("allowAgyOrchestrator", False)),
            orchestrator_reason=args.get("orchestratorReason") if isinstance(args.get("orchestratorReason"), str) else None,
        )
        return not bool(res.get("ok")), res
    if name == "relay_thread_read":
        res = relay.thread_read(address=str(args.get("address") or ""), lines=int(str(args.get("lines") or 80)))
        return not bool(res.get("ok")), res
    if name == "relay_thread_send":
        res = relay.thread_send(
            address=str(args.get("address") or ""),
            message=str(args.get("message") or ""),
            force=bool(args.get("force", False)),
            wait=bool(args.get("wait", False)),
            timeout=int(str(args.get("timeout") or 180)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_thread_close":
        res = relay.thread_close(address=str(args.get("address") or ""))
        return not bool(res.get("ok")), res
    raise UnknownToolError(f"Unknown tool: {name}")


def main() -> None:
    """Serve JSON-RPC 2.0 MCP requests over stdio."""
    hook_state.configure_stdio()
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        mid = msg.get("id")
        if mid is None:
            continue
        method = msg.get("method")
        params = msg.get("params") or {}

        if method == "initialize":
            res: dict[str, object] = {  # noqa: OBJECT_OK
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "omo-native-relay", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            try:
                is_err, payload = _handle_call(tname, targs)
                res = {"isError": is_err, "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}]}
            except (UnknownToolError, ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
                res = {"isError": True, "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}]}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue

        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
