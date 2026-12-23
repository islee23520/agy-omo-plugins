#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's bundled LSP daemon."""
from __future__ import annotations

import json
import os
import shutil
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

HOME = os.path.expanduser("~")
IS_WIN = os.name == "nt"


def find_runtime():
    bun = omo_paths.find_bun()
    if bun:
        return bun
    found = shutil.which("node", path=omo_paths.extended_env()["PATH"])
    if found:
        return found
    if not IS_WIN:
        for p in ("/opt/homebrew/bin/node", "/usr/local/bin/node"):
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def find_cli():
    cli = os.path.join(omo_paths.resolve_omo_plugin_dir(), "runtime", "lsp-daemon", "dist", "cli.js")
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
                "serverInfo": {"name": "omo-bundle-lsp-fallback", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {
                "tools": [
                    {
                        "name": "lsp_status",
                        "description": "Reports why OmO's bundled LSP daemon MCP is unavailable on this machine.",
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
    runtime = find_runtime()
    cli = find_cli()
    if not runtime or not cli:
        serve_fallback("OmO bundled lsp-daemon not available (missing bun/node or omo-ai plugin installation).")
        return
    env = omo_paths.extended_env(
        extra_dirs=(
            os.path.join(HOME, ".cargo", "bin"),
            os.path.join(HOME, "go", "bin"),
        )
    )
    import mcp_stdio_proxy

    rc = mcp_stdio_proxy.run_stdio_proxy(
        [runtime, cli, "mcp"],
        env=env,
        drop_unknown_notifications=True,
        drop_null_id_errors=True,
        server_prefix="omo-native_lsp",
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
