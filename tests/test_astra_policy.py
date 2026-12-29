from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_routing  # noqa: E402
import external_agents as ea  # noqa: E402
import hc_fleet_config  # noqa: E402
import omo_model_policy as mp  # noqa: E402

SAMPLE_OMO_JSONC = """{
  // Guide-style config with an inline comment.
  "model_profile": "daily-normal",
  "categories": {
    "quick": { "models": [{ "model": "proxy/gpt-6-luna-fast", "reasoning": "low" }] },
    "visual-engineering": { "models": [{ "model": "proxy/gpt-6.2-sol", "reasoning": "medium" }] },
    "artistry": { "models": [{ "model": "proxy/gpt-6.2-sol", "reasoning": "medium" }] },
    "unspecified-low": {
      "models": [
        { "model": "proxy/external-fast", "reasoning": "high" },
        { "model": "proxy/gpt-6.2-sol", "reasoning": "medium" }
      ]
    },
    "unspecified-high": { "models": [{ "model": "proxy/external-max", "reasoning": "max" }] },
    "deep-low": { "models": [{ "model": "proxy/gpt-6.2-sol", "reasoning": "medium" }] },
    "deep-high": { "models": [{ "model": "proxy/gpt-6.3-astra", "reasoning": "high" }] },
    "ultrabrain": { "models": [{ "model": "proxy/gpt-6.3-astra", "reasoning": "max" }] },
    "architect": { "models": [{ "model": "proxy/gpt-6.3-astra", "reasoning": "high" }] }
  },
  "agents": {
    "omo-native-gate-reviewer": { "models": [{ "model": "proxy/gpt-6.3-astra", "reasoning": "high" }] },
    "plan-consultant": { "models": [{ "model": "proxy/gpt-6.3-astra", "reasoning": "high" }] },
    "plan-reviewer": { "models": [{ "model": "proxy/gpt-6.3-astra", "reasoning": "xhigh" }] },
    "explore": { "models": [{ "model": "proxy/gpt-6-luna-fast", "reasoning": "low" }] }
  }
}
"""


def _all_usable_probe() -> dict[str, agent_routing.ProbeEntry]:
    return {
        "codex": {"installed": True, "usable": True, "reason": "ready"},
        "claude": {"installed": True, "usable": True, "reason": "ready"},
        "agy": {"installed": True, "usable": True, "reason": "ready"},
    }


def _patch_all_bins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")
    monkeypatch.setattr(ea, "find_binary", lambda n: f"/usr/bin/{n}")
    monkeypatch.setattr(ea.harness_probe, "find_binary", lambda n: f"/usr/bin/{n}")


