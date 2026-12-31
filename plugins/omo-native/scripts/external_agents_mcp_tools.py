#!/usr/bin/env python3
"""MCP tool schema definitions for `omo-native_agents` (`external_agents_mcp.py`)."""
from __future__ import annotations

from typing import Dict, List


def build_agent_mcp_tools(categories: List[str]) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    """Build JSON Schema tool definitions for the external-agents and `hc`-lane MCP server."""
    return [
        {
            "name": "discover",
            "description": (
                "Check installed coding CLIs (codex, claude, agy, gemini, grok, hc, omo), live `hc templates --json` details, "
                "`hc_lane_mode`, and optionally connected remote hc machines."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {"includeRemote": {"type": "boolean", "description": "Probe connected remote hc machines too."}},
            },
        },
        {
            "name": "probe",
            "description": "Check usability, auth markers, quota cooldowns, and live 3P Claude models.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "liveCheck": {"type": "boolean"},
                    "clearCooldown": {"type": "boolean"},
                },
            },
        },
        {
            "name": "route",
            "description": "Return active OmO category routing (`agy-native-first` primary or configured cross-model/remote `hc` lane) or proportional multi-task allocation.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": categories},
                    "role": {"type": "string", "enum": ["implementer", "reviewer", "architect", "researcher", "quick"]},
                    "count": {"type": "integer", "description": "Optional number of parallel tasks to allocate proportionally across Codex/Claude by remaining quota."},
                },
            },
        },
        {
            "name": "run",
            "description": (
                "Run a scoped external Codex/Claude (or explicit `harness='agy'`/`'gemini'`/`'omo'`) lane. Under `agy-native-first`, prefer native "
                "`invoke_subagent` for default categories; use `run` for configured cross-model/remote routes. Whenever `hc` is "
                "installed (`executionMode='auto'|'hc'`), Codex/Claude and explicit `omo` run as persistent interactive `hc` child lanes (`hc run --bg`), "
                "while explicit `harness='gemini'` runs as bounded one-shot headless JSON via stdin (`hc exec --stdin` remotely). "
                "MCP waits are safely sliced to <=150s (default 120s) — returning `pending: true` + `laneAddress` while still running."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": categories},
                    "harness": {"type": "string", "enum": ["auto", "codex", "claude", "agy", "gemini", "grok", "omo"]},
                    "role": {"type": "string", "enum": ["implementer", "reviewer", "architect", "researcher", "quick"]},
                    "prompt": {"type": "string"},
                    "cwd": {"type": "string"},
                    "model": {"type": "string"},
                    "effort": {"type": "string"},
                    "machine": {"type": "string"},
                    "resumeId": {"type": "string"},
                    "timeoutSeconds": {"type": "integer"},
                    "fallback": {"type": "string", "enum": ["cross", "none", "agy"]},
                    "jsonSchema": {"type": "string"},
                    "serviceTier": {"type": "string", "enum": ["default", "fast", "priority", "flex"], "description": "Optional Codex service tier (`fast`/`priority` for 1.5x-2x faster Sol/Luna execution on demand)."},
                    "executionMode": {"type": "string", "enum": ["auto", "hc", "fap", "direct"]},
                    "writes": {"type": "array", "items": {"type": "string"}, "description": "Optional exclusive file/resource write locks for FAP child threads."},
                    "keepLane": {"type": "boolean", "description": "Keep launched hc terminal alive for follow-up turns (default true)."},
                },
                "required": ["prompt"],
            },
        },
        {
            "name": "hc_launch",
            "description": (
                "Launch a persistent background interactive lane (`hc run --bg`) using an hc worker/reviewer template "
                "(e.g. codex-sol, codex-sol-fast, codex-quick, codex-quick-fast, codex-astra, codex-reviewer, grok, grok-reviewer, gemini, gemini-reviewer, claude-*). "
                "`agy-orch`/`agy-neon` are blocked unless allowAgyOrchestrator=true with orchestratorReason."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "template": {"type": "string"},
                    "prompt": {"type": "string"},
                    "cwd": {"type": "string"},
                    "name": {"type": "string"},
                    "machine": {"type": "string"},
                    "category": {"type": "string", "enum": categories},
                    "allowAgyOrchestrator": {"type": "boolean"},
                    "orchestratorReason": {"type": "string"},
                },
                "required": ["template", "prompt"],
            },
        },
        {
            "name": "hc_wait",
            "description": "Wait for one `hc` lane or `--children all|any`, safely sliced to <=150s (default 120s). Returns `pending: true` and `stillRunning: true` with `laneAddress` if still working so you can call `hc_wait` again without hitting the 3m MCP deadline.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "address": {"type": "string"},
                    "children": {"type": "string", "enum": ["all", "any"]},
                    "timeoutSeconds": {"type": "integer"},
                    "outputPattern": {"type": "string"},
                },
            },
        },
        {
            "name": "hc_send",
            "description": "Send a follow-up turn to a live interactive `hc` child lane. When `wait=true`, waits are safely sliced to <=150s (default 120s) and return `pending: true` while still running.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "address": {"type": "string"},
                    "text": {"type": "string"},
                    "wait": {"type": "boolean"},
                    "timeoutSeconds": {"type": "integer"},
                    "ifStatus": {"type": "string", "enum": ["idle", "working"]},
                    "force": {"type": "boolean"},
                },
                "required": ["address", "text"],
            },
        },
        {
            "name": "hc_kill",
            "description": "Terminate a finished/unneeded `hc` child terminal and optionally remove its record.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "address": {"type": "string"},
                    "remove": {"type": "boolean"},
                },
                "required": ["address"],
            },
        },
        {
            "name": "hc_status",
            "description": "List live hc terminals/machines and optionally inspect one terminal's metadata and tail output.",
            "inputSchema": {
                "type": "object",
                "properties": {"address": {"type": "string"}, "lines": {"type": "integer"}},
            },
        },
        {
            "name": "harness_catalog",
            "description": "Inspect standalone v4.0 subsystem classification and native agy agent frontmatter audit.",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ]
