#!/usr/bin/env python3
"""Minimal Python 3.8 stdlib `~/.omo/omo.jsonc` + project `.omo/omo.jsonc` reader."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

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
    return os.path.expanduser(env_p) if env_p else os.path.join(os.path.expanduser("~"), *DEFAULT_CONFIG_REL)


def strip_jsonc(raw: str) -> str:
    """Strip `//` line comments, `/* */` block comments, and trailing commas safely."""
    out: List[str] = []
    i, n, in_str = 0, len(raw), False
    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            in_str = ch != '"'
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif ch == "/" and i + 1 < n and raw[i + 1] in ("/", "*"):
            end = raw.find("\n" if raw[i + 1] == "/" else "*/", i + 2)
            i = n if end == -1 else (end if raw[i + 1] == "/" else end + 2)
            continue
        else:
            out.append(ch)
        i += 1
    text, cleaned, j, in_s = "".join(out), [], 0, False
    m = len(text)
    while j < m:
        ch = text[j]
        if in_s:
            cleaned.append(ch)
            if ch == "\\" and j + 1 < m:
                cleaned.append(text[j + 1])
                j += 2
                continue
            in_s = ch != '"'
        elif ch == '"':
            in_s = True
            cleaned.append(ch)
        elif ch == ",":
            k = j + 1
            while k < m and text[k].isspace():
                k += 1
            if k < m and text[k] in ("}", "]"):
                j += 1
                continue
            cleaned.append(ch)
        else:
            cleaned.append(ch)
        j += 1
    return "".join(cleaned)


def _find_project_config(cwd: Optional[str]) -> Optional[str]:
    if not cwd or not os.path.isdir(cwd):
        return None
    cur, home_real = os.path.abspath(cwd), os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    for _ in range(8):
        if os.path.normcase(os.path.realpath(cur)) == home_real:
            break
        for name in ("omo.jsonc", "omo.json"):
            cand = os.path.join(cur, ".omo", name)
            if os.path.isfile(cand):
                return cand
        parent = os.path.dirname(cur)
        if os.path.exists(os.path.join(cur, ".git")) or parent == cur:
            break
        cur = parent
    return None


def _deep_merge(base: ConfigMap, over: ConfigMap) -> ConfigMap:
    merged: ConfigMap = dict(base)
    for k, v in over.items():
        prev = merged.get(k)
        merged[k] = _deep_merge(prev, v) if (isinstance(v, dict) and isinstance(prev, dict)) else v
    b_ex, o_ex = base.get("exclude_models"), over.get("exclude_models")
    if isinstance(b_ex, list) and isinstance(o_ex, list):
        merged["exclude_models"] = list(dict.fromkeys(x.strip() for x in (*b_ex, *o_ex) if isinstance(x, str) and x.strip()))
    return merged


def _load_single_config(target: str) -> Tuple[ConfigMap, Optional[str]]:
    if not os.path.isfile(target):
        return {}, None
    try:
        with open(target, "r", encoding="utf-8-sig") as f:
            raw = f.read()
        if not raw.strip():
            return {}, None
        parsed = json.loads(strip_jsonc(raw))
        return (parsed, None) if isinstance(parsed, dict) else ({}, f"Invalid JSON root in {target}")
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"omo_config warning ({target}): {exc}\n")
        return {}, f"{target}: {exc}"


def load_omo_config(path: Optional[str] = None, cwd: Optional[str] = None) -> Tuple[ConfigMap, Optional[str]]:
    """Load global `omo.jsonc` and merge optional project `.omo/omo.jsonc` overlay."""
    target = config_path(path)
    explicit = bool(path) or bool(os.environ.get("OMO_CONFIG_PATH", "").strip())
    if not explicit and not os.path.isfile(target):
        alt = os.path.join(os.path.expanduser("~"), ".omo", "omo.json")
        if os.path.isfile(alt):
            target = alt
    cfg, warn = _load_single_config(target)
    if not explicit:
        proj_path = _find_project_config(cwd)
        if proj_path and os.path.normcase(os.path.realpath(proj_path)) != os.path.normcase(os.path.realpath(target)):
            p_cfg, p_warn = _load_single_config(proj_path)
            if p_cfg:
                cfg = _deep_merge(cfg, p_cfg)
            if p_warn:
                warn = f"{warn}; {p_warn}" if warn else p_warn
    return cfg, warn


def _parse_model_item(item: object) -> Optional[ModelEntry]:  # noqa: OBJECT_OK
    if isinstance(item, str):
        raw = item.strip()
        if not raw:
            return None
        if ":" in raw:
            head, tail = raw.rsplit(":", 1)
            if head.strip() and tail.strip().lower() in ("off", "low", "medium", "high", "xhigh", "max"):
                return {"model": head.strip(), "reasoning": tail.strip().lower()}
        return {"model": raw, "reasoning": None}
    if isinstance(item, dict):
        m = item.get("model")
        if not isinstance(m, str) or not m.strip():
            return None
        r = item.get("reasoning") or item.get("reasoning_effort") or item.get("variant")
        return {"model": m.strip(), "reasoning": r.strip().lower() if isinstance(r, str) and r.strip() else None}
    return None


def extract_entry_models(entry: object) -> List[ModelEntry]:  # noqa: OBJECT_OK
    """Extract ordered `{model, reasoning}` entries from an `omo.jsonc` category/agent block."""
    if not isinstance(entry, dict):
        return []
    models = entry.get("models")
    out = [p for item in (models if isinstance(models, list) else []) for p in (_parse_model_item(item),) if p is not None]
    if not out:
        single = _parse_model_item(entry)
        if single is not None:
            out.append(single)
    return out


def get_target_models(target: str, path: Optional[str] = None, cwd: Optional[str] = None) -> List[ModelEntry]:
    """Return ordered `{model, reasoning}` entries for an agent or category from `omo.jsonc`."""
    cfg, _ = load_omo_config(path, cwd=cwd)
    key = target.strip().lower()
    if not key:
        return []
    keys = _AGENT_KEY_ALIASES.get(key, (key,))
    for section in ("agents", "categories"):
        block = cfg.get(section)
        if not isinstance(block, dict):
            continue
        for candidate in keys:
            found = extract_entry_models(block.get(candidate))
            if found:
                return found
    return []


def get_category_model_override(category: str, path: Optional[str] = None) -> Optional[str]:
    """Return primary configured model for `category` (`models[0].model` or legacy `model`)."""
    entries = get_target_models(category, path)
    return entries[0]["model"] if entries else None


def get_exclude_models(path: Optional[str] = None, cwd: Optional[str] = None) -> List[str]:
    """Return normalized `exclude_models` globs from `omo.jsonc` plus env overrides."""
    cfg, _ = load_omo_config(path, cwd=cwd)
    raw = cfg.get("exclude_models")
    items = [x.strip() for x in (raw if isinstance(raw, list) else []) if isinstance(x, str) and x.strip()]
    items.extend(tok.strip() for tok in os.environ.get("OMO_EXCLUDE_MODELS", "").split(",") if tok.strip())
    if os.environ.get("OMO_DISABLE_ASTRA", "").strip().lower() in ("1", "true", "yes", "on"):
        items.append("*astra*")
    return list(dict.fromkeys(items))


def get_include_co_authored_by(path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return `git_master.include_co_authored_by` boolean (default `False`)."""
    cfg, _ = load_omo_config(path, cwd=cwd)
    gm = cfg.get("git_master")
    return bool(gm["include_co_authored_by"]) if isinstance(gm, dict) and isinstance(gm.get("include_co_authored_by"), bool) else False


