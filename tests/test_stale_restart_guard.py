from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hook_pre_invoke  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import omo_state_resume as resume  # noqa: E402
import stale_restart_guard as srg  # noqa: E402
import todo_resume  # noqa: E402


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_stale_server_restart_blocks_pre_invoke_todo_resume_and_stop_continuation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surf"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surf"))
    now_dt = datetime(2026, 12, 27, 5, 16, 2, tzinfo=timezone.utc)
    old_dt = now_dt - timedelta(days=2)
    tp = tmp_path / "transcript.jsonl"
    conv_id = "zombie-conv-1"
    _write_jsonl(
        tp,
        [
            {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(old_dt), "content": "/plan Blind review"},
            {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _iso(old_dt + timedelta(seconds=30)), "model": "gemini-4-carbon-high"},
            {"step_index": 18, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt - timedelta(seconds=12)), "content": "SessionStart hook: ..."},
            {
                "step_index": 20,
                "source": "SYSTEM",
                "type": "SYSTEM_MESSAGE",
                "created_at": _iso(now_dt),
                "content": "[Notice] All your background tasks have been stopped due to server restart. Please resume your work.",
            },
        ],
    )
    todo_resume.persist_todos(
        conv_id,
        json.dumps([{"title": "Audit old commit", "status": "in_progress"}]),
        cwd=str(tmp_path),
        step_idx=5,
        transcript_path=str(tp),
    )

    hit = srg.detect_stale_server_restart(str(tp), now=now_dt.timestamp())
    assert hit is not None
    assert hit["reason"] == "stale-server-restart"
    assert int(hit["gap_sec"]) >= 48 * 3600 - 120

    out = hook_pre_invoke.process_pre_invoke(
        {
            "conversationId": conv_id,
            "cwd": str(tmp_path),
            "lastUserInput": "/plan Blind review",
            "initialNumSteps": 20,
            "transcriptPath": str(tp),
        }
    )
    steps = out.get("injectSteps") or []
    assert len(steps) == 1
    msg = steps[0]["systemMessage"]["systemMessage"]
    assert "[omo-native stale-restart-guard]" in msg
    assert "[omo-native todo-resume]" not in msg
    assert "Resume and complete these remaining steps automatically" not in msg

    stop_out = hook_stop.evaluate_stop(
        {
            "conversationId": conv_id,
            "cwd": str(tmp_path),
            "transcriptPath": str(tp),
            "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": "Stale session paused until explicitly resumed.",
        }
    )
    assert stop_out == {}


def test_turn1_fresh_session_start_catches_stale_wakeup_before_notice_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surf"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surf"))
    now_dt = datetime.now(timezone.utc)
    old_dt = now_dt - timedelta(hours=3)
    tp = tmp_path / "transcript.jsonl"
    conv_id = "zombie-turn1"
    _write_jsonl(
        tp,
        [
            {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(old_dt), "content": "/plan Old review"},
            {"step_index": 17, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _iso(old_dt + timedelta(minutes=1)), "model": "gemini-4-carbon-high"},
            {"step_index": 18, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt - timedelta(seconds=5)), "content": "SessionStart hook: ..."},
        ],
    )
    sp = resume.hook_state_path(conv_id)
    resume.save_hook_state(sp, {"sessionStartInjected": True, "freshSessionStartTs": int(time.time()), "lastParentPid": os.getppid()})

    out = hook_pre_invoke.process_pre_invoke(
        {
            "conversationId": conv_id,
            "cwd": str(tmp_path),
            "lastUserInput": "/plan Old review",
            "initialNumSteps": 18,
            "transcriptPath": str(tp),
        }
    )
    msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native stale-restart-guard]" in msg


def test_fresh_live_restart_and_live_wait_and_explicit_user_resume_never_false_trigger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surf"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surf"))
    now_dt = datetime(2026, 12, 27, 6, 0, 0, tzinfo=timezone.utc)

    tp_recent = tmp_path / "recent.jsonl"
    _write_jsonl(
        tp_recent,
        [
            {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(now_dt - timedelta(minutes=5)), "content": "Build feature"},
            {"step_index": 10, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _iso(now_dt - timedelta(minutes=2))},
            {"step_index": 11, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt), "content": "[Notice] All your background tasks have been stopped due to server restart."},
        ],
    )
    assert srg.detect_stale_server_restart(str(tp_recent), now=now_dt.timestamp()) is None

    tp_wait = tmp_path / "wait.jsonl"
    _write_jsonl(
        tp_wait,
        [
            {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(now_dt - timedelta(minutes=50)), "content": "Run swarm"},
            {"step_index": 10, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _iso(now_dt - timedelta(minutes=45))},
            {"step_index": 11, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt), "content": "[Message] Swarm worker finished."},
        ],
    )
    assert srg.detect_stale_server_restart(str(tp_wait), fresh_session_start=False, now=now_dt.timestamp()) is None

    conv_id = "resumed-by-user"
    tp_resumed = tmp_path / "resumed.jsonl"
    _write_jsonl(
        tp_resumed,
        [
            {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(now_dt - timedelta(days=1)), "content": "Old task"},
            {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _iso(now_dt - timedelta(days=1))},
            {"step_index": 6, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt - timedelta(minutes=1)), "content": "[Notice] All your background tasks have been stopped due to server restart."},
            {"step_index": 7, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(now_dt), "content": "이어서 작업해"},
        ],
    )
    srg.activate_guard(conv_id, {"reason": "stale-server-restart", "prior_step": 5, "restart_step": 6, "prior_ts": (now_dt - timedelta(days=1)).timestamp(), "gap_sec": 86400})
    assert srg.detect_stale_server_restart(str(tp_resumed), fresh_session_start=True, now=now_dt.timestamp()) is None
    assert srg.is_guard_active(conv_id, str(tp_resumed), now=now_dt.timestamp()) is False


