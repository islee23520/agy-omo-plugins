#!/usr/bin/env python3
"""OmO `~/.omo/omo.jsonc` model-matching policy: map configured model slugs onto local CLI harnesses."""
from __future__ import annotations

import os
import sys
from typing import Final, List, Optional

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

import omo_config

DEFAULT_ASTRA_TARGETS: Final[frozenset[str]] = frozenset({
    "ultrabrain", "deep-high", "omo-native-gate-reviewer", "gate-reviewer", "plan-reviewer",
})


class ModelPolicySummary(TypedDict):
    modelProfile: Optional[str]
    astraTargets: List[str]


class ResolvedJsoncCandidate(TypedDict):
    harness: str
    model: str
    effort: Optional[str]
    template: str
    rawModel: str


def is_astra_model(name: Optional[str]) -> bool:
    """Return True when a model ref or template name targets GPT Astra."""
    return bool(name and "astra" in str(name).strip().lower())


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


def summarize_model_policy(path: Optional[str] = None) -> ModelPolicySummary:
    """Summarize `~/.omo/omo.jsonc` model profile and Astra-routed targets (guide defaults when absent)."""
    cfg_file = omo_config.config_path(path)
    cfg, _ = omo_config.load_omo_config(cfg_file)
    prof = cfg.get("model_profile")
    return {
        "modelProfile": prof.strip() if isinstance(prof, str) and prof.strip() else None,
        "astraTargets": _declared_astra_targets(cfg) if os.path.isfile(cfg_file) else sorted(DEFAULT_ASTRA_TARGETS),
    }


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
    """Pick the first locally runnable harness candidate from `~/.omo/omo.jsonc`."""
    if not category:
        return None
    entries = omo_config.get_target_models(category, path)
    if not entries:
        return None
    for entry in entries:
        mapped = map_omo_model_to_harness(entry["model"], entry["reasoning"], role)
        if mapped is not None:
            return mapped
    return None
