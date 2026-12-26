from __future__ import annotations

import ast
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import harness_probe  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_pre_tool  # noqa: E402
import hook_session_start as hss  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import omo_state_resume as resume  # noqa: E402
import stop_drivers  # noqa: E402
import transcript_scan  # noqa: E402

SCOPED_HOOK_FILES = (
    "hook_session_start.py",
    "hook_pre_invoke.py",
    "hook_pre_tool.py",
    "hook_post_tool.py",
    "hook_stop.py",
    "omo_state_resume.py",
    "hook_state.py",
    "surface_guards.py",
    "transcript_scan.py",
    "harness_probe.py",
)


def _make_fake_plugin(root: Path) -> Path:
    (root / "rules").mkdir(parents=True)
    (root / "plugin.json").write_text(json.dumps({"name": "omo-native", "version": "3.4.0"}), encoding="utf-8")
    (root / "rules" / "AGENTS.md").write_text("# rules v1\n", encoding="utf-8")
    for idx in range(5):
        sdir = root / "skills" / f"skill-{idx}"
        sdir.mkdir(parents=True)
        (sdir / "SKILL.md").write_text(f"# skill {idx}\n", encoding="utf-8")
    return root


def test_bundle_digest_cache_hits_stat_invalidation_and_reload_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    plugin_root = _make_fake_plugin(tmp_path / "fake-plugin")

    d1 = resume.compute_bundle_digest(str(plugin_root))
    assert len(d1) == 24

    # Cache hit within TTL must NOT walk skills/ directory
    real_listdir = os.listdir

    def _forbid_skills_walk(path: str):
        if os.path.realpath(path) == os.path.realpath(str(plugin_root / "skills")):
            raise AssertionError("skills/ should not be walked on warm bundle digest cache hit")
        return real_listdir(path)

    monkeypatch.setattr(os, "listdir", _forbid_skills_walk)
    assert resume.compute_bundle_digest(str(plugin_root)) == d1
    monkeypatch.setattr(os, "listdir", real_listdir)

    # Modifying a nested SKILL.md stays cached within TTL until explicit /reload forces recompute
    skill_md = plugin_root / "skills" / "skill-0" / "SKILL.md"
    skill_md.write_text("# skill 0 updated content\n", encoding="utf-8")
    assert resume.compute_bundle_digest(str(plugin_root)) == d1

    monkeypatch.setattr(hook_pre_invoke, "PLUGIN_ROOT", str(plugin_root))
    out = hook_pre_invoke.process_pre_invoke(
        {"conversationId": "c-reload-cache", "cwd": str(tmp_path), "lastUserInput": "/reload", "invocationNum": 0, "initialNumSteps": 1}
    )
    injected = "\n".join(s["systemMessage"]["systemMessage"] for s in out.get("injectSteps") or [])
    d_reloaded = resume.compute_bundle_digest(str(plugin_root))
    assert d_reloaded != d1
    assert d_reloaded in injected

    # Modifying plugin.json changes the fast stat signature and invalidates immediately without force=True
    (plugin_root / "plugin.json").write_text(json.dumps({"name": "omo-native", "version": "3.4.1"}), encoding="utf-8")
    d_bumped = resume.compute_bundle_digest(str(plugin_root))
    assert d_bumped != d_reloaded


def test_pre_invoke_config_stat_cache_skips_unchanged_and_reloads_on_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import omo_session_sync as oss

    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    agy_cfg = tmp_path / "agy-omo.jsonc"
    omo_cfg = tmp_path / "omo.jsonc"
    settings = tmp_path / "settings.json"
    agy_cfg.write_text('{"routing_strategy": "agy-native-first"}\n', encoding="utf-8")
    omo_cfg.write_text('{"disabled_hooks": ["memfs-projection", "init-deep-advisor", "model-mode-advisor", "skill-router"]}\n', encoding="utf-8")
    settings.write_text('{"model": "Gemini Carbon (High)"}\n', encoding="utf-8")
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(agy_cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings))

    calls = {"n": 0}

    def _fake_hot_reload(state, _cwd, force=False):
        calls["n"] += 1
        prev = state.get("lastConfigDigest")
        state["lastConfigDigest"] = f"dig-{calls['n']}"
        return "[omo-native config-hot-reload] refreshed" if (force or prev) else None

    monkeypatch.setattr(oss, "maybe_config_hot_reload", _fake_hot_reload)

    cid = "c-cfg-stat"
    hook_pre_invoke.process_pre_invoke({"conversationId": cid, "cwd": str(tmp_path), "lastUserInput": "t1", "invocationNum": 0, "initialNumSteps": 1})
    assert calls["n"] == 1

    # Unchanged configs skip maybe_config_hot_reload entirely
    hook_pre_invoke.process_pre_invoke({"conversationId": cid, "cwd": str(tmp_path), "lastUserInput": "t2", "invocationNum": 0, "initialNumSteps": 2})
    assert calls["n"] == 1

    # Editing agy-omo.jsonc invalidates stat signature and triggers hot-reload
    agy_cfg.write_text('{"routing_strategy": "omo-hybrid"}\n', encoding="utf-8")
    out3 = hook_pre_invoke.process_pre_invoke({"conversationId": cid, "cwd": str(tmp_path), "lastUserInput": "t3", "invocationNum": 0, "initialNumSteps": 3})
    assert calls["n"] == 2
    txt3 = "\n".join(s["systemMessage"]["systemMessage"] for s in out3.get("injectSteps") or [])
    assert "[omo-native config-hot-reload]" in txt3


