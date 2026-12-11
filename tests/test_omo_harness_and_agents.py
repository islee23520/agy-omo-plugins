from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Dict

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_frontmatter  # noqa: E402
import agent_routing  # noqa: E402
import omo_agents_sync  # noqa: E402
import omo_harness_catalog  # noqa: E402


def _create_synthetic_omo_root(tmp_path: Path) -> Path:
    root = tmp_path / "synthetic-omo-ai"
    ext = root / "plugin" / "extensions"
    rt = root / "plugin" / "runtime"
    skills = root / "plugin" / "skills"
    ext.mkdir(parents=True)
    rt.mkdir(parents=True)
    skills.mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"version": "5.1.99"}), encoding="utf-8")

    for filename in omo_harness_catalog.EXTENSION_CLASSIFICATION:
        fpath = ext / filename
        if filename.endswith("-persona.md"):
            persona = filename[: -len("-persona.md")]
            fpath.write_text(
                f"---\nname: {persona}\ndescription: \"Synthetic {persona} persona\"\n---\n\n# {persona}\nPersona body.\n",
                encoding="utf-8",
            )
        elif filename != "omo-task.js":
            fpath.write_text("// stub\n", encoding="utf-8")

    task_parts = [
        'var ck=`<Category_Context name="ultrabrain">Ultra</Category_Context>`;',
        'var pk=`<Category_Context name="deep-high">DeepH</Category_Context>`;',
        'var fk=`<Category_Context name="deep-low">DeepL</Category_Context>`;',
        'var mk=`<Category_Context name="unspecified-high">UnsH</Category_Context>`;',
    ]
    for name in omo_harness_catalog.CURATED_AGENT_NAMES:
        task_parts.append(f'{{name:"{name}",description:"Curated {name} specialist",prompt:"Execute {name}."}}')
    var_map = {"ultrabrain": "ck", "deep-high": "pk", "deep-low": "fk", "unspecified-high": "mk"}
    for cat in omo_harness_catalog.CATEGORY_AGENT_NAMES:
        ref = var_map.get(cat, f'`<Category_Context name="{cat}">Cat {cat}</Category_Context>`')
        task_parts.append(
            f'{{name:"{cat}",config:{{}},description:"Category {cat} agent",callerGuidance:"Use for {cat}.",promptAppend:{ref}}}'
        )
    (ext / "omo-task.js").write_text("\n".join(task_parts), encoding="utf-8")

    for rname in omo_harness_catalog.RUNTIME_CLASSIFICATION:
        (rt / rname).mkdir(parents=True, exist_ok=True)
    for sk in ("git", "github"):
        sdir = skills / sk
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "SKILL.md").write_text(f"---\nname: {sk}\ndescription: test\n---\n# {sk}\n", encoding="utf-8")
    return root


def _active_omo_root(tmp_path: Path) -> str:
    live = Path(omo_harness_catalog.omo_ai_root())
    if (live / "plugin" / "extensions" / "omo-task.js").is_file():
        return str(live)
    return str(_create_synthetic_omo_root(tmp_path))


def test_harness_catalog_classifies_omo_ai_without_gaps(tmp_path: Path) -> None:
    root = _active_omo_root(tmp_path)
    catalog = omo_harness_catalog.build_catalog(root)
    assert catalog["ok"] is True
    assert catalog["extensions"]["unclassified"] == []
    assert catalog["runtimes"]["unclassified"] == []
    assert catalog["agents"]["expected_total"] == 31
    assert catalog["agents"]["orchestrator"] == []
    assert "omo" not in catalog["agents"]["all"]
    assert "multimodal-looker" in catalog["agents"]["all"]


