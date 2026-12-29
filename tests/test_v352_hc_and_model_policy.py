from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hc_lane_runner as hlr  # noqa: E402
import hook_state  # noqa: E402
import omo_model_policy as mp  # noqa: E402
import stop_drivers  # noqa: E402

CODEX_EMPTY_BOOT_SCREEN = """\x1b[36m╭────────────────────────────────────────────────╮\x1b[0m
│ >_ OpenAI Codex (v0.180.0)                     │
│ model:     gpt-6.3-astra high   /model to change│
│ directory: /tmp/repo                           │
╰────────────────────────────────────────────────╯

› Ask Codex to do anything

  ? for shortcuts                   Context 0% used
"""


def _mock_catalog() -> list[hlr.HcTemplateInfo]:
    return [
        {
            "name": "codex-astra",
            "description": "astra",
            "command": 'codex --no-daemon --dangerously-bypass-approvals-and-sandbox -m gpt-6.3-astra -c model_reasoning_effort="high"',
            "harness": "codex",
            "model": "gpt-6.3-astra",
            "effort": "high",
            "serviceTier": "",
            "readOnly": False,
        },
        {
            "name": "claude-worker",
            "description": "cw",
            "command": "claude --dangerously-skip-permissions --model sonnet",
            "harness": "claude",
            "model": "sonnet",
            "effort": "",
            "serviceTier": "",
            "readOnly": False,
        },
    ]


def test_p01a_hc_run_lane_ignores_message_wait_reason_and_does_not_kill_prematurely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())
    monkeypatch.setattr(hlr.time, "sleep", lambda _s: None)

    calls: list[list[str]] = []
    wait_seq = [
        (0, {"ok": True, "reason": "message"}, "{}"),
        (0, {"ok": True, "reason": "message"}, "{}"),
        (0, {"ok": True, "reason": "stopped"}, "{}"),
    ]

    def fake_run(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        calls.append(list(args))
        verb = args[0] if args else ""
        if verb == "run":
            return 0, {"ok": True, "id": "t42", "address": "t42"}, "{}"
        if verb == "wait":
            return wait_seq.pop(0)
        if verb == "get":
            return 0, {"terminal": {"id": "t42", "status": "idle"}}, "{}"
        if verb == "read":
            return 0, {"output": "• REAL CODEX ANSWER"}, "• REAL CODEX ANSWER"
        if verb in ("kill", "rm"):
            return 0, {"ok": True}, "{}"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_run)

    res = hlr.hc_run_lane(
        "/usr/local/bin/hc", "codex", "implementer", "fix bug", str(tmp_path),
        "gpt-6.3-astra", "high", False, True, "codex-astra",
        timeout_seconds=30, keep_lane=False,
    )
    assert res["ok"] is True
    assert res["waitReason"] == "stopped"
    assert res["output"] == "• REAL CODEX ANSWER"
    verbs = [c[0] for c in calls]
    assert verbs.count("wait") == 3
    assert verbs.index("kill") > len(verbs) - 1 - verbs[::-1].index("wait")


def test_p01a_hc_run_lane_message_loop_times_out_within_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())
    now = [100.0]
    monkeypatch.setattr(hlr.time, "monotonic", lambda: now[0])

    def fake_sleep(sec: float) -> None:
        now[0] += sec

    monkeypatch.setattr(hlr.time, "sleep", fake_sleep)

    def fake_run(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        verb = args[0] if args else ""
        if verb == "run":
            return 0, {"ok": True, "id": "t43", "address": "t43"}, "{}"
        if verb == "wait":
            now[0] += 0.4
            return 0, {"ok": True, "reason": "message"}, "{}"
        if verb == "get":
            return 0, {"terminal": {"id": "t43", "status": "working"}}, "{}"
        if verb == "read":
            return 0, {"output": "Working..."}, "Working..."
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_run)

    res = hlr.hc_run_lane(
        "/usr/local/bin/hc", "codex", "implementer", "slow task", str(tmp_path),
        "gpt-6.3-astra", "high", False, True, "codex-astra",
        timeout_seconds=1, keep_lane=True,
    )
    assert res["ok"] is False
    assert res["waitReason"] == "timeout"
    assert res["status"] == "working"


