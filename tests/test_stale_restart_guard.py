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
    srg.activate_guard(conv_id, {"reason": "stale-server-restart", "restart_step": 6, "gap_sec": 86400})
    assert srg.detect_stale_server_restart(str(tp_resumed), fresh_session_start=True, now=now_dt.timestamp()) is None
    assert srg.is_guard_active(conv_id, str(tp_resumed), now=now_dt.timestamp()) is False
