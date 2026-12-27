from __future__ import annotations

import datetime
import http.server
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_print_runner as apr  # noqa: E402
import external_agents as ea  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import stale_restart_guard as srg  # noqa: E402


class _DeleteRecorder:
    def __init__(self, expected_token: str) -> None:
        self.expected_token = expected_token
        self.calls: List[Dict[str, object]] = []  # noqa: OBJECT_OK
        rec = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length).decode("utf-8", errors="replace")
                rec.calls.append(
                    {
                        "path": self.path,
                        "token": self.headers.get("x-antigravity-csrf-token"),
                        "proto": self.headers.get("Connect-Protocol-Version"),
                        "body": json.loads(body) if body else {},
                    }
                )
                ok = (
                    self.path == "/product.v1.ConversationService/DeleteConversation"
                    and self.headers.get("x-antigravity-csrf-token") == rec.expected_token
                )
                self.send_response(200 if ok else 403)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b"{}")

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002, OBJECT_OK
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _write_fake_agy(path: Path, cid: str, sentinel: Path) -> Path:
    script = (
        "import json, signal, sys, time\n"
        f"sentinel = {str(sentinel)!r}\n"
        "def _on_term(_signum, _frame):\n"
        "    open(sentinel, 'w', encoding='utf-8').write('TERM')\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, _on_term)\n"
        "sys.stdin.readline()\n"
        f"print(json.dumps({{'event': 'step_update', 'conversation_id': {cid!r}}}), flush=True)\n"
        "time.sleep(30)\n"
    )
    path.write_text(script, encoding="utf-8")
    return path


def test_run_agy_print_timeout_gracefully_terminates_deletes_and_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _DeleteRecorder("tok-secret-1")
    reg_path = tmp_path / "aborted.json"
    monkeypatch.setenv("OMO_ABORTED_AGY_CONVS_PATH", str(reg_path))
    sentinel = tmp_path / "term.txt"
    stub = _write_fake_agy(tmp_path / "fake_agy.py", "conv-timeout-1", sentinel)
    env = dict(os.environ, ANTIGRAVITY_LS_ADDRESS=f"127.0.0.1:{rec.port}", ANTIGRAVITY_CSRF_TOKEN="tok-secret-1")
    try:
        with pytest.raises(apr.AgyPrintAbort) as exc_info:
            apr.run_agy_print(
                [sys.executable, "-u", str(stub)],
                '{"event":"user","message":{"content":"hi"}}\n',
                str(tmp_path),
                1,
                env,
            )
    finally:
        rec.close()

    err = exc_info.value
    assert err.cancelled is False
    assert err.conversation_id == "conv-timeout-1"
    assert err.cleaned_up is True
    assert len(rec.calls) == 1
    assert rec.calls[0]["proto"] == "1"
    assert rec.calls[0]["body"] == {"conversationId": "conv-timeout-1"}
    if os.name != "nt":
        assert sentinel.read_text(encoding="utf-8") == "TERM"
    saved = apr.get_aborted_conversation("conv-timeout-1")
    assert saved is not None and saved.get("reason") == "timeout"


def test_run_agy_print_mcp_cancel_aborts_early_and_uses_daemon_descriptor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _DeleteRecorder("tok-daemon-2")
    srv_json = tmp_path / "cli-server.json"
    srv_json.write_text(json.dumps({"port": rec.port, "csrfToken": "tok-daemon-2"}), encoding="utf-8")
    monkeypatch.setenv("OMO_AGY_CLI_SERVER_JSON", str(srv_json))
    monkeypatch.setenv("OMO_ABORTED_AGY_CONVS_PATH", str(tmp_path / "aborted.json"))
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)

    t0 = time.monotonic()
    monkeypatch.setattr(apr.rpc, "is_request_cancelled", lambda: (time.monotonic() - t0) >= 0.35)
    stub = _write_fake_agy(tmp_path / "fake_agy_cancel.py", "conv-cancel-2", tmp_path / "term2.txt")
    env = {k: v for k, v in os.environ.items() if k not in ("ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_CSRF_TOKEN")}
    try:
        with pytest.raises(apr.AgyPrintAbort) as exc_info:
            apr.run_agy_print(
                [sys.executable, "-u", str(stub)],
                '{"event":"user","message":{"content":"hi"}}\n',
                str(tmp_path),
                30,
                env,
            )
    finally:
        rec.close()

    assert (time.monotonic() - t0) < 6.0
    assert exc_info.value.cancelled is True
    assert exc_info.value.conversation_id == "conv-cancel-2"
    assert exc_info.value.cleaned_up is True
    assert len(rec.calls) == 1 and rec.calls[0]["body"] == {"conversationId": "conv-cancel-2"}


def test_run_agy_print_never_deletes_resumed_conversation_on_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rec = _DeleteRecorder("tok-resume-3")
    monkeypatch.setenv("OMO_ABORTED_AGY_CONVS_PATH", str(tmp_path / "aborted.json"))
    stub = _write_fake_agy(tmp_path / "fake_agy_res.py", "conv-resumed-3", tmp_path / "term3.txt")
    env = dict(os.environ, ANTIGRAVITY_LS_ADDRESS=f"127.0.0.1:{rec.port}", ANTIGRAVITY_CSRF_TOKEN="tok-resume-3")
    try:
        with pytest.raises(apr.AgyPrintAbort) as exc_info:
            apr.run_agy_print(
                [sys.executable, "-u", str(stub)],
                '{"event":"user","message":{"content":"hi"}}\n',
                str(tmp_path),
                1,
                env,
                resume_id="conv-resumed-3",
            )
    finally:
        rec.close()

    assert exc_info.value.conversation_id == "conv-resumed-3"
    assert exc_info.value.cleaned_up is False
    assert rec.calls == []
    assert apr.get_aborted_conversation("conv-resumed-3") is not None


