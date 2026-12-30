from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE_DIR = REPO_ROOT / "statusline"
if str(STATUSLINE_DIR) not in sys.path:
    sys.path.insert(0, str(STATUSLINE_DIR))

import statusline  # noqa: E402
import statusline_quota_cache as qc  # noqa: E402
import statusline_quota_fleet as qf  # noqa: E402
import statusline_quota_probes as qp  # noqa: E402


def test_expired_codex_rollout_ignored_and_future_reset_cache_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cdx_home = tmp_path / "codex_home"
    cdx_sess = cdx_home / "sessions" / "2026" / "12" / "10"
    cdx_sess.mkdir(parents=True)
    (cdx_home / "auth.json").write_text('{"token":"x"}', encoding="utf-8")
    now = time.time()
    (cdx_sess / "rollout-old.jsonl").write_text(
        json.dumps({"payload": {"rate_limits": {"primary": {"used_percent": 52.0, "window_minutes": 10080, "resets_at": now - 3600}}}}) + "\n",
        encoding="utf-8",
    )
    rl_cache = tmp_path / "codex-rate-limits.json"
    rpath = tmp_path / "readiness.json"
    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": True}}, "cooldowns": {}}), encoding="utf-8")

    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(rpath))
    monkeypatch.setenv("OMO_CODEX_HOME", str(cdx_home))
    monkeypatch.setenv("OMO_CODEX_RATE_LIMITS_PATH", str(rl_cache))
    monkeypatch.setenv("OMO_AGY_USAGE_CACHE_PATH", str(tmp_path / "missing-agy.json"))
    monkeypatch.setenv("NO_COLOR", "1")

    # With only an expired rollout file and no cache, statusline must NOT fabricate "codex 7d 100%"
    out_no_cache = statusline.render({"terminal_width": 120, "quota": {}})
    assert "codex 7d 100%" not in out_no_cache
    assert "codex ready" in out_no_cache

    # With a 2-hour-old cache whose resets_at is still in the future, cache must be kept (not discarded at 1800s)
    rl_cache.write_text(
        json.dumps({
            "ts": now - 7200.0,
            "source": "codex-app-server",
            "rate_limits": {"primary": {"used_percent": 46.0, "window_minutes": 10080.0, "resets_at": now + 360000.0}},
        }),
        encoding="utf-8",
    )
    out_with_cache = statusline.render({"terminal_width": 120, "quota": {}})
    assert "codex 7d 54%" in out_with_cache
    assert "100%" not in out_with_cache


def test_agy_cache_kept_while_future_reset_and_live_payload_persisted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    agy_cache = tmp_path / "agy-usage.json"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "prefs.json"))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_AGY_USAGE_CACHE_PATH", str(agy_cache))
    monkeypatch.setenv("NO_COLOR", "1")

    agy_cache.write_text(
        json.dumps({
            "ts": now - 5400.0,
            "source": "agy-usage-cli",
            "quota": {
                "gemini-weekly": {"remaining_fraction": 0.65, "reset_time": "2099-01-01T00:00:00Z"},
            },
        }),
        encoding="utf-8",
    )
    loaded = qc.load_cached_agy_quota(now, trigger_refresh=False)
    assert loaded is not None and "gemini-weekly" in loaded

    # Live statusline payload quota persists when cache is missing/stale
    monkeypatch.setenv("OMO_ALLOW_LIVE_AGY_PERSIST_IN_TEST", "1")
    agy_cache.unlink()
    rendered = statusline.render({
        "terminal_width": 120,
        "quota": {"gemini-weekly": {"remaining_fraction": 0.72, "reset_time": "2099-01-01T00:00:00Z"}},
    })
    assert "G7d 72%" in rendered
    assert agy_cache.is_file()
    saved = json.loads(agy_cache.read_text(encoding="utf-8"))
    assert saved["source"] == "agy-statusline-payload"
    assert saved["quota"]["gemini-weekly"]["remaining_fraction"] == 0.72


