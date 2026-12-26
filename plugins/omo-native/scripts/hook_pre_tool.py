#!/usr/bin/env python3
"""Antigravity PreToolUse hook entrypoint for OmO Native surface guardrails."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final, Optional

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

_GUARDED_PRE_TOOLS: Final[frozenset[str]] = frozenset({
    "run_command", "shell_exec", "mcp_omo-native_relay_relay_shell", "mcp_omo-native_relay_relay_fanout",
    "call_mcp_tool", "write_file", "write_to_file", "run_workflow", "invoke_subagent", "swarm",
})


def _configure_stdio() -> None:
    for name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, name, None)
        if hasattr(stream, "reconfigure"):
            try: stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError): continue


def evaluate_pre_tool(raw_stdin: str) -> Dict[str, str]:
    """Evaluate PreToolUse JSON stdin payload and return allow/deny/force_ask verdict."""
    if not raw_stdin.strip():
        return {"decision": "allow"}
    payload = json.loads(raw_stdin)
    if not isinstance(payload, dict):
        return {"decision": "allow"}
    tc = payload.get("toolCall")
    tname = str(tc.get("name") or "") if isinstance(tc, dict) else ""
    if tname not in _GUARDED_PRE_TOOLS:
        return {"decision": "allow"}
    if tname == "call_mcp_tool":
        raw_args = tc.get("args") if isinstance(tc, dict) and isinstance(tc.get("args"), dict) else {}
        if str(raw_args.get("ServerName") or "").strip() != "omo-native_relay" or str(raw_args.get("ToolName") or "").strip() not in ("relay_shell", "relay_fanout"):
            return {"decision": "allow"}
    import surface_guards  # noqa: PLC0415

    inp = surface_guards.payload_to_tool_input(payload)
    verdict: Optional[surface_guards.GuardDecision] = None
    if inp.tool_name in ("run_command", "shell_exec", "mcp_omo-native_relay_relay_shell", "mcp_omo-native_relay_relay_fanout"):
        verdict = surface_guards.check_shell_command_policy(inp.args.get("CommandLine") or inp.args.get("command") or "", cwd=inp.cwd)
    elif inp.tool_name == "call_mcp_tool" and (inp.args.get("ServerName") or "").strip() == "omo-native_relay" and (inp.args.get("ToolName") or "").strip() in ("relay_shell", "relay_fanout"):
        verdict = surface_guards.check_shell_command_policy(inp.args.get("mcp_command") or "", cwd=inp.cwd)
    elif inp.tool_name in ("write_file", "write_to_file"):
        import omo_config  # noqa: PLC0415

        if not omo_config.is_hook_disabled("write-existing-file-guard", cwd=inp.cwd):
            verdict = surface_guards.check_write_existing_file(inp)
    if verdict:
        return verdict
    if inp.tool_name == "run_workflow":
        surface_guards.track_workflow_start(inp)
    if inp.tool_name in ("invoke_subagent", "swarm"):
        import omo_config  # noqa: PLC0415
        import subagent_model_guard  # noqa: PLC0415

        if not omo_config.is_hook_disabled("subagent-model-guard", cwd=inp.cwd):
            guard_fn = subagent_model_guard.check_swarm_policy if inp.tool_name == "swarm" else subagent_model_guard.check_subagent_model_policy
            sub_verdict = guard_fn(inp)
            if sub_verdict:
                return sub_verdict
    return {"decision": "allow"}


def main() -> None:
    import time  # noqa: PLC0415

    t0 = time.monotonic()
    _configure_stdio()
    try:
        out = evaluate_pre_tool(sys.stdin.read())
        sys.stdout.write(json.dumps(out, ensure_ascii=False))
        elapsed = (time.monotonic() - t0) * 1000.0
        if elapsed >= 2000.0:
            import plugin_error_log as pel  # noqa: PLC0415

            pel.log_slow("hook_pre_tool", elapsed, 2000.0)
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        import plugin_error_log as pel  # noqa: PLC0415

        pel.log_event("hook_pre_tool", "hook_exception", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        sys.stderr.write(f"omo-native hook_pre_tool warning: {exc}\n")
        sys.stdout.write(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