def test_aborted_print_conversation_blocked_at_zero_gap_and_released_on_user_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setenv("OMO_ABORTED_AGY_CONVS_PATH", str(tmp_path / "aborted.json"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))

    conv_id = "conv-zero-gap-4"
    now_dt = datetime.datetime(2026, 12, 27, 6, 0, 0, tzinfo=datetime.timezone.utc)
    aborted_dt = now_dt - datetime.timedelta(seconds=30)
    apr.record_aborted_conversation(conv_id, reason="timeout", now=aborted_dt.timestamp())

    tp = tmp_path / "transcript.jsonl"
    lines = [
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": (aborted_dt - datetime.timedelta(seconds=150)).isoformat(), "content": "/plan review"},
        {"step_index": 24, "source": "MODEL", "type": "GENERIC", "status": "RUNNING", "created_at": aborted_dt.isoformat(), "content": "tool running"},
        {"step_index": 25, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "created_at": now_dt.isoformat(), "content": "[Notice] All your background tasks have been stopped due to server restart."},
    ]
    tp.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

    hit = srg.detect_stale_server_restart(str(tp), now=now_dt.timestamp(), conv_id=conv_id)
    assert hit is not None
    assert hit["reason"] == "aborted-print-restart"
    assert int(hit["gap_sec"]) == 30

    out = hook_pre_invoke.process_pre_invoke(
        {"conversationId": conv_id, "cwd": str(tmp_path), "initialNumSteps": 26, "transcriptPath": str(tp)}
    )
    msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native stale-restart-guard]" in msg
    assert hook_stop.evaluate_stop({"conversationId": conv_id, "cwd": str(tmp_path), "transcriptPath": str(tp), "terminationReason": "NO_TOOL_CALL"}) == {}

    lines.append(
        {
            "step_index": 27,
            "source": "USER_EXPLICIT",
            "type": "USER_INPUT",
            "created_at": (now_dt + datetime.timedelta(seconds=5)).isoformat(),
            "content": "please continue now",
        }
    )
    tp.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")
    assert srg.is_guard_active(conv_id, str(tp), now=(now_dt + datetime.timedelta(seconds=6)).timestamp()) is False
    assert apr.get_aborted_conversation(conv_id, now=(now_dt + datetime.timedelta(seconds=6)).timestamp()) is None


def test_run_agent_reports_agy_print_abort_metadata(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ea, "find_binary", lambda n: "/usr/bin/agy" if n == "agy" else None)
    monkeypatch.setattr(ea.agent_routing, "find_binary", lambda n: "/usr/bin/agy" if n == "agy" else None)
    monkeypatch.setattr(
        ea.agent_routing,
        "probe_harnesses",
        lambda live_check=False: {
            "codex": {"installed": False, "usable": False, "reason": "missing"},
            "claude": {"installed": False, "usable": False, "reason": "missing"},
            "agy": {"installed": True, "usable": True, "reason": "ready"},
        },
    )

    def _boom(*_a: object, **_kw: object) -> object:  # noqa: OBJECT_OK
        raise apr.AgyPrintAbort(["agy"], 150.0, cancelled=False, conversation_id="conv-meta-5", cleaned_up=True)

    monkeypatch.setattr(ea.agy_print_runner, "run_agy_print", _boom)
    res = ea.run_agent(harness="agy", role="reviewer", prompt="audit", cwd=str(tmp_path), timeout_seconds=150)
    assert res["ok"] is False
    assert res["sessionId"] == "conv-meta-5"
    assert res["cleanedUp"] is True
    assert res["cancelled"] is False
    assert "Timed out after 150s" in str(res["error"])


def test_late_cid_arriving_during_graceful_stop_cleans_up_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_ABORTED_AGY_CONVS_PATH", str(tmp_path / "aborted.json"))
    stub = tmp_path / "late_cid_stub.py"
    stub.write_text(
        "import json, signal, sys, time\n"
        "def _on_term(_s, _f):\n"
        "    print(json.dumps({'type': 'init', 'conversation_id': 'conv-mid-stop-9'}), flush=True)\n"
        "    sys.exit(0)\n"
        "signal.signal(signal.SIGTERM, _on_term)\n"
        "if hasattr(signal, 'SIGBREAK'): signal.signal(signal.SIGBREAK, _on_term)\n"
        "sys.stdin.read()\n"
        "for _ in range(200): time.sleep(0.05)\n",
        encoding="utf-8",
    )
    del_calls: list[str] = []

    def _delete_once(cid: str, env: object = None) -> bool:  # noqa: OBJECT_OK
        del_calls.append(cid)
        return len(del_calls) == 1

    monkeypatch.setattr(apr, "delete_agy_conversation", _delete_once)
    with pytest.raises(apr.AgyPrintAbort) as exc_info:
        apr.run_agy_print([sys.executable, "-u", str(stub)], "hi\n", str(tmp_path), 1, dict(os.environ), resume_id="")
    assert exc_info.value.conversation_id == "conv-mid-stop-9"
    assert exc_info.value.cleaned_up is True
    assert del_calls == ["conv-mid-stop-9"]
    assert apr.get_aborted_conversation("conv-mid-stop-9") is not None
