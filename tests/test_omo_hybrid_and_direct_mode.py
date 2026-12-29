from __future__ import annotations

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_routing  # noqa: E402
import agy_omo_config  # noqa: E402
import external_agents as ea  # noqa: E402
import full_permissions as fp  # noqa: E402
import hc_fleet_config  # noqa: E402
import hc_lane_runner  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_pre_tool  # noqa: E402
import hook_session_start  # noqa: E402
import hot_reload_lanes  # noqa: E402
import omo_hybrid_policy as hp  # noqa: E402
import omo_model_policy as mp  # noqa: E402
import orchestrator_ctl  # noqa: E402


def _probe_all(codex_usable: bool = True) -> dict[str, agent_routing.ProbeEntry]:
    return {
        "codex": {"installed": codex_usable, "usable": codex_usable, "reason": "ready" if codex_usable else "missing"},
        "claude": {"installed": False, "usable": False, "reason": "disabled in agy-omo.jsonc"},
        "agy": {"installed": True, "usable": True, "reason": "ready"},
    }


def test_omo_hybrid_routes_codex_frontier_and_pins_exact_agy_enum_models(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy_cfg = tmp_path / "agy-omo.jsonc"
    omo_cfg = tmp_path / "omo.jsonc"
    set_p = tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(set_p))
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")

    res = orchestrator_ctl.execute_action(["omo-max", "--no-fleet"])
    assert res["ok"] is True
    assert res["sessionMode"] == "direct"
    assert res["directModel"] == "Gemini Carbon (High)"
    assert res["strategy"] == "omo-hybrid"
    assert res["reasoningFloor"] == "neon"
    assert agy_omo_config.get_orchestrator_model() == "gemini-4-carbon-high"

    saved_settings = json.loads(set_p.read_text(encoding="utf-8"))
    assert saved_settings["model"] == "Gemini Carbon (High)"
    assert saved_settings["orchestrator"] == {"planner": "Gemini Carbon (High)", "executor": "Gemini Neon (High)"}

    # Full-permissions settings merge preserves direct model instead of clobbering back to Orchestrator (Carbon)
    merged = fp.merge_agy_full_permissions_settings(dict(saved_settings))
    assert merged["model"] == "Gemini Carbon (High)"

    probe = _probe_all(codex_usable=True)
    for codex_cat, exp_sub, exp_tmpl in (
        ("ultrabrain", "astra", "codex-astra"),
        ("deep", "astra", "codex-astra"),
        ("deep-high", "astra", "codex-astra"),
        ("deep-low", "sol", "codex-sol"),
        ("plan-reviewer", "astra", "codex-reviewer"),
        ("gate-reviewer", "astra", "codex-reviewer"),
        ("omo-native-gate-reviewer", "astra", "codex-reviewer"),
        ("omo-native-code-reviewer", "astra", "codex-reviewer"),
    ):
        r = agent_routing.resolve_route(category=codex_cat, probe=probe)
        assert r["ok"] is True, codex_cat
        assert r["harness"] == "codex", codex_cat
        assert exp_sub in str(r["resolvedModel"]), (codex_cat, r)
        assert r["recommendedTemplate"] == exp_tmpl, codex_cat
        assert r["dispatch"] == f'omo-native_agents.run(category="{codex_cat}")'

    # AGY native categories emit exact valid invoke_subagent enum Model labels and obey reasoning_floor=neon (zero Helium!)
    for agy_cat, exp_slug, exp_disp in (
        ("architect", "gemini-4-carbon-high", "Gemini Carbon (High)"),
        ("plan-consultant", "gemini-4-carbon-high", "Gemini Carbon (High)"),
        ("visual-engineering", "gemini-4-carbon-high", "Gemini Carbon (High)"),
        ("unspecified-low", "gemini-4-neon-high", "Gemini Neon (High)"),
        ("omo-native-qa-executor", "gemini-4-neon-high", "Gemini Neon (High)"),
        ("quick", "gemini-4-neon-medium", "Gemini Neon (Medium)"),
    ):
        r_agy = agent_routing.resolve_route(category=agy_cat, probe=probe)
        assert r_agy["harness"] == "agy", agy_cat
        assert r_agy["resolvedModel"] == exp_slug, agy_cat
        assert f'Model="{exp_disp}"' in str(r_agy["dispatch"]), (agy_cat, r_agy["dispatch"])
        assert exp_disp in hp.INVOKE_SUBAGENT_ENUM_MODELS

    # When Codex is unavailable on a host, omo-hybrid falls back cleanly to native agy Carbon/Neon (including gate-reviewer alias!)
    no_codex_probe = _probe_all(codex_usable=False)
    for fb_cat in ("ultrabrain", "gate-reviewer", "omo-native-gate-reviewer"):
        r_fb = agent_routing.resolve_route(category=fb_cat, probe=no_codex_probe)
        assert r_fb["harness"] == "agy", fb_cat
        assert r_fb["resolvedModel"] == "gemini-4-carbon-high", fb_cat
        assert 'Model="Gemini Carbon (High)"' in str(r_fb["dispatch"]), fb_cat

    # Alias categories (`deep-worker`, `quick-worker`, `qa-executor`) resolve without Unknown category error
    r_dw = agent_routing.resolve_route(category="deep-worker", probe=probe)
    assert r_dw["ok"] is True and r_dw["harness"] == "codex" and "sol" in str(r_dw["resolvedModel"])
    r_qw = agent_routing.resolve_route(category="quick-worker", probe=probe)
    assert r_qw["ok"] is True and r_qw["harness"] == "agy" and 'Model="Gemini Neon (Medium)"' in str(r_qw["dispatch"])
    r_qa = agent_routing.resolve_route(category="qa-executor", probe=probe)
    assert r_qa["ok"] is True and r_qa["harness"] == "agy" and 'Model="Gemini Neon (High)"' in str(r_qa["dispatch"])

    # Standard floor with exact_subagent_models=true never emits Helium for min_tier=inherit targets (omo-native-qa-executor)
    agy_cfg.write_text(json.dumps({
        "routing_strategy": "omo-hybrid",
        "reasoning_floor": "standard",
        "task": {"exact_subagent_models": True},
    }), encoding="utf-8")
    r_std_qa = agent_routing.resolve_route(category="omo-native-qa-executor", probe=probe)
    assert 'Model="Gemini Neon (High)"' in str(r_std_qa["dispatch"])


