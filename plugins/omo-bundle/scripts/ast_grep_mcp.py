#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's bundled ast-grep MCP server."""
import json
import os
import shutil
import subprocess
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
        cli = os.path.join(root, "plugin", "runtime", "ast-grep-mcp", "cli.js")
        if os.path.isfile(cli):
            return cli
    return None


def _configure_stdio():
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError) as exc:
                sys.stderr.write(f"ast-grep stdio reconfigure skipped ({stream_name}): {exc}\n")


def serve_fallback(reason):
    _configure_stdio()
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
                "serverInfo": {"name": "omo-bundle-ast-grep-fallback", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {
                "tools": [
                    {
                        "name": "ast_grep_status",
                        "description": "Reports why OmO's bundled ast-grep MCP is unavailable on this machine.",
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
        serve_fallback("OmO bundled ast-grep-mcp not available (missing bun/node or ~/.bun/install/global/node_modules/omo-ai).")
        return
    extra_dirs = [os.path.join(HOME, ".local", "bin"), os.path.join(HOME, ".bun", "bin")]
    if not IS_WIN:
        extra_dirs.extend(["/opt/homebrew/bin", "/usr/local/bin"])
    path_parts = [d for d in extra_dirs if os.path.isdir(d)] + [os.environ.get("PATH", "")]
    env = dict(os.environ, PATH=os.pathsep.join(p for p in path_parts if p))
    if not IS_WIN:
        os.execve(runtime, [runtime, cli, "mcp"], env)
    rc = subprocess.call([runtime, cli, "mcp"], env=env)
    sys.exit(rc)


if __name__ == "__main__":
    main()
