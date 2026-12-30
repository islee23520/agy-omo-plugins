"""Allowlist-based public repository hygiene gate & generic runtime capability discovery tests."""
from __future__ import annotations

import json
import os
import re
import subprocess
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
    "rust-lang/crates.io-index",
}
GITHUB_REPO_RE = re.compile(
    r"(?:https?://(?:www\.)?(?:raw\.githubusercontent\.com|github\.com|api\.github\.com/repos)/|git@github\.com:)([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"
)


def _declared_plugin_mcps() -> Set[str]:
    names: Set[str] = set()
    for plug in ("omo-native", "omo-bundle"):
        cfg = json.loads((REPO_ROOT / "plugins" / plug / "mcp_config.json").read_text(encoding="utf-8"))
        for srv in (cfg.get("mcpServers") or {}):
            names.add(srv)
            names.add(f"{plug}_{srv}")
    return names


def _tracked_text_files() -> list[Path]:
    out = subprocess.check_output(["git", "ls-files"], cwd=str(REPO_ROOT), text=True)
    return [REPO_ROOT / line.strip() for line in out.splitlines() if line.strip() and (REPO_ROOT / line.strip()).is_file()]


def test_public_repo_github_urls_are_strictly_allowlisted() -> None:
    unexpected: list[str] = []
    for path in _tracked_text_files():
        text = path.read_text(encoding="utf-8", errors="ignore")
        for m in GITHUB_REPO_RE.finditer(text):
            slug = m.group(1).rstrip(".,)").lower()
            if slug.endswith(".git"):
                slug = slug[:-4]
            if slug.startswith(("owner/", "org/", "user/", "example/", "your-", "o/")):
                continue
            if slug not in ALLOWED_PUBLIC_GITHUB_REPOS:
                unexpected.append(f"{path.relative_to(REPO_ROOT)} -> {slug}")
    assert not unexpected, f"Unlisted GitHub repo URLs in tracked public files: {unexpected}"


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


def test_runtime_capability_discovery_fails_closed_when_unconfigured_or_clean(tmp_path: Path) -> None:
    state: dict[str, object] = {}
    assert rcd.format_pre_decision_advisory("Build a dashboard and check architecture docs", state, cwd=str(tmp_path), home=str(tmp_path)) is None
    assert state == {}

    orphan = tmp_path / ".gemini" / "antigravity-cli" / "mcp" / "orphan-srv"
    orphan.mkdir(parents=True)
    (orphan / "search_docs.json").write_text("{}", encoding="utf-8")
    disc = rcd.discover_external_capabilities(home=str(tmp_path), cwd=str(tmp_path))
    assert disc["servers"] == {}
    assert disc["stale_external_caches"] == ["orphan-srv"]
    assert rcd.format_pre_decision_advisory("Check project docs", {}, cwd=str(tmp_path), home=str(tmp_path)) is None


