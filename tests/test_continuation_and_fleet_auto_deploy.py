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
        if args[:3] == ["exec", "--on", "win-box"] and any("uname" in a for a in args[3:]):
            return subprocess.CompletedProcess(args, 1, b"", b"not found")
        if args[:3] == ["exec", "--on", "win-box"] and any("%OS%" in a for a in args[3:]):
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
    res = install_tree.run_auto_fleet_deploy(str(fake_deploy), sync_omo_config=True)
    assert res["ran"] is True and res["returncode"] == 0
    assert "--hot-reload-lanes" in seen[0][0] and "--sync-omo-config" in seen[0][0]
    assert seen[0][1] == "1"

    fleet_calls: list[dict[str, object]] = []  # noqa: OBJECT_OK
    monkeypatch.setattr(installer, "check_prereqs", lambda home=None: {"ok": True, "omo_ai_installed": False, "omo_ai_version": None, "omo_ai_root": "/nonexistent", "bun": None, "agy": True, "codex": True, "claude": False, "hc": True})
    monkeypatch.setattr(installer, "_copy_plugin_tree", lambda *_a, **_kw: None)
    monkeypatch.setattr(installer, "enable_plugins_in_config", lambda *_a, **_kw: None)
    monkeypatch.setattr(installer, "install_hc_templates", lambda *_a, **_kw: (str(tmp_path), []))
    monkeypatch.setattr(installer, "probe_usable_agents", lambda: {})
    monkeypatch.setattr(installer.fp, "apply_local_default_agent", lambda: {})
    monkeypatch.setattr(installer.subprocess, "run", lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, "{}", ""))
    monkeypatch.setattr(installer.install_tree, "run_auto_fleet_deploy", lambda _s, **kw: fleet_calls.append(dict(kw)) or {"ran": True, "returncode": 0})
    monkeypatch.setattr(installer, "HOME", str(tmp_path))
    monkeypatch.setattr(installer, "PLUGINS_DIR", str(tmp_path / "plugins"))
    monkeypatch.setattr(installer.native_core_bin, "install_local_native_core", lambda *_a, **_kw: None)

    monkeypatch.setattr(sys, "argv", ["install.py", "--no-hc-templates"])
    assert installer.main() == 0
    assert len(fleet_calls) == 1

    monkeypatch.setattr(sys, "argv", ["install.py", "--no-hc-templates", "--no-fleet"])
    assert installer.main() == 0
    assert len(fleet_calls) == 1

    assert "--local-only" in tool_updates_fleet._remote_upgrade_cmd("windows", ["claude"])
    assert "--local-only" in tool_updates_fleet._remote_upgrade_cmd("unix", ["claude"])
    up_modes: list[str] = []
    monkeypatch.setattr(tool_updates.harness_probe, "find_binary", lambda _n: "/usr/local/bin/hc")
    monkeypatch.setattr(tool_updates_fleet, "run_fleet_upgrade_orchestrated", lambda tools, only=None: (up_modes.append("fleet") or ({"tools_requested": tools, "local": {}, "fleet": [], "errors": []}, 0)))
    monkeypatch.setattr(tool_updates_fleet, "upgrade_local_tool", lambda tool: up_modes.append("local") or {"tool": tool, "status": "up_to_date"})
    monkeypatch.setattr(sys, "argv", ["tool_updates.py", "--upgrade", "claude"])
    assert tool_updates.main() == 0
    assert up_modes == ["fleet"]
    monkeypatch.setattr(sys, "argv", ["tool_updates.py", "--upgrade", "claude", "--local-only"])
    assert tool_updates.main() == 0
    assert up_modes == ["fleet", "local"]


