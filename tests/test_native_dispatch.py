from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

import agent_routing
import external_agents
import external_agents_mcp
import hc_fleet_transport
import hook_session_start
import omo_agents_sync


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    agy = tmp_path / "agy-omo.jsonc"
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "omo.jsonc"))
    monkeypatch.setattr(agent_routing, "find_binary", lambda name: f"/bin/{name}")

    def probe(live_check: bool = False) -> dict[str, agent_routing.ProbeEntry]:
        return {name: {"installed": True, "usable": True} for name in ("agy", "codex", "hc")}

    monkeypatch.setattr(agent_routing, "probe_harnesses", probe)
    monkeypatch.setattr(external_agents, "probe_harnesses", probe)
    agy.write_text(json.dumps({"routing_strategy": "agy-native-first", "quota_balance": False}), encoding="utf8")
    return agy


def test_config_switches_session_and_mcp_together(config: Path) -> None:
    for model, expected in (
        ("gemini-4-neon-medium", 'invoke_subagent(TypeName="artistry", Model="pro")'),
        ("gpt-6.2-sol", 'omo-native_agents.run(category="artistry")'),
    ):
        config.write_text(json.dumps({
            "routing_strategy": "agy-native-first", "quota_balance": False,
            "categories": {"artistry": {"models": [model], "subagent_tier": "flash", "min_tier": "pro"}},
        }), encoding="utf8")
        error, route = external_agents_mcp._handle_call("route", {"category": "artistry"})
        assert not error
        assert route["dispatch"] == expected
        matrix = hook_session_start._build_agent_matrix_message()
        assert f"artistry: {expected} [{route['harness']}/{model}]" in matrix


def test_native_deep_dispatch_exists_and_passes_guard(config: Path) -> None:
    route = agent_routing.resolve_route(category="deep")
    assert route.get("dispatch") == 'invoke_subagent(TypeName="deep-high", Model="pro")'
    plugin = Path(__file__).resolve().parents[1] / "plugins" / "omo-native"
    agents = config.parent / "agents"
    omo_agents_sync.sync_agents(agents_dir=str(agents))
    assert (agents / "deep-high.md").is_file()
    hooks = json.loads((plugin / "hooks.json").read_text(encoding="utf8"))
    pre = hooks["omo-native-pre-tool"]["PreToolUse"]
    commands = [h["command"] for entry in pre if re.fullmatch(entry["matcher"], "invoke_subagent") for h in entry["hooks"]]
    assert commands, "The runtime must actually deliver invoke_subagent to its guard"
    for tier, expected in (("flash", "deny"), ("pro", "allow")):
        args = {"TypeName": "deep-high", "Model": tier, "Prompt": "trace"}
        payload = {"conversationId": "test", "cwd": str(config.parent),
                   "toolCall": {"name": "invoke_subagent", "args": args}}
        for command in commands:
            proc = subprocess.run(
                [sys.executable, *shlex.split(command)[1:]], cwd=plugin,
                input=json.dumps(payload), text=True, capture_output=True, timeout=10, check=True,
            )
            assert json.loads(proc.stdout)["decision"] == expected


def test_provider_denial_never_offers_a_dispatch(config: Path) -> None:
    config.with_name("omo.jsonc").write_text('{"task":{"allowedProviders":["openai"]}}', encoding="utf8")
    error, route = external_agents_mcp._handle_call("route", {"category": "quick"})
    assert error and not route.get("dispatch")
    assert "quick: unavailable" in hook_session_start._build_agent_matrix_message()


def test_cross_harness_uses_omo_choice(config: Path) -> None:
    config.write_text('{"routing_strategy":"hc-cross-harness","quota_balance":false}', encoding="utf8")
    config.with_name("omo.jsonc").write_text(
        '{"categories":{"quick":{"models":["chatgpt-subscription/gpt-6.2-sol:medium"]}}}', encoding="utf8"
    )
    matrix = hook_session_start._build_agent_matrix_message()
    assert 'quick: omo-native_agents.run(category="quick") [codex/gpt-6.2-sol]' in matrix


@pytest.mark.parametrize("manifest", ["hooks.json", "mcp_config.json"])
def test_windows_fleet_source_restores_posix_interpreter(
    manifest: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = json.loads((Path(hc_fleet_transport.PLUGIN_ROOT) / manifest).read_text(encoding="utf8"))
    windows = hc_fleet_transport.render_for_os(manifest, "windows")
    data = json.loads(windows)
    command = (data["mcpServers"]["agents"]["command"] if manifest == "mcp_config.json"
               else data["omo-native-session-start"]["SessionStart"][0]["command"])
    assert shlex.split(command)[0] == "python"
    (tmp_path / manifest).write_bytes(windows)
    monkeypatch.setattr(hc_fleet_transport, "PLUGIN_ROOT", str(tmp_path))
    assert json.loads(hc_fleet_transport.render_for_os(manifest, "unix")) == original
