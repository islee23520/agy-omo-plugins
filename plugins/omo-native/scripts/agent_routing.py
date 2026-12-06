#!/usr/bin/env python3
"""OmO 5.1.99 category/role model matching, cross-fallback, and agy 3P Claude quota routing."""
from __future__ import annotations

import sys
from typing import Dict, Final, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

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

READ_ONLY_ROLES: Final[frozenset[str]] = frozenset({"reviewer", "architect", "researcher"})
VALID_ROLES: Final[frozenset[str]] = frozenset({"implementer", "reviewer", "architect", "researcher", "quick"})
VALID_HARNESSES: Final[frozenset[str]] = frozenset({"auto", "codex", "claude", "agy"})
VALID_FALLBACKS: Final[frozenset[str]] = frozenset({"cross", "none", "agy"})

RouteTuple = Tuple[str, str, str, str, str, str, str, str, str]

# OmO 5.1.99 category/agent guide mapped to Codex + Claude with cross-harness fallback.
CATEGORY_ROUTING: Final[dict[str, RouteTuple]] = {
    "ultrabrain": ("codex", "astra", "max", "claude", "opus", "max", "implementer", "codex-astra", "claude-opus"),
    "deep-high": ("codex", "astra", "high", "claude", "opus", "high", "implementer", "codex-astra", "claude-opus"),
    "deep-low": ("codex", "sol", "medium", "claude", "sonnet", "medium", "implementer", "codex-sol", "claude-worker"),
    "gate-reviewer": ("codex", "astra", "high", "claude", "opus", "high", "reviewer", "codex-reviewer", "claude-reviewer"),
    "plan-reviewer": ("codex", "astra", "xhigh", "claude", "opus", "high", "reviewer", "codex-reviewer", "claude-reviewer"),
    "architect": ("claude", "opus", "high", "codex", "astra", "high", "architect", "claude-architect", "codex-astra"),
    "plan-consultant": ("claude", "opus", "high", "codex", "astra", "high", "architect", "claude-architect", "codex-astra"),
    "unspecified-high": ("claude", "opus", "medium", "codex", "sol", "high", "implementer", "claude-opus", "codex-sol"),
    "unspecified-low": ("claude", "sonnet", "medium", "codex", "sol", "medium", "implementer", "claude-worker", "codex-sol"),
    "visual-engineering": ("claude", "opus", "high", "codex", "sol", "medium", "implementer", "claude-opus", "codex-sol"),
    "artistry": ("claude", "opus", "high", "codex", "sol", "medium", "implementer", "claude-opus", "codex-sol"),
    "writing": ("claude", "sonnet", "low", "codex", "sol", "low", "implementer", "claude-worker", "codex-sol"),
    "quick": ("codex", "luna", "low", "claude", "haiku", "medium", "quick", "codex-quick", "claude-quick"),
    "explore": ("codex", "luna", "low", "claude", "haiku", "medium", "researcher", "codex-quick", "claude-quick"),
    "librarian": ("codex", "luna", "low", "claude", "haiku", "medium", "researcher", "codex-quick", "claude-quick"),
    # OmO curated native subagents & memory personas
    "omo-native-code-reviewer": ("claude", "opus", "medium", "codex", "sol", "high", "reviewer", "claude-reviewer", "codex-reviewer"),
    "omo-native-gate-reviewer": ("codex", "astra", "high", "claude", "opus", "high", "reviewer", "codex-reviewer", "claude-reviewer"),
    "omo-native-qa-executor": ("codex", "sol", "medium", "claude", "sonnet", "medium", "implementer", "codex-sol", "claude-worker"),
    "dream": ("claude", "opus", "medium", "codex", "astra", "medium", "implementer", "claude-opus", "codex-astra"),
    "reflection": ("claude", "sonnet", "medium", "codex", "sol", "medium", "implementer", "claude-worker", "codex-sol"),
    "facts": ("codex", "luna", "low", "claude", "haiku", "medium", "implementer", "codex-quick", "claude-quick"),
    "kibitzer": ("codex", "luna", "low", "claude", "haiku", "medium", "researcher", "codex-quick", "claude-quick"),
    "multimodal-looker": ("claude", "sonnet", "medium", "codex", "sol", "medium", "researcher", "claude-worker", "codex-sol"),
}

