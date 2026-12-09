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


def test_render_full_payload_includes_ctx_tok_quota_cost() -> None:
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
    assert "Ctx" in out
    assert "15%" in out
    assert "30k/200k" in out
    assert "Tok" in out
    assert "25k↑/5k↓" in out
    assert "12k⚡" in out
    assert "G5h" in out
    assert "88%" in out
    assert "2h5m" in out
    assert "G7d" in out
    assert "2d0h" in out
    assert "3P5h" not in out
    assert "custom 42" in out
    assert "$1.25" in out
    assert "sub $0.40" in out


def test_render_narrow_and_missing_window_fallback() -> None:
    narrow = {
        "terminal_width": 80,
        "context_window": {"total_input_tokens": 4000, "total_output_tokens": 1000, "context_window_size": 0},
    }
    out = statusline.render(narrow)
    assert "Ctx" in out
    assert "--" in out
    assert "Tok" not in out


def test_statusline_cli_utf8_and_graceful_invalid_stdin() -> None:
    sample = {
        "terminal_width": 120,
        "context_window": {"total_input_tokens": 1200, "total_output_tokens": 300, "context_window_size": 100000},
        "cost": {"total_usd": 0.05},
    }
    res_ok = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(STATUSLINE_DIR / "statusline.py")],
        input=json.dumps(sample),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res_ok.returncode == 0
    assert "│" in res_ok.stdout
    assert "1.5%" in res_ok.stdout
    assert "$0.05" in res_ok.stdout

    res_bad = subprocess.run(
        [sys.executable, "-I", str(STATUSLINE_DIR / "statusline.py")],
        input="{not-json",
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
    assert "\u001b[1;38;2;" in rendered
    assert "ULTRAWORK·ULW-PLAN" in re.sub(r"\x1b\[[0-9;]*m", "", rendered)

    # Stale keyword (>30 min) is ignored; fresh cwd fallback works when conversation_id omitted
    kw_file.write_text(json.dumps({"keywords": "ULTRAWORK", "ts": time.time() - 3600}), encoding="utf-8")
    work = tmp_path / "proj"
    work.mkdir()
    cwd_hash = hashlib.sha256(str(work.resolve()).encode("utf-8")).hexdigest()[:12]
    cwd_file = surf / "_cwd_keywords" / f"{cwd_hash}.json"
    cwd_file.parent.mkdir(parents=True)
    cwd_file.write_text(json.dumps({"keywords": "HYPERPLAN", "ts": time.time()}), encoding="utf-8")

    rendered_cwd = statusline.render({"terminal_width": 120, "cwd": str(work), "context_window": {}})
    assert "HYPERPLAN" in re.sub(r"\x1b\[[0-9;]*m", "", rendered_cwd)


def test_pi_style_multiline_statusline_omo_indicators_and_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = tmp_path / "surface"
    surf.mkdir()
    mem_home = tmp_path / "mem"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(mem_home))
    monkeypatch.setenv("NO_COLOR", "1")

    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    omo = repo / ".omo"
    (omo / "plans").mkdir(parents=True)
    (omo / "plans" / "work.md").write_text("- [x] Done\n- [ ] Pending A\n- [ ] Pending B\n", encoding="utf-8")
    (omo / "boulder.json").write_text(json.dumps({"active_plan": ".omo/plans/work.md", "plan_name": "work", "status": "active"}), encoding="utf-8")
    (omo / "ulw-loop" / "conv-pi").mkdir(parents=True)
    (omo / "ulw-loop" / "conv-pi" / "goals.json").write_text(
        json.dumps({"driverStatus": "active", "goals": [{"id": "G001", "status": "in_progress", "title": "Ship OMO UI"}, {"id": "G002", "status": "pending", "title": "Deploy"}]}),
        encoding="utf-8",
    )
    (omo / "dags" / "runs").mkdir(parents=True)
    (omo / "dags" / "runs" / "build.json").write_text(
        json.dumps({"key": "build", "nodes": {"n1": {"status": "completed"}, "n2": {"status": "running"}}}),
        encoding="utf-8",
    )

    cid = "conv-pi"
    ck = hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24]
    (surf / ck).mkdir()
    (surf / ck / "active_todos.json").write_text(
        json.dumps({"incomplete_json": json.dumps([{"title": "Implement renderer", "status": "in_progress"}]), "incomplete_count": 1, "total": 2, "ts": time.time()}),
        encoding="utf-8",
    )
    (surf / ck / "resume_state.json").write_text(json.dumps({"memStepsSinceReflection": 4}), encoding="utf-8")
    (surf / "_hc_lanes.json").write_text(
        json.dumps({"lanes": {"t1": {"lane_id": "t1", "template": "codex-sol", "machine": "local", "status": "running", "started_at": time.time() - 12, "ts": time.time()}}}),
        encoding="utf-8",
    )

    # MemFS git repo + Kibitzer ledger matching repo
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
    assert "⚡ ultraworking" in lines[1] and "G001 0/2" in lines[1]
    assert "🪨 work 1/3" in lines[1] and "☑ 1/2" in lines[1]
    assert "sub:3/4" in lines[1] and "hc:1" in lines[1] and "dag:1" in lines[1] and "bg:2" in lines[1]
    assert "(+4)" in lines[1] and "kibitz:1" in lines[1]
    assert "+2 more" in lines[-1]

    # Isolated `-I` CLI execution imports statusline_omo from script directory cleanly
    payload_cli = dict(payload, subagents=payload["subagents"][:2])
    res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(STATUSLINE_DIR / "statusline.py")],
        input=json.dumps(payload_cli),
        env={**dict(__import__("os").environ), "OMO_SURFACE_BASE": str(surf), "OMO_MEMORY_HOME": str(mem_home), "NO_COLOR": "1"},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res.returncode == 0
    assert "ultraworking" in res.stdout and "dag:build 1/2" in res.stdout and "Implement renderer" in res.stdout