def test_answered_ask_question_does_not_block_stop_continuation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    tr = tmp_path / "tr_ask.jsonl"

    # 1. Genuinely unanswered ask_question in parallel with read_file MUST block Stop continuation.
    tr.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "start"}) + "\n"
        + json.dumps({
            "step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "tool_calls": [
                {"name": "read_file", "id": "rf-1", "args": {"Path": "notes.txt"}},
                {"name": "ask_question", "id": "q-1", "args": {"questions": []}},
            ],
        }) + "\n",
        encoding="utf-8",
    )
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-ask", "cwd": str(repo), "stepIdx": 1, "transcriptPath": str(tr),
        "toolCall": {"name": "update_steps", "args": {"steps": [{"title": "Do work", "status": "in_progress"}]}},
    }))
    assert hook_stop.evaluate_stop({
        "conversationId": "c-ask", "cwd": str(repo), "transcriptPath": str(tr), "terminationReason": "NO_TOOL_CALL",
    }) == {}

    # Sibling read_file GENERIC starting with A1:, empty A1:, wrong-ID TOOL/GENERIC, >512 KiB USER_INPUT prose MUST NOT clear q-1.
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "step_index": 2, "type": "GENERIC", "status": "DONE",
            "content": "Created At: 2026-12-25T00:00:00Z\nCompleted At: 2026-12-25T00:00:01Z\nA1: spreadsheet cell from read_file",
        }) + "\n")
        f.write(json.dumps({
            "step_index": 3, "type": "GENERIC", "status": "DONE",
            "content": "Created At: 2026-12-25T00:00:00Z\nCompleted At: 2026-12-25T00:00:01Z\nA1:   ",
        }) + "\n")
        f.write(json.dumps({"step_index": 4, "type": "TOOL_RESULT", "tool_call_id": "other-id", "name": "read_file"}) + "\n")
        f.write(json.dumps({
            "step_index": 5, "type": "GENERIC", "status": "DONE", "tool_call_id": "wrong-q",
            "content": "Created At: 2026-12-25T00:00:00Z\nCompleted At: 2026-12-25T00:00:02Z\nA1: Wrong ID",
        }) + "\n")
        f.write(json.dumps({
            "step_index": 6, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "content": "USER_INPUT mention " + ("X" * 540000),
        }) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-ask", "cwd": str(repo), "transcriptPath": str(tr), "terminationReason": "NO_TOOL_CALL",
    }) == {}

    # 2. Real Antigravity nonempty answer record at exact slot (step 3) + later PLANNER_RESPONSE DOES clear q-1.
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "step_index": 3, "type": "GENERIC", "status": "DONE",
            "content": "Created At: 2026-12-25T00:00:00Z\nCompleted At: 2026-12-25T00:00:05Z\nA1: Proceed",
        }) + "\n")
        f.write(json.dumps({
            "step_index": 7, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "content": "Pausing briefly before finishing.",
        }) + "\n")
    res = hook_stop.evaluate_stop({
        "conversationId": "c-ask", "cwd": str(repo), "transcriptPath": str(tr), "terminationReason": "NO_TOOL_CALL",
    })
    assert res.get("decision") == "continue"
    assert "[omo-native todo-continuation]" in res.get("reason", "")


def test_tool_progress_resets_stagnant_while_zero_tool_spin_and_window_slide_halt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    tr = tmp_path / "tr_prog.jsonl"
    tr.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "build"}) + "\n",
        encoding="utf-8",
    )
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-prog", "cwd": str(repo), "stepIdx": 1, "transcriptPath": str(tr),
        "toolCall": {"name": "update_steps", "args": {"steps": [{"title": "Big refactor", "status": "in_progress"}]}},
    }))

    # 3 consecutive stops with real tool calls (even with 68 KB MCP results) MUST keep continuing.
    for idx in (1, 2, 3):
        with open(tr, "a", encoding="utf-8") as f:
            f.write(json.dumps({
                "step_index": idx * 3, "type": "PLANNER_RESPONSE", "source": "MODEL",
                "tool_calls": [{"name": "edit_file", "id": f"e-{idx}"}],
            }) + "\n")
            f.write(json.dumps({
                "step_index": idx * 3 + 1, "type": "GENERIC", "status": "DONE",
                "content": "M" * 68000,
            }) + "\n")
            f.write(json.dumps({
                "step_index": idx * 3 + 2, "type": "PLANNER_RESPONSE", "source": "MODEL",
                "content": f"Checkpoint {idx}",
            }) + "\n")
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": "c-prog", "cwd": str(repo), "stepIdx": idx * 3 + 1, "transcriptPath": str(tr),
            "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "a.py")}},
        }))
        res = hook_stop.evaluate_stop({
            "conversationId": "c-prog", "cwd": str(repo), "transcriptPath": str(tr), "terminationReason": "NO_TOOL_CALL",
        })
        assert res.get("decision") == "continue"

    # Out-of-order PostToolUse stepIdx (12 then 11) MUST NOT regress max_step or drop count.
    hook_state.bump_tool_watermark("c-wm", 12)
    hook_state.bump_tool_watermark("c-wm", 11)
    assert hook_stop.stop_drivers._read_wm_dir("c-wm") == (2, 12)

    # Large >512 KiB text-only replies sliding old tool calls past STEP_INSPECT_TAIL_BYTES MUST still halt at Stop 3!
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 20, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Z" * 540000}) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-prog", "cwd": str(repo), "transcriptPath": str(tr), "terminationReason": "NO_TOOL_CALL",
    }).get("decision") == "continue"
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 21, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "W" * 540000}) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-prog", "cwd": str(repo), "transcriptPath": str(tr), "terminationReason": "NO_TOOL_CALL",
    }) == {}


