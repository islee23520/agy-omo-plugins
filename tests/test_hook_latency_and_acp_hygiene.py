from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_ROOT = REPO_ROOT / "plugins" / "omo-native"
BUNDLE_ROOT = REPO_ROOT / "plugins" / "omo-bundle"
NATIVE_SCRIPTS = NATIVE_ROOT / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import fabric_subsystems  # noqa: E402


def test_four_subsystem_registry_and_12_mcp_configs() -> None:
    sub = fabric_subsystems.audit_subsystems()
    assert sub["ok"] is True, sub
    assert sub["unclassified_scripts"] == []
    assert sub["missing_mapped_scripts"] == []
    assert sub["duplicate_mappings"] == []
    assert sub["omo_paths_byte_identical"] is True

    mcp = fabric_subsystems.audit_mcp_configs()
    assert mcp["ok"] is True, mcp
    assert mcp["count"] == 12
    assert mcp["issues"] == []


def test_hook_cold_start_latency_and_stdio_hygiene(tmp_path: Path) -> None:
    cases = [
        ("hook_pre_tool.py", {"conversationId": "acp-bench", "toolName": "read_file", "toolArgs": {"Path": "README.md"}}, 80.0),
        ("hook_post_tool.py", {"conversationId": "acp-bench", "toolName": "read_file", "toolArgs": {"Path": "README.md"}}, 80.0),
        ("hook_stop.py", {"conversationId": "acp-bench", "terminationReason": "NO_TOOL_CALL", "workspaceRoots": [str(REPO_ROOT)]}, 80.0),
        ("hook_pre_invoke.py", {"conversationId": "acp-bench", "workspaceRoots": [str(REPO_ROOT)], "lastUserInput": "hi"}, 200.0),
        ("hook_session_start.py", {"conversationId": "acp-bench", "workspaceRoots": [str(REPO_ROOT)]}, 200.0),
    ]
    for mode, extra_env in (("dori", {"DORI_LANE": "synthetic-lane"}), ("acp", {"AGY_CLI_DISABLE_AUTO_UPDATE": "1"})):
        env = dict(os.environ)
        env["OMO_MEMORY_HOME"] = str(tmp_path / f"mem-{mode}")
        env.pop("DORI_LANE", None)
        env.pop("DORI_LANE_KEY", None)
        env.pop("AGY_CLI_DISABLE_AUTO_UPDATE", None)
        env.pop("AGY_ACP", None)
        env.update(extra_env)
        for script, payload, max_ms in cases:
            raw_in = json.dumps({**payload, "conversationId": f"{mode}-bench"}).encode("utf-8")
            samples: list[float] = []
            last_stdout = ""
            for _ in range(5):
                t0 = time.perf_counter()
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / script)],
                    input=raw_in, capture_output=True, env=env, timeout=10,
                )
                samples.append((time.perf_counter() - t0) * 1000.0)
                assert proc.returncode == 0, f"{mode}/{script} failed: {proc.stderr.decode('utf-8', 'replace')}"
                last_stdout = proc.stdout.decode("utf-8", "replace").strip()
                parsed = json.loads(last_stdout)
                assert isinstance(parsed, dict), f"{mode}/{script} emitted non-object JSON"
                assert "\n" not in last_stdout, f"{mode}/{script} emitted stray multi-line stdout"
                assert "ACTION REQUIRED" not in last_stdout, f"{mode}/{script} emitted interactive ACTION REQUIRED nag"
                assert "call `ask_question` to ask whether" not in last_stdout, f"{mode}/{script} emitted interactive ask_question nag"
            median_ms = sorted(samples)[2]
            assert median_ms < max_ms, f"{mode}/{script} median cold-start {median_ms:.1f}ms >= {max_ms:.1f}ms"


