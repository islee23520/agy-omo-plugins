#!/usr/bin/env python3
"""OmO model-matching policy: map OmO's effective model chain (omo.jsonc or omo-ai defaults) onto local CLI harnesses."""
from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import sys
from typing import Dict, Final, List, Optional, Set, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

import omo_config
from agent_cache import split_codex_fast_slug
from omo_effective_models import effective_chain

DEFAULT_ASTRA_TARGETS: Final[frozenset[str]] = frozenset({"ultrabrain", "deep-high", "omo-native-gate-reviewer", "gate-reviewer", "plan-reviewer"})
INACTIVE_HC_STATUSES: Final[frozenset[str]] = frozenset({"done", "idle", "finished", "completed", "failed", "error", "exited"})


class ModelPolicySummary(TypedDict):
    modelProfile: Optional[str]
    astraTargets: List[str]
    astraMaxConcurrency: Optional[int]
    modelConcurrency: Dict[str, int]


class HarnessMapping(TypedDict):
    harness: str
    model: str
    effort: Optional[str]
    template: str
    rawModel: str
    serviceTier: Optional[str]


class ResolvedJsoncCandidate(HarnessMapping):
    source: str


_PROVIDER_HARNESS: Final[Tuple[Tuple[str, frozenset[str]], ...]] = (
    ("codex", frozenset({"chatgpt-subscription", "openai"})),
    ("claude", frozenset({"anthropic-subscription", "anthropic", "anthropic-api"})),
    ("agy", frozenset({"google", "google-vertex"})),
)


def is_astra_model(name: Optional[str]) -> bool:
    """Return True when a model ref or template name targets GPT Astra."""
    return bool(name and "astra" in _norm_mc_key(str(name)))


def _declared_astra_targets(cfg: omo_config.ConfigMap) -> List[str]:
    targets: List[str] = []
    for section in ("categories", "agents"):
        block = cfg.get(section)
        if not isinstance(block, dict):
            continue
        for name, raw_entry in block.items():
            entries = omo_config.extract_entry_models(raw_entry) if isinstance(name, str) else []
            if any(is_astra_model(e["model"]) for e in entries) and name not in targets:
                targets.append(name)
    return sorted(targets)


def _extract_mc(cfg: omo_config.ConfigMap) -> Dict[str, int]:
    task = cfg.get("task")
    mc = task.get("model_concurrency") if isinstance(task, dict) else None
    return {k: v for k, v in mc.items() if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 0} if isinstance(mc, dict) else {}


def _norm_mc_key(key: str) -> str:
    return key.split("/", 1)[-1].strip().lower()


def _merge_mc_layer(merged: Dict[str, int], layer_mc: Dict[str, int]) -> None:
    if any(_norm_mc_key(k) == "astra" and v == 0 for k, v in layer_mc.items()) and not any("astra" in _norm_mc_key(k) and v > 0 for k, v in layer_mc.items()):
        for old in [ok for ok in merged if "astra" in _norm_mc_key(ok)]: merged.pop(old, None)
    for k, v in layer_mc.items():
        nk = _norm_mc_key(k)
        for old in [ok for ok in merged if _norm_mc_key(ok) == nk and ok != k]: merged.pop(old, None)
        merged[k] = v


def _mc_layer_paths(path: Optional[str] = None, cwd: Optional[str] = None) -> List[Optional[str]]:
    if (path and path.strip()) or os.environ.get("OMO_CONFIG_PATH", "").strip():
        return [omo_config.config_path(path)]
    return [
        omo_config._resolve_global_file("omo.jsonc", "omo.json"),
        omo_config._resolve_global_file("agy-omo.jsonc", "agy-omo.json", env_key="AGY_OMO_CONFIG_PATH"),
        omo_config._find_project_file(cwd, ("omo.jsonc", "omo.json")),
        omo_config._find_project_file(cwd, ("agy-omo.jsonc", "agy-omo.json")),
    ]


def _load_mc_merged(path: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, int]:
    merged: Dict[str, int] = {}; seen: Set[str] = set()
    for target in _mc_layer_paths(path=path, cwd=cwd):
        if not target: continue
        try: key = os.path.normcase(os.path.realpath(target))
        except (OSError, ValueError): key = target
        if key in seen: continue
        seen.add(key)
        layer_mc = _extract_mc(omo_config._load_single_config(target)[0])
        if layer_mc: _merge_mc_layer(merged, layer_mc)
    return merged


def get_model_concurrency_map(path: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, int]:
    """Return unified OD-3 `task.model_concurrency` map."""
    return _load_mc_merged(path=path, cwd=cwd)


