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

    # Stale keyword (>30 min) is ignored; missing conversation_id fails closed (never falls back to _cwd_keywords)
    kw_file.write_text(json.dumps({"keywords": "ULTRAWORK", "ts": time.time() - 3600}), encoding="utf-8")
    work = tmp_path / "proj"
    work.mkdir()
    cwd_hash = hashlib.sha256(str(work.resolve()).encode("utf-8")).hexdigest()[:12]
    cwd_file = surf / "_cwd_keywords" / f"{cwd_hash}.json"
    cwd_file.parent.mkdir(parents=True)
    cwd_file.write_text(json.dumps({"keywords": "HYPERPLAN", "ts": time.time()}), encoding="utf-8")

    rendered_cwd = statusline.render({"terminal_width": 120, "cwd": str(work), "context_window": {}})
    assert "hyperplan" not in re.sub(r"\x1b\[[0-9;]*m", "", rendered_cwd)


def test_pi_style_multiline_statusline_omo_indicators_and_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = tmp_path / "surface"
    surf.mkdir()
    mem_home = tmp_path / "mem"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    statusline_prefs.save_prefs({**statusline_prefs.load_prefs(), "show_subagents": True})  # opt in to native subagent rows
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
    cid = "conv-pi"
    (omo / "dags" / "runs").mkdir(parents=True)
    (omo / "dags" / "runs" / "build.json").write_text(
        json.dumps({
            "key": "build",
            "name": "build",
            "conv_id": cid,
            "nodes": {
                "n1": {"status": "completed", "route": "explore", "wave": 1, "started_at": "2026-12-09T09:00:00Z", "completed_at": "2026-12-09T09:00:12Z"},
                "n2": {"status": "running", "route": "deep-worker", "wave": 2, "started_at": "2026-12-09T09:00:13Z"},
                "n3": {"status": "pending", "route": "qa-executor", "wave": 2},
            },
        }),
        encoding="utf-8",
    )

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
            "t1": {"lane_id": "t1", "template": "codex-sol", "machine": "local", "status": "running", "cwd": str(repo), "conv_id": cid, "started_at": time.time() - 12, "ts": time.time()},
            "t2": {"lane_id": "t2", "template": "claude-worker", "machine": "local", "status": "running", "cwd": str(repo), "conv_id": cid, "started_at": time.time() - 5, "ts": time.time()},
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
    assert "G001" not in other_rendered and "seoul-charakuru" not in other_rendered and "plan:" not in other_rendered and "todo " not in other_rendered and "wf " not in other_rendered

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


