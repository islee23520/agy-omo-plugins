from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_routing  # noqa: E402
import external_agents_mcp  # noqa: E402
import hook_session_start  # noqa: E402
import quota_allocator as qa  # noqa: E402


def _setup_quotas(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    codex_used_7d: float,
    claude_used_7d: float,
    codex_used_5h: float | None = None,
    codex_resets_at: float | None = None,
    claude_resets_at: float | None = None,
) -> None:
    now = time.time()
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    monkeypatch.delenv("OMO_QUOTA_BALANCE", raising=False)
    monkeypatch.setenv("OMO_CODEX_HOME", str(tmp_path / "empty-codex"))

    cdx_rl: dict[str, object] = {
        "primary": {"used_percent": codex_used_7d, "window_minutes": 10080.0, "resets_at": codex_resets_at or (now + 7200)},
    }
    if codex_used_5h is not None:
        cdx_rl["secondary"] = {"used_percent": codex_used_5h, "window_minutes": 300.0, "resets_at": now + 3600}
    cdx_file = tmp_path / "codex-rate-limits.json"
    cdx_file.write_text(json.dumps({"ts": now, "rate_limits": cdx_rl}), encoding="utf-8")
    monkeypatch.setenv("OMO_CODEX_RATE_LIMITS_PATH", str(cdx_file))

    cld_file = tmp_path / "claude-rate-limits.json"
    cld_file.write_text(
        json.dumps({"ts": now, "seven_day": {"used_percentage": claude_used_7d, "resets_at": claude_resets_at or (now + 7200)}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_CLAUDE_RATE_LIMITS_PATH", str(cld_file))

    monkeypatch.setattr(agent_routing, "find_binary", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(qa, "find_binary", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(agent_routing.mp, "resolve_jsonc_candidate", lambda *_a, **_kw: None)


def _full_probe() -> dict[str, dict[str, object]]:
    return {
        "codex": {"installed": True, "usable": True},
        "claude": {"installed": True, "usable": True},
        "agy": {"installed": True, "usable": True},
    }


def test_generous_claude_shifts_flexible_codex_category(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=65.0, claude_used_7d=15.0)
    probe = _full_probe()

    res = agent_routing.resolve_route(category="deep-low", probe=probe)
    assert res["ok"] is True
    assert res["harness"] == "claude"
    assert res["resolvedModel"] == "sonnet"
    assert res["recommendedTemplate"] == "claude-worker"
    assert res["quotaRebalanced"] is True
    assert res["modelSource"] == "quota-balance"

    res_q = agent_routing.resolve_route(category="quick", probe=probe)
    assert res_q["harness"] == "claude" and res_q["resolvedModel"] == "haiku" and res_q["quotaRebalanced"] is True


def test_generous_codex_shifts_claude_category_without_leaking_astra(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=10.0, claude_used_7d=60.0)
    probe = _full_probe()

    res = agent_routing.resolve_route(category="unspecified-high", probe=probe)
    assert res["harness"] == "codex"
    assert res["recommendedTemplate"] == "codex-sol"
    assert "astra" not in str(res["resolvedModel"]).lower()
    assert res["quotaRebalanced"] is True

    # omo-native-code-reviewer has codex-reviewer as fallback template, which must be sanitized to codex-sol (never Astra)
    res_rev = agent_routing.resolve_route(category="omo-native-code-reviewer", probe=probe)
    assert res_rev["harness"] == "codex"
    assert res_rev["recommendedTemplate"] == "codex-sol"
    assert "astra" not in str(res_rev["resolvedModel"]).lower()


def test_small_margin_avoids_jitter_and_low_quota_triggers_shift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _full_probe()
    # Codex 63% rem (37% used) vs Claude 70% rem (30% used): margin 7% < 10% -> no jitter
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=37.0, claude_used_7d=30.0)
    res_keep = agent_routing.resolve_route(category="deep-low", probe=probe)
    assert res_keep["harness"] == "codex" and res_keep["quotaRebalanced"] is False

    # Codex 12% rem (88% used, <20% low floor) vs Claude 20% rem (80% used, +8% margin >= 5%) -> shifts to Claude
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=88.0, claude_used_7d=80.0)
    res_low = agent_routing.resolve_route(category="deep-low", probe=probe)
    assert res_low["harness"] == "claude" and res_low["quotaRebalanced"] is True


def test_5h_bottleneck_and_past_reset_timestamp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _full_probe()
    # Codex 7d=90% rem (10% used) but 5h=8% rem (92% used) -> effective Codex=8% < Claude=60% -> shifts to Claude
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=10.0, claude_used_7d=40.0, codex_used_5h=92.0)
    res_5h = agent_routing.resolve_route(category="deep-low", probe=probe)
    assert res_5h["harness"] == "claude" and res_5h["quotaRebalanced"] is True

    # Past resets_at treats Claude window as 100% remaining -> overrides 95% used
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=50.0, claude_used_7d=95.0, claude_resets_at=time.time() - 60)
    q = qa.read_harness_quotas()
    assert q["claude"]["remainingPct"] == 100.0  # type: ignore[index]
    assert q["preferred"] == "claude"


def test_pinned_categories_and_explicit_overrides_never_rebalance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=0.0, claude_used_7d=85.0)
    probe = _full_probe()

    for cat, expected_h in (("visual-engineering", "agy"), ("writing", "agy"), ("multimodal-looker", "agy"), ("artistry", "claude"), ("architect", "claude"), ("plan-consultant", "claude")):
        res = agent_routing.resolve_route(category=cat, probe=probe)
        assert res["harness"] == expected_h
        assert res["quotaRebalanced"] is False

    assert agent_routing.resolve_route(category="unspecified-high", harness="claude", probe=probe)["harness"] == "claude"
    assert agent_routing.resolve_route(category="deep-low", harness="codex", fallback="none", probe=probe)["harness"] == "codex"

    monkeypatch.setenv("OMO_QUOTA_BALANCE", "0")
    assert agent_routing.resolve_route(category="unspecified-high", probe=probe)["harness"] == "claude"


