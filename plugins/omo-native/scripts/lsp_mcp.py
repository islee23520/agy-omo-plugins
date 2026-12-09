#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's bundled LSP daemon."""
import json
import os
import shutil
import sys

HOME = os.path.expanduser("~")
IS_WIN = os.name == "nt"


def find_runtime():
    bun_names = ["bun.exe", "bun"] if IS_WIN else ["bun"]
    for name in bun_names:
        p = os.path.join(HOME, ".bun", "bin", name)
        if os.path.isfile(p) and (IS_WIN or os.access(p, os.X_OK)):
            return p
    for cmd in ("bun", "node"):
        found = shutil.which(cmd)
        if found:
            return found
    if not IS_WIN:
        for p in ("/opt/homebrew/bin/bun", "/opt/homebrew/bin/node", "/usr/local/bin/node"):
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def find_cli():
    override = os.environ.get("OMO_AI_ROOT", "").strip()
    roots = [override] if override else []
    roots.append(os.path.join(HOME, ".bun", "install", "global", "node_modules", "omo-ai"))
    for root in roots:
        cli = os.path.join(root, "plugin", "runtime", "lsp-daemon", "dist", "cli.js")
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
        serve_fallback("OmO bundled lsp-daemon not available (missing bun/node or ~/.bun/install/global/node_modules/omo-ai).")
        return
    extra_dirs = [
        os.path.join(HOME, ".local", "bin"),
        os.path.join(HOME, ".bun", "bin"),
        os.path.join(HOME, ".cargo", "bin"),
        os.path.join(HOME, "go", "bin"),
    ]
    if not IS_WIN:
        extra_dirs.extend(["/opt/homebrew/bin", "/usr/local/bin"])
    path_parts = [d for d in extra_dirs if os.path.isdir(d)] + [os.environ.get("PATH", "")]
    env = dict(os.environ, PATH=os.pathsep.join(p for p in path_parts if p))
    script_dir = os.path.dirname(os.path.abspath(__file__))
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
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
