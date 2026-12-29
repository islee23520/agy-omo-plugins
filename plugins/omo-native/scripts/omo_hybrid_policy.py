#!/usr/bin/env python3
"""OmO-philosophy hybrid routing (`omo-hybrid`), Antigravity model catalog, cognitive ranks, and exact subagent pinning."""
from __future__ import annotations

import os
from typing import Dict, Final, Mapping, Optional, Tuple

VALID_ROUTING_STRATEGIES: Final[Tuple[str, ...]] = ("auto", "omo-hybrid", "hc-cross-harness", "agy-native-first")
VALID_SESSION_MODES: Final[Tuple[str, ...]] = ("orchestrator", "direct")
VALID_REASONING_FLOORS: Final[Tuple[str, ...]] = ("standard", "helium", "neon", "carbon")

AGY_DISPLAY_SLUG_PAIRS: Final[Tuple[Tuple[str, str, Tuple[str, ...]], ...]] = (
    ("Gemini Carbon (High)", "gemini-4-carbon-high", ("carbon", "carbon-high")), ("Gemini Carbon (Medium)", "gemini-4-carbon-medium", ("carbon-medium", "carbon-med")), ("Gemini Carbon (Low)", "gemini-4-carbon-low", ("carbon-low",)),
    ("Gemini Neon (XHigh)", "gemini-4-neon-xhigh", ("neon-xhigh", "neon-extra")), ("Gemini Neon (High)", "gemini-4-neon-high", ("neon", "neon-high")), ("Gemini Neon (Medium)", "gemini-4-neon-medium", ("neon-medium", "neon-med")), ("Gemini Neon (Low)", "gemini-4-neon-low", ("neon-low",)),
    ("Gemini Helium (XHigh)", "gemini-helium-xhigh", ("helium-xhigh",)), ("Gemini Helium (High)", "gemini-helium-high", ("helium", "helium-high")), ("Gemini Helium (Medium)", "gemini-helium-medium", ("helium-medium", "helium-med")), ("Gemini Helium (Low)", "gemini-helium-low", ("helium-low",)),
    ("Gemini Hydrogen (XHigh)", "gemini-4-hydrogen-xhigh", ("hydrogen-xhigh",)), ("Gemini Hydrogen (High)", "gemini-4-hydrogen-high", ("hydrogen", "hydrogen-high")), ("Gemini Hydrogen (Medium)", "gemini-4-hydrogen-medium", ("hydrogen-medium", "hydrogen-med")), ("Gemini Hydrogen (Low)", "gemini-4-hydrogen-low", ("hydrogen-low",)),
    ("Orchestrator (Carbon)", "gemini-pro-orchestrator", ("orchestrator-carbon", "orch-carbon")), ("Orchestrator (Neon)", "gemini-pro-orchestrator-neon", ("orchestrator-neon", "orch-neon")),
    ("Claude Opus 5.5 (High)", "claude-opus-5-5-high", ("opus", "opus-high", "claude-opus")), ("Claude Opus 5.5 (Medium)", "claude-opus-5-5-medium", ("opus-medium", "opus-med")), ("Claude Opus 5.5 (Low)", "claude-opus-5-5-low", ("opus-low",)),
    ("Claude Sonnet 5.5 (High)", "claude-sonnet-5-5-high", ("sonnet", "sonnet-high", "claude-sonnet")), ("Claude Sonnet 5.5 (Medium)", "claude-sonnet-5-5-medium", ("sonnet-medium", "sonnet-med")), ("Claude Sonnet 5.5 (Low)", "claude-sonnet-5-5-low", ("sonnet-low",)),
)

AGY_DISPLAY_TO_SLUG: Final[Dict[str, str]] = {lbl: slug for lbl, slug, _ in AGY_DISPLAY_SLUG_PAIRS}
AGY_SLUG_TO_DISPLAY: Final[Dict[str, str]] = {slug: lbl for lbl, slug, _ in AGY_DISPLAY_SLUG_PAIRS}
_DIRECT_ALIAS_MAP: Final[Dict[str, str]] = {
    k: lbl for lbl, slug, als in AGY_DISPLAY_SLUG_PAIRS for k in (lbl.lower(), slug.lower(), *(a.lower() for a in als))
}

