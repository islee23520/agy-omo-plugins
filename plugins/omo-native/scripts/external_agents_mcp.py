#!/usr/bin/env python3
"""Pure-stdlib stdio MCP server exposing Codex, Claude Code, Agy, and `hc` lanes."""
from __future__ import annotations

import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import external_agents as ea  # noqa: E402
import omo_agents_sync  # noqa: E402
import omo_harness_catalog  # noqa: E402


class UnknownToolError(Exception):
    """Raised when an MCP client calls an unregistered tool name."""


TOOLS = [
    {
        "name": "discover",
        "description": (
            "Check which external coding agent CLIs (codex, claude, agy, hc, omo) and hc templates "
            "are installed locally and optionally across connected hc fleet machines."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"includeRemote": {"type": "boolean", "description": "When true, also probes connected remote hc machines."}},
        },
    },
    {
        "name": "probe",
        "description": (
            "Check actual usability (binary, auth marker presence, active quota cooldown, and live "
            "3P Claude models when liveCheck=true) for omo.dev, codex, claude, agy, and hc."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "liveCheck": {"type": "boolean", "description": "When true, also queries live versions and `agy models`."},
                "clearCooldown": {"type": "boolean", "description": "Clear any recorded quota cooldown before probing."},
            },
        },
    },
    {
        "name": "route",
        "description": (
            "Return the live host-resolved OmO 5.1.99 category -> Codex/Claude model-matching table "
            "(uses host ~/.codex/models_cache.json, codex <-> claude cross-fallback, and agy 3P Claude "
            "quota fallback models when claude CLI is unavailable)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {
                    "type": "string",
                    "enum": sorted(list(ea.CATEGORY_ROUTING.keys()) + list(omo_harness_catalog.AGENT_ALIASES.keys())),
                    "description": "Optional single OmO category/agent to resolve; omit to inspect all.",
                }
            },
        },
    },
    {
        "name": "run",
        "description": (
            "Run a scoped subagent task via official codex (`codex exec`) or claude (`claude -p`) "
            "locally or on a remote hc machine. Uses OmO 5.1.99 category routing; when `claude` CLI is "
            "unavailable (missing or rate-limit/quota/auth failure), `fallback='cross'` automatically "
            "falls back to `agy -p` using Antigravity's 3P Claude quota (`claude-opus-5-5-*` / "
            "`claude-sonnet-5-5-*`)."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": sorted(list(ea.CATEGORY_ROUTING.keys()) + list(omo_harness_catalog.AGENT_ALIASES.keys()))},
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
            },
            "required": ["prompt"],
        },
    },
    {
        "name": "hc_launch",
        "description": (
            "Launch a persistent background interactive lane (`hc run --bg`) using an hc worker/reviewer template "
            "(codex-sol, codex-astra, codex-reviewer, codex-quick, claude-worker, claude-opus, "
            "claude-architect, claude-reviewer, claude-quick). `agy-orch` / `agy-neon` are blocked unless "
            "allowAgyOrchestrator=true with an explicit orchestratorReason for an independent multi-lane orchestrator."
        ),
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
        "name": "hc_status",
        "description": "List live hc terminals/machines and optionally inspect one terminal's metadata and tail output.",
        "inputSchema": {
            "type": "object",
            "properties": {"address": {"type": "string"}, "lines": {"type": "integer"}},
        },
    },
    {
        "name": "harness_catalog",
        "description": "Inspect full OmO 5.1.99 subsystem classification (native_direct, service_reimplemented, cloud_only_classified, policy_restricted) and native agy agent sync status.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


def _handle_call(name: str, args: dict[str, object]) -> tuple[bool, dict[str, object]]:  # noqa: OBJECT_OK
    if name == "discover":
        return False, ea.discover(include_remote=bool(args.get("includeRemote", False)))
    if name == "probe":
        if args.get("clearCooldown"):
            ea.clear_cooldown()
        return False, {"ok": True, "harnesses": ea.probe_harnesses(live_check=bool(args.get("liveCheck", False)))}
    if name == "route":
        cat = args.get("category")
        if cat:
            res = ea.resolve_route(category=str(cat), fallback="cross")
            return not bool(res.get("ok")), res
        return False, {"ok": True, "routes": ea.routing_table()}
    if name == "run":
        res = ea.run_agent(
            harness=str(args.get("harness") or "auto"),
            role=str(args.get("role") or "implementer"),
            prompt=str(args.get("prompt") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            model=args.get("model") if isinstance(args.get("model"), str) else None,
            effort=args.get("effort") if isinstance(args.get("effort"), str) else None,
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            resume_id=args.get("resumeId") if isinstance(args.get("resumeId"), str) else None,
            timeout_seconds=int(str(args.get("timeoutSeconds") or 300)),
            fallback=str(args.get("fallback") or "cross"),
            category=args.get("category") if isinstance(args.get("category"), str) else None,
        )
        return not bool(res.get("ok")), res
    if name == "hc_launch":
        res = ea.hc_launch(
            template=str(args.get("template") or ""),
            prompt=str(args.get("prompt") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            name=args.get("name") if isinstance(args.get("name"), str) else None,
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            allow_agy_orchestrator=bool(args.get("allowAgyOrchestrator", False)),
            orchestrator_reason=args.get("orchestratorReason") if isinstance(args.get("orchestratorReason"), str) else None,
        )
        return not bool(res.get("ok")), res
    if name == "hc_status":
        res = ea.hc_status(
            address=args.get("address") if isinstance(args.get("address"), str) else None,
            lines=int(str(args.get("lines") or 60)),
        )
        return not bool(res.get("ok")), res
    if name == "harness_catalog":
        catalog = omo_harness_catalog.build_catalog()
        agents_audit = omo_agents_sync.audit_agents()
        payload = {"ok": bool(catalog.get("ok") and agents_audit.get("ok")), "catalog": catalog, "agents_audit": agents_audit}
        return not bool(payload["ok"]), payload
    raise UnknownToolError(f"Unknown tool: {name}")


def main() -> None:
    """Serve JSON-RPC 2.0 MCP requests over stdio."""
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
                "serverInfo": {"name": "omo-native-external-agents", "version": "1.0.0"},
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

        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