def test_statusline_isolates_stale_and_unrelated_session_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime as dt

    surf = tmp_path / "surface"
    surf.mkdir()
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("NO_COLOR", "1")

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    omo = repo / ".omo"
    (omo / "plans").mkdir(parents=True)
    (omo / "plans" / "unbound.md").write_text("- [ ] Unbound task\n", encoding="utf-8")
    (omo / "plans" / "bound-b.md").write_text("- [ ] Bound B task\n", encoding="utf-8")
    (omo / "plans" / "done.md").write_text("- [x] Done task\n", encoding="utf-8")
    (omo / "dags" / "runs").mkdir(parents=True)

    # 1. Unbound .omo/plans/*.md does NOT render when boulder.json is absent, completed, unbound, or other-session;
    #    v2 boulder.json non-active_work_id entry DOES render when bound to the current session.
    assert "plan:" not in statusline.render({"terminal_width": 120, "cwd": str(repo), "conversation_id": "conv-a"})
    (omo / "boulder.json").write_text(
        json.dumps({
            "schema_version": 2,
            "active_work_id": "done-work",
            "works": {
                "done-work": {"active_plan": ".omo/plans/done.md", "plan_name": "done-work", "session_ids": ["conv-a"], "status": "completed"},
                "unbound-work": {"active_plan": ".omo/plans/unbound.md", "plan_name": "unbound-work", "session_ids": [], "status": "active"},
                "work-b": {"active_plan": ".omo/plans/bound-b.md", "plan_name": "work-b", "session_ids": ["agy:conv-b"], "status": "active"},
            },
        }),
        encoding="utf-8",
    )
    assert "plan:" not in statusline.render({"terminal_width": 120, "cwd": str(repo), "conversation_id": "conv-a"})
    assert "plan:work-b 0/1" in statusline.render({"terminal_width": 120, "cwd": str(repo), "conversation_id": "conv-b"})

    # 2. Stale DAG runs, fresh empty status=None/running untagged DAGs, and fresh untagged running/failed DAGs do NOT leak;
    #    fresh DAG tagged with conv_id renders ONLY for its owning session.
    now_dt = dt.datetime.now(dt.timezone.utc)
    stale_iso = (now_dt - dt.timedelta(hours=2)).isoformat()
    fresh_iso = now_dt.isoformat()
    (omo / "dags" / "runs" / "stale-running.json").write_text(
        json.dumps({"name": "Stale Run", "updated_at": stale_iso, "nodes": {"n1": {"status": "running"}}}), encoding="utf-8"
    )
    (omo / "dags" / "runs" / "stale-failed.json").write_text(
        json.dumps({"name": "Stale Fail", "updated_at": stale_iso, "nodes": {"n1": {"status": "failed"}}}), encoding="utf-8"
    )
    (omo / "dags" / "runs" / "empty-none.json").write_text(
        json.dumps({"name": "Empty None", "status": None, "updated_at": fresh_iso, "nodes": {}}), encoding="utf-8"
    )
    (omo / "dags" / "runs" / "untagged-empty-run.json").write_text(
        json.dumps({"name": "Untagged Empty Run", "status": "running", "updated_at": fresh_iso, "nodes": {}}), encoding="utf-8"
    )
    (omo / "dags" / "runs" / "untagged-running.json").write_text(
        json.dumps({"name": "Untagged Running", "updated_at": fresh_iso, "nodes": {"n1": {"status": "running"}}}), encoding="utf-8"
    )
    (omo / "dags" / "runs" / "untagged-fail.json").write_text(
        json.dumps({"name": "Untagged Fail", "updated_at": fresh_iso, "nodes": {"n1": {"status": "failed"}}}), encoding="utf-8"
    )
    (omo / "dags" / "runs" / "owned-a.json").write_text(
        json.dumps({"name": "Owned A", "conv_id": "conv-a", "updated_at": fresh_iso, "nodes": {"n1": {"status": "failed"}}}),
        encoding="utf-8",
    )
    r_a = statusline.render({"terminal_width": 120, "cwd": str(repo), "conversation_id": "conv-a"})
    r_b = statusline.render({"terminal_width": 120, "cwd": str(repo), "conversation_id": "conv-b"})
    assert "Owned A" in r_a and "dag 1" in r_a
    for leak in ("Stale Run", "Stale Fail", "Empty None", "Untagged Empty Run", "Untagged Running", "Untagged Fail"):
        assert leak not in r_a and leak not in r_b
    assert "Owned A" not in r_b and "dag " not in r_b

    # 3. Sibling _cwd_keywords and _cwd_todos do NOT leak to a conversation_id or an empty-session tab
    cwd_hash = hashlib.sha256(str(repo.resolve()).encode("utf-8")).hexdigest()[:12]
    (surf / "_cwd_keywords").mkdir(parents=True, exist_ok=True)
    (surf / "_cwd_keywords" / f"{cwd_hash}.json").write_text(
        json.dumps({"keywords": "ULTRAWORK,BOOST", "ts": time.time(), "convId": "conv-other"}), encoding="utf-8"
    )
    (surf / "_cwd_todos").mkdir(parents=True, exist_ok=True)
    (surf / "_cwd_todos" / f"{cwd_hash}.json").write_text(
        json.dumps({"convId": "conv-other", "incomplete_json": json.dumps([{"title": "Sibling Todo", "status": "in_progress"}]), "incomplete_count": 1, "total": 2, "ts": time.time()}),
        encoding="utf-8",
    )
    (omo / "ulw-loop" / "conv-other").mkdir(parents=True)
    (omo / "ulw-loop" / "conv-other" / "goals.json").write_text(
        json.dumps({"driverStatus": "active", "goals": [{"id": "G009", "status": "in_progress", "title": "Other Goal"}]}),
        encoding="utf-8",
    )
    (surf / "_active_workflows.json").write_text(
        json.dumps({"workflows": {"conv-other": {"conv_id": "conv-other", "name": "Other WF", "status": "running", "started_at": time.time(), "ts": time.time()}}}),
        encoding="utf-8",
    )
    r_fresh = statusline.render({"terminal_width": 120, "cwd": str(repo), "conversation_id": "conv-clean"})
    assert "ultraworking" not in r_fresh and "boost" not in r_fresh and "Sibling Todo" not in r_fresh

    # 4. _hc_lanes.json entries without conv_id (even with matching/empty cwd) or with another conv_id do NOT leak;
    #    matching conv_id (including remote machine with remote cwd) renders ONLY for its owning session.
    other_repo = tmp_path / "other-repo"
    other_repo.mkdir()
    (surf / "_hc_lanes.json").write_text(
        json.dumps({"lanes": {
            "untagged-same-cwd": {"lane_id": "t0", "template": "codex-astra", "machine": "local", "status": "running", "cwd": str(repo), "conv_id": "", "started_at": time.time(), "ts": time.time()},
            "untagged-empty-cwd": {"lane_id": "t0b", "template": "agy-orch", "machine": "local", "status": "running", "cwd": "", "started_at": time.time(), "ts": time.time()},
            "other-cwd": {"lane_id": "t1", "template": "codex-sol", "machine": "local", "status": "running", "cwd": str(other_repo), "conv_id": "conv-other", "started_at": time.time(), "ts": time.time()},
            "other-conv": {"lane_id": "t2", "template": "claude-worker", "machine": "local", "status": "running", "cwd": str(repo), "conv_id": "conv-b", "started_at": time.time(), "ts": time.time()},
            "own-lane": {"lane_id": "t3", "template": "codex-quick", "machine": "local", "status": "running", "cwd": str(repo), "conv_id": "conv-a", "started_at": time.time(), "ts": time.time()},
            "own-remote": {"lane_id": "posix-peer/t4", "template": "claude-opus", "machine": "posix-peer", "status": "running", "cwd": "D:/remote/proj", "conv_id": "conv-a", "started_at": time.time(), "ts": time.time()},
        }}),
        encoding="utf-8",
    )
    r_lanes = statusline.render({"terminal_width": 140, "cwd": str(repo), "conversation_id": "conv-a"})
    assert "hc 2" in r_lanes and "codex-quick" in r_lanes and "claude-opus@posix-peer" in r_lanes
    for leak in ("codex-astra", "agy-orch", "codex-sol", "claude-worker"):
        assert leak not in r_lanes

    # 5. Missing session_id/conversation_id (new/idle tab) fails closed across ALL session-scoped sections
    r_nosid = statusline.render({"terminal_width": 140, "cwd": str(repo)})
    for leak in ("ultraworking", "boost", "goal", "G009", "plan:", "work-b", "todo", "Sibling Todo", "dag", "Owned A", "wf", "Other WF", "hc ", "codex-quick", "codex-astra"):
        assert leak not in r_nosid, f"unexpected cross-session leak without session_id: {leak!r} in {r_nosid!r}"


