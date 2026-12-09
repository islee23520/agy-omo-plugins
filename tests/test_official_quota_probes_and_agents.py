from __future__ import annotations

import json
import os
import stat
import subprocess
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

import doctor  # noqa: E402
import statusline  # noqa: E402
import statusline_ctl  # noqa: E402
import statusline_other_agents  # noqa: E402
import statusline_prefs  # noqa: E402
import statusline_quota_cache as qc  # noqa: E402
import statusline_quota_probes as qp  # noqa: E402


def _write_exec(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return path


def test_codex_app_server_probe_cache_precedence_and_nonblocking_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    future_reset = int(time.time()) + 259200
    fake_codex = _write_exec(
        fake_bin / "codex",
        f"""#!{sys.executable}
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("id") == 1:
        print(json.dumps({{"id": 1, "result": {{"userAgent": "codex-fake"}}}}), flush=True)
    elif msg.get("id") == 2:
        print(json.dumps({{"id": 2, "result": {{
            "accountId": "secret-should-not-be-cached",
            "rateLimits": {{
                "limitId": "codex",
                "planType": "pro",
                "primary": {{"usedPercent": 24, "windowDurationMins": 10080, "resetsAt": {future_reset}}},
                "secondary": None,
            }},
        }}}}), flush=True)
        break
""",
    )
    codex_cache = tmp_path / "codex-rate-limits.json"
    monkeypatch.setenv("OMO_CODEX_RATE_LIMITS_PATH", str(codex_cache))
    monkeypatch.setattr(qp, "_find_bin", lambda name: str(fake_codex) if name == "codex" else None)

    rl = qp.probe_codex_rate_limits(timeout=5.0, write_cache=True)
    assert rl is not None
    assert rl["primary"]["used_percent"] == 24.0
    assert rl["primary"]["window_minutes"] == 10080.0
    cached_raw = json.loads(codex_cache.read_text(encoding="utf-8"))
    assert cached_raw["source"] == "codex-app-server"
    assert cached_raw["plan_type"] == "pro"
    assert "accountId" not in json.dumps(cached_raw)

    # Fresh app-server cache beats stale 2-day-old rollout file (90% stale vs 76% live)
    cdx_home = tmp_path / "codex_home"
    sess_dir = cdx_home / "sessions" / "2026" / "12" / "07"
    sess_dir.mkdir(parents=True)
    rollout = sess_dir / "rollout-old.jsonl"
    rollout.write_text(
        json.dumps({"payload": {"rate_limits": {"primary": {"used_percent": 10.0, "window_minutes": 10080, "resets_at": future_reset}}}}) + "\n",
        encoding="utf-8",
    )
    stale_mt = time.time() - 172800
    os.utime(rollout, (stale_mt, stale_mt))

    rpath = tmp_path / "readiness.json"
    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": True}, "claude": {"usable": False}}, "cooldowns": {}}), encoding="utf-8")
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(rpath))
    monkeypatch.setenv("OMO_CODEX_HOME", str(cdx_home))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("NO_COLOR", "1")

    rendered = statusline.render({"terminal_width": 120, "quota": {}})
    assert "codex 7d 76%" in rendered and "codex 7d 90%" not in rendered

    # Newer rollout file (written after cache ts) takes immediate precedence until next refresh
    rollout.write_text(
        json.dumps({"payload": {"rate_limits": {"primary": {"used_percent": 35.0, "window_minutes": 10080, "resets_at": future_reset}}}}) + "\n",
        encoding="utf-8",
    )
    future_mt = time.time() + 5
    os.utime(rollout, (future_mt, future_mt))
    assert "codex 7d 65%" in statusline.render({"terminal_width": 120, "quota": {}})

    # Non-blocking background refresh honors TTL + cooldown lock dedup
    spawned: list[list[str]] = []
    monkeypatch.setenv("OMO_ALLOW_BG_PROBE_IN_TEST", "1")
    monkeypatch.setattr(qc.subprocess, "Popen", lambda cmd, **_kw: spawned.append(list(cmd)))
    now = time.time()
    assert qc.maybe_spawn_codex_refresh(now, ttl=120.0, cooldown=60.0) is False
    assert spawned == []

    # Expire cache ts -> spawns once, then immediate second call hits lock cooldown
    cached_raw["ts"] = now - 300.0
    codex_cache.write_text(json.dumps(cached_raw), encoding="utf-8")
    assert qc.maybe_spawn_codex_refresh(now, ttl=120.0, cooldown=60.0) is True
    assert len(spawned) == 1 and "--codex" in spawned[0]
    assert qc.maybe_spawn_codex_refresh(now + 1.0, ttl=120.0, cooldown=60.0) is False
    assert len(spawned) == 1


