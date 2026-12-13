from __future__ import annotations

import inspect
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = REPO_ROOT / "statusline"

for p in (NATIVE_SCRIPTS, BUNDLE_SCRIPTS, STATUSLINE_DIR):
    if str(p) not in sys.path:
        sys.path.append(str(p))

import ast_grep_mcp  # noqa: E402
import hook_state  # noqa: E402
import omo_memory_bridge  # noqa: E402
import omo_memory_core  # noqa: E402
import omo_memory_ops  # noqa: E402
import omo_sync  # noqa: E402
import statusline_anim  # noqa: E402
import transcript_scan  # noqa: E402


def test_git_show_many_matches_git_show_with_korean_and_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    proj = tmp_path / "proj"
    (proj / ".git").mkdir(parents=True)
    ident = omo_memory_core.resolve_identity(cwd=str(proj))
    omo_memory_core.init_repo(ident)
    omo_memory_ops.record_fact(
        ident, scope="project", text="한글 메모리 배치 테스트", date="2026-12-12", source="user"
    )
    repo = str(ident["repo"])
    sha = omo_memory_core.head_sha(repo)
    assert sha is not None
    files = omo_memory_core._git_files_at_head(repo, sha)
    batched = omo_memory_core._git_show_many(repo, sha, [*files, "notes/nonexistent.md"])
    assert "notes/nonexistent.md" not in batched
    for rel in files:
        assert batched.get(rel) == omo_memory_core._git_show(repo, sha, rel)


def test_quick_memory_counts_avoids_sibling_repo_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    proj = tmp_path / "proj-counts"
    (proj / ".git").mkdir(parents=True)
    ident = omo_memory_core.resolve_identity(cwd=str(proj))
    omo_memory_core.init_repo(ident)
    ident = omo_memory_core.resolve_identity(cwd=str(proj))
    expected = omo_memory_core.memory_status(ident, include_log=False)

    def _boom() -> list:
        raise AssertionError("list_durable_identities must not be called")

    monkeypatch.setattr(omo_memory_core, "list_durable_identities", _boom)
    import omo_memory_notes  # noqa: PLC0415

    monkeypatch.setattr(omo_memory_notes, "list_durable_identities", _boom)
    total, sys_tok = omo_memory_core.quick_memory_counts(ident)
    assert total == expected["total_notes"]
    assert sys_tok == expected["system_tokens_est"]


def test_ast_grep_mcp_disables_idle_timeout_unless_overridden(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, str]] = []
    monkeypatch.setattr(ast_grep_mcp, "find_runtime", lambda: "/usr/bin/bun")
    monkeypatch.setattr(ast_grep_mcp, "find_cli", lambda: "/tmp/cli.js")
    monkeypatch.setattr(ast_grep_mcp, "_run_proxy", lambda _cmd, env: captured.append(env) or 0)
    monkeypatch.delenv("OMO_AST_GREP_IDLE_TIMEOUT_MS", raising=False)

    with pytest.raises(SystemExit):
        ast_grep_mcp.main()
    assert captured[-1]["OMO_AST_GREP_IDLE_TIMEOUT_MS"] == "0"

    monkeypatch.setenv("OMO_AST_GREP_IDLE_TIMEOUT_MS", "900000")
    with pytest.raises(SystemExit):
        ast_grep_mcp.main()
    assert captured[-1]["OMO_AST_GREP_IDLE_TIMEOUT_MS"] == "900000"


def test_atomic_replace_retries_on_windows_permission_error_and_cleans_up(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setattr(hook_state.time, "sleep", lambda _s: None)
    monkeypatch.setattr(statusline_anim.time, "sleep", lambda _s: None)

    src1 = tmp_path / "a.tmp"
    dst1 = tmp_path / "a.json"
    src1.write_text("ok", encoding="utf-8")
    attempts = {"n": 0}
    real_replace = os.replace

    def _flaky_replace(s: str, d: str) -> None:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise PermissionError("locked")
        real_replace(s, d)

    monkeypatch.setattr(os, "replace", _flaky_replace)
    hook_state.atomic_replace(str(src1), str(dst1))
    assert attempts["n"] == 3
    assert dst1.read_text(encoding="utf-8") == "ok"

    src2 = tmp_path / "b.tmp"
    dst2 = tmp_path / "b.json"
    src2.write_text("fail", encoding="utf-8")
    monkeypatch.setattr(os, "replace", lambda _s, _d: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(PermissionError):
        hook_state.atomic_replace(str(src2), str(dst2))
    assert not src2.exists()

    src3 = tmp_path / "c.tmp"
    dst3 = tmp_path / "c.json"
    src3.write_text("ok3", encoding="utf-8")
    attempts["n"] = 0
    monkeypatch.setattr(os, "replace", _flaky_replace)
    statusline_anim.atomic_replace(str(src3), str(dst3))
    assert attempts["n"] == 3
    assert dst3.read_text(encoding="utf-8") == "ok3"


def test_omo_sync_write_cache_uses_pid_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_target = tmp_path / "omo-sync-state.json"
    monkeypatch.setattr(omo_sync, "CACHE_PATH", str(cache_target))
    seen_tmps: list[str] = []
    real_replace = hook_state.atomic_replace

    def _capture_replace(tmp: str, dst: str) -> None:
        seen_tmps.append(tmp)
        real_replace(tmp, dst)

    monkeypatch.setattr(hook_state, "atomic_replace", _capture_replace)
    omo_sync.write_cache(
        {
            "installed_version": "5.1.101",
            "engine_version": "1.0.0",
            "engine_matches_omo": True,
            "status": "ok",
        },
        "5.1.101",
    )
    assert len(seen_tmps) == 1
    assert f".{os.getpid()}.tmp" in seen_tmps[0]
    assert cache_target.is_file()


def test_track_memfs_file_read_skips_non_memory_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "memhome"))
    monkeypatch.setattr(
        omo_memory_bridge,
        "_load_mem_libs",
        lambda: (_ for _ in ()).throw(AssertionError("_load_mem_libs should not run")),
    )
    omo_memory_bridge.track_memfs_file_read(str(tmp_path), str(tmp_path / "repo" / "main.py"))


