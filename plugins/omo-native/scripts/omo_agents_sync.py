#!/usr/bin/env python3
"""Deterministic compiler & auditor mapping OmO 5.1.99 agents to native `agy` agents.

Compiles 21 OmO-derived subagents alongside 10 hand-authored specialists
(31 native `agy` subagents total, zero custom `mainAgent` overrides) and
validates all 31 frontmatters against the Antigravity CLI tool registry
(`VALID_AGY_TOOLS`).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from typing import Dict, Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT: Final[str] = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config  # noqa: E402
from agent_frontmatter import (  # noqa: E402, F401
    VALID_AGY_MODELS,
    VALID_AGY_TOOLS,
    AgentRenderSpec,
    audit_agent_markdown,
    render_agent_markdown,
)
from omo_agent_specs import (  # noqa: E402, F401
    AGENT_SPECS,
    AGY_NATIVE_BINDINGS_PREAMBLE,
    PERSONA_SPECS,
)
from omo_catalog_data import (  # noqa: E402
    ALIAS_AGENT_NAMES,
    CATEGORY_AGENT_NAMES,
    CROSS_HARNESS_AGENT_NAMES,
    CURATED_AGENT_NAMES,
    LEGACY_AGENT_NAMES,
    MEMORY_PERSONA_NAMES,
    UTILITY_AGENT_NAMES,
)
from omo_harness_catalog import all_expected_native_agents, omo_ai_root  # noqa: E402
from omo_js_extract import extract_from_omo_task, extract_personas  # noqa: E402

MANIFEST_FILENAME: Final[str] = ".synced-omo-agents.json"


class SyncReport(TypedDict):
    ok: bool
    agents_dir: str
    manifest_path: str
    omo_version: Optional[str]
    agents_synced: int
    generated_agents: List[str]
    written: List[str]
    unchanged: List[str]
    hand_authored: List[str]
    total_agents: int
    warnings: List[str]


class AuditReport(TypedDict):
    ok: bool
    status: str
    agents_dir: str
    expected_total: int
    present_total: int
    missing_agents: List[str]
    drifted_agents: List[str]
    frontmatter_errors: List[str]
    warnings: List[str]


def _compile_all_agents(omo_root: str) -> Tuple[Dict[str, str], List[str]]:
    ext_dir = os.path.join(omo_root, "plugin", "extensions")
    var_candidates = {k: v.var_candidates for k, v in AGENT_SPECS.items() if v.var_candidates}
    task_extracted, task_warnings = extract_from_omo_task(os.path.join(ext_dir, "omo-task.js"), var_candidates)
    persona_extracted, persona_warnings = extract_personas(ext_dir, PERSONA_SPECS)

    rendered: Dict[str, str] = {}

    for name in CURATED_AGENT_NAMES:
        spec = AGENT_SPECS[name]
        info = task_extracted.get(name) or {"description": f"OmO curated subagent: {name}", "prompt": f"Role: {name}."}
        body = f"# {name}\n\n{info.get('prompt', '')}\n\n{AGY_NATIVE_BINDINGS_PREAMBLE}"
        tier = agy_omo_config.get_subagent_tier(name, spec.model)
        rendered[name] = render_agent_markdown(
            AgentRenderSpec(name, info.get("description", name), tier, False, True, spec.tools, body)
        )

    for cat in CATEGORY_AGENT_NAMES:
        spec = AGENT_SPECS[cat]
        info = task_extracted.get(cat) or {
            "description": f"OmO category specialist: {cat}",
            "callerGuidance": "",
            "prompt": f"You are executing a `{cat}` category assignment.",
        }
        guidance = info.get("callerGuidance") or ""
        guidance_block = f"\n## Selection Guidance\n{guidance}\n" if guidance else ""
        body = f"# {cat} (OmO Category Specialist)\n\n{info.get('prompt', '')}\n{guidance_block}\n{AGY_NATIVE_BINDINGS_PREAMBLE}"
        tier = agy_omo_config.get_subagent_tier(cat, spec.model)
        rendered[cat] = render_agent_markdown(
            AgentRenderSpec(cat, info.get("description", cat), tier, False, True, spec.tools, body)
        )

    for persona in MEMORY_PERSONA_NAMES:
        spec = AGENT_SPECS[persona]
        pinfo = persona_extracted.get(persona) or {"description": PERSONA_SPECS[persona].default_desc, "prompt": f"# {persona}\n"}
        note = "\n> **Strict Read-Only Rule**: Never create, edit, or delete files or execute shell commands.\n" if persona == "kibitzer" else ""
        body = f"# {persona} (OmO Memory Persona)\n{note}\n{pinfo.get('prompt', '')}\n\n{AGY_NATIVE_BINDINGS_PREAMBLE}"
        tier = agy_omo_config.get_subagent_tier(persona, spec.model)
        rendered[persona] = render_agent_markdown(
            AgentRenderSpec(persona, pinfo.get("description", persona), tier, False, True, spec.tools, body)
        )

    return rendered, task_warnings + persona_warnings


def _installed_omo_version(root: str) -> Optional[str]:
    try:
        with open(os.path.join(root, "package.json"), encoding="utf-8") as f:
            ver = json.load(f).get("version")
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
    except (OSError, json.JSONDecodeError):
        return None


def sync_agents(agents_dir: Optional[str] = None, omo_root: Optional[str] = None) -> SyncReport:
    """Compile and write all 21 OmO-derived native `agy` subagents and update `.synced-omo-agents.json`."""
    target_dir = os.path.abspath(agents_dir or os.path.join(PLUGIN_ROOT, "agents"))
    root = omo_ai_root(omo_root)
    os.makedirs(target_dir, exist_ok=True)

    compiled, warnings = _compile_all_agents(root)
    digests: Dict[str, str] = {}
    written: List[str] = []
    unchanged: List[str] = []

    for name, content in sorted(compiled.items()):
        path = os.path.join(target_dir, f"{name}.md")
        digests[name] = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
        existing: Optional[str] = None
        if os.path.isfile(path):
            with open(path, encoding="utf-8", errors="ignore") as f:
                existing = f.read()
        if existing == content:
            unchanged.append(name)
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            written.append(name)

    for legacy in LEGACY_AGENT_NAMES:
        legacy_path = os.path.join(target_dir, f"{legacy}.md")
        if os.path.isfile(legacy_path):
            os.remove(legacy_path)

    hand_pool = set(CROSS_HARNESS_AGENT_NAMES) | set(ALIAS_AGENT_NAMES) | set(UTILITY_AGENT_NAMES)
    hand_authored = sorted(n for n in hand_pool if os.path.isfile(os.path.join(target_dir, f"{n}.md")))
    omo_ver = _installed_omo_version(root)
    manifest = {
        "omo_version": omo_ver,
        "generated_agents": sorted(compiled.keys()),
        "hand_authored_agents": hand_authored,
        "total_agents": len(compiled) + len(hand_authored),
        "digests": digests,
    }
    manifest_path = os.path.join(os.path.dirname(target_dir), MANIFEST_FILENAME)
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)
        f.write("\n")

    return {
        "ok": not warnings,
        "agents_dir": target_dir,
        "manifest_path": manifest_path,
        "omo_version": omo_ver,
        "agents_synced": len(compiled),
        "generated_agents": sorted(compiled.keys()),
        "written": written,
        "unchanged": unchanged,
        "hand_authored": hand_authored,
        "total_agents": len(compiled) + len(hand_authored),
        "warnings": warnings,
    }


def audit_agents(agents_dir: Optional[str] = None, omo_root: Optional[str] = None) -> AuditReport:
    """Validate all 31 expected native subagents exist, match OmO source, and obey tool contracts."""
    target_dir = os.path.abspath(agents_dir or os.path.join(PLUGIN_ROOT, "agents"))
    root = omo_ai_root(omo_root)
    compiled, warnings = _compile_all_agents(root)
    expected = set(all_expected_native_agents())
    present = {
        os.path.splitext(f)[0]
        for f in (os.listdir(target_dir) if os.path.isdir(target_dir) else [])
        if f.endswith(".md")
    }
    missing = sorted(expected - present)
    drifted: List[str] = []
    fm_errors: List[str] = []

    for name in sorted(expected & present):
        path = os.path.join(target_dir, f"{name}.md")
        with open(path, encoding="utf-8", errors="ignore") as f:
            content = f.read()
        if name in compiled and content != compiled[name]:
            drifted.append(name)
        fm_audit = audit_agent_markdown(name, content)
        if not fm_audit["ok"]:
            fm_errors.extend(fm_audit["errors"])

    legacy_present = sorted(n for n in LEGACY_AGENT_NAMES if n in present)
    if legacy_present:
        warnings.append(f"Legacy agent file(s) still present: {', '.join(legacy_present)}")
    ok = not missing and not drifted and not fm_errors and not warnings
    status = "ok" if ok else ("frontmatter_error" if fm_errors else "drift_detected")
    return {
        "ok": ok,
        "status": status,
        "agents_dir": target_dir,
        "expected_total": len(expected),
        "present_total": len(present),
        "missing_agents": missing,
        "drifted_agents": sorted(drifted),
        "frontmatter_errors": fm_errors,
        "warnings": warnings,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile and audit OmO 5.1.99 -> Antigravity native agents.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--sync", action="store_true", help="Compile & write all OmO-derived native agents.")
    group.add_argument("--audit", action="store_true", help="Audit native agents against installed omo-ai.")
    parser.add_argument("--agents-dir", default=None, help="Override target agents directory.")
    parser.add_argument("--omo-root", default=None, help="Override omo-ai installation root.")
    args = parser.parse_args()

    res = sync_agents(args.agents_dir, args.omo_root) if args.sync else audit_agents(args.agents_dir, args.omo_root)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