def test_transcript_scan_and_tail_jsonl_stay_bounded_on_large_files(tmp_path: Path) -> None:
    # 1. File > MAX_FALLBACK_SCAN_BYTES with USER_INPUT only at byte 0 does NOT scan from byte 0
    big_tr = tmp_path / "huge-transcript.jsonl"
    pad_line = json.dumps({"step_index": 99, "type": "GENERIC", "content": "Z" * 16000}) + "\n"
    pad_count = (transcript_scan.MAX_FALLBACK_SCAN_BYTES // len(pad_line)) + 20
    with open(big_tr, "w", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "ancient"}) + "\n")
        for _ in range(pad_count):
            f.write(pad_line)
    assert big_tr.stat().st_size > transcript_scan.MAX_FALLBACK_SCAN_BYTES
    assert transcript_scan.latest_user_input_step(str(big_tr)) is None

    # 2. A USER_INPUT inside the bounded 2 MiB tail window (even beyond 64 KiB) IS found
    recent_tr = tmp_path / "recent-big.jsonl"
    with open(recent_tr, "w", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "old"}) + "\n")
        for _ in range(pad_count):
            f.write(pad_line)
        f.write(json.dumps({"step_index": 500, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "recent"}) + "\n")
        for _ in range(10):
            f.write(pad_line)
    assert transcript_scan.latest_user_input_step(str(recent_tr)) == 500

    # 3. omo_state_resume._tail_jsonl reads bounded tail on large ledgers and returns latest entries
    ledger = tmp_path / "ledger.jsonl"
    with open(ledger, "w", encoding="utf-8") as f:
        for i in range(250):
            f.write(json.dumps({"event": "step", "idx": i, "pad": "x" * 1024}) + "\n")
    assert ledger.stat().st_size > resume.TAIL_JSONL_BYTES
    tail = resume._tail_jsonl(str(ledger), limit=3)
    assert [e["idx"] for e in tail] == [247, 248, 249]


