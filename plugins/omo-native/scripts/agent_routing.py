#!/usr/bin/env python3
"""OmO 5.1.99 category/role model matching, cross-fallback, and agy 3P Claude routing."""
from __future__ import annotations

import sys
from typing import Dict, Mapping, Optional, Tuple, TypeVar

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

import agy_omo_config
import omo_hybrid_policy as hp
import omo_model_policy as mp
import quota_allocator as qa
from agent_routing_data import (  # noqa: F401
    AGY_GUIDE_FIRST_CATEGORIES,
    CATEGORY_ROUTING,
    CLAUDE_GUIDE_FIRST_CATEGORIES,
    CLAUDE_UNAVAILABLE_PATTERNS,
    READ_ONLY_ROLES,
    ROLE_DEFAULT_ROUTING,
    VALID_FALLBACKS,
    VALID_HARNESSES,
    VALID_ROLES,
    VALID_SERVICE_TIERS,
    RouteTuple,
)
from harness_probe import find_binary, probe_harnesses, resolve_codex_model, split_codex_fast_slug
from omo_agent_specs import native_agent_name, native_agy_route_for
from omo_harness_catalog import normalize_agent_alias


class ProbeEntry(TypedDict, total=False):
    installed: bool
    usable: bool
    reason: str


_ProbeValue = TypeVar("_ProbeValue")


def readiness(snapshot: Mapping[str, Mapping[str, _ProbeValue]]) -> Dict[str, ProbeEntry]:
    """Keep only the routing fields of the host's full discovery snapshot."""
    return {name: {"installed": bool(info.get("installed")), "usable": bool(info.get("usable")),
                   "reason": str(info.get("reason") or "unavailable")} for name, info in snapshot.items()}


class RouteResult(TypedDict, total=False):
    ok: bool; error: str; category: Optional[str]; role: str; requestedHarness: str; harness: Optional[str]
    binPath: Optional[str]; resolvedModel: Optional[str]; resolvedEffort: Optional[str]; resolvedServiceTier: Optional[str]
    agyClaudeFallbackModel: Optional[str]; recommendedTemplate: Optional[str]; nativeAgyTier: Optional[str]
    nativeAgyModel: Optional[str]; dispatch: Optional[str]; fallbackUsed: bool; fallbackReason: Optional[str]
    fallbackPolicy: str; modelSource: str; quotaRebalanced: bool; quotaReason: Optional[str]


def resolve_agy_claude_model(claude_model: Optional[str], effort: Optional[str] = None) -> Optional[str]:
    """Map Claude tier/model + effort onto Antigravity's 3P Claude quota model slugs."""
    if not claude_model:
        return None
    m = str(claude_model).strip().lower()
    if m.startswith(("claude-opus-5-5-", "claude-sonnet-5-5-")):
        return m
    eff = str(effort or "medium").strip().lower()
    tier_suffix = "low" if eff == "low" else ("high" if eff in ("high", "xhigh", "max") else "medium")
    if "fable" in m or "opus" in m:
        return f"claude-opus-5-5-{tier_suffix}"
    if "haiku" in m:
        return "claude-sonnet-5-5-low"
    return f"claude-sonnet-5-5-{tier_suffix}"


def _is_claude_unavailable(exit_code: int, output_text: Optional[str], stderr_text: Optional[str]) -> bool:
    if exit_code == 0:
        return False
    combined = f"{output_text or ''}\n{stderr_text or ''}".lower()
    return any(pat in combined for pat in CLAUDE_UNAVAILABLE_PATTERNS)


def _is_harness_usable(name: str, probe: Optional[Dict[str, ProbeEntry]]) -> bool:
    info = (probe or {}).get(name) or {}
    return bool(info.get("installed") and info.get("usable"))


def _resolve_requested_pair(
    harness: str, base: RouteTuple, model: Optional[str], effort: Optional[str]
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], Optional[str]]:
    p_h, p_m, p_e, f_h, f_m, f_e, _, p_t, f_t = base
    if harness == "auto" or harness == p_h:
        return p_h, p_m, p_e, p_t, f_h, f_m, f_e, f_t
    if harness == f_h:
        return f_h, f_m, f_e, f_t, p_h, p_m, p_e, p_t
    if harness == "codex":
        return "codex", "sol", "medium", "codex-sol", "claude", "sonnet", "medium", "claude-worker"
    if harness == "claude":
        return "claude", "sonnet", "medium", "claude-worker", "codex", "sol", "medium", "codex-sol"
    if harness == "gemini": return "gemini", model, effort, ("gemini-reviewer" if base[6] in READ_ONLY_ROLES else "gemini"), "agy", None, None, "agy-orch"
    if harness == "omo": return "omo", model, effort, None, "agy", None, None, "agy-orch"
    if harness == "grok": return "grok", model or "grok-4.6", effort, ("grok-reviewer" if base[6] in READ_ONLY_ROLES else "grok"), "codex", "sol", "medium", "codex-sol"
    return ("agy", model, effort, "agy-orch", f_h, f_m, f_e, f_t) if p_h == "agy" else ("agy", model, effort, "agy-orch", p_h, p_m, p_e, p_t)