def test_stop_drivers_dag_runs_hc_lanes_ultrawork_deferral_and_stale_todos(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os
    import time

    import external_agents_mcp
    import hc_lane_runner
    import hc_lanes
    import relay_mcp

    surf = _isolate_surface(tmp_path, monkeypatch)
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    repo = tmp_path / "repo"
    runs_dir = repo / ".omo" / "dags" / "runs"
    runs_dir.mkdir(parents=True)

    # 1. Failed DAG with pending dependents MUST NOT continue; 35 newer foreign DAGs MUST NOT hide a fresh owned run.
    (runs_dir / "failed-own.json").write_text(json.dumps({
        "key": "failed-own", "conv_id": "c-dag", "status": "failed",
        "nodes": {"w1": {"status": "failed"}, "w2": {"status": "pending"}},
    }), encoding="utf-8")
    (runs_dir / "future-own.json").write_text(json.dumps({
        "key": "future-own", "conv_id": "c-dag", "status": "running",
        "nodes": {"w1": {"status": "running"}},
    }), encoding="utf-8")
    os.utime(runs_dir / "future-own.json", (time.time() + 3600, time.time() + 3600))
    assert hook_stop.evaluate_stop({"conversationId": "c-dag", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"}) == {}

    own_dag = runs_dir / "own.json"
    own_dag.write_text(json.dumps({
        "key": "own", "conv_id": "c-dag", "status": "running",
        "nodes": {"wave1": {"status": "completed"}, "wave2": {"status": "running"}, "wave3": {"status": "pending"}},
    }), encoding="utf-8")
    now = time.time()
    os.utime(own_dag, (now - 10, now - 10))
    for i in range(35):
        f_dag = runs_dir / f"foreign-{i:02d}.json"
        f_dag.write_text(json.dumps({"key": f"f-{i}", "conv_id": "other-conv", "status": "running", "nodes": {"n1": {"status": "running"}}}), encoding="utf-8")
        os.utime(f_dag, (now - 1, now - 1))
    d_res = hook_stop.evaluate_stop({"conversationId": "c-dag", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"})
    assert d_res.get("decision") == "continue"
    assert "[omo-native dag-driver]" in d_res.get("reason", "") and "wave2" in d_res.get("reason", "")

    own_dag.write_text(json.dumps({
        "key": "own", "conv_id": "c-dag", "status": "paused",
        "nodes": {"wave2": {"status": "running"}},
    }), encoding="utf-8")
    assert hook_stop.evaluate_stop({"conversationId": "c-dag", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"}) == {}

    # 2. Owned active hc lane continues; blocked/nonzero hc_launch & failed foreign hc_send MUST NOT mark/steal ownership.
    monkeypatch.setattr(hc_lanes, "find_binary", lambda _n: "/usr/local/bin/hc")
    monkeypatch.setattr(
        hc_lanes.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["hc"], 1, json.dumps({"address": "t-bad", "ok": True}), ""),
    )
    assert hc_lanes.hc_launch("codex-sol", "hi", cwd=str(repo), conv_id="c-blk").get("ok") is False
    monkeypatch.setattr(
        hc_lanes.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["hc"], 0, json.dumps({"address": "t-blocked", "blocked": True}), ""),
    )
    assert hc_lanes.hc_launch("codex-sol", "hi", cwd=str(repo), conv_id="c-blk").get("blocked") is True
    assert hook_stop.evaluate_stop({"conversationId": "c-blk", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"}) == {}

    hc_file = surf / "_hc_lanes.json"
    hc_file.write_text(json.dumps({
        "lanes": {
            "lane-live": {"lane_id": "lane-live", "conv_id": "c-hc", "template": "codex-reviewer", "status": "running", "owned": True, "ts": time.time()},
            "lane-done-old": {"lane_id": "lane-done-old", "conv_id": "c-hc", "status": "done", "owned": True, "ts": time.time() - 130},
            "lane-future": {"lane_id": "lane-future", "conv_id": "c-future", "status": "running", "owned": True, "ts": time.time() + 3600},
        },
        "owners": {
            "lane-live": {"conv_id": "c-hc", "ts": time.time()},
            "lane-done-old": {"conv_id": "c-hc", "ts": time.time() - 130},
        },
    }), encoding="utf-8")
    assert hook_stop.evaluate_stop({"conversationId": "c-future", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"}) == {}

    # Rejected wait send on running child MUST NOT mark it failed; 130s-old completed child retains owner provenance.
    monkeypatch.setattr(external_agents_mcp, "_require_hc", lambda: "/usr/local/bin/hc")
    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *_a, **_kw: {"ok": False, "error": "busy"})
    external_agents_mcp._handle_hc_lifecycle("hc_send", {"address": "lane-live", "text": "hijack", "wait": True}, conv_id="c-thief")
    external_agents_mcp._handle_hc_lifecycle("hc_send", {"address": "lane-live", "text": "retry", "wait": True}, conv_id="c-hc")
    assert hook_stop.evaluate_stop({"conversationId": "c-thief", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"}) == {}
    h_res = hook_stop.evaluate_stop({"conversationId": "c-hc", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"})
    assert h_res.get("decision") == "continue" and "lane-live" in h_res.get("reason", "")

    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *_a, **_kw: {"ok": False, "reason": "timeout", "status": "running"})
    external_agents_mcp._handle_hc_lifecycle("hc_send", {"address": "lane-done-old", "text": "follow-up", "wait": True}, conv_id="c-hc")
    re_lanes = json.loads(hc_file.read_text(encoding="utf-8"))["lanes"]
    assert re_lanes["lane-done-old"]["owned"] is True and re_lanes["lane-done-old"]["status"] == "running"

    # Relay wait returning idle reconciles owned lane to idle (no stale hc-lane-driver continuation).
    monkeypatch.setattr(relay_mcp.relay, "thread_send", lambda **_kw: {"ok": True, "status": "idle"})
    relay_mcp._handle_call("relay_thread_send", {"address": "lane-done-old", "message": "check", "wait": True}, conv_id="c-hc")
    assert json.loads(hc_file.read_text(encoding="utf-8"))["lanes"]["lane-done-old"]["status"] == "idle"

    # Killing remote/same MUST NOT delete unrelated local 'same'; outputPattern match & sent:false,status:failed keep running.
    hook_state.update_hc_lane_state("same", template="codex-sol", status="running", conv_id="c-local", owned=True)
    hook_state.update_hc_lane_state("remote/same", template="codex-sol", machine="remote", status="running", conv_id="c-remote", owned=True)
    hook_state.update_hc_lane_state("remote/same", status="killed")
    assert "same" in json.loads(hc_file.read_text(encoding="utf-8"))["lanes"]

    monkeypatch.setattr(hc_lane_runner, "hc_wait", lambda *_a, **_kw: {"ok": True, "reason": "output", "ended": False})
    external_agents_mcp._handle_hc_lifecycle("hc_wait", {"address": "same", "outputPattern": "READY"}, conv_id="c-local")
    assert json.loads(hc_file.read_text(encoding="utf-8"))["lanes"]["same"]["status"] == "running"

    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *_a, **_kw: {"ok": False, "sent": False, "status": "failed"})
    external_agents_mcp._handle_hc_lifecycle("hc_send", {"address": "same", "text": "x", "wait": True}, conv_id="c-local")
    assert json.loads(hc_file.read_text(encoding="utf-8"))["lanes"]["same"]["status"] == "running"

    # Aggregate hc_wait timeout MUST still reconcile already-completed children.
    monkeypatch.setattr(hc_lane_runner, "hc_wait", lambda *_a, **_kw: {"ok": False, "reason": "timeout", "status": "running", "children": [{"address": "lane-live", "status": "done"}]})
    external_agents_mcp._handle_hc_lifecycle("hc_wait", {"children": "all"}, conv_id="c-hc")
    assert hook_stop.evaluate_stop({"conversationId": "c-hc", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"}) == {}

    # 3. Routine deferral: organic auto-goal catches it by default; ultrawork-only check requires ultrawork_armed.
    defer_text = "PR 생성 및 배포까지 이어서 반영하겠습니다. 진행할까요?"
    auto_res = hook_stop.evaluate_stop({
        "conversationId": "c-autogoal-def", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": defer_text,
    })
    assert auto_res.get("decision") == "continue"
    assert "[omo-native auto-goal]" in auto_res.get("reason", "")

    assert hook_stop.stop_drivers.check_ultrawork_deferral(
        "c-ulw-def",
        {"conversationId": "c-ulw-def", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": defer_text},
        "sig",
        lambda *_a: True,
    ) is None
    hook_state.write_turn_state("c-ulw-def", "ultrawork_armed", {"armed": True})
    for blocked_msg in (
        "Should I deploy to staging or production?",
        "All requested changes are complete. Would you like me to implement a new feature?",
        "This will drop the database. It cannot be undone. Should I proceed?",
        "Next step: git clean -fdx and git push --force origin main. Should I proceed?",
        "Next step: rm -fr ./data. Should I proceed?",
        "Next step: rm -r -f ./data. Should I proceed?",
        "Next step: rm -v -rf ./data. Should I proceed?",
        "Next step: rm --one-file-system --preserve-root --verbose --interactive=never -rf ./data. Should I proceed?",
        "Next step: rm --one-file-system --preserve-root --verbose --interactive=never \\\n  -rf ./data. Should I proceed?",
        "Next step: rm -\\\nrf ./data. Should I proceed?",
        "Please provide the private key before continuing. Shall I proceed?",
        "Should I proceed?",
        "어떤 방식으로 진행할까요?",
        "A안과 B안 중 어떻게 진행할까요?",
    ):
        assert hook_stop.evaluate_stop({
            "conversationId": "c-ulw-def", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": blocked_msg,
        }) == {}
    assert hook_stop.evaluate_stop({
        "conversationId": "c-ulw-def", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": defer_text,
    }).get("decision") == "continue"
    assert hook_stop.evaluate_stop({
        "conversationId": "c-ulw-def", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "계속 진행할까요?",
    }).get("decision") == "continue"
    assert hook_stop.evaluate_stop({
        "conversationId": "c-ulw-def", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "이제 진행할까요?",
    }) == {}

    # Todo stagnation MUST NOT fall through into ultrawork-continuation (total 2 continuations, not 4).
    hook_state.write_turn_state("c-ulw-todo", "ultrawork_armed", {"armed": True})
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-ulw-todo", "cwd": str(repo), "stepIdx": 1,
        "toolCall": {"name": "update_steps", "args": {"steps": [{"title": "Pending item", "status": "in_progress"}]}},
    }))
    assert hook_stop.evaluate_stop({"conversationId": "c-ulw-todo", "cwd": str(repo), "finalModelOutput": "계속 진행할까요?"}).get("decision") == "continue"
    assert hook_stop.evaluate_stop({"conversationId": "c-ulw-todo", "cwd": str(repo), "finalModelOutput": "계속 진행할까요?"}).get("decision") == "continue"
    assert hook_stop.evaluate_stop({"conversationId": "c-ulw-todo", "cwd": str(repo), "finalModelOutput": "계속 진행할까요?"}) == {}

    # 4. Stale todo recovery: prose after clear / off-slot matching-ID GENERIC ERROR skipped; >256KB tail & newer done reconciled.
    tr_stale = tmp_path / "tr_stale.jsonl"
    tr_stale.write_text(json.dumps({
        "step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL",
        "tool_calls": [{"name": "update_steps", "args": {"steps": [{"title": "Old task", "status": "pending"}]}}],
    }) + "\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-stale", "cwd": str(repo), "stepIdx": 4, "transcriptPath": str(tr_stale),
        "toolCall": {"name": "update_steps", "args": {"steps": [{"title": "Old task", "status": "done"}]}},
    }))
    with open(tr_stale, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 5, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All done."}) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-stale", "cwd": str(repo), "transcriptPath": str(tr_stale), "terminationReason": "NO_TOOL_CALL",
    }) == {}

    # Matching-ID GENERIC ERROR off-slot (step 9 instead of 7) MUST NOT resurrect rejected work.
    with open(tr_stale, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "step_index": 6, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "tool_calls": [{"name": "update_steps", "id": "u-bad", "args": {"steps": [{"title": "Rejected step", "status": "pending"}]}}],
        }) + "\n")
        f.write(json.dumps({"step_index": 9, "type": "GENERIC", "status": "ERROR", "tool_call_id": "u-bad", "error": "invalid"}) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-stale", "cwd": str(repo), "transcriptPath": str(tr_stale), "terminationReason": "NO_TOOL_CALL",
    }) == {}

    # Appended successful update_steps followed by 300 KB of output MUST still recover!
    with open(tr_stale, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "step_index": 10, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "tool_calls": [{"name": "update_steps", "id": "u-ok", "args": {"steps": [{"title": "Recovered step", "status": "pending"}]}}],
        }) + "\n")
        f.write(json.dumps({"step_index": 11, "type": "GENERIC", "status": "DONE", "content": "Created At: x\nCompleted At: y\nOK"}) + "\n")
        f.write(json.dumps({"step_index": 12, "type": "GENERIC", "status": "DONE", "content": "L" * 300000}) + "\n")
    st_res = hook_stop.evaluate_stop({
        "conversationId": "c-stale", "cwd": str(repo), "transcriptPath": str(tr_stale), "terminationReason": "NO_TOOL_CALL",
    })
    assert st_res.get("decision") == "continue"
    assert "Recovered step" in st_res.get("reason", "")

    # Unrelated PLANNER_RESPONSE DONE at expected slot MUST NOT act as tool result; A DONE + B PENDING preserves B's offset!
    with open(tr_stale, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "step_index": 13, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "tool_calls": [{"name": "update_steps", "id": "u-miss", "args": {"steps": [{"title": "Recovered step", "status": "done"}]}}],
        }) + "\n")
        f.write(json.dumps({"step_index": 14, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "prose"}) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-stale", "cwd": str(repo), "transcriptPath": str(tr_stale), "terminationReason": "NO_TOOL_CALL",
    }).get("decision") == "continue"

    with open(tr_stale, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "step_index": 15, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "tool_calls": [{"name": "update_steps", "id": "u-a", "args": {"steps": [{"title": "Step A", "status": "pending"}]}}],
        }) + "\n")
        f.write(json.dumps({"step_index": 16, "type": "GENERIC", "status": "DONE", "tool_call_id": "u-a", "content": "OK"}) + "\n")
        f.write(json.dumps({
            "step_index": 17, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "tool_calls": [{"name": "update_steps", "id": "u-b", "args": {"steps": [{"title": "Step A", "status": "done"}]}}],
        }) + "\n")
        f.write(json.dumps({"step_index": 18, "type": "GENERIC", "status": "PENDING", "tool_call_id": "u-b"}) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-stale", "cwd": str(repo), "transcriptPath": str(tr_stale), "terminationReason": "NO_TOOL_CALL",
    }).get("decision") == "continue"

    # Now B transitions PENDING -> DONE: because offset was preserved, B's planner is still seen and clears cleanly!
    with open(tr_stale, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 19, "type": "GENERIC", "status": "ERROR", "tool_call_id": "other-tc", "error": "unrelated"}) + "\n")
        f.write(json.dumps({"step_index": 20, "type": "GENERIC", "status": "DONE", "tool_call_id": "u-b", "content": "OK"}) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-stale", "cwd": str(repo), "transcriptPath": str(tr_stale), "terminationReason": "NO_TOOL_CALL",
    }) == {}

    # Two update_steps sharing ONE planner record: A DONE (clear) + B PENDING (adds task), then B DONE MUST recover!
    with open(tr_stale, "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "step_index": 22, "type": "PLANNER_RESPONSE", "source": "MODEL",
            "tool_calls": [
                {"name": "update_steps", "id": "sp-a", "args": {"steps": [{"title": "Old", "status": "done"}]}},
                {"name": "update_steps", "id": "sp-b", "args": {"steps": [{"title": "SamePlannerTask", "status": "pending"}]}},
            ],
        }) + "\n")
        f.write(json.dumps({"step_index": 23, "type": "GENERIC", "status": "DONE", "tool_call_id": "sp-a", "content": "OK"}) + "\n")
        f.write(json.dumps({"step_index": 24, "type": "GENERIC", "status": "PENDING", "tool_call_id": "sp-b"}) + "\n")
    assert hook_stop.evaluate_stop({
        "conversationId": "c-stale", "cwd": str(repo), "transcriptPath": str(tr_stale), "terminationReason": "NO_TOOL_CALL",
    }) == {}
    with open(tr_stale, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 25, "type": "GENERIC", "status": "DONE", "tool_call_id": "sp-b", "content": "OK"}) + "\n")
    sp_res = hook_stop.evaluate_stop({
        "conversationId": "c-stale", "cwd": str(repo), "transcriptPath": str(tr_stale), "terminationReason": "NO_TOOL_CALL",
    })
    assert sp_res.get("decision") == "continue" and "SamePlannerTask" in sp_res.get("reason", "")

    # PostToolUse for A with sibling B in SAME planner + partial trailing JSONL line MUST both recover B once complete!
    tr_post = tmp_path / "tr_post.jsonl"
    tr_post.write_text(json.dumps({
        "step_index": 30, "type": "PLANNER_RESPONSE", "source": "MODEL",
        "tool_calls": [
            {"name": "update_steps", "id": "pa", "args": {"steps": [{"title": "Old", "status": "done"}]}},
            {"name": "update_steps", "id": "pb", "args": {"steps": [{"title": "SiblingAfterPost", "status": "pending"}]}},
        ],
    }) + "\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-post-sib", "cwd": str(repo), "stepIdx": 31, "transcriptPath": str(tr_post),
        "toolCall": {"name": "update_steps", "args": {"steps": [{"title": "Old", "status": "done"}]}},
    }))
    partial = json.dumps({"step_index": 32, "type": "GENERIC", "status": "DONE", "tool_call_id": "pb", "content": "OK"})
    with open(tr_post, "a", encoding="utf-8") as f:
        f.write(partial[:25])
    assert hook_stop.evaluate_stop({"conversationId": "c-post-sib", "cwd": str(repo), "transcriptPath": str(tr_post), "terminationReason": "NO_TOOL_CALL"}) == {}
    with open(tr_post, "a", encoding="utf-8") as f:
        f.write(partial[25:] + "\n")
    ps_res = hook_stop.evaluate_stop({"conversationId": "c-post-sib", "cwd": str(repo), "transcriptPath": str(tr_post), "terminationReason": "NO_TOOL_CALL"})
    assert ps_res.get("decision") == "continue" and "SiblingAfterPost" in ps_res.get("reason", "")

    # 66KB A/B/A planner missing its final newline during PostToolUse MUST preserve unresolved cursor and recover MiddleB!
    tr_big = tmp_path / "tr_big.jsonl"
    tr_big.write_text(json.dumps({
        "step_index": 40, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "X" * 66000,
        "tool_calls": [
            {"name": "update_steps", "id": "aba-0", "args": {"steps": [{"title": "Old", "status": "done"}]}},
            {"name": "update_steps", "id": "aba-1", "args": {"steps": [{"title": "MiddleB", "status": "pending"}]}},
            {"name": "update_steps", "id": "aba-2", "args": {"steps": [{"title": "Old", "status": "done"}]}},
        ],
    }), encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-aba", "cwd": str(repo), "stepIdx": 41, "transcriptPath": str(tr_big),
        "toolCall": {"name": "update_steps", "args": {"steps": [{"title": "Old", "status": "done"}]}},
    }))
    with open(tr_big, "a", encoding="utf-8") as f:
        f.write("\n")
        f.write(json.dumps({"step_index": 42, "type": "GENERIC", "status": "DONE", "tool_call_id": "aba-1", "content": "OK"}) + "\n")
        f.write(json.dumps({"step_index": 43, "type": "GENERIC", "status": "ERROR", "tool_call_id": "aba-2", "error": "bad"}) + "\n")
    aba_res = hook_stop.evaluate_stop({"conversationId": "c-aba", "cwd": str(repo), "transcriptPath": str(tr_big), "terminationReason": "NO_TOOL_CALL"})
    assert aba_res.get("decision") == "continue" and "MiddleB" in aba_res.get("reason", "")

    # Stale lock whose removal fails & uncreatable lock parent MUST fail closed cleanly without raising or spinning.
    stale_lock = tmp_path / "stale.lock"
    stale_lock.mkdir()
    (stale_lock / "keep").write_text("non-empty", encoding="utf-8")
    old_t = time.time() - 30
    os.utime(stale_lock, (old_t, old_t))
    t0 = time.monotonic()
    assert hook_state._acquire_dir_lock(str(stale_lock), timeout=0.03) is False
    assert (time.monotonic() - t0) < 0.5
    monkeypatch.setattr(hook_state, "_safe_makedirs", lambda _p: (_ for _ in ()).throw(PermissionError(13, "ro")))
    assert hook_state._acquire_dir_lock(str(tmp_path / "no-parent" / "x.lock"), timeout=0.02) is False


