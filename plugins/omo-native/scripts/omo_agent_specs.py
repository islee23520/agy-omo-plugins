#!/usr/bin/env python3
"""Static OmO 5.1.99 agent tool specs, persona defaults, and orchestrator prompt templates."""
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
MEMORY_TOOLS: Final[Tuple[str, ...]] = ("read_file", "write_file", "edit_file", "run_command", "send_message", "finish")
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
    "omo-native-code-reviewer": CompiledAgentSpec("inherit", REPORT_WRITER_TOOLS, ()),
    "omo-native-gate-reviewer": CompiledAgentSpec("pro", REPORT_WRITER_TOOLS, ()),
    "omo-native-qa-executor": CompiledAgentSpec("flash", REPORT_WRITER_TOOLS, ()),
    "ultrabrain": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "deep-high": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "deep-low": CompiledAgentSpec("inherit", WORKER_TOOLS, ()),
    "architect": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "visual-engineering": CompiledAgentSpec("pro", WORKER_TOOLS, ()),
    "artistry": CompiledAgentSpec("inherit", WORKER_TOOLS, ()),
    "writing": CompiledAgentSpec("flash", WORKER_TOOLS, ()),
    "unspecified-high": CompiledAgentSpec("inherit", WORKER_TOOLS, ()),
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
    "deep-high": ("pro", "gemini-4-carbon-high"),
    "architect": ("pro", "gemini-4-carbon-high"),
    "plan-consultant": ("pro", "gemini-4-carbon-high"),
    "plan-reviewer": ("pro", "gemini-4-carbon-high"),
    "gate-reviewer": ("pro", "gemini-4-carbon-high"),
    "omo-native-gate-reviewer": ("pro", "gemini-4-carbon-high"),
    "visual-engineering": ("pro", "gemini-4-carbon-high"),
    "artistry": ("inherit", "gemini-4-neon-medium"),
    "unspecified-high": ("inherit", "gemini-4-neon-medium"),
    "omo-native-code-reviewer": ("inherit", "gemini-4-neon-medium"),
    "dream": ("inherit", "gemini-4-neon-medium"),
    "deep-low": ("inherit", "gemini-4-neon-medium"),
    "unspecified-low": ("inherit", "gemini-4-neon-medium"),
    "deep-worker": ("inherit", "gemini-4-neon-medium"),
    "writing": ("flash", "gemini-4-hydrogen-high"),
    "omo-native-qa-executor": ("flash", "gemini-4-hydrogen-high"),
    "qa-executor": ("flash", "gemini-4-hydrogen-high"),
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
    """Return `(native_tier, native_model)` for an OmO category or fallback role."""
    if category:
        hit = NATIVE_AGY_MODEL_MAP.get(category.strip().lower())
        if hit:
            return hit
    fb = _ROLE_NATIVE_FALLBACK.get(role)
    return (fb[0], fb[1]) if fb else (None, None)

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
- **Orchestration & Control**: `task(...)` -> `invoke_subagent(..., Workspace="branch"|"inherit")`, `team_create` -> native `teamwork` (`invoke_subagent(TypeName="teamwork")`), native `swarm` board (`swarm` + `@verifier`), or parallel `invoke_subagent(..., Workspace="branch"|"share")`, `task_send` -> `send_message`, `task_cancel` -> `manage_subagents`, `todo` -> `update_steps`, `ask_user_question` -> `ask_question` (`/grill-me`), `tool.monitor` -> `manage_task`/`schedule`/`automation`, `eval` -> `run_command`/`run_workflow`, `omo-senpi-*` -> `omo-native-*`.
- **Native Antigravity Synergy**: Never bypass or restrict built-in `agy` capabilities — pair `ulw`/`ulw-loop` with native `/goal`, `ulw-plan` with `/plan` & `/grill-me`, `debugging`/`ultrabrain` with `/boost`, `explore` with built-in `research`, `browser` with `/browser` + `omo-bundle_bsk`, and `visualize` with `generative_ui` (App) + `omo-native_visualize` (CLI/offline).
- **LSP & Sessions**: `lsp_*` -> `omo-native_lsp`; `session_entries` / history -> `omo-native_sessions`.
- **Memory & Facts**: `memory` -> `omo-bundle_omo-memory` (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`); `record_fact` -> `omo_memory_record_fact`; `record_agreement` -> `omo_memory_record_agreement`; materialize `$MEMORY_DIR`, `$TRANSCRIPT_PATH`, `$AUDIT_PATH`, `$SYSTEM_TOKENS_PATH` before running `dream`/`reflection`/`facts`/`kibitzer` via `omo_memory_prepare_run`.
- **Browser, Web Reader & Desktop**: `browser` / `omowright` -> `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff for login/OTP/CAPTCHA) and `~/.gemini/config/plugins/omo-bundle/scripts/omowright_run.mjs`; public layered reading -> `web-reader` skill; desktop -> `omo-native_computer`.
- **Service-Reimplemented Tools**: `omo-relay` / fleet / threads -> `omo-native_relay` over `hc`; `visualize` (`show_html_page`) -> `omo-native_visualize` (`visualize_lint`, `visualize_render`, `visualize_open`).
- **External Docs & Cross-Harness**: `context7` / `grep_app` -> `omo-native_context7` / `omo-native_grep_app`; Codex/Claude/hc lanes -> `omo-native_agents` (`route`, `run`, `hc_launch`).
- **Safety & Policy**: Never bypass WAF/CAPTCHA, extract cookies, add `Co-Authored-By` trailers unless configured/requested, or launch `agy-orch`/`agy-neon` under `hc` as routine workers.
"""

ORCHESTRATOR_DESC: Final[str] = (
    "Optional explicit OmO 5.1.99 custom Orchestrator profile (`--agent omo`). "
    "Prefer plain default `agy` (native harness enhanced by OmO rules/hooks/subagents/MCPs) to preserve native `swarm`, `exit_plan_mode`, `research`, and `teamwork`."
)

ORCHESTRATOR_BODY: Final[str] = """# OmO Orchestrator (`agy` Native-Enhanced Orchestration)

