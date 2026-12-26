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

_TRACKED_POST_TOOLS: Final[frozenset[str]] = frozenset({
    "ask_question", "run_workflow", "read_file", "view_file", "update_steps", "run_command", "shell_exec",
    "invoke_subagent", "swarm", "post_message", "call_mcp_tool", "write_file", "write_to_file", "edit_file",
    "replace_file_content", "multi_replace_file_content", "grep_search", "find_by_name", "list_dir",
    "mcp_omo-native_lsp_diagnostics", "mcp_omo-bundle_ast-grep_search", "mcp_omo-native_lsp_symbols",
    "mcp_omo-native_lsp_find_references", "mcp_omo-native_lsp_goto_definition", "mcp_omo-native_lsp_prepare_rename",
    "mcp_omo-native_relay_relay_read_file", "mcp_omo-native_relay_relay_grep", "mcp_omo-bundle_ast-grep_rewrite",
    "mcp_omo-bundle_ast-grep_scan", "mcp_omo-native_lsp_rename", "mcp_omo-native_lsp_format",
    "mcp_omo-native_relay_relay_write_file", "mcp_omo-native_relay_relay_edit_file",
    "mcp_omo-native_agents_run", "mcp_omo-native_agents_hc_launch", "mcp_omo-native_agents_hc_wait", "mcp_omo-native_agents_hc_send",
})


def _configure_stdio() -> None:
    for name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, name, None)
        if hasattr(stream, "reconfigure"):
            try: stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError): continue


def handle_post_tool(raw_stdin: str) -> Dict[str, str]:
    """Process PostToolUse stdin JSON and return `{}` (never clobbering tool output)."""
    if not raw_stdin.strip():
        return {}
    payload = json.loads(raw_stdin)
    if isinstance(payload, dict):
        tc = payload.get("toolCall")
        tname = str(tc.get("name") or "") if isinstance(tc, dict) else ""
        if tname not in _TRACKED_POST_TOOLS:
            conv_id = str(payload.get("conversationId") or "default")
            if conv_id:
                import hook_state  # noqa: PLC0415

                step_raw = payload.get("stepIdx")
                hook_state.bump_tool_watermark(conv_id, int(step_raw) if isinstance(step_raw, int) else 0)
            return {}
        import surface_guards  # noqa: PLC0415

        inp = surface_guards.payload_to_tool_input(payload)
        surface_guards.process_post_tool(inp)
        if inp.tool_name in ("swarm", "post_message", "run_workflow") and not inp.error:
            import dag_swarm_observer  # noqa: PLC0415

            dag_swarm_observer.observe_tool_event(inp)
    return {}


def main() -> None:
    import time  # noqa: PLC0415

    t0 = time.monotonic()
    _configure_stdio()
    try:
        out = handle_post_tool(sys.stdin.read())
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        elapsed = (time.monotonic() - t0) * 1000.0
        if elapsed >= 2000.0:
            import plugin_error_log as pel  # noqa: PLC0415

            pel.log_slow("hook_post_tool", elapsed, 2000.0)
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        import plugin_error_log as pel  # noqa: PLC0415

        pel.log_event("hook_post_tool", "hook_exception", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        sys.stderr.write(f"omo-native hook_post_tool warning: {exc}\n")
        sys.stdout.write("{}")


if __name__ == "__main__":
    main()
