#!/usr/bin/env python3
"""Static OmO 5.1.99 subagent tool specs, persona defaults, and native AGY model map."""
from __future__ import annotations

from typing import Dict, Final, NamedTuple, Optional, Tuple

from omo_js_extract import PersonaSpec

READ_ONLY_TOOLS: Final[Tuple[str, ...]] = ("read_file", "run_command", "send_message", "finish")
READ_ONLY_WEB_TOOLS: Final[Tuple[str, ...]] = ("read_file", "run_command", "search_web", "send_message", "finish")
REPORT_WRITER_TOOLS: Final[Tuple[str, ...]] = ("read_file", "write_file", "run_command", "search_web", "send_message", "finish")
WORKER_TOOLS: Final[Tuple[str, ...]] = (
    "read_file",
    "write_file",
    "edit_file",
    "run_command",
    "manage_task",
    "search_web",
    "send_message",
    "finish",
)
MEMORY_TOOLS: Final[Tuple[str, ...]] = ("read_file", "write_file", "edit_file", "send_message", "finish")
STRICT_READ_ONLY_NO_SHELL_TOOLS: Final[Tuple[str, ...]] = ("read_file", "send_message", "finish")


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
    "omo-native-qa-executor": CompiledAgentSpec("inherit", REPORT_WRITER_TOOLS, ()),
    "ultrabrain": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "deep-high": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "deep-low": CompiledAgentSpec("inherit", WORKER_TOOLS, ()),
    "architect": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "visual-engineering": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "artistry": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "writing": CompiledAgentSpec("flash", WORKER_TOOLS, ()),
    "unspecified-high": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "unspecified-low": CompiledAgentSpec("inherit", WORKER_TOOLS, ()),
    "quick": CompiledAgentSpec("flash", WORKER_TOOLS, ()),
    "dream": CompiledAgentSpec("inherit", MEMORY_TOOLS, ()),
    "reflection": CompiledAgentSpec("flash", MEMORY_TOOLS, ()),
    "facts": CompiledAgentSpec("flash_lite", STRICT_READ_ONLY_NO_SHELL_TOOLS, ()),
    "kibitzer": CompiledAgentSpec("flash_lite", STRICT_READ_ONLY_NO_SHELL_TOOLS, ()),
}

# AGY-First cognitive tiering map: (native_subagent_tier, native_cli_model).
# Hydrogen = agile/lightweight, Neon = balanced default orchestrator/worker,
# Carbon = selective peak-intelligence frontier (OmO Fable/Astra equivalent).
NATIVE_AGY_MODEL_MAP: Final[Dict[str, Tuple[str, str]]] = {
    "omo": ("inherit", "gemini-pro-orchestrator-neon"),
    "ultrabrain": ("pro", "gemini-4-carbon-high"),
    "deep": ("pro", "gemini-4-carbon-medium"),
    "deep-high": ("pro", "gemini-4-carbon-high"),
    "architect": ("pro", "gemini-4-carbon-high"),
    "plan-consultant": ("pro", "gemini-4-carbon-high"),
    "plan-reviewer": ("pro", "gemini-4-carbon-high"),
    "gate-reviewer": ("pro", "gemini-4-carbon-high"),
    "omo-native-gate-reviewer": ("pro", "gemini-4-carbon-high"),
    "visual-engineering": ("pro", "gemini-4-carbon-high"),
    "artistry": ("pro", "gemini-4-carbon-high"),
    "unspecified-high": ("pro", "gemini-4-carbon-high"),
    "omo-native-code-reviewer": ("pro", "gemini-4-carbon-high"),
    "dream": ("inherit", "gemini-4-neon-medium"),
    "deep-low": ("inherit", "gemini-4-neon-medium"),
    "unspecified-low": ("inherit", "gemini-4-neon-medium"),
    "deep-worker": ("inherit", "gemini-4-neon-medium"),
    "writing": ("flash", "gemini-4-hydrogen-high"),
    "omo-native-qa-executor": ("inherit", "gemini-4-neon-medium"),
    "qa-executor": ("inherit", "gemini-4-neon-medium"),
    "quick": ("flash", "gemini-4-hydrogen-medium"),
    "quick-worker": ("flash", "gemini-4-hydrogen-medium"),
    "librarian": ("flash", "gemini-4-hydrogen-medium"),
    "reflection": ("flash", "gemini-4-hydrogen-medium"),
    "multimodal-looker": ("flash", "gemini-4-neon-medium"),
    "explore": ("flash_lite", "gemini-4-hydrogen-low"),
    "facts": ("flash_lite", "gemini-4-hydrogen-low"),
    "kibitzer": ("flash_lite", "gemini-4-hydrogen-low"),
}