def test_claude_statusline_bridge_rate_limits_chaining_and_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    claude_cache = tmp_path / "claude-rate-limits.json"
    chain_cfg = tmp_path / "claude-chain.json"
    bridge_py = STATUSLINE_DIR / "claude_statusline_bridge.py"
    r_5h = int(time.time()) + 7200
    r_7d_iso = time.strftime("%Y-%m-%dT%H:%M:%S.123456Z", time.gmtime(time.time() + 345600))

    env = dict(
        os.environ,
        OMO_CLAUDE_RATE_LIMITS_PATH=str(claude_cache),
        OMO_CLAUDE_STATUSLINE_CHAIN_PATH=str(chain_cfg),
    )
    # 1. Valid Claude Code statusLine payload writes cache (both epoch int and ISO-8601 string)
    payload = {
        "model": {"id": "claude-opus-4-6"},
        "rate_limits": {
            "five_hour": {"used_percentage": 26.4, "resets_at": r_5h},
            "seven_day": {"used_percentage": 38.2, "resets_at": r_7d_iso},
        },
    }
    res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(bridge_py)],
        input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=10,
    )
    assert res.returncode == 0
    assert claude_cache.is_file()

    # 2. Pre-response / /clear tick without rate_limits does NOT clobber cached snapshot
    res_empty = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(bridge_py)],
        input=json.dumps({"model": {"id": "claude-opus-4-6"}}), env=env, capture_output=True, text=True, timeout=10,
    )
    assert res_empty.returncode == 0
    saved = json.loads(claude_cache.read_text(encoding="utf-8"))
    assert saved["seven_day"]["used_percentage"] == 38.2 and saved["five_hour"]["used_percentage"] == 26.4

    # 3. Render honors weekly / 5h / all / bar_width / show_reset
    rpath = tmp_path / "readiness.json"
    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": False}, "claude": {"usable": True}}, "cooldowns": {}}), encoding="utf-8")
    cld_home = tmp_path / "claude_home"
    (cld_home / "projects" / "demo").mkdir(parents=True)
    (cld_home / "projects" / "demo" / "s.jsonl").write_text(
        json.dumps({"message": {"usage": {"input_tokens": 50000, "output_tokens": 10000}}}) + "\n", encoding="utf-8"
    )
    monkeypatch.setenv("OMO_CLAUDE_RATE_LIMITS_PATH", str(claude_cache))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(rpath))
    monkeypatch.setenv("OMO_CLAUDE_HOME", str(cld_home))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("NO_COLOR", "1")

    out_weekly = statusline.render({"terminal_width": 120, "quota": {}})
    assert "claude 7d 62% ███░░" in out_weekly and "claude 5h" not in out_weekly

    statusline_prefs.save_prefs({"quota_mode": "bars", "quota_window": "all"})
    out_all = statusline.render({"terminal_width": 120, "quota": {}})
    assert "claude 5h 74% ████░" in out_all and "7d 62% ███░░" in out_all

    statusline_prefs.save_prefs({"quota_mode": "bars", "quota_window": "5h", "show_reset": False})
    out_5h = statusline.render({"terminal_width": 120, "quota": {}})
    assert "claude 5h 74% ████░" in out_5h and "7d" not in out_5h and "1h" not in out_5h and "2h" not in out_5h

    # 4. Existing user statusLine chaining forwards stdin & relays stdout; self-chain blocked
    chain_cfg.write_text(json.dumps({"command": f'"{sys.executable}" -c "import sys, json; d=json.loads(sys.stdin.read()); print(\'USER:\' + d[\'model\'][\'id\'])"'}), encoding="utf-8")
    res_chain = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(bridge_py)],
        input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=10,
    )
    assert res_chain.returncode == 0
    assert res_chain.stdout.strip() == "USER:claude-opus-4-6"

    chain_cfg.write_text(json.dumps({"command": "python3 claude_statusline_bridge.py"}), encoding="utf-8")
    res_guard = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(bridge_py)],
        input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=10,
    )
    assert res_guard.returncode == 0 and res_guard.stdout == ""

    # 5. Missing/expired bridge snapshot falls back cleanly to local jsonl token sum
    claude_cache.unlink()
    statusline_prefs.save_prefs({"quota_mode": "bars", "quota_window": "weekly"})
    assert "claude 7d 60k" in statusline.render({"terminal_width": 120, "quota": {}})


