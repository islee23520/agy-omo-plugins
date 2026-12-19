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

DEFAULT_AGY_CONFIG_REL: Final[Tuple[str, str]] = (".omo", "agy-omo.jsonc")
_STRATEGY_RE: Final[re.Pattern[str]] = re.compile(r'("routing_strategy"\s*:\s*")[^"]*(")')


class AgyOmoConfigError(Exception):
    """Raised when `agy-omo.jsonc` configuration arguments or syntax are invalid."""


class AgyTargetSpec(TypedDict):
    models: List[str]
    subagent_tier: Optional[str]
    min_tier: Optional[str]


def config_path(override: Optional[str] = None) -> str:
    """Resolve `agy-omo.jsonc` path (`override`, `AGY_OMO_CONFIG_PATH`, or `~/.omo/agy-omo.jsonc`)."""
    if override and override.strip():
        return os.path.expanduser(override.strip())
    env_p = os.environ.get("AGY_OMO_CONFIG_PATH", "").strip()
    return os.path.expanduser(env_p) if env_p else os.path.join(os.path.expanduser("~"), *DEFAULT_AGY_CONFIG_REL)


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
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not explicit and not cwd:
        return {}, None
    target = config_path(path)
    if not explicit and not os.path.isfile(target):
        alt = os.path.join(os.path.expanduser("~"), ".omo", "agy-omo.json")
        if os.path.isfile(alt):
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
    target = config_path(path)
    if os.path.isfile(target) and not force:
        return target, False
    content = defs.render_default_agy_omo_jsonc()
    json.loads(omo_config.strip_jsonc(content))
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = f"{target}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(content)
    os.replace(tmp, target)
    return target, True


