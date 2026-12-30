"""Allowlist-based public repository hygiene gate & generic runtime capability discovery tests."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Set

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hook_pre_invoke  # noqa: E402
import runtime_capability_discovery as rcd  # noqa: E402

# Explicit public OSS allowlist — never embed private names as a denylist inside public tests.
ALLOWED_PUBLIC_GITHUB_REPOS: Set[str] = {
    "islee23520/agy-omo-plugins",
    "islee23520/fap",
    "sisyphuslabs/fap",
    "sisyphuslabs/fap-drivers",
    "sisyphuslabs/doriterm",
    "sisyphuslabs/omo-skills",
    "blackwell-systems/agent-lsp",
    "trycua/cua",
    "tencent/browserskill",
    "ast-grep/ast-grep",
    "cli/cli",
    "duckdb/duckdb",
    "anthropics/claude-code",
    "openai/codex",
    "code-yeongyu/oh-my-opencode",
    "code-yeongyu/oh-my-openagent",
    "minpeter/oh-my-opencode",
    "google-gemini/gemini-cli",
    "oven-sh/bun",
    "rust-lang/rust",
}
GITHUB_REPO_RE = re.compile(r"https?://(?:raw\.githubusercontent\.com|github\.com)/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")


def _declared_plugin_mcps() -> Set[str]:
    names: Set[str] = set()
    for plug in ("omo-native", "omo-bundle"):
        cfg = json.loads((REPO_ROOT / "plugins" / plug / "mcp_config.json").read_text(encoding="utf-8"))
        for srv in (cfg.get("mcpServers") or {}):
            names.add(srv)
            names.add(f"{plug}_{srv}")
    return names


def test_public_repo_github_urls_are_strictly_allowlisted() -> None:
    scan_paths = [
        REPO_ROOT / "README.md",
        REPO_ROOT / "AGENTS.md",
        REPO_ROOT / "DESIGN.md",
        *(REPO_ROOT / "docs").rglob("*.md"),
        *(REPO_ROOT / "plugins").rglob("*.md"),
        *(REPO_ROOT / "plugins").rglob("*.py"),
        *(REPO_ROOT / "plugins").rglob("*.json"),
    ]
    unexpected: list[str] = []
    for path in scan_paths:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in GITHUB_REPO_RE.finditer(text):
            slug = m.group(1).rstrip(".").lower()
            if slug.endswith(".git"):
                slug = slug[:-4]
            if slug.startswith(("owner/", "org/", "user/", "example/", "your-")):
                continue
            if slug not in ALLOWED_PUBLIC_GITHUB_REPOS:
                unexpected.append(f"{path.relative_to(REPO_ROOT)} -> {slug}")
    assert not unexpected, f"Unlisted GitHub repo URLs in public files: {unexpected}"


def test_public_skills_and_rules_reference_only_declared_plugin_mcps() -> None:
    declared = _declared_plugin_mcps()
    mcp_mention_re = re.compile(r"`([a-z][a-z0-9_-]{2,40})`\s+MCP\b")
    unexpected: list[str] = []
    generic_roles = {"skill_catalog", "knowledge_base", "design_audit", "secrets_vault", "image_gen", "external_memory"}
    for path in (*(REPO_ROOT / "plugins").rglob("SKILL.md"), *(REPO_ROOT / "plugins").rglob("rules/AGENTS.md")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in mcp_mention_re.finditer(text):
            srv = m.group(1)
            if srv not in declared and srv not in generic_roles:
                unexpected.append(f"{path.relative_to(REPO_ROOT)} -> {srv}")
    assert not unexpected, f"Undeclared MCP server referenced in public skills/rules: {unexpected}"


def test_runtime_capability_discovery_zero_output_on_clean_machine(tmp_path: Path) -> None:
    state: dict[str, object] = {}
    adv = rcd.format_pre_decision_advisory("Build a dashboard and check architecture docs", state, cwd=str(tmp_path), home=str(tmp_path))
    assert adv is None
    assert state == {}


def test_runtime_capability_discovery_classifies_routes_dedupes_and_resets_on_compaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp_dir = tmp_path / ".gemini" / "antigravity-cli" / "mcp"
    for srv, tools in (
        ("local-skills-srv", ("search_skills", "load_skill", "read_skill_file")),
        ("local-kb-srv", ("kb_search", "kb_grep", "kb_read", "kb_rules")),
        ("local-design-srv", ("auto_rubric", "check_code", "audit_states")),
        ("local-secrets-srv", ("secret_get", "secret_list")),
        ("local-img-srv", ("generate_image", "list_image_models")),
        ("disabled-kb-srv", ("kb_search", "kb_read")),
        ("omo-native_visualize", ("visualize_render", "visualize_lint")),
    ):
        sdir = mcp_dir / srv
        sdir.mkdir(parents=True)
        for tool in tools:
            (sdir / f"{tool}.json").write_text("{}", encoding="utf-8")

    cfg_p = tmp_path / ".gemini" / "config" / "mcp_config.json"
    cfg_p.parent.mkdir(parents=True)
    cfg_p.write_text(json.dumps({"mcpServers": {"disabled-kb-srv": {"disabled": True}}}), encoding="utf-8")

    routing_p = tmp_path / ".omo" / "capability-routing.json"
    routing_p.parent.mkdir(parents=True)
    routing_p.write_text(
        json.dumps({"version": 1, "rules": [{"id": "custom-gov", "match_keywords": ["procurement"], "servers": ["local-kb-srv"], "advice": "Run official procurement checklist."}]}),
        encoding="utf-8",
    )

    disc = rcd.discover_external_capabilities(home=str(tmp_path), cwd=str(tmp_path))
    assert "omo-native_visualize" not in disc["servers"]
    assert "disabled-kb-srv" not in disc["servers"]
    assert [s["name"] for s in disc["by_role"]["skill_catalog"]] == ["local-skills-srv"]
    assert [s["name"] for s in disc["by_role"]["knowledge_base"]] == ["local-kb-srv"]
    assert [s["name"] for s in disc["by_role"]["design_audit"]] == ["local-design-srv"]
    assert [s["name"] for s in disc["by_role"]["secrets_vault"]] == ["local-secrets-srv"]
    assert [s["name"] for s in disc["by_role"]["image_gen"]] == ["local-img-srv"]

    # Turn 1: general substantive prompt surfaces skill_catalog + knowledge_base once
    state: dict[str, object] = {}
    adv1 = rcd.format_pre_decision_advisory("Implement the next refactoring milestone", state, cwd=str(tmp_path), home=str(tmp_path))
    assert adv1 is not None
    assert "local-skills-srv" in adv1 and "local-kb-srv" in adv1
    assert "local-design-srv" not in adv1

    # Turn 2: same general domain emits nothing (deduplicated)
    assert rcd.format_pre_decision_advisory("Continue implementing the backend module", state, cwd=str(tmp_path), home=str(tmp_path)) is None

    # Turn 3: shift to UI/dashboard emits ONLY design_audit delta
    adv3 = rcd.format_pre_decision_advisory("Build an interactive dashboard UI", state, cwd=str(tmp_path), home=str(tmp_path))
    assert adv3 is not None and "local-design-srv" in adv3 and "local-skills-srv" not in adv3

    # Turn 4: custom local routing rule fires on keyword match
    adv4 = rcd.format_pre_decision_advisory("Prepare the procurement submission", state, cwd=str(tmp_path), home=str(tmp_path))
    assert adv4 is not None and "Run official procurement checklist." in adv4

    # Turn 5: compaction resets dedupe state so base capabilities re-surface cleanly
    adv5 = rcd.format_pre_decision_advisory("Resume work after compaction", state, cwd=str(tmp_path), compacted=True, home=str(tmp_path))
    assert adv5 is not None and "local-skills-srv" in adv5 and "local-kb-srv" in adv5

    # Trivial acknowledgments stay silent
    assert rcd.format_pre_decision_advisory("ok", {}, cwd=str(tmp_path), home=str(tmp_path)) is None

    # End-to-end PreInvocation hook injects for main session and stays silent for child subagents
    monkeypatch.setenv("AGY_MCP_SCHEMA_DIR", str(mcp_dir))
    monkeypatch.setenv("AGY_CAPABILITY_ROUTING_PATH", str(routing_p))
    monkeypatch.setattr(hook_pre_invoke.omo_config, "is_hook_disabled", lambda name, *_a, **_kw: name != "runtime-capabilities")
    monkeypatch.setattr(hook_pre_invoke.resume, "hook_state_path", lambda cid: str(tmp_path / f"{cid}.json"))
    out_main = hook_pre_invoke.process_pre_invoke({"conversationId": "c-cap-main", "cwd": str(tmp_path), "lastUserInput": "Design a new analytics dashboard"})
    assert "[omo-native runtime-capabilities]" in json.dumps(out_main)
    assert "local-design-srv" in json.dumps(out_main)
    out_sub = hook_pre_invoke.process_pre_invoke({"conversationId": "c-cap-sub", "cwd": str(tmp_path), "isSubagent": True, "lastUserInput": "Design a new analytics dashboard"})
    assert "[omo-native runtime-capabilities]" not in json.dumps(out_sub)
