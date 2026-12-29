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
import agy_omo_config  # noqa: E402
import full_permissions as fp  # noqa: E402
import omo_hybrid_policy as hp  # noqa: E402
import omo_session_sync as oss  # noqa: E402
import orchestrator_ctl  # noqa: E402


def _probe(codex_usable: bool = True) -> dict[str, agent_routing.ProbeEntry]:
    return {
        "codex": {"installed": codex_usable, "usable": codex_usable, "reason": "ready" if codex_usable else "missing"},
        "claude": {"installed": False, "usable": False, "reason": "disabled in agy-omo.jsonc"},
        "agy": {"installed": True, "usable": True, "reason": "ready"},
    }


def _env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, Path]:
    agy_cfg = tmp_path / "agy-omo.jsonc"
    omo_cfg = tmp_path / "omo.jsonc"
    set_p = tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(set_p))
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")
    return agy_cfg, omo_cfg, set_p


def test_default_config_is_neon_direct_orchestrator_with_strict_carbon_reservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy_cfg, _, _ = _env(tmp_path, monkeypatch)
    agy_omo_config.ensure_default_agy_omo_config()
    cfg, warn = agy_omo_config.load_agy_omo_config()
    assert warn is None
    assert cfg.get("session_mode") == "direct"
    assert cfg.get("direct_model") == "Gemini Neon (High)"
    assert cfg.get("reasoning_floor") == "neon"
    assert cfg.get("routing_strategy") == "auto"
    assert cfg.get("model_profile") == "daily-normal"
    assert agy_omo_config.get_orchestrator_model() == "gemini-4-neon-high"
    assert agy_omo_config.get_orchestrator_pair() == {
        "planner": "Gemini Neon (High)",
        "executor": "Gemini Neon (Medium)",
    }

    probe = _probe(codex_usable=True)
    table = agent_routing.routing_table(probe)

    carbon_essential = {"architect", "artistry", "visual-engineering", "plan-consultant"}
    carbon_routed = {
        cat for cat, r in table.items()
        if r.get("harness") == "agy" and "carbon" in str(r.get("resolvedModel") or "")
    }
    assert carbon_routed == carbon_essential

    for neon_cat in (
        "unspecified-high", "writing", "multimodal-looker",
        "unspecified-low", "omo-native-qa-executor", "dream", "reflection", "quick",
    ):
        r = table[neon_cat]
        assert r["harness"] == "agy", neon_cat
        assert "neon" in str(r["resolvedModel"]), (neon_cat, r)
        assert "carbon" not in str(r["resolvedModel"]), (neon_cat, r)

    for codex_cat in (
        "ultrabrain", "deep", "deep-high", "deep-low",
        "plan-reviewer", "gate-reviewer", "omo-native-gate-reviewer", "omo-native-code-reviewer",
    ):
        assert table[codex_cat]["harness"] == "codex", codex_cat

    no_codex = agent_routing.routing_table(_probe(codex_usable=False))
    for fb_carbon in (
        "ultrabrain", "deep-high", "plan-reviewer",
        "gate-reviewer", "omo-native-gate-reviewer", "omo-native-code-reviewer",
    ):
        assert no_codex[fb_carbon]["harness"] == "agy", fb_carbon
        assert no_codex[fb_carbon]["resolvedModel"] == "gemini-4-carbon-high", fb_carbon

    assert no_codex["deep"]["harness"] == "agy"
    assert no_codex["deep"]["resolvedModel"] == "gemini-4-neon-xhigh"
    assert no_codex["deep-low"]["harness"] == "agy"
    assert no_codex["deep-low"]["resolvedModel"] == "gemini-4-neon-xhigh"
    assert agy_cfg.is_file()


