#!/usr/bin/env python3
"""OmO effective model chains: `omo.jsonc` overrides on top of omo-ai's built-in chains in `omo-task.js`."""
from __future__ import annotations

import os
import re
from typing import Dict, Final, List, NamedTuple, Optional, Tuple

import omo_config
from omo_harness_catalog import omo_ai_root
from omo_js_extract import extract_field_string, extract_js_object, parse_js_string_literal

# Located structurally (minified variable names change between omo-ai releases).
_TABLE_START_RE: Final[re.Pattern[str]] = re.compile(r'=\{(?:"[\w-]+"|[A-Za-z_$][\w$]*):\[\{providers:')
_KEY_RE: Final[re.Pattern[str]] = re.compile(r'\s*,?\s*(?:"([^"]+)"|([A-Za-z_$][\w$]*))\s*:\s*\[')
_MODEL_RE: Final[re.Pattern[str]] = re.compile(
    r'(?:^|[,{])\s*model\s*:\s*(?:"([^"]*)"|([A-Za-z_$][\w$]*)\.([A-Za-z_$][\w$]*))'
)
_PROVIDERS_RE: Final[re.Pattern[str]] = re.compile(r'(?:^|[,{])\s*providers\s*:\s*\[([^\]]*)\]')
_MODEL_TABLE_ANCHOR: Final[str] = 'claudeOpus:"'
_TIER_KEYS: Final[Dict[str, str]] = {"astra": "gptAstra", "sol": "gptSol", "luna": "gptLunaFast"}
_CATEGORY_UPSTREAM_ALIASES: Final[Dict[str, str]] = {"deep-high": "deep", "deep-low": "deep"}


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


_CACHE: Dict[Tuple[str, float], BuiltinModels] = {}


def task_js_path() -> str:
    """Path of the installed omo-ai `omo-task.js` (honors `OMO_AI_ROOT`)."""
    return os.path.join(omo_ai_root(), "plugin", "extensions", "omo-task.js")


def _array_end(src: str, open_idx: int) -> int:
    depth, i, n = 0, open_idx, len(src)
    while i < n:
        ch = src[i]
        if ch in ("'", '"', "`"):
            parsed = parse_js_string_literal(src, i)
            if parsed:
                i = parsed[1]
                continue
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _parse_entry(obj: str, refs: Dict[Tuple[str, str], str]) -> Optional[ChainEntry]:
    m = _MODEL_RE.search(obj)
    if not m:
        return None
    model = m.group(1) if m.group(1) is not None else refs.get((m.group(2), m.group(3)))
    if not model:
        return None
    pm = _PROVIDERS_RE.search(obj)
    providers = tuple(re.findall(r'"([^"]+)"', pm.group(1))) if pm else ()
    variant = extract_field_string(obj, "variant")
    return ChainEntry(model, variant.strip().lower() if variant else None, providers)


def _parse_chain(arr: str, refs: Dict[Tuple[str, str], str]) -> List[ChainEntry]:
    out: List[ChainEntry] = []
    i = arr.find("{")
    while i != -1:
        obj = extract_js_object(arr, i)
        entry = _parse_entry(obj, refs)
        if entry is not None:
            out.append(entry)
        i = arr.find("{", i + max(len(obj), 1))
    return out


def _parse_table(body: str, refs: Dict[Tuple[str, str], str]) -> Dict[str, List[ChainEntry]]:
    chains: Dict[str, List[ChainEntry]] = {}
    pos = 1
    while True:
        m = _KEY_RE.match(body, pos)
        if not m:
            return chains
        end = _array_end(body, m.end() - 1)
        if end == -1:
            return chains
        chains[m.group(1) or m.group(2)] = _parse_chain(body[m.end() - 1 : end + 1], refs)
        pos = end + 1


def parse_builtin_models(src: str) -> BuiltinModels:
    """Extract OmO's model table and category/agent fallback chains from `omo-task.js` source."""
    table: Dict[str, str] = {}
    refs: Dict[Tuple[str, str], str] = {}
    anchor = src.find(_MODEL_TABLE_ANCHOR)
    open_idx = src.rfind("{", 0, anchor) if anchor != -1 else -1
    if open_idx != -1:
        table = dict(re.findall(r'([A-Za-z_$][\w$]*)\s*:\s*"([^"]*)"', extract_js_object(src, open_idx)))
        var_m = re.search(r"([A-Za-z_$][\w$]*)\s*=\s*$", src[max(0, open_idx - 64) : open_idx])
        if var_m:
            refs = {(var_m.group(1), k): v for k, v in table.items()}
    chains: Dict[str, List[ChainEntry]] = {}
    for m in _TABLE_START_RE.finditer(src):
        chains.update(_parse_table(extract_js_object(src, m.start() + 1), refs))
    return BuiltinModels(table, chains)


def builtin_models() -> BuiltinModels:
    """Return the installed omo-ai built-in models, cached by file path and mtime (empty when unreadable)."""
    path = task_js_path()
    try:
        key = (path, os.path.getmtime(path))
        if key not in _CACHE:
            with open(path, encoding="utf-8", errors="ignore") as f:
                parsed = parse_builtin_models(f.read())
            _CACHE.clear()
            _CACHE[key] = parsed
        return _CACHE[key]
    except OSError:
        return BuiltinModels({}, {})


def builtin_chains() -> Dict[str, List[ChainEntry]]:
    """Return omo-ai's built-in `{target: [ChainEntry]}` category and curated-agent chains."""
    return builtin_models().chains


def tier_slug(tier: str) -> Optional[str]:
    """Return OmO's model slug for a Codex tier (`astra` -> `la.gptAstra`), or None when unknown."""
    key = _TIER_KEYS.get(tier)
    return builtin_models().table.get(key) if key else None


def effective_chain(target: str, path: Optional[str] = None, cwd: Optional[str] = None) -> EffectiveChain:
    """Return the chain OmO would use for `target`: `omo.jsonc` entries when set, else the omo-ai built-in."""
    configured = omo_config.get_target_models(target, path, cwd=cwd)
    if configured:
        return EffectiveChain("omo.jsonc", [ChainEntry(e["model"], e["reasoning"], ()) for e in configured])
    key, chains = target.strip().lower(), builtin_chains()
    entries = chains.get(key)
    if entries is None and key in _CATEGORY_UPSTREAM_ALIASES:
        entries = chains.get(_CATEGORY_UPSTREAM_ALIASES[key])
    return EffectiveChain("omo-default", list(entries or []))
