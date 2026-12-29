#!/usr/bin/env python3
"""Minimal Python 3.8 stdlib OD-3 config reader (`agy-omo.jsonc` + read-only `omo.jsonc`)."""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from typing import Dict, Final, List, Optional, Set, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from omo_paths import omo_home  # noqa: E402

DEFAULT_CONFIG_REL: Final[Tuple[str, str]] = (".omo", "omo.jsonc")
_AGENT_KEY_ALIASES: Final[Dict[str, Tuple[str, ...]]] = {
    "gate-reviewer": ("omo-native-gate-reviewer", "gate-reviewer", "omo-senpi-gate-reviewer"),
    "omo-native-gate-reviewer": ("omo-native-gate-reviewer", "gate-reviewer", "omo-senpi-gate-reviewer"),
    "omo-senpi-gate-reviewer": ("omo-native-gate-reviewer", "gate-reviewer", "omo-senpi-gate-reviewer"),
    "omo-native-code-reviewer": ("omo-native-code-reviewer", "omo-senpi-code-reviewer"),
    "omo-senpi-code-reviewer": ("omo-native-code-reviewer", "omo-senpi-code-reviewer"),
    "qa-executor": ("omo-native-qa-executor", "qa-executor", "omo-senpi-qa-executor"),
    "omo-native-qa-executor": ("omo-native-qa-executor", "qa-executor", "omo-senpi-qa-executor"),
    "omo-senpi-qa-executor": ("omo-native-qa-executor", "qa-executor", "omo-senpi-qa-executor"),
}


class ModelEntry(TypedDict):
    model: str
    reasoning: Optional[str]


ConfigMap = Dict[str, object]  # noqa: OBJECT_OK


def config_path(override: Optional[str] = None) -> str:
    """Resolve active `omo.jsonc` file path (`OMO_CONFIG_PATH` or `~/.omo/omo.jsonc`)."""
    if override and override.strip():
        return os.path.expanduser(override.strip())
    env_p = os.environ.get("OMO_CONFIG_PATH", "").strip()
    return os.path.expanduser(env_p) if env_p else os.path.join(omo_home(), "omo.jsonc")


_JSONC_COMMENT_RE: Final[re.Pattern[str]] = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?(?:\*/|$)')
_JSONC_COMMA_RE: Final[re.Pattern[str]] = re.compile(r'"(?:\\.|[^"\\])*"|(,\s*(?=[}\]]))')


def strip_jsonc(raw: str) -> str:
    """Strip `//` line comments, `/* */` block comments, and trailing commas safely."""
    no_comments = _JSONC_COMMENT_RE.sub(lambda m: m.group(0) if m.group(0).startswith('"') else "", raw)
    return _JSONC_COMMA_RE.sub(lambda m: "" if m.group(1) else m.group(0), no_comments)


def _find_project_file(cwd: Optional[str], names: Tuple[str, ...]) -> Optional[str]:
    if not cwd or not os.path.isdir(cwd):
        return None
    cur = os.path.abspath(cwd)
    home_real = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    omo_real = os.path.normcase(os.path.realpath(omo_home()))
    for _ in range(8):
        if os.path.normcase(os.path.realpath(cur)) == home_real:
            break
        dot_omo = os.path.join(cur, ".omo")
        if os.path.normcase(os.path.realpath(dot_omo)) != omo_real:
            for name in names:
                cand = os.path.join(dot_omo, name)
                if os.path.isfile(cand):
                    return cand
        parent = os.path.dirname(cur)
        if os.path.exists(os.path.join(cur, ".git")) or parent == cur:
            break
        cur = parent
    return None


def _find_project_config(cwd: Optional[str]) -> Optional[str]:
    return _find_project_file(cwd, ("omo.jsonc", "omo.json"))


def _resolve_global_file(primary: str, alt: str, env_key: Optional[str] = None) -> str:
    if env_key:
        env_p = os.environ.get(env_key, "").strip()
        if env_p:
            return os.path.expanduser(env_p)
    base = omo_home()
    p1 = os.path.join(base, primary)
    if os.path.isfile(p1):
        return p1
    p2 = os.path.join(base, alt)
    return p2 if os.path.isfile(p2) else p1


