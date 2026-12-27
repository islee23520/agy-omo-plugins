from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo  # noqa: E402
import hook_session_start as hss  # noqa: E402
import omo_harness_catalog  # noqa: E402
import omo_sync  # noqa: E402
import omo_sync_audit  # noqa: E402


def _setup_fake_omo(tmp_path: Path, version: str, skills: list[str], manifest: object, win_copy: bool = False) -> tuple[Path, Path]:  # noqa: OBJECT_OK
    omo_root = tmp_path / "omo-ai"
    plugin = omo_root / "plugin"
    for rel in (
        "runtime/ast-grep-mcp/cli.js",
        "runtime/lsp-daemon/dist/cli.js",
        "skills/coding-agent-sessions/scripts/cli.ts",
        "skills/browser/scripts/omowright.mjs",
        "skills/browser/runtime/omowright/index.js",
    ):
        p = plugin / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("// stub", encoding="utf-8")
    for s in skills:
        sdir = plugin / "skills" / s
        sdir.mkdir(parents=True, exist_ok=True)
        (sdir / "SKILL.md").write_text("# skill", encoding="utf-8")
    (omo_root / "package.json").write_text(json.dumps({"version": version}), encoding="utf-8")

    bundle = tmp_path / "omo-bundle"
    (bundle / "skills").mkdir(parents=True)
    for s in skills:
        (bundle / "skills" / s).mkdir(parents=True, exist_ok=True)
    if manifest is not None:
        (bundle / ".linked-omo-skills.json").write_text(json.dumps(manifest), encoding="utf-8")
    return omo_root, bundle


def test_omo_sync_audit_supports_dict_and_list_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    omo_root, bundle = _setup_fake_omo(
        tmp_path,
        "5.1.99",
        ["git", "github"],
        {"version": "5.1.99", "mode": "symlink", "skills": ["git", "github"]},
    )
    monkeypatch.setenv("OMO_AI_ROOT", str(omo_root))
    monkeypatch.setattr(omo_sync, "OMO_BUNDLE_ROOT", str(bundle))
    res_dict = omo_sync.audit_adapters(latest_version="5.1.99")
    assert res_dict["unlinked_skills"] == []
    assert res_dict["broken_adapters"] == []

    (bundle / ".linked-omo-skills.json").write_text(json.dumps(["git", "github"]), encoding="utf-8")
    res_list = omo_sync.audit_adapters(latest_version="5.1.99")
    assert res_list["unlinked_skills"] == []


def test_omo_sync_audit_marks_stale_copy_manifest_and_broken_adapters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    omo_root, bundle = _setup_fake_omo(
        tmp_path,
        "5.1.99",
        ["git"],
        {"version": "5.1.92", "mode": "copy", "skills": ["git"]},
    )
    monkeypatch.setenv("OMO_AI_ROOT", str(omo_root))
    monkeypatch.setattr(omo_sync, "OMO_BUNDLE_ROOT", str(bundle))
    stale = omo_sync.audit_adapters(latest_version="5.1.99")
    assert stale["unlinked_skills"] == ["git"]
    assert stale["status"] == "drift_detected"

    (omo_root / "plugin" / "runtime" / "ast-grep-mcp" / "cli.js").unlink()
    broken = omo_sync.audit_adapters()
    assert "ast_grep_cli" in broken["broken_adapters"]
    assert broken["status"] == "broken_adapter"


def test_omo_sync_audit_missing_omowright_entry_and_unclassified_conditional_skill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    omo_root, bundle = _setup_fake_omo(
        tmp_path,
        "5.1.99",
        ["git"],
        {"version": "5.1.99", "mode": "symlink", "skills": ["git"]},
    )
    monkeypatch.setenv("OMO_AI_ROOT", str(omo_root))
    monkeypatch.delenv("OMOWRIGHT_ROOT", raising=False)
    monkeypatch.setattr(omo_sync, "OMO_BUNDLE_ROOT", str(bundle))

    (omo_root / "plugin" / "skills" / "browser" / "runtime" / "omowright" / "index.js").unlink()
    missing_entry = omo_sync.audit_adapters(latest_version="5.1.99")
    assert "omowright_entry" in missing_entry["broken_adapters"]
    assert missing_entry["status"] == "broken_adapter"

    # Restore omowright entry and add an unclassified conditional skill
    entry_path = omo_root / "plugin" / "skills" / "browser" / "runtime" / "omowright" / "index.js"
    entry_path.write_text("// stub", encoding="utf-8")
    (omo_root / "plugin" / "skills-conditional" / "new-skill").mkdir(parents=True)
    (omo_root / "plugin" / "skills-conditional" / "new-skill" / "SKILL.md").write_text("# new", encoding="utf-8")

    catalog = omo_harness_catalog.build_catalog(omo_root=str(omo_root))
    assert catalog["ok"] is False
    assert "new-skill" in catalog["conditional_skills"]["unclassified"]

    # compute_status directly flags unclassified_conditional_skills as drift_detected
    sample_audit: omo_sync_audit.AuditSummary = {
        **omo_sync.audit_adapters(latest_version="5.1.99"),
        "broken_adapters": [],
        "unclassified_conditional_skills": ["new-skill"],
    }
    assert omo_sync_audit.compute_status("5.1.99", "5.1.99", sample_audit) == "drift_detected"

    # And audit_adapters surfaces it when plugin/extensions is present
    (omo_root / "plugin" / "extensions").mkdir(parents=True)
    ext_audit = omo_sync.audit_adapters(latest_version="5.1.99")
    assert "new-skill" in ext_audit["unclassified_conditional_skills"]
    assert ext_audit["status"] == "drift_detected"


