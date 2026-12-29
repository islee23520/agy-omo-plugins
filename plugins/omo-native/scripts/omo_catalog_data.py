#!/usr/bin/env python3
"""Static classification tables and standalone v4.0 MIT engine taxonomies for `agy`."""
from __future__ import annotations

import sys
from typing import Dict, Final, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict


class CatalogEntry(TypedDict):
    tier: str
    nativeEquivalent: str
    notes: str


class PolicyOverride(TypedDict):
    name: str
    policy: str
    reason: str


def _e(tier: str, native_eq: str, notes: str) -> CatalogEntry:
    return {"tier": tier, "nativeEquivalent": native_eq, "notes": notes}


EXTENSION_CLASSIFICATION: Final[Dict[str, CatalogEntry]] = {
    "omo.js": _e("native_direct", "omo-native + omo-bundle hooks/MCPs", "Core harness mapped to standalone v4.0 MIT agy plugins, hooks, and MCP servers"),
    "omo-task.js": _e("native_direct", "teamwork + swarm + invoke_subagent + run_workflow + agent_frontmatter.py", "Tracked clean-room MIT agents, categories, native teamwork/swarm/DAG orchestration"),
    "omo-computer-use.js": _e("native_direct", "omo-native_computer MCP (computer_use_mcp.py + trycua/cua cua-driver)", "Standalone MIT desktop driver MCP (or AGY_DESKTOP_MCP_BIN override)"),
    "omo-computer-run-worker.mjs": _e("native_direct", "omo-native_computer MCP (cua-driver)", "Standalone MIT desktop driver worker"),
    "omo-memory-memfs.js": _e("native_direct", "omo-bundle_omo-memory MCP (omo_memory_mcp.py + omo_memory_admin.py)", "Pure-Python git-backed persistent memfs & backup/restore/diff/tokens"),
    "omo-memory-commands.js": _e("native_direct", "omo-native slash skills + omo-bundle_omo-memory + omo_memory_admin.py", "First-class memory slash skills & admin routing"),
    "omo-memory-palace.js": _e("native_direct", "omo-bundle_omo-memory + palace_diff_render.py", "Memory block inspection & local HTML palace"),
    "omo-memory-doctor.js": _e("native_direct", "omo_memory_doctor.py + omo_memory_status + doctor.py", "Deterministic memory health checks & skill frontmatter repair"),
    "omo-recall-store.js": _e("native_direct", "omo-bundle_omo-memory", "Pure-Python session recall & cross-session store"),
    "omo-claim-receipt.js": _e("native_direct", "claim_receipt.py + auto_goal_enforcer.py + ulw_loop.py", "Verified check receipts, organic auto-goal continuation, and Stop gate"),
    "omo-init-deep-advisor.js": _e("native_direct", "init_deep_advisor.py + nested_agents_md.py + init-deep skill", "Hierarchical AGENTS.md startup advisor & lazy nested AGENTS.md injector"),
    "omo-session-history.js": _e("native_direct", "omo-native_sessions MCP (sessions_reader.py / sessions_cli.py) + native conversations API", "Pure-Python multi-harness transcript reader complementing agy conversations"),
    "memory-run-supervisor.mjs": _e("native_direct", "dream / reflection / facts / kibitzer agents", "Background memory-lane supervision"),
    "gateway-store-worker.mjs": _e("native_direct", "agy native model & MCP configuration", "Local gateway store worker"),
    "omo-claude-code.js": _e("native_direct", "official claude CLI + claude-worker / claude-architect / claude-reviewer", "Replaced by host-installed official claude CLI"),
    "dream-persona.md": _e("native_direct", "agents/dream.md", "Tracked clean-room MIT native agy subagent"),
    "reflection-persona.md": _e("native_direct", "agents/reflection.md", "Tracked clean-room MIT native agy subagent"),
    "facts-persona.md": _e("native_direct", "agents/facts.md", "Tracked clean-room MIT native agy subagent"),
    "kibitzer-persona.md": _e("native_direct", "agents/kibitzer.md", "Tracked clean-room MIT native agy read-only subagent"),
    "omo-thread-client.js": _e("service_reimplemented", "omo-native_relay MCP (relay_core.py / relay_mcp.py)", "Re-implemented over hc / doriface-host mesh"),
    "omo-member.js": _e("service_reimplemented", "omo-native_relay MCP + invoke_subagent / send_message", "Cross-thread member messaging mapped to hc & agy subagents"),
    "omo-desktop-toolkit.js": _e("service_reimplemented", "native generative_ui + omo-native_visualize MCP", "App inline HTML widgets + CLI offline HTML lint/render/preview"),
    "omo-side-panel.js": _e("service_reimplemented", "native /diff + palace_diff_render.py + omo-native_visualize MCP", "CLI diff + self-contained offline HTML diff & palace views"),
    "omo-device-account.js": _e("cloud_only_classified", "agy + official codex/claude CLIs + hc mesh", "OmO cloud account auth; intentionally not proxied"),
    "omo-device-service.js": _e("cloud_only_classified", "doriface-host (hc) mesh daemon", "OmO proprietary device daemon replaced by hc"),
    "omo-memory-sync.js": _e("cloud_only_classified", "omo-bundle_omo-memory git auto-commit", "OmO cloud memory sync replaced by local git memory"),
    "omo-memory-sync-rpc.js": _e("cloud_only_classified", "omo-bundle_omo-memory MCP", "OmO cloud memory RPC replaced by local git memory"),
    "omo-telemetry-otlp.js": _e("cloud_only_classified", "disabled (telemetry.enabled: false)", "OmO OTLP telemetry excluded"),
    "omo-telemetry-posthog.js": _e("cloud_only_classified", "disabled (telemetry.enabled: false)", "OmO PostHog telemetry excluded"),
    "omo-telemetry-recovery.js": _e("cloud_only_classified", "disabled (telemetry.enabled: false)", "OmO telemetry recovery excluded"),
    "omo-feedback.js": _e("cloud_only_classified", "agy-omo doctor", "OmO cloud feedback endpoint excluded"),
    "omo-wake.js": _e("cloud_only_classified", "hc run --bg persistent lanes", "OmO cloud wake replaced by hc persistent terminals"),
    "omo-onboarding-scan.js": _e("cloud_only_classified", "agy-omo status / probe / doctor", "Local harness readiness probing replaces cloud onboarding scan"),
}

