#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's coding-agent-sessions server."""
from __future__ import annotations

import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

IS_WIN = os.name == "nt"


def find_bun():
    return omo_paths.find_bun()


def find_cli():
    cli = os.path.join(omo_paths.resolve_omo_plugin_dir(), "skills", "coding-agent-sessions", "scripts", "cli.ts")
    return cli if os.path.isfile(cli) else None


def serve_fallback(reason):
    import hook_state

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
        if method == "initialize":
            res = {
                "protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "omo-bundle-sessions-fallback", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {
                "tools": [
                    {
                        "name": "sessions_status",
                        "description": "Reports why OmO coding-agent-sessions MCP is unavailable on this machine.",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                ]
            }
        elif method == "tools/call":
            res = {"isError": True, "content": [{"type": "text", "text": reason}]}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


def main():
    bun = find_bun()
    cli = find_cli()
    if not bun or not cli:
        serve_fallback("OmO coding-agent-sessions MCP not available (missing bun or omo-ai plugin installation).")
        return
    env = omo_paths.extended_env()
    if not IS_WIN:
        os.execve(bun, [bun, cli, "mcp"], env)
    rc = subprocess.call([bun, cli, "mcp"], env=env)
    sys.exit(rc)


if __name__ == "__main__":
    main()
