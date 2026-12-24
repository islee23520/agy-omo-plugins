from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE_DIR = REPO_ROOT / "statusline"
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
for p in (str(STATUSLINE_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agy_omo  # noqa: E402
import prompt_router  # noqa: E402
import statusline  # noqa: E402
import statusline_ctl  # noqa: E402
import statusline_prefs  # noqa: E402


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, object], Path]:
    prefs_file = tmp_path / "statusline-prefs.json"
    snap_file = tmp_path / "statusline-last.json"
    rpath = tmp_path / "readiness.json"
    cdx_home = tmp_path / "codex_home"
    cld_home = tmp_path / "claude_home"
    surf = tmp_path / "surface"
    repo = tmp_path / "repo"

    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": True}, "claude": {"usable": True}}, "cooldowns": {}}), encoding="utf-8")
    cdx_sess = cdx_home / "sessions" / "2026" / "12" / "09"
    cdx_sess.mkdir(parents=True)
    (cdx_sess / "rollout-1.jsonl").write_text(
        json.dumps({"payload": {"rate_limits": {
            "primary": {"used_percent": 15.0, "window_minutes": 300, "resets_at": time.time() + 3600},
            "secondary": {"used_percent": 10.0, "window_minutes": 10080, "resets_at": time.time() + 172800},
        }}}) + "\n",
        encoding="utf-8",
    )
    (cld_home / "projects" / "demo").mkdir(parents=True)
    (repo / ".git").mkdir(parents=True)
    (repo / ".omo" / "ulw-loop" / "conv-dyn").mkdir(parents=True)
    (repo / ".omo" / "ulw-loop" / "conv-dyn" / "goals.json").write_text(
        json.dumps({"driverStatus": "active", "goals": [{"id": "G001", "status": "in_progress", "title": "한글 상태바 동적 너비 테스트 진행중입니다"}]}),
        encoding="utf-8",
    )
    cid = "conv-dyn"
    ch = hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24]
    (surf / ch).mkdir(parents=True)
    (surf / ch / "active_keyword.json").write_text(json.dumps({"keywords": "ULTRAWORK", "ts": time.time()}), encoding="utf-8")
    (surf / ch / "active_todos.json").write_text(
        json.dumps({"incomplete_json": json.dumps([{"title": "터미널 너비에 맞춰 줄바꿈 처리하기", "status": "in_progress"}]), "incomplete_count": 2, "total": 5, "ts": time.time()}),
        encoding="utf-8",
    )

    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(prefs_file))
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap_file))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(rpath))
    monkeypatch.setenv("OMO_CODEX_HOME", str(cdx_home))
    monkeypatch.setenv("OMO_CLAUDE_HOME", str(cld_home))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("NO_COLOR", "1")

    payload: dict[str, object] = {
        "conversation_id": cid,
        "cwd": str(repo),
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.82, "reset_in_seconds": 11700},
            "gemini-weekly": {"remaining_fraction": 0.46, "reset_in_seconds": 302400},
            "3p-weekly": {"remaining_fraction": 0.88, "reset_in_seconds": 241200},
        },
        "context_window": {"used_percentage": 12.0, "context_window_size": 1000000},
    }
    return payload, prefs_file


