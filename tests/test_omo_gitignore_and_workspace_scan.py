from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = REPO_ROOT / "statusline"
for p in (str(NATIVE_SCRIPTS), str(STATUSLINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import omo_ledger  # noqa: E402
import omo_state_resume  # noqa: E402
import omo_workspace_scan  # noqa: E402
import statusline  # noqa: E402


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True)


def test_gitignored_omo_recognized_from_subdir_and_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "empty-surf"))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(tmp_path / "last.json"))
    monkeypatch.setenv("OMO_STATUSLINE_FOCUS_PATH", str(tmp_path / "focus.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)

    repo = tmp_path / "main-repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / ".gitignore").write_text(".omo/\n", encoding="utf-8")
    (repo / "src" / "pkg").mkdir(parents=True)
    (repo / "src" / "pkg" / "app.py").write_text("x = 1\n", encoding="utf-8")
    _git(repo, "add", ".gitignore", "src/pkg/app.py")
    _git(repo, "commit", "-q", "-m", "init")

    # Populate gitignored .omo/ artifacts
    omo = repo / ".omo"
    (omo / "plans").mkdir(parents=True)
    (omo / "plans" / "feat.md").write_text("- [x] Step 1\n- [ ] Step 2\n", encoding="utf-8")
    (omo / "plans" / "extra.md").write_text("- [ ] Standalone todo\n", encoding="utf-8")
    (omo / "boulder.json").write_text(json.dumps({"work_id": "w1", "active_plan": ".omo/plans/feat.md", "plan_name": "feat", "session_ids": ["s1"], "status": "active"}), encoding="utf-8")
    (omo / "ulw-loop" / "s1").mkdir(parents=True)
    (omo / "ulw-loop" / "s1" / "goals.json").write_text(json.dumps({"driverStatus": "active", "goals": [{"id": "G001", "status": "pending", "title": "Goal"}]}), encoding="utf-8")
    (omo / "dags" / "runs").mkdir(parents=True)
    (omo / "dags" / "runs" / "r1.json").write_text(json.dumps({"key": "r1", "conv_id": "s1", "nodes": {"a": {"status": "running"}}}), encoding="utf-8")
    (omo / "notepads" / "feat").mkdir(parents=True)
    (omo / "notepads" / "feat" / "learnings.md").write_text("Note 1\n", encoding="utf-8")
    (omo / "drafts").mkdir(parents=True)
    (omo / "drafts" / "d1.md").write_text("---\nstatus: awaiting-approval\n---\nDraft\n", encoding="utf-8")

    # Create a linked git worktree (which shares main-repo/.omo without having its own .omo)
    wt = tmp_path / "wt-branch"
    _git(repo, "worktree", "add", "-q", "-b", "feat-branch", str(wt))

    subdir = repo / "src" / "pkg"
    assert omo_workspace_scan.is_omo_gitignored(str(repo)) is True

    for probe in (subdir, wt):
        scan = omo_workspace_scan.scan_omo_workspace(str(probe))
        assert scan["exists"] is True
        assert scan["gitignored"] is True
        assert scan["boulder"]["exists"] is True
        assert len(scan["plans"]) == 2
        assert len(scan["ulwLoops"]) == 1
        assert len(scan["dags"]) == 1
        assert scan["notepads"] == ["notepads/feat/learnings.md"]

        roots = omo_state_resume.candidate_roots({"cwd": str(probe)})
        snap = omo_state_resume.collect_resume_snapshot(roots, "other-session")
        ntypes = {n["type"] for n in snap["workspace_notices"]}
        assert {"boulder", "ulw-loop", "dag-run", "draft", "plan", "notepads"}.issubset(ntypes)

    # CLI commands work from subdir despite .gitignore
    old_cwd = os.getcwd()
    try:
        os.chdir(subdir)
        b_out, b_rc = omo_ledger.cmd_boulder_status(type("Args", (), {"cwd": str(subdir)})())
        s_out, s_rc = omo_ledger.cmd_scan(type("Args", (), {"cwd": str(subdir)})())
    finally:
        os.chdir(old_cwd)
    assert b_rc == 0 and b_out["result"]["works"][0]["plan_counts"]["exists"] is True
    assert b_out["result"]["works"][0]["plan_counts"]["unchecked"] == 1
    assert s_rc == 0 and s_out["result"]["gitignored"] is True

    # Statusline renders gitignored .omo/ progress from subdir and worktree for owning session
    for probe in (subdir, wt):
        rendered = statusline.render({"terminal_width": 120, "cwd": str(probe), "conversation_id": "s1", "context_window": {}})
        assert "plan:feat 1/2" in rendered and "▶ r1 running 0/1 done" in rendered


def test_dag_live_running_state_and_run_workflow_tracking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import dag_store  # noqa: PLC0415
    import hook_post_tool  # noqa: PLC0415
    import hook_pre_tool  # noqa: PLC0415
    import hook_state  # noqa: PLC0415

    surf = tmp_path / "wf-surface"
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(tmp_path / "last.json"))
    monkeypatch.setenv("OMO_STATUSLINE_FOCUS_PATH", str(tmp_path / "focus.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)

    repo = tmp_path / "dag-repo"
    (repo / ".git").mkdir(parents=True)
    cache = dag_store.DagCache("live-dag", cwd=str(repo), name="Live Graph")
    cache.declare_nodes({"step1": {"route": "explore", "wave": 1}, "step2": {"route": "deep-worker", "wave": 2}})
    cache.mark_running("step1", route="explore", model="flash_lite", wave=1)
    assert cache.summary()["counts"]["running"] == 1
    cache.set("step1", "fp1", "ok", status="completed", route="explore", model="flash_lite", wave=1)
    node1 = cache.summary()["nodes"]["step1"]
    assert node1["started_at"] and node1["completed_at"] and node1["wave"] == 1

    # PreToolUse(run_workflow) populates _active_workflows.json -> visible in statusline -> PostToolUse clears it
    hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "conv-wf",
        "cwd": str(repo),
        "toolCall": {"name": "run_workflow", "args": {"Description": "Audit Pipeline", "Script": 'phase("Map")\nphase("Verify")\n'}},
    }))
    rendered = statusline.render({"terminal_width": 120, "cwd": str(repo), "conversation_id": "conv-wf", "context_window": {}})
    assert "wf 1" in rendered and "▶ Audit Pipeline running · Map → Verify" in rendered

    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "conv-wf",
        "cwd": str(repo),
        "toolCall": {"name": "run_workflow", "args": {"Description": "Audit Pipeline"}},
    }))
    after = statusline.render({"terminal_width": 120, "cwd": str(repo), "conversation_id": "conv-wf", "context_window": {}})
    assert "Audit Pipeline" not in after