def _select_fallback(
    selected: str,
    p_harness: Optional[str],
    f_harness: Optional[str],
    fb_spec: Tuple[Optional[str], Optional[str], Optional[str]],
    req_spec: Tuple[Optional[str], Optional[str], Optional[str]],
    fallback: str,
    probe: Dict[str, ProbeEntry],
    eff_role: str = "implementer",
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], bool, Optional[str]]:
    def usable(name: str) -> Optional[str]:
        return find_binary(name) if _is_harness_usable(name, probe) else None

    f_model, f_effort, f_tmpl = fb_spec
    model, effort, agy_claude_model = req_spec
    primary_state = str((probe.get(selected) or {}).get("reason") or "unavailable").split()[0]
    if fallback == "cross":
        if selected == "claude":
            agy_bin = usable("agy")
            if agy_bin and agy_claude_model:
                return "agy", agy_claude_model, None, None, agy_bin, True, f"claude-cli-{primary_state} -> agy-claude-quota"
            if f_harness and f_harness != "agy":
                fb_bin = usable(f_harness)
                if fb_bin:
                    return f_harness, f_model, f_effort, f_tmpl, fb_bin, True, f"claude-cli-{primary_state} -> {f_harness}-cli"
        else:
            if f_harness and f_harness != "agy":
                fb_bin = usable(f_harness)
                if fb_bin:
                    return f_harness, f_model, f_effort, f_tmpl, fb_bin, True, f"{p_harness}-cli-{primary_state} -> {f_harness}-cli"
            agy_bin = usable("agy")
            if agy_bin and agy_claude_model:
                return "agy", agy_claude_model, None, None, agy_bin, True, f"{p_harness}-and-{f_harness or 'claude'}-unavailable -> agy-claude-quota"
            grok_bin = usable("grok") if selected != "grok" else None
            if grok_bin:
                g_tmpl = "grok-reviewer" if eff_role in READ_ONLY_ROLES else "grok"
                return "grok", "grok-4.6", effort, g_tmpl, grok_bin, True, f"{p_harness}-unavailable -> grok-cli"
    elif fallback == "agy" and selected != "agy":
        agy_bin = find_binary("agy")
        if agy_bin:
            return "agy", (agy_claude_model if p_harness == "claude" else model), (None if p_harness == "claude" else effort), None, agy_bin, True, f"{p_harness}-cli-{primary_state} -> agy"
    return selected, None, None, None, None, False, None


def _apply_jsonc_override(
    harness: str, norm_category: Optional[str], eff_role: str, model: Optional[str], effort: Optional[str], codex_usable: bool = True
) -> Tuple[str, Optional[str], Optional[str], Optional[str], str, Optional[str]]:
    if model:
        return harness, model, effort, None, "explicit", split_codex_fast_slug(model)[1]
    agy_hit = agy_omo_config.resolve_agy_first_override(
        harness, norm_category, eff_role, model, effort, codex_usable=codex_usable, hc_available=bool(find_binary("hc"))
    )
    if agy_hit is not None:
        return (*agy_hit, split_codex_fast_slug(agy_hit[1])[1])
    cand = mp.resolve_jsonc_candidate(norm_category, eff_role)
    if harness == "auto" and norm_category in AGY_GUIDE_FIRST_CATEGORIES:
        if cand and cand["harness"] == "agy":
            return "agy", cand["model"], effort or cand["effort"], cand["template"], cand["source"], None
        return "auto", None, effort, None, "agy-guide-first", None
    if harness == "auto" and norm_category in CLAUDE_GUIDE_FIRST_CATEGORIES:
        if cand and cand["harness"] == "claude":
            return "claude", cand["model"], effort or cand["effort"], cand["template"], cand["source"], None
        return "auto", None, effort, None, "claude-guide-first", None
    if cand and harness in ("auto", cand["harness"]):
        return cand["harness"], cand["model"], effort or cand["effort"], cand["template"], cand["source"], cand.get("serviceTier")
    return harness, model, effort, None, "default", None