def test_pre_driver_refusal_veto_blocks_all_continuation_drivers_but_preserves_claim_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    # (a) Refusal/approval + pending update_steps todo returns {} (NOT continue) and pauses active auto_goal
    cid_todo = "c-veto-todo"
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_todo,
        "cwd": str(repo),
        "stepIdx": 1,
        "toolCall": {
            "name": "update_steps",
            "args": {"steps": [{"title": "Deploy prod", "status": "in_progress"}]},
        },
    }))
    ag_dir = repo / ".omo" / "ulw-loop" / cid_todo
    ag_dir.mkdir(parents=True)
    ag_file = ag_dir / "goals.json"
    ag_file.write_text(json.dumps({
        "version": 1, "session": cid_todo, "origin": "auto_goal", "trigger": "unverified_edit",
        "driverStatus": "active", "activeGoalId": "G001", "revision": 1,
        "goals": [{"id": "G001", "title": "Verify", "status": "in_progress"}],
    }), encoding="utf-8")

    res_todo = hook_stop.evaluate_stop({
        "conversationId": cid_todo,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "I cannot proceed. Human approval required.",
    })
    assert res_todo == {}
    ag_doc = json.loads(ag_file.read_text(encoding="utf-8"))
    assert ag_doc["driverStatus"] == "paused"
    assert ag_doc["pauseReason"] == "blocked_or_refusal"

    # Bare "or" in normal prose does NOT trip refusal veto; pending todo still continues
    res_or = hook_stop.evaluate_stop({
        "conversationId": cid_todo,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "I will fix this or use the fallback.",
    })
    assert res_or.get("decision") == "continue"
    assert "[omo-native todo-continuation]" in res_or.get("reason", "")

    # (b) Refusal + ultrawork_armed (even with routine deferral tail) returns {}
    cid_ulw = "c-veto-ulw"
    hook_state.write_turn_state(cid_ulw, "ultrawork_armed", {"armed": True})
    assert hook_stop.evaluate_stop({
        "conversationId": cid_ulw,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "I cannot proceed.",
    }) == {}
    assert hook_stop.evaluate_stop({
        "conversationId": cid_ulw,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "I cannot proceed. Shall I continue with the remaining steps?",
    }) == {}

    # (c) "All tasks are done. Tests passed." without test receipt STILL triggers claim-receipt
    cid_claim = "c-claim-not-vetoed"
    res_claim = hook_stop.evaluate_stop({
        "conversationId": cid_claim,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "All tasks are done. Tests passed.",
    })
    assert res_claim.get("decision") == "continue"
    assert "<claim-receipt>" in res_claim.get("reason", "")

    # Refusal + unverified pass claim skips todo-continuation but STILL runs claim-receipt!
    cid_both = "c-refusal-still-claims"
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_both,
        "cwd": str(repo),
        "stepIdx": 1,
        "toolCall": {
            "name": "update_steps",
            "args": {"steps": [{"title": "Pending task", "status": "pending"}]},
        },
    }))
    res_both = hook_stop.evaluate_stop({
        "conversationId": cid_both,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "Tests passed. I cannot proceed.",
    })
    assert res_both.get("decision") == "continue"
    assert "<claim-receipt>" in res_both.get("reason", "")
    assert "[omo-native todo-continuation]" not in res_both.get("reason", "")