INVOKE_SUBAGENT_ENUM_MODELS: Final[frozenset[str]] = frozenset({
    "inherit", "flash_lite", "flash", "pro",
    *(lbl for lbl, slug, _ in AGY_DISPLAY_SLUG_PAIRS if not slug.startswith("claude-")),
})

# category -> (codex_tier_slug, default_effort, role, template)
OMO_HYBRID_CODEX_MAP: Final[Dict[str, Tuple[str, str, str, str]]] = {
    "ultrabrain": ("gpt-6.3-astra", "xhigh", "implementer", "codex-astra"),
    "deep": ("gpt-6.3-astra", "high", "implementer", "codex-astra"),
    "deep-high": ("gpt-6.3-astra", "high", "implementer", "codex-astra"),
    "deep-low": ("gpt-6.2-sol", "high", "implementer", "codex-sol"),
    "deep-worker": ("gpt-6.2-sol", "high", "implementer", "codex-sol"),
    "plan-reviewer": ("gpt-6.3-astra", "xhigh", "reviewer", "codex-reviewer"),
    "gate-reviewer": ("gpt-6.3-astra", "high", "reviewer", "codex-reviewer"),
    "omo-native-gate-reviewer": ("gpt-6.3-astra", "high", "reviewer", "codex-reviewer"),
    "omo-native-code-reviewer": ("gpt-6.3-astra", "high", "reviewer", "codex-reviewer"),
}

CODING_AND_QA_FLOOR_TARGETS: Final[frozenset[str]] = frozenset({
    "ultrabrain", "deep", "deep-high", "deep-low", "deep-worker", "architect", "artistry",
    "visual-engineering", "unspecified-high", "unspecified-low", "plan-consultant", "plan-reviewer",
    "gate-reviewer", "omo-native-gate-reviewer", "omo-native-code-reviewer", "omo-native-qa-executor",
    "qa-executor", "quick", "quick-worker", "writing", "dream",
})

HELIUM_ROLE_OVERRIDES: Final[Dict[str, str]] = {
    "deep-low": "gemini-helium-xhigh", "deep-worker": "gemini-helium-xhigh", "omo-native-qa-executor": "gemini-helium-xhigh", "qa-executor": "gemini-helium-xhigh",
    "unspecified-low": "gemini-helium-high", "writing": "gemini-helium-high", "quick": "gemini-helium-high",
    "quick-worker": "gemini-helium-high", "explore": "gemini-helium-medium", "librarian": "gemini-helium-high", "reflection": "gemini-helium-high",
}

# preset_name -> (session_mode, direct_model, planner, executor, strategy_opt, floor_opt)
_NEON_DIRECT: Final[Tuple[str, str, Optional[str], Optional[str], Optional[str], Optional[str]]] = ("direct", "Gemini Neon (High)", "Gemini Neon (High)", "Gemini Neon (Medium)", "omo-hybrid", "neon")
_NEON_ORCH: Final[Tuple[str, str, Optional[str], Optional[str], Optional[str], Optional[str]]] = ("orchestrator", "Gemini Neon (High)", "Gemini Neon (High)", "Gemini Neon (Medium)", "omo-hybrid", "neon")
_HELIUM_DIRECT: Final[Tuple[str, str, Optional[str], Optional[str], Optional[str], Optional[str]]] = ("direct", "Gemini Neon (High)", "Gemini Neon (High)", "Gemini Helium (XHigh)", "omo-hybrid", "helium")
_HELIUM_ORCH: Final[Tuple[str, str, Optional[str], Optional[str], Optional[str], Optional[str]]] = ("orchestrator", "Gemini Neon (High)", "Gemini Neon (High)", "Gemini Helium (XHigh)", "omo-hybrid", "helium")
_CARBON_MAX: Final[Tuple[str, str, Optional[str], Optional[str], Optional[str], Optional[str]]] = ("direct", "Gemini Carbon (High)", "Gemini Carbon (High)", "Gemini Neon (High)", "omo-hybrid", "neon")
SESSION_BUNDLE_PRESETS: Final[Dict[str, Tuple[str, str, Optional[str], Optional[str], Optional[str], Optional[str]]]] = {
    "omo-neon": _NEON_DIRECT, "omo-philosophy": _NEON_DIRECT, "omo-orch": _NEON_ORCH, "neon-orch": _NEON_ORCH,
    "omo-helium": _HELIUM_DIRECT, "helium-hybrid": _HELIUM_DIRECT, "omo-orch-helium": _HELIUM_ORCH, "neon-helium-orch": _HELIUM_ORCH,
    "carbon-max": _CARBON_MAX, "omo-max": _CARBON_MAX,
    "carbon-direct": ("direct", "Gemini Carbon (High)", None, None, None, None), "carbon-med-direct": ("direct", "Gemini Carbon (Medium)", None, None, None, None),
    "neon-direct": ("direct", "Gemini Neon (High)", None, None, None, None), "neon-high-direct": ("direct", "Gemini Neon (High)", None, None, None, None),
    "neon-xhigh-direct": ("direct", "Gemini Neon (XHigh)", None, None, None, None),
    "carbon-neon": ("orchestrator", "", "Gemini Carbon (High)", "Gemini Neon (High)", None, None),
    "carbon-neon-xhigh": ("orchestrator", "", "Gemini Carbon (High)", "Gemini Neon (XHigh)", None, None),
}


