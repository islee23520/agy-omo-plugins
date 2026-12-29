from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo_config  # noqa: E402
import hc_lanes  # noqa: E402
import hook_state  # noqa: E402

GATE_HC_STUB = """#!/usr/bin/env python3
import json, os, socket, sys
args = sys.argv[1:]
log_path = os.environ.get("HC_TEST_LOG", "")
if log_path:
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(args) + "\\n")
def _wait_gate():
    port = os.environ.get("HC_WAIT_PORT", "")
    if not port:
        return
    with socket.create_connection(("127.0.0.1", int(port)), timeout=6.0) as sock:
        sock.recv(16)
sub = args[0] if args else ""
if sub == "templates":
    print(json.dumps({"templates": [
        {"name": "codex-sol", "description": "sol", "command": "codex --no-daemon --sandbox workspace-write -m gpt-6.2-sol -c model_reasoning_effort=\\"medium\\""},
        {"name": "codex-reviewer", "description": "rev", "command": "codex --no-daemon --sandbox read-only -m gpt-6.3-astra -c model_reasoning_effort=\\"high\\""},
    ]}))
elif sub == "run":
    print(json.dumps({"ok": True, "id": "t42", "address": "t42", "first_message": {"sent": True}}))
elif sub == "wait":
    _wait_gate()
    if os.environ.get("HC_WAIT_TIMEOUT") == "1":
        print(json.dumps({"ok": False, "reason": "timeout", "status": "working"}))
    else:
        print(json.dumps({"ok": True, "reason": "stopped", "status": "idle"}))
elif sub == "get":
    st = "working" if os.environ.get("HC_WAIT_TIMEOUT") == "1" else "idle"
    print(json.dumps({"terminal": {"id": args[-1], "status": st}}))
elif sub == "read":
    print("partial output")
elif sub == "send":
    if "--wait" in args:
        _wait_gate()
    if os.environ.get("HC_WAIT_TIMEOUT") == "1":
        print(json.dumps({"ok": False, "reason": "timeout", "status": "working"}))
    else:
        print(json.dumps({"ok": True, "status": "idle"}))
elif sub == "machine":
    print(json.dumps({"ok": True, "machines": []}))
elif sub in ("ls", "kill", "rm"):
    print(json.dumps({"ok": True, "terminals": [], "machines": []}))
"""


def _open_gate() -> tuple[socket.socket, int]:
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.bind(("127.0.0.1", 0))
    srv.listen(4)
    srv.settimeout(6.0)
    return srv, int(srv.getsockname()[1])


def _release_gate(srv: socket.socket) -> None:
    conn, _ = srv.accept()
    with conn:
        conn.sendall(b"go")


def _make_stub_env(tmp_path: Path, extra: dict[str, str] | None = None) -> tuple[dict[str, str], Path]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    hc_stub = bin_dir / "hc"
    hc_stub.write_text(GATE_HC_STUB.replace("#!/usr/bin/env python3", f"#!{sys.executable}"), encoding="utf-8")
    hc_stub.chmod(0o755)
    codex_stub = bin_dir / "codex"
    codex_stub.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    codex_stub.chmod(0o755)
    (tmp_path / ".codex").mkdir(exist_ok=True)
    (tmp_path / ".codex" / "auth.json").write_text("{}", encoding="utf-8")
    log_path = tmp_path / "hc_calls.jsonl"
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        PATH=f"{bin_dir}:{os.path.dirname(sys.executable)}",
        HC_TEST_LOG=str(log_path),
        OMO_SURFACE_BASE=str(tmp_path / "surface"),
        AGY_CONVERSATION_ID="conv-test-1",
        AGY_OMO_CONFIG_PATH=str(tmp_path / "agy-omo.jsonc"),
    )
    if extra:
        env.update(extra)
    return env, log_path


def _send(proc: subprocess.Popen[str], obj: dict[str, object]) -> None:  # noqa: OBJECT_OK
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(obj) + "\n")
    proc.stdin.flush()