def test_p01a_resume_lane_continues_waiting_when_send_wait_returns_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr.time, "sleep", lambda _s: None)
    calls: list[list[str]] = []

    def fake_run(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        calls.append(list(args))
        verb = args[0] if args else ""
        if verb == "send":
            return 0, {"ok": True, "reason": "message"}, "{}"
        if verb == "wait":
            return 0, {"ok": True, "reason": "stopped", "status": "idle"}, "{}"
        if verb == "read":
            return 0, {"output": "resumed answer"}, "resumed answer"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_run)
    res = hlr.hc_run_lane(
        "/usr/local/bin/hc", "codex", "implementer", "follow up", str(tmp_path),
        "gpt-6.3-astra", "high", False, True, "codex-astra",
        resume_id="t42", timeout_seconds=30, keep_lane=True,
    )
    assert res["ok"] is True
    assert res["waitReason"] == "stopped"
    assert res["output"] == "resumed answer"
    assert sum(1 for c in calls if c[0] == "send") == 1
    assert sum(1 for c in calls if c[0] == "wait") == 1


def test_p01b_codex_empty_boot_screen_classifier() -> None:
    assert hlr._is_codex_empty_boot_screen(CODEX_EMPTY_BOOT_SCREEN) is True
    assert hlr._is_codex_empty_boot_screen("OpenAI Codex (v0.180.0)\n› Ask Codex to do anything\nContext 0% used") is True
    assert hlr._is_codex_empty_boot_screen("gpt-6.3-astra · 100% context left\n› Ask Codex to do anything") is True

    replied = CODEX_EMPTY_BOOT_SCREEN.replace("› Ask Codex to do anything", "› Reply OK\n• OK\n› Ask Codex to do anything")
    assert hlr._is_codex_empty_boot_screen(replied) is False
    assert hlr._is_codex_empty_boot_screen("APPROVE: zero blockers\nContext 0% used") is False
    assert hlr._is_codex_empty_boot_screen("• tip: check line 10\nContext 0% used") is False
    assert hlr._is_codex_empty_boot_screen("hc lane output done") is False
    assert hlr._is_codex_empty_boot_screen("") is False


def test_p01b_codex_boot_idle_waits_without_double_send_when_codex_starts_working(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())
    monkeypatch.setattr(hlr.time, "sleep", lambda _s: None)

    calls: list[list[str]] = []
    get_seq = ["idle", "working", "idle"]
    read_seq = [CODEX_EMPTY_BOOT_SCREEN, CODEX_EMPTY_BOOT_SCREEN, "• Fixed the bug cleanly."]

    def fake_run(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        calls.append(list(args))
        verb = args[0] if args else ""
        if verb == "run":
            return 0, {"ok": True, "id": "t50", "address": "t50"}, "{}"
        if verb == "wait":
            return 0, {"ok": True, "reason": "stopped"}, "{}"
        if verb == "get":
            return 0, {"terminal": {"id": "t50", "status": get_seq.pop(0)}}, "{}"
        if verb == "read":
            out = read_seq.pop(0)
            return 0, {"output": out}, out
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_run)

    res = hlr.hc_run_lane(
        "/usr/local/bin/hc", "codex", "implementer", "fix the bug", str(tmp_path),
        "gpt-6.3-astra", "high", False, True, "codex-astra",
        timeout_seconds=30, keep_lane=False,
    )
    assert res["ok"] is True
    assert res["output"] == "• Fixed the bug cleanly."
    assert sum(1 for c in calls if c[0] == "send") == 0
    assert sum(1 for c in calls if c[0] == "wait") == 2
    assert sum(1 for c in calls if c[0] == "kill") == 1