def test_transcript_iter_rev_dicts_is_lazy_generator() -> None:
    assert inspect.isgeneratorfunction(transcript_scan._iter_rev_dicts)
    it = transcript_scan._iter_rev_dicts([b'{"type":"PLANNER_RESPONSE"}', b'{"bad":', b'{"step_index":1}'])
    assert next(it) == {"step_index": 1}


def test_windows_no_detached_with_create_no_window_and_snapshot_compact(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import install_tree  # noqa: PLC0415
    import json  # noqa: PLC0415
    import statusline_prefs  # noqa: PLC0415

    for root in (STATUSLINE_DIR, NATIVE_SCRIPTS):
        for py in root.glob("*.py"):
            src = py.read_text(encoding="utf-8")
            assert "DETACHED_PROCESS" not in src, f"DETACHED_PROCESS combined with CREATE_NO_WINDOW in {py}"

    snap = tmp_path / "statusline-last.json"
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    big_subs = [{"name": f"sub-{i}", "role": "work", "status": "running", "model": "gemini-4", "huge_blob": "x" * 2048} for i in range(40)]
    statusline_prefs.maybe_save_snapshot({"conversation_id": "conv-snap", "agent_state": "working", "subagents": big_subs})
    saved = json.loads(snap.read_text(encoding="utf-8"))
    assert len(saved["subagents"]) == 16
    assert all("huge_blob" not in s for s in saved["subagents"])

    win_cmd = install_tree.claude_statusline_config_for_os("windows", home=r"C:\Users\oliver")["command"]
    assert win_cmd == "python -X utf8 -I C:/Users/oliver/.gemini/antigravity-cli/claude_statusline_bridge.py"
    assert "%USERPROFILE%" not in win_cmd and '"' not in win_cmd and "\\" not in win_cmd


def test_statusline_scandir_budget_and_bounded_prune(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json  # noqa: PLC0415
    import statusline_agents  # noqa: PLC0415
    import time  # noqa: PLC0415

    # 1. _read_claude_usage uses 30s TTL even for partial=True and enforces 0.08s scan budget
    now = 1_800_000_000.0
    cld_home = tmp_path / "claude"
    proj = cld_home / "projects" / "p1"
    proj.mkdir(parents=True)
    for i in range(5):
        (proj / f"s{i}.jsonl").write_text('{"message":{"usage":{"input_tokens":100,"output_tokens":50}}}\n', encoding="utf-8")
    usage_cache = tmp_path / "claude-usage.json"
    monkeypatch.setenv("OMO_CLAUDE_USAGE_CACHE_PATH", str(usage_cache))
    usage_cache.write_text(json.dumps({os.path.realpath(str(cld_home)): {"files": {}, "summaries": {"604800": {"ts": now - 20.0, "tok": 777, "files": 5, "partial": True}}}}), encoding="utf-8")
    assert statusline_agents._read_claude_usage(str(cld_home), now, 604800.0) == (777, 5)

    # Exceeding scan budget breaks early and marks partial=True
    ticks = iter([100.0, 100.09, 100.09, 100.09])
    monkeypatch.setattr(statusline_agents.time, "monotonic", lambda: next(ticks, 100.20))
    tok, cnt = statusline_agents._read_claude_usage(str(cld_home), now + 60.0, 604800.0)
    assert tok >= 0 and cnt <= 1
    saved_u = json.loads(usage_cache.read_text(encoding="utf-8"))
    assert saved_u[os.path.realpath(str(cld_home))]["summaries"]["604800"]["partial"] is True

    # 3. hook_state._prune_old_dirs caps removals per invocation at <= 25
    surf = tmp_path / "surface"
    surf.mkdir()
    old_t = time.time() - (8 * 86400)
    for i in range(30):
        d = surf / f"conv-{i:02d}"
        d.mkdir()
        os.utime(d, (old_t, old_t))
    removed = hook_state._prune_old_dirs(str(surf))
    assert removed == 25
    assert len([p for p in surf.iterdir() if p.is_dir()]) == 5