def resolve_direct_model_label(raw: str) -> Optional[str]:
    """Resolve display label, CLI slug, or shorthand alias to canonical Antigravity model display label."""
    return _DIRECT_ALIAS_MAP.get((raw or "").strip().lower())


def display_to_slug(label: Optional[str]) -> Optional[str]:
    """Map an Antigravity display label (or valid slug) to its CLI `--model` slug."""
    if not label or not label.strip():
        return None
    clean = label.strip()
    if clean in AGY_DISPLAY_TO_SLUG:
        return AGY_DISPLAY_TO_SLUG[clean]
    hit = resolve_direct_model_label(clean)
    return AGY_DISPLAY_TO_SLUG.get(hit) if hit else None


def model_cognitive_rank(raw_model: Optional[str]) -> Optional[int]:
    """Map any `invoke_subagent` `Model` enum value, display name, or CLI slug to cognitive rank `0..3`."""
    low = (raw_model or "").strip().lower()
    if not low:
        return None
    if low == "pro" or any(k in low for k in ("carbon", "opus", "fable", "astra", "argon")):
        return 3
    if low == "inherit" or any(k in low for k in ("neon", "sonnet", "orchestrator", "-sol")):
        return 2
    if low == "flash" or any(k in low for k in ("helium", "haiku", "luna")):
        return 1
    if low == "flash_lite" or "hydrogen" in low:
        return 0
    return None


def resolve_effective_strategy(raw_strategy: Optional[str], hc_available: Optional[bool] = None) -> str:
    """Resolve `routing_strategy`: `"auto"` enables `omo-hybrid` whenever `hc` is installed."""
    raw = (raw_strategy or "auto").strip().lower()
    if raw in ("omo-hybrid", "hc-cross-harness", "agy-native-first"):
        return raw
    if os.environ.get("OMO_DISABLE_HC_LANES", "").strip() == "1":
        return "agy-native-first"
    if hc_available is None:
        import harness_probe

        hc_available = bool(harness_probe.find_binary("hc"))
    return "omo-hybrid" if hc_available else "agy-native-first"


def extract_session_policy(cfg: Mapping[str, object]) -> Dict[str, str]:  # noqa: OBJECT_OK
    """Extract `{session_mode, direct_model, reasoning_floor}` from `agy-omo.jsonc`."""
    mode_raw = str(cfg.get("session_mode") or "orchestrator").strip().lower()
    mode = mode_raw if mode_raw in VALID_SESSION_MODES else "orchestrator"
    dm = resolve_direct_model_label(str(cfg.get("direct_model") or "").strip()) or "Gemini Neon (High)"
    fl_raw = str(cfg.get("reasoning_floor") or "").strip().lower()
    default_fl = "neon" if resolve_effective_strategy(str(cfg.get("routing_strategy") or "auto")) == "omo-hybrid" else "standard"
    return {"session_mode": mode, "direct_model": dm, "reasoning_floor": fl_raw if fl_raw in VALID_REASONING_FLOORS else default_fl}