def test_agy_usage_cli_probe_fallback_and_sl_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    r_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 259200))
    agy_payload = {
        "status": "SUCCESS",
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {"name": "Gemini", "buckets": [
                        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.41, "reset_time": r_iso},
                        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.99, "reset_time": r_iso},
                    ]},
                    {"name": "3P", "buckets": [
                        {"id": "3p-weekly", "window": "weekly", "remaining_fraction": 0.88, "reset_time": r_iso},
                    ]},
                ]
            },
        },
    }
    fake_agy = _write_exec(fake_bin / "agy", f"#!{sys.executable}\nimport json\nprint(json.dumps({agy_payload!r}))\n")
    agy_cache = tmp_path / "agy-usage.json"
    monkeypatch.setenv("OMO_AGY_USAGE_CACHE_PATH", str(agy_cache))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(qp, "_find_bin", lambda name: str(fake_agy) if name == "agy" else None)

    assert statusline_ctl.run_cli(["refresh", "--json"]) == 0
    out_cli = json.loads(capsys.readouterr().out)
    assert out_cli["ok"] is True and "agy=ok" in out_cli["message"]
    assert agy_cache.is_file()

    # Empty stdin quota falls back to official cached `agy usage --json` buckets
    fallback_rendered = statusline.render({"terminal_width": 120, "quota": {}})
    assert "G7d 41% ██░░░" in fallback_rendered and "3P7d 88% ████░" in fallback_rendered

    # Live stdin quota always takes precedence over cache
    live_rendered = statusline.render({"terminal_width": 120, "quota": {"gemini-weekly": {"remaining_fraction": 0.77, "reset_in_seconds": 86400}}})
    assert "G7d 77%" in live_rendered and "G7d 41%" not in live_rendered


def test_other_installed_official_agents_detection_toggles_and_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    (fake_home / ".copilot" / "session-state" / "sess-1").mkdir(parents=True)
    (fake_home / ".copilot" / "session-state" / "sess-2").mkdir(parents=True)
    (fake_home / ".copilot" / "config.json").write_text("{}", encoding="utf-8")

    g_chats = fake_home / ".gemini" / "tmp" / "proj" / "chats"
    g_chats.mkdir(parents=True)
    (fake_home / ".gemini" / "settings.json").write_text("{}", encoding="utf-8")
    (g_chats / "session-1.json").write_text(
        json.dumps({"messages": [{"tokens": {"input": 30000, "output": 15000}}]}), encoding="utf-8"
    )

    (fake_home / ".cursor").mkdir(parents=True)
    (fake_home / ".cursor" / "cli-config.json").write_text("{}", encoding="utf-8")

    # opencode dir exists, but binary is NOT installed -> must NOT appear
    (fake_home / ".local" / "share" / "opencode" / "storage").mkdir(parents=True)

    cache_path = tmp_path / "other-agents.json"
    monkeypatch.setenv("OMO_OTHER_AGENTS_HOME", str(fake_home))
    monkeypatch.setenv("OMO_OTHER_AGENTS_BINS", "copilot,gemini,cursor-agent,amp")
    monkeypatch.setenv("OMO_OTHER_AGENTS_CACHE_PATH", str(cache_path))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("AMP_API_KEY", raising=False)

    # Default keeps extra agents hidden; opt-in via `toggle other` reveals installed configured/setup agents
    hidden = statusline.render({"terminal_width": 120, "quota": {}})
    for name in ("copilot", "gcli", "cursor", "amp", "opencode"):
        assert name not in hidden

    assert statusline_ctl.run_cli(["toggle", "other"]) == 0
    rendered = statusline.render({"terminal_width": 120, "quota": {}})
    assert "copilot 7d 2s" in rendered
    assert "gcli 7d 45k" in rendered
    assert "cursor ready" in rendered
    assert "amp setup" in rendered
    assert "opencode" not in rendered
    assert cache_path.is_file()

    # Dynamic toggles: individual agent + master `other` + master `agents`
    assert statusline_ctl.run_cli(["set", "cursor=off", "amp=off"]) == 0
    r2 = statusline.render({"terminal_width": 120, "quota": {}})
    assert "copilot 7d 2s" in r2 and "gcli 7d 45k" in r2 and "cursor" not in r2 and "amp" not in r2

    assert statusline_ctl.run_cli(["toggle", "gcli"]) == 0
    assert "gcli" not in statusline.render({"terminal_width": 120, "quota": {}})

    assert statusline_ctl.run_cli(["toggle", "other"]) == 0
    assert "copilot" not in statusline.render({"terminal_width": 120, "quota": {}})

    # Zero clipping even on narrow width when all agents enabled
    assert statusline_ctl.run_cli(["reset"]) == 0
    assert statusline_ctl.run_cli(["set", "other_agents=on"]) == 0
    for width in (48, 80, 120):
        avail = max(32, width - 2)
        out = statusline.render({"terminal_width": width, "quota": {}})
        for line in out.splitlines():
            assert statusline_prefs.vis_width(line) <= avail

    # Direct detect_other_agents cache reuse check
    assert "copilot" in statusline_other_agents.detect_other_agents()


