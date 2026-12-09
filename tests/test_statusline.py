from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE_DIR = REPO_ROOT / "statusline"
if str(STATUSLINE_DIR) not in sys.path:
    sys.path.insert(0, str(STATUSLINE_DIR))

import statusline  # noqa: E402
import statusline_prefs  # noqa: E402


def test_render_full_payload_hides_ctx_tok_by_default_and_shows_when_toggled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    payload = {
        "terminal_width": 120,
        "context_window": {
            "total_input_tokens": 25000,
            "total_output_tokens": 5000,
            "context_window_size": 200000,
            "used_percentage": 15.0,
            "current_usage": {"cache_read_input_tokens": 12000},
        },
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.88, "reset_in_seconds": 7500},
            "gemini-weekly": {"remaining_fraction": 0.45, "reset_in_seconds": 172800},
            "3p-5h": {"remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z"},
            "custom": {"remaining_amount": 42},
        },
        "cost": {"total_usd": 1.25, "subagent_usd": 0.4},
    }
    out = statusline.render(payload)
    assert "Ctx" not in out
    assert "Tok" not in out
    assert "G5h" not in out
    assert "G7d" in out and "45%" in out and "█" in out and "2d0h" in out
    assert "3P5h" not in out
    assert "custom 42" in out
    assert "$1.25" in out
    assert "sub $0.40" in out

    statusline_prefs.save_prefs({"quota_mode": "bars", "quota_window": "all", "show_ctx": True, "show_tok": True})
    with_ctx = statusline.render(payload)
    assert "G5h" in with_ctx and "88%" in with_ctx and "2h5m" in with_ctx
    assert "G7d" in with_ctx and "3P5h" not in with_ctx
    assert "Ctx" in with_ctx and "15%" in with_ctx and "30k/200k" in with_ctx
    assert "Tok" in with_ctx and "25k↑/5k↓" in with_ctx and "12k⚡" in with_ctx

    statusline_prefs.save_prefs({"quota_mode": "bars", "quota_window": "5h"})
    only_5h = statusline.render(payload)
    assert "G5h" in only_5h and "G7d" not in only_5h


def test_render_narrow_and_missing_window_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    statusline_prefs.save_prefs({"quota_mode": "bars", "show_ctx": True, "show_tok": True})
    narrow = {
        "terminal_width": 80,
        "context_window": {"total_input_tokens": 4000, "total_output_tokens": 1000, "context_window_size": 0},
    }
    out = statusline.render(narrow)
    assert "Ctx" in out
    assert "--" in out
    assert "Tok" not in out


def test_statusline_cli_utf8_and_graceful_invalid_stdin(tmp_path: Path) -> None:
    sample = {
        "terminal_width": 120,
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.88, "reset_in_seconds": 7500},
            "gemini-weekly": {"remaining_fraction": 0.45, "reset_in_seconds": 172800},
        },
        "cost": {"total_usd": 0.05},
    }
    env = {**dict(__import__("os").environ), "OMO_STATUSLINE_PREFS_PATH": str(tmp_path / "prefs.json"), "OMO_AGENT_READINESS_PATH": str(tmp_path / "no-readiness.json")}
    res_ok = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(STATUSLINE_DIR / "statusline.py")],
        input=json.dumps(sample),
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res_ok.returncode == 0
    assert "│" in res_ok.stdout
    assert "G5h" not in res_ok.stdout
    assert "G7d" in res_ok.stdout and "█" in res_ok.stdout and "45%" in res_ok.stdout
    assert "$0.05" in res_ok.stdout
    assert "Ctx" not in res_ok.stdout

    res_bad = subprocess.run(
        [sys.executable, "-I", str(STATUSLINE_DIR / "statusline.py")],
        input="{not-json",
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res_bad.returncode == 0
    assert res_bad.stdout == ""


def test_rainbow_keyword_gradient_and_active_keyword_statusline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    styled = statusline.rainbow_text("ULTRAWORK")
    assert "\u001b[1;38;2;" in styled
    assert re.sub(r"\x1b\[[0-9;]*m", "", styled) == "ULTRAWORK"

    monkeypatch.setenv("NO_COLOR", "1")
    assert statusline.rainbow_text("ULTRAWORK") == "ULTRAWORK"
    monkeypatch.delenv("NO_COLOR", raising=False)

    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    cid = "conv-rainbow-1"
    ch = hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24]
    kw_file = surf / ch / "active_keyword.json"
    kw_file.parent.mkdir(parents=True)
    kw_file.write_text(json.dumps({"keywords": "ULTRAWORK,ULW-PLAN", "ts": time.time()}), encoding="utf-8")

    payload = {
        "terminal_width": 120,
        "conversation_id": cid,
        "context_window": {"total_input_tokens": 1000, "total_output_tokens": 200, "context_window_size": 100000},
    }
    rendered = statusline.render(payload)
    plain = re.sub(r"\x1b\[[0-9;]*m", "", rendered)
    assert "⚡ ultraworking" in plain and "◇ planning" in plain

    # Stale keyword (>30 min) is ignored; fresh cwd fallback works when conversation_id omitted
    kw_file.write_text(json.dumps({"keywords": "ULTRAWORK", "ts": time.time() - 3600}), encoding="utf-8")
    work = tmp_path / "proj"
    work.mkdir()
    cwd_hash = hashlib.sha256(str(work.resolve()).encode("utf-8")).hexdigest()[:12]
    cwd_file = surf / "_cwd_keywords" / f"{cwd_hash}.json"
    cwd_file.parent.mkdir(parents=True)
    cwd_file.write_text(json.dumps({"keywords": "HYPERPLAN", "ts": time.time()}), encoding="utf-8")

    rendered_cwd = statusline.render({"terminal_width": 120, "cwd": str(work), "context_window": {}})
    assert "◈ hyperplan" in re.sub(r"\x1b\[[0-9;]*m", "", rendered_cwd)