def test_mcp_meta_conv_id_tags_and_clears_hc_lanes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    surf = tmp_path / "surface"
    surf.mkdir()
    scripts_dir = REPO_ROOT / "plugins" / "omo-native" / "scripts"
    sys.path.insert(0, str(scripts_dir))
    for mod_name in ("hook_state", "hc_lanes", "external_agents", "external_agents_mcp", "relay_threads", "relay_mcp"):
        mod = sys.modules.get(mod_name)
        if mod is not None and not str(getattr(mod, "__file__", "")).startswith(str(scripts_dir)):
            sys.modules.pop(mod_name, None)
    import external_agents_mcp  # noqa: PLC0415
    import hook_state  # noqa: PLC0415
    import relay_mcp  # noqa: PLC0415
    import relay_threads  # noqa: PLC0415

    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    assert hook_state.extract_mcp_conv_id({"_meta": {"antigravity.google/root_conversation_id": "conv-root-99"}}) == "conv-root-99"

    def _fake_launch(**kw):  # type: ignore[no-untyped-def]
        hook_state.update_hc_lane_state("t77", template=kw["template"], machine="local", status="running", cwd=kw.get("cwd") or "", conv_id=kw.get("conv_id") or "")
        return {"ok": True, "laneAddress": "t77"}

    monkeypatch.setattr(external_agents_mcp.ea, "hc_launch", _fake_launch)
    is_err, res = external_agents_mcp._handle_call("hc_launch", {"template": "codex-sol", "prompt": "hi", "cwd": str(tmp_path)}, conv_id="conv-root-99")
    assert not is_err and res["ok"]
    lanes_doc = json.loads((surf / "_hc_lanes.json").read_text(encoding="utf-8"))
    assert lanes_doc["lanes"]["t77"]["conv_id"] == "conv-root-99"

    monkeypatch.setattr(relay_threads, "find_binary", lambda name: "/usr/bin/hc")
    monkeypatch.setattr(relay_threads.hc_lane_runner, "_run_hc_json", lambda *_a, **_kw: (0, {"ok": True, "address": "t77"}, ""))
    monkeypatch.setattr(relay_threads.hc_lanes, "hc_launch", lambda **kw: _fake_launch(**kw))
    is_err2, _ = relay_mcp._handle_call("relay_thread_create", {"template": "claude-worker", "prompt": "hi", "cwd": str(tmp_path)}, conv_id="conv-relay-1")
    assert not is_err2
    lanes_doc2 = json.loads((surf / "_hc_lanes.json").read_text(encoding="utf-8"))
    assert lanes_doc2["lanes"]["t77"]["conv_id"] == "conv-relay-1"

    relay_threads.thread_close("t77")
    lanes_doc3 = json.loads((surf / "_hc_lanes.json").read_text(encoding="utf-8"))
    assert "t77" not in lanes_doc3["lanes"]


def test_statusline_shows_allocated_model_task_and_status_and_guards_untagged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import datetime as dt

    surf = tmp_path / "surface"
    surf.mkdir()
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    statusline_prefs.save_prefs({**statusline_prefs.load_prefs(), "show_subagents": True})  # opt in to native subagent rows
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("NO_COLOR", "1")

    scripts_dir = REPO_ROOT / "plugins" / "omo-native" / "scripts"
    sys.path.insert(0, str(scripts_dir))
    for mod_name in ("hook_state",):
        mod = sys.modules.get(mod_name)
        if mod is not None and not str(getattr(mod, "__file__", "")).startswith(str(scripts_dir)):
            sys.modules.pop(mod_name, None)
    import hook_state  # noqa: PLC0415

    # 1. Untagged update_hc_lane_state never writes; default surface path is guarded under PYTEST_CURRENT_TEST
    hook_state.update_hc_lane_state("t-untagged", template="codex-sol", conv_id="", model="codex/sol", task="Should not write")
    assert not (surf / "_hc_lanes.json").exists()

    now = time.time()
    hook_state.update_hc_lane_state("t-run", template="claude-worker", machine="local", status="running", cwd=str(tmp_path), conv_id="conv-view", model="claude/sonnet", task="Refactor quota router")
    hook_state.update_hc_lane_state("t-done", template="codex-sol", machine="posix-peer", status="done", cwd=str(tmp_path), conv_id="conv-view", model="codex/sol", task="Audit session isolation")
    hook_state.update_hc_lane_state("t-fail", template="claude-opus", machine="local", status="failed", cwd=str(tmp_path), conv_id="conv-view", model="claude/opus", task="Verify cache")
    lanes_doc = json.loads((surf / "_hc_lanes.json").read_text(encoding="utf-8"))
    lanes_doc["lanes"]["t-expired"] = {
        "lane_id": "t-expired", "template": "codex-quick", "model": "codex/luna", "task": "Old expired job",
        "machine": "local", "status": "done", "cwd": str(tmp_path), "conv_id": "conv-view",
        "started_at": now - 300, "completed_at": now - 150, "ts": now - 150,
    }
    (surf / "_hc_lanes.json").write_text(json.dumps(lanes_doc), encoding="utf-8")

    out_hc = statusline.render({"terminal_width": 160, "cwd": str(tmp_path), "conversation_id": "conv-view"})
    assert "Refactor quota router · claude/sonnet · running · t-run" in out_hc
    assert "✓ Audit session isolation · codex/sol@posix-peer · done · t-done" in out_hc
    assert "✗ Verify cache · claude/opus · failed · t-fail" in out_hc
    assert "Old expired job" not in out_hc
    assert "Refactor quota router" not in statusline.render({"terminal_width": 160, "cwd": str(tmp_path), "conversation_id": "conv-other"})

    # DAG with model & status + subagent with model, role & status
    repo = tmp_path / "repo"
    (repo / ".omo" / "dags" / "runs").mkdir(parents=True)
    (repo / ".omo" / "dags" / "runs" / "d1.json").write_text(
        json.dumps({
            "name": "alloc-dag", "conv_id": "conv-view", "updated_at": dt.datetime.now(dt.timezone.utc).isoformat(),
            "nodes": {"n1": {"status": "running", "route": "deep-low", "model": "claude/sonnet", "started_at": dt.datetime.now(dt.timezone.utc).isoformat()}},
        }),
        encoding="utf-8",
    )

    out = statusline.render({
        "terminal_width": 160,
        "cwd": str(repo),
        "conversation_id": "conv-view",
        "subagents": [{"name": "worker-sub", "model": "gpt-6.2-sol", "role": "Implement filter", "status": "running"}],
    })
    assert "worker-sub · gpt-6.2-sol · Implement filter · running" in out
    assert "▶ n1 · deep-low · claude/sonnet · running" in out