def test_manual_resume_after_fresh_session_start_is_never_blocked_and_consecutive_restarts_plus_stop_drivers_stay_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surf"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surf"))
    now_dt = datetime.now(timezone.utc)
    old_dt = now_dt - timedelta(days=2)

    conv_manual = "manual-resume-old"
    tp_manual = tmp_path / "manual.jsonl"
    _write_jsonl(
        tp_manual,
        [
            {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(old_dt), "content": "/plan Old task"},
            {"step_index": 17, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _iso(old_dt + timedelta(minutes=1))},
            {"step_index": 18, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(now_dt), "content": "이어서 작업해"},
        ],
    )
    sp_m = resume.hook_state_path(conv_manual)
    resume.save_hook_state(sp_m, {"sessionStartInjected": True, "freshSessionStartTs": int(time.time()), "lastParentPid": os.getppid()})
    out_m = hook_pre_invoke.process_pre_invoke(
        {
            "conversationId": conv_manual,
            "cwd": str(tmp_path),
            "lastUserInput": "이어서 작업해",
            "initialNumSteps": 18,
            "transcriptPath": str(tp_manual),
        }
    )
    joined_m = "\n".join(s["systemMessage"]["systemMessage"] for s in (out_m.get("injectSteps") or []))
    assert "[omo-native stale-restart-guard]" not in joined_m
    assert srg.is_guard_active(conv_manual, str(tp_manual)) is False

    conv_z = "zombie-consecutive-and-stop"
    tp_z = tmp_path / "zombie_consec.jsonl"
    _write_jsonl(
        tp_z,
        [
            {"step_index": 1, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(old_dt), "content": "/plan Blind audit"},
            {"step_index": 17, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _iso(old_dt + timedelta(minutes=1)), "model": "gemini-4-carbon-high"},
            {"step_index": 18, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt - timedelta(seconds=60)), "content": "SessionStart hook: ..."},
            {"step_index": 19, "source": "SYSTEM_SDK", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt - timedelta(seconds=55)), "content": "PreInvocation hook: ..."},
            {"step_index": 20, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt - timedelta(seconds=54)), "content": "[Notice] All your background tasks have been stopped due to server restart."},
            {"step_index": 21, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": _iso(now_dt - timedelta(seconds=50)), "content": "Paused."},
            {"step_index": 22, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "created_at": _iso(now_dt - timedelta(seconds=5)), "content": "[Notice] All your background tasks have been stopped due to server restart."},
        ],
    )
    hit1 = srg.detect_stale_server_restart(str(tp_z), now=(now_dt - timedelta(seconds=53)).timestamp())
    assert hit1 is None or hit1["gap_sec"] >= 1800
    srg.activate_guard(conv_z, {"reason": "stale-server-restart", "prior_step": 17, "restart_step": 20, "prior_ts": (old_dt + timedelta(minutes=1)).timestamp(), "gap_sec": 172800})
    assert srg.is_guard_active(conv_z, str(tp_z)) is True

    todo_resume.persist_todos(conv_z, json.dumps([{"title": "Old unfinished audit", "status": "in_progress"}]), cwd=str(tmp_path), step_idx=17, transcript_path=str(tp_z))
    hook_state.write_turn_state(conv_z, "ultrawork_armed", {"armed": True, "ts": time.time()})
    (tmp_path / ".omo" / "plans").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".omo" / "plans" / "p.md").write_text("- [ ] Unchecked item\n", encoding="utf-8")
    (tmp_path / ".omo" / "boulder.json").write_text(
        json.dumps({"active_plan": ".omo/plans/p.md", "plan_name": "p", "status": "active", "session_ids": [conv_z]}),
        encoding="utf-8",
    )
    (tmp_path / ".omo" / "ulw-loop" / conv_z).mkdir(parents=True, exist_ok=True)
    (tmp_path / ".omo" / "ulw-loop" / conv_z / "goals.json").write_text(
        json.dumps({"driverStatus": "active", "revision": 1, "goals": [{"id": "G001", "status": "in_progress", "title": "Old goal"}]}),
        encoding="utf-8",
    )

    out_z2 = hook_pre_invoke.process_pre_invoke(
        {
            "conversationId": conv_z,
            "cwd": str(tmp_path),
            "lastUserInput": "/plan Blind audit",
            "initialNumSteps": 22,
            "transcriptPath": str(tp_z),
        }
    )
    msg_z2 = out_z2["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native stale-restart-guard]" in msg_z2
    assert "[omo-native todo-resume]" not in msg_z2

    stop_z = hook_stop.evaluate_stop(
        {
            "conversationId": conv_z,
            "cwd": str(tmp_path),
            "transcriptPath": str(tp_z),
            "terminationReason": "NO_TOOL_CALL",
            "finalModelOutput": "All tests passed! Paused.",
        }
    )
    assert stop_z == {}

    with open(tp_z, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 23, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": _iso(now_dt), "content": "이제 다시 이어서 진행해"}) + "\n")
    assert srg.is_guard_active(conv_z, str(tp_z)) is False
    out_rel = hook_pre_invoke.process_pre_invoke(
        {
            "conversationId": conv_z,
            "cwd": str(tmp_path),
            "lastUserInput": "이제 다시 이어서 진행해",
            "initialNumSteps": 23,
            "transcriptPath": str(tp_z),
        }
    )
    joined_rel = "\n".join(s["systemMessage"]["systemMessage"] for s in (out_rel.get("injectSteps") or []))
    assert "[omo-native stale-restart-guard]" not in joined_rel