def test_statusline_cli_emits_no_blank_line_when_render_empty(tmp_path: Path) -> None:
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "OMO_STATUSLINE_PREFS_PATH": str(tmp_path / "prefs.json"),
        "OMO_AGENT_READINESS_PATH": str(tmp_path / "missing.json"),
        "OMO_CODEX_RATE_LIMITS_PATH": str(tmp_path / "missing-codex.json"),
        "OMO_CLAUDE_RATE_LIMITS_PATH": str(tmp_path / "missing-claude.json"),
        "OMO_AGY_USAGE_CACHE_PATH": str(tmp_path / "missing-agy.json"),
    }
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(STATUSLINE_DIR / "statusline.py")],
        input=b"{}",
        capture_output=True,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 0
    assert proc.stdout == b""
    assert proc.stderr == b""


def test_pull_codex_rate_limits_from_fleet_selects_freshest_active_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    rl_cache = tmp_path / "codex-rate-limits.json"
    monkeypatch.setenv("OMO_CODEX_RATE_LIMITS_PATH", str(rl_cache))

    fake_files: Dict[str, bytes] = {
        "expired-host": json.dumps({
            "ts": now - 10.0,
            "source": "codex-app-server",
            "rate_limits": {"primary": {"used_percent": 99.0, "window_minutes": 10080.0, "resets_at": now - 60.0}},
        }).encode("utf-8"),
        "older-valid": json.dumps({
            "ts": now - 300.0,
            "source": "codex-app-server",
            "rate_limits": {"primary": {"used_percent": 30.0, "window_minutes": 10080.0, "resets_at": now + 100000.0}},
        }).encode("utf-8"),
        "freshest-valid": json.dumps({
            "ts": now - 50.0,
            "source": "codex-app-server",
            "plan_type": "pro",
            "rate_limits": {"primary": {"used_percent": 46.0, "window_minutes": 10080.0, "resets_at": now + 200000.0}},
        }).encode("utf-8"),
    }

    class FakeTransport:
        class FleetDeployError(Exception):
            pass

        @staticmethod
        def list_machines() -> List[Dict[str, Any]]:
            return [
                {"name": "expired-host", "state": "connected"},
                {"name": "older-valid", "state": "connected"},
                {"name": "freshest-valid", "state": "connected"},
                {"name": "offline", "state": "disconnected"},
            ]

        @staticmethod
        def remote_read(name: str, rel_path: str) -> bytes | None:
            return fake_files.get(name) if "codex-rate-limits.json" in rel_path else None

    monkeypatch.setitem(sys.modules, "hc_fleet_transport", FakeTransport)

    pulled = qf.pull_codex_rate_limits_from_fleet(write_cache=True, now=now)
    assert pulled is not None
    assert pulled["primary"]["used_percent"] == 46.0
    saved = json.loads(rl_cache.read_text(encoding="utf-8"))
    assert saved["plan_type"] == "pro"
    assert saved["rate_limits"]["primary"]["used_percent"] == 46.0


def test_find_bin_and_extra_bin_dirs_include_xdg_and_windows_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_state_bin = tmp_path / ".local" / "state" / "custom-distro" / "agent-accounts" / "bin"
    fake_state_bin.mkdir(parents=True)
    monkeypatch.setenv("AGY_EXTRA_BIN_DIRS", str(tmp_path / "env-bin"))
    posix_dirs = qf.extra_bin_dirs(False, str(tmp_path))
    assert str(fake_state_bin) in posix_dirs
    assert str(tmp_path / "env-bin") in posix_dirs

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "LocalAppData"))
    monkeypatch.setenv("APPDATA", str(tmp_path / "Roaming"))
    winget_agy = tmp_path / "LocalAppData" / "Microsoft" / "WinGet" / "Packages" / "Google.AntigravityCLI_1.5.32"
    winget_agy.mkdir(parents=True)
    win_dirs = qf.extra_bin_dirs(True, str(tmp_path))
    assert str(tmp_path / "LocalAppData" / "Programs" / "OpenAI" / "Codex" / "bin") in win_dirs
    assert str(winget_agy) in win_dirs
    assert str(tmp_path / "env-bin") in win_dirs
    assert qp.pull_codex_rate_limits_from_fleet is qf.pull_codex_rate_limits_from_fleet
