from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "plugins/omo-native/scripts"))
import ultimate_browser as ub  # noqa: E402


@pytest.fixture
def ready(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    source = tmp_path / "omo-ai/plugin/skills/ultimate-browsing/SKILL.md"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"UPSTREAM MUST ONLY BE READ IN WORKER\r\n")
    monkeypatch.setenv("OMO_AI_ROOT", str(tmp_path / "omo-ai"))
    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    monkeypatch.setattr(ub.external_agents, "find_binary", lambda name: f"/fake/{name}")
    calls = []

    def run(**kwargs):
        calls.append(kwargs)
        return {"ok": True, "executionMode": "hc-lane", "laneAddress": "t7", "output": "worker evidence"}

    monkeypatch.setattr(ub.external_agents, "run_agent", run)
    return source, calls


@pytest.mark.parametrize("harness", ["auto", "codex", "claude"])
def test_delegates_original_skill_to_hc_without_agy_fallback(ready, harness):
    source, calls = ready
    before = source.read_bytes()
    result = ub.delegate("Read https://example.com and return evidence", harness=harness)
    assert result["ok"] is True
    assert len(calls) == 1
    call = calls[0]
    assert call["harness"] == ("codex" if harness == "auto" else harness)
    assert call["execution_mode"] == "hc"
    assert call["fallback"] == "none"
    assert call["keep_lane"] is True
    assert str(source) in call["prompt"]
    assert "UPSTREAM MUST ONLY BE READ IN WORKER" not in call["prompt"]
    assert source.read_bytes() == before


@pytest.mark.parametrize("missing", ["hc", "workers", "skill", "disabled"])
def test_unavailable_lanes_return_safe_fallback_without_launch(ready, monkeypatch, missing):
    source, calls = ready
    if missing == "skill":
        source.unlink()
    elif missing == "disabled":
        monkeypatch.setenv("OMO_DISABLE_HC_LANES", "1")
    else:
        monkeypatch.setattr(
            ub.external_agents, "find_binary",
            lambda name: None if name == missing or (missing == "workers" and name in ("codex", "claude")) else f"/fake/{name}",
        )
    result = ub.delegate("Read a page")
    assert result["delegationUnavailable"] is True
    assert "ToS-safe" in result["safeFallback"]
    assert not calls


def test_auto_selects_claude_when_codex_missing(ready, monkeypatch):
    _source, calls = ready
    monkeypatch.setattr(ub.external_agents, "find_binary", lambda name: None if name == "codex" else f"/fake/{name}")
    assert ub.delegate("Read a page")["ok"] is True
    assert calls[0]["harness"] == "claude"


def test_agy_harness_is_rejected_before_launch(ready):
    _source, calls = ready
    assert ub.delegate("Read a page", harness="agy")["delegationUnavailable"] is True
    assert not calls


@pytest.mark.parametrize("has_lane", [False, True])
def test_failed_launch_and_pending_lane_have_different_fallbacks(ready, monkeypatch, has_lane):
    receipt = {"ok": False, "error": "waiting"}
    if has_lane:
        receipt["laneAddress"] = "t7"
    monkeypatch.setattr(ub.external_agents, "run_agent", lambda **kw: dict(receipt))
    result = ub.delegate("Read a page")
    assert bool(result.get("delegationUnavailable")) is not has_lane
    assert bool(result.get("safeFallback")) is not has_lane


def test_auto_tries_other_worker_only_when_no_lane_was_created(ready, monkeypatch):
    calls = []

    def run(**kwargs):
        calls.append(kwargs["harness"])
        if kwargs["harness"] == "codex":
            return {"ok": False, "error": "codex unavailable"}
        return {"ok": True, "laneAddress": "t8", "executionMode": "hc-lane"}

    monkeypatch.setattr(ub.external_agents, "run_agent", run)
    assert ub.delegate("Read a page")["ok"] is True
    assert calls == ["codex", "claude"]
