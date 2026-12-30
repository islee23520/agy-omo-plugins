#!/usr/bin/env python3
"""Strict v1 schema validation, loading, and tool-shortlist ranking for `~/.omo/capability-routing.json`."""
from __future__ import annotations

import json, os, re, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Set, Tuple

import omo_paths

SCHEMA_VERSION: Final[int] = 1
MAX_LIST_ITEMS: Final[int] = 64
MAX_RULES: Final[int] = 32
_DARWIN_SYS_SYMLINKS: Final[frozenset[str]] = frozenset({"/tmp", "/var", "/etc"})
_WORD_RE: Final[re.Pattern[str]] = re.compile(r"[a-z0-9]{2,}", re.IGNORECASE)
_READ_VERBS: Final[Tuple[str, ...]] = ("search", "read", "load", "get", "query", "list")

SCHEMA_EXAMPLE: Final[Dict[str, object]] = {  # noqa: OBJECT_OK
    "version": 1,
    "disabled_external": [],
    "role_priorities": {"knowledge_base": ["my-kb-server"]},
    "rules": [
        {
            "id": "domain-rule",
            "match_keywords": ["spec", "runbook"],
            "servers": ["my-kb-server"],
            "advice": "Search project knowledge base before editing.",
            "priority": 10,
        }
    ],
}


def has_symlink_within(root: str, target: str) -> bool:
    """Return True if `target` or any ancestor below `root` is a symlink or escapes `root`."""
    cur, stop = os.path.abspath(target), os.path.abspath(root)
    try:
        if os.path.commonpath([stop, cur]) != stop:
            return True
    except ValueError:
        return True
    while True:
        if os.path.islink(cur):
            return True
        if cur == stop:
            return False
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def routing_config_path(home: Optional[str] = None, path: Optional[str] = None) -> str:
    """Resolve git-untracked `~/.omo/capability-routing.json` path."""
    if path:
        return os.path.abspath(os.path.expanduser(path))
    override = os.environ.get("AGY_CAPABILITY_ROUTING_PATH", "").strip()
    if override and not home:
        return os.path.abspath(os.path.expanduser(override))
    base = os.path.join(os.path.abspath(os.path.expanduser(home)), ".omo") if home else omo_paths.omo_home()
    return os.path.join(base, "capability-routing.json")


def _has_any_ancestor_symlink(target: str) -> bool:
    cur = os.path.abspath(target)
    while True:
        if os.path.islink(cur):
            if not (sys.platform == "darwin" and cur in _DARWIN_SYS_SYMLINKS):
                return True
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def _safe_load_raw(home: Optional[str], path: Optional[str]) -> Tuple[str, bool, Optional[Dict[str, object]], List[str]]:  # noqa: OBJECT_OK
    rpath = routing_config_path(home=home, path=path)
    base = os.path.abspath(os.path.expanduser(home)) if home else os.path.abspath(os.path.expanduser("~"))
    if os.path.islink(rpath) or os.path.islink(os.path.dirname(rpath)):
        return rpath, True, None, ["routing config or parent directory is a symlink (rejected fail-closed)"]
    try:
        in_base = os.path.commonpath([base, rpath]) == base
    except ValueError:
        in_base = False
    if in_base and has_symlink_within(base, rpath):
        return rpath, True, None, ["routing config ancestor below home is a symlink (rejected fail-closed)"]
    if not in_base and _has_any_ancestor_symlink(rpath):
        return rpath, True, None, ["routing config ancestor directory is a symlink (rejected fail-closed)"]
    if not os.path.exists(rpath):
        return rpath, False, None, []
    if not os.path.isfile(rpath):
        return rpath, True, None, ["routing config path is not a regular file"]
    try:
        with open(rpath, "r", encoding="utf-8-sig") as fh:
            raw = fh.read().strip()
        loaded = json.loads(raw) if raw else None
    except (OSError, ValueError, RecursionError) as exc:
        return rpath, True, None, [f"invalid JSON: {exc}"]
    if not isinstance(loaded, dict):
        return rpath, True, None, ["root JSON value must be an object"]
    return rpath, True, loaded, []


def _parse_str_list(val: object, field: str, errors: List[str], *, lower: bool = False) -> List[str]:  # noqa: OBJECT_OK
    if not isinstance(val, list):
        errors.append(f"`{field}` must be a list of strings (got {type(val).__name__})")
        return []
    if len(val) > MAX_LIST_ITEMS:
        errors.append(f"`{field}` exceeds maximum {MAX_LIST_ITEMS} entries (got {len(val)})")
        return []
    out: List[str] = []
    for idx, item in enumerate(val):
        if not isinstance(item, str) or not item.strip():
            errors.append(f"`{field}[{idx}]` must be a non-empty string")
            continue
        cleaned = item.strip().lower() if lower else item.strip()
        if cleaned not in out:
            out.append(cleaned)
    return out


