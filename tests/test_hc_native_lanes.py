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

import external_agents as ea  # noqa: E402

FAKE_HC_PY = """#!/usr/bin/env python3
import json, os, sys
log_path = os.environ["HC_CALL_LOG"]
args = sys.argv[1:]
with open(log_path, "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\\n")
sub = args[0] if args else ""
if sub == "templates":
    print(json.dumps({"templates": [
        {"name": "codex-sol", "description": "sol", "command": "codex --no-daemon --dangerously-bypass-approvals-and-sandbox -m gpt-6.2-sol -c model_reasoning_effort=\\"medium\\""},
        {"name": "codex-reviewer", "description": "rev", "command": "codex --no-daemon --sandbox read-only -m gpt-6.2-astra -c model_reasoning_effort=\\"high\\""},
        {"name": "claude-worker", "description": "cw", "command": "claude --dangerously-skip-permissions --model sonnet"},
        {"name": "claude-reviewer", "description": "cr", "command": "claude --permission-mode plan --model opus"},
    ]}))
elif sub == "run":
    blocked = os.environ.get("HC_BLOCK_FIRST") == "1"
    machine = args[args.index("--on") + 1] if "--on" in args else ""
    tid = f"{machine}/t9" if machine else "t7"
    print(json.dumps({"ok": True, "id": "t9" if machine else "t7", "address": tid, "first_message": {"sent": not blocked, "reason": "trust prompt" if blocked else "ok"}}))
elif sub == "wait":
    print(json.dumps({"ok": True, "reason": "stopped"}))
elif sub == "get":
    print(json.dumps({"terminal": {"id": args[-1], "status": "idle", "agent": "codex", "template": "codex-sol"}}))
elif sub == "read":
    print("hc lane output done")
elif sub == "send":
    print(json.dumps({"ok": True, "status": "idle"}))
elif sub in ("kill", "rm", "ls"):
    print(json.dumps({"ok": True, "terminals": [], "machines": []}))
"""


def _setup_fake_bins(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, block_first: bool = False) -> tuple[Path, Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    log_path = tmp_path / "hc_calls.jsonl"

    hc_stub = bin_dir / "hc"
    hc_stub.write_text(FAKE_HC_PY.replace("#!/usr/bin/env python3", f"#!{sys.executable}"), encoding="utf-8")
    hc_stub.chmod(0o755)

    for cli_name in ("codex", "claude"):
        bad = bin_dir / cli_name
        bad.write_text("#!/bin/sh\necho 'MUST NOT USE ONE-SHOT PRINT MODE' >&2\nexit 99\n", encoding="utf-8")
        bad.chmod(0o755)

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HC_CALL_LOG", str(log_path))
    if block_first:
        monkeypatch.setenv("HC_BLOCK_FIRST", "1")
    monkeypatch.setenv("PATH", str(bin_dir))

    def fake_find(name: str) -> str | None:
        cand = bin_dir / name
        return str(cand) if cand.exists() else None

    for mod in (ea, ea.agent_routing, ea.harness_probe, ea.hc_lanes):
        monkeypatch.setattr(mod, "find_binary", fake_find)
    return bin_dir, log_path


def test_hc_detected_launches_interactive_child_lane_never_print_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bin_dir, log_path = _setup_fake_bins(tmp_path, monkeypatch)
    (tmp_path / ".codex").mkdir(exist_ok=True)
    (tmp_path / ".codex" / "auth.json").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "stub-key")

    res = ea.run_agent(category="deep-low", prompt="implement helper", cwd=str(tmp_path))
    assert res["ok"] is True
    assert res["executionMode"] == "hc-lane"
    assert res["template"] == "codex-sol"
    assert res["laneAddress"] == "t7"
    assert "hc lane output done" in str(res["output"])

    follow = ea.run_agent(category="deep-low", prompt="refine edge case", resume_id="t7", cwd=str(tmp_path))
    assert follow["ok"] is True
    assert follow["laneAddress"] == "t7"

    ephem = ea.run_agent(category="unspecified-low", prompt="update docs", cwd=str(tmp_path), keep_lane=False)
    assert ephem["ok"] is True
    assert ephem["template"] == "claude-worker"

    calls = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    verbs = [c[0] for c in calls if c]
    assert "run" in verbs and "wait" in verbs and "send" in verbs and "kill" in verbs and "rm" in verbs
    assert ea.discover()["hc_lane_mode"] is True

    ro_argv = ea.hc_lane_runner.build_interactive_argv("claude", "opus", None, read_only=True, unsafe=False)
    rw_argv = ea.hc_lane_runner.build_interactive_argv("claude", "sonnet", None, read_only=False, unsafe=False)
    fable_argv = ea.hc_lane_runner.build_interactive_argv("claude", "fable", "max", read_only=False, unsafe=True)
    assert "--dangerously-skip-permissions" in ro_argv and "--permission-mode" in ro_argv and "plan" in ro_argv
    assert "--dangerously-skip-permissions" in rw_argv and "-p" not in rw_argv
    assert fable_argv == ["claude", "--dangerously-skip-permissions", "--model", "fable", "--effort", "max"]


