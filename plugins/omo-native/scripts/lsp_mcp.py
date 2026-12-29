#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for MIT `blackwell-systems/agent-lsp`."""
from __future__ import annotations

import os
import sys
from typing import Dict

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import lsp_installer  # noqa: E402
import mcp_stdio_proxy  # noqa: E402


def build_lsp_env() -> Dict[str, str]:
    env = lsp_installer.lsp_extended_env()
    env["AGENT_LSP_OUTPUT_FORMAT"] = "json"
    return env


def serve_fallback(reason: str) -> None:
    mcp_stdio_proxy.serve_fallback_stdio(
        "omo-bundle-lsp-fallback",
        "lsp_status",
        "Reports why the MIT blackwell-systems/agent-lsp MCP server is unavailable on this machine.",
        reason,
    )


def main() -> None:
    binary = lsp_installer.find_lsp_binary()
    if not binary:
        serve_fallback(
            "MIT blackwell-systems/agent-lsp binary not found. "
            f"Run `agy-omo lsp install` (pinned v{lsp_installer.AGENT_LSP_VERSION}) or set AGY_LSP_BIN."
        )
        return
    cmd = [binary, *lsp_installer.parse_lsp_args()]
    env = build_lsp_env()
    sys.exit(
        mcp_stdio_proxy.run_stdio_proxy(
            cmd,
            env=env,
            drop_unknown_notifications=True,
            drop_null_id_errors=True,
            server_prefix="omo-native_lsp",
        )
    )


if __name__ == "__main__":
    main()