def test_pi_style_multiline_statusline_omo_indicators_and_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = tmp_path / "surface"
    surf.mkdir()
    mem_home = tmp_path / "mem"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(mem_home))
    monkeypatch.setenv("NO_COLOR", "1")

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    omo = repo / ".omo"
    (omo / "plans").mkdir(parents=True)
    (omo / "plans" / "work.md").write_text("- [x] Done\n- [ ] Pending A\n- [ ] Pending B\n", encoding="utf-8")
    (omo / "boulder.json").write_text(
        json.dumps({"active_plan": ".omo/plans/work.md", "plan_name": "seoul-charakuru-high-priority", "session_ids": ["agy:conv-pi"], "status": "active"}),
        encoding="utf-8",
    )
    (omo / "ulw-loop" / "conv-pi").mkdir(parents=True)
    (omo / "ulw-loop" / "conv-pi" / "goals.json").write_text(
        json.dumps({"driverStatus": "active", "goals": [{"id": "G001", "status": "in_progress", "title": "Ship OMO UI"}, {"id": "G002", "status": "pending", "title": "Deploy"}]}),
        encoding="utf-8",
    )
    (omo / "dags" / "runs").mkdir(parents=True)
    (omo / "dags" / "runs" / "build.json").write_text(
        json.dumps({
            "key": "build",
            "name": "build",
            "nodes": {
                "n1": {"status": "completed", "route": "explore", "wave": 1, "started_at": "2026-12-09T09:00:00Z", "completed_at": "2026-12-09T09:00:12Z"},
                "n2": {"status": "running", "route": "deep-worker", "wave": 2, "started_at": "2026-12-09T09:00:13Z"},
                "n3": {"status": "pending", "route": "qa-executor", "wave": 2},
            },
        }),
        encoding="utf-8",
    )

    cid = "conv-pi"
    ck = hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24]
    (surf / ck).mkdir()
    (surf / ck / "active_keyword.json").write_text(json.dumps({"keywords": "ULTRAWORK", "ts": time.time()}), encoding="utf-8")
    (surf / ck / "active_todos.json").write_text(
        json.dumps({"incomplete_json": json.dumps([{"title": "Implement renderer", "status": "in_progress"}]), "incomplete_count": 1, "total": 2, "ts": time.time()}),
        encoding="utf-8",
    )
    (surf / ck / "resume_state.json").write_text(json.dumps({"memStepsSinceReflection": 4}), encoding="utf-8")
    (surf / "_hc_lanes.json").write_text(
        json.dumps({"lanes": {
            "t1": {"lane_id": "t1", "template": "codex-sol", "machine": "local", "status": "running", "started_at": time.time() - 12, "ts": time.time()},
            "t2": {"lane_id": "t2", "template": "claude-worker", "machine": "local", "status": "running", "started_at": time.time() - 5, "ts": time.time()},
        }}),
        encoding="utf-8",
    )
    (surf / "_active_workflows.json").write_text(
        json.dumps({"workflows": {cid: {"conv_id": cid, "name": "Nightly Audit", "phases": ["Discover", "Verify"], "status": "running", "started_at": time.time() - 4, "ts": time.time()}}}),
        encoding="utf-8",
    )

    # Isolated agent readiness + Codex rate_limits + Claude 5h logs
    rpath = tmp_path / "readiness.json"
    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": True}, "claude": {"usable": True}}, "cooldowns": {}}), encoding="utf-8")
    cdx_home = tmp_path / "codex_home"
    cdx_sess = cdx_home / "sessions" / "2026" / "12" / "09"
    cdx_sess.mkdir(parents=True)
    (cdx_sess / "rollout-1.jsonl").write_text(
        json.dumps({"payload": {"rate_limits": {"primary": {"used_percent": 10.0, "window_minutes": 10080, "resets_at": time.time() + 7200}}}}) + "\n",
        encoding="utf-8",
    )
    cld_home = tmp_path / "claude_home"
    (cld_home / "projects" / "demo").mkdir(parents=True)
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(rpath))
    monkeypatch.setenv("OMO_CODEX_HOME", str(cdx_home))
    monkeypatch.setenv("OMO_CLAUDE_HOME", str(cld_home))

    sys.path.insert(0, str(REPO_ROOT / "plugins" / "omo-bundle" / "scripts"))
    import omo_memory_core  # noqa: PLC0415

    ident = omo_memory_core.resolve_identity(cwd=str(repo))
    omo_memory_core.init_repo(ident)
    lg_path = Path(ident["runtime"]) / "recall" / "ledger" / f"{cid}.json"
    lg_path.parent.mkdir(parents=True, exist_ok=True)
    lg_path.write_text(json.dumps({"version": 1, "surfaced": {"notes/a.md": {"hash": "1", "at": "now"}}}), encoding="utf-8")

    payload = {
        "terminal_width": 120,
        "cwd": str(repo),
        "conversation_id": cid,
        "task_count": 2,
        "context_window": {"used_percentage": 12.0, "context_window_size": 100000},
        "subagents": [
            {"name": "explore-1", "role": "Search code", "status": "running"},
            {"name": "explore-2", "role": "Search docs", "status": "running"},
            {"name": "explore-3", "role": "Check tests", "status": "running"},
            {"name": "explore-4", "role": "Check lint", "status": "completed"},
        ],
    }
    rendered = statusline.render(payload)
    lines = rendered.splitlines()
    assert len(lines) >= 7
    assert "codex 7d 90%" in lines[0] and "claude ready" in lines[0] and "ULTRAWORK" not in lines[0]
    assert "🪨" not in rendered and "📋" not in rendered and "☑" not in rendered
    assert "⚡ ultraworking" in lines[1] and "goal G001 0/2" in lines[1]
    assert "▶ dag 1" in lines[1] and "▶ wf 1" in lines[1]
    assert "plan:seoul-charakuru-hig… 1/3" in lines[1]
    assert "todo 1/2" in rendered and "sub 3" in rendered and "sub:3/4" not in rendered
    assert "hc 2" in rendered and "bg 2" in rendered
    assert "(+4)" not in rendered and "kibitz:1" in rendered
    assert "▶ build running wave 2/2 1/3 done, 1 running" in rendered
    assert "  ▶ n2 · deep-worker" in rendered
    assert "  ◌ n3 · qa-executor · waiting" in rendered
    assert "completed" not in rendered and "+6 more" in lines[-1]

    # When claude logs 120k tokens & reflection >= 15, subagents=0 running: show claude 7d 120k & (+18)
    (surf / ck / "resume_state.json").write_text(json.dumps({"memStepsSinceReflection": 18}), encoding="utf-8")
    (cld_home / "projects" / "demo" / "s.jsonl").write_text(
        json.dumps({"message": {"usage": {"input_tokens": 100000, "output_tokens": 20000}}}) + "\n", encoding="utf-8"
    )
    idle_subs = dict(payload, subagents=[{"name": "explore-4", "role": "Check lint", "status": "completed"}])
    idle_rendered = statusline.render(idle_subs)
    assert "claude 7d 120k" in idle_rendered
    assert "sub " not in idle_rendered and "(+18)" in idle_rendered
    assert "▶ Nightly Audit running · Discover → Verify" in idle_rendered

    statusline_prefs.save_prefs({"quota_mode": "bars", "quota_window": "all"})
    assert "claude 5h 120k 7d 120k" in statusline.render(idle_subs)
    statusline_prefs.save_prefs({"quota_mode": "bars", "quota_window": "weekly"})

    # Active cooldown replaces quota with cd <dur>
    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": True}}, "cooldowns": {"claude": {"until": time.time() + 600}}}), encoding="utf-8")
    assert "claude cd 10m" in statusline.render(idle_subs)

    # Another session does NOT inherit conv-pi's loop, bound boulder, workflow, or active todos
    other = dict(payload, conversation_id="conv-other", subagents=[], task_count=0)
    other_rendered = statusline.render(other)
    assert "G001" not in other_rendered and "seoul-charakuru" not in other_rendered and "todo " not in other_rendered and "wf " not in other_rendered

    res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(STATUSLINE_DIR / "statusline.py")],
        input=json.dumps(dict(payload, subagents=[])),
        env={**dict(__import__("os").environ), "OMO_STATUSLINE_PREFS_PATH": str(tmp_path / "prefs.json"), "OMO_SURFACE_BASE": str(surf), "OMO_MEMORY_HOME": str(mem_home), "NO_COLOR": "1", "OMO_AGENT_READINESS_PATH": str(rpath), "OMO_CODEX_HOME": str(cdx_home), "OMO_CLAUDE_HOME": str(cld_home)},
        capture_output=True, text=True, timeout=10,
    )
    assert res.returncode == 0
    assert "⚡ ultraworking" in res.stdout and "goal G001 0/2" in res.stdout and "▶ build running" in res.stdout and "Nightly Audit" in res.stdout and "codex 7d 90%" in res.stdout


