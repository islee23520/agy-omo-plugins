#!/usr/bin/env python3
"""OmO 5.1.99 category/role model matching, cross-fallback, and agy 3P Claude routing."""
from __future__ import annotations

import sys
from typing import Dict, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

import omo_config
from agent_routing_data import (  # noqa: F401
    CATEGORY_ROUTING,
    CLAUDE_UNAVAILABLE_PATTERNS,
    READ_ONLY_ROLES,
    ROLE_DEFAULT_ROUTING,
    VALID_FALLBACKS,
    VALID_HARNESSES,
    VALID_ROLES,
    RouteTuple,
)
from harness_probe import find_binary, probe_harnesses, resolve_codex_model
from omo_agent_specs import native_agy_route_for
from omo_harness_catalog import normalize_agent_alias


class ProbeEntry(TypedDict, total=False):
    installed: bool
    usable: bool
    reason: str


class RouteResult(TypedDict, total=False):
    ok: bool
    error: str
    category: Optional[str]
    role: str
    requestedHarness: str
    harness: Optional[str]
    binPath: Optional[str]
    resolvedModel: Optional[str]
    resolvedEffort: Optional[str]
    agyClaudeFallbackModel: Optional[str]
    recommendedTemplate: Optional[str]
    nativeAgyTier: Optional[str]
    nativeAgyModel: Optional[str]
    fallbackUsed: bool
    fallbackReason: Optional[str]
    fallbackPolicy: str


def resolve_agy_claude_model(claude_model: Optional[str], effort: Optional[str] = None) -> Optional[str]:
    """Map Claude tier/model + effort onto Antigravity's 3P Claude quota model slugs."""
    if not claude_model:
        return None
    m = str(claude_model).strip().lower()
    if m.startswith(("claude-opus-5-5-", "claude-sonnet-5-5-")):
        return m
    eff = str(effort or "medium").strip().lower()
    tier_suffix = "low" if eff == "low" else ("high" if eff in ("high", "xhigh", "max") else "medium")
    if "opus" in m:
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
    return "agy", model, effort, "agy-orch", None, None, None, None


def _select_fallback(
    selected: str,
    p_harness: Optional[str],
    f_harness: Optional[str],
    fb_spec: Tuple[Optional[str], Optional[str], Optional[str]],
    req_spec: Tuple[Optional[str], Optional[str], Optional[str]],
    fallback: str,
    probe: Dict[str, ProbeEntry],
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
    elif fallback == "agy" and selected != "agy":
        agy_bin = find_binary("agy")
        if agy_bin:
            return "agy", (agy_claude_model if p_harness == "claude" else model), (None if p_harness == "claude" else effort), None, agy_bin, True, f"{p_harness}-cli-{primary_state} -> agy"
    return selected, None, None, None, None, False, None


def _apply_jsonc_override(harness: str, norm_category: Optional[str], model: Optional[str]) -> Tuple[str, Optional[str]]:
    if model or not norm_category:
        return harness, model
    ov = omo_config.get_category_model_override(norm_category)
    if not ov:
        return harness, model
    slug = ov.split("/", 1)[1] if "/" in ov else ov
    low = ov.lower()
    if harness == "auto":
        if low.startswith(("anthropic/", "claude")):
            return "claude", slug
        if low.startswith(("openai/", "chatgpt", "gpt-")):
            return "codex", slug
        if low.startswith(("google/", "gemini")):
            return "agy", slug
    return harness, slug


def resolve_route(
    category: Optional[str] = None,
    role: str = "implementer",
    harness: str = "auto",
    model: Optional[str] = None,
    effort: Optional[str] = None,
    fallback: str = "cross",
    probe: Optional[Dict[str, ProbeEntry]] = None,
) -> RouteResult:
    """Resolve active harness, model, effort, and fallback reason for a category/role."""
    norm_category = normalize_agent_alias(category) if category else None
    if norm_category and norm_category not in CATEGORY_ROUTING:
        return {"ok": False, "error": f"Unknown category '{category}'. Choose from: {sorted(CATEGORY_ROUTING)}"}
    if harness not in VALID_HARNESSES:
        return {"ok": False, "error": f"Unsupported harness '{harness}'. Choose one of: {sorted(VALID_HARNESSES)}"}
    if role not in VALID_ROLES:
        return {"ok": False, "error": f"Unsupported role '{role}'. Choose one of: {sorted(VALID_ROLES)}"}
    if fallback not in VALID_FALLBACKS:
        return {"ok": False, "error": f"Unsupported fallback '{fallback}'. Choose one of: {sorted(VALID_FALLBACKS)}"}

    eff_req_harness, eff_req_model = _apply_jsonc_override(harness, norm_category, model)
    base = CATEGORY_ROUTING[norm_category] if norm_category else ROLE_DEFAULT_ROUTING[role]
    eff_role = base[6] if norm_category else role
    p_h, p_m, p_e, p_t, f_h, f_m, f_e, f_t = _resolve_requested_pair(eff_req_harness, base, eff_req_model, effort)

    if p_h == "claude":
        agy_claude_model = resolve_agy_claude_model(eff_req_model or p_m, effort or p_e)
    elif f_h == "claude":
        agy_claude_model = resolve_agy_claude_model(f_m, f_e)
    elif eff_req_model and str(eff_req_model).strip().lower().startswith("claude-"):
        agy_claude_model = resolve_agy_claude_model(eff_req_model, effort)
    else:
        agy_claude_model = resolve_agy_claude_model("sonnet", effort or "medium")

    if probe is None:
        probe = probe_harnesses(live_check=False)

    selected: Optional[str] = p_h
    sel_model: Optional[str] = eff_req_model or p_m
    sel_effort: Optional[str] = effort or p_e
    sel_tmpl: Optional[str] = p_t
    fallback_used = False
    fallback_reason: Optional[str] = None
    bin_path = find_binary(selected) if (selected and _is_harness_usable(selected, probe)) else None

    if not bin_path and selected:
        selected, fb_m, fb_e, fb_t, bin_path, fallback_used, fallback_reason = _select_fallback(
            selected, p_h, f_h, (f_m, f_e, f_t), (eff_req_model, effort, agy_claude_model), fallback, probe
        )
        if bin_path:
            sel_model, sel_effort, sel_tmpl = fb_m, fb_e, fb_t

    nat_tier, nat_model = native_agy_route_for(norm_category, eff_role)
    if selected == "agy" and not fallback_used:
        sel_model = eff_req_model or p_m or nat_model
        sel_effort = effort if eff_req_model else None
        sel_tmpl = "agy-carbon" if (sel_model and "carbon" in sel_model) else "agy-orch"
    elif selected == "codex" and sel_model:
        sel_model = resolve_codex_model(sel_model)

    return {
        "ok": bool(bin_path),
        "category": norm_category,
        "role": eff_role,
        "requestedHarness": harness,
        "harness": selected,
        "binPath": bin_path,
        "resolvedModel": sel_model,
        "resolvedEffort": sel_effort,
        "agyClaudeFallbackModel": agy_claude_model,
        "recommendedTemplate": sel_tmpl,
        "nativeAgyTier": nat_tier,
        "nativeAgyModel": nat_model,
        "fallbackUsed": fallback_used,
        "fallbackReason": fallback_reason,
        "fallbackPolicy": fallback,
    }


def routing_table() -> Dict[str, RouteResult]:
    """Build the full OmO 5.1.99 category routing table for the current host."""
    probe = probe_harnesses(live_check=False)
    return {cat: resolve_route(category=cat, fallback="cross", probe=probe) for cat in sorted(CATEGORY_ROUTING)}