def _recv(proc: subprocess.Popen[str]) -> dict[str, object]:  # noqa: OBJECT_OK
    assert proc.stdout is not None
    line = proc.stdout.readline()
    assert line, "unexpected EOF from MCP server"
    return json.loads(line)


def test_external_agents_mcp_does_not_head_of_line_block_status_during_wait(tmp_path: Path) -> None:
    with _open_gate()[0] as srv:
        port = int(srv.getsockname()[1])
        env, _ = _make_stub_env(tmp_path, {"HC_WAIT_PORT": str(port)})
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "external_agents_mcp.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            _send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
            assert _recv(proc)["id"] == 1
            _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "hc_wait", "arguments": {"address": "t42", "timeoutSeconds": 10}}})
            _send(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "hc_status", "arguments": {}}})
            first = _recv(proc)
            assert first["id"] == 3
            assert first["result"]["isError"] is False
            _release_gate(srv)
            second = _recv(proc)
            assert second["id"] == 2
            assert second["result"]["isError"] is False
            assert proc.stdin is not None
            proc.stdin.close()
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()


def test_external_agents_mcp_clamps_timeout_and_preserves_running_lane_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, log_path = _make_stub_env(tmp_path, {"HC_WAIT_TIMEOUT": "1", "OMO_MCP_MAX_WAIT_SECONDS": "2"})
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "hc_wait", "arguments": {"address": "t42", "timeoutSeconds": 600}}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "run", "arguments": {"harness": "codex", "category": "deep-low", "prompt": "check", "cwd": str(tmp_path), "timeoutSeconds": 600}}},
    ]
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "external_agents_mcp.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
    )
    replies = {}
    try:
        for req in reqs:
            _send(proc, req)
        for _ in reqs:
            r = _recv(proc)
            replies[r["id"]] = r

        wait_res = replies[2]["result"]
        assert wait_res["isError"] is False
        wait_body = json.loads(wait_res["content"][0]["text"])
        assert wait_body["ok"] is True
        assert wait_body["pending"] is True
        assert wait_body["stillRunning"] is True
        assert wait_body["status"] == "running"
        assert wait_body["waitedSeconds"] == 2
        assert wait_body["requestedTimeoutSeconds"] == 600

        run_res = replies[3]["result"]
        assert run_res["isError"] is False
        run_body = json.loads(run_res["content"][0]["text"])
        assert run_body["ok"] is True
        assert run_body["pending"] is True
        assert run_body["stillRunning"] is True
        assert run_body["laneAddress"] == "t42"
        assert run_body["waitedSeconds"] == 2

        hc_calls = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines()]
        wait_calls = [c for c in hc_calls if c and c[0] == "wait"]
        assert wait_calls and all(c[c.index("--timeout") + 1] == "2" for c in wait_calls)

        # While the parent MCP server is still alive, t42 remains running in _hc_lanes.json
        lanes_file = tmp_path / "surface" / "_hc_lanes.json"
        assert lanes_file.is_file()
        saved = json.loads(lanes_file.read_text(encoding="utf-8"))
        assert saved["lanes"]["t42"]["status"] == "running"

        # Closing stdin (parent agy exit) automatically kills & removes owned child lane t42
        assert proc.stdin is not None
        proc.stdin.close()
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()

    hc_calls_after = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines()]
    assert any(c[:1] == ["kill"] and "t42" in c for c in hc_calls_after)
    assert any(c[:1] == ["rm"] and "t42" in c for c in hc_calls_after)