def test_probe_live_hc_children_and_strict_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import statusline_hc_lanes

    surf = tmp_path / "surface"
    surf.mkdir()
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(statusline_hc_lanes, "_find_hc_bin", lambda: "/usr/bin/hc")

    now_ms = int(time.time() * 1000)
    ls_payload = {
        "terminals": [
            {"address": "pane0", "agent": "antigravity", "state": "live", "status": "working", "parent": None},
            {"address": "lane1", "agent": "claude-code", "name": "gate2-w1a-1516", "template": "claude-reviewer", "state": "live", "status": "working", "parent": "pane0"},
            {"address": "lane2", "agent": "claude-code", "name": "w1a-rework-1516", "template": "claude-opus", "state": "live", "status": "done", "parent": "pane0"},
            {"address": "lane3", "agent": "codex", "name": "hvg-r10-hair", "template": "codex-sol", "state": "live", "status": "working", "parent": "windows/pane0"},
            {"address": "node1", "agent": "node", "name": "charakuru-v2-server", "state": "live", "parent": "pane0"},
            {"address": "posix-peer/lane4", "agent": "claude-code", "name": "remote-check", "template": "claude-worker", "state": "live", "status": "working", "parent": "pane0"},
            {"address": "lane5", "agent": "codex", "name": "sub-flake", "template": "codex-quick", "state": "live", "status": "working", "parent": "lane1"},
            {"address": "lane-other", "agent": "codex", "name": "other-session-lane", "template": "codex-astra", "state": "live", "status": "working", "parent": "other-parent"},
        ]
    }
    details = {
        "lane1": {"address": "lane1", "name": "gate2-w1a-1516", "template": "claude-reviewer", "agent": "claude-code", "status": {"state": "working", "msg": "Inspecting base merged PRs"}, "records": {"r1": {"state": "working", "title": "Run R3 gates"}}, "created_ms": now_ms - 120000, "status_ms": now_ms - 15000},
        "lane2": {"address": "lane2", "name": "w1a-rework-1516", "template": "claude-opus", "agent": "claude-code", "status": {"state": "done"}, "title": "PR #1516 background rework", "created_ms": now_ms - 600000, "status_ms": now_ms - 60000},
        "lane3": {"address": "lane3", "name": "hvg-r10-hair", "template": "codex-sol", "agent": "codex", "status": {"state": "working"}, "title": "⠹ Execute | seoul-dengoku-charakuru", "created_ms": now_ms - 300000, "status_ms": now_ms - 45000},
        "posix-peer/lane4": {"address": "posix-peer/lane4", "name": "remote-check", "template": "claude-worker", "agent": "claude-code", "status": {"state": "working"}, "where": "proj / Remote audit", "created_ms": now_ms - 90000, "status_ms": now_ms - 10000},
        "lane5": {"address": "lane5", "name": "sub-flake", "template": "codex-quick", "agent": "codex", "status": {"state": "working"}, "title": "Run 10x flake loop", "created_ms": now_ms - 30000, "status_ms": now_ms - 5000},
    }

    def _fake_run(cmd, **_kw):  # type: ignore[no-untyped-def]
        if cmd[1] == "ls":
            return subprocess.CompletedProcess(cmd, 0, json.dumps(ls_payload), "")
        if cmd[1] == "get":
            return subprocess.CompletedProcess(cmd, 0, json.dumps(details[cmd[2]]), "")
        if cmd[1] == "read":
            scr = "  boards are rendering now.\n◦ Checking standalone neck metric (12m 33s • esc to interrupt)\n" if cmd[-1] == "lane3" else ""
            return subprocess.CompletedProcess(cmd, 0, scr, "")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(statusline_hc_lanes.subprocess, "run", _fake_run)
    cpath = surf / "_hc_live_pane0.json"
    probed = statusline_hc_lanes.probe_live_hc_children("pane0", cache_path=str(cpath))
    ids = [ln["lane_id"] for ln in probed]
    assert "lane1" in ids and "lane3" in ids and "posix-peer/lane4" in ids and "lane5" in ids and "lane2" in ids
    assert "node1" not in ids and "lane-other" not in ids

    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    assert statusline_hc_lanes.load_live_hc_lanes(str(surf), trigger_refresh=False) == []

    monkeypatch.setenv("HC_TERMINAL_ID", "pane0")
    out_nosid = statusline.render({"terminal_width": 160, "cwd": str(tmp_path)})
    assert "Inspecting base merged PRs" not in out_nosid and "Checking standalone neck metric" not in out_nosid

    out = statusline.render({"terminal_width": 160, "cwd": str(tmp_path), "conversation_id": "conv-live-1"})
    assert "hc 4" in out
    assert "gate2-w1a-1516: Inspecting base merged PRs" in out
    assert "hvg-r10-hair: Checking standalone neck metric" in out
    assert "remote-check: Remote audit · unspecified-low · claude-worker@posix-peer" in out
    assert "  " in out and "sub-flake: Run 10x flake loop" in out
    assert "other-session-lane" not in out and "charakuru-v2-server" not in out


