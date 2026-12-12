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
    assert hc_fleet_config.sync_omo_jsonc_remote("pangyo", local_path=str(cfg_file)) is True
    assert written["pangyo:.omo/omo.jsonc.bak-agy-sync"] == b'{"old": true}\n'
    assert written["pangyo:.omo/omo.jsonc"] == cfg_file.read_bytes()
