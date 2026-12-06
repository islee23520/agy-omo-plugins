#!/usr/bin/env python3
"""Minimal Python 3.8 stdlib `~/.omo/omo.jsonc` configuration reader."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final, List, Optional, Tuple, Union

HOME: Final[str] = os.path.expanduser("~")
DEFAULT_CONFIG_PATH: Final[str] = os.path.join(HOME, ".omo", "omo.jsonc")

ConfigMap = Dict[str, Union[str, bool, List[str], Dict[str, Union[str, bool, Dict[str, str]]]]]


def config_path(override: Optional[str] = None) -> str:
    """Resolve active `omo.jsonc` file path (`OMO_CONFIG_PATH` or `~/.omo/omo.jsonc`)."""
    if override and override.strip():
        return os.path.expanduser(override.strip())
    env_p = os.environ.get("OMO_CONFIG_PATH", "").strip()
    return os.path.expanduser(env_p) if env_p else DEFAULT_CONFIG_PATH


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


def get_category_model_override(category: str, path: Optional[str] = None) -> Optional[str]:
    """Return configured `categories.<category>.model` override if present."""
    cfg, _ = load_omo_config(path)
    cats = cfg.get("categories")
    if isinstance(cats, dict):
        entry = cats.get(category)
        if isinstance(entry, dict) and isinstance(entry.get("model"), str) and entry["model"].strip():
            return entry["model"].strip()
    return None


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