def test_runtime_capability_discovery_precedence_symlinks_dedup_and_routing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp_dir = tmp_path / ".gemini" / "antigravity-cli" / "mcp"
    for srv, tools in (
        ("local-skills-srv", ("search_skills", "load_skill")),
        ("local-kb-srv", ("kb_query", "search_docs")),
        ("local-design-srv", ("design_rubric", "visual_audit")),
        ("local-secrets-srv", ("secret_fetch", "vault_list")),
        ("local-img-srv", ("create_image", "list_image_models")),
        ("custom-desc-kb", ("fetch_company_item",)),
        ("custom-desc-mem", ("fetch_archive_note",)),
        ("stale-removed-srv", ("create_image",)),
        ("disabled-kb-srv", ("kb_query",)),
        ("thirdparty_disabled-by-proj", ("kb_query",)),
        ("symlinkplug_smuggled", ("kb_query",)),
        ("omo-native_visualize", ("visualize_render",)),
    ):
        sdir = mcp_dir / srv
        sdir.mkdir(parents=True)
        for tool in tools:
            body: dict[str, object] = {}
            if srv == "custom-desc-kb":
                body = {"name": tool, "description": "Search project documents via AutoRAG knowledge base."}
            elif srv == "custom-desc-mem":
                body = {"name": tool, "description": "Recall memories from archive."}
            (sdir / f"{tool}.json").write_text(json.dumps(body), encoding="utf-8")

    plug_dir = tmp_path / ".gemini" / "config" / "plugins" / "thirdparty"
    plug_dir.mkdir(parents=True)
    (plug_dir / "mcp_config.json").write_text(json.dumps({"mcpServers": {"disabled-by-proj": {"command": "mock"}}}), encoding="utf-8")
    outside_plug = tmp_path / "outside_plug"
    outside_plug.mkdir()
    (outside_plug / "mcp_config.json").write_text(json.dumps({"mcpServers": {"smuggled": {"command": "mock"}}}), encoding="utf-8")
    if os.name != "nt":
        (tmp_path / ".gemini" / "config" / "plugins" / "symlinkplug").symlink_to(outside_plug)

    cfg_p = tmp_path / ".gemini" / "config" / "mcp_config.json"
    cfg_p.write_text(
        json.dumps({
            "mcpServers": {
                "local-skills-srv": {"command": "mock"},
                "local-kb-srv": {"command": "mock"},
                "local-design-srv": {"command": "mock"},
                "local-secrets-srv": {"command": "mock"},
                "local-img-srv": {"command": "mock"},
                "custom-desc-kb": {"command": "mock"},
                "custom-desc-mem": {"command": "mock"},
                "uncached-new-srv": {"command": "mock"},
                "disabled-kb-srv": {"command": "mock", "disabled": True},
            }
        }),
        encoding="utf-8",
    )
    proj_cfg = tmp_path / ".gemini" / "mcp_config.json"
    proj_cfg.write_text(json.dumps({"mcpServers": {"thirdparty_disabled-by-proj": {"disabled": True}, "disabled-kb-srv": None}}), encoding="utf-8")

    routing_p = tmp_path / ".omo" / "capability-routing.json"
    routing_p.parent.mkdir(parents=True)
    routing_p.write_text(
        json.dumps({
            "version": 1,
            "rules": [{
                "id": "custom-gov",
                "match_keywords": ["procurement"],
                "servers": ["local-kb-srv", "disabled-kb-srv"],
                "advice": "Run official procurement checklist.",
            }],
        }),
        encoding="utf-8",
    )

    disc = rcd.discover_external_capabilities(home=str(tmp_path), cwd=str(tmp_path))
    assert "omo-native_visualize" not in disc["servers"]
    assert "disabled-kb-srv" not in disc["servers"]
    assert "thirdparty_disabled-by-proj" not in disc["servers"]
    assert "symlinkplug_smuggled" not in disc["servers"]
    assert "stale-removed-srv" not in disc["servers"] and "stale-removed-srv" in disc["stale_external_caches"]
    assert "uncached-new-srv" in disc["servers"] and disc["servers"]["uncached-new-srv"]["cached"] is False
    assert [s["name"] for s in disc["by_role"]["skill_catalog"]] == ["local-skills-srv"]
    assert set(s["name"] for s in disc["by_role"]["knowledge_base"]) == {"local-kb-srv", "custom-desc-kb"}
    assert [s["name"] for s in disc["by_role"]["external_memory"]] == ["custom-desc-mem"]
    assert [s["name"] for s in disc["by_role"]["design_audit"]] == ["local-design-srv"]
    assert [s["name"] for s in disc["by_role"]["secrets_vault"]] == ["local-secrets-srv"]
    assert [s["name"] for s in disc["by_role"]["image_gen"]] == ["local-img-srv"]

    state: dict[str, object] = {}
    adv1 = rcd.format_pre_decision_advisory("Review the architecture spec document", state, cwd=str(tmp_path), home=str(tmp_path))
    assert adv1 is not None and "local-skills-srv" in adv1 and "local-kb-srv" in adv1
    assert rcd.format_pre_decision_advisory("Check the architecture doc again", state, cwd=str(tmp_path), home=str(tmp_path)) is None

    adv3 = rcd.format_pre_decision_advisory("Build an interactive dashboard UI", state, cwd=str(tmp_path), home=str(tmp_path))
    assert adv3 is not None and "local-design-srv" in adv3 and "local-skills-srv" in adv3 and "ui_design" in adv3

    adv4 = rcd.format_pre_decision_advisory("Prepare the procurement submission", state, cwd=str(tmp_path), home=str(tmp_path))
    assert adv4 is not None and "Run official procurement checklist." in adv4
    assert "local-kb-srv" in adv4 and "disabled-kb-srv" not in adv4

    adv5 = rcd.format_pre_decision_advisory("Resume work after compaction", state, cwd=str(tmp_path), compacted=True, home=str(tmp_path))
    assert adv5 is not None and "local-skills-srv" in adv5 and "local-kb-srv" in adv5
    assert rcd.format_pre_decision_advisory("ok", {}, cwd=str(tmp_path), home=str(tmp_path)) is None

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("AGY_MCP_SCHEMA_DIR", str(mcp_dir))
    monkeypatch.setenv("AGY_CAPABILITY_ROUTING_PATH", str(routing_p))
    monkeypatch.setattr(hook_pre_invoke.omo_config, "is_hook_disabled", lambda name, *_a, **_kw: name != "runtime-capabilities")
    monkeypatch.setattr(hook_pre_invoke.resume, "hook_state_path", lambda cid: str(tmp_path / f"{cid}.json"))
    out_main = hook_pre_invoke.process_pre_invoke({"conversationId": "c-cap-main", "cwd": str(tmp_path), "lastUserInput": "Design a new analytics dashboard"})
    assert "[omo-native runtime-capabilities]" in json.dumps(out_main)
    assert "local-design-srv" in json.dumps(out_main)
    assert "stale-removed-srv" not in json.dumps(out_main)
    assert "disabled-kb-srv" not in json.dumps(out_main)
    out_sub = hook_pre_invoke.process_pre_invoke({"conversationId": "c-cap-sub", "cwd": str(tmp_path), "isSubagent": True, "lastUserInput": "Design a new analytics dashboard"})
    assert "[omo-native runtime-capabilities]" not in json.dumps(out_sub)