def test_pull_claude_rate_limits_from_fleet_caches_freshest_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hc_fleet_transport  # noqa: PLC0415

    cld_rl = tmp_path / "claude-rate-limits.json"
    cld_home = tmp_path / "claude_home"
    cld_home.mkdir()
    (cld_home / ".credentials.json").write_text("{}", encoding="utf-8")
    now = time.time()
    fresher = {
        "ts": now - 10,
        "source": "claude-statusline",
        "seven_day": {"used_percentage": 38.0, "resets_at": now + 172800},
    }
    monkeypatch.setenv("OMO_CLAUDE_RATE_LIMITS_PATH", str(cld_rl))
    monkeypatch.setenv("OMO_CLAUDE_HOME", str(cld_home))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [{"name": "windows", "state": "connected"}, {"name": "down", "state": "disconnected"}])
    monkeypatch.setattr(
        hc_fleet_transport,
        "remote_read",
        lambda name, rel: json.dumps(fresher).encode("utf-8") if (name == "windows" and rel.endswith("claude-rate-limits.json")) else None,
    )

    pulled = qp.pull_claude_rate_limits_from_fleet(write_cache=True)
    assert pulled is not None and pulled["seven_day"]["used_percentage"] == 38.0
    assert cld_rl.is_file()
    out = statusline.render({"terminal_width": 120, "quota": {}})
    assert "claude 7d 62%" in out


def test_doctor_required_scripts_includes_round1_modules() -> None:
    for mod in ("init_deep_drift", "omo_comment_checker", "omo_config_audit"):
        assert mod in doctor.REQUIRED_SCRIPTS
        assert (SCRIPTS_DIR / f"{mod}.py").is_file()


def test_codex_probe_timeout_does_not_deadlock_and_empty_rollout_cannot_override_fresh_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Hanging codex app-server must terminate cleanly without deadlocking on stdout.close()
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    hanging_codex = _write_exec(fake_bin / "codex", f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
    monkeypatch.setattr(qp, "_find_bin", lambda name: str(hanging_codex) if name == "codex" else None)
    t0 = time.monotonic()
    assert qp.probe_codex_rate_limits(timeout=1.0, write_cache=False) is None
    assert (time.monotonic() - t0) < 4.5

    # 2. Empty `rateLimits` dict falls back to `rateLimitsByLimitId`
    fut = int(time.time()) + 200000
    by_id_codex = _write_exec(
        fake_bin / "codex-by-id",
        f"""#!{sys.executable}
import json, sys
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("id") == 2:
        print(json.dumps({{"id": 2, "result": {{
            "rateLimits": {{}},
            "rateLimitsByLimitId": {{"codex": {{"primary": {{"usedPercent": 33, "windowDurationMins": 10080, "resetsAt": {fut}}}}}}},
        }}}}), flush=True)
        break
""",
    )
    monkeypatch.setattr(qp, "_find_bin", lambda name: str(by_id_codex) if name == "codex" else None)
    rl = qp.probe_codex_rate_limits(timeout=4.0, write_cache=False)
    assert rl is not None and rl["primary"]["used_percent"] == 33.0

    # 3. Newer empty rollout file must NOT cause fallback to an older stale rollout file over fresh cache
    now = time.time()
    cpath = tmp_path / "codex-rate-limits.json"
    cpath.write_text(
        json.dumps({"ts": now - 30.0, "source": "codex-app-server", "rate_limits": {"primary": {"used_percent": 24.0, "window_minutes": 10080, "resets_at": fut}}}),
        encoding="utf-8",
    )
    cdx_home = tmp_path / "codex_home"
    d_old = cdx_home / "sessions" / "2026" / "12" / "07"
    d_new = cdx_home / "sessions" / "2026" / "12" / "09"
    d_old.mkdir(parents=True)
    d_new.mkdir(parents=True)
    f_old = d_old / "rollout-old.jsonl"
    f_new = d_new / "rollout-new.jsonl"
    f_old.write_text(json.dumps({"payload": {"rate_limits": {"primary": {"used_percent": 10.0, "window_minutes": 10080, "resets_at": fut}}}}) + "\n", encoding="utf-8")
    os.utime(f_old, (now - 172800, now - 172800))
    f_new.write_text(json.dumps({"type": "session_meta", "payload": {"id": "new-no-rl"}}) + "\n", encoding="utf-8")
    os.utime(f_new, (now - 5, now - 5))

    rpath = tmp_path / "readiness.json"
    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": True}, "claude": {"usable": False}}, "cooldowns": {}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CODEX_RATE_LIMITS_PATH", str(cpath))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(rpath))
    monkeypatch.setenv("OMO_CODEX_HOME", str(cdx_home))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("NO_COLOR", "1")
    rendered = statusline.render({"terminal_width": 120, "quota": {}})
    assert "codex 7d 76%" in rendered and "codex 7d 90%" not in rendered