def test_astra_categories_stay_pinned_and_quota_balance_false_disables_all_rebalancing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=75.0, claude_used_7d=10.0)
    probe = _full_probe()

    # Astra frontier guide categories stay pinned to Codex Astra even when Claude has higher quota
    for astra_cat in ("ultrabrain", "deep-high", "plan-reviewer", "gate-reviewer", "omo-native-gate-reviewer"):
        res = agent_routing.resolve_route(category=astra_cat, probe=probe)
        assert res["harness"] == "codex"
        assert "astra" in str(res["resolvedModel"]).lower()
        assert res["quotaRebalanced"] is False

    # Flexible category shifts when quota_balance is enabled (default), then stays pinned when quota_balance=false in omo.jsonc
    assert agent_routing.resolve_route(category="deep-low", probe=probe)["harness"] == "claude"
    cfg_file = tmp_path / "no-qbal-omo.jsonc"
    cfg_file.write_text('{"quota_balance": false}', encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))
    res_pinned = agent_routing.resolve_route(category="deep-low", probe=probe)
    assert res_pinned["harness"] == "codex"
    assert res_pinned["quotaRebalanced"] is False

    # Plugin-owned `agy-omo.jsonc` wins over legacy `omo.jsonc`
    monkeypatch.delenv("OMO_CONFIG_PATH")
    agy_file = tmp_path / "agy-omo.jsonc"
    agy_file.write_text('{"routing_strategy": "hc-cross-harness", "quota_balance": false}', encoding="utf-8")
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_file))
    assert agent_routing.resolve_route(category="deep-low", probe=probe)["harness"] == "codex"
    agy_file.write_text('{"routing_strategy": "hc-cross-harness", "quota_balance": true}', encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg_file))
    assert agent_routing.resolve_route(category="deep-low", probe=probe)["harness"] == "claude"


def test_proportional_multi_task_allocation_and_mcp_route(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probe = _full_probe()
    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=20.0, claude_used_7d=80.0)
    alloc_c = qa.allocate_tasks(count=5, category="deep-low", probe=probe)
    assert alloc_c["counts"] == {"codex": 4, "claude": 1}
    assert alloc_c["slots"][0]["harness"] == "codex"  # type: ignore[index]

    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=70.0, claude_used_7d=10.0)
    alloc_l = qa.allocate_tasks(count=4, category="deep-low", probe=probe)
    assert alloc_l["counts"] == {"codex": 1, "claude": 3}
    assert alloc_l["slots"][0]["harness"] == "claude"  # type: ignore[index]

    monkeypatch.setattr(external_agents_mcp.ea, "resolve_route", lambda **kw: agent_routing.resolve_route(probe=probe, **kw))
    monkeypatch.setattr(qa, "probe_harnesses", lambda live_check=False: probe)
    is_err, mcp_res = external_agents_mcp._handle_call("route", {"count": 4, "category": "deep-low"})
    assert not is_err
    assert mcp_res["counts"] == {"codex": 1, "claude": 3}
    assert "quotas" in mcp_res


def test_session_start_includes_quota_aware_allocation_summary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import external_agents  # noqa: PLC0415

    _setup_quotas(tmp_path, monkeypatch, codex_used_7d=37.0, claude_used_7d=10.0)
    monkeypatch.setattr(external_agents, "probe_harnesses", lambda live_check=False: {
        "codex": {"usable": True, "models": {}}, "claude": {"usable": True}, "agy": {"usable": True}, "hc": {"usable": True, "templates": []}, "omo": {"usable": True, "version": "5.1.101"},
    })
    out = hook_session_start._build_agent_matrix_message()
    assert "Quota-aware allocation:" in out
    assert "codex 63% vs claude 90% (prefer claude)" in out
