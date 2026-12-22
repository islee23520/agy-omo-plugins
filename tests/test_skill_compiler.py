from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import omo_sync_audit  # noqa: E402
import prompt_router  # noqa: E402


def _load_bundle_script(mod_name: str, file_name: str):
    orig_path = list(sys.path)
    try:
        spec = importlib.util.spec_from_file_location(mod_name, str(BUNDLE_SCRIPTS / file_name))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path[:] = orig_path


skill_compiler = _load_bundle_script("bundle_skill_compiler_test", "skill_compiler.py")
link_omo_skills = _load_bundle_script("bundle_link_omo_skills_test", "link_omo_skills.py")


def test_compile_skill_markdown_splits_oversized_and_sanitizes_cloak() -> None:
    sections = "\n\n".join(
        f"## Section {idx}\n" + ("Guidance line using task() and connectCloakProfile({ profile: 'x' }).\n" * 60)
        for idx in range(1, 14)
    )
    raw = f"---\nname: ultrawork\ndescription: \"test\"\n---\n\n# Ultrawork\n\n{sections}\n"
    compiled_md, ext_md = skill_compiler.compile_skill_markdown("ultrawork", raw, "5.1.99")

    assert skill_compiler.has_valid_adapter_stamp(compiled_md)
    assert len(compiled_md.encode("utf-8")) <= 24000
    assert ext_md is not None and "Extended Reference" in ext_md
    assert "connectCloakProfile" not in compiled_md
    assert "connectCloakProfile" not in ext_md
    assert "invoke_subagent" in compiled_md
    assert 'TypeName="teamwork"' in compiled_md
    assert "only on explicit /swarm" not in compiled_md
    assert "Native Substrate (Attach First)" in compiled_md
    assert "AGY-Native-First & Selective `hc` Tiering" in compiled_md
    assert "`hc`-Default & AGY-First Tiering" not in compiled_md
    assert "default delegated coding/debug/research/review/QA work to persistent interactive `hc`" not in compiled_md

    for sk, expected_ref in (
        ("frontend", "generative_ui/SKILL.md"),
        ("coding-agent-sessions", "conversations/SKILL.md"),
        ("hyperplan", "native_swarm_coordination/SKILL.md"),
        ("init-deep", "run-workflow/SKILL.md"),
        ("ulw-plan", "/plan"),
        ("debugging", "/boost"),
    ):
        c_md, _ = skill_compiler.compile_skill_markdown(sk, f"---\nname: {sk}\ndescription: t\n---\n# {sk}\n", "5.1.101")
        assert "Native Substrate (Attach First)" in c_md and expected_ref in c_md


