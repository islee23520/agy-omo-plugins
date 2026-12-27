#!/usr/bin/env python3
"""Negative lifecycle tests proving zero zombie `hc` lanes and honest Stop-driver tracking."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hc_lane_runner as hlr  # noqa: E402
import hc_lanes  # noqa: E402
import hook_state  # noqa: E402
import stop_drivers  # noqa: E402


def _mock_catalog() -> list[dict[str, object]]:
    return [{"name": "codex-astra", "harness": "codex", "model": "gpt-6.3-astra", "effort": "high", "readOnly": False, "command": "codex --no-daemon"}]


def test_blocked_spawn_and_initial_send_failure_kill_and_remove_lane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())
    verbs: list[str] = []

    def fake_blocked(_hc: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        verbs.append(args[0])
        if args[0] == "run":
            return 0, {"ok": True, "id": "t7", "address": "t7", "first_message": {"sent": False, "reason": "trust"}}, "{}"
        if args[0] == "read":
            return 0, {"output": "trust prompt"}, "trust prompt"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_blocked)
    res = hlr.hc_run_lane("/usr/local/bin/hc", "codex", "implementer", "work", str(tmp_path), "gpt-6.3-astra", "high", False, True, "codex-astra")
    assert res["ok"] is False and res["blocked"] is True and res["laneAddress"] == "t7" and res["killed"] is True
    assert "kill" in verbs and "rm" in verbs

    verbs2: list[str] = []
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: [])

    def fake_send_fail(_hc: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        verbs2.append(args[0])
        if args[0] == "run":
            return 0, {"ok": True, "id": "t8", "address": "t8"}, "{}"
        if args[0] == "wait":
            return 0, {"ok": True, "reason": "idle", "status": "idle"}, "{}"
        if args[0] == "send":
            return 1, {"ok": False, "error": "send rejected"}, "send rejected"
        if args[0] == "read":
            return 0, {"output": "boot screen"}, "boot screen"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_send_fail)
    res2 = hlr.hc_run_lane("/usr/local/bin/hc", "claude", "implementer", "work", str(tmp_path), "sonnet", "medium", False, True, None)
    assert res2["ok"] is False and res2["killed"] is True
    assert "kill" in verbs2 and "rm" in verbs2
    state_file = tmp_path / "surface" / "_hc_lanes.json"
    st = json.loads(state_file.read_text(encoding="utf-8"))
    assert "t8" not in st["lanes"]


def test_timeout_keep_lane_persists_running_and_kill_on_timeout_reaps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())
    now = [100.0]
    monkeypatch.setattr(hlr.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(hlr.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    verbs: list[str] = []

    def fake_timeout(_hc: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        verbs.append(args[0])
        if args[0] == "run":
            return 0, {"ok": True, "id": "t9", "address": "t9"}, "{}"
        if args[0] == "wait":
            now[0] += 2.0
            return 0, {"ok": False, "reason": "timeout", "status": "working"}, "{}"
        if args[0] == "get":
            return 0, {"terminal": {"id": "t9", "status": "working"}}, "{}"
        if args[0] == "read":
            return 0, {"output": "still working"}, "still working"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_timeout)
    res = hlr.hc_run_lane("/usr/local/bin/hc", "codex", "implementer", "slow", str(tmp_path), "gpt-6.3-astra", "high", False, True, "codex-astra", timeout_seconds=1, keep_lane=True, conv_id="conv-life-1")
    assert res["ok"] is False and res["waitReason"] == "timeout" and res["status"] == "working"
    assert "kill" not in verbs
    st = json.loads((tmp_path / "surface" / "_hc_lanes.json").read_text(encoding="utf-8"))
    assert st["lanes"]["t9"]["status"] == "running"
    has_active, driver = stop_drivers.check_active_hc_lanes("conv-life-1", "sig1", lambda *_a: True)
    assert has_active is True and driver is not None and driver["decision"] == "continue"

    verbs.clear()
    res_kill = hlr.hc_run_lane("/usr/local/bin/hc", "codex", "implementer", "slow", str(tmp_path), "gpt-6.3-astra", "high", False, True, "codex-astra", timeout_seconds=1, keep_lane=True, kill_on_timeout=True)
    assert res_kill["ok"] is False and res_kill["killed"] is True and res_kill["keepLane"] is False
    assert "kill" in verbs and "rm" in verbs


def test_cancel_check_and_post_spawn_exception_reap_lane(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())
    verbs: list[str] = []

    def fake_run(_hc: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        verbs.append(args[0])
        if args[0] == "run":
            return 0, {"ok": True, "id": "t10", "address": "t10"}, "{}"
        if args[0] == "get":
            return 0, {"terminal": {"id": "t10", "status": "working"}}, "{}"
        if args[0] == "read":
            return 0, {"output": "partial"}, "partial"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_run)
    res = hlr.hc_run_lane("/usr/local/bin/hc", "codex", "implementer", "work", str(tmp_path), "gpt-6.3-astra", "high", False, True, "codex-astra", cancel_check=lambda: True)
    assert res["ok"] is False and res["waitReason"] == "cancelled" and res["killed"] is True
    assert "kill" in verbs and "rm" in verbs

    verbs.clear()
    monkeypatch.setattr(hlr, "_get_lane_status", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        hlr.hc_run_lane("/usr/local/bin/hc", "codex", "implementer", "work", str(tmp_path), "gpt-6.3-astra", "high", False, True, "codex-astra")
    assert "kill" in verbs and "rm" in verbs


def test_hc_launch_blocked_records_running_and_cleanup_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hc_lanes, "find_binary", lambda n: "/usr/local/bin/hc" if n == "hc" else None)
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())

    def fake_sub(cmd: list[str], **_kw: object) -> object:
        class _R:
            returncode = 0
            stdout = json.dumps({"ok": True, "id": "t11", "address": "t11", "first_message": {"sent": False}})
            stderr = ""
        return _R()

    monkeypatch.setattr(hc_lanes.subprocess, "run", fake_sub)
    out = hc_lanes.hc_launch("codex-astra", "work", cwd=str(tmp_path), conv_id="conv-life-2")
    assert out["ok"] is False and out["blocked"] is True and out["laneAddress"] == "t11"
    assert "hc kill t11" in str(out.get("cleanupHint") or "")
    has_active, _drv = stop_drivers.check_active_hc_lanes("conv-life-2", "sig2", lambda *_a: True)
    assert has_active is False
