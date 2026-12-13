#!/usr/bin/env python3
"""Default Antigravity (`agy`) Model Matching Guide schema and JSONC template (`~/.omo/agy-omo.jsonc`)."""
from __future__ import annotations

import json
from typing import Dict, Final, Tuple

VALID_TIERS: Final[frozenset[str]] = frozenset({"flash_lite", "flash", "inherit", "pro"})
TIER_RANK: Final[Dict[str, int]] = {"flash_lite": 0, "flash": 1, "inherit": 2, "pro": 3}
VALID_ROUTING_STRATEGIES: Final[Tuple[str, ...]] = ("agy-native-first", "hc-cross-harness")

AGY_AVAILABLE_MODELS: Final[frozenset[str]] = frozenset({
    "gemini-pro-orchestrator-neon",
    "gemini-pro-orchestrator",
    "gemini-pro-orchestrator-argon",
    "gemini-4-carbon-high",
    "gemini-4-carbon-medium",
    "gemini-4-carbon-low",
    "gemini-4-neon-xhigh",
    "gemini-4-neon-high",
    "gemini-4-neon-medium",
    "gemini-4-neon-low",
    "gemini-4-hydrogen-xhigh",
    "gemini-4-hydrogen-high",
    "gemini-4-hydrogen-medium",
    "gemini-4-hydrogen-low",
    "claude-opus-5-5-high",
    "claude-opus-5-5-medium",
    "claude-opus-5-5-low",
    "claude-sonnet-5-5-high",
    "claude-sonnet-5-5-medium",
    "claude-sonnet-5-5-low",
})

ROLE_DEFAULT_TARGET: Final[Dict[str, str]] = {
    "architect": "architect",
    "reviewer": "omo-native-gate-reviewer",
    "quick": "quick",
    "researcher": "explore",
    "implementer": "deep-low",
}

DEFAULT_MODEL_CONCURRENCY: Final[Dict[str, int]] = {}

# Maps OmO 5.1.101 Model Matching Guide philosophy strictly onto live `agy` models:
# (models, subagent_tier, min_tier).
DEFAULT_CATEGORIES: Final[Dict[str, Tuple[Tuple[str, ...], str, str]]] = {
    "ultrabrain": (("gemini-4-carbon-high", "claude-opus-5-5-high", "gemini-4-neon-xhigh"), "pro", "pro"),
    "deep-high": (("gemini-4-carbon-high", "claude-opus-5-5-high", "gemini-4-neon-xhigh"), "pro", "pro"),
    "deep-low": (("gemini-4-neon-xhigh", "gemini-4-neon-high", "claude-sonnet-5-5-high"), "inherit", "inherit"),
    "architect": (("claude-opus-5-5-high", "gemini-4-carbon-high", "claude-opus-5-5-medium"), "pro", "pro"),
    "artistry": (("claude-opus-5-5-high", "gemini-4-carbon-high", "claude-opus-5-5-medium"), "pro", "pro"),
    "visual-engineering": (("gemini-4-carbon-high", "gemini-4-carbon-medium", "claude-opus-5-5-high"), "pro", "pro"),
    "writing": (("gemini-4-carbon-high", "gemini-4-carbon-low", "claude-opus-5-5-high"), "pro", "inherit"),
    "unspecified-high": (("claude-opus-5-5-high", "gemini-4-carbon-high", "claude-opus-5-5-medium"), "pro", "pro"),
    "unspecified-low": (("claude-sonnet-5-5-high", "gemini-4-neon-high", "claude-sonnet-5-5-medium"), "inherit", "inherit"),
    "quick": (("gemini-4-hydrogen-high", "gemini-4-hydrogen-medium", "claude-sonnet-5-5-low"), "flash", "flash_lite"),
}