def _validate_doc(data: Dict[str, object]) -> Tuple[Set[str], Dict[str, List[str]], List[Dict[str, object]], List[str]]:  # noqa: OBJECT_OK
    errors: List[str] = []
    if "version" in data:
        ver = data.get("version")
        if type(ver) is not int or ver != SCHEMA_VERSION:
            errors.append(f"`version` must be integer {SCHEMA_VERSION} (got {ver!r})")
    disabled_ext = set(_parse_str_list(data["disabled_external"], "disabled_external", errors)) if "disabled_external" in data else set()
    role_prio: Dict[str, List[str]] = {}
    if "role_priorities" in data:
        raw_prio = data.get("role_priorities")
        if not isinstance(raw_prio, dict):
            errors.append("`role_priorities` must be an object mapping role -> list of server names")
        else:
            for rname, srvs in raw_prio.items():
                if not isinstance(rname, str) or not rname.strip():
                    errors.append("`role_priorities` keys must be non-empty strings")
                    continue
                role_prio[rname.strip()] = _parse_str_list(srvs, f"role_priorities.{rname}", errors)
    rules: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    raw_rules: List[object] = []  # noqa: OBJECT_OK
    if "rules" in data:
        if not isinstance(data.get("rules"), list):
            errors.append("`rules` must be a list of rule objects")
        else:
            raw_rules = list(data["rules"])  # type: ignore[arg-type]
            if len(raw_rules) > MAX_RULES:
                errors.append(f"`rules` exceeds maximum {MAX_RULES} entries (got {len(raw_rules)})")
                raw_rules = []
    for idx, item in enumerate(raw_rules):
        if not isinstance(item, dict):
            errors.append(f"`rules[{idx}]` must be an object")
            continue
        advice = item.get("advice")
        if not isinstance(advice, str) or not advice.strip():
            errors.append(f"`rules[{idx}].advice` must be a non-empty string")
            continue
        kws = _parse_str_list(item["match_keywords"], f"rules[{idx}].match_keywords", errors, lower=True) if "match_keywords" in item else []
        srvs = _parse_str_list(item["servers"], f"rules[{idx}].servers", errors) if "servers" in item else []
        prio_v = 0
        if "priority" in item:
            raw_prio_v = item.get("priority")
            if type(raw_prio_v) is not int:
                errors.append(f"`rules[{idx}].priority` must be an integer")
            else:
                prio_v = raw_prio_v
        if not kws and not srvs:
            errors.append(f"`rules[{idx}]` must specify non-empty `match_keywords` or `servers`")
            continue
        rid = str(item.get("id") or f"rule-{idx}").strip() or f"rule-{idx}"
        rules.append({"id": rid, "match_keywords": kws, "servers": srvs, "advice": advice.strip()[:240], "priority": prio_v})
    rules.sort(key=lambda r: (-int(r.get("priority") or 0), str(r.get("id") or "")))
    return disabled_ext, role_prio, rules, errors


def validate_routing_config(home: Optional[str] = None, path: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Validate optional `~/.omo/capability-routing.json` against strict v1 schema (fail-closed)."""
    rpath, exists, data, load_errs = _safe_load_raw(home=home, path=path)
    if load_errs:
        return {"ok": False, "exists": exists, "path": rpath, "errors": load_errs, "rule_count": 0, "disabled_external_count": 0, "example": SCHEMA_EXAMPLE}
    if not exists or data is None:
        return {"ok": True, "exists": False, "path": rpath, "errors": [], "rule_count": 0, "disabled_external_count": 0, "example": SCHEMA_EXAMPLE}
    disabled_ext, role_prio, rules, errs = _validate_doc(data)
    out: Dict[str, object] = {  # noqa: OBJECT_OK
        "ok": len(errs) == 0,
        "exists": True,
        "path": rpath,
        "errors": errs,
        "rule_count": len(rules),
        "disabled_external_count": len(disabled_ext),
        "role_priority_roles": sorted(role_prio.keys()),
    }
    if errs:
        out["example"] = SCHEMA_EXAMPLE
    return out


def load_routing_config(home: Optional[str] = None, path: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Load validated v1 routing config, returning safe empty defaults on missing or invalid files."""
    _, exists, data, load_errs = _safe_load_raw(home=home, path=path)
    if load_errs or not exists or data is None:
        return {"disabled_external": set(), "role_priorities": {}, "rules": [], "errors": load_errs}
    disabled_ext, role_prio, rules, errs = _validate_doc(data)
    if errs:
        return {"disabled_external": set(), "role_priorities": {}, "rules": [], "errors": errs}
    return {"disabled_external": disabled_ext, "role_priorities": role_prio, "rules": rules, "errors": []}


def rank_role_tools(tools: Sequence[str], prompt: str, role_pat: Optional[re.Pattern[str]], limit: int = 3) -> List[str]:
    """Rank up to `limit` tools by role match, prompt token overlap, and read/search preference."""
    prompt_toks = {m.group(0).lower() for m in _WORD_RE.finditer(prompt or "")}
    def _key(t: str) -> Tuple[int, int, int, str]:
        t_toks = {m.group(0).lower() for m in _WORD_RE.finditer(t.replace("_", " "))}
        overlap = len(prompt_toks & t_toks)
        role_hit = 0 if (role_pat and role_pat.search(t)) else 1
        read_hit = 0 if any(v in t.lower() for v in _READ_VERBS) else 1
        return (-overlap, role_hit, read_hit, t)
    return sorted([str(t) for t in tools], key=_key)[:max(1, limit)]