def test_hc_lane_blocked_first_message_and_remote_machine_routing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _bin_dir, log_path = _setup_fake_bins(tmp_path, monkeypatch, block_first=True)
    (tmp_path / ".codex").mkdir(exist_ok=True)
    (tmp_path / ".codex" / "auth.json").write_text("{}", encoding="utf-8")

    blocked = ea.run_agent(category="deep-low", prompt="work", cwd=str(tmp_path))
    assert blocked["ok"] is False
    assert blocked["blocked"] is True
    assert blocked["laneAddress"] == "t7"

    monkeypatch.delenv("HC_BLOCK_FIRST", raising=False)
    remote = ea.run_agent(category="deep-low", prompt="remote work", machine="linux-peer", cwd="/srv/repo")
    assert remote["ok"] is True
    assert remote["executionMode"] == "hc-lane"
    assert remote["laneAddress"] == "linux-peer/t9"

    calls = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert any(c[0] == "run" and "--on" in c and "linux-peer" in c for c in calls)


def test_external_agents_mcp_exposes_hc_lifecycle_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, _log_path = _setup_fake_bins(tmp_path, monkeypatch)
    iso_env = dict(os.environ, HOME=str(tmp_path), PATH=f"{bin_dir}:{os.path.dirname(sys.executable)}", HC_CALL_LOG=str(tmp_path / "mcp_hc.jsonl"))
    mcp_script = str(SCRIPTS_DIR / "external_agents_mcp.py")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hc_wait", "arguments": {"address": "t7"}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "hc_send", "arguments": {"address": "t7", "text": "next step", "wait": True}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "hc_kill", "arguments": {"address": "t7", "remove": True}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-I", mcp_script],
        input="\n".join(json.dumps(r) for r in requests) + "\n",
        env=iso_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0
    replies = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    tool_names = {t["name"] for t in replies[1]["result"]["tools"]}
    assert {"hc_launch", "hc_wait", "hc_send", "hc_kill", "hc_status"}.issubset(tool_names)
    for idx in (2, 3, 4):
        assert replies[idx]["result"]["isError"] is False


def test_hc_orchestration_default_status_and_hc_launch_guardrails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, _log_path = _setup_fake_bins(tmp_path, monkeypatch, block_first=True)
    import hook_session_start as hss  # noqa: E402

    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    disc = ea.discover()
    assert disc["hc_orchestration_default"] is True
    assert disc["hc_orchestration_mode"] == "hc-default"
    st_enabled = ea.hc_orchestration_status(str(bin_dir / "hc"))
    assert st_enabled["defaultExecutionMode"] == "hc" and st_enabled["templatesCount"] == 4

    monkeypatch.setattr(hss, "_build_agent_matrix_message", hss._build_agent_matrix_message)
    matrix_on = hss._build_agent_matrix_message()
    assert "[omo-native hc-default]" in matrix_on

    # Opting out via OMO_DISABLE_HC_LANES=1 flips runtime default and suppresses [omo-native hc-default]
    monkeypatch.setenv("OMO_DISABLE_HC_LANES", "1")
    st_optout = ea.hc_orchestration_status(str(bin_dir / "hc"))
    assert st_optout["enabled"] is False and st_optout["mode"] == "disabled-by-env"
    assert "[omo-native hc-default]" not in hss._build_agent_matrix_message()

    # Absent hc binary falls back to direct mode
    for mod in (ea, ea.agent_routing, ea.harness_probe, ea.hc_lanes):
        monkeypatch.setattr(mod, "find_binary", lambda _n: None)
    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    st_missing = ea.hc_orchestration_status()
    assert st_missing["enabled"] is False and st_missing["mode"] == "direct-fallback"

    # Restore fake hc and verify hc_launch surfaces first_message.sent=False as blocked + prefixes remote machine
    _setup_fake_bins(tmp_path, monkeypatch, block_first=True)
    blocked = ea.hc_launch(template="codex-sol", prompt="fix", cwd=str(tmp_path), machine="linux-peer")
    assert blocked["ok"] is False and blocked["blocked"] is True
    assert blocked["laneAddress"] == "linux-peer/t9"