def test_sync_and_audit_all_31_subagents_and_reject_invalid_tools(tmp_path: Path) -> None:
    root = _active_omo_root(tmp_path)
    agents_dir = tmp_path / "agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    real_agents_dir = REPO_ROOT / "plugins" / "omo-native" / "agents"
    hand_names = (
        omo_harness_catalog.CROSS_HARNESS_AGENT_NAMES
        + omo_harness_catalog.ALIAS_AGENT_NAMES
        + omo_harness_catalog.UTILITY_AGENT_NAMES
    )
    for hand in hand_names:
        (agents_dir / f"{hand}.md").write_text((real_agents_dir / f"{hand}.md").read_text(encoding="utf-8"), encoding="utf-8")

    (agents_dir / "omo-orchestrator.md").write_text("---\nname: omo-orchestrator\n---\nlegacy\n", encoding="utf-8")
    (agents_dir / "omo.md").write_text("---\nname: omo\n---\nlegacy\n", encoding="utf-8")

    res = omo_agents_sync.sync_agents(agents_dir=str(agents_dir), omo_root=root)
    assert res["ok"] is True
    assert res["agents_synced"] == 21
    assert res["total_agents"] == 31
    assert not (agents_dir / "omo.md").exists()
    assert not (agents_dir / "omo-orchestrator.md").exists()
    assert (tmp_path / omo_agents_sync.MANIFEST_FILENAME).is_file()

    audit = omo_agents_sync.audit_agents(agents_dir=str(agents_dir), omo_root=root)
    assert audit["ok"] is True
    assert audit["missing_agents"] == []
    assert audit["drifted_agents"] == []
    assert audit["frontmatter_errors"] == []

    # Legacy custom mainAgent files lingering on disk must fail audit
    for legacy_name in ("omo-orchestrator", "omo"):
        (agents_dir / f"{legacy_name}.md").write_text(f"---\nname: {legacy_name}\n---\n", encoding="utf-8")
        stale_audit = omo_agents_sync.audit_agents(agents_dir=str(agents_dir), omo_root=root)
        assert stale_audit["ok"] is False
        assert any(legacy_name in w for w in stale_audit["warnings"])
        os.unlink(agents_dir / f"{legacy_name}.md")

    # Pin exact tools and verify all 31 pure subagents avoid rejected MCP bridge / legacy IDE names and mainAgent overrides
    for name in omo_harness_catalog.all_expected_native_agents():
        txt = (agents_dir / f"{name}.md").read_text(encoding="utf-8")
        fm, _body = agent_frontmatter.parse_agent_markdown(txt)
        assert fm["mainAgent"] is False
        assert fm["subagent"] is True
        tools = fm["tools"]
        assert isinstance(tools, list)
        assert set(tools) <= agent_frontmatter.VALID_AGY_TOOLS
        assert set(tools).isdisjoint(agent_frontmatter.FORBIDDEN_MCP_BRIDGE_TOOLS)
        assert set(tools).isdisjoint(agent_frontmatter.LEGACY_IDE_TOOLS)
        assert fm["inheritMcp"] is True
        assert fm["inheritCustomizations"] is True
        if name in ("facts", "kibitzer", "multimodal-looker"):
            assert tools == ["read_file", "send_message", "finish"]

    # Negative test: inject forbidden `call_mcp_tool` into one agent and confirm audit rejects it
    (agents_dir / "multimodal-looker.md").write_text(
        "---\nname: multimodal-looker\ndescription: \"Media distiller\"\nmodel: flash\n"
        "mainAgent: false\nsubagent: true\ntools:\n  - read_file\n  - call_mcp_tool\n"
        "inheritMcp: true\ninheritCustomizations: true\n---\n\n# Body\n",
        encoding="utf-8",
    )
    bad_audit = omo_agents_sync.audit_agents(agents_dir=str(agents_dir), omo_root=root)
    assert bad_audit["ok"] is False
    assert bad_audit["status"] == "frontmatter_error"
    assert any("call_mcp_tool" in err for err in bad_audit["frontmatter_errors"])

    # Drift detection: mutate compiled file and delete another
    (agents_dir / "explore.md").write_text("---\nname: explore\n---\n", encoding="utf-8")
    os.unlink(agents_dir / "dream.md")
    drifted = omo_agents_sync.audit_agents(agents_dir=str(agents_dir), omo_root=root)
    assert drifted["ok"] is False
    assert "dream" in drifted["missing_agents"]
    assert "explore" in drifted["drifted_agents"]


def test_agent_routing_covers_all_categories_curated_personas_and_multimodal(monkeypatch: pytest.MonkeyPatch) -> None:
    probe: Dict[str, agent_routing.ProbeEntry] = {
        "codex": {"installed": True, "usable": True, "reason": "ready"},
        "claude": {"installed": True, "usable": True, "reason": "ready"},
        "agy": {"installed": True, "usable": True, "reason": "ready"},
    }
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")

    for target in (
        list(omo_harness_catalog.CATEGORY_AGENT_NAMES)
        + list(omo_harness_catalog.CURATED_AGENT_NAMES)
        + list(omo_harness_catalog.MEMORY_PERSONA_NAMES)
        + list(omo_harness_catalog.UTILITY_AGENT_NAMES)
    ):
        res = agent_routing.resolve_route(category=target, fallback="cross", probe=probe)
        assert res["ok"] is True, f"Failed routing for {target}: {res}"

    alias_res = agent_routing.resolve_route(category="omo-senpi-gate-reviewer", fallback="cross", probe=probe)
    assert alias_res["ok"] is True
    assert alias_res["category"] == "omo-native-gate-reviewer"
    assert alias_res["role"] == "reviewer"

    table = agent_routing.routing_table()
    for cat, entry in table.items():
        assert entry["nativeAgyTier"] in {"pro", "inherit", "flash", "flash_lite"}, f"missing native tier for {cat}"
        assert str(entry["nativeAgyModel"]).startswith("gemini-4-"), f"missing native model for {cat}"
    for frontier_cat in (
        "visual-engineering",
        "ultrabrain",
        "architect",
        "deep-high",
        "artistry",
        "unspecified-high",
        "omo-native-code-reviewer",
        "gate-reviewer",
        "plan-consultant",
        "plan-reviewer",
    ):
        assert (table[frontier_cat]["nativeAgyTier"], table[frontier_cat]["nativeAgyModel"]) == ("pro", "gemini-4-carbon-high")
    for neon_cat in ("omo-native-qa-executor", "dream", "deep-low"):
        assert (table[neon_cat]["nativeAgyTier"], table[neon_cat]["nativeAgyModel"]) == ("inherit", "gemini-4-neon-medium")
    assert (table["quick"]["nativeAgyTier"], table["quick"]["nativeAgyModel"]) == ("flash", "gemini-4-hydrogen-medium")
    assert (table["explore"]["nativeAgyTier"], table["explore"]["nativeAgyModel"]) == ("flash_lite", "gemini-4-hydrogen-low")

    agy_ultra = agent_routing.resolve_route(category="ultrabrain", harness="agy", probe=probe)
    agy_low = agent_routing.resolve_route(category="deep-low", harness="agy", probe=probe)
    agy_quick = agent_routing.resolve_route(category="quick", harness="agy", probe=probe)
    assert (agy_ultra["harness"], agy_ultra["resolvedModel"], agy_ultra["recommendedTemplate"]) == ("agy", "gemini-4-carbon-high", "agy-carbon")
    assert (agy_low["harness"], agy_low["resolvedModel"], agy_low["recommendedTemplate"]) == ("agy", "gemini-4-neon-medium", "agy-orch")
    assert (agy_quick["harness"], agy_quick["resolvedModel"], agy_quick["recommendedTemplate"]) == ("agy", "gemini-4-hydrogen-medium", "agy-orch")
