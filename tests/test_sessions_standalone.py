from __future__ import annotations

import json
import os
import sqlite3
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import sessions_cli  # noqa: E402
import sessions_reader  # noqa: E402

GH_SECRET = "ghp_1234567890abcdefghijklmnopqrstuvwx1234"
SK_SECRET = "sk-proj-abcdef1234567890abcdef1234567890"


def _scrub_bun_path() -> str:
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d and not (Path(d) / "bun").is_file() and not (Path(d) / "bun.exe").is_file()]
    py_dir = os.path.dirname(sys.executable)
    if py_dir not in dirs:
        dirs.insert(0, py_dir)
    return os.pathsep.join(dirs)


def _create_six_source_fixtures(tmp_path: Path) -> Tuple[Dict[str, str], Dict[str, Path]]:
    agy_dir = tmp_path / "agy"
    agy_logs = agy_dir / "brain" / "agy-conv-1" / ".system_generated" / "logs"
    agy_logs.mkdir(parents=True)
    agy_db = agy_dir / "conversation_summaries.db"
    conn = sqlite3.connect(str(agy_db))
    conn.execute("CREATE TABLE conversation_summaries (conversation_id TEXT PRIMARY KEY, title TEXT, preview TEXT, last_modified_time TEXT, workspace_uris TEXT, status TEXT)")
    conn.execute(
        "INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?, ?)",
        ("agy-conv-1", f"AGY 한글 세션 {GH_SECRET}", "preview line", "2026-12-28T10:00:00Z", json.dumps(["file:///work/alpha"]), "idle"),
    )
    conn.commit()
    conn.close()
    agy_transcript = agy_logs / "transcript.jsonl"
    agy_transcript.write_text(
        "\n".join([
            json.dumps({"role": "user", "text": "첫 번째 한국어 줄 🚀 확인"}, ensure_ascii=False),
            json.dumps({"role": "assistant", "text": f"secret token={GH_SECRET} and {SK_SECRET}"}, ensure_ascii=False),
            json.dumps({"role": "assistant", "text": "마지막 응답 완료 ✨ needle-agy-hit"}, ensure_ascii=False),
        ]) + "\n",
        encoding="utf-8",
    )

    codex_dir = tmp_path / "codex"
    codex_sess = codex_dir / "sessions" / "2026" / "12"
    codex_sess.mkdir(parents=True)
    codex_rollout = codex_sess / "rollout-codex-1.jsonl"
    codex_rollout.write_text(json.dumps({"type": "message", "text": "Codex rollout needle-codex-hit 🎉"}, ensure_ascii=False) + "\n", encoding="utf-8")
    codex_db = codex_dir / "state_5.sqlite"
    conn = sqlite3.connect(str(codex_db))
    conn.execute("CREATE TABLE threads (id TEXT PRIMARY KEY, rollout_path TEXT, updated_at INTEGER, cwd TEXT, title TEXT, preview TEXT)")
    conn.execute("INSERT INTO threads VALUES (?, ?, ?, ?, ?, ?)", ("codex-1", str(codex_rollout), 1798450000, "/work/beta", "Codex Thread", "codex preview"))
    conn.commit()
    conn.close()

    claude_dir = tmp_path / "claude"
    claude_proj = claude_dir / "projects" / "-work-gamma"
    claude_proj.mkdir(parents=True)
    claude_jsonl = claude_proj / "claude-1.jsonl"
    claude_jsonl.write_text(
        "\n".join([
            json.dumps({"sessionId": "claude-1", "cwd": "/work/gamma", "timestamp": "2026-12-28T08:00:00Z", "message": {"role": "user", "content": "Claude 작업 시작"}}, ensure_ascii=False),
            json.dumps({"sessionId": "claude-1", "message": {"role": "assistant", "content": "needle-claude-hit completed"}}, ensure_ascii=False),
        ]) + "\n",
        encoding="utf-8",
    )

    oc_dir = tmp_path / "opencode"
    oc_dir.mkdir(parents=True)
    oc_db = oc_dir / "opencode.db"
    conn = sqlite3.connect(str(oc_db))
    conn.execute("CREATE TABLE session (id TEXT PRIMARY KEY, title TEXT, directory TEXT, time_created INTEGER, time_updated INTEGER)")
    conn.execute("CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT)")
    conn.execute("INSERT INTO session VALUES (?, ?, ?, ?, ?)", ("oc-1", "OpenCode Session", "/work/delta", 1798440000000, 1798445000000))
    conn.execute("INSERT INTO message VALUES (?, ?, ?, ?)", ("m1", "oc-1", 1798445000000, f"opencode body needle-opencode-hit key={SK_SECRET}"))
    conn.commit()
    conn.close()

    hc_bin = tmp_path / "fake-hc"
    hc_bin.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "if sys.argv[1:3] == ['ls', '--json']:\n"
        "    print(json.dumps({'terminals': [{'address': 't99', 'agent': 'codex', 'title': 'HC Worker', 'cwd': '/work/epsilon', 'status': 'running', 'updated_at': '2026-12-28T09:00:00Z'}]}))\n"
        "elif len(sys.argv) >= 3 and sys.argv[1] == 'read' and sys.argv[2] == 't99':\n"
        f"    print('HC output 한글 🚀 needle-hc-hit token={GH_SECRET}')\n"
        "else:\n"
        "    sys.exit(1)\n",
        encoding="utf-8",
    )
    hc_bin.chmod(0o755)

    fap_threads = tmp_path / "fap-state" / "threads"
    fap_item = fap_threads / "fap-1"
    fap_item.mkdir(parents=True)
    fap_transcript = fap_item / "transcript.jsonl"
    fap_transcript.write_text(json.dumps({"event": "msg", "text": "FAP thread needle-fap-hit 🔥"}, ensure_ascii=False) + "\n", encoding="utf-8")
    (fap_item / "thread.json").write_text(
        json.dumps({"id": "fap-1", "title": "FAP Driver Thread", "cwd": "/work/zeta", "status": "idle", "updatedAt": "2026-12-28T07:00:00Z", "transcriptPath": str(fap_transcript)}),
        encoding="utf-8",
    )

    env = {
        "HOME": str(tmp_path / "empty-home"),
        "PATH": _scrub_bun_path(),
        "OMO_AI_ROOT": "/nonexistent",
        "AGY_DATA_DIR": str(agy_dir),
        "CODEX_HOME": str(codex_dir),
        "CLAUDE_HOME": str(claude_dir),
        "OPENCODE_HOME": str(oc_dir),
        "HC_BIN": str(hc_bin),
        "FAP_THREADS_DIR": str(fap_threads),
    }
    paths = {"agy_db": agy_db, "agy_transcript": agy_transcript, "codex_db": codex_db, "oc_db": oc_db}
    return env, paths