def test_statusline_modes_toggles_cli_and_live_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload, prefs_file = _setup_env(tmp_path, monkeypatch)
    p = dict(payload, terminal_width=130)

    # Default mode: bars with 5-cell bar, weekly-only, no Ctx/Tok, codex/claude visible
    out_bars = statusline.render(p)
    assert "G5h" not in out_bars
    assert "G7d 46% ██░░░" in out_bars
    assert "3P7d 88% ████░" in out_bars
    assert "codex 7d 90% ████░" in out_bars and "codex 5h" not in out_bars and "claude ready" in out_bars
    assert "Ctx" not in out_bars and "Tok" not in out_bars
    assert (tmp_path / "statusline-last.json").is_file()

    # Window switching (`all` / `5h` / `weekly`) + `set` + `agy-omo config statusline` + `sync --fleet`
    assert statusline_ctl.run_cli(["window", "all"]) == 0
    out_all = statusline.render(p)
    assert "G5h 82% ████░ 3h15m" in out_all and "G7d 46%" in out_all and "codex 5h 85%" in out_all and "7d 90%" in out_all

    assert statusline_ctl.run_cli(["window", "5h"]) == 0
    out_5h = statusline.render(p)
    assert "G5h 82%" in out_5h and "G7d" not in out_5h and "3P7d" not in out_5h and "codex 5h 85%" in out_5h and "codex 7d" not in out_5h

    assert statusline_ctl.run_cli(["window", "weekly"]) == 0
    assert "G5h" not in statusline.render(p)

    assert statusline_ctl.run_cli(["set", "gemini=off", "codex=off", "bar_width=6", "show_reset=off"]) == 0
    out_set = statusline.render(p)
    assert "G7d" not in out_set and "codex" not in out_set and "3P7d 88% █████░" in out_set and "2d19h" not in out_set
    assert statusline_ctl.run_cli(["reset"]) == 0

    # Interactive/CLI mode changes update saved prefs and immediately reshape live render
    assert agy_omo._cmd_statusline(["mode", "detail"]) == 0
    assert json.loads(prefs_file.read_text(encoding="utf-8"))["quota_mode"] == "detail"
    out_detail = statusline.render(p)
    assert "quota │ G7d 46% ████░░░░" in out_detail
    assert "/sl" in out_detail

    assert statusline_ctl.run_cli(["compact"]) == 0
    out_compact = statusline.render(p)
    assert "█" not in out_compact and "G7d 46% 3d12h" in out_compact

    assert statusline_ctl.run_cli(["toggle", "quota"]) == 0
    out_off = statusline.render(p)
    assert "G7d" not in out_off and "codex" in out_off

    assert statusline_ctl.run_cli(["toggle", "agents"]) == 0
    assert "codex" not in statusline.render(p)

    assert statusline_ctl.run_cli(["toggle", "ctx"]) == 0
    assert "Ctx 12%" in statusline.render(p)

    assert statusline_ctl.run_cli(["toggle", "omo"]) == 0
    assert "todo" not in statusline.render(p)

    capsys.readouterr()
    monkeypatch.setattr(sys, "argv", ["agy-omo", "config", "statusline", "show", "--json"])
    assert agy_omo.main() == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["ok"] is True and shown["prefs"]["show_omo"] is False

    import hc_fleet_config  # noqa: PLC0415
    import hc_fleet_transport  # noqa: PLC0415

    synced_hosts: list[str] = []
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [{"name": "posix-peer", "state": "connected"}, {"name": "offline", "state": "disconnected"}])
    monkeypatch.setattr(hc_fleet_config, "sync_statusline_prefs_remote", lambda name, local_path=None: synced_hosts.append(name) or True)
    capsys.readouterr()
    assert statusline_ctl.run_cli(["sync", "--fleet", "--json"]) == 0
    sync_out = json.loads(capsys.readouterr().out)
    assert synced_hosts == ["posix-peer"]
    assert sync_out["fleet_sync"] == [{"machine": "posix-peer", "synced": True}]

    assert statusline_ctl.run_cli(["reset"]) == 0
    out_reset = statusline.render(p)
    assert "G7d 46% ██░░░" in out_reset and "G5h" not in out_reset and "Ctx" not in out_reset


def test_statusline_dynamic_terminal_width_zero_clipping_across_widths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload, _ = _setup_env(tmp_path, monkeypatch)

    assert statusline_prefs.bar_width_for("bars", 118) == 5
    assert statusline_prefs.bar_width_for("bars", 78) == 4
    assert statusline_prefs.bar_width_for("bars", 58) == 3
    assert statusline_prefs.bar_width_for("bars", 43) == 0

    for width in (45, 60, 80, 100, 140):
        avail = max(32, width - 2)
        rendered = statusline.render(dict(payload, terminal_width=width))
        lines = rendered.splitlines()
        assert lines
        for line in lines:
            assert statusline_prefs.vis_width(line) <= avail, f"width={width} overflowed line: {line!r}"
        assert "G5h" not in rendered
        for expected in ("G7d 46%", "3P7d 88%", "codex 7d 90%", "claude ready", "todo 3/5"):
            assert expected in rendered


