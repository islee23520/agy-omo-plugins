#!/usr/bin/env python3
"""PreToolUse guard enforcing OmO Model Matching Guide cognitive tiers and reasoning floors on `invoke_subagent`."""
from __future__ import annotations

import re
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

HELIUM_ALLOWED_EXEC_SUBAGENTS: Final[frozenset[str]] = frozenset({
    "deep-low",
    "deep-worker",
    "unspecified-low",
    "writing",
    "qa-executor",
    "omo-native-qa-executor",
    "quick",
    "quick-worker",
})


def minimum_tier(sub_type: str, spec: Optional[agy_omo_config.AgyTargetSpec]) -> Optional[str]:
    """Return minimum cognitive tier (`pro` | `inherit` | `flash` | `flash_lite`) for `sub_type`."""
    if spec and spec["min_tier"]:
        return spec["min_tier"]
    if sub_type in FRONTIER_PRO_SUBAGENTS:
        return "pro"
    return "inherit" if sub_type in NON_FLASH_SUBAGENTS else None


def _harness_unavailable_reason(harness: str, disabled: frozenset[str]) -> Optional[str]:
    if harness in disabled:
        return f"`{harness}` is disabled in `agy-omo.jsonc` (`cross_harness.disabled_harnesses`)"
    import harness_probe

    if not harness_probe.find_binary(harness):
        return f"`{harness}` CLI is not installed on this host"
    info = harness_probe.probe_harnesses(live_check=False).get(harness) or {}
    if not info.get("usable"):
        return f"`{harness}` is currently unavailable ({info.get('reason') or 'unauthenticated/cooldown'})"
    return None


def _optimal_replacement_hint(target_cat: str, disabled: frozenset[str], cwd: Optional[str]) -> str:
    import harness_probe
    from omo_agent_specs import native_agent_name

    cfg = agy_omo_config.load_agy_omo_config(cwd=cwd)[0]
    active_lbl, _ = hp.resolve_active_session_model(cfg)
    floor = hp.extract_session_policy(cfg)["reasoning_floor"] if cfg else "standard"
    spec = agy_omo_config.get_target_spec(target_cat, cwd=cwd)
    eff_tier = max((minimum_tier(target_cat, spec) or "", str((spec or {}).get("subagent_tier") or "")), key=lambda t: TIER_RANK.get(t, -1))
    opt_model = hp.optimize_workflow_model(target_cat, None, eff_tier, active_lbl, floor)
    codex_ok = "codex" not in disabled and bool(harness_probe.find_binary("codex")) and bool((harness_probe.probe_harnesses(live_check=False).get("codex") or {}).get("usable"))
    alt = f'`omo-native_agents.run(category="{target_cat}")` (Codex) or ' if codex_ok else ""
    nat_name = native_agent_name(target_cat)
    return f'{alt}native `invoke_subagent(TypeName="{nat_name}", Model="{opt_model}")` / swarm `@verifier` on `model="{opt_model}"` (optimized for active model `{active_lbl}`)'


def _brief_targets_harness(brief: str, h_name: str) -> bool:
    clean = re.sub(r"(?<!\w)'|'(?!\w)|[`\"*]", "", brief)
    tgt, any_tgt = rf"@?{h_name}[-_](?:reviewer|worker|architect)", r"@?(?:claude|codex)[-_](?:reviewer|worker|architect)"
    en_pos = re.compile(rf"\b(?:use|spawn|wait(?:\s+for|\s+on)?|call|invoke|delegate(?:\s+to)?|assign(?:\s+to)?|run|launch|ask)\s+(?:(?:the|a|an|on|for|to)\s+)*{tgt}\b")
    en_neg = re.compile(
        rf"(?:^|[\s,(;])(?:do\s+not|don't|never|cannot|can't|avoid|skip|without|instead\s+of|not(?:\s+to)?)"
        rf"(?:[\s,/]+(?:ever|try\s+to|attempt\s+to|use|spawn|wait(?:\s+for|\s+on)?|call|invoke|delegate(?:\s+to)?|assign(?:\s+to)?|run|launch|ask|or|nor)"
        rf"|\s+(?:(?:the|a|an|on|for|to)\s+)*{any_tgt}(?:\s*,)?\s+(?:or|nor))*[\s,/]*$"
    )
    ko_pos = re.compile(rf"{tgt}\S*\s+(?:기다|호출|실행|사용)(?!하지|말고)")
    for cl in re.split(r"[;\n.!?]+", clean):
        if any(not en_neg.search(cl[: m.start()]) for m in en_pos.finditer(cl)) or ko_pos.search(cl):
            return True
    return False