def get_disabled_hooks(path: Optional[str] = None, cwd: Optional[str] = None) -> List[str]:
    """Return normalized list of disabled hook identifiers from `disabled_hooks`."""
    cfg, _ = load_omo_config(path, cwd=cwd)
    dh = cfg.get("disabled_hooks")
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
    if not key:
        return False
    cfg, _ = load_omo_config(path, cwd=cwd)
    if _list_has(cfg.get("disabled_skills"), key):
        return True
    enabled = cfg.get("enabled_skills")
    return isinstance(enabled, list) and not _list_has(enabled, key)


def is_keyword_disabled(keyword: str, path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return True when `keyword` is excluded by `omo.jsonc` `keyword_detector` settings."""
    key = keyword.strip().lower()
    cfg, _ = load_omo_config(path, cwd=cwd)
    kd = cfg.get("keyword_detector")
    if not key or not isinstance(kd, dict):
        return False
    if _list_has(kd.get("disabled_keywords"), key):
        return True
    enabled = kd.get("enabled_expansions")
    return isinstance(enabled, list) and not _list_has(enabled, key)


def is_github_cli_reminder_enabled(path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return `github_cli_reminder.enabled` from `omo.jsonc` (default `True`)."""
    cfg, _ = load_omo_config(path, cwd=cwd)
    gcr = cfg.get("github_cli_reminder")
    return bool(gcr["enabled"]) if isinstance(gcr, dict) and isinstance(gcr.get("enabled"), bool) else True
