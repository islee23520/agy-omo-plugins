from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo_config  # noqa: E402
import external_agents as ea  # noqa: E402
import external_agents_mcp_tools  # noqa: E402
import hc_fleet_transport  # noqa: E402
import hc_lane_runner  # noqa: E402


def test_codex_fast_tier_argv_and_template_selection() -> None:
    argv = hc_lane_runner.build_interactive_argv("codex", "gpt-6.1-sol", "medium", False, True, service_tier="fast")
    assert "-c" in argv and 'service_tier="fast"' in argv

    catalog: list[hc_lane_runner.HcTemplateInfo] = [
        hc_lane_runner._enrich_template("codex-sol", "Sol", 'codex --no-daemon -m gpt-6.1-sol -c model_reasoning_effort="medium"'),
        hc_lane_runner._enrich_template("codex-sol-fast", "Sol fast", 'codex --no-daemon -m gpt-6.1-sol -c model_reasoning_effort="medium" -c service_tier="fast"'),
        hc_lane_runner._enrich_template("codex-quick", "Quick", 'codex --no-daemon -m gpt-6-luna -c model_reasoning_effort="low"'),
        hc_lane_runner._enrich_template("codex-quick-fast", "Quick fast", 'codex --no-daemon -m gpt-6-luna -c model_reasoning_effort="low" -c service_tier="fast"'),
    ]

    assert hc_lane_runner._pick_template(catalog, "codex", False, "codex-sol", None, None, None, False, service_tier=None) == "codex-sol"
    assert hc_lane_runner._pick_template(catalog, "codex", False, "codex-sol", None, None, None, False, service_tier="fast") == "codex-sol-fast"
    assert hc_lane_runner._pick_template(catalog, "codex", False, "codex-quick", None, None, None, False, service_tier="priority") == "codex-quick-fast"
    assert hc_lane_runner._pick_template(catalog, "codex", False, "codex-sol", "gpt-6.2-astra", "high", None, True, service_tier="fast") is None


def test_fast_templates_render_for_remote_host_catalog() -> None:
    raw = (REPO_ROOT / "templates" / "herdr-core" / "codex-sol-fast.md").read_bytes()
    rendered = hc_fleet_transport.render_template_for_host("codex-sol-fast.md", raw, {"gpt-6.2-sol"}).decode("utf-8")
    assert "-m gpt-6.2-sol" in rendered
    assert '-c service_tier="fast"' in rendered


def test_run_codex_direct_and_mcp_schema_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd, **_kw):  # type: ignore[no-untyped-def]
        seen.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(ea.subprocess, "run", fake_run)
    rc, _, _, _ = ea._run_codex("/usr/bin/codex", str(tmp_path), "hi", True, False, "gpt-6.1-sol", "medium", None, 30, {}, service_tier="fast")
    assert rc == 0 and 'service_tier="fast"' in seen[-1]
    rc2, _, _, _ = ea._run_codex("/usr/bin/codex", str(tmp_path), "hi", True, False, "gpt-6.1-sol", "medium", "tid-1", 30, {}, service_tier="priority")
    assert rc2 == 0 and 'service_tier="priority"' in seen[-1]

    bad = ea.run_agent(harness="codex", prompt="hi", service_tier="invalid-tier")
    assert bad["ok"] is False

    tools = {t["name"]: t for t in external_agents_mcp_tools.build_agent_mcp_tools(["deep-low"])}
    run_props = tools["run"]["inputSchema"]["properties"]  # type: ignore[index]
    assert "serviceTier" in run_props and "fast" in run_props["serviceTier"]["enum"]

    cfg_path = tmp_path / "agy-omo.jsonc"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg_path))
    agy_omo_config.ensure_default_agy_omo_config()
    assert agy_omo_config.get_codex_service_tier() == "default"


