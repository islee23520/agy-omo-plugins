#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's coding-agent-sessions server."""
import json
import os
import shutil
import subprocess
import sys

HOME = os.path.expanduser("~")
IS_WIN = os.name == "nt"


def find_bun():
    bun_names = ["bun.exe", "bun"] if IS_WIN else ["bun"]
    for name in bun_names:
        p = os.path.join(HOME, ".bun", "bin", name)
        if os.path.isfile(p) and (IS_WIN or os.access(p, os.X_OK)):
            return p
        found = shutil.which(name)
        if found:
            return found
    if not IS_WIN:
        for p in ("/opt/homebrew/bin/bun", "/usr/local/bin/bun"):
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def find_cli():
    override = os.environ.get("OMO_AI_ROOT", "").strip()
    roots = [override] if override else []
    roots.append(os.path.join(HOME, ".bun", "install", "global", "node_modules", "omo-ai"))
    for root in roots:
        cli = os.path.join(root, "plugin", "skills", "coding-agent-sessions", "scripts", "cli.ts")
        if os.path.isfile(cli):
            return cli
    return None


def serve_fallback(reason):
    script_dir = os.path.dirname(os.path.abspath(__file__))
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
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
        serve_fallback("OmO coding-agent-sessions MCP not available (missing bun or ~/.bun/install/global/node_modules/omo-ai).")
        return
    if not IS_WIN:
        os.execv(bun, [bun, cli, "mcp"])
    rc = subprocess.call([bun, cli, "mcp"])
    sys.exit(rc)


if __name__ == "__main__":
    main()