def test_hook_session_start_omo_startup_check_states(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_path = str(tmp_path / "omo-sync-state.json")
    monkeypatch.setattr(omo_sync, "CACHE_PATH", cache_path)
    monkeypatch.setattr(
        omo_sync,
        "fetch_latest_npm_version",
        lambda timeout=2.0: (_ for _ in ()).throw(AssertionError("SessionStart must not block on npm HTTP")),
    )
    Path(cache_path).write_text(json.dumps({"latest_version": "5.2.0"}), encoding="utf-8")

    monkeypatch.setattr(
        omo_sync,
        "audit_adapters",
        lambda latest_version=None: {"installed_version": None, "engine_matches_omo": False},
    )
    assert "[omo-native omo-required]" in hss._run_omo_startup_check()

    monkeypatch.setattr(
        omo_sync,
        "audit_adapters",
        lambda latest_version=None: {
            "installed_version": "5.1.99",
            "engine_matches_omo": True,
            "engine_version": "5.1.99",
        },
    )
    upd_msg = hss._run_omo_startup_check()
    assert "[omo-native omo-update-prompt]" in upd_msg
    assert "5.1.99 -> 5.2.0" in upd_msg

    monkeypatch.setattr(
        omo_sync,
        "audit_adapters",
        lambda latest_version=None: {
            "installed_version": "5.1.99",
            "engine_matches_omo": True,
            "engine_version": "5.1.99",
            "stale_linked_skills": ["ultimate-browsing"],
        },
    )
    drift_msg = hss._run_omo_startup_check()
    assert "stale_linked_skills=ultimate-browsing" in drift_msg

    Path(cache_path).write_text(json.dumps({"latest_version": "5.1.99"}), encoding="utf-8")
    monkeypatch.setattr(
        omo_sync,
        "audit_adapters",
        lambda latest_version=None: {"installed_version": "5.1.99", "engine_matches_omo": True, "engine_version": "5.1.99"},
    )
    assert hss._run_omo_startup_check() == ""

    # Newer installed version (5.1.195 > 5.1.164) must NEVER trigger a downgrade nag.
    Path(cache_path).write_text(json.dumps({"latest_version": "5.1.164"}), encoding="utf-8")
    monkeypatch.setattr(
        omo_sync,
        "audit_adapters",
        lambda latest_version=None: {"installed_version": "5.1.195", "engine_matches_omo": True, "engine_version": "5.1.195"},
    )
    assert hss._run_omo_startup_check() == ""
    assert omo_sync.is_newer_version("5.1.164", "5.1.195") is False
    assert omo_sync.is_newer_version("5.1.195", "5.1.164") is True
    assert omo_sync.is_newer_version("5.1.164", "5.1.164-rc.1") is True
    assert omo_sync.is_newer_version("5.1.164-rc.1", "5.1.164") is False
    assert omo_sync.is_newer_version("5.1.164-beta.2", "5.1.164-alpha.10") is True
    assert omo_sync.is_newer_version("5.1.164-alpha.2", "5.1.164-alpha.10") is False


def test_run_upgrade_skips_bun_downgrade_when_installed_is_newer(monkeypatch: pytest.MonkeyPatch) -> None:
    bun_called = {"ran": False}
    monkeypatch.setattr(omo_sync.omo_paths, "resolve_omo_install", lambda: ("/fake/omo", "bun"))
    monkeypatch.setattr(omo_sync, "get_installed_omo_version", lambda: "5.1.195")
    monkeypatch.setattr(omo_sync, "fetch_latest_npm_version", lambda timeout=10: "5.1.164")
    monkeypatch.setattr(omo_sync, "find_bun", lambda: "/fake/bun")
    monkeypatch.setattr(omo_sync, "run_sync", lambda latest_version=None: {"mode": "sync", "audit": {"status": "ok"}})

    def _forbid_bun(*args: object, **kwargs: object) -> object:  # noqa: OBJECT_OK
        bun_called["ran"] = True
        raise AssertionError("bun add must not run when installed 5.1.195 > latest 5.1.164")

    monkeypatch.setattr(omo_sync.subprocess, "run", _forbid_bun)
    res = omo_sync.run_upgrade(force=False)
    assert res["upgrade_ran"] is False
    assert bun_called["ran"] is False


def test_agy_omo_top_level_no_update_check_flag_is_consumed_not_forwarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}  # noqa: OBJECT_OK

    def fake_start(extra_args: list[str], no_update_check: bool = False, auto_update: bool = False) -> int:
        captured["extra_args"] = extra_args
        captured["no_update_check"] = no_update_check
        captured["auto_update"] = auto_update
        return 0

    monkeypatch.setattr(agy_omo, "cmd_start", fake_start)
    monkeypatch.setattr(sys, "argv", ["agy-omo", "--no-update-check", "--version"])
    rc = agy_omo.main()
    assert rc == 0
    assert captured["no_update_check"] is True
    assert captured["extra_args"] == ["--version"]
