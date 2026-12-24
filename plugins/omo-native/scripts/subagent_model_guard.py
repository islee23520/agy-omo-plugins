#!/usr/bin/env python3
"""PreToolUse guard enforcing OmO Model Matching Guide cognitive tiers and reasoning floors on `invoke_subagent`."""
from __future__ import annotations

from typing import Final, Optional

import agy_omo_config
from agy_omo_config_defaults import TIER_RANK
import omo_hybrid_policy as hp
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
    """Return minimum cognitive tier (`pro` | `inherit` | `flash` | `flash_lite`) for `sub_type`."""
    if spec and spec["min_tier"]:
        return spec["min_tier"]
    if sub_type in FRONTIER_PRO_SUBAGENTS:
        return "pro"
    return "inherit" if sub_type in NON_FLASH_SUBAGENTS else None


def check_subagent_model_policy(inp: HookToolInput) -> Optional[GuardDecision]:
    """Prevent high-intelligence subagents from downgrading to Helium/Hydrogen and allow exact Carbon/Neon labels."""
    if inp.tool_name != "invoke_subagent" or not agy_omo_config.is_tier_guard_enabled(cwd=inp.cwd):
        return None
    sub_type = (inp.args.get("TypeName") or "").strip().lower()
    if not sub_type:
        return None
    raw_model = (inp.args.get("Model") or "").strip()
    if raw_model and raw_model not in hp.INVOKE_SUBAGENT_ENUM_MODELS:
        return {
            "decision": "deny",
            "reason": (
                f"SubagentModelTierGuard blocked `{sub_type}` with unrecognized `Model={raw_model!r}`: "
                "use a valid `invoke_subagent` `Model` enum value (`\"pro\"`, `\"Gemini Carbon (High)\"`, `\"Gemini Neon (High)\"`, etc.) "
                f"or delegate via `omo-native_agents` `run(category=\"{sub_type}\")`."
            ),
        }
    cfg, _ = agy_omo_config.load_agy_omo_config(cwd=inp.cwd)
    floor = hp.extract_session_policy(cfg)["reasoning_floor"] if cfg else "standard"
    spec = agy_omo_config.get_target_spec(sub_type, cwd=inp.cwd)
    min_tier = minimum_tier(sub_type, spec)
    if floor in ("neon", "carbon") and sub_type in hp.CODING_AND_QA_FLOOR_TARGETS:
        floor_tier = "pro" if floor == "carbon" else "inherit"
        if min_tier is None or TIER_RANK[floor_tier] > TIER_RANK[min_tier]:
            min_tier = floor_tier
    if min_tier is None:
        return None
    rank = hp.model_cognitive_rank(raw_model)
    if not raw_model or raw_model.lower() == "inherit":
        if cfg:
            pol = hp.extract_session_policy(cfg)
            p_lbl = pol["direct_model"] if pol["session_mode"] == "direct" else agy_omo_config.defs.extract_orchestrator_pair(cfg)["executor"]
            p_rank = hp.model_cognitive_rank(p_lbl)
            eff_rank = min(2, p_rank if p_rank is not None else 2)
        else:
            eff_rank = 2
    else:
        eff_rank = rank
    primary_agy = spec["models"][0] if (spec and spec["models"]) else ""
    rec_disp = hp.AGY_SLUG_TO_DISPLAY.get(hp.apply_reasoning_floor(primary_agy, sub_type, floor)) if primary_agy else None
    cfg_hint = f" (configured target: `{rec_disp or primary_agy}`)" if primary_agy else ""

    req_rank = TIER_RANK[min_tier]
    if eff_rank is not None and eff_rank < req_rank:
        shown = raw_model or "inherit (omitted)"
        if req_rank >= 3:
            rec_arg = f'"{rec_disp}"' if (rec_disp in hp.INVOKE_SUBAGENT_ENUM_MODELS and hp.model_cognitive_rank(rec_disp) == 3) else '"pro"'
            return {
                "decision": "deny",
                "reason": (
                    f"SubagentModelTierGuard blocked `{sub_type}` with `Model={shown}`: per the OmO Model Matching Guide"
                    f"{cfg_hint}, `{sub_type}` requires frontier reasoning (`Model={rec_arg}` or `Model=\"Gemini Carbon (High)\"`), "
                    f"because `inherit`/lower models downgrade during execution turns. Retry with `Model={rec_arg}` "
                    f"or `omo-native_agents` `run(category=\"{sub_type}\")`."
                ),
            }
        rec_neon = rec_disp if (rec_disp in hp.INVOKE_SUBAGENT_ENUM_MODELS and (hp.model_cognitive_rank(rec_disp) or 0) >= 2) else "Gemini Neon (High)"
        return {
            "decision": "deny",
            "reason": (
                f"SubagentModelTierGuard blocked `{sub_type}` with `Model={shown!r}`{cfg_hint}: `{sub_type}` "
                f"requires at least balanced Neon reasoning (`Model=\"{rec_neon}\"` or `Model=\"pro\"`, floor=`{floor}`), "
                f"or `omo-native_agents` `run(category=\"{sub_type}\")` — never Helium/Hydrogen (`flash`/`flash_lite`/Helium executor)."
            ),
        }
    return None
