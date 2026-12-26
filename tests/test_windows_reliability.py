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

    win_cmd = install_tree.claude_statusline_config_for_os("windows", home=r"C:\Users\tester")["command"]
    assert win_cmd == "python -X utf8 -I C:/Users/tester/.gemini/antigravity-cli/claude_statusline_bridge.py"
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

    # 3. hook_state._prune_old_dirs_sync caps removals per pass at <= 25 and hook-path _prune_old_dirs is non-blocking
    surf = tmp_path / "surface"
    surf.mkdir()
    old_t = time.time() - (8 * 86400)
    for i in range(30):
        d = surf / f"conv-{i:02d}"
        d.mkdir()
        os.utime(d, (old_t, old_t))
    removed = hook_state._prune_old_dirs_sync(str(surf))
    assert removed == 25
    assert len([p for p in surf.iterdir() if p.is_dir()]) == 5

    surf2 = tmp_path / "surface-bg"
    surf2.mkdir()
    d_bg = surf2 / "conv-stale"
    d_bg.mkdir()
    os.utime(d_bg, (old_t, old_t))
    spawned: list[list[str]] = []
    monkeypatch.setattr(hook_state.subprocess, "Popen", lambda cmd, **_kw: spawned.append(list(cmd)))
    assert hook_state._prune_old_dirs(str(surf2)) == 0
    assert spawned and "--prune" in spawned[0] and str(surf2) in spawned[0]
    assert d_bg.is_dir()


