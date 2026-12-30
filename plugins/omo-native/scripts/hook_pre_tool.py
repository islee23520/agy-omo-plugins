#!/usr/bin/env python3
"""Antigravity PreToolUse hook entrypoint for OmO Native surface guardrails."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from typing import Dict, Final, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

_GUARDED_PRE_TOOLS: Final[frozenset[str]] = frozenset({
    "run_command", "shell_exec", "mcp_omo-native_relay_relay_shell", "mcp_omo-native_relay_relay_fanout",
    "call_mcp_tool", "write_file", "write_to_file", "run_workflow", "invoke_subagent", "swarm",
})
MEMORY_PERSONA_AGENTS: Final[frozenset[str]] = frozenset({"dream", "reflection", "facts", "kibitzer"})
_MEM_BUILTIN_ALLOW: Final[frozenset[str]] = frozenset({"read_file", "send_message", "finish"})
_MEM_SESSIONS_ALLOW: Final[frozenset[str]] = frozenset({"sessions_list", "sessions_get", "sessions_search", "sources_list", "transcript_read"})
_DREAM_MEM_ALLOW: Final[frozenset[str]] = frozenset({"omo_memory", "omo_memory_read", "omo_memory_search", "omo_memory_people", "omo_memory_status"})
_FACTS_MEM_ALLOW: Final[frozenset[str]] = frozenset({"omo_memory_read", "omo_memory_search", "omo_memory_status", "omo_memory_record_fact", "omo_memory_record_agreement", "omo_memory_people"})
_KIBITZER_MEM_ALLOW: Final[frozenset[str]] = frozenset({"omo_memory_read", "omo_memory_search", "omo_memory_status", "omo_memory_nudge"})
_MEM_MUTATING_TOOLS: Final[frozenset[str]] = frozenset({"omo_memory", "omo_memory_record_fact", "omo_memory_record_agreement", "omo_memory_nudge"})


def _resolve_memory_persona(payload: Dict[str, object]) -> Tuple[str, Dict[str, str]]:  # noqa: OBJECT_OK
    meta: Dict[str, str] = {}
    conv_id = str(payload.get("conversationId") or "").strip()
    if conv_id:
        base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
        mp = os.path.join(base, hashlib.sha256(conv_id.encode("utf-8", errors="replace")).hexdigest()[:24], "memory_persona.json")
        if os.path.isfile(mp):
            try:
                with open(mp, "r", encoding="utf-8", errors="replace") as fh:
                    marker = json.load(fh)
                if isinstance(marker, dict):
                    meta = {k: str(marker.get(k) or "").strip() for k in ("persona", "cwd", "agent_id")}
            except (OSError, ValueError): pass
    for key in ("agentName", "agentType", "subagentName", "subagentType", "persona"):
        val = str(payload.get(key) or "").strip().lower()
        if val in MEMORY_PERSONA_AGENTS:
            return val, meta
    for ekey in ("AGY_AGENT_NAME", "OMO_AGENT_NAME"):
        val = os.environ.get(ekey, "").strip().lower()
        if val in MEMORY_PERSONA_AGENTS:
            return val, meta
    mp_persona = meta.get("persona", "").lower()
    return (mp_persona, meta) if mp_persona in MEMORY_PERSONA_AGENTS else ("", meta)


def _resolve_agent_id_for_cwd(cwd: str) -> str:
    bdir = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(SCRIPT_DIR)), "omo-bundle", "scripts"))
    if not os.path.isdir(bdir):
        bdir = os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-bundle", "scripts")
    if os.path.isdir(bdir) and bdir not in sys.path:
        sys.path.append(bdir)
    try:
        import omo_memory_core as mc  # noqa: PLC0415

        return str(mc.resolve_identity(cwd=cwd).get("agent_id") or "")
    except (ImportError, OSError, ValueError):
        return ""


def _memory_mutation_scope_ok(payload: Dict[str, object], meta: Dict[str, str], mtool: str, margs: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    if mtool not in _MEM_MUTATING_TOOLS:
        return True
    if mtool == "omo_memory" and str(margs.get("command") or margs.get("action") or margs.get("cmd") or "").strip().lower() in ("read", "status", "log"):
        return True
    bound_cwd = meta.get("cwd") or str(payload.get("cwd") or "").strip()
    bound_aid = meta.get("agent_id") or (_resolve_agent_id_for_cwd(bound_cwd) if bound_cwd else "")
    raw_aid, raw_cwd = margs.get("agent_id"), margs.get("cwd")
    if (raw_aid is not None and (not isinstance(raw_aid, str) or raw_aid != raw_aid.strip())) or (raw_cwd is not None and (not isinstance(raw_cwd, str) or raw_cwd != raw_cwd.strip())):
        return False
    caller_aid, caller_cwd = (raw_aid or ""), (raw_cwd or "")
    if not caller_aid and not caller_cwd:
        return False
    if caller_aid and (not bound_aid or caller_aid != bound_aid):
        return False
    if caller_cwd:
        if not bound_cwd or not os.path.isabs(caller_cwd) or (os.name == "nt" and not os.path.splitdrive(caller_cwd)[0]):
            return False
        if caller_cwd.startswith("\\") and not caller_cwd.startswith("\\\\"):
            return False
        if os.path.realpath(caller_cwd) != os.path.realpath(bound_cwd):
            c_aid = _resolve_agent_id_for_cwd(caller_cwd)
            if not bound_aid or not c_aid or c_aid != bound_aid:
                return False
    return True


def _check_memory_persona_isolation(payload: Dict[str, object], tname: str, raw_args: Dict[str, object]) -> Optional[Dict[str, str]]:  # noqa: OBJECT_OK
    persona, meta = _resolve_memory_persona(payload)
    if not persona or not tname:
        return None
    if tname in _MEM_BUILTIN_ALLOW:
        return None
    srv, mtool, margs = "", "", raw_args
    if tname == "call_mcp_tool":
        srv, mtool = str(raw_args.get("ServerName") or "").strip(), str(raw_args.get("ToolName") or "").strip()
        margs = raw_args.get("Arguments") if isinstance(raw_args.get("Arguments"), dict) else {}
    elif tname.startswith("mcp_omo-bundle_omo-memory_"):
        srv, mtool = "omo-bundle_omo-memory", tname[len("mcp_omo-bundle_omo-memory_"):]
    elif tname.startswith("mcp_omo-native_sessions_"):
        srv, mtool = "omo-native_sessions", tname[len("mcp_omo-native_sessions_"):]
    if srv == "omo-native_sessions" and mtool in _MEM_SESSIONS_ALLOW:
        return None
    if srv == "omo-bundle_omo-memory" and mtool:
        allowed = _DREAM_MEM_ALLOW if persona in ("dream", "reflection") else (_FACTS_MEM_ALLOW if persona == "facts" else _KIBITZER_MEM_ALLOW)
        if mtool in allowed:
            if not _memory_mutation_scope_ok(payload, meta, mtool, margs):
                return {"decision": "deny", "reason": f"[omo-native memory-isolation] Persona '{persona}' mutation target does not match bound $MEMORY_DIR identity."}
            return None
    label = f"{srv}:{mtool}" if srv else tname
    return {"decision": "deny", "reason": f"[omo-native memory-isolation] Persona '{persona}' is restricted to $MEMORY_DIR MCP tools and read_file; blocked '{label}'."}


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
    raw_args = tc.get("args") if isinstance(tc, dict) and isinstance(tc.get("args"), dict) else {}
    iso_verdict = _check_memory_persona_isolation(payload, tname, raw_args)
    if iso_verdict:
        return iso_verdict
    if tname not in _GUARDED_PRE_TOOLS:
        return {"decision": "allow"}
    if tname == "call_mcp_tool":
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