def apply_reasoning_floor(slug: str, target: Optional[str], floor: str) -> str:
    """Upgrade weak slugs when `reasoning_floor` (`helium` | `neon` | `carbon`) is active."""
    key, low = (target or "").strip().lower(), (slug or "").strip().lower()
    if floor == "standard" or key not in CODING_AND_QA_FLOOR_TARGETS:
        return slug
    if floor == "helium":
        return "gemini-helium-high" if "hydrogen" in low else slug
    if floor == "carbon" and not any(k in low for k in ("carbon", "opus")):
        return "gemini-4-carbon-medium" if key in ("quick", "quick-worker", "writing") else "gemini-4-carbon-high"
    if floor in ("neon", "carbon") and ("helium" in low or "hydrogen" in low):
        return "gemini-4-neon-medium" if key in ("quick", "quick-worker") else "gemini-4-neon-high"
    return slug


def use_exact_subagent_models(cfg: Mapping[str, object]) -> bool:  # noqa: OBJECT_OK
    """Return True when `[omo-native dispatch]` should pin exact `invoke_subagent` `Model` display labels."""
    task = cfg.get("task")
    if isinstance(task, Mapping) and isinstance(task.get("exact_subagent_models"), bool):
        return bool(task["exact_subagent_models"])
    return resolve_effective_strategy(str(cfg.get("routing_strategy") or "auto")) == "omo-hybrid" or extract_session_policy(cfg)["reasoning_floor"] != "standard"


def subagent_dispatch_model(slug: Optional[str], nat_tier: Optional[str], exact: bool, floor: Optional[str] = None) -> Optional[str]:
    """Return exact valid `invoke_subagent` enum `Model` label when `exact=True`, else `nat_tier`."""
    if exact and slug:
        import agy_omo_config
        import agy_omo_config_defaults as defs

        req, cand = defs.TIER_RANK.get(nat_tier or "", 0), slug.strip().lower()
        if req == 2 and "helium" in cand and (floor or extract_session_policy(agy_omo_config.load_agy_omo_config()[0])["reasoning_floor"]) == "helium":
            req = 1
        if (model_cognitive_rank(cand) or 0) < req:
            cand = "gemini-4-carbon-high" if req >= 3 else "gemini-4-neon-high"
        disp = AGY_SLUG_TO_DISPLAY.get(cand)
        if disp in INVOKE_SUBAGENT_ENUM_MODELS:
            return disp
    return nat_tier


def resolve_omo_hybrid_target(
    harness: str, lookup: str, eff_role: str, effort: Optional[str], codex_usable: bool, cfg: Mapping[str, object]  # noqa: OBJECT_OK
) -> Optional[Tuple[str, str, Optional[str], str, str]]:
    """Resolve `(harness, model, effort, template, source)` under `routing_strategy == 'omo-hybrid'`."""
    import agy_omo_config_defaults as defs
    import omo_config
    import omo_model_policy as mp

    keys = omo_config._AGENT_KEY_ALIASES.get(lookup, (lookup,))
    raw_entry: Optional[Mapping[str, object]] = None  # noqa: OBJECT_OK
    for sec in ("agents", "categories"):
        blk = cfg.get(sec)
        if isinstance(blk, Mapping):
            raw_entry = next((blk[k] for k in keys if isinstance(blk.get(k), Mapping)), None)
            if raw_entry is not None:
                break
    pin_agy = bool(raw_entry and raw_entry.get("pin_agy") is True)
    models = [e["model"] for e in omo_config.extract_entry_models(raw_entry)] if raw_entry else []
    tier_raw = str(raw_entry.get("subagent_tier") or "").strip().lower() if raw_entry else ""
    tier = tier_raw if tier_raw in defs.VALID_TIERS else None

    if harness in ("auto", "codex") and codex_usable and not pin_agy:
        if models and defs.is_codex_model(models[0]):
            hit = defs.resolve_codex_first_override("auto", eff_role, effort, models, tier)
            if hit and hit[0] == "codex":
                return (*hit[:4], "omo-hybrid")
        if lookup in OMO_HYBRID_CODEX_MAP or harness == "codex":
            cand = mp.resolve_jsonc_candidate(lookup, eff_role)
            if cand and cand["harness"] == "codex" and cand["source"] == "omo.jsonc":
                return "codex", cand["model"], effort or cand["effort"], cand["template"], "omo-hybrid"
            c_slug, c_eff, _, c_tmpl = OMO_HYBRID_CODEX_MAP.get(lookup, ("gpt-6.2-sol", "high", eff_role, "codex-sol"))
            is_ro = eff_role in ("reviewer", "architect", "researcher")
            return "codex", c_slug, effort or c_eff, (("codex-reviewer" if "astra" in c_slug else "codex-sol") if is_ro else c_tmpl), "omo-hybrid"

    if harness == "codex":
        return None
    d_tup = next((defs.DEFAULT_AGENTS[k] for k in keys if k in defs.DEFAULT_AGENTS), None) or defs.DEFAULT_CATEGORIES.get(lookup)
    def_m, floor = (d_tup[0][0] if d_tup else "gemini-4-neon-high"), extract_session_policy(cfg)["reasoning_floor"]
    base_agy = defs.pick_native_agy_model(models, def_m) or "gemini-4-neon-high"
    picked = HELIUM_ROLE_OVERRIDES[lookup] if (floor == "helium" and lookup in HELIUM_ROLE_OVERRIDES and base_agy == def_m) else apply_reasoning_floor(base_agy, lookup, floor)
    min_raw = str(raw_entry.get("min_tier") or "").strip().lower() if raw_entry else ""
    eff_min = (min_raw if min_raw in defs.VALID_TIERS else None) or (d_tup[2] if d_tup else None)
    min_rank = 1 if (floor == "helium" and lookup in HELIUM_ROLE_OVERRIDES and eff_min == "inherit") else (defs.TIER_RANK[eff_min] if eff_min else 0)
    if eff_min and (model_cognitive_rank(picked) or 0) < min_rank:
        picked = "gemini-4-carbon-high" if min_rank >= 3 else "gemini-4-neon-high"
    eff_tier = tier or (d_tup[1] if d_tup else "inherit")
    return "agy", picked, effort, ("agy-carbon" if ("carbon" in picked or eff_tier == "pro") else "agy-orch"), "omo-hybrid"