def test_omo_jsonc_routing_follows_guide_and_never_blocks_astra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = tmp_path / "omo.jsonc"
    cfg_file.write_text(SAMPLE_OMO_JSONC, encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))
    _patch_all_bins(monkeypatch)
    probe = _all_usable_probe()

    assert set(mp.summarize_model_policy()["astraTargets"]) == {
        "architect",
        "deep-high",
        "omo-native-gate-reviewer",
        "plan-consultant",
        "plan-reviewer",
        "ultrabrain",
    }

    # Astra-designated role resolves to Codex Astra via omo.jsonc
    ultra = agent_routing.resolve_route(category="ultrabrain", probe=probe)
    assert ultra["ok"] is True
    assert ultra["harness"] == "codex"
    assert "astra" in str(ultra["resolvedModel"])
    assert ultra["modelSource"] == "omo.jsonc"

    # OmO Guide #1 Gemini categories stay AGY-first even when omo.jsonc has non-Gemini workarounds
    vis = agent_routing.resolve_route(category="visual-engineering", probe=probe)
    assert vis["harness"] == "agy"
    assert vis["resolvedModel"] == "gemini-4-carbon-high"
    assert vis["modelSource"] == "agy-guide-first"

    wr = agent_routing.resolve_route(category="writing", probe=probe)
    assert wr["harness"] == "agy"
    assert wr["resolvedModel"] == "gemini-4-hydrogen-high"
    assert wr["modelSource"] == "omo-default"

    mm = agent_routing.resolve_route(category="multimodal-looker", probe=probe)
    assert mm["harness"] == "agy"
    assert mm["resolvedModel"] == "gemini-4-neon-medium"
    assert mm["modelSource"] == "omo-default"

    # Explicit harness override on visual-engineering still obeys caller + omo.jsonc
    vis_codex = agent_routing.resolve_route(category="visual-engineering", harness="codex", probe=probe)
    assert vis_codex["harness"] == "codex"
    assert "sol" in str(vis_codex["resolvedModel"])

    # OmO Guide Claude-first categories (artistry, architect, plan-consultant) stay on Claude Fable primary
    for claude_cat in ("artistry", "architect", "plan-consultant"):
        cr = agent_routing.resolve_route(category=claude_cat, probe=probe)
        assert cr["harness"] == "claude"
        assert cr["resolvedModel"] == "fable"
        assert cr["modelSource"] == "claude-guide-first"

    # omo.jsonc declaring claude-fable-5-2 routes architect/plan-consultant -> claude-architect, artistry -> claude-fable
    fable_cfg = tmp_path / "fable-omo.jsonc"
    fable_cfg.write_text(
        json.dumps({
            "model_profile": "daily-heavy",
            "categories": {
                "architect": {"models": [{"model": "anthropic-subscription/claude-fable-5-2", "reasoning": "xhigh"}]},
                "artistry": {"models": [{"model": "anthropic-subscription/claude-fable-5-2", "reasoning": "max"}]},
            },
            "agents": {
                "plan-consultant": {"models": [{"model": "anthropic-subscription/claude-fable-5-2", "reasoning": "max"}]},
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_CONFIG_PATH", str(fable_cfg))
    assert mp.summarize_model_policy()["modelProfile"] == "daily-heavy"
    r_arch = agent_routing.resolve_route(category="architect", probe=probe)
    assert r_arch["harness"] == "claude" and r_arch["resolvedModel"] == "fable" and r_arch["recommendedTemplate"] == "claude-architect"
    r_art = agent_routing.resolve_route(category="artistry", probe=probe)
    assert r_art["harness"] == "claude" and r_art["resolvedModel"] == "fable" and r_art["recommendedTemplate"] == "claude-fable"
    r_pc = agent_routing.resolve_route(category="plan-consultant", probe=probe)
    assert r_pc["harness"] == "claude" and r_pc["resolvedModel"] == "fable" and r_pc["recommendedTemplate"] == "claude-architect"
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))

    # Non-guide non-Astra Codex categories follow omo.jsonc (Sol)
    dlow = agent_routing.resolve_route(category="deep-low", probe=probe)
    assert dlow["harness"] == "codex"
    assert "sol" in str(dlow["resolvedModel"])

    # Unmapped external models skip cleanly to the next local runnable candidate (Sol)
    ulow = agent_routing.resolve_route(category="unspecified-low", probe=probe)
    assert ulow["harness"] == "codex"
    assert "sol" in str(ulow["resolvedModel"])
    assert ulow["modelSource"] == "omo.jsonc"

    # Explicit Astra override is always permitted (no category ban)
    forced = agent_routing.resolve_route(category="deep-low", model="gpt-6.3-astra", probe=probe)
    assert forced["ok"] is True
    assert "astra" in str(forced["resolvedModel"])

    # google/gemini-4-argon in omo.jsonc maps to live agy peak model gemini-4-carbon-high
    argon_cfg = tmp_path / "argon-omo.jsonc"
    argon_cfg.write_text(
        json.dumps({"categories": {"visual-engineering": {"models": [{"model": "google/gemini-4-argon", "reasoning": "low"}]}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_CONFIG_PATH", str(argon_cfg))
    r_vis = agent_routing.resolve_route(category="visual-engineering", probe=probe)
    assert r_vis["harness"] == "agy"
    assert r_vis["resolvedModel"] == "gemini-4-carbon-high"
    assert r_vis["recommendedTemplate"] == "agy-carbon"
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))


def test_fleet_omo_jsonc_sync_backs_up_remote_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / ".omo" / "omo.jsonc"
    cfg_file.parent.mkdir(parents=True)
    cfg_file.write_text(SAMPLE_OMO_JSONC, encoding="utf-8")

    # Test fleet omo.jsonc sync backs up previous remote file and writes updated bytes
    written: dict[str, bytes] = {}
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda m, rel: b'{"old": true}\n')
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda m, rel, data: written.__setitem__(f"{m}:{rel}", data))
    assert hc_fleet_config.sync_omo_jsonc_remote("posix-peer", local_path=str(cfg_file)) is True
    assert written["posix-peer:.omo/omo.jsonc.bak-agy-sync"] == b'{"old": true}\n'
    assert written["posix-peer:.omo/omo.jsonc"] == cfg_file.read_bytes()


def test_astra_concurrency_cap_counts_only_active_lanes_and_blocks_excess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess  # noqa: PLC0415
    import agy_omo_config  # noqa: PLC0415
    import hc_lanes  # noqa: PLC0415
    import quota_allocator as qa  # noqa: PLC0415

    omo_cfg = tmp_path / "omo.jsonc"
    agy_cfg = tmp_path / "agy-omo.jsonc"
    omo_cfg.write_text(json.dumps({
        "task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 1, "chatgpt-subscription/gpt-6.2-sol": 3}},
        "categories": {"deep-high": {"models": [{"model": "chatgpt-subscription/gpt-6.3-astra", "reasoning": "high"}]}},
    }), encoding="utf-8")
    agy_cfg.write_text(json.dumps({
        "routing_strategy": "hc-cross-harness",
        "quota_balance": False,
        "task": {"model_concurrency": {"gpt-6.2-astra": 2}},
    }), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))

    assert mp.get_astra_concurrency_cap() == 1

    # Zero disables Astra cap when no positive cap exists
    omo_zero = tmp_path / "zero-omo.jsonc"
    omo_zero.write_text(json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 0}}}), encoding="utf-8")
    agy_zero = tmp_path / "zero-agy.jsonc"
    agy_zero.write_text(json.dumps({"routing_strategy": "hc-cross-harness", "task": {"model_concurrency": {"gpt-6.3-astra": 0}}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_zero))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_zero))
    assert mp.get_astra_concurrency_cap() is None

    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))

    fake_hc = tmp_path / "hc"
    fake_hc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_hc.chmod(0o755)
    monkeypatch.setattr(hc_lanes, "find_binary", lambda n: str(fake_hc) if n == "hc" else f"/usr/bin/{n}")
    monkeypatch.setattr(ea, "find_binary", lambda n: str(fake_hc) if n == "hc" else f"/usr/bin/{n}")
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: str(fake_hc) if n == "hc" else f"/usr/bin/{n}")
    monkeypatch.setattr(ea.harness_probe, "find_binary", lambda n: str(fake_hc) if n == "hc" else f"/usr/bin/{n}")

    # Live terminal with status='done' does NOT consume an Astra slot; status='working' DOES
    ls_state: list[dict[str, object]] = [
        {"address": "t1", "state": "live", "status": "done", "template": "codex-astra", "name": "old"},
        {"address": "t2", "state": "live", "status": "working", "template": "codex-astra", "name": "busy"},
    ]

    def fake_run(cmd, **_kw):
        if len(cmd) >= 2 and cmd[1] == "ls":
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"terminals": ls_state}), "")
        if len(cmd) >= 2 and cmd[1] == "run":
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "id": "t9", "address": "t9"}), "")
        return subprocess.CompletedProcess(cmd, 0, "{}", "")

    monkeypatch.setattr(mp.subprocess, "run", fake_run)
    monkeypatch.setattr(hc_lanes.subprocess, "run", fake_run)

    allowed, active, cap, addrs = mp.check_astra_concurrency(str(fake_hc))
    assert (allowed, active, cap, addrs) == (False, 1, 1, ["t2"])

    for tmpl in ("codex-astra", "codex-reviewer"):
        blk = hc_lanes.hc_launch(tmpl, "audit")
        assert blk["ok"] is False and blk["blocked"] is True and blk["policy"] == "astra-concurrency-limit"

    probe = _all_usable_probe()
    monkeypatch.setattr(ea, "resolve_route", lambda **kw: agent_routing.resolve_route(probe=probe, **kw))
    run_blk = ea.run_agent(harness="codex", category="ultrabrain", prompt="solve", cwd=str(tmp_path))
    assert run_blk["ok"] is False and run_blk["blocked"] is True and run_blk["policy"] == "astra-concurrency-limit"

    # Non-Astra codex-sol launches cleanly while Astra is busy
    sol_ok = hc_lanes.hc_launch("codex-sol", "implement", cwd=str(tmp_path))
    assert sol_ok["ok"] is True

    # Once t2 transitions to 'done', Astra launches cleanly
    ls_state[1]["status"] = "done"
    astra_ok = hc_lanes.hc_launch("codex-astra", "deep task", cwd=str(tmp_path))
    assert astra_ok["ok"] is True

    # allocate_tasks caps Astra slots at 1 and overflows remaining slots to codex-sol under hc-cross-harness
    monkeypatch.setattr(qa, "find_binary", lambda n: str(fake_hc) if n == "hc" else f"/usr/bin/{n}")
    alloc_hc = qa.allocate_tasks(count=4, category="deep-high", probe=probe)
    assert alloc_hc["reason"] == "astra-concurrency-capped"
    assert alloc_hc["counts"] == {"codex": 4, "codex_astra": 1, "codex_sol": 3}
    assert alloc_hc["slots"][0]["template"] == "codex-astra"  # type: ignore[index]
    assert alloc_hc["slots"][1]["template"] == "codex-sol"  # type: ignore[index]

    # Under agy-native-first, allocate_tasks routes all 4 slots onto native agy
    agy_omo_config.run_cli(["strategy", "agy-native-first", "--no-fleet"])
    alloc_agy = qa.allocate_tasks(count=4, category="deep-high", probe=probe)
    assert alloc_agy["counts"] == {"agy": 4}
    assert alloc_agy["slots"][0]["harness"] == "agy"  # type: ignore[index]
    assert alloc_agy["slots"][0]["model"] == "gemini-4-carbon-high"  # type: ignore[index]