def test_strategy_aware_non_override_routing_for_agy_native_first_and_hc_cross_harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agy_omo_config  # noqa: E402
    import hook_pre_invoke  # noqa: E402
    import hook_state  # noqa: E402
    import native_substrate  # noqa: E402
    import prompt_router  # noqa: E402
    import skill_resolver  # noqa: E402

    _setup_fake_bins(tmp_path, monkeypatch)
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    monkeypatch.setattr(hook_pre_invoke, "find_binary", lambda n: str(tmp_path / "bin" / n) if n == "hc" else None)
    monkeypatch.setattr(prompt_router.shutil, "which", lambda n: str(tmp_path / "bin" / n) if n == "hc" else None)

    monkeypatch.setattr(agy_omo_config, "get_routing_strategy", lambda cwd=None: "agy-native-first")
    routed_native = prompt_router.route_prompt("ulw fix this", "c-strat-native", cwd=str(tmp_path))
    assert routed_native is not None
    assert "Prefer native `agy` subagents" in routed_native
    assert "Default workers/reviewers via interactive `hc`" not in routed_native
    note_native = native_substrate.format_attachment_note("teammode", strategy="agy-native-first")
    assert note_native is not None and "agy-native-first" in note_native and "default `hc` lanes" not in note_native
    res_native = hook_pre_invoke.process_pre_invoke({
        "conversationId": "c-strat-native", "cwd": str(tmp_path), "initialNumSteps": 5, "lastUserInput": "",
    })
    txt_native = res_native.get("injectSteps", [{}])[0].get("systemMessage", {}).get("systemMessage", "")
    assert "[omo-native agy-first]" in txt_native and "[omo-native hc-default]" not in txt_native

    monkeypatch.setattr(agy_omo_config, "get_routing_strategy", lambda cwd=None: "hc-cross-harness")
    routed_hc = prompt_router.route_prompt("ulw fix this", "c-strat-hc", cwd=str(tmp_path))
    assert routed_hc is not None and "Default workers/reviewers via interactive `hc`" in routed_hc
    note_hc = native_substrate.format_attachment_note("teammode", strategy="hc-cross-harness")
    assert note_hc is not None and "hc-cross-harness" in note_hc
    res_hc = hook_pre_invoke.process_pre_invoke({
        "conversationId": "c-strat-hc", "cwd": str(tmp_path), "initialNumSteps": 5, "lastUserInput": "",
    })
    txt_hc = res_hc.get("injectSteps", [{}])[0].get("systemMessage", {}).get("systemMessage", "")
    assert "[omo-native hc-default]" in txt_hc

    assert "follow effective `[omo-native dispatch]`" in skill_resolver.OMO_COMPAT_DELTA
    assert "default to interactive `hc` child lanes" not in skill_resolver.OMO_COMPAT_DELTA


def test_hc_status_direct_and_mcp_do_not_raise_name_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir, _log_path = _setup_fake_bins(tmp_path, monkeypatch)
    listed = ea.hc_status()
    assert listed["ok"] is True
    assert listed["terminals"] == []
    assert listed["machines"] == []

    detailed = ea.hc_status(address="t7", lines=20)
    assert detailed["ok"] is True
    assert detailed["detail"] == {"terminal": {"id": "t7", "status": "idle", "agent": "codex", "template": "codex-sol"}}
    assert "hc lane output done" in str(detailed["tail"])

    iso_env = dict(os.environ, HOME=str(tmp_path), PATH=f"{bin_dir}:{os.path.dirname(sys.executable)}", HC_CALL_LOG=str(tmp_path / "mcp_hc_status.jsonl"))
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "hc_status", "arguments": {"address": "t7", "lines": 20}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-I", str(SCRIPTS_DIR / "external_agents_mcp.py")],
        input="\n".join(json.dumps(r) for r in requests) + "\n",
        env=iso_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    replies = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    res = replies[1]["result"]
    assert res["isError"] is False
    payload = json.loads(res["content"][0]["text"])
    assert payload["ok"] is True
    assert isinstance(payload["terminals"], list) and isinstance(payload["machines"], list)
    assert payload["detail"] == {"terminal": {"id": "t7", "status": "idle", "agent": "codex", "template": "codex-sol"}}
    assert "hc lane output done" in payload["tail"]