def _deep_merge(base: ConfigMap, over: ConfigMap) -> ConfigMap:
    merged: ConfigMap = dict(base)
    for k, v in over.items():
        prev = merged.get(k)
        merged[k] = _deep_merge(prev, v) if (isinstance(v, dict) and isinstance(prev, dict)) else v
    return merged


_SINGLE_CONFIG_CACHE: Dict[str, Tuple[int, int, int, int, int, str]] = {}
_MAX_CONFIG_CACHE: Final[int] = 32


def _cache_put(key: str, stamp: Tuple[int, int, int, int, int], cleaned: str) -> None:
    if len(_SINGLE_CONFIG_CACHE) >= _MAX_CONFIG_CACHE:
        _SINGLE_CONFIG_CACHE.clear()
    _SINGLE_CONFIG_CACHE[key] = (*stamp, cleaned)


def _load_single_config(target: str) -> Tuple[ConfigMap, Optional[str]]:
    try:
        st = os.stat(target)
        if not stat.S_ISREG(st.st_mode):
            return {}, None
        cache_key = os.path.normcase(os.path.realpath(target))
    except (OSError, ValueError):
        return {}, None
    stamp = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    cached = _SINGLE_CONFIG_CACHE.get(cache_key)
    try:
        if cached is not None and cached[:5] == stamp:
            parsed = json.loads(cached[5]) if cached[5] else {}
        else:
            with open(target, "r", encoding="utf-8-sig") as f:
                fst = os.fstat(f.fileno())
                raw = f.read()
            same_file = (fst.st_dev, fst.st_ino) == (st.st_dev, st.st_ino)
            fstamp = (fst.st_dev, fst.st_ino, fst.st_mtime_ns, fst.st_ctime_ns, fst.st_size)
            if not raw.strip():
                if same_file:
                    _cache_put(cache_key, fstamp, "")
                return {}, None
            cleaned = ""
            if "//" not in raw and "/*" not in raw:
                try:
                    parsed, cleaned = json.loads(raw), raw
                except json.JSONDecodeError:
                    cleaned = ""
            if not cleaned:
                cleaned = strip_jsonc(raw)
                parsed = json.loads(cleaned)
            if same_file:
                _cache_put(cache_key, fstamp, cleaned)
        return (parsed, None) if isinstance(parsed, dict) else ({}, f"Invalid JSON root in {target}")
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"omo_config warning ({target}): {exc}\n")
        return {}, f"{target}: {exc}"


def load_omo_config(path: Optional[str] = None, cwd: Optional[str] = None) -> Tuple[ConfigMap, Optional[str]]:
    """Load unified OD-3 config (`explicit > project agy-omo > project omo > global agy-omo > global omo`)."""
    explicit = bool(path and path.strip()) or bool(os.environ.get("OMO_CONFIG_PATH", "").strip())
    if explicit:
        return _load_single_config(config_path(path))
    layers: List[Optional[str]] = [
        _resolve_global_file("omo.jsonc", "omo.json"),
        _resolve_global_file("agy-omo.jsonc", "agy-omo.json", env_key="AGY_OMO_CONFIG_PATH"),
        _find_project_file(cwd, ("omo.jsonc", "omo.json")),
        _find_project_file(cwd, ("agy-omo.jsonc", "agy-omo.json")),
    ]
    cfg: ConfigMap = {}
    warns: List[str] = []
    seen: Set[str] = set()
    for target in layers:
        if not target:
            continue
        try:
            key = os.path.normcase(os.path.realpath(target))
        except (OSError, ValueError):
            key = target
        if key in seen:
            continue
        seen.add(key)
        part, warn = _load_single_config(target)
        if part:
            cfg = _deep_merge(cfg, part)
        if warn:
            warns.append(warn)
    return cfg, ("; ".join(warns) if warns else None)


def _parse_model_item(item: object) -> Optional[ModelEntry]:  # noqa: OBJECT_OK
    if isinstance(item, str):
        raw = item.strip()
        if not raw:
            return None
        head, _, tail = raw.rpartition(":")
        if head.strip() and tail.strip().lower() in ("off", "low", "medium", "high", "xhigh", "max"):
            return {"model": head.strip(), "reasoning": tail.strip().lower()}
        return {"model": raw, "reasoning": None}
    if isinstance(item, dict) and isinstance(item.get("model"), str) and item["model"].strip():
        r = item.get("reasoning") or item.get("reasoning_effort") or item.get("variant")
        return {"model": item["model"].strip(), "reasoning": r.strip().lower() if isinstance(r, str) and r.strip() else None}
    return None