def _apply_env(monkeypatch: pytest.MonkeyPatch, env: Dict[str, str]) -> None:
    for key, val in env.items():
        monkeypatch.setenv(key, val)


def test_all_six_sources_read_only_without_wal_creation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, paths = _create_six_source_fixtures(tmp_path)
    _apply_env(monkeypatch, env)

    for db_key in ("agy_db", "codex_db", "oc_db"):
        os.chmod(paths[db_key], stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)

    try:
        src_res = sessions_cli.sources_list()
        assert src_res["ok"] is True
        by_name = {s["name"]: s for s in src_res["sources"]}  # type: ignore[index]
        assert list(by_name.keys()) == ["agy", "codex", "claude", "opencode", "hc", "fap-drivers"]
        for name in ("agy", "codex", "claude", "opencode", "hc", "fap-drivers"):
            assert by_name[name]["available"] is True
            assert by_name[name]["sessionCount"] == 1

        ls_res = sessions_cli.sessions_list(limit=20)
        assert ls_res["ok"] is True
        assert ls_res["total"] == 6
        found_ids = {(s["source"], s["id"]) for s in ls_res["sessions"]}  # type: ignore[index]
        assert found_ids == {
            ("agy", "agy-conv-1"),
            ("codex", "codex-1"),
            ("claude", "claude-1"),
            ("opencode", "oc-1"),
            ("hc", "t99"),
            ("fap-drivers", "fap-1"),
        }

        oc_tr = sessions_cli.transcript_read(session_id="oc-1", source="opencode")
        assert oc_tr["ok"] is True
        assert "needle-opencode-hit" in str(oc_tr["content"])

        for db_key in ("agy_db", "codex_db", "oc_db"):
            db_path = paths[db_key]
            assert not Path(f"{db_path}-wal").exists()
            assert not Path(f"{db_path}-shm").exists()
            assert not Path(f"{db_path}-journal").exists()
    finally:
        for db_key in ("agy_db", "codex_db", "oc_db"):
            os.chmod(paths[db_key], stat.S_IRUSR | stat.S_IWUSR)

    bad_db = tmp_path / "corrupt.sqlite"
    bad_db.write_bytes(b"not a sqlite database")
    assert sessions_reader.query_sqlite_ro(str(bad_db), "SELECT 1") == []
    assert sessions_reader.query_sqlite_ro(str(tmp_path / "missing.sqlite"), "SELECT 1") == []


