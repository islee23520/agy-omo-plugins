from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Dict

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import agent_routing  # noqa: E402
import evidence_retention  # noqa: E402
import omo_agent_specs  # noqa: E402
import omo_config_audit  # noqa: E402
import omo_model_policy  # noqa: E402
import plugin_self_update  # noqa: E402
import prompt_router  # noqa: E402


def test_negated_ultrawork_does_not_arm_while_subsequent_clause_does(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    assert prompt_router.extract_active_keywords("this is not an ulw task") == []
    assert prompt_router.extract_active_keywords("answer directly instead of ulw") == []
    assert prompt_router.route_prompt("this is not an ulw task", "c-neg") is None
    assert prompt_router.route_prompt("answer directly instead of ulw", "c-neg") is None

    kws = prompt_router.extract_active_keywords("this is not an ulw task, but please ulw the build")
    assert "ULW" in kws
    routed = prompt_router.route_prompt("answer directly instead of ulw, then ulw the tests", "c-pos")
    assert routed is not None and "ultrawork" in routed


def test_memory_personas_exclude_run_command_shell_tool() -> None:
    assert "run_command" not in omo_agent_specs.MEMORY_TOOLS
    for persona in ("dream", "reflection"):
        txt = (REPO_ROOT / "plugins" / "omo-native" / "agents" / f"{persona}.md").read_text(encoding="utf-8")
        assert "  - run_command" not in txt


def test_evidence_retention_prunes_expired_and_respects_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = tmp_path / "proj"
    ev = proj / ".omo" / "evidence"
    old_dir = ev / "old-run"
    fresh_dir = ev / "fresh-run"
    old_dir.mkdir(parents=True)
    fresh_dir.mkdir(parents=True)
    old_file = old_dir / "report.txt"
    fresh_file = fresh_dir / "report.txt"
    old_file.write_text("old", encoding="utf-8")
    fresh_file.write_text("fresh", encoding="utf-8")

    now = time.time()
    os.utime(old_file, (now - 40 * 86400, now - 40 * 86400))
    os.utime(old_dir, (now - 40 * 86400, now - 40 * 86400))
    os.utime(fresh_file, (now - 2 * 86400, now - 2 * 86400))

    # Symlink to outside dir must never be traversed or deleted
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    os.symlink(outside, ev / "symlink-run")

    # retention_days=0 disables cleanup
    cfg = proj / ".omo" / "omo.jsonc"
    cfg.write_text('{"evidence": {"retention_days": 0}}\n', encoding="utf-8")
    res_zero = evidence_retention.prune_expired_evidence(str(proj), now=now, config_path=str(cfg))
    assert res_zero["removed"] == [] and old_dir.is_dir()

    # Unreadable config skips safely
    cfg.write_text("{invalid json", encoding="utf-8")
    res_bad = evidence_retention.prune_expired_evidence(str(proj), now=now, config_path=str(cfg))
    assert res_bad["removed"] == [] and old_dir.is_dir()

    # Default / explicit 30d prunes old-run only and keeps fresh-run & outside
    cfg.unlink()
    res = evidence_retention.prune_expired_evidence(str(proj), now=now, config_path=str(tmp_path / "missing.jsonc"))
    assert res["removed"] == ["old-run"]
    assert not old_dir.exists()
    assert fresh_dir.is_dir()
    assert (outside / "keep.txt").is_file()

    # Home directory is never touched
    fake_home = tmp_path / "home"
    home_ev = fake_home / ".omo" / "evidence" / "stale"
    home_ev.mkdir(parents=True)
    os.utime(home_ev, (now - 90 * 86400, now - 90 * 86400))
    monkeypatch.setenv("HOME", str(fake_home))
    res_home = evidence_retention.prune_expired_evidence(str(fake_home), now=now, retention_days=1)
    assert res_home["removed"] == [] and home_ev.is_dir()


def test_task_allowed_providers_filters_and_refuses_disallowed_routes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "omo.jsonc"
    cfg.write_text(json.dumps({"task": {"allowedProviders": ["openai", "chatgpt-subscription"]}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(tmp_path / "missing-agy.jsonc"))

    probe: Dict[str, agent_routing.ProbeEntry] = {
        "codex": {"installed": True, "usable": True, "reason": "ready"},
        "claude": {"installed": True, "usable": True, "reason": "ready"},
        "agy": {"installed": True, "usable": True, "reason": "ready"},
    }
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")

    # Direct anthropic harness must be refused
    refused = agent_routing.resolve_route(category="quick", harness="claude", fallback="none", probe=probe)
    assert refused["ok"] is False
    assert "task.allowedProviders" in str(refused.get("error"))

    # Codex/openai remains allowed
    ok_res = agent_routing.resolve_route(category="ultrabrain", harness="codex", fallback="none", probe=probe)
    assert ok_res["ok"] is True
    assert omo_model_policy.harness_allowed_by_providers("codex", ["openai"]) is True
    assert omo_model_policy.harness_allowed_by_providers("claude", ["openai"]) is False


def test_prompt_append_file_uri_containment_audit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()
    good_file = proj / "append.md"
    good_file.write_text("extra prompt", encoding="utf-8")
    outside = tmp_path / "secret.md"
    outside.write_text("outside", encoding="utf-8")

    cfg = tmp_path / "omo.jsonc"
    cfg.write_text(json.dumps({
        "agents": {
            "explore": {"prompt_append": "file://append.md"},
            "librarian": {"prompt_append": f"file://{outside}"},
            "quick": {"prompt_append": "file://does-not-exist.md"},
        }
    }), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))

    issues = omo_config_audit.audit_startup_config(cwd=str(proj), path=str(cfg))
    assert not any("explore" in i for i in issues)
    assert any("librarian" in i and "outside allowed" in i for i in issues)
    assert any("quick" in i and "could not be resolved" in i for i in issues)


def test_plugin_self_update_write_json_cleans_temp_on_replace_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "state.json"

    def fail_replace(_src: str, _dst: str) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(plugin_self_update.os, "replace", fail_replace)
    with pytest.raises(PermissionError):
        plugin_self_update._write_json(str(target), {"status": "ok"})
    assert list(tmp_path.glob("*.tmp-*")) == []