def test_upsert_jsonc_key_ignores_comments_and_handles_missing_trailing_comma(tmp_path: Path) -> None:
    import omo_config
    import omo_session_sync as oss

    raw = (
        '// Comment mentioning "session_mode": "orchestrator" and {braces}\n'
        '{\n'
        '  "routing_strategy": "agy-native-first"\n'
        '}\n'
    )
    up1 = oss.upsert_jsonc_key(raw, "session_mode", '"direct"')
    up2 = oss.upsert_jsonc_key(up1, "direct_model", '"Gemini Carbon (High)"')
    up3 = oss.upsert_jsonc_key(up2, "session_mode", '"orchestrator"')
    parsed = json.loads(omo_config.strip_jsonc(up3))
    assert parsed["session_mode"] == "orchestrator"
    assert parsed["direct_model"] == "Gemini Carbon (High)"
    assert parsed["routing_strategy"] == "agy-native-first"
    assert '// Comment mentioning "session_mode": "orchestrator"' in up3


def test_subagent_model_guard_accepts_exact_labels_and_enforces_neon_floor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy_cfg = tmp_path / "agy-omo.jsonc"
    set_p = tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(set_p))
    orchestrator_ctl.execute_action(["omo-max", "--no-fleet"])

    def _eval(sub_type: str, model_val: str | None) -> dict[str, object]:
        args: dict[str, str] = {"TypeName": sub_type, "Prompt": "verify"}
        if model_val is not None:
            args["Model"] = model_val
        return dict(hook_pre_tool.evaluate_pre_tool(json.dumps({
            "conversationId": "c-hybrid-guard",
            "cwd": str(tmp_path),
            "toolCall": {"name": "invoke_subagent", "args": args},
        })))

    assert _eval("architect", "Gemini Carbon (High)")["decision"] == "allow"
    assert _eval("ultrabrain", "pro")["decision"] == "allow"
    assert _eval("architect", "Gemini Neon (High)")["decision"] == "deny"
    assert _eval("deep-low", "Gemini Neon (High)")["decision"] == "allow"
    assert _eval("quick", "Gemini Neon (Medium)")["decision"] == "allow"
    # Under reasoning_floor=neon, Helium/Hydrogen/flash are blocked on coding & QA workers
    for weak in ("flash", "flash_lite", "Gemini Helium (High)", "Gemini Hydrogen (High)"):
        assert _eval("quick", weak)["decision"] == "deny"
        assert _eval("omo-native-qa-executor", weak)["decision"] == "deny"
    # Read-only light discovery remains allowed
    assert _eval("explore", "flash_lite")["decision"] == "allow"
    # When parent/executor is Helium under floor=neon, omitted/inherit Model on coding/QA subagents is denied!
    agy_cfg.write_text(json.dumps({
        "session_mode": "orchestrator",
        "reasoning_floor": "neon",
        "orchestrator": {"planner": "Gemini Carbon (High)", "executor": "Gemini Helium (High)"},
    }), encoding="utf-8")
    assert _eval("quick", None)["decision"] == "deny"
    assert _eval("omo-native-qa-executor", "inherit")["decision"] == "deny"
    assert _eval("quick", "Gemini Neon (High)")["decision"] == "allow"