def test_merge_hc_lanes_and_mcp_send_wait_updates(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import statusline_hc_lanes

    now = time.time()
    merged = statusline_hc_lanes.merge_hc_lanes(
        [{"lane_id": "lane1", "template": "claude-reviewer", "machine": "local", "status": "running", "task": "Launch gate", "conv_id": "c1", "started_at": now - 400, "ts": now - 400}],
        [{"lane_id": "lane1", "name": "gate2", "template": "claude-reviewer", "model": "claude/opus", "machine": "local", "status": "done", "activity": "All suites green", "started_at": now - 400, "status_at": now - 10, "ts": now, "depth": 1, "live": True}],
        now,
    )
    assert len(merged) == 1
    assert merged[0]["status"] == "done" and merged[0]["activity"] == "All suites green"

    surf = tmp_path / "surface"
    surf.mkdir()
    scripts_dir = REPO_ROOT / "plugins" / "omo-native" / "scripts"
    sys.path.insert(0, str(scripts_dir))
    for mod_name in ("hook_state", "hc_lane_runner", "external_agents", "external_agents_mcp"):
        mod = sys.modules.get(mod_name)
        if mod is not None and not str(getattr(mod, "__file__", "")).startswith(str(scripts_dir)):
            sys.modules.pop(mod_name, None)
    import external_agents_mcp  # noqa: PLC0415
    import hook_state  # noqa: PLC0415

    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setattr(external_agents_mcp.ea, "find_binary", lambda n: "/usr/bin/hc" if n == "hc" else None)
    monkeypatch.setattr(external_agents_mcp.hc_lane_runner, "hc_send", lambda *_a, **_kw: {"ok": True, "exitCode": 0})
    monkeypatch.setattr(external_agents_mcp.hc_lane_runner, "hc_wait", lambda *_a, **_kw: {"ok": True, "status": "done", "exitCode": 0})

    err1, _ = external_agents_mcp._handle_call("hc_send", {"address": "t88", "text": "Fix failing test\nDetails", "wait": False}, conv_id="conv-mcp-1")
    assert not err1
    doc1 = json.loads((surf / "_hc_lanes.json").read_text(encoding="utf-8"))
    assert doc1["lanes"]["t88"]["status"] == "running" and doc1["lanes"]["t88"]["task"] == "Fix failing test"

    err2, _ = external_agents_mcp._handle_call("hc_wait", {"address": "t88"}, conv_id="conv-mcp-1")
    assert not err2
    doc2 = json.loads((surf / "_hc_lanes.json").read_text(encoding="utf-8"))
    assert doc2["lanes"]["t88"]["status"] == "done"


def test_exact_model_category_extraction_subagents_and_hc_launch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import claude_statusline_bridge
    import statusline_hc_lanes

    surf = tmp_path / "surface"
    surf.mkdir()
    mpath = tmp_path / "hc-claude-models.json"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    statusline_prefs.save_prefs({**statusline_prefs.load_prefs(), "show_subagents": True})  # opt in to native subagent rows
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("OMO_CLAUDE_MODELS_PATH", str(mpath))
    monkeypatch.setenv("NO_COLOR", "1")

    # 1. Claude statusline bridge persists per-terminal and family-alias exact model IDs (incl. fable)
    monkeypatch.setenv("HC_TERMINAL_ID", "lane1")
    assert claude_statusline_bridge.save_model_info({"model": {"id": "claude-opus-5-5", "display_name": "Opus 5.5"}}) is True
    monkeypatch.setenv("HC_TERMINAL_ID", "lane-f1")
    assert claude_statusline_bridge.save_model_info({"model": {"id": "claude-fable-5-2", "display_name": "Fable 5.2"}}) is True
    fable_resolved = statusline_hc_lanes._extract_model(
        {"address": "lane-f2", "template": "claude-fable"},
        {"address": "lane-f2", "argv": ["sh", "-c", "claude --model fable"]},
        "",
        json.loads(mpath.read_text(encoding="utf-8")),
        time.time(),
    )
    assert fable_resolved == "claude-fable-5-2"
    monkeypatch.setenv("HC_TERMINAL_ID", "pane0")
    monkeypatch.setattr(statusline_hc_lanes, "_find_hc_bin", lambda: "/usr/bin/hc")

    now_ms = int(time.time() * 1000)
    ls_payload = {
        "terminals": [
            {"address": "lane-a1", "agent": "codex", "name": "r10g-critic-c-male", "template": "codex-reviewer", "state": "live", "status": "working", "parent": "pane0"},
            {"address": "lane1", "agent": "claude-code", "name": "plan-audit", "template": "claude-reviewer", "labels": {"category": "plan-reviewer"}, "state": "live", "status": "working", "parent": "pane0"},
            {"address": "lane-a2", "agent": "codex", "name": "deep-impl", "template": "codex-sol", "labels": {"category": "ultrabrain"}, "state": "live", "status": "working", "parent": "pane0"},
        ]
    }
    details = {
        "lane-a1": {"address": "lane-a1", "name": "r10g-critic-c-male", "template": "codex-reviewer", "agent": "codex", "argv": ["sh", "-c", 'codex --no-daemon -m gpt-6.2-astra -c model_reasoning_effort="high"'], "status": {"state": "working"}, "title": "⠼ 검토하고 승인 여부 보고 | person-0998", "created_ms": now_ms - 60000, "status_ms": now_ms - 17000},
        "lane1": {"address": "lane1", "name": "plan-audit", "template": "claude-reviewer", "agent": "claude-code", "labels": {"category": "plan-reviewer"}, "argv": ["sh", "-c", "claude --model opus"], "status": {"state": "working", "msg": "Checking diff"}, "created_ms": now_ms - 45000, "status_ms": now_ms - 10000},
        "lane-a2": {"address": "lane-a2", "name": "deep-impl", "template": "codex-sol", "agent": "codex", "labels": {"category": "ultrabrain"}, "argv": ["sh", "-c", 'codex --no-daemon -m gpt-6.2-sol -c model_reasoning_effort="medium"'], "status": {"state": "working"}, "title": "Fix race", "created_ms": now_ms - 30000, "status_ms": now_ms - 5000},
    }

    def _fake_run(cmd, **_kw):  # type: ignore[no-untyped-def]
        if cmd[1] == "ls":
            return subprocess.CompletedProcess(cmd, 0, json.dumps(ls_payload), "")
        if cmd[1] == "get":
            return subprocess.CompletedProcess(cmd, 0, json.dumps(details[cmd[2]]), "")
        if cmd[1] == "read":
            scr = "◦ Working (1m 21s • esc to interrupt)\n  GPT-6.2-Astra high · Context 97% left\n" if cmd[-1] == "lane-a1" else ""
            return subprocess.CompletedProcess(cmd, 0, scr, "")
        return subprocess.CompletedProcess(cmd, 1, "", "")

    monkeypatch.setattr(statusline_hc_lanes.subprocess, "run", _fake_run)
    statusline_hc_lanes.probe_live_hc_children("pane0", cache_path=str(surf / "_hc_live_pane0.json"))

    out = statusline.render({
        "terminal_width": 180,
        "cwd": str(tmp_path),
        "conversation_id": "conv-exact",
        "subagents": [{"name": "multimodal-looker", "model": "Gemini 4 Hydrogen (High)", "role": "Blind Critic A R10g Male", "status": "running"}],
    })
    assert "multimodal-looker · Gemini 4 Hydrogen (High) · Blind Critic A R10g Male · running" in out
    assert "r10g-critic-c-male: 검토하고 승인 여부 보고 · gate-reviewer · gpt-6.2-astra (high) · working · lane-a1" in out
    assert "plan-audit: Checking diff · plan-reviewer · claude-opus-5-5 · working · lane1" in out
    assert "deep-impl: Fix race · ultrabrain · gpt-6.2-sol (medium) · working · lane-a2" in out

    # 2. hc_launch passes --label category=... and persists exact category & model into _hc_lanes.json
    scripts_dir = REPO_ROOT / "plugins" / "omo-native" / "scripts"
    sys.path.insert(0, str(scripts_dir))
    for mod_name in ("hook_state", "hc_lane_runner", "hc_lanes"):
        mod = sys.modules.get(mod_name)
        if mod is not None and not str(getattr(mod, "__file__", "")).startswith(str(scripts_dir)):
            sys.modules.pop(mod_name, None)
    import hc_lanes  # noqa: PLC0415
    import hook_state  # noqa: PLC0415

    seen_cmds: list[list[str]] = []
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setattr(hc_lanes, "find_binary", lambda n: "/usr/bin/hc" if n == "hc" else None)
    monkeypatch.setattr(hc_lanes.hc_lane_runner, "hc_templates_catalog", lambda _b=None: [{"name": "codex-sol", "model": "gpt-6.2-sol", "effort": "medium", "harness": "codex", "readOnly": False}])

    def _fake_launch_run(cmd, **_kw):  # type: ignore[no-untyped-def]
        seen_cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"address": "t99", "ok": True}), "")

    monkeypatch.setattr(hc_lanes.subprocess, "run", _fake_launch_run)
    res = hc_lanes.hc_launch(template="codex-sol", prompt="Implement feature X", cwd=str(tmp_path), category="deep-low", conv_id="conv-exact")
    assert res["ok"] is True
    run_cmds = [c for c in seen_cmds if len(c) > 1 and c[1] == "run"]
    assert run_cmds and "--label" in run_cmds[0] and "category=deep-low" in run_cmds[0]
    assert "omo_owner=agy-omo" in run_cmds[0]
    lanes_doc = json.loads((surf / "_hc_lanes.json").read_text(encoding="utf-8"))
    assert lanes_doc["lanes"]["t99"]["category"] == "deep-low"
    assert lanes_doc["lanes"]["t99"]["model"] == "gpt-6.2-sol (medium)"