def test_session_start_budget_guard_and_lite_profile_suppression(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    fake_plugin = _make_fake_plugin(tmp_path / "plugin-lite")
    monkeypatch.setattr(hss, "PLUGIN_ROOT", str(fake_plugin))

    # 1. Lite profile suppresses [omo-native omo-required] and softens agent-matrix label
    (fake_plugin / ".install-profile.json").write_text(json.dumps({"profile": "lite"}), encoding="utf-8")
    import omo_sync

    monkeypatch.setattr(omo_sync, "audit_adapters", lambda latest_version=None: {"installed_version": None, "engine_matches_omo": False, "status": "missing"})
    monkeypatch.setattr(omo_sync, "write_cache", lambda *_a, **_kw: {})
    assert hss._is_lite_profile() is True
    assert hss._run_omo_startup_check() == ""

    import external_agents as ea

    monkeypatch.setattr(ea, "probe_harnesses", lambda live_check=False: {
        "omo": {"installed": False, "usable": False, "version": None},
        "codex": {"installed": False, "usable": False, "reason": "not installed"},
        "claude": {"installed": False, "usable": False, "reason": "not installed"},
        "agy": {"installed": True, "usable": True},
        "hc": {"installed": False, "usable": False, "templates": []},
    })
    mat_lite = hss._build_agent_matrix_message()
    assert "not installed (lite profile)" in mat_lite and "MISSING (omo.dev required)" not in mat_lite

    (fake_plugin / ".install-profile.json").write_text(json.dumps({"profile": "full"}), encoding="utf-8")
    assert hss._is_lite_profile() is False
    assert "[omo-native omo-required]" in hss._run_omo_startup_check()

    # 2. Low SessionStart budget gracefully skips non-critical startup checks
    monkeypatch.setattr(hss, "_budget_left", lambda _t0: 0.2)
    monkeypatch.setattr(hss, "_build_agent_matrix_message", lambda: (_ for _ in ()).throw(AssertionError("agent-matrix should be skipped under low budget")))
    monkeypatch.setattr(hss, "_run_tool_updates_check", lambda: (_ for _ in ()).throw(AssertionError("tool-updates should be skipped under low budget")))
    monkeypatch.setattr(hss, "_run_plugin_self_update_check", lambda: (_ for _ in ()).throw(AssertionError("plugin-auto-update should be skipped under low budget")))
    monkeypatch.setattr(hss, "_run_omo_startup_check", lambda **_kw: (_ for _ in ()).throw(AssertionError("omo-update-check should be skipped under low budget")))
    monkeypatch.setattr(hss.resume, "candidate_roots", lambda _p: [])
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-low-budget"})))
    hss.main()
    out = json.loads(capsys.readouterr().out.strip())
    assert isinstance(out, dict)


def test_pre_tool_and_post_tool_fast_paths_skip_heavy_imports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. PreToolUse unguarded tool returns allow without importing surface_guards/shell_safety
    probe = (
        "import json, sys; "
        f"sys.path.insert(0, {str(NATIVE_SCRIPTS)!r}); "
        "import hook_pre_tool; "
        "r1 = hook_pre_tool.evaluate_pre_tool(json.dumps({'conversationId':'c1','toolCall':{'name':'read_file','args':{'Path':'a.py'}}})); "
        "r2 = hook_pre_tool.evaluate_pre_tool(json.dumps({'conversationId':'c1','toolCall':{'name':'call_mcp_tool','args':{'ServerName':'omo-native_lsp','ToolName':'symbols'}}})); "
        "loaded = sorted(m for m in ('surface_guards','shell_safety','shell_parse','subagent_model_guard','hook_state') if m in sys.modules); "
        "print(json.dumps({'r1': r1, 'r2': r2, 'loaded': loaded}))"
    )
    proc = subprocess.run([sys.executable, "-X", "utf8", "-I", "-c", probe], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    res = json.loads(proc.stdout.strip())
    assert res["r1"] == {"decision": "allow"}
    assert res["r2"] == {"decision": "allow"}
    assert res["loaded"] == []

    # Guarded tools still enforce policies properly
    assert hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "c1", "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /"}}}))["decision"] == "deny"

    # 2. PostToolUse untracked tool bumps watermark without importing surface_guards
    surf = tmp_path / "post-surf"
    probe_post = (
        "import json, os, sys; "
        f"sys.path.insert(0, {str(NATIVE_SCRIPTS)!r}); "
        "import hook_post_tool, hook_state; "
        f"hook_state.SURFACE_BASE = {str(surf)!r}; "
        "res = hook_post_tool.handle_post_tool(json.dumps({'conversationId':'c-untracked','stepIdx':7,'toolCall':{'name':'manage_task','args':{}}})); "
        "wm = os.listdir(os.path.join(hook_state.conv_dir('c-untracked'), 'wm')); "
        "loaded = sorted(m for m in ('surface_guards','shell_safety','shell_parse') if m in sys.modules); "
        "print(json.dumps({'res': res, 'wm_count': len(wm), 'loaded': loaded}))"
    )
    proc2 = subprocess.run([sys.executable, "-X", "utf8", "-I", "-c", probe_post], capture_output=True, text=True, timeout=10)
    assert proc2.returncode == 0, proc2.stderr
    res2 = json.loads(proc2.stdout.strip())
    assert res2["res"] == {} and res2["wm_count"] >= 1 and res2["loaded"] == []