def test_windows_statusline_hotpath_zero_disk_anim_cached_codex_mtime_dags_and_job_breakaway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json  # noqa: PLC0415
    import statusline_agents  # noqa: PLC0415
    import statusline_omo  # noqa: PLC0415
    import statusline_quota_cache as qc  # noqa: PLC0415

    # 1. On Windows production ticks (no PYTEST_CURRENT_TEST), advance_all computes clock frames without touching disk
    surf = tmp_path / "win_surf"
    with monkeypatch.context() as mp:
        mp.setattr(statusline_anim.os, "name", "nt")
        mp.delenv("PYTEST_CURRENT_TEST", raising=False)
        mp.setattr(statusline_anim, "_atomic_write_json", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("unexpected disk write on Windows tick")))
        f1 = statusline_anim.advance_all(str(surf), "conv-win-1", 1_700_000_000.00, need_phase=True, need_spin=True, need_ulw=True)
        f2 = statusline_anim.advance_all(str(surf), "conv-win-1", 1_700_000_000.12, need_phase=True, need_spin=True, need_ulw=True)
        assert f1 != f2 and not surf.exists()

    # 2. On Windows production ticks, render_agent_chips NEVER walks ~/.codex/sessions on cold, stale, expired, or fresh caches; rollout fallback runs in detached probe
    now = 1_800_000_000.0
    cdx_home = tmp_path / "cdx"
    roll_dir = cdx_home / "sessions" / "2026" / "12" / "25"
    roll_dir.mkdir(parents=True)
    roll_f = roll_dir / "rollout-win.jsonl"
    roll_f.write_text(json.dumps({"payload": {"rate_limits": {"primary": {"used_percent": 35.0, "window_minutes": 10080.0, "resets_at": now + 86400}}}}) + "\n", encoding="utf-8")
    cdx_cache = tmp_path / "codex-rate-limits.json"
    readiness_p = tmp_path / "missing-readiness.json"
    spawned_cdx: list[float] = []
    with monkeypatch.context() as mp:
        mp.setattr(statusline_agents.os, "name", "nt")
        mp.delenv("PYTEST_CURRENT_TEST", raising=False)
        mp.setenv("OMO_CODEX_HOME", str(cdx_home))
        mp.setenv("OMO_CODEX_RATE_LIMITS_PATH", str(cdx_cache))
        mp.setenv("OMO_AGENT_READINESS_PATH", str(readiness_p))
        mp.setenv("NO_COLOR", "1")
        mp.setattr(statusline_agents.time, "time", lambda: now)
        mp.setattr(qc, "maybe_spawn_codex_refresh", lambda ts, *_a, **_kw: spawned_cdx.append(ts) or True)
        mp.setattr(qc, "newest_codex_files", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Windows render tick must never walk rollout dirs")))
        mp.setattr(statusline_agents, "_newest_codex_files", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Windows readiness fallback must never walk rollout dirs")))
        # 2a. Cold cache (missing cache & missing auth.json; only sessions/ dir exists)
        chips_cold = statusline_agents.render_agent_chips(show_codex=True, show_claude=False, prefs={"show_other_agents": False})
        assert chips_cold == ["codex ready"] and len(spawned_cdx) >= 1
        # 2b. Stale but usable cache (age > CODEX_TTL_SEC, < CODEX_MAX_AGE_SEC) renders cached quota and triggers detached refresh
        cdx_cache.write_text(json.dumps({"ts": now - 600.0, "rate_limits": {"primary": {"used_percent": 20.0, "window_minutes": 10080.0, "resets_at": now + 86400}}}), encoding="utf-8")
        spawned_cdx.clear()
        chips_stale = statusline_agents.render_agent_chips(show_codex=True, show_claude=False, show_reset=False, prefs={"show_other_agents": False})
        assert len(chips_stale) == 1 and "80%" in chips_stale[0] and len(spawned_cdx) == 1
        # 2c. Expired cache renders `codex ready` without walking rollouts
        cdx_cache.write_text(json.dumps({"ts": now - 30000.0, "rate_limits": {"primary": {"used_percent": 20.0, "window_minutes": 10080.0, "resets_at": now - 100}}}), encoding="utf-8")
        chips_exp = statusline_agents.render_agent_chips(show_codex=True, show_claude=False, show_reset=False, prefs={"show_other_agents": False})
        assert chips_exp == ["codex ready"]
        # 2d. Fresh cache renders cached quota without walking rollouts
        cdx_cache.write_text(json.dumps({"ts": now - 10.0, "rate_limits": {"primary": {"used_percent": 20.0, "window_minutes": 10080.0, "resets_at": now + 86400}}}), encoding="utf-8")
        chips_fresh = statusline_agents.render_agent_chips(show_codex=True, show_claude=False, show_reset=False, prefs={"show_other_agents": False})
        assert len(chips_fresh) == 1 and "80%" in chips_fresh[0]
    # 2e. Detached probe falls back to local rollout parsing and populates codex-rate-limits.json off the render thread
    import statusline_quota_probes as qp  # noqa: PLC0415
    cdx_cache.unlink()
    with monkeypatch.context() as mp:
        mp.setenv("OMO_CODEX_HOME", str(cdx_home))
        mp.setenv("OMO_CODEX_RATE_LIMITS_PATH", str(cdx_cache))
        mp.setattr(qp, "_find_bin", lambda *_a, **_kw: None)
        mp.setattr(qp.time, "time", lambda: now)
        rl_bg = qp.probe_codex_rate_limits(timeout=1.0, write_cache=True)
        assert rl_bg is not None and rl_bg["primary"]["used_percent"] == 35.0
        saved_cdx = json.loads(cdx_cache.read_text(encoding="utf-8"))
        assert saved_cdx["source"] == "codex-rollout" and saved_cdx["rate_limits"]["primary"]["used_percent"] == 35.0

    # 2f. On Windows production ticks, Claude-enabled render_agent_chips NEVER calls os.scandir on ~/.claude/projects on cold, stale, expired, or fresh caches; detached probe updates claude-usage-cache.json off-thread
    cld_home = tmp_path / "cld_win"
    cld_proj = cld_home / "projects" / "demo"
    cld_proj.mkdir(parents=True)
    cld_jsonl = cld_proj / "session.jsonl"
    cld_jsonl.write_text(json.dumps({"message": {"usage": {"input_tokens": 12000, "output_tokens": 3000}}}) + "\n", encoding="utf-8")
    os.utime(cld_jsonl, (now - 60.0, now - 60.0))
    cld_usage_cache = tmp_path / "claude-usage-cache.json"
    cld_rl_missing = tmp_path / "missing-claude-rl.json"
    spawned_cld: list[float] = []
    with monkeypatch.context() as mp:
        mp.setattr(statusline_agents.os, "name", "nt")
        mp.delenv("PYTEST_CURRENT_TEST", raising=False)
        mp.setenv("OMO_CLAUDE_HOME", str(cld_home))
        mp.setenv("OMO_CLAUDE_USAGE_CACHE_PATH", str(cld_usage_cache))
        mp.setenv("OMO_CLAUDE_RATE_LIMITS_PATH", str(cld_rl_missing))
        mp.setenv("OMO_AGENT_READINESS_PATH", str(readiness_p))
        mp.setenv("NO_COLOR", "1")
        mp.setattr(statusline_agents.time, "time", lambda: now)
        mp.setattr(qc, "maybe_spawn_claude_fleet_refresh", lambda *_a, **_kw: False)
        mp.setattr(qc, "maybe_spawn_claude_usage_refresh", lambda ts, *_a, **_kw: spawned_cld.append(ts) or True)
        mp.setattr(statusline_agents.os, "scandir", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Windows Claude render must never call os.scandir")))
        mp.setattr(statusline_agents.os, "listdir", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("Windows Claude render must never call os.listdir")))
        c_cld_cold = statusline_agents.render_agent_chips(show_codex=False, show_claude=True, prefs={"show_other_agents": False})
        assert c_cld_cold == ["claude ready"] and len(spawned_cld) == 1
        hkey = os.path.realpath(str(cld_home))
        cld_usage_cache.write_text(json.dumps({"ts": now - 120.0, hkey: {"files": {}, "summaries": {"604800": {"ts": now - 120.0, "tok": 15000, "files": 1, "partial": False}}}}), encoding="utf-8")
        spawned_cld.clear()
        c_cld_stale = statusline_agents.render_agent_chips(show_codex=False, show_claude=True, prefs={"show_other_agents": False})
        assert c_cld_stale == ["claude 7d 15k"] and len(spawned_cld) == 1
        cld_usage_cache.write_text(json.dumps({"ts": now - 3600.0, hkey: {"files": {}, "summaries": {"604800": {"ts": now - 3600.0, "tok": 15000, "files": 1, "partial": False}}}}), encoding="utf-8")
        c_cld_exp = statusline_agents.render_agent_chips(show_codex=False, show_claude=True, prefs={"show_other_agents": False})
        assert c_cld_exp == ["claude ready"]
    cld_usage_cache.unlink()
    with monkeypatch.context() as mp:
        mp.setenv("OMO_CLAUDE_HOME", str(cld_home))
        mp.setenv("OMO_CLAUDE_USAGE_CACHE_PATH", str(cld_usage_cache))
        mp.setattr(qp.time, "time", lambda: now)
        cld_bg = qp.probe_claude_usage()
        assert cld_bg["ok"] is True and cld_bg["t7"] == 15000 and cld_usage_cache.is_file()
        assert json.loads(cld_usage_cache.read_text(encoding="utf-8"))["ts"] == now

    # 3. _collect_dags skips reading DAG JSON files whose st_mtime is older than 1800s before opening them
    repo = tmp_path / "dag_repo"
    rdir = repo / ".omo" / "dags" / "runs"
    rdir.mkdir(parents=True)
    stale_f = rdir / "old.json"
    fresh_f = rdir / "live.json"
    stale_f.write_text(json.dumps({"name": "OldDag", "conv_id": "conv-d", "nodes": {"a": {"status": "running"}}}), encoding="utf-8")
    fresh_f.write_text(json.dumps({"name": "LiveDag", "conv_id": "conv-d", "nodes": {"a": {"status": "running"}}}), encoding="utf-8")
    os.utime(stale_f, (now - 3600.0, now - 3600.0))
    os.utime(fresh_f, (now - 5.0, now - 5.0))
    opened: list[str] = []
    real_read_json = statusline_omo._read_json
    with monkeypatch.context() as mp:
        def _track_read(path: str) -> object:
            opened.append(os.path.basename(path))
            return real_read_json(path)
        mp.setattr(statusline_omo, "_read_json", _track_read)
        empty_cnt, dags = statusline_omo._collect_dags([str(repo)], now, "conv-d")
        assert empty_cnt == 0 and len(dags) == 1 and dags[0][0] == "LiveDag"
        assert opened == ["live.json"]

    # 4. spawn_detached tries CREATE_BREAKAWAY_FROM_JOB first on Windows and falls back cleanly on PermissionError
    seen_flags: list[int] = []
    def _flaky_popen(_cmd: list[str], **kw: object) -> object:
        fl = int(kw["creationflags"])
        seen_flags.append(fl)
        if fl & 0x01000000:
            raise PermissionError(5, "Access is denied")
        return object()
    with monkeypatch.context() as mp:
        mp.setattr(qc.os, "name", "nt")
        mp.setattr(qc.subprocess, "Popen", _flaky_popen)
        assert qc.spawn_detached(["python", "-c", "pass"]) is True
        assert len(seen_flags) == 2
        assert (seen_flags[0] & 0x09000200) == 0x09000200
        assert (seen_flags[1] & 0x08000200) == 0x08000200 and (seen_flags[1] & 0x01000000) == 0
