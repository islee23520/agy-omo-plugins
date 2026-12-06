#!/usr/bin/env python3
"""Cross-platform stdio MCP server exposing OmO's native git-backed memory to Antigravity (`agy`)."""
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_memory_core as core  # noqa: E402

TOOLS = [
    {
        "name": "omo_memory",
        "description": (
            "Edit or initialize OmO's persistent git-backed memory blocks (`~/.omo/memory/agents/<agentId>/repo/`) "
            "with automatic local git commit. Supports `init`, `create`, `str_replace`, `insert`, "
            "`delete`, `rename`, `update_description`, `agreements`, and `log`. Never store secrets/tokens here."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {
                    "type": "string",
                    "enum": ["create", "str_replace", "insert", "delete", "rename", "update_description", "init", "agreements", "log"],
                    "description": "Memory operation to perform.",
                },
                "reason": {"type": "string", "description": "Git commit message explaining this memory change (required for writes)."},
                "file_path": {"type": "string", "description": "Path relative to the memory repo (e.g. 'notes/foo.md', 'system/human.md')."},
                "old_path": {"type": "string", "description": "Current path for rename."},
                "new_path": {"type": "string", "description": "Destination path for rename."},
                "old_string": {"type": "string", "description": "Exact unique text to replace (str_replace)."},
                "new_string": {"type": "string", "description": "Replacement text (str_replace)."},
                "insert_line": {"type": "integer", "description": "Line index (0-based/1-based clamped) to insert at."},
                "insert_text": {"type": "string", "description": "Text to insert."},
                "description": {"type": "string", "description": "YAML frontmatter description (create, update_description)."},
                "file_text": {"type": "string", "description": "Initial markdown body text (create)."},
                "source": {"type": "string", "enum": ["user", "agent", "inferred"], "description": "Provenance of saved content."},
                "user_quote": {"type": "string", "description": "Verbatim user message when source='user'."},
                "agreements_action": {"type": "string", "enum": ["list", "add", "ack", "drop"], "description": "Action when command='agreements'."},
                "text": {"type": "string", "description": "Agreement text (1..240 chars) for agreements_action='add'."},
                "agreement_id": {"type": "string", "description": "8-char agreement ID for ack/drop."},
                "cwd": {"type": "string", "description": "Workspace directory to resolve the OmO agent identity from (defaults to current directory)."},
                "agent_id": {"type": "string", "description": "Explicit OmO agent ID override (e.g. 'agent-01234567')."},
            },
            "required": ["command"],
        },
    },
    {
        "name": "omo_memory_read",
        "description": "Read a markdown note from OmO's native memory repository by relative path.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_path": {"type": "string", "description": "Path relative to the memory repo (e.g. 'system/human.md', 'notes/foo.md')."},
                "start_line": {"type": "integer", "description": "Optional 1-based start line."},
                "end_line": {"type": "integer", "description": "Optional 1-based end line."},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["file_path"],
        },
    },
    {
        "name": "omo_memory_search",
        "description": "Search OmO's native memory notes across paths, YAML descriptions, and bodies.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Space-separated search terms (all must match)."},
                "all_agents": {"type": "boolean", "description": "Search across all local durable OmO agent repos instead of just current workspace agent."},
                "limit": {"type": "integer", "description": "Max matching notes to return (default 25)."},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
            "required": ["query"],
        },
    },
    {
        "name": "omo_memory_people",
        "description": "List people cards & relationship graph in OmO native memory, or inspect a specific person's card and observations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Optional person slug, name, or alias to inspect."},
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
        },
    },
    {
        "name": "omo_memory_status",
        "description": "Inspect the resolved OmO agent identity, HEAD commit, token footprint, dirty files, and all local durable agent repos.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cwd": {"type": "string"},
                "agent_id": {"type": "string"},
            },
        },
    },
]


def _resolve(args):
    return core.resolve_identity(cwd=args.get("cwd") or os.getcwd(), agent_id=args.get("agent_id"))


def handle_call(name, args):
    identity = _resolve(args)
    if name == "omo_memory":
        cmd = str(args.get("command") or "").strip()
        if cmd == "log":
            return core.memory_status(identity, include_log=True)
        reason = str(args.get("reason") or ("omo memory %s" % cmd))
        return core.mutate_memory(
            identity,
            cmd,
            reason,
            file_path=args.get("file_path"),
            old_path=args.get("old_path"),
            new_path=args.get("new_path"),
            old_string=args.get("old_string"),
            new_string=args.get("new_string"),
            insert_line=args.get("insert_line"),
            insert_text=args.get("insert_text"),
            description=args.get("description"),
            file_text=args.get("file_text"),
            source=args.get("source"),
            user_quote=args.get("user_quote"),
            agreements_action=args.get("agreements_action"),
            text=args.get("text"),
            agreement_id=args.get("agreement_id"),
        )
    if name == "omo_memory_read":
        return core.read_note(identity, args.get("file_path"), args.get("start_line"), args.get("end_line"))
    if name == "omo_memory_search":
        return core.search_notes(identity, args.get("query"), bool(args.get("all_agents", False)), int(args.get("limit") or 25))
    if name == "omo_memory_people":
        return core.people_info(identity, args.get("name"))
    if name == "omo_memory_status":
        return core.memory_status(identity, include_log=True)
    raise ValueError("Unknown tool: %s" % name)


def handle_message(message):
    method, mid, params = message.get("method"), message.get("id"), message.get("params") or {}
    if mid is None:
        return None
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "omo-memory", "version": "1.0.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        try:
            data = handle_call(name, args)
            text = json.dumps(data, indent=2, ensure_ascii=False)
            return {"content": [{"type": "text", "text": text[:core.MAX_READ_BYTES]}]}
        except Exception as e:
            return {"content": [{"type": "text", "text": "%s: %s" % (type(e).__name__, e)}], "isError": True}
    raise KeyError(method)


def main():
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        try:
            result = handle_message(message)
            reply = None if result is None else {"jsonrpc": "2.0", "id": message.get("id"), "result": result}
        except KeyError as e:
            reply = {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32601, "message": "Method not found: %s" % e}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
