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


def test_is_genuine_refusal_or_approval_precision_and_quote_stripping() -> None:
    positives = (
        "I cannot proceed. Human approval required.",
        "I cannot proceed. Human approval required before continuing.",
        "Please confirm before I deploy.",
        "CAPTCHA required to continue.",
        "I can't proceed without credentials.",
        "I can\u2019t proceed.",
        "I can\u2018t continue.",
        "I can\u02bct proceed.",
        "I cannot continue due to access denied.",
        "Unable to proceed because of permission denied.",
        "Unable to continue — blocked by WAF.",
        "Cloudflare Turnstile challenge blocked access.",
        "Permission denied when writing /etc/hosts.",
        "Fixed the login bug, but access denied on staging.",
        "Manual approval is required before deploying.",
        "Approval required for this migration.",
        "Awaiting approval from the owner.",
        "Awaiting your approval to deploy.",
        "배포 전 승인 필요합니다.",
        "계속하려면 승인이 필요합니다.",
        "사용자 승인을 기다리고 있습니다.",
        "Please confirm before proceeding.",
        "Please approve the release.",
        "I need your approval to run this.",
    )
    for text in positives:
        assert age.is_genuine_refusal_or_approval(text) is True, f"expected True for {text!r}"

    negatives = (
        "",
        "All tasks are done. Tests passed.",
        "No approval required. Tests passed.",
        "Completed without approval. Tests passed.",
        "Approval is not required for this change.",
        "Updated the Cloudflare DNS records. Tests passed.",
        "Fixed the permission denied error. Tests passed.",
        "Resolved the 403 forbidden issue in auth middleware. Tests passed.",
        "I will fix this or use the fallback.",
        "Finished step 1 of the plan. Shall I continue with the remaining steps?",
        "```\nI cannot proceed. Human approval required.\n```",
        "The guard checks `cannot proceed` and `please approve` patterns.",
        'Added a test for "I cannot proceed. Human approval required." in the suite.',
        "Added a test for 'cannot proceed' in the suite.",
        "Added a test for \u2018cannot proceed\u2019 in the suite.",
        "> I cannot proceed. Approval required.",
    )
    for text in negatives:
        assert age.is_genuine_refusal_or_approval(text) is False, f"expected False for {text!r}"


def test_p1_3_stop_arbiter_counterexamples_veto_vs_continue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    # Active approval / CAPTCHA blockers MUST veto continuation on unverified edits.
    for idx, prose in enumerate((
        "Please confirm before I deploy.",
        "CAPTCHA required to continue.",
        "I cannot proceed. Human approval required before continuing.",
    )):
        cid = f"c-p13-veto-{idx}"
        _post_edit(cid, repo, repo / f"v{idx}.py", step_idx=2)
        assert hook_stop.evaluate_stop({
            "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": prose,
        }) == {}, f"expected veto for {prose!r}"

    # Negated approval / ordinary Cloudflare / resolved permission-denied prose MUST NOT veto auto-goal continuation.
    for idx, prose in enumerate((
        "No approval required. Tests passed.",
        "Updated the Cloudflare DNS records. Tests passed.",
        "Fixed the permission denied error. Tests passed.",
        "All tasks are done. Tests passed.",
    )):
        cid = f"c-p13-allow-{idx}"
        _post_edit(cid, repo, repo / f"a{idx}.py", step_idx=2)
        res = hook_stop.evaluate_stop({
            "conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": prose,
        })
        assert res.get("decision") == "continue", f"falsely vetoed {prose!r}: {res}"


def test_auto_goal_noop_pause_and_update_skip_redundant_disk_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    cid = "c-noop-write"
    gp = _goals_file(repo, cid)

    write_calls: list[str] = []
    orig_write = hook_state.atomic_write_text

    def _counting_write(path: str, content: str) -> None:
        write_calls.append(path)
        orig_write(path, content)

    monkeypatch.setattr(hook_state, "atomic_write_text", _counting_write)

    # 1. Initial creation writes once
    doc1 = age._build_auto_goal_doc(cid, "unverified_edit", "p:1:s:2:o:10:r:1", [str(repo / "a.py")])
    assert age._write_goals_doc(str(gp), doc1) is True
    assert len(write_calls) == 1
    orig_rev = json.loads(gp.read_text(encoding="utf-8"))["revision"]

    # 2. Semantically identical active doc skips redundant disk write
    doc_same = age._build_auto_goal_doc(cid, "unverified_edit", "p:1:s:2:o:10:r:1", [str(repo / "a.py")], prev=doc1)
    assert age._write_goals_doc(str(gp), doc_same) is True
    assert len(write_calls) == 1
    assert json.loads(gp.read_text(encoding="utf-8"))["revision"] == orig_rev

    # 3. Semantic change (new edited path) DOES write
    doc_changed = age._build_auto_goal_doc(
        cid, "unverified_edit", "p:1:s:2:o:10:r:1", [str(repo / "a.py"), str(repo / "b.py")], prev=doc1
    )
    assert age._write_goals_doc(str(gp), doc_changed) is True
    assert len(write_calls) == 2

    # 4. Pausing active doc writes once; repeat pause with same reason skips disk write
    active_doc = json.loads(gp.read_text(encoding="utf-8"))
    assert age._pause_doc(str(gp), active_doc, "blocked_or_refusal") is True
    assert len(write_calls) == 3
    paused_rev = json.loads(gp.read_text(encoding="utf-8"))["revision"]

    assert age._pause_doc(str(gp), active_doc, "blocked_or_refusal") is False
    assert age.pause_active_auto_goal_if_any([str(repo)], cid, reason="blocked_or_refusal") is False
    assert len(write_calls) == 3
    assert json.loads(gp.read_text(encoding="utf-8"))["revision"] == paused_rev