def test_astra_auto_overflow_on_auto_harness_and_zero_stall_readonly_codex_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    omo_cfg = tmp_path / "omo.jsonc"
    agy_cfg = tmp_path / "agy-omo.jsonc"
    omo_cfg.write_text(json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 1}}}), encoding="utf-8")
    agy_cfg.write_text(json.dumps({"routing_strategy": "omo-hybrid", "quota_balance": False}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))

    # 1. build_interactive_argv embeds initial_prompt directly for codex --no-daemon --sandbox read-only
    argv = hc_lane_runner.build_interactive_argv(
        "codex", "gpt-6.2-sol", "high", read_only=True, unsafe=False, initial_prompt="audit diff read-only"
    )
    assert argv[:4] == ["codex", "--no-daemon", "--sandbox", "read-only"]
    assert argv[-1] == "audit diff read-only"

    # 2. When 1 Astra lane is busy, harness='auto' overflows to codex-sol:high without 45s pre-send wait, while harness='codex' still blocks
    fake_hc = tmp_path / "hc"
    fake_hc.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_hc.chmod(0o755)
    for mod in (ea, agent_routing, ea.harness_probe, ea.hc_lanes):
        monkeypatch.setattr(mod, "find_binary", lambda n: str(fake_hc) if n == "hc" else f"/usr/bin/{n}")

    monkeypatch.setattr(
        mp,
        "count_active_hc_astra_lanes",
        lambda _hc: (1, ["t-busy"]),
    )
    probe = _probe_all(codex_usable=True)
    monkeypatch.setattr(ea, "resolve_route", lambda **kw: agent_routing.resolve_route(probe=probe, **kw))

    hc_calls: list[list[str]] = []

    def fake_run_hc_json(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        hc_calls.append(list(args))
        verb = args[0] if args else ""
        if verb == "run":
            return 0, {"ok": True, "id": "t12", "address": "t12"}, "{}"
        if verb == "wait":
            return 0, {"ok": True, "reason": "stopped"}, "{}"
        if verb == "get":
            return 0, {"terminal": {"id": "t12", "status": "idle"}}, "{}"
        if verb == "read":
            return 0, {"output": "APPROVE: zero blockers"}, "APPROVE: zero blockers"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", fake_run_hc_json)
    monkeypatch.setattr(hc_lane_runner, "hc_templates_catalog", lambda _hc=None: [
        {"name": "codex-reviewer", "harness": "codex", "model": "gpt-6.3-astra", "effort": "xhigh", "serviceTier": "", "readOnly": True, "command": "codex --no-daemon --sandbox read-only -m gpt-6.3-astra", "description": "rev"},
        {"name": "codex-sol", "harness": "codex", "model": "gpt-6.2-sol", "effort": "medium", "serviceTier": "", "readOnly": False, "command": "codex --no-daemon -m gpt-6.2-sol", "description": "sol"},
    ])

    explicit_blk = ea.run_agent(harness="codex", category="gate-reviewer", prompt="audit", cwd=str(tmp_path))
    assert explicit_blk["ok"] is False and explicit_blk["policy"] == "astra-concurrency-limit"

    auto_ok = ea.run_agent(harness="auto", category="gate-reviewer", prompt="audit diff", cwd=str(tmp_path))
    assert auto_ok["ok"] is True
    assert auto_ok["astraOverflowUsed"] is True
    assert "sol" in str(auto_ok["resolvedModel"])
    # Confirm prompt was passed inline on `hc run ... -- codex ... "audit diff"` with NO 45s pre-send `send` call!
    assert any(c[0] == "run" and "--" in c and c[-1] == "audit diff" for c in hc_calls)
    assert not any(c[0] == "send" for c in hc_calls)

    # Writable Astra->Sol overflow (`ultrabrain` / `deep-high`) ALSO bypasses codex-sol (`effort="medium"`) so `effort="high"` is honored!
    hc_calls.clear()
    auto_wr = ea.run_agent(harness="auto", category="ultrabrain", prompt="implement fix", cwd=str(tmp_path))
    assert auto_wr["ok"] is True and auto_wr["astraOverflowUsed"] is True
    assert auto_wr["template"] is None
    assert any(c[0] == "run" and "--" in c and 'model_reasoning_effort="high"' in " ".join(c) and c[-1] == "implement fix" for c in hc_calls)


def test_pre_invoke_config_digest_hot_reload_and_dori_config_sync(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy_cfg = tmp_path / "agy-omo.jsonc"
    omo_cfg = tmp_path / "omo.jsonc"
    set_p = tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(set_p))
    monkeypatch.setattr(hook_pre_invoke.resume, "hook_state_path", lambda cid: str(tmp_path / f"{cid}.json"))
    monkeypatch.setattr(ea, "probe_harnesses", lambda live_check=False: {
        "codex": {"installed": True, "usable": True, "models": {"astra": "gpt-6.3-astra", "sol": "gpt-6.2-sol", "luna": "gpt-6-luna"}},
        "claude": {"installed": False, "usable": False, "reason": "disabled"},
        "agy": {"installed": True, "usable": True},
        "hc": {"installed": True, "usable": True, "templates": ["codex-astra", "codex-reviewer", "codex-sol"]},
        "omo": {"installed": True, "usable": True, "version": "5.1.164"},
    })
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")

    agy_omo_config.ensure_default_agy_omo_config()
    cid = f"hot-cfg-{uuid.uuid4().hex[:8]}"
    first = hook_pre_invoke.process_pre_invoke({"conversationId": cid, "cwd": str(tmp_path), "lastUserInput": "hello", "invocationNum": 0})
    first_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in first.get("injectSteps", []))
    assert "[omo-native config-hot-reload]" not in first_txt

    # Live switch to omo-max triggers automatic [omo-native config-hot-reload] on the very next turn of the running session!
    orchestrator_ctl.execute_action(["omo-max", "--no-fleet"])
    second = hook_pre_invoke.process_pre_invoke({"conversationId": cid, "cwd": str(tmp_path), "lastUserInput": "next turn", "invocationNum": 0})
    second_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in second.get("injectSteps", []))
    assert "[omo-native config-hot-reload]" in second_txt
    assert "strategy=omo-hybrid" in second_txt
    assert 'plan-reviewer: omo-native_agents.run(category="plan-reviewer")' in second_txt

    # SessionStart & hot_reload_lanes reflect omo-hybrid and non-approval safety prefix
    ss_txt = hook_session_start._build_agent_matrix_message()
    assert "OMO-HYBRID ACTIVE" in ss_txt
    hr_msg = hot_reload_lanes._build_default_message()
    assert "[참고 반영만, 기존 승인 대기/진행 작업 착수 승인 아님]" in hr_msg
    assert "omo-hybrid" in hr_msg

    # Generic remote .dori/config.json sync updates defaultModel when agentCommand[0] == "agy" and ignores hosts without .dori
    remote_store: dict[str, bytes] = {
        "host-a:.dori/config.json": json.dumps({
            "agentCommand": ["agy", "--dangerously-skip-permissions", "--model", "{model}", "-i", "{prompt}"],
            "defaultModel": "gemini-pro-orchestrator-neon",
        }).encode("utf-8"),
    }
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda m, rel: remote_store.get(f"{m}:{rel}"))
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda m, rel, data: remote_store.__setitem__(f"{m}:{rel}", data))

    assert hc_fleet_config.sync_dori_config_remote("host-a", str(agy_cfg)) is True
    assert json.loads(remote_store["host-a:.dori/config.json"].decode("utf-8"))["defaultModel"] == "gemini-4-carbon-high"
    assert b"gemini-pro-orchestrator-neon" in remote_store["host-a:.dori/config.json.bak-agy-sync"]
    assert hc_fleet_config.sync_dori_config_remote("host-b", str(agy_cfg)) is False


