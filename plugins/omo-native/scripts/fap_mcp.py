#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for FAP (`sisyphuslabs/fap-drivers`)."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final, List

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import fap_installer  # noqa: E402
import hook_state  # noqa: E402
import mcp_stdio_proxy  # noqa: E402


def serve_fallback(reason: str) -> None:
    """Serve a minimal MCP fallback when `bun` or `fap-drivers` is missing."""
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
            params = msg.get("params") if isinstance(msg.get("params"), dict) else {}
            res: Dict[str, object] = {  # noqa: OBJECT_OK
                "protocolVersion": str(params.get("protocolVersion") or "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "omo-native-fap-fallback", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            tools: List[Dict[str, object]] = [  # noqa: OBJECT_OK
                {
                    "name": "fap_status",
                    "description": "Reports why FAP (`fap-drivers`) MCP is unavailable and how to install it.",
                    "inputSchema": {"type": "object", "properties": {}},
                }
            ]
            res = {"tools": tools}
        elif method == "tools/call":
            res = {"isError": True, "content": [{"type": "text", "text": reason}]}
        else:
            sys.stdout.write(
                json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n"
            )
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


def main() -> None:
    """Launch `fap-drivers` `cli.ts mcp` through the hygiene proxy or fall back gracefully."""
    hook_state.configure_stdio()
    bun = fap_installer.find_bun()
    root = fap_installer.find_fap_drivers_root()
    if not bun or not root:
        missing = []
        if not bun:
            missing.append("bun")
        if not root:
            missing.append("fap-drivers")
        serve_fallback(
            f"FAP MCP unavailable (missing: {', '.join(missing)}). "
            "Install Bun (https://bun.sh) and run: agy-omo fap install"
        )
        return
    cli_ts = os.path.join(root, "scripts", "cli.ts")
    rc = mcp_stdio_proxy.run_stdio_proxy(
        [bun, cli_ts, "mcp"],
        drop_null_id_errors=True,
        server_prefix="omo-native_fap",
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
