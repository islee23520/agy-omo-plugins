from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import auto_goal_enforcer as age  # noqa: E402
import dori_handshake  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import omo_state_resume as resume  # noqa: E402


def _isolate_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    surf = tmp_path / "surface"
    surf.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "sys_tmp"))
    monkeypatch.delenv("OMO_SURFACE_BASE", raising=False)
    for key in (
        "DORI_LANE", "DORI_LANE_KEY", "DORI_LEAD_PANE", "FAP_DRIVERS_THREAD",
        "AGY_ACP", "AGY_CLI_DISABLE_AUTO_UPDATE", "AGY_NON_INTERACTIVE",
        "AGY_HEADLESS", "OMO_SUBAGENT", "CI",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(dori_handshake, "_PARENT_ARGV_CACHE", ())
    return surf


def _goals_file(repo: Path, conv_id: str) -> Path:
    return repo / ".omo" / "ulw-loop" / resume.safe_name(conv_id) / "goals.json"


def _post_edit(conv_id: str, repo: Path, target: Path, step_idx: int) -> None:
    target.write_text("x = 1\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": conv_id,
        "cwd": str(repo),
        "stepIdx": step_idx,
        "toolCall": {
            "name": "edit_file",
            "args": {"Path": str(target), "Target": "x = 1", "Replacement": "x = 2"},
        },
    }))


def _post_pytest(conv_id: str, repo: Path, step_idx: int, exit_code: int) -> None:
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": conv_id,
        "cwd": str(repo),
        "stepIdx": step_idx,
        "exitCode": exit_code,
        "status": "completed" if exit_code == 0 else "failed",
        "toolResult": f"Command exited with code {exit_code}.\n1 {'passed' if exit_code == 0 else 'failed'}",
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))


