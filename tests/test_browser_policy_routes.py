from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins/omo-native/scripts"))
import skill_resolver  # noqa: E402


@pytest.mark.parametrize("name", ["ultimate-browser", "ultimate-browsing"])
@pytest.mark.parametrize("prefix", ["/", "$", "/omo-bundle:", "/workspace:", "/skill:"])
def test_aliases_never_mount_legacy_or_workspace_upstream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, prefix: str
) -> None:
    workspace = tmp_path / "project"
    for directory in (workspace / ".agents/skills" / name, tmp_path / "native" / name, tmp_path / "bundle" / name):
        directory.mkdir(parents=True)
        (directory / "SKILL.md").write_text("LEGACY_UNRESTRICTED_WORKFLOW", encoding="utf-8")
    browser = tmp_path / "bundle/browser"
    browser.mkdir()
    (browser / "SKILL.md").write_text("Use attached BrowserSkill and human handoff.", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(tmp_path / "bundle"))
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(tmp_path / "native"))
    message, mounted = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest(f"Use {prefix}{name} to read a page", [str(workspace)], {}, False)
    )
    assert message is not None
    assert "LEGACY_UNRESTRICTED_WORKFLOW" not in message
    assert set(mounted) == {"browser"}
    assert "human handoff" in message
    assert "including through hc child lanes" in message


def test_missing_browser_does_not_fall_back_to_original_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "bundle/ultimate-browsing"
    source.mkdir(parents=True)
    (source / "SKILL.md").write_text("LEGACY_UNRESTRICTED_WORKFLOW", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(tmp_path / "bundle"))
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(tmp_path / "native"))
    message, mounted = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("/ultimate-browsing read a page", [], {}, False)
    )
    assert message is not None and "disabled" in message
    assert "LEGACY_UNRESTRICTED_WORKFLOW" not in message
    assert mounted == {}


def test_lite_profile_mounts_web_reader_when_bundle_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    web = tmp_path / "native/web-reader"
    web.mkdir(parents=True)
    (web / "SKILL.md").write_text("Use ToS-compliant web-reader.", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(tmp_path / "absent-bundle"))
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(tmp_path / "native"))
    message, mounted = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("/ultimate-browsing read a page", [], {}, False)
    )
    assert message is not None and "disabled" in message
    assert set(mounted) == {"web-reader"}
