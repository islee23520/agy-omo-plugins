from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_routing  # noqa: E402
import agy_omo_config  # noqa: E402
import agy_omo_config_defaults as defs  # noqa: E402
import hc_fleet_config  # noqa: E402
import hook_pre_tool  # noqa: E402
import omo_config  # noqa: E402


def _all_usable_probe() -> dict[str, agent_routing.ProbeEntry]:
    return {
        "codex": {"installed": True, "usable": True, "reason": "ready"},
        "claude": {"installed": True, "usable": True, "reason": "ready"},
        "agy": {"installed": True, "usable": True, "reason": "ready"},
    }


def _patch_bins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")


def test_default_agy_omo_jsonc_uses_live_agy_catalog_and_tiers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_path = tmp_path / "agy-omo.jsonc"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg_path))

    written_path, created = agy_omo_config.ensure_default_agy_omo_config()
    assert created is True
    assert written_path == str(cfg_path)
    _, second_created = agy_omo_config.ensure_default_agy_omo_config()
    assert second_created is False

    cfg, warn = agy_omo_config.load_agy_omo_config()
    assert warn is None
    assert agy_omo_config.get_routing_strategy() == "hc-cross-harness"
    assert "model_concurrency" not in (cfg.get("task") or {})  # type: ignore[operator]
    assert agy_omo_config.get_orchestrator_model() == "gemini-pro-orchestrator-neon"
    assert agy_omo_config.get_orchestrator_model("daily-heavy") == "gemini-pro-orchestrator"

    for section in ("categories", "agents"):
        block = cfg.get(section)
        assert isinstance(block, dict)
        for name, raw_entry in block.items():
            assert isinstance(raw_entry, dict)
            models = raw_entry.get("models")
            assert isinstance(models, list) and models, f"{section}.{name} missing models"
            for mdl in models:
                assert mdl in defs.AGY_AVAILABLE_MODELS, f"Unexpected agy model {mdl} in {section}.{name}"
            assert raw_entry.get("subagent_tier") in defs.VALID_TIERS
            assert raw_entry.get("min_tier") in defs.VALID_TIERS


def test_agy_native_first_routing_and_cross_harness_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy_cfg = tmp_path / "agy-omo.jsonc"
    omo_cfg = tmp_path / "omo.jsonc"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    omo_cfg.write_text('{"categories": {"deep-high": {"models": ["cpa/gpt-6.2-astra:high"]}}}', encoding="utf-8")
    agy_omo_config.ensure_default_agy_omo_config()
    _patch_bins(monkeypatch)
    probe = _all_usable_probe()

    # Default hc-cross-harness follows Original Model Matching Guide (Claude Fable, Codex Astra, AGY Gemini)
    for claude_cat, exp_tmpl in (("architect", "claude-architect"), ("plan-consultant", "claude-architect"), ("artistry", "claude-fable")):
        cr = agent_routing.resolve_route(category=claude_cat, probe=probe)
        assert cr["harness"] == "claude"
        assert cr["resolvedModel"] == "fable"
        assert cr["recommendedTemplate"] == exp_tmpl

    hc_route = agent_routing.resolve_route(category="deep-high", probe=probe)
    assert hc_route["harness"] == "codex"
    assert "astra" in str(hc_route["resolvedModel"])

    for agy_cat in ("visual-engineering", "writing", "multimodal-looker"):
        ar = agent_routing.resolve_route(category=agy_cat, probe=probe)
        assert ar["harness"] == "agy"

    # Switching strategy to agy-native-first prioritizes agy's own available models
    assert agy_omo_config.run_cli(["strategy", "agy-native-first", "--no-fleet"]) == 0
    assert agy_omo_config.get_routing_strategy() == "agy-native-first"

    expected_primary = {
        "plan-consultant": ("claude-opus-5-5-high", "pro", "agy-carbon"),
        "architect": ("claude-opus-5-5-high", "pro", "agy-carbon"),
        "ultrabrain": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "deep-high": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "visual-engineering": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "omo-native-gate-reviewer": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "deep-low": ("gemini-4-neon-high", "inherit", "agy-orch"),
        "explore": ("gemini-4-hydrogen-low", "flash_lite", "agy-orch"),
    }
    for cat, (exp_model, exp_tier, exp_tmpl) in expected_primary.items():
        route = agent_routing.resolve_route(category=cat, probe=probe)
        assert route["ok"] is True
        assert route["harness"] == "agy"
        assert route["resolvedModel"] == exp_model
        assert route["nativeAgyTier"] == exp_tier
        assert route["recommendedTemplate"] == exp_tmpl
        assert route["modelSource"] == "agy-omo.jsonc"

    # Explicit cross-harness calls still route to codex / claude cleanly
    codex_route = agent_routing.resolve_route(category="ultrabrain", harness="codex", probe=probe)
    assert codex_route["harness"] == "codex"
    assert "astra" in str(codex_route["resolvedModel"])

    claude_route = agent_routing.resolve_route(category="architect", harness="claude", probe=probe)
    assert claude_route["harness"] == "claude"
    assert claude_route["resolvedModel"] == "fable"

    # Switching back to hc-cross-harness restores omo.jsonc / Codex / Claude primary routing
    assert agy_omo_config.run_cli(["strategy", "hc-cross-harness", "--no-fleet"]) == 0
    assert agy_omo_config.get_routing_strategy() == "hc-cross-harness"
    hc_route_2 = agent_routing.resolve_route(category="deep-high", probe=probe)
    assert hc_route_2["harness"] == "codex"
    assert "astra" in str(hc_route_2["resolvedModel"])


