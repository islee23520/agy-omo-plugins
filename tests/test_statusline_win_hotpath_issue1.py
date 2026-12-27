from __future__ import annotations

import builtins
import errno
import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = REPO_ROOT / "statusline"
for _p in (str(SCRIPTS_DIR), str(STATUSLINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import full_permissions as fp  # noqa: E402
import statusline  # noqa: E402
import statusline_anim  # noqa: E402
import statusline_ctl  # noqa: E402
import statusline_dash  # noqa: E402
import statusline_dynamic  # noqa: E402
import statusline_hc_lanes as hcl  # noqa: E402
import statusline_native_dedupe as dedupe  # noqa: E402
import statusline_other_agents as oa  # noqa: E402
import statusline_quota_cache as qc  # noqa: E402


def test_statusline_main_silences_broken_pipe_without_logging_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    err_log = tmp_path / "sl-err.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(err_log))
    monkeypatch.setattr(statusline, "render", lambda _d: "● READY")

    class _BrokenStdout:
        def write(self, _s: str) -> int:
            raise BrokenPipeError(errno.EPIPE, "Broken pipe")

        def flush(self) -> None:
            raise BrokenPipeError(errno.EPIPE, "Broken pipe")

    monkeypatch.setattr(sys, "stdin", io.StringIO('{"agent_state":"idle"}'))
    monkeypatch.setattr(sys, "stdout", _BrokenStdout())
    assert statusline.main() == 0
    assert not err_log.exists()

    class _WinClosedPipeStdout:
        def write(self, _s: str) -> int:
            raise OSError(errno.EINVAL, "Invalid argument")

        def flush(self) -> None:
            return None

    monkeypatch.setattr(sys, "stdin", io.StringIO('{"agent_state":"idle"}'))
    monkeypatch.setattr(sys, "stdout", _WinClosedPipeStdout())
    assert statusline.main() == 0
    assert not err_log.exists()

    proc = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-I", str(STATUSLINE_DIR / "statusline.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "AGY_OMO_ERROR_LOG_PATH": str(err_log)},
    )
    assert proc.stdout is not None and proc.stdin is not None and proc.stderr is not None
    proc.stdout.close()
    try:
        proc.stdin.write(b'{"agent_state":"idle","terminal_width":100}\n')
        proc.stdin.close()
    except OSError:
        pass
    rc = proc.wait(timeout=10)
    stderr_bytes = proc.stderr.read()
    proc.stderr.close()
    assert rc == 0
    assert stderr_bytes == b""
    assert not err_log.exists()


def test_statusline_hc_lanes_known_paths_before_which_and_idle_empty_ttl_backoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    local_app = tmp_path / "LocalAppData"
    hc_exe = local_app / "Programs" / "herdr-core" / "hc.exe"
    hc_exe.parent.mkdir(parents=True)
    hc_exe.write_text("", encoding="utf-8")

    with monkeypatch.context() as mp:
        mp.setattr(hcl.os, "name", "nt")
        mp.setenv("LOCALAPPDATA", str(local_app))
        mp.setattr(
            hcl.shutil,
            "which",
            lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("shutil.which called before known hc.exe paths")),
        )
        if hasattr(hcl, "_clear_hc_bin_cache"):
            hcl._clear_hc_bin_cache()
        assert hcl._find_hc_bin() == str(hc_exe)

    now = 1_800_000_000.0
    surf = tmp_path / "surf"
    surf.mkdir()
    cpath = surf / "_hc_live_parent1.json"
    cpath.write_text(json.dumps({"ts": now - 10.0, "parent_id": "parent1", "lanes": []}), encoding="utf-8")

    refreshes: List[str] = []
    with monkeypatch.context() as mp:
        mp.setattr(hcl.os, "name", "nt")
        mp.setattr(hcl, "_spawn_hc_refresh", lambda cp, tid, ts: refreshes.append(tid) or True)
        assert hcl.load_live_hc_lanes(str(surf), now=now, hc_tid="parent1", trigger_refresh=True) == []
        assert refreshes == []

        assert hcl.load_live_hc_lanes(str(surf), now=now + 25.0, hc_tid="parent1", trigger_refresh=True) == []
        assert refreshes == ["parent1"]

        refreshes.clear()
        hc_lanes_file = surf / "_hc_lanes.json"
        hc_lanes_file.write_text('{"lanes":{}}', encoding="utf-8")
        os.utime(hc_lanes_file, (now - 2.0, now - 2.0))
        hcl.load_live_hc_lanes(str(surf), now=now, hc_tid="parent1", trigger_refresh=True)
        assert refreshes == ["parent1"]

        refreshes.clear()
        os.utime(hc_lanes_file, (now - 60.0, now - 60.0))
        cpath.write_text(
            json.dumps({"ts": now - 10.0, "parent_id": "parent1", "lanes": [{"lane_id": "x", "status": "working"}]}),
            encoding="utf-8",
        )
        lanes = hcl.load_live_hc_lanes(str(surf), now=now, hc_tid="parent1", trigger_refresh=True)
        assert len(lanes) == 1 and refreshes == ["parent1"]