def test_multibyte_korean_emoji_utf8_tail_and_head_slicing(tmp_path: Path) -> None:
    lines = [
        "라인1: 안녕하세요 반갑습니다 🚀🔥",
        "라인2: 멀티바이트 한글 경계 테스트 ✨🎉",
        "라인3: " + ("가나다라마바사😀" * 6),
        "라인4: 마지막 줄 완료 ✅🌟",
    ]
    full_text = "\n".join(lines) + "\n"
    f = tmp_path / "multibyte.jsonl"
    f.write_text(full_text, encoding="utf-8")
    total_bytes = f.stat().st_size

    for window in (43, 17):
        pages: List[str] = []
        offset = 0
        for _ in range(200):
            res = sessions_reader.read_transcript_slice(str(f), from_end=True, offset=offset, max_bytes=window)
            assert res["ok"] is True
            assert res["totalBytes"] == total_bytes
            chunk = str(res["content"])
            assert "\ufffd" not in chunk
            pages.append(chunk)
            next_off = int(str(res["nextOffset"]))
            assert next_off > offset
            offset = next_off
            if not res["hasMore"]:
                break
        assert offset == total_bytes
        assert "".join(reversed(pages)) == full_text

    head_pages: List[str] = []
    offset = 0
    for _ in range(200):
        res = sessions_reader.read_transcript_slice(str(f), from_end=False, offset=offset, max_bytes=23)
        assert res["ok"] is True
        chunk = str(res["content"])
        assert "\ufffd" not in chunk
        head_pages.append(chunk)
        next_off = int(str(res["nextOffset"]))
        assert next_off > offset
        offset = next_off
        if not res["hasMore"]:
            break
    assert offset == total_bytes
    assert "".join(head_pages) == full_text


def test_secret_redaction_across_transcripts_and_search(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env, _ = _create_six_source_fixtures(tmp_path)
    _apply_env(monkeypatch, env)

    for source, sid, expected_marker in (
        ("agy", "agy-conv-1", "needle-agy-hit"),
        ("opencode", "oc-1", "needle-opencode-hit"),
        ("hc", "t99", "needle-hc-hit"),
    ):
        tr = sessions_cli.transcript_read(session_id=sid, source=source)
        assert tr["ok"] is True
        content = str(tr["content"])
        assert expected_marker in content
        assert GH_SECRET not in content
        assert SK_SECRET not in content

    ls_agy = sessions_cli.sessions_list(source="agy")
    assert GH_SECRET not in json.dumps(ls_agy, ensure_ascii=False)
    sr_res = sessions_cli.sessions_search("needle-")
    assert sr_res["ok"] is True
    assert sr_res["total"] == 6
    dumped = json.dumps(sr_res, ensure_ascii=False)
    assert GH_SECRET not in dumped
    assert SK_SECRET not in dumped


def test_stdio_mcp_without_bun_or_omo_ai_matches_cli_parity(tmp_path: Path) -> None:
    env, _ = _create_six_source_fixtures(tmp_path)
    for d in env["PATH"].split(os.pathsep):
        assert not (Path(d) / "bun").is_file()

    mcp_script = SCRIPTS_DIR / "sessions_mcp.py"
    cli_script = SCRIPTS_DIR / "sessions_cli.py"
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "sources_list", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "sessions_list", "arguments": {"limit": 10}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "sessions_search", "arguments": {"query": "needle-codex-hit"}}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "sessions_get", "arguments": {"sessionId": "agy-conv-1", "source": "agy"}}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "transcript_read", "arguments": {"sessionId": "agy-conv-1", "source": "agy", "fromEnd": True, "maxBytes": 4096}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(mcp_script)],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    resps = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert [r["id"] for r in resps] == [1, 2, 3, 4, 5, 6, 7]
    tool_names = [t["name"] for t in resps[1]["result"]["tools"]]
    assert tool_names == ["sources_list", "sessions_list", "sessions_search", "sessions_get", "transcript_read"]

    def _mcp_payload(idx: int) -> Dict[str, object]:
        result = resps[idx]["result"]
        assert result["isError"] is False
        return json.loads(result["content"][0]["text"])

    def _run_cli(*argv: str) -> Dict[str, object]:
        cp = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", str(cli_script), *argv],
            env=env,
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert cp.returncode == 0, cp.stderr
        return json.loads(cp.stdout)

    assert _mcp_payload(2) == _run_cli("sources")
    assert _mcp_payload(3) == _run_cli("list", "--limit", "10")
    assert _mcp_payload(4) == _run_cli("search", "needle-codex-hit")
    assert _mcp_payload(5) == _run_cli("get", "agy-conv-1", "--source", "agy")
    mcp_tr = _mcp_payload(6)
    cli_tr = _run_cli("transcript", "agy-conv-1", "--source", "agy", "--from-end", "--max-bytes", "4096")
    assert mcp_tr == cli_tr
    assert GH_SECRET not in str(mcp_tr["content"])
    assert SK_SECRET not in str(mcp_tr["content"])
    assert "needle-agy-hit" in str(mcp_tr["content"])


def test_clean_room_zero_bun_and_missing_hc_handling(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for fname in ("sessions_reader.py", "sessions_cli.py", "sessions_mcp.py"):
        src = (SCRIPTS_DIR / fname).read_text(encoding="utf-8")
        assert "resolve_omo_plugin_dir" not in src
        assert "cli.ts" not in src
        assert "find_bun" not in src
        assert "omo_paths" not in src

    env, _ = _create_six_source_fixtures(tmp_path)
    env["HC_BIN"] = ""
    _apply_env(monkeypatch, env)
    sources = {s["name"]: s for s in sessions_cli.sources_list()["sources"]}  # type: ignore[index]
    assert sources["hc"]["available"] is False
    assert sources["hc"]["sessionCount"] == 0
    assert sources["agy"]["available"] is True
