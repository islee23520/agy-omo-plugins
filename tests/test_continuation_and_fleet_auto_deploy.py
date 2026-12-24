from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
for p in (str(REPO_ROOT), str(NATIVE_SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import hc_fleet_transport  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import install as installer  # noqa: E402
import install_tree  # noqa: E402
import omo_state_resume  # noqa: E402
import omo_sync  # noqa: E402
import prompt_router  # noqa: E402
import tool_updates  # noqa: E402
import tool_updates_fleet  # noqa: E402


def _isolate_surface(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    surf = tmp_path / "surface"
    surf.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    return surf


def test_update_steps_todo_continuation_anti_spin_and_compaction_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    tr = tmp_path / "tr_todo.jsonl"
    tr.write_text(json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "fix"}) + "\n", encoding="utf-8")

    # PostToolUse update_steps with 1 done + 1 pending + 1 in_progress
    res_post = hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-todo",
        "cwd": str(repo),
        "toolCall": {
            "name": "update_steps",
            "args": {
                "steps": [
                    {"title": "Read config", "status": "done"},
                    {"title": "Patch handler", "status": "in_progress"},
                    {"title": "Run pytest", "status": "pending"},
                ]
            },
        },
    }))
    assert res_post == {}

    # Stop triggers todo-continuation twice then yields (anti-spin)
    s1 = hook_stop.evaluate_stop({"conversationId": "c-todo", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"})
    assert s1.get("decision") == "continue"
    assert "[omo-native todo-continuation]" in s1.get("reason", "")
    assert "Patch handler" in s1.get("reason", "")

    s2 = hook_stop.evaluate_stop({"conversationId": "c-todo", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"})
    assert s2.get("decision") == "continue"
    s3 = hook_stop.evaluate_stop({"conversationId": "c-todo", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"})
    assert s3 == {}

    # Compaction injects [omo-native todo-resume] with unfinished items
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 5, "type": "CHECKPOINT", "content": "Context compacted"}) + "\n")
    pre = hook_pre_invoke.process_pre_invoke({
        "conversationId": "c-todo",
        "cwd": str(repo),
        "transcriptPath": str(tr),
        "lastUserInput": "",
    })
    joined = pre["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native todo-resume]" in joined
    assert "Patch handler" in joined and "Run pytest" in joined

    # Updating remaining steps to done/skipped clears todo-continuation
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-todo",
        "cwd": str(repo),
        "toolCall": {
            "name": "update_steps",
            "args": {
                "steps": [
                    {"title": "Read config", "status": "done"},
                    {"title": "Patch handler", "status": "done"},
                    {"title": "Run pytest", "status": "skipped"},
                ]
            },
        },
    }))
    assert hook_stop.evaluate_stop({"conversationId": "c-todo", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"}) == {}


def test_ulw_loop_and_boulder_subdir_worktree_final_gate_and_router_active(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    sub = repo / "packages" / "core"
    wt = tmp_path / "wt-feature"
    (repo / ".git").mkdir(parents=True)
    sub.mkdir(parents=True)
    (wt / ".omo" / "plans").mkdir(parents=True)

    # 1. ulw-loop with driverStatus="active", superseded G001, active G002 -> discovered from subdir!
    gl_dir = repo / ".omo" / "ulw-loop" / "c-goal"
    gl_dir.mkdir(parents=True)
    (gl_dir / "goals.json").write_text(
        json.dumps({
            "version": 1,
            "revision": 3,
            "driverStatus": "active",
            "goals": [
                {"id": "G001", "title": "Old", "status": "pending", "steeringStatus": "superseded"},
                {"id": "G002", "title": "Real", "status": "in_progress", "successCriteria": [{"id": "C001", "status": "pending"}]},
            ],
        }),
        encoding="utf-8",
    )
    assert prompt_router._has_running_goal_loop("c-goal", omo_state_resume.candidate_roots({"cwd": str(sub)})) is True
    g_stop = hook_stop.evaluate_stop({"conversationId": "c-goal", "cwd": str(sub), "terminationReason": "NO_TOOL_CALL"})
    assert g_stop.get("decision") == "continue"
    assert "active: G002" in g_stop.get("reason", "")

    # aggregateCompletion="complete" stops goal-driver even if a goal is pending
    (gl_dir / "goals.json").write_text(
        json.dumps({
            "version": 1,
            "revision": 4,
            "driverStatus": "active",
            "aggregateCompletion": {"status": "complete"},
            "goals": [{"id": "G002", "title": "Real", "status": "pending"}],
        }),
        encoding="utf-8",
    )
    assert hook_stop.evaluate_stop({"conversationId": "c-goal", "cwd": str(sub), "terminationReason": "NO_TOOL_CALL"}) == {}

    # 2. Boulder bound to session resolved via worktree_path + subdir discovery + final_gate when 0 unchecked
    plan_file = wt / ".omo" / "plans" / "work.md"
    plan_file.write_text("- [x] Task 1\n- [ ] Task 2\n- [~] Blocked item\n", encoding="utf-8")
    (repo / ".omo" / "boulder.json").write_text(
        json.dumps({
            "active_plan": ".omo/plans/work.md",
            "plan_name": "work.md",
            "worktree_path": str(wt),
            "status": "active",
            "session_ids": ["agy:c-boulder"],
        }),
        encoding="utf-8",
    )
    b_stop1 = hook_stop.evaluate_stop({"conversationId": "c-boulder", "cwd": str(sub), "terminationReason": "NO_TOOL_CALL"})
    assert b_stop1.get("decision") == "continue"
    assert "1 unchecked task(s)" in b_stop1.get("reason", "")

    # All checkboxes checked while status remains "active" -> Final Verification Wave reminder
    plan_file.write_text("- [x] Task 1\n- [x] Task 2\n- [~] Blocked item\n", encoding="utf-8")
    b_stop2 = hook_stop.evaluate_stop({"conversationId": "c-boulder", "cwd": str(sub), "terminationReason": "NO_TOOL_CALL"})
    assert b_stop2.get("decision") == "continue"
    assert "Final Verification Wave" in b_stop2.get("reason", "")


def test_hc_fleet_transport_resolves_windows_userprofile_instead_of_system32(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []
    hc_fleet_transport._REMOTE_OS_CACHE.clear()
    hc_fleet_transport._REMOTE_HOME_CACHE.clear()

    def fake_run_hc(args: list[str], input_bytes: bytes | None = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
        calls.append(args)
        if args[:3] == ["exec", "--on", "win-box"] and "uname -s" in args[3]:
            return subprocess.CompletedProcess(args, 1, b"", b"not found")
        if args[:3] == ["exec", "--on", "win-box"] and "%OS%" in args[3]:
            return subprocess.CompletedProcess(args, 0, b"Windows_NT\r\n", b"")
        if args[:3] == ["exec", "--on", "win-box"] and "%USERPROFILE%" in args[3]:
            return subprocess.CompletedProcess(args, 0, b"C:\\Users\\tester\r\n", b"")
        if args[:4] == ["file", "read", "--on", "win-box"]:
            return subprocess.CompletedProcess(args, 0, b'{"ok":true}', b"")
        if args[:4] == ["file", "write", "--on", "win-box"]:
            return subprocess.CompletedProcess(args, 0, b"", b"")
        raise AssertionError(f"Unexpected hc call: {args}")

    monkeypatch.setattr(hc_fleet_transport, "run_hc", fake_run_hc)
    assert hc_fleet_transport.detect_os("win-box") == "windows"
    data = hc_fleet_transport.remote_read("win-box", ".gemini/config/config.json")
    assert data == b'{"ok":true}'
    hc_fleet_transport.remote_write("win-box", ".gemini/config/plugins/omo-native/agents/architect.md", b"hi")

    file_targets = [c[4] for c in calls if c[0] == "file"]
    assert file_targets == [
        r"C:\Users\tester\.gemini\config\config.json",
        r"C:\Users\tester\.gemini\config\plugins\omo-native\agents\architect.md",
    ]


def test_updates_auto_deploy_to_hc_fleet_and_respect_recursion_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. install_tree.run_auto_fleet_deploy recursion guard & args
    monkeypatch.setenv("OMO_IN_FLEET_DEPLOY", "1")
    assert install_tree.run_auto_fleet_deploy("/any/deploy_hc_fleet.py") == {"skipped": "already_in_fleet_deploy"}
    monkeypatch.delenv("OMO_IN_FLEET_DEPLOY", raising=False)

    fake_deploy = tmp_path / "deploy_hc_fleet.py"
    fake_deploy.write_text("# stub\n", encoding="utf-8")
    seen: list[tuple[list[str], str]] = []

    def fake_subproc(cmd: list[str], **_kw: str) -> subprocess.CompletedProcess[str]:
        env_arg = _kw.get("env")
        flag = env_arg.get("OMO_IN_FLEET_DEPLOY", "") if isinstance(env_arg, dict) else ""
        seen.append((cmd, flag))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"results": [{"machine": "windows", "status": "deployed"}]}), "")

    monkeypatch.setattr(install_tree.shutil, "which", lambda _n, **_kw: "/usr/local/bin/hc")
    monkeypatch.setattr(install_tree.subprocess, "run", fake_subproc)
    res = install_tree.run_auto_fleet_deploy(str(fake_deploy), upgrade_omo=True)
    assert res["ran"] is True and res["returncode"] == 0
    assert "--hot-reload-lanes" in seen[0][0] and "--upgrade-omo" in seen[0][0]
    assert seen[0][1] == "1"

    # 2. install.py triggers auto fleet deploy by default when hc present, unless --no-fleet
    fleet_calls: list[bool] = []
    monkeypatch.setattr(installer, "check_prereqs", lambda: {"omo_ai_installed": True, "omo_ai_version": "5.1.101", "omo_ai_root": "/x", "bun": "/bin/bun", "agy": True, "codex": True, "claude": True, "hc": True})
    monkeypatch.setattr(installer, "_copy_plugin_tree", lambda *_a, **_kw: None)
    monkeypatch.setattr(installer, "enable_plugins_in_config", lambda: None)
    monkeypatch.setattr(installer, "install_hc_templates", lambda: (str(tmp_path), []))
    monkeypatch.setattr(installer, "probe_usable_agents", lambda: {})
    monkeypatch.setattr(installer.fp, "apply_local_default_agent", lambda: {})
    monkeypatch.setattr(installer.subprocess, "run", lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, "{}", ""))
    monkeypatch.setattr(installer.install_tree, "run_auto_fleet_deploy", lambda _s, upgrade_omo=False: fleet_calls.append(upgrade_omo) or {"ran": True, "returncode": 0})
    monkeypatch.setattr(installer, "PLUGINS_DIR", str(tmp_path / "plugins"))

    monkeypatch.setattr(sys, "argv", ["install.py", "--no-hc-templates"])
    assert installer.main() == 0
    assert fleet_calls == [False]

    monkeypatch.setattr(sys, "argv", ["install.py", "--no-hc-templates", "--no-fleet"])
    assert installer.main() == 0
    assert fleet_calls == [False]

    # 3. omo_sync --upgrade triggers auto fleet deploy unless --no-fleet
    sync_fleet: list[bool] = []
    monkeypatch.setattr(omo_sync, "run_upgrade", lambda force=False: {"mode": "upgrade", "upgrade_ran": True, "audit": {}})
    monkeypatch.setattr(omo_sync.shutil, "which", lambda _n: "/usr/local/bin/hc")
    monkeypatch.setattr(omo_sync.install_tree, "run_auto_fleet_deploy", lambda _s, upgrade_omo=False: sync_fleet.append(upgrade_omo) or {"ran": True, "returncode": 0})
    monkeypatch.setattr(sys, "argv", ["omo_sync.py", "--upgrade"])
    assert omo_sync.main() == 0
    assert sync_fleet == [True]
    monkeypatch.setattr(sys, "argv", ["omo_sync.py", "--upgrade", "--no-fleet"])
    assert omo_sync.main() == 0
    assert sync_fleet == [True]

    # 4. tool_updates --upgrade defaults to fleet when hc present; remote command passes --local-only
    assert "--local-only" in tool_updates_fleet._remote_upgrade_cmd("windows", ["claude"])
    assert "--local-only" in tool_updates_fleet._remote_upgrade_cmd("unix", ["claude"])
    up_modes: list[str] = []
    monkeypatch.setattr(tool_updates.harness_probe, "find_binary", lambda _n: "/usr/local/bin/hc")
    monkeypatch.setattr(tool_updates_fleet, "upgrade_fleet", lambda tools, include_local=True, only=None: up_modes.append("fleet") or {"tools_requested": tools, "local": {}, "fleet": [], "errors": []})
    monkeypatch.setattr(tool_updates_fleet, "upgrade_local_tool", lambda tool: up_modes.append("local") or {"tool": tool, "status": "up_to_date"})
    monkeypatch.setattr(sys, "argv", ["tool_updates.py", "--upgrade", "claude"])
    assert tool_updates.main() == 0
    assert up_modes == ["fleet"]
    monkeypatch.setattr(sys, "argv", ["tool_updates.py", "--upgrade", "claude", "--local-only"])
    assert tool_updates.main() == 0
    assert up_modes == ["fleet", "local"]