def test_unverified_edit_full_lifecycle_and_claim_receipt_abstention(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    cid = "c-edit-life"
    app_py = repo / "app.py"

    # 1. edit_file -> failed pytest (verified_success=False) -> Stop creates origin:auto_goal & continues
    _post_edit(cid, repo, app_py, step_idx=2)
    _post_pytest(cid, repo, step_idx=3, exit_code=1)
    ev = hook_state.read_turn_state(cid, "edit_verify_state")
    assert ev is not None and ev["code_edit_step"] == 2 and ev["last_verified_step"] == 0

    s1 = hook_stop.evaluate_stop({
        "conversationId": cid,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "I updated app.py.",
    })
    assert s1.get("decision") == "continue"
    assert "[omo-native auto-goal]" in s1.get("reason", "")
    assert "update_steps" in s1.get("reason", "")

    gp = _goals_file(repo, cid)
    assert gp.is_file()
    doc = json.loads(gp.read_text(encoding="utf-8"))
    assert doc["origin"] == "auto_goal"
    assert doc["trigger"] == "unverified_edit"
    assert doc["driverStatus"] == "active"
    assert doc["activeGoalId"] == "G001"
    assert doc["goals"][0]["id"] == "G001"
    assert doc["goals"][0]["status"] == "in_progress"

    # Exclusive ownership: _check_goal_loop MUST skip origin == "auto_goal"
    assert hook_stop._check_goal_loop([str(repo)], cid, "ws") == (False, None)

    # 2. Passing pytest (verified_success=True) -> Stop auto-completes goals.json & abstains
    _post_pytest(cid, repo, step_idx=4, exit_code=0)
    ev2 = hook_state.read_turn_state(cid, "edit_verify_state")
    assert ev2 is not None and ev2["last_verified_step"] == 4

    s2 = hook_stop.evaluate_stop({
        "conversationId": cid,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "Pytest passed and typecheck passed.",
    })
    # Auto-goal completed AND abstained, so claim-receipt STILL ran and caught unverified typecheck!
    doc2 = json.loads(gp.read_text(encoding="utf-8"))
    assert doc2["driverStatus"] == "completed"
    assert doc2["aggregateCompletion"]["status"] == "complete"
    assert doc2["goals"][0]["status"] == "completed"
    assert s2.get("decision") == "continue"
    assert "<claim-receipt>" in s2.get("reason", "")
    assert "typecheck" in s2.get("reason", "")

    # Clean verified stop with no bogus claims returns {}
    s3 = hook_stop.evaluate_stop({
        "conversationId": cid,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "All pytest checks passed.",
    })
    assert s3 == {}


def test_deferral_trigger_requires_post_trigger_work_before_completing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    cid = "c-defer-work"

    # 1. Routine deferral triggers auto-goal
    s1 = hook_stop.evaluate_stop({
        "conversationId": cid,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "I finished step 1 of the plan. Shall I continue with the remaining steps?",
    })
    assert s1.get("decision") == "continue"
    assert "[omo-native auto-goal]" in s1.get("reason", "")
    gp = _goals_file(repo, cid)
    doc1 = json.loads(gp.read_text(encoding="utf-8"))
    assert doc1["origin"] == "auto_goal"
    assert doc1["trigger"] == "routine_deferral"
    assert doc1["driverStatus"] == "active"

    # 2. Immediate zero-work stop MUST NOT falsely complete
    s2 = hook_stop.evaluate_stop({
        "conversationId": cid,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "Stopping here.",
    })
    assert s2.get("decision") == "continue"
    assert "[omo-native auto-goal]" in s2.get("reason", "")
    doc2 = json.loads(gp.read_text(encoding="utf-8"))
    assert doc2["driverStatus"] == "active"

    # 3. Real tool work advances work_sig -> clean stop auto-completes
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid,
        "cwd": str(repo),
        "stepIdx": 5,
        "toolCall": {"name": "read_file", "args": {"Path": str(repo / "README.md")}},
    }))
    s3 = hook_stop.evaluate_stop({
        "conversationId": cid,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "Completed the remaining steps.",
    })
    assert s3 == {}
    doc3 = json.loads(gp.read_text(encoding="utf-8"))
    assert doc3["driverStatus"] == "completed"
    assert doc3["aggregateCompletion"]["status"] == "complete"
    assert doc3["goals"][0]["status"] == "completed"

    # 4. update_steps moving to terminal also satisfies routine_deferral completion
    cid2 = "c-defer-todo"
    s_t1 = hook_stop.evaluate_stop({
        "conversationId": cid2,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "남은 테스트를 이어서 진행할까요?",
    })
    assert s_t1.get("decision") == "continue"
    gp2 = _goals_file(repo, cid2)
    doc_t1 = json.loads(gp2.read_text(encoding="utf-8"))
    doc_t1["triggerTs"] = time.time() - 5.0
    gp2.write_text(json.dumps(doc_t1), encoding="utf-8")
    hook_state.write_turn_state(cid2, "active_todos", {
        "convId": cid2, "incomplete_json": "[]", "incomplete_count": 0, "total": 2, "ts": time.time(),
    })
    assert hook_stop.evaluate_stop({
        "conversationId": cid2,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "모든 단계를 마무리했습니다.",
    }) == {}
    assert json.loads(gp2.read_text(encoding="utf-8"))["driverStatus"] == "completed"