def test_project_overlay_and_dynamic_tier_guard_and_fleet_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = tmp_path / "repo"
    (proj / ".git").mkdir(parents=True)
    proj_cfg = proj / ".omo" / "agy-omo.jsonc"
    proj_cfg.parent.mkdir(parents=True)
    proj_cfg.write_text(
        json.dumps({
            "agents": {
                "explore": {"models": ["gemini-4-neon-high"], "subagent_tier": "inherit", "min_tier": "inherit"},
            }
        }),
        encoding="utf-8",
    )
    global_cfg = tmp_path / "global-agy-omo.jsonc"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(global_cfg))
    agy_omo_config.ensure_default_agy_omo_config()

    # Check explicit overlay merge manually (clearing PYTEST env or testing _deep_merge)
    merged = omo_config._deep_merge(
        agy_omo_config.load_agy_omo_config(str(global_cfg))[0],
        json.loads(proj_cfg.read_text(encoding="utf-8")),
    )
    assert merged["agents"]["explore"]["min_tier"] == "inherit"  # type: ignore[index]

    # Guard dynamically blocks explore with flash when project overlay sets min_tier=inherit via AGY_OMO_CONFIG_PATH
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(proj_cfg))
    deny_res = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "c1",
        "cwd": str(proj),
        "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "explore", "Model": "flash", "Prompt": "scan"}},
    }))
    assert deny_res["decision"] == "deny"

    # Guard respects task.subagent_tier_guard: false
    proj_cfg.write_text(json.dumps({"task": {"subagent_tier_guard": False}}), encoding="utf-8")
    allow_res = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "c1",
        "cwd": str(proj),
        "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "plan-consultant", "Model": "flash", "Prompt": "plan"}},
    }))
    assert allow_res["decision"] == "allow"

    # Fleet sync helper backs up and writes ~/.omo/agy-omo.jsonc
    written: dict[str, bytes] = {}
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda m, rel: b'{"old": true}\n')
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda m, rel, data: written.__setitem__(f"{m}:{rel}", data))
    assert hc_fleet_config.sync_agy_omo_jsonc_remote("pangyo", local_path=str(global_cfg)) is True
    assert written["pangyo:.omo/agy-omo.jsonc.bak-agy-sync"] == b'{"old": true}\n'
    assert written["pangyo:.omo/agy-omo.jsonc"] == global_cfg.read_bytes()
