#!/usr/bin/env python3
"""Idempotent OS-aware `hooks.json` command renderer for `agy-omo-core` native acceleration."""
from __future__ import annotations

import re
from typing import Final, Tuple

import hc_fleet_transport

_HOOK_SPECS: Final[Tuple[Tuple[re.Pattern[str], str, str], ...]] = (
    (
        re.compile(
            r'("command"\s*:\s*")(?:'
            r'python3?\s+-X\s+utf8\s+-I\s+\./scripts/hook_pre_tool\.py'
            r'|(?:\./bin/agy-omo-core|\.\\{1,2}bin\\{1,2}agy-omo-core\.exe)\s+hook\s+pre-tool'
            r')(")'
        ),
        "pre-tool",
        "hook_pre_tool.py",
    ),
    (
        re.compile(
            r'("command"\s*:\s*")(?:'
            r'python3?\s+-X\s+utf8\s+-I\s+\./scripts/hook_post_tool\.py'
            r'|(?:\./bin/agy-omo-core|\.\\{1,2}bin\\{1,2}agy-omo-core\.exe)\s+hook\s+post-tool'
            r')(")'
        ),
        "post-tool",
        "hook_post_tool.py",
    ),
    (
        re.compile(
            r'("command"\s*:\s*")(?:'
            r'python3?\s+-X\s+utf8\s+-I\s+\./scripts/hook_stop\.py'
            r'|(?:\./bin/agy-omo-core|\.\\{1,2}bin\\{1,2}agy-omo-core\.exe)\s+hook\s+stop'
            r')(")'
        ),
        "stop",
        "hook_stop.py",
    ),
)


def render_hooks_for_os(hooks_text: str, os_kind: str, has_native_bin: bool) -> bytes:
    """Idempotently render `hooks.json` for `os_kind` with native binary or Python fallback."""
    rendered = hc_fleet_transport.render_python_commands(hooks_text, os_kind).decode("utf-8")
    py_exe = "python" if os_kind == "windows" else "python3"
    bin_ref = r".\\bin\\agy-omo-core.exe" if os_kind == "windows" else "./bin/agy-omo-core"
    for pat, subcmd, py_script in _HOOK_SPECS:
        cmd = f"{bin_ref} hook {subcmd}" if has_native_bin else f"{py_exe} -X utf8 -I ./scripts/{py_script}"
        rendered = pat.sub(lambda m, c=cmd: f"{m.group(1)}{c}{m.group(2)}", rendered)
    return rendered.encode("utf-8")
