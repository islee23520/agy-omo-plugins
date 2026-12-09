#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher and installer for OmO's `senpi-desktop-engine`."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, Final, List

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
from engine_installer import (  # noqa: E402, F401
    DEFAULT_VERSION,
    IS_WIN,
    EngineInstallError,
    InstallResult,
    detect_host,
    engine_filename,
    fetch_bytes,
    find_engine,
    install_engine,
    installed_engine_version,
    omo_version,
)


class EmptySchema(TypedDict):
    type: str
    properties: Dict[str, str]


class ToolItem(TypedDict):
    name: str
    description: str
    inputSchema: EmptySchema


class TextPart(TypedDict):
    type: str
    text: str


class McpResult(TypedDict, total=False):
    protocolVersion: str
    capabilities: Dict[str, Dict[str, bool]]
    serverInfo: Dict[str, str]
    tools: List[ToolItem]
    isError: bool
    content: List[TextPart]


def serve_fallback(reason: str) -> None:
    """Serve a minimal MCP fallback when `senpi-desktop-engine` is missing."""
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
            res: McpResult = {
                "protocolVersion": str(params.get("protocolVersion") or "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "omo-bundle-computer-fallback", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {
                "tools": [
                    {
                        "name": "computer_status",
                        "description": "Reports why OmO senpi-desktop-engine is unavailable and how to install it.",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                ]
            }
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
    """CLI entrypoint for launching or installing `senpi-desktop-engine`."""
    hook_state.configure_stdio()
    parser = argparse.ArgumentParser(description="OmO senpi-desktop-engine MCP launcher.")
    parser.add_argument("--install", action="store_true", help="Download and SHA-256 verify senpi-desktop-engine.")
    parser.add_argument("--if-outdated", action="store_true", help="With --install, skip download if version matches.")
    parser.add_argument("--version", help="Target omo-ai / release version for --install.")
    args, _ = parser.parse_known_args()
    if args.install:
        print(json.dumps(install_engine(target_version=args.version, if_outdated=args.if_outdated), ensure_ascii=False))
        return
    engine = find_engine()
    if not engine:
        py = "python" if IS_WIN else "python3"
        cmd_hint = f'{py} -I "{os.path.abspath(__file__)}" --install'
        serve_fallback(f"OmO senpi-desktop-engine is not installed on this machine. Install it via: {cmd_hint}")
        return
    cmd = [engine, "--enable-daemon", "--mcp"]
    import mcp_stdio_proxy

    rc = mcp_stdio_proxy.run_stdio_proxy(
        cmd,
        drop_null_id_errors=True,
        server_prefix="omo-native_computer",
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