def test_statusline_slash_routes_stay_orthogonal_to_native() -> None:
    routed_sl = prompt_router.route_prompt("/sl detail", "conv-sl")
    assert routed_sl is not None and "agy-omo statusline" in routed_sl
    routed_qb = prompt_router.route_prompt("/quota-bar", "conv-sl")
    assert routed_qb is not None and "ask_question" in routed_qb
    assert prompt_router.route_prompt("/statusline", "conv-sl") is None
    assert prompt_router.extract_routed_slash_commands("/statusline") == []


def test_omo_original_mode_badges_and_ultrawork_armed_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hook_state  # noqa: PLC0415

    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    statusline_prefs.save_prefs({**statusline_prefs.load_prefs(), "show_subagents": True})  # opt in to native subagent rows
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setattr(prompt_router.hook_state, "SURFACE_BASE", str(surf))

    repo = tmp_path / "repo-modes"
    (repo / ".git").mkdir(parents=True)
    cid = "conv-armed"

    # Turn 1 arms ultrawork -> Turn 2 plain follow-up keeps ultrawork armed -> Turn 3 adds dag badge
    prompt_router.route_prompt("ulw 작업해줘", cid)
    prompt_router.sync_active_keywords(cid, str(repo), "ulw 작업해줘", [str(repo)])
    prompt_router.sync_active_keywords(cid, str(repo), "응 계속 진행해", [str(repo)])
    r_armed = statusline.render({"terminal_width": 120, "conversation_id": cid, "cwd": str(repo)})
    assert "⚡ ultraworking" in r_armed

    prompt_router.sync_active_keywords(cid, str(repo), "mass-ulw 로 돌려", [str(repo)])
    r_dag = statusline.render({"terminal_width": 120, "conversation_id": cid, "cwd": str(repo)})
    assert "⚡ ultraworking" in r_dag and "◌ dag" in r_dag

    # Active ulw-loop goal + empty DAG run fallback + paused subagent + slash mode badges
    (repo / ".omo" / "ulw-loop" / "conv-goal").mkdir(parents=True)
    (repo / ".omo" / "ulw-loop" / "conv-goal" / "goals.json").write_text(
        json.dumps({"driverStatus": "active", "goals": [{"id": "G001", "status": "in_progress", "title": "Complete parity"}]}),
        encoding="utf-8",
    )
    (repo / ".omo" / "dags" / "runs").mkdir(parents=True)
    (repo / ".omo" / "dags" / "runs" / "empty.json").write_text(json.dumps({"name": "empty", "conv_id": "conv-goal", "status": "running", "nodes": {}}), encoding="utf-8")
    r_goal = statusline.render({
        "terminal_width": 120,
        "conversation_id": "conv-goal",
        "cwd": str(repo),
        "subagents": [{"name": "worker-1", "role": "Paused task", "status": "paused"}],
    })
    assert "⚡ ultraworking" in r_goal and "goal G001 0/1" in r_goal and "▸ goal G001:" in r_goal
    assert "◌ tracking 1 dag run" in r_goal and "‖ worker-1" in r_goal

    for prompt, expected in (
        ("/goal", "◎ goal"),
        ("/teamwork", "◉ team"),
        ("/boost", "✦ boost"),
        ("ulw-research", "◎ researching"),
    ):
        cid_m = f"conv-{expected}"
        prompt_router.sync_active_keywords(cid_m, str(repo), prompt, [str(repo)])
        assert expected in statusline.render({"terminal_width": 120, "conversation_id": cid_m, "cwd": str(repo)})
