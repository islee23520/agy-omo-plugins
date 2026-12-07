#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for BrowserSkill (`bsk mcp`)."""
import json
import os
import shutil
import subprocess
import sys

HOME = os.path.expanduser("~")
IS_WIN = os.name == "nt"


def find_bsk():
    env_bin = os.environ.get("BSK_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    names = ["bsk.exe", "bsk"] if IS_WIN else ["bsk"]
    candidates = []
    for name in names:
        candidates.append(os.path.join(HOME, ".local", "bin", name))
        if not IS_WIN:
            candidates.append(os.path.join("/opt/homebrew/bin", name))
            candidates.append(os.path.join("/usr/local/bin", name))
    for path in candidates:
        if os.path.isfile(path) and (IS_WIN or os.access(path, os.X_OK)):
            return path
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def _configure_stdio():
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError) as exc:
                sys.stderr.write(f"bsk stdio reconfigure skipped ({stream_name}): {exc}\n")


def serve_fallback():
    _configure_stdio()
    tools = [
        {
            "name": "bsk_status",
            "description": "Reports BrowserSkill installation status when the bsk binary is not yet installed on this machine.",
            "inputSchema": {"type": "object", "properties": {}},
        }
    ]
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
                "serverInfo": {"name": "omo-bundle-bsk-fallback", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": tools}
        elif method == "tools/call":
            res = {
                "isError": True,
                "content": [
                    {
                        "type": "text",
                        "text": "BrowserSkill CLI (`bsk`) is not installed on this machine. Install it via: ~/.bun/bin/bun ~/.gemini/config/plugins/omo-bundle/scripts/omowright_run.mjs install --browser=chrome --json",
                    }
                ],
            }
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


def main():
    bsk = find_bsk()
    if not bsk:
        serve_fallback()
        return
    extra_dirs = [os.path.join(HOME, ".local", "bin"), os.path.join(HOME, ".bun", "bin")]
    if not IS_WIN:
        extra_dirs.extend(["/opt/homebrew/bin", "/usr/local/bin"])
    path_parts = [d for d in extra_dirs if os.path.isdir(d)] + [os.environ.get("PATH", "")]
    env = dict(os.environ, PATH=os.pathsep.join(p for p in path_parts if p))
    if not IS_WIN:
        os.execve(bsk, [bsk, "mcp"], env)
    rc = subprocess.call([bsk, "mcp"], env=env)
    sys.exit(rc)


if __name__ == "__main__":
    main()