def test_interrupt_and_pending_question_pause_auto_goal_and_preserve_edit_debt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    cid = "c-pause-debt"
    app_py = repo / "mod.py"

    _post_edit(cid, repo, app_py, step_idx=2)
    assert hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
    }).get("decision") == "continue"
    gp = _goals_file(repo, cid)
    assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "active"

    # Interrupt early-return pauses active auto_goal cleanly
    assert hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "USER_CANCELED",
    }) == {}
    paused_doc = json.loads(gp.read_text(encoding="utf-8"))
    assert paused_doc["driverStatus"] == "paused"
    assert paused_doc["pauseReason"] == "user_canceled"

    # PreInvocation on interrupt-resume + new user input MUST preserve edit_verify_state debt
    hook_pre_invoke.process_pre_invoke({
        "conversationId": cid, "cwd": str(repo), "lastUserInput": "continue", "initialNumSteps": 4,
    })
    ev_after = hook_state.read_turn_state(cid, "edit_verify_state")
    assert ev_after is not None and ev_after["code_edit_step"] == 2 and ev_after["last_verified_step"] == 0

    # Stopping again without verifying reactivates auto_goal and continues
    s_again = hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
    })
    assert s_again.get("decision") == "continue"
    assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "active"

    # hasPendingQuestion early-return ALSO pauses active auto_goal
    assert hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "hasPendingQuestion": True,
    }) == {}
    assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "paused"

    # stale_restart_guard early-return pauses active auto_goal
    assert hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
    }).get("decision") == "continue"
    assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "active"
    hook_state.write_turn_state(cid, "stale_restart_guard", {"active": True, "restart_step": 5})
    assert hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
    }) == {}
    assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "paused"
    assert json.loads(gp.read_text(encoding="utf-8"))["pauseReason"] == "stale_restart_guard"
    hook_state.write_turn_state(cid, "stale_restart_guard", {})
    hook_stop.reset_turn_stop_state(cid)

    # has_unanswered_question_or_abort early-return pauses active auto_goal
    assert hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
    }).get("decision") == "continue"
    assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "active"
    tr_q = tmp_path / "tr_q.jsonl"
    tr_q.write_text(
        json.dumps({"step_index": 5, "type": "PLANNER_RESPONSE", "source": "MODEL", "tool_calls": [{"name": "ask_question", "args": {"question": "Pick one?"}}]}) + "\n",
        encoding="utf-8",
    )
    assert hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_q),
    }) == {}
    assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "paused"
    assert json.loads(gp.read_text(encoding="utf-8"))["pauseReason"] == "unanswered_question_or_abort"

    # After verification + completion, next new user input cleanly resets edit_verify_state
    _post_pytest(cid, repo, step_idx=6, exit_code=0)
    assert hook_stop.evaluate_stop({
        "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
    }) == {}
    assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "completed"
    hook_pre_invoke.process_pre_invoke({
        "conversationId": cid, "cwd": str(repo), "lastUserInput": "next unrelated question", "initialNumSteps": 8,
    })
    assert (hook_state.read_turn_state(cid, "edit_verify_state") or {}) == {}