def check_swarm_policy(inp: HookToolInput) -> Optional[GuardDecision]:
    """Block `swarm` from spawning or waiting on disabled/missing Claude/Codex reviewers or models."""
    if inp.tool_name != "swarm":
        return None
    action = (inp.args.get("action") or "").strip().lower()
    if action not in ("add", "model"):
        return None
    disabled = agy_omo_config.get_disabled_harnesses(cwd=inp.cwd)
    name = (inp.args.get("name") or "").strip().lower()
    model = (inp.args.get("model") or "").strip()
    brief = (inp.args.get("brief") or "").strip().lower()
    for h_name, toks in (("claude", ("claude", "opus", "sonnet", "haiku")), ("codex", ("codex", "gpt-", "astra"))):
        why = _harness_unavailable_reason(h_name, disabled)
        if not why:
            continue
        bad_name = action == "add" and (name == h_name or name.startswith(f"{h_name}-") or name.startswith(f"{h_name}_"))
        bad_model = bool(model) and any(t in model.lower() for t in toks)
        bad_brief = action == "add" and _brief_targets_harness(brief, h_name)
        if bad_name or bad_model or bad_brief:
            cat = "gate-reviewer" if ("review" in name or "review" in brief or "verif" in name) else "deep-low"
            hint = _optimal_replacement_hint(cat, disabled, inp.cwd)
            return {
                "decision": "deny",
                "reason": (
                    f"SwarmHarnessGuard blocked `swarm({action})` targeting `{h_name}` ({why}): "
                    f"do NOT spawn or wait for a non-existent/disabled `{h_name}` worker or reviewer. "
                    f"Use {hint} instead."
                ),
            }
    return None


def check_subagent_model_policy(inp: HookToolInput) -> Optional[GuardDecision]:
    """Prevent disabled/missing harness subagents and high-intelligence downgrades on `invoke_subagent`."""
    if inp.tool_name != "invoke_subagent":
        return None
    sub_type = (inp.args.get("TypeName") or "").strip().lower()
    if not sub_type:
        return None
    disabled = agy_omo_config.get_disabled_harnesses(cwd=inp.cwd)
    for h_name in ("claude", "codex"):
        if sub_type.startswith(f"{h_name}-"):
            why = _harness_unavailable_reason(h_name, disabled)
            if why:
                cat = "gate-reviewer" if "review" in sub_type else ("architect" if "architect" in sub_type else "deep-low")
                hint = _optimal_replacement_hint(cat, disabled, inp.cwd)
                return {
                    "decision": "deny",
                    "reason": (
                        f"SubagentHarnessGuard blocked `invoke_subagent(TypeName={sub_type!r})` because {why}. "
                        f"Never spawn or wait for an unavailable `{sub_type}`. Use {hint} instead."
                    ),
                }
    if not agy_omo_config.is_tier_guard_enabled(cwd=inp.cwd):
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
    if floor in ("helium", "neon", "carbon") and sub_type in hp.CODING_AND_QA_FLOOR_TARGETS:
        floor_tier = "pro" if floor == "carbon" else ("inherit" if floor == "neon" else "flash")
        if min_tier is None or TIER_RANK[floor_tier] > TIER_RANK[min_tier]:
            min_tier = floor_tier
    if min_tier is None:
        return None
    rank, eff_lbl = hp.model_cognitive_rank(raw_model), raw_model
    if not raw_model or raw_model.lower() == "inherit":
        if cfg:
            pol = hp.extract_session_policy(cfg)
            p_lbl = pol["direct_model"] if pol["session_mode"] == "direct" else agy_omo_config.defs.extract_orchestrator_pair(cfg)["executor"]
            eff_lbl, p_rank = p_lbl, hp.model_cognitive_rank(p_lbl)
            eff_rank = min(2, p_rank if p_rank is not None else 2)
        else:
            eff_rank = 2
    else:
        eff_rank = rank
    primary_agy = spec["models"][0] if (spec and spec["models"]) else ""
    rec_disp = hp.AGY_SLUG_TO_DISPLAY.get(hp.apply_reasoning_floor(primary_agy, sub_type, floor)) if primary_agy else None
    cfg_hint = f" (configured target: `{rec_disp or primary_agy}`)" if primary_agy else ""

    req_rank = TIER_RANK[min_tier]
    if (
        floor == "helium"
        and req_rank == 2
        and sub_type in HELIUM_ALLOWED_EXEC_SUBAGENTS
        and eff_lbl in ("Gemini Helium (High)", "Gemini Helium (XHigh)")
    ):
        req_rank = 1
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
        if req_rank == 1:
            rec_he = hp.AGY_SLUG_TO_DISPLAY.get(hp.HELIUM_ROLE_OVERRIDES.get(sub_type, "gemini-helium-high"), "Gemini Helium (High)")
            return {
                "decision": "deny",
                "reason": (
                    f"SubagentModelTierGuard blocked `{sub_type}` with `Model={shown!r}`{cfg_hint}: `{sub_type}` "
                    f"requires at least Helium High/XHigh reasoning (`Model=\"{rec_he}\"` or `Model=\"Gemini Neon (High)\"`, floor=`{floor}`), "
                    "never Hydrogen (`flash_lite`)."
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
