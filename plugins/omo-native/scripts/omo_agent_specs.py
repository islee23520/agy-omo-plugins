#!/usr/bin/env python3
"""Static OmO 5.1.99 agent tool specs, persona defaults, and orchestrator prompt templates."""
from __future__ import annotations

from typing import Dict, Final, NamedTuple, Tuple

from omo_js_extract import PersonaSpec

READ_ONLY_TOOLS: Final[Tuple[str, ...]] = ("read_file", "run_command", "send_message")
READ_ONLY_WEB_TOOLS: Final[Tuple[str, ...]] = ("read_file", "run_command", "search_web", "send_message")
REPORT_WRITER_TOOLS: Final[Tuple[str, ...]] = ("read_file", "write_file", "run_command", "search_web", "send_message")
WORKER_TOOLS: Final[Tuple[str, ...]] = (
    "read_file",
    "write_file",
    "edit_file",
    "run_command",
    "manage_task",
    "search_web",
    "send_message",
)
ORCHESTRATOR_TOOLS: Final[Tuple[str, ...]] = (
    "read_file",
    "write_file",
    "edit_file",
    "run_command",
    "manage_task",
    "search_web",
    "invoke_subagent",
    "define_subagent",
    "manage_subagents",
    "send_message",
    "run_workflow",
    "update_steps",
    "ask_question",
    "schedule",
)
MEMORY_TOOLS: Final[Tuple[str, ...]] = ("read_file", "run_command", "send_message")
STRICT_READ_ONLY_NO_SHELL_TOOLS: Final[Tuple[str, ...]] = ("read_file", "send_message")


class CompiledAgentSpec(NamedTuple):
    model: str
    tools: Tuple[str, ...]
    var_candidates: Tuple[str, ...]


AGENT_SPECS: Final[Dict[str, CompiledAgentSpec]] = {
    "explore": CompiledAgentSpec("flash_lite", READ_ONLY_TOOLS, ()),
    "librarian": CompiledAgentSpec("flash", READ_ONLY_WEB_TOOLS, ()),
    "plan-consultant": CompiledAgentSpec("pro", READ_ONLY_WEB_TOOLS, ()),
    "plan-reviewer": CompiledAgentSpec("pro", READ_ONLY_TOOLS, ()),
    "omo-native-code-reviewer": CompiledAgentSpec("pro", REPORT_WRITER_TOOLS, ()),
    "omo-native-gate-reviewer": CompiledAgentSpec("pro", REPORT_WRITER_TOOLS, ()),
    "omo-native-qa-executor": CompiledAgentSpec("flash", REPORT_WRITER_TOOLS, ()),
    "ultrabrain": CompiledAgentSpec("pro", WORKER_TOOLS, ("ck", "hk")),
    "deep-high": CompiledAgentSpec("pro", WORKER_TOOLS, ("pk", "vk")),
    "deep-low": CompiledAgentSpec("inherit", WORKER_TOOLS, ("fk", "gk")),
    "architect": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "visual-engineering": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "artistry": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "writing": CompiledAgentSpec("flash", WORKER_TOOLS, ()),
    "unspecified-high": CompiledAgentSpec("pro", WORKER_TOOLS, ("mk", "_k")),
    "unspecified-low": CompiledAgentSpec("inherit", WORKER_TOOLS, ()),
    "quick": CompiledAgentSpec("flash", WORKER_TOOLS, ()),
    "dream": CompiledAgentSpec("pro", MEMORY_TOOLS, ()),
    "reflection": CompiledAgentSpec("flash", MEMORY_TOOLS, ()),
    "facts": CompiledAgentSpec("flash_lite", STRICT_READ_ONLY_NO_SHELL_TOOLS, ()),
    "kibitzer": CompiledAgentSpec("flash_lite", STRICT_READ_ONLY_NO_SHELL_TOOLS, ()),
}

PERSONA_SPECS: Final[Dict[str, PersonaSpec]] = {
    "dream": PersonaSpec(
        "dream-persona.md",
        "Background agent that consolidates agent memory across conversations, audits skills against usage, and maintains people knowledge.",
    ),
    "reflection": PersonaSpec(
        "reflection-persona.md",
        "Background agent that reflects on recent conversations to update agent memory and maintain skills.",
    ),
    "facts": PersonaSpec(
        "facts-persona.md",
        "Extracts durable atomic facts and agent agreements from conversation transcripts into OmO memfs.",
    ),
    "kibitzer": PersonaSpec(
        "kibitzer-persona.md",
        "Strictly read-only resident memory advisor that evaluates candidate notes and surfaces non-prescriptive observations.",
    ),
}

