from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import gh_shortcut  # noqa: E402
import issue_report_fmt as fmt  # noqa: E402
import issue_reporter as rep  # noqa: E402
import query_shortcut  # noqa: E402


class _FakeProc:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def test_gh_shortcut_env_and_token_redaction(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_env: Dict[str, str] = {}
    monkeypatch.setattr(gh_shortcut, "find_gh", lambda: "/usr/bin/gh")

    def fake_run(cmd: List[str], **kw: object) -> _FakeProc:
        env = kw.get("env")
        assert isinstance(env, dict)
        seen_env.update(env)
        return _FakeProc(
            returncode=1,
            stdout="token=gho_abcdef1234567890abcdef",
            stderr="auth failed: ghp_1234567890abcdef1234567890 github_pat_1234567890abcdef1234567890 Authorization: Bearer supersecret987654",
        )

    monkeypatch.setattr(gh_shortcut.subprocess, "run", fake_run)
    rc, out, err = gh_shortcut.run_gh_cli(["auth", "status"])
    assert rc == 1
    assert seen_env["GH_PAGER"] == "cat"
    assert seen_env["NO_COLOR"] == "1"
    for leak in ("ghp_1234567890", "gho_abcdef1234", "github_pat_123456", "supersecret987654"):
        assert leak not in out
        assert leak not in err


def test_gh_shortcut_pr_wait_polls_until_settled(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    responses = iter([
        (8, json.dumps([{"name": "ci", "state": "IN_PROGRESS", "bucket": "pending"}]), ""),
        (0, json.dumps([{"name": "ci", "state": "SUCCESS", "bucket": "pass"}]), ""),
    ])
    monkeypatch.setattr(gh_shortcut, "run_gh_cli", lambda _args, **_kw: next(responses))
    monkeypatch.setattr(gh_shortcut.time, "sleep", lambda _s: None)

    rc = gh_shortcut.main(["pr-wait", "42", "--repo", "o/r", "--timeout", "30", "--interval", "0.01"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["status"] == "passed" and out["pr"] == "42"

    monkeypatch.setattr(gh_shortcut, "run_gh_cli", lambda _args, **_kw: (1, json.dumps([{"name": "lint", "state": "FAILURE", "bucket": "fail"}]), ""))
    rc_fail = gh_shortcut.main(["pr-wait", "42", "--timeout", "10", "--interval", "0.01"])
    assert rc_fail == 1
    assert json.loads(capsys.readouterr().out)["status"] == "failed"


def test_gh_shortcut_run_wait(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    responses = iter([
        (0, json.dumps({"status": "in_progress", "conclusion": ""}), ""),
        (0, json.dumps({"status": "completed", "conclusion": "success", "name": "CI"}), ""),
    ])
    monkeypatch.setattr(gh_shortcut, "run_gh_cli", lambda _args, **_kw: next(responses))
    monkeypatch.setattr(gh_shortcut.time, "sleep", lambda _s: None)

    rc = gh_shortcut.main(["run-wait", "999", "--repo", "o/r", "--timeout", "20", "--interval", "0.01"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True and out["conclusion"] == "success"


def test_gh_shortcut_pr_merge_match_head_sha(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    calls: List[List[str]] = []

    def fake_gh(args: List[str], **_kw: object) -> Tuple[int, str, str]:
        calls.append(list(args))
        if args[:2] == ["pr", "view"]:
            return 0, json.dumps({"headRefOid": "deadbeef1234", "state": "OPEN"}), ""
        if args[:2] == ["pr", "merge"]:
            return 0, "merged ok", ""
        raise AssertionError(f"unexpected args: {args}")

    monkeypatch.setattr(gh_shortcut, "run_gh_cli", fake_gh)

    rc_bad = gh_shortcut.main(["pr-merge", "12", "--match-head-sha", "cafebabe9999", "--repo", "o/r", "--squash"])
    assert rc_bad == 1
    assert len(calls) == 1 and calls[0][:2] == ["pr", "view"]
    err = json.loads(capsys.readouterr().err)
    assert err["ok"] is False and "mismatch" in err["error"]

    calls.clear()
    rc_ok = gh_shortcut.main(["pr-merge", "12", "--match-head-sha", "deadbeef1234", "--repo", "o/r", "--squash"])
    assert rc_ok == 0
    assert len(calls) == 2 and calls[1][:4] == ["pr", "merge", "12", "--match-head-sha"]
    assert "--squash" in calls[1] and "-R" in calls[1]


def test_gh_shortcut_api_rest_and_passthrough(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    recorded: List[Tuple[List[str], Optional[str]]] = []

    def fake_gh(args: List[str], input_text: Optional[str] = None, **_kw: object) -> Tuple[int, str, str]:
        recorded.append((list(args), input_text))
        return 0, '{"ok": true}', ""

    monkeypatch.setattr(gh_shortcut, "run_gh_cli", fake_gh)
    rc = gh_shortcut.main(["api", "rest", "POST", "repos/o/r/issues", "--body-json", '{"title":"hi"}', "--field", "k=v"])
    assert rc == 0
    cmd, body = recorded[0]
    assert cmd == ["api", "-X", "POST", "repos/o/r/issues", "-F", "k=v", "--input", "-"]
    assert body == '{"title":"hi"}'
    assert json.loads(capsys.readouterr().out)["ok"] is True

    rc2 = gh_shortcut.main(["pr", "list", "--state", "open"])
    assert rc2 == 0 and recorded[1][0] == ["pr", "list", "--state", "open"]


def test_issue_reporter_standalone_dedup_comment_and_create_via_gh_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMO_AI_ROOT", "/nonexistent")
    monkeypatch.setattr(gh_shortcut, "find_gh", lambda: "/usr/bin/gh")
    fp = fmt.compute_fingerprint("cli", "Crash on flag", "RuntimeError: boom")
    seen_cmds: List[Tuple[List[str], Optional[str]]] = []

    def fake_run_dup(cmd: List[str], **kw: object) -> _FakeProc:
        seen_cmds.append((list(cmd), kw.get("input") if isinstance(kw.get("input"), str) else None))
        if cmd[1:4] == ["api", "-X", "GET"] and "repos/o/r/issues?" in cmd[4]:
            return _FakeProc(0, json.dumps([{"number": 55, "html_url": "https://github.com/o/r/issues/55", "body": f"{fmt.FP_PREFIX} {fp} -->"}]), "")
        if cmd[1:4] == ["api", "-X", "POST"] and cmd[4] == "repos/o/r/issues/55/comments":
            return _FakeProc(0, json.dumps({"html_url": "https://github.com/o/r/issues/55#issuecomment-1"}), "")
        raise AssertionError(f"Unexpected gh command: {cmd}")

    monkeypatch.setattr(gh_shortcut.subprocess, "run", fake_run_dup)
    payload: rep.ReportPayload = {
        "repo": "o/r", "title": "Crash on flag", "component": "cli",
        "summary": "reproduced", "repro": "run", "expected": "ok", "actual": "boom", "logs": "RuntimeError: boom",
        "labels": ["fleet"], "assignees": [], "no_dedup": False, "fingerprint": fp,
        "ctx": fmt.collect_host_context(include_host=False),
    }
    res_dup = rep.submit_report_local(payload)
    assert res_dup["ok"] is True and res_dup["action"] == "commented" and res_dup["issue_number"] == 55
    assert res_dup["url"] == "https://github.com/o/r/issues/55#issuecomment-1"

    seen_cmds.clear()

    def fake_run_create(cmd: List[str], **kw: object) -> _FakeProc:
        seen_cmds.append((list(cmd), kw.get("input") if isinstance(kw.get("input"), str) else None))
        if cmd[1:4] == ["api", "-X", "GET"] and "repos/o/r/issues?" in cmd[4]:
            return _FakeProc(0, "[]", "")
        if cmd[1:4] == ["api", "-X", "POST"] and cmd[4] == "repos/o/r/issues":
            req_body = json.loads(str(kw.get("input") or "{}"))
            assert req_body["labels"] == ["bug", "auto-reported", "fleet"]
            return _FakeProc(0, json.dumps({"number": 88, "html_url": "https://github.com/o/r/issues/88"}), "")
        raise AssertionError(f"Unexpected gh command: {cmd}")

    monkeypatch.setattr(gh_shortcut.subprocess, "run", fake_run_create)
    res_new = rep.submit_report_local(payload)
    assert res_new["ok"] is True and res_new["action"] == "created" and res_new["issue_number"] == 88
    assert res_new["url"] == "https://github.com/o/r/issues/88"


def test_issue_report_fmt_standalone_without_omo_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMO_AI_ROOT", "/nonexistent")
    ctx = fmt.collect_host_context(cwd=str(REPO_ROOT), include_host=False)
    assert ctx["runtime_mode"] == "standalone"
    assert ctx["omo_ai_version"] == "standalone"
    assert ctx["gh_cli"] in ("available", "missing")
    assert ctx["plugin_version"] != ""
    body = fmt.render_issue_body("abcdef012345", "cli", "summary with ghp_1234567890abcdef123456", "repro", "exp", "act", "logs", ctx)
    assert "ghp_1234567890" not in body
    assert "omo=standalone" in body
    assert "| Runtime / gh CLI |" in body


def test_query_shortcut_doctor_and_missing_backends(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    rc_doc = query_shortcut.main(["--doctor"])
    assert rc_doc == 0
    doc = json.loads(capsys.readouterr().out)
    for key in ("duckdb", "uv", "python3", "polars", "backend", "ok"):
        assert key in doc

    monkeypatch.setattr(query_shortcut.shutil, "which", lambda _name, **_kw: None)
    rc_miss = query_shortcut.main(["-c", "SELECT 1"])
    assert rc_miss == 127
    err = capsys.readouterr().err
    assert "brew install duckdb" in err
    assert "winget install DuckDB.cli" in err
    assert "astral.sh/uv/install.sh" in err


def test_query_shortcut_duckdb_cli_mock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path = tmp_path / "sales.csv"
    csv_path.write_text("item,qty\napple,3\npear,5\n", encoding="utf-8")
    seen_cmd: List[str] = []
    monkeypatch.setattr(query_shortcut.shutil, "which", lambda name, **_kw: "/usr/local/bin/duckdb" if name == "duckdb" else None)

    def fake_run(cmd: List[str], **_kw: object) -> _FakeProc:
        seen_cmd.extend(cmd)
        return _FakeProc(0, '[{"total": 8}]\n', "")

    monkeypatch.setattr(query_shortcut.subprocess, "run", fake_run)
    rc = query_shortcut.main(["--format", "json", str(csv_path), "SELECT SUM(qty) AS total FROM data"])
    assert rc == 0
    assert seen_cmd[0] == "/usr/local/bin/duckdb" and "-json" in seen_cmd and "TEMP VIEW data" in seen_cmd[-1]
    assert json.loads(capsys.readouterr().out) == [{"total": 8}]


def test_query_shortcut_real_temp_csv_and_sql_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    if not (shutil.which("duckdb") or shutil.which("uv")):
        pytest.skip("Neither duckdb nor uv available on host")
    csv_path = tmp_path / "metrics.csv"
    csv_path.write_text("region,amount\neast,10\nwest,25\neast,15\n", encoding="utf-8")
    sql_path = tmp_path / "q.sql"
    sql_path.write_text("SELECT region, SUM(amount) AS total FROM data GROUP BY region ORDER BY region", encoding="utf-8")

    rc = query_shortcut.main(["--format", "json", str(csv_path), "SELECT SUM(amount) AS grand_total FROM data"])
    assert rc == 0
    assert json.loads(capsys.readouterr().out) == [{"grand_total": 50}]

    rc2 = query_shortcut.main(["--format", "json", str(csv_path), str(sql_path)])
    assert rc2 == 0
    assert json.loads(capsys.readouterr().out) == [
        {"region": "east", "total": 25},
        {"region": "west", "total": 25},
    ]


def test_gh_shortcut_real_version_when_installed() -> None:
    if not gh_shortcut.find_gh():
        pytest.skip("gh CLI not installed on host")
    env = dict(os.environ)
    env["OMO_AI_ROOT"] = "/nonexistent"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "gh_shortcut.py"), "--version"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=15,
    )
    assert proc.returncode == 0
    assert "gh version" in proc.stdout.lower()
