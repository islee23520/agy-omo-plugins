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
    assert agy_omo_config.get_raw_routing_strategy() == "auto"
    assert agy_omo_config.get_routing_strategy(hc_available=False) == "agy-native-first"
    assert agy_omo_config.get_routing_strategy(hc_available=True) == "omo-hybrid"
    task_cfg = cfg.get("task") or {}
    mc = task_cfg.get("model_concurrency") or {}  # type: ignore[union-attr]
    assert mc == {}
    assert "deep" in (cfg.get("categories") or {})  # type: ignore[operator]
    assert agy_omo_config.get_orchestrator_model() == "gemini-4-neon-high"
    assert agy_omo_config.get_orchestrator_model("daily-normal") == "gemini-pro-orchestrator-neon"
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
            assert not str(models[0]).startswith("claude-"), f"3P Claude must not be primary in {section}.{name}"
            first_claude = next((i for i, m in enumerate(models) if str(m).startswith("claude-")), len(models))
            last_gemini = max((i for i, m in enumerate(models) if str(m).startswith("gemini-")), default=-1)
            assert last_gemini < first_claude, f"3P Claude precedes native Gemini in {section}.{name}: {models}"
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

    # Explicitly select agy-native-first to verify AGY-native primary routing
    assert agy_omo_config.run_cli(["strategy", "agy-native-first", "--no-fleet"]) == 0
    assert agy_omo_config.get_routing_strategy() == "agy-native-first"
    expected_primary = {
        "plan-consultant": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "architect": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "ultrabrain": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "deep": ("gemini-4-neon-xhigh", "pro", "agy-carbon"),
        "deep-high": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "visual-engineering": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "omo-native-gate-reviewer": ("gemini-4-carbon-high", "pro", "agy-carbon"),
        "deep-low": ("gemini-4-neon-xhigh", "inherit", "agy-orch"),
        "explore": ("gemini-4-hydrogen-high", "flash_lite", "agy-orch"),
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

    # Switching to hc-cross-harness uses omo.jsonc / Codex / Claude primary routing
    assert agy_omo_config.run_cli(["strategy", "hc-cross-harness", "--no-fleet"]) == 0
    assert agy_omo_config.get_routing_strategy() == "hc-cross-harness"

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

    # Switching back restores agy-native-first
    assert agy_omo_config.run_cli(["strategy", "agy-native-first", "--no-fleet"]) == 0
    assert agy_omo_config.get_routing_strategy() == "agy-native-first"
    assert agent_routing.resolve_route(category="deep-high", probe=probe)["harness"] == "agy"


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
    assert hc_fleet_config.sync_agy_omo_jsonc_remote("posix-peer", local_path=str(global_cfg)) is True
    assert written["posix-peer:.omo/agy-omo.jsonc.bak-agy-sync"] == b'{"old": true}\n'
    assert written["posix-peer:.omo/agy-omo.jsonc"] == global_cfg.read_bytes()


def test_disabled_harnesses_blocks_claude_probe_routing_hc_and_statusline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_routing  # noqa: PLC0415
    import harness_probe  # noqa: PLC0415
    import hc_lanes  # noqa: PLC0415
    if str(REPO_ROOT / "statusline") not in sys.path:
        sys.path.insert(0, str(REPO_ROOT / "statusline"))
    import statusline_agents  # noqa: PLC0415

    cfg_p = tmp_path / "agy-omo.jsonc"
    cfg_p.write_text(
        json.dumps({"routing_strategy": "hc-cross-harness", "cross_harness": {"disabled_harnesses": ["claude"]}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg_p))
    assert agy_omo_config.get_disabled_harnesses() == frozenset({"claude"})

    # 1. harness_probe forces disabled harness unusable even when binary & auth exist
    monkeypatch.setattr(harness_probe, "find_binary", lambda n: f"/usr/bin/{n}")
    monkeypatch.setattr(harness_probe, "_codex_auth_ready", lambda: True)
    monkeypatch.setattr(harness_probe, "_claude_auth_ready", lambda: True)
    monkeypatch.setattr(harness_probe, "_agy_auth_ready", lambda: True)
    monkeypatch.setattr(harness_probe, "get_active_cooldown", lambda _n: None)
    monkeypatch.setattr(harness_probe, "list_hc_templates", lambda: ["codex-astra", "claude-reviewer"])
    monkeypatch.setattr(harness_probe.agent_cache, "load_readiness_cache", lambda: {})
    monkeypatch.setattr(harness_probe.agent_cache, "save_readiness_cache", lambda _d: None)
    probe = harness_probe.probe_harnesses(live_check=False)
    assert probe["claude"]["usable"] is False
    assert probe["claude"]["disabled"] is True
    assert probe["claude"]["reason"] == "disabled in agy-omo.jsonc"

    # 2. agent_routing falls back from disabled claude CLI to agy 3P Claude quota
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "absent-omo.jsonc"))
    for cat in ("architect", "plan-consultant", "artistry"):
        routed = agent_routing.resolve_route(category=cat, probe=probe)
        assert routed["harness"] == "agy"
        assert str(routed["resolvedModel"]).startswith("claude-opus-5-5-")
        assert routed["fallbackUsed"] is True

    # 3. hc_lanes.hc_launch blocks claude-* templates while disabled
    blocked = hc_lanes.hc_launch("claude-reviewer", "review diff")
    assert blocked["ok"] is False and blocked["blocked"] is True
    assert blocked["policy"] == "harness-disabled-in-agy-omo-config"

    # 4. CLAUDE_UNAVAILABLE_PATTERNS matches billing past-due error and statusline hides disabled claude
    assert agent_routing._is_claude_unavailable(1, "Claude Code can't use your Claude subscription, usually because a payment is past due", "") is True
    rpath = tmp_path / "agent-readiness.json"
    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": False}, "claude": {"usable": False, "reason": "disabled in agy-omo.jsonc"}}}), encoding="utf-8")
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(rpath))
    chips = statusline_agents.render_agent_chips(prefs={"show_codex": True, "show_claude": True, "show_other_agents": False})
    assert not any("claude" in c for c in chips)