def test_quota_cache_and_other_agents_avoid_per_tick_path_scans_and_partial_thrash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1_800_000_000.0
    cld_rl = tmp_path / "claude-rate-limits.json"
    cld_lock = tmp_path / "claude-rate-limits.json.lock"
    cld_lock.write_text(f"{now - 5.0:.3f}\n", encoding="utf-8")
    os.utime(cld_lock, (now - 5.0, now - 5.0))

    with monkeypatch.context() as mp:
        mp.setenv("OMO_CLAUDE_RATE_LIMITS_PATH", str(cld_rl))
        mp.setenv("OMO_ALLOW_BG_PROBE_IN_TEST", "1")
        import shutil as _shutil  # noqa: PLC0415

        mp.setattr(
            _shutil,
            "which",
            lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("shutil.which must not run while lock is in cooldown")),
        )
        assert qc.maybe_spawn_claude_fleet_refresh(now, ttl=300.0, cooldown=300.0) is False

    fake_home = tmp_path / "home"
    local_bin = fake_home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    gem_exe = local_bin / "gemini.exe"
    gem_exe.write_text("", encoding="utf-8")

    with monkeypatch.context() as mp:
        mp.setattr(oa.os, "name", "nt")
        mp.delenv("OMO_OTHER_AGENTS_BINS", raising=False)
        mp.setattr(
            oa.shutil,
            "which",
            lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("shutil.which called before known user bin dirs")),
        )
        assert oa._find_bin("gemini", str(fake_home)) == str(gem_exe)

    oa_cache = tmp_path / "other-agents.json"
    oa_cache.write_text(
        json.dumps({
            "ts": now - 2.0,
            "partial": True,
            "next_idx": 2,
            "home": str(fake_home),
            "agents": {"gemini_cli": {"installed": True, "configured": True, "s5": 1, "s7": 2, "t5": 0, "t7": 0}},
        }),
        encoding="utf-8",
    )
    with monkeypatch.context() as mp:
        mp.setattr(oa.os, "name", "nt")
        mp.setenv("OMO_OTHER_AGENTS_HOME", str(fake_home))
        mp.setenv("OMO_OTHER_AGENTS_CACHE_PATH", str(oa_cache))
        mp.setattr(
            oa,
            "_probe_one_agent",
            lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("must backoff partial scan instead of thrashing every tick")),
        )
        detected = oa.detect_other_agents(now=now)
        assert detected["gemini_cli"]["s7"] == 2


