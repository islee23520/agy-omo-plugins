#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's bundled LSP daemon."""
from __future__ import annotations

import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import mcp_stdio_proxy  # noqa: E402
import omo_paths  # noqa: E402

HOME = os.path.expanduser("~")


def find_runtime():
    return mcp_stdio_proxy.find_js_runtime()


def find_cli():
    cli = os.path.join(omo_paths.resolve_omo_plugin_dir(), "runtime", "lsp-daemon", "dist", "cli.js")
    return cli if os.path.isfile(cli) else None


def serve_fallback(reason):
    mcp_stdio_proxy.serve_fallback_stdio(
        "omo-bundle-lsp-fallback",
        "lsp_status",
        "Reports why OmO's bundled LSP daemon MCP is unavailable on this machine.",
        reason,
    )


def main():
    runtime, cli = find_runtime(), find_cli()
    if not runtime or not cli:
        serve_fallback("OmO bundled lsp-daemon not available (missing bun/node or omo-ai plugin installation).")
        return
    env = omo_paths.extended_env(extra_dirs=(os.path.join(HOME, ".cargo", "bin"), os.path.join(HOME, "go", "bin")))
    sys.exit(mcp_stdio_proxy.run_stdio_proxy([runtime, cli, "mcp"], env=env, drop_unknown_notifications=True, drop_null_id_errors=True, server_prefix="omo-native_lsp"))


if __name__ == "__main__":
    main()