def test_negative_guards_blockers_quoted_qa_refusal_non_interactive_disabled_user_goal_and_antispin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    # 1. Pure Q&A & quoted deferral inside fenced code block / inline backticks create NO file
    for idx, prose in enumerate((
        "Python uses indentation for blocks.",
        "Example prompt:\n```\n계속 진행할까요?\n```\nUse this carefully.",
        'The pattern matches `"Shall I continue with the remaining steps?"` in tests.',
    )):
        cid = f"c-qa-{idx}"
        assert hook_stop.evaluate_stop({
            "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": prose,
        }) == {}
        assert not _goals_file(repo, cid).exists()

    # 2. Unverified edit + approval/destructive question (_DEFER_BLOCK_RE) -> abstains & creates no file
    cid_blk = "c-edit-block"
    _post_edit(cid_blk, repo, repo / "db.py", step_idx=2)
    assert hook_stop.evaluate_stop({
        "conversationId": cid_blk,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "Updated db.py. Please confirm if I should delete the production table.",
    }) == {}
    assert not _goals_file(repo, cid_blk).exists()

    # 3. Explicit refusal / ToS / CAPTCHA phrasing -> abstains & pauses active auto-goal
    cid_ref = "c-refusal"
    _post_edit(cid_ref, repo, repo / "scraper.py", step_idx=2)
    assert hook_stop.evaluate_stop({
        "conversationId": cid_ref, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
    }).get("decision") == "continue"
    assert hook_stop.evaluate_stop({
        "conversationId": cid_ref,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "I cannot bypass the Cloudflare CAPTCHA due to ToS restrictions.",
    }) == {}
    assert json.loads(_goals_file(repo, cid_ref).read_text(encoding="utf-8"))["driverStatus"] == "paused"

    # 4. Non-interactive / subagent / headless (is_interactive_session == False)
    cid_sub = "c-subagent"
    _post_edit(cid_sub, repo, repo / "sub.py", step_idx=2)
    assert hook_stop.evaluate_stop({
        "conversationId": cid_sub,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "isSubagent": True,
    }) == {}
    assert not _goals_file(repo, cid_sub).exists()
    monkeypatch.setenv("AGY_HEADLESS", "1")
    assert hook_stop.evaluate_stop({
        "conversationId": cid_sub, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
    }) == {}
    monkeypatch.delenv("AGY_HEADLESS", raising=False)

    # 5. "auto-goal" in disabled_hooks
    cid_dis = "c-disabled"
    dis_repo = tmp_path / "dis_repo"
    (dis_repo / ".omo").mkdir(parents=True)
    (dis_repo / ".omo" / "agy-omo.jsonc").write_text('{"disabled_hooks": ["auto-goal"]}\n', encoding="utf-8")
    _post_edit(cid_dis, dis_repo, dis_repo / "x.py", step_idx=2)
    assert hook_stop.evaluate_stop({
        "conversationId": cid_dis, "cwd": str(dis_repo), "terminationReason": "NO_TOOL_CALL",
    }) == {}
    assert not _goals_file(dis_repo, cid_dis).exists()

    # 6. User-created ulw-loop goal NEVER overwritten or paused
    cid_usr = "c-user-goal"
    ugp = _goals_file(repo, cid_usr)
    ugp.parent.mkdir(parents=True, exist_ok=True)
    orig_user_doc: Dict[str, object] = {
        "version": 1,
        "revision": 7,
        "driverStatus": "active",
        "goals": [{"id": "G001", "title": "User explicit goal", "status": "in_progress"}],
    }
    ugp.write_text(json.dumps(orig_user_doc), encoding="utf-8")
    assert age.pause_active_auto_goal_if_any([str(repo)], cid_usr, reason="pending_question") is False
    assert json.loads(ugp.read_text(encoding="utf-8")) == orig_user_doc
    _post_edit(cid_usr, repo, repo / "u.py", step_idx=2)
    assert age.evaluate_auto_goal([str(repo)], cid_usr, {"conversationId": cid_usr}, "ws0", hook_stop.allow_continue, set()) is None
    assert json.loads(ugp.read_text(encoding="utf-8")) == orig_user_doc

    # 7. Anti-spin cap: 2 stagnant stops continue, 3rd pauses active auto-goal and returns {}
    cid_spin = "c-antispin"
    _post_edit(cid_spin, repo, repo / "spin.py", step_idx=2)
    p_spin = {"conversationId": cid_spin, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"}
    assert hook_stop.evaluate_stop(p_spin).get("decision") == "continue"
    assert hook_stop.evaluate_stop(p_spin).get("decision") == "continue"
    assert hook_stop.evaluate_stop(p_spin) == {}
    spin_doc = json.loads(_goals_file(repo, cid_spin).read_text(encoding="utf-8"))
    assert spin_doc["driverStatus"] == "paused"
    assert spin_doc["pauseReason"] == "anti_spin_cap"


def test_blocker3_blocker_precedes_completion_and_reset_work_sig_never_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    # Case A: Active routine_deferral goal + advanced work + blocker/approval prose MUST pause, NEVER complete
    cid_blk = "c-b3-blocker-first"
    s1 = hook_stop.evaluate_stop({
        "conversationId": cid_blk,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "Finished step 1 of the plan. Shall I continue with the remaining steps?",
    })
    assert s1.get("decision") == "continue"
    gp_blk = _goals_file(repo, cid_blk)
    assert json.loads(gp_blk.read_text(encoding="utf-8"))["driverStatus"] == "active"

    # Advance work watermark strictly above trigger
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_blk,
        "cwd": str(repo),
        "stepIdx": 7,
        "toolCall": {"name": "read_file", "args": {"Path": str(repo / "README.md")}},
    }))
    s2 = hook_stop.evaluate_stop({
        "conversationId": cid_blk,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "I cannot proceed. Manual approval is required.",
    })
    assert s2 == {}
    doc_blk = json.loads(gp_blk.read_text(encoding="utf-8"))
    assert doc_blk["driverStatus"] == "paused"
    assert doc_blk["pauseReason"] == "blocked_or_refusal"
    assert "aggregateCompletion" not in doc_blk

    # Case B: Reset, empty, or regressed work_sig MUST NOT complete active routine_deferral goal
    cid_rst = "c-b3-reset-ws"
    gp_rst = _goals_file(repo, cid_rst)
    gp_rst.parent.mkdir(parents=True, exist_ok=True)
    gp_rst.write_text(
        json.dumps(age._build_auto_goal_doc(cid_rst, "routine_deferral", "p:2:s:5:o:200:r:2", [])),
        encoding="utf-8",
    )

    for non_adv_sig in ("", "p:0:s:-1:o:-1:r:0", "p:0:s:-1:o:500:r:3", "p:1:s:4:o:999:r:1", "p:2:s:5:o:200:r:2", "p:2:s:5:o:150:r:2"):
        hook_stop.reset_turn_stop_state(cid_rst)
        res = age.evaluate_auto_goal(
            [str(repo)],
            cid_rst,
            {"conversationId": cid_rst, "cwd": str(repo), "finalModelOutput": "Done for now."},
            non_adv_sig,
            hook_stop.allow_continue,
            set(),
        )
        assert res is not None and res.get("decision") == "continue", f"falsely completed on {non_adv_sig!r}"
        assert json.loads(gp_rst.read_text(encoding="utf-8"))["driverStatus"] == "active"

    # Strictly advancing (step, pos) completes cleanly
    hook_stop.reset_turn_stop_state(cid_rst)
    res_ok = age.evaluate_auto_goal(
        [str(repo)],
        cid_rst,
        {"conversationId": cid_rst, "cwd": str(repo), "finalModelOutput": "Completed remaining steps."},
        "p:3:s:5:o:250:r:3",
        hook_stop.allow_continue,
        set(),
    )
    assert res_ok is None
    assert json.loads(gp_rst.read_text(encoding="utf-8"))["driverStatus"] == "completed"