def test_cosmetic_advance_all_never_sleeps_on_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sleeps: List[float] = []
    monkeypatch.setattr(statusline_anim.os, "name", "nt")
    monkeypatch.setattr(statusline_anim.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(statusline_anim.os, "replace", lambda _s, _d: (_ for _ in ()).throw(PermissionError("locked")))

    ph, sp, uw = statusline_anim.advance_all(
        str(tmp_path / "surf"), "conv-anim", 1_800_000_000.5, need_phase=True, need_spin=True, need_ulw=True
    )
    assert isinstance(ph, int) and isinstance(sp, int) and isinstance(uw, int)
    assert sleeps == []


def test_all_statusline_and_installer_opens_close_handles_deterministically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_f = tmp_path / "settings.json"
    settings_f.write_text('{"usageIndicators":["context"],"statusLine":{"stack_with_default":true}}', encoding="utf-8")
    prefs_f = tmp_path / "statusline-prefs.json"
    bridge_f = tmp_path / "gui-bridge.json"
    bridge_f.write_text('{"ts":1800000000,"remoteControlRunning":false}', encoding="utf-8")
    hub_f = tmp_path / "hub.json"
    hub_f.write_text('{"pid":0,"port":0}', encoding="utf-8")
    studio_f = tmp_path / "studio.json"
    studio_f.write_text('{"pid":0,"url":""}', encoding="utf-8")
    repo_d = tmp_path / "gitrepo"
    (repo_d / ".git").mkdir(parents=True)
    (repo_d / ".git" / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")

    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(prefs_f))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings_f))
    monkeypatch.setenv("OMO_GUI_BRIDGE_STATE_PATH", str(bridge_f))
    monkeypatch.setenv("OMO_GUI_HUB_STATE_PATH", str(hub_f))
    monkeypatch.setenv("OMO_STATUSLINE_STUDIO_STATE_PATH", str(studio_f))

    real_open = builtins.open
    unclosed: List[str] = []

    class _TrackedFile:
        def __init__(self, fh: object, label: str) -> None:
            self._fh = fh
            self._label = label
            unclosed.append(label)

        def __enter__(self) -> object:
            self._fh.__enter__()  # type: ignore[attr-defined]
            return self

        def __exit__(self, *exc: object) -> object:
            if self._label in unclosed:
                unclosed.remove(self._label)
            return self._fh.__exit__(*exc)  # type: ignore[attr-defined]

        def close(self) -> None:
            if self._label in unclosed:
                unclosed.remove(self._label)
            self._fh.close()  # type: ignore[attr-defined]

        def __getattr__(self, item: str) -> object:
            return getattr(self._fh, item)

    def _tracking_open(file: object, *args: object, **kwargs: object) -> object:
        fh = real_open(file, *args, **kwargs)  # type: ignore[arg-type]
        return _TrackedFile(fh, str(file))

    monkeypatch.setattr(builtins, "open", _tracking_open)
    dedupe._SETTINGS_CACHE.clear()
    assert dedupe.read_native_status_config(str(settings_f))["settings_exists"] is True
    assert dedupe.apply_native_indicators(["context", "quota"], stack_with_default=True, path=str(settings_f))[0] is True
    dedupe.format_gui_bridge_chip(show_gui=True)
    assert statusline_dynamic._read_git_branch(str(repo_d)) == "main"
    assert statusline_ctl._title_action("status", dedupe.statusline_prefs.load_prefs())[0] is True
    assert statusline_dash.collect_live_state(cwd=str(repo_d))["prefs"]["quota_mode"]
    fp.update_json_file(str(tmp_path / "u.json"), lambda o: {**o, "k": 1})
    assert unclosed == [], f"Unclosed file handles leaked: {unclosed}"


def test_windows_statusline_config_resolves_direct_space_free_python(monkeypatch: pytest.MonkeyPatch) -> None:
    cfg_direct = fp.statusline_config_for_os(
        "windows",
        python_bin=r"C:\Users\alice\AppData\Local\Programs\Python\Python312\python.exe",
        home=r"C:\Users\alice",
    )
    assert cfg_direct["command"] == (
        r"%USERPROFILE%\AppData\Local\Programs\Python\Python312\python.exe "
        r"-X utf8 -I -S %USERPROFILE%\.gemini\antigravity-cli\statusline.py"
    )
    assert '"' not in str(cfg_direct["command"])
    assert "alice" not in str(cfg_direct["command"])

    cfg_stub = fp.statusline_config_for_os(
        "windows",
        python_bin=r"C:\Users\alice\AppData\Local\Microsoft\WindowsApps\python.exe",
        home=r"C:\Users\alice",
    )
    assert cfg_stub["command"] == r"python -X utf8 -I -S %USERPROFILE%\.gemini\antigravity-cli\statusline.py"

    cfg_spaced = fp.statusline_config_for_os(
        "windows",
        python_bin=r"C:\Program Files\Python312\python.exe",
        home=r"C:\Users\alice",
    )
    assert cfg_spaced["command"] == r"python -X utf8 -I -S %USERPROFILE%\.gemini\antigravity-cli\statusline.py"

    monkeypatch.setattr(fp.os, "name", "posix")
    assert fp.statusline_config_for_os("windows")["command"] == r"python -X utf8 -I -S %USERPROFILE%\.gemini\antigravity-cli\statusline.py"