def test_agy_preview_precedence_bg_refresh_lowercase_z_and_finite_guards(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    now = time.time()
    # Lowercase 'z' ISO timestamp parses cleanly; non-finite floats are safely rejected
    assert qc.parse_epoch("2026-12-12T21:52:08z") is not None
    assert qc.parse_epoch(float("inf")) is None
    assert qc.parse_epoch(float("nan")) is None

    # Fresher agy-usage.json beats older statusline-last.json in preview_payload()
    snap_path = tmp_path / "statusline-last.json"
    agy_cache = tmp_path / "agy-usage.json"
    snap_path.write_text(json.dumps({"ts": now - 3600.0, "quota": {"gemini-weekly": {"remaining_fraction": 0.85, "reset_in_seconds": 90000}}, "context_window": {"used_percentage": 19}}), encoding="utf-8")
    agy_cache.write_text(json.dumps({"ts": now, "source": "agy-usage-cli", "quota": {"gemini-weekly": {"remaining_fraction": 0.40, "reset_time": time.strftime("%Y-%m-%dT%H:%M:%Sz", time.gmtime(now + 86400))}}}), encoding="utf-8")
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap_path))
    monkeypatch.setenv("OMO_AGY_USAGE_CACHE_PATH", str(agy_cache))
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("NO_COLOR", "1")

    pv = qp.preview_payload()
    assert pv["quota"]["gemini-weekly"]["remaining_fraction"] == 0.40
    assert pv["context_window"]["used_percentage"] == 19

    # Background agy refresh triggers ONLY when stdin quota is empty and cache is stale
    spawned: list[list[str]] = []
    monkeypatch.setenv("OMO_ALLOW_BG_PROBE_IN_TEST", "1")
    monkeypatch.setattr(qc.subprocess, "Popen", lambda cmd, **_kw: spawned.append(list(cmd)))
    agy_cache.write_text(json.dumps({"ts": now - 600.0, "quota": {"gemini-weekly": {"remaining_fraction": 0.40}}}), encoding="utf-8")
    statusline.render({"terminal_width": 120, "quota": {"gemini-weekly": {"remaining_fraction": 0.77, "reset_in_seconds": 86400}}})
    assert spawned == []
    statusline.render({"terminal_width": 120, "quota": {}})
    assert len(spawned) == 1 and "--agy" in spawned[0]

    # `sl refresh --json` includes detailed `refresh` block, and `sl sync` materializes missing prefs file
    monkeypatch.setattr(qp, "refresh_all", lambda: {"codex": True, "agy": True, "codex_rate_limits": {}, "agy_quota_buckets": ["gemini-weekly"]})
    assert statusline_ctl.run_cli(["refresh", "--json"]) == 0
    ref_out = json.loads(capsys.readouterr().out)
    assert ref_out["refresh"]["agy_quota_buckets"] == ["gemini-weekly"]

    fresh_prefs = tmp_path / "fresh-prefs.json"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(fresh_prefs))
    assert statusline_ctl.run_cli(["sync", "--no-fleet", "--json"]) == 0
    capsys.readouterr()
    assert fresh_prefs.is_file()