def test_auto_hc_cross_harness_and_session_start_model_mode_advisor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy_cfg = tmp_path / "agy-omo.jsonc"
    set_p = tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(set_p))
    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)

    agy_omo_config.ensure_default_agy_omo_config()
    assert agy_omo_config.get_raw_routing_strategy() == "auto"
    assert agy_omo_config.get_routing_strategy(hc_available=True) == "omo-hybrid"
    assert agy_omo_config.get_routing_strategy(hc_available=False) == "agy-native-first"

    import hc_lanes
    import omo_session_sync as oss

    assert hc_lanes.hc_orchestration_status(hc_bin="/usr/bin/hc")["enabled"] is True
    assert hc_lanes.hc_orchestration_status(hc_bin="/usr/bin/hc")["mode"] == "omo-hybrid"

    monkeypatch.setenv("OMO_DISABLE_HC_LANES", "1")
    assert agy_omo_config.get_routing_strategy(hc_available=True) == "agy-native-first"
    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)

    # 2-phase Orchestrator triggers interactive model-mode-advisor recommending omo-neon
    set_p.write_text(json.dumps({"model": "Orchestrator (Carbon)", "orchestrator": {"planner": "Gemini Carbon (High)", "executor": "Gemini Helium (High)"}}), encoding="utf-8")
    adv = oss.format_session_model_advisor(cwd=str(tmp_path), is_win=False)
    assert adv is not None and "[omo-native model-mode-advisor]" in adv
    assert "(Recommended) omo-neon" in adv and "omo-orch" in adv and "carbon-max" in adv and "ask_question" in adv

    # ack-orchestrator silences the advisor; omo-max also suppresses it
    ack_res = orchestrator_ctl.execute_action(["ack-orchestrator", "--no-fleet"])
    assert ack_res["ok"] is True
    assert oss.format_session_model_advisor(cwd=str(tmp_path), is_win=False) is None

    unack_res = orchestrator_ctl.execute_action(["unack-orchestrator", "--no-fleet"])
    assert unack_res["ok"] is True
    assert oss.format_session_model_advisor(cwd=str(tmp_path), is_win=False) is not None

    orchestrator_ctl.execute_action(["omo-max", "--no-fleet"])
    assert oss.format_session_model_advisor(cwd=str(tmp_path), is_win=False) is None


