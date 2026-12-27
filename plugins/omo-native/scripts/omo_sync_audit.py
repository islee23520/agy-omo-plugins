#!/usr/bin/env python3
"""Adapter, runtime, skill-link, agent, and desktop-engine alignment auditing."""
from __future__ import annotations

import importlib.util
import json
import os
import sys
from typing import Dict, Final, List, Optional, Set, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

KNOWN_RUNTIMES: Final[frozenset[str]] = frozenset({
    "agent-toolkit-sdk",
    "ast-grep-mcp",
    "bunshin-ts",
    "category-coverage",
    "dag",
    "lsp-daemon",
    "omo-sdk",
    "task-config",
    "thread-sdk",
})
EXCLUDED_SKILLS: Final[frozenset[str]] = frozenset({
    "browser",
    "give-me-tips",
    "onboarding",
    "ultimate-browsing",
    "ultimate-browser",
    "mass-ulw",
    "ulw-loop",
    "omo-relay",
    "visualize",
    "x-search",
})
NATIVE_BUNDLE_SKILLS: Final[frozenset[str]] = frozenset({"browser"})


class AuditSummary(TypedDict):
    omo_root: str
    installed_version: Optional[str]
    adapters: Dict[str, bool]
    broken_adapters: List[str]
    new_runtimes: List[str]
    removed_runtimes: List[str]
    skills_total: int
    unlinked_skills: List[str]
    stale_linked_skills: List[str]
    agents_total: Optional[int]
    missing_agents: List[str]
    drifted_agents: List[str]
    frontmatter_errors: List[str]
    unclassified_extensions: List[str]
    unclassified_conditional_skills: List[str]
    engine_path: Optional[str]
    engine_version: Optional[str]
    engine_matches_omo: bool
    status: str


class OmoAuditLoadError(Exception):
    """Raised when an adapter audit helper module cannot be loaded."""


def load_link_module(bundle_root: str, mod_name: str = "link_omo_skills_audit") -> Tuple[Set[str], Optional[str]]:
    """Return `(excluded_skills, error)` from `omo-bundle/scripts/link_omo_skills.py` if present."""
    link_script = os.path.join(bundle_root, "scripts", "link_omo_skills.py")
    if not os.path.isfile(link_script):
        return set(EXCLUDED_SKILLS), None
    try:
        spec = importlib.util.spec_from_file_location(mod_name, link_script)
        if spec is None or spec.loader is None:
            return set(EXCLUDED_SKILLS), f"cannot build spec for {link_script}"
        link_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(link_mod)
        exc = set(getattr(link_mod, "EXCLUDED", EXCLUDED_SKILLS)) | set(getattr(link_mod, "NATIVE_SKILLS", set()))
        exc.update(EXCLUDED_SKILLS)
        return exc, None
    except (OSError, ImportError, AttributeError) as err:
        return set(EXCLUDED_SKILLS), str(err)


def _expected_adapter_version(bundle_root: str) -> Optional[str]:
    comp_script = os.path.join(bundle_root, "scripts", "skill_compiler.py")
    if not os.path.isfile(comp_script):
        return None
    try:
        spec = importlib.util.spec_from_file_location("skill_compiler_audit", comp_script)
        if spec and spec.loader:
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            ver = getattr(mod, "ADAPTER_VERSION", None)
            return str(ver) if ver else None
    except (OSError, ImportError, AttributeError):
        return None
    return None


def _read_manifest_skills(
    manifest_path: str, installed_ver: Optional[str], expected_adapter_ver: Optional[str] = None
) -> Tuple[Set[str], Optional[str]]:
    try:
        with open(manifest_path, encoding="utf-8") as f:
            loaded = json.load(f)
    except (OSError, json.JSONDecodeError):
        return set(), None
    if isinstance(loaded, list):
        return {str(x) for x in loaded}, "list"
    if isinstance(loaded, dict):
        skills_list = loaded.get("skills")
        mode = str(loaded.get("mode") or "")
        ver_stale = mode in ("copy", "compiled") and bool(installed_ver) and loaded.get("version") != installed_ver
        adapter_stale = (
            mode == "compiled"
            and bool(expected_adapter_ver)
            and loaded.get("adapter_version") != expected_adapter_ver
        )
        if isinstance(skills_list, list) and not ver_stale and not adapter_stale:
            return {str(x) for x in skills_list}, mode or None
        return set(), mode or None
    return set(), None


