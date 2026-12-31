#!/usr/bin/env python3
"""Reader, initializer, router helper, and CLI for global `~/.omo/agy-omo.jsonc`."""
from __future__ import annotations

import json
import os
import re
import sys
from typing import Dict, Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config_defaults as defs  # noqa: E402
import omo_config  # noqa: E402
import omo_hybrid_policy as hp  # noqa: E402

DEFAULT_AGY_CONFIG_REL: Final[Tuple[str, str]] = (".omo", "agy-omo.jsonc")
_STRATEGY_RE: Final[re.Pattern[str]] = re.compile(r'("routing_strategy"\s*:\s*")[^"]*(")')


class AgyOmoConfigError(Exception):
    """Raised when `agy-omo.jsonc` configuration arguments or syntax are invalid."""


class AgyTargetSpec(TypedDict):
    models: List[str]; subagent_tier: Optional[str]; min_tier: Optional[str]


def config_path(override: Optional[str] = None) -> str:
    """Resolve `agy-omo.jsonc` path (`override`, `AGY_OMO_CONFIG_PATH`, or `~/.omo/agy-omo.jsonc`)."""
    if override and override.strip():
        return os.path.expanduser(override.strip())
    env_p = os.environ.get("AGY_OMO_CONFIG_PATH", "").strip()
    return os.path.expanduser(env_p) if env_p else os.path.join(omo_config.omo_home(), "agy-omo.jsonc")


def _find_project_config(cwd: Optional[str]) -> Optional[str]:
    if not cwd or not os.path.isdir(cwd):
        return None
    cur, home_real = os.path.abspath(cwd), os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    for _ in range(8):
        if os.path.normcase(os.path.realpath(cur)) == home_real:
            break
        for name in ("agy-omo.jsonc", "agy-omo.json"):
            cand = os.path.join(cur, ".omo", name)
            if os.path.isfile(cand):
                return cand
        parent = os.path.dirname(cur)
        if os.path.exists(os.path.join(cur, ".git")) or parent == cur:
            break
        cur = parent
    return None


def load_agy_omo_config(path: Optional[str] = None, cwd: Optional[str] = None) -> Tuple[omo_config.ConfigMap, Optional[str]]:
    """Load global `~/.omo/agy-omo.jsonc` and optional `.omo/agy-omo.jsonc` overlay."""
    explicit = bool(path and path.strip()) or bool(os.environ.get("AGY_OMO_CONFIG_PATH", "").strip())
    in_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip())
    if in_pytest and not explicit:
        proj_only = _find_project_config(cwd)
        return omo_config._load_single_config(proj_only) if proj_only else ({}, None)
    target = config_path(path)
    alt = os.path.join(omo_config.omo_home(), "agy-omo.json")
    if not explicit and not os.path.isfile(target) and os.path.isfile(alt):
        target = alt
    cfg, warn = omo_config._load_single_config(target)
    if not explicit:
        proj_path = _find_project_config(cwd)
        if proj_path and os.path.normcase(os.path.realpath(proj_path)) != os.path.normcase(os.path.realpath(target)):
            p_cfg, p_warn = omo_config._load_single_config(proj_path)
            if p_cfg:
                cfg = omo_config._deep_merge(cfg, p_cfg)
            if p_warn:
                warn = f"{warn}; {p_warn}" if warn else p_warn
    return cfg, warn


def ensure_default_agy_omo_config(path: Optional[str] = None, force: bool = False) -> Tuple[str, bool]:
    """Create `~/.omo/agy-omo.jsonc` from canonical defaults if missing (or `force=True`)."""
    with __import__("plugin_update_ctl").policy_write_lock(path):
        target = config_path(path)
        if os.path.isfile(target) and not force:
            return target, False
        content = defs.render_default_agy_omo_jsonc()
        json.loads(omo_config.strip_jsonc(content))
        import hook_state  # noqa: PLC0415

        hook_state.atomic_write_text(target, content)
        return target, True