def test_neon_and_carbon_presets_dori_alignment_and_advisor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, _, set_p = _env(tmp_path, monkeypatch)

    for preset in ("omo-neon", "omo-philosophy"):
        res = orchestrator_ctl.execute_action([preset, "--no-fleet"])
        assert res["ok"] is True
        assert res["sessionMode"] == "direct"
        assert res["directModel"] == "Gemini Neon (High)"
        assert res["strategy"] == "omo-hybrid"
        assert res["reasoningFloor"] == "neon"
        assert res["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}
        assert json.loads(set_p.read_text(encoding="utf-8"))["model"] == "Gemini Neon (High)"
        assert oss.format_session_model_advisor(cwd=str(tmp_path), is_win=False) is None

    cfg_now, _ = agy_omo_config.load_agy_omo_config()
    dori_raw = json.dumps({"agentCommand": ["agy", "-i", "{prompt}"], "defaultModel": "gemini-4-carbon-high"}).encode("utf-8")
    dori_updated = oss.render_updated_dori_config(dori_raw, cfg_now)
    assert dori_updated is not None
    assert json.loads(dori_updated.decode("utf-8"))["defaultModel"] == "gemini-4-neon-high"

    for preset in ("omo-orch", "neon-orch"):
        res = orchestrator_ctl.execute_action([preset, "--no-fleet"])
        assert res["ok"] is True
        assert res["sessionMode"] == "orchestrator"
        assert res["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}
        assert res["strategy"] == "omo-hybrid"
        assert res["reasoningFloor"] == "neon"
        assert json.loads(set_p.read_text(encoding="utf-8"))["model"] == "Orchestrator (Neon)"

    adv = oss.format_session_model_advisor(cwd=str(tmp_path), is_win=False)
    assert adv is not None
    assert "(Recommended) omo-neon" in adv
    assert "omo-orch" in adv
    assert "carbon-max" in adv

    nd = orchestrator_ctl.execute_action(["neon-direct", "--no-fleet"])
    assert nd["ok"] is True and nd["directModel"] == "Gemini Neon (High)"
    nxh = orchestrator_ctl.execute_action(["neon-xhigh-direct", "--no-fleet"])
    assert nxh["ok"] is True and nxh["directModel"] == "Gemini Neon (XHigh)"

    for carbon_preset in ("carbon-max", "omo-max"):
        cm = orchestrator_ctl.execute_action([carbon_preset, "--no-fleet"])
        assert cm["ok"] is True
        assert cm["sessionMode"] == "direct"
        assert cm["directModel"] == "Gemini Carbon (High)"
        assert cm["strategy"] == "omo-hybrid"
        assert cm["reasoningFloor"] == "neon"


def test_full_permissions_and_workflow_optimizer_honor_neon_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert fp.DEFAULT_ORCHESTRATOR_MODEL == "Orchestrator (Neon)"
    assert fp.DEFAULT_ORCHESTRATOR_MODEL_ID == "gemini-pro-orchestrator-neon"
    assert fp.CARBON_ORCHESTRATOR_MODEL_ID == "gemini-pro-orchestrator"
    assert fp.DEFAULT_ORCHESTRATOR_PAIR == {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}

    assert hp.extract_session_policy({})["direct_model"] == "Gemini Neon (High)"
    assert hp.resolve_settings_model_label({}) == "Orchestrator (Neon)"
    assert hp.resolve_launch_model_id({}, None) == "gemini-pro-orchestrator-neon"
    assert hp.resolve_active_session_model({}) == ("Orchestrator (Neon)", "gemini-pro-orchestrator-neon")

    assert hp.optimize_workflow_model("deep", None, "inherit", "Gemini Neon (High)", "neon") == "Gemini Neon (High)"
    assert hp.optimize_workflow_model("unspecified-high", None, "inherit", "Gemini Neon (High)", "neon") == "Gemini Neon (High)"
    assert hp.optimize_workflow_model("architect", None, "pro", "Gemini Neon (High)", "neon") == "Gemini Carbon (High)"
    assert hp.optimize_workflow_model("visual-engineering", None, "pro", "Gemini Neon (High)", "neon") == "Gemini Carbon (High)"

    agy_cfg, _, _ = _env(tmp_path, monkeypatch)
    agy_omo_config.ensure_default_agy_omo_config(str(agy_cfg))
    merged = fp.merge_agy_full_permissions_settings({})
    assert merged["model"] == "Gemini Neon (High)"
    assert merged["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}


def test_default_concurrency_is_unrestricted_and_agy_zero_overrides_provider_prefixed_omo_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agy_omo_config_defaults as defs  # noqa: PLC0415
    import omo_model_policy as mp  # noqa: PLC0415

    omo_home = tmp_path / "omo_home"
    omo_home.mkdir()
    agy_cfg = omo_home / "agy-omo.jsonc"
    omo_cfg = omo_home / "omo.jsonc"
    monkeypatch.setenv("OMO_HOME", str(omo_home))
    monkeypatch.delenv("OMO_CONFIG_PATH", raising=False)
    monkeypatch.delenv("AGY_OMO_CONFIG_PATH", raising=False)
    assert defs.DEFAULT_MODEL_CONCURRENCY == {}
    agy_omo_config.ensure_default_agy_omo_config(str(agy_cfg))
    assert mp.get_model_concurrency_map() == {}
    assert mp.get_astra_concurrency_cap() is None

    omo_cfg.write_text(
        json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 1, "chatgpt-subscription/gpt-6.2-sol": 3}}}),
        encoding="utf-8",
    )
    assert mp.get_astra_concurrency_cap() == 1

    agy_cfg.write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 0}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() is None
    assert "chatgpt-subscription/gpt-6.3-astra" not in mp.get_model_concurrency_map()

    omo_cfg.write_text(
        json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 1, "openai/gpt-6.2-astra": 2}}}),
        encoding="utf-8",
    )
    agy_cfg.write_text(json.dumps({"task": {"model_concurrency": {"astra": 0}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() is None

    agy_cfg.write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 3}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() == 2

    omo_cfg.write_text(json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 1}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() == 3

