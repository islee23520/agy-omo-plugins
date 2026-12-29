#!/usr/bin/env python3
"""Canonical standalone v4.0 MIT subsystem catalog and native Antigravity (`agy`) audit."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final, List, Optional

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402
from omo_catalog_data import (  # noqa: E402, F401
    AGENT_ALIASES,
    ALIAS_AGENT_NAMES,
    CATEGORY_AGENT_NAMES,
    CROSS_HARNESS_AGENT_NAMES,
    CURATED_AGENT_NAMES,
    EXTENSION_CLASSIFICATION,
    MEMORY_PERSONA_NAMES,
    NATIVE_OWNED_COMPONENTS,
    ORCHESTRATOR_AGENT_NAMES,
    POLICY_OVERRIDES,
    RUNTIME_CLASSIFICATION,
    SKILL_CLASSIFICATION,
    UTILITY_AGENT_NAMES,
    CatalogEntry,
    PolicyOverride,
)


class AgentCatalogSection(TypedDict):
    orchestrator: List[str]
    curated: List[str]
    categories: List[str]
    memory_personas: List[str]
    cross_harness: List[str]
    aliases: List[str]
    utility: List[str]
    legacy_name_map: Dict[str, str]
    expected_total: int
    all: List[str]


class ExtensionCatalogSection(TypedDict):
    live_count: int
    classified: Dict[str, CatalogEntry]
    tier_counts: Dict[str, int]
    unclassified: List[str]


class SkillCatalogSection(TypedDict):
    live_count: int
    classified: Dict[str, CatalogEntry]
    tier_counts: Dict[str, int]


class ConditionalSkillCatalogSection(TypedDict):
    live_count: int
    unclassified: List[str]


class CatalogReport(TypedDict):
    ok: bool
    omo_root: str
    agents: AgentCatalogSection
    extensions: ExtensionCatalogSection
    runtimes: ExtensionCatalogSection
    runtime_files: List[str]
    skills: SkillCatalogSection
    conditional_skills: ConditionalSkillCatalogSection
    native_owned_components: Dict[str, CatalogEntry]
    policy_overrides: List[PolicyOverride]


def omo_ai_root(override: Optional[str] = None) -> str:
    """Resolve the active global `omo-ai` installation directory."""
    if override and override.strip():
        return override.strip()
    return omo_paths.resolve_omo_root()


def normalize_agent_alias(name: str) -> str:
    """Normalize legacy `omo-senpi-*` aliases to canonical `omo-native-*` names."""
    cleaned = str(name or "").strip()
    return AGENT_ALIASES.get(cleaned, cleaned)


def all_expected_native_agents() -> List[str]:
    """Return sorted list of all 31 expected native `agy` subagents for `omo-native`."""
    return sorted(
        set(ORCHESTRATOR_AGENT_NAMES)
        | set(CURATED_AGENT_NAMES)
        | set(CATEGORY_AGENT_NAMES)
        | set(MEMORY_PERSONA_NAMES)
        | set(CROSS_HARNESS_AGENT_NAMES)
        | set(ALIAS_AGENT_NAMES)
        | set(UTILITY_AGENT_NAMES)
    )


def _tier_counts(entries: Dict[str, CatalogEntry]) -> Dict[str, int]:
    counts: Dict[str, int] = {
        "native_direct": 0,
        "service_reimplemented": 0,
        "cloud_only_classified": 0,
        "policy_restricted": 0,
    }
    for meta in entries.values():
        tier = meta.get("tier") or ""
        if tier in counts:
            counts[tier] += 1
    return counts


def _is_extension_entry(name: str) -> bool:
    if name.startswith("."):
        return False
    return name.endswith((".js", ".mjs", "-persona.md"))


def _list_live_extensions(directory: str) -> List[str]:
    if not os.path.isdir(directory):
        return []
    return sorted(e for e in os.listdir(directory) if _is_extension_entry(e))


def _list_live_dirs(directory: str, marker: Optional[str] = None) -> List[str]:
    if not os.path.isdir(directory):
        return []
    out: List[str] = []
    for entry in sorted(os.listdir(directory)):
        if entry.startswith("."):
            continue
        full = os.path.join(directory, entry)
        if not os.path.isdir(full):
            continue
        if marker and not os.path.isfile(os.path.join(full, marker)):
            continue
        out.append(entry)
    return out


def _list_live_files(directory: str) -> List[str]:
    if not os.path.isdir(directory):
        return []
    return sorted(
        entry
        for entry in os.listdir(directory)
        if not entry.startswith(".") and os.path.isfile(os.path.join(directory, entry))
    )


def build_catalog(omo_root: Optional[str] = None) -> CatalogReport:
    """Build the standalone v4.0 MIT classification catalog and audit local plugin subsystems."""
    root = omo_ai_root(omo_root)
    plugin_dir = os.path.join(root, "plugin")

    live_extensions = _list_live_extensions(os.path.join(plugin_dir, "extensions"))
    live_runtimes = _list_live_dirs(os.path.join(plugin_dir, "runtime"))
    live_skills = _list_live_dirs(os.path.join(plugin_dir, "skills"), marker="SKILL.md")
    live_cond = _list_live_dirs(os.path.join(plugin_dir, "skills-conditional"), marker="SKILL.md")

    unclassified_extensions = sorted(set(live_extensions) - set(EXTENSION_CLASSIFICATION))
    unclassified_runtimes = sorted(set(live_runtimes) - set(RUNTIME_CLASSIFICATION))
    unclassified_cond = sorted(set(live_cond) - set(SKILL_CLASSIFICATION))

    skill_entries: Dict[str, CatalogEntry] = {}
    for sk in live_skills:
        if sk in SKILL_CLASSIFICATION:
            skill_entries[sk] = SKILL_CLASSIFICATION[sk]
        else:
            skill_entries[sk] = {
                "tier": "native_direct",
                "nativeEquivalent": f"omo-bundle/skills/{sk}/SKILL.md",
                "notes": "Tracked clean-room MIT skill in omo-bundle",
            }

    expected_agents = all_expected_native_agents()
    import fabric_subsystems

    sub_audit = fabric_subsystems.audit_subsystems()
    mcp_audit = fabric_subsystems.audit_mcp_configs()
    return {
        "ok": not unclassified_extensions and not unclassified_runtimes and not unclassified_cond and bool(sub_audit.get("ok")) and bool(mcp_audit.get("ok")),
        "mode": "standalone-v4",
        "omo_root": root,
        "fabric_subsystems": sub_audit,
        "mcp_audit": mcp_audit,
        "agents": {
            "orchestrator": list(ORCHESTRATOR_AGENT_NAMES),
            "curated": list(CURATED_AGENT_NAMES),
            "categories": list(CATEGORY_AGENT_NAMES),
            "memory_personas": list(MEMORY_PERSONA_NAMES),
            "cross_harness": list(CROSS_HARNESS_AGENT_NAMES),
            "aliases": list(ALIAS_AGENT_NAMES),
            "utility": list(UTILITY_AGENT_NAMES),
            "legacy_name_map": dict(AGENT_ALIASES),
            "expected_total": len(expected_agents),
            "all": expected_agents,
        },
        "extensions": {
            "live_count": len(live_extensions),
            "classified": dict(EXTENSION_CLASSIFICATION),
            "tier_counts": _tier_counts(EXTENSION_CLASSIFICATION),
            "unclassified": unclassified_extensions,
        },
        "runtimes": {
            "live_count": len(live_runtimes),
            "classified": dict(RUNTIME_CLASSIFICATION),
            "tier_counts": _tier_counts(RUNTIME_CLASSIFICATION),
            "unclassified": unclassified_runtimes,
        },
        "runtime_files": _list_live_files(os.path.join(plugin_dir, "runtime")),
        "skills": {
            "live_count": len(live_skills),
            "classified": skill_entries,
            "tier_counts": _tier_counts(skill_entries),
        },
        "conditional_skills": {
            "live_count": len(live_cond),
            "unclassified": unclassified_cond,
        },
        "native_owned_components": dict(NATIVE_OWNED_COMPONENTS),
        "policy_overrides": list(POLICY_OVERRIDES),
    }


def main() -> int:
    """Print the JSON harness catalog to stdout."""
    catalog = build_catalog()
    print(json.dumps(catalog, indent=2, ensure_ascii=False))
    return 0 if catalog.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