DEFAULT_AGENTS: Final[Dict[str, Tuple[Tuple[str, ...], str, str]]] = {
    "plan-consultant": (("claude-opus-5-5-high", "gemini-4-carbon-high", "claude-opus-5-5-medium"), "pro", "pro"),
    "plan-reviewer": (("gemini-4-carbon-high", "claude-opus-5-5-high", "gemini-4-neon-xhigh"), "pro", "pro"),
    "omo-native-gate-reviewer": (("gemini-4-carbon-high", "claude-opus-5-5-high", "gemini-4-neon-xhigh"), "pro", "pro"),
    "omo-native-code-reviewer": (("claude-opus-5-5-high", "gemini-4-carbon-high", "claude-opus-5-5-medium"), "pro", "pro"),
    "omo-native-qa-executor": (("gemini-4-neon-high", "claude-sonnet-5-5-high", "gemini-4-neon-medium"), "inherit", "inherit"),
    "explore": (("gemini-4-hydrogen-high", "gemini-4-hydrogen-medium"), "flash_lite", "flash_lite"),
    "librarian": (("gemini-4-hydrogen-high", "gemini-4-hydrogen-medium", "claude-sonnet-5-5-low"), "flash", "flash_lite"),
    "multimodal-looker": (("gemini-4-carbon-medium", "gemini-4-neon-high", "gemini-4-carbon-high"), "inherit", "flash"),
    "dream": (("claude-opus-5-5-high", "gemini-4-carbon-medium", "gemini-4-neon-high"), "inherit", "inherit"),
    "reflection": (("gemini-4-neon-high", "claude-sonnet-5-5-high", "gemini-4-hydrogen-high"), "flash", "flash"),
    "facts": (("gemini-4-hydrogen-low", "gemini-4-hydrogen-medium"), "flash_lite", "flash_lite"),
    "kibitzer": (("gemini-4-hydrogen-low", "gemini-4-hydrogen-medium"), "flash_lite", "flash_lite"),
    "deep-worker": (("gemini-4-neon-xhigh", "gemini-4-neon-high", "claude-sonnet-5-5-high"), "inherit", "inherit"),
    "quick-worker": (("gemini-4-hydrogen-high", "gemini-4-hydrogen-medium"), "flash", "flash_lite"),
}


def _block_lines(spec_map: Dict[str, Tuple[Tuple[str, ...], str, str]]) -> str:
    rows = []
    for k, (models, tier, floor) in spec_map.items():
        m_json = json.dumps(list(models), ensure_ascii=False)
        rows.append(f'    {json.dumps(k)}: {{"models": {m_json}, "subagent_tier": {json.dumps(tier)}, "min_tier": {json.dumps(floor)}}}')
    return ",\n".join(rows)


def render_default_agy_omo_jsonc() -> str:
    """Render default `~/.omo/agy-omo.jsonc` aligned to Original OmO Model Matching Guide."""
    return (
        "{\n"
        "  // agy-native knobs read by omo-native: routing strategy, agy orchestrator profiles, agy model /\n"
        "  // subagent_tier mapping, quota balance, and cross-harness options. Codex/Claude `hc` lane models\n"
        "  // are not set here: they follow ~/.omo/omo.jsonc, else OmO's built-in defaults from omo-ai.\n"
        "  // Switchable to `agy-native-first` anytime.\n"
        '  "routing_strategy": "hc-cross-harness",\n'
        "  // Plugin-only: `false` keeps every category on its guide model (no quota-driven detours).\n"
        '  "quota_balance": false,\n'
        '  "model_profile": "daily-heavy",\n'
        '  "model_profiles": {\n'
        '    "daily-normal": {"models": ["gemini-pro-orchestrator-neon", "claude-opus-5-5-medium", "gemini-4-neon-high"]},\n'
        '    "daily-heavy": {"models": ["gemini-pro-orchestrator", "claude-opus-5-5-high", "gemini-4-carbon-high"]},\n'
        '    "argon": {"models": ["gemini-pro-orchestrator-argon", "gemini-4-carbon-high"]}\n'
        "  },\n"
        '  "task": {\n'
        '    "subagent_tier_guard": true\n'
        "  },\n"
        '  "categories": {\n'
        f"{_block_lines(DEFAULT_CATEGORIES)}\n"
        "  },\n"
        '  "agents": {\n'
        f"{_block_lines(DEFAULT_AGENTS)}\n"
        "  },\n"
        '  "cross_harness": {\n'
        '    "fallback_enabled": true,\n'
        '    "independent_gate_preference": "cross-model-optional",\n'
        '    "disabled_harnesses": [],\n'
        '    // Set "fast" globally or pass `serviceTier="fast"` / `codex-sol-fast` per-call for priority speed.\n'
        '    "codex_service_tier": "default"\n'
        "  }\n"
        "}\n"
    )