def get_orchestrator_model(profile: Optional[str] = None, path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[str]:
    """Return primary `agy` launch model ID for `profile` (honoring `session_mode: 'direct'`)."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    if profile is None and hp.extract_session_policy(cfg)["session_mode"] == "direct":
        return hp.resolve_launch_model_id(cfg, "gemini-pro-orchestrator")
    prof_name = (profile or str(cfg.get("model_profile") or "daily-heavy")).strip()
    profs = cfg.get("model_profiles")
    entries = omo_config.extract_entry_models(profs.get(prof_name)) if isinstance(profs, dict) else []
    return entries[0]["model"] if entries else None


def get_orchestrator_pair(path: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, str]:
    """Return configured Antigravity 2-phase `{planner, executor}` orchestrator pair."""
    return defs.extract_orchestrator_pair(load_agy_omo_config(path, cwd=cwd)[0])


def get_session_policy(path: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, str]:
    """Return `{session_mode, direct_model, reasoning_floor}` from `agy-omo.jsonc`."""
    return hp.extract_session_policy(load_agy_omo_config(path, cwd=cwd)[0])


def get_raw_routing_strategy(path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[str]:
    """Return raw `routing_strategy` (`auto|omo-hybrid|hc-cross-harness|agy-native-first`)."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    explicit = bool(path and path.strip()) or bool(os.environ.get("AGY_OMO_CONFIG_PATH", "").strip())
    if not cfg and not (((explicit or not os.environ.get("PYTEST_CURRENT_TEST", "").strip()) and os.path.isfile(config_path(path))) or _find_project_config(cwd)):
        return None
    raw = str(cfg.get("routing_strategy") or "auto").strip().lower()
    return raw if raw in defs.VALID_ROUTING_STRATEGIES else "auto"


def get_routing_strategy(path: Optional[str] = None, cwd: Optional[str] = None, hc_available: Optional[bool] = None) -> Optional[str]:
    """Return effective `routing_strategy` (`auto` -> `omo-hybrid` when `hc` is installed)."""
    raw = get_raw_routing_strategy(path, cwd=cwd)
    return None if raw is None else hp.resolve_effective_strategy(raw, hc_available=hc_available)


def get_target_spec(target: str, path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[AgyTargetSpec]:
    """Return normalized `{models, subagent_tier, min_tier}` for an agent or category."""
    cfg, key = load_agy_omo_config(path, cwd=cwd)[0], (target or "").strip().lower()
    if not cfg or not key:
        return None
    for section in ("agents", "categories"):
        block = cfg.get(section)
        if not isinstance(block, dict):
            continue
        for cand in omo_config._AGENT_KEY_ALIASES.get(key, (key,)):
            raw = block.get(cand)
            if isinstance(raw, dict):
                tier, floor = str(raw.get("subagent_tier") or "").strip().lower() or None, str(raw.get("min_tier") or "").strip().lower() or None
                return {"models": [e["model"] for e in omo_config.extract_entry_models(raw)], "subagent_tier": tier if tier in defs.VALID_TIERS else None, "min_tier": floor if floor in defs.VALID_TIERS else None}
    return None


def get_subagent_tier(target: str, fallback: str, path: Optional[str] = None, cwd: Optional[str] = None) -> str:
    """Resolve native `agy` subagent tier (`pro|inherit|flash|flash_lite`) with `fallback`."""
    spec = get_target_spec(target, path=path, cwd=cwd)
    if spec and spec["subagent_tier"]:
        return str(spec["subagent_tier"])
    return fallback


def is_tier_guard_enabled(path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return `task.subagent_tier_guard` flag from `agy-omo.jsonc` (default True)."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    task = cfg.get("task")
    return bool(task["subagent_tier_guard"]) if (isinstance(task, dict) and isinstance(task.get("subagent_tier_guard"), bool)) else True


def get_model_concurrency(path: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, int]:
    """Return non-negative `task.model_concurrency` limits configured in `agy-omo.jsonc`."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    task = cfg.get("task")
    mc = task.get("model_concurrency") if isinstance(task, dict) else None
    return {k: v for k, v in mc.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 0} if isinstance(mc, dict) else {}


def get_codex_service_tier(path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[str]:
    """Return configured `cross_harness.codex_service_tier` (`default|fast|priority|flex`)."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    ch = cfg.get("cross_harness")
    raw = str(ch.get("codex_service_tier") or "").strip().lower() if isinstance(ch, dict) else ""
    return raw if raw in ("default", "fast", "priority", "flex") else None


def get_disabled_harnesses(path: Optional[str] = None, cwd: Optional[str] = None) -> frozenset[str]:
    """Return normalized lowercase harness names disabled under `cross_harness.disabled_harnesses`."""
    import harness_registry as hr

    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    ch = cfg.get("cross_harness")
    raw = ch.get("disabled_harnesses") if isinstance(ch, dict) else None
    return frozenset(str(x).strip().lower() for x in raw if isinstance(x, str) and str(x).strip().lower() in hr.SUPPORTED_DISABLE_HARNESSES) if isinstance(raw, list) else frozenset()


def get_native_agy_route(
    target: Optional[str], fallback_tier: Optional[str], fallback_model: Optional[str],
    path: Optional[str] = None, cwd: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve `(native_tier, native_model)` from `agy-omo.jsonc` with reasoning-floor enforcement."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    floor = hp.extract_session_policy(cfg)["reasoning_floor"] if cfg else "standard"
    if target:
        spec = get_target_spec(target, path=path, cwd=cwd)
        if spec:
            picked = defs.pick_native_agy_model(spec["models"], fallback_model)
            return spec["subagent_tier"] or fallback_tier, (hp.apply_reasoning_floor(picked, target, floor) if picked else picked)
    return fallback_tier, (hp.apply_reasoning_floor(fallback_model, target, floor) if fallback_model else fallback_model)


def resolve_agy_first_override(
    harness: str, norm_category: Optional[str], eff_role: str, model: Optional[str], effort: Optional[str],
    path: Optional[str] = None, cwd: Optional[str] = None, codex_usable: bool = True, hc_available: Optional[bool] = None,
) -> Optional[Tuple[str, str, Optional[str], str, str]]:
    """Resolve primary `agy-omo.jsonc` model under `agy-native-first` or `omo-hybrid`."""
    strat = get_routing_strategy(path, cwd=cwd, hc_available=hc_available)
    if model or strat not in ("agy-native-first", "omo-hybrid"):
        return None
    lookup = norm_category or defs.ROLE_DEFAULT_TARGET.get(eff_role, "deep-low")
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    if strat == "omo-hybrid":
        return hp.resolve_omo_hybrid_target(harness, lookup, eff_role, effort, codex_usable, cfg) if harness in ("auto", "agy", "codex") else None
    if harness not in ("auto", "agy"):
        return None
    spec = get_target_spec(lookup, path=path, cwd=cwd)
    d_tup = defs.DEFAULT_AGENTS.get(lookup) or defs.DEFAULT_CATEGORIES.get(lookup)
    if spec and spec["models"]:
        picked, tier = spec["models"][0], spec["subagent_tier"]
    elif d_tup:
        picked, tier = d_tup[0][0], d_tup[1]
    else:
        return None
    if defs.is_codex_model(picked):
        return defs.resolve_codex_first_override(harness, eff_role, effort, spec["models"] if spec else [picked], tier)
    picked = hp.apply_reasoning_floor(picked, lookup, hp.extract_session_policy(cfg)["reasoning_floor"])
    return "agy", picked, effort, ("agy-carbon" if ("carbon" in picked or tier == "pro") else "agy-orch"), "agy-omo.jsonc"


def format_agy_model_policy_block(cwd: Optional[str] = None, path: Optional[str] = None) -> str:
    """Format `[omo-native agy-model-policy]` summary for SessionStart and hot-reload."""
    import omo_model_policy as mp

    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    if not cfg:
        return ""
    raw_strat = get_raw_routing_strategy(path, cwd=cwd) or "auto"
    eff_strat, pol = hp.resolve_effective_strategy(raw_strat), hp.extract_session_policy(cfg)
    strat_lbl = f"auto->{eff_strat}" if raw_strat == "auto" else eff_strat
    orch, cap = get_orchestrator_model(path=path, cwd=cwd) or "gemini-pro-orchestrator", mp.get_astra_concurrency_cap(cwd=cwd)
    disabled = sorted(get_disabled_harnesses(path, cwd=cwd))
    notes = [f"floor={pol['reasoning_floor']}"] if pol["reasoning_floor"] != "standard" else []
    notes += ([f"disabled_harnesses={','.join(disabled)}"] if disabled else []) + ([f"astra_max_concurrency={cap}"] if cap is not None else [])
    extra = (", " + ", ".join(notes)) if notes else ""
    pair = defs.extract_orchestrator_pair(cfg)
    mode_txt = f"direct=`{pol['direct_model']}` (`{orch}`)" if pol["session_mode"] == "direct" else f"orchestrator=`{orch}` [planner=`{pair['planner']}`, executor=`{pair['executor']}`]"
    return f"\n[omo-native agy-model-policy] `{config_path(path)}` strategy={strat_lbl}, profile={cfg.get('model_profile') or 'daily-heavy'}{extra} ({mode_txt})."


def _set_strategy(strategy: str, path: Optional[str] = None) -> str:
    norm = strategy.strip().lower()
    if norm not in defs.VALID_ROUTING_STRATEGIES:
        raise AgyOmoConfigError(f"Unsupported strategy '{strategy}'. Choose: {defs.VALID_ROUTING_STRATEGIES}")
    with __import__("plugin_update_ctl").policy_write_lock(path):
        target, _ = ensure_default_agy_omo_config(path, force=False)
        with open(target, "r", encoding="utf-8-sig") as fh:
            raw = fh.read()
        updated = _STRATEGY_RE.sub(rf"\g<1>{norm}\g<2>", raw, count=1) if _STRATEGY_RE.search(raw) else re.sub(r"^\{", f'{{\n  "routing_strategy": "{norm}",', raw, count=1)
        json.loads(omo_config.strip_jsonc(updated))
        import hook_state  # noqa: PLC0415

        hook_state.atomic_write_text(target, updated)
    return target


def run_cli(args: List[str]) -> int:
    """Handle `agy-omo config agy [status|init [--force]|strategy <name> [--fleet|--no-fleet]]`."""
    sub = args[0].lower() if args and not args[0].startswith("-") else "status"
    force = "--force" in args
    if sub == "init":
        p, created = ensure_default_agy_omo_config(force=force)
        print(json.dumps({"ok": True, "path": p, "created": created, "strategy": get_routing_strategy(p)}, indent=2))
        return 0
    if sub == "orchestrator":
        print(json.dumps(defs.apply_orchestrator_cli(args[1:], config_path()), indent=2, ensure_ascii=False))
        return 0
    if sub == "strategy" and len(args) >= 2:
        p = _set_strategy(args[1])
        synced: List[Dict[str, object]] = []  # noqa: OBJECT_OK
        if "--no-fleet" not in args and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1":
            import hc_fleet_config, hc_fleet_transport  # noqa: E401
            synced = [{"machine": str(m["name"]), "synced": hc_fleet_config.sync_agy_omo_jsonc_remote(str(m["name"]), p)} for m in hc_fleet_transport.list_machines() if m.get("name") and m.get("state") == "connected"]
        print(json.dumps({"ok": True, "path": p, "strategy": get_routing_strategy(p), "fleet_sync": synced}, indent=2))
        return 0
    import omo_model_policy as mp

    cfg, warn = load_agy_omo_config()
    categories, agents = cfg.get("categories"), cfg.get("agents")
    out = {"ok": warn is None, "path": config_path(), "exists": os.path.isfile(config_path()), "strategy": get_routing_strategy(),
           "sessionPolicy": get_session_policy(), "orchestratorModel": get_orchestrator_model(), "orchestratorPair": get_orchestrator_pair(),
           "astraMaxConcurrency": mp.get_astra_concurrency_cap(), "modelConcurrency": mp.get_model_concurrency_map(), "warning": warn,
           "categories": sorted(categories) if isinstance(categories, dict) else [], "agents": sorted(agents) if isinstance(agents, dict) else []}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if warn is None else 1


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:]))