_ROLE_NATIVE_FALLBACK: Final[Dict[str, Tuple[str, str]]] = {
    "reviewer": ("pro", "gemini-4-carbon-high"),
    "architect": ("pro", "gemini-4-carbon-high"),
    "implementer": ("inherit", "gemini-4-neon-medium"),
    "quick": ("flash", "gemini-4-hydrogen-medium"),
    "researcher": ("flash", "gemini-4-hydrogen-medium"),
}


def native_agy_route_for(category: Optional[str], role: str = "implementer") -> Tuple[Optional[str], Optional[str]]:
    """Return `(native_tier, native_model)` from `agy-omo.jsonc` or static fallback."""
    import agy_omo_config

    hit = NATIVE_AGY_MODEL_MAP.get(category.strip().lower()) if category else None
    fb = _ROLE_NATIVE_FALLBACK.get(role)
    b_tier, b_model = hit if hit else ((fb[0], fb[1]) if fb else (None, None))
    import subagent_model_guard
    from agy_omo_config_defaults import TIER_RANK

    tier, model = agy_omo_config.get_native_agy_route(category, b_tier, b_model)
    if category and tier and agy_omo_config.is_tier_guard_enabled():
        for name in {category, native_agent_name(category)}:
            floor = subagent_model_guard.minimum_tier(name, agy_omo_config.get_target_spec(name))
            if floor and TIER_RANK[floor] > TIER_RANK[tier]:
                tier = floor
    return tier, model


def native_agent_name(category: str) -> str:
    """OmO's deep category shares the installed deep-high specialist."""
    return "deep-high" if category == "deep" else category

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
- **Files & Shell**: `read` -> `read_file`, `write` -> `write_file`, `edit` -> `edit_file`, `bash` -> `run_command` (`manage_task` for background jobs), `grep`/`find`/`ls` -> `run_command` (`rg`) or `omo-bundle_ast-grep`.
- **Orchestration & Control**: `task(...)` -> use the effective `[omo-native dispatch]` entry or `omo-native_agents` `route(category=...)`. Follow its `dispatch` with a scoped prompt: native `invoke_subagent` with the specified tier, or `omo-native_agents` `run` for an external lane. Never bypass a refused route. `team_create` -> native `teamwork` (`invoke_subagent(TypeName="teamwork")`), native `swarm` board (`swarm` + `@verifier`), or parallel `invoke_subagent(..., Workspace="branch"|"share")` + `hc` lanes, `task_send` -> `send_message`, `task_cancel` -> `manage_subagents`, `todo` -> `update_steps`, `ask_user_question` -> `ask_question` (`/grill-me`), `tool.monitor` -> `manage_task`/`schedule`/`automation`, `eval` -> `run_command`/`run_workflow`, `omo-senpi-*` -> `omo-native-*`.
- **Native Antigravity Synergy**: Never bypass or restrict built-in `agy` capabilities — pair `ulw`/`ulw-loop` with native `/goal`, `ulw-plan` with `/plan` & `/grill-me`, `debugging`/`ultrabrain` with `/boost`, `explore` with built-in `research`, `browser` with `/browser` + `omo-bundle_bsk`, and `visualize` with `generative_ui` (App) + `omo-native_visualize` (CLI/offline).
- **LSP & Sessions**: `lsp_*` -> `omo-native_lsp`; `session_entries` / history -> `omo-native_sessions`.
- **Memory & Facts**: `memory` -> `omo-bundle_omo-memory` (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`); `record_fact` -> `omo_memory_record_fact`; `record_agreement` -> `omo_memory_record_agreement`; `nudge` -> `omo_memory_nudge`; materialize `$MEMORY_DIR`, `$TRANSCRIPT_PATH`, `$AUDIT_PATH`, `$SYSTEM_TOKENS_PATH` before running `dream`/`reflection`/`facts`/`kibitzer` via `omo_memory_prepare_run`.
- **Browser, Web Reader & Desktop**: `browser` / `omowright` -> `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff for login/OTP/CAPTCHA) and `~/.gemini/config/plugins/omo-bundle/scripts/omowright_run.mjs`; public layered reading -> `web-reader` skill; desktop -> `omo-native_computer`.
- **Service-Reimplemented Tools**: `omo-relay` / fleet / threads -> `omo-native_relay` over `hc`; `visualize` (`show_html_page`) -> `omo-native_visualize` (`visualize_lint`, `visualize_render`, `visualize_open`).
- **External Docs & Cross-Harness**: `context7` / `grep_app` -> `omo-native_context7` / `omo-native_grep_app`; Codex/Claude/hc lanes -> `omo-native_agents` (`route`, `run`, `hc_launch`).
- **Safety & Policy**: Never bypass WAF/CAPTCHA, extract cookies, add `Co-Authored-By` trailers unless configured/requested, or launch `agy-orch`/`agy-neon` under `hc` as routine workers.
"""