def get_orchestrator_model(profile: Optional[str] = None, path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[str]:
    """Return primary `agy` orchestrator model ID for `profile` (or configured `model_profile`)."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    prof_name = (profile or str(cfg.get("model_profile") or "daily-heavy")).strip()
    profs = cfg.get("model_profiles")
    if isinstance(profs, dict):
        entries = omo_config.extract_entry_models(profs.get(prof_name))
        if entries:
            return entries[0]["model"]
    return None


def get_orchestrator_pair(path: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, str]:
    """Return configured Antigravity 2-phase `{planner, executor}` orchestrator pair."""
    return defs.extract_orchestrator_pair(load_agy_omo_config(path, cwd=cwd)[0])


def get_routing_strategy(path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[str]:
    """Return `routing_strategy` (`hc-cross-harness` | `agy-native-first`), or `None` if unconfigured."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    if not cfg:
        return None
    raw = str(cfg.get("routing_strategy") or "hc-cross-harness").strip().lower()
    return raw if raw in defs.VALID_ROUTING_STRATEGIES else "hc-cross-harness"


def get_target_spec(target: str, path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[AgyTargetSpec]:
    """Return normalized `{models, subagent_tier, min_tier}` for an agent or category."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    key = (target or "").strip().lower()
    if not cfg or not key:
        return None
    keys = omo_config._AGENT_KEY_ALIASES.get(key, (key,))
    for section in ("agents", "categories"):
        block = cfg.get(section)
        if not isinstance(block, dict):
            continue
        for cand in keys:
            raw = block.get(cand)
            if isinstance(raw, dict):
                models = [e["model"] for e in omo_config.extract_entry_models(raw)]
                tier = str(raw.get("subagent_tier") or "").strip().lower() or None
                floor = str(raw.get("min_tier") or "").strip().lower() or None
                return {
                    "models": models,
                    "subagent_tier": tier if tier in defs.VALID_TIERS else None,
                    "min_tier": floor if floor in defs.VALID_TIERS else None,
                }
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
    if isinstance(task, dict) and isinstance(task.get("subagent_tier_guard"), bool):
        return bool(task["subagent_tier_guard"])
    return True


def get_model_concurrency(path: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, int]:
    """Return non-negative `task.model_concurrency` limits configured in `agy-omo.jsonc`."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    task = cfg.get("task")
    mc = task.get("model_concurrency") if isinstance(task, dict) else None
    if not isinstance(mc, dict):
        return {}
    return {k: v for k, v in mc.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 0}


def get_codex_service_tier(path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[str]:
    """Return configured `cross_harness.codex_service_tier` (`default|fast|priority|flex`)."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    ch = cfg.get("cross_harness")
    raw = str(ch.get("codex_service_tier") or "").strip().lower() if isinstance(ch, dict) else ""
    return raw if raw in ("default", "fast", "priority", "flex") else None


def get_disabled_harnesses(path: Optional[str] = None, cwd: Optional[str] = None) -> frozenset[str]:
    """Return normalized lowercase harness names disabled under `cross_harness.disabled_harnesses`."""
    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    ch = cfg.get("cross_harness")
    raw = ch.get("disabled_harnesses") if isinstance(ch, dict) else None
    if not isinstance(raw, list):
        return frozenset()
    return frozenset(str(x).strip().lower() for x in raw if isinstance(x, str) and str(x).strip().lower() in ("claude", "codex", "agy"))


def get_native_agy_route(
    target: Optional[str], fallback_tier: Optional[str], fallback_model: Optional[str],
    path: Optional[str] = None, cwd: Optional[str] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Resolve `(native_tier, native_model)` from `agy-omo.jsonc` with static fallbacks."""
    if target:
        spec = get_target_spec(target, path=path, cwd=cwd)
        if spec:
            return spec["subagent_tier"] or fallback_tier, defs.pick_native_agy_model(spec["models"], fallback_model)
    return fallback_tier, fallback_model


def resolve_agy_first_override(
    harness: str, norm_category: Optional[str], eff_role: str, model: Optional[str], effort: Optional[str],
    path: Optional[str] = None, cwd: Optional[str] = None,
) -> Optional[Tuple[str, str, Optional[str], str, str]]:
    """Resolve primary `agy-omo.jsonc` model under `agy-native-first`, honoring explicit Codex overrides."""
    if model or harness not in ("auto", "agy") or get_routing_strategy(path, cwd=cwd) != "agy-native-first":
        return None
    lookup = norm_category or defs.ROLE_DEFAULT_TARGET.get(eff_role, "deep-low")
    spec = get_target_spec(lookup, path=path, cwd=cwd)
    if not spec or not spec["models"]:
        d_tup = defs.DEFAULT_AGENTS.get(lookup) or defs.DEFAULT_CATEGORIES.get(lookup)
        if not d_tup:
            return None
        picked, tier = d_tup[0][0], d_tup[1]
    else:
        picked, tier = spec["models"][0], spec["subagent_tier"]
    if defs.is_codex_model(picked):
        return defs.resolve_codex_first_override(harness, eff_role, effort, spec["models"] if spec else [picked], tier)
    tmpl = "agy-carbon" if ("carbon" in picked or tier == "pro") else "agy-orch"
    return "agy", picked, effort, tmpl, "agy-omo.jsonc"


def format_agy_model_policy_block(cwd: Optional[str] = None, path: Optional[str] = None) -> str:
    """Format `[omo-native agy-model-policy]` summary for SessionStart."""
    import omo_model_policy as mp

    cfg, _ = load_agy_omo_config(path, cwd=cwd)
    if not cfg:
        return ""
    strat = get_routing_strategy(path, cwd=cwd) or "agy-native-first"
    orch = get_orchestrator_model(path=path, cwd=cwd) or "gemini-pro-orchestrator"
    disabled = sorted(get_disabled_harnesses(path, cwd=cwd))
    dis_note = f", disabled_harnesses={','.join(disabled)}" if disabled else ""
    prof = str(cfg.get("model_profile") or "daily-heavy")
    cap = mp.get_astra_concurrency_cap(cwd=cwd)
    cap_note = f", astra_max_concurrency={cap}" if cap is not None else ""
    pair = defs.extract_orchestrator_pair(cfg)
    return (f"\n[omo-native agy-model-policy] `{config_path(path)}` strategy={strat}, "
            f"profile={prof}{dis_note}{cap_note} (orchestrator=`{orch}` [planner=`{pair['planner']}`, executor=`{pair['executor']}`]).")


def _set_strategy(strategy: str, path: Optional[str] = None) -> str:
    norm = strategy.strip().lower()
    if norm not in defs.VALID_ROUTING_STRATEGIES:
        raise AgyOmoConfigError(f"Unsupported strategy '{strategy}'. Choose: {defs.VALID_ROUTING_STRATEGIES}")
    target, _ = ensure_default_agy_omo_config(path, force=False)
    with open(target, "r", encoding="utf-8-sig") as f:
        raw = f.read()
    updated = _STRATEGY_RE.sub(rf"\g<1>{norm}\g<2>", raw, count=1) if _STRATEGY_RE.search(raw) else re.sub(r"^\{", f'{{\n  "routing_strategy": "{norm}",', raw, count=1)
    json.loads(omo_config.strip_jsonc(updated))
    with open(f"{target}.tmp", "w", encoding="utf-8") as f:
        f.write(updated)
    os.replace(f"{target}.tmp", target)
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
            import hc_fleet_config
            import hc_fleet_transport

            synced = [{"machine": str(m["name"]), "synced": hc_fleet_config.sync_agy_omo_jsonc_remote(str(m["name"]), p)} for m in hc_fleet_transport.list_machines() if m.get("name") and m.get("state") == "connected"]
        print(json.dumps({"ok": True, "path": p, "strategy": get_routing_strategy(p), "fleet_sync": synced}, indent=2))
        return 0
    import omo_model_policy as mp

    cfg, warn = load_agy_omo_config()
    categories, agents = cfg.get("categories"), cfg.get("agents")
    out = {
        "ok": warn is None, "path": config_path(), "exists": os.path.isfile(config_path()),
        "strategy": get_routing_strategy(), "orchestratorModel": get_orchestrator_model(), "orchestratorPair": get_orchestrator_pair(),
        "astraMaxConcurrency": mp.get_astra_concurrency_cap(), "modelConcurrency": mp.get_model_concurrency_map(),
        "warning": warn, "categories": sorted(categories) if isinstance(categories, dict) else [],
        "agents": sorted(agents) if isinstance(agents, dict) else [],
    }
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if warn is None else 1


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:]))