def test_p01b_codex_stuck_at_turn_zero_sends_prompt_once_and_never_double_sends(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())
    monkeypatch.setattr(hlr.time, "sleep", lambda _s: None)

    calls: list[list[str]] = []
    # Wait #1 -> idle + empty boot; re-check #1 -> still idle + empty boot -> sends once (--if idle)
    # Wait #2 -> flickers idle + empty boot; re-check #2 -> working (MUST NOT double-send!)
    # Wait #3 -> idle + final answer
    get_seq = ["idle", "idle", "idle", "working", "idle"]
    read_seq = [
        CODEX_EMPTY_BOOT_SCREEN,
        CODEX_EMPTY_BOOT_SCREEN,
        CODEX_EMPTY_BOOT_SCREEN,
        CODEX_EMPTY_BOOT_SCREEN,
        "• Final verified answer",
    ]

    def fake_run(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        calls.append(list(args))
        verb = args[0] if args else ""
        if verb == "run":
            return 0, {"ok": True, "id": "t51", "address": "t51"}, "{}"
        if verb == "wait":
            return 0, {"ok": True, "reason": "stopped"}, "{}"
        if verb == "get":
            return 0, {"terminal": {"id": "t51", "status": get_seq.pop(0)}}, "{}"
        if verb == "read":
            out = read_seq.pop(0)
            return 0, {"output": out}, out
        if verb == "send":
            return 0, {"ok": True}, "{}"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_run)

    res = hlr.hc_run_lane(
        "/usr/local/bin/hc", "codex", "implementer", "audit repo", str(tmp_path),
        "gpt-6.3-astra", "high", False, True, "codex-astra",
        timeout_seconds=30, keep_lane=True,
    )
    assert res["ok"] is True
    assert res["output"] == "• Final verified answer"
    send_calls = [c for c in calls if c[0] == "send"]
    assert len(send_calls) == 1
    assert "--if" in send_calls[0] and "idle" in send_calls[0]
    assert send_calls[0][-1] == "audit repo"


def test_p01b_codex_boot_pause_completes_immediately_when_output_appears(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hlr, "hc_templates_catalog", lambda *_a, **_kw: _mock_catalog())
    monkeypatch.setattr(hlr.time, "sleep", lambda _s: None)

    calls: list[list[str]] = []
    read_seq = [CODEX_EMPTY_BOOT_SCREEN, "• Instant reply"]

    def fake_run(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        calls.append(list(args))
        verb = args[0] if args else ""
        if verb == "run":
            return 0, {"ok": True, "id": "t52", "address": "t52"}, "{}"
        if verb == "wait":
            return 0, {"ok": True, "reason": "stopped"}, "{}"
        if verb == "get":
            return 0, {"terminal": {"id": "t52", "status": "idle"}}, "{}"
        if verb == "read":
            out = read_seq.pop(0)
            return 0, {"output": out}, out
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_run)

    res = hlr.hc_run_lane(
        "/usr/local/bin/hc", "codex", "implementer", "say ok", str(tmp_path),
        "gpt-6.3-astra", "high", False, True, "codex-astra",
        timeout_seconds=30, keep_lane=True,
    )
    assert res["ok"] is True
    assert res["output"] == "• Instant reply"
    assert sum(1 for c in calls if c[0] == "send") == 0
    assert sum(1 for c in calls if c[0] == "wait") == 1


def test_p14_hc_kill_clears_stale_hook_state_on_not_found_and_unblocks_stop_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))

    hook_state.update_hc_lane_state("t-ghost", template="codex-astra", status="running", conv_id="conv-1", owned=True)
    hook_state.update_hc_lane_state("t-live", template="codex-sol", status="running", conv_id="conv-2", owned=True)

    active_before, stop_before = stop_drivers.check_active_hc_lanes("conv-1", "sig", lambda *_a: True)
    assert active_before is True and stop_before is not None and "t-ghost" in stop_before["reason"]

    def fake_run_not_found(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        if args[0] == "kill":
            return 1, {"ok": False, "error": "not_found", "message": "no terminal matching t-ghost"}, "not_found"
        if args[0] == "rm":
            return 1, {}, "Error: no terminal matching t-ghost"
        return 0, {"ok": True}, "{}"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_run_not_found)
    res = hlr.hc_kill("/usr/local/bin/hc", "t-ghost", remove=True)
    assert res["ok"] is True
    assert res["killed"] is False
    assert res["removed"] is False
    assert res["alreadyGone"] is True
    assert res["stateCleared"] is True

    active_after, stop_after = stop_drivers.check_active_hc_lanes("conv-1", "sig", lambda *_a: True)
    assert (active_after, stop_after) == (False, None)

    lanes_doc = json.loads((surf / "_hc_lanes.json").read_text(encoding="utf-8"))
    assert "t-ghost" not in lanes_doc["lanes"]
    assert "t-ghost" not in lanes_doc["owners"]
    assert "t-live" in lanes_doc["lanes"]

    # Non-not-found transient error MUST NOT clear hook_state
    monkeypatch.setattr(
        hlr, "_run_hc_json",
        lambda _b, _a, timeout=15: (1, {"ok": False, "error": "connection refused"}, "connection refused"),
    )
    err_res = hlr.hc_kill("/usr/local/bin/hc", "t-live", remove=True)
    assert err_res["ok"] is False
    assert err_res["alreadyGone"] is False
    assert err_res["stateCleared"] is False
    active_live, _ = stop_drivers.check_active_hc_lanes("conv-2", "sig", lambda *_a: True)
    assert active_live is True

    # Kill succeeds while rm reports not_found (auto-removed on kill)
    def fake_kill_ok_rm_gone(_hc_bin: str, args: list[str], timeout: int) -> tuple[int, dict[str, object], str]:
        if args[0] == "kill":
            return 0, {"ok": True}, "{}"
        return 1, {"ok": False, "error": "terminal not found"}, "terminal not found"

    monkeypatch.setattr(hlr, "_run_hc_json", fake_kill_ok_rm_gone)
    ok_res = hlr.hc_kill("/usr/local/bin/hc", "t-live", remove=True)
    assert ok_res["ok"] is True
    assert ok_res["killed"] is True
    assert ok_res["removed"] is False
    assert ok_res["alreadyGone"] is True
    assert ok_res["stateCleared"] is True


