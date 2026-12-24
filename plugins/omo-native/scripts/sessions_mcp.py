#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's coding-agent-sessions server."""
from __future__ import annotations

import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import mcp_stdio_proxy  # noqa: E402
import omo_paths  # noqa: E402

IS_WIN = os.name == "nt"


def find_bun():
    return omo_paths.find_bun()


def find_cli():
    cli = os.path.join(omo_paths.resolve_omo_plugin_dir(), "skills", "coding-agent-sessions", "scripts", "cli.ts")
    return cli if os.path.isfile(cli) else None


def serve_fallback(reason):
    mcp_stdio_proxy.serve_fallback_stdio(
        "omo-bundle-sessions-fallback",
        "sessions_status",
        "Reports why OmO coding-agent-sessions MCP is unavailable on this machine.",
        reason,
    )


def main():
    bun, cli = find_bun(), find_cli()
    if not bun or not cli:
        serve_fallback("OmO coding-agent-sessions MCP not available (missing bun or omo-ai plugin installation).")
        return
    env = omo_paths.extended_env()
    if os.environ.get("OMO_SESSIONS_PROXY", "").strip() == "1":
        sys.exit(mcp_stdio_proxy.run_stdio_proxy([bun, cli, "mcp"], env=env, drop_null_id_errors=True, server_prefix="omo-native_sessions"))
    if not IS_WIN:
        os.execve(bun, [bun, cli, "mcp"], env)
    sys.exit(subprocess.call([bun, cli, "mcp"], env=env))


if __name__ == "__main__":
    main()