ROLE_DEFAULT_ROUTING: Final[dict[str, RouteTuple]] = {
    "reviewer": ("codex", "astra", "high", "claude", "opus", "high", "reviewer", "codex-reviewer", "claude-reviewer"),
    "architect": ("claude", "opus", "high", "codex", "astra", "high", "architect", "claude-architect", "codex-astra"),
    "quick": ("codex", "luna", "low", "claude", "haiku", "medium", "quick", "codex-quick", "claude-quick"),
    "researcher": ("codex", "luna", "low", "claude", "haiku", "medium", "researcher", "codex-quick", "claude-quick"),
    "implementer": ("codex", "sol", "medium", "claude", "sonnet", "medium", "implementer", "codex-sol", "claude-worker"),
}

CLAUDE_UNAVAILABLE_PATTERNS: Final[tuple[str, ...]] = (
    "rate limit",
    "rate_limit",
    "hit your limit",
    "usage limit",
    "quota",
    "credit balance",
    "insufficient credits",
    "insufficient balance",
    "insufficient_quota",
    "overloaded",
    "429",
    "529",
    "not logged in",
    "please log in",
    "authentication",
    "unauthorized",
    "invalid api key",
    "expired token",
    "billing",
    "service unavailable",
    "temporarily unavailable",
    "account disabled",
    "account suspended",
)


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
    f_model: Optional[str],
    f_effort: Optional[str],
    f_tmpl: Optional[str],
    model: Optional[str],
    effort: Optional[str],
    agy_claude_model: Optional[str],
    fallback: str,
    probe: Dict[str, ProbeEntry],
) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str], Optional[str], bool, Optional[str]]:
    def usable(name: str) -> Optional[str]:
        return find_binary(name) if _is_harness_usable(name, probe) else None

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
            return (
                "agy",
                agy_claude_model if p_harness == "claude" else model,
                None if p_harness == "claude" else effort,
                None,
                agy_bin,
                True,
                f"{p_harness}-cli-{primary_state} -> agy",
            )
    return selected, None, None, None, None, False, None


def resolve_route(
    category: Optional[str] = None,
    role: str = "implementer",
    harness: str = "auto",
    model: Optional[str] = None,
    effort: Optional[str] = None,
    fallback: str = "cross",
    probe: Optional[Dict[str, ProbeEntry]] = None,
) -> RouteResult:
    """Resolve the active harness, model, effort, and fallback reason for a category/role."""
    norm_category = normalize_agent_alias(category) if category else None
    if norm_category and norm_category not in CATEGORY_ROUTING:
        return {"ok": False, "error": f"Unknown category '{category}'. Choose from: {sorted(CATEGORY_ROUTING)}"}
    if harness not in VALID_HARNESSES:
        return {"ok": False, "error": f"Unsupported harness '{harness}'. Choose one of: {sorted(VALID_HARNESSES)}"}
    if role not in VALID_ROLES:
        return {"ok": False, "error": f"Unsupported role '{role}'. Choose one of: {sorted(VALID_ROLES)}"}
    if fallback not in VALID_FALLBACKS:
        return {"ok": False, "error": f"Unsupported fallback '{fallback}'. Choose one of: {sorted(VALID_FALLBACKS)}"}

    base = CATEGORY_ROUTING[norm_category] if norm_category else ROLE_DEFAULT_ROUTING[role]
    eff_role = base[6] if norm_category else role
    p_h, p_m, p_e, p_t, f_h, f_m, f_e, f_t = _resolve_requested_pair(harness, base, model, effort)

    if p_h == "claude":
        agy_claude_model = resolve_agy_claude_model(model or p_m, effort or p_e)
    elif f_h == "claude":
        agy_claude_model = resolve_agy_claude_model(f_m, f_e)
    elif model and str(model).strip().lower().startswith("claude-"):
        agy_claude_model = resolve_agy_claude_model(model, effort)
    else:
        agy_claude_model = resolve_agy_claude_model("sonnet", effort or "medium")

    if probe is None:
        probe = probe_harnesses(live_check=False)

    selected: Optional[str] = p_h
    sel_model: Optional[str] = model or p_m
    sel_effort: Optional[str] = effort or p_e
    sel_tmpl: Optional[str] = p_t
    fallback_used = False
    fallback_reason: Optional[str] = None
    bin_path = find_binary(selected) if (selected and _is_harness_usable(selected, probe)) else None

    if not bin_path and selected:
        selected, fb_m, fb_e, fb_t, bin_path, fallback_used, fallback_reason = _select_fallback(
            selected, p_h, f_h, f_m, f_e, f_t, model, effort, agy_claude_model, fallback, probe
        )
        if bin_path:
            sel_model, sel_effort, sel_tmpl = fb_m, fb_e, fb_t

    nat_tier, nat_model = native_agy_route_for(norm_category, eff_role)
    if selected == "agy" and not fallback_used:
        sel_model = model or nat_model
        sel_effort = effort if model else None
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