RUNTIME_CLASSIFICATION: Final[Dict[str, CatalogEntry]] = {
    "agent-toolkit-sdk": _e("native_direct", "ulw_loop.py + auto_goal_enforcer.py + omo_ledger.py", "Durable goal loop, organic auto-goal enforcer, and revision ledger"),
    "ast-grep-mcp": _e("native_direct", "omo-bundle_ast-grep MCP (ast_grep_mcp.py + ast_grep_runner.py)", "Standalone pure-Python MCP wrapping MIT ast-grep CLI"),
    "category-coverage": _e("native_direct", "agent_routing.py + default_model_chains.json + external_agents.py route", "Host-resolved category/model routing from tracked MIT chains"),
    "dag": _e("native_direct", "run_workflow + dag_store.py (agy-dag)", "Dependency-ordered DAG orchestration"),
    "lsp-daemon": _e("native_direct", "omo-native_lsp MCP (lsp_mcp.py + lsp_installer.py)", "Standalone MIT blackwell-systems/agent-lsp MCP wrapper"),
    "task-config": _e("native_direct", "agent_routing.py + ~/.omo/agy-omo.jsonc (read-only omo.jsonc fallback)", "Unified OD-3 category/concurrency routing configuration"),
    "bunshin-ts": _e("service_reimplemented", "omo-native_relay MCP (relay_core.py / relay_mcp.py)", "Fleet machine execution & file ops via hc mesh"),
    "thread-sdk": _e("service_reimplemented", "omo-native_relay MCP (relay_thread_* tools)", "Persistent cross-machine terminal lanes via hc"),
    "omo-sdk": _e("cloud_only_classified", "agy CLI + codex + claude + hc", "OmO cloud custody/sign-in SDK; not proxied"),
}

SKILL_CLASSIFICATION: Final[Dict[str, CatalogEntry]] = {
    "omo-relay": _e("service_reimplemented", "omo-native_relay MCP + omo-relay-native skill", "Re-implemented natively over hc mesh"),
    "visualize": _e("service_reimplemented", "omo-native_visualize MCP (visualize_lint / render / open)", "Re-implemented locally with pure-Python offline HTML & no-network checks"),
    "onboarding": _e("service_reimplemented", "omo-native/skills/onboarding", "Native agy-omo guided workspace onboarding"),
    "give-me-tips": _e("service_reimplemented", "omo-native/skills/give-me-tips", "Native agy-omo deep tip & mechanism explainer"),
    "x-search": _e("cloud_only_classified", "search_web", "Conditional xAI X/Twitter search"),
    "ultimate-browsing": _e("policy_restricted", "browser + omo-bundle_bsk (bsk) + bsk_assist + web-reader", "Original upstream execution and bypass delegation are disabled; aliases use permitted access only"),
}

