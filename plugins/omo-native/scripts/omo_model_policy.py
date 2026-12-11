#!/usr/bin/env python3
"""OmO `~/.omo/omo.jsonc` model-matching policy and Astra concurrency/toggle engine."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

import omo_config
from agent_routing_data import AGY_GUIDE_FIRST_CATEGORIES, CLAUDE_GUIDE_FIRST_CATEGORIES

ASTRA_EXCLUDE_PATTERN: Final[str] = "*astra*"
VALID_ASTRA_MODES: Final[Tuple[str, ...]] = ("open", "off")
ASTRA_MODE_ALIASES: Final[dict[str, str]] = {"restrained": "open"}
DEFAULT_ASTRA_TARGETS: Final[frozenset[str]] = frozenset({
    "ultrabrain", "deep-high", "omo-native-gate-reviewer", "gate-reviewer", "plan-reviewer",
})
_EXCLUDE_PROP_RE: Final[re.Pattern[str]] = re.compile(r'("exclude_models"\s*:\s*\[[^\]]*\]\s*,?\s*)', re.DOTALL)


class ModelPolicyError(Exception):
    """Raised when reading or updating the `omo.jsonc` Astra policy fails."""


class AstraPolicy(TypedDict):
    mode: str
    configPath: str
    configExists: bool
    excludeModels: List[str]
    envOverride: Optional[str]
    modelProfile: Optional[str]
    astraAllowedTargets: List[str]
    astraMaxConcurrency: Optional[int]
    nonAstraTargets: List[str]


class ResolvedJsoncCandidate(TypedDict):
    harness: str
    model: str
    effort: Optional[str]
    template: str
    rawModel: str


def is_astra_model(name: Optional[str]) -> bool:
    """Return True when a model ref or template name targets GPT Astra."""
    return bool(name and "astra" in str(name).strip().lower())


def matches_exclude_pattern(model_ref: str, patterns: List[str]) -> Optional[str]:
    """Match `model_ref` against OmO `exclude_models` glob patterns (`*` wildcard, case-insensitive)."""
    ref = model_ref.strip()
    if not ref or not patterns:
        return None
    suffixes: List[str] = []
    idx = ref.find("/")
    while idx != -1:
        suffixes.append(ref[idx + 1 :])
        idx = ref.find("/", idx + 1)
    bare = suffixes if suffixes else [ref]
    for pat in patterns:
        p = pat.strip()
        if not p:
            continue
        rx = re.compile("^" + ".*".join(re.escape(part) for part in p.split("*")) + "$", re.IGNORECASE)
        if any(rx.match(cand) for cand in ([ref, *suffixes] if "/" in p else bare)):
            return p
    return None


def _astra_concurrency_cap(cfg: omo_config.ConfigMap) -> Optional[int]:
    task = cfg.get("task")
    mc = task.get("model_concurrency") if isinstance(task, dict) else None
    if not isinstance(mc, dict):
        return None
    caps = [v for k, v in mc.items() if isinstance(k, str) and "astra" in k.lower() and isinstance(v, int) and not isinstance(v, bool)]
    return min(caps) if caps else None


def _scan_declared_targets(cfg: omo_config.ConfigMap) -> Tuple[List[str], List[str]]:
    astra_targets: List[str] = []
    non_astra: List[str] = []
    for section in ("categories", "agents"):
        block = cfg.get(section)
        if not isinstance(block, dict):
            continue
        for name, raw_entry in sorted(block.items()):
            entries = omo_config.extract_entry_models(raw_entry) if isinstance(name, str) else []
            if not entries:
                continue
            if any(is_astra_model(e["model"]) for e in entries):
                if name not in astra_targets:
                    astra_targets.append(name)
            elif name not in non_astra and name not in astra_targets:
                non_astra.append(name)
    return sorted(astra_targets), sorted(non_astra)


def get_astra_policy(path: Optional[str] = None) -> AstraPolicy:
    """Compute effective Astra policy (`off` or `open`) from `~/.omo/omo.jsonc` + env."""
    cfg_file = omo_config.config_path(path)
    exists = os.path.isfile(cfg_file)
    cfg, _ = omo_config.load_omo_config(cfg_file)
    excludes = omo_config.get_exclude_models(cfg_file)
    env_ov: Optional[str] = None
    if os.environ.get("OMO_DISABLE_ASTRA", "").strip().lower() in ("1", "true", "yes", "on"):
        env_ov = "OMO_DISABLE_ASTRA=1"
    elif os.environ.get("OMO_EXCLUDE_MODELS", "").strip():
        env_ov = f"OMO_EXCLUDE_MODELS={os.environ['OMO_EXCLUDE_MODELS'].strip()}"

    blocked = matches_exclude_pattern("gpt-6.2-astra", excludes) is not None
    cap = _astra_concurrency_cap(cfg)
    declared_astra, non_astra = _scan_declared_targets(cfg)
    mode = "off" if (blocked or (cap is not None and cap <= 0)) else "open"
    allowed = [] if mode == "off" else (declared_astra if exists else sorted(DEFAULT_ASTRA_TARGETS))
    prof = cfg.get("model_profile")
    return {
        "mode": mode, "configPath": cfg_file, "configExists": exists, "excludeModels": excludes, "envOverride": env_ov,
        "modelProfile": prof.strip() if isinstance(prof, str) and prof.strip() else None,
        "astraAllowedTargets": allowed, "astraMaxConcurrency": 0 if mode == "off" else cap, "nonAstraTargets": non_astra,
    }


def is_astra_permitted(category: Optional[str], role: str = "implementer", path: Optional[str] = None) -> Tuple[bool, str]:
    """Return `(allowed, reason)` indicating whether Astra is permitted (`open` allows all, concurrency-capped)."""
    policy = get_astra_policy(path)
    if policy["mode"] == "off":
        why = policy["envOverride"] or f"exclude_models ({ASTRA_EXCLUDE_PATTERN})"
        return False, f"astra disabled via {why}"
    if category:
        key = category.strip().lower()
        cap_txt = "unlimited" if policy["astraMaxConcurrency"] is None else str(policy["astraMaxConcurrency"])
        return True, f"allowed in open mode ({key}; concurrency={cap_txt})"
    cap_txt = "unlimited" if policy["astraMaxConcurrency"] is None else str(policy["astraMaxConcurrency"])
    return True, f"allowed in open mode (concurrency={cap_txt})"


def map_omo_model_to_harness(model_ref: str, effort: Optional[str], role: str) -> Optional[ResolvedJsoncCandidate]:
    """Map an `omo.jsonc` model slug (e.g. `cpa/gpt-6.2-sol`) to a local CLI harness/tier/template."""
    slug = model_ref.split("/", 1)[1] if "/" in model_ref else model_ref
    low = slug.strip().lower()
    is_ro = role in ("reviewer", "architect", "researcher")
    if "astra" in low:
        tmpl = "codex-reviewer" if is_ro else "codex-astra"
        return {"harness": "codex", "model": "astra", "effort": effort, "template": tmpl, "rawModel": model_ref}
    if "-sol" in low or low == "sol":
        return {"harness": "codex", "model": "sol", "effort": effort, "template": "codex-sol", "rawModel": model_ref}
    if "luna" in low:
        return {"harness": "codex", "model": "luna", "effort": effort, "template": "codex-quick", "rawModel": model_ref}
    if "fable" in low:
        tmpl = "claude-architect" if role == "architect" else ("claude-reviewer" if role == "reviewer" else "claude-fable")
        return {"harness": "claude", "model": "fable", "effort": effort, "template": tmpl, "rawModel": model_ref}
    if "opus" in low:
        tmpl = "claude-architect" if role == "architect" else ("claude-reviewer" if role == "reviewer" else "claude-opus")
        return {"harness": "claude", "model": "opus", "effort": effort, "template": tmpl, "rawModel": model_ref}
    if "sonnet" in low:
        tmpl = "claude-reviewer" if role == "reviewer" else "claude-worker"
        return {"harness": "claude", "model": "sonnet", "effort": effort, "template": tmpl, "rawModel": model_ref}
    if "haiku" in low:
        return {"harness": "claude", "model": "haiku", "effort": effort, "template": "claude-quick", "rawModel": model_ref}
    if low.startswith("gemini"):
        agy_m = slug.strip() if low.startswith(("gemini-4-carbon", "gemini-4-neon", "gemini-4-hydrogen", "gemini-pro-orchestrator")) else "gemini-4-carbon-high"
        tmpl = "agy-carbon" if "carbon" in agy_m.lower() else "agy-orch"
        return {"harness": "agy", "model": agy_m, "effort": effort, "template": tmpl, "rawModel": model_ref}
    return None


def resolve_jsonc_candidate(category: Optional[str], role: str, path: Optional[str] = None) -> Optional[ResolvedJsoncCandidate]:
    """Pick the first non-excluded, locally runnable harness candidate from `~/.omo/omo.jsonc`."""
    if not category:
        return None
    entries = omo_config.get_target_models(category, path)
    if not entries:
        return None
    excludes = omo_config.get_exclude_models(path)
    for entry in entries:
        raw_model = entry["model"]
        if matches_exclude_pattern(raw_model, excludes) is not None:
            continue
        mapped = map_omo_model_to_harness(raw_model, entry["reasoning"], role)
        if mapped is not None:
            return mapped
    return None


def check_astra_concurrency(hc_bin: Optional[str], path: Optional[str] = None) -> Tuple[bool, int, int]:
    """Check whether launching another Astra `hc` lane stays within `task.model_concurrency`."""
    policy = get_astra_policy(path)
    cap = policy["astraMaxConcurrency"]
    if policy["mode"] == "off" or (cap is not None and cap <= 0):
        return False, 0, 0
    if cap is None:
        return True, 0, 0
    if not hc_bin:
        return True, 0, cap
    try:
        res = subprocess.run(
            [hc_bin, "ls", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
        if res.returncode != 0 or not res.stdout.strip():
            return True, 0, cap
        terms = (json.loads(res.stdout) or {}).get("terminals") or []
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return True, 0, cap
    active = 0
    for t in terms:
        if not isinstance(t, dict) or t.get("state") != "live":
            continue
        blob = f"{t.get('template') or ''} {t.get('command') or ''} {t.get('name') or ''}".lower()
        if "astra" in blob or str(t.get("template") or "") == "codex-reviewer":
            active += 1
    return active < cap, active, cap


def _rewrite_exclude_models_jsonc(raw: str, new_excludes: List[str]) -> str:
    """Update top-level `exclude_models` in JSONC text while preserving comments."""
    if not raw.strip():
        obj = {"exclude_models": new_excludes} if new_excludes else {}
        return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
    m = _EXCLUDE_PROP_RE.search(raw)
    if m:
        if new_excludes:
            repl = f'"exclude_models": {json.dumps(new_excludes, ensure_ascii=False)}'
            trailing = ",\n  " if m.group(1).rstrip().endswith(",") else "\n"
            updated = raw[: m.start()] + repl + trailing + raw[m.end() :]
        else:
            updated = raw[: m.start()] + raw[m.end() :]
            updated = re.sub(r",\s*(\})", r"\n\1", updated)
    elif new_excludes:
        brace = raw.find("{")
        if brace == -1:
            raise ModelPolicyError("Invalid JSONC root: missing opening '{'.")
        comma = "," if raw[brace + 1 :].strip(" \t\r\n}") else ""
        line = f'\n  "exclude_models": {json.dumps(new_excludes, ensure_ascii=False)}{comma}'
        updated = raw[: brace + 1] + line + raw[brace + 1 :]
    else:
        updated = raw
    json.loads(omo_config.strip_jsonc(updated))
    return updated


def set_astra_mode(mode: str, path: Optional[str] = None) -> AstraPolicy:
    """Persist Astra mode (`off` -> add `*astra*` to `exclude_models`; `open` -> remove it)."""
    raw_norm = mode.strip().lower()
    norm = ASTRA_MODE_ALIASES.get(raw_norm, raw_norm)
    if norm not in VALID_ASTRA_MODES:
        raise ModelPolicyError(f"Unsupported Astra mode '{mode}'. Choose one of: {VALID_ASTRA_MODES}")
    target = omo_config.config_path(path)
    raw = ""
    if os.path.isfile(target):
        with open(target, "r", encoding="utf-8-sig") as f:
            raw = f.read()
    cfg, err = omo_config.load_omo_config(target)
    if err:
        raise ModelPolicyError(f"Cannot parse existing {target}: {err}")
    cur = [str(x).strip() for x in (cfg.get("exclude_models") or []) if isinstance(x, str) and x.strip()]
    if norm == "off":
        updated_ex = cur if any("astra" in x.lower() for x in cur) else [*cur, ASTRA_EXCLUDE_PATTERN]
    else:
        updated_ex = [x for x in cur if "astra" not in x.lower()]
    new_raw = _rewrite_exclude_models_jsonc(raw, updated_ex)
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = f"{target}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(new_raw)
    os.replace(tmp, target)
    return get_astra_policy(target)