def test_bundle_and_native_mcp_fallbacks_clean_stdio(tmp_path: Path) -> None:
    empty_path = os.path.dirname(sys.executable)
    env = dict(os.environ, HOME=str(tmp_path), PATH=empty_path, OMO_AI_ROOT=str(tmp_path / "missing"), FAP_DRIVERS_ROOT=str(tmp_path / "missing"))
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    raw_in = "\n".join(json.dumps(r) for r in reqs) + "\n"
    servers = [
        (NATIVE_SCRIPTS / "computer_use_mcp.py", {("omo-bundle-computer-fallback", ("computer_status",))}),
        (NATIVE_SCRIPTS / "lsp_mcp.py", {("omo-bundle-lsp-fallback", ("lsp_status",))}),
        (
            NATIVE_SCRIPTS / "sessions_mcp.py",
            {("omo-native-sessions", ("sources_list", "sessions_list", "sessions_search", "sessions_get", "transcript_read"))},
        ),
        (NATIVE_SCRIPTS / "fap_mcp.py", {("omo-native-fap-fallback", ("fap_status",))}),
        (
            BUNDLE_ROOT / "scripts" / "ast_grep_mcp.py",
            {
                ("omo-bundle-ast-grep", ("search", "rewrite", "scan")),
                ("omo-bundle-ast-grep-fallback", ("ast_grep_status",)),
            },
        ),
        (BUNDLE_ROOT / "scripts" / "bsk_mcp.py", {("omo-bundle-bsk-fallback", ("bsk_status",))}),
    ]
    for script, allowed_variants in servers:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", str(script)],
            input=raw_in,
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        assert proc.returncode == 0, f"{script.name} stderr: {proc.stderr}"
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        assert len(lines) == 2, f"{script.name} stray stdout: {proc.stdout!r}"
        init_res = json.loads(lines[0])["result"]
        list_res = json.loads(lines[1])["result"]
        actual = (init_res["serverInfo"]["name"], tuple(t["name"] for t in list_res["tools"]))
        assert actual in allowed_variants, f"{script.name} unexpected server/tools: {actual}"


def test_live_agy_acp_initialize_stdio_hygiene() -> None:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        return
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}}) + "\n"
    proc = subprocess.run(
        [agy_bin, "acp", "--disable-telemetry"],
        input=req,
        capture_output=True,
        text=True,
        timeout=15,
    )
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, f"agy acp emitted unexpected stdout lines: {proc.stdout!r} stderr={proc.stderr!r}"
    obj = json.loads(lines[0])
    assert obj.get("id") == 1
    assert obj.get("result", {}).get("protocolVersion") == 1


def test_omo_config_stat_cache_mutation_safety_and_invalidation(tmp_path: Path, monkeypatch) -> None:
    import omo_config

    cfg_file = tmp_path / "omo.jsonc"
    cfg_file.write_text('{\n  // comment\n  "disabled_hooks": ["a"],\n}\n', encoding="utf-8")
    calls = {"strip": 0}
    real_strip = omo_config.strip_jsonc

    def _counting_strip(raw: str) -> str:
        calls["strip"] += 1
        return real_strip(raw)

    monkeypatch.setattr(omo_config, "strip_jsonc", _counting_strip)
    omo_config._SINGLE_CONFIG_CACHE.clear()

    c1, w1 = omo_config.load_omo_config(path=str(cfg_file))
    assert w1 is None and c1["disabled_hooks"] == ["a"]
    assert calls["strip"] == 1
    c1["disabled_hooks"].append("mutated")

    c2, w2 = omo_config.load_omo_config(path=str(cfg_file))
    assert w2 is None and c2["disabled_hooks"] == ["a"]
    assert calls["strip"] == 1

    cfg_file.write_text('{\n  // updated\n  "disabled_hooks": ["b", "c"],\n}\n', encoding="utf-8")
    c3, w3 = omo_config.load_omo_config(path=str(cfg_file))
    assert w3 is None and c3["disabled_hooks"] == ["b", "c"]
    assert calls["strip"] == 2