def test_session_start_emits_agy_first_and_astra_cap_when_agy_native_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import external_agents  # noqa: PLC0415
    import hook_session_start  # noqa: PLC0415

    agy_cfg = tmp_path / "agy-omo.jsonc"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    agy_omo_config.ensure_default_agy_omo_config()
    assert agy_omo_config.run_cli(["strategy", "agy-native-first", "--no-fleet"]) == 0
    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    monkeypatch.setattr(external_agents, "probe_harnesses", lambda live_check=False: {
        "codex": {"usable": True, "models": {"astra": "gpt-6.3-astra", "sol": "gpt-6.2-sol", "luna": "gpt-6-luna-fast"}},
        "claude": {"usable": False, "reason": "disabled in agy-omo.jsonc"},
        "agy": {"usable": True},
        "hc": {"usable": True, "templates": ["codex-astra", "codex-sol"]},
        "omo": {"usable": True, "version": "5.1.108"},
    })
    out = hook_session_start._build_agent_matrix_message()
    assert "[omo-native agy-first]" in out
    assert "[omo-native hc-default]" not in out
    assert "strategy=agy-native-first" in out
    assert "astra_max_concurrency=" not in out
    assert "Astra concurrency unrestricted." in out

    omo_cap = tmp_path / "capped-omo.jsonc"
    omo_cap.write_text(json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 1}}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cap))
    out_capped = hook_session_start._build_agent_matrix_message()
    assert "astra_max_concurrency=1" in out_capped
    assert "Astra lane cap=1" in out_capped


def test_agy_omo_jsonc_codex_override_routes_to_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_routing  # noqa: PLC0415

    agy_cfg = tmp_path / "agy-omo.jsonc"
    agy_cfg.write_text(
        json.dumps({
            "routing_strategy": "agy-native-first",
            "categories": {
                "artistry": {
                    "models": ["gpt-6.3-astra", "gpt-6.2-sol", "claude-opus-5-5-high"],
                    "subagent_tier": "pro",
                    "min_tier": "pro",
                }
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")
    probe = {"codex": {"installed": True, "usable": True}, "claude": {"installed": False, "usable": False}, "agy": {"installed": True, "usable": True}}

    routed = agent_routing.resolve_route(category="artistry", probe=probe)
    assert routed["harness"] == "codex"
    assert routed["resolvedModel"] == "gpt-6.3-astra"
    assert routed["recommendedTemplate"] == "codex-astra"
    assert routed["nativeAgyModel"] == "claude-opus-5-5-high"

    agy_only = agent_routing.resolve_route(category="artistry", harness="agy", probe=probe)
    assert agy_only["harness"] == "agy"
    assert agy_only["resolvedModel"] == "claude-opus-5-5-high"


def test_orchestrator_pair_presets_and_gemini_helium_support(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import omo_model_policy as mp  # noqa: PLC0415

    assert "gemini-helium-high" in defs.AGY_AVAILABLE_MODELS
    assert "gemini-helium-xhigh" in defs.AGY_AVAILABLE_MODELS
    mapped = mp.map_omo_model_to_harness("google/gemini-helium-high", "high", "implementer")
    assert mapped is not None
    assert mapped["harness"] == "agy"
    assert mapped["model"] == "gemini-helium-high"

    agy_cfg = tmp_path / "agy-omo.jsonc"
    settings_p = tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    agy_omo_config.ensure_default_agy_omo_config()

    default_pair = agy_omo_config.get_orchestrator_pair()
    assert default_pair == {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}
    pol_blk = agy_omo_config.format_agy_model_policy_block()
    assert "direct=`Gemini Neon (High)`" in pol_blk
    assert "gemini-4-neon-high" in pol_blk

    res = defs.apply_orchestrator_cli(["claude-pure", "--no-fleet"], str(agy_cfg), settings_path=str(settings_p))
    assert res["ok"] is True
    assert res["orchestrator"] == {"planner": "Claude Opus 5.5 (High)", "executor": "Claude Sonnet 5.5 (High)"}
    assert agy_omo_config.get_orchestrator_pair() == {"planner": "Claude Opus 5.5 (High)", "executor": "Claude Sonnet 5.5 (High)"}
    saved_settings = json.loads(settings_p.read_text(encoding="utf-8"))
    assert saved_settings["orchestrator"] == {"planner": "Claude Opus 5.5 (High)", "executor": "Claude Sonnet 5.5 (High)"}

    res_hx = defs.apply_orchestrator_cli(["neon-helium-xhigh", "--no-fleet"], str(agy_cfg), settings_path=str(settings_p))
    assert res_hx["ok"] is True
    assert res_hx["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Helium (XHigh)"}
    assert defs.ORCHESTRATOR_PRESETS["neon-guide"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Helium (High)"}