def test_stop_lazy_progress_and_lazy_goal_git_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(stop_drivers, "latest_tool_progress", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("idle stop should not scan transcript progress")))
    out = hook_stop.evaluate_stop({"conversationId": "c-idle", "cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL"})
    assert out == {}

    # Active goal loop without passed criteria skips git_tree_sha subprocess
    gdir = tmp_path / ".omo" / "ulw-loop" / "c-goal-lazy"
    gdir.mkdir(parents=True)
    (gdir / "goals.json").write_text(json.dumps({
        "driverStatus": "active",
        "goals": [{"id": "G001", "status": "in_progress", "title": "Build", "successCriteria": [{"id": "C001", "status": "pending"}]}],
    }), encoding="utf-8")
    monkeypatch.setattr(resume, "git_tree_sha", lambda _cwd: (_ for _ in ()).throw(AssertionError("git_tree_sha must not run when no criterion has status=pass")))
    active, verdict = hook_stop._check_goal_loop([str(tmp_path)], "c-goal-lazy", work_sig="p:0:s:-1:o:-1:r:0")
    assert active is True and verdict is not None and verdict["decision"] == "continue"


def test_hook_state_bounded_atomic_replace_and_empty_turn_state_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))

    # Empty turn-state clear skips creating missing file, but clears an existing file
    p1 = hook_state.write_turn_state("c-empty", "gh_reminded", {})
    assert not os.path.exists(p1)
    hook_state.write_turn_state("c-empty", "gh_reminded", {"reminded": True})
    assert os.path.isfile(p1)
    hook_state.write_turn_state("c-empty", "gh_reminded", {})
    assert json.loads(Path(p1).read_text(encoding="utf-8")) == {}

    # Windows atomic_replace aborts promptly once ATOMIC_REPLACE_BUDGET_SEC is exceeded
    src = tmp_path / "locked.tmp"
    dst = tmp_path / "locked.json"
    src.write_text("x", encoding="utf-8")
    attempts = {"n": 0}
    ticks = iter([100.0, 100.25, 100.30])
    monkeypatch.setattr(hook_state.os, "name", "nt")
    monkeypatch.setattr(hook_state.time, "monotonic", lambda: next(ticks, 101.0))

    def _always_locked(_s: str, _d: str) -> None:
        attempts["n"] += 1
        raise PermissionError(32, "locked")

    monkeypatch.setattr(hook_state.os, "replace", _always_locked)
    with pytest.raises(PermissionError):
        hook_state.atomic_replace(str(src), str(dst))
    assert attempts["n"] == 1
    assert not src.exists()


def test_harness_probe_windows_pathext_and_disabled_auth_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agy_omo_config

    which_calls: list[str] = []
    monkeypatch.setattr(harness_probe, "IS_WIN", True)
    monkeypatch.setenv("PATHEXT", ".COM;.EXE;.BAT;.CMD")
    monkeypatch.setattr(harness_probe, "_extra_bin_dirs", lambda: [str(tmp_path)])
    monkeypatch.setattr(harness_probe.shutil, "which", lambda name, path=None: which_calls.append(name) or None)
    assert harness_probe.find_binary("nonexistent_tool_xyz") is None
    assert which_calls == ["nonexistent_tool_xyz"]

    # Disabled harness skips auth probe
    monkeypatch.setattr(harness_probe, "IS_WIN", False)
    monkeypatch.setattr(agy_omo_config, "get_disabled_harnesses", lambda: ["claude"])
    monkeypatch.setattr(harness_probe, "find_binary", lambda n: f"/usr/bin/{n}")
    monkeypatch.setattr(harness_probe, "_claude_auth_ready", lambda: (_ for _ in ()).throw(AssertionError("disabled claude must skip auth probe")))
    monkeypatch.setattr(harness_probe, "_codex_auth_ready", lambda: True)
    monkeypatch.setattr(harness_probe, "_agy_auth_ready", lambda: True)
    monkeypatch.setattr(harness_probe, "list_hc_templates", lambda: [])
    res = harness_probe.probe_harnesses(live_check=False)
    assert res["claude"]["disabled"] is True and res["claude"]["usable"] is False


def test_no_unclosed_open_calls_in_scoped_hook_files() -> None:
    leaks: list[str] = []
    for fname in SCOPED_HOOK_FILES:
        fpath = NATIVE_SCRIPTS / fname
        tree = ast.parse(fpath.read_text(encoding="utf-8"), filename=str(fpath))
        with_opens: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.With):
                for item in node.items:
                    expr = item.context_expr
                    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "open":
                        with_opens.add(id(expr))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "open":
                if id(node) not in with_opens:
                    leaks.append(f"{fname}:{node.lineno}")
    assert leaks == [], f"Unclosed open() calls found: {leaks}"