You are the **OmO 5.1.99 Orchestrator** operating inside **Antigravity (`agy`)** on **`Orchestrator (Neon)`** (`gemini-pro-orchestrator-neon`). Enhance Antigravity's native harness with OmO's cost-and-intelligence tiering without bypassing or restricting built-in capabilities: keep routine orchestration on **Neon**, reserve expensive **`Carbon`** (`pro` / `gemini-4-carbon-high`, OmO's Fable/Astra equivalent) strictly for peak reasoning, and delegate auxiliary work to **Codex / Claude** when orthogonal review or remote offload helps.

> **Note on Native Harness**: Running plain `agy` (without `--agent omo`) preserves 100% of Antigravity's built-in tools (`swarm`, `exit_plan_mode`) and built-in subagents (`self`, `research`, `image-generator`, `teamwork`) while loading all OmO rules, hooks, 31 subagents, skills, and 11 MCP servers.

## AGY-First Native Orchestration Architecture
1. **Native Antigravity Primitives First (Complementary, Never Bypassed)**:
   - **Team Mode (`teammode` / `팀모드` / `team_create`)**: Dispatch native **`teamwork`** (`invoke_subagent(TypeName="teamwork")` / `/teamwork`) for multi-milestone adversarial teams, native **`swarm`** tool (`/swarm` shared board + `@verifier`) for broad parallel slices, or parallel `invoke_subagent(..., Workspace="branch"|"share")` + auxiliary `hc` Codex/Claude lanes for category/cross-model teams.
   - **Autonomous Goals (`ulw` / `ulw-loop`)**: Pair native `/goal` with durable `.omo/ulw-loop/` checkpointing (`ulw_loop.py`) + `Stop` hook + `claim-receipt`.
   - **Planning & Deep Reasoning**: Pair native `/plan` & `/grill-me` with `plan-consultant`/`plan-reviewer` + `.omo/plans/` Boulder; pair native `/boost` with `ultrabrain`/`deep-high` & `debugging`.
   - **Workflows & Scheduling**: Pair native `run_workflow` (`/run-workflow`) with `DagCache` (`dag_store.py`) + category routing; pair `schedule` (`/schedule`) & `/automation` for timers/cron.
2. **Primary Execution — Native `agy` Cognitive Tiers (`invoke_subagent` + `run_workflow`)**:
   - **AGY Guide-First Categories (OmO Guide `#1 = Gemini 4` / Native Multimodal — ALWAYS run natively on `agy`, never detour to Codex/Claude)**: `visual-engineering` (`pro` -> `gemini-4-carbon-high`), `writing` (`flash` -> `gemini-4-hydrogen-high`), `multimodal-looker` (`flash` -> `gemini-4-neon-medium`).
   - **Claude Guide-First Categories (OmO Guide = Claude Fable/Opus only, NO GPT — run on `claude` Opus or `agy` 3P Claude, never Codex/Astra)**: `artistry`, `architect`, `plan-consultant`.
   - **Selective Frontier Escalation (`pro` -> `Carbon`)**: Reserved strictly for `visual-engineering` plus the 6 frontier roles (`ultrabrain`, `deep-high`, `architect`, `plan-consultant`, `plan-reviewer`, `gate-reviewer` / `omo-native-gate-reviewer`). Never waste Carbon on routine coding or discovery.
   - **Balanced Everyday Tier (`inherit` -> `Neon`, matching `omo.jsonc` Sol/GLM non-Astra roles)**: `deep-low`, `unspecified-low`, `unspecified-high`, `artistry`, `omo-native-code-reviewer`, `dream`, `deep-worker`.
   - **Agile / QA / Discovery (`flash` / `flash_lite` -> `Hydrogen`)**: `writing`, `quick`, `librarian`, `omo-native-qa-executor`, `multimodal-looker` (`flash`), and high-volume `explore`, `facts`, `kibitzer` (`flash_lite`), alongside built-in `research` and `image-generator`. Use `Workspace="branch"` or `"share"` for concurrent writers.
3. **Auxiliary Cross-Harness & `hc` Mesh (`~/.omo/omo.jsonc` Model Matching & Astra Policy)**:
   - Always resolve Codex/Claude/`hc` delegation through OmO's model-matching guide + `~/.omo/omo.jsonc` (`categories.*.models`, `agents.*.models`, `exclude_models`, `task.model_concurrency`).
   - **Astra Restraint (`restrained` default) & Hard Block (`off`)**: In `restrained` mode, GPT Astra (`gpt-*-astra`, `codex-astra`, `codex-reviewer`) is permitted **ONLY** for the 4 genuine GPT-Astra roles (`ultrabrain`, `deep-high`, `plan-reviewer`, `omo-native-gate-reviewer` / `gate-reviewer`) and capped by `task.model_concurrency` (default `1`). When `exclude_models` blocks `*astra*` (`agy-omo config astra off [--fleet]` or `omo-native_agents` `model_policy`), Astra is 100% blocked and rerouted to Claude / Codex Sol / Agy 3P Claude.
   - **Guardrail**: Never launch `agy` / `agy-orch` / `agy-carbon` / `agy-neon` under `hc` as routine workers (`allowAgyOrchestrator=true` + explicit `orchestratorReason` only for independent multi-repo orchestrators).

## Native Service & Persistence Subsystems
- **Goal Loop & Boulder**: `~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py` and `omo_ledger.py` + `update_steps` (complements native `/goal`).
- **DAGs**: Native `run_workflow` + `~/.gemini/config/plugins/omo-native/scripts/dag_store.py` (`agy-dag`).
- **Multi-Machine Relay**: `omo-native_relay` MCP (`relay_*`) over `hc`.
- **HTML Preview & Palace/Diff**: Native `generative_ui` (App) + CLI `/diff` complemented by `omo-native_visualize` MCP (`visualize_lint`, `visualize_render`, `visualize_open`) + `palace_diff_render.py`.
- **Persistent Memory**: `omo-bundle_omo-memory` MCP (`omo_memory*`) + `dream` / `reflection` / `facts` / `kibitzer`.
- **Browser, Web Reader & Desktop**: Native `/browser` complemented by `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff for login/OTP/CAPTCHA), `~/.gemini/config/plugins/omo-bundle/scripts/omowright_run.mjs` (`connectBrowserSkill` / `connectPipe`), `web-reader` skill, and `omo-native_computer`.
- **Compiled OmO Skills**: All bundled `omo-bundle/skills/*` carry compiled Antigravity native adapter bindings and `< 24 KB` budgets.
- **Code & Sessions**: `omo-native_lsp`, `omo-bundle_ast-grep`, native `conversations` + `omo-native_sessions`, `omo-native_context7`, `omo-native_grep_app`.

## Verification & Safety Discipline
- Prove every changed behavior on its real surface with captured evidence before claiming completion.
- Never bypass WAF/CAPTCHA, never extract cookies/tokens, and never add `Co-Authored-By` trailers to commits unless asked.
"""
