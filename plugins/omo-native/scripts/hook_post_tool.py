#!/usr/bin/env python3
"""Antigravity PostToolUse hook entrypoint: records receipts & queues advisories."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import surface_guards  # noqa: E402


def handle_post_tool(raw_stdin: str) -> Dict[str, str]:
    """Process PostToolUse stdin JSON and return `{}` (never clobbering tool output)."""
    if not raw_stdin.strip():
        return {}
    payload = json.loads(raw_stdin)
    if isinstance(payload, dict):
        inp = surface_guards.payload_to_tool_input(payload)
        surface_guards.process_post_tool(inp)
        if inp.tool_name in ("swarm", "post_message", "run_workflow") and not inp.error:
            import dag_swarm_observer  # noqa: PLC0415

            dag_swarm_observer.observe_tool_event(inp)
    return {}


def main() -> None:
    hook_state.configure_stdio()
    try:
        out = handle_post_tool(sys.stdin.read())
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        sys.stderr.write(f"omo-native hook_post_tool warning: {exc}\n")
        sys.stdout.write("{}")


if __name__ == "__main__":
    main()
