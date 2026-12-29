from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = REPO_ROOT / "statusline"
BUNDLE_SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
for _d in (str(SCRIPTS_DIR), str(STATUSLINE_DIR), str(BUNDLE_SCRIPTS_DIR)):
    if _d not in sys.path:
        sys.path.insert(0, _d)

import agent_cache  # noqa: E402
import agy_omo  # noqa: E402
import agy_omo_config  # noqa: E402
import bundle_mcp_stdio as bundle_proxy  # noqa: E402
import cli_log_scanner as scanner  # noqa: E402
import fleet_log_collector as collector  # noqa: E402
import hook_pre_tool  # noqa: E402
import hook_state  # noqa: E402
import install_tree  # noqa: E402
import issue_report_fmt  # noqa: E402
import mcp_jsonrpc_server as rpc  # noqa: E402
import mcp_stdio_proxy as proxy  # noqa: E402
import plugin_error_log as pel  # noqa: E402
import statusline  # noqa: E402
import statusline_anim  # noqa: E402
import statusline_error_log as sel  # noqa: E402
import statusline_other_agents  # noqa: E402


def test_plugin_error_log_redacts_secrets_rotates_and_normalizes_fingerprints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_file = tmp_path / "agy-omo-errors.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(log_file))

    try:
        raise RuntimeError(
            "failed at C:\\Users\\alice\\app http://localhost:4400/#t=tok_secret_999 "
            "ghp_1234567890abcdef1234567890 Bearer eyJhbGciOiJIUzI1NiJ9.abcdef"
        )
    except RuntimeError as exc:
        ok = pel.log_event(
            "hook_pre_invoke",
            "hook_exception",
            str(exc),
            exc=exc,
            elapsed_ms=42.5,
            extra={"path": "/Users/bob/secret-proj", "token": "sk-proj-abcdefghijklmnopqrstuvwxyz"},
        )
    assert ok is True
    events = pel.read_local_events(str(log_file))
    assert len(events) == 1
    ev = events[0]
    raw_dump = json.dumps(ev)
    for leaked in ("tok_secret_999", "ghp_1234567890", "eyJhbGciOi", "sk-proj-abcdef", "alice", "bob"):
        assert leaked not in raw_dump
    assert "#t=<redacted>" in str(ev["message"]) and "~\\app" in str(ev["message"]) and "~/secret-proj" in raw_dump
    assert ev["component"] == "hook_pre_invoke" and ev["elapsedMs"] == 42.5 and "RuntimeError" in str(ev.get("traceback"))

    fp1 = pel.compute_fingerprint("hook_stop", "timeout", "timed out at 2026-12-25T13:18:37Z pid=111 12000ms 11111111-2222-3333-4444-555555555555")
    fp2 = pel.compute_fingerprint("hook_stop", "timeout", "timed out at 2026-12-25T14:00:01Z pid=999 12050ms aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee")
    assert fp1 == fp2

    assert pel.log_slow("hook_pre_tool", 500.0, 2000.0) is False
    assert pel.log_slow("hook_pre_tool", 2500.0, 2000.0) is True
    assert len(pel.read_local_events(str(log_file))) == 2

    monkeypatch.setattr(pel, "MAX_LOG_BYTES", 200)
    assert pel.log_event("statusline", "render_error", "after rotation") is True
    assert (tmp_path / "agy-omo-errors.jsonl.1").is_file()
    assert len(pel.read_local_events(str(log_file))) == 3

    monkeypatch.setenv("AGY_OMO_DISABLE_ERROR_LOG", "1")
    assert pel.log_event("statusline", "render_error", "disabled") is False


def test_statusline_logs_render_errors_and_slow_ticks_without_crashing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_file = tmp_path / "sl-errors.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(log_file))

    monkeypatch.setattr(statusline, "render", lambda _d: (_ for _ in ()).throw(ValueError("boom C:\\Users\\bob\\f #t=secret777")))
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"cwd": "/tmp"}'))
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert statusline.main() == 0

    lines = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 1
    assert lines[0]["component"] == "statusline" and lines[0]["event"] == "render_error"
    assert "secret777" not in json.dumps(lines[0]) and "bob" not in json.dumps(lines[0])

    assert sel.log_statusline_event("slow_render", "took 1500ms", level="slow", elapsed_ms=1500.0) is True
    lines2 = [json.loads(ln) for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines2) == 2 and lines2[1]["level"] == "slow" and lines2[1]["elapsedMs"] == 1500.0


def test_windows_winerror_32_retry_across_atomic_writers_and_install_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class _WinLockErr(OSError):
        def __init__(self, winerror: int) -> None:
            super().__init__("sharing violation")
            self.winerror = winerror

    monkeypatch.setattr(hook_state.os, "name", "nt")
    monkeypatch.setattr(hook_state.time, "sleep", lambda _s: None)
    real_replace = os.replace
    attempts = {"n": 0}

    def _flaky_replace(src: str, dst: str) -> None:
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise _WinLockErr(32)
        real_replace(src, dst)

    monkeypatch.setattr(hook_state.os, "replace", _flaky_replace)
    target = tmp_path / "readiness.json"
    monkeypatch.setattr(agent_cache, "READINESS_CACHE_PATH", str(target))
    agent_cache.save_readiness_cache({"cooldowns": {"claude": {"until": 123}}})
    assert attempts["n"] == 3
    assert json.loads(target.read_text(encoding="utf-8"))["cooldowns"]["claude"]["until"] == 123
    assert not (tmp_path / "readiness.json.tmp").exists()

    cfg_path = tmp_path / "agy-omo.jsonc"
    attempts["n"] = 0
    out_p, created = agy_omo_config.ensure_default_agy_omo_config(str(cfg_path))
    assert created is True and out_p == str(cfg_path) and cfg_path.is_file() and attempts["n"] == 3
    assert not (tmp_path / "agy-omo.jsonc.tmp").exists()

    monkeypatch.setattr(statusline_anim.os, "name", "nt")
    monkeypatch.setattr(statusline_anim.time, "sleep", lambda _s: None)
    monkeypatch.setattr(statusline_anim.os, "replace", _flaky_replace)
    attempts["n"] = 0
    sl_file = tmp_path / "anim.json"
    statusline_anim._atomic_write_json(str(sl_file), {"phase": 3})
    assert attempts["n"] == 3 and json.loads(sl_file.read_text(encoding="utf-8"))["phase"] == 3

    monkeypatch.setattr(install_tree.os, "name", "nt")
    monkeypatch.setattr(install_tree.time, "sleep", lambda _s: None)
    monkeypatch.setattr(install_tree.os, "replace", _flaky_replace)
    attempts["n"] = 0
    src_f, dst_f = tmp_path / "src.txt", tmp_path / "dst.txt"
    src_f.write_text("hello", encoding="utf-8")
    install_tree.atomic_copy2(str(src_f), str(dst_f))
    assert attempts["n"] == 3 and dst_f.read_text(encoding="utf-8") == "hello"


def test_cli_log_scanner_and_fleet_collector_aggregate_windows_and_linux(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_dir = tmp_path / "cli-logs"
    log_dir.mkdir()
    sample_log = log_dir / "cli-20261225_124857.log"
    sample_log.write_text(
        "\n".join([
            'I1225 12:56:19.001521 12848 statusline_runner.go:262] statusline: command failed: exit status 1 (stderr: ) (failure 1/30)',
            'I1225 13:06:37.401197 24548 statusline_runner.go:262] statusline: command failed: exit status 1 (stderr: ) (failure 1/30)',
            'E1225 13:19:33.929896 35745 provider.go:34] pre-invocation hook "jsonhook__omo-native-pre-invoke_PreInvocation_0_0" failed: command timed out after 12s',
            'E1225 13:19:35.000000 35745 provider.go:34] pre-invocation hook "jsonhook__third-party-memory_PreInvocation_0_0" failed: command timed out after 8s',
            'I1225 10:37:26.759066 10478 command_hook_executor.go:168] JSON hook command stderr: [omo-native] warning: failed to save readiness cache: [WinError 32] C:\\Users\\alice\\cache\\agent-readiness.json',
            'W1225 13:35:44.310979 23146 mcp_manager.go:3432] MCP server connection closed unexpectedly for omo-native_agents: exit status 1',
            'I1225 14:00:00.000000 11111 input_loop.go:225] HandleUserInput called with text: "omo-native_agents failed"',
        ]) + "\n",
        encoding="utf-8",
    )
    local_cli = scanner.scan_local_cli_logs(str(log_dir), since_ts=0.0, host_label="local")
    assert len(local_cli) == 5
    assert all("third-party-memory" not in str(e["message"]) and "HandleUserInput" not in str(e["message"]) for e in local_cli)
    assert all("alice" not in str(e["message"]) for e in local_cli)

    local_err = tmp_path / "local-errors.jsonl"
    inbox = tmp_path / "inbox"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(local_err))
    monkeypatch.setenv("AGY_OMO_LOG_INBOX_DIR", str(inbox))
    pel.log_event("hook_pre_tool", "hook_exception", "boom local")

    win_jsonl = json.dumps({
        "ts": time.time(), "iso": "2026-12-25T05:00:00Z", "host": "host-win12345", "os": "windows",
        "component": "statusline", "level": "slow", "event": "slow_render",
        "fingerprint": "abcdef0123456789", "message": "statusline render took 1800ms", "elapsedMs": 1800.0,
    }).encode("utf-8") + b"\n"

    monkeypatch.setattr(collector.transport, "list_machines", lambda: [{"name": "winbox", "state": "connected"}])
    monkeypatch.setattr(
        collector.transport,
        "remote_read_checked",
        lambda m, rel: ("ok", win_jsonl) if rel.endswith(".jsonl") else ("missing", None),
    )
    sl_events = [e for e in local_cli if e["component"] == "statusline"]
    monkeypatch.setattr(collector.scanner, "scan_remote_cli_logs", lambda m, _s: ([{**e, "machine": m, "os": "windows"} for e in sl_events], None))
    monkeypatch.setattr(collector, "scan_local_cli_logs", lambda since_ts=0.0, host_label="local": [])

    snap = collector.collect_fleet(hours=48.0, include_cli_logs=True, anonymize=True)
    assert snap["ok"] is True and snap["totalEvents"] == 4
    assert (inbox / "latest.json").is_file()
    assert all(m.startswith("host-") for m in snap["machinesScanned"])
    sl_group = next(g for g in snap["groups"] if g["component"] == "statusline" and g["event"] == "cli_statusline_error")
    assert sl_group["count"] == 2 and sl_group["oses"] == ["windows"]

    calls: List[List[str]] = []
    import agy_omo_shortcuts  # noqa: PLC0415

    monkeypatch.setattr(agy_omo_shortcuts.subprocess, "call", lambda cmd, env=None: calls.append(list(cmd)) or 0)
    monkeypatch.setattr(sys, "argv", ["agy-omo", "logs", "collect", "--json"])
    assert agy_omo.main() == 0
    assert calls == [[sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "fleet_log_collector.py"), "collect", "--json"]]


def test_mcp_clean_win_shutdown_hook_logging_timeouts_and_statusline_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_file = tmp_path / "runtime-errors.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(log_file))

    hooks_doc = json.loads((REPO_ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8"))
    assert hooks_doc["omo-native-session-start"]["SessionStart"][0]["timeout"] >= 30
    assert hooks_doc["omo-native-pre-invoke"]["PreInvocation"][0]["timeout"] >= 25
    assert hooks_doc["omo-native-pre-tool"]["PreToolUse"][0]["hooks"][0]["timeout"] >= 25
    assert hooks_doc["omo-native-post-tool"]["PostToolUse"][0]["hooks"][0]["timeout"] >= 25
    assert hooks_doc["omo-native-goal-stop"]["Stop"][0]["timeout"] >= 25

    monkeypatch.setattr(hook_pre_tool, "evaluate_pre_tool", lambda _s: (_ for _ in ()).throw(RuntimeError("guard boom")))
    monkeypatch.setattr(sys, "stdin", io.StringIO("{}"))
    out_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_buf)
    hook_pre_tool.main()
    assert json.loads(out_buf.getvalue())["decision"] == "allow"

    class _ExplodingStdin:
        def __iter__(self) -> "_ExplodingStdin":
            return self

        def __next__(self) -> str:
            raise OSError("simulated Windows pipe closed")

    monkeypatch.setattr(sys, "stdin", _ExplodingStdin())
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    rpc.serve_stdio("test-srv", "1.0.0", [], lambda _n, _a, _c: (False, {}))

    events = pel.read_local_events(str(log_file))
    comps = {(e["component"], e["event"]) for e in events}
    assert ("hook_pre_tool", "hook_exception") in comps
    assert ("mcp:test-srv", "mcp_stdio_closed") in comps

    killed_cmds: List[List[str]] = []

    class _FakeProc:
        pid = 54321
        stdin = io.BytesIO()
        stdout = io.BytesIO(b"")
        waits = 0

        def wait(self, timeout: float = 0.0) -> int:
            self.waits += 1
            if self.waits == 1:
                raise subprocess.TimeoutExpired("fake", timeout)
            return 0

        def terminate(self) -> None:
            return None

        def kill(self) -> None:
            return None

    r_fd, w_fd = os.pipe()
    os.close(w_fd)
    try:
        monkeypatch.setattr(proxy.os, "name", "nt")
        monkeypatch.setattr(proxy.subprocess, "Popen", lambda *a, **kw: _FakeProc())
        monkeypatch.setattr(proxy.subprocess, "run", lambda cmd, **kw: killed_cmds.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0))
        monkeypatch.setattr(sys, "stdin", type("_S", (), {"fileno": lambda _s: r_fd})())
        monkeypatch.setattr(sys, "stdout", type("_O", (), {"buffer": io.BytesIO()})())
        rc = proxy.run_stdio_proxy(["fake.exe"], server_prefix="omo-native_computer")
        assert rc == 0
        assert killed_cmds and killed_cmds[0][:4] == ["taskkill", "/F", "/T", "/PID"] and killed_cmds[0][4] == "54321"
    finally:
        os.close(r_fd)

    g_root = tmp_path / "home" / ".gemini" / "tmp" / "proj1" / "chats"
    g_root.mkdir(parents=True)
    (g_root / "c1.json").write_text(json.dumps({"messages": [{"tokens": {"input": 100, "output": 50}}]}), encoding="utf-8")
    toks, sess = statusline_other_agents._scan_gemini_cli_chats(str(tmp_path / "home"), 0.0, deadline=time.monotonic() - 1.0)
    assert (toks, sess) == (0, 0)


def test_pass1_security_redaction_anonymization_and_slow_fingerprint_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log_file = tmp_path / "redaction.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(log_file))

    pel.log_event(
        "hook_stop",
        "hook_exception",
        'body={"password": "s3cr3t_json_pw"} path=C:\\users\\alice smith\\AppData\\x.json',
        extra={"password": "extra_pw_999", "api_key": "k_secret_456", "note": "C:\\users\\alice smith\\cfg"},
    )
    sel.log_statusline_event(
        "render_error",
        "api_key=sl_secret_777 path=C:\\users\\alice smith\\sl.json -----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----",
    )
    sel.log_statusline_event("slow_render", "statusline render took 1210ms", level="slow", elapsed_ms=1210.0)
    sel.log_statusline_event("slow_render", "statusline render took 1845ms", level="slow", elapsed_ms=1845.0)

    recs = pel.read_local_events(str(log_file))
    dump = json.dumps(recs)
    for secret in ("s3cr3t_json_pw", "extra_pw_999", "k_secret_456", "sl_secret_777", "alice smith", "BEGIN RSA PRIVATE KEY"):
        assert secret not in dump
    slow_fps = {r["fingerprint"] for r in recs if r.get("event") == "slow_render"}
    assert len(slow_fps) == 1

    redacted_issue = issue_report_fmt.redact_secrets('{"password": "pw_issue_888"} at C:\\users\\alice smith\\file.txt')
    assert "pw_issue_888" not in redacted_issue and "alice smith" not in redacted_issue

    inbox = tmp_path / "inbox"
    inbox.mkdir()
    raw_cached = {
        "ok": True,
        "generatedAt": "2026-12-25T05:00:00Z",
        "windowHours": 48.0,
        "anonymized": False,
        "machinesScanned": ["local", "secret-box-99"],
        "collectionErrors": {"secret-box-99": "timeout reaching secret-box-99"},
        "totalEvents": 1,
        "uniqueGroups": 1,
        "groups": [{
            "fingerprint": "abcd1234abcd1234",
            "component": "statusline",
            "level": "error",
            "event": "cli_statusline_error",
            "count": 1,
            "oses": ["windows"],
            "machines": ["secret-box-99"],
            "sources": ["cli-log:secret-box-99.log"],
            "latestTs": time.time(),
            "latestIso": "2026-12-25T05:00:00Z",
            "maxElapsedMs": 0.0,
            "sampleMessage": "failed on secret-box-99",
            "sampleTraceback": "host secret-box-99 err",
        }],
    }
    (inbox / "latest.json").write_text(json.dumps(raw_cached), encoding="utf-8")
    monkeypatch.setenv("AGY_OMO_LOG_INBOX_DIR", str(inbox))
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "sum_empty.jsonl"))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    assert collector.main(["summary", "--anonymize", "--json", "--no-cli-logs"]) == 0
    summary_text = out.getvalue()
    assert "secret-box-99" not in summary_text
    assert json.loads(summary_text)["anonymized"] is True

    local_log = tmp_path / "sum_local.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(local_log))
    (inbox / "latest.json").write_text(json.dumps({
        "ok": True, "collectedAt": round(time.time(), 3), "machinesScanned": ["local"],
        "totalEvents": 0, "uniqueSignatures": 0, "groups": [], "collectionErrors": {},
    }), encoding="utf-8")
    pel.log_event("hook_stop", "fresh_local_err", "fresh local failure after empty snapshot")
    out2 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out2)
    assert collector.main(["summary", "--json", "--no-cli-logs"]) == 0
    s2 = json.loads(out2.getvalue())
    assert s2["totalEvents"] == 1 and s2["uniqueSignatures"] == 1 and len(s2["groups"]) == 1
    assert s2["groups"][0]["component"] == "hook_stop"

    collected = collector.collect_fleet(hours=48.0, machine_filter="local", include_cli_logs=False, anonymize=True)
    assert collected["totalEvents"] == 1
    out3 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out3)
    assert collector.main(["summary", "--json", "--no-cli-logs"]) == 0
    s3 = json.loads(out3.getvalue())
    assert s3["totalEvents"] == 1 and len(s3["groups"]) == 1

    rec_newer = {
        "ts": round(float(collected["localLatestTs"]) + 2.0, 3), "iso": "2026-12-25T12:00:02Z",
        "host": pel.anonymize_host("local"), "os": pel._os_tag(), "component": "statusline",
        "level": "error", "event": "newer_evt", "fingerprint": "1122334455667788",
        "message": "newer local error after collect",
    }
    with open(local_log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec_newer) + "\n")
    out4 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out4)
    assert collector.main(["summary", "--json", "--no-cli-logs"]) == 0
    s4 = json.loads(out4.getvalue())
    assert s4["totalEvents"] == 2 and s4["uniqueSignatures"] == 2 and len(s4["groups"]) == 2

    cli_home = tmp_path / "sum_cli_home"
    cli_ldir = cli_home / ".gemini" / "antigravity-cli" / "log"
    cli_ldir.mkdir(parents=True)
    cli_log = cli_ldir / "cli-same-sec.log"
    import datetime as _dt  # noqa: PLC0415
    now_local = _dt.datetime.now()
    ts_prefix = f"E{now_local:%m%d %H:%M:%S}"
    ev1 = f"{ts_prefix}.100001 10 statusline_runner.go:262] statusline: command failed: exit status 1 alpha\n"
    ev2 = f"{ts_prefix}.900002 10 statusline_runner.go:262] statusline: command failed: exit status 2 beta\n"
    ev3 = f"{ts_prefix}.900002 10 statusline_runner.go:262] statusline: command failed: exit status 3 gamma\n"
    cli_log.write_text(ev1, encoding="utf-8")
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "sum_cli_empty.jsonl"))
    monkeypatch.setattr(collector, "scan_local_cli_logs", lambda since_ts=0.0, host_label="local", errors_out=None: scanner.scan_local_cli_logs(str(cli_ldir), since_ts=since_ts, host_label=host_label, errors_out=errors_out))
    c_cli = collector.collect_fleet(hours=48.0, machine_filter="local", include_cli_logs=True, anonymize=True)
    assert c_cli["totalEvents"] == 1
    out_r1 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_r1)
    assert collector.main(["summary", "--json"]) == 0
    assert json.loads(out_r1.getvalue())["totalEvents"] == 1
    cli_log.write_text(ev1 + ev2, encoding="utf-8")
    out_r2 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_r2)
    assert collector.main(["summary", "--json"]) == 0
    assert json.loads(out_r2.getvalue())["totalEvents"] == 2
    c_cli2 = collector.collect_fleet(hours=48.0, machine_filter="local", include_cli_logs=True, anonymize=True)
    assert c_cli2["totalEvents"] == 2
    cli_log.write_text(ev1 + ev2 + ev3 + ev2, encoding="utf-8")
    out_r3 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_r3)
    assert collector.main(["summary", "--json"]) == 0
    assert json.loads(out_r3.getvalue())["totalEvents"] == 4

    plug_log_p30 = tmp_path / "sum_p30.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(plug_log_p30))
    cli_log.write_text(ev1, encoding="utf-8")
    ts_ev1 = scanner._parse_cli_line_ts(ev1, time.time())
    plug_rec = {
        "ts": round(ts_ev1 + 0.000001, 6), "iso": "2026-12-25T12:00:00Z",
        "host": pel.anonymize_host("local"), "os": pel._os_tag(), "component": "hook_stop",
        "level": "error", "event": "p30_plug", "fingerprint": "aabbccddeeff0011",
        "message": "plugin error one microsecond newer than uncollected cli error",
    }
    plug_log_p30.write_text(json.dumps(plug_rec) + "\n", encoding="utf-8")
    c_nocli = collector.collect_fleet(hours=48.0, machine_filter="local", include_cli_logs=False, anonymize=True)
    assert c_nocli["totalEvents"] == 1
    out_r4 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_r4)
    assert collector.main(["summary", "--json"]) == 0
    assert json.loads(out_r4.getvalue())["totalEvents"] == 2
    c_both = collector.collect_fleet(hours=48.0, machine_filter="local", include_cli_logs=True, anonymize=True)
    assert c_both["totalEvents"] == 2
    out_r5 = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_r5)
    assert collector.main(["summary", "--json"]) == 0
    assert json.loads(out_r5.getvalue())["totalEvents"] == 2


def test_pass1_fleet_collection_completeness_rotation_scope_and_clear(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime as dt  # noqa: PLC0415
    import threading  # noqa: PLC0415

    fake_home = tmp_path / "utc_home"
    utc_log_dir = fake_home / ".gemini" / "antigravity-cli" / "log"
    utc_log_dir.mkdir(parents=True)
    now_utc = dt.datetime.now(dt.timezone.utc)
    recent_utc = now_utc - dt.timedelta(minutes=5)
    old_utc = now_utc - dt.timedelta(hours=72)
    stale_lines = [
        f"I{old_utc:%m%d %H:%M:%S}.000001 100 statusline_runner.go:262] statusline: command failed: exit status 1"
        for _ in range(320)
    ]
    fresh_line = f"I{recent_utc:%m%d %H:%M:%S}.000001 200 statusline_runner.go:262] statusline: command failed: exit status 1"
    (utc_log_dir / "cli-20261225_000000.log").write_text("\n".join(stale_lines + [fresh_line]) + "\n", encoding="utf-8")

    env_utc = dict(os.environ, HOME=str(fake_home), TZ="UTC")
    since_arg = str(int(time.time() - 3600))
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, since_arg],
        env=env_utc, capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    parsed_remote = json.loads(proc.stdout)
    assert len(parsed_remote["lines"]) == 1
    assert abs(float(parsed_remote["lines"][0]["ts"]) - recent_utc.timestamp()) < 15.0

    local_log_dir = tmp_path / "local_cli"
    local_log_dir.mkdir()
    now_local = dt.datetime.now()
    old_local = now_local - dt.timedelta(hours=72)
    fresh_local = now_local - dt.timedelta(minutes=2)
    (local_log_dir / "cli-local.log").write_text(
        "\n".join(
            [f"I{old_local:%m%d %H:%M:%S}.000001 10 statusline_runner.go:262] statusline: command failed: exit status 1" for _ in range(320)]
            + [f"I{fresh_local:%m%d %H:%M:%S}.000001 20 statusline_runner.go:262] statusline: command failed: exit status 1"]
        ) + "\n",
        encoding="utf-8",
    )
    fresh_only = scanner.scan_local_cli_logs(str(local_log_dir), since_ts=time.time() - 3600, host_label="local")
    assert len(fresh_only) == 1

    bad_and_good = (
        json.dumps({"ts": "not-a-number", "component": "hook", "event": "bad", "message": "skip me"}) + "\n"
        + json.dumps({"ts": time.time(), "component": "hook", "event": "good", "message": "keep me", "os": "linux"}) + "\n"
    ).encode("utf-8")
    inbox = tmp_path / "inbox2"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "empty.jsonl"))
    monkeypatch.setenv("AGY_OMO_LOG_INBOX_DIR", str(inbox))
    peer_calls: List[str] = []
    monkeypatch.setattr(collector.transport, "list_machines", lambda: [{"name": "peer-a", "state": "connected"}])
    monkeypatch.setattr(
        collector.transport, "remote_read_checked",
        lambda m, rel: (peer_calls.append(f"{m}:{rel}"), ("ok", bad_and_good) if rel.endswith(".jsonl") else ("missing", None))[1],
    )
    monkeypatch.setattr(collector.scanner, "scan_remote_cli_logs", lambda m, _s: ([], f"cli probe failed on {m}"))
    monkeypatch.setattr(collector, "scan_local_cli_logs", lambda since_ts=0.0, host_label="local": [])

    snap_all = collector.collect_fleet(hours=48.0, include_cli_logs=True)
    assert snap_all["totalEvents"] == 1
    assert any("cli probe failed" in v for v in snap_all["collectionErrors"].values())
    assert "peer-a" not in json.dumps(snap_all)

    peer_calls.clear()
    snap_local = collector.collect_fleet(hours=48.0, machine_filter="local", include_cli_logs=False)
    assert snap_local["machinesScanned"] == [pel.anonymize_host("local")] and peer_calls == []

    cleared_paths: List[Tuple[str, str]] = []

    def _mock_remote_write(m: str, rel: str, _data: bytes) -> None:
        cleared_paths.append((m, rel))
        if rel.endswith(".1"):
            raise collector.transport.FleetDeployError(f"denied on {m}")

    monkeypatch.setattr(collector.transport, "remote_write", _mock_remote_write)
    clear_out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", clear_out)
    rc_clear = collector.main(["clear", "--all-fleet", "--json"])
    assert rc_clear == 1
    clear_doc = json.loads(clear_out.getvalue())
    assert clear_doc["ok"] is False and clear_doc["errors"] and "peer-a" not in json.dumps(clear_doc)
    assert ("peer-a", ".omo/logs/agy-omo-errors.jsonl") in cleared_paths
    assert ("peer-a", ".omo/logs/agy-omo-errors.jsonl.1") in cleared_paths

    rot_log = tmp_path / "concurrent.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(rot_log))
    monkeypatch.setattr(pel, "MAX_LOG_BYTES", 300)
    errs: List[Exception] = []

    def _writer(tid: int) -> None:
        try:
            for i in range(8):
                pel.log_event("hook_stop", "evt", f"t={tid} i={i} payload={'x' * 40}", log_path=str(rot_log))
        except Exception as exc:  # noqa: BROAD_EXCEPT_OK
            errs.append(exc)

    threads = [threading.Thread(target=_writer, args=(idx,)) for idx in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errs and rot_log.is_file() and (tmp_path / "concurrent.jsonl.1").is_file()
    assert (tmp_path / "concurrent.jsonl.1").stat().st_size >= 300

    class _WinLockErr(OSError):
        def __init__(self) -> None:
            super().__init__("lock")
            self.winerror = 32

    sl_rot = tmp_path / "sl_rot.jsonl"
    sl_rot.write_text("x" * 250 + "\n", encoding="utf-8")
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(sl_rot))
    monkeypatch.setattr(sel, "MAX_LOG_BYTES", 100)
    monkeypatch.setattr(sel.os, "name", "nt")
    monkeypatch.setattr(sel.time, "sleep", lambda _s: None)
    real_rep = os.replace
    rot_tries = {"n": 0}

    def _flaky_rot(src: str, dst: str) -> None:
        rot_tries["n"] += 1
        if rot_tries["n"] == 1:
            raise _WinLockErr()
        real_rep(src, dst)

    monkeypatch.setattr(sel.os, "replace", _flaky_rot)
    assert sel.log_statusline_event("slow_render", "recovered after lock", level="slow") is True
    assert rot_tries["n"] == 2 and (tmp_path / "sl_rot.jsonl.1").is_file()
    assert "recovered after lock" in sl_rot.read_text(encoding="utf-8")


def test_pass1_scan_budget_cache_preservation_mcp_shutdown_and_atomic_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "agent_home"
    (fake_home / ".copilot" / "session-state").mkdir(parents=True)
    for i in range(15):
        (fake_home / ".copilot" / "session-state" / f"s{i}.json").write_text("{}", encoding="utf-8")
    (fake_home / ".cursor" / "projects").mkdir(parents=True)
    cache_p = tmp_path / "other-agents.json"
    monkeypatch.setenv("OMO_OTHER_AGENTS_HOME", str(fake_home))
    monkeypatch.setenv("OMO_OTHER_AGENTS_BINS", "copilot,cursor-agent")
    monkeypatch.setenv("OMO_OTHER_AGENTS_CACHE_PATH", str(cache_p))

    mono = iter([100.0, 100.01, 100.01, 100.01, 100.20, 100.20])
    monkeypatch.setattr(statusline_other_agents.time, "monotonic", lambda: next(mono, 100.25))
    cold_res = statusline_other_agents.detect_other_agents(now=1_800_000_000.0)
    assert "copilot" in cold_res
    saved_partial = json.loads(cache_p.read_text(encoding="utf-8"))
    assert saved_partial["partial"] is True and saved_partial["next_idx"] == 1

    mono_next = iter([150.0, 150.005, 150.01, 150.015, 150.02, 150.025, 150.03, 150.035, 150.25, 150.25])
    monkeypatch.setattr(statusline_other_agents.time, "monotonic", lambda: next(mono_next, 150.30))
    second_cold = statusline_other_agents.detect_other_agents(now=1_800_000_001.0)
    assert "cursor" in second_cold and "copilot" in second_cold

    cache_p.write_text(json.dumps({
        "ts": 1_799_999_000.0,
        "home": str(fake_home),
        "agents": {
            "copilot": {"installed": True, "configured": True, "s5": 3, "s7": 7, "t5": 0, "t7": 0},
            "cursor": {"installed": True, "configured": True, "s5": 1, "s7": 4, "t5": 0, "t7": 0},
        },
    }), encoding="utf-8")
    mono2 = iter([200.0, 200.01, 200.01, 200.01, 200.20, 200.20])
    monkeypatch.setattr(statusline_other_agents.time, "monotonic", lambda: next(mono2, 200.25))
    warm_res = statusline_other_agents.detect_other_agents(now=1_800_000_000.0)
    assert "cursor" in warm_res and warm_res["copilot"]["s7"] == 7
    assert "cursor" in json.loads(cache_p.read_text(encoding="utf-8"))["agents"]

    fb_home = tmp_path / "fb_home"
    (fb_home / ".copilot" / "session-state").mkdir(parents=True)
    (fb_home / ".copilot" / "logs").mkdir(parents=True)
    now_fb = 1_800_000_000.0
    wk_f = fb_home / ".copilot" / "session-state" / "old_week.json"
    wk_f.write_text("{}", encoding="utf-8")
    os.utime(wk_f, (now_fb - 36000.0, now_fb - 36000.0))
    log_5h = fb_home / ".copilot" / "logs" / "recent.log"
    log_5h.write_text("ok", encoding="utf-8")
    os.utime(log_5h, (now_fb - 600.0, now_fb - 600.0))
    monkeypatch.setenv("OMO_OTHER_AGENTS_HOME", str(fb_home))
    monkeypatch.setenv("OMO_OTHER_AGENTS_BINS", "copilot")
    monkeypatch.setenv("OMO_OTHER_AGENTS_CACHE_PATH", str(tmp_path / "fb-cache.json"))
    monkeypatch.setattr(statusline_other_agents.time, "monotonic", time.monotonic)
    fb_res = statusline_other_agents.detect_other_agents(now=now_fb)
    assert fb_res["copilot"]["s5"] == 1 and fb_res["copilot"]["s7"] == 1

    harness = (
        f"import sys, threading; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); import mcp_jsonrpc_server as s\n"
        "started, blocker = threading.Event(), threading.Event()\n"
        "class _FailStdin:\n"
        "    def __init__(self): self.i = 0\n"
        "    def __iter__(self): return self\n"
        "    def __next__(self):\n"
        "        self.i += 1\n"
        "        if self.i == 1:\n"
        "            return '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"slow\",\"arguments\":{}}}\\n'\n"
        "        started.wait(1.0)\n"
        "        raise OSError('stdin broken')\n"
        "sys.stdin = _FailStdin()\n"
        "s.serve_stdio('t', '1.0', [], lambda _n, _a, _c: (started.set(), blocker.wait(2.0), (False, {}))[2], is_async_tool=lambda _n, _a: True)\n"
    )
    t0 = time.monotonic()
    res_p = subprocess.run([sys.executable, "-X", "utf8", "-I", "-c", harness], capture_output=True, text=True, timeout=5)
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert res_p.returncode == 0 and elapsed_ms < 800.0

    for mod, fn_name in ((proxy, "run_stdio_proxy"), (bundle_proxy, "run_filtered_stdio_proxy")):
        killed: List[List[str]] = []

        class _PromptProc:
            pid = 98765
            stdin = io.BytesIO()
            stdout = io.BytesIO(b"")

            def wait(self, timeout: float = 0.0) -> int:
                return 0

            def terminate(self) -> None:
                return None

            def kill(self) -> None:
                return None

        r_fd, w_fd = os.pipe()
        os.close(w_fd)
        try:
            monkeypatch.setattr(mod.os, "name", "nt")
            monkeypatch.setattr(mod.subprocess, "Popen", lambda *a, **kw: _PromptProc())
            monkeypatch.setattr(mod.subprocess, "run", lambda cmd, **kw: killed.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0))
            monkeypatch.setattr(sys, "stdin", type("_S", (), {"fileno": lambda _s: r_fd})())
            monkeypatch.setattr(sys, "stdout", type("_O", (), {"buffer": io.BytesIO()})())
            if fn_name == "run_stdio_proxy":
                assert mod.run_stdio_proxy(["fake.exe"], server_prefix="omo-native_computer") == 0
            else:
                assert mod.run_filtered_stdio_proxy(["fake.exe"], {}, "omo-bundle_bsk") == 0
            assert killed and killed[0][:4] == ["taskkill", "/F", "/T", "/PID"] and killed[0][4] == "98765"
        finally:
            os.close(r_fd)

    src_plug = tmp_path / "src_plug"
    dst_plug = tmp_path / "dst_plug"
    src_plug.mkdir()
    (src_plug / "hooks.json").write_text('{"h":{"Stop":[{"command":"python3 -X utf8 -I a.py"}]}}', encoding="utf-8")

    class _WinLock(OSError):
        def __init__(self) -> None:
            super().__init__("locked")
            self.winerror = 32

    monkeypatch.setattr(install_tree.os, "name", "nt")
    monkeypatch.setattr(install_tree.time, "sleep", lambda _s: None)
    real_rep2 = os.replace
    tries2 = {"n": 0}

    def _flaky_manifest(src: str, dst: str) -> None:
        tries2["n"] += 1
        if tries2["n"] == 1:
            raise _WinLock()
        real_rep2(src, dst)

    monkeypatch.setattr(install_tree.os, "replace", _flaky_manifest)
    install_tree.copy_plugin_tree(str(src_plug), str(dst_plug), is_win=True)
    assert tries2["n"] == 2
    assert '"python -X utf8 -I a.py"' in (dst_plug / "hooks.json").read_text(encoding="utf-8")

    import hc_fleet_transport as tr  # noqa: PLC0415

    monkeypatch.setattr(tr, "_REMOTE_OS_CACHE", {"peer-win": "windows"})
    monkeypatch.setattr(tr, "_REMOTE_HOME_CACHE", {"peer-win": "C:\\Users\\alice"})
    monkeypatch.setattr(
        tr, "run_hc",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["hc"], 3, b"", b'{"error":{"kind":"not_found","message":"no file C:\\\\Users\\\\alice\\\\.omo\\\\logs\\\\agy-omo-errors.jsonl"}}\n'
        ),
    )
    assert tr.remote_read_checked("peer-win", ".omo/logs/agy-omo-errors.jsonl") == ("missing", None)
    monkeypatch.setattr(
        tr, "run_hc",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["hc"], 1, b"", b'{"error":{"kind":"io","message":"access denied"}}\n'
        ),
    )
    assert tr.remote_read_checked("peer-win", ".omo/logs/agy-omo-errors.jsonl") == ("error", None)

    monkeypatch.setattr(tr, "_REMOTE_OS_CACHE", {"peer-nix": "unix"})
    monkeypatch.setattr(tr, "_REMOTE_HOME_CACHE", {"peer-nix": "/home/alice"})
    for wrong_home in (
        b'{"error":{"kind":"not_found","message":"no file /tmp/other/.omo/logs/agy-omo-errors.jsonl"}}\n',
        b'{"error":{"kind":"not_found","message":"no file /home/bob/.omo/logs/agy-omo-errors.jsonl"}}\n',
        b"error: no file /home/bob/.omo/logs/agy-omo-errors.jsonl\n",
        b'{"error":{"kind":"not_found","message":"no file .//home/alice/.omo/logs/agy-omo-errors.jsonl"}}\n',
        b"hc file read: failed to read .//home/alice/.omo/logs/agy-omo-errors.jsonl: no such file or directory (os error 2)\n",
        b"error: no file .//home/alice/.omo/logs/agy-omo-errors.jsonl\n",
    ):
        monkeypatch.setattr(tr, "run_hc", lambda *_a, _e=wrong_home, **_kw: subprocess.CompletedProcess(["hc"], 3, b"", _e))
        assert tr.remote_read_checked("peer-nix", ".omo/logs/agy-omo-errors.jsonl") == ("error", None)
        writes_other: List[str] = []
        monkeypatch.setattr(tr, "remote_write", lambda m, p, _d: writes_other.append(f"{m}:{p}"))
        with pytest.raises(tr.FleetDeployError):
            tr.merge_json_remote("peer-nix", ".omo/settings.json", lambda o: {**o, "x": 1})
        assert writes_other == []
    monkeypatch.setattr(
        tr, "run_hc",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["hc"], 3, b"", b'{"error":{"kind":"not_found","message":"no file ./C:\\\\Users\\\\alice\\\\.omo\\\\logs\\\\agy-omo-errors.jsonl"}}\n'
        ),
    )
    assert tr.remote_read_checked("peer-win", ".omo/logs/agy-omo-errors.jsonl") == ("error", None)
    monkeypatch.setattr(
        tr, "run_hc",
        lambda *_a, **_kw: subprocess.CompletedProcess(
            ["hc"], 3, b"", b'{"error":{"kind":"not_found","message":"no file /home/alice/.omo/logs/agy-omo-errors.jsonl"}}\n'
        ),
    )
    assert tr.remote_read_checked("peer-nix", ".omo/logs/agy-omo-errors.jsonl") == ("missing", None)
    for ambig in (
        b'{"error":{"kind":"not_found","message":"not found"}}\n',
        b'{"error":{"kind":"not_found","message":"no file"}}\n',
        b"File not found\n",
        b"error: No such file or directory (os error 2)\n",
    ):
        monkeypatch.setattr(tr, "run_hc", lambda *_a, _e=ambig, **_kw: subprocess.CompletedProcess(["hc"], 3, b"", _e))
        assert tr.remote_read_checked("peer-nix", ".omo/logs/agy-omo-errors.jsonl") == ("error", None)
        writes_hit: List[str] = []
        monkeypatch.setattr(tr, "remote_write", lambda m, p, _d: writes_hit.append(f"{m}:{p}"))
        with pytest.raises(tr.FleetDeployError):
            tr.merge_json_remote("peer-nix", ".omo/settings.json", lambda o: {**o, "x": 1})
        assert writes_hit == []
    monkeypatch.setattr(tr, "run_hc", lambda *_a, **_kw: subprocess.CompletedProcess(["hc"], 3, b"", b"error: no file /home/alice/.omo/logs/agy-omo-errors.jsonl\n"))
    assert tr.remote_read_checked("peer-nix", ".omo/logs/agy-omo-errors.jsonl") == ("missing", None)
    for bad_profile in (b"relative\r\n", b"C:relative\r\n", b"Welcome banner\r\nC:\\Users\\alice\r\n", b"\\\\onlyserver\r\n", b"C:\\Users\\alice\x00evil\r\n"):
        monkeypatch.setattr(tr, "_REMOTE_OS_CACHE", {"peer-win-bad": "windows"})
        monkeypatch.setattr(tr, "_REMOTE_HOME_CACHE", {})
        def _run_bad_profile(args: List[str], *_a: object, _bp: bytes = bad_profile, **_kw: object) -> subprocess.CompletedProcess[bytes]:
            if args[:2] == ["exec", "--on"]:
                return subprocess.CompletedProcess(["hc"], 0, _bp, b"")
            if any("\x00" in str(x) for x in args):
                raise ValueError("embedded null byte")
            return subprocess.CompletedProcess(["hc"], 3, b"", b'{"error":{"kind":"not_found","message":"no file relative\\\\.omo\\\\settings.json"}}\n')
        monkeypatch.setattr(tr, "run_hc", _run_bad_profile)
        assert tr.remote_read_checked("peer-win-bad", ".omo/settings.json") == ("error", None)
        assert "peer-win-bad" not in tr._REMOTE_HOME_CACHE
        writes_bad: List[str] = []
        monkeypatch.setattr(tr, "remote_write", lambda m, p, _d: writes_bad.append(f"{m}:{p}"))
        with pytest.raises(tr.FleetDeployError):
            tr.merge_json_remote("peer-win-bad", ".omo/settings.json", lambda o: {**o, "x": 1})
        assert writes_bad == []


def test_pass2_redaction_edge_cases_year_rollover_lock_short_write_and_open_pipe_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime as dt  # noqa: PLC0415
    import threading  # noqa: PLC0415

    monkeypatch.setattr(pel.platform, "node", lambda: "synth-box-42.local")
    monkeypatch.setattr(sel.platform, "node", lambda: "synth-box-42.local")
    synth_uuid = "11111111" + "-2222-4333-8444-555555555555"
    log_f = tmp_path / "p2.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(log_f))

    pel.log_event(
        "hook_stop",
        "evt",
        f'passphrase="correct horse battery" root="C:\\users\\alice smith" host=synth-box-42.local id={synth_uuid}',
        extra={"nested": {"cookie": "nest_cookie_999", "items": [{"password": "deep phrase secret"}]}},
    )
    sel.log_statusline_event(
        "render_error",
        f'password="multi word sl pw" root="C:\\users\\alice smith" host=synth-box-42.local id={synth_uuid}',
        extra={"nested": {"token": "sl_nested_tok"}},
    )
    raw_dump = log_f.read_text(encoding="utf-8")
    for leak in ("correct horse", "battery", "alice smith", "synth-box-42", synth_uuid, "nest_cookie_999", "deep phrase", "multi word", "sl_nested_tok"):
        assert leak not in raw_dump

    rep_redacted = issue_report_fmt.redact_secrets(f'password="quote space pw" root="C:\\users\\alice smith" id={synth_uuid}')
    for leak in ("quote space", "alice smith", synth_uuid):
        assert leak not in rep_redacted

    assert pel.safe_ts(1e20) is None and pel.safe_ts(float("nan")) is None and pel.safe_ts("inf") is None

    jan_mt = dt.datetime(2027, 1, 1, 0, 5, 0).timestamp()
    dec_ts = scanner._parse_cli_line_ts("I1231 23:55:00.000001 10 statusline_runner.go:262] failed", jan_mt)
    assert dt.datetime.fromtimestamp(dec_ts).year == 2026 and dec_ts < jan_mt

    lock_f = tmp_path / "locked.jsonl"
    (tmp_path / "locked.jsonl.lock").mkdir()
    monkeypatch.setattr(pel, "_acquire_log_lock", lambda _d, timeout=0.4: False)
    monkeypatch.setattr(sel, "_acquire_lock", lambda _d, timeout=0.4: False)
    assert pel.log_event("hook", "e", "should not append", log_path=str(lock_f)) is False
    assert sel.log_statusline_event("e", "should not append", log_path=str(lock_f)) is False
    assert not lock_f.exists()

    monkeypatch.setattr(pel, "_acquire_log_lock", lambda _d, timeout=0.4: True)
    monkeypatch.setattr(pel.os, "write", lambda _fd, _b: 0)
    assert pel.log_event("hook", "e", "zero write", log_path=str(tmp_path / "short.jsonl")) is False

    local_clear_f = tmp_path / "cannot_rm.jsonl"
    local_clear_f.write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(local_clear_f))
    real_remove = os.remove
    monkeypatch.setattr(collector.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError("busy")) if str(p) == str(local_clear_f) else real_remove(p))
    monkeypatch.setattr(collector.transport, "list_machines", lambda: [{"name": "peer-z", "state": "connected"}])
    peer_cleared: List[str] = []
    monkeypatch.setattr(collector.transport, "remote_write", lambda m, rel, _d: peer_cleared.append(f"{m}:{rel}"))
    c_out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", c_out)
    assert collector.main(["clear", "--all-fleet", "--json"]) == 1
    c_doc = json.loads(c_out.getvalue())
    assert c_doc["ok"] is False and c_doc["errors"] and str(tmp_path) not in c_out.getvalue()
    assert "peer-z:.omo/logs/agy-omo-errors.jsonl" in peer_cleared and "peer-z:.omo/logs/agy-omo-errors.jsonl.1" in peer_cleared

    r_in, w_in = os.pipe()
    r_out, w_out = os.pipe()
    killed_open: List[List[str]] = []

    class _ExitedOpenPipeProc:
        pid = 24680
        stdin = io.BytesIO()
        stdout = os.fdopen(r_out, "rb")

        def poll(self) -> int:
            return 0

        def wait(self, timeout: float = 0.0) -> int:
            return 0

        def terminate(self) -> None:
            return None

        def kill(self) -> None:
            return None

    try:
        monkeypatch.setattr(proxy.os, "name", "nt")
        monkeypatch.setattr(proxy.subprocess, "Popen", lambda *a, **kw: _ExitedOpenPipeProc())
        monkeypatch.setattr(proxy.subprocess, "run", lambda cmd, **kw: killed_open.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0))
        monkeypatch.setattr(sys, "stdin", type("_S", (), {"fileno": lambda _s: r_in})())
        monkeypatch.setattr(sys, "stdout", type("_O", (), {"buffer": io.BytesIO()})())
        done_ev = threading.Event()
        rc_box: List[int] = []
        t_proxy = threading.Thread(target=lambda: (rc_box.append(proxy.run_stdio_proxy(["fake.exe"], server_prefix="omo-native_computer")), done_ev.set()), daemon=True)
        t_proxy.start()
        assert done_ev.wait(1.5) is True
        assert rc_box == [0] and killed_open and killed_open[0][4] == "24680"
    finally:
        for fd in (w_in, r_in, w_out):
            try:
                os.close(fd)
            except OSError:
                _ = fd

    broken_out_harness = (
        f"import sys, threading; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); import mcp_jsonrpc_server as s\n"
        "sent, block_in = threading.Event(), threading.Event()\n"
        "class _OpenIn:\n"
        "    def __iter__(self): return self\n"
        "    def __next__(self):\n"
        "        if not sent.is_set():\n"
        "            sent.set()\n"
        "            return '{\"jsonrpc\":\"2.0\",\"id\":1,\"method\":\"tools/call\",\"params\":{\"name\":\"slow\",\"arguments\":{}}}\\n'\n"
        "        block_in.wait(5.0)\n"
        "        raise StopIteration\n"
        "class _BrokenOut:\n"
        "    def write(self, _s): raise BrokenPipeError('closed')\n"
        "    def flush(self): pass\n"
        "sys.stdin, sys.stdout = _OpenIn(), _BrokenOut()\n"
        "s.serve_stdio('t', '1.0', [], lambda _n, _a, _c: (False, {'ok': True}), is_async_tool=lambda _n, _a: True)\n"
    )
    t0 = time.monotonic()
    r_bo = subprocess.run([sys.executable, "-X", "utf8", "-I", "-c", broken_out_harness], capture_output=True, text=True, timeout=5)
    assert r_bo.returncode == 0 and (time.monotonic() - t0) < 1.0


def test_pass3_remote_pretruncate_redaction_uuid_basic_auth_overflow_local_errs_and_buffered_rpc(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (REPO_ROOT / "plugins" / "omo-native" / "scripts" / "log_redactor.py").read_bytes() == (
        REPO_ROOT / "statusline" / "statusline_log_redactor.py"
    ).read_bytes()
    assert (REPO_ROOT / "plugins" / "omo-native" / "scripts" / "log_redactor_core.py").read_bytes() == (
        REPO_ROOT / "statusline" / "log_redactor_core.py"
    ).read_bytes()
    assert (REPO_ROOT / "plugins" / "omo-native" / "scripts" / "log_redactor_shell.py").read_bytes() == (
        REPO_ROOT / "statusline" / "log_redactor_shell.py"
    ).read_bytes()
    synth_uuid = "11111111" + "-2222-4333-8444-555555555555"
    monkeypatch.setattr(pel.platform, "node", lambda: "NODE-K7.local")
    monkeypatch.setattr(sel.platform, "node", lambda: "NODE-K7.local")

    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        out_hdr = fn(
            f'session_{synth_uuid}.json {{"Authorization": "Basic QWxhZGRpbjpvcGVuIHNlc2FtZQ==", "ok": true}}\n'
            '{"error": "HTTP 401 \\"Authorization\\": Basic ESC_SENS_11", "ok": true}\n'
            '{"error": "HTTP 401 Authorization: Basic UNQ_SENS_22", "ok": true}\n'
            '"Cookie: cfg={1}; sess=quoted_ck_7766"\n'
            'Cookie: cfg={"a":1}; sess=json_in_cookie_8877\n'
            '\'Cookie: cfg={"a":1}; sess=sq_json_cookie_9988\'\n'
            '{"error": "HTTP 401 \\"Cookie\\": cfg={\\"a\\":1}; sess=qname_ck_4433", "ok": true}\n'
            '[Cookie: cfg={"a":1}; sess=brack_ck_2211]\n'
            '{"private_key": "PK_STRUCT_1122", "ok": true}\n'
            'token={"access":"tok_json_5544"}\n'
            '{"body": "{\\"Authorization\\": \\"Basic NESTED_SENS_33\\", \\"ok\\": true}", "ok": true}\n'
            'Authorization: Digest username="a{b};c", realm="api", response="deadbeef99887766"\n'
            'Cookie: cfg={a:1}; session=second_cookie_secret_456'
        )
        for leak in (synth_uuid, "QWxhZGRpb", "ESC_SENS_11", "UNQ_SENS_22", "quoted_ck_7766", "json_in_cookie_8877", "sq_json_cookie_9988", "qname_ck_4433", "brack_ck_2211", "PK_STRUCT_1122", "tok_json_5544", "NESTED_SENS_33", "deadbeef99887766", "second_cookie_secret_456"):
            assert leak not in out_hdr
        assert out_hdr.count('"ok": true}') == 6
        arr_out = fn('["Authorization: Basic ARR_SENS_99",{"ok":true}]')
        assert "ARR_SENS_99" not in arr_out and json.loads(arr_out)[1] == {"ok": True}
        over_depth = fn('[[[[[{"private_key":{"material":"OVER_DEPTH_PK_1"}}]]]]]')
        assert "OVER_DEPTH_PK_1" not in over_depth and json.loads(over_depth)[0][0][0][0][0] == "<redacted>"
        near_lim = fn(("[" * 990) + '{"private_key":{"material":"NEAR_LIM_PK_2"}}' + ("]" * 990))
        assert "NEAR_LIM_PK_2" not in near_lim
        deep_out = fn('{"private_key":{"material":"DEEP_PK_3"},"deep":' + ("[" * 1200) + '{"Authorization":"Basic DEEP_ARR_77"}' + ("]" * 1200) + '}')
        assert "DEEP_PK_3" not in deep_out and "DEEP_ARR_77" not in deep_out
        trunc_kv = fn('{"private_key": {"material": "TRUNC_PK_4"')
        assert "TRUNC_PK_4" not in trunc_kv
        cutoff_str = fn(json.dumps([[[json.dumps({"private_key": [1234, "CUTOFF_PK_5"]})]]]))
        assert "CUTOFF_PK_5" not in cutoff_str and json.loads(cutoff_str)[0][0][0] == "<redacted>"
        trunc_arr = fn('{"private_key":[{"material":"TRUNC_ARR_6"}')
        assert "TRUNC_ARR_6" not in trunc_arr
        trunc_uesc = fn('{"private\\u005fkey":[{"material":"TRUNC_UESC_7"}')
        assert "TRUNC_UESC_7" not in trunc_uesc
        trunc_qstr = fn('{"private\\u005fkey":"TRUNC_QSTR_9\\')
        assert "TRUNC_QSTR_9" not in trunc_qstr
        trunc_sqbs = fn("tls_private_key='TRUNC_SQBS_11\\")
        assert "TRUNC_SQBS_11" not in trunc_sqbs
        trunc_pref = fn('{"tls_private\\u005fkey":[{"material":"TRUNC_PREF_10"}')
        assert "TRUNC_PREF_10" not in trunc_pref
        trunc_nl = fn('{"private_key":[\n{"material":"TRUNC_NL_8"}')
        assert "TRUNC_NL_8" not in trunc_nl
        trunc_ws = fn("tls_private_key=" + (" " * 140) + '[\n{"material":"TRUNC_WS_12"}\n]')
        assert "TRUNC_WS_12" not in trunc_ws
        for v_case in (
            "tls_private_key=\u00a0" + '[\n{"material":"PASS16_NBSP"}\n]',
            "X-Api-Key:" + (" " * 128) + '[\n{"material":"PASS16_HDR"}\n]',
            "tls_private_key=" + (" " * 128) + '[\n{"material":"PASS16_SL"}\n]/',
            "tls_private_key" + ("x" * 130) + "=" + '[\n{"material":"PASS16_LONGID"}\n]',
            "{ " * 64 + ";" + json.dumps({"body": json.dumps({"private_key": "PASS16_SEMI"})}),
            "{ " * 64 + "|" + json.dumps({"body": json.dumps({"private_key": "PASS16_PIPE"})}),
            "C:\\Apps\\file, tls_private_key=" + '[\n{"material":"PASS17_WIN"}\n]',
            "\\\\srv\\share\\file, tls_private_key=" + '[\n{"material":"PASS17_UNC"}\n]',
            "/mnt/app/file, tls_private_key=" + '[\n{"material":"PASS17_POS"}\n]',
            "?tls_private_key=" + '[\n{"material":"PASS17_QRY"}\n]',
            "[INFO]tls_private_key=" + '[\n{"material":"PASS17_BRK"}\n]',
            "Cookie: [1]; sid=PASS17_CK1",
            "Cookie: token=[1]; sid=PASS17_CK2",
            "Set-Cookie: token={}; sid=PASS17_CK3",
            "\"Cookie: a='1'; token=[1]; sid=PASS17_CK4\" ok=1",
            'Cookie: [1]; sid=PASS17_CK5 | tls_private_key=[\n{"material":"PASS17_CKML"}\n]; sid2=PASS17_CK6',
            'C:\\Apps\\file, payload={"body":"{\\"private_key\\":\\"PASS17_PAY\\"}"}',
            "C:\\Apps\\a" + (" { " * 70) + '{"body":"{\\"private_key\\":\\"PASS17_BR70\\"}"}',
            "RuntimeError: password=PASS18_EXC",
            "error: token=PASS18_ERR",
            "https://example.invalid/?token=PASS18_URL&next=ok",
            'msg="token=PASS18_MSG"',
            'msg="password=\\"PASS18_ESC\\" next=ok"',
            "password=abc",
            "[INFO]Cookie: token=[1]; sid=PASS18_BRK1",
            "[INFO]Cookie: [1]; sid=PASS18_BRK2",
            "Cookie: cfg=[\n1\n]; sid=PASS18_MLCK",
            "C:\\Apps\\token=[1]\\PASS18_WPT.txt, line 99",
            "\\\\srv\\share\\token=[1]\\PASS18_UPT.txt, line 99",
            "/mnt/app/token=[1]/PASS18_PPT.txt, line 99",
            "C:\\Apps\\token=123\\sub dir\\PASS18_WSC.txt, line 99",
            'password="prefix [1] PASS19_QBR"',
            "token=aa[1]PASS19_UBR",
            'token=a{"material": "PASS19_OBJ"}SUFFIX ok=1',
            'token=a[\n{"material":"PASS19_ML"}\n]\nnext=safe',
            "Cookie: cfg=[1];\r\n sid=PASS19_FCK\r\nnext=safe",
            "Cookie: a=1;\r\n sid=PASS19_FLF\r\nnext=safe",
            "RuntimeError: password=ab&PASS19_AMP",
            "https://example.invalid/?foo=1&token=PASS19_URL&next=ok",
            'password=one token=a{"material": "PASS20_M1"}SUFFIX ok=1',
            'token=one password="prefix [1] PASS20_M2"',
            "token=[1]PASS20_L1 ok=1",
            'token=a[1]{"material": "PASS20_C1"}SUFFIX ok=1',
            '"Cookie: cfg=[1];\r\n sid=PASS20_QF1" ok=1',
            '"Cookie: cfg=a;\r\n sid=PASS20_QF2" ok=1',
            'https://example.invalid/?foo=1&token="PASS20_QU1"&next=ok',
            "https://example.invalid/?token='PASS20_QU2'&next=ok",
            'https://example.invalid/?token="ab&PASS20_QU3"&next=ok',
            'token=a{"nested":{"material":"PASS21_TN1"}',
            'token=a[1]{"nested":{"material":"PASS21_TN2"}',
            "Cookie: <redacted>; sid=PASS21_CK1",
            "Cookie: <redacted>;\r\n sid=PASS21_CK2\r\nnext=safe",
            '"Cookie: <redacted>; cfg=[1];\r\n sid=PASS21_CK3" ok=1',
            'Cookie: cfg={"nested":{},\n"material":"PASS21_HN"',
            'Cookie: cfg={"literal":"}","nested":{},\n"material":"PASS22_HO"',
            'Cookie: cfg=["]",[1],\n"material":"PASS22_HA"',
            'Cookie: cfg={"literal":"\\"}"\n"material":"PASS22_HE"',
            "https://example.invalid/?token=abc,PASS21_UC&next=ok",
            "https://example.invalid/?token=abc'PASS21_UA&next=ok",
            "https://example.invalid/?token=[1],PASS21_UAC&next=ok",
            "https://example.invalid/?token='abc'PASS22_Q1&next=ok",
            'https://example.invalid/?token="abc"PASS22_Q2&next=ok',
            "https://example.invalid/?token='abc',PASS22_Q3&next=ok",
            'https://example.invalid/?token="abc",PASS22_Q4&next=ok',
            'https://example.invalid/?token="abc"{"material": "PASS22_Q5"}&next=ok',
            'msg="https://example.invalid/?token=\'abc\'PASS22_Q6" ok=1',
            "msg='https://example.invalid/?token=\"abc\"PASS22_Q7' ok=1",
            "RuntimeError: token='abc'PASS22_NQ ok=1",
            "RuntimeError: token='abc'\"PASS23_ADJ1\" ok=1",
            'RuntimeError: token="abc"\'PASS23_ADJ2\' ok=1',
            "RuntimeError: token='abc'\"'\"'PASS23_SH1' ok=1",
            "RuntimeError: token='abc'\"'\"' PASS23_SH2' ok=1",
            "https://example.invalid/?token='abc'\"'\"'PASS23_SHU'&next=ok",
            'detail=\\" token=\'abc\'"PASS24_ESC1" ok=1',
            "detail=\\' token=\"abc\"'PASS24_ESC2' ok=1",
            "token='abc'\\ PASS24_ESC3 ok=1",
            "token=abc\\ PASS24_ESC4 ok=1",
            "token='abc'\\;PASS24_ESC5 ok=1",
            "token='abc'\\''PASS24_ESC6 WITH SPACE' ok=1",
            "detail='foo\\' token='abc'\"PASS24_ESC7\" ok=1",
            "https://example.invalid/?token='abc'\\ PASS24_URL1&next=ok",
            "token='abc\\'' PASS25_SQ1' ok=1",
            "detail='C:\\' token=\"abc\"' PASS25_SQ2' ok=1",
            "token='it\\' PASS25_SQ3' ok=1",
            'msg="{\\"token\\": \\"PASS25_EJ1\\", \\"ok\\": 1}"',
            'msg="{\\"token\\": \\"PASS25_EJ2\\", \\"arr\\": [1, 2], \\"ok\\": 1}"',
            'msg="token=\\"abc\\\\\\" PASS25_EQ1\\" ok=1"',
            'msg="{\\"private_key\\": {\\"nested\\": \\"PASS25_TR1\\"',
            'token=\\"abc\\\\\\" PASS25_EQ2\\" ok=1',
            "-----BEGIN PRIVATE KEY-----\nMIIE_PASS25_PEM\n-----END PRIVATE KEY----",
            "https://user:PASS25_UI@example.invalid/api?token=other",
            "cmd --api-key PASS25_FLAG ok=1",
            "curl --user alice:PASS25_USR https://example.invalid",
            'curl --user "alice:my PASS25_QUSR" https://example.invalid',
            "curl --user 'alice:PASS25_SQUSR' https://example.invalid",
            '"--api-key" "PASS25_QFLG" ok=1',
            "Command ['curl', '--api-key', 'PASS25_ARGV1', '--ok']",
            '["curl", "--api-key", "PASS25_ARGV2", "--user", "alice:PASS25_ARGV3"]',
            'Bearer "PASS25_QBR_1234"',
            'Basic "QWxhZGRpbjpvcGVuIHNlc2FtZQ=="',
            'https://"user:PASS25_QUI"@example.invalid/api',
            "Authorization=Basic PASS25_AUTH ok=1",
            'Authorization=Digest username="a", response="PASS25_DIG"',
            "user=PASS25_MAIL@example.invalid peer=10.42.7.5:9000",
            "Contact PASS25_SENT@example.invalid. Failed connecting to 10.42.7.5.",
            'detail="stray token=\'abc\'".PASS25_DOT" ok=1',
            "Cookie=session=abc; sid=PASS27_CK",
            "Set-Cookie=session=abc; HttpOnly; sid=PASS27_SCK",
            '["curl", "--user", "alice@example.invalid:PASS27_UEM"]',
            "curl --user alice@example.invalid:PASS27_UEM2 https://example.invalid",
            "https://user:PASS27_TURL_" + ("A" * 120),
            "-----BEGIN RSA PRIVATE KEY-----\nPART1\n-----END EC PRIVATE KEY-----\nPASS27_PEM_MIS",
            '--user "alice:p\'PASS28_U1"',
            "--user 'alice:p\"PASS28_U2'",
            "--proxy-user alice:p\\ PASS28_U3",
            "--password abc,PASS28_P1",
            "--password=abc,PASS28_P2",
            "cmd=--password abc,PASS28_P3",
            "Cookie=session=abc ; sid=PASS28_CK1",
            'Cookie="session=abc ; sid=PASS28_CK2" ok=1',
            'msg="Cookie=session=abc ; sid=PASS28_CK3" ok=1',
            "Set-Cookie=id=123 ; Expires=Wed, 21 Oct 2026 07:28:00 GMT ; sid=PASS28_CK4",
            "https://alice:PASS28_AP'more@example.invalid/api",
            '{"\\u0074oken": "PASS28_UK1"}',
            "Cookie=a=1; b=2\u00a0; sid=PASS29_NBSP",
            "Cookie=a=1; b=2\x0b; sid=PASS29_VT",
            "Cookie=a=1; b=2\x0c; sid=PASS29_FF",
            "--password=[123],PASS29_JCLI",
            "--user=[123]:PASS29_JUSR",
            '--password "--PASS29_DASH"',
            '["cmd", "--password", "--PASS29_DASH2"]',
            "curl -u alice:PASS29_CU https://example.invalid",
            'curl -U "alice:p\'PASS29_CU2" https://example.invalid',
            "curl -ualice:PASS29_CU3 https://example.invalid",
            "curl -u:PASS30_CU1 https://example.invalid",
            "curl -U:PASS30_CU2 https://example.invalid",
            "curl -u%alice:PASS30_CU3 https://example.invalid",
            '["curl", "-u", "alice:PASS29_CU4", "-ualice:PASS29_CU5", "-u:PASS30_CU4", "-u%alice:PASS30_CU5"]',
            "https://alice:PASS29_APCM',x@example.invalid/path",
        ):
            v_out = fn(v_case)
            assert "PASS16_" not in v_out and "PASS17_" not in v_out and "PASS18_" not in v_out and "PASS19_" not in v_out and "PASS20_" not in v_out and "PASS21_" not in v_out and "PASS22_" not in v_out and "PASS23_" not in v_out and "PASS24_" not in v_out and "PASS25_" not in v_out and "PASS27_" not in v_out and "PASS28_" not in v_out and "PASS29_" not in v_out and "PASS30_" not in v_out and "alice@example" not in v_out and "QWxhZGRpb" not in v_out and "abc" not in v_out and "10.42.7.5" not in v_out, (v_case[:40], v_out)
        synth_tid = "t" + "9a4c"
        for tid_case in (
            "hc " + "read --lines 60 " + synth_tid,
            "hc " + 'read --cwd "alpha&beta" ' + synth_tid,
            "hc " + "read --cwd [] " + synth_tid,
            "hc " + "read --cwd alpha\\&beta " + synth_tid,
            "https://example.invalid/host/" + synth_tid,
            "winbox/" + synth_tid,
            json.dumps({"address": synth_tid, "ok": True}),
            json.dumps({"address": "winbox/" + synth_tid, "ok": True}),
            "terminal_id=" + synth_tid,
            json.dumps(["hc", "read", "--lines", "60", synth_tid]),
        ):
            tid_out = fn(tid_case)
            assert synth_tid not in tid_out and "<terminal>" in tid_out, (tid_case, tid_out)
        assert "ok=1" in fn("\"Cookie: a='1'; token=[1]; sid=PASS17_CK4\" ok=1")
        assert "&next=ok" in fn("https://example.invalid/?token=PASS18_URL&next=ok")
        assert "&next=ok" in fn("https://example.invalid/?foo=1&token=PASS19_URL&next=ok")
        assert "&next=ok" in fn('https://example.invalid/?foo=1&token="PASS20_QU1"&next=ok')
        assert "&next=ok" in fn("https://example.invalid/?token='PASS20_QU2'&next=ok")
        assert "&next=ok" in fn("https://example.invalid/?token=abc,PASS21_UC&next=ok")
        assert "&next=ok" in fn("https://example.invalid/?token=abc'PASS21_UA&next=ok")
        assert "&next=ok" in fn("https://example.invalid/?token='abc'PASS22_Q1&next=ok")
        assert "&next=ok" in fn('https://example.invalid/?token="abc"PASS22_Q2&next=ok')
        assert "&next=ok" in fn("https://example.invalid/?token='abc',PASS22_Q3&next=ok")
        assert "&next=ok" in fn('https://example.invalid/?token="abc"{"material": "PASS22_Q5"}&next=ok')
        assert "&next=ok" in fn("https://example.invalid/?token='abc'\"'\"'PASS23_SHU'&next=ok")
        assert "&next=ok" in fn("https://example.invalid/?token='abc'\\ PASS24_URL1&next=ok")
        assert 'token=<redacted>" ok=1' in fn('msg="https://example.invalid/?token=\'abc\'PASS22_Q6" ok=1')
        assert "token=<redacted>' ok=1" in fn("msg='https://example.invalid/?token=\"abc\"PASS22_Q7' ok=1")
        assert "ok=1" in fn("RuntimeError: token='abc'PASS22_NQ ok=1")
        assert "ok=1" in fn("RuntimeError: token='abc'\"PASS23_ADJ1\" ok=1")
        assert "ok=1" in fn("RuntimeError: token='abc'\"'\"'PASS23_SH1' ok=1")
        assert "ok=1" in fn('detail=\\" token=\'abc\'"PASS24_ESC1" ok=1')
        assert "ok=1" in fn("token='abc'\\ PASS24_ESC3 ok=1")
        assert fn("RuntimeError: token='abc' ok=1") == "RuntimeError: token='<redacted>' ok=1"
        assert fn('msg="token=\'abc\'" msg2="safe"') == 'msg="token=\'<redacted>\'" msg2="safe"'
        assert fn("msg='token=\"abc\"' msg2='safe'") == "msg='token=\"<redacted>\"' msg2='safe'"
        assert fn('msg="token=[1]" msg2="safe"') == 'msg="token=<redacted>" msg2="safe"'
        assert fn('msg="token=" msg2="safe"') == 'msg="token=" msg2="safe"'
        assert fn("msg='token=[1]' msg2='safe'") == "msg='token=<redacted>' msg2='safe'"
        assert fn("msg='token=' msg2='safe'") == "msg='token=' msg2='safe'"
        assert fn('msg="token=[1]" detail=ok token2=PASS24_M2') == 'msg="token=<redacted>" detail=ok token2=<redacted>'
        assert fn('msg="token=abc\\\\" ok=1') == 'msg="token=<redacted>" ok=1'
        assert fn('msg="password=\\"TRUNC PASS24_TR" msg2="safe"') == 'msg="password=\\"<redacted>" msg2="safe"'
        assert fn('msg="token=[1]". msg2="safe"') == 'msg="token=<redacted>". msg2="safe"'
        assert fn('msg="token=". msg2="safe"') == 'msg="token=". msg2="safe"'
        assert fn("msg='token=[1]'. msg2='safe'") == "msg='token=<redacted>'. msg2='safe'"
        assert fn("msg='token='. msg2='safe'") == "msg='token='. msg2='safe'"
        assert fn("token='C:\\' msg2='safe'") == "token='<redacted>' msg2='safe'"
        assert fn('msg="{\\"token\\": \\"PASS25_EJ1\\", \\"ok\\": 1}"') == 'msg="{\\"token\\": \\"<redacted>\\", \\"ok\\": 1}"'
        assert fn('msg="token=\\"abc\\\\\\" PASS25_EQ1\\" ok=1"') == 'msg="token=\\"<redacted>\\" ok=1"'
        assert fn("https://user:PASS25_UI@example.invalid/api?token=other") == "https://<redacted>@example.invalid/api?token=<redacted>"
        assert fn("cmd --api-key PASS25_FLAG ok=1") == "cmd --api-key <redacted> ok=1"
        assert fn("Authorization=Basic PASS25_AUTH ok=1") == "Authorization=Basic <redacted> ok=1"
        assert fn("user=PASS25_MAIL@example.invalid peer=10.42.7.5:9000") == "user=<email> peer=<private-ip>:9000"
        assert fn("Contact PASS25_SENT@example.invalid. Failed connecting to 10.42.7.5. Peer fd00::1: timeout") == "Contact <email>. Failed connecting to <private-ip>. Peer <private-ip>: timeout"
        assert fn('msg="--api-key" msg2="safe"') == 'msg="--api-key" msg2="safe"'
        assert fn('["curl", "--api-key", "PASS25_ARGV2", "--user", "alice:PASS25_ARGV3"]') == '["curl", "--api-key", "<redacted>", "--user", "<redacted>"]'
        assert fn('["curl", "--user", "alice@example.invalid:PASS27_UEM"]') == '["curl", "--user", "<redacted>"]'
        assert fn("Cookie=session=abc; sid=PASS27_CK") == "Cookie=<redacted>"
        assert fn("Cookie=session=abc ; sid=PASS28_CK1") == "Cookie=<redacted>"
        assert fn('Cookie="session=abc ; sid=PASS28_CK2" ok=1') == 'Cookie="<redacted>" ok=1'
        assert fn('msg="Cookie=session=abc ; sid=PASS28_CK3" ok=1') == 'msg="Cookie=<redacted>" ok=1'
        assert fn("https://alice:PASS28_AP'more@example.invalid/api") == "https://<redacted>@example.invalid/api"
        assert fn("https://alice:PASS29_APCM',x@example.invalid/path") == "https://<redacted>@example.invalid/path"
        assert fn("url='https://example.invalid',mail='bob@example.invalid'") == "url='https://example.invalid',mail='<email>'"
        assert fn("Cookie=a=1; b=2\u00a0; sid=PASS29_NBSP") == "Cookie=<redacted>"
        assert fn("--password=[123],PASS29_JCLI") == "--password=<redacted>"
        assert fn('--password "--PASS29_DASH"') == '--password "<redacted>"'
        assert fn("curl -u alice:PASS29_CU https://example.invalid") == "curl -u <redacted> https://example.invalid"
        assert fn("git push -u origin main") == "git push -u origin main"
        assert fn('--user "alice:p\'PASS28_U1"') == '--user "<redacted>"'
        assert fn("--proxy-user alice:p\\ PASS28_U3") == "--proxy-user <redacted>"
        assert fn("--password abc,PASS28_P1") == "--password <redacted>"
        assert fn("Cookie=abc ok=1") == "Cookie=<redacted> ok=1"
        assert fn("https://example.invalid:8443") == "https://example.invalid:8443"
        assert fn("-----BEGIN RSA PRIVATE KEY-----\nPART1\n-----END RSA PRIVATE KEY-----\nsafe=1").endswith("\nsafe=1")
        assert fn("peer=192.168.1.50:8080 ts=100.88.12.34 v6=[fd12:3456::1]:9000 local=http://127.0.0.1:4242/ok") == "peer=<private-ip>:8080 ts=<private-ip> v6=[<private-ip>]:9000 local=http://127.0.0.1:4242/ok"
        assert "ok=1" in fn('"Cookie: cfg=[1];\r\n sid=PASS20_QF1" ok=1')
        assert "ok=1" in fn('"Cookie: cfg=a;\r\n sid=PASS20_QF2" ok=1')
        assert "ok=1" in fn('"Cookie: <redacted>; cfg=[1];\r\n sid=PASS21_CK3" ok=1')
        assert "next=safe" in fn("Cookie: <redacted>;\r\n sid=PASS21_CK2\r\nnext=safe")
        assert "ok=1" in fn("token=[1]PASS20_L1 ok=1")
        assert "SUFFIX" not in fn('token=a[1]{"material": "PASS20_C1"}SUFFIX ok=1') and "ok=1" in fn('token=a[1]{"material": "PASS20_C1"}SUFFIX ok=1')
        assert "SUFFIX" not in fn('password=one token=a{"material": "PASS20_M1"}SUFFIX ok=1') and "ok=1" in fn('password=one token=a{"material": "PASS20_M1"}SUFFIX ok=1')
        assert "line 99" in fn("C:\\Apps\\token=[1]\\PASS18_WPT.txt, line 99")
        assert "next=safe" in fn("Cookie: cfg=[\n1\n]; sid=PASS18_MLCK\nnext=safe")
        assert "next=safe" in fn("Cookie: cfg=[1];\r\n sid=PASS19_FCK\r\nnext=safe")
        assert "next=safe" in fn('token=a[\n{"material":"PASS19_ML"}\n]\nnext=safe')
        assert "SUFFIX" not in fn('token=a{"material": "PASS19_OBJ"}SUFFIX ok=1') and "ok=1" in fn('token=a{"material": "PASS19_OBJ"}SUFFIX ok=1')
        budget_ex = fn("{ " * 66 + json.dumps({"body": json.dumps({"private_key": "BUDGET_EX_13"})}))
        assert "BUDGET_EX_13" not in budget_ex
        t_perf = time.monotonic()
        assert len(fn("a" * 8192)) == 8192
        assert fn("C:\\Apps\\" + (" " * 8192)).startswith("<win-path>") or "C:\\Apps\\" in fn("C:\\Apps\\" + (" " * 8192))
        assert fn("C:\\Apps\\a" + (" " * 8192) + "b.txt") == "<win-path>"
        assert "STEM_PERF_9" not in fn("tls_private_key" + ("token" * 1600) + "=" + '[\n{"material":"STEM_PERF_9"}\n]')
        assert "B4K_CANARY" not in fn("C:\\Apps\\" + ("[" * 4000) + "]B4K_CANARY.txt")
        assert fn('"Cookie: cfg=' + ("[" * (8192 - 14)) + '"') == '"Cookie: <redacted>"'
        assert "QF_DQ_9" not in fn('"Cookie: a;\r\n' + (" " * 8000) + "sid=QF_DQ_9")
        assert "QF_SQ_9" not in fn("'Cookie: a;\r\n" + (" " * 8000) + "sid=QF_SQ_9")
        dense_u = fn("https://example.invalid/?a=1" + ("&token=1" * 8000))
        assert "&token=1" not in dense_u and dense_u.count("&token=<redacted>") == 8000
        assert len(fn("[] " * 16000)) == 48000
        assert fn("token='a" + ("\\' " * 16000) + "x'") == "token='<redacted>'"
        uesc_nk = '{"msg": "' + ("\\u0041" * 16000) + '"}'
        assert json.loads(fn(uesc_nk)) == {"msg": "A" * 16000}
        hdr_many = "[info] ok\n" + ("Cookie: a=1\n" * 4000) + '{"ok": 1}'
        assert fn(hdr_many).count("Cookie: <redacted>") == 4000
        assert fn("Cookie=a=1; b=2 | " * 4000).count("Cookie=<redacted>") == 4000
        assert fn('msg="Cookie=a=1; b=2" ' * 4000).count('msg="Cookie=<redacted>"') == 4000
        assert (time.monotonic() - t_perf) < 0.35
        out_paths = fn(
            "win=C:\\Program Files\\Acme, Inc\\tenant42\\cfg.txt, line 99\n"
            "win_line=C:\\Apps\\Acme, line 42\\CANARY_DIR\\cfg.txt, line 12\n"
            "win_brace=C:\\Apps\\Team{prod}\\BRACE_CANARY\\cfg.txt, line 99\n"
            "win_jbrace=C:\\Apps\\Team {}-prod\\JBRACE_CANARY\\cfg.txt, line 99\n"
            "win_fnbr=C:\\Apps\\file [2], FNBR_CANARY.txt, line 99\n"
            "win_fnna=C:\\Apps\\file [[]], FNNA_CANARY.txt, line 99\n"
            "win_fnln=C:\\Apps\\file [[]], line 12 [[]] FNLN_CANARY.txt, line 99\n"
            "win_fnlc=C:\\Apps\\file, line 12, FNLC_CANARY.txt, line 99\n"
            "win_fnsp=C:\\Apps\\file, line 12 , FNSP_CANARY.txt, line 99\n"
            "win_fntg=C:\\Apps\\file, line 12, tag=FNTG_CANARY.txt, line 99\n"
            "win_lws=C:\\Apps\\ LWS_CANARY.txt, line 99\n"
            "win_lcm=C:\\Apps\\,LCM_CANARY.txt, line 99\n"
            "win_lcs=C:\\Apps\\, LCS_CANARY.txt, line 99\n"
            "win_mix=C:\\Apps\\file; , MIX_CANARY.txt, line 99\n"
            "win_nbsp1=C:\\Apps\\\u00a0NBSP1_CANARY.txt, line 99\n"
            "win_nbsp2=C:\\Apps\\file\u00a0NBSP2_CANARY.txt, line 99\n"
            "win_fnb2=C:\\Apps\\file {}, FNB2_CANARY.txt, line 99\n"
            "win_fnb3=C:\\Apps\\file [], FNB3_CANARY.txt, line 99\n"
            "win_tjson=C:\\Apps\\cfg.txt {\"ok\": true}   \n"
            "win_tarr=C:\\Apps\\cfg.txt [[]]   \n"
            "win2=C:\\Program Files (x86)\\O'Reilly\\Private Vendor\\secret suffix.json\n"
            "unc=\\\\filesrv-internal\\privshare;prod (v1)\\[v2]\\unc_tail_99.txt\n"
            "unc_eq=\\\\srv-priv\\sh; tenant=CANARY_UNC\\a.txt; status=500\n"
            "unc_jbr=\\\\srv\\Team{[]}\\JUNC_CANARY\\a.txt; status=500\n"
            "unc_fnbr=\\\\srv\\sh\\file [[]], UNCFN_CANARY.txt; status=500\n"
            "unc_mix=\\\\srv\\sh\\file; , UNCMIX_CANARY.txt; status=500\n"
            "unc_nbsp=\\\\srv\\sh\\file\u00a0UNCNBSP_CANARY.txt; status=500\n"
            'File "/opt/internal-app/secret/mod.py", line 42\n'
            "posix=/mnt/Acme, Inc/tenant42/a.txt, status=500\n"
            "posix_eq=/mnt/foo; tenant=CANARY_POS/a.txt, status=404\n"
            "posix_jarr=/mnt/Team [2] beta/JPOS_CANARY/a.txt, status=404\n"
            "posix_fnbr=/mnt/app/file [[]], POSFN_CANARY.txt, status=404\n"
            "posix_mix=/mnt/app/file; , POSMIX_CANARY.txt, status=404\n"
            "posix_nbsp=/mnt/app/file\u00a0POSNBSP_CANARY.txt, status=404\n"
            "home_unquoted=/home/alice smith/workspace/cfg.txt\n"
            'home="/home/alice smith"'
        )
        for leak in ("Acme", "CANARY_DIR", "BRACE_CANARY", "JBRACE_CANARY", "FNBR_CANARY", "FNNA_CANARY", "FNLN_CANARY", "FNLC_CANARY", "FNSP_CANARY", "FNTG_CANARY", "LWS_CANARY", "LCM_CANARY", "LCS_CANARY", "MIX_CANARY", "NBSP1_CANARY", "NBSP2_CANARY", "FNB2_CANARY", "FNB3_CANARY", "CANARY_UNC", "JUNC_CANARY", "UNCFN_CANARY", "UNCMIX_CANARY", "UNCNBSP_CANARY", "CANARY_POS", "JPOS_CANARY", "POSFN_CANARY", "POSMIX_CANARY", "POSNBSP_CANARY", "Private Vendor", "O'Reilly", "secret suffix", "filesrv-internal", "privshare", "(v1)", "[v2]", "unc_tail_99", "internal-app", "tenant42", "alice smith"):
            assert leak not in out_paths
        assert "win=<win-path>, line 99" in out_paths and "win_line=<win-path>, line 12" in out_paths and "win_brace=<win-path>, line 99" in out_paths
        assert "win_jbrace=<win-path>, line 99" in out_paths and "win_fnbr=<win-path>, line 99" in out_paths and "win_fnna=<win-path>, line 99" in out_paths and "win_fnln=<win-path>, line 99" in out_paths and "win_fnlc=<win-path>, line 99" in out_paths
        assert "win_fnsp=<win-path>, line 99" in out_paths and "win_fntg=<win-path>, line 99" in out_paths and "win_lws=<win-path>, line 99" in out_paths and "win_lcm=<win-path>, line 99" in out_paths
        assert "win_lcs=<win-path>, line 99" in out_paths and "win_mix=<win-path>, line 99" in out_paths and "win_nbsp1=<win-path>, line 99" in out_paths and "win_nbsp2=<win-path>, line 99" in out_paths
        assert "win_fnb2=<win-path>, line 99" in out_paths and "win_fnb3=<win-path>, line 99" in out_paths and 'win_tjson=<win-path> {"ok": true}   ' in out_paths and "win_tarr=<win-path> [[]]   " in out_paths
        assert "unc=<unc-path>" in out_paths and "unc_eq=<unc-path>; status=500" in out_paths and "unc_jbr=<unc-path>; status=500" in out_paths and "unc_fnbr=<unc-path>; status=500" in out_paths and "unc_mix=<unc-path>; status=500" in out_paths and "unc_nbsp=<unc-path>; status=500" in out_paths
        assert "posix=<path>, status=500" in out_paths and "posix_eq=<path>, status=404" in out_paths and "posix_jarr=<path>, status=404" in out_paths and "posix_fnbr=<path>, status=404" in out_paths and "posix_mix=<path>, status=404" in out_paths and "posix_nbsp=<path>, status=404" in out_paths and "home_unquoted=~/workspace/cfg.txt" in out_paths

    key_log = tmp_path / "keys.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(key_log))
    p28_tid = "t" + "9a4c"
    p28_msg = '--user "alice:p\'P28_W1" --proxy-user alice:p\\ P28_W2 --password abc,P28_W3 Cookie=s=1 ; sid=P28_W4 https://alice:P28_W5\'x@example.invalid/a ' + ("hc " + "read --lines 60 " + p28_tid)
    pel.log_event("hook", "e", p28_msg, extra={synth_uuid: "val", "NODE-K7.local": "v2", "address": p28_tid})
    sel.log_statusline_event("e", p28_msg, extra={synth_uuid: "val", "NODE-K7.local": "v2", "terminal_id": "winbox/" + p28_tid})
    key_dump = key_log.read_text(encoding="utf-8")
    for k_leak in (synth_uuid, "NODE-K7", "P28_W1", "P28_W2", "P28_W3", "P28_W4", "P28_W5", p28_tid):
        assert k_leak not in key_dump

    snap_cases = [
        ("host-lab07 failed TAIL_OK", "host-lab07", "TAIL_OK"),
        ("RuntimeError: password=SNAP_PW_1 TAIL_OK", "SNAP_PW_1", "TAIL_OK"),
        ("https://example.invalid/?token=abc,SNAP_UC&next=ok TAIL_OK", "SNAP_UC", "&next=ok TAIL_OK"),
        ("https://example.invalid/?token=abc'SNAP_UA&next=ok TAIL_OK", "SNAP_UA", "&next=ok TAIL_OK"),
        ("https://example.invalid/?token='abc'SNAP_QP1&next=ok TAIL_OK", "SNAP_QP1", "&next=ok TAIL_OK"),
        ('https://example.invalid/?token="abc",SNAP_QP2&next=ok TAIL_OK', "SNAP_QP2", "&next=ok TAIL_OK"),
        ('Cookie: cfg={"literal":"}","nested":{},\n"material":"SNAP_HO"', "SNAP_HO", "Cookie: <redacted>"),
        ('Cookie: cfg=["]",[1],\n"material":"SNAP_HA"', "SNAP_HA", "Cookie: <redacted>"),
        ("RuntimeError: token='abc'\"SNAP_ADJ\" TAIL_OK", "SNAP_ADJ", "TAIL_OK"),
        ("RuntimeError: token='abc'\"'\"'SNAP_SH' TAIL_OK", "SNAP_SH", "TAIL_OK"),
        ('detail=\\" token=\'abc\'"SNAP_ESC1" TAIL_OK', "SNAP_ESC1", "TAIL_OK"),
        ("token='abc'\\ SNAP_ESC2 TAIL_OK", "SNAP_ESC2", "TAIL_OK"),
        ('msg="token=[1]" msg2="TAIL_OK"', "[1]", 'msg="token=<redacted>" msg2="TAIL_OK"'),
        ('msg="token=" msg2="TAIL_OK"', "host-lab07", 'msg="token=" msg2="TAIL_OK"'),
        ("token='abc\\'' SNAP_SQ1' TAIL_OK", "SNAP_SQ1", "TAIL_OK"),
        ("detail='C:\\' token=\"abc\"' SNAP_SQ2' TAIL_OK", "SNAP_SQ2", "TAIL_OK"),
        ('msg="{\\"token\\": \\"SNAP_EJ1\\", \\"ok\\": 1}" TAIL_OK', "SNAP_EJ1", "TAIL_OK"),
        ('msg="token=\\"abc\\\\\\" SNAP_EQ1\\" TAIL_OK"', "SNAP_EQ1", "TAIL_OK"),
        ("https://user:SNAP_UI@example.invalid/api?token=other TAIL_OK", "SNAP_UI", "TAIL_OK"),
        ("cmd --api-key SNAP_FLG Authorization=Basic SNAP_AU user=SNAP_EM@example.invalid peer=10.42.7.5:9000 TAIL_OK", "SNAP_FLG", "<private-ip>:9000 TAIL_OK"),
        ('msg="token=[1]". msg2="TAIL_OK"', "[1]", 'msg="token=<redacted>". msg2="TAIL_OK"'),
        ('msg="token=". msg2="TAIL_OK"', "host-lab07", 'msg="token=". msg2="TAIL_OK"'),
        ('https://example.invalid/?foo=1&token="SNAP_QU"&next=ok TAIL_OK', "SNAP_QU", "&next=ok TAIL_OK"),
        ("https://example.invalid/?token='SNAP_QS'&next=ok TAIL_OK", "SNAP_QS", "&next=ok TAIL_OK"),
        ("[INFO]Cookie: token=[1]; sid=SNAP_CK_3\nTAIL_OK", "SNAP_CK_3", "TAIL_OK"),
        ("Cookie: <redacted>;\r\n sid=SNAP_RCK\r\nTAIL_OK", "SNAP_RCK", "TAIL_OK"),
        ('"Cookie: <redacted>; cfg=[1];\r\n sid=SNAP_QRCK" TAIL_OK', "SNAP_QRCK", "TAIL_OK"),
        ("Cookie: cfg=[\n1\n]; sid=SNAP_ML_4\nTAIL_OK", "SNAP_ML_4", "TAIL_OK"),
        ('password="prefix [1] SNAP_QBR_5" TAIL_OK', "SNAP_QBR_5", "TAIL_OK"),
        ("token=aa[1]SNAP_UBR_6 TAIL_OK", "SNAP_UBR_6", "TAIL_OK"),
        ("RuntimeError: password=ab&SNAP_AMP_7 TAIL_OK", "SNAP_AMP_7", "TAIL_OK"),
        ('password=one token=a{"material": "SNAP_M1_9"}SUFFIX TAIL_OK', "SNAP_M1_9", "TAIL_OK"),
        ("token=[1]SNAP_L1_10 TAIL_OK", "SNAP_L1_10", "TAIL_OK"),
        ('token=a[1]{"material": "SNAP_C1_11"}SUFFIX TAIL_OK', "SNAP_C1_11", "TAIL_OK"),
        ('token=a{"nested":{"material":"SNAP_TN1"}', "SNAP_TN1", "token=<redacted>"),
        ('token=a[1]{"nested":{"material":"SNAP_TN2"}', "SNAP_TN2", "token=<redacted>"),
        ("C:\\Apps\\token=[1]\\SNAP_WPT.txt, line 99", "SNAP_WPT", "line 99"),
        ("\\\\srv\\share\\token=[1]\\SNAP_UPT.txt, line 99", "SNAP_UPT", "line 99"),
        ("/mnt/app/token=[1]/SNAP_PPT.txt, line 99", "SNAP_PPT", "line 99"),
    ]
    for msg, leak, keep in snap_cases:
        san = collector.sanitize_snapshot({
            "machinesScanned": ["host-lab07"],
            "groups": [{"machines": ["host-lab07"], "sources": ["cli-log:host-lab07.log"], "sampleMessage": msg}],
        })
        san_dump = json.dumps(san)
        assert "host-lab07" not in san_dump and leak not in san_dump and keep in san["groups"][0]["sampleMessage"], (msg, san)
        assert san["machinesScanned"] == [pel.anonymize_host("host-lab07")]

    huge_batch = (f'{{"ts": {10**309}}}\n' + json.dumps({"ts": time.time(), "component": "hook", "event": "ok", "message": "kept"}) + "\n").encode("utf-8")
    parsed = collector._parse_jsonl_bytes(huge_batch, "peer", 0.0)
    assert len(parsed) == 1 and parsed[0]["message"] == "kept"

    fake_home = tmp_path / "rem_home"
    rdir = fake_home / ".gemini" / "antigravity-cli" / "log"
    rdir.mkdir(parents=True)
    rem_lines = [
        'E1225 12:00:00.000001 10 statusline_runner.go:262] failed host=NODE-K7.local {"error":"HTTP 401 \\"Authorization\\": Basic Q_SENS_77","ok":true}',
        'E1225 12:00:01.000001 10 statusline_runner.go:262] failed {"error":"HTTP 401 \\"Cookie\\": cfg={\\"a\\":1}; sess=QCK_SENS_88","ok":true}',
        'E1225 12:00:02.000001 10 statusline_runner.go:262] failed {"private_key":"REM_PK_99","ok":true} ["Authorization: Basic REM_ARR_44",{"ok":true}]',
        "E1225 12:00:03.000001 10 statusline_runner.go:262] failed win=C:\\Apps\\Acme, line 42\\O'Brien\\sec.txt, line 9",
        'E1225 12:00:04.000001 10 statusline_runner.go:262] failed unc=\\\\srv-priv\\sh; tenant=REM_UNC_11\\a.txt; status=500',
        'E1225 12:00:05.000001 10 statusline_runner.go:262] failed posix=/mnt/foo; tenant=REM_POS_22/a.py, status=404',
        'E1225 12:00:06.000001 10 statusline_runner.go:262] failed winb=C:\\Apps\\Team {}-prod\\REM_BRACE_55\\cfg.txt, line 99',
        'E1225 12:00:07.000001 10 statusline_runner.go:262] failed uncb=\\\\srv\\Team{[]}\\REM_JUNC_11\\a.txt; status=500',
        'E1225 12:00:08.000001 10 statusline_runner.go:262] failed posb=/mnt/Team [2] beta/REM_JPOS_22/a.txt, status=404',
        f'E1225 12:00:09.000001 10 statusline_runner.go:262] failed {json.dumps([[[json.dumps({"private_key": [1234, "REM_CUTOFF_33"]})]]])}',
        'E1225 12:00:10.000001 10 statusline_runner.go:262] failed {"tls_private\\u005fkey":[\nE1225 12:00:10.000002 statusline_runner.go failed {"material":"REM_TARR_44"}',
        'E1225 12:00:11.000001 10 statusline_runner.go:262] failed fnw=C:\\Apps\\file [[]], line 12 [[]] REM_FNW_55.txt, line 99',
        f'E1225 12:00:12.000001 10 statusline_runner.go:262] failed {"[" * 990}{{"private_key":{{"material":"REM_NEAR_77"}}}}{"]" * 990}',
        f'E1225 12:00:13.000001 10 statusline_runner.go:262] failed {{"private_key":{{"material":"REM_DEEP_PK_88"}},"d":{"[" * 1200}{"]" * 1200}}}',
        'E1225 12:00:14.000001 10 statusline_runner.go:262] failed home=/home/alice smith/workspace/cfg.txt',
        f'E1225 12:00:15.000001 10 statusline_runner.go:262] failed {"q" * 290} passphrase="secret crossing boundary {"Z" * 130}"',
        "E1225 12:00:16.000001 10 statusline_runner.go:262] failed RuntimeError: token='abc'\"REM_ADJ_23\" ok=1 | token='abc'\"'\"'REM_SH_23' ok=2",
        'E1225 12:00:17.000001 10 statusline_runner.go:262] failed detail=\\" token=\'abc\'"REM_ESC1_24" ok=1 | token=\'abc\'\\ REM_ESC2_24 ok=2 | msg="token=[1]" msg2="safe" | msg="token=" msg3="safe"',
        'E1225 12:00:18.000001 10 statusline_runner.go:262] failed token=\'abc\\\'\' REM_SQ1_25\' ok=1 | detail=\'C:\\\' token="abc"\' REM_SQ2_25\' ok=2 | msg="{\\"token\\": \\"REM_EJ1_25\\", \\"ok\\": 1}" | msg="token=\\"abc\\\\\\" REM_EQ1_25\\" ok=3"',
        'E1225 12:00:19.000001 10 statusline_runner.go:262] failed https://user:REM_UI_25@example.invalid/api?token=other --api-key REM_FL_25 Authorization=Basic REM_AU_25 user=REM_EM_25@example.invalid peer=10.42.7.5:9000 | msg="token=[1]". msg2="safe" | msg="token=". msg3="safe"',
        'E1225 12:00:20.000001 10 statusline_runner.go:262] failed Cookie=session=abc; sid=REM_CK_27 | ["curl", "--user", "alice@example.invalid:REM_UEM_27"] | -----BEGIN RSA PRIVATE KEY-----\nP1\n-----END EC PRIVATE KEY-----\nREM_PEM_MIS_27',
        'E1225 12:00:21.000001 10 statusline_runner.go:262] failed --user "alice:p\'REM_U1_28" --proxy-user alice:p\\ REM_U2_28 --password abc,REM_P1_28 Cookie=s=a ; sid=REM_CK_28 https://alice:REM_AP_28\'m@example.invalid/a ' + ("hc " + "read --lines 60 " + p28_tid),
        'E1225 12:00:21.500001 10 statusline_runner.go:262] failed Cookie=a=1; b=2\u00a0; sid=REM_NB29 | --password=[123],REM_JC29 --password "--REM_DS29" curl -u alice:REM_CU29 -u:REM_CU30 -u%alice:REM_CP30 https://alice:REM_AC29\',x@example.invalid/p ' + ("hc " + 'read --cwd "a&b" ' + p28_tid) + " | " + ("hc " + "read --cwd [] " + p28_tid) + " | " + ("hc " + "read --cwd a\\&b " + p28_tid) + " https://example.invalid/host/" + p28_tid,
        'E1225 12:00:22.000001 10 provider.go:1] handleuserinput omo-native_agents failed REM_HUI_LOWER_25',
        'E1225 12:00:23.000001 10 INPUT_LOOP.GO:225] omo-native_agents failed REM_ILOOP_UPPER_25',
    ]
    (rdir / "cli-NODE-K7.log").write_text("\n".join(rem_lines) + "\n", encoding="utf-8")
    local_excl = scanner.scan_local_cli_logs(str(rdir), since_ts=0.0, host_label="local")
    assert all("REM_HUI_LOWER_25" not in str(e["message"]) and "REM_ILOOP_UPPER_25" not in str(e["message"]) and p28_tid not in str(e["message"]) for e in local_excl)
    rem_proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", f"import platform,socket; platform.node=lambda:'NODE-K7.local'; socket.gethostname=lambda:'NODE-K7'; exec({scanner._REMOTE_CLI_SCAN_PY!r})", "0"],
        env=dict(os.environ, HOME=str(fake_home)),
        capture_output=True, text=True, timeout=15,
    )
    assert rem_proc.returncode == 0, rem_proc.stderr
    rem_doc = json.loads(rem_proc.stdout)
    rem_dump = json.dumps(rem_doc)
    assert len(rem_doc["lines"]) == 23
    assert '"ok": true}' in rem_doc["lines"][0]["line"] and '"ok": true}' in rem_doc["lines"][1]["line"]
    assert '["Authorization: <redacted>", {"ok": true}]' in rem_doc["lines"][2]["line"]
    assert rem_doc["lines"][3]["line"].endswith("win=<win-path>, line 9")
    assert rem_doc["lines"][4]["line"].endswith("unc=<unc-path>; status=500")
    assert rem_doc["lines"][5]["line"].endswith("posix=<path>, status=404")
    assert rem_doc["lines"][6]["line"].endswith("winb=<win-path>, line 99")
    assert rem_doc["lines"][7]["line"].endswith("uncb=<unc-path>; status=500")
    assert rem_doc["lines"][8]["line"].endswith("posb=<path>, status=404")
    assert rem_doc["lines"][11]["line"].endswith("fnw=<win-path>, line 99")
    assert rem_doc["lines"][14]["line"].endswith("home=~/workspace/cfg.txt")
    assert "ok=1" in rem_doc["lines"][16]["line"] and "ok=2" in rem_doc["lines"][16]["line"]
    rem_17, rem_18, rem_19, rem_20 = rem_doc["lines"][17]["line"], rem_doc["lines"][18]["line"], rem_doc["lines"][19]["line"], rem_doc["lines"][20]["line"]
    assert "ok=1" in rem_17 and "ok=2" in rem_17 and 'msg="token=<redacted>" msg2="safe"' in rem_17 and 'msg="token=" msg3="safe"' in rem_17
    assert "ok=1" in rem_18 and "ok=2" in rem_18 and "ok=3" in rem_18 and '\\"ok\\": 1' in rem_18
    assert "<email>" in rem_19 and "<private-ip>:9000" in rem_19 and 'msg="token=<redacted>". msg2="safe"' in rem_19 and 'msg="token=". msg3="safe"' in rem_19
    assert "REM_CK_27" not in rem_20 and "alice@example" not in rem_20 and "REM_UEM_27" not in rem_20 and "REM_PEM_MIS_27" not in rem_20
    e2e_snap = collector.sanitize_snapshot({
        "machinesScanned": ["peer-24"],
        "groups": [
            {"machines": ["peer-24"], "sources": ["cli-log:peer-24.log"], "sampleMessage": rem_17},
            {"machines": ["peer-24"], "sources": ["cli-log:peer-24.log"], "sampleMessage": rem_18},
            {"machines": ["peer-24"], "sources": ["cli-log:peer-24.log"], "sampleMessage": rem_19},
            {"machines": ["peer-24"], "sources": ["cli-log:peer-24.log"], "sampleMessage": rem_20},
        ],
    })
    e2e_dump = json.dumps(e2e_snap)
    assert "peer-24" not in e2e_dump and 'msg="token=<redacted>" msg2="safe"' in e2e_snap["groups"][0]["sampleMessage"]
    assert 'msg="token=<redacted>". msg2="safe"' in e2e_snap["groups"][2]["sampleMessage"] and 'msg="token=". msg3="safe"' in e2e_snap["groups"][2]["sampleMessage"]
    dry_proc = subprocess.run(
        [
            sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "issue_reporter.py"),
            "--title", 'token=\'abc\\\'\' DRY_SQ1\' Cookie=a=1 ; sid=DRY_CK27 --user "alice:p\'DRY_U28" --password abc,DRY_P28 ' + ("hc " + "read --lines 60 " + p28_tid) + ' ["curl", "--user", "alice@example.invalid:DRY_UEM27"] https://u:DRY_UI\'m@example.invalid/a --api-key DRY_FL Authorization=Basic DRY_AU',
            "--component", "cli",
            "--summary", 'msg="{\\"token\\": \\"DRY_EJ1\\", \\"ok\\": 1}" msg="token=\\"abc\\\\\\" DRY_EQ1\\" ok=1"',
            "--logs", "user=DRY_EM@example.invalid peer=10.42.7.5:9000\n-----BEGIN RSA PRIVATE KEY-----\nDRY_PEM_BODY\n-----END EC PRIVATE KEY-----\nDRY_PEM_MIS",
            "--dry-run",
        ],
        capture_output=True, text=True, timeout=15,
    )
    assert dry_proc.returncode == 0, dry_proc.stderr
    import test_public_repo_privacy_gate as priv_gate  # noqa: PLC0415
    assert priv_gate.HC_LIVE_CMD_RE.search(dry_proc.stdout) is None
    assert priv_gate.HC_LIVE_CMD_RE.search(rem_dump) is None
    for dry_leak in ("DRY_SQ1", "DRY_CK27", "DRY_U28", "DRY_P28", p28_tid, "DRY_UEM27", "alice@example", "DRY_UI", "DRY_FL", "DRY_AU", "DRY_EJ1", "DRY_EQ1", "DRY_EM", "10.42.7.5", "DRY_PEM_BODY", "DRY_PEM_MIS"):
        assert dry_leak not in dry_proc.stdout
    for leak in ("secret crossing", "NODE-K7", "Q_SENS_77", "QCK_SENS_88", "REM_PK_99", "REM_ARR_44", "REM_BRACE_55", "REM_JUNC_11", "REM_JPOS_22", "REM_CUTOFF_33", "REM_TARR_44", "REM_FNW_55", "REM_NEAR_77", "REM_DEEP_PK_88", "REM_ADJ_23", "REM_SH_23", "REM_ESC1_24", "REM_ESC2_24", "REM_SQ1_25", "REM_SQ2_25", "REM_EJ1_25", "REM_EQ1_25", "REM_UI_25", "REM_FL_25", "REM_AU_25", "REM_EM_25", "REM_CK_27", "REM_UEM_27", "REM_PEM_MIS_27", "REM_U1_28", "REM_U2_28", "REM_P1_28", "REM_CK_28", "REM_AP_28", "REM_NB29", "REM_JC29", "REM_DS29", "REM_CU29", "REM_CU30", "REM_CP30", "REM_AC29", p28_tid, "alice@example", "10.42.7.5", "REM_HUI_LOWER_25", "REM_ILOOP_UPPER_25", "Acme", "O'Brien", "srv-priv", "REM_UNC_11", "REM_POS_22", "alice smith"):
        assert leak not in rem_dump
    p29_fleet_snap = collector.sanitize_snapshot({
        "machinesScanned": ["peer-29"],
        "groups": [{"machines": ["peer-29"], "sources": ["cli-log:peer-29.log"], "sampleMessage": "hc " + 'read --cwd "alpha&beta" ' + p28_tid + " | " + ("hc " + "read --cwd [] " + p28_tid) + " | " + ("hc " + "read --cwd a\\&b " + p28_tid) + " https://example.invalid/host/" + p28_tid}],
    })
    p29_fleet_dump = json.dumps(p29_fleet_snap)
    assert p28_tid not in p29_fleet_dump and priv_gate.HC_LIVE_CMD_RE.search(p29_fleet_dump) is None

    assert all(len(r) <= 8192 for r in scanner._iter_cli_records(["E1225 12:00:00.000001 10 s.go:1] " + ("x" * 8160), "y" * 10000]))
    assert all(len(r) <= 8192 for r in scanner._iter_cli_records(["E1225 12:00:00.000001 10 s.go:1] " + ("x" * 8158), "yz"]))
    cap_home = tmp_path / "cap_home"
    cdir = cap_home / ".gemini" / "antigravity-cli" / "log"
    cdir.mkdir(parents=True)
    hdr_cap = "E1225 12:00:02.000001 10 statusline_runner.go:262] failed Cookie: cfg={\"literal\":\"}\",\"nested\":{},\n\"pad\":\""
    hdr_suf = "\",\"material\":\"CAP_HDR_CANARY\"}"
    hdr_rec = hdr_cap + ("z" * (8193 - len(hdr_cap) - len(hdr_suf))) + hdr_suf
    tok_cap = "E1225 12:00:03.000001 10 statusline_runner.go:262] failed token=a{\"nested\":{\"pad\":\""
    tok_suf = "\",\"material\":\"CAP_TOK_CANARY\"}}"
    tok_rec = tok_cap + ("z" * (8193 - len(tok_cap) - len(tok_suf))) + tok_suf
    pem_cap = "E1225 12:00:04.000001 10 statusline_runner.go:262] failed -----BEGIN PRIVATE KEY-----\nCAP_PEM_CANARY_"
    pem_suf = "\n-----END PRIVATE KEY-----"
    pem_rec = pem_cap + ("B" * (8193 - len(pem_cap) - len(pem_suf))) + pem_suf
    url_cap = "E1225 12:00:05.000001 10 statusline_runner.go:262] failed https://user:CAP_URL_CANARY_"
    url_suf = "@example.invalid/api"
    url_rec = url_cap + ("A" * (8193 - len(url_cap) - 1)) + url_suf
    num_pre = "E1225 12:00:06.000001 10 statusline_runner.go:262] failed token="
    num_tail = " https://alice:12345"
    num_rec = num_pre + ("k" * (8192 - len(num_pre) - len(num_tail))) + num_tail + "@example.invalid/path"
    assert len(hdr_rec) == 8193 and len(tok_rec) == 8193 and len(pem_rec) == 8193 and len(url_rec) == 8192 + len(url_suf) and len(num_rec) == 8192 + len("@example.invalid/path")
    (cdir / "cli-cap.log").write_text(
        "E1225 12:00:00.000001 10 statusline_runner.go:262] failed " + ("x" * 8133) + "\n" + "CONT_DROP_99\n"
        + "E1225 12:00:01.000001 10 statusline_runner.go:262] failed " + ("x" * 40) + "\n" + ("y" * 10000) + "\n"
        + hdr_rec + "\n" + tok_rec + "\n" + pem_rec + "\n" + url_rec + "\n" + num_rec + "\n",
        encoding="utf-8",
    )
    local_pem_recs = scanner.scan_local_cli_logs(str(cdir), since_ts=0.0, host_label="local")
    assert len(local_pem_recs) == 7 and all("CAP_PEM_CANARY" not in str(e["message"]) and "CAP_URL_CANARY" not in str(e["message"]) and "12345" not in str(e["message"]) for e in local_pem_recs)
    cap_src = scanner._REMOTE_CLI_SCAN_PY.replace("\n_run_remote_cli_scan()\n", "\n")
    cap_harness = (
        f"ns={{}}; exec({cap_src!r}, ns)\n"
        "seen=[]; leaks=[]; orig=ns['redact_text']\n"
        "def wrap(t, d=0, truncated=False):\n"
        "    res = orig(t, d, truncated=truncated)\n"
        "    if d==0 and 'statusline_runner.go' in str(t):\n"
        "        seen.append((len(str(t)), 'CONT_DROP_99' in str(t)))\n"
        "        leaks.append(('CAP_HDR_CANARY' in res, 'CAP_TOK_CANARY' in res, 'CAP_PEM_CANARY' in res, 'CAP_URL_CANARY' in res, '12345' in res))\n"
        "    return res\n"
        "ns['redact_text']=wrap; ns['_run_remote_cli_scan']()\n"
        "import json; print('PRE_REDACT_LENS=' + json.dumps([seen, leaks]))\n"
    )
    cap_proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", cap_harness, "0"],
        env=dict(os.environ, HOME=str(cap_home)), capture_output=True, text=True, timeout=15,
    )
    assert cap_proc.returncode == 0, cap_proc.stderr
    assert "CAP_HDR_CANARY" not in cap_proc.stdout and "CAP_TOK_CANARY" not in cap_proc.stdout and "CAP_PEM_CANARY" not in cap_proc.stdout and "CAP_URL_CANARY" not in cap_proc.stdout and "12345" not in cap_proc.stdout
    seen_line = [ln for ln in cap_proc.stdout.splitlines() if ln.startswith("PRE_REDACT_LENS=")][0]
    seen_caps, seen_leaks = json.loads(seen_line.split("=", 1)[1])
    assert seen_caps == [[8191, False], [8192, False], [8192, False], [8192, False], [8192, False], [8192, False], [8192, False]], seen_caps
    assert seen_leaks == [[False, False, False, False, False]] * 7, seen_leaks
    err_dir = tmp_path / "mtime_logs"
    err_dir.mkdir()
    bad_f, good_f = err_dir / "cli-bad.log", err_dir / "cli-good.log"
    bad_f.write_text("", encoding="utf-8")
    good_f.write_text("I1225 12:00:00.000001 10 statusline_runner.go:262] statusline: command failed: exit status 1\n", encoding="utf-8")
    real_getmtime = os.path.getmtime
    monkeypatch.setattr(scanner.os.path, "getmtime", lambda p: (_ for _ in ()).throw(PermissionError("denied")) if str(p) == str(bad_f) else real_getmtime(p))
    local_errs: List[str] = []
    recs_good = scanner.scan_local_cli_logs(str(err_dir), since_ts=0.0, host_label="local", errors_out=local_errs)
    assert len(recs_good) == 1 and local_errs == ["cli-log: PermissionError"] and "cli-bad.log" not in json.dumps(local_errs)

    stat_denied = tmp_path / "stat_denied.jsonl"
    real_stat = os.stat
    monkeypatch.setattr(pel.os, "stat", lambda p, *a, **kw: (_ for _ in ()).throw(PermissionError("no stat")) if str(p) == str(stat_denied) else real_stat(p, *a, **kw))
    stat_errs: List[str] = []
    assert pel.read_local_events(str(stat_denied), errors_out=stat_errs) == []
    assert any(e == "agy-omo-errors.jsonl: PermissionError" for e in stat_errs) and all("stat_denied.jsonl" not in e for e in stat_errs)

    unreadable_jsonl = tmp_path / "unreadable.jsonl"
    unreadable_jsonl.write_text("{}\n", encoding="utf-8")
    real_open = open
    monkeypatch.setattr("builtins.open", lambda p, *a, **kw: (_ for _ in ()).throw(PermissionError("denied")) if str(p) == str(unreadable_jsonl) else real_open(p, *a, **kw))
    jsonl_errs: List[str] = []
    assert pel.read_local_events(str(unreadable_jsonl), errors_out=jsonl_errs) == []
    assert any(e == "agy-omo-errors.jsonl: PermissionError" for e in jsonl_errs) and all("unreadable.jsonl" not in e for e in jsonl_errs)

    monkeypatch.setattr("builtins.open", real_open)
    priv_path = tmp_path / "private-custom-dir" / "err.jsonl"
    priv_path.parent.mkdir()
    priv_path.write_text("{}\n", encoding="utf-8")
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(priv_path))
    real_rm = os.remove
    monkeypatch.setattr(collector.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError(13, "Permission denied", str(p))) if str(p) == str(priv_path) else real_rm(p))
    out_clr = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out_clr)
    assert collector.main(["clear", "--json"]) == 1
    assert "private-custom-dir" not in out_clr.getvalue()

    vis_script = REPO_ROOT / "plugins" / "omo-native" / "scripts" / "visualize_mcp.py"
    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-I", str(vis_script)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        env=dict(os.environ, AGY_OMO_DISABLE_ERROR_LOG="1"),
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None and proc.stderr is not None
        proc.stdout.close()
        t_rpc = time.monotonic()
        proc.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
        proc.stdin.flush()
        rc_vis = proc.wait(timeout=3)
        stderr_vis = proc.stderr.read()
        assert rc_vis == 0 and stderr_vis == b"" and (time.monotonic() - t_rpc) < 2.0
    finally:
        if proc.stdin:
            proc.stdin.close()
        if proc.poll() is None:
            proc.kill()

    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(
        scanner.subprocess, "run",
        lambda argv, **_kw: subprocess.CompletedProcess(argv, 1, "", r"QA-REMOTE-NODE: cannot open \\QA-REMOTE-NODE\priv\cli.log"),
    )
    rem_evs, rem_err = scanner.scan_remote_cli_logs("fixture-peer", 0.0)
    assert rem_evs == [] and rem_err is not None and "QA-REMOTE-NODE" not in rem_err and "exit=1" in rem_err


def test_pass31_cli_tid_scaling_profile_and_remote_multiline_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hc_fleet_transport as tr  # noqa: PLC0415
    import test_public_repo_privacy_gate as priv_gate  # noqa: PLC0415

    tid = "t" + "9q8z"
    cli_cases = [
        ("curl -su alice:P31_SU https://example.invalid", "curl -su <redacted> https://example.invalid", "P31_SU"),
        ("curl -u alice://P31_SL https://example.invalid", "curl -u <redacted> https://example.invalid", "P31_SL"),
        ("curl --user --alice:P31_DU https://example.invalid", "curl --user <redacted> https://example.invalid", "P31_DU"),
        ('["curl", "-su", "alice:P31_AS"]', '["curl", "-su", "<redacted>"]', "P31_AS"),
        ('["curl", "-u", "alice://P31_AL"]', '["curl", "-u", "<redacted>"]', "P31_AL"),
        ('["curl", "--user", "--alice:P31_AD"]', '["curl", "--user", "<redacted>"]', "P31_AD"),
        ("-utoken=P31_UT", "-utoken=<redacted>", "P31_UT"),
    ]
    tid_cases = [
        json.dumps(["/usr/bin/hc", "read", tid]),
        json.dumps(["C:\\bin\\hc.exe", "--json", "read", tid]),
        json.dumps(["hc", "--json", "read", tid]),
        "Command ['hc', 'read', '" + tid + "'] failed",
        "Command ['/usr/bin/hc', '--json', 'read', '" + tid + "'] failed",
    ]
    log_p = tmp_path / "p31.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(log_p))
    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        for raw_s, exp_s, leak in cli_cases:
            out_s = fn(raw_s)
            assert out_s == exp_s and leak not in out_s, (raw_s, out_s)
        assert fn("git push -u origin main") == "git push -u origin main"
        assert fn("-status:ok") == "-status:ok"
        for tc in tid_cases:
            to = fn(tc)
            assert tid not in to and "<terminal>" in to and priv_gate.HC_LIVE_CMD_RE.search(to) is None, (tc, to)
        t0 = time.monotonic()
        assert fn("cmd=" + ("-u/" * 4000)) == "cmd=" + ("-u/" * 4000)
        assert fn("cmd=" + ("Cookie=a=1; b=2\r" * 4000)).count("Cookie=<redacted>\r") == 4000
        assert (time.monotonic() - t0) < 0.35

    joined = " | ".join([c[0] for c in cli_cases] + tid_cases)
    pel.log_event("hook_stop", "p31_evt", joined)
    sel.log_statusline_event("p31_sl", joined)
    persisted = log_p.read_text(encoding="utf-8")
    for leak in ("P31_SU", "P31_SL", "P31_DU", "P31_AS", "P31_AL", "P31_AD", "P31_UT", tid):
        assert leak not in persisted
    assert priv_gate.HC_LIVE_CMD_RE.search(persisted) is None

    snap = collector.sanitize_snapshot({
        "machinesScanned": ["peer-31"],
        "groups": [{"machines": ["peer-31"], "sources": ["cli-log:peer-31.log"], "sampleMessage": joined}],
    })
    snap_dump = json.dumps(snap)
    for leak in ("peer-31", "P31_SU", "P31_SL", "P31_DU", "P31_AS", "P31_AL", "P31_AD", "P31_UT", tid):
        assert leak not in snap_dump
    assert priv_gate.HC_LIVE_CMD_RE.search(snap_dump) is None

    for os_k, raw_out, diag_p in (
        ("unix", b"/home/alice\n", "/home/alice/.omo/settings.json"),
        ("unix", b"/home/alice ", "/home/alice/.omo/settings.json"),
        ("unix", b"/home/alice\x00", "/home/alice/.omo/settings.json"),
        ("windows", b"C:\\Users\\alice" + b"\xff\r\n", "C:\\Users\\alice" + "\ufffd\\.omo\\settings.json"),
    ):
        monkeypatch.setattr(tr, "_REMOTE_OS_CACHE", {"peer-p31": os_k})
        monkeypatch.setattr(tr, "_REMOTE_HOME_CACHE", {})
        def _run_p31(args: List[str], *_a: object, _ro: bytes = raw_out, _dp: str = diag_p, **_kw: object) -> subprocess.CompletedProcess[bytes]:
            if args[:2] == ["exec", "--on"]:
                return subprocess.CompletedProcess(["hc"], 0, _ro, b"")
            return subprocess.CompletedProcess(["hc"], 3, b"", json.dumps({"error": {"kind": "not_found", "message": f"no file {_dp}"}}).encode("utf-8"))
        monkeypatch.setattr(tr, "run_hc", _run_p31)
        assert tr.remote_read_checked("peer-p31", ".omo/settings.json") == ("error", None)
        assert "peer-p31" not in tr._REMOTE_HOME_CACHE
        writes_p31: List[str] = []
        monkeypatch.setattr(tr, "remote_write", lambda m, p, _d: writes_p31.append(f"{m}:{p}"))
        with pytest.raises(tr.FleetDeployError):
            tr.merge_json_remote("peer-p31", ".omo/settings.json", lambda o: {**o, "x": 1})
        assert writes_p31 == []

    ml_home = tmp_path / "ml_home"
    ml_dir = ml_home / ".gemini" / "antigravity-cli" / "log"
    ml_dir.mkdir(parents=True)
    pad = "diag_" + ("a" * 440)
    ml_log = (
        f"E1225 12:00:01.100001 10 statusline_runner.go:45] {pad}\nfailed with exit status 1\n"
        f"E1225 12:00:02.200002 10 hook_runner.go:99] jsonhook__omo-native {pad}\nfailed after timeout\n"
        f"E1225 12:00:03.300003 10 statusline_runner.go:45] failed {joined}\n"
    )
    (ml_dir / "cli-ml.log").write_text(ml_log, encoding="utf-8")
    local_ml = scanner.scan_local_cli_logs(str(ml_dir), since_ts=0.0, host_label="local")
    assert [(e["component"], e["event"]) for e in local_ml] == [
        ("statusline", "cli_statusline_error"),
        ("hook:omo-native", "cli_hook_failed"),
        ("statusline", "cli_statusline_error"),
    ]
    rem_ml_proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"],
        env=dict(os.environ, HOME=str(ml_home)), capture_output=True, text=True, timeout=15,
    )
    assert rem_ml_proc.returncode == 0, rem_ml_proc.stderr
    for leak in ("P31_SU", "P31_SL", "P31_DU", "P31_AS", "P31_AL", "P31_AD", "P31_UT", tid):
        assert leak not in rem_ml_proc.stdout
    assert priv_gate.HC_LIVE_CMD_RE.search(rem_ml_proc.stdout) is None
    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(
        scanner.subprocess, "run",
        lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, rem_ml_proc.stdout, ""),
    )
    remote_ml, remote_ml_err = scanner.scan_remote_cli_logs("peer-ml", 0.0)
    assert remote_ml_err is None
    assert [(e["component"], e["event"], e["level"]) for e in remote_ml] == [
        (e["component"], e["event"], e["level"]) for e in local_ml
    ]


def test_pass32_cluster_attach_quoted_hc_path_slice_diag_utf8_and_component_anon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hc_fleet_transport as tr  # noqa: PLC0415
    import test_public_repo_privacy_gate as priv_gate  # noqa: PLC0415

    tid = "t" + "9q8z"
    p32_cases = [
        ("curl -sualice:P32_SA https://example.invalid", "curl -su<redacted> https://example.invalid", "P32_SA"),
        ('["curl", "-sualice:P32_JA"]', '["curl", "-su<redacted>"]', "P32_JA"),
        ("curl -fsSLu:P32_FA https://example.invalid", "curl -fsSLu<redacted> https://example.invalid", "P32_FA"),
        ('["curl", "-fsSLu:P32_JF"]', '["curl", "-fsSLu<redacted>"]', "P32_JF"),
    ]
    tid_cases = [
        '"C:\\bin\\hc.exe" --json read ' + tid,
        '"/usr/bin/hc" read ' + tid,
        "Command ['hc',\n 'read',\n '" + tid + "'] failed",
        "Command [\n  '/usr/bin/hc',\n  '--json',\n  'read',\n  '" + tid + "'\n] failed",
    ]
    log_p = tmp_path / "p32.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(log_p))
    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        for raw_s, exp_s, leak in p32_cases:
            out_s = fn(raw_s)
            assert out_s == exp_s and leak not in out_s, (raw_s, out_s)
        for tc in tid_cases:
            to = fn(tc)
            assert tid not in to and "<terminal>" in to and priv_gate.HC_LIVE_CMD_RE.search(to) is None, (tc, to)
        t0 = time.monotonic()
        assert fn("open /aa/bb [1]\n" * 4000).count("open <path> [1]\n") == 4000
        assert (time.monotonic() - t0) < 0.35

    joined = " | ".join([c[0] for c in p32_cases] + tid_cases)
    pel.log_event("hook_stop", "p32_evt", joined)
    sel.log_statusline_event("p32_sl", joined)
    persisted = log_p.read_text(encoding="utf-8")
    for leak in ("P32_SA", "P32_JA", "P32_FA", "P32_JF", tid):
        assert leak not in persisted
    assert priv_gate.HC_LIVE_CMD_RE.search(persisted) is None

    monkeypatch.setattr(tr, "_REMOTE_OS_CACHE", {"peer-fffd": "unix"})
    monkeypatch.setattr(tr, "_REMOTE_HOME_CACHE", {"peer-fffd": "/home/alice\ufffd"})
    bad_diag = b'{"error":{"kind":"not_found","message":"no file /home/alice\xff/.omo/settings.json"}}\n'
    monkeypatch.setattr(tr, "run_hc", lambda *_a, **_kw: subprocess.CompletedProcess(["hc"], 3, b"", bad_diag))
    assert tr.remote_read_checked("peer-fffd", ".omo/settings.json") == ("error", None)
    writes_f: List[str] = []
    monkeypatch.setattr(tr, "remote_write", lambda m, p, _d: writes_f.append(f"{m}:{p}"))
    with pytest.raises(tr.FleetDeployError):
        tr.merge_json_remote("peer-fffd", ".omo/settings.json", lambda o: {**o, "x": 1})
    assert writes_f == []

    peer_name = "secret-peer-32"
    comp_home = tmp_path / "comp_home"
    comp_dir = comp_home / ".gemini" / "antigravity-cli" / "log"
    comp_dir.mkdir(parents=True)
    (comp_dir / "cli-comp.log").write_text(
        f"E1225 12:00:05.100001 10 mcp_manager.go:10] MCP failed for omo-native_{peer_name}: exit status 1\n"
        f'E1225 12:00:06.100001 10 provider.go:10] hook "jsonhook__omo-native-{peer_name}_Pre_0_0" failed: exit 1\n',
        encoding="utf-8",
    )
    rem_cp = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"],
        env=dict(os.environ, HOME=str(comp_home)), capture_output=True, text=True, timeout=15,
    )
    assert rem_cp.returncode == 0, rem_cp.stderr
    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(scanner.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, rem_cp.stdout, ""))
    rem_c_evs, rem_c_err = scanner.scan_remote_cli_logs(peer_name, 0.0)
    assert rem_c_err is None and [e["component"] for e in rem_c_evs] == ["mcp:omo", "hook:omo"]
    agg_c = scanner.aggregate_events(rem_c_evs + [{"ts": time.time(), "machine": peer_name, "os": "linux", "component": f"mcp:omo-native_{peer_name}", "event": f"err_{peer_name}", "message": "boom"}], anonymize=True)
    snap_c = collector.sanitize_snapshot({"machinesScanned": [peer_name], "groups": agg_c}, anonymize=True)
    assert peer_name not in json.dumps(snap_c)


def test_pass33_curl_parser_wrapped_hc_summary_stderr_and_exclusive_temps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    import contextlib, errno, hashlib, io, threading  # noqa: PLC0415
    import engine_installer, gui_hub_proc, hook_state, install_tree  # noqa: PLC0415
    import test_public_repo_privacy_gate as priv_gate  # noqa: PLC0415

    tid = "t" + "9q8z"
    curl_cases = [
        ("curl -sGualice:P33_SG https://example.invalid", "curl -sGu<redacted> https://example.invalid", "P33_SG"),
        ("curl -Oualice:P33_OU https://example.invalid", "curl -Ou<redacted> https://example.invalid", "P33_OU"),
        ('["curl", "-sGualice:P33_JSG"]', '["curl", "-sGu<redacted>"]', "P33_JSG"),
        ('["curl", "-Oualice:P33_JOU"]', '["curl", "-Ou<redacted>"]', "P33_JOU"),
        ("curl -d '{\"k\":1}' -sGualice:P33_ED", "curl -d '{\"k\": 1}' -sGu<redacted>", "P33_ED"),
        ("curl -k#L46Oualice:P33_KL", "curl -k#L46Ou<redacted>", "P33_KL"),
        ('"C:\\Windows\\System32\\curl.exe" -sualice:P33_WC', '"<win-path>" -su<redacted>', "P33_WC"),
    ]
    hc_cases = [
        f"hc read\n  {tid}",
        f"hc read\n{tid}",
        f"hc read \\\n  {tid}",
        f'\\"C:\\\\bin\\\\hc.exe\\" read {tid}',
        f'\\"C:\\\\bin\\\\hc.exe\\" read --cwd \\"a&b\\" {tid}',
        f'[\\"C:\\\\bin\\\\hc.exe\\", \\"read\\", \\"{tid}\\"]',
    ]
    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        for src, exp, leak in curl_cases:
            got = fn(src)
            assert got == exp and leak not in got, (src, got)
        for neg in ("git push -u origin main", "-status:ok", "-auto:true", "-sub:foo"):
            assert fn(neg) == neg
        for hsrc in hc_cases:
            hgot = fn(hsrc)
            assert tid not in hgot and "<terminal>" in hgot and priv_gate.HC_LIVE_CMD_RE.search(hgot) is None, (hsrc, hgot)

    # End-to-end remote multiline scan -> snapshot -> dry-run report argv redaction
    rem_home = tmp_path / "rem_p33"
    rem_logs = rem_home / ".gemini" / "antigravity-cli" / "log"
    rem_logs.mkdir(parents=True)
    (rem_logs / "cli-p33.log").write_text(
        f'E1225 12:00:10.000001 10 statusline_runner.go:262] failed curl -sGualice:P33_REM_SG | curl -Oualice:P33_REM_OU | ["curl", "-sGualice:P33_REM_J"]\n'
        f'  hc read\n  {tid}\n'
        f'  \\"C:\\\\bin\\\\hc.exe\\" read {tid}\n',
        encoding="utf-8",
    )
    cp = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"],
        env=dict(os.environ, HOME=str(rem_home)), capture_output=True, text=True, timeout=15,
    )
    assert cp.returncode == 0, cp.stderr
    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(scanner.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, cp.stdout, ""))
    revs, rerr = scanner.scan_remote_cli_logs("peer-p33", 0.0)
    assert rerr is None and len(revs) == 1
    agg = scanner.aggregate_events(revs, anonymize=True)
    snap = collector.sanitize_snapshot({"machinesScanned": ["peer-p33"], "groups": agg}, anonymize=True)
    snap_txt = json.dumps(snap)
    for leak in ("P33_REM_SG", "P33_REM_OU", "P33_REM_J", tid):
        assert leak not in snap_txt
    assert priv_gate.HC_LIVE_CMD_RE.search(snap_txt) is None
    inbox = tmp_path / "inbox_p33"
    inbox.mkdir()
    (inbox / "latest.json").write_text(snap_txt, encoding="utf-8")
    monkeypatch.setattr(collector, "inbox_dir", lambda: str(inbox))
    capfd.readouterr()
    assert collector._cmd_report(agg[0]["fingerprint"], dry_run=True) == 0
    rep_joined = capfd.readouterr().out
    assert json.loads(rep_joined)["action"] == "dry_run"
    for leak in ("P33_REM_SG", "P33_REM_OU", "P33_REM_J", tid):
        assert leak not in rep_joined
    assert priv_gate.HC_LIVE_CMD_RE.search(rep_joined) is None

    # P1-3: summary stderr does not expose personal user-profile path
    synth_user = "Syn" + "Profile"
    fake_win_path = f"C:\\Users\\{synth_user}\\.omo\\logs\\fleet-inbox\\latest.json"
    real_open = open
    def _deny_latest(path: object, *a: object, **kw: object) -> object:
        if str(path) == str(inbox / "latest.json"):
            raise PermissionError(errno.EACCES, "Permission denied", fake_win_path)
        return real_open(path, *a, **kw)  # type: ignore[call-overload]
    outbuf, errbuf = io.StringIO(), io.StringIO()
    monkeypatch.setattr("builtins.open", _deny_latest)
    with contextlib.redirect_stdout(outbuf), contextlib.redirect_stderr(errbuf):
        rc = collector.main(["summary", "--json", "--no-cli-logs"])
    monkeypatch.undo()
    assert rc == 0 and json.loads(outbuf.getvalue())["ok"] is True
    for stream_txt in (outbuf.getvalue(), errbuf.getvalue()):
        assert synth_user not in stream_txt and priv_gate.ABS_HOME_PATH_RE.search(stream_txt) is None
    assert "PermissionError (errno=13)" in errbuf.getvalue()

    # P1-4: exclusive temp files across hook_state, install_tree, gui_hub_proc, engine_installer
    errs: List[Exception] = []
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surf"))
    flag_tgt = str(tmp_path / "target.py")
    start_b = threading.Barrier(4)
    def _race_flag() -> None:
        try:
            start_b.wait()
            for _ in range(15):
                hook_state.mark_read_flag("conv-p33", flag_tgt)
        except Exception as exc:
            errs.append(exc)
    threads = [threading.Thread(target=_race_flag) for _ in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert not errs and hook_state.has_read_flag("conv-p33", flag_tgt)

    dst_b, src_c, dst_c = str(tmp_path / "a.bin"), str(tmp_path / "src.sh"), str(tmp_path / "dst.sh")
    Path(src_c).write_bytes(b"#!/bin/sh\necho ok\n")
    os.chmod(src_c, 0o755)
    foreign = tmp_path / ".a.bin.foreign.tmp"
    foreign.write_bytes(b"keep-foreign")
    def _race_it(idx: int) -> None:
        try:
            for _ in range(10):
                install_tree.atomic_write_bytes(dst_b, f"v{idx}".encode())
                install_tree.atomic_copy2(src_c, dst_c)
        except Exception as exc:
            errs.append(exc)
    threads2 = [threading.Thread(target=_race_it, args=(i,)) for i in range(4)]
    for t in threads2: t.start()
    for t in threads2: t.join()
    assert not errs and foreign.read_bytes() == b"keep-foreign"
    assert Path(dst_c).read_bytes() == b"#!/bin/sh\necho ok\n"
    if os.name != "nt":
        assert (os.stat(dst_c).st_mode & 0o777) == 0o755
    with pytest.raises(FileNotFoundError):
        install_tree.atomic_copy2(str(tmp_path / "missing.bin"), dst_c)
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith(".dst.sh.") and p.name.endswith(".tmp")] == []

    priv_dir = tmp_path / "priv_hub"
    priv_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        os.chmod(priv_dir, 0o700)
    pstate = str(priv_dir / "hub.json")
    def _race_gp(idx: int) -> None:
        try:
            for _ in range(8):
                ok, emsg = gui_hub_proc.write_private_json_strict(pstate, {"idx": idx})
                if not ok:
                    errs.append(RuntimeError(emsg))
        except Exception as exc:
            errs.append(exc)
    threads3 = [threading.Thread(target=_race_gp, args=(i,)) for i in range(4)]
    for t in threads3: t.start()
    for t in threads3: t.join()
    assert not errs and os.path.isfile(pstate)
    if os.name != "nt":
        assert (os.stat(pstate).st_mode & 0o777) == 0o600

    # engine_installer uses exclusive mkstemp binary for pinned MIT cua-driver
    import tarfile  # noqa: PLC0415

    eng_home = tmp_path / "eng_home"
    payload_bytes = b"fake-cua-driver-bin"
    archive_buf = io.BytesIO()
    with tarfile.open(fileobj=archive_buf, mode="w:gz") as tf:
        ti = tarfile.TarInfo(name="cua-driver")
        ti.size = len(payload_bytes)
        tf.addfile(ti, io.BytesIO(payload_bytes))
    archive_bytes = archive_buf.getvalue()
    sha_hex = hashlib.sha256(archive_bytes).hexdigest()
    monkeypatch.setattr(engine_installer.omo_paths, "omo_home", lambda: str(eng_home))
    monkeypatch.setattr(engine_installer, "detect_host", lambda: "darwin-arm64")
    monkeypatch.setitem(engine_installer.CUA_DRIVER_ASSETS, "darwin-arm64", ("cua-driver-test.tar.gz", sha_hex))
    monkeypatch.setattr(engine_installer, "fetch_bytes", lambda _u: archive_bytes)
    seen_tmps: List[str] = []
    real_rep = engine_installer._replace_with_rename_aside
    def _track_rep(tmp_b: str, dst_b2: str) -> Tuple[bool, bool, str]:
        seen_tmps.append(os.path.basename(tmp_b))
        return real_rep(tmp_b, dst_b2)
    monkeypatch.setattr(engine_installer, "_replace_with_rename_aside", _track_rep)
    res_eng = engine_installer.install_engine()
    assert res_eng["installed"] is True and len(seen_tmps) == 1
    assert seen_tmps[0].startswith("cua-driver") and seen_tmps[0].endswith(".tmp") and seen_tmps[0] != f"{engine_installer.engine_filename()}.{os.getpid()}.tmp"


def test_pass34_win_curl_json_multiline_quoted_hc_and_report_unreadable_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    import contextlib, errno  # noqa: PLC0415
    import test_public_repo_privacy_gate as priv_gate  # noqa: PLC0415

    tid = "t" + "9q8z"
    cases = [
        ('"C:\\Windows\\System32\\curl.exe" -d \'{"k":1}\' -sualice:P34_WIN', '"<win-path>" -d \'{"k": 1}\' -su<redacted>', "P34_WIN"),
        ("curl -u \\\n  alice:P34_WRAP https://example.invalid", "curl -u \\\n  <redacted> https://example.invalid", "P34_WRAP"),
        ("curl -sGu \\\n  alice:P34_SGU https://example.invalid", "curl -sGu \\\n  <redacted> https://example.invalid", "P34_SGU"),
        ("curl --password \\\n  P34_PW https://example.invalid", "curl --password \\\n  <redacted> https://example.invalid", "P34_PW"),
        ("curl -u alice:\\\nP34_CONT https://example.invalid", "curl -u <redacted> https://example.invalid", "P34_CONT"),
        ("curl -u\n  alice:P34_IND https://example.invalid", "curl -u\n  <redacted> https://example.invalid", "P34_IND"),
    ]
    hc_cases = [
        f'hc read\n"{tid}"',
        f"hc read\n'{tid}'",
        f'hc read\n\\"{tid}\\"',
    ]
    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        for src, exp, leak in cases:
            got = fn(src)
            assert got == exp and leak not in got, (src, got)
        for hsrc in hc_cases:
            hgot = fn(hsrc)
            assert tid not in hgot and "<terminal>" in hgot and priv_gate.HC_LIVE_CMD_RE.search(hgot) is None, (hsrc, hgot)
        # Negative controls: unindented unrelated line after hc command and non-credential git push
        assert fn(f'hc read {tid}\n"unrelated text"') == 'hc read <terminal>\n"unrelated text"'
        assert fn("git push -u \\\n  origin main") == "git push -u \\\n  origin main"

    # End-to-end remote multiline scan -> snapshot -> real dry-run issue reporter subprocess
    rem_home = tmp_path / "rem_p34"
    rem_logs = rem_home / ".gemini" / "antigravity-cli" / "log"
    rem_logs.mkdir(parents=True)
    (rem_logs / "cli-p34.log").write_text(
        'E1225 12:00:11.000001 10 statusline_runner.go:262] failed "C:\\Windows\\System32\\curl.exe" -d \'{"k":1}\' -sualice:P34_REM_WIN\n'
        "  curl -u \\\n"
        "  alice:P34_REM_WRAP https://example.invalid\n"
        f'  hc read\n"{tid}"\n',
        encoding="utf-8",
    )
    cp = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"],
        env=dict(os.environ, HOME=str(rem_home)), capture_output=True, text=True, timeout=15,
    )
    assert cp.returncode == 0, cp.stderr
    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(scanner.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, cp.stdout, ""))
    revs, rerr = scanner.scan_remote_cli_logs("peer-p34", 0.0)
    assert rerr is None and len(revs) == 1
    agg = scanner.aggregate_events(revs, anonymize=True)
    snap = collector.sanitize_snapshot({"machinesScanned": ["peer-p34"], "groups": agg}, anonymize=True)
    snap_txt = json.dumps(snap)
    for leak in ("P34_REM_WIN", "P34_REM_WRAP", tid):
        assert leak not in snap_txt
    assert priv_gate.HC_LIVE_CMD_RE.search(snap_txt) is None
    inbox = tmp_path / "inbox_p34"
    inbox.mkdir()
    (inbox / "latest.json").write_text(snap_txt, encoding="utf-8")
    monkeypatch.setattr(collector, "inbox_dir", lambda: str(inbox))
    capfd.readouterr()
    assert collector._cmd_report(agg[0]["fingerprint"], dry_run=True) == 0
    rep_out = capfd.readouterr().out
    assert json.loads(rep_out)["action"] == "dry_run"
    for leak in ("P34_REM_WIN", "P34_REM_WRAP", tid):
        assert leak not in rep_out
    assert priv_gate.HC_LIVE_CMD_RE.search(rep_out) is None

    # P1-3: logs report fails closed with safe metadata on unreadable latest.json (no path leak, no issue submit)
    synth_user = "Syn" + "ReportUser"
    fake_win_path = f"C:\\Users\\{synth_user}\\.omo\\logs\\fleet-inbox\\latest.json"
    real_open = open
    def _deny_latest(path: object, *a: object, **kw: object) -> object:
        if str(path) == str(inbox / "latest.json"):
            raise PermissionError(errno.EACCES, "Permission denied", fake_win_path)
        return real_open(path, *a, **kw)  # type: ignore[call-overload]
    called_sub: List[object] = []
    monkeypatch.setattr("builtins.open", _deny_latest)
    monkeypatch.setattr(collector.subprocess, "call", lambda *a, **kw: (called_sub.append(a), 0)[1])
    outbuf, errbuf = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(outbuf), contextlib.redirect_stderr(errbuf):
        rc = collector.main(["report", "--dry-run"])
    assert rc == 1 and called_sub == []
    assert json.loads(outbuf.getvalue()) == {"ok": False, "error": "unreadable inbox snapshot: PermissionError (errno=13)"}
    for stream_txt in (outbuf.getvalue(), errbuf.getvalue()):
        assert synth_user not in stream_txt and priv_gate.ABS_HOME_PATH_RE.search(stream_txt) is None


def test_pass35_quoted_curl_cont_wrapped_hc_opts_stat_eacces_and_home_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    import contextlib, errno  # noqa: PLC0415
    import test_public_repo_privacy_gate as priv_gate  # noqa: PLC0415

    tid = "t" + "9q8z"
    q_cases = [
        ('curl "-u" \\\n  alice:P35_QU https://example.invalid', 'curl "-u" \\\n  <redacted> https://example.invalid', "P35_QU"),
        ('curl.exe "--user" ^\n  alice:P35_CARET https://example.invalid', 'curl.exe "--user" ^\n  <redacted> https://example.invalid', "P35_CARET"),
        ('curl "-su" alice:\\\nP35_QVAL https://example.invalid', 'curl "-su" <redacted> https://example.invalid', "P35_QVAL"),
    ]
    hc_cases = [
        f"hc read --lines\n60\n{tid}",
        f'hc read\n--lines\n60\n"{tid}"',
        f'hc read\n"--lines"\n"60"\n"{tid}"',
    ]
    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        for src, exp, leak in q_cases:
            got = fn(src)
            assert got == exp and leak not in got, (src, got)
        for hsrc in hc_cases:
            hgot = fn(hsrc)
            assert tid not in hgot and "<terminal>" in hgot and priv_gate.HC_LIVE_CMD_RE.search(hgot) is None, (hsrc, hgot)
        assert fn("Command ['curl', '--api-key', 'P35_ARGV', '--ok']") == "Command ['curl', '--api-key', '<redacted>', '--ok']"
        assert fn('git push "-u" \\\n  origin main') == 'git push "-u" \\\n  origin main'
        assert fn(f"hc read {tid}\nunrelated line") == "hc read <terminal>\nunrelated line"

    # End-to-end remote scan -> snapshot -> real dry-run reporter subprocess from synthetic HOME==CWD
    home_name = "Probe" + "HomeName"
    synth_home = tmp_path / home_name
    rem_logs = synth_home / ".gemini" / "antigravity-cli" / "log"
    rem_logs.mkdir(parents=True)
    (rem_logs / "cli-p35.log").write_text(
        'E1225 12:00:12.000001 10 statusline_runner.go:262] failed curl "-u" \\\n'
        '  alice:P35_REM_QU | curl.exe "--user" ^\n'
        '  alice:P35_REM_CARET | curl "-su" alice:\\\nP35_REM_QVAL\n'
        f'  hc read --lines\n60\n{tid}\n'
        f'  hc read\n--lines\n60\n"{tid}"\n',
        encoding="utf-8",
    )
    cp = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"],
        env=dict(os.environ, HOME=str(synth_home)), capture_output=True, text=True, timeout=15,
    )
    assert cp.returncode == 0, cp.stderr
    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(scanner.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, cp.stdout, ""))
    revs, rerr = scanner.scan_remote_cli_logs("peer-p35", 0.0)
    assert rerr is None and len(revs) == 1
    agg = scanner.aggregate_events(revs, anonymize=True)
    snap = collector.sanitize_snapshot({"machinesScanned": ["peer-p35"], "groups": agg}, anonymize=True)
    snap_txt = json.dumps(snap)
    for leak in ("P35_REM_QU", "P35_REM_CARET", "P35_REM_QVAL", tid):
        assert leak not in snap_txt
    assert priv_gate.HC_LIVE_CMD_RE.search(snap_txt) is None
    inbox = synth_home / "inbox_p35"
    inbox.mkdir()
    (inbox / "latest.json").write_text(snap_txt, encoding="utf-8")
    monkeypatch.setattr(collector, "inbox_dir", lambda: str(inbox))
    monkeypatch.setenv("HOME", str(synth_home))
    monkeypatch.setenv("USERPROFILE", str(synth_home))
    monkeypatch.chdir(synth_home)
    capfd.readouterr()
    assert collector._cmd_report(agg[0]["fingerprint"], dry_run=True) == 0
    rep_out = capfd.readouterr().out
    rep_doc = json.loads(rep_out)
    assert rep_doc["action"] == "dry_run"
    for leak in ("P35_REM_QU", "P35_REM_CARET", "P35_REM_QVAL", tid, home_name):
        assert leak not in rep_out
    assert "| CWD | `~` |" in rep_doc["body"]
    assert priv_gate.HC_LIVE_CMD_RE.search(rep_out) is None

    # Clean-input direct collect_host_context with HOME==CWD never leaks username
    ctx_home = issue_report_fmt.collect_host_context(cwd=str(synth_home), include_host=False)
    assert ctx_home["cwd"] == "~" and home_name not in json.dumps(ctx_home)

    # P1-3: os.stat() AND open() PermissionError on latest.json both fail closed (no collect_fleet, no submit)
    lat_path = str(inbox / "latest.json")
    real_stat = os.stat
    real_open = open
    def _deny_stat(p: object, *a: object, **kw: object) -> object:
        if str(p) == lat_path:
            raise PermissionError(errno.EACCES, "Permission denied", lat_path)
        return real_stat(p, *a, **kw)  # type: ignore[arg-type]
    def _deny_open(p: object, *a: object, **kw: object) -> object:
        if str(p) == lat_path:
            raise PermissionError(errno.EACCES, "Permission denied", lat_path)
        return real_open(p, *a, **kw)  # type: ignore[call-overload]
    collect_hits: List[object] = []
    report_hits: List[object] = []
    monkeypatch.setattr(os, "stat", _deny_stat)
    monkeypatch.setattr("builtins.open", _deny_open)
    monkeypatch.setattr(collector, "collect_fleet", lambda *a, **kw: (collect_hits.append(a), {"ok": True, "groups": []})[1])
    monkeypatch.setattr(collector.subprocess, "call", lambda *a, **kw: (report_hits.append(a), 0)[1])
    out_r, err_r = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_r), contextlib.redirect_stderr(err_r):
        rc_r = collector.main(["report", "--dry-run"])
    assert rc_r == 1 and collect_hits == [] and report_hits == []
    assert json.loads(out_r.getvalue()) == {"ok": False, "error": "unreadable inbox snapshot: PermissionError (errno=13)"}
    assert home_name not in out_r.getvalue() and home_name not in err_r.getvalue()
    out_s, err_s = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out_s), contextlib.redirect_stderr(err_s):
        rc_s = collector.main(["summary", "--json", "--no-cli-logs"])
    assert rc_s == 0 and "PermissionError (errno=13)" in err_s.getvalue() and home_name not in err_s.getvalue()


def test_pass36_leading_comma_quoted_curl_cont_and_install_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    cases = [
        ('curl "-u" ,alice:P36_L1\\\nP36_R1 https://example.invalid', 'curl "-u" <redacted> https://example.invalid', ("P36_L1", "P36_R1")),
        ('curl "-u",alice:P37_L1\\\nP37_R1 https://example.invalid', 'curl "-u"<redacted> https://example.invalid', ("P37_L1", "P37_R1")),
        ('curl.exe "--user" ,alice:P36_L2^\r\nP36_R2 https://example.invalid', 'curl.exe "--user" <redacted> https://example.invalid', ("P36_L2", "P36_R2")),
        ("Command ['curl', '--api-key' , 'P37_ARGV1', '--ok']", "Command ['curl', '--api-key' , '<redacted>', '--ok']", ("P37_ARGV1",)),
        ("Command ['curl', '-u' , 'alice:P37_ARGV2', '--ok']", "Command ['curl', '-u' , '<redacted>', '--ok']", ("P37_ARGV2",)),
    ]
    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        for src, exp, leaks in cases:
            got = fn(src)
            assert got == exp and all(lk not in got for lk in leaks), (src, got)
        assert fn("Command ['curl', '--api-key', 'P36_ARGV', '--ok']") == "Command ['curl', '--api-key', '<redacted>', '--ok']"

    rem_home = tmp_path / "rem_p36"
    rem_logs = rem_home / ".gemini" / "antigravity-cli" / "log"
    rem_logs.mkdir(parents=True)
    (rem_logs / "cli-p36.log").write_text(
        'E1225 12:00:13.000001 10 statusline_runner.go:262] failed curl "-u" ,alice:P36_RL1\\\n'
        'P36_RR1 | curl "-u",alice:P37_RL1\\\nP37_RR1 | curl.exe "--user" ,alice:P36_RL2^\r\nP36_RR2'
        " | Command ['curl', '--api-key' , 'P37_RARGV1', '-u' , 'alice:P37_RARGV2', '--ok'] https://example.invalid\n",
        encoding="utf-8",
    )
    cp = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"],
        env=dict(os.environ, HOME=str(rem_home)), capture_output=True, text=True, timeout=15,
    )
    assert cp.returncode == 0, cp.stderr
    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(scanner.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, cp.stdout, ""))
    revs, rerr = scanner.scan_remote_cli_logs("peer-p36", 0.0)
    assert rerr is None and len(revs) == 1
    agg = scanner.aggregate_events(revs, anonymize=True)
    snap = collector.sanitize_snapshot({"machinesScanned": ["peer-p36"], "groups": agg}, anonymize=True)
    inbox = tmp_path / "inbox_p36"
    inbox.mkdir()
    (inbox / "latest.json").write_text(json.dumps(snap), encoding="utf-8")
    monkeypatch.setattr(collector, "inbox_dir", lambda: str(inbox))
    capfd.readouterr()
    assert collector._cmd_report(agg[0]["fingerprint"], dry_run=True) == 0
    rep_out = capfd.readouterr().out
    assert json.loads(rep_out)["action"] == "dry_run"
    for lk in ("P36_RL1", "P36_RR1", "P37_RL1", "P37_RR1", "P36_RL2", "P36_RR2", "P37_RARGV1", "P37_RARGV2"):
        assert lk not in rep_out

    # logs report accepts `install` component events end-to-end
    log_p = tmp_path / "inst.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(log_p))
    pel.log_event("install", "copy_failed", "atomic_copy2 failed for plugins/omo-native")
    inst_evs = [{**e, "machine": "local", "source": "plugin-jsonl"} for e in pel.read_local_events(limit=10)]
    inst_agg = scanner.aggregate_events(inst_evs, anonymize=True)
    inst_snap = collector.sanitize_snapshot({"machinesScanned": ["local"], "groups": inst_agg}, anonymize=True)
    (inbox / "latest.json").write_text(json.dumps(inst_snap), encoding="utf-8")
    capfd.readouterr()
    assert collector._cmd_report(inst_agg[0]["fingerprint"], dry_run=True) == 0
    inst_doc = json.loads(capfd.readouterr().out)
    assert inst_doc["action"] == "dry_run" and "| Component | `install` |" in inst_doc["body"]


def test_pass38_multiline_argv_subshell_quoted_eq_and_bytes_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    bytes_exc = str(subprocess.CalledProcessError(22, [b"curl", b"--user", b"alice:P38_BYTES", b"https://example.invalid"]))
    cases = [
        ("Command ['curl', '--api-key'\n, 'P38_ARG', '--ok']", "Command ['curl', '--api-key'\n, '<redacted>', '--ok']", ("P38_ARG",)),
        ("Command ['curl', '-u'\r\n, 'alice:P38_USER', '--ok']", "Command ['curl', '-u'\r\n, '<redacted>', '--ok']", ("P38_USER",)),
        ('(curl "-u","alice:P38_L"\\\nP38_R https://example.invalid)', '(curl "-u",<redacted> https://example.invalid)', ("P38_L", "P38_R")),
        ('curl "--user"=alice:P38_LONG https://example.invalid', 'curl "--user"=<redacted> https://example.invalid', ("P38_LONG",)),
        ('curl "--api-key"=P38_QAK https://example.invalid', 'curl "--api-key"=<redacted> https://example.invalid', ("P38_QAK",)),
        ("Command [b'curl', b'--api-key', b'P38_BYTES2', b'--ok']", "Command [b'curl', b'--api-key', b'<redacted>', b'--ok']", ("P38_BYTES2",)),
    ]
    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        for src, exp, leaks in cases:
            got = fn(src)
            assert got == exp and all(lk not in got for lk in leaks), (src, got)
        b_out = fn(bytes_exc)
        assert "P38_BYTES" not in b_out and ('b"<redacted>"' in b_out or "b'<redacted>'" in b_out), b_out
        assert fn("Command [b'git', b'push', b'-u', b'origin', b'main']") == "Command [b'git', b'push', b'-u', b'origin', b'main']"

    # End-to-end remote scanner -> snapshot -> real dry-run issue reporter subprocess
    rem_home = tmp_path / "rem_p38"
    rem_logs = rem_home / ".gemini" / "antigravity-cli" / "log"
    rem_logs.mkdir(parents=True)
    (rem_logs / "cli-p38.log").write_text(
        "E1225 12:00:14.000001 10 statusline_runner.go:262] failed Command ['curl', '--api-key'\n, 'P38_RARG', '-u'\r\n, 'alice:P38_RUSER']\n"
        '  (curl "-u","alice:P38_RL"\\\nP38_RR https://example.invalid)\n'
        '  curl "--user"=alice:P38_RLONG\n'
        f"  {bytes_exc.replace('P38_BYTES', 'P38_RBYTES')}\n"
        "  [b'curl', b'--api-key', b'P38_RBYTES2']\n",
        encoding="utf-8",
    )
    cp = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"],
        env=dict(os.environ, HOME=str(rem_home)), capture_output=True, text=True, timeout=15,
    )
    assert cp.returncode == 0, cp.stderr
    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(scanner.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, cp.stdout, ""))
    revs, rerr = scanner.scan_remote_cli_logs("peer-p38", 0.0)
    assert rerr is None and len(revs) == 1
    agg = scanner.aggregate_events(revs, anonymize=True)
    snap = collector.sanitize_snapshot({"machinesScanned": ["peer-p38"], "groups": agg}, anonymize=True)
    inbox = tmp_path / "inbox_p38"
    inbox.mkdir()
    (inbox / "latest.json").write_text(json.dumps(snap), encoding="utf-8")
    monkeypatch.setattr(collector, "inbox_dir", lambda: str(inbox))
    capfd.readouterr()
    assert collector._cmd_report(agg[0]["fingerprint"], dry_run=True) == 0
    rep_out = capfd.readouterr().out
    assert json.loads(rep_out)["action"] == "dry_run"
    for lk in ("P38_RARG", "P38_RUSER", "P38_RL", "P38_RR", "P38_RLONG", "P38_RBYTES", "P38_RBYTES2"):
        assert lk not in rep_out


def test_pass39_quoted_subshell_and_bytes_argv_attached_spaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    b_user = str(subprocess.CalledProcessError(22, [b"curl", b"--user=alice:one space P39_BT", b"--ok"]))
    b_short = str(subprocess.CalledProcessError(22, [b"curl", b"-ualice:one space P39_BU", b"--ok"]))
    b_key = str(subprocess.CalledProcessError(22, [b"curl", b"--api-key=one space P39_BK", b"--ok"]))
    b_esc = str(subprocess.CalledProcessError(22, [b"curl", b"--user=alice:pass'\" P40_BYTES", b"--ok"]))
    s_esc = str(subprocess.CalledProcessError(22, ["curl", "-ualice:pass'\" P40_STR", "--ok"]))
    b_sep_esc = str(subprocess.CalledProcessError(22, [b"curl", b"--user", b"alice:pass'\" P40_SEP", b"--ok"]))
    b_tup_esc = str(subprocess.CalledProcessError(22, (b"curl", b"--user=alice:pass'\" P40_TUP", b"--ok")))
    sh_dq = str(subprocess.CalledProcessError(22, ["sh", "-c", 'curl "-ualice:""P41_CANARY" https://example.invalid']))
    sh_sq = str(subprocess.CalledProcessError(22, ["sh", "-c", "curl '-ualice:''P41_SQ' https://example.invalid"]))
    sh_cont = str(subprocess.CalledProcessError(22, ["sh", "-c", 'curl "-u" \\\n  "alice:P41_CONT" https://example.invalid']))
    sh_b_dq = str(subprocess.CalledProcessError(22, [b"sh", b"-c", b'curl "-ualice:""P41_BDQ" https://example.invalid']))
    cases = [
        ('("curl" "-u","alice:P39_L"\\\nP39_R https://example.invalid)', '("curl" "-u",<redacted> https://example.invalid)', ("P39_L", "P39_R")),
        ('("curl" "-u","alice:P39_CL"\\\r\nP39_CR https://example.invalid)', '("curl" "-u",<redacted> https://example.invalid)', ("P39_CL", "P39_CR")),
        ('curl "-ualice:""P40_ENTIRE" https://example.invalid', 'curl "-u<redacted>" https://example.invalid', ("P40_ENTIRE",)),
        ('curl "-ualice:"\\\nP40_CONT https://example.invalid', 'curl "-u<redacted>" https://example.invalid', ("P40_CONT",)),
        ("'curl \"-ualice:one space P40_Q1\" https://example.invalid'", "'curl \"-u<redacted>\" https://example.invalid'", ("P40_Q1",)),
        ("'curl \"-ualice:\"\"P40_Q2\" https://example.invalid'", "'curl \"-u<redacted>\" https://example.invalid'", ("P40_Q2",)),
        ('curl "-ualice:""P40_A" -d {"k":1} | curl "-ualice:"\\\nP40_B https://example.invalid', 'curl "-u<redacted>" -d {"k": 1} | curl "-u<redacted>" https://example.invalid', ("P40_A", "P40_B")),
        ('["curl", "--user=alice:one space P39_JU", "--ok"]', '["curl", "--user=<redacted>", "--ok"]', ("P39_JU",)),
        ('["curl", "--api-key=one space P39_JK", "--ok"]', '["curl", "--api-key=<redacted>", "--ok"]', ("P39_JK",)),
        ("('curl', '-u' , 'alice:P39_TUP', '--ok')", "('curl', '-u' , '<redacted>', '--ok')", ("P39_TUP",)),
    ]
    for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
        for src, exp, leaks in cases:
            got = fn(src)
            assert got == exp and all(lk not in got for lk in leaks), (src, got)
        for src, leak, marker in (
            (b_user, "P39_BT", "b'--user=<redacted>', b'--ok'"),
            (b_short, "P39_BU", "b'-u<redacted>', b'--ok'"),
            (b_key, "P39_BK", "b'--api-key=<redacted>', b'--ok'"),
            (b_esc, "P40_BYTES", "b'--user=<redacted>', b'--ok'"),
            (s_esc, "P40_STR", "'-u<redacted>', '--ok'"),
            (b_sep_esc, "P40_SEP", "b'<redacted>', b'--ok'"),
            (b_tup_esc, "P40_TUP", "b'--user=<redacted>', b'--ok'"),
            (sh_dq, "P41_CANARY", 'curl "-u<redacted>" https://example.invalid'),
            (sh_sq, "P41_SQ", "curl '-u<redacted>' https://example.invalid"),
            (sh_cont, "P41_CONT", '"<redacted>" https://example.invalid'),
            (sh_b_dq, "P41_BDQ", 'curl "-u<redacted>" https://example.invalid'),
        ):
            got = fn(src)
            assert leak not in got and marker in got and fn(got) == got, (src, got)
        assert fn("'curl --user=alice:P39_QS https://example.invalid'") == "'curl --user=<redacted> https://example.invalid'"
    # Linear O(n) quote-scan guard on repeated single-quoted shell backslash-endings
    sq_rep = "curl '-ualice:pass\\' https://example.invalid; "
    t0 = time.perf_counter(); r200 = pel.redact_text(sq_rep * 200); d200 = max(time.perf_counter() - t0, 1e-6)
    t0 = time.perf_counter(); r800 = pel.redact_text(sq_rep * 800); d800 = time.perf_counter() - t0
    assert "alice:pass" not in r200 and "alice:pass" not in r800 and d800 < max(d200 * 10.0, 0.25)

    # End-to-end remote scanner -> snapshot -> real dry-run issue reporter subprocess
    rem_home = tmp_path / "rem_p39"
    rem_logs = rem_home / ".gemini" / "antigravity-cli" / "log"
    rem_logs.mkdir(parents=True)
    (rem_logs / "cli-p39.log").write_text(
        'E1225 12:00:15.000001 10 statusline_runner.go:262] failed ("curl" "-u","alice:P39_RL"\\\nP39_RR https://example.invalid)\n'
        '  curl "-ualice:""P40_RENTIRE" https://example.invalid | curl "-ualice:"\\\nP40_RCONT https://example.invalid\n'
        f"  {b_user.replace('P39_BT', 'P39_RBT')}\n"
        f"  {b_short.replace('P39_BU', 'P39_RBU')}\n"
        f"  {b_key.replace('P39_BK', 'P39_RBK')}\n"
        f"  {b_esc.replace('P40_BYTES', 'P40_RBYTES')}\n"
        f"  {s_esc.replace('P40_STR', 'P40_RSTR')}\n"
        f"  {sh_dq.replace('P41_CANARY', 'P41_RCANARY')}\n"
        f"  {sh_cont.replace('P41_CONT', 'P41_RCONT')}\n",
        encoding="utf-8",
    )
    cp = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"],
        env=dict(os.environ, HOME=str(rem_home)), capture_output=True, text=True, timeout=15,
    )
    assert cp.returncode == 0, cp.stderr
    monkeypatch.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
    monkeypatch.setattr(scanner.subprocess, "run", lambda argv, **_kw: subprocess.CompletedProcess(argv, 0, cp.stdout, ""))
    revs, rerr = scanner.scan_remote_cli_logs("peer-p39", 0.0)
    assert rerr is None and len(revs) == 1
    agg = scanner.aggregate_events(revs, anonymize=True)
    snap = collector.sanitize_snapshot({"machinesScanned": ["peer-p39"], "groups": agg}, anonymize=True)
    inbox = tmp_path / "inbox_p39"
    inbox.mkdir()
    (inbox / "latest.json").write_text(json.dumps(snap), encoding="utf-8")
    monkeypatch.setattr(collector, "inbox_dir", lambda: str(inbox))
    capfd.readouterr()
    assert collector._cmd_report(agg[0]["fingerprint"], dry_run=True) == 0
    rep_out = capfd.readouterr().out
    assert json.loads(rep_out)["action"] == "dry_run"
    for lk in ("P39_RL", "P39_RR", "P39_RBT", "P39_RBU", "P39_RBK", "P40_RENTIRE", "P40_RCONT", "P40_RBYTES", "P40_RSTR", "P41_RCANARY", "P41_RCONT"):
        assert lk not in rep_out


def test_pass42_mixed_quote_shell_and_escaped_option_redaction_every_stage(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capfd: pytest.CaptureFixture[str]
) -> None:
    samples = [
        ("esc_opt", subprocess.CalledProcessError(22, ["sh", "-c", 'curl \'--user\' alice:"P42_OPT" https://example.invalid']), "P42_OPT"),
        ("adj_sq", subprocess.CalledProcessError(22, 'curl "-ualice:"\'P42_ADJ\' https://example.invalid'), "P42_ADJ"),
        ("adj_ws", subprocess.CalledProcessError(22, 'curl "-ualice:"\' P43_WS\' https://example.invalid'), "P43_WS"),
        ("sep_ws", subprocess.CalledProcessError(22, "curl -u alice:' P43_SEPWS' https://example.invalid"), "P43_SEPWS"),
        ("split_opt", subprocess.CalledProcessError(22, "curl --'user' alice:P43_SPLIT https://example.invalid"), "P43_SPLIT"),
        ("semi_pw", subprocess.CalledProcessError(22, "curl -u alice:';P44_SEMI' https://example.invalid"), "P44_SEMI"),
        ("eq_pw", subprocess.CalledProcessError(22, "curl -u alice:' P44_EQ=' https://example.invalid"), "P44_EQ"),
        ("suf_pw", subprocess.CalledProcessError(22, "curl -u alice:' P44_SUF'suffix https://example.invalid"), "P44_SUF"),
        ("att_semi", subprocess.CalledProcessError(22, 'curl "-ualice:"\';P44_ASEMI\' https://example.invalid'), "P44_ASEMI"),
        ("mid_opt", subprocess.CalledProcessError(22, "curl --us'er' alice:P44_MID https://example.invalid"), "P44_MID"),
        ("sh_mid", subprocess.CalledProcessError(22, ["sh", "-c", "curl --us'er' alice:';P44_SHMID='suffix https://example.invalid"]), "P44_SHMID"),
        ("posix_dq_nl", subprocess.CalledProcessError(22, 'curl --us"e\\\nr" alice:P45_POSIX https://example.invalid'), "P45_POSIX"),
        ("win_caret", subprocess.CalledProcessError(22, "curl.exe --us^er alice:P45_WIN1 https://example.invalid"), "P45_WIN1"),
        ("win_crlf", subprocess.CalledProcessError(22, "curl.exe --us^\r\ner alice:P45_WIN2 https://example.invalid"), "P45_WIN2"),
        ("nested_cpe", subprocess.CalledProcessError(22, 'curl --us\'er\' alice:\';P45_NESTED\' -d "Command \'foo" https://example.invalid'), "P45_NESTED"),
        ("raw_sh_c", subprocess.CalledProcessError(22, 'sh -c "curl --us\'er\' alice:P45_RAWSH https://example.invalid"'), "P45_RAWSH"),
        ("ps_bt_dq", subprocess.CalledProcessError(22, 'curl.exe -u "alice:one`" P46_PS=" https://example.invalid'), "P46_PS"),
        ("posix_caret", subprocess.CalledProcessError(22, "curl -u alice:one^\\ P46_CARET https://example.invalid"), "P46_CARET"),
        ("sh_c_json", subprocess.CalledProcessError(22, "sh -c \"curl -d '{}' --us'er' alice:P46_BODY https://example.invalid\""), "P46_BODY"),
        ("p47_caret_dq", subprocess.CalledProcessError(22, 'curl -u alice:one^" P47_SUFFIX" https://example.invalid'), "P47_SUFFIX"),
        ("p47_ps_bs_bt", subprocess.CalledProcessError(22, r'curl.exe -u "alice:one\`" P47_PS" https://example.invalid'), "P47_PS"),
        ("p47_split_json", subprocess.CalledProcessError(22, "curl --us'er' 'alice:one [123] P47_JSON' https://example.invalid"), "P47_JSON"),
        ("p47_cont_json", subprocess.CalledProcessError(22, "curl --us\\\ner 'alice:one [123] P47_CONT' https://example.invalid"), "P47_CONT"),
        ("p47_sh_c_json", subprocess.CalledProcessError(22, '''sh -c "curl --us'er' 'alice:one [123] P47_SHJ' https://example.invalid"'''), "P47_SHJ"),
        ("esc_eq", subprocess.CalledProcessError(22, ["sh", "-c", 'curl \'--user\'=alice:P42_EQ https://example.invalid -H "Accept: application/json"']), "P42_EQ"),
        ("esc_sp", subprocess.CalledProcessError(22, ["sh", "-c", 'curl -u \'alice:one space P42_ESP\' https://example.invalid -H "Accept: application/json"']), "P42_ESP"),
        ("str_sp", subprocess.CalledProcessError(22, "curl '-ualice:one space P42_SSP' https://example.invalid"), "P42_SSP"),
    ]
    lp = tmp_path / "p42.jsonl"
    real_run = subprocess.run
    seen_markers = []
    for idx, (tag, cpe, canary) in enumerate(samples):
        raw = str(cpe)
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            got = fn(raw)
            assert canary not in got and fn(got) == got, (tag, got)
        pel.log_event("statusline", f"p42_{tag}", raw, exc=cpe, log_path=str(lp))
        rec = json.loads(lp.read_text(encoding="utf-8").splitlines()[-1])
        assert canary not in rec["message"] and canary not in rec.get("traceback", ""), (tag, rec)

        marker = f"fixmark_{tag}_{idx}"
        rem_home = tmp_path / f"rem_p42_{idx}"
        rem_logs = rem_home / ".gemini" / "antigravity-cli" / "log"
        rem_logs.mkdir(parents=True)
        (rem_logs / f"cli-p42-{idx}.log").write_text(
            f"E1225 12:00:{idx:02d}.000001 10 statusline_runner.go:262] failed {marker} {raw}\n",
            encoding="utf-8",
        )
        seen_markers.append(marker)
        transport_outs: List[str] = []

        def _transport_stub(argv: List[str], _home: Path = rem_home, _outs: List[str] = transport_outs, **_kw: object) -> subprocess.CompletedProcess[str]:
            ci = argv.index("-c")
            payload, tail = argv[ci + 1], argv[ci + 2:]
            assert "lzma.decompress" in payload and len(payload.encode("utf-16-le")) // 2 < 32767
            res = real_run(
                [sys.executable, "-X", "utf8", "-c", payload, *tail],
                env=dict(os.environ, HOME=str(_home)), capture_output=True, text=True, timeout=15,
            )
            _outs.append(res.stdout)
            return res

        with monkeypatch.context() as mp:
            mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
            mp.setattr(scanner.subprocess, "run", _transport_stub)
            revs, rerr = scanner.scan_remote_cli_logs(f"peer-p42-{idx}", 0.0)
        assert len(transport_outs) == 1 and marker in transport_outs[0] and canary not in transport_outs[0]
        assert rerr is None and len(revs) == 1 and marker in revs[0]["message"] and canary not in json.dumps(revs)
        agg = scanner.aggregate_events(revs, anonymize=True)
        assert len(agg) == 1 and marker in json.dumps(agg) and canary not in json.dumps(agg)
        snap = collector.sanitize_snapshot({"machinesScanned": [f"peer-p42-{idx}"], "groups": agg}, anonymize=True)
        assert marker in json.dumps(snap) and canary not in json.dumps(snap)
        inbox = tmp_path / f"inbox_p42_{idx}"
        inbox.mkdir()
        (inbox / "latest.json").write_text(json.dumps(snap), encoding="utf-8")
        with monkeypatch.context() as mp:
            mp.setattr(collector, "inbox_dir", lambda _i=inbox: str(_i))
            capfd.readouterr()
            assert collector._cmd_report(agg[0]["fingerprint"], dry_run=True) == 0
        rep = json.loads(capfd.readouterr().out)
        assert rep["action"] == "dry_run" and marker in rep.get("body", "") and canary not in rep.get("title", "") and canary not in rep.get("body", "")
        if tag in ("p52_posix_curly", "p52_wrapped_curly", "p52_env_smart", "p52_hdr_smart", "p52_hdr_ck_ak", "p53_hdr_dbl_smart", "p53_hdr_nl_smart", "p53_hdr_mix_close", "p53_hdr_concat", "p54_dbl_nl", "p54_dbl_flag", "p54_mix_q_url", "p55_posix_sp", "p55_posix_nl", "p55_mix_dbl_flag", "p55_lead_dbl", "p56_posix_u_adj", "p56_posix_h_redir", "p56_ps_data_sp", "p57_h_space_x", "p57_u_space_x", "p57_u_redir_out", "p57_u_redir_in", "p58_h_data_hi", "p58_u_data_hi", "p58_sh_data_hi", "p59_u_sq_dq", "p59_h_sq_dq", "p60_u_sq_pipe", "p60_h_sq_pipe", "p60_u_sq_semi", "p60_h_sq_semi", "p61_u_sq_nl", "p61_h_sq_nl", "p62_u_comment", "p62_h_comment"): assert "https://example.invalid" in rep.get("body", ""), (tag, rep)
        if tag == "p52_tid_smart": assert ("t" + "9f3") not in rep.get("body", "") and ("t" + "9f4") not in rep.get("body", "") and "<terminal>" in rep.get("body", ""), (tag, rep)
        if tag == "p53_hc_smart_head": assert ("t" + "9f3") not in rep.get("body", "") and "<terminal>" in rep.get("body", ""), (tag, rep)
    assert len(set(seen_markers)) == len(samples)
    # Pass 46 P1-4 + Pass 48/49 raw diagnostic reproducers: JSON-wrapped CPE, caret suffix/continuation/opposite-quote, bracketed PS multiline, quoted exec commands & 8192-char scanner truncation
    for tag, wrapped, canary in (
        ("json_wrap_cpe", json.dumps({"msg": str(subprocess.CalledProcessError(22, 'sh -c "curl --us\'er\' alice:P46_WRAP https://example.invalid"'))}), "P46_WRAP"),
        ("json_deep_fc", json.dumps({"a": {"b": {"c": {"d": {"e": str(subprocess.CalledProcessError(22, 'sh -c "curl --us\'er\' alice:P46_FC https://example.invalid"'))}}}}}), "P46_FC"),
        ("p48_caret_tail", 'curl -u alice:one^" P48_CARET "tail -H "Accept: application/json" https://example.invalid', "P48_CARET"),
        ("p48_caret_cont", 'curl -u alice:one^" P48_CONT\\\nNEXT" https://example.invalid', "P48_CONT"),
        ("p48_bracket_ps", r'[cmd: curl.exe -u "alice:one\`" P48_PS" https://example.invalid]', "P48_PS"),
        ("p48_exec_json", '''exec: "curl --us'er' 'alice:one [123] P48_JSON' https://example.invalid"''', "P48_JSON"),
        ("p48_exec_plain", '''exec: "curl --us'er' alice:P48_PLAIN https://example.invalid"''', "P48_PLAIN"),
        ("p49_caret_sq", '''curl -u alice:one^" P49_DATA "tail -d 'width=5"' https://example.invalid''', "P49_DATA"),
        ("p49_ps_cont", '[cmd: curl.exe -u "alice:one`" P49_PS`\nNEXT" https://example.invalid]', "P49_PS"),
        ("p49_q_exe", '''exec: "'/usr/bin/curl' --us'er' alice:P49_EXE https://example.invalid"''', "P49_EXE"),
        ("p49_assign_rel", '''exec: "FOO=1 ./my-cli --pass'word' P49_FLAG"''', "P49_FLAG"),
        ("p49_trunc_cmd", 'exec: "curl --us\'er\' alice:P49_CUT https://example.invalid/' + ('x' * 8400) + '"', "P49_CUT"),
        ("p49_trunc_ps", '[cmd: curl.exe -u "alice:one`" P49_PS_CUT ' + ('x' * 8400) + '"]', "P49_PS_CUT"),
        ("p50_caret_adj", '''curl -u alice:one^" P50_DATA "tail -d width=5'in"' https://example.invalid''', "P50_DATA"),
        ("p50_ps_bare_nl", '[cmd: curl.exe -u "alice:one`" P50_PS\nNEXT" https://example.invalid]', "P50_PS"),
        ("p50_ps_trunc_flag", '[cmd: curl.exe -u "alice:one`" -P50_CUT ' + ('x' * 8400) + '"]', "P50_CUT"),
        ("p50_under_curl", '''exec: "_DEBUG=1 curl --us'er' alice:P50_CURL https://example.invalid"''', "P50_CURL"),
        ("p50_under_mycli", '''exec: "_JAVA_OPTIONS=-Xmx1g ./my-cli --pass'word' P50_ENV"''', "P50_ENV"),
        ("p50_space_exe", '''exec: "'/opt/My Tools/my cli' --pass'word' P50_EXE"''', "P50_EXE"),
        ("p51_assign_list", '''exec: "A=1; curl --us'er' alice:GATE51_LIST https://example.invalid"''', "GATE51_LIST"),
        ("p51_smart_dq", 'curl.exe -u \u201calice:one GATE51_SMART\u201d https://example.invalid', "GATE51_SMART"),
        ("p52_posix_curly", "curl -u 'alice:don\u2019t GATE52_SQ' https://example.invalid", "GATE52_SQ"),
        ("p52_wrapped_curly", '''exec: "A=1; curl --us'er' 'alice:don\u2019t GATE52_WSQ' https://example.invalid"''', "GATE52_WSQ"),
        ("p52_env_smart", '$env:API_KEY=\u201cone GATE52_KV\u201d; curl.exe https://example.invalid', "GATE52_KV"),
        ("p52_tid_smart", f'terminal_id=\u201c{"t" + "9f2"}\u201d address=\u201cpeer/{"t" + "9f3"}\u201d session_id=\u2018{"t" + "9f4"}\u2019 https://example.invalid', "t" + "9f2"),
        ("p52_hdr_smart", 'curl.exe -H \u201cAuthorization: Bearer GATE52_HDR\u201d https://example.invalid', "GATE52_HDR"),
        ("p52_hdr_ck_ak", 'curl.exe -H \u201cCookie: sid=GATE52_CK\u201d -H \u201cX-Api-Key: GATE52_AK\u201d https://example.invalid', "GATE52_CK"),
        ("p53_hdr_dbl_smart", 'curl.exe -H \u201cX-Api-Key: one\u201d\u201d GATE53_DBL\u201d https://example.invalid', "GATE53_DBL"),
        ("p53_hdr_nl_smart", 'curl.exe -H \u201cX-Api-Key: one\nGATE53_NL\u201d https://example.invalid', "GATE53_NL"),
        ("p53_hc_smart_head", f'& \u201chc.exe\u201d send \u201c{"t" + "9f2"}\u201d "hi"; hc.exe \u201csend\u201d \u201c{"t" + "9f3"}\u201d "ok"', "t" + "9f2"),
        ("p53_hdr_mix_close", 'curl.exe -H "Authorization: Bearer GATE53_MIX\u201d https://example.invalid', "GATE53_MIX"),
        ("p53_hdr_concat", 'curl -H "Authorization: Bearer "GATE53_CAT https://example.invalid', "GATE53_CAT"),
        ("p54_dbl_nl", 'curl.exe -H \u201cX-Api-Key: one\u201d\u201d\nGATE54_NL\u201d https://example.invalid', "GATE54_NL"),
        ("p54_dbl_flag", 'curl.exe -H \u201cX-Api-Key: one\u201d\u201d --fake GATE54_FL\u201d https://example.invalid', "GATE54_FL"),
        ("p54_mix_q_url", 'curl.exe -H "Authorization: Bearer GATE54_MU\u201d "https://example.invalid"', "GATE54_MU"),
        ("p55_posix_sp", 'curl -u "alice:abc\u201d GATE55_SP " https://example.invalid', "GATE55_SP"),
        ("p55_posix_nl", 'curl -u "alice:abc\u201d\nGATE55_NL" https://example.invalid', "GATE55_NL"),
        ("p55_mix_dbl_flag", 'curl.exe -H "X-Api-Key: one"" --fake GATE55_MD\u201d https://example.invalid', "GATE55_MD"),
        ("p55_lead_dbl", 'curl.exe -H "X-Api-Key: \u201d\u201d GATE55_LD\u201d https://example.invalid', "GATE55_LD"),
        ("p55_trunc_dbl_hdr", 'curl.exe -H \u201cX-Api-Key: one\u201d\u201d --fake GATE55_TR ' + ('x' * 8400) + '\u201d', "GATE55_TR"),
        ("p56_posix_u_adj", 'curl -u "alice:abc\u201d GATE56_UA"x https://example.invalid', "GATE56_UA"),
        ("p56_posix_h_redir", 'curl -H "X-Api-Key: abc\u201d GATE56_HR">out.txt https://example.invalid', "GATE56_HR"),
        ("p56_ps_data_sp", 'curl.exe -H "X-Api-Key: GATE56_DS\u201d --data " body " https://example.invalid', "GATE56_DS"),
        ("p56_clip_u_smart", 'curl -u "alice:abc\u201d GATE56_CU ' + ('x' * 8400) + '"', "GATE56_CU"),
        ("p56_clip_h_smart", 'curl -H "X-Api-Key: abc\u201d GATE56_CH ' + ('x' * 8400) + '"', "GATE56_CH"),
        ("p57_h_space_x", 'curl -H "X-Api-Key: abc\u201d GATE57_HX "x https://example.invalid', "GATE57_HX"),
        ("p57_u_space_x", 'curl -u "alice:abc\u201d GATE57_UX "x https://example.invalid', "GATE57_UX"),
        ("p57_clip_h_sx", 'curl -H "X-Api-Key: abc\u201d GATE57_CX "x ' + ('y' * 8400), "GATE57_CX"),
        ("p57_u_redir_out", 'curl -u "alice:abc\u201d GATE57_RO">out.txt https://example.invalid', "GATE57_RO"),
        ("p57_u_redir_in", 'curl -u "alice:abc\u201d GATE57_RI"<in.txt https://example.invalid', "GATE57_RI"),
        ("p58_h_data_hi", 'curl -H "X-Api-Key: abc\u201d GATE58_HD "x --data " hi" https://example.invalid', "GATE58_HD"),
        ("p58_u_data_hi", 'curl -u "alice:abc\u201d GATE58_UD "x --data " hi" https://example.invalid', "GATE58_UD"),
        ("p58_sh_data_hi", "curl --us'er' \"alice:abc\u201d GATE58_SD \"x --data \" hi\" https://example.invalid", "GATE58_SD"),
        ("p58_clip_u_dh", 'curl -u "alice:abc\u201d GATE58_CD "x --data " hi" ' + ('y' * 8400), "GATE58_CD"),
        ("p58_u_pipe", 'curl -u "alice:abc\u201d GATE58_PI"|cat', "GATE58_PI"),
        ("p58_u_and", 'curl -u "alice:abc\u201d GATE58_AN"&&echo done', "GATE58_AN"),
        ("p59_u_sq_dq", 'curl -u "alice:abc\u201d GATE59_U " --data \'body" text\' https://example.invalid', "GATE59_U"),
        ("p59_h_sq_dq", 'curl -H "X-Api-Key: abc\u201d GATE59_H  " --data \'body" text\' https://example.invalid', "GATE59_H"),
        ("p60_u_sq_pipe", 'curl -u "alice:abc\u201d -d GATE60_UP " --data \'body" | text\' https://example.invalid', "GATE60_UP"),
        ("p60_h_sq_pipe", 'curl -H "X-Api-Key: abc\u201d -d GATE60_HP " --data \'body" | text\' https://example.invalid', "GATE60_HP"),
        ("p60_u_sq_semi", 'curl -u "alice:abc\u201d -d GATE60_US " --data \'body" ; text\' https://example.invalid', "GATE60_US"),
        ("p60_h_sq_semi", 'curl -H "X-Api-Key: abc\u201d -d GATE60_HS " --data \'body" ; text\' https://example.invalid', "GATE60_HS"),
        ("p61_u_sq_nl", 'curl -u "alice:abc\u201d -d GATE61_UN " --data \'body" | text\nmore\' https://example.invalid', "GATE61_UN"),
        ("p61_h_sq_nl", 'curl -H "X-Api-Key: abc\u201d -d GATE61_HN " --data \'body" | text\nmore\' https://example.invalid', "GATE61_HN"),
        ("p61_u_sq_long", 'curl -u "alice:abc\u201d -d GATE61_UL " --data \'body" | ' + ('x' * 4300) + '\' https://example.invalid', "GATE61_UL"),
        ("p62_u_comment", 'curl -u "alice:abc\u201d -d GATE62_UC " https://example.invalid # note: "', "GATE62_UC"),
        ("p62_h_comment", 'curl -H "X-Api-Key: abc\u201d -d GATE62_HC " https://example.invalid # note: "', "GATE62_HC"),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            got = fn(wrapped)
            assert canary not in got and fn(got) == got, (tag, got)
            if tag in ("p55_trunc_dbl_hdr", "p56_clip_u_smart", "p56_clip_h_smart", "p57_clip_h_sx", "p58_clip_u_dh"): assert canary not in pel.redact_text(wrapped[:8192], truncated=True), (tag, "trunc")
            if tag in ("p48_caret_cont", "p49_ps_cont", "p50_ps_bare_nl"): assert "NEXT" not in got, (tag, got)
            if tag in ("p51_assign_list", "p51_smart_dq", "p52_posix_curly", "p52_wrapped_curly", "p52_env_smart", "p52_tid_smart", "p52_hdr_smart", "p52_hdr_ck_ak", "p53_hdr_dbl_smart", "p53_hdr_nl_smart", "p53_hdr_mix_close", "p53_hdr_concat", "p54_dbl_nl", "p54_dbl_flag", "p54_mix_q_url", "p55_posix_sp", "p55_posix_nl", "p55_mix_dbl_flag", "p55_lead_dbl", "p56_posix_u_adj", "p56_posix_h_redir", "p56_ps_data_sp", "p57_h_space_x", "p57_u_space_x", "p57_u_redir_out", "p57_u_redir_in", "p58_h_data_hi", "p58_u_data_hi", "p58_sh_data_hi", "p59_u_sq_dq", "p59_h_sq_dq", "p60_u_sq_pipe", "p60_h_sq_pipe", "p60_u_sq_semi", "p60_h_sq_semi", "p61_u_sq_nl", "p61_h_sq_nl", "p61_u_sq_long", "p62_u_comment", "p62_h_comment"): assert "https://example.invalid" in got, (tag, got)
            if tag == "p58_u_pipe": assert got.endswith("|cat"), (tag, got)
            if tag == "p58_u_and": assert got.endswith("&&echo done"), (tag, got)
            if tag == "p52_tid_smart": assert ("t" + "9f3") not in got and ("t" + "9f4") not in got and "<terminal>" in got, (tag, got)
            if tag == "p53_hc_smart_head": assert ("t" + "9f3") not in got and "<terminal>" in got, (tag, got)
            if tag == "p52_hdr_smart": assert "\u201cAuthorization: <redacted>\u201d" in got, (tag, got)
            if tag == "p52_hdr_ck_ak": assert "GATE52_AK" not in got and "\u201cCookie: <redacted>\u201d" in got and "\u201cX-Api-Key: <redacted>\u201d" in got, (tag, got)
            if tag in ("p53_hdr_dbl_smart", "p53_hdr_nl_smart", "p54_dbl_nl", "p54_dbl_flag"): assert "\u201cX-Api-Key: <redacted>\u201d" in got, (tag, got)
            if tag in ("p55_mix_dbl_flag", "p55_lead_dbl"): assert '"X-Api-Key: <redacted>\u201d' in got, (tag, got)
            if tag == "p56_posix_h_redir": assert '"X-Api-Key: <redacted>">out.txt' in got, (tag, got)
            if tag == "p57_u_redir_out": assert '"<redacted>">out.txt' in got, (tag, got)
            if tag == "p57_u_redir_in": assert '"<redacted>"<in.txt' in got, (tag, got)
            if tag == "p56_ps_data_sp": assert '"X-Api-Key: <redacted>\u201d --data " body "' in got, (tag, got)
            if tag in ("p53_hdr_mix_close", "p54_mix_q_url"): assert '"Authorization: <redacted>\u201d' in got, (tag, got)
            if tag == "p54_mix_q_url": assert '"https://example.invalid"' in got, (tag, got)
            if tag == "p53_hdr_concat": assert '"Authorization: <redacted>"' in got, (tag, got)
        assert pel.log_event("statusline", f"raw_{tag}", wrapped, log_path=str(lp)) is True
        lrec = json.loads(lp.read_text(encoding="utf-8").splitlines()[-1])
        assert canary not in lrec["message"], (tag, lrec)
        if tag in ("p48_caret_cont", "p49_ps_cont", "p50_ps_bare_nl"): assert "NEXT" not in lrec["message"], (tag, lrec)
        marker = f"fixmark_{tag}"
        rem_home = tmp_path / f"rem_{tag}"
        rem_logs = rem_home / ".gemini" / "antigravity-cli" / "log"
        rem_logs.mkdir(parents=True)
        (rem_logs / f"cli-{tag}.log").write_text(f"E1225 12:00:59.000001 10 statusline_runner.go:262] failed {marker} {wrapped}\n", encoding="utf-8")
        t_outs: List[str] = []

        def _stub_w(argv: List[str], _h: Path = rem_home, _o: List[str] = t_outs, **_kw: object) -> subprocess.CompletedProcess[str]:
            ci = argv.index("-c")
            res = real_run([sys.executable, "-X", "utf8", "-c", argv[ci + 1], *argv[ci + 2:]], env=dict(os.environ, HOME=str(_h)), capture_output=True, text=True, timeout=15)
            _o.append(res.stdout)
            return res

        with monkeypatch.context() as mp:
            mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
            mp.setattr(scanner.subprocess, "run", _stub_w)
            revs, rerr = scanner.scan_remote_cli_logs(f"peer-{tag}", 0.0)
        assert rerr is None and len(revs) == 1 and marker in t_outs[0] and canary not in t_outs[0] and canary not in json.dumps(revs)
        agg = scanner.aggregate_events(revs, anonymize=True)
        snap = collector.sanitize_snapshot({"machinesScanned": [f"peer-{tag}"], "groups": agg}, anonymize=True)
        inbox = tmp_path / f"inbox_{tag}"
        inbox.mkdir()
        (inbox / "latest.json").write_text(json.dumps(snap), encoding="utf-8")
        with monkeypatch.context() as mp:
            mp.setattr(collector, "inbox_dir", lambda _i=inbox: str(_i))
            capfd.readouterr()
            assert collector._cmd_report(agg[0]["fingerprint"], dry_run=True) == 0
        rep = json.loads(capfd.readouterr().out)
        assert rep["action"] == "dry_run" and marker in rep.get("body", "") and canary not in rep.get("title", "") and canary not in rep.get("body", "")
        if tag in ("p52_posix_curly", "p52_wrapped_curly", "p52_env_smart", "p52_hdr_smart", "p52_hdr_ck_ak", "p53_hdr_dbl_smart", "p53_hdr_nl_smart", "p53_hdr_mix_close", "p53_hdr_concat", "p54_dbl_nl", "p54_dbl_flag", "p54_mix_q_url", "p55_posix_sp", "p55_posix_nl", "p55_mix_dbl_flag", "p55_lead_dbl", "p56_posix_u_adj", "p56_posix_h_redir", "p56_ps_data_sp", "p57_h_space_x", "p57_u_space_x", "p57_u_redir_out", "p57_u_redir_in", "p58_h_data_hi", "p58_u_data_hi", "p58_sh_data_hi", "p59_u_sq_dq", "p59_h_sq_dq", "p60_u_sq_pipe", "p60_h_sq_pipe", "p60_u_sq_semi", "p60_h_sq_semi", "p61_u_sq_nl", "p61_h_sq_nl", "p62_u_comment", "p62_h_comment"): assert "https://example.invalid" in rep.get("body", ""), (tag, rep)
        if tag == "p52_tid_smart": assert ("t" + "9f3") not in rep.get("body", "") and ("t" + "9f4") not in rep.get("body", "") and "<terminal>" in rep.get("body", ""), (tag, rep)
        if tag == "p53_hc_smart_head": assert ("t" + "9f3") not in rep.get("body", "") and "<terminal>" in rep.get("body", ""), (tag, rep)
    # Pass 47 P1-4: trailing caret/backtick/backslash must never raise IndexError in logging or compressed remote scanner
    for trail_tag, trail_msg, trail_forbid, trail_keep in (
        ("t_caret_u", "curl -u alice:P47_TRAIL^", "P47_TRAIL", "<redacted>"),
        ("t_bt_u", "curl -u alice:P47_TRAILBT`", "P47_TRAILBT", "<redacted>"),
        ("t_caret_help", "curl --help ^", "", "curl --help ^"),
        ("t_bt_help", "curl --help `", "", "curl --help `"),
        ("t_posix_bs_bt", r'curl -u "alice:P47_POSIXBT\`" -H "Accept: application/json"', "P47_POSIXBT", "Accept: application/json"),
    ):
        assert pel.log_event("statusline", trail_tag, trail_msg, log_path=str(lp)) is True
        trec = json.loads(lp.read_text(encoding="utf-8").splitlines()[-1])
        if trail_forbid: assert trail_forbid not in trec["message"], (trail_tag, trec)
        assert trail_keep in trec["message"], (trail_tag, trec)
    rem_tr = tmp_path / "rem_p47_trail"
    (rem_tr / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    (rem_tr / ".gemini" / "antigravity-cli" / "log" / "cli-trail.log").write_text(
        "E1225 12:01:01.000001 10 statusline_runner.go:262] failed fixmark_trail_1 curl -u alice:P47_RTRAIL^\n"
        "E1225 12:01:02.000001 10 statusline_runner.go:262] failed fixmark_trail_2 curl --help ^\n",
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "stub-hc")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: real_run(
            [sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]],
            env=dict(os.environ, HOME=str(rem_tr)), capture_output=True, text=True, timeout=15,
        ))
        trevs, terr = scanner.scan_remote_cli_logs("peer-p47-trail", 0.0)
    assert terr is None and len(trevs) == 2 and "P47_RTRAIL" not in json.dumps(trevs) and "fixmark_trail_2" in json.dumps(trevs)
    # Pass 45 P2 + Pass 49 P2-1 + Pass 51/52 P2: deterministic scan-work + O(n) scaling guards
    import log_redactor_core as lrc
    orig_q_end = lrc._q_end
    for s_lo, s_hi in (
        (("x'a'x" * 1000) + " --help", ("x'a'x" * 4000) + " --help"),
        ('[debug] exec: "curl --help"\n' * 256, '[debug] exec: "curl --help"\n' * 1024),
        ('curl.exe -u alice:one`"x https://example.invalid\n' * 128, 'curl.exe -u alice:one`"x https://example.invalid\n' * 512),
        ('curl.exe -u alice:one^"x https://example.invalid\n' * 128, 'curl.exe -u alice:one^"x https://example.invalid\n' * 512),
        ('curl.exe -u alice:one`"x`"y https://example.invalid\n' * 128, 'curl.exe -u alice:one`"x`"y https://example.invalid\n' * 512),
        ('curl.exe -u alice:one`\u201dx`\u201dy https://example.invalid\n' * 128, 'curl.exe -u alice:one`\u201dx`\u201dy https://example.invalid\n' * 512),
    ):
        spans: List[int] = []
        times: List[float] = []
        for sample in (s_lo, s_hi):
            work = [0]
            def _counted(s: str, j: int, n: int, q: str, nl_stop: bool = False, py_esc: bool = False, ps_esc: bool = False, trunc: bool = False, _w: List[int] = work) -> Tuple[int, bool]:
                res = orig_q_end(s, j, n, q, nl_stop, py_esc, ps_esc, trunc)
                _w[0] += max(0, res[0] - j)
                return res
            with monkeypatch.context() as mp:
                mp.setattr(lrc, "_q_end", _counted)
                t0 = time.perf_counter(); pel.redact_text(sample); times.append(max(time.perf_counter() - t0, 1e-6))
            spans.append(work[0])
        assert spans[1] <= max(spans[0] * 5.5, 4096) and times[1] < max(times[0] * 10.0, 0.25), (spans, times)
    # Pass 55 P1-3: remote metadata validation & explicit sanitized schema across collect_fleet + sanitize_snapshot
    p55_uid = "-".join(("11223344", "5566", "4777", "8899", "aabbccddeeff"))
    p55_peer = "LAB-PEER55"
    p55_raw = (json.dumps({"ts": time.time(), "os": p55_peer, "level": p55_peer, "iso": p55_peer, "fingerprint": p55_uid, "component": "hook:omo", "event": "err", "message": "boom", "extra_meta": p55_peer}) + "\n").encode("utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector.transport, "list_machines", lambda: [{"name": p55_peer, "state": "connected"}])
        mp.setattr(collector.transport, "remote_read_checked", lambda _m, rel: ("ok", p55_raw) if rel.endswith(".jsonl") else ("missing", b""))
        mp.setattr(collector, "inbox_dir", lambda: None)
        p55_snap = collector.collect_fleet(hours=48.0, machine_filter=p55_peer, include_cli_logs=False, anonymize=True)
    p55_dump = json.dumps(p55_snap)
    assert p55_peer not in p55_dump and p55_uid not in p55_dump and len(p55_snap["groups"]) == 1
    p55_g = p55_snap["groups"][0]
    assert p55_g["oses"] == ["unknown"] and p55_g["level"] == "error" and len(p55_g["fingerprint"]) == 16 and p55_g["latestIso"].endswith("Z") and "extra_meta" not in p55_g
    p55_saved = collector.sanitize_snapshot({"machinesScanned": [p55_peer], "extra_top": p55_peer, "groups": [{"oses": [p55_peer], "level": p55_peer, "latestIso": p55_peer, "fingerprint": p55_uid, "latestTs": time.time(), "machines": [p55_peer], "sources": ["plugin-jsonl"], "component": "hook", "event": "e", "count": 1, "sampleMessage": "ok", "evil": p55_peer}]}, anonymize=True)
    assert p55_peer not in json.dumps(p55_saved) and p55_uid not in json.dumps(p55_saved) and "evil" not in p55_saved["groups"][0] and "extra_top" not in p55_saved
    # Pass 56 P1-3 & P2-4: nested watermark UUID scrubbing, untrusted source override, short peer name, NaN/non-list saved groups
    p56_inbox = tmp_path / "p56_inbox"
    p56_inbox.mkdir()
    (p56_inbox / "latest.json").write_text(json.dumps({
        "ok": True, "collectedAt": float("nan"), "totalEvents": float("nan"), "machinesScanned": ["qz", "local"],
        "localWatermarkCounts": {p55_uid: 2, "deadbeef12345678": 1},
        "localWatermarks": {"cli": {"latestTs": time.time(), "counts": {p55_uid: 1, "abcdef0123456789": 1}}, "badfam": {"counts": {p55_uid: 1}}},
        "groups": [
            {"fingerprint": p55_uid, "component": "hook", "event": "e", "count": float("nan"), "oses": 17, "machines": ["qz"], "sources": 17, "latestTs": time.time(), "sampleMessage": "connection to qz failed"},
            {"fingerprint": "abcdef0123456789", "component": "hook", "event": "e2", "count": 2, "oses": ["windows"], "machines": ["qz"], "sources": ["SYNTHETIC-USERNAME", "cli-log:qz.log"], "latestTs": time.time(), "sampleMessage": "ok"},
        ],
    }, allow_nan=True), encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(p56_inbox))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "p56_empty.jsonl"))
        capfd.readouterr()
        assert collector.main(["summary", "--json", "--no-cli-logs"]) == 0
    p56_out = capfd.readouterr().out
    p56_doc = json.loads(p56_out)
    assert p55_uid not in p56_out and "SYNTHETIC-USERNAME" not in p56_out and "connection to qz failed" not in p56_out and "badfam" not in p56_out
    assert p56_doc["localWatermarkCounts"] == {"deadbeef12345678": 1} and p56_doc["localWatermarks"]["cli"]["counts"] == {"abcdef0123456789": 1}
    assert len(p56_doc["groups"]) == 2 and p56_doc["groups"][0]["count"] == 0 and p56_doc["groups"][0]["sources"] == [] and p56_doc["groups"][1]["sources"][0] == "plugin-jsonl"
    p56_parsed = collector._parse_jsonl_bytes((json.dumps({"ts": time.time(), "source": "SYNTHETIC-USERNAME", "message": "connection to qz failed"}) + "\n").encode("utf-8"), "qz", 0.0)
    assert p56_parsed[0]["source"] == "plugin-jsonl" and "SYNTHETIC-USERNAME" not in json.dumps(scanner.aggregate_events(p56_parsed, anonymize=True)) and "qz" not in json.dumps(scanner.aggregate_events(p56_parsed, anonymize=True))
    # Pass 57 P1-2, P2-3, P2-4, P2-6: fixed cli-log anonymized source, unhashable list elements in merge, strict int watermarks, 1-char & boundary peer scrubbing
    p57_now = round(time.time(), 6)
    p57_cli = scanner._build_cli_event("statusline", "error", "cli_statusline_error", "E1225 12:00:00.000001 1 s.go:1] failed", "linux", "peer-a", "cli-SYNTHETIC-USERNAME.log", p57_now)
    p57_agg_cli = scanner.aggregate_events([p57_cli], anonymize=True)
    assert p57_agg_cli[0]["sources"] == ["cli-log"] and "SYNTHETIC-USERNAME" not in json.dumps(p57_agg_cli)
    p57_ev = {"ts": p57_now, "machine": "local", "os": "macos", "component": "hook:omo", "level": "error", "event": "e", "fingerprint": "abcdef0123456789", "message": "boom", "source": "plugin-jsonl"}
    p57_sig = scanner._ev_sig(p57_ev)
    p57_unh = scanner.merge_local_into_snapshot({"ok": True, "machinesScanned": ["local"], "totalEvents": 1, "localWatermarks": {"plugin": {"latestTs": p57_now - 10, "counts": {}}}, "groups": [{"component": "hook:omo", "fingerprint": "abcdef0123456789", "count": 1, "oses": [{"bad": 1}], "machines": ["local", {"bad": 2}], "sources": [{"invalid": True}, "cli-log:cli-SYNTHETIC-USERNAME.log"], "latestTs": p57_now - 10}]}, [p57_ev], anonymize=True)
    p57_san_unh = collector.sanitize_snapshot(p57_unh, anonymize=True)
    assert p57_san_unh["groups"][0]["count"] == 2 and p57_san_unh["groups"][0]["sources"] == ["cli-log", "plugin-jsonl"] and "SYNTHETIC-USERNAME" not in json.dumps(p57_san_unh)
    for bad_wc in (1.1, "1", True, -1):
        p57_wm_in = {"ok": True, "machinesScanned": ["local"], "totalEvents": 1, "localWatermarks": {"plugin": {"latestTs": p57_now, "counts": {p57_sig: bad_wc}}}, "groups": [{"component": "hook:omo", "fingerprint": "abcdef0123456789", "count": 1, "oses": ["macos"], "machines": ["local"], "sources": ["plugin-jsonl"], "latestTs": p57_now}]}
        assert scanner.merge_local_into_snapshot(p57_wm_in, [p57_ev], anonymize=True)["groups"][0]["count"] == 2
        assert collector.sanitize_snapshot(p57_wm_in, anonymize=True)["localWatermarks"]["plugin"]["counts"] == {}
    p57_peers = collector.sanitize_snapshot({"machinesScanned": ["q", "win"], "groups": [{"machines": ["q", "win"], "component": "hook", "event": "e", "count": 1, "sampleMessage": "connection to q failed; Windows windowing on win"}]}, anonymize=True)["groups"][0]["sampleMessage"]
    assert "connection to q failed" not in p57_peers and "Windows windowing on host-" in p57_peers and " on win" not in p57_peers
    # Pass 58 P1-2 & P1-3: collection-error CLI filename scrubbing (local, remote, legacy snapshot) and local-host boundary/placeholder/idempotent redaction
    p58_ldir = tmp_path / "p58_perm" / ".gemini" / "antigravity-cli" / "log"
    p58_ldir.mkdir(parents=True)
    p58_badlog = p58_ldir / "cli-SYNTHETIC-USERNAME.log"
    p58_badlog.write_text("E1225 12:00:00.000001 1 s.go:1] statusline_runner.go failed\n", encoding="utf-8")
    p58_lerrs: List[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(scanner.os.path, "getmtime", lambda _p: (_ for _ in ()).throw(PermissionError("denied")))
        scanner.scan_local_cli_logs(str(p58_ldir), 0.0, "local", errors_out=p58_lerrs)
    assert p58_lerrs == ["cli-log: PermissionError"] and "SYNTHETIC-USERNAME" not in json.dumps(p58_lerrs)
    p58_badlog.chmod(0o000)
    try:
        p58_rcp = real_run([sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"], env=dict(os.environ, HOME=str(tmp_path / "p58_perm")), capture_output=True, text=True, timeout=15)
    finally:
        p58_badlog.chmod(0o644)
    assert p58_rcp.returncode == 0 and "SYNTHETIC-USERNAME" not in p58_rcp.stdout
    p58_leg = collector.sanitize_snapshot({"ok": True, "machinesScanned": ["peer-a"], "collectionErrors": {"peer-a": "cli-SYNTHETIC-USERNAME.log: PermissionError"}, "groups": []}, anonymize=True)
    assert "SYNTHETIC-USERNAME" not in json.dumps(p58_leg) and "cli-log: PermissionError" in json.dumps(p58_leg) and "SYNTHETIC-USERNAME" not in collector._format_human(p58_leg)
    import platform as _plat, socket as _sock
    for p58_h, p58_in, p58_must, p58_no in (
        ("q", "connection to q failed; query eq", ("connection to host-", "query eq"), (" to q ",)),
        ("win", '"C:\\foo\\bar.txt" on win; Windows windowing', ('"<win-path>" on host-', "Windows windowing"), (" on win",)),
        ("host", "host-deadbeef on host", ("host-deadbeef on host-",), ()),
        ("host", "host-metrics", ("host-", "-metrics"), ()),
    ):
        with monkeypatch.context() as mp:
            mp.setattr(_plat, "node", lambda _h=p58_h: _h)
            mp.setattr(_sock, "gethostname", lambda _h=p58_h: _h)
            for fn in (pel.redact_text, sel._redact):
                p58_out = fn(p58_in)
                assert fn(p58_out) == p58_out and fn(fn(p58_out)) == p58_out and all(k in p58_out for k in p58_must) and all(b not in p58_out for b in p58_no), (p58_h, p58_out)
                if p58_h == "host": assert not p58_out.endswith(" on host") and p58_out.count("host-") == (2 if "deadbeef" in p58_in else 1), p58_out
    # Pass 59 P1-2, P1-3, P2-4: remote diagnostic & space/rotated CLI filenames, logs tail legacy record sanitization, hyphen-adjacent host idempotency across scanner/collector
    p59_rdir = tmp_path / "p59_rem" / ".gemini" / "antigravity-cli" / "log"
    p59_rdir.mkdir(parents=True)
    (p59_rdir / "cli-p59.log").write_text("E1225 12:00:00.000001 1 statusline_runner.go:1] failed open cli-SYNTHETIC-USERNAME.log: PermissionError\n", encoding="utf-8")
    p59_rcp = real_run([sys.executable, "-X", "utf8", "-c", scanner._REMOTE_CLI_SCAN_PY, "0"], env=dict(os.environ, HOME=str(tmp_path / "p59_rem")), capture_output=True, text=True, timeout=15)
    assert p59_rcp.returncode == 0 and "SYNTHETIC-USERNAME" not in p59_rcp.stdout and "cli-log: PermissionError" in p59_rcp.stdout
    p59_inbox = tmp_path / "p59_inbox"
    p59_inbox.mkdir()
    (p59_inbox / "latest.json").write_text(json.dumps({"ok": True, "machinesScanned": ["peer-a"], "collectionErrors": {"peer-a": "cli-SYNTHETIC USER.log.1: PermissionError"}, "groups": []}), encoding="utf-8")
    p59_tail_log = tmp_path / "p59_tail.jsonl"
    p59_tid = "t" + "9f3"
    p59_tail_log.write_text(json.dumps({"ts": time.time(), "host": "legacy-box", "os": "legacy-box", "level": "legacy-box", "component": "hook:legacy-box", "event": "err", "fingerprint": p55_uid, "message": f"legacy-box /Users/alice/app {p55_uid} hc read {p59_tid} cli-SYNTHETIC USER.log.1", "extra": {"token": "P59_SECRET", "note": "legacy-box"}, "rogue_key": "P59_ROGUE"}) + "\n", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(p59_inbox))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(p59_tail_log))
        for p59_argv in (["summary", "--json", "--no-cli-logs"], ["summary", "--no-cli-logs"]):
            capfd.readouterr()
            assert collector.main(p59_argv) == 0
            p59_so = capfd.readouterr().out
            assert "SYNTHETIC USER" not in p59_so and "cli-log: PermissionError" in p59_so
        for p59_argv in (["tail", "--json"], ["tail"]):
            capfd.readouterr()
            assert collector.main(p59_argv) == 0
            p59_to = capfd.readouterr().out
            for p59_leak in ("legacy-box", "/Users/alice", p55_uid, p59_tid, "SYNTHETIC USER", "P59_SECRET", "P59_ROGUE"):
                assert p59_leak not in p59_to, (p59_argv, p59_leak, p59_to)
    p59_hm1 = collector._scrub_hosts_in_str("host-metrics", ["host"])
    assert p59_hm1 == collector._scrub_hosts_in_str(p59_hm1, ["host"]) == scanner._scrub_host("host-metrics", "host") and p59_hm1.count("host-") == 1 and p59_hm1.endswith("-metrics")
    p59_long = "host-a1b2c3d4-extra"
    p59_l1 = scanner._scrub_host(f"fail on {p59_long}", p59_long)
    assert p59_long not in p59_l1 and p59_l1 == scanner._scrub_host(p59_l1, p59_long)
    # Pass 60 P1-2, P1-3, P1-4, P2-5: context-aware CLI filenames, legacy host across summary/collect/report, strict SemVer + FQDN short alias, deeply nested nonfinite JSON safety
    for p60_in, p60_exp in (
        ("open cli-O'CANARY.log: PermissionError", "open cli-log: PermissionError"),
        ("open cli-CANARY, User.log.1: PermissionError", "open cli-log: PermissionError"),
        ("cli-log CANARY.log.1: PermissionError", "cli-log: PermissionError"),
        ("cli-run failed opening other.log: PermissionError", "cli-run failed opening other.log: PermissionError"),
        ("cli-" + ("A" * 240) + ".log.1: OSError", "cli-log: OSError"),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p60_in) == p60_exp and fn(p60_exp) == p60_exp, (p60_in[:50], fn(p60_in))
    p60_inbox = tmp_path / "p60_inbox"
    p60_inbox.mkdir()
    p60_log = tmp_path / "p60_legacy.jsonl"
    p60_log.write_text(
        json.dumps({"ts": time.time(), "host": "legacy-box.example", "pluginVersion": "legacy-box.example", "component": "hook:legacy-box", "event": "err_legacy-box", "message": "legacy-box /Users/alice/app open cli-O'CANARY.log: PermissionError"}) + "\n"
        + json.dumps({"ts": time.time(), "host": "legacy-box.example", "pluginVersion": "cli-CANARY.log", "component": "hook:omo", "event": "nan_evt", "message": "failure on legacy-box", "extra": {"items": [[[[1e999, -1e999, float("nan")]]]], "deep": {"a": {"b": {"c": {"d": float("inf")}}}}}}, allow_nan=True) + "\n",
        encoding="utf-8",
    )
    p60_rep_cmds: List[List[str]] = []
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(p60_inbox))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(p60_log))
        for p60_argv in (["summary", "--no-cli-logs"], ["summary", "--no-cli-logs", "--json"], ["collect", "--machine", "local", "--no-cli-logs", "--json"], ["tail", "--json"], ["tail"]):
            capfd.readouterr()
            assert collector.main(p60_argv) == 0
            p60_out = capfd.readouterr().out
            for p60_bad in ("legacy-box", "/Users/alice", "O'CANARY", "cli-CANARY", "Infinity", "NaN"):
                assert p60_bad not in p60_out, (p60_argv, p60_bad, p60_out)
            if "--json" in p60_argv:
                p60_parsed = json.loads(p60_out)
                if p60_argv[0] == "tail": assert all("pluginVersion" not in row for row in p60_parsed)
        mp.setattr(collector.subprocess, "call", lambda cmd: (p60_rep_cmds.append(list(cmd)), 0)[1])
        assert collector.main(["report", "--dry-run"]) == 0
    assert len(p60_rep_cmds) == 1 and all(b not in " ".join(p60_rep_cmds[0]) for b in ("legacy-box", "/Users/alice", "O'CANARY"))
    # Pass 61 P1-2, P1-3, P1-4, P2-5 + notes: quoted/paren/bracket CLI filenames, --include-host inbox isolation, explicit username redaction, strict ASCII SemVer, pre-clip extra scrub, hc discovery fallback
    for p61_in, p61_exp in (
        ("open cli-CANARY (Work).log.1: PermissionError", "open cli-log: PermissionError"),
        ("open cli-CANARY[2].log: PermissionError", "open cli-log: PermissionError"),
        ('open "cli-CANARY On Lee.log": PermissionError', 'open "cli-log": PermissionError'),
        ("cli-run aborted processing other.log: PermissionError", "cli-run aborted processing other.log: PermissionError"),
        ("username=P61_UNAME user_agent=Mozilla/5.0 user_count=5", "username=<redacted> user_agent=Mozilla/5.0 user_count=5"),
        ('{"username":"P61_UNAME","user_agent":"Mozilla/5.0","user_count":5}', '{"username": "<redacted>", "user_agent": "Mozilla/5.0", "user_count": 5}'),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p61_in) == p61_exp and fn(p61_exp) == p61_exp, (p61_in, fn(p61_in))
    p61_inbox = tmp_path / "p61_inbox"
    p61_inbox.mkdir()
    p61_log = tmp_path / "p61_raw.jsonl"
    p61_log.write_text(json.dumps({"ts": time.time(), "host": "legacy-box.example", "pluginVersion": "03.04.00", "component": "hook:test", "event": "e", "message": "failure on legacy-box.example (legacy-box)", "extra": {"username": "P61_UNAME", "x": ("a" * 393) + " legacy-box.example"}}) + "\n", encoding="utf-8")
    p61_rep: List[List[str]] = []
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(p61_inbox))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(p61_log))
        capfd.readouterr()
        assert collector.main(["collect", "--machine", "local", "--no-cli-logs", "--include-host", "--json"]) == 0
        assert "legacy-box.example" in capfd.readouterr().out
        assert collector.main(["summary", "--no-cli-logs", "--json"]) == 0
        p61_sum = capfd.readouterr().out
        assert "legacy-box" not in p61_sum and json.loads(p61_sum)["anonymized"] is True
        mp.setattr(collector.subprocess, "call", lambda cmd: (p61_rep.append(list(cmd)), 0)[1])
        assert collector.main(["report", "--dry-run"]) == 0
        assert len(p61_rep) == 1 and "legacy-box" not in " ".join(p61_rep[0])
        assert collector.main(["tail", "--json"]) == 0
        p61_tail = capfd.readouterr().out
        assert "legacy" not in p61_tail and "P61_UNAME" not in p61_tail and "pluginVersion" not in json.loads(p61_tail)[0]
        for p61_err in (FileNotFoundError("no hc"), collector.transport.FleetDeployError("down"), subprocess.TimeoutExpired(["hc"], 5), "malformed"):
            def _bad_lm(_e: object = p61_err) -> object:
                if isinstance(_e, BaseException): raise _e
                return _e
            mp.setattr(collector.transport, "list_machines", _bad_lm)
            capfd.readouterr()
            assert collector.main(["collect", "--no-cli-logs", "--json"]) == 0
            p61_res = json.loads(capfd.readouterr().out)
            assert p61_res["ok"] is True and p61_res["totalEvents"] == 1 and "fleet-discovery" in p61_res["collectionErrors"], (p61_err, p61_res)
    # Pass 62 P1-2, P1-3, P2-4, P2-5: [2]/meeting filenames, case-insensitive prose preservation, Windows Account/User Name + multiword usernames, and run_hc boundary malformed JSON
    for p62_in, p62_exp in (
        ('open "cli-CANARY [2].log": PermissionError', 'open "cli-log": PermissionError'),
        ('open cli-CANARY [2].log.1: PermissionError', 'open cli-log: PermissionError'),
        ("PermissionError: [Errno 13] Permission denied: 'cli-CANARY meeting.log'", "PermissionError: [Errno 13] Permission denied: 'cli-log'"),
        ("cli-run FAILED OPENING other.log: PermissionError", "cli-run FAILED OPENING other.log: PermissionError"),
        ("cli-run reports invalid other.log: PermissionError", "cli-run reports invalid other.log: PermissionError"),
        ("Account Name: P62_ACCT", "Account Name: <redacted>"),
        ('{"User Name":"P62_USER"}', '{"User Name": "<redacted>"}'),
        ("username=Alice P62_MULTI user_agent=Mozilla/5.0 user_count=5", "username=<redacted> user_agent=Mozilla/5.0 user_count=5"),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p62_in) == p62_exp and fn(p62_exp) == p62_exp, (p62_in, fn(p62_in))
    p62_log = tmp_path / "p62_tail.jsonl"
    p62_log.write_text(json.dumps({"ts": time.time(), "component": "hook:test", "event": "e", "message": "Account Name: P62_ACCT", "extra": {"Account Name": "P62_EXTRA", "user_agent": "Mozilla/5.0"}}) + "\n", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(tmp_path / "p62_inbox"))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(p62_log))
        capfd.readouterr()
        assert collector.main(["tail", "--json"]) == 0
        p62_to = capfd.readouterr().out
        assert "P62_ACCT" not in p62_to and "P62_EXTRA" not in p62_to and "Mozilla/5.0" in p62_to
        for p62_raw in (b"null", b"[]", b'{"machines":{}}', b'{"machines":[null]}', b"not-json"):
            mp.setattr(collector.transport, "run_hc", lambda *_a, _b=p62_raw, **_kw: subprocess.CompletedProcess(["hc"], 0, _b, b""))
            capfd.readouterr()
            assert collector.main(["collect", "--no-cli-logs", "--json"]) == 0
            p62_res = json.loads(capfd.readouterr().out)
            assert p62_res["ok"] is True and p62_res["totalEvents"] == 1 and "fleet-discovery" in p62_res["collectionErrors"], (p62_raw, p62_res)
    # Pass 63 P1-1, P1-2, P2-3, P2-4: prefixed Windows account fields, bracketed account values, braced CLI filenames, contextual-verb prose preservation, full Windows field-label boundary, and strict machine-entry validation
    for p63_in, p63_exp in (
        ('{"TargetUserName":"P63_TGT","SubjectUserName":"P63_SUBJ","SamAccountName":"P63_SAM","user_count":5}', '{"TargetUserName": "<redacted>", "SubjectUserName": "<redacted>", "SamAccountName": "<redacted>", "user_count": 5}'),
        ("Account Name: [P63_BRK]", "Account Name: <redacted>"),
        ("Account Name: [P63_BRK]    Logon ID: 0x123", "Account Name: <redacted>    Logon ID: 0x123"),
        ("Account Name: [O'P63_BRK]    Logon ID: 0x123", "Account Name: <redacted>    Logon ID: 0x123"),
        ("Account Name: {P63_BRC}    Logon ID: 0x123", "Account Name: <redacted>    Logon ID: 0x123"),
        ("Account Name: Alice P63_WIN    Logon ID: 0x123", "Account Name: <redacted>    Logon ID: 0x123"),
        ("Account Name: Alice P63_WIN Logon ID: 0x123", "Account Name: <redacted> Logon ID: 0x123"),
        ("Account Name:       Alice P63_WIN Logon ID: 0x123", "Account Name:       <redacted> Logon ID: 0x123"),
        ("Account Name:\nAccount Domain: CORP", "Account Name:\nAccount Domain: CORP"),
        ("Account Name:    Logon ID: 0x123", "Account Name:    Logon ID: 0x123"),
        ("Target Account Name: [P63_BRK] failed to login", "Target Account Name: <redacted> failed to login"),
        ("open cli-P63_CANARY {2}.log: PermissionError", "open cli-log: PermissionError"),
        ("open cli-P63_CANARY {2}.log.1: PermissionError", "open cli-log: PermissionError"),
        ('open "cli-P63_CANARY {2}.log": PermissionError', 'open "cli-log": PermissionError'),
        ("parse cli-run unexpectedly referenced the diagnostic trace.log", "parse cli-run unexpectedly referenced the diagnostic trace.log"),
        ("open cli-run failed opening other.log", "open cli-run failed opening other.log"),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p63_in) == p63_exp and fn(p63_exp) == p63_exp, (p63_in, fn(p63_in))
    p63_log = tmp_path / "p63_tail.jsonl"
    p63_log.write_text(json.dumps({"ts": time.time(), "component": "hook:test", "event": "e", "message": "Account Name: [P63_BRK]    Logon ID: 0x123; open cli-P63_CANARY {2}.log: PermissionError", "extra": {"TargetUserName": "P63_TGT", "SubjectUserName": "P63_SUBJ", "Account Name": "P63_ACCT", "user_count": 5}}) + "\n", encoding="utf-8")
    p63_peer_calls: List[str] = []
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(tmp_path / "p63_inbox"))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(p63_log))
        capfd.readouterr()
        assert collector.main(["tail", "--json"]) == 0
        p63_to = capfd.readouterr().out
        for p63_bad in ("P63_BRK", "P63_CANARY", "P63_TGT", "P63_SUBJ", "P63_ACCT"):
            assert p63_bad not in p63_to, (p63_bad, p63_to)
        assert "Logon ID: 0x123" in p63_to and "open cli-log: PermissionError" in p63_to and '"user_count": 5' in p63_to
        mp.setattr(collector, "_collect_remote_machine", lambda m, *_a: (p63_peer_calls.append(m) or [], None))
        for p63_raw in (b'{"machines":[{"name":{"bad":1},"state":"connected"}]}', b'{"machines":[{"name":123,"state":"connected"}]}', b'{"machines":[{"name":"","state":"connected"}]}', b'{"machines":[{"name":"peer","state":["connected"]}]}', b'{"machines":[{"name":"peer"}]}'):
            mp.setattr(collector.transport, "run_hc", lambda *_a, _b=p63_raw, **_kw: subprocess.CompletedProcess(["hc"], 0, _b, b""))
            capfd.readouterr()
            assert collector.main(["collect", "--no-cli-logs", "--json"]) == 0
            p63_res = json.loads(capfd.readouterr().out)
            assert p63_res["ok"] is True and p63_res["totalEvents"] == 1 and "fleet-discovery" in p63_res["collectionErrors"] and not p63_peer_calls, (p63_raw, p63_res, p63_peer_calls)
    # Pass 64 P1-1..P2-5: adjacent identity fields, braced diagnostic words & semicolons in CLI filenames, workstation/computer host anonymization, diagnostic suffix & empty tabular field preservation, malformed remote scanner envelopes
    p64_host_anon = pel.anonymize_host("P64-PC")
    for p64_in, p64_exp in (
        ("Account Name: P64_CANARY    User Name: P64_OTHER", "Account Name: <redacted>    User Name: <redacted>"),
        ("Account Name: Alice P64_CANARY\tUser Name: P64_OTHER", "Account Name: <redacted>\tUser Name: <redacted>"),
        ("open cli-P64_CANARY {2 errors}.log: PermissionError", "open cli-log: PermissionError"),
        ("open cli-P64_CANARY;2.log: PermissionError", "open cli-log: PermissionError"),
        ("Workstation Name: P64-PC", f"Workstation Name: {p64_host_anon}"),
        ('{"WorkstationName":"P64-PC","ComputerName":"P64-PC","TargetUserName":"P64_OTHER"}', f'{{"WorkstationName": "{p64_host_anon}", "ComputerName": "{p64_host_anon}", "TargetUserName": "<redacted>"}}'),
        ("Account Name: P64_CANARY failed with status 403", "Account Name: <redacted> failed with status 403"),
        ("Account Name:    Error Code: 0xc000006d", "Account Name:    Error Code: 0xc000006d"),
        ("Account Name:    Custom Metric: 42", "Account Name:    Custom Metric: 42"),
        ("cli-run uses trace.log", "cli-run uses trace.log"),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p64_in) == p64_exp and fn(p64_exp) == p64_exp, (p64_in, fn(p64_in))
    p64_log = tmp_path / "p64_tail.jsonl"
    p64_log.write_text(json.dumps({"ts": time.time(), "component": "hook:test", "event": "e", "message": "Account Name: P64_CANARY    User Name: P64_OTHER; Workstation Name: P64-PC; open cli-P64_CANARY {2 errors}.log: PermissionError", "extra": {"WorkstationName": "P64-PC", "ComputerName": "P64-PC", "TargetUserName": "P64_OTHER"}}) + "\n", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setenv("HOME", str(tmp_path))
        mp.setenv("USERPROFILE", str(tmp_path))
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(tmp_path / "p64_inbox"))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(p64_log))
        capfd.readouterr()
        assert collector.main(["tail", "--json"]) == 0
        p64_to = capfd.readouterr().out
        for p64_bad in ("P64_CANARY", "P64_OTHER", "P64-PC"):
            assert p64_bad not in p64_to, (p64_bad, p64_to)
        assert p64_host_anon in p64_to and "open cli-log: PermissionError" in p64_to
        mp.setattr(collector.transport, "list_machines", lambda: [{"name": "p64-bad", "state": "connected"}, {"name": "p64-good", "state": "connected"}])
        mp.setattr(collector.transport, "remote_read_checked", lambda _m, _r: ("missing", None))
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "/usr/bin/hc")
        for p64_bad_env in ('{"lines":1}', '{"errors":1}', '{"lines":{"bad":1}}', '{"lines":[1]}', '{"lines":[],"errors":[123]}'):
            def _fake_sub(cmd: List[str], *_a: object, _bad: str = p64_bad_env, **_kw: object) -> subprocess.CompletedProcess[str]:
                target = cmd[cmd.index("--on") + 1] if "--on" in cmd else ""
                body = _bad if target == "p64-bad" else json.dumps({"os": "linux", "lines": [], "errors": []})
                return subprocess.CompletedProcess(cmd, 0, body, "")
            mp.setattr(scanner.subprocess, "run", _fake_sub)
            capfd.readouterr()
            assert collector.main(["collect", "--json"]) == 0
            p64_res = json.loads(capfd.readouterr().out)
            bad_anon = pel.anonymize_host("p64-bad")
            assert p64_res["ok"] is True and p64_res["totalEvents"] == 1 and bad_anon in p64_res["collectionErrors"] and pel.anonymize_host("p64-good") not in p64_res["collectionErrors"], (p64_bad_env, p64_res)
    # Pass 65 P1-1..P2-2: split hostname argv, colon-terminated identities & :port, capitalized name components, quoted/braced/nested-log CLI filenames, command prose morphology, empty multiword columns, and Python 3.9/3.11 RecursionError + strict entry validation
    p65_ha = pel.anonymize_host("P65-PC")
    for p65_in, p65_exp in (
        ('["probe", "--hostname", "P65-PC"]', f'["probe", "--hostname", "{p65_ha}"]'),
        ('["probe", "--computer-name", "P65-PC:443"]', f'["probe", "--computer-name", "{p65_ha}:443"]'),
        ('["probe", "--machine-name", "P65-PC", "--workstation", "P65-PC"]', f'["probe", "--machine-name", "{p65_ha}", "--workstation", "{p65_ha}"]'),
        ("HostName=P65-PC:443", f"HostName={p65_ha}:443"),
        ("Workstation Name: P65-PC: PermissionError", f"Workstation Name: {p65_ha}: PermissionError"),
        ("Account Name: P65_CANARY: Access denied", "Account Name: <redacted>: Access denied"),
        ("Account Name: Alice On P65_CANARY\tUser Name: P65_OTHER", "Account Name: <redacted>\tUser Name: <redacted>"),
        ("Account Name: Alice On P65_CANARY    User Name: P65_OTHER", "Account Name: <redacted>    User Name: <redacted>"),
        ('open "cli-P65_CANARY error report 1.log": PermissionError', 'open "cli-log": PermissionError'),
        ("open cli-P65_CANARY {2 errors; 3 warnings}.log: PermissionError", "open cli-log: PermissionError"),
        ("open cli-P65_CANARY (test.log).log: PermissionError", "open cli-log: PermissionError"),
        ("cli-run retries trace.log", "cli-run retries trace.log"),
        ("cli-run appends trace.log", "cli-run appends trace.log"),
        ("Account Name:    Custom Metric Name: 42", "Account Name:    Custom Metric Name: 42"),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p65_in) == p65_exp and fn(p65_exp) == p65_exp, (p65_in, fn(p65_in))
    assert pel._red.sanitize_val({"argv": ["probe", "--hostname", "P65-PC", "--workstation", "P65-PC:443"]}) == {"argv": ["probe", "--hostname", p65_ha, "--workstation", f"{p65_ha}:443"]}
    p65_log = tmp_path / "p65_tail.jsonl"
    p65_log.write_text(json.dumps({"ts": time.time(), "component": "hook:test", "event": "e", "message": "HostName=P65-PC:443; Account Name: P65_CANARY: Access denied", "extra": {"argv": ["probe", "--hostname", "P65-PC"]}}) + "\n", encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setenv("HOME", str(tmp_path))
        mp.setenv("USERPROFILE", str(tmp_path))
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(tmp_path / "p65_inbox"))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(p65_log))
        mp.setattr(collector.transport, "list_machines", lambda: [{"name": "p65-bad", "state": "connected"}, {"name": "p65-good", "state": "connected"}])
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "/usr/bin/hc")
        mp.setattr(collector.transport, "remote_read_checked", lambda _m, _r: ("missing", None))
        for p65_mal in ('{"lines":[{}]}', json.dumps({"os": "linux", "lines": [{"file": "cli-log", "ts": time.time(), "component": "hook:omo", "event": "cli_hook_failed", "level": "error", "line": None}], "errors": []}), json.dumps({"os": "linux", "lines": [{"file": "cli-log", "ts": {}, "line": "E1225 12:00:00.000000 1 command_hook_executor.go:9] omo-native failed"}], "errors": []})):
            mp.setattr(scanner.subprocess, "run", lambda cmd, *_a, _b=p65_mal, **_kw: subprocess.CompletedProcess(cmd, 0, _b if cmd[cmd.index("--on") + 1] == "p65-bad" else '{"os":"linux","lines":[],"errors":[]}', ""))
            capfd.readouterr()
            assert collector.main(["collect", "--json"]) == 0
            p65_r = json.loads(capfd.readouterr().out)
            assert p65_r["ok"] is True and p65_r["totalEvents"] == 1 and pel.anonymize_host("p65-bad") in p65_r["collectionErrors"] and pel.anonymize_host("p65-good") not in p65_r["collectionErrors"], (p65_mal, p65_r)
        # RecursionError simulation on both remote scanner stdout and remote plugin JSONL (deterministic across Python 3.9–3.14)
        p65_deep = '{"lines":' + ("[" * 1400) + "0" + ("]" * 1400) + "}"
        _orig_loads = json.loads
        def _rec_loads(s: str, *a: object, **kw: object) -> object:
            if s.count("[") >= 1000: raise RecursionError("maximum recursion depth exceeded")
            return _orig_loads(s, *a, **kw)
        mp.setattr(scanner.json, "loads", _rec_loads)
        mp.setattr(collector.json, "loads", _rec_loads)
        mp.setattr(scanner.subprocess, "run", lambda cmd, *_a, **_kw: subprocess.CompletedProcess(cmd, 0, p65_deep if cmd[cmd.index("--on") + 1] == "p65-bad" else '{"os":"linux","lines":[],"errors":[]}', ""))
        mp.setattr(collector.transport, "remote_read_checked", lambda m, r: ("ok", (p65_deep + "\n").encode("utf-8")) if (m == "p65-bad" and r.endswith(".jsonl")) else ("missing", None))
        capfd.readouterr()
        assert collector.main(["collect", "--json"]) == 0
        p65_rec_res = json.loads(capfd.readouterr().out)
        assert p65_rec_res["ok"] is True and p65_rec_res["totalEvents"] == 1 and pel.anonymize_host("p65-bad") in p65_rec_res["collectionErrors"] and pel.anonymize_host("p65-good") not in p65_rec_res["collectionErrors"], p65_rec_res
    # Windows CreateProcessW 32,767-char argv ceiling guard for actual remote CLI scanner invocation
    p65_cmd_lens: List[int] = []
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "/usr/bin/hc")
        mp.setattr(scanner.subprocess, "run", lambda cmd, *_a, **_kw: (p65_cmd_lens.append(sum(len(str(x)) + 1 for x in cmd)), subprocess.CompletedProcess(cmd, 0, '{"os":"windows","lines":[],"errors":[]}', ""))[1])
        assert scanner.scan_remote_cli_logs("p65-win", 0.0) == ([], None)
    assert p65_cmd_lens and max(p65_cmd_lens) < 32767, p65_cmd_lens
    # Pass 66 P1-1..P2-5: missing host value before next flag, tab-aligned account colon, OS file-context precedence, hyphen/digit prose targets, and explicit null classification rejection
    p66_ha = pel.anonymize_host("P66-PC")
    for p66_in, p66_exp in (
        ('["probe", "--hostname", "--machine-name", "P66-PC"]', f'["probe", "--hostname", "--machine-name", "{p66_ha}"]'),
        ('["probe", "--hostname", "--password", "P66_SECRET"]', '["probe", "--hostname", "--password", "<redacted>"]'),
        ('["probe", "--user", "--password", "P66_SECRET"]', '["probe", "--user", "--password", "<redacted>"]'),
        ("Account Name:\tAlice P66_CANARY: Access denied", "Account Name:\t<redacted>: Access denied"),
        ("Account Name:    Custom Metric Name: 42", "Account Name:    Custom Metric Name: 42"),
        ('[Errno 2] No such file or directory: "cli-worker retries p66canary.log"', '[Errno 2] No such file or directory: "cli-log"'),
        ("open cli-P66_PERSON error report 1.log: PermissionError", "open cli-log: PermissionError"),
        ("cli-run retry trace-2026.log", "cli-run retry trace-2026.log"),
        ("parse cli-run unexpectedly referenced the diagnostic trace.log", "parse cli-run unexpectedly referenced the diagnostic trace.log"),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p66_in) == p66_exp and fn(p66_exp) == p66_exp, (p66_in, fn(p66_in))
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "/usr/bin/hc")
        p66_null_cls = json.dumps({"os": "linux", "lines": [{"file": "cli-log", "ts": time.time(), "line": "E1225 12:00:00.000000 1 statusline_runner.go:1] failed", "component": None, "event": None, "level": None}], "errors": []})
        mp.setattr(scanner.subprocess, "run", lambda cmd, *_a, **_kw: subprocess.CompletedProcess(cmd, 0, p66_null_cls, ""))
        p66_evs, p66_err = scanner.scan_remote_cli_logs("p66-null", 0.0)
        assert p66_evs == [] and p66_err is not None and "malformed" in p66_err, (p66_evs, p66_err)
        p66_omit_cls = json.dumps({"os": "linux", "lines": [{"file": "cli-log", "ts": time.time(), "line": "E1225 12:00:00.000000 1 statusline_runner.go:1] failed"}], "errors": []})
        mp.setattr(scanner.subprocess, "run", lambda cmd, *_a, **_kw: subprocess.CompletedProcess(cmd, 0, p66_omit_cls, ""))
        p66_evs2, p66_err2 = scanner.scan_remote_cli_logs("p66-omit", 0.0)
        assert p66_err2 is None and len(p66_evs2) == 1 and p66_evs2[0]["component"] == "statusline", (p66_evs2, p66_err2)
    # Pass 67 P1-1..P2-5: quoted/short following options, account column scalar-evidence & colon termination, OS/sharing-violation CLI filenames, explicit user/host fields, and case/digit prose targets across all 6 surfaces
    p67_ha = pel.anonymize_host("P67-PC")
    p67_cases = (
        ('probe --hostname "--password" P67_SEC1', 'probe --hostname "--password" <redacted>', ("P67_SEC1",)),
        ('probe "--hostname" --password P67_SEC2', 'probe "--hostname" --password <redacted>', ("P67_SEC2",)),
        ("probe --hostname -u alice:P67_SEC3", "probe --hostname -u <redacted>", ("P67_SEC3",)),
        ('["probe","--password","-u","alice:P67_SEC4"]', '["probe", "--password", "-u", "<redacted>"]', ("P67_SEC4",)),
        ("probe --password --'tok'en P67_SEC5", "probe --password --'tok'en <redacted>", ("P67_SEC5",)),
        ("Account Name:\tP67_CANARY1 Key: Access denied", "Account Name:\t<redacted>: Access denied", ("P67_CANARY1",)),
        ("Account Name:\tAlice  P67_CANARY2: Access denied", "Account Name:\t<redacted>: Access denied", ("P67_CANARY2",)),
        ("Account Name:\tP67_CANARY3 User: Access denied", "Account Name:\t<redacted>: Access denied", ("P67_CANARY3",)),
        ("Account Name:    Custom Metric Name: 42", "Account Name:    Custom Metric Name: 42", ()),
        ("open cli-worker retries p67canary1.log: PermissionError", "open cli-log: PermissionError", ("p67canary1",)),
        ("open cli-worker error report P67Canary2.log: PermissionError", "open cli-log: PermissionError", ("P67Canary2",)),
        ('[WinError 32] The process cannot access the file because it is being used by another process: "cli-worker retries p67canary3.log"', '[WinError 32] The process cannot access the file because it is being used by another process: "cli-log"', ("p67canary3",)),
        ("open cli-run failed opening other.log", "open cli-run failed opening other.log", ()),
        ('{"user":"P67_USR1","host":"P67-PC"}', '{"user": "<redacted>", "host": "' + p67_ha + '"}', ("P67_USR1", "P67-PC")),
        ("user=P67_USR2 host=P67-PC", f"user=<redacted> host={p67_ha}", ("P67_USR2", "P67-PC")),
        ("probe --user P67_USR3 --host P67-PC", f"probe --user <redacted> --host {p67_ha}", ("P67_USR3", "P67-PC")),
        ("probe --user=P67_USR4 --host=P67-PC:443", f"probe --user=<redacted> --host={p67_ha}:443", ("P67_USR4", "P67-PC")),
        ("user=P67_MAIL@example.invalid host=localhost host=127.0.0.1 host=::1 host=host-1234abcd", "user=<email> host=localhost host=127.0.0.1 host=::1 host=host-1234abcd", ("P67_MAIL",)),
        ("cli-run retry 2026-trace.log", "cli-run retry 2026-trace.log", ()),
        ("cli-run retry Trace-2026.log", "cli-run retry Trace-2026.log", ()),
        ("CLI-RUN retry trace-2026.log", "CLI-RUN retry trace-2026.log", ()),
    )
    for p67_in, p67_exp, _leaks in p67_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p67_in) == p67_exp and fn(p67_exp) == p67_exp, (p67_in, fn(p67_in))
    assert pel._red.sanitize_val({"user": "P67_USR5", "host": "P67-PC"}) == {"user": "<redacted>", "host": p67_ha}
    assert pel._red.sanitize_val({"user": "P67_MAIL@example.invalid", "host": "localhost"}) == {"user": "<email>", "host": "localhost"}
    assert pel._red.sanitize_val({"host": "host-1234abcd", "user_agent": "curl/8.0"}) == {"host": "host-1234abcd", "user_agent": "curl/8.0"}
    p67_all_leaks = [lk for _, _, lks in p67_cases for lk in lks] + ["P67_USR5"]
    p67_nat_log, p67_sl_log = tmp_path / "p67_nat.jsonl", tmp_path / "p67_sl.jsonl"
    p67_rem_home = tmp_path / "p67_rem_home"
    (p67_rem_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p67_cli_lines = []
    for p67_i, (p67_in, p67_exp, _) in enumerate(p67_cases):
        pel.log_event("hook_pre_tool", "p67_nat", f"P67M{p67_i} {p67_in}", extra={"user": "P67_USR5", "host": "P67-PC"}, log_path=str(p67_nat_log))
        sel.log_statusline_event("p67_sl", f"P67M{p67_i} {p67_in}", extra={"user": "P67_USR5", "host": "P67-PC"}, log_path=str(p67_sl_log))
        p67_cli_lines.append(f"E1225 12:01:{p67_i:02d}.000001 1 statusline_runner.go:1] failed P67M{p67_i} {p67_in}")
    (p67_rem_home / ".gemini" / "antigravity-cli" / "log" / "cli-p67.log").write_text("\n".join(p67_cli_lines) + "\n", encoding="utf-8")
    p67_nat_raw, p67_sl_raw = p67_nat_log.read_text(encoding="utf-8"), p67_sl_log.read_text(encoding="utf-8")
    for p67_lk in p67_all_leaks:
        assert p67_lk not in p67_nat_raw and p67_lk not in p67_sl_raw, p67_lk
    assert all(tok in p67_nat_raw and tok in p67_sl_raw for tok in (p67_ha, "Custom Metric Name: 42", "open cli-run failed opening other.log", "cli-run retry 2026-trace.log", "cli-run retry Trace-2026.log", "CLI-RUN retry trace-2026.log"))
    p67_real_run = subprocess.run
    def _p67_b85_run(argv: List[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        ci = argv.index("-c")
        assert "lzma.decompress" in argv[ci + 1] and len(subprocess.list2cmdline([str(x) for x in argv]).encode("utf-16-le")) // 2 + 1 < 32767
        assert sum(len(str(x)) + 1 for x in argv) < 32767
        return p67_real_run([sys.executable, "-X", "utf8", "-c", argv[ci + 1], *argv[ci + 2:]], env=dict(os.environ, HOME=str(p67_rem_home)), capture_output=True, text=True, timeout=15)
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", _p67_b85_run)
        p67_revs, p67_rerr = scanner.scan_remote_cli_logs("p67-peer", 0.0)
    assert p67_rerr is None and len(p67_revs) == len(p67_cases), (p67_rerr, len(p67_revs))
    p67_agg = scanner.aggregate_events(p67_revs, anonymize=True)
    p67_snap = collector.sanitize_snapshot({"machinesScanned": ["p67-peer"], "groups": p67_agg}, anonymize=True)
    p67_snap_s = json.dumps(p67_snap)
    for p67_lk in p67_all_leaks:
        assert p67_lk not in p67_snap_s, p67_lk
    assert all(tok in p67_snap_s for tok in (p67_ha, "Custom Metric Name: 42", "open cli-run failed opening other.log", "cli-run retry 2026-trace.log", "cli-run retry Trace-2026.log", "CLI-RUN retry trace-2026.log"))
    p67_inbox = tmp_path / "p67_inbox"
    p67_inbox.mkdir()
    (p67_inbox / "latest.json").write_text(p67_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p67_inbox))
        for p67_g in p67_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p67_g["fingerprint"]), dry_run=True) == 0
            p67_rep = json.loads(capfd.readouterr().out)
            assert p67_rep["action"] == "dry_run"
            for p67_lk in p67_all_leaks:
                assert p67_lk not in p67_rep.get("title", "") and p67_lk not in p67_rep.get("body", ""), (p67_lk, p67_rep)
    # Pass 68 P1-1..P2-7: attached --password=--, account-name scalar suffix, host placeholder allowlist & IPv6 literals, WinError/failed-with CLI file errors & case-insensitive prose, bounded MCP proxy shutdown under blocked 200KB stdin, unreadable CLI log directory error surfacing, and blank machine state rejection
    p68_hang, p68_hv6, p68_hpc = pel.anonymize_host("<P68HostCanary>"), pel.anonymize_host("2001:db8::1"), pel.anonymize_host("P68-PC")
    p68_cases = (
        ("probe --password=--p68-token-canary", "probe --password=<redacted>", ("p68-token-canary",)),
        ('probe "--password"=--p68-qtoken-canary', 'probe "--password"=<redacted>', ("p68-qtoken-canary",)),
        ("Account Name:\tAlice  P68Canary Status: 0xC0000022", "Account Name:\t<redacted> Status: 0xC0000022", ("P68Canary",)),
        ("Account Name:\tP68Canary2 Status: 0xC0000022", "Account Name:\t<redacted> Status: 0xC0000022", ("P68Canary2",)),
        ("Account Name:    Custom Metric Name: 42", "Account Name:    Custom Metric Name: 42", ()),
        ('{"host":"<P68HostCanary>"}', '{"host": "' + p68_hang + '"}', ("P68HostCanary",)),
        ('{"host":"<private-ip>"}', '{"host": "<private-ip>"}', ()),
        ("probe --host ::1", "probe --host ::1", ()),
        ("probe --host [::1]:8080 --password P68_V6SEC", "probe --host [::1]:8080 --password <redacted>", ("P68_V6SEC",)),
        ("host=[::1]:8080 host=localhost", "host=[::1]:8080 host=localhost", ()),
        ("host=[::1]:8080 host=P68-PC", f"host=[::1]:8080 host={p68_hpc}", ("P68-PC",)),
        ("host=[2001:db8::1]:8080 host=localhost", f"host={p68_hv6}:8080 host=localhost", ("2001:db8::1",)),
        ("[WinError 32] cli-worker retries P68File1.log", "[WinError 32] cli-log", ("P68File1",)),
        ("read cli-worker retries P68File2.log failed with PermissionError", "read cli-log failed with PermissionError", ("P68File2",)),
        ("open CLI-RUN retry Trace-2026.log", "open CLI-RUN retry Trace-2026.log", ()),
    )
    for p68_in, p68_exp, _lks in p68_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p68_in) == p68_exp and fn(p68_exp) == p68_exp, (p68_in, fn(p68_in))
    assert pel._red.sanitize_val({"host": "<P68HostCanary>"}) == {"host": p68_hang}
    assert pel._red.sanitize_val({"host": "<private-ip>"}) == {"host": "<private-ip>"}
    p68_leaks = [lk for _, _, lks in p68_cases for lk in lks]
    p68_nat_log, p68_sl_log, p68_rem_home = tmp_path / "p68_nat.jsonl", tmp_path / "p68_sl.jsonl", tmp_path / "p68_rem_home"
    (p68_rem_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p68_cli_lines = []
    for p68_i, (p68_in, _p68_exp, _) in enumerate(p68_cases):
        pel.log_event("hook_pre_tool", "p68_nat", f"P68M{p68_i} {p68_in}", extra={"host": "<P68HostCanary>"}, log_path=str(p68_nat_log))
        sel.log_statusline_event("p68_sl", f"P68M{p68_i} {p68_in}", extra={"host": "<P68HostCanary>"}, log_path=str(p68_sl_log))
        p68_cli_lines.append(f"E1225 12:02:{p68_i:02d}.000001 1 statusline_runner.go:1] failed P68M{p68_i} {p68_in}")
    (p68_rem_home / ".gemini" / "antigravity-cli" / "log" / "cli-p68.log").write_text("\n".join(p68_cli_lines) + "\n", encoding="utf-8")
    p68_nat_raw, p68_sl_raw = p68_nat_log.read_text(encoding="utf-8"), p68_sl_log.read_text(encoding="utf-8")
    for p68_lk in p68_leaks:
        assert p68_lk not in p68_nat_raw and p68_lk not in p68_sl_raw, p68_lk
    assert all(tok in p68_nat_raw and tok in p68_sl_raw for tok in (p68_hang, "Status: 0xC0000022", "probe --host ::1", "host=[::1]:8080 host=localhost", "open CLI-RUN retry Trace-2026.log"))
    def _p68_b85_run(argv: List[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        ci = argv.index("-c")
        assert sum(len(str(x)) + 1 for x in argv) < 32767
        return p67_real_run([sys.executable, "-X", "utf8", "-c", argv[ci + 1], *argv[ci + 2:]], env=dict(os.environ, HOME=str(p68_rem_home)), capture_output=True, text=True, timeout=15)
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", _p68_b85_run)
        p68_revs, p68_rerr = scanner.scan_remote_cli_logs("p68-peer", 0.0)
    assert p68_rerr is None and len(p68_revs) == len(p68_cases)
    p68_agg = scanner.aggregate_events(p68_revs, anonymize=True)
    p68_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p68-peer"], "groups": p68_agg}, anonymize=True))
    for p68_lk in p68_leaks:
        assert p68_lk not in p68_snap_s, p68_lk
    assert all(tok in p68_snap_s for tok in (p68_hang, "Status: 0xC0000022", "probe --host ::1", "host=[::1]:8080 host=localhost", "open CLI-RUN retry Trace-2026.log"))
    p68_inbox = tmp_path / "p68_inbox"
    p68_inbox.mkdir()
    (p68_inbox / "latest.json").write_text(p68_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p68_inbox))
        for p68_g in p68_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p68_g["fingerprint"]), dry_run=True) == 0
            p68_rep = json.loads(capfd.readouterr().out)
            for p68_lk in p68_leaks:
                assert p68_lk not in p68_rep.get("title", "") and p68_lk not in p68_rep.get("body", ""), (p68_lk, p68_rep)
    # Pass 68 P1-6: unreadable CLI log directory surfaces PermissionError locally and remotely (missing dir stays empty without error)
    p68_perm_home = tmp_path / "p68_perm_home"
    p68_perm_dir = p68_perm_home / ".gemini" / "antigravity-cli" / "log"
    p68_perm_dir.mkdir(parents=True)
    p68_miss_errs: List[str] = []
    assert scanner.scan_local_cli_logs(str(tmp_path / "p68_nonexistent_dir"), since_ts=0.0, errors_out=p68_miss_errs) == [] and p68_miss_errs == []
    with monkeypatch.context() as mp:
        mp.setattr(scanner.os, "scandir", lambda _p: (_ for _ in ()).throw(PermissionError("denied")))
        p68_loc_errs: List[str] = []
        assert scanner.scan_local_cli_logs(str(p68_perm_dir), since_ts=0.0, errors_out=p68_loc_errs) == [] and any("PermissionError" in e for e in p68_loc_errs), p68_loc_errs
    if os.name != "nt" and getattr(os, "geteuid", lambda: 1)() != 0:
        os.chmod(p68_perm_dir, 0)
        try:
            with monkeypatch.context() as mp:
                mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "/usr/bin/hc")
                mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p68_perm_home)), capture_output=True, text=True, timeout=15))
                p68_pevs, p68_perr = scanner.scan_remote_cli_logs("p68-perm", 0.0)
            assert p68_pevs == [] and p68_perr is not None and "PermissionError" in p68_perr, (p68_pevs, p68_perr)
        finally:
            os.chmod(p68_perm_dir, 0o700)
    # Pass 68 P2-7: blank machine state rejected by transport and surfaced as discovery error by collector
    with monkeypatch.context() as mp:
        mp.setattr(collector.transport, "run_hc", lambda *_a, **_kw: subprocess.CompletedProcess(["hc"], 0, b'{"machines":[{"name":"peer-fixture","state":""}]}', b""))
        with pytest.raises(collector.transport.FleetDeployError):
            collector.transport.list_machines()
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(tmp_path / "p68_blank_inbox"))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "p68_blank_err.jsonl"))
        mp.setattr(collector.transport, "list_machines", lambda: [{"name": "peer-fixture", "state": "   "}])
        p68_bsnap = collector.collect_fleet(hours=1.0, include_cli_logs=False)
        assert "fleet-discovery" in p68_bsnap["collectionErrors"], p68_bsnap
    # Pass 68 P1-5: pending 200KB stdin write does not defeat bounded 3s shutdown on either native or bundle MCP stdio proxy
    p68_big = (json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {"pad": "x" * 200000}}) + "\n").encode("utf-8")
    for p68_dir, p68_mod, p68_call in (
        (SCRIPTS_DIR, "mcp_stdio_proxy", 'run_stdio_proxy([sys.executable, "-c", child_code], server_prefix="p68")'),
        (REPO_ROOT / "plugins" / "omo-bundle" / "scripts", "bundle_mcp_stdio", 'run_filtered_stdio_proxy([sys.executable, "-c", child_code], {}, "p68")'),
    ):
        p68_go = tmp_path / f"p68_go_{p68_mod}"
        p68_child = f"import os, threading; ev = threading.Event()\nwhile not os.path.exists({str(p68_go)!r}): ev.wait(0.02)\nos.close(1); ev.wait(6.0)"
        p68_h = f"import sys; sys.path.insert(0, {str(p68_dir)!r}); import {p68_mod} as m; child_code = {p68_child!r}; sys.exit(m.{p68_call})"
        p68_pr = subprocess.Popen([sys.executable, "-X", "utf8", "-I", "-c", p68_h], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p68_pr.stdin is not None and p68_pr.stdout is not None and p68_pr.stderr is not None
        p68_pr.stdin.write(p68_big)
        try: p68_pr.stdin.flush()
        except OSError: pass
        p68_t0 = time.monotonic()
        p68_go.write_text("go", encoding="utf-8")
        p68_pr.wait(timeout=4.8)
        p68_dt = time.monotonic() - p68_t0
        p68_pr.stdin.close(); p68_pr.stdout.close(); p68_pr.stderr.close()
        assert p68_dt < 4.5, (p68_mod, p68_dt)
    # Pass 69 P1-1..P2-4: comma account-name suffix, failed: OSError CLI filename, padded machine state in collect & clear, and 2500-frame MCP proxy drain + unread-stdout no-SIGABRT shutdown
    p69_cases = (
        ("Account Name:\tDOE, P69CommaCanary Status: 0xC0000022", "Account Name:\t<redacted> Status: 0xC0000022", ("DOE", "P69CommaCanary")),
        ("Account Name:\tDOE, P69Comma2: Access denied", "Account Name:\t<redacted>: Access denied", ("DOE", "P69Comma2")),
        ("Account Name:\tAlice, Logon ID: 0x123", "Account Name:\t<redacted>, Logon ID: 0x123", ("Alice",)),
        ("read cli-worker retries P69FileCanary.log failed: PermissionError", "read cli-log failed: PermissionError", ("P69FileCanary",)),
        ("open CLI-RUN retry Trace-2026.log", "open CLI-RUN retry Trace-2026.log", ()),
    )
    for p69_in, p69_exp, _lks in p69_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p69_in) == p69_exp and fn(p69_exp) == p69_exp, (p69_in, fn(p69_in))
    p69_leaks = [lk for _, _, lks in p69_cases for lk in lks]
    p69_nat, p69_sl, p69_home = tmp_path / "p69_nat.jsonl", tmp_path / "p69_sl.jsonl", tmp_path / "p69_home"
    (p69_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p69_lines = []
    for p69_i, (p69_in, _exp, _) in enumerate(p69_cases):
        pel.log_event("hook_pre_tool", "p69_nat", f"P69M{p69_i} {p69_in}", log_path=str(p69_nat))
        sel.log_statusline_event("p69_sl", f"P69M{p69_i} {p69_in}", log_path=str(p69_sl))
        p69_lines.append(f"E1225 12:03:{p69_i:02d}.000001 1 statusline_runner.go:1] failed P69M{p69_i} {p69_in}")
    (p69_home / ".gemini" / "antigravity-cli" / "log" / "cli-p69.log").write_text("\n".join(p69_lines) + "\n", encoding="utf-8")
    p69_nat_raw, p69_sl_raw = p69_nat.read_text(encoding="utf-8"), p69_sl.read_text(encoding="utf-8")
    for p69_lk in p69_leaks:
        assert p69_lk not in p69_nat_raw and p69_lk not in p69_sl_raw, p69_lk
    assert all(tok in p69_nat_raw and tok in p69_sl_raw for tok in ("Status: 0xC0000022", "read cli-log failed: PermissionError", "open CLI-RUN retry Trace-2026.log"))
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p69_home)), capture_output=True, text=True, timeout=15))
        p69_revs, p69_rerr = scanner.scan_remote_cli_logs("p69-peer", 0.0)
    assert p69_rerr is None and len(p69_revs) == len(p69_cases)
    p69_agg = scanner.aggregate_events(p69_revs, anonymize=True)
    p69_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p69-peer"], "groups": p69_agg}, anonymize=True))
    for p69_lk in p69_leaks:
        assert p69_lk not in p69_snap_s, p69_lk
    p69_inbox = tmp_path / "p69_inbox"
    p69_inbox.mkdir()
    (p69_inbox / "latest.json").write_text(p69_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p69_inbox))
        for p69_g in p69_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p69_g["fingerprint"]), dry_run=True) == 0
            p69_rep = json.loads(capfd.readouterr().out)
            for p69_lk in p69_leaks:
                assert p69_lk not in p69_rep.get("title", "") and p69_lk not in p69_rep.get("body", ""), (p69_lk, p69_rep)
    with monkeypatch.context() as mp:
        mp.setattr(collector.transport, "run_hc", lambda *_a, **_kw: subprocess.CompletedProcess(["hc"], 0, b'{"machines":[{"name":"fixture-peer","state":" connected "}]}', b""))
        with pytest.raises(collector.transport.FleetDeployError):
            collector.transport.list_machines()
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(tmp_path / "p69_pad_inbox"))
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "p69_pad_err.jsonl"))
        mp.setattr(collector.transport, "list_machines", lambda: [{"name": "fixture-peer", "state": " connected "}])
        p69_psnap = collector.collect_fleet(hours=1.0, include_cli_logs=False)
        assert "fleet-discovery" in p69_psnap["collectionErrors"], p69_psnap
        capfd.readouterr()
        assert collector._cmd_clear(all_fleet=True, anonymize=True) == 1
        p69_cout = json.loads(capfd.readouterr().out)
        assert p69_cout["ok"] is False and "fleet-discovery" in p69_cout["errors"], p69_cout
    for p69_dir, p69_mod, p69_call in (
        (SCRIPTS_DIR, "mcp_stdio_proxy", 'run_stdio_proxy([sys.executable, "-c", child_code], server_prefix="p69")'),
        (REPO_ROOT / "plugins" / "omo-bundle" / "scripts", "bundle_mcp_stdio", 'run_filtered_stdio_proxy([sys.executable, "-c", child_code], {}, "p69")'),
    ):
        p69_done = tmp_path / f"p69_done_{p69_mod}"
        p69_child = f'import json, pathlib, sys\nfor i in range(2500): sys.stdout.write(json.dumps({{"jsonrpc":"2.0","id":i,"result":{{"n":i}}}}) + "\\n")\nsys.stdout.flush()\npathlib.Path({str(p69_done)!r}).write_text("1", encoding="utf-8")'
        p69_h = f"import sys; sys.path.insert(0, {str(p69_dir)!r}); import {p69_mod} as m; child_code = {p69_child!r}; sys.exit(m.{p69_call})"
        p69_pr = subprocess.Popen([sys.executable, "-X", "utf8", "-I", "-c", p69_h], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p69_pr.stdin is not None and p69_pr.stdout is not None and p69_pr.stderr is not None
        import threading as _p69_th
        p69_ev = _p69_th.Event()
        for _ in range(100):
            if p69_done.is_file(): break
            p69_ev.wait(0.02)
        p69_ev.wait(0.25)
        p69_out = p69_pr.stdout.read()
        p69_rc = p69_pr.wait(timeout=5.0)
        p69_err = p69_pr.stderr.read().decode("utf-8", errors="replace")
        p69_pr.stdin.close(); p69_pr.stdout.close(); p69_pr.stderr.close()
        assert p69_rc == 0 and len([ln for ln in p69_out.splitlines() if ln.strip()]) == 2500 and p69_err == "", (p69_mod, p69_rc, p69_err)
        # Never-read stdout case: wait BEFORE reading stdout, proving bounded exit without SIGABRT and guaranteed teardown
        p69_nr = subprocess.Popen([sys.executable, "-X", "utf8", "-I", "-c", p69_h], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p69_nr.stdin is not None and p69_nr.stdout is not None and p69_nr.stderr is not None
        try:
            p69_t0 = time.monotonic()
            p69_nrc = p69_nr.wait(timeout=4.8)
            p69_ndt = time.monotonic() - p69_t0
            p69_nerr = p69_nr.stderr.read().decode("utf-8", errors="replace")
            assert p69_nrc == 1 and p69_ndt < 4.5 and "stdout drain stalled" in p69_nerr and "Traceback" not in p69_nerr, (p69_mod, p69_nrc, p69_ndt, p69_nerr)
        finally:
            if p69_nr.poll() is None:
                p69_nr.kill(); p69_nr.wait(timeout=2.0)
            p69_nr.stdin.close(); p69_nr.stdout.close(); p69_nr.stderr.close()
    # Pass 70 P1-1..P2-6: comma-separated sensitive/host/diagnostic boundaries, whitespace-before-comma, ordinary CLI error punctuation, Windows Computer: host key, centralized canonical machine validation, and single-shot Windows Job Object cleanup
    p70_hc, p70_hcorp = pel.anonymize_host("P70HostCanary"), pel.anonymize_host("P70Host.corp.invalid")
    p70_cases = (
        ("Account Name: Alice, Password: P70PwCanary", "Account Name: <redacted>, Password: <redacted>", ("Alice", "P70PwCanary")),
        ("Account Name: Alice, access_token: P70TokCanary", "Account Name: <redacted>, access_token: <redacted>", ("Alice", "P70TokCanary")),
        ("Account Name: Alice, ComputerName: P70HostCanary", f"Account Name: <redacted>, ComputerName: {p70_hc}", ("Alice", "P70HostCanary")),
        ("Account Name: Alice, UserName: P70UsrCanary", "Account Name: <redacted>, UserName: <redacted>", ("Alice", "P70UsrCanary")),
        ("Account Name: DOE , P70SpaceCanary Status: 0xC0000022", "Account Name: <redacted> Status: 0xC0000022", ("DOE", "P70SpaceCanary")),
        ("Account Name: Alice, WinError 32", "Account Name: <redacted>, WinError 32", ("Alice",)),
        ("Account Name: Alice, Access denied", "Account Name: <redacted>, Access denied", ("Alice",)),
        ("Account Name: Alice, Operation: CreateFile", "Account Name: <redacted>, Operation: CreateFile", ("Alice",)),
        ("could not read: cli-worker retries P70ReadCanary.log failed: PermissionError", "could not read: cli-log failed: PermissionError", ("P70ReadCanary",)),
        ("read cli-worker retries P70ParenCanary.log failed (PermissionError)", "read cli-log failed (PermissionError)", ("P70ParenCanary",)),
        ("read cli-worker retries P70NoSpCanary.log failed:PermissionError", "read cli-log failed:PermissionError", ("P70NoSpCanary",)),
        ("open CLI-RUN retry Trace-2026.log", "open CLI-RUN retry Trace-2026.log", ()),
        ("Computer: P70Host.corp.invalid", f"Computer: {p70_hcorp}", ("P70Host.corp.invalid",)),
        ('{"Computer":"P70Host.corp.invalid"}', '{"Computer": "' + p70_hcorp + '"}', ("P70Host.corp.invalid",)),
    )
    for p70_in, p70_exp, _lks in p70_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p70_in) == p70_exp and fn(p70_exp) == p70_exp, (p70_in, fn(p70_in))
    assert pel._red.sanitize_val({"Computer": "P70Host.corp.invalid"}) == {"Computer": p70_hcorp}
    p70_leaks = [lk for _, _, lks in p70_cases for lk in lks]
    p70_nat, p70_sl, p70_home = tmp_path / "p70_nat.jsonl", tmp_path / "p70_sl.jsonl", tmp_path / "p70_home"
    (p70_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p70_lines = []
    for p70_i, (p70_in, _exp, _) in enumerate(p70_cases):
        pel.log_event("hook_pre_tool", "p70_nat", f"P70M{p70_i} {p70_in}", extra={"Computer": "P70Host.corp.invalid"}, log_path=str(p70_nat))
        sel.log_statusline_event("p70_sl", f"P70M{p70_i} {p70_in}", extra={"Computer": "P70Host.corp.invalid"}, log_path=str(p70_sl))
        p70_lines.append(f"E1225 12:04:{p70_i:02d}.000001 1 statusline_runner.go:1] failed P70M{p70_i} {p70_in}")
    (p70_home / ".gemini" / "antigravity-cli" / "log" / "cli-p70.log").write_text("\n".join(p70_lines) + "\n", encoding="utf-8")
    p70_nat_raw, p70_sl_raw = p70_nat.read_text(encoding="utf-8"), p70_sl.read_text(encoding="utf-8")
    for p70_lk in p70_leaks:
        assert p70_lk not in p70_nat_raw and p70_lk not in p70_sl_raw, p70_lk
    assert all(tok in p70_nat_raw and tok in p70_sl_raw for tok in (p70_hc, p70_hcorp, ", WinError 32", ", Access denied", ", Operation: CreateFile", "open CLI-RUN retry Trace-2026.log"))
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p70_home)), capture_output=True, text=True, timeout=15))
        p70_revs, p70_rerr = scanner.scan_remote_cli_logs("p70-peer", 0.0)
    assert p70_rerr is None and len(p70_revs) == len(p70_cases)
    p70_agg = scanner.aggregate_events(p70_revs, anonymize=True)
    p70_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p70-peer"], "groups": p70_agg}, anonymize=True))
    for p70_lk in p70_leaks:
        assert p70_lk not in p70_snap_s, p70_lk
    p70_inbox = tmp_path / "p70_inbox"
    p70_inbox.mkdir()
    (p70_inbox / "latest.json").write_text(p70_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p70_inbox))
        for p70_g in p70_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p70_g["fingerprint"]), dry_run=True) == 0
            p70_rep = json.loads(capfd.readouterr().out)
            for p70_lk in p70_leaks:
                assert p70_lk not in p70_rep.get("title", "") and p70_lk not in p70_rep.get("body", ""), (p70_lk, p70_rep)
    for p70_bad in (
        [{"name": " fixture-peer ", "state": "connected"}],
        [{"name": "fixture-peer", "state": "connect ed"}],
        [{"name": "peer\x00evil", "state": "connected"}],
        [{"name": "-badflag", "state": "connected"}],
    ):
        with monkeypatch.context() as mp:
            mp.setattr(collector.transport, "run_hc", lambda *_a, _b=p70_bad, **_kw: subprocess.CompletedProcess(["hc"], 0, json.dumps({"machines": _b}).encode("utf-8"), b""))
            with pytest.raises(collector.transport.FleetDeployError):
                collector.transport.list_machines()
        p70_writes: List[Tuple[object, ...]] = []
        with monkeypatch.context() as mp:
            mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(tmp_path / "p70_bad_inbox"))
            mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "p70_bad_err.jsonl"))
            mp.setattr(collector.transport, "list_machines", lambda _b=p70_bad: _b)
            mp.setattr(collector.transport, "remote_write", lambda *a, **_kw: p70_writes.append(a))
            p70_bsnap = collector.collect_fleet(hours=1.0, include_cli_logs=False)
            assert "fleet-discovery" in p70_bsnap["collectionErrors"], (p70_bad, p70_bsnap)
            capfd.readouterr()
            assert collector._cmd_clear(all_fleet=True, anonymize=True) == 1 and p70_writes == []
    import mcp_stdio_proxy as _p70_mp, bundle_mcp_stdio as _p70_bp
    for p70_mod, p70_fn in ((_p70_mp, "run_stdio_proxy"), (_p70_bp, "run_filtered_stdio_proxy")):
        for p70_job, p70_exp_tk in ((12345, 0), (None, 1)):
            for p70_to in (False, True):
                p70_tk: List[int] = []
                p70_jc: List[int] = []
                class _P70Proc:
                    pid = 88888; stdin = io.BytesIO(); stdout = io.BytesIO(b"")
                    def __init__(self) -> None: self._n = 0
                    def poll(self) -> Optional[int]: return 0 if not p70_to else (None if self._n == 0 else 0)
                    def wait(self, timeout: float = 0.0) -> int:
                        self._n += 1
                        if p70_to and self._n == 1: raise subprocess.TimeoutExpired(["x"], timeout)
                        return 0
                    def terminate(self) -> None: return None
                    def kill(self) -> None: return None
                p70_r, p70_w = os.pipe(); os.close(p70_w)
                try:
                    with monkeypatch.context() as mp:
                        mp.setattr(p70_mod.os, "name", "nt")
                        mp.setattr(p70_mod.subprocess, "Popen", lambda *_a, **_kw: _P70Proc())
                        mp.setattr(p70_mod, "_attach_win_job", lambda _p, _j=p70_job: _j)
                        mp.setattr(p70_mod, "_cleanup_win_tree", lambda j, pid, _jc=p70_jc, _tk=p70_tk: (_jc.append(j) if j else _tk.append(pid)))
                        mp.setattr(sys, "stdin", type("_S", (), {"fileno": lambda _s: p70_r})())
                        mp.setattr(sys, "stdout", type("_O", (), {"buffer": io.BytesIO()})())
                        p70_rc = p70_mod.run_stdio_proxy(["x"], server_prefix="p70") if p70_fn == "run_stdio_proxy" else p70_mod.run_filtered_stdio_proxy(["x"], {}, "p70")
                    assert p70_rc == 0 and len(p70_tk) == p70_exp_tk and len(p70_jc) == (1 if p70_job else 0), (p70_fn, p70_job, p70_to, p70_jc, p70_tk)
                finally:
                    os.close(p70_r)
    # Pass 71 P1/P2 regressions: quoted/spaced adjacent credential & machine keys, account-name colon/logon preservation, unbracketed WinError/comma CLI filenames, 802KB decoupled stdout proxy drain, and Win32 _cleanup_win_tree BOOL/finally fallback
    p71_hm = pel.anonymize_host("P71Machine.corp.invalid")
    p71_hc = pel.anonymize_host("P71Comp.corp.invalid")
    p71_cases = (
        ('Account Name: Alice, "Password": "P71QPass"', 'Account Name: <redacted>, "Password": "<redacted>"', ("Alice", "P71QPass")),
        ('Account Name: Alice, "access_token": "P71QTok"', 'Account Name: <redacted>, "access_token": "<redacted>"', ("Alice", "P71QTok")),
        ('Account Name: Alice, "Computer": "P71Comp.corp.invalid"', f'Account Name: <redacted>, "Computer": "{p71_hc}"', ("Alice", "P71Comp.corp.invalid")),
        (r'Account Name: Alice, \"Password\": \"P71EscPass\"', r'Account Name: <redacted>, \"Password\": \"<redacted>\"', ("Alice", "P71EscPass")),
        ("Account Name: DOE, P71NameCanary: WinError 32", "Account Name: <redacted>: WinError 32", ("DOE", "P71NameCanary")),
        ("Account Name: DOE , P71SpaceCanary: Logon failed", "Account Name: <redacted>: Logon failed", ("DOE", "P71SpaceCanary")),
        ("Account Name: Alice, Operation: Access denied", "Account Name: <redacted>, Operation: Access denied", ("Alice",)),
        ("Account Name: Alice, Failed to log on", "Account Name: <redacted>, Failed to log on", ("Alice",)),
        ("read cli-worker retries P71FileA.log failed: WinError 32", "read cli-log failed: WinError 32", ("P71FileA",)),
        ("read cli-worker retries P71FileB.log failed, PermissionError", "read cli-log failed, PermissionError", ("P71FileB",)),
        ("Account Name: Alice, API Key: P71ApiKey", "Account Name: <redacted>, API Key: <redacted>", ("Alice", "P71ApiKey")),
        ("Private Key: P71PrivKey", "Private Key: <redacted>", ("P71PrivKey",)),
        ('{"API Key":"P71JsonApi","Private Key":"P71JsonPriv"}', '{"API Key": "<redacted>", "Private Key": "<redacted>"}', ("P71JsonApi", "P71JsonPriv")),
        ("Account Name: Alice, Access Token: P71AccTok", "Account Name: <redacted>, Access Token: <redacted>", ("Alice", "P71AccTok")),
        ("Machine: P71Machine.corp.invalid", f"Machine: {p71_hm}", ("P71Machine.corp.invalid",)),
        ('{"machine":"P71Machine.corp.invalid","hc_machine":"P71Comp.corp.invalid"}', '{"machine": "' + p71_hm + '", "hc_machine": "' + p71_hc + '"}', ("P71Machine.corp.invalid", "P71Comp.corp.invalid")),
        ('{"machine":"local","machinesScanned":["local"],"state_machine":"idle"}', '{"machine": "local", "machinesScanned": ["local"], "state_machine": "idle"}', ()),
    )
    for p71_in, p71_exp, _p71_lks in p71_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p71_in) == p71_exp and fn(p71_exp) == p71_exp, (p71_in, fn(p71_in))
    assert pel._red.sanitize_val({"API Key": "P71SvApi", "Private Key": "P71SvPriv", "machine": "P71Machine.corp.invalid", "hc_machine": "P71Comp.corp.invalid", "state_machine": "ready", "local_machine": "local"}) == {"API Key": "<redacted>", "Private Key": "<redacted>", "machine": p71_hm, "hc_machine": p71_hc, "state_machine": "ready", "local_machine": "local"}
    p71_leaks = [lk for _, _, lks in p71_cases for lk in lks]
    p71_nat, p71_sl, p71_home = tmp_path / "p71_nat.jsonl", tmp_path / "p71_sl.jsonl", tmp_path / "p71_home"
    (p71_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p71_lines = []
    for p71_i, (p71_in, _exp, _) in enumerate(p71_cases):
        pel.log_event("hook_pre_tool", "p71_nat", f"P71M{p71_i} {p71_in}", extra={"machine": "P71Machine.corp.invalid", "hc_machine": "P71Comp.corp.invalid", "API Key": "P71ExApi"}, log_path=str(p71_nat))
        sel.log_statusline_event("p71_sl", f"P71M{p71_i} {p71_in}", extra={"machine": "P71Machine.corp.invalid", "API Key": "P71ExApi"}, log_path=str(p71_sl))
        p71_lines.append(f"E1225 12:05:{p71_i:02d}.000001 1 statusline_runner.go:1] failed P71M{p71_i} {p71_in}")
    (p71_home / ".gemini" / "antigravity-cli" / "log" / "cli-p71.log").write_text("\n".join(p71_lines) + "\n", encoding="utf-8")
    p71_nat_raw, p71_sl_raw = p71_nat.read_text(encoding="utf-8"), p71_sl.read_text(encoding="utf-8")
    for p71_lk in (*p71_leaks, "P71ExApi"):
        assert p71_lk not in p71_nat_raw and p71_lk not in p71_sl_raw, p71_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p71_home)), capture_output=True, text=True, timeout=15))
        p71_revs, p71_rerr = scanner.scan_remote_cli_logs("p71-peer", 0.0)
    assert p71_rerr is None and len(p71_revs) == len(p71_cases)
    p71_agg = scanner.aggregate_events(p71_revs, anonymize=True)
    p71_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p71-peer"], "groups": p71_agg}, anonymize=True))
    for p71_lk in p71_leaks:
        assert p71_lk not in p71_snap_s, p71_lk
    p71_tail = collector._sanitize_tail_event({"ts": 1700000000.0, "host": "HostA", "os": "windows", "component": "hook", "level": "error", "event": "err", "message": "ok", "extra": {"machine": "P71Machine.corp.invalid", "hc_machine": "P71Comp.corp.invalid", "API Key": "P71ExApi"}}, anonymize=True)
    assert all(lk not in json.dumps(p71_tail) for lk in ("P71Machine.corp.invalid", "P71Comp.corp.invalid", "P71ExApi"))
    p71_inbox = tmp_path / "p71_inbox"
    p71_inbox.mkdir()
    (p71_inbox / "latest.json").write_text(p71_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p71_inbox))
        for p71_g in p71_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p71_g["fingerprint"]), dry_run=True) == 0
            p71_rep = json.loads(capfd.readouterr().out)
            for p71_lk in p71_leaks:
                assert p71_lk not in p71_rep.get("title", "") and p71_lk not in p71_rep.get("body", ""), (p71_lk, p71_rep)
    import threading as _p71_th, time as _p71_tm
    p71_child = "import json, sys\nfor ln in sys.stdin:\n    o = json.loads(ln)\n    sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':o['id'],'result':{'text':'x'*256}}) + '\\n')\nsys.stdout.flush()\n"
    p71_payload = "".join(json.dumps({"jsonrpc": "2.0", "id": i, "method": "ping"}) + "\n" for i in range(2500)).encode("utf-8")
    for p71_mod_n, p71_expr in (
        ("mcp_stdio_proxy", "mcp_stdio_proxy.run_stdio_proxy([sys.executable, '-c', sys.argv[1]], env=os.environ.copy(), drop_unknown_notifications=True, drop_null_id_errors=True, server_prefix='p71')"),
        ("bundle_mcp_stdio", "bundle_mcp_stdio.run_filtered_stdio_proxy([sys.executable, '-c', sys.argv[1]], os.environ.copy(), 'p71')"),
    ):
        p71_runner = f"import os, sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); sys.path.insert(0, {str(REPO_ROOT / 'plugins' / 'omo-bundle' / 'scripts')!r}); import {p71_mod_n}; sys.exit({p71_expr})"
        p71_pd = subprocess.Popen([sys.executable, "-c", p71_runner, p71_child], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p71_pd.stdin is not None and p71_pd.stdout is not None and p71_pd.stderr is not None
        p71_ft = _p71_th.Thread(target=lambda _p=p71_pd: (_p.stdin.write(p71_payload), _p.stdin.close()))
        p71_ft.start(); p71_ft.join(timeout=5.0)
        assert not p71_ft.is_alive()
        _p71_th.Event().wait(0.35)
        p71_out, p71_err = p71_pd.stdout.read(), p71_pd.stderr.read()
        assert p71_pd.wait(timeout=5.0) == 0 and len([ln for ln in p71_out.splitlines() if ln.strip()]) == 2500 and p71_err == b""
        p71_t0 = _p71_tm.monotonic()
        p71_pn = subprocess.Popen([sys.executable, "-c", p71_runner, p71_child], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p71_pn.stdin is not None and p71_pn.stdout is not None and p71_pn.stderr is not None
        p71_pn.stdin.write(p71_payload); p71_pn.stdin.close()
        p71_nrc = p71_pn.wait(timeout=6.0)
        p71_nerr = p71_pn.stderr.read().decode("utf-8", errors="replace")
        p71_pn.stdout.close(); p71_pn.stderr.close()
        assert p71_nrc == 1 and "stdout drain stalled" in p71_nerr and "Traceback" not in p71_nerr and (_p71_tm.monotonic() - p71_t0) < 4.5
    import ctypes as _p71_ct
    for p71_mod in (_p70_mp, _p70_bp):
        for p71_term_r, p71_close_r, p71_exp_tk in ((1, 1, 0), (0, 1, 1), (1, 0, 1), (OSError("t"), 1, 1), (1, OSError("c"), 1)):
            p71_calls = {"close": 0, "tk": 0}
            class _P71Fn:
                def __init__(self, r: object, key: str = "") -> None: self._r, self._k = r, key
                def __call__(self, *_a: object) -> object:
                    if self._k: p71_calls[self._k] += 1
                    if isinstance(self._r, Exception): raise self._r
                    return self._r
            class _P71K32:
                def __init__(self) -> None:
                    self.TerminateJobObject = _P71Fn(p71_term_r)
                    self.CloseHandle = _P71Fn(p71_close_r, "close")
            with monkeypatch.context() as mp:
                mp.setattr(p71_mod.os, "name", "nt")
                mp.setattr(_p71_ct, "WinDLL", lambda *_a, **_kw: _P71K32(), raising=False)
                mp.setattr(p71_mod.subprocess, "run", lambda *_a, **_kw: p71_calls.__setitem__("tk", p71_calls["tk"] + 1))
                p71_mod._cleanup_win_tree(12345, 7777)
            assert p71_calls["close"] == 1 and p71_calls["tk"] == p71_exp_tk, (p71_mod.__name__, p71_term_r, p71_close_r, p71_calls)
    # Pass 72 P1/P2 regressions: canonical spaced credential & camelCase/multi-space identity redaction, Windows CLI error diagnostics & unmatched brackets, logger metadata redaction, strict projected MAX_OUT_BYTES proxy cap, and spaced Windows profile remote_read_checked
    p72_hc = pel.anonymize_host("P72Host.corp.invalid")
    p72_cases = (
        ('Account Name: Alice, "Auth Key": "P72AuthKey"', 'Account Name: <redacted>, "Auth Key": "<redacted>"', ("Alice", "P72AuthKey")),
        ("SSH Key: P72SshKey", "SSH Key: <redacted>", ("P72SshKey",)),
        ("API  Key: P72Sp2Key", "API  Key: <redacted>", ("P72Sp2Key",)),
        ("API\tKey: P72TabKey", "API\tKey: <redacted>", ("P72TabKey",)),
        ("Account  Name: P72Sp2User", "Account  Name: <redacted>", ("P72Sp2User",)),
        ("Computer  Name: P72Host.corp.invalid", f"Computer  Name: {p72_hc}", ("P72Host.corp.invalid",)),
        ("hcMachine: P72Host.corp.invalid", f"hcMachine: {p72_hc}", ("P72Host.corp.invalid",)),
        ("remoteHost: P72Host.corp.invalid", f"remoteHost: {p72_hc}", ("P72Host.corp.invalid",)),
        ("read cli-worker retries P72Dash.log failed - WinError 32", "read cli-log failed - WinError 32", ("P72Dash",)),
        ("read cli-worker retries P72Paren.log failed: (WinError 32)", "read cli-log failed: (WinError 32)", ("P72Paren",)),
        ("read cli-worker retries P72Sys.log failed: The system cannot find the file specified", "read cli-log failed: The system cannot find the file specified", ("P72Sys",)),
        ("[WinError 32] cli-P72[Open.log", "[WinError 32] cli-log", ("P72[Open",)),
        ("[WinError 32] cli-P72]Close.log", "[WinError 32] cli-log", ("P72]Close",)),
        ("localhost:8080", "localhost:8080", ()),
    )
    for p72_in, p72_exp, _p72_lks in p72_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p72_in) == p72_exp and fn(p72_exp) == p72_exp, (p72_in, fn(p72_in))
    assert pel._red.sanitize_val({"SSH Key": "k1", "Auth Key": "k2", "API  Key": "k3", "API\tKey": "k4", "remoteHost": "P72Host.corp.invalid", "hcMachine": "P72Host.corp.invalid", "Account  Name": "P72U", "Computer  Name": "P72Host.corp.invalid", "state_machine": "ok", "machine": "local"}) == {"SSH Key": "<redacted>", "Auth Key": "<redacted>", "API  Key": "<redacted>", "API\tKey": "<redacted>", "remoteHost": p72_hc, "hcMachine": p72_hc, "Account  Name": "<redacted>", "Computer  Name": p72_hc, "state_machine": "ok", "machine": "local"}
    p72_leaks = [lk for _, _, lks in p72_cases for lk in lks]
    p72_nat, p72_sl, p72_home = tmp_path / "p72_nat.jsonl", tmp_path / "p72_sl.jsonl", tmp_path / "p72_home"
    (p72_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p72_lines = []
    for p72_i, (p72_in, _exp, _) in enumerate(p72_cases):
        pel.log_event("mcp:cli-P72MetaComp.log", "Password=P72MetaEv", f"P72M{p72_i} {p72_in}", level="Token=P72MetaLvl", extra={"SSH Key": "P72ExSsh", "remoteHost": "P72Host.corp.invalid"}, log_path=str(p72_nat))
        sel.log_statusline_event("Password=P72SlEv", f"P72M{p72_i} {p72_in}", level="Token=P72SlLvl", extra={"Auth Key": "P72ExAuth", "hcMachine": "P72Host.corp.invalid"}, log_path=str(p72_sl))
        p72_lines.append(f"E1225 12:06:{p72_i:02d}.000001 1 statusline_runner.go:1] failed P72M{p72_i} {p72_in}")
    (p72_home / ".gemini" / "antigravity-cli" / "log" / "cli-p72.log").write_text("\n".join(p72_lines) + "\n", encoding="utf-8")
    p72_nat_raw, p72_sl_raw = p72_nat.read_text(encoding="utf-8"), p72_sl.read_text(encoding="utf-8")
    for p72_lk in (*p72_leaks, "P72MetaComp", "P72MetaEv", "P72MetaLvl", "P72ExSsh", "P72SlEv", "P72SlLvl", "P72ExAuth"):
        assert p72_lk not in p72_nat_raw and p72_lk not in p72_sl_raw, p72_lk
    p72_nrec = json.loads(p72_nat_raw.splitlines()[0])
    p72_srec = json.loads(p72_sl_raw.splitlines()[0])
    assert p72_nrec["level"] == "error" and p72_nrec["fingerprint"] == pel.compute_fingerprint(p72_nrec["component"], p72_nrec["event"], p72_nrec["message"])
    assert p72_srec["level"] == "error" and p72_srec["fingerprint"] == sel._red.compute_fingerprint("statusline", p72_srec["event"], p72_srec["message"])
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p72_home)), capture_output=True, text=True, timeout=15))
        p72_revs, p72_rerr = scanner.scan_remote_cli_logs("p72-peer", 0.0)
    assert p72_rerr is None and len(p72_revs) == len(p72_cases)
    p72_agg = scanner.aggregate_events(p72_revs, anonymize=True)
    p72_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p72-peer"], "groups": p72_agg}, anonymize=True))
    for p72_lk in p72_leaks:
        assert p72_lk not in p72_snap_s, p72_lk
    p72_inbox = tmp_path / "p72_inbox"
    p72_inbox.mkdir()
    (p72_inbox / "latest.json").write_text(p72_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p72_inbox))
        for p72_g in p72_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p72_g["fingerprint"]), dry_run=True) == 0
            p72_rep = json.loads(capfd.readouterr().out)
            for p72_lk in p72_leaks:
                assert p72_lk not in p72_rep.get("title", "") and p72_lk not in p72_rep.get("body", ""), (p72_lk, p72_rep)
    p72_probe = (
        f"import collections, os, sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); sys.path.insert(0, {str(REPO_ROOT / 'plugins' / 'omo-bundle' / 'scripts')!r})\n"
        "peak, cur = [0], [0]; _RD = collections.deque\n"
        "class _TD(_RD):\n"
        "    def append(self, x):\n"
        "        if isinstance(x, bytes):\n"
        "            cur[0] += len(x)\n"
        "            if cur[0] > peak[0]: peak[0] = cur[0]\n"
        "        return super().append(x)\n"
        "    def popleft(self):\n"
        "        v = super().popleft()\n"
        "        if isinstance(v, bytes): cur[0] = max(0, cur[0] - len(v))\n"
        "        return v\n"
        "collections.deque = _TD; m = __import__(sys.argv[1])\n"
        "rc = m.run_stdio_proxy([sys.executable, '-c', sys.argv[2]], env=os.environ.copy(), server_prefix='p72') if sys.argv[1] == 'mcp_stdio_proxy' else m.run_filtered_stdio_proxy([sys.executable, '-c', sys.argv[2]], os.environ.copy(), 'p72')\n"
        "sys.stderr.write(f'PEAK={peak[0]} CAP={m.MAX_OUT_BYTES}\\n'); sys.exit(rc)\n"
    )
    p72_c3x3 = "import json, sys\nfor i in range(3): sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':i,'result':{'t':'a'*(3*1024*1024)}}) + '\\n')\nsys.stdout.flush()\n"
    p72_c1x5 = "import json, sys\nsys.stdout.write(json.dumps({'jsonrpc':'2.0','id':42,'result':{'t':'b'*(5*1024*1024)}}) + '\\n')\nsys.stdout.flush()\n"
    import re as _p72_re
    for p72_mn in ("mcp_stdio_proxy", "bundle_mcp_stdio"):
        p72_pu = subprocess.Popen([sys.executable, "-c", p72_probe, p72_mn, p72_c3x3], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p72_pu.stdin is not None and p72_pu.stdout is not None and p72_pu.stderr is not None
        p72_pu.stdin.close()
        p72_pu.wait(timeout=7.0)
        p72_ue = p72_pu.stderr.read().decode("utf-8", errors="replace")
        p72_pu.stdout.close(); p72_pu.stderr.close()
        p72_um = _p72_re.search(r"PEAK=(\d+) CAP=(\d+)", p72_ue)
        assert p72_um is not None and int(p72_um.group(1)) <= int(p72_um.group(2)), p72_ue
        p72_pr = subprocess.Popen([sys.executable, "-c", p72_probe, p72_mn, p72_c1x5], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p72_pr.stdin is not None and p72_pr.stdout is not None and p72_pr.stderr is not None
        p72_pr.stdin.close()
        p72_ro = p72_pr.stdout.read()
        p72_re = p72_pr.stderr.read().decode("utf-8", errors="replace")
        assert p72_pr.wait(timeout=7.0) == 0
        p72_rm = _p72_re.search(r"PEAK=(\d+) CAP=(\d+)", p72_re)
        assert p72_rm is not None and int(p72_rm.group(1)) <= int(p72_rm.group(2)) and len(json.loads(p72_ro.decode("utf-8"))["result"]["t"]) == 5 * 1024 * 1024
    with monkeypatch.context() as mp:
        mp.setitem(collector.transport._REMOTE_OS_CACHE, "p72-win-sp", "windows")
        mp.setitem(collector.transport._REMOTE_HOME_CACHE, "p72-win-sp", "C:\\Users\\Example User")
        for p72_diag, p72_exp_st in (
            ("hc file read: failed to read C:\\Users\\Example User\\.omo\\logs\\agy-omo-errors.jsonl: The system cannot find the file specified. (os error 2)", "missing"),
            ('hc file read: failed to read "C:\\Users\\Example User\\.omo\\logs\\agy-omo-errors.jsonl": The system cannot find the file specified. (os error 2)', "missing"),
            ("hc file read: no file C:\\Users\\Example User\\.omo\\logs\\agy-omo-errors.jsonl (os error 2)", "missing"),
            ("hc file read: failed to read C:\\Users\\Example User\\.omo\\logs\\other.jsonl: The system cannot find the file specified. (os error 2)", "error"),
            ("hc file read: failed to read C:\\Users\\Example User\\.omo\\logs\\agy-omo-errors.jsonl: Access is denied. (os error 5)", "error"),
        ):
            mp.setattr(collector.transport, "run_hc", lambda argv, _d=p72_diag, **_kw: subprocess.CompletedProcess(argv, 1, b"", _d.encode("utf-8")))
            assert collector.transport.remote_read_checked("p72-win-sp", ".omo/logs/agy-omo-errors.jsonl") == (p72_exp_st, None), p72_diag
    # Pass 73 P1/P2 regressions: dotted credential keys & Access Key ID, hcUser/User ID/connection-string Server & Data Source, OS-error CLI filenames with ] / ;, spaced unquoted Windows/POSIX profile roots, and debug severity preservation
    p73_hs = pel.anonymize_host("P73Srv.corp.invalid")
    p73_cases = (
        ("api.key=P73DotKey", "api.key=<redacted>", ("P73DotKey",)),
        ("Auth.Key=P73AuthDot", "Auth.Key=<redacted>", ("P73AuthDot",)),
        ("Access Key ID: P73Akid", "Access Key ID: <redacted>", ("P73Akid",)),
        ("hcUser: P73HcUser", "hcUser: <redacted>", ("P73HcUser",)),
        ("hc_user=P73HcUser2", "hc_user=<redacted>", ("P73HcUser2",)),
        ("User ID: P73UidVal", "User ID: <redacted>", ("P73UidVal",)),
        ("Server=P73Srv.corp.invalid;User ID=P73ConnUser;Password=P73ConnPass;", f"Server={p73_hs};User ID=<redacted>;Password=<redacted>;", ("P73Srv.corp.invalid", "P73ConnUser", "P73ConnPass")),
        ("Data Source=P73Srv.corp.invalid;Initial Catalog=app;Uid=P73Uid2;Pwd=P73Pwd2;", f"Data Source={p73_hs};Initial Catalog=app;Uid=<redacted>;Pwd=<redacted>;", ("P73Srv.corp.invalid", "P73Uid2", "P73Pwd2")),
        ("Server: nginx started", "Server: nginx started", ()),
        ("Data Source: local cache", "Data Source: local cache", ()),
        ("uid=1000 gid=1000", "uid=1000 gid=1000", ()),
        ("[WinError 32] cli-P73File] Canary.log", "[WinError 32] cli-log", ("P73File", "Canary")),
        ("[WinError 32] cli-P73Bracket] (1).log", "[WinError 32] cli-log", ("P73Bracket",)),
        ("[WinError 32] cli-P73Semi; debug.log", "[WinError 32] cli-log", ("P73Semi",)),
        ("[WinError 32] cli-P73Done.log; next=ok", "[WinError 32] cli-log; next=ok", ("P73Done",)),
        (r"[WinError 5] Access is denied: C:\Users\Example P73Profile", "[WinError 5] Access is denied: ~", ("Example", "P73Profile")),
        ("[Errno 13] Permission denied: /Users/Example P73MacProf", "[Errno 13] Permission denied: ~", ("Example", "P73MacProf")),
        ("[Errno 13] Permission denied: /home/Example P73LinProf", "[Errno 13] Permission denied: ~", ("Example", "P73LinProf")),
    )
    for p73_in, p73_exp, _p73_lks in p73_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p73_in) == p73_exp and fn(p73_exp) == p73_exp, (p73_in, fn(p73_in))
    assert pel._red.sanitize_val({"api.key": "k1", "Auth.Key": "k2", "Access Key ID": "k3", "hcUser": "u1", "hc_user": "u2", "User ID": "u3"}) == {"api.key": "<redacted>", "Auth.Key": "<redacted>", "Access Key ID": "<redacted>", "hcUser": "<redacted>", "hc_user": "<redacted>", "User ID": "<redacted>"}
    p73_leaks = [lk for _, _, lks in p73_cases for lk in lks]
    p73_nat, p73_sl, p73_home = tmp_path / "p73_nat.jsonl", tmp_path / "p73_sl.jsonl", tmp_path / "p73_home"
    (p73_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p73_lines = []
    for p73_i, (p73_in, _exp, _) in enumerate(p73_cases):
        pel.log_event("hook:p73", "p73_ev", f"P73M{p73_i} {p73_in}", level="debug", extra={"api.key": "P73ExKey", "hcUser": "P73ExUser"}, log_path=str(p73_nat))
        sel.log_statusline_event("p73_sl", f"P73M{p73_i} {p73_in}", level="debug", extra={"Auth.Key": "P73SlKey"}, log_path=str(p73_sl))
        p73_lines.append(f"E1225 12:07:{p73_i:02d}.000001 1 statusline_runner.go:1] failed P73M{p73_i} {p73_in}")
    (p73_home / ".gemini" / "antigravity-cli" / "log" / "cli-p73.log").write_text("\n".join(p73_lines) + "\n", encoding="utf-8")
    p73_nat_raw, p73_sl_raw = p73_nat.read_text(encoding="utf-8"), p73_sl.read_text(encoding="utf-8")
    for p73_lk in (*p73_leaks, "P73ExKey", "P73ExUser", "P73SlKey"):
        assert p73_lk not in p73_nat_raw and p73_lk not in p73_sl_raw, p73_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p73_home)), capture_output=True, text=True, timeout=15))
        p73_revs, p73_rerr = scanner.scan_remote_cli_logs("p73-peer", 0.0)
    assert p73_rerr is None and len(p73_revs) == len(p73_cases)
    p73_agg = scanner.aggregate_events(p73_revs, anonymize=True)
    p73_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p73-peer"], "groups": p73_agg}, anonymize=True))
    for p73_lk in p73_leaks:
        assert p73_lk not in p73_snap_s, p73_lk
    p73_inbox = tmp_path / "p73_inbox"
    p73_inbox.mkdir()
    (p73_inbox / "latest.json").write_text(p73_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p73_inbox))
        for p73_g in p73_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p73_g["fingerprint"]), dry_run=True) == 0
            p73_rep = json.loads(capfd.readouterr().out)
            for p73_lk in p73_leaks:
                assert p73_lk not in p73_rep.get("title", "") and p73_lk not in p73_rep.get("body", ""), (p73_lk, p73_rep)
    # P2-5: debug level preserved end-to-end through tail, aggregation, snapshot sanitization, and summary
    for p73_lp in (p73_nat, p73_sl):
        with monkeypatch.context() as mp:
            mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(p73_lp))
            mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(tmp_path / "p73_dbg_inbox"))
            capfd.readouterr()
            assert collector.main(["tail", "--json"]) == 0
            p73_tail_rows = json.loads(capfd.readouterr().out)
            assert p73_tail_rows and all(r["level"] == "debug" for r in p73_tail_rows), p73_tail_rows[:2]
            capfd.readouterr()
            assert collector.main(["summary", "--json", "--no-cli-logs"]) == 0
            p73_sum_groups = json.loads(capfd.readouterr().out)["groups"]
            assert p73_sum_groups and all(g["level"] == "debug" for g in p73_sum_groups), p73_sum_groups[:2]
    # Pass 74 P1/P2 regressions: braced ODBC identities with full connection-string context, embedded second cli- prefix filenames, LOGNAME account redaction, and order-independent max severity across aggregation and snapshot merge
    p74_hs = pel.anonymize_host("P74Odbc.corp.invalid")
    p74_cases = (
        ("Server=P74Odbc.corp.invalid;UID={P74OdbcUser};PWD=P74OdbcPwd;", f"Server={p74_hs};UID=<redacted>;PWD=<redacted>;", ("P74Odbc.corp.invalid", "P74OdbcUser", "P74OdbcPwd")),
        ("Server=P74Odbc.corp.invalid;User ID={P74UidBrace};PWD=P74Pwd2;", f"Server={p74_hs};User ID=<redacted>;PWD=<redacted>;", ("P74Odbc.corp.invalid", "P74UidBrace", "P74Pwd2")),
        ("Server={P74Odbc.corp.invalid};User ID={P74Semi;User};PWD={P74Esc}}Pwd};", f"Server={p74_hs};User ID=<redacted>;PWD=<redacted>;", ("P74Odbc.corp.invalid", "P74Semi", "P74Esc")),
        ("foo=1; token=P74Tok; Server=P74Odbc.corp.invalid;UID={P74MidUser};PWD=P74MidPwd;", f"foo=1; token=<redacted>; Server={p74_hs};UID=<redacted>;PWD=<redacted>;", ("P74Tok", "P74Odbc.corp.invalid", "P74MidUser", "P74MidPwd")),
        ("[WinError 32] cli-P74Private cli-session.log; next=ok", "[WinError 32] cli-log; next=ok", ("P74Private", "cli-session")),
        ("cli-P74Hyphen-cli-session.log", "cli-log", ("P74Hyphen", "cli-session")),
        ("cli-run opened cli-P74Real.log", "cli-run opened cli-log", ("P74Real",)),
        ("LOGNAME=P74LogUser", "LOGNAME=<redacted>", ("P74LogUser",)),
        ('{"LOGNAME": "P74LogJson"}', '{"LOGNAME": "<redacted>"}', ("P74LogJson",)),
    )
    for p74_in, p74_exp, _p74_lks in p74_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p74_in) == p74_exp and fn(p74_exp) == p74_exp, (p74_in, fn(p74_in))
    assert pel._red.sanitize_val({"LOGNAME": "P74SvLog"}) == {"LOGNAME": "<redacted>"}
    p74_leaks = [lk for _, _, lks in p74_cases for lk in lks]
    p74_nat, p74_sl, p74_home = tmp_path / "p74_nat.jsonl", tmp_path / "p74_sl.jsonl", tmp_path / "p74_home"
    (p74_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p74_lines = []
    for p74_i, (p74_in, _exp, _) in enumerate(p74_cases):
        pel.log_event("hook:p74", "p74_ev", f"P74M{p74_i} {p74_in}", extra={"LOGNAME": "P74ExLog"}, log_path=str(p74_nat))
        sel.log_statusline_event("p74_sl", f"P74M{p74_i} {p74_in}", extra={"LOGNAME": "P74SlLog"}, log_path=str(p74_sl))
        p74_lines.append(f"E1225 12:08:{p74_i:02d}.000001 1 statusline_runner.go:1] failed P74M{p74_i} {p74_in}")
    (p74_home / ".gemini" / "antigravity-cli" / "log" / "cli-p74.log").write_text("\n".join(p74_lines) + "\n", encoding="utf-8")
    p74_nat_raw, p74_sl_raw = p74_nat.read_text(encoding="utf-8"), p74_sl.read_text(encoding="utf-8")
    for p74_lk in (*p74_leaks, "P74ExLog", "P74SlLog"):
        assert p74_lk not in p74_nat_raw and p74_lk not in p74_sl_raw, p74_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p74_home)), capture_output=True, text=True, timeout=15))
        p74_revs, p74_rerr = scanner.scan_remote_cli_logs("p74-peer", 0.0)
    assert p74_rerr is None and len(p74_revs) == len(p74_cases)
    p74_agg = scanner.aggregate_events(p74_revs, anonymize=True)
    p74_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p74-peer"], "groups": p74_agg}, anonymize=True))
    for p74_lk in p74_leaks:
        assert p74_lk not in p74_snap_s, p74_lk
    p74_inbox = tmp_path / "p74_inbox"
    p74_inbox.mkdir()
    (p74_inbox / "latest.json").write_text(p74_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p74_inbox))
        for p74_g in p74_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p74_g["fingerprint"]), dry_run=True) == 0
            p74_rep = json.loads(capfd.readouterr().out)
            for p74_lk in p74_leaks:
                assert p74_lk not in p74_rep.get("title", "") and p74_lk not in p74_rep.get("body", ""), (p74_lk, p74_rep)
    # P2-4: order-independent max severity across aggregate_events & merge_local_into_snapshot (logs summary)
    p74_t = time.time()
    p74_edbg = {"ts": p74_t, "host": "local", "machine": "local", "os": "windows", "component": "hook:p74sev", "level": "debug", "event": "sev_ev", "message": "shared sig"}
    p74_eerr = {"ts": p74_t + 1.0, "host": "local", "machine": "local", "os": "windows", "component": "hook:p74sev", "level": "error", "event": "sev_ev", "message": "shared sig"}
    assert scanner.aggregate_events([p74_edbg, p74_eerr], anonymize=True)[0]["level"] == "error"
    assert scanner.aggregate_events([p74_eerr, p74_edbg], anonymize=True)[0]["level"] == "error"
    p74_saved_dbg = {"machinesScanned": ["local"], "totalEvents": 1, "uniqueSignatures": 1, "localLatestTs": p74_t, "localWatermarkCounts": {}, "groups": scanner.aggregate_events([p74_edbg], anonymize=True)}
    p74_m1 = scanner.merge_local_into_snapshot(p74_saved_dbg, [p74_eerr], anonymize=True)
    assert p74_m1["groups"][0]["level"] == "error" and p74_m1["groups"][0]["count"] == 2
    p74_saved_err = {"machinesScanned": ["local"], "totalEvents": 1, "uniqueSignatures": 1, "localLatestTs": p74_t, "localWatermarkCounts": {}, "groups": scanner.aggregate_events([p74_eerr], anonymize=True)}
    p74_m2 = scanner.merge_local_into_snapshot(p74_saved_err, [p74_edbg], anonymize=True)
    assert p74_m2["groups"][0]["level"] == "error" and p74_m2["groups"][0]["count"] == 2
    # Pass 75 P1/P2 regressions: Address= & database URL authority host anonymization, OSError action-verb embedded cli- filenames, write-progress paced drain & incomplete-drain reporting on both proxies, and O(N) dense connection-string caching
    p75_h = pel.anonymize_host("P75Db.corp.invalid")
    p75_cases = (
        ("Address=P75Db.corp.invalid;UID={P75AddrUser};PWD={P75AddrPwd};", f"Address={p75_h};UID=<redacted>;PWD=<redacted>;", ("P75Db.corp.invalid", "P75AddrUser", "P75AddrPwd")),
        ("postgres://P75PgUser:P75PgPwd@P75Db.corp.invalid:5432/app", f"postgres://<redacted>@{p75_h}:5432/app", ("P75PgUser", "P75PgPwd", "P75Db.corp.invalid")),
        ("redis://:P75RedPwd@P75Db.corp.invalid:6379/0", f"redis://<redacted>@{p75_h}:6379/0", ("P75RedPwd", "P75Db.corp.invalid")),
        ("postgres://P75PgUser:P75PgPwd@localhost:5432/app", "postgres://<redacted>@localhost:5432/app", ("P75PgUser", "P75PgPwd")),
        ("OSError: cannot open cli-P75Priv (rotated) cli-session.log", "OSError: cannot open cli-log", ("P75Priv", "cli-session")),
        ("OSError: x; cli-run opened cli-P75Real.log", "OSError: x; cli-run opened cli-log", ("P75Real",)),
    )
    for p75_in, p75_exp, _p75_lks in p75_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p75_in) == p75_exp and fn(p75_exp) == p75_exp, (p75_in, fn(p75_in))
    p75_leaks = [lk for _, _, lks in p75_cases for lk in lks]
    p75_nat, p75_sl, p75_home = tmp_path / "p75_nat.jsonl", tmp_path / "p75_sl.jsonl", tmp_path / "p75_home"
    (p75_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p75_lines = []
    for p75_i, (p75_in, _exp, _) in enumerate(p75_cases):
        pel.log_event("hook:p75", "p75_ev", f"P75M{p75_i} {p75_in}", log_path=str(p75_nat))
        sel.log_statusline_event("p75_sl", f"P75M{p75_i} {p75_in}", log_path=str(p75_sl))
        p75_lines.append(f"E1225 12:09:{p75_i:02d}.000001 1 statusline_runner.go:1] failed P75M{p75_i} {p75_in}")
    (p75_home / ".gemini" / "antigravity-cli" / "log" / "cli-p75.log").write_text("\n".join(p75_lines) + "\n", encoding="utf-8")
    p75_nat_raw, p75_sl_raw = p75_nat.read_text(encoding="utf-8"), p75_sl.read_text(encoding="utf-8")
    for p75_lk in p75_leaks:
        assert p75_lk not in p75_nat_raw and p75_lk not in p75_sl_raw, p75_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p75_home)), capture_output=True, text=True, timeout=15))
        p75_revs, p75_rerr = scanner.scan_remote_cli_logs("p75-peer", 0.0)
    assert p75_rerr is None and len(p75_revs) == len(p75_cases)
    p75_agg = scanner.aggregate_events(p75_revs, anonymize=True)
    p75_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p75-peer"], "groups": p75_agg}, anonymize=True))
    for p75_lk in p75_leaks:
        assert p75_lk not in p75_snap_s, p75_lk
    p75_inbox = tmp_path / "p75_inbox"
    p75_inbox.mkdir()
    (p75_inbox / "latest.json").write_text(p75_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p75_inbox))
        for p75_g in p75_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p75_g["fingerprint"]), dry_run=True) == 0
            p75_rep = json.loads(capfd.readouterr().out)
            for p75_lk in p75_leaks:
                assert p75_lk not in p75_rep.get("title", "") and p75_lk not in p75_rep.get("body", ""), (p75_lk, p75_rep)
    # P2-4: O(N) cached connection-string scaling across 4,000 sensitive fields on one line
    p75_t0 = time.monotonic()
    p75_dense = pel.redact_text("Server=P75Dense.invalid;" * 3998 + "UID=P75DU;PWD=P75DP;")
    assert "P75Dense" not in p75_dense and "P75DU" not in p75_dense and "P75DP" not in p75_dense and (time.monotonic() - p75_t0) < 0.35
    # P1-3: Paced reader (>3.0s total drain while actively reading) delivers all 2,500 frames losslessly with rc=0 and empty stderr
    p75_child = "import json, sys\nfor i in range(2500): sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':i,'result':{'n':i,'text':'x'*256}}) + '\\n')\nsys.stdout.flush()\n"
    for p75_mn, p75_expr in (
        ("mcp_stdio_proxy", "mcp_stdio_proxy.run_stdio_proxy([sys.executable, '-c', sys.argv[1]], env=os.environ.copy(), server_prefix='p75')"),
        ("bundle_mcp_stdio", "bundle_mcp_stdio.run_filtered_stdio_proxy([sys.executable, '-c', sys.argv[1]], os.environ.copy(), 'p75')"),
    ):
        p75_run = f"import os, sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); sys.path.insert(0, {str(REPO_ROOT / 'plugins' / 'omo-bundle' / 'scripts')!r}); import {p75_mn}; sys.exit({p75_expr})"
        p75_p = subprocess.Popen([sys.executable, "-c", p75_run, p75_child], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p75_p.stdin is not None and p75_p.stdout is not None and p75_p.stderr is not None
        p75_p.stdin.close()
        _p71_th.Event().wait(0.25)
        p75_chunks: List[bytes] = []
        while True:
            p75_b = p75_p.stdout.read(8192)
            if not p75_b: break
            p75_chunks.append(p75_b)
            _p71_th.Event().wait(0.04)
        p75_rc = p75_p.wait(timeout=5.0)
        p75_err = p75_p.stderr.read().decode("utf-8", errors="replace")
        p75_p.stdout.close(); p75_p.stderr.close()
        p75_raw = b"".join(p75_chunks)
        assert p75_rc == 0 and len([ln for ln in p75_raw.splitlines() if ln.strip()]) == 2500 and p75_err == "", (p75_mn, p75_rc, len(p75_raw), p75_err)
    # Pass 76 P1 regressions: multi-host DB URLs, OS-error clause boundary cli- filenames, thread-safe call-local connection-context cache, and 4KB-sliced single-frame paced drain + post-stdin-EOF 20k-frame progress wait
    p76_h1, p76_h2 = pel.anonymize_host("p76-one.invalid"), pel.anonymize_host("p76-two.invalid")
    p76_cases = (
        ("postgresql://p76-one.invalid:5432,p76-two.invalid:5433/app", f"postgresql://{p76_h1}:5432,{p76_h2}:5433/app", ("p76-one.invalid", "p76-two.invalid")),
        ("mongodb://localhost:27017,p76-two.invalid:27018/db", f"mongodb://localhost:27017,{p76_h2}:27018/db", ("p76-two.invalid",)),
        ("OSError: lock held; cannot open cli-P76Priv (rotated) cli-session.log", "OSError: lock held; cannot open cli-log", ("P76Priv", "cli-session")),
    )
    for p76_in, p76_exp, _p76_lks in p76_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p76_in) == p76_exp and fn(p76_exp) == p76_exp, (p76_in, fn(p76_in))
    p76_leaks = [lk for _, _, lks in p76_cases for lk in lks]
    p76_nat, p76_sl, p76_home = tmp_path / "p76_nat.jsonl", tmp_path / "p76_sl.jsonl", tmp_path / "p76_home"
    (p76_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p76_lines = []
    for p76_i, (p76_in, _exp, _) in enumerate(p76_cases):
        pel.log_event("hook:p76", "p76_ev", f"P76M{p76_i} {p76_in}", log_path=str(p76_nat))
        sel.log_statusline_event("p76_sl", f"P76M{p76_i} {p76_in}", log_path=str(p76_sl))
        p76_lines.append(f"E1225 12:10:{p76_i:02d}.000001 1 statusline_runner.go:1] failed P76M{p76_i} {p76_in}")
    (p76_home / ".gemini" / "antigravity-cli" / "log" / "cli-p76.log").write_text("\n".join(p76_lines) + "\n", encoding="utf-8")
    p76_nat_raw, p76_sl_raw = p76_nat.read_text(encoding="utf-8"), p76_sl.read_text(encoding="utf-8")
    for p76_lk in p76_leaks:
        assert p76_lk not in p76_nat_raw and p76_lk not in p76_sl_raw, p76_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p76_home)), capture_output=True, text=True, timeout=15))
        p76_revs, p76_rerr = scanner.scan_remote_cli_logs("p76-peer", 0.0)
    assert p76_rerr is None and len(p76_revs) == len(p76_cases)
    p76_agg = scanner.aggregate_events(p76_revs, anonymize=True)
    p76_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p76-peer"], "groups": p76_agg}, anonymize=True))
    for p76_lk in p76_leaks:
        assert p76_lk not in p76_snap_s, p76_lk
    p76_inbox = tmp_path / "p76_inbox"
    p76_inbox.mkdir()
    (p76_inbox / "latest.json").write_text(p76_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p76_inbox))
        for p76_g in p76_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p76_g["fingerprint"]), dry_run=True) == 0
            p76_rep = json.loads(capfd.readouterr().out)
            for p76_lk in p76_leaks:
                assert p76_lk not in p76_rep.get("title", "") and p76_lk not in p76_rep.get("body", ""), (p76_lk, p76_rep)
    # P1-3: Concurrent thread-safe connection-context caching (0 leaks across interleaved calls)
    p76_orig_sw, p76_race_leaks = sys.getswitchinterval(), [0]
    sys.setswitchinterval(0.00001)
    def _p76_w(tid: int) -> None:
        for _ in range(500):
            if tid % 2 == 0:
                r = pel.redact_text("Address=P76RaceHost.invalid;UID=P76RaceU;PWD=P76RaceP;")
                if "P76RaceHost" in r or "P76RaceU" in r or "P76RaceP" in r: p76_race_leaks[0] += 1
            else:
                pel.redact_text("Address=PlainNonConn; other=1")
    try:
        p76_ths = [_p71_th.Thread(target=_p76_w, args=(ti,)) for ti in range(4)]
        for th in p76_ths: th.start()
        for th in p76_ths: th.join()
    finally:
        sys.setswitchinterval(p76_orig_sw)
    assert p76_race_leaks[0] == 0
    # P1-4: Single giant frame with 2KB paced reads (>4s) & 20,000-frame post-stdin-EOF (>3.5s) on both proxies
    import concurrent.futures as _p76_cf
    p76_single = "import json, sys\nsys.stdout.write(json.dumps({'jsonrpc':'2.0','id':1,'result':{'blob':'x'*300000}}) + '\\n'); sys.stdout.flush()\n"
    p76_many = "import json, sys, threading\nsys.stdin.read()\nfor i in range(20000):\n    sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':i,'result':{'n':i}}) + '\\n')\n    if i % 500 == 499: sys.stdout.flush(); threading.Event().wait(0.085)\nsys.stdout.flush()\n"
    def _p76_run(spec: Tuple[str, str, str]) -> Tuple[str, str, int, int, str]:
        kind, mn, expr = spec
        rn = f"import os, sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); sys.path.insert(0, {str(REPO_ROOT / 'plugins' / 'omo-bundle' / 'scripts')!r}); import {mn}; sys.exit({expr})"
        if kind == "single":
            p = subprocess.Popen([sys.executable, "-c", rn, p76_single], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            assert p.stdin is not None and p.stdout is not None and p.stderr is not None
            p.stdin.close(); chs: List[bytes] = []; t_p76 = time.monotonic()
            while (b := p.stdout.read(2048)):
                chs.append(b); rem_w = (t_p76 + len(chs) * 0.03) - time.monotonic()
                if rem_w > 0: _p71_th.Event().wait(rem_w)
            rc, err = p.wait(timeout=6.0), p.stderr.read().decode("utf-8", errors="replace")
            p.stdout.close(); p.stderr.close()
            return (kind, mn, rc, len(json.loads(b"".join(chs).decode("utf-8"))["result"]["blob"]), err)
        p = subprocess.Popen([sys.executable, "-c", rn, p76_many], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p.stdin is not None and p.stdout is not None and p.stderr is not None
        p.stdin.close(); raw = p.stdout.read()
        rc, err = p.wait(timeout=10.0), p.stderr.read().decode("utf-8", errors="replace")
        p.stdout.close(); p.stderr.close()
        return (kind, mn, rc, len([ln for ln in raw.splitlines() if ln.strip()]), err)
    p76_specs = [
        ("single", "mcp_stdio_proxy", "mcp_stdio_proxy.run_stdio_proxy([sys.executable, '-c', sys.argv[1]], env=os.environ.copy(), server_prefix='p76')"),
        ("single", "bundle_mcp_stdio", "bundle_mcp_stdio.run_filtered_stdio_proxy([sys.executable, '-c', sys.argv[1]], os.environ.copy(), 'p76')"),
        ("many", "mcp_stdio_proxy", "mcp_stdio_proxy.run_stdio_proxy([sys.executable, '-c', sys.argv[1]], env=os.environ.copy(), server_prefix='p76')"),
        ("many", "bundle_mcp_stdio", "bundle_mcp_stdio.run_filtered_stdio_proxy([sys.executable, '-c', sys.argv[1]], os.environ.copy(), 'p76')"),
    ]
    with _p76_cf.ThreadPoolExecutor(max_workers=4) as _ex:
        for p76_r in _ex.map(_p76_run, p76_specs):
            assert p76_r[2] == 0 and p76_r[4] == "" and p76_r[3] == (300000 if p76_r[0] == "single" else 20000), p76_r
    # Pass 77 P1 regressions: contracted/gerund file-op CLI clauses, network diagnostic hostnames across all 6 surfaces, raw-read chunked single-line + forced-kill non-zero diagnostic, and open-stdin stalled-write watchdog on both proxies
    p77_h = pel.anonymize_host("P77Diag.internal")
    p77_hdb = pel.anonymize_host("db-host")
    p77_cases = (
        ("OSError: x; couldn't open cli-P77Priv (rotated) cli-session.log", "OSError: x; couldn't open cli-log", ("P77Priv", "cli-session")),
        ("OSError: x; can't open cli-P77Priv2 (rotated) cli-session.log", "OSError: x; can't open cli-log", ("P77Priv2", "cli-session")),
        ("OSError: x; error opening cli-P77Priv3 (rotated) cli-session.log", "OSError: x; error opening cli-log", ("P77Priv3", "cli-session")),
        ("OSError: x; failed opening file cli-P77Priv4 (rotated) cli-session.log", "OSError: x; failed opening file cli-log", ("P77Priv4", "cli-session")),
        ("OSError: x; cli-run opened cli-P77Real.log", "OSError: x; cli-run opened cli-log", ("P77Real",)),
        ("cli-run failed opening other.log: PermissionError", "cli-run failed opening other.log: PermissionError", ()),
        ("dial tcp P77Diag.internal:5432: connect: connection refused", f"dial tcp {p77_h}:5432: connect: connection refused", ("P77Diag.internal",)),
        ("dial tcp4 127.0.0.1:5432: connect: connection refused", "dial tcp4 127.0.0.1:5432: connect: connection refused", ()),
        ("dial tcp localhost:5432: connect: connection refused", "dial tcp localhost:5432: connect: connection refused", ()),
        ("dial tcp 10.42.7.5:5432: connect: connection refused", "dial tcp <private-ip>:5432: connect: connection refused", ("10.42.7.5",)),
        ("dial tcp db-host:5432: connect: connection refused", f"dial tcp {p77_hdb}:5432: connect: connection refused", ("db-host",)),
        ("read tcp 10.42.7.5:51234->P77Diag.internal:5432: i/o timeout", f"read tcp <private-ip>:51234->{p77_h}:5432: i/o timeout", ("10.42.7.5", "P77Diag.internal")),
        ("dial tcp: lookup P77Diag.internal: no such host", f"dial tcp: lookup {p77_h}: no such host", ("P77Diag.internal",)),
        ("ssh: connect to host P77Diag.internal port 22: Connection refused", f"ssh: connect to host {p77_h} port 22: Connection refused", ("P77Diag.internal",)),
        ("Error: getaddrinfo ENOTFOUND P77Diag.internal", f"Error: getaddrinfo ENOTFOUND {p77_h}", ("P77Diag.internal",)),
        ("cannot connect to P77Diag.internal:443", f"cannot connect to {p77_h}:443", ("P77Diag.internal",)),
    )
    for p77_in, p77_exp, _p77_lks in p77_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p77_in) == p77_exp and fn(p77_exp) == p77_exp, (p77_in, fn(p77_in))
    p77_leaks = [lk for _, _, lks in p77_cases for lk in lks]
    p77_nat, p77_sl, p77_home = tmp_path / "p77_nat.jsonl", tmp_path / "p77_sl.jsonl", tmp_path / "p77_home"
    (p77_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p77_lines = []
    for p77_i, (p77_in, _exp, _) in enumerate(p77_cases):
        pel.log_event("hook:p77", "p77_ev", f"P77M{p77_i} {p77_in}", log_path=str(p77_nat))
        sel.log_statusline_event("p77_sl", f"P77M{p77_i} {p77_in}", log_path=str(p77_sl))
        p77_lines.append(f"E1225 12:11:{p77_i:02d}.000001 1 statusline_runner.go:1] failed P77M{p77_i} {p77_in}")
    (p77_home / ".gemini" / "antigravity-cli" / "log" / "cli-p77.log").write_text("\n".join(p77_lines) + "\n", encoding="utf-8")
    p77_nat_raw, p77_sl_raw = p77_nat.read_text(encoding="utf-8"), p77_sl.read_text(encoding="utf-8")
    for p77_lk in p77_leaks:
        assert p77_lk not in p77_nat_raw and p77_lk not in p77_sl_raw, p77_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p77_home)), capture_output=True, text=True, timeout=15))
        p77_revs, p77_rerr = scanner.scan_remote_cli_logs("p77-peer", 0.0)
    assert p77_rerr is None and len(p77_revs) == len(p77_cases)
    p77_agg = scanner.aggregate_events(p77_revs, anonymize=True)
    p77_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p77-peer"], "groups": p77_agg}, anonymize=True))
    for p77_lk in p77_leaks:
        assert p77_lk not in p77_snap_s, p77_lk
    p77_inbox = tmp_path / "p77_inbox"
    p77_inbox.mkdir()
    (p77_inbox / "latest.json").write_text(p77_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p77_inbox))
        for p77_g in p77_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p77_g["fingerprint"]), dry_run=True) == 0
            p77_rep = json.loads(capfd.readouterr().out)
            for p77_lk in p77_leaks:
                assert p77_lk not in p77_rep.get("title", "") and p77_lk not in p77_rep.get("body", ""), (p77_lk, p77_rep)
    # P1-3 & P1-4 proxy checks (parallel): forced SIGTERM exit-0 -> non-zero + diagnostic, chunked single-line >3.5s -> lossless rc=0, open-stdin 805KB stalled -> bounded non-zero + diagnostic, idle open-stdin stays alive
    p77_c_sig0 = "import signal, sys, threading\nsignal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\nsys.stdin.readline(); threading.Event().wait(3.65)\nsys.stdout.write('{\"jsonrpc\":\"2.0\",\"id\":7,\"result\":\"ok\"}\\n'); sys.stdout.flush()\n"
    p77_c_chunk = "import sys, threading\nsys.stdin.readline(); sys.stdout.write('{\"jsonrpc\":\"2.0\",\"id\":8,\"result\":\"'); sys.stdout.flush()\nfor _ in range(20): threading.Event().wait(0.2); sys.stdout.write('a'*1024); sys.stdout.flush()\nsys.stdout.write('\"}\\n'); sys.stdout.flush()\n"
    p77_c_openstall = "import json, sys\nfor i in range(2500): sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':i,'result':{'n':i,'text':'x'*256}}) + '\\n')\nsys.stdout.flush(); sys.stdin.read()\n"
    p77_c_alive = "import sys\nsys.stdout.write('{\"jsonrpc\":\"2.0\",\"id\":1,\"result\":\"ok\"}\\n'); sys.stdout.flush()\nif sys.stdin.readline(): sys.stdout.write('{\"jsonrpc\":\"2.0\",\"id\":2,\"result\":\"pong\"}\\n'); sys.stdout.flush()\n"
    def _p77_run(spec: Tuple[str, str, str]) -> Tuple[str, str, int, int, float, str]:
        kind, mn, expr = spec
        rn = f"import os, sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); sys.path.insert(0, {str(REPO_ROOT / 'plugins' / 'omo-bundle' / 'scripts')!r}); import {mn}; sys.exit({expr})"
        t0 = time.monotonic()
        if kind == "sig0":
            p = subprocess.Popen([sys.executable, "-c", rn, p77_c_sig0], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            assert p.stdin is not None and p.stdout is not None and p.stderr is not None
            p.stdin.write(b'{"jsonrpc":"2.0","id":7,"method":"slow"}\n'); p.stdin.flush(); p.stdin.close()
            raw, rc, err = p.stdout.read(), p.wait(timeout=6.0), p.stderr.read().decode("utf-8", errors="replace")
            p.stdout.close(); p.stderr.close()
            return (kind, mn, rc, len(raw), time.monotonic() - t0, err)
        if kind == "chunk":
            p = subprocess.Popen([sys.executable, "-c", rn, p77_c_chunk], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            assert p.stdin is not None and p.stdout is not None and p.stderr is not None
            p.stdin.write(b'{"jsonrpc":"2.0","id":8,"method":"stream"}\n'); p.stdin.flush(); p.stdin.close()
            raw, rc, err = p.stdout.read(), p.wait(timeout=8.0), p.stderr.read().decode("utf-8", errors="replace")
            p.stdout.close(); p.stderr.close()
            return (kind, mn, rc, len(json.loads(raw.decode("utf-8"))["result"]), time.monotonic() - t0, err)
        if kind == "openstall":
            p = subprocess.Popen([sys.executable, "-c", rn, p77_c_openstall], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            assert p.stdin is not None and p.stdout is not None and p.stderr is not None
            rc, dt, err = p.wait(timeout=5.0), time.monotonic() - t0, p.stderr.read().decode("utf-8", errors="replace")
            p.stdin.close(); p.stdout.close(); p.stderr.close()
            return (kind, mn, rc, 0, dt, err)
        p = subprocess.Popen([sys.executable, "-c", rn, p77_c_alive], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p.stdin is not None and p.stdout is not None and p.stderr is not None
        r1 = p.stdout.readline(); _p71_th.Event().wait(3.2)
        assert p.poll() is None, (mn, p.poll())
        p.stdin.write(b'{"jsonrpc":"2.0","id":2,"method":"ping"}\n'); p.stdin.flush(); p.stdin.close()
        r2, rc, err = p.stdout.readline(), p.wait(timeout=3.0), p.stderr.read().decode("utf-8", errors="replace")
        p.stdout.close(); p.stderr.close()
        return (kind, mn, rc, len(r1) + len(r2), time.monotonic() - t0, err)
    p77_specs = [
        (k, mn, expr)
        for k in ("sig0", "chunk", "openstall", "alive")
        for mn, expr in (
            ("mcp_stdio_proxy", "mcp_stdio_proxy.run_stdio_proxy([sys.executable, '-c', sys.argv[1]], env=os.environ.copy(), server_prefix='p77')"),
            ("bundle_mcp_stdio", "bundle_mcp_stdio.run_filtered_stdio_proxy([sys.executable, '-c', sys.argv[1]], os.environ.copy(), 'p77')"),
        )
    ]
    with _p76_cf.ThreadPoolExecutor(max_workers=8) as _ex77:
        for p77_r in _ex77.map(_p77_run, p77_specs):
            k77, _m77, rc77, sz77, dt77, err77 = p77_r
            if k77 == "sig0": assert rc77 != 0 and dt77 < 4.5 and "forced shutdown" in err77, p77_r
            elif k77 == "chunk": assert rc77 == 0 and sz77 == 20480 and err77 == "", p77_r
            elif k77 == "openstall": assert rc77 != 0 and dt77 < 4.5 and "stdout drain stalled" in err77, p77_r
            else: assert rc77 == 0 and sz77 > 60 and err77 == "", p77_r
    # Pass 78 P1 regressions: omitted gerunds & compound file descriptors, single-label/trailing-dot DNS & resolver endpoints across all 6 surfaces, deep-JSON RecursionError safety & pump-failure propagation on both proxies
    p78_hs, p78_hfq, p78_hdot = pel.anonymize_host("P78Single"), pel.anonymize_host("P78Host.internal"), pel.anonymize_host("P78Host.internal.")
    p78_hres, p78_hresd = pel.anonymize_host("P78Resolver.internal"), pel.anonymize_host("P78Resolver.internal.")
    p78_cases = (
        ("OSError: x; error renaming cli-P78Ren (rotated) cli-session.log", "OSError: x; error renaming cli-log", ("P78Ren", "cli-session")),
        ("OSError: x; failed to open log file cli-P78LogF (rotated) cli-session.log", "OSError: x; failed to open log file cli-log", ("P78LogF", "cli-session")),
        ("OSError: x; error reading the old log file cli-P78Old (rotated) cli-session.log", "OSError: x; error reading the old log file cli-log", ("P78Old", "cli-session")),
        ("dial tcp: lookup P78Single: no such host", f"dial tcp: lookup {p78_hs}: no such host", ("P78Single",)),
        ("dial tcp: lookup P78Host.internal on P78Resolver.internal:53: no such host", f"dial tcp: lookup {p78_hfq} on {p78_hres}:53: no such host", ("P78Host.internal", "P78Resolver.internal")),
        ("dial tcp: lookup P78Host.internal. on P78Resolver.internal.:53: no such host", f"dial tcp: lookup {p78_hfq}. on {p78_hresd}:53: no such host", ("P78Host.internal", "P78Resolver.internal")),
        ("getaddrinfo ENOTFOUND P78Single", f"getaddrinfo ENOTFOUND {p78_hs}", ("P78Single",)),
        ("ssh: Could not resolve hostname P78Single: Name or service not known", f"ssh: Could not resolve hostname {p78_hs}: Name or service not known", ("P78Single",)),
        ("NameResolutionError: Failed to resolve 'P78Single' ([Errno 8] nodename nor servname provided)", f"NameResolutionError: Failed to resolve '{p78_hs}' ([Errno 8] nodename nor servname provided)", ("P78Single",)),
        ("lookup key: not found", "lookup key: not found", ()),
    )
    for p78_in, p78_exp, _p78_lks in p78_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p78_in) == p78_exp and fn(p78_exp) == p78_exp, (p78_in, fn(p78_in))
    p78_leaks = [lk for _, _, lks in p78_cases for lk in lks]
    p78_nat, p78_sl, p78_home = tmp_path / "p78_nat.jsonl", tmp_path / "p78_sl.jsonl", tmp_path / "p78_home"
    (p78_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p78_lines = []
    for p78_i, (p78_in, _exp, _) in enumerate(p78_cases):
        pel.log_event("hook:p78", "p78_ev", f"P78M{p78_i} {p78_in}", log_path=str(p78_nat))
        sel.log_statusline_event("p78_sl", f"P78M{p78_i} {p78_in}", log_path=str(p78_sl))
        p78_lines.append(f"E1225 12:12:{p78_i:02d}.000001 1 statusline_runner.go:1] failed P78M{p78_i} {p78_in}")
    (p78_home / ".gemini" / "antigravity-cli" / "log" / "cli-p78.log").write_text("\n".join(p78_lines) + "\n", encoding="utf-8")
    p78_nat_raw, p78_sl_raw = p78_nat.read_text(encoding="utf-8"), p78_sl.read_text(encoding="utf-8")
    for p78_lk in p78_leaks:
        assert p78_lk not in p78_nat_raw and p78_lk not in p78_sl_raw, p78_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p78_home)), capture_output=True, text=True, timeout=15))
        p78_revs, p78_rerr = scanner.scan_remote_cli_logs("p78-peer", 0.0)
    assert p78_rerr is None and len(p78_revs) == len(p78_cases)
    p78_agg = scanner.aggregate_events(p78_revs, anonymize=True)
    p78_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p78-peer"], "groups": p78_agg}, anonymize=True))
    for p78_lk in p78_leaks:
        assert p78_lk not in p78_snap_s, p78_lk
    p78_inbox = tmp_path / "p78_inbox"
    p78_inbox.mkdir()
    (p78_inbox / "latest.json").write_text(p78_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p78_inbox))
        for p78_g in p78_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p78_g["fingerprint"]), dry_run=True) == 0
            p78_rep = json.loads(capfd.readouterr().out)
            for p78_lk in p78_leaks:
                assert p78_lk not in p78_rep.get("title", "") and p78_lk not in p78_rep.get("body", ""), (p78_lk, p78_rep)
    p78_deep = b'{"jsonrpc":"2.0","id":7,"result":{"structuredContent":{"rows":' + (b"[" * 1100) + b"1" + (b"]" * 1100) + b"}}}\n"
    p78_norm = b'{"jsonrpc":"2.0","id":8,"result":{"ok":true}}\n'
    p78_pay = p78_deep + p78_norm
    p78_echo = "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read()); sys.stdout.buffer.flush()"
    p78_pys = [p for p in ("/usr/bin/python3", sys.executable) if os.path.isfile(p)]
    for p78_py in dict.fromkeys(p78_pys):
        for p78_mn, p78_expr, p78_flt in (
            ("mcp_stdio_proxy", "mcp_stdio_proxy.run_stdio_proxy([sys.executable, '-c', sys.argv[1]], env=os.environ.copy(), drop_unknown_notifications=True, drop_null_id_errors=True, server_prefix='p78')", "filter_server_line"),
            ("bundle_mcp_stdio", "bundle_mcp_stdio.run_filtered_stdio_proxy([sys.executable, '-c', sys.argv[1]], os.environ.copy(), 'p78')", "_filter_server"),
        ):
            p78_rn = f"import os, sys; sys.path[:0] = [{str(SCRIPTS_DIR)!r}, {str(REPO_ROOT / 'plugins' / 'omo-bundle' / 'scripts')!r}]; import {p78_mn}; sys.exit({p78_expr})"
            p78_ok = subprocess.run([p78_py, "-B", "-I", "-c", p78_rn, p78_echo], input=p78_pay, capture_output=True, timeout=10)
            assert p78_ok.returncode == 0 and p78_ok.stdout == p78_pay and p78_ok.stderr == b"", (p78_py, p78_mn, p78_ok.returncode, len(p78_ok.stdout), p78_ok.stderr)
            p78_boom = f"import os, sys; sys.path[:0] = [{str(SCRIPTS_DIR)!r}, {str(REPO_ROOT / 'plugins' / 'omo-bundle' / 'scripts')!r}]; import {p78_mn}; {p78_mn}.{p78_flt} = lambda *a, **k: (_ for _ in ()).throw(RuntimeError('boom')); sys.exit({p78_expr})"
            p78_rb = subprocess.run([p78_py, "-B", "-I", "-c", p78_boom, p78_echo], input=p78_norm, capture_output=True, timeout=10)
            assert p78_rb.returncode != 0 and b"stdout drain stalled" in p78_rb.stderr, (p78_py, p78_mn, p78_rb.returncode, p78_rb.stderr)
    # Pass 79 P1 regressions: prepositional file-op clauses & descriptor suffixes, quoted host/proxy/ping diagnostics across all 6 surfaces, and injected EIO reader failure propagation on both proxies
    p79_ho, p79_hp, p79_hq, p79_hg = pel.anonymize_host("P79Other"), pel.anonymize_host("P79Proxy.internal"), pel.anonymize_host("P79Quoted"), pel.anonymize_host("P79Ping")
    p79_cases = (
        ("OSError: x; failed to write to cli-P79Wr (rotated) cli-session.log", "OSError: x; failed to write to cli-log", ("P79Wr", "cli-session")),
        ("OSError: x; error writing to log file cli-P79Wlf (rotated) cli-session.log", "OSError: x; error writing to log file cli-log", ("P79Wlf", "cli-session")),
        ("OSError: x; failed to open log file at cli-P79Oat (rotated) cli-session.log", "OSError: x; failed to open log file at cli-log", ("P79Oat", "cli-session")),
        ("OSError: x; failed to rename cli-P79Src (1).log to cli-P79Dst (2) cli-session.log", "OSError: x; failed to rename cli-log to cli-log", ("P79Src", "P79Dst", "cli-session")),
        ("Failed to resolve host 'P79Other'", f"Failed to resolve host '{p79_ho}'", ("P79Other",)),
        ("curl: (5) Could not resolve proxy: P79Proxy.internal", f"curl: (5) Could not resolve proxy: {p79_hp}", ("P79Proxy.internal",)),
        ('ssh: Could not resolve hostname "P79Quoted": Name or service not known', f'ssh: Could not resolve hostname "{p79_hq}": Name or service not known', ("P79Quoted",)),
        ("Ping request could not find host P79Ping. Please check the name and try again.", f"Ping request could not find host {p79_hg}. Please check the name and try again.", ("P79Ping",)),
        ("Ping request could not find host localhost. Please check.", "Ping request could not find host localhost. Please check.", ()),
        ("curl: (5) Could not resolve proxy: 10.0.0.2:8080", "curl: (5) Could not resolve proxy: <private-ip>:8080", ("10.0.0.2",)),
        ("Failed to resolve conflict", "Failed to resolve conflict", ()),
    )
    for p79_in, p79_exp, _p79_lks in p79_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p79_in) == p79_exp and fn(p79_exp) == p79_exp, (p79_in, fn(p79_in))
    p79_leaks = [lk for _, _, lks in p79_cases for lk in lks]
    p79_nat, p79_sl, p79_home = tmp_path / "p79_nat.jsonl", tmp_path / "p79_sl.jsonl", tmp_path / "p79_home"
    (p79_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p79_lines = []
    for p79_i, (p79_in, _exp, _) in enumerate(p79_cases):
        pel.log_event("hook:p79", "p79_ev", f"P79M{p79_i} {p79_in}", log_path=str(p79_nat))
        sel.log_statusline_event("p79_sl", f"P79M{p79_i} {p79_in}", log_path=str(p79_sl))
        p79_lines.append(f"E1225 12:13:{p79_i:02d}.000001 1 statusline_runner.go:1] failed P79M{p79_i} {p79_in}")
    (p79_home / ".gemini" / "antigravity-cli" / "log" / "cli-p79.log").write_text("\n".join(p79_lines) + "\n", encoding="utf-8")
    p79_nat_raw, p79_sl_raw = p79_nat.read_text(encoding="utf-8"), p79_sl.read_text(encoding="utf-8")
    for p79_lk in p79_leaks:
        assert p79_lk not in p79_nat_raw and p79_lk not in p79_sl_raw, p79_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p79_home)), capture_output=True, text=True, timeout=15))
        p79_revs, p79_rerr = scanner.scan_remote_cli_logs("p79-peer", 0.0)
    assert p79_rerr is None and len(p79_revs) == len(p79_cases)
    p79_agg = scanner.aggregate_events(p79_revs, anonymize=True)
    p79_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p79-peer"], "groups": p79_agg}, anonymize=True))
    for p79_lk in p79_leaks:
        assert p79_lk not in p79_snap_s, p79_lk
    p79_inbox = tmp_path / "p79_inbox"
    p79_inbox.mkdir()
    (p79_inbox / "latest.json").write_text(p79_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p79_inbox))
        for p79_g in p79_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p79_g["fingerprint"]), dry_run=True) == 0
            p79_rep = json.loads(capfd.readouterr().out)
            for p79_lk in p79_leaks:
                assert p79_lk not in p79_rep.get("title", "") and p79_lk not in p79_rep.get("body", ""), (p79_lk, p79_rep)
    p79_ping_req = b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n'
    p79_ping_child = 'import sys\nif sys.stdin.readline(): sys.stdout.write(\'{"jsonrpc":"2.0","id":1,"result":{}}\\n\'); sys.stdout.flush()\n'
    for p79_py in dict.fromkeys(p78_pys):
        for p79_mn, p79_expr in (
            ("mcp_stdio_proxy", "mcp_stdio_proxy.run_stdio_proxy([sys.executable, '-c', sys.argv[1]], env=os.environ.copy(), server_prefix='p79')"),
            ("bundle_mcp_stdio", "bundle_mcp_stdio.run_filtered_stdio_proxy([sys.executable, '-c', sys.argv[1]], os.environ.copy(), 'p79')"),
        ):
            p79_eio = (
                f"import errno, os, sys; sys.path[:0] = [{str(SCRIPTS_DIR)!r}, {str(REPO_ROOT / 'plugins' / 'omo-bundle' / 'scripts')!r}]; import {p79_mn}\n"
                "_or, _in = os.read, sys.stdin.fileno()\n"
                "def _er(fd, n):\n"
                "    if fd != _in and n == 65536: raise OSError(errno.EIO, 'review')\n"
                "    return _or(fd, n)\n"
                f"os.read = _er; sys.exit({p79_expr})\n"
            )
            p79_r = subprocess.run([p79_py, "-B", "-I", "-c", p79_eio, p79_ping_child], input=p79_ping_req, capture_output=True, timeout=10)
            assert p79_r.returncode != 0 and b"stdout drain stalled" in p79_r.stderr and b"Traceback" not in p79_r.stderr, (p79_py, p79_mn, p79_r.returncode, p79_r.stderr)
    # Pass 80 P1 regressions: located-at/rename-as CLI filename clauses, macOS ping & Windows nslookup DNS diagnostics across all 6 surfaces, and anonymized fixed-label logs clear output
    p80_hmp, p80_hres, p80_hlu = pel.anonymize_host("P80MacPing"), pel.anonymize_host("P80Resolver"), pel.anonymize_host("P80Lookup")
    p80_cases = (
        ("OSError: x; failed to open log file located at cli-P80Loc (1) cli-session.log", "OSError: x; failed to open log file located at cli-log", ("P80Loc", "cli-session")),
        ("OSError: x; failed to rename cli-P80Src (1).log as cli-P80As (2) cli-session.log", "OSError: x; failed to rename cli-log as cli-log", ("P80Src", "P80As", "cli-session")),
        ("ping: cannot resolve P80MacPing: Unknown host", f"ping: cannot resolve {p80_hmp}: Unknown host", ("P80MacPing",)),
        ("*** P80Resolver can't find P80Lookup: Non-existent domain", f"*** {p80_hres} can't find {p80_hlu}: Non-existent domain", ("P80Resolver", "P80Lookup")),
        ("*** 10.0.0.53 can't find P80Lookup: Non-existent domain", f"*** <private-ip> can't find {p80_hlu}: Non-existent domain", ("10.0.0.53", "P80Lookup")),
        ("Host P80Lookup not found: 3(NXDOMAIN)", f"Host {p80_hlu} not found: 3(NXDOMAIN)", ("P80Lookup",)),
    )
    for p80_in, p80_exp, _p80_lks in p80_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p80_in) == p80_exp and fn(p80_exp) == p80_exp, (p80_in, fn(p80_in))
    p80_leaks = [lk for _, _, lks in p80_cases for lk in lks]
    p80_nat, p80_sl, p80_home = tmp_path / "p80_nat.jsonl", tmp_path / "p80_sl.jsonl", tmp_path / "p80_home"
    (p80_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p80_lines = []
    for p80_i, (p80_in, _exp, _) in enumerate(p80_cases):
        pel.log_event("hook:p80", "p80_ev", f"P80M{p80_i} {p80_in}", log_path=str(p80_nat))
        sel.log_statusline_event("p80_sl", f"P80M{p80_i} {p80_in}", log_path=str(p80_sl))
        p80_lines.append(f"E1225 12:14:{p80_i:02d}.000001 1 statusline_runner.go:1] failed P80M{p80_i} {p80_in}")
    (p80_home / ".gemini" / "antigravity-cli" / "log" / "cli-p80.log").write_text("\n".join(p80_lines) + "\n", encoding="utf-8")
    p80_nat_raw, p80_sl_raw = p80_nat.read_text(encoding="utf-8"), p80_sl.read_text(encoding="utf-8")
    for p80_lk in p80_leaks:
        assert p80_lk not in p80_nat_raw and p80_lk not in p80_sl_raw, p80_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p80_home)), capture_output=True, text=True, timeout=15))
        p80_revs, p80_rerr = scanner.scan_remote_cli_logs("p80-peer", 0.0)
    assert p80_rerr is None and len(p80_revs) == len(p80_cases)
    p80_agg = scanner.aggregate_events(p80_revs, anonymize=True)
    p80_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p80-peer"], "groups": p80_agg}, anonymize=True))
    for p80_lk in p80_leaks:
        assert p80_lk not in p80_snap_s, p80_lk
    p80_inbox = tmp_path / "p80_inbox"
    p80_inbox.mkdir()
    (p80_inbox / "latest.json").write_text(p80_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p80_inbox))
        for p80_g in p80_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p80_g["fingerprint"]), dry_run=True) == 0
            p80_rep = json.loads(capfd.readouterr().out)
            for p80_lk in p80_leaks:
                assert p80_lk not in p80_rep.get("title", "") and p80_lk not in p80_rep.get("body", ""), (p80_lk, p80_rep)
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", "/synthetic/cli-P80ClearCanary (private session).log")
        mp.setattr(collector.os.path, "isfile", lambda _p: True)
        mp.setattr(collector.os, "remove", lambda _p: None)
        capfd.readouterr()
        assert collector.main(["clear"]) == 0
        p80_clr_raw = capfd.readouterr().out
        p80_clr = json.loads(p80_clr_raw)
        assert p80_clr["ok"] is True and "P80ClearCanary" not in p80_clr_raw and "private session" not in p80_clr_raw
        assert any(x.endswith(":.omo/logs/agy-omo-errors.jsonl") for x in p80_clr["cleared"])
        assert any(x.endswith(":.omo/logs/agy-omo-errors.jsonl.1") for x in p80_clr["cleared"])
    # Pass 81 P1 regressions: Linux ping, IPv6/redacted nslookup resolvers, resolver timeout & multiline nslookup Server header, colon-terminated file descriptors, and canonical local read-error labels in collect stdout + persisted latest.json
    p81_hl, p81_hr, p81_hu = pel.anonymize_host("P81Linux"), pel.anonymize_host("P81Resolver"), pel.anonymize_host("P81Lookup")
    p81_cases = (
        ("ping: P81Linux: Name or service not known", f"ping: {p81_hl}: Name or service not known", ("P81Linux",)),
        ("ping: P81Linux: Temporary failure in name resolution", f"ping: {p81_hl}: Temporary failure in name resolution", ("P81Linux",)),
        ("*** fe80::1 can't find P81Lookup: Non-existent domain", f"*** <private-ip> can't find {p81_hu}: Non-existent domain", ("fe80::1", "P81Lookup")),
        ("*** Request to P81Resolver timed-out", f"*** Request to {p81_hr} timed-out", ("P81Resolver",)),
        ("Server:  P81Resolver\nAddress:  10.0.0.53\n\n*** P81Resolver can't find P81Lookup: Non-existent domain", f"Server:  {p81_hr}\nAddress:  <private-ip>\n\n*** {p81_hr} can't find {p81_hu}: Non-existent domain", ("P81Resolver", "10.0.0.53", "P81Lookup")),
        ("failed to open log file located at: cli-P81Col (1) cli-session.log", "failed to open log file located at: cli-log", ("P81Col", "cli-session")),
        ("error reading log file stored in: cli-P81Sto (1) cli-session.log", "error reading log file stored in: cli-log", ("P81Sto", "cli-session")),
        ("failed to rename cli-P81Src (1).log as: cli-P81As (2) cli-session.log", "failed to rename cli-log as: cli-log", ("P81Src", "P81As", "cli-session")),
        ("Server: nginx started", "Server: nginx started", ()),
    )
    for p81_in, p81_exp, _p81_lks in p81_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p81_in) == p81_exp and fn(p81_exp) == p81_exp, (p81_in, fn(p81_in))
    p81_leaks = [lk for _, _, lks in p81_cases for lk in lks]
    p81_nat, p81_sl, p81_home = tmp_path / "p81_nat.jsonl", tmp_path / "p81_sl.jsonl", tmp_path / "p81_home"
    (p81_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p81_lines = []
    for p81_i, (p81_in, _exp, _) in enumerate(p81_cases):
        pel.log_event("hook:p81", "p81_ev", f"P81M{p81_i} {p81_in}", log_path=str(p81_nat))
        sel.log_statusline_event("p81_sl", f"P81M{p81_i} {p81_in}", log_path=str(p81_sl))
        p81_lines.append(f"E1225 12:15:{p81_i:02d}.000001 1 statusline_runner.go:1] failed P81M{p81_i} {p81_in}")
    (p81_home / ".gemini" / "antigravity-cli" / "log" / "cli-p81.log").write_text("\n".join(p81_lines) + "\n", encoding="utf-8")
    p81_nat_raw, p81_sl_raw = p81_nat.read_text(encoding="utf-8"), p81_sl.read_text(encoding="utf-8")
    for p81_lk in p81_leaks:
        assert p81_lk not in p81_nat_raw and p81_lk not in p81_sl_raw, p81_lk
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        mp.setattr(scanner.subprocess, "run", lambda argv, **_kw: p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p81_home)), capture_output=True, text=True, timeout=15))
        p81_revs, p81_rerr = scanner.scan_remote_cli_logs("p81-peer", 0.0)
    assert p81_rerr is None and len(p81_revs) == len(p81_cases)
    p81_agg = scanner.aggregate_events(p81_revs, anonymize=True)
    p81_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["p81-peer"], "groups": p81_agg}, anonymize=True))
    for p81_lk in p81_leaks:
        assert p81_lk not in p81_snap_s, p81_lk
    p81_inbox = tmp_path / "p81_inbox"
    p81_inbox.mkdir()
    (p81_inbox / "latest.json").write_text(p81_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p81_inbox))
        for p81_g in p81_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p81_g["fingerprint"]), dry_run=True) == 0
            p81_rep = json.loads(capfd.readouterr().out)
            for p81_lk in p81_leaks:
                assert p81_lk not in p81_rep.get("title", "") and p81_lk not in p81_rep.get("body", ""), (p81_lk, p81_rep)
    p81_col_inbox = tmp_path / "p81_col_inbox"
    for p81_bad_lp, p81_bad_tok in (
        ("/synthetic/cli-P81Priv (1) cli-session.log", "P81Priv"),
        ("/synthetic/P81UserCanary-private.jsonl", "P81UserCanary"),
    ):
        with monkeypatch.context() as mp:
            mp.setenv("AGY_OMO_ERROR_LOG_PATH", p81_bad_lp)
            mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(p81_col_inbox))
            p81_real_stat = os.stat
            mp.setattr(pel.os, "stat", lambda p, *a, _bl=p81_bad_lp, _rs=p81_real_stat, **kw: (_ for _ in ()).throw(PermissionError(13, "denied")) if str(p) in (_bl, _bl + ".1") else _rs(p, *a, **kw))
            capfd.readouterr()
            assert collector.main(["collect", "--machine", "local", "--no-cli-logs", "--json"]) == 0
            p81_out_s = capfd.readouterr().out
            p81_lat_s = (p81_col_inbox / "latest.json").read_text(encoding="utf-8")
            assert p81_bad_tok not in p81_out_s and p81_bad_tok not in p81_lat_s, (p81_bad_tok, p81_out_s)
            assert "agy-omo-errors.jsonl: PermissionError" in p81_out_s and "agy-omo-errors.jsonl.1: PermissionError" in p81_out_s
            assert "agy-omo-errors.jsonl: PermissionError" in p81_lat_s and "agy-omo-errors.jsonl.1: PermissionError" in p81_lat_s
    # Pass 82 P1 regressions: signed URL query credentials, ping/multiline nslookup Name:, verb-colon CLI filenames, SSH identities & argv, private HTTP(S) authorities
    p82_hl, p82_hw, p82_hr, p82_ht, p82_hh, p82_hloc = (
        pel.anonymize_host("P82Linux"), pel.anonymize_host("P82Win"), pel.anonymize_host("P82Res"),
        pel.anonymize_host("P82Tgt"), pel.anonymize_host("P82Host"), pel.anonymize_host("P82Host.local"),
    )
    p84_win_k = "C:\\Users\\" + "P84User\\.ssh\\key"
    p84_win_k2 = "C:\\\\Users\\\\" + "P84User\\\\.ssh\\\\key"
    p85_z32 = "0" * 32
    p85_hjump, p85_hkey, p85_hsftp, p85_hbast, p86_hprx, p87_hbind, p87_hhid, p88_h1, p88_h2, p88_halt, p88_hmid, p88_hlst, p88_hv6, p89_hv4m, p89_hzone = (
        pel.anonymize_host("P85JumpHost"), pel.anonymize_host("P85KeyAlias"),
        pel.anonymize_host("P85SftpHost"), pel.anonymize_host("P85Bastion"), pel.anonymize_host("P86ProxyHost"),
        pel.anonymize_host("P87BindHost"), pel.anonymize_host("P87HiddenHost"),
        pel.anonymize_host("P88Jump1"), pel.anonymize_host("P88Jump2"), pel.anonymize_host("P88AltHost"),
        pel.anonymize_host("P88MidHost"), pel.anonymize_host("P88LastHost"), pel.anonymize_host("2001:db8::9"),
        pel.anonymize_host("::ffff:192.0.2.1"), pel.anonymize_host("%h.P89Zone"),
    )
    p82_cases = (
        ("https://blob.invalid/a?sig=P82SigCanary%2Babc%3D&sp=r&sr=b&sv=2024-11-04", "https://blob.invalid/a?sig=<redacted>&sp=r&sr=b&sv=2024-11-04", ("P82SigCanary",)),
        ("https://files.invalid/?X-Amz-Signature=P82AmzSig", "https://files.invalid/?X-Amz-Signature=<redacted>", ("P82AmzSig",)),
        ("https://files.invalid/?X-Goog-Signature=P82GoogSig", "https://files.invalid/?X-Goog-Signature=<redacted>", ("P82GoogSig",)),
        ("https://blob.invalid/a?sp=r&sig=P82AmpSig&sr=b#frag", "https://blob.invalid/a?sp=r&sig=<redacted>&sr=b#frag", ("P82AmpSig",)),
        ("https://blob.invalid/a?%73ig=P83PctSig&sp=r", "https://blob.invalid/a?%73ig=<redacted>&sp=r", ("P83PctSig",)),
        ("https://blob.invalid/a?sp=r&amp;sig=P83HtmlSig&amp;sr=b", "https://blob.invalid/a?sp=r&amp;sig=<redacted>&amp;sr=b", ("P83HtmlSig",)),
        ("https://blob.invalid/a?sp=r&#038;sig=P84Html0&sr=b", "https://blob.invalid/a?sp=r&#038;sig=<redacted>&sr=b", ("P84Html0",)),
        ("https://blob.invalid/a?sp=r&#x0026;sig=P84Hex0&#x0026;sr=b", "https://blob.invalid/a?sp=r&#x0026;sig=<redacted>&#x0026;sr=b", ("P84Hex0",)),
        ("https://blob.invalid/a?sp=r&#038;%73ig=P84Comb0&#x0026;sr=b", "https://blob.invalid/a?sp=r&#038;%73ig=<redacted>&#x0026;sr=b", ("P84Comb0",)),
        ("https://blob.invalid/a?sp=r&#38sig=P85NoSemi", "https://blob.invalid/a?sp=r&#38sig=<redacted>", ("P85NoSemi",)),
        ("https://blob.invalid/a?sp=r&#x0026%73ig=P85HexEnc", "https://blob.invalid/a?sp=r&#x0026%73ig=<redacted>", ("P85HexEnc",)),
        (f"https://blob.invalid/a?sp=r&#{p85_z32}38;sig=P85Zero32Semi", f"https://blob.invalid/a?sp=r&#{p85_z32}38;sig=<redacted>", ("P85Zero32Semi",)),
        (f"https://blob.invalid/a?sp=r&#{p85_z32}38sig=P85Zero32NoSemi", f"https://blob.invalid/a?sp=r&#{p85_z32}38sig=<redacted>", ("P85Zero32NoSemi",)),
        ("https://blob.invalid/a?sp=r&#x0026a=KeepHexBoundary", "https://blob.invalid/a?sp=r&#x0026a=KeepHexBoundary", ()),
        ("https://files.invalid/?%58-Amz-Signature=P83PctAmz&ok=1", "https://files.invalid/?%58-Amz-Signature=<redacted>&ok=1", ("P83PctAmz",)),
        ("killed pid=123 sig=15", "killed pid=123 sig=15", ()),
        ("ping: bad address 'P82Linux'", f"ping: bad address '{p82_hl}'", ("P82Linux",)),
        ("ping: P82Linux: No address associated with hostname", f"ping: {p82_hl}: No address associated with hostname", ("P82Linux",)),
        ("Pinging P82Win [10.1.2.3] with 32 bytes of data:", f"Pinging {p82_hw} [<private-ip>] with 32 bytes of data:", ("P82Win", "10.1.2.3")),
        ("PING P82Linux (10.1.2.3) 56(84) bytes of data.", f"PING {p82_hl} (<private-ip>) 56(84) bytes of data.", ("P82Linux", "10.1.2.3")),
        ("PING localhost (127.0.0.1) 56(84) bytes of data.", "PING localhost (127.0.0.1) 56(84) bytes of data.", ()),
        ("Server: P82Res\nAddress: 10.0.0.53\n\nName: P82Tgt\nAddress: 10.0.0.1", f"Server: {p82_hr}\nAddress: <private-ip>\n\nName: {p82_ht}\nAddress: <private-ip>", ("P82Res", "P82Tgt", "10.0.0.53", "10.0.0.1")),
        ("Name: nginx started", "Name: nginx started", ()),
        ("failed to open: cli-P82Open (1) cli-session.log", "failed to open: cli-log", ("P82Open", "cli-session")),
        ("failed to read: cli-P82Read (1) cli-session.log: [WinError 32]", "failed to read: cli-log: [WinError 32]", ("P82Read", "cli-session")),
        ("failed to write: cli-P82Write (1) cli-session.log", "failed to write: cli-log", ("P82Write", "cli-session")),
        ("P82User@P82Host: Permission denied (publickey).", f"<redacted>@{p82_hh}: Permission denied (publickey).", ("P82User", "P82Host")),
        ("ssh P82User@P82Host", f"ssh <redacted>@{p82_hh}", ("P82User", "P82Host")),
        ("ssh -l P82User P82Host", f"ssh -l <redacted> {p82_hh}", ("P82User", "P82Host")),
        ("ssh -p 2222 -o User=P82User P82Host", f"ssh -p 2222 -o User=<redacted> {p82_hh}", ("P82User", "P82Host")),
        ("ssh -p 2222 P82Host", f"ssh -p 2222 {p82_hh}", ("P82Host",)),
        ('ssh -o "User P82User" P82Host', f'ssh -o "User <redacted>" {p82_hh}', ("P82User", "P82Host")),
        ("ssh -oUser=P82User P82Host", f"ssh -oUser=<redacted> {p82_hh}", ("P82User", "P82Host")),
        ("ssh P82Host uptime", f"ssh {p82_hh} uptime", ("P82Host",)),
        ("ssh -vp 2222 P82Host", f"ssh -vp 2222 {p82_hh}", ("P82Host",)),
        ("ssh -vvJP85JumpHost P82Host", f"ssh -vvJ{p85_hjump} {p82_hh}", ("P85JumpHost", "P82Host")),
        ('ssh -o "HostKeyAlias P85KeyAlias" P82Host', f'ssh -o "HostKeyAlias {p85_hkey}" {p82_hh}', ("P85KeyAlias", "P82Host")),
        ('ssh -o "ProxyCommand ssh -W %h:%p P85Bastion" P82Host', f'ssh -o "ProxyCommand ssh -W %h:%p {p85_hbast}" {p82_hh}', ("P85Bastion", "P82Host")),
        ("ssh -o 'ProxyCommand=nc -X connect -x P86ProxyHost:3128 %h %p' P82Host", f"ssh -o 'ProxyCommand=nc -X connect -x {p86_hprx}:3128 %h %p' {p82_hh}", ("P86ProxyHost", "P82Host")),
        ("ssh -o 'ProxyCommand=nc -X connect -PP87Login -x P86ProxyHost:3128 %h %p' P82Host", f"ssh -o 'ProxyCommand=nc -X connect -P<redacted> -x {p86_hprx}:3128 %h %p' {p82_hh}", ("P87Login", "P86ProxyHost", "P82Host")),
        ("ssh -o 'ProxyCommand=nc -X connect -vxP86ProxyHost:3128 %h %p' P82Host", f"ssh -o 'ProxyCommand=nc -X connect -vx{p86_hprx}:3128 %h %p' {p82_hh}", ("P86ProxyHost", "P82Host")),
        ("ssh -o 'ProxyCommand=ssh P85Bastion nc P87HiddenHost %p' P82Host", f"ssh -o 'ProxyCommand=ssh {p85_hbast} nc {p87_hhid} %p' {p82_hh}", ("P85Bastion", "P87HiddenHost", "P82Host")),
        ("ssh -J P88Jump1,P88Jump2 P82Host", f"ssh -J {p88_h1},{p88_h2} {p82_hh}", ("P88Jump1", "P88Jump2", "P82Host")),
        ("ssh -oProxyJump=P88Jump1,P88Jump2 P82Host", f"ssh -oProxyJump={p88_h1},{p88_h2} {p82_hh}", ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -oProxyJump="P88Jump1,P88Jump2" P82Host', f'ssh -oProxyJump="{p88_h1},{p88_h2}" {p82_hh}', ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -o "ProxyCommand=ssh -J P88Jump1,P88Jump2 P85Bastion nc P87HiddenHost %p" P82Host', f'ssh -o "ProxyCommand=ssh -J {p88_h1},{p88_h2} {p85_hbast} nc {p87_hhid} %p" {p82_hh}', ("P88Jump1", "P88Jump2", "P85Bastion", "P87HiddenHost", "P82Host")),
        ("ssh P88Jump1, retrying", f"ssh {p88_h1}, retrying", ("P88Jump1",)),
        ("scp scp://P85SftpHost/file .", f"scp scp://{p85_hsftp}/file .", ("P85SftpHost",)),
        ("scp ./out scp://P85SftpHost:2222/file", f"scp ./out scp://{p85_hsftp}:2222/file", ("P85SftpHost",)),
        ("scp scp://P87Login:P88Pass@P85SftpHost:2222/file .", f"scp scp://<redacted>@{p85_hsftp}:2222/file .", ("P87Login", "P88Pass", "P85SftpHost")),
        ("scp scp://[2001:db8::9]:2222/file .", f"scp scp://{p88_hv6}:2222/file .", ("2001:db8::9",)),
        ('ssh -o "ProxyCommand=ssh P85Bastion nc P87HiddenHost %p || nc P88AltHost %p" P82Host', f'ssh -o "ProxyCommand=ssh {p85_hbast} nc {p87_hhid} %p || nc {p88_halt} %p" {p82_hh}', ("P85Bastion", "P87HiddenHost", "P88AltHost", "P82Host")),
        ('ssh -o "ProxyCommand=ssh P85Bastion nc %h %p | nc -PP87Login -xP86ProxyHost:3128 %h %p" P82Host', f'ssh -o "ProxyCommand=ssh {p85_hbast} nc %h %p | nc -P<redacted> -x{p86_hprx}:3128 %h %p" {p82_hh}', ("P85Bastion", "P87Login", "P86ProxyHost", "P82Host")),
        ('ssh -o "ProxyCommand=ssh P85Bastion ssh P88MidHost ssh P88LastHost nc -PP87Login -xP87HiddenHost:3128 %h %p" P82Host', f'ssh -o "ProxyCommand=ssh {p85_hbast} ssh {p88_hmid} ssh {p88_hlst} <redacted> %h %p" {p82_hh}', ("P85Bastion", "P88MidHost", "P88LastHost", "P87Login", "P87HiddenHost", "P82Host")),
        ('ssh -J "P88Jump1",P88Jump2 P82Host', f'ssh -J {p88_h1},{p88_h2} {p82_hh}', ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -J "P88Jump1","P88Jump2" P82Host', f'ssh -J {p88_h1},{p88_h2} {p82_hh}', ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -J "P88"Jump1,P88Jump2 P82Host', f'ssh -J {p88_h1},{p88_h2} {p82_hh}', ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh "-oProxyJump=P88Jump1,P88Jump2" P82Host', f'ssh "-oProxyJump={p88_h1},{p88_h2}" {p82_hh}', ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -o "ProxyJump=P88Jump1",P88Jump2 P82Host', f'ssh -o ProxyJump={p88_h1},{p88_h2} {p82_hh}', ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -J P85JumpHost \\\n    P82Host', f'ssh -J {p85_hjump} \\\n    {p82_hh}', ("P85JumpHost", "P82Host")),
        ("ssh -J P85JumpHost \\\r\n    P82Host", f"ssh -J {p85_hjump} \\\r\n    {p82_hh}", ("P85JumpHost", "P82Host")),
        ('"C:\\Program Files\\OpenSSH\\ssh.exe" -J P85JumpHost P82Host', f'"<win-path>" -J {p85_hjump} {p82_hh}', ("P85JumpHost", "P82Host")),
        ('"/usr/local/bin/ssh" -J P85JumpHost P82Host', f'"<path>" -J {p85_hjump} {p82_hh}', ("P85JumpHost", "P82Host")),
        ('\\"C:\\Program Files\\OpenSSH\\ssh.exe\\" -J P85JumpHost P82Host', f'\\"<win-path>" -J {p85_hjump} {p82_hh}', ("P85JumpHost", "P82Host")),
        ("ssh\\\n-J P85JumpHost P82Host", f"ssh\\\n-J {p85_hjump} {p82_hh}", ("P85JumpHost", "P82Host")),
        ("ssh^\r\n-J P85JumpHost P82Host", f"ssh^\r\n-J {p85_hjump} {p82_hh}", ("P85JumpHost", "P82Host")),
        ("ssh`\r\n-J P85JumpHost P82Host", f"ssh`\r\n-J {p85_hjump} {p82_hh}", ("P85JumpHost", "P82Host")),
        ("s\\sh -J P85JumpHost P82Host", f"s\\sh -J {p85_hjump} {p82_hh}", ("P85JumpHost", "P82Host")),
        ('"s"sh -J P85JumpHost P82Host', f'"s"sh -J {p85_hjump} {p82_hh}', ("P85JumpHost", "P82Host")),
        ("ssh -oProxyJ\\ump=P88Jump1,P88Jump2 P82Host", f"ssh -oProxyJump={p88_h1},{p88_h2} {p82_hh}", ("P88Jump1", "P88Jump2", "P82Host")),
        ("ssh -oProxyJ^ump=P88Jump1,P88Jump2 P82Host", f"ssh -oProxyJump={p88_h1},{p88_h2} {p82_hh}", ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -o "ProxyJ`ump=P88Jump1,P88Jump2" P82Host', f'ssh -o "ProxyJump={p88_h1},{p88_h2}" {p82_hh}', ("P88Jump1", "P88Jump2", "P82Host")),
        ("ssh -J P88Jump1,^\r\nP88Jump2 P82Host", f"ssh -J {p88_h1},{p88_h2} {p82_hh}", ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -o "ProxyCommand=nc -PP87Login ^\r\n-xP86ProxyHost:3128 %h %p" P82Host', f'ssh -o "ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p" {p82_hh}', ("P87Login", "P86ProxyHost", "P82Host")),
        ('ssh -o "ProxyCommand=nc `P90Secret` %h %p" P82Host', f'ssh -o "ProxyCommand=<redacted> %h %p" {p82_hh}', ("P90Secret", "P82Host")),
        ('ssh -J P88Jump1,\\"P88Jump2\\" P82Host', f"ssh -J {p88_h1},{p88_h2} {p82_hh}", ("P88Jump1", "P88Jump2", "P82Host")),
        ('echo "failed to start ssh" SafeWord', 'echo "failed to start ssh" SafeWord', ()),
        ('echo "run /usr/bin/ssh" SafeWord', 'echo "run <path>" SafeWord', ()),
        ('["sudo", "--", "ssh", "-o", "ProxyCommand=nc -PP87Login -xP86ProxyHost:3128 %h %p", "P82Host"]', f'["sudo", "--", "ssh", "-o", "ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p", "{p82_hh}"]', ("P87Login", "P86ProxyHost", "P82Host")),
        ("Command '['sudo', '--', 'ssh', '-o', 'ProxyCommand=nc -PP87Login -xP86ProxyHost:3128 %h %p', 'P82Host']'", f"Command '['sudo', '--', 'ssh', '-o', 'ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p', '{p82_hh}']'", ("P87Login", "P86ProxyHost", "P82Host")),
        (".\\ssh.exe -J P85JumpHost P82Host", f".\\ssh.exe -J {p85_hjump} {p82_hh}", ("P85JumpHost", "P82Host")),
        ("bin\\ssh.exe -J P85JumpHost P82Host", f"bin\\ssh.exe -J {p85_hjump} {p82_hh}", ("P85JumpHost", "P82Host")),
        ("%SystemRoot%\\System32\\OpenSSH\\ssh.exe -J P85JumpHost P82Host", f"%SystemRoot%\\System32\\OpenSSH\\ssh.exe -J {p85_hjump} {p82_hh}", ("P85JumpHost", "P82Host")),
        ('s"sh" -J P85JumpHost P82Host', f's"sh" -J {p85_hjump} {p82_hh}', ("P85JumpHost", "P82Host")),
        ('ssh.e"xe" -J P85JumpHost P82Host', f'ssh.e"xe" -J {p85_hjump} {p82_hh}', ("P85JumpHost", "P82Host")),
        ('echo "missing .\\ssh.exe" SafeWord', 'echo "missing .\\ssh.exe" SafeWord', ()),
        ('ssh -oProxyC"ommand=nc -PP87Login -xP86ProxyHost:3128 %h %p" P82Host', f'ssh -o"ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p" {p82_hh}', ("P87Login", "P86ProxyHost", "P82Host")),
        ("ssh P82Host -J P85JumpHost", f"ssh {p82_hh} -J {p85_hjump}", ("P82Host", "P85JumpHost")),
        ('ssh P82Host -o "ProxyCommand=nc -PP87Login -xP86ProxyHost:3128 %h %p"', f'ssh {p82_hh} -o "ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p"', ("P82Host", "P87Login", "P86ProxyHost")),
        ("ssh P82Host ls -l SafeDir", f"ssh {p82_hh} ls -l SafeDir", ("P82Host",)),
        ('ssh -J "P88Jump1,\\"P88Jump2\\"" P82Host', f'ssh -J "{p88_h1},{p88_h2}" {p82_hh}', ("P88Jump1", "P88Jump2", "P82Host")),
        ('ssh -J "P88Jump1,\\"P88Jump2\\"" P82Host; msg="{\\"api_key\\":\\"P90Secret\\"}"', f'ssh -J "{p88_h1},{p88_h2}" {p82_hh}; msg="{{\\"api_key\\": \\"<redacted>\\"}}"', ("P88Jump1", "P88Jump2", "P82Host", "P90Secret")),
        ('ssh -J\\"P88Jump1,P88Jump2\\" P82Host', f"ssh -J{p88_h1},{p88_h2} {p82_hh}", ("P88Jump1", "P88Jump2", "P82Host")),
        ("ssh -o 'ProxyCommand=<path> P90Secret nc -PP87Login -xP86ProxyHost:3128 %h %p' P82Host", f"ssh -o 'ProxyCommand=<redacted> %h %p' {p82_hh}", ("P90Secret", "P87Login", "P86ProxyHost", "P82Host")),
        ('ssh -o "ProxyCommand=nc ' + " " * 2100 + ' -PP87Login -xP86ProxyHost:3128 %h %p" P82Host', f'ssh -o "ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p" {p82_hh}', ("P87Login", "P86ProxyHost", "P82Host")),
        ("scp scp://P87Login@[::ffff:192.0.2.1]:2222/file .", f"scp scp://<redacted>@{p89_hv4m}:2222/file .", ("P87Login", "192.0.2.1")),
        ("scp scp://[::ffff:127.0.0.1]:2222/file .", "scp scp://[::ffff:127.0.0.1]:2222/file .", ()),
        ('ssh -o "ProxyCommand=nc %h %p\nnc -PP87Login -xP86ProxyHost:3128 %h %p" P82Host', f'ssh -o "ProxyCommand=nc %h %p\nnc -P<redacted> -x{p86_hprx}:3128 %h %p" {p82_hh}', ("P87Login", "P86ProxyHost", "P82Host")),
        ('ssh -o "ProxyCommand=nc %h %p\r\nnc -PP87Login -xP86ProxyHost:3128 %h %p" P82Host', f'ssh -o "ProxyCommand=nc %h %p\r\nnc -P<redacted> -x{p86_hprx}:3128 %h %p" {p82_hh}', ("P87Login", "P86ProxyHost", "P82Host")),
        ('ssh -o "ProxyCommand=ssh -W %h:%p %r@P85Bastion" P82Host', f'ssh -o "ProxyCommand=ssh -W %h:%p <redacted>@{p85_hbast}" {p82_hh}', ("P85Bastion", "P82Host")),
        ('ssh -o "ProxyCommand=nc %h %p || ssh -W %h:%p %h.P89Zone" P82Host', f'ssh -o "ProxyCommand=nc %h %p || ssh -W %h:%p {p89_hzone}" {p82_hh}', ("P89Zone", "P82Host")),
        ("ssh -o \"ProxyCommand=ssh P85Bastion ssh P88MidHost 'ssh' P88LastHost nc -PP87Login -xP87HiddenHost:3128 %h %p\" P82Host", f'ssh -o "ProxyCommand=ssh {p85_hbast} ssh {p88_hmid} ssh {p88_hlst} <redacted> %h %p" {p82_hh}', ("P85Bastion", "P88MidHost", "P88LastHost", "P87Login", "P87HiddenHost", "P82Host")),
        ("ssh -o \"ProxyCommand=nc %h %p || 'ssh' P85Bastion nc -PP87Login -xP86ProxyHost:3128 %h %p\" P82Host", f'ssh -o "ProxyCommand=nc %h %p || ssh {p85_hbast} nc -P<redacted> -x{p86_hprx}:3128 %h %p" {p82_hh}', ("P85Bastion", "P87Login", "P86ProxyHost", "P82Host")),
        ('ssh -o "ProxyCommand=nc %h %p || /usr/bin/ssh P88AltHost nc P87HiddenHost %p" P82Host', f'ssh -o "ProxyCommand=nc %h %p || ssh {p88_halt} nc {p87_hhid} %p" {p82_hh}', ("P88AltHost", "P87HiddenHost", "P82Host")),
        ('ssh -o "ProxyCommand=nc %h %p || \\"ssh\\" P85Bastion nc -PP87Login -xP86ProxyHost:3128 %h %p" P82Host', f'ssh -o "ProxyCommand=nc %h %p || ssh {p85_hbast} nc -P<redacted> -x{p86_hprx}:3128 %h %p" {p82_hh}', ("P85Bastion", "P87Login", "P86ProxyHost", "P82Host")),
        ("ssh -Z P82Host", f"ssh -Z {p82_hh}", ("P82Host",)),
        ("ssh -b P87BindHost P82Host", f"ssh -b {p87_hbind} {p82_hh}", ("P87BindHost", "P82Host")),
        ("ssh -bP87BindHost P82Host", f"ssh -b{p87_hbind} {p82_hh}", ("P87BindHost", "P82Host")),
        ("ssh -o BindAddress=P87BindHost P82Host", f"ssh -o BindAddress={p87_hbind} {p82_hh}", ("P87BindHost", "P82Host")),
        ('ssh -o "ProxyCommand=corp-jump --to P86ProxyHost %h %p" P82Host', f'ssh -o "ProxyCommand=<redacted> %h %p" {p82_hh}', ("P86ProxyHost", "P82Host")),
        ("sftp P82Host", f"sftp {p82_hh}", ("P82Host",)),
        ("sftp P85SftpHost:", f"sftp {p85_hsftp}:", ("P85SftpHost",)),
        ("sftp -A P85SftpHost:", f"sftp -A {p85_hsftp}:", ("P85SftpHost",)),
        ("sftp -As sftp-server P85SftpHost:", f"sftp -As sftp-server {p85_hsftp}:", ("P85SftpHost",)),
        ("sftp -s sftp-server P85SftpHost:", f"sftp -s sftp-server {p85_hsftp}:", ("P85SftpHost",)),
        ("scp P85SftpHost: ./out", f"scp {p85_hsftp}: ./out", ("P85SftpHost",)),
        ("scp -B P85SftpHost: ./out", f"scp -B {p85_hsftp}: ./out", ("P85SftpHost",)),
        ("scp -O P85SftpHost: ./out", f"scp -O {p85_hsftp}: ./out", ("P85SftpHost",)),
        ("scp -s P85SftpHost: ./out", f"scp -s {p85_hsftp}: ./out", ("P85SftpHost",)),
        ("SFTP Key: P85SftpKey", "SFTP Key: <redacted>", ("P85SftpKey",)),
        ("ssh -L 1234:P82Tgt:80 P82Host", f"ssh -L 1234:{p82_ht}:80 {p82_hh}", ("P82Tgt", "P82Host")),
        ("ssh -L [::1]:1234:[fd00::1]:80 P82Host", f"ssh -L [::1]:1234:[<private-ip>]:80 {p82_hh}", ("fd00::1", "P82Host")),
        ('ssh -o "LocalForward 1234 P82Tgt:80" P82Host', f'ssh -o "LocalForward 1234 {p82_ht}:80" {p82_hh}', ("P82Tgt", "P82Host")),
        (f"ssh -i{p84_win_k} localhost", "ssh -i~ localhost", ("P84User",)),
        ("ssh -iC:\\P84PrivDir\\id_ed25519 localhost", "ssh -i<win-path> localhost", ("P84PrivDir",)),
        ("ssh -p 2222 localhost", "ssh -p 2222 localhost", ()),
        ("ssh localhost uptime", "ssh localhost uptime", ()),
        ("ssh -L 127.0.0.1:1234:localhost:80 localhost", "ssh -L 127.0.0.1:1234:localhost:80 localhost", ()),
        ("ssh -V", "ssh -V", ()),
        ("ssh connection refused", "ssh connection refused", ()),
        ("ssh agent started", "ssh agent started", ()),
        ("Command '['ssh', '-l', 'P82User', 'P82Host']'", f"Command '['ssh', '-l', '<redacted>', '{p82_hh}']'", ("P82User", "P82Host")),
        ("Command '['ssh', '-oUser=P82User', 'P82Host']'", f"Command '['ssh', '-oUser=<redacted>', '{p82_hh}']'", ("P82User", "P82Host")),
        ("Command '['ssh', '-o', 'User P82User', 'P82Host']'", f"Command '['ssh', '-o', 'User <redacted>', '{p82_hh}']'", ("P82User", "P82Host")),
        ("Command '['ssh', '-oSetEnv=API_TOKEN=P84Tok', 'localhost']'", "Command '['ssh', '-oSetEnv=API_TOKEN=<redacted>', 'localhost']'", ("P84Tok",)),
        ("Command '['ssh', '-o', 'SetEnv API_TOKEN=P84Tok', 'localhost']'", "Command '['ssh', '-o', 'SetEnv API_TOKEN=<redacted>', 'localhost']'", ("P84Tok",)),
        (f"Command '['ssh', '-i{p84_win_k2}', 'localhost']'", "Command '['ssh', '-i~\\\\.ssh\\\\key', 'localhost']'", ("P84User",)),
        ("Command '['ssh', '-iC:\\\\P84PrivDir\\\\id_ed25519', 'localhost']'", "Command '['ssh', '-i<win-path>', 'localhost']'", ("P84PrivDir",)),
        ("Command '['ssh', '-p', '2222', 'P82Host', 'uptime']'", f"Command '['ssh', '-p', '2222', '{p82_hh}', 'uptime']'", ("P82Host",)),
        ("Command '['ssh', '-vp', '2222', 'P82Host']'", f"Command '['ssh', '-vp', '2222', '{p82_hh}']'", ("P82Host",)),
        ("Command '['ssh', '-vvJP85JumpHost', 'P82Host']'", f"Command '['ssh', '-vvJ{p85_hjump}', '{p82_hh}']'", ("P85JumpHost", "P82Host")),
        ("Command '['ssh', '-o', 'HostKeyAlias P85KeyAlias', 'P82Host']'", f"Command '['ssh', '-o', 'HostKeyAlias {p85_hkey}', '{p82_hh}']'", ("P85KeyAlias", "P82Host")),
        ("Command '['ssh', 'P82Host', 'uptime']'", f"Command '['ssh', '{p82_hh}', 'uptime']'", ("P82Host",)),
        ("Command '['sftp', 'P82Host']'", f"Command '['sftp', '{p82_hh}']'", ("P82Host",)),
        ("Command '['sftp', 'P85SftpHost:']'", f"Command '['sftp', '{p85_hsftp}:']'", ("P85SftpHost",)),
        ("Command '['sftp', '-s', 'sftp-server', 'P85SftpHost:']'", f"Command '['sftp', '-s', 'sftp-server', '{p85_hsftp}:']'", ("P85SftpHost",)),
        ("Command '['sftp', '-As', 'sftp-server', 'P85SftpHost:']'", f"Command '['sftp', '-As', 'sftp-server', '{p85_hsftp}:']'", ("P85SftpHost",)),
        ("Command '['ssh', '-Z', 'P82Host']'", f"Command '['ssh', '-Z', '{p82_hh}']'", ("P82Host",)),
        ("Command '['ssh', '-b', 'P87BindHost', 'P82Host']'", f"Command '['ssh', '-b', '{p87_hbind}', '{p82_hh}']'", ("P87BindHost", "P82Host")),
        ("Command '['ssh', '-o', 'BindAddress=P87BindHost', 'P82Host']'", f"Command '['ssh', '-o', 'BindAddress={p87_hbind}', '{p82_hh}']'", ("P87BindHost", "P82Host")),
        ("Command '['scp', '-B', 'P85SftpHost:', './out']'", f"Command '['scp', '-B', '{p85_hsftp}:', './out']'", ("P85SftpHost",)),
        ("Command '['scp', '-O', 'P85SftpHost:', './out']'", f"Command '['scp', '-O', '{p85_hsftp}:', './out']'", ("P85SftpHost",)),
        ("Command '['ssh', '-o', 'ProxyCommand=nc -X connect -x P86ProxyHost:3128 %h %p', 'P82Host']'", f"Command '['ssh', '-o', 'ProxyCommand=nc -X connect -x {p86_hprx}:3128 %h %p', '{p82_hh}']'", ("P86ProxyHost", "P82Host")),
        ("Command '['ssh', '-o', 'ProxyCommand=nc -X connect -PP87Login -vxP86ProxyHost:3128 %h %p', 'P82Host']'", f"Command '['ssh', '-o', 'ProxyCommand=nc -X connect -P<redacted> -vx{p86_hprx}:3128 %h %p', '{p82_hh}']'", ("P87Login", "P86ProxyHost", "P82Host")),
        ("Command '['ssh', '-o', 'ProxyCommand=ssh P85Bastion nc P87HiddenHost %p', 'P82Host']'", f"Command '['ssh', '-o', 'ProxyCommand=ssh {p85_hbast} nc {p87_hhid} %p', '{p82_hh}']'", ("P85Bastion", "P87HiddenHost", "P82Host")),
        ("Command '['ssh', '-o', 'ProxyCommand=ssh -J P88Jump1,P88Jump2 P85Bastion nc P87HiddenHost %p', 'P82Host']'", f"Command '['ssh', '-o', 'ProxyCommand=ssh -J {p88_h1},{p88_h2} {p85_hbast} nc {p87_hhid} %p', '{p82_hh}']'", ("P88Jump1", "P88Jump2", "P85Bastion", "P87HiddenHost", "P82Host")),
        ("Command '['scp', 'scp://P85SftpHost/file', '.']'", f"Command '['scp', 'scp://{p85_hsftp}/file', '.']'", ("P85SftpHost",)),
        ("Command '['scp', './out', 'scp://P85SftpHost:2222/file']'", f"Command '['scp', './out', 'scp://{p85_hsftp}:2222/file']'", ("P85SftpHost",)),
        ("Command '['ssh', '-o', 'ProxyCommand=ssh P85Bastion nc P87HiddenHost %p || nc P88AltHost %p', 'P82Host']'", f"Command '['ssh', '-o', 'ProxyCommand=ssh {p85_hbast} nc {p87_hhid} %p || nc {p88_halt} %p', '{p82_hh}']'", ("P85Bastion", "P87HiddenHost", "P88AltHost", "P82Host")),
        ("Command '['ssh', '-o', 'ProxyCommand=ssh P85Bastion ssh P88MidHost ssh P88LastHost nc -PP87Login -xP87HiddenHost:3128 %h %p', 'P82Host']'", f"Command '['ssh', '-o', 'ProxyCommand=ssh {p85_hbast} ssh {p88_hmid} ssh {p88_hlst} <redacted> %h %p', '{p82_hh}']'", ("P85Bastion", "P88MidHost", "P88LastHost", "P87Login", "P87HiddenHost", "P82Host")),
        ("Command '['ssh', '-L', '1234:P82Tgt:80', 'P82Host']'", f"Command '['ssh', '-L', '1234:{p82_ht}:80', '{p82_hh}']'", ("P82Tgt", "P82Host")),
        ("Command '['ssh', 'P82User@P82Host']'", f"Command '['ssh', '<redacted>@{p82_hh}']'", ("P82User", "P82Host")),
        ("failed to connect to https://P82Host.local:8443/health", f"failed to connect to https://{p82_hloc}:8443/health", ("P82Host",)),
        ("http://P82Host:8080/health", f"http://{p82_hh}:8080/health", ("P82Host",)),
        ("https://example.invalid/api?ok=1", "https://example.invalid/api?ok=1", ()),
        ("http://127.0.0.1:4242/health", "http://127.0.0.1:4242/health", ()),
        ("http://localhost:4400/health", "http://localhost:4400/health", ()),
    )
    for p82_in, p82_exp, _p82_lks in p82_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            assert fn(p82_in) == p82_exp and fn(p82_exp) == p82_exp, (p82_in, fn(p82_in))
    assert pel._red.sanitize_val(["ssh", "-vp", "2222", "-vvJP85JumpHost", "-o", "HostKeyAlias P85KeyAlias", "-oSetEnv=API_TOKEN=P84Tok", f"-i{p84_win_k}", "-L", "1234:P82Tgt:80", "P82Host", "uptime"]) == ["ssh", "-vp", "2222", f"-vvJ{p85_hjump}", "-o", f"HostKeyAlias {p85_hkey}", "-oSetEnv=API_TOKEN=<redacted>", "-i~\\.ssh\\key", "-L", f"1234:{p82_ht}:80", p82_hh, "uptime"]
    assert pel._red.sanitize_val(["sftp", "-s", "sftp-server", "P85SftpHost:"]) == ["sftp", "-s", "sftp-server", f"{p85_hsftp}:"]
    assert pel._red.sanitize_val(["sftp", "-As", "sftp-server", "P85SftpHost:"]) == ["sftp", "-As", "sftp-server", f"{p85_hsftp}:"]
    assert pel._red.sanitize_val(["ssh", "-Z", "-b", "P87BindHost", "P82Host"]) == ["ssh", "-Z", "-b", p87_hbind, p82_hh]
    assert pel._red.sanitize_val(["ssh", "-bP87BindHost", "-o", "BindAddress=P87BindHost", "P82Host"]) == ["ssh", f"-b{p87_hbind}", "-o", f"BindAddress={p87_hbind}", p82_hh]
    assert pel._red.sanitize_val(["scp", "-B", "P85SftpHost:", "./out"]) == ["scp", "-B", f"{p85_hsftp}:", "./out"]
    assert pel._red.sanitize_val(["scp", "-O", "P85SftpHost:", "./out"]) == ["scp", "-O", f"{p85_hsftp}:", "./out"]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=nc -X connect -x P86ProxyHost:3128 %h %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=nc -X connect -x {p86_hprx}:3128 %h %p", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=nc -X connect -PP87Login -vxP86ProxyHost:3128 %h %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=nc -X connect -P<redacted> -vx{p86_hprx}:3128 %h %p", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=ssh P85Bastion nc P87HiddenHost %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=ssh {p85_hbast} nc {p87_hhid} %p", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-J", "P88Jump1,P88Jump2", "P82Host"]) == ["ssh", "-J", f"{p88_h1},{p88_h2}", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=ssh -J P88Jump1,P88Jump2 P85Bastion nc P87HiddenHost %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=ssh -J {p88_h1},{p88_h2} {p85_hbast} nc {p87_hhid} %p", p82_hh]
    assert pel._red.sanitize_val(["scp", "scp://P85SftpHost/file", "."]) == ["scp", f"scp://{p85_hsftp}/file", "."]
    assert pel._red.sanitize_val(["scp", "./out", "scp://P85SftpHost:2222/file"]) == ["scp", "./out", f"scp://{p85_hsftp}:2222/file"]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=ssh P85Bastion nc P87HiddenHost %p || nc P88AltHost %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=ssh {p85_hbast} nc {p87_hhid} %p || nc {p88_halt} %p", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=ssh P85Bastion ssh P88MidHost ssh P88LastHost nc -PP87Login -xP87HiddenHost:3128 %h %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=ssh {p85_hbast} ssh {p88_hmid} ssh {p88_hlst} <redacted> %h %p", p82_hh]
    assert pel._red.sanitize_val(["scp", "scp://P87Login@[::ffff:192.0.2.1]:2222/file", "."]) == ["scp", f"scp://<redacted>@{p89_hv4m}:2222/file", "."]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=nc %h %p\nnc -PP87Login -xP86ProxyHost:3128 %h %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=nc %h %p\nnc -P<redacted> -x{p86_hprx}:3128 %h %p", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=nc %h %p\r\nnc -PP87Login -xP86ProxyHost:3128 %h %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=nc %h %p\r\nnc -P<redacted> -x{p86_hprx}:3128 %h %p", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=ssh -W %h:%p %r@P85Bastion", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=ssh -W %h:%p <redacted>@{p85_hbast}", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=nc %h %p || ssh -W %h:%p %h.P89Zone", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=nc %h %p || ssh -W %h:%p {p89_hzone}", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=nc %h %p || 'ssh' P85Bastion nc -PP87Login -xP86ProxyHost:3128 %h %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=nc %h %p || ssh {p85_hbast} nc -P<redacted> -x{p86_hprx}:3128 %h %p", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=nc %h %p || /usr/bin/ssh P88AltHost nc P87HiddenHost %p", "P82Host"]) == ["ssh", "-o", f"ProxyCommand=nc %h %p || ssh {p88_halt} nc {p87_hhid} %p", p82_hh]
    assert pel._red.sanitize_val(["ssh", "-o", "ProxyCommand=<path> P90Secret nc -PP87Login -xP86ProxyHost:3128 %h %p", "P82Host"]) == ["ssh", "-o", "ProxyCommand=<redacted> %h %p", p82_hh]
    assert pel._red.sanitize_val(["sudo", "--", "ssh", "-o", "ProxyCommand=nc -PP87Login -xP86ProxyHost:3128 %h %p", "P82Host"]) == ["sudo", "--", "ssh", "-o", f"ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p", p82_hh]
    assert pel._red.sanitize_val(["sudo", "-u", "P82User", "ssh", "-J", "P85JumpHost", "P82Host"]) == ["sudo", "-u", "<redacted>", "ssh", "-J", p85_hjump, p82_hh]
    assert pel._red.sanitize_val(["env", "-i", "-u", "SSH_AUTH_SOCK", "--", "A=1", "ssh", "-J", "P85JumpHost", "P82Host"]) == ["env", "-i", "-u", "SSH_AUTH_SOCK", "--", "A=1", "ssh", "-J", p85_hjump, p82_hh]
    assert pel._red.sanitize_val(["hc", "exec", "--on", "P85Bastion", "--", "sudo", "-u", "P82User", "ssh", "-o", "ProxyJump=P88Jump1,P88Jump2", "P82Host"]) == ["hc", "exec", "--on", p85_hbast, "--", "sudo", "-u", "<redacted>", "ssh", "-o", f"ProxyJump={p88_h1},{p88_h2}", p82_hh]
    assert pel._red.sanitize_val(["timeout", "-k", "5s", "30s", "ssh", "-J", "P85JumpHost", "P82Host"]) == ["timeout", "-k", "5s", "30s", "ssh", "-J", p85_hjump, p82_hh]
    assert pel._red.sanitize_val(["wsl.exe", "-d", "Ubuntu", "-u", "P82User", "--", "ssh", "-J", "P85JumpHost", "P82Host"]) == ["wsl.exe", "-d", "Ubuntu", "-u", "<redacted>", "--", "ssh", "-J", p85_hjump, p82_hh]
    assert pel._red.sanitize_val(["sudo", "-n", "echo", "ssh", "SafeWord"]) == ["sudo", "-n", "echo", "ssh", "SafeWord"]
    assert pel._red.sanitize_val(["echo", "sudo", "-u", "SafeWord"]) == ["echo", "sudo", "-u", "SafeWord"]
    assert pel._red.sanitize_val(["timeout", "--foreground", "30s", "ssh", "-o", "ProxyCommand=nc -PP87Login -xP86ProxyHost:3128 %h %p", "P82Host"]) == ["timeout", "--foreground", "30s", "ssh", "-o", f"ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p", p82_hh]
    assert pel._red.sanitize_val(["nice", "-n", "10", "ssh", "-o", "ProxyCommand=nc -PP87Login -xP86ProxyHost:3128 %h %p", "P82Host"]) == ["nice", "-n", "10", "ssh", "-o", f"ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p", p82_hh]
    assert pel._red.sanitize_val(["sudo", "-S", "echo", "ssh", "SafeWord"]) == ["sudo", "-S", "echo", "ssh", "SafeWord"]
    assert pel._red.sanitize_val(["sudo", "-Su", "P82User", "ssh", "P82Host", "-J", "P85JumpHost"]) == ["sudo", "-Su", "<redacted>", "ssh", p82_hh, "-J", p85_hjump]
    assert pel._red.sanitize_val(["ssh", "P82Host", "-J", "P85JumpHost"]) == ["ssh", p82_hh, "-J", p85_hjump]
    assert pel._red.sanitize_val(["ssh", "P82Host", "-o", "ProxyCommand=nc -PP87Login -xP86ProxyHost:3128 %h %p"]) == ["ssh", p82_hh, "-o", f"ProxyCommand=nc -P<redacted> -x{p86_hprx}:3128 %h %p"]
    assert pel._red.sanitize_val(["ssh", "P82Host", "ls", "-l", "SafeDir"]) == ["ssh", p82_hh, "ls", "-l", "SafeDir"]
    assert pel.redact_text("ssh -J P85JumpHost\nP82Host") == f"ssh -J {p85_hjump}\nP82Host"
    p90_tb_log = tmp_path / "p90_tb.jsonl"
    p90_long_cmd = 'ssh -o "ProxyCommand=nc ' + (" " * 2100) + ' -PP87Login -xP86ProxyHost:3128 %h %p" P82Host'
    pel.log_event("hook:p90", "p90_long_tb", p90_long_cmd, exc=RuntimeError(p90_long_cmd), log_path=str(p90_tb_log))
    p90_tb_raw = p90_tb_log.read_text(encoding="utf-8")
    assert all(lk not in p90_tb_raw for lk in ("P87Login", "P86ProxyHost", "P82Host")), p90_tb_raw
    p82_leaks = [lk for _, _, lks in p82_cases for lk in lks]
    p82_nat, p82_sl, p82_home = tmp_path / "p82_nat.jsonl", tmp_path / "p82_sl.jsonl", tmp_path / "p82_home"
    (p82_home / ".gemini" / "antigravity-cli" / "log").mkdir(parents=True)
    p82_lines = []
    for p82_i, (p82_in, _exp, _) in enumerate(p82_cases):
        pel.log_event("hook:p82", "p82_ev", f"P82M{p82_i} {p82_in}", log_path=str(p82_nat))
        sel.log_statusline_event("p82_sl", f"P82M{p82_i} {p82_in}", log_path=str(p82_sl))
        p82_m, p82_s = divmod(p82_i, 60)
        p82_lines.append(f"E1225 12:{20 + p82_m:02d}:{p82_s:02d}.000001 1 statusline_runner.go:1] failed P82M{p82_i} {p82_in}")
    (p82_home / ".gemini" / "antigravity-cli" / "log" / "cli-p82.log").write_text("\n".join(p82_lines) + "\n", encoding="utf-8")
    p82_nat_raw, p82_sl_raw = p82_nat.read_text(encoding="utf-8"), p82_sl.read_text(encoding="utf-8")
    for p82_lk in p82_leaks:
        assert p82_lk not in p82_nat_raw and p82_lk not in p82_sl_raw, p82_lk
    p82_argvs: List[List[str]] = []
    p82_raw_outs: List[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(scanner.shutil, "which", lambda *_a, **_kw: "C:\\Program Files\\herdr-core\\hc.exe")
        def _p82_run(argv: List[str], **_kw: object) -> subprocess.CompletedProcess[str]:
            p82_argvs.append(list(argv))
            res = p67_real_run([sys.executable, "-X", "utf8", "-c", argv[argv.index("-c") + 1], *argv[argv.index("-c") + 2:]], env=dict(os.environ, HOME=str(p82_home)), capture_output=True, text=True, timeout=15)
            p82_raw_outs.append(res.stdout)
            return res
        mp.setattr(scanner.subprocess, "run", _p82_run)
        p82_revs, p82_rerr = scanner.scan_remote_cli_logs("synthetic-win-peer-01", 0.0)
    assert p82_rerr is None and len(p82_revs) == len(p82_cases) and len(p82_raw_outs) == 1
    assert (len(subprocess.list2cmdline(p82_argvs[0]).encode("utf-16-le")) // 2 + 1) < 32767
    p92_128_argv = ["C:\\Program Files\\herdr-core\\hc.exe", "exec", "--on", "m" * 128, "--", "python3", "-X", "utf8", "-c", p82_argvs[0][p82_argvs[0].index("-c") + 1], "1799999999"]
    assert (len(subprocess.list2cmdline(p92_128_argv).encode("utf-16-le")) // 2 + 1) < 32767
    for p82_lk in p82_leaks:
        assert p82_lk not in p82_raw_outs[0], ("raw_packed_leak", p82_lk)
    p82_agg = scanner.aggregate_events(p82_revs, anonymize=True)
    p82_snap_s = json.dumps(collector.sanitize_snapshot({"machinesScanned": ["synthetic-win-peer-01"], "groups": p82_agg}, anonymize=True))
    for p82_lk in p82_leaks:
        assert p82_lk not in p82_snap_s, p82_lk
    p82_inbox = tmp_path / "p82_inbox"
    p82_inbox.mkdir()
    (p82_inbox / "latest.json").write_text(p82_snap_s, encoding="utf-8")
    with monkeypatch.context() as mp:
        mp.setattr(collector, "inbox_dir", lambda: str(p82_inbox))
        for p82_g in p82_agg:
            capfd.readouterr()
            assert collector._cmd_report(str(p82_g["fingerprint"]), dry_run=True) == 0
            p82_rep = json.loads(capfd.readouterr().out)
            for p82_lk in p82_leaks:
                assert p82_lk not in p82_rep.get("title", "") and p82_lk not in p82_rep.get("body", ""), (p82_lk, p82_rep)
    # Pass 54/55 P2: deterministic _q_end operation-count linear scaling guards on mixed-quote backslash headers
    for op_line in (
        'curl.exe -H \\"X-Api-Key: mixed-data\u201d https://example.invalid\n',
        'curl.exe -H \\"X-Api-Key: mixed-data\u201d https://example.invalid; ',
        'curl.exe -H\\"X-Api-Key: mixed-data\u201d https://example.invalid; ',
        'curl.exe --header=\\"X-Api-Key: mixed-data\u201d https://example.invalid; ',
    ):
        op_counts: List[int] = []
        for rep in (32, 128):
            ops = [0]
            import types as _types
            def _trace_q(frame: _types.FrameType, event: str, _arg: Optional[str], _o: List[int] = ops) -> Optional[Callable[[_types.FrameType, str, Optional[str]], object]]:
                if event == "line" and frame.f_code.co_name == "_q_end": _o[0] += 1
                return _trace_q
            sys.settrace(_trace_q)
            try: red_op = pel.redact_text(op_line * rep)
            finally: sys.settrace(None)
            assert "mixed-data" not in red_op and red_op.count("https://example.invalid") == rep
            op_counts.append(ops[0])
        assert op_counts[1] <= op_counts[0] * 5.0, (op_line, op_counts)
    # Pass 92 P2: MCP server bounded daemon worker pool (max_workers=1 spawns at most 1 dispatch thread across 24 calls)
    import io as _io, threading as _th, mcp_jsonrpc_server as _mcp_srv  # noqa: PLC0415
    p92_tids, p92_lock = set(), _th.Lock()
    p92_conc, p92_max_conc, p92_starts = [0], [0], [0]
    p92_entered, p92_release = _th.Event(), _th.Event()
    def _p92_handler(_n: str, args: Dict[str, object], _c: str) -> Tuple[bool, Dict[str, object]]:
        with p92_lock:
            p92_tids.add(_th.get_ident())
            p92_conc[0] += 1
            p92_max_conc[0] = max(p92_max_conc[0], p92_conc[0])
        if args.get("n") == 1:
            p92_entered.set()
            p92_release.wait(2.0)
        with p92_lock: p92_conc[0] -= 1
        return True, {"n": args.get("n")}
    def _p92_stdin() -> Iterable[str]:
        yield json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 1}}}) + "\n"
        p92_entered.wait(2.0)
        for i in range(2, 25):
            yield json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call", "params": {"name": "w", "arguments": {"n": i}}}) + "\n"
        p92_release.set()
    p92_out = _io.StringIO()
    p92_orig_start = _th.Thread.start
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", _p92_stdin())
        mp.setattr(sys, "stdout", p92_out)
        mp.setattr(_th.Thread, "start", lambda self: (p92_starts.__setitem__(0, p92_starts[0] + 1), p92_orig_start(self))[1])
        _mcp_srv.serve_stdio("p92_pool", "1.0", [], _p92_handler, is_async_tool=lambda _n, _a: True, max_workers=1)
    p92_resps = [json.loads(l) for l in p92_out.getvalue().splitlines() if l.strip()]
    assert len(p92_resps) == 24 and len(p92_tids) == 1 and p92_max_conc[0] == 1 and p92_starts[0] == 2, (len(p92_resps), len(p92_tids), p92_max_conc[0], p92_starts[0])
    # Pass 93 regressions: SSH esc-span scoping, >280B lookbehind, cmd=/quoted-rel-path, nested SSH & non-FP, env-/sudo-R wrappers, MCP hung-cancel EOF + overload, statusline closed-stdout exit 0, Py3.8 AST & 128-char Windows UTF-16 budget
    p93_cases = (
        ("ssh GateDest msg=" + json.dumps(json.dumps(["curl", "--user", "GateLogin:GatePassword"])), ("GateDest", "GateLogin", "GatePassword"), ()),
        ("ssh -i " + "a" * 150 + " -i " + "b" * 142 + ' -J "GateOne,\\"GateTwo\\"" GateDest', ("GateOne", "GateTwo", "GateDest"), ()),
        ("cmd=ssh -J GateJump GateDest", ("GateJump", "GateDest"), ()),
        ('cmd="ssh -J GateJump GateDest"', ("GateJump", "GateDest"), ()),
        ('"bin folder/ssh" -J GateJump GateDest', ("GateJump", "GateDest"), ()),
        ('cmd="bin folder/ssh" -J GateJump GateDest', ("GateJump", "GateDest"), ()),
        ("ssh GateDest ssh -J GateJump GateInner", ("GateDest", "GateJump", "GateInner"), ()),
        ('ssh GateDest "ssh -J GateJump GateInner"', ("GateDest", "GateJump", "GateInner"), ()),
        ("ssh -- GateDest ssh -J GateJump GateInner", ("GateDest", "GateJump", "GateInner"), ()),
        ("ssh GateDest echo ssh SafeWord", ("GateDest",), ("SafeWord",)),
        ('ssh GateDest "echo ssh SafeWord"', ("GateDest",), ("SafeWord",)),
        ("ssh GateDest echo ssh SafeWord; ssh -J GateJump GateInner", ("GateDest", "GateJump", "GateInner"), ("SafeWord",)),
        ("ssh -- GateDest -l SafeWord", ("GateDest",), ("SafeWord",)),
        ("mode=ssh SafeWord", (), ("SafeWord",)),
        ('"failed to start /usr/bin/ssh" SafeWord', (), ("SafeWord",)),
        (json.dumps(["ssh", "GateDest", "ssh", "-J", "GateJump", "GateInner"]), ("GateDest", "GateJump", "GateInner"), ()),
        (json.dumps(["ssh", "GateDest", "sudo", "-R", "/mnt", "ssh", "-J", "GateJump", "GateInner"]), ("GateDest", "GateJump", "GateInner"), ()),
        (json.dumps(["ssh", "GateDest", "echo", "ssh", "SafeWord"]), ("GateDest",), ("SafeWord",)),
        (json.dumps(["env", "-", "ssh", "-o", "ProxyCommand=nc -PGateLogin -xGateProxy:3128 %h %p", "GateDest"]), ("GateLogin", "GateProxy", "GateDest"), ()),
        (json.dumps(["env", "--block-signal", "ssh", "-J", "GateJump", "GateDest"]), ("GateJump", "GateDest"), ()),
        (json.dumps(["sudo", "-R", "/mnt", "ssh", "-J", "GateJump", "GateDest"]), ("GateJump", "GateDest"), ()),
        (json.dumps(["sudo", "--chroot", "/mnt", "ssh", "-J", "GateJump", "GateDest"]), ("GateJump", "GateDest"), ()),
        ("ssh GateDest env - ssh -J GateJump GateInner", ("GateDest", "GateJump", "GateInner"), ()),
        ("ssh GateDest sudo -u GateAdmin ssh -J GateJump GateInner", ("GateDest", "GateAdmin", "GateJump", "GateInner"), ()),
        ("ssh GateDest timeout 30 ssh -J GateJump GateInner", ("GateDest", "GateJump", "GateInner"), ()),
        ("ssh GateDest FOO=1 ssh -J GateJump GateInner", ("GateDest", "GateJump", "GateInner"), ()),
        ('ssh GateDest "env - ssh -J GateJump GateInner"', ("GateDest", "GateJump", "GateInner"), ()),
        ('ssh GateDest "sudo -u GateAdmin ssh -J GateJump GateInner"', ("GateDest", "GateAdmin", "GateJump", "GateInner"), ()),
        ('ssh GateDest env - ssh -J "GateOne,\\"GateTwo\\"" GateInner', ("GateDest", "GateOne", "GateTwo", "GateInner"), ()),
        ('ssh GateDest sh -c "echo ssh SafeWord"', ("GateDest",), ("SafeWord",)),
        ("ssh GateDest sudo echo ssh SafeWord", ("GateDest",), ("SafeWord",)),
        (json.dumps(["ssh", "GateDest", "FOO=1", "ssh", "-J", "GateJump", "GateInner"]), ("GateDest", "GateJump", "GateInner"), ()),
    )
    for p93_in, p93_lks, p93_kps in p93_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            r1 = fn(p93_in); r2 = fn(r1)
            assert r1 == r2, (p93_in, r1, r2)
            for lk in p93_lks: assert lk not in r1, (lk, p93_in, r1)
            for kp in p93_kps: assert kp in r1, (kp, p93_in, r1)
    # MCP server: cancelled hung worker with queued req 2 must exit promptly on EOF; max_pending enforces overload without blocking cancel
    p93_e1, p93_rel1 = _th.Event(), _th.Event()
    def _p93_h(_n: str, args: Dict[str, object], _c: str) -> Tuple[bool, Dict[str, object]]:
        if args.get("n") == 1:
            p93_e1.set(); p93_rel1.wait(5.0)
        return False, {"n": args.get("n")}
    def _p93_in() -> Iterable[str]:
        yield json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 1}}}) + "\n"
        p93_e1.wait(2.0)
        yield json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 2}}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 3}}}) + "\n"
    p93_out = _io.StringIO()
    p93_t0 = time.monotonic()
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", _p93_in())
        mp.setattr(sys, "stdout", p93_out)
        _mcp_srv.serve_stdio("p93_eof", "1.0", [], _p93_h, is_async_tool=lambda _n, _a: True, max_workers=1, max_pending=1, eof_drain_grace_sec=0.1)
    p93_dt = time.monotonic() - p93_t0
    p93_rel1.set()
    p93_resps = [json.loads(l) for l in p93_out.getvalue().splitlines() if l.strip()]
    assert p93_dt < 1.5 and any(r.get("id") == 3 and r.get("error", {}).get("code") == -32001 for r in p93_resps), (p93_dt, p93_resps)
    # Pass 94 MCP regression: idle worker + burst (req 2 cancelled & hung, req 3 queued) with max_workers=2 completes req 3 promptly on EOF
    p94_e1, p94_e2, p94_rel2 = _th.Event(), _th.Event(), _th.Event()
    def _p94_h(_n: str, args: Dict[str, object], _c: str) -> Tuple[bool, Dict[str, object]]:
        if args.get("n") == 1: p94_e1.set(); return False, {"n": 1}
        if args.get("n") == 2: p94_e2.set(); p94_rel2.wait(5.0); return False, {"n": 2}
        return False, {"n": args.get("n")}
    def _p94_in() -> Iterable[str]:
        yield json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 1}}}) + "\n"
        p94_e1.wait(2.0)
        yield json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 2}}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 3}}}) + "\n"
        p94_e2.wait(2.0)
        yield json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 2}}) + "\n"
    p94_out, p94_t0 = _io.StringIO(), time.monotonic()
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", _p94_in())
        mp.setattr(sys, "stdout", p94_out)
        _mcp_srv.serve_stdio("p94_idle", "1.0", [], _p94_h, is_async_tool=lambda _n, _a: True, max_workers=2, eof_drain_grace_sec=0.1)
    p94_dt = time.monotonic() - p94_t0
    p94_rel2.set()
    p94_ids = {json.loads(l)["id"] for l in p94_out.getvalue().splitlines() if l.strip()}
    assert p94_dt < 1.5 and p94_ids == {1, 3}, (p94_dt, p94_ids)
    # Statusline real subprocess: closed buffered stdout exits 0 with empty stderr
    p93_sl = str(REPO_ROOT / "statusline" / "statusline.py")
    p93_env = {"PYTEST_CURRENT_TEST": "p93", "HOME": str(tmp_path / "nohome"), "PATH": os.environ.get("PATH", ""), "NO_COLOR": "1", "OMO_SURFACE_BASE": str(tmp_path / "nosurf"), "AGY_OMO_DISABLE_ERROR_LOG": "1"}
    for p93_closed in (False, True):
        p93_proc = subprocess.Popen([sys.executable, "-X", "utf8", "-B", "-I", p93_sl], env=p93_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p93_proc.stdin is not None and p93_proc.stdout is not None and p93_proc.stderr is not None
        if p93_closed: p93_proc.stdout.close()
        p93_proc.stdin.write(b'{"cost":{"total_usd":1.23}}'); p93_proc.stdin.close(); p93_proc.wait(timeout=6)
        p93_so = b"" if p93_closed else p93_proc.stdout.read()
        p93_se = p93_proc.stderr.read()
        p93_proc.stderr.close()
        if not p93_closed: p93_proc.stdout.close()
        assert p93_proc.returncode == 0 and p93_se == b"" and (p93_closed or b"$1.23" in p93_so), (p93_closed, p93_proc.returncode, p93_so, p93_se)
    # Pass 93/94 cross-version guard: packed remote scanner must parse cleanly under Python 3.8 grammar and fit Windows UTF-16 & Linux ARG_MAX budgets
    import ast as _ast, lzma as _lz, re as _re  # noqa: PLC0415
    p93_enc, p93_ol = scanner._pack_remote_scanner()
    p93_m = _re.search(r"\)\[:(\d+)\];exec\(lzma\.decompress\(b\)\)", p93_ol)
    assert p93_m is not None
    p93_lz = b"".join(sum((ord(c) - 0x4E00) << (14 * k) for k, c in enumerate(p93_enc[j:j + 4])).to_bytes(7, "big") for j in range(0, len(p93_enc), 4))[:int(p93_m.group(1))]
    p93_src = _lz.decompress(p93_lz).decode("utf-8")
    assert _ast.parse(p93_ol, feature_version=(3, 8)) is not None and _ast.parse(p93_src, feature_version=(3, 8)) is not None
    p93_u16 = len(subprocess.list2cmdline([r"C:\Program Files\herdr-core\hc.exe", "exec", "--on", "a" * 128, "--", "python3", "-X", "utf8", "-c", p93_ol, "1800000000"]).encode("utf-16-le")) // 2 + 1
    assert p93_u16 <= 32767 and len(p93_ol.encode("utf-8")) < 131072, (p93_u16, len(p93_ol.encode("utf-8")))
    # Pass 95 regression: wrapper account/host options (sudo/doas/wsl/hc) sanitize independently of SSH, preserve SafeWord, and match packed scanner
    p95_cases: Tuple[Tuple[str, Tuple[str, ...], Tuple[str, ...]], ...] = (
        ("sudo -u GateAdmin ssh GateDest", ("GateAdmin", "GateDest"), ()),
        ("wsl -u GateAdmin -e ssh GateDest", ("GateAdmin", "GateDest"), ()),
        ("sudo -h GateServer ssh GateDest", ("GateServer", "GateDest"), ()),
        ("ssh GateDest sudo -u GateAdmin echo SafeWord", ("GateDest", "GateAdmin"), ("SafeWord",)),
        (json.dumps(["ssh", "GateDest", "sudo", "-u", "GateAdmin", "echo", "SafeWord"]), ("GateDest", "GateAdmin"), ("SafeWord",)),
        (json.dumps(["ssh", "GateDest", "sudo", "-u", "GateAdmin", "ssh", "-J", "GateJump", "GateInner"]), ("GateDest", "GateAdmin", "GateJump", "GateInner"), ()),
        (json.dumps(["sudo", "--host=GateServer", "--other-user=GateAdmin", "echo", "SafeWord"]), ("GateServer", "GateAdmin"), ("SafeWord",)),
        (json.dumps(["hc", "exec", "--on", "GatePeer", "--", "sudo", "-u", "GateAdmin", "echo", "SafeWord"]), ("GatePeer", "GateAdmin"), ("SafeWord",)),
        ("doas -u GateAdmin echo SafeWord", ("GateAdmin",), ("SafeWord",)),
        ("sudo -Su GateAdmin echo SafeWord", ("GateAdmin",), ("SafeWord",)),
        ("sudo -R /mnt -h GateServer -u GateAdmin echo SafeWord", ("GateServer", "GateAdmin"), ("SafeWord",)),
        ("sudo --host=GateServer --other-user=GateAdmin echo SafeWord", ("GateServer", "GateAdmin"), ("SafeWord",)),
        ("sudo -h -u GateAdmin echo SafeWord", ("GateAdmin",), ("SafeWord", "-h")),
        ("hc exec --on GatePeer -- sudo -u GateAdmin echo SafeWord", ("GatePeer", "GateAdmin"), ("SafeWord",)),
        ('ssh GateDest "sudo -u GateAdmin echo SafeWord"', ("GateDest", "GateAdmin"), ("SafeWord",)),
        ("sudo echo -u SafeWord", (), ("SafeWord",)),
        ("sudo -S echo ssh SafeWord", (), ("SafeWord",)),
        ("echo sudo -u SafeWord", (), ("SafeWord",)),
        ("wsl -e echo -u SafeWord", (), ("SafeWord",)),
        (json.dumps(["sudo", "echo", "-u", "SafeWord"]), (), ("SafeWord",)),
        (json.dumps(["sudo", "-n", "echo", "ssh", "SafeWord"]), (), ("SafeWord",)),
        # Pass 96 regressions: timeout -- / nested SSH argv, shell-escaped/quoted wrappers, backtick command substitution
        (json.dumps(["timeout", "--", "5", "sudo", "-u", "GateAdmin", "echo", "SafeWord"]), ("GateAdmin",), ("SafeWord",)),
        (json.dumps(["timeout", "--", "5", "sudo", "-h", "GateServer", "ssh", "GateDest"]), ("GateServer", "GateDest"), ()),
        (json.dumps(["ssh", "GateDest", "timeout", "5", "sudo", "-u", "GateAdmin", "ssh", "-J", "GateJump", "GateInner"]), ("GateDest", "GateAdmin", "GateJump", "GateInner"), ()),
        (json.dumps(["ssh", "GateDest", "timeout", "--", "5", "sudo", "-u", "GateAdmin", "echo", "SafeWord"]), ("GateDest", "GateAdmin"), ("SafeWord",)),
        ("s\\udo -u GateAdmin echo SafeWord", ("GateAdmin",), ("SafeWord",)),
        ('su"do" -u GateAdmin echo SafeWord', ("GateAdmin",), ("SafeWord",)),
        ("echo `sudo -u GateAdmin whoami`", ("GateAdmin",), ("whoami",)),
        ("echo `sudo -u GateAdmin` SafeWord", ("GateAdmin",), ("SafeWord",)),
        ("echo `ssh GateDest` SafeWord", ("GateDest",), ("SafeWord",)),
        ("echo $(sudo -u GateAdmin whoami)", ("GateAdmin",), ("whoami",)),
        ("d\\oas -u GateAdmin echo SafeWord", ("GateAdmin",), ("SafeWord",)),
        ('ws"l" -u GateAdmin -e ssh GateDest', ("GateAdmin", "GateDest"), ()),
        ("h\\c exec --on GatePeer -- echo SafeWord", ("GatePeer",), ("SafeWord",)),
        # Pass 97 regressions: multiple backtick substitutions and long wrapper options inside backticks preserve SafeWord
        ("echo `ssh GateDest` `ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord",)),
        ("echo `sudo -u GateAdmin` `ssh GateInner` SafeWord", ("GateAdmin", "GateInner"), ("SafeWord",)),
        ("echo `ssh GateDest echo hi` `ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord",)),
        ("echo `sudo --user GateAdmin` SafeWord", ("GateAdmin",), ("SafeWord",)),
        ("echo `sudo --user=GateAdmin` SafeWord", ("GateAdmin",), ("SafeWord",)),
        ("echo `sudo --host=GateServer` SafeWord", ("GateServer",), ("SafeWord",)),
        ("echo `wsl --user GateAdmin` SafeWord", ("GateAdmin",), ("SafeWord",)),
        # Pass 98 regressions: non-whitespace boundaries after closing backticks & adjacent $(...) substitutions
        ("echo `ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo `sudo --user=GateAdmin`SafeWord", ("GateAdmin",), ("SafeWord", "`SafeWord")),
        ("echo `sudo --host=GateServer`SafeWord", ("GateServer",), ("SafeWord", "`SafeWord")),
        ("echo `sudo -u GateAdmin`-`ssh GateInner`SafeWord", ("GateAdmin", "GateInner"), ("SafeWord", "-")),
        ("echo $(ssh GateDest)-$(ssh GateInner) SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo $(sudo --user=GateAdmin)SafeWord", ("GateAdmin",), ("SafeWord", ")SafeWord")),
        # Pass 99 regressions: shell-aware backtick spans (PowerShell escapes, single-quoted/3-backslash/multiline), nested SSH substitutions, s`sh
        ('Write-Output "line`n"; curl.exe -u alice:foo`$GateSecret SafeWord', ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("echo '`' `ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo \\\\\\` `ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("ssh GateDest echo $(ssh GateInner hostname) SafeWord", ("GateDest", "GateInner"), ("hostname", "SafeWord")),
        ("ssh GateDest (ssh GateInner hostname) SafeWord", ("GateDest", "GateInner"), ("hostname", "SafeWord")),
        ('ssh GateDest "echo $(ssh GateInner hostname)" SafeWord', ("GateDest", "GateInner"), ("hostname", "SafeWord")),
        ("s`sh GateDest SafeWord", ("GateDest",), ("SafeWord",)),
        # Pass 100 regressions: unquoted PowerShell escapes + ambiguous credential tails, possessive apostrophes, process substitutions
        ("Write-Output foo` bar; curl.exe -u alice:foo`$GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("s`sh GateDest; curl.exe -u alice:foo`$GateSecret SafeWord", ("GateDest", "GateSecret", "alice:foo"), ("SafeWord",)),
        ("Write-Output a`$b; curl.exe -u alice:foo`$GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("Write-Output foo` bar; `ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("Write-Output ` bar; curl.exe -u alice:foo`Secret SafeWord", ("Secret", "alice:foo"), ("SafeWord",)),
        ("echo `foo; curl.exe -u alice:foo`$GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ('echo `curl.exe --"to"ken foo`$GateSecret` SafeWord', ("GateSecret",), ("SafeWord",)),
        ("users' command: echo `ssh GateDest`-`ssh GateInner` 'SafeWord'", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("users' `ssh GateDest`-`ssh GateInner` and admins' key", ("GateDest", "GateInner"), ("key", "-")),
        ("ssh GateDest cat <(ssh GateInner hostname) SafeWord", ("GateDest", "GateInner"), ("hostname", "SafeWord")),
        ("ssh GateDest cat >(ssh GateInner hostname) SafeWord", ("GateDest", "GateInner"), ("hostname", "SafeWord")),
        ("ssh GateDest echo ssh SafeWord", ("GateDest",), ("echo ssh SafeWord",)),
        # Pass 101 regressions: PowerShell escaped separators, word-prefixed POSIX substitutions, escaped apostrophes, remote SSH control-flow, backtick-wrapped shell -c
        ("curl.exe -u alice:foo` GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("curl.exe -u alice:foo`;GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("curl.exe -u alice:foo`|GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("curl.exe -u alice:foo`&GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ('curl.exe --"to"ken foo` GateSecret SafeWord', ("GateSecret",), ("SafeWord",)),
        ("echo prefix`ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo dir/`ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo foo_`ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo key:`ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo `' `ssh GateDest`-`ssh GateInner` 'SafeWord'", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("ssh GateDest 'if ssh GateInner hostname; then echo SafeWord; fi'", ("GateDest", "GateInner"), ("SafeWord",)),
        ('ssh GateDest "if ssh GateInner hostname; then echo SafeWord; fi"', ("GateDest", "GateInner"), ("SafeWord",)),
        ("ssh GateDest if ssh GateInner hostname; then echo SafeWord; fi", ("GateDest", "GateInner"), ("SafeWord",)),
        ("ssh GateDest 'while ssh GateInner true; do ssh GateThird hostname; done'", ("GateDest", "GateInner", "GateThird"), ("hostname",)),
        ('ssh GateDest "if false; then echo SafeA; elif ssh GateInner hostname; then echo SafeB; else ssh GateThird hostname; fi"', ("GateDest", "GateInner", "GateThird"), ("SafeA", "SafeB")),
        ("ssh GateDest if echo ssh SafeWord; then echo ok; fi", ("GateDest",), ("if echo ssh SafeWord",)),
        ('`bash -c "echo SafeWord"`', (), ("SafeWord",)),
        ("`sh -c 'echo SafeWord'`", (), ("SafeWord",)),
        ('`bash -c "echo statusline_runner.go failed"`', (), ("statusline_runner.go failed",)),
        ('`curl --token=GateSecret; bash -c "echo SafeWord"`', ("GateSecret",), ("SafeWord",)),
        ('`sudo --host=GateServer; sh -c "ssh GateInner hostname"`', ("GateServer", "GateInner"), ("hostname",)),
        # Pass 102 regressions: PowerShell continuations/escaped punct, word-prefixed spaced/compound POSIX substitutions, literal echo/printf preservation
        ("Write-Output `!; curl.exe -u alice:foo` GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("Write-Output `;; curl.exe -u alice:foo` GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("echo prefix` ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo prefix`\tssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo prefix`command ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo prefix`true; ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ('ssh GateDest if ssh GateInner; then echo "ssh SafeWord"; fi', ("GateDest", "GateInner"), ('"ssh SafeWord"',)),
        ('ssh GateDest if ssh GateInner; then printf "ssh SafeWord"; fi', ("GateDest", "GateInner"), ('"ssh SafeWord"',)),
        ("echo prefix` ssh GateDest `-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("echo prefix` ssh GateDest\t`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
        ("Write-Output foo` bar `ssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
    )
    for p95_in, p95_lks, p95_kps in p95_cases:
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            r1 = fn(p95_in); r2 = fn(r1)
            assert r1 == r2, (p95_in, r1, r2)
            for lk in p95_lks: assert lk not in r1, (lk, p95_in, r1)
            for kp in p95_kps: assert kp in r1, (kp, p95_in, r1)
    p95_home = tmp_path / "p95_rem_home"
    p95_ld = p95_home / ".gemini" / "antigravity-cli" / "log"
    p95_ld.mkdir(parents=True)
    import datetime as _dt95  # noqa: PLC0415
    p95_now = _dt95.datetime.now()
    (p95_ld / "cli-p95.log").write_text(
        "\n".join(f"I{p95_now:%m%d %H:%M:%S}.000001 {100 + i} statusline_runner.go:262] statusline: command failed: {c[0]}" for i, c in enumerate(p95_cases)) + "\n",
        encoding="utf-8",
    )
    p95_pr = subprocess.run([sys.executable, "-X", "utf8", "-c", p93_ol, str(int(time.time() - 3600))], env=dict(os.environ, HOME=str(p95_home), LC_ALL="C"), capture_output=True, text=True, timeout=15)
    assert p95_pr.returncode == 0, p95_pr.stderr
    p95_rows = json.loads(p95_pr.stdout)["lines"]
    assert len(p95_rows) == len(p95_cases)
    for (p95_in, p95_lks, p95_kps), p95_row in zip(p95_cases, p95_rows):
        p95_line = str(p95_row.get("line") or "")
        for lk in p95_lks: assert lk not in p95_line, ("remote", lk, p95_in, p95_line)
        for kp in p95_kps: assert kp in p95_line, ("remote", kp, p95_in, p95_line)
    # Pass 95 MCP regression: sustained queued+cancelled and unmatched notifications/cancelled keep cancelled strictly bounded
    p95_e1, p95_rel1, p95_s1, p95_s2 = _th.Event(), _th.Event(), _th.Event(), _th.Event()
    p95_snaps: Dict[str, Tuple[int, ...]] = {}
    p95_tid = _th.get_ident()
    p95_ran: List[object] = []
    def _p95_h(_n: str, args: Dict[str, object], _c: str) -> Tuple[bool, Dict[str, object]]:
        p95_ran.append(args.get("n"))
        if args.get("n") == 1: p95_e1.set(); p95_rel1.wait(5.0)
        if args.get("n") == 77: return False, {"txt": "surr \ud800 ok"}
        return False, {"n": args.get("n")}
    class _P95Out(_io.StringIO):
        def write(self, s: str) -> int:
            res = super().write(s)
            if '"id": 99998' in s or '"id":99998' in s or '"id": 99999' in s or '"id":99999' in s:
                fr = sys._current_frames()[p95_tid]
                while fr is not None and fr.f_code.co_name != "serve_stdio": fr = fr.f_back
                if fr is not None:
                    tag = "q" if "99998" in s else "u"
                    p95_snaps[tag] = (len(fr.f_locals["pending"]), len(fr.f_locals["active_cancels"]), len(fr.f_locals["cancelled"]), int(fr.f_locals["cancel_limit"]))
                (p95_s1 if "99998" in s else p95_s2).set()
            return res
    def _p95_in() -> Iterable[str]:
        yield json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 42}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 43}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 42, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 42}}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 43, "method": "ping"}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 77, "method": "tools/call", "params": {"name": "s", "arguments": {"n": 77}}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "w", "arguments": {"n": 1}}}) + "\n"
        p95_e1.wait(2.0)
        for k in range(2, 502):
            yield json.dumps({"jsonrpc": "2.0", "id": k, "method": "tools/call", "params": {"name": "w", "arguments": {"n": k}}}) + "\n"
            yield json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": k}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 99998, "method": "ping"}) + "\n"
        p95_s1.wait(2.0)
        for k in range(5000, 5500):
            yield json.dumps({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": k}}) + "\n"
        yield json.dumps({"jsonrpc": "2.0", "id": 99999, "method": "ping"}) + "\n"
        p95_s2.wait(2.0)
        p95_rel1.set()
    p95_out = _P95Out()
    with monkeypatch.context() as mp:
        mp.setattr(sys, "stdin", _p95_in())
        mp.setattr(sys, "stdout", p95_out)
        _mcp_srv.serve_stdio("p95_cap", "1.0", [], _p95_h, is_async_tool=lambda n, _a: n == "w", max_workers=1, max_pending=1, eof_drain_grace_sec=0.1)
    p95_resps = [json.loads(l) for l in p95_out.getvalue().splitlines() if l.strip()]
    p95_rids = {r["id"] for r in p95_resps}
    assert 42 not in p95_ran and 42 not in p95_rids and 43 not in p95_rids and p95_rids == {1, 77, 99998, 99999}, (p95_ran, p95_rids)
    assert "surr ? ok" in json.dumps([r for r in p95_resps if r["id"] == 77][0])
    assert p95_snaps.get("q") == (0, 1, 0, 256) and p95_snaps.get("u") == (0, 1, 256, 256), p95_snaps
    # Pass 96 regression: lone UTF-16 surrogate in peer JSONL does not abort fleet collection or atomic snapshot serialization
    p96_inbox = tmp_path / "p96_surr_inbox"
    p96_peer_bytes = (
        '{"ts":' + str(time.time()) + ',"component":"hook","event":"e_surr","message":"bad \\ud800 entry","os":"linux"}\n'
        + json.dumps({"ts": time.time(), "component": "hook", "event": "e_ok", "message": "healthy entry", "os": "linux"}) + "\n"
    ).encode("utf-8")
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "p96_empty.jsonl"))
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(p96_inbox))
        mp.setattr(collector.transport, "list_machines", lambda: [{"name": "peer-surr", "state": "connected"}])
        mp.setattr(collector.transport, "remote_read_checked", lambda _m, rel: ("ok", p96_peer_bytes) if rel.endswith(".jsonl") else ("missing", None))
        mp.setattr(collector.scanner, "scan_remote_cli_logs", lambda _m, _s: ([], None))
        mp.setattr(collector, "scan_local_cli_logs", lambda since_ts=0.0, host_label="local", errors_out=None: [])
        p96_snap = collector.collect_fleet(hours=48.0, include_cli_logs=False, anonymize=True)
    assert p96_snap["totalEvents"] == 2 and len(p96_snap["groups"]) == 2
    p96_saved = json.loads((p96_inbox / "latest.json").read_text(encoding="utf-8"))
    assert p96_saved["totalEvents"] == 2 and any("healthy entry" in g["sampleMessage"] for g in p96_saved["groups"]) and any("bad ? entry" in g["sampleMessage"] for g in p96_saved["groups"])
    # Pass 97 regressions: peer JSONL records with U+2028/U+0085 survive LF splitting; both MCP proxies handle lone surrogate in filtered tools/list
    p97_inbox = tmp_path / "p97_uni_inbox"
    p97_peer = (
        json.dumps({"ts": time.time(), "component": "hook", "event": "e_ls", "message": "line\u2028sep", "os": "linux"}, ensure_ascii=False) + "\n"
        + json.dumps({"ts": time.time(), "component": "hook", "event": "e_nel", "message": "next\u0085line", "os": "linux"}, ensure_ascii=False) + "\n"
        + json.dumps({"ts": time.time(), "component": "hook", "event": "e_pl", "message": "plain ok", "os": "linux"}, ensure_ascii=False) + "\n"
    ).encode("utf-8")
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "p97_empty.jsonl"))
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(p97_inbox))
        mp.setattr(collector.transport, "list_machines", lambda: [{"name": "peer-uni", "state": "connected"}])
        mp.setattr(collector.transport, "remote_read_checked", lambda _m, rel: ("ok", p97_peer) if rel.endswith(".jsonl") else ("missing", None))
        mp.setattr(collector.scanner, "scan_remote_cli_logs", lambda _m, _s: ([], None))
        mp.setattr(collector, "scan_local_cli_logs", lambda since_ts=0.0, host_label="local", errors_out=None: [])
        p97_snap = collector.collect_fleet(hours=48.0, include_cli_logs=False, anonymize=True)
    assert p97_snap["totalEvents"] == 3 and len(p97_snap["groups"]) == 3 and not p97_snap["collectionErrors"], p97_snap
    p97_raw = b'{"jsonrpc":"2.0","id":1,"result":{"tools":[{"name":"ok_tool","description":"bad \\ud800 desc"},{"name":"bad tool!"}]}}\n'
    p97_n, p97_b = proxy.filter_server_line(p97_raw, drop_null_id_errors=True, server_prefix="srv"), bundle_proxy._filter_server(p97_raw, "srv")
    assert p97_n is not None and p97_b is not None
    assert json.loads(p97_n.decode("utf-8"))["result"]["tools"] == [{"name": "ok_tool", "description": "bad ? desc"}]
    assert json.loads(p97_b.decode("utf-8"))["result"]["tools"] == [{"name": "ok_tool", "description": "bad ? desc"}]
    # Pass 99/100 multiline backtick substitution + linear-scaling guards (trailing backtick & quoted SSH backticks)
    p99_ml = pel.redact_text("echo `\nssh GateDest`-`ssh GateInner` SafeWord")
    assert "GateDest" not in p99_ml and "GateInner" not in p99_ml and "SafeWord" in p99_ml and pel.redact_text(p99_ml) == p99_ml
    p100_ml = pel.redact_text("Write-Output foo `\ncurl.exe -u alice:foo`Secret SafeWord")
    assert "Secret" not in p100_ml and "alice:foo" not in p100_ml and "SafeWord" in p100_ml and pel.redact_text(p100_ml) == p100_ml
    p99_t0 = time.monotonic()
    _ = pel.redact_text(("sudo " * 20000) + "`")
    assert (time.monotonic() - p99_t0) < 2.0
    _ = pel.redact_text('ssh GateDest "' + "`a" * 512 + '" SafeWord')
    p100_s1 = time.perf_counter(); p100_r1 = pel.redact_text('ssh GateDest "' + "`a" * 8192 + '" SafeWord'); p100_d1 = time.perf_counter() - p100_s1
    p100_s2 = time.perf_counter(); p100_r2 = pel.redact_text('ssh GateDest "' + "`a" * 32768 + '" SafeWord'); p100_d2 = time.perf_counter() - p100_s2
    assert "GateDest" not in p100_r1 and "SafeWord" in p100_r1 and "GateDest" not in p100_r2 and "SafeWord" in p100_r2
    assert p100_d2 < 1.5 and (p100_d2 / max(p100_d1, 0.005)) < 8.5, (p100_d1, p100_d2)
    # Pass 101 P1-4/P1-5 regressions: concurrent real-logger serialization with sequential controls + backtick shell -c across loggers and fleet snapshot
    p101_sample = "echo `ssh GateDest`-`ssh GateInner` SafeWord"
    p101_inputs = (p101_sample + "`x" * 16000, "echo " + "`x` " * 2800, p101_sample, "echo foo")
    for p101_inp in p101_inputs:
        p101_seq = pel.redact_text(p101_inp)
        assert "GateDest" not in p101_seq and "GateInner" not in p101_seq, p101_seq
    p101_lp = tmp_path / "p101_conc.jsonl"
    p101_slp = tmp_path / "p101_sl.jsonl"
    assert pel.log_event("statusline", "p101_bt_sh", '`bash -c "echo statusline_runner.go failed"`', log_path=str(p101_lp)) is True
    assert sel.log_statusline_event("p101_bt_sh", '`sh -c \'echo SafeWord\'`', log_path=str(p101_slp)) is True
    p101_errs: List[str] = []
    p101_sw = sys.getswitchinterval()
    try:
        sys.setswitchinterval(0.0005)
        def _p101_w(wid: int) -> None:
            for k in range(40):
                if not pel.log_event("mcp", f"p101_{wid}_{k}", p101_inputs[(wid + k) % len(p101_inputs)], log_path=str(p101_lp)):
                    p101_errs.append(f"false:{wid}:{k}")
        p101_ts = [_th.Thread(target=_p101_w, args=(w,)) for w in range(4)]
        for t in p101_ts: t.start()
        for t in p101_ts: t.join()
    finally:
        sys.setswitchinterval(p101_sw)
    assert not p101_errs, p101_errs
    p101_raw = p101_lp.read_text(encoding="utf-8")
    assert "GateDest" not in p101_raw and "GateInner" not in p101_raw
    assert len([l for l in p101_raw.splitlines() if l.strip()]) == 161
    p101_inbox = tmp_path / "p101_inbox"
    p101_peer = (json.dumps({"ts": time.time(), "component": "hook", "event": "e_bt", "message": '`bash -c "echo statusline_runner.go failed"`', "os": "linux"}) + "\n").encode("utf-8")
    with monkeypatch.context() as mp:
        mp.setenv("AGY_OMO_ERROR_LOG_PATH", str(tmp_path / "p101_empty.jsonl"))
        mp.setenv("AGY_OMO_LOG_INBOX_DIR", str(p101_inbox))
        mp.setattr(collector.transport, "list_machines", lambda: [{"name": "peer-p101", "state": "connected"}])
        mp.setattr(collector.transport, "remote_read_checked", lambda _m, rel: ("ok", p101_peer) if rel.endswith(".jsonl") else ("missing", None))
        mp.setattr(collector.scanner, "scan_remote_cli_logs", lambda _m, _s: ([], None))
        mp.setattr(collector, "scan_local_cli_logs", lambda since_ts=0.0, host_label="local", errors_out=None: [])
        p101_snap = collector.collect_fleet(hours=48.0, include_cli_logs=False, anonymize=True)
    assert p101_snap["totalEvents"] == 1 and "statusline_runner.go failed" in p101_snap["groups"][0]["sampleMessage"]
    # Pass 102 P1-1/P1-2 multiline & P1-3/P1-4 structured SSH argv + real CalledProcessError regressions
    for p102_in, p102_forb, p102_keep in (
        ("curl.exe `\n  -u alice:foo` GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("curl.exe `\r\n  -u alice:foo`;GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("curl.exe `\n  https://example.org -u alice:foo` GateSecret SafeWord", ("GateSecret", "alice:foo"), ("https://example.org", "SafeWord")),
        ("curl.exe `\r\n  https://example.org -u alice:foo`;GateSecret SafeWord", ("GateSecret", "alice:foo"), ("https://example.org", "SafeWord")),
        ("curl.exe `\n  https://ssh.example.org -u alice:foo` GateSecret SafeWord", ("GateSecret", "alice:foo"), ("SafeWord",)),
        ('curl.exe `\n  --"to"ken foo` GateSecret SafeWord', ("GateSecret",), ("SafeWord",)),
        ("echo prefix`\nssh GateDest`-`ssh GateInner` SafeWord", ("GateDest", "GateInner"), ("SafeWord", "-")),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            r1 = fn(p102_in); assert fn(r1) == r1
            for lk in p102_forb: assert lk not in r1, (p102_in, lk, r1)
            for kp in p102_keep: assert kp in r1, (p102_in, kp, r1)
    p102_lp1, p102_lp2 = tmp_path / "p102_n.jsonl", tmp_path / "p102_s.jsonl"
    for p102_tag, p102_argv, p102_forb, p102_keep in (
        ("if_then_ssh", ["ssh", "GateDest", "if", "true;", "then", "ssh", "-J", "GateJump", "GateInner", "hostname;", "fi"], ("GateDest", "GateJump", "GateInner"), ("hostname;",)),
        ("while_do_ssh", ["ssh", "GateDest", "while", "true;", "do", "ssh", "GateInner", "hostname;", "done"], ("GateDest", "GateInner"), ("hostname;",)),
        ("if_sudo_ssh", ["ssh", "GateDest", "if", "sudo", "-u", "GateAdmin", "ssh", "GateInner", "true;", "then", "echo", "SafeWord;", "fi"], ("GateDest", "GateAdmin", "GateInner"), ("SafeWord;",)),
        ("if_then_sudo", ["ssh", "GateDest", "if", "true;", "then", "sudo", "-u", "GateAdmin", "-h", "GateHost", "echo", "SafeWord;", "fi"], ("GateDest", "GateAdmin", "GateHost"), ("SafeWord;",)),
        ("if_echo_lit", ["ssh", "GateDest", "if", "ssh", "GateInner", "true;", "then", "echo", "ssh", "SafeWord;", "fi"], ("GateDest", "GateInner"), ("SafeWord;",)),
        ("embed_sep_ssh", ["ssh", "GateDest", "true;ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("embed_sep_sudo", ["ssh", "GateDest", "true;sudo", "-u", "GateAdmin", "-h", "GateHost", "echo", "SafeWord"], ("GateDest", "GateAdmin", "GateHost"), ("SafeWord",)),
        ("embed_sep_lit", ["ssh", "GateDest", "echo", "'true;ssh'", "true\\;ssh", "SafeWord"], ("GateDest",), ("'true;ssh'", "SafeWord")),
        ("five_sibling_ssh", ["ssh", "GateDest", "ssh", "GateOne", "true;", "ssh", "GateTwo", "true;", "ssh", "GateThree", "true;", "ssh", "GateFour", "true;", "ssh", "-J", "GateJump", "GateFive", "true"], ("GateDest", "GateOne", "GateTwo", "GateThree", "GateFour", "GateJump", "GateFive"), ("true",)),
    ):
        try:
            raise subprocess.CalledProcessError(1, p102_argv)
        except subprocess.CalledProcessError as p102_exc:
            assert pel.log_event("hook", p102_tag, str(p102_exc), exc=p102_exc, extra={"argv": p102_argv}, log_path=str(p102_lp1)) is True
            assert sel.log_statusline_event(p102_tag, str(p102_exc), exc=p102_exc, extra={"argv": p102_argv}, log_path=str(p102_lp2)) is True
        for p102_fp in (p102_lp1, p102_lp2):
            p102_rec = p102_fp.read_text(encoding="utf-8").splitlines()[-1]
            for lk in p102_forb: assert lk not in p102_rec, (p102_tag, lk, p102_rec)
            for kp in p102_keep: assert kp in p102_rec, (p102_tag, kp, p102_rec)
        if p102_tag == "if_echo_lit":
            p102_doc = json.loads(p102_lp1.read_text(encoding="utf-8").splitlines()[-1])
            assert p102_doc["extra"]["argv"][-4:] == ["echo", "ssh", "SafeWord;", "fi"], p102_doc["extra"]["argv"]
    # Pass 104/105 regressions (quoted keyword & indented PS cont, spaced/multi-token/dest-embedded/attached-flag SSH argv tails) & P2-1 rotation/rmdir failure propagation
    for p104_in, p104_forb, p104_keep in (
        ('curl.exe `\n  example.org -d "run command now" -u alice:foo` GateSecret SafeWord', ("GateSecret", "alice:foo"), ("SafeWord",)),
        ('curl.exe `\n  example.org -d "run command now" -u alice:foo`\n  GateSecret SafeWord', ("GateSecret", "alice:foo"), ("SafeWord",)),
        ('curl.exe `\r\n  example.org -d "run; ssh now" --user alice:foo`\r\n  GateSecret SafeWord', ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("curl.exe `\n  'ssh box' --\"to\"ken foo`\n  GateSecret SafeWord", ("GateSecret",), ("SafeWord",)),
        (f'curl.exe `\n  example.org -u alice:foo`\n{" " * 80}GateSecret SafeWord', ("GateSecret", "alice:foo"), ("SafeWord",)),
        (f'curl.exe -u alice:foo`\n{" " * 80}https://example.org', ("alice:foo",), ("https://example.org",)),
        ("curl.exe -u alice:foo`\n  https://example.org", ("alice:foo",), ("https://example.org",)),
        ('curl.exe -u alice:foo` GateSecret -H "X: bar` baz" SafeWord', ("GateSecret", "alice:foo"), ("SafeWord",)),
        ("echo `\n  if ssh GateDest; then echo ok; fi` SafeWord", ("GateDest",), ("SafeWord",)),
        ("echo prefix` curl -u alice:GateSecret https://example.org `-`ssh GateInner` SafeWord", ("GateSecret", "GateInner"), ("SafeWord",)),
        ("curl -u 2> err alice:GateSecret https://example.org", ("GateSecret", "alice:"), ("2> err", "https://example.org")),
        ('curl -"u" 2> "err file" 1>&2 alice:GateSecret https://example.org', ("GateSecret", "alice:"), ("https://example.org",)),
        ("ssh -J 2>&1 GateJump GateInner true", ("GateJump", "GateInner"), ("2>&1", "true")),
        ("sudo -u 2> err GateAdmin true", ("GateAdmin",), ("2> err", "true")),
        ("curl -u>err alice:GateSecret https://example.org", ("GateSecret", "alice:"), ("https://example.org",)),
        ("curl --user>err alice:GateSecret https://example.org", ("GateSecret", "alice:"), ("https://example.org",)),
        ('curl -"u">err alice:GateSecret https://example.org', ("GateSecret", "alice:"), ("https://example.org",)),
        ("curl -u>/dev/null alice:GateSecret https://example.org", ("GateSecret", "alice:"), ("https://example.org",)),
        ("ssh -J<in GateJump GateInner true", ("GateJump", "GateInner"), ("true",)),
    ):
        for fn in (pel.redact_text, sel._redact, issue_report_fmt.redact_secrets):
            r104 = fn(p104_in); assert fn(r104) == r104
            for lk in p104_forb: assert lk not in r104, (p104_in, lk, r104)
            for kp in p104_keep: assert kp in r104, (p104_in, kp, r104)
    for p104_tag, p104_argv, p104_forb, p104_keep in (
        ("sp_sep_ssh", ["ssh", "GateDest", "true; ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("sp_and_ssh", ["ssh", "GateDest", "true && ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("sp_sep_sudo", ["ssh", "GateDest", "true; sudo", "-u", "GateAdmin", "echo", "SafeWord"], ("GateDest", "GateAdmin"), ("SafeWord",)),
        ("tail_curl_u", ["ssh", "GateDest", "true;curl -u", "alice:GateSecret", "https://example.org"], ("GateDest", "GateSecret"), ("https://example.org",)),
        ("tail_ssh_j", ["ssh", "GateDest", "true;ssh -J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("dest_embed_ssh", ["ssh", "GateDest", "ssh", "GateOne;ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateOne", "GateJump", "GateInner"), ("true",)),
        ("dest_embed_j", ["ssh", "GateDest", "ssh", "GateOne;ssh -J", "GateJump", "GateInner", "true"], ("GateDest", "GateOne", "GateJump", "GateInner"), ("true",)),
        ("opt_embed_ssh", ["ssh", "GateDest", "ssh", "-J", "GateJump;ssh", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("att_curl_ssh", ["ssh", "GateDest", "curl", "-ualice:GateSecret;ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateSecret", "GateJump", "GateInner"), ("true",)),
        ("att_eq_ssh", ["ssh", "GateDest", "curl", "--user=alice:GateSecret;ssh -J", "GateJump", "GateInner", "true"], ("GateDest", "GateSecret", "GateJump", "GateInner"), ("true",)),
        ("att_sudo_ssh", ["ssh", "GateDest", "sudo", "-uGateAdmin;ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateAdmin", "GateJump", "GateInner"), ("true",)),
        ("att_ssh_j", ["ssh", "GateDest", "ssh", "-JGateJump;ssh", "-J", "GateJump2", "GateInner", "true"], ("GateDest", "GateJump", "GateJump2", "GateInner"), ("true",)),
        ("att_ssh_v", ["ssh", "GateDest", "ssh", "-v;ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("grp_subsh", ["ssh", "GateDest", "true; ( ssh", "-J", "GateJump", "GateInner", "true )"], ("GateDest", "GateJump", "GateInner"), ("true )",)),
        ("grp_redir", ["ssh", "GateDest", "true; 2>/dev/null 2>&1 ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("grp_clobber", ["ssh", "GateDest", "true; >|/dev/null ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("grp_clob_sp", ["ssh", "GateDest", "true; >| /dev/null ssh", "-J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("grp_env25", ["ssh", "GateDest", "true; " + " ".join(f"K{i}=1" for i in range(25)) + " ssh -J", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("sub_sudo", ["(sudo", "-uGateAdmin", "ssh", "-J", "GateJump", "GateInner", "true)"], ("GateAdmin", "GateJump", "GateInner"), ("true)",)),
        ("sub_redir", ["(>/dev/null", "ssh", "-J", "GateJump", "GateInner", "true)"], ("GateJump", "GateInner"), ("true)",)),
        ("rd_curl_sp", ["ssh", "GateDest", "true; curl -u 2> err", "alice:GateSecret", "https://example.org"], ("GateDest", "GateSecret"), ("https://example.org",)),
        ("rd_curl_sep", ["ssh", "GateDest", "true; curl", "-u", "2>&1", "alice:GateSecret", "https://example.org"], ("GateDest", "GateSecret"), ("https://example.org",)),
        ("rd_ssh_opt", ["ssh", "GateDest", "true; ssh", "-J", "2>&1", "GateJump", "2>", "err", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("rd_grp_fd1", ["ssh", "GateDest", "true; (1>|out ssh", "GateInner", "true)"], ("GateDest", "GateInner"), ("true)",)),
        ("rd_grp_fd2", ["ssh", "GateDest", "true; (2>&1 ssh", "-J", "GateJump", "GateInner", "true)"], ("GateDest", "GateJump", "GateInner"), ("true)",)),
        ("rd_env_clob", ["ssh", "GateDest", "true; A=1 >| out ssh", "GateInner", "true"], ("GateDest", "GateInner"), ("true",)),
        ("rd_multi_cu", ["ssh", "GateDest", "true; curl", "-u", "2>err 1>&2", "alice:GateSecret", "https://example.org"], ("GateDest", "GateSecret"), ("https://example.org",)),
        ("rd_qfile_cu", ["ssh", "GateDest", "true; curl", "-u", '2> "err file"', "alice:GateSecret", "https://example.org"], ("GateDest", "GateSecret"), ("https://example.org",)),
        ("rd_frag_cu", ["ssh", "GateDest", "true; curl", "-u 2>&1", "alice:GateSecret", "https://example.org"], ("GateDest", "GateSecret"), ("https://example.org",)),
        ("rd_frag_sj", ["ssh", "GateDest", "true; ssh", "-J 2>&1", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("rd_frag_sj2", ["ssh", "GateDest", "true; ssh", "-J 2> err GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("rd_nosp_cu", ["ssh", "GateDest", "true; curl", "-u>err", "alice:GateSecret", "https://example.org"], ("GateDest", "GateSecret"), ("https://example.org",)),
        ("rd_nosp_sj", ["ssh", "GateDest", "true; ssh", "-J>err", "GateJump", "GateInner", "true"], ("GateDest", "GateJump", "GateInner"), ("true",)),
        ("local_proxycmd", ["ssh", "-o", "ProxyCommand=ssh GateJump; echo hi", "GateDest"], ("GateJump", "GateDest"), ()),
        ("tail_echo_lit", ["ssh", "GateDest", "true; echo", "ssh", "SafeWord"], ("GateDest",), ("SafeWord",)),
    ):
        try:
            raise subprocess.CalledProcessError(1, p104_argv)
        except subprocess.CalledProcessError as p104_exc:
            assert pel.log_event("hook", p104_tag, str(p104_exc), exc=p104_exc, extra={"argv": p104_argv}, log_path=str(p102_lp1)) is True
            assert sel.log_statusline_event(p104_tag, str(p104_exc), exc=p104_exc, extra={"argv": p104_argv}, log_path=str(p102_lp2)) is True
        for p104_fp in (p102_lp1, p102_lp2):
            p104_rec = p104_fp.read_text(encoding="utf-8").splitlines()[-1]
            for lk in p104_forb: assert lk not in p104_rec, (p104_tag, lk, p104_rec)
            for kp in p104_keep: assert kp in p104_rec, (p104_tag, kp, p104_rec)
    p104_rot1, p104_rot2 = tmp_path / "p104_rot_n.jsonl", tmp_path / "p104_rot_s.jsonl"
    p104_rot1.write_text("x" * 2048 + "\n", encoding="utf-8"); p104_rot2.write_text("x" * 2048 + "\n", encoding="utf-8")
    p104_rc1: List[int] = []; p104_rc2: List[int] = []
    with monkeypatch.context() as mp:
        mp.setattr(pel, "MAX_LOG_BYTES", 1024); mp.setattr(pel, "_is_win_lock_err", lambda _e: True); mp.setattr(pel.time, "sleep", lambda _s: None)
        mp.setattr(pel.os, "replace", lambda *_a, **_kw: (p104_rc1.append(1), (_ for _ in ()).throw(PermissionError("locked"))))
        assert pel.log_event("hook", "rot_fail", "msg", log_path=str(p104_rot1)) is False and len(p104_rc1) == 5
    with monkeypatch.context() as mp:
        mp.setattr(pel.os, "rmdir", lambda _p: (_ for _ in ()).throw(PermissionError("rmdir locked")))
        assert pel.log_event("hook", "rm_fail", "msg", log_path=str(tmp_path / "p104_rm_n.jsonl")) is False
    with monkeypatch.context() as mp:
        mp.setattr(pel.os, "stat", lambda _p: (_ for _ in ()).throw(PermissionError("stat denied")))
        assert pel.log_event("hook", "stat_fail", "msg", log_path=str(tmp_path / "p106_stat_n.jsonl")) is False
    with monkeypatch.context() as mp:
        mp.setattr(sel, "MAX_LOG_BYTES", 1024); mp.setattr(sel, "_is_win_lock", lambda _e: True); mp.setattr(sel.time, "sleep", lambda _s: None)
        mp.setattr(sel.os, "replace", lambda *_a, **_kw: (p104_rc2.append(1), (_ for _ in ()).throw(PermissionError("locked"))))
        assert sel.log_statusline_event("rot_fail", "msg", log_path=str(p104_rot2)) is False and len(p104_rc2) == 5
    with monkeypatch.context() as mp:
        mp.setattr(sel.os, "rmdir", lambda _p: (_ for _ in ()).throw(PermissionError("rmdir locked")))
        assert sel.log_statusline_event("rm_fail", "msg", log_path=str(tmp_path / "p104_rm_s.jsonl")) is False
    with monkeypatch.context() as mp:
        mp.setattr(sel.os, "stat", lambda _p: (_ for _ in ()).throw(PermissionError("stat denied")))
        assert sel.log_statusline_event("stat_fail", "msg", log_path=str(tmp_path / "p106_stat_s.jsonl")) is False
    p105_s1 = ('curl.exe `\n  example.org -d "run; ssh `echo ok` now" -u alice:foo` GateSecret SafeWord\n') * 128
    p105_s2 = ('curl.exe `\n  example.org -d "run; ssh `echo ok` now" -u alice:foo` GateSecret SafeWord\n') * 512
    t105_a = time.perf_counter(); r105_a = pel.redact_text(p105_s1); d105_a = time.perf_counter() - t105_a
    t105_b = time.perf_counter(); r105_b = pel.redact_text(p105_s2); d105_b = time.perf_counter() - t105_b
    assert "GateSecret" not in r105_a and "GateSecret" not in r105_b and "SafeWord" in r105_b
    assert d105_b < 1.5 and (d105_b / max(d105_a, 0.005)) < 8.5, (d105_a, d105_b)