def test_prompt_router_lazy_regex_and_korean_postposition_parity() -> None:
    import prompt_router
    import prompt_router_data as prd

    prd.get_pattern.cache_clear()
    assert prompt_router.route_prompt("hello world plain prompt", "c-plain") is None
    assert prompt_router.extract_active_keywords("hello world plain prompt") == []
    assert prd.get_pattern.cache_info().currsize == 0

    assert prd.ULW_RE.search("ulw를 실행해줘") is not None
    assert prd.MASS_ULW_RE.search("massulw로 돌려줘") is not None
    assert prd.TEAMMODE_RE.search("팀모드로 진행해") is not None
    assert prompt_router.ULW_RE is prd.ULW_RE
    assert prd.ULW_RE.search("my_ulw_var") is None


def test_omo_memory_fast_head_sha_zero_subprocess_and_fallback(tmp_path: Path, monkeypatch) -> None:
    bundle_scripts = str(BUNDLE_ROOT / "scripts")
    if bundle_scripts not in sys.path:
        sys.path.append(bundle_scripts)
    import omo_memory_git as mg

    repo = tmp_path / "mem-repo"
    git_dir = repo / ".git"
    (git_dir / "refs" / "heads").mkdir(parents=True)
    sha1 = "a" * 40
    sha2 = "b" * 40
    sha3 = "c" * 40

    def _boom(*_args, **_kwargs):
        raise AssertionError("git_run should not be invoked when fast path resolves HEAD")

    monkeypatch.setattr(mg, "git_run", _boom)

    (git_dir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git_dir / "refs" / "heads" / "main").write_text(f"{sha1}\n", encoding="utf-8")
    assert mg.head_sha(str(repo)) == sha1

    (git_dir / "refs" / "heads" / "main").unlink()
    (git_dir / "packed-refs").write_text(f"# pack-refs\n{sha2} refs/heads/main\n", encoding="utf-8")
    assert mg.head_sha(str(repo)) == sha2

    (git_dir / "HEAD").write_text(f"{sha3.upper()}\n", encoding="utf-8")
    assert mg.head_sha(str(repo)) == sha3

    fallback_called = {"n": 0}

    def _fake_git_run(*_args, **_kwargs):
        fallback_called["n"] += 1
        return subprocess.CompletedProcess(["git"], 128, b"", b"")

    monkeypatch.setattr(mg, "git_run", _fake_git_run)
    (git_dir / "HEAD").write_text("ref: refs/heads/unborn\n", encoding="utf-8")
    assert mg.head_sha(str(repo)) is None
    assert fallback_called["n"] == 1


def test_resume_snapshot_skips_git_tree_sha_when_unused(tmp_path: Path, monkeypatch) -> None:
    import dag_orchestration
    import hook_state
    import omo_state_resume as resume

    calls = {"n": 0}

    def _counting_sha(_cwd: str) -> str:
        calls["n"] += 1
        return "deadbee"

    monkeypatch.setattr(resume, "git_tree_sha", _counting_sha)
    snap0 = resume.collect_resume_snapshot([str(tmp_path)], "conv-empty")
    assert snap0["own_goal_loop"] is None
    assert calls["n"] == 0

    gdir = tmp_path / ".omo" / "ulw-loop" / "conv-active"
    gdir.mkdir(parents=True)
    (gdir / "goals.json").write_text(json.dumps({
        "driverStatus": "active",
        "goals": [{"id": "G001", "status": "in_progress", "title": "Work", "successCriteria": [{"id": "C001", "status": "pass", "treeSha": "oldsha"}]}],
    }), encoding="utf-8")
    snap1 = resume.collect_resume_snapshot([str(tmp_path)], "conv-active")
    assert snap1["own_goal_loop"]["staleCount"] == 1
    assert calls["n"] == 1

    out_txt = tmp_path / "atomic" / "sample.txt"
    dag_orchestration.atomic_write_text(str(out_txt), "hello\n")
    assert out_txt.read_text(encoding="utf-8") == "hello\n"
    assert [p.name for p in out_txt.parent.iterdir()] == ["sample.txt"]

    out_json = tmp_path / "atomic" / "state.json"
    hook_state.atomic_write_json(str(out_json), {"ok": True})
    assert json.loads(out_json.read_text(encoding="utf-8")) == {"ok": True}
    assert sorted(p.name for p in out_json.parent.iterdir()) == ["sample.txt", "state.json"]