def test_sync_links_compiles_skills_sanitizes_refs_and_prunes_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    omo_root = tmp_path / "omo-ai"
    skills_src = omo_root / "plugin" / "skills"
    skills_src.mkdir(parents=True, exist_ok=True)
    (omo_root / "package.json").write_text(json.dumps({"version": "5.1.99"}), encoding="utf-8")

    for sk in ("git", "programming", "ultimate-browsing", "ultimate-browser", "mass-ulw", "ulw-loop", "omo-relay", "visualize"):
        sdir = skills_src / sk
        (sdir / "references").mkdir(parents=True)
        (sdir / "scripts").mkdir(parents=True)
        (sdir / "SKILL.md").write_text(
            f"---\nname: {sk}\ndescription: \"test\"\n---\n\nUse task() and connectCloakProfile().\n",
            encoding="utf-8",
        )
        (sdir / "references" / "guide.md").write_text("Avoid connectCloakProfile() calls.\n", encoding="utf-8")
        (sdir / "scripts" / "helper.py").write_text("print('ok')\n", encoding="utf-8")

    bundle_skills = tmp_path / "skills"
    (bundle_skills / "ultimate-browsing").mkdir(parents=True)
    (bundle_skills / "ultimate-browser").mkdir(parents=True)
    (bundle_skills / "git").symlink_to(skills_src / "git")
    manifest = tmp_path / ".linked-omo-skills.json"

    monkeypatch.setenv("OMO_AI_ROOT", str(omo_root))
    monkeypatch.setattr(link_omo_skills, "SKILLS_DIR", str(bundle_skills))
    monkeypatch.setattr(link_omo_skills, "MANIFEST_FILE", str(manifest))
    monkeypatch.setattr(link_omo_skills, "IS_WIN", False)

    res = link_omo_skills.sync_links()
    assert res["linked"] == 2
    assert not (bundle_skills / "ultimate-browsing").exists()
    assert not (bundle_skills / "ultimate-browser").exists()
    assert not (bundle_skills / "mass-ulw").exists()
    assert not (bundle_skills / "git").is_symlink()
    assert (bundle_skills / "git" / "SKILL.md").is_file()
    assert (bundle_skills / "git" / "scripts" / "helper.py").is_file()
    assert "connectCloakProfile" not in (bundle_skills / "git" / "references" / "guide.md").read_text(encoding="utf-8")

    # Audit passes fresh, fails when stale adapter version or excluded skill exists on disk
    monkeypatch.setattr(link_omo_skills, "EXCLUDED", link_omo_skills.EXCLUDED)
    monkeypatch.setattr(omo_sync_audit, "_expected_adapter_version", lambda _root: skill_compiler.ADAPTER_VERSION)
    _wanted, unlinked, stale = omo_sync_audit.audit_skills(str(skills_src), "5.1.99", str(tmp_path))
    assert unlinked == []
    assert stale == []

    manifest_data = json.loads(manifest.read_text(encoding="utf-8"))
    manifest_data["adapter_version"] = "0.0.1"
    manifest.write_text(json.dumps(manifest_data), encoding="utf-8")
    _w2, unlinked_stale_ver, _s2 = omo_sync_audit.audit_skills(str(skills_src), "5.1.99", str(tmp_path))
    assert sorted(unlinked_stale_ver) == ["git", "programming"]


def test_sync_links_windows_copy_mode_prunes_and_preserves_scripts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    omo_root = tmp_path / "omo-ai"
    sdir = omo_root / "plugin" / "skills" / "programming"
    (sdir / "scripts").mkdir(parents=True)
    (sdir / "SKILL.md").write_text("---\nname: programming\ndescription: \"p\"\n---\n\n# Prog\n", encoding="utf-8")
    (sdir / "scripts" / "check.py").write_text("print(1)\n", encoding="utf-8")
    (omo_root / "package.json").write_text(json.dumps({"version": "5.1.99"}), encoding="utf-8")

    bundle_skills = tmp_path / "win-skills"
    manifest = tmp_path / ".linked-omo-skills.json"
    monkeypatch.setenv("OMO_AI_ROOT", str(omo_root))
    monkeypatch.setattr(link_omo_skills, "SKILLS_DIR", str(bundle_skills))
    monkeypatch.setattr(link_omo_skills, "MANIFEST_FILE", str(manifest))
    monkeypatch.setattr(link_omo_skills, "IS_WIN", True)

    res = link_omo_skills.sync_links()
    assert res["linked"] == 1
    assert (bundle_skills / "programming" / "scripts" / "check.py").is_file()
    assert not (bundle_skills / "programming" / "scripts").is_symlink()


def test_prompt_router_routes_all_adapter_workflows() -> None:
    for phrase, expected_skill in (
        ("run ulw-plan now", "ulw-plan"),
        ("execute ulw-execute", "ulw-execute"),
        ("run ulw-research", "ulw-research"),
        ("do hyperplan", "hyperplan"),
        ("check review-work", "review-work"),
        ("run visual-qa", "visual-qa"),
        ("use web-reader", "web-reader"),
        ("launch omowright", "browser"),
        ("use ultimate-browser", "Original upstream execution is disabled"),
        ("use ultimate-browsing", "Original upstream execution is disabled"),
    ):
        msg = prompt_router.route_prompt(phrase, "conv-1")
        assert msg is not None and expected_skill in msg
