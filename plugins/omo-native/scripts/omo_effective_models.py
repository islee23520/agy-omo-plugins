#!/usr/bin/env python3
"""Effective model chains layered under OD-3 precedence over tracked MIT `default_model_chains.json`."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final, List, NamedTuple, Optional, Tuple

_SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import omo_config  # noqa: E402

_TIER_ALIASES: Final[Dict[str, str]] = {"gptastra": "astra", "gptsol": "sol", "gptlunafast": "luna"}
_CATEGORY_UPSTREAM_ALIASES: Final[Dict[str, str]] = {"deep-high": "deep", "deep-low": "deep"}
_INITIAL_HOME: Final[str] = os.path.normcase(os.path.realpath(os.path.expanduser("~")))


class ChainEntry(NamedTuple):
    model: str
    reasoning: Optional[str]
    providers: Tuple[str, ...]


class BuiltinModels(NamedTuple):
    table: Dict[str, str]
    chains: Dict[str, List[ChainEntry]]


class EffectiveChain(NamedTuple):
    source: str
    entries: List[ChainEntry]


_CACHE: Dict[Tuple[str, int, int], BuiltinModels] = {}


def default_chains_path() -> str:
    """Path of the tracked MIT `default_model_chains.json` manifest."""
    return os.path.join(_SCRIPT_DIR, "default_model_chains.json")


def _parse_entry(item: object) -> Optional[ChainEntry]:  # noqa: OBJECT_OK
    if not isinstance(item, dict):
        return None
    raw_model = item.get("model")
    if not isinstance(raw_model, str) or not raw_model.strip():
        return None
    raw_reasoning = item.get("reasoning") if item.get("reasoning") is not None else item.get("variant")
    reasoning = raw_reasoning.strip().lower() if isinstance(raw_reasoning, str) and raw_reasoning.strip() else None
    raw_providers = item.get("providers")
    providers = (
        tuple(p.strip() for p in raw_providers if isinstance(p, str) and p.strip())
        if isinstance(raw_providers, list)
        else ()
    )
    return ChainEntry(raw_model.strip(), reasoning, providers)


def parse_builtin_models(src: str) -> BuiltinModels:
    """Parse tracked `default_model_chains.json` text into tier slugs and category/agent chains."""
    try:
        data = json.loads(src)
    except (ValueError, TypeError):
        return BuiltinModels({}, {})
    if not isinstance(data, dict):
        return BuiltinModels({}, {})
    raw_tiers = data.get("tiers")
    table: Dict[str, str] = (
        {k.strip(): v.strip() for k, v in raw_tiers.items() if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip()}
        if isinstance(raw_tiers, dict)
        else {}
    )
    raw_chains = data.get("chains")
    chains: Dict[str, List[ChainEntry]] = {}
    if isinstance(raw_chains, dict):
        for raw_key, raw_list in raw_chains.items():
            if not isinstance(raw_key, str) or not raw_key.strip() or not isinstance(raw_list, list):
                continue
            parsed = [e for item in raw_list for e in (_parse_entry(item),) if e is not None]
            chains[raw_key.strip().lower()] = parsed
    return BuiltinModels(table, chains)


def builtin_models() -> BuiltinModels:
    """Return tracked MIT default models, cached by file path, mtime_ns, and size (empty when unreadable)."""
    path = default_chains_path()
    try:
        st = os.stat(path)
        key = (path, st.st_mtime_ns, st.st_size)
        if key not in _CACHE:
            with open(path, encoding="utf-8") as f:
                parsed = parse_builtin_models(f.read())
            _CACHE.clear()
            _CACHE[key] = parsed
        return _CACHE[key]
    except OSError:
        return BuiltinModels({}, {})


def builtin_chains() -> Dict[str, List[ChainEntry]]:
    """Return tracked MIT default `{target: [ChainEntry]}` category and curated-agent chains."""
    return builtin_models().chains


def tier_slug(tier: str) -> Optional[str]:
    """Return the default model slug for a logical tier (`astra`, `sol`, `luna`, etc.), or None."""
    raw = (tier or "").strip()
    if not raw:
        return None
    table = builtin_models().table
    if raw in table:
        return table[raw]
    low = raw.lower()
    mapped = _TIER_ALIASES.get(low, low)
    if mapped in table:
        return table[mapped]
    for k, v in table.items():
        if k.lower() == mapped:
            return v
    return None


def _source_label(file_path: str) -> str:
    return "agy-omo.jsonc" if os.path.basename(file_path).lower().startswith("agy-omo") else "omo.jsonc"


def _extract_target_from_cfg(cfg: omo_config.ConfigMap, key: str) -> List[ChainEntry]:
    keys = omo_config._AGENT_KEY_ALIASES.get(key, (key,))
    for section in ("agents", "categories"):
        block = cfg.get(section)
        if isinstance(block, dict):
            for cand in keys:
                found = omo_config.extract_entry_models(block.get(cand))
                if found:
                    return [ChainEntry(e["model"], e["reasoning"], ()) for e in found]
    return []


def _find_project_file(cwd: Optional[str], names: Tuple[str, ...]) -> Optional[str]:
    if not cwd or not os.path.isdir(cwd):
        return None
    cur = os.path.abspath(cwd)
    home_real = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    for _ in range(8):
        if os.path.normcase(os.path.realpath(cur)) == home_real:
            break
        for name in names:
            cand = os.path.join(cur, ".omo", name)
            if os.path.isfile(cand):
                return cand
        parent = os.path.dirname(cur)
        if os.path.exists(os.path.join(cur, ".git")) or parent == cur:
            break
        cur = parent
    return None


def _global_agy_path() -> Optional[str]:
    env_p = os.environ.get("AGY_OMO_CONFIG_PATH", "").strip()
    if env_p:
        return os.path.expanduser(env_p)
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        cur_home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
        if not os.environ.get("OMO_HOME", "").strip() and cur_home == _INITIAL_HOME:
            return None
    base = omo_config.omo_home()
    for name in ("agy-omo.jsonc", "agy-omo.json"):
        cand = os.path.join(base, name)
        if os.path.isfile(cand):
            return cand
    return None


def _global_omo_path() -> Optional[str]:
    env_p = os.environ.get("OMO_CONFIG_PATH", "").strip()
    if env_p:
        return os.path.expanduser(env_p)
    base = omo_config.omo_home()
    for name in ("omo.jsonc", "omo.json"):
        cand = os.path.join(base, name)
        if os.path.isfile(cand):
            return cand
    return None


def _lookup_layer(file_path: Optional[str], key: str, source: str, *, explicit: bool = False) -> Optional[EffectiveChain]:
    if not file_path:
        return None
    cfg, _ = omo_config._load_single_config(file_path)
    if (
        not explicit
        and source == "agy-omo.jsonc"
        and isinstance(cfg, dict)
        and str(cfg.get("routing_strategy") or "").strip().lower() == "hc-cross-harness"
    ):
        return None
    entries = _extract_target_from_cfg(cfg, key) if cfg else []
    return EffectiveChain(source, entries) if entries else None


def effective_chain(target: str, path: Optional[str] = None, cwd: Optional[str] = None) -> EffectiveChain:
    """Resolve effective model chain under OD-3 precedence:
    explicit path > project `.omo/agy-omo.jsonc` > project `.omo/omo.jsonc`
    > global `agy-omo.jsonc` > read-only `omo.jsonc` > tracked `default_model_chains.json`.
    """
    key = target.strip().lower()
    if not key:
        return EffectiveChain("omo-default", [])
    if path and path.strip():
        expanded = os.path.expanduser(path.strip())
        hit = _lookup_layer(expanded, key, _source_label(expanded), explicit=True)
        if hit is not None:
            return hit
    else:
        layers: Tuple[Tuple[Optional[str], str], ...] = (
            (_find_project_file(cwd, ("agy-omo.jsonc", "agy-omo.json")), "agy-omo.jsonc"),
            (_find_project_file(cwd, ("omo.jsonc", "omo.json")), "omo.jsonc"),
            (_global_agy_path(), "agy-omo.jsonc"),
            (_global_omo_path(), "omo.jsonc"),
        )
        for cand_path, source in layers:
            hit = _lookup_layer(cand_path, key, source)
            if hit is not None:
                return hit
    chains = builtin_chains()
    entries = chains.get(key)
    if entries is None:
        for alias in omo_config._AGENT_KEY_ALIASES.get(key, ()):
            if alias in chains:
                entries = chains[alias]
                break
    if entries is None and key in _CATEGORY_UPSTREAM_ALIASES:
        entries = chains.get(_CATEGORY_UPSTREAM_ALIASES[key])
    return EffectiveChain("omo-default", list(entries or []))