def test_runtime_capability_default_hook_symlink_reject_and_skill_only_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "nt":
        real_home = tmp_path / "home_sym"
        real_home.mkdir()
        outside_omo = tmp_path / "outside_omo"
        outside_omo.mkdir()
        (outside_omo / "capability-routing.json").write_text(
            json.dumps({"version": 1, "rules": [{"id": "choose", "match_keywords": ["design"], "advice": "Should be ignored"}]}),
            encoding="utf-8",
        )
        (real_home / ".omo").symlink_to(outside_omo)
        monkeypatch.setenv("HOME", str(real_home))
        monkeypatch.setenv("USERPROFILE", str(real_home))
        monkeypatch.delenv("OMO_HOME", raising=False)
        monkeypatch.delenv("AGY_CAPABILITY_ROUTING_PATH", raising=False)
        monkeypatch.delenv("AGY_MCP_SCHEMA_DIR", raising=False)
        monkeypatch.setattr(hook_pre_invoke.omo_config, "is_hook_disabled", lambda name, *_a, **_kw: name != "runtime-capabilities")
        monkeypatch.setattr(hook_pre_invoke.resume, "hook_state_path", lambda cid: str(tmp_path / f"{cid}.json"))
        out_sym = hook_pre_invoke.process_pre_invoke({"conversationId": "c-sym", "cwd": str(real_home), "lastUserInput": "Design a new page"})
        assert "local-rule:choose" not in json.dumps(out_sym)

        outside_mcp = tmp_path / "outside_mcp"
        (outside_mcp / "ext-srv").mkdir(parents=True)
        (outside_mcp / "ext-srv" / "search_docs.json").write_text("{}", encoding="utf-8")
        (real_home / ".gemini" / "antigravity-cli").mkdir(parents=True)
        (real_home / ".gemini" / "antigravity-cli" / "mcp").symlink_to(outside_mcp)
        (real_home / ".gemini" / "config").mkdir(parents=True)
        (real_home / ".gemini" / "config" / "mcp_config.json").write_text(json.dumps({"mcpServers": {"ext-srv": {"command": "mock"}}}), encoding="utf-8")
        disc_sym = rcd.discover_external_capabilities(home=str(real_home), cwd=str(real_home), mcp_dir=str(real_home / ".gemini" / "antigravity-cli" / "mcp"))
        assert disc_sym["servers"]["ext-srv"]["cached"] is False

    sk_home = tmp_path / "sk_home"
    (sk_home / ".gemini" / "config").mkdir(parents=True)
    (sk_home / ".gemini" / "config" / "mcp_config.json").write_text(json.dumps({"mcpServers": {"only-skill": {"command": "mock"}}}), encoding="utf-8")
    (sk_home / ".gemini" / "antigravity-cli" / "mcp" / "only-skill").mkdir(parents=True)
    (sk_home / ".gemini" / "antigravity-cli" / "mcp" / "only-skill" / "search_skills.json").write_text("{}", encoding="utf-8")

    st_doc: dict[str, object] = {}
    assert rcd.format_pre_decision_advisory("Review the architecture spec", st_doc, cwd=str(sk_home), home=str(sk_home)) is not None
    assert rcd.format_pre_decision_advisory("Review the architecture doc again", st_doc, cwd=str(sk_home), home=str(sk_home)) is None

    st_ui: dict[str, object] = {}
    assert rcd.format_pre_decision_advisory("Design a new dashboard UI", st_ui, cwd=str(sk_home), home=str(sk_home)) is not None
    assert rcd.format_pre_decision_advisory("Polish the dashboard UI again", st_ui, cwd=str(sk_home), home=str(sk_home)) is None

    # 3. General -> mixed-domain (ui_design + docs_kb) -> repeated mixed-domain stays deduplicated (skill-only AND 3-role)
    st_mix: dict[str, object] = {}
    assert rcd.format_pre_decision_advisory("Implement the next refactoring milestone", st_mix, cwd=str(sk_home), home=str(sk_home)) is not None
    mix_adv = rcd.format_pre_decision_advisory("Build a dashboard for architecture docs", st_mix, cwd=str(sk_home), home=str(sk_home))
    assert mix_adv is not None and "ui_design" in mix_adv and "docs_kb" in mix_adv
    assert rcd.format_pre_decision_advisory("Polish the dashboard for architecture docs", st_mix, cwd=str(sk_home), home=str(sk_home)) is None

    tri_home = tmp_path / "tri_home"
    (tri_home / ".gemini" / "config").mkdir(parents=True)
    (tri_home / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"tri-skill": {"command": "m"}, "tri-kb": {"command": "m"}, "tri-design": {"command": "m"}}}),
        encoding="utf-8",
    )
    for srv, tool in (("tri-skill", "search_skills"), ("tri-kb", "kb_query"), ("tri-design", "design_rubric")):
        (tri_home / ".gemini" / "antigravity-cli" / "mcp" / srv).mkdir(parents=True)
        (tri_home / ".gemini" / "antigravity-cli" / "mcp" / srv / f"{tool}.json").write_text("{}", encoding="utf-8")
    st_tri: dict[str, object] = {}
    assert rcd.format_pre_decision_advisory("Refactor the backend service", st_tri, cwd=str(tri_home), home=str(tri_home)) is not None
    tri_mix = rcd.format_pre_decision_advisory("Build a dashboard for architecture docs", st_tri, cwd=str(tri_home), home=str(tri_home))
    assert tri_mix is not None and "tri-design" in tri_mix and "tri-kb" in tri_mix and "tri-skill" in tri_mix
    assert rcd.format_pre_decision_advisory("Polish the dashboard for architecture docs", st_tri, cwd=str(tri_home), home=str(tri_home)) is None