def resolve_route(
    category: Optional[str] = None,
    role: str = "implementer",
    harness: str = "auto",
    model: Optional[str] = None,
    effort: Optional[str] = None,
    fallback: str = "cross",
    probe: Optional[Dict[str, ProbeEntry]] = None,
) -> RouteResult:
    """Resolve active harness, model, effort, and fallback reason following OmO's effective model chain."""
    norm_category = normalize_agent_alias(category) if category else None
    if norm_category and norm_category not in CATEGORY_ROUTING:
        return {"ok": False, "error": f"Unknown category '{category}'. Choose from: {sorted(CATEGORY_ROUTING)}"}
    if harness not in VALID_HARNESSES:
        return {"ok": False, "error": f"Unsupported harness '{harness}'. Choose one of: {sorted(VALID_HARNESSES)}"}
    if role not in VALID_ROLES:
        return {"ok": False, "error": f"Unsupported role '{role}'. Choose one of: {sorted(VALID_ROLES)}"}
    if fallback not in VALID_FALLBACKS:
        return {"ok": False, "error": f"Unsupported fallback '{fallback}'. Choose one of: {sorted(VALID_FALLBACKS)}"}

    if probe is None:
        probe = readiness(probe_harnesses(live_check=False))

    base = CATEGORY_ROUTING[norm_category] if norm_category else ROLE_DEFAULT_ROUTING[role]
    eff_role = base[6] if norm_category else role
    codex_ok = _is_harness_usable("codex", probe)
    eff_req_harness, eff_req_model, eff_req_effort, jsonc_tmpl, src, cand_tier = _apply_jsonc_override(
        harness, norm_category, eff_role, model, effort, codex_usable=codex_ok
    )
    p_h, p_m, p_e, p_t, f_h, f_m, f_e, f_t = _resolve_requested_pair(eff_req_harness, base, eff_req_model, eff_req_effort)

    if p_h == "claude":
        agy_claude_model = resolve_agy_claude_model(eff_req_model or p_m, eff_req_effort or p_e)
    elif f_h == "claude":
        agy_claude_model = resolve_agy_claude_model(f_m, f_e)
    elif eff_req_model and str(eff_req_model).strip().lower().startswith("claude-"):
        agy_claude_model = resolve_agy_claude_model(eff_req_model, eff_req_effort)
    else:
        agy_claude_model = resolve_agy_claude_model("sonnet", eff_req_effort or "medium")

    selected: Optional[str] = p_h
    sel_model: Optional[str] = eff_req_model or p_m
    sel_effort: Optional[str] = eff_req_effort or p_e
    sel_tmpl: Optional[str] = jsonc_tmpl or p_t
    sel_service_tier: Optional[str] = cand_tier
    fallback_used = False
    fallback_reason: Optional[str] = None
    bin_path = find_binary(selected) if (selected and _is_harness_usable(selected, probe)) else None
    quota_rebalanced, quota_reason = False, None

    if bin_path and harness == "auto" and not model and fallback != "none" and selected in ("codex", "claude"):
        rebal = qa.maybe_rebalance_route(selected, f_h, (f_m, f_e, f_t), norm_category,
                                         bool(f_h and _is_harness_usable(f_h, probe)), find_binary)
        if rebal:
            selected, sel_model, sel_effort, sel_tmpl, bin_path, quota_reason = rebal
            quota_rebalanced, src = True, "quota-balance"

    if not bin_path and selected:
        selected, fb_m, fb_e, fb_t, bin_path, fallback_used, fallback_reason = _select_fallback(
            selected, p_h, f_h, (f_m, f_e, f_t), (eff_req_model, eff_req_effort, agy_claude_model), fallback, probe, eff_role=eff_role
        )
        if bin_path:
            sel_model, sel_effort, sel_tmpl = fb_m, fb_e, fb_t

    nat_tier, nat_model = native_agy_route_for(norm_category, eff_role)
    if selected == "agy" and not fallback_used:
        sel_model, sel_effort, sel_service_tier = eff_req_model or p_m or nat_model, (eff_req_effort if eff_req_model else None), None
        sel_tmpl = "agy-carbon" if ((sel_model and "carbon" in sel_model) or nat_tier == "pro") else "agy-orch"
    elif selected == "codex":
        base_m, slug_tier = split_codex_fast_slug(sel_model)
        sel_model = resolve_codex_model(base_m) if base_m else sel_model
        sel_service_tier = sel_service_tier or slug_tier or ("fast" if sel_tmpl in ("codex-sol-fast", "codex-quick-fast") else None)
        sel_tmpl = f"{sel_tmpl}-fast" if (sel_service_tier == "fast" and sel_tmpl in ("codex-sol", "codex-quick")) else sel_tmpl
    else:
        sel_service_tier = None

    allowed_providers = mp.get_allowed_providers()
    if allowed_providers and selected and not mp.harness_allowed_by_providers(selected, allowed_providers):
        err_msg = (
            f"Provider for harness '{selected}' (model '{sel_model or ''}') is not in "
            f"task.allowedProviders in omo.jsonc (allowing {', '.join(allowed_providers)}); the task was refused."
        )
        return {
            "ok": False, "policyRefused": True, "error": err_msg, "category": norm_category, "role": eff_role, "requestedHarness": harness,
            "harness": selected, "binPath": None, "resolvedModel": sel_model, "resolvedEffort": sel_effort, "resolvedServiceTier": sel_service_tier,
            "agyClaudeFallbackModel": agy_claude_model, "recommendedTemplate": sel_tmpl,
            "nativeAgyTier": nat_tier, "nativeAgyModel": nat_model,
            "fallbackUsed": fallback_used, "fallbackReason": fallback_reason, "fallbackPolicy": fallback,
            "modelSource": src, "quotaRebalanced": quota_rebalanced, "quotaReason": quota_reason,
        }

    dispatch = None
    if bin_path and norm_category and harness == "auto" and not model and not effort:
        if selected == "agy" and nat_tier:
            agy_cfg = agy_omo_config.load_agy_omo_config()[0]
            pol = hp.extract_session_policy(agy_cfg) if agy_cfg else {"session_mode": "orchestrator", "direct_model": "Gemini Carbon (High)", "reasoning_floor": "standard"}
            floor, exact_on = pol["reasoning_floor"], hp.use_exact_subagent_models(agy_cfg)
            eff_tier = "pro" if (floor == "carbon" and norm_category in hp.CODING_AND_QA_FLOOR_TARGETS) else nat_tier
            p_lbl = pol["direct_model"] if pol["session_mode"] == "direct" else agy_omo_config.defs.extract_orchestrator_pair(agy_cfg)["executor"]
            if not exact_on and ((eff_tier == "inherit" and (hp.model_cognitive_rank(p_lbl) or 0) < 2) or (floor in ("neon", "carbon") and norm_category in hp.CODING_AND_QA_FLOOR_TARGETS and eff_tier in ("flash", "flash_lite"))):
                exact_on = True
            eff_disp = hp.apply_reasoning_floor(sel_model or nat_model or "", norm_category, floor) if (sel_model or nat_model) else None
            disp_mdl = hp.subagent_dispatch_model(eff_disp, eff_tier, exact_on) or eff_tier
            dispatch = f'invoke_subagent(TypeName="{native_agent_name(norm_category)}", Model="{disp_mdl}")'
        elif selected in ("codex", "claude"):
            dispatch = f'omo-native_agents.run(category="{norm_category}")'
    return {
        "ok": bool(bin_path), "localBinaryMissing": not bool(bin_path), "category": norm_category, "role": eff_role, "requestedHarness": harness, "dispatch": dispatch,
        "harness": selected, "binPath": bin_path, "resolvedModel": sel_model, "resolvedEffort": sel_effort, "resolvedServiceTier": sel_service_tier,
        "agyClaudeFallbackModel": agy_claude_model, "recommendedTemplate": sel_tmpl, "nativeAgyTier": nat_tier, "nativeAgyModel": nat_model,
        "fallbackUsed": fallback_used, "fallbackReason": fallback_reason, "fallbackPolicy": fallback, "modelSource": src,
        "quotaRebalanced": quota_rebalanced, "quotaReason": quota_reason,
    }


def routing_table(probe: Optional[Dict[str, ProbeEntry]] = None) -> Dict[str, RouteResult]:
    """Use a single host-readiness snapshot for all categories."""
    if probe is None:
        probe = readiness(probe_harnesses(live_check=False))
    return {cat: resolve_route(category=cat, fallback="cross", probe=probe) for cat in sorted(CATEGORY_ROUTING)}
