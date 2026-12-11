from __future__ import annotations

import json
import os
import subprocess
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
import omo_config  # noqa: E402
import omo_model_policy as mp  # noqa: E402

SAMPLE_OMO_JSONC = """{
  "model_profile": "daily-normal",
  "task": {
    "model_concurrency": {
      // Scarce frontier model: one at a time.
      "proxy/gpt-6.2-astra": 1,
      "proxy/gpt-6.2-sol": 2
    }
  },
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
    "deep-high": { "models": [{ "model": "proxy/gpt-6.2-astra", "reasoning": "high" }] },
    "ultrabrain": { "models": [{ "model": "proxy/gpt-6.2-astra", "reasoning": "max" }] },
    "architect": { "models": [{ "model": "proxy/gpt-6.2-astra", "reasoning": "high" }] }
  },
  "agents": {
    "omo-native-gate-reviewer": { "models": [{ "model": "proxy/gpt-6.2-astra", "reasoning": "high" }] },
    "plan-consultant": { "models": [{ "model": "proxy/gpt-6.2-astra", "reasoning": "high" }] },
    "plan-reviewer": { "models": [{ "model": "proxy/gpt-6.2-astra", "reasoning": "xhigh" }] },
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


def test_omo_jsonc_open_mode_follows_guide_with_concurrency_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = tmp_path / "omo.jsonc"
    cfg_file.write_text(SAMPLE_OMO_JSONC, encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))
    monkeypatch.delenv("OMO_DISABLE_ASTRA", raising=False)
    monkeypatch.delenv("OMO_EXCLUDE_MODELS", raising=False)
    _patch_all_bins(monkeypatch)
    probe = _all_usable_probe()

    policy = mp.get_astra_policy()
    assert policy["mode"] == "open"
    assert policy["astraMaxConcurrency"] == 1
    assert set(policy["astraAllowedTargets"]) == {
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
    assert ultra["astraAllowed"] is True

    # OmO Guide #1 Gemini categories stay AGY-first even when omo.jsonc has non-Gemini workarounds
    vis = agent_routing.resolve_route(category="visual-engineering", probe=probe)
    assert vis["harness"] == "agy"
    assert vis["resolvedModel"] == "gemini-4-carbon-high"
    assert vis["modelSource"] == "agy-guide-first"
    assert vis["astraAllowed"] is True

    wr = agent_routing.resolve_route(category="writing", probe=probe)
    assert wr["harness"] == "agy"
    assert wr["resolvedModel"] == "gemini-4-hydrogen-high"
    assert wr["modelSource"] == "agy-guide-first"

    mm = agent_routing.resolve_route(category="multimodal-looker", probe=probe)
    assert mm["harness"] == "agy"
    assert mm["resolvedModel"] == "gemini-4-neon-medium"
    assert mm["modelSource"] == "agy-guide-first"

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
        assert cr["astraAllowed"] is True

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
    fable_pol = mp.get_astra_policy()
    assert fable_pol["astraMaxConcurrency"] is None
    assert fable_pol["modelProfile"] == "daily-heavy"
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
    assert dlow["astraAllowed"] is True

    # Unmapped external models skip cleanly to the next local runnable candidate (Sol)
    ulow = agent_routing.resolve_route(category="unspecified-low", probe=probe)
    assert ulow["harness"] == "codex"
    assert "sol" in str(ulow["resolvedModel"])
    assert ulow["modelSource"] == "omo.jsonc"

    # Explicit Astra override is permitted in open mode (no artificial category ban)
    forced = agent_routing.resolve_route(category="deep-low", model="gpt-6.2-astra", probe=probe)
    assert forced["ok"] is True
    assert "astra" in str(forced["resolvedModel"])
    assert forced["astraBlockedReason"] is None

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


def test_set_astra_off_and_open_roundtrip_preserves_comments_and_blocks_all_astra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = tmp_path / "omo.jsonc"
    cfg_file.write_text(SAMPLE_OMO_JSONC, encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))
    monkeypatch.delenv("OMO_DISABLE_ASTRA", raising=False)
    monkeypatch.delenv("OMO_EXCLUDE_MODELS", raising=False)
    _patch_all_bins(monkeypatch)
    probe = _all_usable_probe()

    off_policy = mp.set_astra_mode("off")
    assert off_policy["mode"] == "off"
    assert "*astra*" in off_policy["excludeModels"]
    assert "// Scarce frontier model: one at a time." in cfg_file.read_text(encoding="utf-8")

    # Every formerly Astra-designated category reroutes away from Astra
    for cat in ("ultrabrain", "deep-high", "architect", "gate-reviewer", "plan-consultant", "plan-reviewer"):
        route = agent_routing.resolve_route(category=cat, probe=probe)
        assert route["ok"] is True
        assert route["astraPolicy"] == "off"
        assert route["astraAllowed"] is False
        assert "astra" not in str(route["resolvedModel"] or "")
        assert route["recommendedTemplate"] != "codex-astra"

    # Even explicit codex harness avoids Astra (uses Sol instead)
    codex_only = agent_routing.resolve_route(category="ultrabrain", harness="codex", probe=probe)
    assert codex_only["harness"] == "codex"
    assert "sol" in str(codex_only["resolvedModel"])

    # Restoring open mode (or backward-compat 'restrained' alias) removes *astra* while preserving comments & config
    restored_alias = mp.set_astra_mode("restrained")
    assert restored_alias["mode"] == "open"
    assert restored_alias["excludeModels"] == []
    assert mp.set_astra_mode("off")["mode"] == "off"
    restored = mp.set_astra_mode("open")
    assert restored["mode"] == "open"
    assert restored["excludeModels"] == []
    assert "// Scarce frontier model: one at a time." in cfg_file.read_text(encoding="utf-8")
    cfg_data, err = omo_config.load_omo_config(str(cfg_file))
    assert err is None
    assert cfg_data["model_profile"] == "daily-normal"


def test_hc_launch_enforces_astra_off_and_concurrency_cap_without_category_ban(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_file = tmp_path / "omo.jsonc"
    cfg_file.write_text(SAMPLE_OMO_JSONC, encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))
    monkeypatch.delenv("OMO_DISABLE_ASTRA", raising=False)

    fake_hc = tmp_path / "hc"
    fake_hc.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "sub = sys.argv[1] if len(sys.argv) > 1 else ''\n"
        "if sub == 'ls':\n"
        "    live = [{'id': 't1', 'state': 'live', 'template': 'codex-astra'}] if os.environ.get('BUSY_ASTRA') == '1' else []\n"
        "    print(json.dumps({'terminals': live, 'machines': []}))\n"
        "elif sub == 'templates':\n"
        "    print(json.dumps({'templates': [{'name': 'codex-reviewer', 'command': 'codex -m gpt-6.2-astra'}]}))\n"
        "else:\n"
        "    print(json.dumps({'ok': True, 'id': 't42'}))\n",
        encoding="utf-8",
    )
    fake_hc.chmod(0o755)
    monkeypatch.setattr(ea.hc_lanes, "find_binary", lambda n: str(fake_hc) if n == "hc" else None)

    # Open mode -> explicit codex-astra on any category allowed when concurrency is free
    ok_any = ea.hc_launch("codex-astra", "write docs", category="writing")
    assert ok_any["ok"] is True and ok_any["id"] == "t42"

    # Open mode + active Astra lane at concurrency limit (1) -> blocked
    monkeypatch.setenv("BUSY_ASTRA", "1")
    at_cap = ea.hc_launch("codex-astra", "hard debug", category="ultrabrain")
    assert at_cap["ok"] is False and at_cap["policy"] == "astra-concurrency-limit"

    # When task.model_concurrency is omitted, Astra concurrency is unrestricted even when BUSY_ASTRA=1
    no_cap_cfg = tmp_path / "no-cap-omo.jsonc"
    no_cap_cfg.write_text('{"model_profile": "daily-heavy"}', encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(no_cap_cfg))
    assert mp.get_astra_policy()["astraMaxConcurrency"] is None
    unrestricted = ea.hc_launch("codex-astra", "hard debug", category="ultrabrain")
    assert unrestricted["ok"] is True and unrestricted["id"] == "t42"
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))

    # Open mode + idle -> allowed
    monkeypatch.delenv("BUSY_ASTRA", raising=False)
    ok_launch = ea.hc_launch("codex-astra", "hard debug", category="ultrabrain")
    assert ok_launch["ok"] is True and ok_launch["id"] == "t42"

    # Off mode -> blocks both codex-astra and codex-reviewer
    mp.set_astra_mode("off")
    blocked_off = ea.hc_launch("codex-reviewer", "audit diff", category="gate-reviewer")
    assert blocked_off["ok"] is False and blocked_off["policy"] == "astra-disabled-by-config"


def test_mcp_model_policy_and_fleet_omo_jsonc_sync(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_file = tmp_path / ".omo" / "omo.jsonc"
    cfg_file.parent.mkdir(parents=True)
    cfg_file.write_text(SAMPLE_OMO_JSONC, encoding="utf-8")

    # Test MCP `model_policy` tool end-to-end over stdio
    iso_env = dict(os.environ, HOME=str(tmp_path), OMO_CONFIG_PATH=str(cfg_file))
    mcp_script = str(SCRIPTS_DIR / "external_agents_mcp.py")
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "model_policy", "arguments": {"action": "set_astra", "mode": "off"}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "model_policy", "arguments": {"action": "set_astra", "mode": "open"}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-I", mcp_script],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        env=iso_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0
    replies = [json.loads(ln) for ln in proc.stdout.strip().splitlines() if ln.strip()]
    off_payload = json.loads(replies[1]["result"]["content"][0]["text"])
    res_payload = json.loads(replies[2]["result"]["content"][0]["text"])
    assert off_payload["policy"]["mode"] == "off"
    assert res_payload["policy"]["mode"] == "open"

    # Test fleet omo.jsonc sync backs up previous remote file and writes updated bytes
    written: dict[str, bytes] = {}
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda m, rel: b'{"old": true}\n')
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda m, rel, data: written.__setitem__(f"{m}:{rel}", data))
    assert hc_fleet_config.sync_omo_jsonc_remote("pangyo", local_path=str(cfg_file)) is True
    assert written["pangyo:.omo/omo.jsonc.bak-agy-sync"] == b'{"old": true}\n'
    assert written["pangyo:.omo/omo.jsonc"] == cfg_file.read_bytes()