def get_astra_concurrency_cap(path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[int]:
    """Return strictest positive Astra concurrency cap from `task.model_concurrency`, or `None` if uncapped."""
    mc = _load_mc_merged(path=path, cwd=cwd)
    caps = [v for k, v in mc.items() if "astra" in _norm_mc_key(k) and v > 0]
    return min(caps) if caps else None


def is_astra_lane_request(template: Optional[str] = None, model: Optional[str] = None) -> bool:
    """Return True when a requested template or model routes to Codex Astra."""
    return is_astra_model(model) or is_astra_model(template) or (template or "").strip().lower() == "codex-reviewer"


def count_active_hc_astra_lanes(hc_bin: Optional[str]) -> Tuple[int, List[str]]:
    """Count actively running/working/waiting Astra `hc` terminals, ignoring `done`/`idle` panes."""
    if not hc_bin:
        return 0, []
    from harness_probe import _extended_env

    try:
        res = subprocess.run(
            [hc_bin, "ls", "--json"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=8, env=_extended_env(),
        )
        if res.returncode != 0 or not res.stdout.strip():
            return 0, []
        terms = (json.loads(res.stdout) or {}).get("terminals") or []
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, ValueError):
        return 0, []

    active_addrs: List[str] = []
    for t in terms:
        if not isinstance(t, dict) or str(t.get("state") or "").strip().lower() != "live":
            continue
        st_val = t.get("status")
        if isinstance(st_val, dict):
            st_val = st_val.get("state") or st_val.get("status")
        st = str(st_val or "").strip().lower()
        if st in INACTIVE_HC_STATUSES:
            continue
        tmpl = str(t.get("template") or "").strip().lower()
        blob = f"{tmpl} {t.get('command') or ''} {t.get('name') or ''}".lower()
        if "astra" in blob or tmpl == "codex-reviewer":
            active_addrs.append(str(t.get("address") or t.get("id") or "unknown"))
    return len(active_addrs), active_addrs


def check_astra_concurrency(
    hc_bin: Optional[str], path: Optional[str] = None, cwd: Optional[str] = None
) -> Tuple[bool, int, Optional[int], List[str]]:
    """Return `(allowed, active_count, cap, active_addresses)` for Astra `hc` launches."""
    cap = get_astra_concurrency_cap(path=path, cwd=cwd)
    if cap is None:
        return True, 0, None, []
    active, addrs = count_active_hc_astra_lanes(hc_bin)
    return active < cap, active, cap, addrs


def astra_concurrency_block(
    hc_bin: Optional[str], template: Optional[str] = None, model: Optional[str] = None, cwd: Optional[str] = None
) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    """Return a structured block payload when launching another Astra lane exceeds the configured cap."""
    if not is_astra_lane_request(template=template, model=model):
        return None
    allowed, active, cap, addrs = check_astra_concurrency(hc_bin, cwd=cwd)
    if allowed:
        return None
    addr_txt = ", ".join(addrs) if addrs else "live"
    return {
        "ok": False,
        "blocked": True,
        "policy": "astra-concurrency-limit",
        "activeAstraLanes": active,
        "maxAstraLanes": cap,
        "activeAddresses": addrs,
        "error": (
            f"Astra concurrency limit reached ({active}/{cap} active: {addr_txt}). "
            "Wait for an active Astra lane to finish, delegate to `codex-sol`/`codex-quick`, "
            "or run natively on `agy` (`gemini-4-carbon-high`/`claude-opus-5-5-high`)."
        ),
    }


def cap_astra_slots(
    n: int, base_slot: Dict[str, object], sol_model: str, cwd: Optional[str] = None  # noqa: OBJECT_OK
) -> Optional[Tuple[List[Dict[str, object]], Dict[str, int], int]]:  # noqa: OBJECT_OK
    """Cap multi-task Astra allocations to `get_astra_concurrency_cap()`, overflowing extra slots to `codex-sol`."""
    if base_slot.get("harness") != "codex" or not is_astra_lane_request(
        template=str(base_slot.get("template") or ""), model=str(base_slot.get("model") or "")
    ):
        return None
    cap = get_astra_concurrency_cap(cwd=cwd)
    if cap is None or n <= cap:
        return None
    sol_slot: Dict[str, object] = {"harness": "codex", "model": sol_model, "effort": "high", "template": "codex-sol"}  # noqa: OBJECT_OK
    slots: List[Dict[str, object]] = [  # noqa: OBJECT_OK
        {"index": i + 1, **(base_slot if i < cap else sol_slot)} for i in range(n)
    ]
    return slots, {"codex": n, "codex_astra": cap, "codex_sol": n - cap}, cap


def summarize_model_policy(path: Optional[str] = None, cwd: Optional[str] = None) -> ModelPolicySummary:
    """Summarize unified OD-3 config model profile, Astra targets, and concurrency caps."""
    cfg, _ = omo_config.load_omo_config(path, cwd=cwd)
    prof = cfg.get("model_profile")
    has_targets = isinstance(cfg.get("categories"), dict) or isinstance(cfg.get("agents"), dict) or os.path.isfile(omo_config.config_path(path))
    return {
        "modelProfile": prof.strip() if isinstance(prof, str) and prof.strip() else None,
        "astraTargets": _declared_astra_targets(cfg) if has_targets else sorted(DEFAULT_ASTRA_TARGETS),
        "astraMaxConcurrency": get_astra_concurrency_cap(path=path, cwd=cwd),
        "modelConcurrency": get_model_concurrency_map(path=path, cwd=cwd),
    }


def provider_harness(providers: Tuple[str, ...]) -> Optional[str]:
    """Return the local CLI harness serving any of an OmO chain entry's providers, or None."""
    for harness, names in _PROVIDER_HARNESS:
        if any(p in names for p in providers):
            return harness
    return None


def map_omo_model_to_harness(model_ref: str, effort: Optional[str], role: str) -> Optional[HarnessMapping]:
    """Map an OmO model slug (e.g. `cpa/gpt-6.2-sol`) to a local CLI harness, exact Codex slug, and template."""
    raw_slug = (model_ref.split("/", 1)[1] if "/" in model_ref else model_ref).strip()
    base_slug, tier = split_codex_fast_slug(raw_slug)
    slug, low = base_slug or raw_slug, (base_slug or raw_slug).lower()
    is_ro = role in ("reviewer", "architect", "researcher")
    if "astra" in low:
        return {"harness": "codex", "model": slug, "effort": effort, "template": "codex-reviewer" if is_ro else "codex-astra", "rawModel": model_ref, "serviceTier": tier}
    if "-sol" in low or low == "sol":
        return {"harness": "codex", "model": slug, "effort": effort, "template": "codex-sol-fast" if tier == "fast" else "codex-sol", "rawModel": model_ref, "serviceTier": tier}
    if "luna" in low:
        return {"harness": "codex", "model": slug, "effort": effort, "template": "codex-quick-fast" if tier == "fast" else "codex-quick", "rawModel": model_ref, "serviceTier": tier}
    if "fable" in low:
        tmpl = "claude-architect" if role == "architect" else ("claude-reviewer" if role == "reviewer" else "claude-fable")
        return {"harness": "claude", "model": "fable", "effort": effort, "template": tmpl, "rawModel": model_ref, "serviceTier": None}
    if "opus" in low:
        tmpl = "claude-architect" if role == "architect" else ("claude-reviewer" if role == "reviewer" else "claude-opus")
        return {"harness": "claude", "model": "opus", "effort": effort, "template": tmpl, "rawModel": model_ref, "serviceTier": None}
    if "sonnet" in low:
        tmpl = "claude-reviewer" if role == "reviewer" else "claude-worker"
        return {"harness": "claude", "model": "sonnet", "effort": effort, "template": tmpl, "rawModel": model_ref, "serviceTier": None}
    if "haiku" in low:
        return {"harness": "claude", "model": "haiku", "effort": effort, "template": "claude-quick", "rawModel": model_ref, "serviceTier": None}
    if low.startswith("gemini"):
        agy_m = slug.strip() if low.startswith(("gemini-4-carbon", "gemini-4-neon", "gemini-helium", "gemini-4-hydrogen", "gemini-pro-orchestrator")) else "gemini-4-carbon-high"
        return {"harness": "agy", "model": agy_m, "effort": effort, "template": "agy-carbon" if "carbon" in agy_m.lower() else "agy-orch", "rawModel": model_ref, "serviceTier": None}
    return None


def get_allowed_providers(path: Optional[str] = None, cwd: Optional[str] = None) -> Optional[List[str]]:
    """Return non-empty `task.allowedProviders` patterns from `omo.jsonc`, or `None` when unset."""
    cfg, _ = omo_config.load_omo_config(path, cwd=cwd)
    task = cfg.get("task")
    raw = task.get("allowedProviders") if isinstance(task, dict) else None
    if not isinstance(raw, list):
        return None
    cleaned = [str(x).strip() for x in raw if isinstance(x, str) and str(x).strip()]
    return cleaned or None


def provider_matches_allowed(provider: str, allowed: List[str]) -> bool:
    """Match `provider` against `task.allowedProviders` patterns (case-insensitive `*` globs)."""
    low = provider.strip().lower()
    return any(fnmatch.fnmatchcase(low, pat.strip().lower()) for pat in allowed if pat.strip())


def harness_allowed_by_providers(harness: Optional[str], allowed: List[str]) -> bool:
    """Return True if any provider mapped to `harness` (or the harness alias) matches `allowed`."""
    if not harness:
        return False
    h = harness.strip().lower()
    cands = {h}
    for hname, names in _PROVIDER_HARNESS:
        if hname == h:
            cands.update(names)
    return any(provider_matches_allowed(p, allowed) for p in cands)


def resolve_jsonc_candidate(category: Optional[str], role: str, path: Optional[str] = None) -> Optional[ResolvedJsoncCandidate]:
    """Pick the first locally runnable entry of OmO's effective chain (omo.jsonc override, else omo-ai default)."""
    if not category:
        return None
    allowed = get_allowed_providers(path=path)
    chain = effective_chain(category, path)
    for entry in chain.entries:
        mapped = map_omo_model_to_harness(entry.model, entry.reasoning, role)
        if mapped is None:
            continue
        if entry.providers and provider_harness(entry.providers) != mapped["harness"]:
            continue
        if allowed:
            if entry.providers:
                if not any(provider_matches_allowed(p, allowed) for p in entry.providers):
                    continue
            elif not harness_allowed_by_providers(mapped["harness"], allowed):
                continue
        return {**mapped, "source": chain.source}
    return None