def test_narrow_width_wraps_task_rows_without_clipping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = tmp_path / "surface"
    surf.mkdir()
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    statusline_prefs.save_prefs({**statusline_prefs.load_prefs(), "show_subagents": True})  # opt in to native subagent rows
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)

    cid = "conv-narrow"
    now = time.time()
    (surf / "_hc_lanes.json").write_text(
        json.dumps(
            {
                "lanes": {
                    "t1zg": {
                        "lane_id": "t1zg",
                        "name": "r10g-critic-c-male",
                        "category": "gate-reviewer",
                        "model": "gpt-6.2-astra (high)",
                        "machine": "local",
                        "status": "working",
                        "activity": "검토하고 승인 여부 보고하고 최종 결과 정리",
                        "started_at": now - 64,
                        "ts": now,
                        "conv_id": cid,
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    cdir = surf / hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24]
    cdir.mkdir(parents=True)
    (cdir / "active_todos.json").write_text(
        json.dumps(
            {
                "ts": now,
                "incomplete_count": 1,
                "total": 2,
                "incomplete_json": json.dumps(
                    [{"title": "상태표시줄 좁은 화면에서 태스크 줄바꿈 및 열 너비 계산 수정", "status": "in_progress"}]
                ),
            }
        ),
        encoding="utf-8",
    )
    dag_dir = tmp_path / ".omo" / "dags" / "runs"
    dag_dir.mkdir(parents=True)
    (dag_dir / "dag-narrow.json").write_text(
        json.dumps(
            {
                "name": "narrow-check-dag",
                "status": "running",
                "conv_id": cid,
                "nodes": {
                    "audit-step": {
                        "status": "running",
                        "route": "deep-high",
                        "model": "gpt-6.2-astra",
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    payload_base = {
        "cwd": str(tmp_path),
        "conversation_id": cid,
        "quota": {},
        "subagents": [
            {
                "name": "multimodal-looker",
                "model": "Gemini 4 Hydrogen (High)",
                "role": "Blind Critic A R10g Male 검토",
                "status": "running",
            }
        ],
    }

    for width in (55, 70, 85, 100):
        avail = width - 2
        out = statusline.render({**payload_base, "terminal_width": width})
        assert "……" not in out
        for line in out.splitlines():
            assert statusline_prefs.vis_width(line) <= avail, f"width={width}: line too wide: {line!r}"
        for expected in (
            "gate-reviewer",
            "gpt-6.2-astra (high)",
            "working",
            "t1zg",
            "multimodal-looker",
            "Gemini 4 Hydrogen (High)",
            "running",
            "검토하고",
            "최종 결과 정리",
            "상태표시줄",
        ):
            assert expected in out, f"width={width} missing {expected!r} in:\n{out}"

    wide_out = statusline.render({**payload_base, "terminal_width": 180})
    assert "multimodal-looker · Gemini 4 Hydrogen (High) · Blind Critic A R10g Male 검토 · running" in wide_out
    assert "r10g-critic-c-male: 검토하고 승인 여부 보고하고 최종 결과 정리 · gate-reviewer · gpt-6.2-astra (high) · working · t1zg" in wide_out


def test_statusline_monotonic_animation_debounce_and_no_frame_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import statusline_anim  # noqa: PLC0415
    import statusline_hc_format  # noqa: PLC0415
    import statusline_omo  # noqa: PLC0415

    surf = tmp_path / "surface"
    surf.mkdir()
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)

    # Idle session skips anim_state.json creation entirely
    assert statusline_hc_format.next_anim_frames(str(surf), "conv-idle", 1000.0, need_spin=False, need_ulw=False) == (0, 0)
    idle_hash = hashlib.sha256(b"conv-idle").hexdigest()[:24]
    assert not (surf / idle_hash / "anim_state.json").exists()

    assert statusline_hc_format.SPIN_DEBOUNCE_SEC == 0.06
    assert statusline_hc_format.ULW_DEBOUNCE_SEC == 0.10

    cid = "conv-anim-seq"
    t0 = 1_700_000_000.0
    assert statusline_anim.next_smooth_phase(str(surf), cid, t0, active=True, anim_style="smooth") == 0
    assert statusline_hc_format.next_anim_frames(str(surf), cid, t0, need_spin=True, need_ulw=True) == (0, 0)
    # Burst within spin & ulw debounce holds both frames
    assert statusline_hc_format.next_anim_frames(str(surf), cid, t0 + 0.04, need_spin=True, need_ulw=True) == (0, 0)
    # >= 0.06s & < 0.10s advances spin by +1 while holding ulw
    assert statusline_hc_format.next_anim_frames(str(surf), cid, t0 + 0.07, need_spin=True, need_ulw=True) == (1, 0)
    # Long pause advances both channels by strictly +1 (zero frame skip) while preserving phase keys
    assert statusline_hc_format.next_anim_frames(str(surf), cid, t0 + 5.00, need_spin=True, need_ulw=True) == (2, 1)
    # Backward clock skew still steps +1 without freezing
    assert statusline_hc_format.next_anim_frames(str(surf), cid, t0 + 4.00, need_spin=True, need_ulw=True) == (3, 2)
    saved_anim = json.loads((surf / hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24] / "anim_state.json").read_text(encoding="utf-8"))
    assert "phase" in saved_anim and "phase_ts" in saved_anim

    # End-to-end render_omo_lines across irregular intervals steps sequentially with zero skips
    e2e_cid = "conv-anim-e2e"
    cdir = surf / hashlib.sha256(e2e_cid.encode("utf-8")).hexdigest()[:24]
    cdir.mkdir(parents=True)
    (cdir / "ultrawork_armed.json").write_text(json.dumps({"armed": True}), encoding="utf-8")
    payload = {
        "cwd": str(tmp_path),
        "conversation_id": e2e_cid,
        "subagents": [{"name": "explore", "model": "Gemini 4 Hydrogen", "role": "scan", "status": "running"}],
    }
    ts_seq = [t0, t0 + 0.04, t0 + 0.07, t0 + 4.50, t0 + 9.00]
    idx_ref = {"i": 0}
    monkeypatch.setattr(statusline_omo.time, "time", lambda: ts_seq[idx_ref["i"]])

    observed_spins: list[str] = []
    observed_ulws: list[str] = []
    for i in range(len(ts_seq)):
        idx_ref["i"] = i
        out = "\n".join(statusline_omo.render_omo_lines(payload, width=120, show_subagents=True))
        sp = next(ch for ch in statusline_omo.SPINNERS if f"{ch} explore" in out)
        uw = next(fr for fr in statusline_prefs.ULW_FRAMES if fr in out)
        observed_spins.append(sp)
        observed_ulws.append(uw)

    assert observed_spins == [
        statusline_omo.SPINNERS[0],
        statusline_omo.SPINNERS[0],
        statusline_omo.SPINNERS[1],
        statusline_omo.SPINNERS[2],
        statusline_omo.SPINNERS[3],
    ]
    assert observed_ulws == [
        statusline_prefs.ULW_FRAMES[0],
        statusline_prefs.ULW_FRAMES[0],
        statusline_prefs.ULW_FRAMES[0],
        statusline_prefs.ULW_FRAMES[1],
        statusline_prefs.ULW_FRAMES[2],
    ]

    # Line-1 WORKING spinner cycles cleanly past PHASE_MOD=8 wrap with zero glitch
    wrap_cid = "conv-anim-wrap"
    cur_ts = {"t": t0}
    monkeypatch.setattr(statusline_omo.time, "time", lambda: cur_ts["t"])
    wrap_spins: list[str] = []
    for step in range(12):
        cur_ts["t"] = t0 + step * 0.25
        rendered = statusline.render({"terminal_width": 120, "conversation_id": wrap_cid, "cwd": str(tmp_path), "agent_state": "working"})
        wrap_spins.append(rendered.splitlines()[0].split()[0])
    assert wrap_spins == [statusline_omo.SPINNERS[i % len(statusline_omo.SPINNERS)] for i in range(12)]


def test_statusline_dedupes_native_subagents_by_default_and_allows_opt_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import statusline_ctl  # noqa: PLC0415

    surf = tmp_path / "surface"
    surf.mkdir()
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)

    cid = "conv-dedup-sub"
    (surf / "_hc_lanes.json").write_text(
        json.dumps({"lanes": {"t21q": {"lane_id": "t21q", "conv_id": cid, "category": "unspecified-high", "model": "claude-opus", "task": "Verify pelvis", "status": "working", "ts": time.time()}}}),
        encoding="utf-8",
    )
    payload = {
        "terminal_width": 120,
        "conversation_id": cid,
        "cwd": str(tmp_path),
        "subagents": [{"name": "explore", "model": "Gemini 4 Hydrogen", "role": "Native subagent task", "status": "running"}],
    }
    default_out = statusline.render(payload)
    assert "Native subagent task" not in default_out
    assert "sub 1" not in default_out
    assert "Verify pelvis" in default_out and "hc 1" in default_out

    assert statusline_ctl.run_cli(["set", "show_subagents=on", "--no-fleet"]) == 0
    opted_in_out = statusline.render(payload)
    assert "Native subagent task" in opted_in_out
    assert "Verify pelvis" in opted_in_out


def test_statusline_displays_agy_account_and_supports_toggle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import statusline_ctl  # noqa: PLC0415
    import statusline_quota_fleet as qf  # noqa: PLC0415
    import statusline_quota_probes as qp  # noqa: PLC0415

    acct_cache = tmp_path / "agy-account.json"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_AGY_ACCOUNT_CACHE_PATH", str(acct_cache))
    monkeypatch.setenv("NO_COLOR", "1")

    assert qf.parse_agy_account_output("Signed in as tester@example.com (Google OAuth).\n") == ("tester@example.com", "Google OAuth")
    assert qf.parse_agy_account_output("Not signed in.\n") is None

    monkeypatch.setattr(qp, "_find_bin", lambda name: "/usr/bin/agy" if name == "agy" else None)
    monkeypatch.setattr(
        qp.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["agy", "login", "--status"], 0, "Signed in as tester@example.com (Google OAuth).\n", ""),
    )
    probed = qp.probe_agy_account(write_cache=True)
    assert probed is not None and probed["signed_in"] is True and probed["account"] == "tester@example.com"
    assert acct_cache.is_file()

    payload = {
        "terminal_width": 120,
        "agent_state": "idle",
        "quota": {"gemini-weekly": {"remaining_fraction": 0.85, "reset_in_seconds": 86400}},
    }
    out = statusline.render(payload)
    assert "agy tester@example.com" in out and "G7d 85%" in out

    # Narrow terminal truncates long emails cleanly without crashing
    acct_cache.write_text(json.dumps({"ts": time.time(), "signed_in": True, "account": "very.long.account.name@example.org"}), encoding="utf-8")
    narrow_out = statusline.render({**payload, "terminal_width": 60})
    assert "agy very.long.account.n…" in narrow_out

    # Toggle off via CLI shorthand & back on
    assert statusline_ctl.run_cli(["account", "--no-fleet"]) == 0
    assert statusline_prefs.load_prefs()["show_account"] is False
    assert "agy very.long" not in statusline.render(payload)
    assert statusline_ctl.run_cli(["account", "on", "--no-fleet"]) == 0
    assert statusline_prefs.load_prefs()["show_account"] is True

    # Signed-out probe clears cached account display
    monkeypatch.setattr(
        qp.subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["agy", "login", "--status"], 1, "Not signed in.\n", ""),
    )
    logged_out = qp.probe_agy_account(write_cache=True)
    assert logged_out is not None and logged_out["signed_in"] is False
    assert "agy " not in statusline.render(payload)

