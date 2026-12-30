"""Tests for `hc` dict-status normalization, Codex boot recovery (H-6), and `orchestrator_metrics` (H-7)."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import agy_omo_shortcuts  # noqa: E402
import hc_lane_runner  # noqa: E402
import orchestrator_metrics  # noqa: E402
import sessions_reader  # noqa: E402

BOOT_SCREEN = (
    ">_ OpenAI Codex (v0.180.0)\n"
    "   ~/workspace/demo\n\n"
    "› Ask Codex to do anything\n"
    "  gpt-6.3-astra default · Context 0% used\n"
)


def test_h6_extract_status_str_and_codex_dict_status_boot_recovery(monkeypatch: pytest.MonkeyPatch) -> None:
    assert hc_lane_runner.extract_status_str({"app": "codex", "state": "idle"}) == "idle"
    assert hc_lane_runner.extract_status_str({}, {"app": "codex", "state": "done"}) == "done"
    assert hc_lane_runner.extract_status_str("  working  ") == "working"
    assert hc_lane_runner.extract_status_str(None, None) == ""

    monkeypatch.setattr(hc_lane_runner, "hc_templates_catalog", lambda *a, **kw: [])
    monkeypatch.setattr(hc_lane_runner.hook_state, "update_hc_lane_state", lambda *a, **kw: None)
    monkeypatch.setattr(hc_lane_runner.hc_lifecycle, "resolve_parent_terminal", lambda *a, **kw: None)
    monkeypatch.setattr(hc_lane_runner.time, "sleep", lambda _s: None)

    # 1) Dict {"app":"codex","state":"idle"} + empty boot screen triggers resend -> real output -> ok=True
    sends: List[str] = []
    read_calls = {"n": 0}

    def fake_hc_ok(_bin: str, args: List[str], timeout: int) -> Tuple[int, Dict[str, object], str]:
        if args[0] == "run":
            return 0, {"ok": True, "address": "lane-dict-1"}, ""
        if args[0] == "get":
            return 0, {"status": {"app": "codex", "state": "idle"}}, ""
        if args[0] == "read":
            read_calls["n"] += 1
            return 0, {"text": BOOT_SCREEN if read_calls["n"] <= 2 else "• Final audit complete.\nVERDICT: APPROVE"}, ""
        return 0, {"ok": True}, ""

    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", fake_hc_ok)
    monkeypatch.setattr(hc_lane_runner, "_wait_ignoring_messages", lambda *a, **kw: {"ok": True, "reason": "status", "status": {"app": "codex", "state": "idle"}})
    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda _b, _a, txt, **_kw: sends.append(txt) or {"ok": True})

    res_ok = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "audit diff", "/repo", "gpt-6.3-astra", "high", True, False, None, keep_lane=True)
    assert res_ok["ok"] is True
    assert res_ok["status"] == "idle"
    assert sends == ["audit diff"]
    assert "VERDICT: APPROVE" in str(res_ok["output"])

    # 2) Rejected resend or unchanged empty boot screen MUST NOT report ok=True
    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", lambda _b, args, timeout=10: (0, {"ok": True, "address": "lane-rej"}, "") if args[0] == "run" else ((0, {"status": {"app": "codex", "state": "idle"}}, "") if args[0] == "get" else ((0, {"text": BOOT_SCREEN}, "") if args[0] == "read" else (0, {"ok": True}, ""))))
    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *a, **kw: {"ok": False, "rejected": True})
    res_rej = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "audit diff", "/repo", "gpt-6.3-astra", "high", True, False, None, keep_lane=False)
    assert res_rej["ok"] is False

    # 3) Terminal `failed` status MUST return ok=False even when wait envelope has ok=True
    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", lambda _b, args, timeout=10: (0, {"ok": True, "address": "lane-fail"}, "") if args[0] == "run" else ((0, {"status": {"app": "codex", "state": "failed"}}, "") if args[0] == "get" else ((0, {"text": "crash log"}, "") if args[0] == "read" else (0, {"ok": True}, ""))))
    res_fail = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "audit diff", "/repo", "gpt-6.3-astra", "high", True, False, None, keep_lane=False)
    assert res_fail["ok"] is False and res_fail["status"] == "failed"

    # 4) Resume path & public MCP `run` handler: rejected/failed timeout MUST NOT convert to ok=True / running
    import external_agents_mcp

    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *a, **kw: {"ok": True, "sent": False, "rejected": True, "status": {"state": "idle"}})
    res_r_rej = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "ping", "/repo", None, None, True, False, None, resume_id="lane-r1")
    assert res_r_rej["ok"] is False and res_r_rej["status"] == "rejected"
    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *a, **kw: {"ok": True, "reason": "timeout", "status": {"state": "failed"}})
    res_r_fail = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "ping", "/repo", None, None, True, False, None, resume_id="lane-r1")
    assert res_r_fail["ok"] is False and res_r_fail["status"] == "failed"
    monkeypatch.setattr(external_agents_mcp.ea, "run_agent", lambda **_kw: {"ok": False, "executionMode": "hc-lane", "keepLane": True, "laneAddress": "lane-r1", "status": "failed", "waitReason": "timeout"})
    is_err, run_out = external_agents_mcp._handle_call("run", {"harness": "codex", "prompt": "x", "resumeId": "lane-r1"}, conv_id="c-run")
    assert is_err is True and run_out["ok"] is False and run_out["status"] == "failed"

    # 5) Fresh lane: terminal failed wait followed by idle `hc get`, blank screen, and sent=False resend MUST preserve failure
    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", lambda _b, args, timeout=10: (0, {"ok": True, "address": "lane-wfail"}, "") if args[0] == "run" else ((0, {"status": {"app": "codex", "state": "idle"}}, "") if args[0] == "get" else ((0, {"text": "err"}, "") if args[0] == "read" else (0, {"ok": True}, ""))))
    monkeypatch.setattr(hc_lane_runner, "_wait_ignoring_messages", lambda *a, **kw: {"ok": False, "reason": "status", "status": {"app": "codex", "state": "failed"}})
    res_wfail = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "audit", "/repo", "gpt-6.3-astra", "high", True, False, None, keep_lane=False)
    assert res_wfail["ok"] is False and res_wfail["status"] == "failed"

    # 5b) Subprocess-boundary blank JSON screen {"text": ""} MUST decode to "" and fail fresh Codex lane
    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", lambda _b, args, timeout=10: (0, {"ok": True, "address": "lane-blank"}, "") if args[0] == "run" else ((0, {"status": {"app": "codex", "state": "idle"}}, "") if args[0] == "get" else ((0, {"text": ""}, '{"text": ""}') if args[0] == "read" else (0, {"ok": True}, ""))))
    monkeypatch.setattr(hc_lane_runner, "_wait_ignoring_messages", lambda *a, **kw: {"ok": True, "reason": "status", "status": {"app": "codex", "state": "idle"}})
    res_blank = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "audit", "/repo", "gpt-6.3-astra", "high", True, False, None, keep_lane=False)
    assert res_blank["ok"] is False and res_blank["output"] == ""

    # 5c) Boot-recovery poll returning failed with boot screen still displayed MUST preserve failed immediately
    get_n = {"n": 0}
    def fake_get_boot_fail(_b: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args[0] == "run": return 0, {"ok": True, "address": "lane-bfail"}, ""
        if args[0] == "get":
            get_n["n"] += 1
            return 0, {"status": {"app": "codex", "state": "idle" if get_n["n"] == 1 else "failed"}}, ""
        if args[0] == "read": return 0, {"text": BOOT_SCREEN}, ""
        return 0, {"ok": True}, ""
    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", fake_get_boot_fail)
    res_bfail = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "audit", "/repo", "gpt-6.3-astra", "high", True, False, None, keep_lane=False)
    assert res_bfail["ok"] is False and res_bfail["status"] == "failed"

    monkeypatch.setattr(hc_lane_runner, "_hc_read_screen", lambda *_a, **_kw: BOOT_SCREEN)
    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", lambda _b, args, timeout=10: (0, {"ok": True, "address": "lane-unsent"}, "") if args[0] == "run" else ((0, {"status": {"app": "codex", "state": "idle"}}, "") if args[0] == "get" else (0, {"ok": True}, "")))
    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *a, **kw: {"ok": True, "sent": False})
    res_unsent = hc_lane_runner.hc_run_lane("/fake/hc", "codex", "reviewer", "audit", "/repo", "gpt-6.3-astra", "high", True, False, None, keep_lane=False)
    assert res_unsent["ok"] is False

    # 5) sessions_reader._scan_hc normalizes dict status to string state
    monkeypatch.setattr(sessions_reader, "_hc_bin", lambda: "/fake/hc")
    monkeypatch.setattr(
        sessions_reader.subprocess, "run",
        lambda *a, **kw: subprocess.CompletedProcess([], 0, json.dumps({"terminals": [{"address": "lane-s1", "agent": "codex", "status": {"app": "codex", "state": "idle"}}]}), ""),
    )
    avail, rows = sessions_reader.scan_source("hc")
    assert avail is True and rows and rows[0]["status"] == "idle"


def test_h7_orchestrator_metrics_redaction_hotspots_and_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log_f = tmp_path / "errors.jsonl"
    secret_tok = "ghp_1234567890abcdef1234567890abcdef1234"
    entries = [
        {"component": f"hook_pre_invoke {secret_tok}", "level": "error", "event": "hook_exception", "elapsed_ms": 2100.0},
        {"component": f"hook_pre_invoke {secret_tok}", "level": "error", "event": "hook_exception", "elapsed_ms": 1800.0},
        {"component": f"hook_pre_invoke {secret_tok}", "level": "error", "event": "hook_exception", "elapsed_ms": 1950.0},
        {"component": "statusline", "level": "slow", "event": "slow_path", "elapsed_ms": 1650.0},
    ]
    log_f.write_text("\n".join(json.dumps(e) for e in entries) + "\n", encoding="utf-8")

    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surf"))
    monkeypatch.setenv("OMO_QUOTA_BALANCE", "off")
    (tmp_path / "surf").mkdir()
    (tmp_path / "surf" / "_hc_lanes.json").write_text(
        json.dumps({"lanes": {
            "lane-a": {"status": "running", "ts": 9999999999},
            "lane-bad": {"status": "/private/secret/path", "ts": 9999999999},
        }}),
        encoding="utf-8",
    )

    metrics = orchestrator_metrics.collect_metrics(cwd=str(tmp_path), log_path=str(log_f))
    blob = json.dumps(metrics, ensure_ascii=False)
    assert metrics["ok"] is True
    assert secret_tok not in blob and "/private/secret/path" not in blob
    assert metrics["error_logs"]["errors"] == 3
    assert metrics["error_logs"]["slow_events"] == 1
    assert metrics["policy_and_work"]["policy"]["quota_balance"] is False
    assert metrics["policy_and_work"]["hc_lanes"]["scope"] == "current_active_snapshot"
    assert metrics["policy_and_work"]["hc_lanes"]["active_count"] == 2
    assert "unknown" in metrics["policy_and_work"]["hc_lanes"]["by_status"]
    assert any("recurring errors" in r.lower() for r in metrics["recommendations"])
    assert any("slow-path hotspot" in r.lower() for r in metrics["recommendations"])

    # CLI recommend subcommand + shortcut registration
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "orchestrator_metrics.py"), "recommend", "--cwd", str(tmp_path), "--log-path", str(log_f)],
        capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    rec_json = json.loads(proc.stdout)
    assert rec_json["ok"] is True and secret_tok not in proc.stdout
    assert agy_omo_shortcuts.PY_SCRIPT_MAP.get("metrics") == "orchestrator_metrics.py"
    assert agy_omo_shortcuts.PY_SCRIPT_MAP.get("bench") == "orchestrator_metrics.py"


def test_h7_metrics_rejects_bogus_durations_and_reports_p50_and_harness_telemetry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import plugin_error_log as pel

    assert pel.sanitize_elapsed_ms(2446887975.3) is None
    assert pel.sanitize_elapsed_ms(10 ** 320) is None
    assert pel.sanitize_elapsed_ms(-5.0) is None
    assert pel.sanitize_elapsed_ms(float("nan")) is None
    assert pel.sanitize_elapsed_ms(True) is None
    assert pel.sanitize_elapsed_ms(1250.45) == 1250.5

    log_f = tmp_path / "telemetry.jsonl"
    rows = [
        {"component": "hook_session_start", "level": "slow", "event": "slow_execution", "elapsedMs": 2446887975.3},
        {"component": "hook_session_start", "level": "slow", "event": "slow_execution", "elapsedMs": 10 ** 320},
        {"component": "hook_session_start", "level": "info", "event": "heartbeat", "elapsedMs": 3.0},
        {"component": "hook_session_start", "level": "info", "event": "heartbeat", "elapsedMs": 50000.0},
        {"component": "hook_session_start", "level": "slow", "event": "slow_execution", "elapsedMs": 3200.0},
        {"component": "hook_session_start", "level": "slow", "event": "slow_execution", "elapsedMs": 3600.0},
    ]
    log_f.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    surf = tmp_path / "surf-tel"
    c1 = surf / "aaaaaaaaaaaaaaaaaaaaaaaa"
    (c1 / "receipts").mkdir(parents=True)
    (c1 / "resume_state.json").write_text(json.dumps({"compactionEpoch": 2}), encoding="utf-8")
    (c1 / "edit_verify_state.json").write_text(json.dumps({"code_edit_step": 10, "last_verified_step": 4}), encoding="utf-8")
    (c1 / "receipts" / "001_test.json").write_text("{}", encoding="utf-8")
    (c1 / "stale_restart_guard.json").write_text(json.dumps({"active": True}), encoding="utf-8")
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))

    m = orchestrator_metrics.collect_metrics(cwd=str(tmp_path), log_path=str(log_f))
    el = m["error_logs"]
    assert el["latency_scope"] == "slow_and_error_events_only"
    assert el["slow_events"] == 4
    ss = el["components"]["hook_session_start"]
    assert ss["p50_ms"] == 3200.0 and ss["p95_ms"] == 3600.0
    ht = m["harness_telemetry"]
    assert ht["available"] is True and ht["conversations_scanned"] == 1
    assert ht["compaction_epochs_total"] == 2 and ht["edit_verify_pending"] == 1
    assert ht["claim_receipt_sessions"] == 1 and ht["stale_guard_active_sessions"] == 1
