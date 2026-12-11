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
                "Check installed coding CLIs (codex, claude, agy, hc, omo), live `hc templates --json` details, "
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
            "description": "Return quota-aware OmO category routing or proportional multi-task allocation across Codex/Claude.",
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
                "Run a scoped Codex or Claude subagent task. Whenever `hc` is installed (`executionMode='auto'|'hc'`), "
                "Codex and Claude automatically launch as persistent interactive `hc` child lanes (`hc run --bg` via "
                "host `hc templates --json` models) — NEVER one-shot `-p` or `codex exec`. Falls back to direct CLI "
                "only when `hc` is absent or `executionMode='direct'`."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "enum": categories},
                    "harness": {"type": "string", "enum": ["auto", "codex", "claude", "agy"]},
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
                    "executionMode": {"type": "string", "enum": ["auto", "hc", "direct"]},
                    "keepLane": {"type": "boolean", "description": "Keep launched hc terminal alive for follow-up turns (default true)."},
                },
                "required": ["prompt"],
            },
        },
        {
            "name": "hc_launch",
            "description": (
                "Launch a persistent background interactive lane (`hc run --bg`) using an hc worker/reviewer template "
                "(e.g. codex-sol, codex-sol-fast, codex-quick, codex-quick-fast, codex-astra, codex-reviewer, claude-*). "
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
            "description": "Wait (blocking one call, never polling) for one `hc` lane or `--children all|any`.",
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
            "description": "Send a follow-up turn to a live interactive `hc` child lane (optionally waiting).",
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
            "description": "Inspect full OmO 5.1.100 subsystem classification and native agy agent sync status.",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "model_policy",
            "description": (
                "Inspect or configure the `~/.omo/omo.jsonc` Astra delegation policy (`status`, or `set_astra` "
                "with mode `open` to clear `*astra*` exclusions per the Model Matching Guide + concurrency caps, or `off` "
                "to block Astra via `exclude_models: ['*astra*']`). Set `syncFleet=true` to sync `~/.omo/omo.jsonc` across hc machines."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["status", "set_astra"]},
                    "mode": {"type": "string", "enum": ["open", "off", "restrained"]},
                    "syncFleet": {"type": "boolean"},
                },
            },
        },
    ]