def resolve_settings_model_label(cfg: Mapping[str, object], existing_model: Optional[str] = None) -> str:  # noqa: OBJECT_OK
    """Resolve `settings.json['model']` label honoring `session_mode: 'direct'` vs `'orchestrator'`."""
    pol = extract_session_policy(cfg)
    if pol["session_mode"] == "direct":
        return pol["direct_model"]
    return existing_model.strip() if (existing_model and existing_model.strip().startswith("Orchestrator")) else "Orchestrator (Neon)"


def resolve_launch_model_id(cfg: Mapping[str, object], fallback_orch_id: Optional[str]) -> str:  # noqa: OBJECT_OK
    """Resolve CLI `--model` slug for `agy-omo` startup and remote `.dori/config.json` `defaultModel`."""
    pol = extract_session_policy(cfg)
    if pol["session_mode"] == "direct":
        slug = display_to_slug(pol["direct_model"])
        if slug:
            return slug
    return fallback_orch_id or "gemini-pro-orchestrator-neon"


_HARNESS_ROLE_ALIASES: Final[Dict[str, Tuple[str, str]]] = {
    "claude-reviewer": ("claude", "gate-reviewer"), "claude_reviewer": ("claude", "gate-reviewer"),
    "claude-architect": ("claude", "architect"), "claude-fable": ("claude", "architect"),
    "claude-worker": ("claude", "deep-low"), "claude-opus": ("claude", "unspecified-high"), "claude-quick": ("claude", "quick"),
    "codex-reviewer": ("codex", "gate-reviewer"), "codex_reviewer": ("codex", "gate-reviewer"),
    "codex-worker": ("codex", "deep-low"), "codex-sol": ("codex", "deep-low"), "codex-sol-fast": ("codex", "deep-low"),
    "codex-astra": ("codex", "deep-high"), "codex-quick": ("codex", "quick"), "codex-quick-fast": ("codex", "quick"),
}
_FRONTIER_WORKFLOW_CATS: Final[frozenset[str]] = frozenset({
    "gate-reviewer", "plan-reviewer", "omo-native-gate-reviewer", "omo-native-code-reviewer",
    "architect", "plan-consultant", "ultrabrain", "deep-high",
    "visual-engineering", "artistry",
})
_DISCOVERY_WORKFLOW_CATS: Final[frozenset[str]] = frozenset({"explore", "librarian", "facts", "kibitzer"})