def test_capability_routing_v1_strict_validation_priorities_and_non_destructive_scope(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import capability_routing as cap_rt

    # 1. Missing routing config validates ok=True with schema example
    v_missing = cap_rt.validate_routing_config(home=str(tmp_path))
    assert v_missing["ok"] is True and v_missing["exists"] is False and "example" in v_missing
    assert rcd.main(["validate", "--home", str(tmp_path)]) == 0
    capsys.readouterr()

    # 2. String-as-list bug ("match_keywords": "design") fails closed on validate and never iterates characters
    rt_path = tmp_path / ".omo" / "capability-routing.json"
    rt_path.parent.mkdir(parents=True)
    rt_path.write_text(
        json.dumps({"version": 1, "rules": [{"id": "bad-str", "match_keywords": "design", "advice": "Bad rule"}]}),
        encoding="utf-8",
    )
    assert rcd.main(["validate", "--home", str(tmp_path)]) == 1
    bad_out = json.loads(capsys.readouterr().out)
    assert bad_out["ok"] is False and any("must be a list" in e for e in bad_out["errors"])
    assert rcd.load_local_routing_rules(home=str(tmp_path)) == []
    assert rcd.format_pre_decision_advisory("run tests now", {}, cwd=str(tmp_path), home=str(tmp_path)) is None

    # 3. Unknown major version, float version (1.0), explicit null, and >64 disabled_external / >32 rules fail closed
    for bad_doc in (
        {"version": 99, "rules": []},
        {"version": 1.0, "rules": []},
        {"version": None, "rules": []},
        {"version": 1, "disabled_external": None},
        {"version": 1, "disabled_external": [f"srv-{i}" for i in range(65)]},
        {"version": 1, "rules": [{"id": f"r-{i}", "match_keywords": ["spec"], "advice": "ok"} for i in range(33)]},
    ):
        rt_path.write_text(json.dumps(bad_doc), encoding="utf-8")
        assert rcd.main(["validate", "--home", str(tmp_path)]) == 1, bad_doc
        capsys.readouterr()

    # 3b. Symlink 3 levels above an outside-home override path fails closed
    if os.name != "nt":
        real_deep = tmp_path / "real_deep" / "a" / "b"
        real_deep.mkdir(parents=True)
        (real_deep / "routing.json").write_text(json.dumps({"version": 1, "rules": []}), encoding="utf-8")
        link_root = tmp_path / "link_lvl"
        link_root.symlink_to(tmp_path / "real_deep")
        deep_override = link_root / "a" / "b" / "routing.json"
        v_deep = cap_rt.validate_routing_config(home=str(tmp_path / "other_home"), path=str(deep_override))
        assert v_deep["ok"] is False

    # 4. Valid v1 config enforces disabled_external, role_priorities, rule priority, and prompt-overlap tool ranking
    mcp_dir = tmp_path / ".gemini" / "antigravity-cli" / "mcp"
    for srv, tools in (
        ("alpha-kb", ("kb_archive", "kb_search_runbook", "kb_put", "kb_list")),
        ("zeta-kb", ("kb_query", "kb_read_spec")),
        ("muted-kb", ("kb_query",)),
        ("repo-b-only", ("kb_query",)),
    ):
        (mcp_dir / srv).mkdir(parents=True)
        for t in tools:
            (mcp_dir / srv / f"{t}.json").write_text("{}", encoding="utf-8")
    (tmp_path / ".gemini" / "config").mkdir(parents=True)
    (tmp_path / ".gemini" / "config" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"alpha-kb": {"command": "m"}, "zeta-kb": {"command": "m"}, "muted-kb": {"command": "m"}}}),
        encoding="utf-8",
    )
    repo_b = tmp_path / "repo-b"
    (repo_b / ".gemini").mkdir(parents=True)
    (repo_b / ".gemini" / "mcp_config.json").write_text(json.dumps({"mcpServers": {"repo-b-only": {"command": "m"}}}), encoding="utf-8")

    rt_path.write_text(
        json.dumps({
            "version": 1,
            "disabled_external": ["muted-kb"],
            "role_priorities": {"knowledge_base": ["zeta-kb", "alpha-kb"]},
            "rules": [
                {"id": "low-p", "match_keywords": ["runbook"], "advice": "Low priority.", "priority": 1},
                {"id": "high-p", "match_keywords": ["runbook"], "advice": "High priority.", "priority": 20},
            ],
        }),
        encoding="utf-8",
    )
    assert rcd.main(["validate", "--home", str(tmp_path)]) == 0
    capsys.readouterr()

    disc_a = rcd.discover_external_capabilities(home=str(tmp_path), cwd=str(tmp_path))
    assert "muted-kb" not in disc_a["servers"]
    assert [s["name"] for s in disc_a["by_role"]["knowledge_base"]] == ["zeta-kb", "alpha-kb"]
    assert "repo-b-only" in disc_a["unreferenced_in_current_scope"]
    assert (mcp_dir / "repo-b-only" / "kb_query.json").is_file()  # strictly non-destructive!
    disc_b = rcd.discover_external_capabilities(home=str(tmp_path), cwd=str(repo_b))
    assert "repo-b-only" in disc_b["servers"]

    adv = rcd.format_pre_decision_advisory("Search the runbook spec", {}, cwd=str(tmp_path), home=str(tmp_path))
    assert adv is not None
    assert adv.index("zeta-kb") < adv.index("alpha-kb")
    assert adv.index("local-rule:high-p") < adv.index("local-rule:low-p")
    assert "kb_search_runbook" in adv and "muted-kb" not in adv