def audit_skills(skills_dir: str, installed_ver: Optional[str], bundle_root: str) -> Tuple[Set[str], List[str], List[str]]:
    """Compare live `omo-ai/plugin/skills` against compiled/linked skills in `omo-bundle`."""
    excluded, _ = load_link_module(bundle_root)
    wanted_skills: Set[str] = set()
    if os.path.isdir(skills_dir):
        for entry in os.listdir(skills_dir):
            if entry in excluded or entry.startswith("."):
                continue
            sdir = os.path.join(skills_dir, entry)
            if os.path.isdir(sdir) and os.path.isfile(os.path.join(sdir, "SKILL.md")):
                wanted_skills.add(entry)

    exp_adapter = _expected_adapter_version(bundle_root)
    manifest_skills, mode = _read_manifest_skills(
        os.path.join(bundle_root, ".linked-omo-skills.json"), installed_ver, exp_adapter
    )
    bundle_skills_dir = os.path.join(bundle_root, "skills")
    live_linked = {
        name
        for name in wanted_skills
        if (
            os.path.isfile(os.path.join(bundle_skills_dir, name, "SKILL.md"))
            if mode == "compiled"
            else (os.path.islink(os.path.join(bundle_skills_dir, name)) or os.path.exists(os.path.join(bundle_skills_dir, name)))
        )
    }
    stale_on_disk = (
        {
            e
            for e in os.listdir(bundle_skills_dir)
            if os.path.lexists(os.path.join(bundle_skills_dir, e))
            and (e in (excluded - NATIVE_BUNDLE_SKILLS) or (e in NATIVE_BUNDLE_SKILLS and os.path.islink(os.path.join(bundle_skills_dir, e))))
        }
        if os.path.isdir(bundle_skills_dir)
        else set()
    )
    return wanted_skills, sorted(wanted_skills - (manifest_skills & live_linked)), sorted((manifest_skills - wanted_skills) | stale_on_disk)


def _resolve_omowright_entry(root: str) -> Optional[str]:
    """Return the first existing runnable `omowright` entry path, or `None`."""
    env_root = os.environ.get("OMOWRIGHT_ROOT", "").strip()
    candidates: List[str] = [os.path.join(env_root, "index.js")] if env_root else []
    candidates.extend([
        os.path.join(root, "plugin", "skills", "browser", "runtime", "omowright", "index.js"),
        os.path.join(root, "node_modules", "omowright", "src", "index.ts"),
        os.path.join(root, "node_modules", "omowright", "src", "index.js"),
        os.path.join(root, "node_modules", "omowright", "dist", "index.js"),
    ])
    return next((p for p in candidates if os.path.isfile(p)), None)


def compute_status(installed_ver: Optional[str], latest_ver: Optional[str], audit: AuditSummary) -> str:
    """Compute overall synchronization health status string."""
    if audit["broken_adapters"]:
        return "broken_adapter"
    if audit["new_runtimes"] or audit["removed_runtimes"] or audit["unlinked_skills"] or audit["stale_linked_skills"]:
        return "drift_detected"
    if (
        audit["missing_agents"]
        or audit["drifted_agents"]
        or audit["frontmatter_errors"]
        or audit["unclassified_extensions"]
        or audit["unclassified_conditional_skills"]
    ):
        return "drift_detected"
    if latest_ver and omo_paths.compare_semver(latest_ver, installed_ver) == 1:
        return "update_available"
    if not audit["engine_matches_omo"]:
        return "engine_outdated"
    return "ok"


