#!/usr/bin/env python3
"""PreToolUse guard enforcing OmO Model Matching Guide cognitive tiers on `invoke_subagent`."""
from __future__ import annotations

from typing import Final, Optional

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


def check_subagent_model_policy(inp: HookToolInput) -> Optional[GuardDecision]:
    """Prevent high-intelligence subagents from silently downgrading to Hydrogen/`inherit`."""
    if inp.tool_name != "invoke_subagent":
        return None
    sub_type = (inp.args.get("TypeName") or "").strip().lower()
    if not sub_type:
        return None
    model = (inp.args.get("Model") or "").strip().lower()
    if sub_type in FRONTIER_PRO_SUBAGENTS and model != "pro":
        shown = model or "inherit (omitted)"
        return {
            "decision": "deny",
            "reason": (
                f"SubagentModelTierGuard blocked `{sub_type}` with `Model={shown}`: per the OmO Model Matching Guide, "
                f"`{sub_type}` requires a high-intelligence frontier model (`Model=\"pro\"`, Carbon frontier), because "
                "`inherit`/omitted `Model` resolves to Hydrogen (`flash`) during post-plan execution turns. "
                f"Retry `invoke_subagent(TypeName=\"{sub_type}\", Model=\"pro\", ...)` or delegate via "
                f"`omo-native_agents` `run(category=\"{sub_type}\")` (Claude Opus / Codex Astra `hc` lane)."
            ),
        }
    if sub_type in NON_FLASH_SUBAGENTS and model in ("flash", "flash_lite"):
        return {
            "decision": "deny",
            "reason": (
                f"SubagentModelTierGuard blocked `{sub_type}` with `Model=\"{model}\"`: `{sub_type}` requires at least "
                "balanced Neon (`Model=\"inherit\"` or `Model=\"pro\"`), or `omo-native_agents` "
                f"`run(category=\"{sub_type}\")` — never Hydrogen (`flash`/`flash_lite`)."
            ),
        }
    return None
