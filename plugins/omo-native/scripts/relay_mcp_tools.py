#!/usr/bin/env python3
"""MCP tool schema definitions for `omo-native_relay` (`relay_mcp.py`)."""
from __future__ import annotations

from typing import Dict, List


def build_relay_mcp_tools() -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    """Build JSON Schema tool definitions for the `hc` mesh relay MCP server."""
    return [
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
                "properties": {"machine": {"type": "string"}, "includeAll": {"type": "boolean"}},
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