def audit_adapters(
    root: str, installed_ver: Optional[str], bundle_root: str, latest_version: Optional[str] = None
) -> AuditSummary:
    """Inspect `omo-ai` runtime adapters, linked skills, agents, and `senpi-desktop-engine`."""
    plugin_dir = os.path.join(root, "plugin")
    required_paths = {
        "ast_grep_cli": os.path.join(plugin_dir, "runtime", "ast-grep-mcp", "cli.js"),
        "lsp_daemon_cli": os.path.join(plugin_dir, "runtime", "lsp-daemon", "dist", "cli.js"),
        "sessions_cli": os.path.join(plugin_dir, "skills", "coding-agent-sessions", "scripts", "cli.ts"),
        "omowright_mjs": os.path.join(plugin_dir, "skills", "browser", "scripts", "omowright.mjs"),
        "skills_dir": os.path.join(plugin_dir, "skills"),
    }
    adapters = {k: (os.path.isdir(p) if k == "skills_dir" else os.path.isfile(p)) for k, p in required_paths.items()}
    adapters["omowright_entry"] = _resolve_omowright_entry(root) is not None
    broken_adapters = [k for k, ok in adapters.items() if not ok]

    runtime_dir = os.path.join(plugin_dir, "runtime")
    present_runtimes = (
        {e for e in os.listdir(runtime_dir) if os.path.isdir(os.path.join(runtime_dir, e)) and not e.startswith(".")}
        if os.path.isdir(runtime_dir)
        else set()
    )
    new_runtimes = sorted(present_runtimes - KNOWN_RUNTIMES)
    removed_runtimes = sorted(KNOWN_RUNTIMES - present_runtimes) if present_runtimes else sorted(KNOWN_RUNTIMES)
    wanted_skills, unlinked_skills, stale_linked_skills = audit_skills(
        required_paths["skills_dir"], installed_ver, bundle_root
    )

    if SCRIPT_DIR not in sys.path:
        sys.path.insert(0, SCRIPT_DIR)
    import computer_use_mcp
    import omo_agents_sync
    import omo_harness_catalog

    engine_path = computer_use_mcp.find_engine()
    engine_ver = computer_use_mcp.installed_engine_version()
    engine_matches = bool(engine_path and installed_ver and engine_ver == installed_ver)

    has_extensions = os.path.isdir(os.path.join(plugin_dir, "extensions"))
    agents_dir = os.path.join(os.path.dirname(SCRIPT_DIR), "agents")
    agents_audit = omo_agents_sync.audit_agents(agents_dir=agents_dir, omo_root=root) if has_extensions else None
    catalog_summary = omo_harness_catalog.build_catalog(omo_root=root) if has_extensions else None

    audit: AuditSummary = {
        "omo_root": root,
        "installed_version": installed_ver,
        "adapters": adapters,
        "broken_adapters": broken_adapters,
        "new_runtimes": new_runtimes,
        "removed_runtimes": removed_runtimes,
        "skills_total": len(wanted_skills),
        "unlinked_skills": unlinked_skills,
        "stale_linked_skills": stale_linked_skills,
        "agents_total": agents_audit["present_total"] if agents_audit else None,
        "missing_agents": list(agents_audit["missing_agents"]) if agents_audit else [],
        "drifted_agents": list(agents_audit["drifted_agents"]) if agents_audit else [],
        "frontmatter_errors": list(agents_audit["frontmatter_errors"]) if agents_audit else [],
        "unclassified_extensions": list(catalog_summary["extensions"]["unclassified"]) if catalog_summary else [],
        "unclassified_conditional_skills": list(catalog_summary["conditional_skills"]["unclassified"]) if catalog_summary else [],
        "engine_path": engine_path,
        "engine_version": engine_ver,
        "engine_matches_omo": engine_matches,
        "status": "ok",
    }
    audit["status"] = compute_status(installed_ver, latest_version, audit)
    return audit