def test_omo_helium_presets_routing_matrix_and_subagent_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agy_cfg = tmp_path / "agy-omo.jsonc"
    omo_cfg = tmp_path / "omo.jsonc"
    set_p = tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(set_p))
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")

    # 1. Preset bundles set reasoning_floor="helium" cleanly
    for alias in ("omo-helium", "helium-hybrid"):
        res = orchestrator_ctl.execute_action([alias, "--no-fleet"])
        assert res["ok"] is True
        assert res["sessionMode"] == "direct"
        assert res["directModel"] == "Gemini Neon (High)"
        assert res["strategy"] == "omo-hybrid"
        assert res["reasoningFloor"] == "helium"
        assert res["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Helium (XHigh)"}

    for alias in ("omo-orch-helium", "neon-helium-orch"):
        res_o = orchestrator_ctl.execute_action([alias, "--no-fleet"])
        assert res_o["ok"] is True
        assert res_o["sessionMode"] == "orchestrator"
        assert res_o["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Helium (XHigh)"}
        assert res_o["strategy"] == "omo-hybrid"
        assert res_o["reasoningFloor"] == "helium"

    # Switch back to omo-helium for full routing matrix verification
    orchestrator_ctl.execute_action(["omo-helium", "--no-fleet"])
    probe = _probe_all(codex_usable=True)

    # Helium-optimal AGY roles emit exact Gemini Helium (Medium|High|XHigh)
    for cat, exp_slug, exp_disp in (
        ("explore", "gemini-helium-medium", "Gemini Helium (Medium)"),
        ("librarian", "gemini-helium-high", "Gemini Helium (High)"),
        ("reflection", "gemini-helium-high", "Gemini Helium (High)"),
        ("quick", "gemini-helium-high", "Gemini Helium (High)"),
        ("quick-worker", "gemini-helium-high", "Gemini Helium (High)"),
        ("unspecified-low", "gemini-helium-high", "Gemini Helium (High)"),
        ("writing", "gemini-helium-high", "Gemini Helium (High)"),
        ("qa-executor", "gemini-helium-xhigh", "Gemini Helium (XHigh)"),
        ("omo-native-qa-executor", "gemini-helium-xhigh", "Gemini Helium (XHigh)"),
    ):
        r = agent_routing.resolve_route(category=cat, probe=probe)
        assert r["ok"] is True and r["harness"] == "agy", (cat, r)
        assert r["resolvedModel"] == exp_slug, (cat, r)
        assert f'Model="{exp_disp}"' in str(r["dispatch"]), (cat, r["dispatch"])

    # deep-worker routes to Codex Sol when usable, and Helium XHigh on native AGY fallback
    r_dw_cx = agent_routing.resolve_route(category="deep-worker", probe=probe)
    assert r_dw_cx["harness"] == "codex" and "sol" in str(r_dw_cx["resolvedModel"])
    r_dw_agy = agent_routing.resolve_route(category="deep-worker", probe=_probe_all(codex_usable=False))
    assert r_dw_agy["harness"] == "agy" and r_dw_agy["resolvedModel"] == "gemini-helium-xhigh"
    assert 'Model="Gemini Helium (XHigh)"' in str(r_dw_agy["dispatch"])

    # Frontier AGY roles stay Carbon (High)
    for cat in ("architect", "plan-consultant", "visual-engineering", "artistry"):
        r = agent_routing.resolve_route(category=cat, probe=probe)
        assert r["harness"] == "agy" and r["resolvedModel"] == "gemini-4-carbon-high", (cat, r)
        assert 'Model="Gemini Carbon (High)"' in str(r["dispatch"])

    # Neon-pinned roles stay Neon
    for cat, exp_disp in (
        ("unspecified-high", "Gemini Neon (XHigh)"),
        ("dream", "Gemini Neon (XHigh)"),
        ("multimodal-looker", "Gemini Neon (High)"),
    ):
        r = agent_routing.resolve_route(category=cat, probe=probe)
        assert r["harness"] == "agy" and f'Model="{exp_disp}"' in str(r["dispatch"]), (cat, r)

    # Ultra-light extraction roles stay Hydrogen (Low)
    for cat in ("facts", "kibitzer"):
        r = agent_routing.resolve_route(category=cat, probe=probe)
        assert r["harness"] == "agy" and r["resolvedModel"] == "gemini-4-hydrogen-low", (cat, r)
        assert 'Model="Gemini Hydrogen (Low)"' in str(r["dispatch"])

    # Codex frontier & adversarial review roles stay on Codex
    for cat, exp_sub in (
        ("ultrabrain", "astra"),
        ("deep", "astra"),
        ("deep-high", "astra"),
        ("deep-low", "sol"),
        ("plan-reviewer", "astra"),
        ("gate-reviewer", "astra"),
        ("omo-native-gate-reviewer", "astra"),
        ("omo-native-code-reviewer", "astra"),
    ):
        r = agent_routing.resolve_route(category=cat, probe=probe)
        assert r["harness"] == "codex" and exp_sub in str(r["resolvedModel"]), (cat, r)

    # apply_reasoning_floor & optimize_workflow_model under floor="helium"
    assert hp.apply_reasoning_floor("gemini-4-hydrogen-high", "quick", "helium") == "gemini-helium-high"
    assert hp.apply_reasoning_floor("gemini-helium-xhigh", "qa-executor", "helium") == "gemini-helium-xhigh"
    assert hp.apply_reasoning_floor("gemini-helium-medium", "writing", "helium") == "gemini-helium-medium"
    assert hp.apply_reasoning_floor("gemini-4-hydrogen-low", "facts", "helium") == "gemini-4-hydrogen-low"
    assert hp.optimize_workflow_model("qa-executor", None, "inherit", "Gemini Helium (XHigh)", "helium") == "Gemini Helium (XHigh)"
    assert hp.optimize_workflow_model("quick", None, "flash", "Gemini Hydrogen (High)", "helium") == "Gemini Helium (High)"
    assert hp.optimize_workflow_model("architect", None, "pro", "Gemini Helium (XHigh)", "helium") == "Gemini Carbon (High)"
    assert hp.optimize_workflow_model("gate-reviewer", None, "pro", "Gemini Helium (XHigh)", "helium") == "Gemini Carbon (High)"

    # 2. SubagentModelTierGuard under floor="helium"
    def _eval(sub_type: str, model_val: str | None) -> dict[str, object]:
        args: dict[str, str] = {"TypeName": sub_type, "Prompt": "verify"}
        if model_val is not None:
            args["Model"] = model_val
        return dict(hook_pre_tool.evaluate_pre_tool(json.dumps({
            "conversationId": "c-helium-guard",
            "cwd": str(tmp_path),
            "toolCall": {"name": "invoke_subagent", "args": args},
        })))

    for allowed_sub in ("qa-executor", "omo-native-qa-executor", "deep-worker", "unspecified-low", "writing", "quick", "quick-worker"):
        assert _eval(allowed_sub, "Gemini Helium (High)")["decision"] == "allow", allowed_sub
        assert _eval(allowed_sub, "Gemini Helium (XHigh)")["decision"] == "allow", allowed_sub
        assert _eval(allowed_sub, "Gemini Hydrogen (High)")["decision"] == "deny", allowed_sub
        assert _eval(allowed_sub, "flash_lite")["decision"] == "deny", allowed_sub

    assert _eval("qa-executor", "Gemini Helium (Low)")["decision"] == "deny"
    for frontier_sub in ("architect", "gate-reviewer", "omo-native-gate-reviewer", "plan-consultant", "visual-engineering", "ultrabrain"):
        assert _eval(frontier_sub, "Gemini Helium (XHigh)")["decision"] == "deny", frontier_sub
        assert _eval(frontier_sub, "Gemini Helium (High)")["decision"] == "deny", frontier_sub
        assert _eval(frontier_sub, "Gemini Carbon (High)")["decision"] == "allow", frontier_sub

    assert _eval("explore", "Gemini Helium (Medium)")["decision"] == "allow"
    assert _eval("facts", "Gemini Hydrogen (Low)")["decision"] == "allow"

    # Under omo-orch-helium (executor=Gemini Helium XHigh), omitted/inherit on qa-executor is allowed
    orchestrator_ctl.execute_action(["omo-orch-helium", "--no-fleet"])
    assert _eval("qa-executor", None)["decision"] == "allow"
    assert _eval("qa-executor", "inherit")["decision"] == "allow"
    assert _eval("architect", "inherit")["decision"] == "deny"

    # Explicit user override in agy-omo.jsonc is respected even under floor="helium"
    agy_cfg.write_text(json.dumps({
        "routing_strategy": "omo-hybrid",
        "reasoning_floor": "helium",
        "categories": {"writing": {"models": ["gemini-4-carbon-high"], "subagent_tier": "pro", "min_tier": "pro"}},
    }), encoding="utf-8")
    r_custom = agent_routing.resolve_route(category="writing", probe=probe)
    assert r_custom["harness"] == "agy" and r_custom["resolvedModel"] == "gemini-4-carbon-high"

    # DAG / workflow optimizer under floor="helium" MUST route explore -> Helium (Medium), librarian -> Helium (High), facts/kibitzer -> Hydrogen (Low)
    assert hp.optimize_workflow_model("explore", "gemini-helium-medium", "flash_lite", "Gemini Neon (High)", floor="helium") == "Gemini Helium (Medium)"
    assert hp.optimize_workflow_model("librarian", "gemini-helium-high", "flash", "Gemini Neon (High)", floor="helium") == "Gemini Helium (High)"
    assert hp.optimize_workflow_model("facts", "gemini-4-hydrogen-low", "flash_lite", "Gemini Neon (High)", floor="helium") == "Gemini Hydrogen (Low)"
    assert hp.optimize_workflow_model("kibitzer", "gemini-4-hydrogen-low", "flash_lite", "Gemini Neon (High)", floor="helium") == "Gemini Hydrogen (Low)"
