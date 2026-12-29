#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for pinned MIT `trycua/cua` `cua-driver` or `AGY_DESKTOP_MCP_BIN`."""
from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Final

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import omo_paths  # noqa: E402
from engine_installer import (  # noqa: E402, F401
    CUA_DRIVER_REPO,
    CUA_DRIVER_TAG,
    CUA_DRIVER_VERSION,
    IS_WIN,
    DoctorReport,
    EngineInstallError,
    InstallResult,
    detect_host,
    doctor_status,
    engine_filename,
    fetch_bytes,
    find_engine,
    install_engine,
    installed_engine_version,
    resolve_desktop_command,
)


def serve_fallback(reason: str) -> None:
    import mcp_stdio_proxy  # noqa: PLC0415

    mcp_stdio_proxy.serve_fallback_stdio(
        "omo-bundle-computer-fallback",
        "computer_status",
        "Reports why the desktop computer-use MCP backend is unavailable and how to install it.",
        reason,
    )


def main() -> None:
    hook_state.configure_stdio()
    parser = argparse.ArgumentParser(description="Desktop computer-use MCP launcher (MIT trycua/cua cua-driver).")
    parser.add_argument("--install", action="store_true", help="Download and SHA-256 verify pinned MIT cua-driver.")
    parser.add_argument("--if-outdated", action="store_true", help="With --install, skip download if pinned version matches.")
    parser.add_argument("--version", default=CUA_DRIVER_VERSION, help=f"Pinned cua-driver version (default: {CUA_DRIVER_VERSION}).")
    parser.add_argument("--doctor", action="store_true", help="Print JSON desktop MCP readiness report.")
    args, _ = parser.parse_known_args()
    if args.doctor:
        print(json.dumps(doctor_status(), ensure_ascii=False))
        return
    if args.install:
        print(json.dumps(install_engine(target_version=args.version, if_outdated=args.if_outdated), ensure_ascii=False))
        return
    resolved = resolve_desktop_command()
    if not resolved:
        serve_fallback(
            "Desktop computer-use MCP backend is not installed on this machine. "
            "Install the pinned MIT trycua/cua driver (`cua-driver`) via `agy-omo desktop install`, "
            "or set `AGY_DESKTOP_MCP_BIN` (with optional `AGY_DESKTOP_MCP_ARGS`) to a custom stdio MCP binary. "
            "Run `agy-omo desktop doctor` to inspect readiness and OS permissions."
        )
        return
    cmd, _kind = resolved
    import mcp_stdio_proxy  # noqa: PLC0415

    rc = mcp_stdio_proxy.run_stdio_proxy(
        cmd,
        env=omo_paths.extended_env(),
        drop_null_id_errors=True,
        server_prefix="omo-native_computer",
    )
    sys.exit(rc)


if __name__ == "__main__":
    main()
