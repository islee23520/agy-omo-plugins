#!/usr/bin/env python3
"""Contract tests for fail-closed harness registry, passive readiness, statusline Bug E, and fleet discovery."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = ROOT / "statusline"
for p in (str(SCRIPTS_DIR), str(STATUSLINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import child_fabric as cf  # noqa: E402
import deploy_hc_fleet as dhf  # noqa: E402
import harness_probe as hp  # noqa: E402
import harness_registry as hr  # noqa: E402
import hc_lanes  # noqa: E402
import statusline_other_agents as soa  # noqa: E402


def test_harness_token_disambiguation_and_resume_cross_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert hr.harness_from_token("gemini-4-carbon-high") == "agy"
    assert hr.harness_from_token("gemini-helium-high") == "agy"
    assert hr.harness_from_token("gemini-pro-orchestrator-neon") == "agy"
    assert hr.harness_from_token("gemini") == "gemini"
    assert hr.harness_from_token("gemini.cmd") == "gemini"
    assert hr.harness_from_token("gemini-cli") == "gemini"
    assert hr.harness_from_token("gemini-2.5-pro") == "gemini"
    assert hr.harness_from_token("omo") == "omo"
    assert hr.harness_from_token("omo.exe") == "omo"
    assert hr.harness_from_token("omo-isolated") is None
    assert hr.harness_from_token("omo-native-code-reviewer") is None

    assert cf._lane_harness_from_obj({"argv": ["gemini.cmd", "-p", "hi"]}) == "gemini"
    assert cf._lane_harness_from_obj({"model": "gemini-4-carbon-high"}) == "agy"
    assert cf._lane_harness_from_obj({"template": "agy-carbon", "argv": ["gemini", "-p"]}) == "<conflict>"

    import hc_lane_runner as hlr

    monkeypatch.setattr(hlr, "_run_hc_json", lambda *_a, **_kw: (0, {"terminal": {"argv": ["gemini", "-p", "hi"]}}, "{}"))
    mismatch = cf.verify_resume_target("/usr/local/bin/hc", "t12", "agy", cwd=str(tmp_path))
    assert mismatch["ok"] is False and mismatch["policyRefused"] is True
    match = cf.verify_resume_target("/usr/local/bin/hc", "t12", "gemini", cwd=str(tmp_path))
    assert match["ok"] is True and match["harness"] == "gemini"


def test_disabled_harnesses_and_env_scrubbing() -> None:
    for h in ("claude", "codex", "agy", "gemini", "omo"):
        blk = hr.disabled_check(h, None, [h])
        assert blk is not None and blk["blocked"] is True
    assert hr.disabled_check("", "gemini-researcher", ["gemini"]) is not None
    assert hr.disabled_check("omo", None, ["omo"]) is not None
    assert hr.disabled_check("", "omo-native-gate-reviewer", ["omo"]) is None

    raw_env = {"PATH": "/usr/bin", "PI_FOO": "1", "SENPI_BAR": "2", "OMO_BAZ": "3", "AGY_CHILD_DEPTH": "1"}
    omo_env = hr.scrub_child_env(raw_env, "omo")
    assert "PI_FOO" not in omo_env and "SENPI_BAR" not in omo_env and "OMO_BAZ" not in omo_env
    assert omo_env["AGY_CHILD_DEPTH"] == "2"
    gem_env = hr.scrub_child_env(raw_env, "gemini")
    assert gem_env["AGY_CHILD_DEPTH"] == "2" and gem_env["PATH"] == "/usr/bin"


def test_probe_harnesses_passive_zero_spawns_and_honest_omo_gemini(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_omo_root = tmp_path / "omo-ai"
    (fake_omo_root / "plugin" / "skills").mkdir(parents=True)
    (tmp_path / ".gemini" / "tmp" / "proj" / "chats").mkdir(parents=True)
    (tmp_path / ".gemini" / "tmp" / "proj" / "chats" / "s1.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(hp, "HOME", str(tmp_path))
    monkeypatch.setattr(hp.omo_paths, "resolve_omo_root", lambda: str(fake_omo_root))
    monkeypatch.setattr(hp.omo_paths, "resolve_omo_version", lambda: "5.1.195")
    monkeypatch.setattr(hp, "find_binary", lambda n: f"/bin/{n}" if n == "gemini" else None)
    monkeypatch.setattr(hp.agent_cache, "load_readiness_cache", lambda: {})
    monkeypatch.setattr(hp.agent_cache, "save_readiness_cache", lambda _d: None)
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA", "OPENAI_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(k, raising=False)

    spawned: list[list[str]] = []

    def fail_spawn(*args: object, **_kw: object) -> None:
        spawned.append([str(a) for a in args])
        raise AssertionError("probe_harnesses(live_check=False) must not spawn CLIs")

    monkeypatch.setattr(hp.subprocess, "run", fail_spawn)
    res = hp.probe_harnesses(live_check=False)
    assert spawned == []
    assert res["omo"]["installed"] is True and res["omo"]["usable"] is False
    assert res["gemini"]["installed"] is True and res["gemini"]["usable"] is False

    (tmp_path / ".gemini" / "oauth_creds.json").write_text('{"access_token":"ok"}', encoding="utf-8")
    res2 = hp.probe_harnesses(live_check=False)
    assert res2["gemini"]["usable"] is True and res2["gemini"]["authReady"] is True


def test_statusline_gemini_cli_not_configured_from_bare_tmp_skips_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".gemini" / "tmp" / "proj" / "chats").mkdir(parents=True)
    (tmp_path / ".gemini" / "tmp" / "proj" / "chats" / "session.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("OMO_OTHER_AGENTS_BINS", "gemini")
    for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA"):
        monkeypatch.delenv(k, raising=False)

    scanned = [False]

    def spy_scan(*_a: object, **_kw: object) -> tuple[int, int, int, int, bool]:
        scanned[0] = True
        return 0, 0, 0, 0, False

    monkeypatch.setattr(soa, "_scan_gemini_cli_windows", spy_scan)
    ent, trunc = soa._probe_one_agent("gemini_cli", "gemini", str(tmp_path), 1000.0)
    assert trunc is False
    assert ent is not None and ent["installed"] is True and ent["configured"] is False
    assert scanned[0] is False


def test_dynamic_fleet_template_discovery_and_5_harness_remote_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for i in range(18):
        (tmp_path / f"tmpl-{i:02d}.md").write_text("---\nname: x\n---\n", encoding="utf-8")
    (tmp_path / "README.txt").write_text("ignore", encoding="utf-8")
    found = dhf.collect_template_names(str(tmp_path))
    assert len(found) == 18 and "tmpl-17.md" in found and "README.txt" not in found

    def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        if "uname" in cmd:
            return subprocess.CompletedProcess(cmd, 0, "Linux\n", "")
        return subprocess.CompletedProcess(cmd, 0, "codex=/usr/bin/codex|claude=|agy=/usr/bin/agy|gemini=/usr/bin/gemini|omo=/usr/bin/omo\n", "")

    monkeypatch.setattr(hc_lanes.subprocess, "run", fake_run)
    os_kind, probed = hc_lanes._probe_remote_harnesses("/usr/local/bin/hc", "peer-a")
    assert os_kind == "unix"
    assert probed == {"codex": "/usr/bin/codex", "claude": None, "agy": "/usr/bin/agy", "gemini": "/usr/bin/gemini", "omo": "/usr/bin/omo", "grok": None}
    unix_with_grok = hr.parse_remote_probe_output("unix", "codex=/usr/bin/codex|claude=|agy=/usr/bin/agy|gemini=|omo=|grok=/usr/bin/grok\n")
    assert unix_with_grok["grok"] == "/usr/bin/grok"

    win_legacy = hr.parse_remote_probe_output("windows", "C:\\bin\\codex.cmd\n---\n---\nC:\\bin\\agy.exe\n---\nC:\\bin\\gemini.cmd\n---\n")
    assert win_legacy == {"codex": "C:\\bin\\codex.cmd", "claude": None, "agy": "C:\\bin\\agy.exe", "gemini": "C:\\bin\\gemini.cmd", "omo": None, "grok": None}
    win_grok = hr.parse_remote_probe_output("windows", "C:\\bin\\codex.cmd\n---\n---\nC:\\bin\\agy.exe\n---\n---\n---\nC:\\bin\\grok.exe\n---\n")
    assert win_grok["grok"] == "C:\\bin\\grok.exe"
