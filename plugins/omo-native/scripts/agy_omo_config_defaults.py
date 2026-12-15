#!/usr/bin/env python3
"""Default Antigravity (`agy`) Model Matching Guide schema and JSONC template (`~/.omo/agy-omo.jsonc`)."""
from __future__ import annotations

import json
from typing import Dict, Final, Optional, Tuple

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

DEFAULT_MODEL_CONCURRENCY: Final[Dict[str, int]] = {
    "gpt-6.3-astra": 1,
    "gpt-6.2-astra": 1,
    "gpt-6.2-sol": 3,
    "gpt-6-luna-fast": 4,
    "gemini-4-carbon-high": 2,
    "claude-opus-5-5-high": 2,
    "claude-opus-5-5-medium": 4,
    "gemini-4-neon-xhigh": 3,
    "gemini-4-neon-high": 4,
    "gemini-4-hydrogen-high": 5,
}

# Maps OmO 5.1.101 Model Matching Guide philosophy strictly onto live `agy` models:
# (models, subagent_tier, min_tier).
DEFAULT_CATEGORIES: Final[Dict[str, Tuple[Tuple[str, ...], str, str]]] = {
    "ultrabrain": (("gemini-4-carbon-high", "claude-opus-5-5-high", "gemini-4-neon-xhigh"), "pro", "pro"),
    "deep": (("gemini-4-carbon-medium", "gemini-4-carbon-high", "claude-opus-5-5-medium"), "pro", "pro"),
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
    """Render default `~/.omo/agy-omo.jsonc` aligned to AGY-first OmO Model Matching Guide + Astra lane cap."""
    conc_lines = ",\n".join(f"      {json.dumps(k)}: {v}" for k, v in DEFAULT_MODEL_CONCURRENCY.items())
    return (
        "{\n"
        "  // agy-native knobs read by omo-native: AGY model-first routing (`agy-native-first`) aligned to\n"
        "  // the OmO Model Matching Guide, agy orchestrator profiles, subagent_tier guard, and concurrency caps\n"
        "  // (Astra `hc` lanes capped at 1). Switchable to `hc-cross-harness` anytime.\n"
        '  "routing_strategy": "agy-native-first",\n'
        "  // Plugin-only: `false` keeps every category on its guide model (no quota-driven detours).\n"
        '  "quota_balance": false,\n'
        '  "model_profile": "daily-heavy",\n'
        '  "model_profiles": {\n'
        '    "daily-normal": {"models": ["gemini-pro-orchestrator-neon", "claude-opus-5-5-medium", "gemini-4-neon-high"]},\n'
        '    "daily-heavy": {"models": ["gemini-pro-orchestrator", "claude-opus-5-5-high", "gemini-4-carbon-high"]},\n'
        '    "argon": {"models": ["gemini-pro-orchestrator-argon", "gemini-4-carbon-high"]}\n'
        "  },\n"
        '  "task": {\n'
        '    "subagent_tier_guard": true,\n'
        '    "model_concurrency": {\n'
        f"{conc_lines}\n"
        "    }\n"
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


def render_policy_block(
    target: str, strat: str, prof: str, dis_note: str, orch: str, cap: Optional[int], claude_disabled: bool
) -> str:
    """Render `[omo-native agy-model-policy]` SessionStart block for `agy-native-first` or `hc-cross-harness`."""
    cap_note = f", astra_max_concurrency={cap}" if cap is not None else ""
    cap_desc = f"Astra `hc` lane cap={cap}" if cap is not None else "unrestricted concurrency"
    header = f"\n[omo-native agy-model-policy] `{target}` strategy={strat}, profile={prof}{dis_note}{cap_note} (orchestrator=`{orch}`)."
    if strat == "agy-native-first":
        return "\n".join([
            header,
            f"- AGY-First Model Matching Guide (`agy-native-first`, {cap_desc}): native `agy` subagents (`invoke_subagent`/`swarm`/`run_workflow`) lead — `ultrabrain`/`deep-high`/`visual-engineering`/`plan-reviewer`/`gate-reviewer` -> `gemini-4-carbon-high` (`Model=\"pro\"`), `deep` -> `gemini-4-carbon-medium` (`Model=\"pro\"`), `architect`/`plan-consultant`/`artistry`/`unspecified-high`/`code-reviewer` -> `claude-opus-5-5-high` (`Model=\"pro\"`), `deep-low`/`unspecified-low` -> `gemini-4-neon-xhigh`/`claude-sonnet-5-5-high`, `quick`/`explore`/`librarian` -> `gemini-4-hydrogen-high`.",
            "- Selective `hc` lanes (`omo-native_agents`): use Codex/Claude `hc` lanes for cross-model review, multi-machine tasks, or explicit Codex requests (`task.model_concurrency` enforced). Switchable via `agy-omo config agy strategy hc-cross-harness|agy-native-first`.",
        ])
    claude_guide = (
        "`architect`/`plan-consultant`/`artistry` -> `agy` 3P Claude (`claude-opus-5-5-high`) / `codex` Astra (direct `claude` CLI disabled)"
        if claude_disabled
        else "`architect`/`plan-consultant`/`artistry` -> `claude` Fable (`claude-architect`/`claude-fable`)"
    )
    return "\n".join([
        header,
        f"- Original Model Matching Guide (`hc-cross-harness`): {claude_guide}, `ultrabrain`/`deep-high`/`plan-reviewer`/`gate-reviewer` -> `codex` Astra, `visual-engineering`/`writing`/`multimodal-looker` -> native `agy` Gemini 4 ({cap_desc}).",
        "- Switchable anytime via `agy-omo config agy strategy agy-native-first|hc-cross-harness` (`agy-native-first` routes `agy` subagents first on `claude-opus-5-5-high` / `gemini-4-carbon-high`).",
    ])


def is_codex_model(name: Optional[str]) -> bool:
    """Return True when `name` refers to an OpenAI Codex / GPT model slug rather than an `agy` model."""
    low = (name or "").strip().lower()
    if not low:
        return False
    return low.startswith(("gpt-", "chatgpt-subscription/", "openai/", "codex", "o3", "o4")) or any(
        tok in low for tok in ("astra", "-sol", "luna")
    )


def pick_native_agy_model(models: List[str], fallback_model: Optional[str]) -> Optional[str]:
    """Return first non-Codex `agy` model from `models`, or `fallback_model`."""
    return next((m for m in models if not is_codex_model(m)), fallback_model)


def resolve_codex_first_override(
    harness: str, eff_role: str, effort: Optional[str], models: List[str], tier: Optional[str]
) -> Optional[Tuple[str, str, Optional[str], str, str]]:
    """Resolve an explicit Codex-first override declared inside `agy-omo.jsonc`."""
    if harness == "auto":
        import omo_model_policy as mp

        mapped = mp.map_omo_model_to_harness(models[0], effort, eff_role)
        if mapped and mapped["harness"] == "codex":
            eff = effort or mapped["effort"] or ("xhigh" if "astra" in mapped["model"].lower() else "high")
            return "codex", mapped["model"], eff, mapped["template"], "agy-omo.jsonc"
    first_agy = pick_native_agy_model(models, None)
    if not first_agy:
        return None
    tmpl = "agy-carbon" if ("carbon" in first_agy or tier == "pro") else "agy-orch"
    return "agy", first_agy, effort, tmpl, "agy-omo.jsonc"