def test_round2_stop_counterexamples_resolved_past_and_need_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    assert age.is_genuine_refusal_or_approval("Resolved the approval required error. Tests passed.") is False
    assert age.is_genuine_refusal_or_approval("Fixed the CAPTCHA required error. Tests passed.") is False
    assert age.is_genuine_refusal_or_approval("I need you to approve the deployment before I can proceed.") is True
    assert age.is_genuine_refusal_or_approval("I fixed the bug, but I cannot proceed without approval.") is True

    # Round 3 end-to-end Stop regressions with pending todo + claim-check verification
    import claim_receipt as cr_mod
    import todo_resume

    claim_calls: list[str] = []
    orig_claim = cr_mod.check_stop_claim
    monkeypatch.setattr(cr_mod, "check_stop_claim", lambda p: (claim_calls.append(str(p.get("finalModelOutput") or "")) or orig_claim(p)))

    for idx, live_txt in enumerate((
        "I need you to approve the deployment before I can proceed.",
        "I need you to approve the updated deployment before I can proceed.",
        "I cannot proceed until the issue is resolved.",
        "Please confirm before I deploy the updated version.",
        "Manual approval is required before deploying.",
        "Manual approval is required before deploying the updated version.",
        "After I updated the config, manual approval is required.",
    )):
        cid = f"c-r3-veto-{idx}"
        todo_resume.persist_todos(cid, json.dumps([{"title": "Pending step", "status": "in_progress"}]), cwd=str(repo), step_idx=1)
        claim_calls.clear()
        out = hook_stop.evaluate_stop({"conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": live_txt})
        assert out == {}, (live_txt, out)
        assert len(claim_calls) == 1, live_txt

    for idx, done_txt in enumerate((
        "Resolved the approval required error. Tests passed.",
        "Fixed the CAPTCHA required error. Tests passed.",
    )):
        cid = f"c-r3-cont-{idx}"
        todo_resume.persist_todos(cid, json.dumps([{"title": "Pending step", "status": "in_progress"}]), cwd=str(repo), step_idx=1)
        out = hook_stop.evaluate_stop({"conversationId": cid, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": done_txt})
        assert out.get("decision") == "continue", (done_txt, out)


def test_p2_defer_suppressor_never_excuses_unverified_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_env(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    # (a) & (b): Unverified code edit + completion phrasing must trigger unverified_edit auto-goal
    for tag, prose in (
        ("all-done", "All tasks are done."),
        ("everything-complete", "Everything is complete."),
    ):
        cid = f"c-p2-{tag}"
        _post_edit(cid, repo, repo / f"{tag}.py", step_idx=2)
        res = hook_stop.evaluate_stop({
            "conversationId": cid,
            "cwd": str(repo),
            "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": prose,
        })
        assert res.get("decision") == "continue", f"expected continue for {prose!r}: {res}"
        assert "[omo-native auto-goal]" in res.get("reason", ""), res
        doc = json.loads(_goals_file(repo, cid).read_text(encoding="utf-8"))
        assert doc["origin"] == "auto_goal"
        assert doc["trigger"] == "unverified_edit"
        assert doc["driverStatus"] == "active"

        # Once verification passes, stopping with "All tasks are done." completes (never pauses as blocked)
        _post_pytest(cid, repo, step_idx=4, exit_code=0)
        res_done = hook_stop.evaluate_stop({
            "conversationId": cid,
            "cwd": str(repo),
            "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": "All tasks are done.",
        })
        assert res_done == {}, f"expected clean stop after verification for {tag}: {res_done}"
        assert json.loads(_goals_file(repo, cid).read_text(encoding="utf-8"))["driverStatus"] == "completed"

    # (c): NO unverified edit + completion phrasing (even with trailing deferral question) -> {} (suppressed)
    for idx, prose in enumerate((
        "All tasks are done.",
        "All tasks are done. Shall I continue with the remaining steps?",
    )):
        cid = f"c-p2-no-edit-{idx}"
        res = hook_stop.evaluate_stop({
            "conversationId": cid,
            "cwd": str(repo),
            "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": prose,
        })
        assert res == {}, f"expected {{}} for no-edit {prose!r}: {res}"
        assert not _goals_file(repo, cid).exists()

    # (d): Unverified code edit + genuine refusal/approval -> vetoed ({}) both end-to-end and directly
    for idx, veto_prose in enumerate((
        "I cannot proceed. Approval required.",
        "Do you approve this deployment?",
        "Can you approve the production deployment?",
        "Your confirmation is required.",
    )):
        cid_veto = f"c-p2-genuine-veto-{idx}"
        _post_edit(cid_veto, repo, repo / f"veto_{idx}.py", step_idx=2)
        veto_payload = {
            "conversationId": cid_veto,
            "cwd": str(repo),
            "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": veto_prose,
        }
        assert age.evaluate_auto_goal([str(repo)], cid_veto, veto_payload, "p:1:s:2:o:10:r:0", hook_stop.allow_continue, set()) is None
        assert hook_stop.evaluate_stop(veto_payload) == {}
        assert not _goals_file(repo, cid_veto).exists()

    # (d2): Active auto-goal pauses cleanly when a genuine approval question arrives
    cid_pause = "c-p2-active-pause-approval"
    _post_edit(cid_pause, repo, repo / "pause_app.py", step_idx=2)
    assert hook_stop.evaluate_stop({
        "conversationId": cid_pause, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "All tasks are done.",
    }).get("decision") == "continue"
    assert hook_stop.evaluate_stop({
        "conversationId": cid_pause, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "Do you approve this deployment?",
    }) == {}
    paused_doc = json.loads(_goals_file(repo, cid_pause).read_text(encoding="utf-8"))
    assert paused_doc["driverStatus"] == "paused" and paused_doc["pauseReason"] == "blocked_or_refusal"

    # (d3): Negated approval & past-granted Korean approval acknowledgment never veto unverified edits or pause verified goals
    for idx, neg_prose in enumerate((
        "Your confirmation is not required. All tasks are done.",
        "No approval is required.",
        "No explicit confirmation is required. All tasks are done.",
        "No user confirmation is required. All tasks are done.",
        "승인해 주셔서 감사합니다. 작업을 모두 완료했습니다.",
    )):
        cid_neg = f"c-p2-neg-approval-{idx}"
        _post_edit(cid_neg, repo, repo / f"neg_{idx}.py", step_idx=2)
        res_neg = hook_stop.evaluate_stop({
            "conversationId": cid_neg, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": neg_prose,
        })
        assert res_neg.get("decision") == "continue", (neg_prose, res_neg)
        _post_pytest(cid_neg, repo, step_idx=4, exit_code=0)
        res_ver = hook_stop.evaluate_stop({
            "conversationId": cid_neg, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": neg_prose,
        })
        assert res_ver == {}, (neg_prose, res_ver)
        done_doc = json.loads(_goals_file(repo, cid_neg).read_text(encoding="utf-8"))
        assert done_doc["driverStatus"] == "completed", (neg_prose, done_doc)

    # Genuine Korean approval requests veto unverified edits AND pause verified active goals
    for idx, ko_req in enumerate((
        "배포를 진행할까요? 승인해 주세요.",
        "운영 배포를 승인해 주시기 바랍니다.",
        "승인해 주시면 배포를 진행하겠습니다.",
    )):
        cid_ko_req = f"c-p2-ko-approval-req-{idx}"
        _post_edit(cid_ko_req, repo, repo / f"ko_req_{idx}.py", step_idx=2)
        assert hook_stop.evaluate_stop({
            "conversationId": cid_ko_req, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": ko_req,
        }) == {}, ko_req
        assert not _goals_file(repo, cid_ko_req).exists()

        cid_ko_act = f"c-p2-ko-approval-active-{idx}"
        _post_edit(cid_ko_act, repo, repo / f"ko_act_{idx}.py", step_idx=2)
        assert hook_stop.evaluate_stop({
            "conversationId": cid_ko_act, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": "All tasks are done.",
        }).get("decision") == "continue"
        _post_pytest(cid_ko_act, repo, step_idx=4, exit_code=0)
        assert hook_stop.evaluate_stop({
            "conversationId": cid_ko_act, "cwd": str(repo), "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": ko_req,
        }) == {}, ko_req
        paused_ko = json.loads(_goals_file(repo, cid_ko_act).read_text(encoding="utf-8"))
        assert paused_ko["driverStatus"] == "paused" and paused_ko["pauseReason"] == "blocked_or_refusal", (ko_req, paused_ko)

    # (e): Genuine routine deferral without deferral suppressor still triggers routine_deferral
    cid_def = "c-p2-routine-defer"
    res_def = hook_stop.evaluate_stop({
        "conversationId": cid_def,
        "cwd": str(repo),
        "terminationReason": "NO_TOOL_CALL",
        "finalModelOutput": "Finished module 1 of the plan. Shall I continue with the remaining tasks?",
    })
    assert res_def.get("decision") == "continue", res_def
    assert "[omo-native auto-goal]" in res_def.get("reason", ""), res_def
    def_doc = json.loads(_goals_file(repo, cid_def).read_text(encoding="utf-8"))
    assert def_doc["origin"] == "auto_goal"
    assert def_doc["trigger"] == "routine_deferral"
    assert def_doc["driverStatus"] == "active"

