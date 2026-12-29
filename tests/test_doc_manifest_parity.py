"""Parity assertions between docs, manifests, MCP configs, and live repo inventories."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
NATIVE_ROOT = REPO_ROOT / "plugins" / "omo-native"
BUNDLE_ROOT = REPO_ROOT / "plugins" / "omo-bundle"
AGENTS_MD = REPO_ROOT / "AGENTS.md"
README_MD = REPO_ROOT / "README.md"
RULES_MD = NATIVE_ROOT / "rules" / "AGENTS.md"

STALE_TOKENS: Tuple[str, ...] = ("v2.26.0", "v2.18.0", "v2.29.2", "v2.30.0", "v2.31.0", "5.1.130", "5.1.101", "11 MCP")
MCP_TOTAL_RE = re.compile(r"\b(\d+)\s+(?:local/remote\s+)?MCP(?:\s+servers|s)?\b")


def _load_json(path: Path) -> Dict[str, object]:
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), f"Expected JSON object in {path}"
    return data


def _mcp_server_count(mcp_config: Path) -> int:
    data = _load_json(mcp_config)
    servers = data.get("mcpServers")
    assert isinstance(servers, dict), f"Expected mcpServers object in {mcp_config}"
    return len(servers)


def test_plugin_manifest_versions_match() -> None:
    native_ver = _load_json(NATIVE_ROOT / "plugin.json").get("version")
    bundle_ver = _load_json(BUNDLE_ROOT / "plugin.json").get("version")
    assert isinstance(native_ver, str) and native_ver
    assert native_ver == bundle_ver, f"omo-native ({native_ver}) != omo-bundle ({bundle_ver})"
    assert native_ver == "4.1.0", f"Expected v4.1.0 manifest version, got {native_ver!r}"


def test_mcp_counts_match_manifests_and_docs() -> None:
    native_mcps = _mcp_server_count(NATIVE_ROOT / "mcp_config.json")
    bundle_mcps = _mcp_server_count(BUNDLE_ROOT / "mcp_config.json")
    total_mcps = native_mcps + bundle_mcps
    assert total_mcps == 12, f"Expected 12 combined MCP servers, got {native_mcps} + {bundle_mcps}"

    native_desc = str(_load_json(NATIVE_ROOT / "plugin.json").get("description") or "")
    assert f"{native_mcps} MCP servers" in native_desc

    if AGENTS_MD.is_file():
        agents_text = AGENTS_MD.read_text(encoding="utf-8")
        assert f"{native_mcps} MCPs" in agents_text

    readme_text = README_MD.read_text(encoding="utf-8")
    assert f"{native_mcps} MCP servers" in readme_text
    assert f"{bundle_mcps} MCPs" in readme_text
    readme_total_hits = [int(m.group(1)) for m in MCP_TOTAL_RE.finditer(readme_text) if int(m.group(1)) not in (native_mcps, bundle_mcps)]
    assert readme_total_hits, "Expected combined MCP count claims in README.md"
    assert all(n == total_mcps for n in readme_total_hits), f"README.md MCP claims mismatch: {readme_total_hits} vs {total_mcps}"
    assert f"{total_mcps} local/remote MCP servers" in readme_text

    rules_text = RULES_MD.read_text(encoding="utf-8")
    rules_hits = [int(m.group(1)) for m in MCP_TOTAL_RE.finditer(rules_text)]
    assert rules_hits, "Expected combined MCP count claims in plugins/omo-native/rules/AGENTS.md"
    assert all(n == total_mcps for n in rules_hits), f"rules/AGENTS.md MCP claims mismatch: {rules_hits} vs {total_mcps}"


def test_live_inventory_counts_and_no_stale_doc_tokens() -> None:
    agent_count = len(list((NATIVE_ROOT / "agents").glob("*.md")))
    skill_count = len(list((NATIVE_ROOT / "skills").glob("*/SKILL.md")))
    script_count = len(list((NATIVE_ROOT / "scripts").glob("*.py")))
    hook_count = len(_load_json(NATIVE_ROOT / "hooks.json"))
    template_count = len(list((REPO_ROOT / "templates" / "herdr-core").glob("*.md")))

    assert agent_count == 31, f"Expected 31 agents, got {agent_count}"
    assert skill_count == 40, f"Expected 40 skills, got {skill_count}"
    assert script_count == 124, f"Expected 124 native scripts, got {script_count}"
    assert hook_count == 5, f"Expected 5 hooks, got {hook_count}"
    assert template_count == 17, f"Expected 17 hc templates, got {template_count}"

    native_desc = str(_load_json(NATIVE_ROOT / "plugin.json").get("description") or "")
    assert f"{agent_count} clean-room MIT subagents" in native_desc
    assert f"{skill_count} native skills" in native_desc

    readme_text = README_MD.read_text(encoding="utf-8")
    assert f"{script_count} Python modules" in readme_text
    scripts_agents_md = NATIVE_ROOT / "scripts" / "AGENTS.md"
    if scripts_agents_md.is_file():
        assert f"{script_count} Python modules" in scripts_agents_md.read_text(encoding="utf-8")
    rules_text = RULES_MD.read_text(encoding="utf-8")
    docs: List[Tuple[str, str]] = [
        ("README.md", readme_text),
        ("plugins/omo-native/rules/AGENTS.md", rules_text),
        ("plugins/omo-native/plugin.json", native_desc),
    ]
    if AGENTS_MD.is_file():
        agents_text = AGENTS_MD.read_text(encoding="utf-8")
        assert f"{agent_count} subagents" in agents_text
        assert f"{skill_count} native skills" in agents_text
        assert f"{agent_count} agents, {skill_count} skills, {hook_count} hooks" in agents_text
        assert f"{script_count} scripts" in agents_text
        assert f"{template_count} persistent `hc` agent templates" in agents_text
        docs.insert(0, ("AGENTS.md", agents_text))
    for label, text in docs:
        for stale in STALE_TOKENS:
            assert stale not in text, f"Stale token {stale!r} found in {label}"
