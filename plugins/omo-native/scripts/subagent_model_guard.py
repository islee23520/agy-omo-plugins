#!/usr/bin/env python3
"""PreToolUse guard enforcing OmO Model Matching Guide cognitive tiers on `invoke_subagent`."""
from __future__ import annotations

from typing import Final, Optional

import agy_omo_config
from shell_safety import GuardDecision
from surface_guards import HookToolInput

FRONTIER_PRO_SUBAGENTS: Final[frozenset[str]] = frozenset({
    "plan-consultant",
    "plan-reviewer",
    "architect",
    "ultrabrain",
    "deep-high",
    "artistry",
    "gate-reviewer",
    "omo-native-gate-reviewer",
    "visual-engineering",
    "omo-native-code-reviewer",
    "unspecified-high",
})

NON_FLASH_SUBAGENTS: Final[frozenset[str]] = frozenset({
    "deep-low",
    "deep-worker",
    "unspecified-low",
    "omo-native-qa-executor",
    "qa-executor",
    "dream",
})


def minimum_tier(sub_type: str, spec: Optional[agy_omo_config.AgyTargetSpec]) -> Optional[str]:
    if spec and spec["min_tier"]:
        return spec["min_tier"]
    if sub_type in FRONTIER_PRO_SUBAGENTS:
        return "pro"
    return "inherit" if sub_type in NON_FLASH_SUBAGENTS else None


def check_subagent_model_policy(inp: HookToolInput) -> Optional[GuardDecision]:
    """Prevent high-intelligence subagents from silently downgrading to Hydrogen/`inherit`."""
    if inp.tool_name != "invoke_subagent" or not agy_omo_config.is_tier_guard_enabled(cwd=inp.cwd):
        return None
    sub_type = (inp.args.get("TypeName") or "").strip().lower()
    if not sub_type:
        return None
    spec = agy_omo_config.get_target_spec(sub_type, cwd=inp.cwd)
    min_tier = minimum_tier(sub_type, spec)
    primary_agy = spec["models"][0] if (spec and spec["models"]) else ""
    cfg_hint = f" (primary agy model in `~/.omo/agy-omo.jsonc`: `{primary_agy}`)" if primary_agy else ""
    model = (inp.args.get("Model") or "").strip().lower()
    if min_tier == "pro" and model != "pro":
        shown = model or "inherit (omitted)"
        return {
            "decision": "deny",
            "reason": (
                f"SubagentModelTierGuard blocked `{sub_type}` with `Model={shown}`: per the OmO Model Matching Guide"
                f"{cfg_hint}, `{sub_type}` requires `Model=\"pro\"` because `inherit`/omitted `Model` resolves to "
                f"Hydrogen (`flash`) during post-plan execution turns. Retry `invoke_subagent(TypeName=\"{sub_type}\", "
                f"Model=\"pro\", ...)` or run via `swarm(model=...)` / `omo-native_agents` `run(category=\"{sub_type}\")`."
            ),
        }
    if min_tier == "inherit" and model in ("flash", "flash_lite"):
        return {
            "decision": "deny",
            "reason": (
                f"SubagentModelTierGuard blocked `{sub_type}` with `Model=\"{model}\"`{cfg_hint}: `{sub_type}` "
                "requires at least balanced Neon (`Model=\"inherit\"` or `Model=\"pro\"`), or `omo-native_agents` "
                f"`run(category=\"{sub_type}\")` — never Hydrogen (`flash`/`flash_lite`)."
            ),
        }
    return None