def test_omo_fast_suffix_translates_to_base_model_and_service_tier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import json
    import agent_routing

    statusline_dir = REPO_ROOT / "statusline"
    if str(statusline_dir) not in sys.path:
        sys.path.insert(0, str(statusline_dir))
    import statusline_hc_lanes

    omo_cfg = tmp_path / "omo.jsonc"
    omo_cfg.write_text(
        json.dumps({
            "categories": {
                "quick": {"models": [{"model": "chatgpt-subscription/gpt-6-luna-fast", "reasoning": "low"}]},
                "deep-low": {"models": [{"model": "chatgpt-subscription/gpt-6.2-sol-fast", "reasoning": "medium"}]},
            }
        }),
        encoding="utf-8",
    )
    agy_cfg = tmp_path / "agy-omo.jsonc"
    agy_cfg.write_text(json.dumps({"routing_strategy": "hc-cross-harness", "quota_balance": False}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")
    probe: dict[str, agent_routing.ProbeEntry] = {
        "codex": {"installed": True, "usable": True, "reason": "ready"},
        "claude": {"installed": False, "usable": False, "reason": "disabled"},
        "agy": {"installed": True, "usable": True, "reason": "ready"},
    }

    r_quick = agent_routing.resolve_route(category="quick", probe=probe)
    assert r_quick["resolvedModel"] == "gpt-6-luna"
    assert r_quick["resolvedServiceTier"] == "fast"
    assert r_quick["recommendedTemplate"] == "codex-quick-fast"

    r_sol = agent_routing.resolve_route(category="deep-low", probe=probe)
    assert r_sol["resolvedModel"] == "gpt-6.2-sol"
    assert r_sol["resolvedServiceTier"] == "fast"
    assert r_sol["recommendedTemplate"] == "codex-sol-fast"

    argv = hc_lane_runner.build_interactive_argv("codex", "gpt-6-luna-fast", "low", False, True)
    assert "gpt-6-luna" in argv and "gpt-6-luna-fast" not in argv and 'service_tier="fast"' in argv

    seen: list[list[str]] = []
    monkeypatch.setattr(ea.subprocess, "run", lambda cmd, **_kw: (seen.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", "")))
    rc, _, _, _ = ea._run_codex("/usr/bin/codex", str(tmp_path), "hi", True, False, "gpt-6-luna-fast", "low", None, 30, {})
    assert rc == 0 and "gpt-6-luna" in seen[-1] and "gpt-6-luna-fast" not in seen[-1] and 'service_tier="fast"' in seen[-1]

    catalog: list[hc_lane_runner.HcTemplateInfo] = [
        hc_lane_runner._enrich_template("codex-quick", "Quick", 'codex --no-daemon -m gpt-6-luna -c model_reasoning_effort="low"'),
        hc_lane_runner._enrich_template("codex-quick-fast", "Quick fast", 'codex --no-daemon -m gpt-6-luna -c model_reasoning_effort="low" -c service_tier="fast"'),
        hc_lane_runner._enrich_template("codex-sol-fast", "Sol fast", 'codex --no-daemon -m gpt-6.2-sol -c model_reasoning_effort="medium" -c service_tier="fast"'),
    ]
    assert hc_lane_runner._pick_template(catalog, "codex", False, "codex-quick-fast", "gpt-6-luna", "low", None, False, service_tier="default") == "codex-quick"
    assert hc_lane_runner._pick_template(catalog, "codex", False, "codex-astra", "gpt-6.3-astra", "xhigh", None, False, service_tier="fast") is None
    assert hc_lane_runner._pick_template(catalog, "codex", False, "codex-astra", "gpt-6.3-astra", "xhigh", "linux-peer", False, service_tier="fast") is None

    mdl_lbl = statusline_hc_lanes._extract_model(
        {"address": "t1", "template": "codex-quick-fast", "argv": ["codex", "-m", "gpt-6-luna", "-c", 'model_reasoning_effort="low"', "-c", 'service_tier="fast"']},
        None, "", None, 1000.0,
    )
    assert mdl_lbl == "gpt-6-luna (low, fast)"