def test_omo_memory_recall_head_cache_hits_and_invalidates(tmp_path: Path, monkeypatch) -> None:
    bundle_scripts = str(BUNDLE_ROOT / "scripts")
    if bundle_scripts not in sys.path:
        sys.path.append(bundle_scripts)
    import omo_memory_core as mc
    import omo_memory_recall as mr

    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "mem"))
    ident = mc.resolve_identity(agent_id="cache-probe-12345678")
    mc.init_repo(ident)
    ident = mc.resolve_identity(agent_id="cache-probe-12345678")
    mc.mutate_memory(ident, "create", "add note", file_path="notes/caching.md", description="stat cache design", file_text="Cache invalidation uses head sha.\n")
    sha1 = mc.head_sha(ident["repo"])
    assert sha1

    calls = {"list": 0, "show": 0}
    real_list, real_show = mc._git_files_at_head, mc._git_show_many

    def _cnt_list(repo: str, sha: str):
        calls["list"] += 1
        return real_list(repo, sha)

    def _cnt_show(repo: str, sha: str, rels):
        calls["show"] += 1
        return real_show(repo, sha, rels)

    monkeypatch.setattr(mc, "_git_files_at_head", _cnt_list)
    monkeypatch.setattr(mc, "_git_show_many", _cnt_show)

    r1 = mr.collect_recalled_memories(ident, "s1", "tell me about caching stat cache", max_items=2, sha=sha1)
    assert len(r1) == 1 and "notes/caching.md" in r1[0]
    assert calls == {"list": 1, "show": 1}

    r2 = mr.collect_recalled_memories(ident, "s2", "tell me about caching stat cache", max_items=2, sha=sha1)
    assert len(r2) == 1 and "notes/caching.md" in r2[0]
    assert calls == {"list": 1, "show": 1}

    mc.mutate_memory(ident, "create", "add second", file_path="notes/new-topic.md", description="phoenix router", file_text="Phoenix router handles events.\n")
    sha2 = mc.head_sha(ident["repo"])
    assert sha2 and sha2 != sha1
    r3 = mr.collect_recalled_memories(ident, "s3", "phoenix router events", max_items=2, sha=sha2)
    assert len(r3) == 1 and "notes/new-topic.md" in r3[0]
    assert calls == {"list": 2, "show": 2}


