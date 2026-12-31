#!/usr/bin/env python3
"""Default Antigravity (`agy`) Model Matching Guide schema and JSONC template (`~/.omo/agy-omo.jsonc`)."""
from __future__ import annotations

import json
import os
from typing import Dict, Final, List, Mapping, Optional, Tuple

from omo_hybrid_policy import VALID_ROUTING_STRATEGIES

VALID_TIERS: Final[frozenset[str]] = frozenset({"flash_lite", "flash", "inherit", "pro"})
TIER_RANK: Final[Dict[str, int]] = {"flash_lite": 0, "flash": 1, "inherit": 2, "pro": 3}

DEFAULT_ORCHESTRATOR_PAIR: Final[Dict[str, str]] = {
    "planner": "Gemini Neon (High)",
    "executor": "Gemini Neon (Medium)",
}

ORCHESTRATOR_PRESETS: Final[Dict[str, Dict[str, str]]] = {
    "neon-guide": {"planner": "Gemini Neon (High)", "executor": "Gemini Helium (High)"},
    "neon-helium-xhigh": {"planner": "Gemini Neon (High)", "executor": "Gemini Helium (XHigh)"},
    "neon-heavy": {"planner": "Gemini Neon (XHigh)", "executor": "Gemini Helium (High)"},
    "omo-guide": {"planner": "Claude Opus 5.5 (High)", "executor": "Gemini Helium (High)"},
    "daily-heavy": {"planner": "Claude Opus 5.5 (High)", "executor": "Gemini Helium (High)"},
    "claude-pure": {"planner": "Claude Opus 5.5 (High)", "executor": "Claude Sonnet 5.5 (High)"},
    "carbon-heavy": {"planner": "Gemini Carbon (High)", "executor": "Gemini Helium (High)"},
    "carbon-neon": {"planner": "Gemini Carbon (High)", "executor": "Gemini Neon (High)"},
    "carbon-neon-xhigh": {"planner": "Gemini Carbon (High)", "executor": "Gemini Neon (XHigh)"},
    "daily-normal": {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"},
    "neon-pure": {"planner": "Gemini Neon (XHigh)", "executor": "Gemini Neon (Medium)"},
}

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
    "gemini-helium-xhigh",
    "gemini-helium-high",
    "gemini-helium-medium",
    "gemini-helium-low",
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

# Maps OmO Model Matching Guide onto live `agy` models — Neon-first orchestrator/workers,
# Carbon reserved strictly for frontier roles & Codex-unavailable fallbacks: (models, subagent_tier, min_tier).
DEFAULT_CATEGORIES: Final[Dict[str, Tuple[Tuple[str, ...], str, str]]] = {
    "ultrabrain": (("gemini-4-carbon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"), "pro", "pro"),
    "deep": (("gemini-4-neon-xhigh", "gemini-4-carbon-high", "gemini-4-neon-high"), "inherit", "inherit"),
    "deep-high": (("gemini-4-carbon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"), "pro", "pro"),
    "deep-low": (("gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-helium-xhigh"), "inherit", "inherit"),
    "architect": (("gemini-4-carbon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"), "pro", "pro"),
    "artistry": (("gemini-4-carbon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"), "pro", "pro"),
    "visual-engineering": (("gemini-4-carbon-high", "gemini-4-carbon-medium", "gemini-4-neon-high"), "pro", "pro"),
    "writing": (("gemini-4-neon-high", "gemini-4-neon-medium", "gemini-4-hydrogen-high"), "inherit", "inherit"),
    "unspecified-high": (("gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-4-carbon-high"), "inherit", "inherit"),
    "unspecified-low": (("gemini-4-neon-high", "gemini-4-neon-medium", "gemini-4-hydrogen-high"), "inherit", "inherit"),
    "quick": (("gemini-4-neon-medium", "gemini-helium-high", "gemini-4-hydrogen-high"), "flash", "flash_lite"),
}

DEFAULT_AGENTS: Final[Dict[str, Tuple[Tuple[str, ...], str, str]]] = {
    "plan-consultant": (("gemini-4-carbon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"), "pro", "pro"),
    "plan-reviewer": (("gemini-4-carbon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"), "pro", "pro"),
    "omo-native-gate-reviewer": (("gemini-4-carbon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"), "pro", "pro"),
    "omo-native-code-reviewer": (("gemini-4-carbon-high", "gemini-4-neon-xhigh", "claude-opus-5-5-high"), "pro", "pro"),
    "omo-native-qa-executor": (("gemini-4-neon-high", "gemini-4-neon-medium", "gemini-helium-high"), "inherit", "inherit"),
    "explore": (("gemini-4-hydrogen-high", "gemini-4-hydrogen-medium"), "flash_lite", "flash_lite"),
    "librarian": (("gemini-helium-high", "gemini-4-hydrogen-high"), "flash", "flash_lite"),
    "multimodal-looker": (("gemini-4-neon-high", "gemini-4-neon-medium", "gemini-4-carbon-medium"), "inherit", "flash"),
    "dream": (("gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-4-carbon-medium"), "inherit", "inherit"),
    "reflection": (("gemini-4-neon-high", "gemini-4-neon-medium", "gemini-4-hydrogen-high"), "flash", "flash"),
    "facts": (("gemini-4-hydrogen-low", "gemini-4-hydrogen-medium"), "flash_lite", "flash_lite"),
    "kibitzer": (("gemini-4-hydrogen-low", "gemini-4-hydrogen-medium"), "flash_lite", "flash_lite"),
    "deep-worker": (("gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-helium-xhigh"), "inherit", "inherit"),
    "quick-worker": (("gemini-4-neon-medium", "gemini-helium-high", "gemini-4-hydrogen-high"), "flash", "flash_lite"),
}


def _block_lines(spec_map: Dict[str, Tuple[Tuple[str, ...], str, str]]) -> str:
    rows = []
    for k, (models, tier, floor) in spec_map.items():
        m_json = json.dumps(list(models), ensure_ascii=False)
        rows.append(f'    {json.dumps(k)}: {{"models": {m_json}, "subagent_tier": {json.dumps(tier)}, "min_tier": {json.dumps(floor)}}}')
    return ",\n".join(rows)


def render_default_agy_omo_jsonc() -> str:
    """Render default `~/.omo/agy-omo.jsonc` aligned to Neon-first OmO Model Matching Guide (unrestricted concurrency)."""
    mc_block = (
        "{}"
        if not DEFAULT_MODEL_CONCURRENCY
        else "{\n" + ",\n".join(f"      {json.dumps(k)}: {v}" for k, v in DEFAULT_MODEL_CONCURRENCY.items()) + "\n    }"
    )
    return (
        "{\n"
        "  // agy-native knobs read by omo-native: \"auto\" enables `omo-hybrid` (`hc` cross-harness + exact\n"
        "  // AGY Carbon/Neon subagents) automatically whenever `hc` is installed, else `agy-native-first`.\n"
        "  // External concurrency is unrestricted by default (performance-first); add explicit positive limits\n"
        "  // under `task.model_concurrency` (or 0 to override an `omo.jsonc` cap) only if desired.\n"
        '  "routing_strategy": "auto",\n'
        '  "session_mode": "direct",\n'
        '  "direct_model": "Gemini Neon (High)",\n'
        '  "reasoning_floor": "neon",\n'
        "  // Plugin-only: `false` keeps every category on its guide model (no quota-driven detours).\n"
        '  "quota_balance": false,\n'
        '  "model_profile": "daily-normal",\n'
        '  "orchestrator": {\n'
        '    "planner": "Gemini Neon (High)",\n'
        '    "executor": "Gemini Neon (Medium)"\n'
        "  },\n"
        '  "model_profiles": {\n'
        '    "daily-normal": {"models": ["gemini-pro-orchestrator-neon", "gemini-4-neon-high", "gemini-4-neon-medium"]},\n'
        '    "daily-heavy": {"models": ["gemini-pro-orchestrator", "gemini-4-carbon-high", "gemini-4-neon-xhigh"]},\n'
        '    "argon": {"models": ["gemini-pro-orchestrator", "gemini-4-carbon-high"]}\n'
        "  },\n"
        '  "task": {\n'
        '    "subagent_tier_guard": true,\n'
        f'    "model_concurrency": {mc_block}\n'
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
        "  },\n"
        '  // Opt-in companion install: set `with_omo: true` (or run `agy-omo omo enable`) to install/update `omo` alongside `install.py` & fleet deploys.\n'
        '  "install": {\n'
        '    "with_omo": false\n'
        "  },\n"
        '  // Always-latest plugin auto-update policy (`agy-omo self-update status|enable|disable|config`).\n'
        '  "auto_update": {\n'
        '    "enabled": true,\n'
        '    "check_interval_sec": 1800,\n'
        '    "fleet_sync": false,\n'
        '    "channel": "main"\n'
        "  }\n"
        "}\n"
    )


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


def extract_orchestrator_pair(cfg: Mapping[str, object]) -> Dict[str, str]:  # noqa: OBJECT_OK
    """Return normalized `{planner, executor}` pair from `agy-omo.jsonc` overlaid on defaults."""
    out = dict(DEFAULT_ORCHESTRATOR_PAIR)
    raw = cfg.get("orchestrator") if isinstance(cfg, Mapping) else None
    if isinstance(raw, Mapping):
        for role in ("planner", "executor"):
            val = raw.get(role)
            if isinstance(val, str) and val.strip():
                out[role] = val.strip()
    return out


def _upsert_jsonc_orchestrator(raw: str, pair: Dict[str, str]) -> str:
    import omo_session_sync as oss

    val_json = f'{{\n    "planner": {json.dumps(pair["planner"])},\n    "executor": {json.dumps(pair["executor"])}\n  }}'
    return oss.upsert_jsonc_key(raw, "orchestrator", val_json)


def apply_orchestrator_cli(
    args: List[str], cfg_path: str, settings_path: Optional[str] = None
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Handle `agy-omo config agy orchestrator [status|<preset>|--planner X --executor Y] [--no-fleet]`."""
    import agy_omo_config
    import full_permissions as fp
    import omo_config

    if not args or args[0].lower() == "status":
        cur_cfg, _ = agy_omo_config.load_agy_omo_config(cfg_path)
        return {"ok": True, "path": cfg_path, "orchestrator": extract_orchestrator_pair(cur_cfg), "presets": ORCHESTRATOR_PRESETS}
    preset_used: Optional[str] = None
    ops: List[Tuple[str, str]] = []
    i = 0
    while i < len(args):
        tok = args[i]
        if tok in ("--no-fleet", "--local-only", "--fleet"):
            i += 1
        elif tok == "--planner" and i + 1 < len(args):
            ops.append(("planner", args[i + 1].strip())); i += 2
        elif tok == "--executor" and i + 1 < len(args):
            ops.append(("executor", args[i + 1].strip())); i += 2
        elif tok.lower() in ORCHESTRATOR_PRESETS:
            preset_used = tok.lower()
            ops.append(("preset", preset_used)); i += 1
        else:
            raise agy_omo_config.AgyOmoConfigError(f"Unknown orchestrator preset/arg '{tok}'. Presets: {sorted(ORCHESTRATOR_PRESETS)}")
    with __import__("plugin_update_ctl").policy_write_lock(cfg_path):
        target, _ = agy_omo_config.ensure_default_agy_omo_config(cfg_path, force=False)
        with open(target, "r", encoding="utf-8-sig") as f:
            raw_txt = f.read()
        pair = extract_orchestrator_pair(agy_omo_config.load_agy_omo_config(target)[0])
        for kind, val in ops:
            if kind == "preset": pair = dict(ORCHESTRATOR_PRESETS[val])
            else: pair[kind] = val
        updated = _upsert_jsonc_orchestrator(raw_txt, pair)
        json.loads(omo_config.strip_jsonc(updated))
        __import__("hook_state").atomic_write_text(target, updated)
        s_path = settings_path or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")
        fp.update_json_file(s_path, lambda o: {**o, "model": o.get("model") or fp.DEFAULT_ORCHESTRATOR_MODEL, "orchestrator": dict(pair)})
    synced: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    if "--no-fleet" not in args and "--local-only" not in args and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1":
        import hc_fleet_config
        import hc_fleet_transport

        for m in hc_fleet_transport.list_machines():
            if m.get("name") and m.get("state") == "connected":
                m_name = str(m["name"])
                hc_fleet_config.merge_agy_configs(m_name, None, local_settings_path=s_path)
                synced.append({"machine": m_name, "synced": hc_fleet_config.sync_agy_omo_jsonc_remote(m_name, target)})
    return {"ok": True, "path": target, "settingsPath": s_path, "preset": preset_used, "orchestrator": pair, "fleet_sync": synced}