def test_od3_explicit_path_and_project_precedence_beat_global_agy_omo_jsonc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import omo_config  # noqa: PLC0415

    omo_home = tmp_path / "global_omo"
    omo_home.mkdir()
    global_omo = omo_home / "omo.jsonc"
    global_agy = omo_home / "agy-omo.jsonc"
    explicit_cfg = tmp_path / "explicit.jsonc"

    global_omo.write_text(json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 5}}}), encoding="utf-8")
    global_agy.write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 9}}}), encoding="utf-8")
    explicit_cfg.write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 2}}}), encoding="utf-8")

    monkeypatch.setenv("OMO_HOME", str(omo_home))
    monkeypatch.delenv("OMO_CONFIG_PATH", raising=False)
    monkeypatch.delenv("AGY_OMO_CONFIG_PATH", raising=False)
    omo_config._SINGLE_CONFIG_CACHE.clear()

    # Explicit path (2) beats global ~/.omo/agy-omo.jsonc (9)
    assert mp.get_astra_concurrency_cap(path=str(explicit_cfg)) == 2
    assert mp.get_model_concurrency_map(path=str(explicit_cfg)) == {"gpt-6.3-astra": 2}
    assert mp.summarize_model_policy(path=str(explicit_cfg))["astraMaxConcurrency"] == 2

    # Explicit path (2) still beats AGY_OMO_CONFIG_PATH env pointing to global agy-omo.jsonc (9)
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(global_agy))
    assert mp.get_astra_concurrency_cap(path=str(explicit_cfg)) == 2
    monkeypatch.delenv("AGY_OMO_CONFIG_PATH", raising=False)

    # Without explicit path, OD-3 precedence applies: project agy-omo > project omo > global agy-omo > global omo
    assert mp.get_astra_concurrency_cap() == 9

    proj = tmp_path / "proj"
    (proj / ".omo").mkdir(parents=True)
    (proj / ".omo" / "omo.jsonc").write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 3}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap(cwd=str(proj)) == 3

    (proj / ".omo" / "agy-omo.jsonc").write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 0}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap(cwd=str(proj)) is None


def test_omo_config_path_and_agy_omo_config_path_both_set_match_omo_config_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import omo_config  # noqa: PLC0415

    explicit_omo = tmp_path / "explicit-omo.jsonc"
    agy_override = tmp_path / "agy-override.jsonc"
    explicit_omo.write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 2}}}), encoding="utf-8")
    agy_override.write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 9}}}), encoding="utf-8")

    monkeypatch.setenv("OMO_CONFIG_PATH", str(explicit_omo))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_override))
    omo_config._SINGLE_CONFIG_CACHE.clear()

    loaded_cfg, warn = omo_config.load_omo_config()
    assert warn is None
    expected_mc = loaded_cfg["task"]["model_concurrency"]  # type: ignore[index]
    assert expected_mc == {"gpt-6.3-astra": 2}
    assert mp.get_model_concurrency_map() == expected_mc
    assert mp.get_astra_concurrency_cap() == 2
    assert mp.summarize_model_policy()["astraMaxConcurrency"] == 2
    assert mp.summarize_model_policy()["modelConcurrency"] == expected_mc