def test_p13_model_concurrency_precedence_and_provider_prefix_normalization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    omo_home = tmp_path / "omo_home"
    omo_home.mkdir()
    omo_cfg = omo_home / "omo.jsonc"
    agy_cfg = omo_home / "agy-omo.jsonc"
    monkeypatch.setenv("OMO_HOME", str(omo_home))
    monkeypatch.delenv("OMO_CONFIG_PATH", raising=False)
    monkeypatch.delenv("AGY_OMO_CONFIG_PATH", raising=False)

    # Edge case (a): lower-precedence omo.jsonc "astra": 0 MUST NOT wipe out agy-omo.jsonc "gpt-6.3-astra": 1
    omo_cfg.write_text(json.dumps({"task": {"model_concurrency": {"astra": 0}}}), encoding="utf-8")
    agy_cfg.write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 1}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() == 1

    # Provider-prefixed "openai/astra": 0 in omo.jsonc also MUST NOT wipe out agy-omo.jsonc cap
    omo_cfg.write_text(json.dumps({"task": {"model_concurrency": {"openai/astra": 0}}}), encoding="utf-8")
    agy_cfg.write_text(json.dumps({"task": {"model_concurrency": {"gpt-6.3-astra": 2}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() == 2

    # agy-omo.jsonc setting both "astra": 0 and positive "gpt-6.3-astra": 1 preserves the positive cap
    omo_cfg.write_text(json.dumps({}), encoding="utf-8")
    agy_cfg.write_text(json.dumps({"task": {"model_concurrency": {"astra": 0, "gpt-6.3-astra": 1}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() == 1

    # agy-omo.jsonc "astra": 0 without a positive Astra cap in agy-omo.jsonc still acts as global uncap override
    omo_cfg.write_text(json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 1}}}), encoding="utf-8")
    agy_cfg.write_text(json.dumps({"task": {"model_concurrency": {"astra": 0}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() is None

    # Edge case (b): provider name containing "astra" with non-Astra model slug MUST NOT be misclassified as Astra cap
    omo_cfg.write_text(json.dumps({"task": {"model_concurrency": {"astra-provider/gpt-6.2-sol": 3}}}), encoding="utf-8")
    agy_cfg.write_text(json.dumps({}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() is None
    assert mp.is_astra_model("astra-provider/gpt-6.2-sol") is False
    assert mp.is_astra_model("astra-provider/gpt-6.3-astra") is True

    # Non-Astra slug under "astra-provider/" in agy-omo.jsonc also MUST NOT disable "astra": 0 global uncap
    omo_cfg.write_text(json.dumps({"task": {"model_concurrency": {"chatgpt-subscription/gpt-6.3-astra": 2}}}), encoding="utf-8")
    agy_cfg.write_text(json.dumps({"task": {"model_concurrency": {"astra": 0, "astra-provider/gpt-6.2-sol": 3}}}), encoding="utf-8")
    assert mp.get_astra_concurrency_cap() is None
