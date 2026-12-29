#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for BrowserSkill (`bsk mcp`)."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.append(SCRIPT_DIR)

import bundle_mcp_stdio as stdio  # noqa: E402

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


INSTALL_HINT = (
    "BrowserSkill CLI (`bsk`, MIT — Tencent/BrowserSkill) is not installed on this machine. "
    "Install it via: "
    "`curl -fsSL https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.sh | sh` (macOS/Linux) "
    "or `irm https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.ps1 | iex` (Windows), "
    "then verify with `agy-omo browser doctor`."
)


def serve_fallback():
    stdio.serve_fallback_stdio(
        "omo-bundle-bsk-fallback",
        "bsk_status",
        "Reports BrowserSkill installation status when the bsk binary is not yet installed on this machine.",
        INSTALL_HINT,
    )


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
    else:
        sys.exit(subprocess.call([bsk, "mcp"], env=env))


if __name__ == "__main__":
    main()