def resolve_active_session_model(
    cfg: Optional[Mapping[str, object]] = None, settings_path: Optional[str] = None  # noqa: OBJECT_OK
) -> Tuple[str, str]:
    """Resolve `(display_label, cli_slug)` of the user's live active Antigravity model."""
    import json

    env_m = os.environ.get("AGY_MODEL", "").strip()
    if env_m:
        lbl = resolve_direct_model_label(env_m)
        if lbl in AGY_DISPLAY_TO_SLUG:
            return lbl, AGY_DISPLAY_TO_SLUG[lbl]
    spath = os.path.expanduser(settings_path) if settings_path else os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")
    if (bool(settings_path) or not os.environ.get("PYTEST_CURRENT_TEST", "").strip()) and os.path.isfile(spath):
        try:
            with open(spath, "r", encoding="utf-8-sig", errors="replace") as f:
                raw_m = str((json.load(f) or {}).get("model") or "").strip()
        except (OSError, ValueError, AttributeError):
            raw_m = ""
        lbl = resolve_direct_model_label(raw_m) if raw_m else None
        if lbl in AGY_DISPLAY_TO_SLUG:
            return lbl, AGY_DISPLAY_TO_SLUG[lbl]
    eff_cfg = cfg or {}
    pol = extract_session_policy(eff_cfg)
    if pol["session_mode"] == "direct":
        return pol["direct_model"], AGY_DISPLAY_TO_SLUG.get(pol["direct_model"], "gemini-4-neon-high")
    profs, prof_key = eff_cfg.get("model_profiles"), str(eff_cfg.get("model_profile") or "daily-normal").strip()
    p_mods = (profs.get(prof_key) or {}).get("models") if (isinstance(profs, Mapping) and isinstance(profs.get(prof_key), Mapping)) else None
    p_slug = str(p_mods[0]).strip().lower() if (isinstance(p_mods, list) and p_mods and isinstance(p_mods[0], str)) else ""
    lbl = AGY_SLUG_TO_DISPLAY.get(p_slug) or "Orchestrator (Neon)"
    return lbl, AGY_DISPLAY_TO_SLUG.get(lbl, p_slug or "gemini-pro-orchestrator-neon")


def normalize_workflow_category(raw_category: str) -> str:
    """Map explicit harness-pinned aliases (e.g. `claude-reviewer`) onto canonical role categories."""
    hit = _HARNESS_ROLE_ALIASES.get((raw_category or "").strip().lower())
    return hit[1] if hit else (raw_category or "").strip()


def optimize_workflow_model(
    category: str, route_model: Optional[str], nat_tier: Optional[str], active_label: str, floor: str = "standard"
) -> str:
    """Select the optimal valid `invoke_subagent`/`swarm` model anchored to the user's active model."""
    import agy_omo_config_defaults as defs

    cat, raw_r = (category or "").strip().lower(), model_cognitive_rank(active_label)
    a_rank = 2 if raw_r is None else raw_r
    t_min = defs.TIER_RANK.get((nat_tier or "").strip().lower(), 0)
    if floor == "helium" and t_min == 2 and cat in HELIUM_ROLE_OVERRIDES:
        t_min = 1
    f_min = (3 if floor == "carbon" else (2 if floor == "neon" else (1 if floor == "helium" else 0))) if cat in CODING_AND_QA_FLOOR_TARGETS else 0
    req_rank = max(3 if cat in _FRONTIER_WORKFLOW_CATS else (0 if cat in _DISCOVERY_WORKFLOW_CATS else (1 if floor == "helium" else 2)), t_min, f_min)
    if floor == "helium" and cat in _DISCOVERY_WORKFLOW_CATS and cat in HELIUM_ROLE_OVERRIDES:
        return AGY_SLUG_TO_DISPLAY[HELIUM_ROLE_OVERRIDES[cat]]
    if req_rank == 0:
        return "Gemini Hydrogen (Low)" if cat in ("explore", "facts", "kibitzer") else "Gemini Hydrogen (High)"
    if active_label in INVOKE_SUBAGENT_ENUM_MODELS and not active_label.startswith("Orchestrator") and a_rank >= req_rank:
        return active_label
    default_slug = "gemini-4-carbon-high" if req_rank >= 3 else ("gemini-4-neon-high" if req_rank >= 2 else "gemini-helium-high")
    cand = AGY_SLUG_TO_DISPLAY.get(apply_reasoning_floor(route_model or default_slug, cat, floor))
    return cand if (cand in INVOKE_SUBAGENT_ENUM_MODELS and (model_cognitive_rank(cand) or 0) >= req_rank) else AGY_SLUG_TO_DISPLAY[default_slug]