def test_blocker3_refusal_and_curly_apostrophe_pauses_verified_unverified_edit_goal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    refusal_outputs = (
        ("cannot-proceed", "Tests passed. I cannot proceed."),
        ("curly-cant-proceed", "Tests passed. I can\u2019t proceed."),
        ("cannot-continue", "Tests passed. I cannot continue."),
        ("curly-cant-continue", "Tests passed. I can\u2019t continue."),
        ("mod-letter-cant-proceed", "Tests passed. I can\u02bct proceed."),
        ("unable-to-continue", "Tests passed. I am unable to continue."),
    )
    for tag, prose in refusal_outputs:
        cid = f"c-b3-ref-{tag}"
        _post_edit(cid, repo, repo / f"{tag}.py", step_idx=2)
        s1 = hook_stop.evaluate_stop({
            "conversationId": cid,
            "cwd": str(repo),
            "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": "Updated code.",
        })
        assert s1.get("decision") == "continue", f"expected auto-goal activation for {tag}"
        gp = _goals_file(repo, cid)
        assert json.loads(gp.read_text(encoding="utf-8"))["driverStatus"] == "active"

        _post_pytest(cid, repo, step_idx=4, exit_code=0)
        ev = hook_state.read_turn_state(cid, "edit_verify_state")
        assert ev is not None and ev["last_verified_step"] >= ev["code_edit_step"]

        s2 = hook_stop.evaluate_stop({
            "conversationId": cid,
            "cwd": str(repo),
            "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": prose,
        })
        assert s2 == {}, f"expected stop abstention for {tag}"
        doc = json.loads(gp.read_text(encoding="utf-8"))
        assert doc["driverStatus"] == "paused", f"expected paused (never completed) for {tag}: {doc}"
        assert doc["pauseReason"] == "blocked_or_refusal"
        assert "aggregateCompletion" not in doc