def test_gate_regression_edge_cases(tmp_path: Path, monkeypatch) -> None:
    import concurrent.futures
    import dag_orchestration
    import hook_pre_invoke
    import hook_state
    import hook_stop
    import omo_config
    import omo_memory_bridge
    import prompt_router
    import prompt_router_data as prd
    import surface_guards
    import todo_resume

    bundle_scripts = str(BUNDLE_ROOT / "scripts")
    if bundle_scripts not in sys.path:
        sys.path.append(bundle_scripts)
    import omo_memory_core as mc
    import omo_memory_git as mg
    import omo_memory_recall as mr

    # 1. Unicode re.IGNORECASE parity (İ/ı/ſ/K) in both prefilters and BL/BR boundaries
    for prompt, expected in (
        ("V\u0130SUAL-QA check", "visual-qa"),
        ("rev\u0131ew-work now", "review-work"),
        ("ulw-re\u017fearch topic", "ulw-research"),
        ("use b\u017fk browser", "browser"),
        ("use bun\u017fhin relay", "omo-relay-native"),
        ("v\u0131sualize output", "omo-native_visualize"),
    ):
        routed = prompt_router.route_prompt(prompt, "c-uni")
        assert routed is not None and expected in routed, f"missed Unicode trigger {prompt!r}: {routed!r}"
    for boundary_neg in ("ulw\u212a", "\u0130ulw", "ulw\ub97c\u017f", "\u0131ulw"):
        assert prd.ULW_RE.search(boundary_neg) is None, f"false boundary match on {boundary_neg!r}"

    # 2. Interrupt recovery without transcriptPath
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    cid = "c-no-tr-interrupt"
    todo_resume.persist_todos(cid, json.dumps([{"title": "Finish step", "status": "in_progress"}]), cwd=str(tmp_path))
    hook_stop.evaluate_stop({"conversationId": cid, "cwd": str(tmp_path), "terminationReason": "USER_CANCELED"})
    out = hook_pre_invoke.process_pre_invoke({"conversationId": cid, "cwd": str(tmp_path), "lastUserInput": "continue", "invocationNum": 0, "initialNumSteps": 2})
    joined = "\n".join(s["systemMessage"]["systemMessage"] for s in out.get("injectSteps") or [])
    assert "(interrupt-resume)" in joined and "Finish step" in joined

    # 3. Symbolic loose ref shadows packed-refs + non-UTF-8 HEAD falls back cleanly
    git_repo = tmp_path / "sym-repo"
    gdir = git_repo / ".git"
    (gdir / "refs" / "heads").mkdir(parents=True)
    (gdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (gdir / "refs" / "heads" / "main").write_text("ref: refs/heads/other\n", encoding="utf-8")
    (gdir / "packed-refs").write_text(f"{'a' * 40} refs/heads/main\n", encoding="utf-8")
    git_calls = {"n": 0}
    real_git_run = mg.git_run

    def _stub_git_run(*_args, **_kwargs):
        git_calls["n"] += 1
        return subprocess.CompletedProcess(["git"], 0, ("d" * 40 + "\n").encode(), b"")

    monkeypatch.setattr(mg, "git_run", _stub_git_run)
    assert mg.head_sha(str(git_repo)) == "d" * 40 and git_calls["n"] == 1
    (gdir / "HEAD").write_bytes(b"\xff\xfeinvalid\n")
    assert mg.head_sha(str(git_repo)) == "d" * 40 and git_calls["n"] == 2
    monkeypatch.setattr(mg, "git_run", real_git_run)

    # 4. Recall cache refuses to poison on failed list / incomplete blobs
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "mem-poison"))
    ident = mc.resolve_identity(agent_id="poison-test-12345678")
    mc.init_repo(ident)
    ident = mc.resolve_identity(agent_id="poison-test-12345678")
    mc.mutate_memory(ident, "create", "add note", file_path="notes/alpha.md", description="alpha topic", file_text="Alpha content.\n")
    sha_ok = mc.head_sha(ident["repo"])
    assert sha_ok
    real_files_orig = mc._git_files_at_head
    monkeypatch.setattr(mc, "_git_files_at_head", lambda _r, _s: [])
    assert mr._load_external_blobs(ident, ident["repo"], sha_ok) == {}
    assert not (Path(ident["runtime"]) / "recall" / "head-cache.json").exists()
    monkeypatch.setattr(mc, "_git_files_at_head", real_files_orig)

    # 5. omo_config cache invalidates on same-size atomic replace preserving mtime & survives NUL path
    omo_config._SINGLE_CONFIG_CACHE.clear()
    cfg_p = tmp_path / "same-mtime.jsonc"
    cfg_p.write_text('{"disabled_hooks": ["aa"]}\n', encoding="utf-8")
    st0 = os.stat(cfg_p)
    assert omo_config.load_omo_config(path=str(cfg_p))[0]["disabled_hooks"] == ["aa"]
    rep = tmp_path / "same-mtime.new"
    rep.write_text('{"disabled_hooks": ["bb"]}\n', encoding="utf-8")
    os.utime(rep, ns=(st0.st_atime_ns, st0.st_mtime_ns))
    os.replace(rep, cfg_p)
    assert omo_config.load_omo_config(path=str(cfg_p))[0]["disabled_hooks"] == ["bb"]
    assert omo_config._load_single_config("bad\x00path") == ({}, None)

    # 6. Symlink alias outside 'memory' path still tracks memfs usage
    monkeypatch.delenv("OMO_MEMORY_HOME", raising=False)
    mem_home = tmp_path / "fake-home" / ".omo" / "memory"
    monkeypatch.setenv("OMO_HOME", str(tmp_path / "fake-home" / ".omo"))
    sym_ident = mc.resolve_identity(cwd=str(tmp_path / "proj"))
    mc.init_repo(sym_ident)
    sym_ident = mc.resolve_identity(cwd=str(tmp_path / "proj"))
    mc.mutate_memory(sym_ident, "create", "add item", file_path="notes/item.md", description="item", file_text="Body.\n")
    alias = tmp_path / "plain_alias.md"
    os.symlink(Path(sym_ident["repo"]) / "notes" / "item.md", alias)
    inp = surface_guards.parse_hook_tool_input("c-sym", "read_file", {"Path": str(alias)}, (str(tmp_path / "proj"), "", "", "", 1))
    surface_guards.process_post_tool(inp)
    usage_file = Path(sym_ident["runtime"]) / "memory-usage.json"
    assert usage_file.is_file() and "notes/item.md" in json.loads(usage_file.read_text(encoding="utf-8"))

    # 7. Concurrent same-process atomic writes produce zero collisions or .tmp leftovers
    c_dir = tmp_path / "concurrent"
    c_target1, c_target2 = c_dir / "state.json", c_dir / "dag.txt"

    def _w1(i: int) -> None:
        hook_state.atomic_write_json(str(c_target1), {"i": i})

    def _w2(i: int) -> None:
        dag_orchestration.atomic_write_text(str(c_target2), f"v={i}\n")

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_w1, i) for i in range(24)] + [ex.submit(_w2, i) for i in range(24)]
        for f in futs:
            f.result()
    assert sorted(p.name for p in c_dir.iterdir()) == ["dag.txt", "state.json"]

    # 8. Round-2 hardening: lock non-owner safety, incomplete blob cache, lone-surrogate cleanup,
    #    symlinked memory root (/vault), packed-refs exact bytes, projection error isolation, absent HEAD pinning
    import stat as stat_mod
    import threading

    lpath = str(tmp_path / "owned.lock")
    assert dag_orchestration.acquire_lock_dir(lpath) is True
    other = threading.Thread(target=dag_orchestration.release_lock_dir, args=(lpath,))
    other.start()
    other.join()
    assert os.path.isdir(lpath)
    dag_orchestration.release_lock_dir(lpath)
    assert not os.path.exists(lpath)

    with pytest.raises(UnicodeEncodeError):
        hook_state.atomic_write_text(str(c_dir / "bad.txt"), "\ud800")
    with pytest.raises(UnicodeEncodeError):
        dag_orchestration.atomic_write_text(str(c_dir / "bad2.txt"), "\ud800")
    assert sorted(p.name for p in c_dir.iterdir()) == ["dag.txt", "state.json"]
    if os.name != "nt":
        assert stat_mod.S_IMODE(os.stat(c_target2).st_mode) == 0o600

    # Incomplete blob retrieval must not poison recall cache
    real_files, real_show = mc._git_files_at_head, mc._git_show_many
    monkeypatch.setattr(mc, "_git_files_at_head", lambda _r, _s: ["system/persona.md", "notes/alpha.md"])
    monkeypatch.setattr(mc, "_git_show_many", lambda _r, _s, _rels: {})
    assert mr._load_external_blobs(ident, ident["repo"], sha_ok) == {}
    assert not (Path(ident["runtime"]) / "recall" / "head-cache.json").exists()
    monkeypatch.setattr(mc, "_git_files_at_head", real_files)
    monkeypatch.setattr(mc, "_git_show_many", real_show)

    # Packed-refs NBSP / non-UTF-8 lines must NOT alias refs/heads/main
    pr_repo = tmp_path / "packed-exact"
    (pr_repo / ".git").mkdir(parents=True)
    (pr_repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (pr_repo / ".git" / "packed-refs").write_bytes(
        ("e" * 40).encode("ascii") + b" refs/heads/main\xc2\xa0\n"
        + ("f" * 40).encode("ascii") + b" refs/heads/main\xff\n"
    )
    assert mg._fast_head_sha(str(pr_repo)) is None

    # Symlinked default memory root resolving to neutral /vault still tracks usage
    vault = tmp_path / "vault"
    vault.mkdir()
    omo_dir = tmp_path / "home2" / ".omo"
    omo_dir.mkdir(parents=True)
    os.symlink(vault, omo_dir / "memory")
    monkeypatch.setenv("OMO_HOME", str(omo_dir))
    monkeypatch.delenv("OMO_MEMORY_HOME", raising=False)
    v_ident = mc.resolve_identity(cwd=str(tmp_path / "proj2"))
    mc.init_repo(v_ident)
    v_ident = mc.resolve_identity(cwd=str(tmp_path / "proj2"))
    mc.mutate_memory(v_ident, "create", "add v", file_path="notes/vault-note.md", description="vault recall topic", file_text="Vault recall content.\n")
    v_alias = tmp_path / "neutral.md"
    os.symlink(Path(v_ident["repo"]) / "notes" / "vault-note.md", v_alias)
    v_inp = surface_guards.parse_hook_tool_input("c-vault", "read_file", {"Path": str(v_alias)}, (str(tmp_path / "proj2"), "", "", "", 1))
    surface_guards.process_post_tool(v_inp)
    v_usage = Path(v_ident["runtime"]) / "memory-usage.json"
    assert v_usage.is_file() and "notes/vault-note.md" in json.loads(v_usage.read_text(encoding="utf-8"))

    # Projection/signal timeouts must not commit dedup keys so the next healthy invocation recovers; absent HEAD stays pinned
    import omo_memory_notes as mn

    head_calls = {"n": 0}
    real_head, real_notes_head = mc.head_sha, mn.head_sha

    def _cnt_head(_repo: str) -> None:
        head_calls["n"] += 1
        return None

    monkeypatch.setattr(mc, "head_sha", _cnt_head)
    monkeypatch.setattr(mn, "head_sha", _cnt_head)
    assert mr.collect_recalled_memories(v_ident, "s-empty", "some query terms", sha="") == []
    assert mr.find_needs_human_agreements(v_ident, sha="") == []
    st_absent: dict = {}
    omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-abs", "turn text", st_absent, False)
    assert head_calls["n"] == 1
    monkeypatch.setattr(mc, "head_sha", real_head)
    monkeypatch.setattr(mn, "head_sha", real_notes_head)

    for _k in ("DORI_LANE", "DORI_LANE_KEY", "DORI_LEAD_PANE", "FAP_DRIVERS_THREAD", "AGY_ACP", "AGY_CLI_DISABLE_AUTO_UPDATE", "AGY_NON_INTERACTIVE", "AGY_HEADLESS", "OMO_SUBAGENT", "CI"):
        monkeypatch.delenv(_k, raising=False)
    real_render = mc.render_projection
    monkeypatch.setattr(mc, "render_projection", lambda *_a, **_kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(["git"], 1)))
    opt_out_cfg = tmp_path / "opt_out_omo.jsonc"
    opt_out_cfg.write_text(json.dumps({"memory": {"auto_nudges": False}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(opt_out_cfg))
    st_default_off: dict = {}
    msgs_default_off = omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-iso-off", "turn text", st_default_off, False)
    assert isinstance(msgs_default_off, list) and "memTurnsSinceSave" not in st_default_off and "omoMemoryKey" not in st_default_off
    auto_nudge_cfg = tmp_path / "auto_nudge_omo.jsonc"
    auto_nudge_cfg.write_text(json.dumps({"memory": {"enabled": True}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(auto_nudge_cfg))
    st_iso: dict = {}
    msgs_iso = omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-iso", "turn text", st_iso, False)
    assert isinstance(msgs_iso, list) and st_iso.get("memTurnsSinceSave") == 1 and "omoMemoryKey" not in st_iso
    monkeypatch.setattr(mc, "render_projection", real_render)
    msgs_rec = omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-iso", "turn text", st_iso, False)
    assert any("<memory_metadata>" in m for m in msgs_rec) and "omoMemoryKey" in st_iso

    real_agreements = mr.find_needs_human_agreements
    monkeypatch.setattr(mr, "find_needs_human_agreements", lambda *_a, **_kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(["git"], 1)))
    st_sig: dict = {"omoMemoryKey": st_iso["omoMemoryKey"], "agreementsAlertKey": "existing:key"}
    msgs_ag_fail = omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-sig-cmp", "vault recall topic", st_sig, True)
    assert "agreementsAlertKey" not in st_sig and any("<recalled-memory" in m for m in msgs_ag_fail)
    monkeypatch.setattr(mr, "find_needs_human_agreements", real_agreements)
    omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-sig-cmp", "turn text", st_sig, False)
    assert "agreementsAlertKey" in st_sig

    # Compaction with pre-existing keys must invalidate keys even if head_sha times out, and None render must not commit key
    monkeypatch.setattr(mc, "head_sha", lambda *_a, **_kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(["git"], 1)))
    st_ht: dict = {"omoMemoryKey": st_iso["omoMemoryKey"], "agreementsAlertKey": "existing:key"}
    omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-cmp-ht", "turn text", st_ht, True)
    assert "omoMemoryKey" not in st_ht and "agreementsAlertKey" not in st_ht
    monkeypatch.setattr(mc, "head_sha", real_head)
    monkeypatch.setattr(mc, "render_projection", lambda *_a, **_kw: None)
    st_none: dict = {}
    omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-none-render", "turn text", st_none, False)
    assert "omoMemoryKey" not in st_none
    monkeypatch.setattr(mc, "render_projection", real_render)
    msgs_cmp_rec = omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj2"), "s-cmp-ht", "turn text", st_ht, False)
    assert any("<memory_metadata>" in m for m in msgs_cmp_rec) and "omoMemoryKey" in st_ht and "agreementsAlertKey" in st_ht

    # Loose-ref PermissionError must NOT fall through to stale packed-refs
    import builtins

    perm_repo = tmp_path / "perm-ref"
    (perm_repo / ".git" / "refs" / "heads").mkdir(parents=True)
    (perm_repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (perm_repo / ".git" / "packed-refs").write_text(f"{'a' * 40} refs/heads/main\n", encoding="utf-8")
    real_open = builtins.open
    loose_p = os.path.join(str(perm_repo), ".git", "refs", "heads", "main")
    monkeypatch.setattr(builtins, "open", lambda p, *a, **k: (_ for _ in ()).throw(PermissionError("denied")) if str(p) == loose_p else real_open(p, *a, **k))
    assert mg._fast_head_sha(str(perm_repo)) is None
    monkeypatch.setattr(builtins, "open", real_open)

    # Non-OSError replacement failure in hook_state.atomic_write_text cleans up temp file
    monkeypatch.setattr(hook_state, "atomic_replace", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("boom")))
    with pytest.raises(RuntimeError):
        hook_state.atomic_write_text(str(c_dir / "fail.txt"), "data")
    assert sorted(p.name for p in c_dir.iterdir()) == ["dag.txt", "state.json"]