def test_agent_fallback_without_readiness_and_claude_usage_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cdx_home = tmp_path / "codex_home"
    cdx_sess = cdx_home / "sessions" / "2026" / "12" / "09"
    cdx_sess.mkdir(parents=True)
    (cdx_home / "auth.json").write_text('{"token":"x"}', encoding="utf-8")
    (cdx_sess / "rollout-1.jsonl").write_text(
        json.dumps({"payload": {"rate_limits": {
            "primary": {"used_percent": 20.0, "window_minutes": 300, "resets_at": time.time() + 3600},
            "secondary": {"used_percent": 15.0, "window_minutes": 10080, "resets_at": time.time() + 172800},
        }}}) + "\n",
        encoding="utf-8",
    )
    cld_home = tmp_path / "claude_home"
    cld_proj = cld_home / "projects" / "demo"
    cld_proj.mkdir(parents=True)
    (cld_home / ".credentials.json").write_text("{}", encoding="utf-8")
    sfile = cld_proj / "s1.jsonl"
    sfile.write_text(json.dumps({"message": {"usage": {"input_tokens": 90000, "output_tokens": 30000}}}) + "\n", encoding="utf-8")
    cache_file = tmp_path / "claude-usage-cache.json"

    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "missing-readiness.json"))
    monkeypatch.setenv("OMO_CODEX_HOME", str(cdx_home))
    monkeypatch.setenv("OMO_CLAUDE_HOME", str(cld_home))
    monkeypatch.setenv("OMO_CLAUDE_USAGE_CACHE_PATH", str(cache_file))
    monkeypatch.setenv("NO_COLOR", "1")

    rendered = statusline.render({"terminal_width": 130, "quota": {}})
    assert "codex 7d 85%" in rendered and "codex 5h" not in rendered
    assert "claude 7d 120k" in rendered
    assert cache_file.is_file()

    # Warm summary TTL returns cached value, then updating file + expiring summary refreshes total
    sfile.write_text(json.dumps({"message": {"usage": {"input_tokens": 200000, "output_tokens": 50000}}}) + "\n", encoding="utf-8")
    assert "claude 7d 120k" in statusline.render({"terminal_width": 130, "quota": {}})

    cached = json.loads(cache_file.read_text(encoding="utf-8"))
    for ent in cached.values():
        if isinstance(ent, dict) and isinstance(ent.get("summaries"), dict):
            for s in ent["summaries"].values():
                s["ts"] = 0.0
    cache_file.write_text(json.dumps(cached), encoding="utf-8")
    assert "claude 7d 250k" in statusline.render({"terminal_width": 130, "quota": {}})
