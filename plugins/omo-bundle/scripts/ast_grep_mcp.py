#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's bundled ast-grep MCP server."""
from __future__ import annotations

import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.append(SCRIPT_DIR)

import bundle_mcp_stdio as stdio  # noqa: E402
import omo_paths  # noqa: E402


def find_runtime():
    return stdio.find_js_runtime()


def find_cli():
    cli = os.path.join(omo_paths.resolve_omo_plugin_dir(), "runtime", "ast-grep-mcp", "cli.js")
    return cli if os.path.isfile(cli) else None


def serve_fallback(reason):
    stdio.serve_fallback_stdio(
        "omo-bundle-ast-grep-fallback",
        "ast_grep_status",
        "Reports why OmO's bundled ast-grep MCP is unavailable on this machine.",
        reason,
    )


def _run_proxy(cmd, env):
    return stdio.run_filtered_stdio_proxy(cmd, env, "omo-bundle_ast-grep")


def main():
    runtime = find_runtime()
    cli = find_cli()
    if not runtime or not cli:
        serve_fallback("OmO bundled ast-grep-mcp not available (missing bun/node or omo-ai installation).")
        return
    env = omo_paths.extended_env()
    env.setdefault("OMO_AST_GREP_IDLE_TIMEOUT_MS", "0")
    sys.exit(_run_proxy([runtime, cli, "mcp"], env))


if __name__ == "__main__":
    main()