def extract_entry_models(entry: object) -> List[ModelEntry]:  # noqa: OBJECT_OK
    """Extract ordered `{model, reasoning}` entries from an `omo.jsonc` category/agent block."""
    if not isinstance(entry, dict):
        return []
    models = entry.get("models")
    out = [p for item in (models if isinstance(models, list) else []) for p in (_parse_model_item(item),) if p is not None]
    if not out:
        single = _parse_model_item(entry)
        return [single] if single is not None else []
    return out


def get_target_models(target: str, path: Optional[str] = None, cwd: Optional[str] = None) -> List[ModelEntry]:
    """Return ordered `{model, reasoning}` entries for an agent or category from `omo.jsonc`."""
    key = target.strip().lower()
    if not key:
        return []
    cfg, _ = load_omo_config(path, cwd=cwd)
    keys = _AGENT_KEY_ALIASES.get(key, (key,))
    for section in ("agents", "categories"):
        block = cfg.get(section)
        if isinstance(block, dict):
            for candidate in keys:
                found = extract_entry_models(block.get(candidate))
                if found:
                    return found
    return []


def get_category_model_override(category: str, path: Optional[str] = None) -> Optional[str]:
    """Return primary configured model for `category` (`models[0].model` or legacy `model`)."""
    entries = get_target_models(category, path)
    return entries[0]["model"] if entries else None


def get_include_co_authored_by(path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return `git_master.include_co_authored_by` boolean (default `False`)."""
    gm = load_omo_config(path, cwd=cwd)[0].get("git_master")
    return bool(gm["include_co_authored_by"]) if isinstance(gm, dict) and isinstance(gm.get("include_co_authored_by"), bool) else False


def get_disabled_hooks(path: Optional[str] = None, cwd: Optional[str] = None) -> List[str]:
    """Return normalized list of disabled hook identifiers from `disabled_hooks`."""
    dh = load_omo_config(path, cwd=cwd)[0].get("disabled_hooks")
    return [str(x).strip() for x in dh if isinstance(x, str) and x.strip()] if isinstance(dh, list) else []


def _norm_hook_id(name: str) -> str:
    raw = name.strip().lower().replace("_", "-")
    for prefix in ("omo-native-", "omo-bundle-", "omo-"):
        if raw.startswith(prefix):
            return raw[len(prefix) :]
    return raw


def is_hook_disabled(hook_id: str, path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return True when `hook_id` is listed in `omo.jsonc` `disabled_hooks`."""
    target = _norm_hook_id(hook_id)
    return bool(target and any(_norm_hook_id(item) == target for item in get_disabled_hooks(path, cwd=cwd)))


def _list_has(val: object, key: str) -> bool:  # noqa: OBJECT_OK
    return isinstance(val, list) and any(isinstance(x, str) and x.strip().lower() == key for x in val)


def is_skill_disabled(skill_name: str, path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return True when `skill_name` is hidden by `disabled_skills` or excluded by `enabled_skills`."""
    key = skill_name.strip().lower()
    cfg = load_omo_config(path, cwd=cwd)[0] if key else {}
    return bool(key) and (_list_has(cfg.get("disabled_skills"), key) or (isinstance(cfg.get("enabled_skills"), list) and not _list_has(cfg.get("enabled_skills"), key)))


def is_keyword_disabled(keyword: str, path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return True when `keyword` is excluded by `omo.jsonc` `keyword_detector` settings."""
    key = keyword.strip().lower()
    kd = load_omo_config(path, cwd=cwd)[0].get("keyword_detector") if key else None
    return isinstance(kd, dict) and (_list_has(kd.get("disabled_keywords"), key) or (isinstance(kd.get("enabled_expansions"), list) and not _list_has(kd.get("enabled_expansions"), key)))


def is_github_cli_reminder_enabled(path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return `github_cli_reminder.enabled` from `omo.jsonc` (default `True`)."""
    gcr = load_omo_config(path, cwd=cwd)[0].get("github_cli_reminder")
    return bool(gcr["enabled"]) if isinstance(gcr, dict) and isinstance(gcr.get("enabled"), bool) else True
