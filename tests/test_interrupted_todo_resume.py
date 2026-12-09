from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
for p in (str(REPO_ROOT), str(NATIVE_SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agy_omo  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_session_start as hss  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import omo_state_resume  # noqa: E402
import todo_resume  # noqa: E402


def test_interrupted_session_todo_recovery_across_restart_and_agy_omo_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    surf = tmp_path / "surface"
    surf.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setattr(todo_resume, "HOME", str(tmp_path))
    monkeypatch.setattr(hook_pre_invoke.resume, "hook_state_path", lambda cid: str(tmp_path / f"hs-{cid}.json"))
    monkeypatch.setattr(todo_resume.resume, "hook_state_path", lambda cid: str(tmp_path / f"hs-{cid}.json"))

    repo = tmp_path / "repo"
    repo.mkdir()
    conv_id = "conv-interrupt-1"
    tr = tmp_path / ".gemini" / "antigravity-cli" / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    tr.parent.mkdir(parents=True)
    tr.write_text(
        "\n".join([
            json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "do tasks"}),
            json.dumps({
                "step_index": 3,
                "type": "PLANNER_RESPONSE",
                "source": "MODEL",
                "tool_calls": [{"name": "update_steps", "args": {"steps": json.dumps([{"status": "done", "title": "Task A"}, {"status": "pending", "title": "Task B"}])}}],
            }),
            json.dumps({"step_index": 5, "type": "GENERIC", "status": "CANCELED", "content": "Step was canceled"}),
        ]) + "\n",
        encoding="utf-8",
    )

    # 1. Even with empty/missing active_todos.json, transcript.jsonl fallback recovers Task B on Stop & PreInvocation
    assert hook_stop.evaluate_stop({"conversationId": conv_id, "cwd": str(repo), "terminationReason": "USER_CANCELED"}) == {}
    pre = hook_pre_invoke.process_pre_invoke({
        "conversationId": conv_id,
        "cwd": str(repo),
        "transcriptPath": str(tr),
        "lastUserInput": "continue",
        "initialNumSteps": 6,
    })
    msg = pre["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native todo-resume] (interrupt-resume)" in msg and "Task B" in msg

    stop_cont = hook_stop.evaluate_stop({"conversationId": conv_id, "cwd": str(repo), "transcriptPath": str(tr), "terminationReason": "NO_TOOL_CALL"})
    assert stop_cont.get("decision") == "continue" and "Task B" in stop_cont.get("reason", "")

    # 2. Parent PID change triggers interrupt-resume even without CANCELED record
    sp = omo_state_resume.hook_state_path(conv_id)
    st = omo_state_resume.load_hook_state(sp)
    st["lastParentPid"] = 99999991
    omo_state_resume.save_hook_state(sp, st)
    assert todo_resume.consume_interrupted_resume(conv_id, "", st, cur_ppid=99999992) == "interrupt-resume"

    # 3. PostToolUse(update_steps) writes _cwd_todos so a brand-new session sees [omo-native interrupted-todos]
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": conv_id,
        "cwd": str(repo),
        "toolCall": {"name": "update_steps", "args": {"steps": [{"status": "done", "title": "Task A"}, {"status": "in_progress", "title": "Task B"}]}},
    }))
    monkeypatch.setattr(hss.resume, "candidate_roots", lambda _p: [str(repo)])
    monkeypatch.setattr(hss, "_build_agent_matrix_message", lambda: "")
    monkeypatch.setattr(hss, "_run_tool_updates_check", lambda: ("", False))
    monkeypatch.setattr(hss, "_run_omo_startup_check", lambda **_kw: "")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "brand-new-conv", "cwd": str(repo)})))
    hss.main()
    ss_out = json.loads(capsys.readouterr().out)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native interrupted-todos]" in ss_out and "Task B" in ss_out

    # 4. agy-omo -r / -c auto-injects -i resume prompt unless --no-auto-resume or explicit -p/-i
    assert todo_resume.resolve_auto_resume_prompt(["-r", conv_id], str(repo))
    assert todo_resume.resolve_auto_resume_prompt(["-c"], str(repo))
    assert todo_resume.resolve_auto_resume_prompt(["-r", conv_id, "--no-auto-resume"], str(repo)) is None
    assert todo_resume.resolve_auto_resume_prompt(["-r", conv_id, "-p", "hi"], str(repo)) is None

    seen_exec: list[list[str]] = []
    monkeypatch.setattr(agy_omo.ea, "probe_harnesses", lambda live_check=False: {"omo": {"usable": True}, "agy": {"path": "/usr/local/bin/agy"}})
    monkeypatch.setattr(agy_omo, "IS_WIN", True)
    monkeypatch.setattr(agy_omo.subprocess, "call", lambda cmd: seen_exec.append(cmd) or 0)
    monkeypatch.chdir(repo)
    assert agy_omo.cmd_start(["-r", conv_id], no_update_check=True) == 0
    assert "-i" in seen_exec[0] and "Task B" in seen_exec[0][seen_exec[0].index("-i") + 1]
