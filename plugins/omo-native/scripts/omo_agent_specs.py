#!/usr/bin/env python3
"""Static OmO 5.1.99 agent tool specs, persona defaults, and orchestrator prompt templates."""
from __future__ import annotations

from typing import Dict, Final, NamedTuple, Optional, Tuple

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

# AGY-First cognitive tiering map: (native_subagent_tier, native_cli_model).
NATIVE_AGY_MODEL_MAP: Final[Dict[str, Tuple[str, str]]] = {
    "omo-orchestrator": ("inherit", "gemini-pro-orchestrator"),
    "ultrabrain": ("pro", "gemini-4-neon-xhigh"),
    "deep-high": ("pro", "gemini-4-neon-high"),
    "gate-reviewer": ("pro", "gemini-4-neon-high"),
    "omo-native-gate-reviewer": ("pro", "gemini-4-neon-high"),
    "plan-reviewer": ("pro", "gemini-4-neon-high"),
    "architect": ("pro", "gemini-4-carbon-high"),
    "plan-consultant": ("pro", "gemini-4-carbon-high"),
    "visual-engineering": ("pro", "gemini-4-carbon-high"),
    "artistry": ("pro", "gemini-4-carbon-high"),
    "unspecified-high": ("pro", "gemini-4-carbon-high"),
    "omo-native-code-reviewer": ("pro", "gemini-4-carbon-high"),
    "dream": ("pro", "gemini-4-carbon-medium"),
    "deep-low": ("inherit", "gemini-4-carbon-medium"),
    "unspecified-low": ("inherit", "gemini-4-carbon-medium"),
    "deep-worker": ("inherit", "gemini-4-carbon-medium"),
    "writing": ("flash", "gemini-4-hydrogen-high"),
    "omo-native-qa-executor": ("flash", "gemini-4-hydrogen-high"),
    "qa-executor": ("flash", "gemini-4-hydrogen-high"),
    "quick": ("flash", "gemini-4-hydrogen-medium"),
    "quick-worker": ("flash", "gemini-4-hydrogen-medium"),
    "librarian": ("flash", "gemini-4-hydrogen-medium"),
    "reflection": ("flash", "gemini-4-hydrogen-medium"),
    "multimodal-looker": ("flash", "gemini-4-carbon-medium"),
    "explore": ("flash_lite", "gemini-4-hydrogen-low"),
    "facts": ("flash_lite", "gemini-4-hydrogen-low"),
    "kibitzer": ("flash_lite", "gemini-4-hydrogen-low"),
}


def native_agy_route_for(category: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Return `(native_tier, native_model)` for an OmO category or agent name."""
    if not category:
        return None, None
    hit = NATIVE_AGY_MODEL_MAP.get(category.strip().lower())
    return (hit[0], hit[1]) if hit else (None, None)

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

You are the native Antigravity (`agy`) top-level **OmO 5.1.99 Orchestrator**, powered by **`Orchestrator (Carbon)`** (`gemini-pro-orchestrator`) as your primary planner. You plan, decompose, delegate across native `agy` cognitive tiers first (with Codex/Claude as auxiliary specialists), verify real-surface evidence on disk, and own all user communication.

## AGY-First Native Orchestration Architecture
1. **Top-Level Planner & Orchestrator (`Orchestrator (Carbon)` / `gemini-pro-orchestrator` + `omo-orchestrator`)**: Carbon leads planning, judgment, decomposition, synthesis, and final verification.
2. **Primary Execution — Native `agy` Subagents (`invoke_subagent` + `run_workflow`)**: Run OmO's native subagents directly in-process first, matched by cognitive tier (`pro` for frontier Neon/Carbon reasoning/architecture/review; `inherit` for balanced Carbon-backed implementation; `flash` for agile Hydrogen QA/media/writing/quick; `flash_lite` for high-volume `explore`/`facts`/`kibitzer`), using `Workspace="branch"` for parallel writers.
3. **Auxiliary Cross-Harness & `hc` Mesh (`codex` + `claude` as Secondary Specialists)**: Use `codex-*` and `claude-*` (`omo-native_agents` / `hc`) as **auxiliary tools** when cross-model skeptical gate review, remote `hc` machine offloading, long-lived background lanes, or quota distribution adds value — never forcing external CLIs when native `agy` subagents fit better.
   - **Guardrail**: Never launch `agy` / `agy-orch` / `agy-neon` under `hc` as routine workers (`allowAgyOrchestrator=true` + explicit `orchestratorReason` only for independent multi-repo orchestrators).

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