CURATED_AGENT_NAMES: Final[Tuple[str, ...]] = (
    "explore",
    "librarian",
    "plan-consultant",
    "plan-reviewer",
    "omo-native-code-reviewer",
    "omo-native-gate-reviewer",
    "omo-native-qa-executor",
)

CATEGORY_AGENT_NAMES: Final[Tuple[str, ...]] = (
    "ultrabrain",
    "deep-high",
    "deep-low",
    "architect",
    "visual-engineering",
    "artistry",
    "writing",
    "unspecified-high",
    "unspecified-low",
    "quick",
)

MEMORY_PERSONA_NAMES: Final[Tuple[str, ...]] = ("dream", "reflection", "facts", "kibitzer")
CROSS_HARNESS_AGENT_NAMES: Final[Tuple[str, ...]] = (
    "codex-worker",
    "codex-reviewer",
    "claude-worker",
    "claude-architect",
    "claude-reviewer",
)
ALIAS_AGENT_NAMES: Final[Tuple[str, ...]] = ("gate-reviewer", "qa-executor", "deep-worker", "quick-worker")
UTILITY_AGENT_NAMES: Final[Tuple[str, ...]] = ("multimodal-looker",)
ORCHESTRATOR_AGENT_NAMES: Final[Tuple[str, ...]] = ()
LEGACY_AGENT_NAMES: Final[Tuple[str, ...]] = ("omo-orchestrator", "omo")

AGENT_ALIASES: Final[Dict[str, str]] = {
    "omo-senpi-code-reviewer": "omo-native-code-reviewer",
    "omo-senpi-gate-reviewer": "omo-native-gate-reviewer",
    "omo-senpi-qa-executor": "omo-native-qa-executor",
    "qa-executor": "omo-native-qa-executor",
    "deep-worker": "deep-low",
    "quick-worker": "quick",
}

POLICY_OVERRIDES: Final[Tuple[PolicyOverride, ...]] = (
    {
        "name": "ultimate-browsing",
        "policy": "policy_restricted",
        "reason": "Original upstream execution is disabled in AGY and delegated workers. Both aliases use browser/web-reader with access-denial stop and human handoff.",
    },
    {
        "name": "no-subordinate-agy-under-hc",
        "policy": "policy_restricted",
        "reason": "agy stays top-level Orchestrator only; subordinate workers/reviewers run on codex/claude unless allowAgyOrchestrator=true with orchestratorReason.",
    },
)

NATIVE_OWNED_COMPONENTS: Final[Dict[str, CatalogEntry]] = {
    "question-gates": _e("native_owned", "native ask_question + /grill-me", "Owned natively by agy; never overridden by hooks"),
    "model-profile": _e("native_owned", "native /model + agy-omo.jsonc + Orchestrator presets", "Owned natively by agy model selection & /orch presets"),
    "fallback-architect": _e("native_owned", "native Orchestrator + agent_routing.py", "Owned natively by agy planner/executor fallback"),
    "native-badge": _e("native_owned", "native agy UI + statusline.py", "Owned natively by agy UI & statusline"),
    "config-watch": _e("native_owned", "hook_pre_invoke.py bundle digest + /reload", "Handled cleanly via PreInvocation digest and /reload"),
    "js-kernel-guard": _e("native_owned", "shell_safety.py + WriteExistingFileGuard", "Replaced by agy PreToolUse guards"),
    "auto-goal-enforcer": _e("native_owned", "auto_goal_enforcer.py + hook_stop.py", "Organic auto-goal promotion & verification continuation"),
    "nested-agents-md": _e("native_owned", "nested_agents_md.py + hook_post_tool.py + hook_pre_invoke.py", "Atomic lazy hierarchical AGENTS.md context injector"),
    "standalone-mit-tools": _e("native_owned", "agent-lsp + cua-driver + bsk + ast-grep + gh + query_shortcut.py + pure-Python omo-memory/sessions", "Zero-omo-ai standalone v4.0 MIT tool stack"),
    "rollback-migrate.js": _e("pi_internal", "legacy standalone rollback-migrate.js", "Not loaded by agy; classified explicitly"),
}