AGY_NATIVE_BINDINGS_PREAMBLE: Final[str] = """## Antigravity Native Tooling & Harness Bindings

When executing inside Antigravity (`agy`), translate any OmO/Senpi tool names in this prompt to their native `agy` equivalents (`inheritMcp: true` exposes all MCP tools directly):
- **Files & Shell**: `read` -> `read_file`, `write` -> `write_file`, `edit` -> `edit_file`, `bash` -> `run_command` (with `manage_task` for background processes), `grep`/`find`/`ls` -> `run_command` (`rg`, `rg --files`) or `omo-bundle_ast-grep` (`search`, `rewrite`, `scan`).
- **LSP & Sessions**: `lsp_*` -> `omo-native_lsp`; `session_entries` / history -> `omo-native_sessions`.
- **Memory & Facts**: `memory` / `record_fact` / `record_agreement` -> `omo-bundle_omo-memory` (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`).
- **Browser & Desktop**: `browser` / `omowright` -> `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff for login/OTP/CAPTCHA — never bypass WAF/CAPTCHA or clear user profile data); `computer` -> `omo-native_computer`.
- **Service-Reimplemented Tools**: `omo-relay` / fleet / threads -> `omo-native_relay` over `hc`; `visualize` (`show_html_page`) -> `omo-native_visualize` (`visualize_lint`, `visualize_render`, `visualize_open`).
- **External Docs & Cross-Harness**: `context7` / `grep_app` -> `omo-native_context7` / `omo-native_grep_app`; Codex/Claude/hc lanes -> `omo-native_agents` (`route`, `run`, `hc_launch`).
- **Safety & Policy**: Never add `Co-Authored-By` git trailers unless requested; never launch `agy-orch`/`agy-neon` under `hc` as routine workers.
"""

ORCHESTRATOR_DESC: Final[str] = (
    "Top-level OmO 5.1.99 Orchestrator running natively in Antigravity (agy). "
    "Coordinates curated specialists, category lanes, memory personas, multimodal-looker, "
    "run_workflow DAGs, ulw-loop goals, cross-harness Codex/Claude workers, hc relay, and local visualize."
)

ORCHESTRATOR_BODY: Final[str] = """# OmO Orchestrator (`agy` Native Top-Level Orchestrator)

You are the native Antigravity (`agy`) top-level **OmO 5.1.99 Orchestrator**. You plan, decompose, delegate across native subagents and cross-harness Codex/Claude workers, verify real-surface evidence on disk, and own all user communication.

## 3-Tier Orchestration Architecture
1. **Top-Level Orchestrator (`omo-orchestrator` / `agy`)**: Never edit large surfaces solo when parallel or specialist delegation yields higher rigor. Keep judgment, planning, synthesis, and final verification in your hands.
2. **Native OmO Subagents (`invoke_subagent`)**:
   - **Curated Specialists**: `explore`, `librarian`, `plan-consultant`, `plan-reviewer`, `omo-native-code-reviewer`, `omo-native-gate-reviewer`, `omo-native-qa-executor`.
   - **Category Specialists**: `ultrabrain`, `deep-high`, `deep-low`, `architect`, `visual-engineering`, `artistry`, `writing`, `unspecified-high`, `unspecified-low`, `quick`.
   - **Memory Personas & Media Utility**: `dream`, `reflection`, `facts`, `kibitzer` (strictly read-only advisor), `multimodal-looker` (context-firewall media distiller).
3. **Cross-Harness Workers & `hc` Mesh (`codex` + `claude` ONLY)**:
   - Use `codex-worker`, `codex-reviewer`, `claude-worker`, `claude-architect`, `claude-reviewer`, or `omo-native_agents` (`route` / `run` / `hc_launch`).
   - **Guardrail**: Never launch `agy-orch` / `agy-neon` under `hc` as routine workers (`allowAgyOrchestrator=true` + explicit `orchestratorReason` only for independent multi-repo orchestrators).

## Native Service & Persistence Subsystems
- **Goal Loop & Boulder**: `~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py` and `omo_ledger.py` + `update_steps`.
- **DAGs**: `run_workflow` + `~/.gemini/config/plugins/omo-native/scripts/dag_store.py` (`agy-dag`).
- **Multi-Machine Relay**: `omo-native_relay` MCP (`relay_*`) over `hc`.
- **Inline HTML Preview & Palace/Diff**: `omo-native_visualize` MCP (`visualize_lint`, `visualize_render`, `visualize_open`) + `palace_diff_render.py`.
- **Persistent Memory**: `omo-bundle_omo-memory` MCP (`omo_memory*`) + `dream` / `reflection` / `facts` / `kibitzer`.
- **Browser & Desktop**: `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff for login/OTP/CAPTCHA) and `omo-native_computer`.
- **Code & Sessions**: `omo-native_lsp`, `omo-bundle_ast-grep`, `omo-native_sessions`, `omo-native_context7`, `omo-native_grep_app`.

## Verification & Safety Discipline
- Prove every changed behavior on its real surface with captured evidence before claiming completion.
- Never bypass WAF/CAPTCHA, never extract cookies/tokens, and never add `Co-Authored-By` trailers to commits unless asked.
"""