def test_mcp_cancelled_notification_and_crash_isolation(tmp_path: Path) -> None:
    with _open_gate()[0] as srv:
        port = int(srv.getsockname()[1])
        env, _ = _make_stub_env(tmp_path, {"HC_WAIT_PORT": str(port)})
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "external_agents_mcp.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            _send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
            assert _recv(proc)["id"] == 1
            _send(proc, {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "hc_wait", "arguments": {"address": "t42", "timeoutSeconds": 10}}})
            _send(proc, {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 10}})
            _send(proc, {"jsonrpc": "2.0", "id": 11, "method": "ping", "params": {}})
            assert _recv(proc)["id"] == 11
            _release_gate(srv)
            assert proc.stdin is not None
            proc.stdin.close()
            rest = [json.loads(ln) for ln in (proc.stdout.read() if proc.stdout else "").splitlines() if ln.strip()]
            assert proc.wait(timeout=10) == 0
            assert all(r["id"] != 10 for r in rest)
        finally:
            if proc.poll() is None:
                proc.kill()

    harness = (
        f"import sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); import mcp_jsonrpc_server as s\n"
        "def h(n, a, c=''):\n"
        "    if n == 'boom': raise RuntimeError('kaboom')\n"
        "    return False, {'ok': True}\n"
        "s.serve_stdio('t', '1.0', [], h)\n"
    )
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "boom", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}},
    ]
    res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", "-c", harness],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res.returncode == 0
    out = [json.loads(ln) for ln in res.stdout.strip().splitlines() if ln.strip()]
    assert out[0]["result"]["isError"] is True
    assert "RuntimeError: kaboom" in out[0]["result"]["content"][0]["text"]
    assert out[1]["id"] == 2 and out[1]["result"] == {}


def test_relay_mcp_non_blocking_thread_send_and_timeout_clamp(tmp_path: Path) -> None:
    with _open_gate()[0] as srv:
        port = int(srv.getsockname()[1])
        env, log_path = _make_stub_env(tmp_path, {"HC_WAIT_PORT": str(port), "HC_WAIT_TIMEOUT": "1", "OMO_MCP_MAX_WAIT_SECONDS": "2"})
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "relay_mcp.py")],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        try:
            _send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
            assert _recv(proc)["id"] == 1
            _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "relay_thread_send", "arguments": {"address": "t42", "message": "hi", "wait": True, "timeout": 600}}})
            _send(proc, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "relay_list_machines", "arguments": {}}})
            first = _recv(proc)
            assert first["id"] == 3 and first["result"]["isError"] is False
            _release_gate(srv)
            second = _recv(proc)
            assert second["id"] == 2 and second["result"]["isError"] is False
            body = json.loads(second["result"]["content"][0]["text"])
            assert body["ok"] is True and body["pending"] is True and body["waitedSeconds"] == 2
            assert proc.stdin is not None
            proc.stdin.close()
            assert proc.wait(timeout=10) == 0
        finally:
            if proc.poll() is None:
                proc.kill()
    calls = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines()]
    send_calls = [c for c in calls if c and c[0] == "send"]
    assert send_calls and send_calls[0][send_calls[0].index("--timeout") + 1] == "2"


def test_default_strategy_and_hc_orchestration_status_match_agy_native_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / "agy-omo.jsonc"
    cfg.write_text('{"quota_balance": false}', encoding="utf-8")
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg))
    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    monkeypatch.setattr(hc_lanes.hc_lane_runner, "hc_templates_catalog", lambda _b=None: [{"name": "codex-sol"}])
    assert agy_omo_config.get_raw_routing_strategy() == "auto"
    assert agy_omo_config.get_routing_strategy(hc_available=True) == "omo-hybrid"
    assert agy_omo_config.get_routing_strategy(hc_available=False) == "agy-native-first"
    auto_st = hc_lanes.hc_orchestration_status("/usr/bin/hc")
    assert auto_st["enabled"] is True and auto_st["mode"] == "omo-hybrid"

    cfg.write_text('{"routing_strategy": "agy-native-first", "quota_balance": false}', encoding="utf-8")
    native_st = hc_lanes.hc_orchestration_status("/usr/bin/hc")
    assert native_st["enabled"] is False and native_st["mode"] == "agy-native-first"
    assert native_st["defaultExecutionMode"] == "hc" and native_st["hcAvailable"] is True

    cfg.write_text('{"routing_strategy": "hc-cross-harness"}', encoding="utf-8")
    hc_st = hc_lanes.hc_orchestration_status("/usr/bin/hc")
    assert hc_st["enabled"] is True and hc_st["mode"] == "hc-default"
