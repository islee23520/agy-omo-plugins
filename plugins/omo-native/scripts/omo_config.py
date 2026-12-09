#!/usr/bin/env python3
"""Minimal Python 3.8 stdlib `~/.omo/omo.jsonc` configuration reader."""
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
    if env_p:
        return os.path.expanduser(env_p)
    return os.path.join(os.path.expanduser("~"), *DEFAULT_CONFIG_REL)


def strip_jsonc(raw: str) -> str:
    """Strip `//` line comments, `/* */` block comments, and trailing commas safely."""
    out: List[str] = []
    i = 0
    n = len(raw)
    in_str = False
    while i < n:
        ch = raw[i]
        if in_str:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(raw[i + 1])
                i += 2
                continue
            if ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "/":
            nl = raw.find("\n", i + 2)
            i = n if nl == -1 else nl
            continue
        if ch == "/" and i + 1 < n and raw[i + 1] == "*":
            end = raw.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        out.append(ch)
        i += 1

    # Remove trailing commas before `}` or `]` outside strings.
    cleaned: List[str] = []
    text = "".join(out)
    m = len(text)
    in_s = False
    j = 0
    while j < m:
        ch = text[j]
        if in_s:
            cleaned.append(ch)
            if ch == "\\" and j + 1 < m:
                cleaned.append(text[j + 1])
                j += 2
                continue
            if ch == '"':
                in_s = False
            j += 1
            continue
        if ch == '"':
            in_s = True
            cleaned.append(ch)
            j += 1
            continue
        if ch == ",":
            k = j + 1
            while k < m and text[k].isspace():
                k += 1
            if k < m and text[k] in ("}", "]"):
                j += 1
                continue
        cleaned.append(ch)
        j += 1
    return "".join(cleaned)


def load_omo_config(path: Optional[str] = None) -> Tuple[ConfigMap, Optional[str]]:
    """Load and parse `omo.jsonc`, returning `(config_dict, warning_or_none)`."""
    target = config_path(path)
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
        return {}, str(exc)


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
        eff = r.strip().lower() if isinstance(r, str) and r.strip() else None
        return {"model": m.strip(), "reasoning": eff}
    return None


def extract_entry_models(entry: object) -> List[ModelEntry]:  # noqa: OBJECT_OK
    """Extract ordered `{model, reasoning}` entries from an `omo.jsonc` category/agent block."""
    if not isinstance(entry, dict):
        return []
    out: List[ModelEntry] = []
    models = entry.get("models")
    if isinstance(models, list):
        for item in models:
            parsed = _parse_model_item(item)
            if parsed is not None:
                out.append(parsed)
    single = _parse_model_item(entry)
    if single is not None and not out:
        out.append(single)
    return out


def get_target_models(target: str, path: Optional[str] = None) -> List[ModelEntry]:
    """Return ordered `{model, reasoning}` entries for an agent or category from `omo.jsonc`."""
    cfg, _ = load_omo_config(path)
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


def get_exclude_models(path: Optional[str] = None) -> List[str]:
    """Return normalized `exclude_models` globs from `omo.jsonc` plus env overrides."""
    cfg, _ = load_omo_config(path)
    out: List[str] = []
    raw = cfg.get("exclude_models")
    if isinstance(raw, list):
        for item in raw:
            if isinstance(item, str) and item.strip() and item.strip() not in out:
                out.append(item.strip())
    env_ex = os.environ.get("OMO_EXCLUDE_MODELS", "").strip()
    if env_ex:
        for tok in env_ex.split(","):
            s = tok.strip()
            if s and s not in out:
                out.append(s)
    if os.environ.get("OMO_DISABLE_ASTRA", "").strip().lower() in ("1", "true", "yes", "on"):
        if "*astra*" not in out:
            out.append("*astra*")
    return out


def get_include_co_authored_by(path: Optional[str] = None) -> bool:
    """Return `git_master.include_co_authored_by` boolean (default `False`)."""
    cfg, _ = load_omo_config(path)
    gm = cfg.get("git_master")
    if isinstance(gm, dict) and isinstance(gm.get("include_co_authored_by"), bool):
        return bool(gm["include_co_authored_by"])
    return False


def get_disabled_hooks(path: Optional[str] = None) -> List[str]:
    """Return normalized list of disabled hook identifiers from `disabled_hooks`."""
    cfg, _ = load_omo_config(path)
    dh = cfg.get("disabled_hooks")
    if isinstance(dh, list):
        return [str(x).strip() for x in dh if isinstance(x, str) and x.strip()]
    return []


def _norm_hook_id(name: str) -> str:
    raw = name.strip().lower().replace("_", "-")
    for prefix in ("omo-native-", "omo-bundle-", "omo-"):
        if raw.startswith(prefix):
            return raw[len(prefix) :]
    return raw


def is_hook_disabled(hook_id: str, path: Optional[str] = None) -> bool:
    """Return True when `hook_id` is listed in `omo.jsonc` `disabled_hooks`."""
    target = _norm_hook_id(hook_id)
    if not target:
        return False
    return any(_norm_hook_id(item) == target for item in get_disabled_hooks(path))


def is_keyword_disabled(keyword: str, path: Optional[str] = None) -> bool:
    """Return True when `keyword` is excluded by `omo.jsonc` `keyword_detector` settings."""
    key = keyword.strip().lower()
    if not key:
        return False
    cfg, _ = load_omo_config(path)
    kd = cfg.get("keyword_detector")
    if not isinstance(kd, dict):
        return False
    disabled = kd.get("disabled_keywords")
    if isinstance(disabled, list) and any(isinstance(x, str) and x.strip().lower() == key for x in disabled):
        return True
    enabled = kd.get("enabled_expansions")
    if isinstance(enabled, list):
        return not any(isinstance(x, str) and x.strip().lower() == key for x in enabled)
    return False


def is_github_cli_reminder_enabled(path: Optional[str] = None) -> bool:
    """Return `github_cli_reminder.enabled` from `omo.jsonc` (default `True`)."""
    cfg, _ = load_omo_config(path)
    gcr = cfg.get("github_cli_reminder")
    if isinstance(gcr, dict) and isinstance(gcr.get("enabled"), bool):
        return bool(gcr["enabled"])
    return True