def test_statusline_happy_path_defers_heavy_imports_and_runs_under_minus_S(tmp_path: Path) -> None:
    prefs_f = tmp_path / "statusline-prefs.json"
    prefs_f.write_text('{"show_other_agents": false}', encoding="utf-8")
    probe = (
        f"import sys, json; sys.path.insert(0, {str(STATUSLINE_DIR)!r}); "
        "import statusline; "
        "out = statusline.render({'agent_state':'idle','terminal_width':96,'cwd':'.'}); "
        "heavy = [m for m in ('statusline_error_log','statusline_log_redactor','log_redactor_core','log_redactor_shell','statusline_graph','statusline_hc_lanes','tempfile') if m in sys.modules]; "
        "print(json.dumps({'ok': bool(out), 'heavy': heavy}))"
    )
    env = {
        **os.environ,
        "OMO_STATUSLINE_PREFS_PATH": str(prefs_f),
        "OMO_STATUSLINE_SNAPSHOT_PATH": str(tmp_path / "snap.json"),
        "HC_TERMINAL_ID": "",
        "PYTEST_CURRENT_TEST": "isolated",
    }
    res = subprocess.run([sys.executable, "-X", "utf8", "-I", "-S", "-c", probe], capture_output=True, text=True, env=env, timeout=10)
    assert res.returncode == 0, res.stderr
    parsed = json.loads(res.stdout.strip())
    assert parsed["ok"] is True
    assert parsed["heavy"] == []


def test_windows_bg_spawn_budget_job_check_and_negative_account_backoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import statusline_quota_fleet as qf  # noqa: PLC0415

    seen_flags: List[int] = []
    with monkeypatch.context() as mp:
        mp.setattr(qc.os, "name", "nt")
        mp.setattr(qc, "_WIN_IN_JOB_CACHE", False)
        mp.setenv("OMO_ENFORCE_WIN_SPAWN_BUDGET", "1")
        qc.reset_win_spawn_budget()
        mp.setattr(qc.subprocess, "Popen", lambda _cmd, **kw: seen_flags.append(int(kw["creationflags"])) or object())
        assert qc.spawn_detached(["python", "-c", "pass"]) is True
        assert qc.spawn_detached(["python", "-c", "pass"]) is False
        assert len(seen_flags) == 1
        assert (seen_flags[0] & 0x01000000) == 0
        qc.reset_win_spawn_budget()
        assert qc.spawn_detached(["python", "-c", "pass"]) is True
        assert len(seen_flags) == 2

    now = 1_800_000_000.0
    acct_f = tmp_path / "agy-account.json"
    acct_f.write_text(json.dumps({"ts": now - 200.0, "signed_in": False, "account": "", "auth_method": ""}), encoding="utf-8")
    spawns: List[tuple] = []
    with monkeypatch.context() as mp:
        mp.setenv("OMO_AGY_ACCOUNT_CACHE_PATH", str(acct_f))
        mp.setattr(qc, "_maybe_spawn_refresh", lambda cp, fl, ts, ttl, cd: spawns.append((fl, ttl)) or True)
        assert qf.load_cached_agy_account(now, trigger_refresh=True) is None
        assert spawns == [("--agy-account", qf.AGY_ACCOUNT_NEG_TTL_SEC)]
        assert qf.AGY_ACCOUNT_NEG_TTL_SEC >= 600.0
