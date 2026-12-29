from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from typing import List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE_DIR = REPO_ROOT / "statusline"
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
for _p in (str(REPO_ROOT), str(STATUSLINE_DIR), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import hc_fleet_config  # noqa: E402
import install as root_install  # noqa: E402
import install_tree  # noqa: E402
import sl_instant  # noqa: E402
import statusline  # noqa: E402
import statusline_ctl  # noqa: E402
import statusline_dash  # noqa: E402
import statusline_dash_tty  # noqa: E402
import statusline_dash_ui  # noqa: E402
import statusline_hc_lanes  # noqa: E402
import statusline_prefs  # noqa: E402
import statusline_quota_probes as qp  # noqa: E402


def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    prefs_p = tmp_path / "statusline-prefs.json"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(prefs_p))
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(tmp_path / "statusline-last.json"))
    monkeypatch.setenv("OMO_STATUSLINE_FOCUS_PATH", str(tmp_path / "statusline-focus.json"))
    monkeypatch.setenv("OMO_AGY_USAGE_CACHE_PATH", str(tmp_path / "agy-usage.json"))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    statusline_dash_ui._PREVIEW_CACHE = (None, [])
    return prefs_p


def test_h01_settings_reset_and_dedupe_toggles_preserve_sibling_prefs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    statusline_prefs.save_prefs({**statusline_prefs.DEFAULTS, "quota_mode": "detail", "show_reset": True, "dedupe_native": True})
    st = statusline_dash.collect_live_state(cwd=str(tmp_path))
    _, sels = statusline_dash.build_dashboard_lines(st, tab=2, cursor=0, cols=100, rows=24)

    reset_idx = next(i for i, item in enumerate(sels) if item.get("key") == "reset")
    dedupe_idx = next(i for i, item in enumerate(sels) if item.get("key") == "dedupe")

    _, _, _, msg_r, dirty_r = statusline_dash._handle_key(" ", 2, reset_idx, False, sels, st)
    assert dirty_r and "show_reset=False" in msg_r
    after_r = statusline_prefs.load_prefs()
    assert after_r["show_reset"] is False and after_r["quota_mode"] == "detail"

    _, _, _, msg_d1, dirty_d1 = statusline_dash._handle_key("\n", 2, dedupe_idx, False, sels, st)
    assert dirty_d1 and "dedupe_native=False" in msg_d1 and statusline_prefs.load_prefs()["dedupe_native"] is False
    _, _, _, msg_d2, dirty_d2 = statusline_dash._handle_key("\n", 2, dedupe_idx, False, sels, st)
    assert dirty_d2 and "dedupe_native=True" in msg_d2 and statusline_prefs.load_prefs()["dedupe_native"] is True


def test_h02_preview_no_persist_and_cache_eliminates_25fps_storm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    monkeypatch.setenv("OMO_ALLOW_LIVE_AGY_PERSIST_IN_TEST", "1")
    snap_p = tmp_path / "statusline-last.json"
    usage_p = tmp_path / "agy-usage.json"

    calls = 0
    real_render = statusline.render

    def _spy_render(data: object, persist_snapshot: bool = True) -> str:
        nonlocal calls
        calls += 1
        return real_render(data, persist_snapshot=persist_snapshot)  # type: ignore[arg-type]

    monkeypatch.setattr(statusline, "render", _spy_render)
    st = statusline_dash.collect_live_state(cwd=str(tmp_path))
    assert "preview" not in st and calls == 0

    for phase in range(5):
        lines, _ = statusline_dash.build_dashboard_lines(st, tab=0, cursor=0, cols=100, rows=24, anim_phase=phase)
        assert lines
    assert calls == 1
    assert not snap_p.exists()
    assert not usage_p.exists()

    collect_calls = 0
    real_collect = statusline_dash.collect_live_state

    def _spy_collect(cwd: str | None = None, tab: int = 0) -> statusline_dash.JsonMap:
        nonlocal collect_calls
        collect_calls += 1
        return real_collect(cwd=cwd, tab=tab)

    monkeypatch.setattr(statusline_dash, "collect_live_state", _spy_collect)
    monkeypatch.setattr(statusline_dash, "_poll_key", lambda _t=0.04: "q")
    assert statusline_dash.run_dashboard(initial_tab=0) == 0
    assert collect_calls == 1


def test_h03_atomic_race_and_single_flight_non_blocking_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    target = tmp_path / "race.json"
    errors: List[BaseException] = []

    def _writer(wid: int) -> None:
        try:
            for i in range(40):
                statusline_prefs._atomic_write_json(str(target), {"worker": wid, "seq": i})
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    t1, t2 = threading.Thread(target=_writer, args=(1,)), threading.Thread(target=_writer, args=(2,))
    t1.start(); t2.start(); t1.join(timeout=10.0); t2.join(timeout=10.0)
    assert not errors
    loaded = json.loads(target.read_text(encoding="utf-8"))
    assert loaded["worker"] in (1, 2)
    assert list(tmp_path.glob("*.tmp-*")) == []

    # Single-flight + non-blocking exit on `q` while `refresh_all` is blocked
    release = threading.Event()
    started = threading.Event()

    def _slow_refresh() -> dict[str, bool]:
        started.set()
        release.wait(timeout=5.0)
        return {"codex": True}

    monkeypatch.setattr(qp, "refresh_all", _slow_refresh)
    keys = iter(["u", "u", "q"])
    monkeypatch.setattr(statusline_dash, "_poll_key", lambda _t=0.04: next(keys, "q"))
    t0 = time.monotonic()
    rc = statusline_dash.run_dashboard(initial_tab=0)
    elapsed = time.monotonic() - t0
    release.set()
    assert rc == 0 and started.is_set() and elapsed < 1.0

    # Exception boundary inside background worker does not crash cockpit
    monkeypatch.setattr(qp, "refresh_all", lambda: (_ for _ in ()).throw(RuntimeError("probe boom")))
    seen_msgs: List[str] = []
    real_build = statusline_dash.build_dashboard_lines

    def _spy_build(state: statusline_dash.JsonMap, **kw: object) -> Tuple[List[str], List[statusline_dash.JsonMap]]:
        seen_msgs.append(str(kw.get("msg") or ""))
        return real_build(state, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(statusline_dash, "build_dashboard_lines", _spy_build)
    err_keys = iter(["u", "", "", "", "q"])
    monkeypatch.setattr(statusline_dash, "_poll_key", lambda _t=0.04: next(err_keys, "q"))
    assert statusline_dash.run_dashboard(initial_tab=0) == 0
    assert any("refresh error: probe boom" in m for m in seen_msgs)


@pytest.mark.skipif(os.name == "nt", reason="POSIX PTY test")
def test_h04_pty_alt_screen_termios_restore_and_escape_drain(tmp_path: Path) -> None:
    import pty
    import termios

    assert statusline_dash_tty.parse_escape_bytes(b"\x1b") == "ESC"
    assert statusline_dash_tty.parse_escape_bytes(b"\x1bOA") == "UP"
    assert statusline_dash_tty.parse_escape_bytes(b"\x1b[C") == "RIGHT"
    assert statusline_dash_tty.parse_escape_bytes(b"\x1bq") == ""
    assert statusline_dash_tty.parse_escape_bytes(b"\x1b[5~") == ""
    assert statusline_dash_tty.parse_escape_bytes(b"\x1b[<65;10;5m") == ""

    def _run_pty_session(exit_mode: str) -> Tuple[bytes, List[object], List[object]]:
        master, slave = pty.openpty()
        before_attr = termios.tcgetattr(slave)
        env = dict(os.environ, TERM="xterm-256color")
        env.pop("NO_COLOR", None)
        env["OMO_STATUSLINE_PREFS_PATH"] = str(tmp_path / f"p-{exit_mode}.json")
        env["OMO_STATUSLINE_SNAPSHOT_PATH"] = str(tmp_path / f"s-{exit_mode}.json")
        env["OMO_SURFACE_BASE"] = str(tmp_path / f"surf-{exit_mode}")
        env["OMO_MEMORY_HOME"] = str(tmp_path / "empty-mem")
        proc = subprocess.Popen(
            [sys.executable, "-c", f"import sys; sys.path.insert(0, {str(STATUSLINE_DIR)!r}); import statusline_dash; sys.exit(statusline_dash.run_dashboard(0))"],
            stdin=slave, stdout=slave, stderr=slave, env=env, close_fds=True,
        )
        chunks: List[bytes] = []
        try:
            deadline = time.monotonic() + 5.0
            sent_noise, sent_exit, noise_ts = False, False, 0.0
            while time.monotonic() < deadline:
                rlist, _, _ = select.select([master], [], [], 0.08)
                if rlist:
                    try:
                        chunk = os.read(master, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    chunks.append(chunk)
                joined = b"".join(chunks)
                if b"\x1b[?1049h" in joined and not sent_noise:
                    os.write(master, b"\x1b[<65;10;5m\x1bq\x1b[5~")
                    sent_noise = True
                    noise_ts = time.monotonic()
                elif sent_noise and not sent_exit and (time.monotonic() - noise_ts) >= 0.15:
                    if exit_mode == "sigterm":
                        proc.send_signal(signal.SIGTERM)
                    else:
                        os.write(master, b"q")
                    sent_exit = True
                if proc.poll() is not None:
                    while select.select([master], [], [], 0.05)[0]:
                        try:
                            more = os.read(master, 4096)
                            if not more:
                                break
                            chunks.append(more)
                        except OSError:
                            break
                    break
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=2.0)
            after_attr = termios.tcgetattr(slave)
            return b"".join(chunks), before_attr, after_attr
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2.0)
            os.close(master)
            os.close(slave)

    cbreak_mask = termios.ECHO | termios.ICANON | termios.ISIG
    for mode in ("q", "sigterm"):
        out, before_a, after_a = _run_pty_session(mode)
        assert b"\x1b[?1049h" in out
        assert b"\x1b[?25h" in out and b"\x1b[?1049l" in out
        assert before_a[:3] == after_a[:3]
        assert (int(before_a[3]) & cbreak_mask) == (int(after_a[3]) & cbreak_mask)  # type: ignore[arg-type]
        assert not (tmp_path / f"p-{mode}.json").exists()


def test_h05_windows_msvcrt_split_scan_code_never_leaks_hotkey(monkeypatch: pytest.MonkeyPatch) -> None:
    kbhit_seq = iter([True, False, False])
    getwch_seq = iter(["\xe0", "M"])
    fake_msvcrt = types.SimpleNamespace(
        kbhit=lambda: next(kbhit_seq, False),
        getwch=lambda: next(getwch_seq),
    )
    monkeypatch.setattr(statusline_dash_tty.os, "name", "nt")
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    assert statusline_dash_tty.poll_key(timeout=0.05) == "RIGHT"


def test_h06_viewport_vis_trunc_borders_and_cursor_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    assert statusline_prefs._char_width("\r") == 0
    assert statusline_prefs._char_width("\t") == 0
    assert statusline_prefs.vis_width(statusline_prefs.vis_trunc("abcdefgh", 4)) <= 4
    assert statusline_prefs.vis_width(statusline_prefs.vis_trunc("\u001b[31mabc", 1)) == 1

    st = statusline_dash.collect_live_state(cwd=str(tmp_path))
    tiny_lines, tiny_sels = statusline_dash.build_dashboard_lines(st, tab=2, cursor=3, cols=36, rows=10)
    assert 1 <= len(tiny_lines) <= 10 and tiny_sels == []
    assert all(statusline_prefs.vis_width(ln) <= 36 for ln in tiny_lines)

    min_lines, _ = statusline_dash.build_dashboard_lines(st, tab=0, cursor=0, msg="very long status message for narrow check", cols=44, rows=12)
    assert len(min_lines) <= 12
    assert all(statusline_prefs.vis_width(ln) <= 44 for ln in min_lines)
    joined = "\n".join(min_lines)
    assert joined.count("╭") == 1 and joined.count("╮") == 1 and joined.count("╰") == 1 and joined.count("╯") == 1
    assert "TUI · 44×12" in joined

    # Temporary split resize 100x24 -> 36x10 -> 100x24 preserves cursor=3 on Settings tab
    sizes = iter([os.terminal_size((100, 24)), os.terminal_size((100, 24)), os.terminal_size((100, 24)), os.terminal_size((100, 24)), os.terminal_size((36, 10)), os.terminal_size((100, 24))])
    keys = iter(["j", "j", "j", "", "", "q"])
    observed_cursors: List[int] = []
    real_build = statusline_dash.build_dashboard_lines

    def _spy_build(state: statusline_dash.JsonMap, **kw: object) -> Tuple[List[str], List[statusline_dash.JsonMap]]:
        observed_cursors.append(int(kw.get("cursor") or 0))  # type: ignore[arg-type]
        return real_build(state, **kw)  # type: ignore[arg-type]

    monkeypatch.setattr(statusline_dash.shutil, "get_terminal_size", lambda _fb=(100, 24): next(sizes, os.terminal_size((100, 24))))
    monkeypatch.setattr(statusline_dash, "_poll_key", lambda _t=0.04: next(keys, "q"))
    monkeypatch.setattr(statusline_dash, "build_dashboard_lines", _spy_build)
    assert statusline_dash.run_dashboard(initial_tab=2) == 0
    assert observed_cursors[-1] == 3


def test_h07_local_and_remote_stale_cleanup_and_full_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_cli = tmp_path / ".gemini" / "antigravity-cli"
    (fake_cli / "cache").mkdir(parents=True)
    for rel in install_tree.STALE_STATUSLINE_FILES:
        p = fake_cli / Path(*rel.split("/"))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("stale", encoding="utf-8")

    monkeypatch.setattr(root_install, "HOME", str(tmp_path))
    monkeypatch.setattr(root_install, "AGY_CLI_DIR", str(fake_cli))
    monkeypatch.setattr(root_install.install_tree, "wire_local_claude_statusline", lambda *_a, **_k: True)
    res = root_install.install_statusline(preserve_agy_statusline=True)
    assert res and Path(res).is_file()
    for rel in install_tree.STALE_STATUSLINE_FILES:
        assert not (fake_cli / Path(*rel.split("/"))).exists()
    assert (fake_cli / "statusline_dash_tty.py").is_file()
    seeded = json.loads((fake_cli / "statusline-prefs.json").read_text(encoding="utf-8"))
    assert set(seeded.keys()) == set(statusline_prefs.DEFAULTS.keys())

    hc_calls: List[tuple[List[str], bytes | None]] = []
    monkeypatch.setattr(
        hc_fleet_config,
        "run_hc",
        lambda args, input_bytes=None, **_kw: hc_calls.append((list(args), input_bytes))
        or types.SimpleNamespace(returncode=0, stdout=b'{"ok": true}', stderr=b""),
    )
    monkeypatch.setattr(hc_fleet_config, "merge_json_remote", lambda *_a, **_k: None)
    receipt = hc_fleet_config.cleanup_legacy_bundle("peer-a", "windows")
    assert receipt["ok"] is True
    assert len(hc_calls) == 1
    stdin_py = (hc_calls[0][1] or b"").decode("utf-8")
    assert "cleanup_local_legacy_bundle" in stdin_py and "agy_cli_dir" in stdin_py


def test_h08_sl_instant_flags_stripped_and_missing_launcher_guarded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    sync_calls: List[bool] = []
    monkeypatch.setattr(statusline_ctl, "_sync_prefs_to_fleet", lambda include_native_settings=False: sync_calls.append(include_native_settings) or [])

    for prompt in ("/sl graph --no-fleet", "/sl compact --local-only", "/sl show_ctx=on --no-fleet", "/sl set show_tok=on --fleet"):
        out = sl_instant.maybe_handle_sl_command(prompt, "conv-1", str(tmp_path), [str(tmp_path)])
        assert out and "instant-applied" in out, f"failed for {prompt}: {out}"
    assert sync_calls == []
    prefs = statusline_prefs.load_prefs()
    assert prefs["pipeline_style"] == "graph" and prefs["quota_mode"] == "compact" and prefs["show_ctx"] is True and prefs["show_tok"] is True

    popens: List[object] = []
    monkeypatch.setenv("HC_TERMINAL_ID", "t1")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(sl_instant.shutil, "which", lambda nm: "/bin/hc" if nm == "hc" else None)
    monkeypatch.setattr(sl_instant, "_find_agy_omo", lambda: None)
    monkeypatch.setattr(sl_instant.subprocess, "Popen", lambda *a, **k: popens.append(a))
    err_out = sl_instant.maybe_handle_sl_command("/sl dash", "conv-1", str(tmp_path), [str(tmp_path)])
    assert err_out and "instant-error" in err_out and popens == []


def test_h09_pipeline_tab_refreshes_hc_lanes_while_other_tabs_stay_passive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    (tmp_path / "statusline-last.json").write_text(json.dumps({"conversation_id": "conv-hc"}), encoding="utf-8")
    seen: List[bool] = []
    monkeypatch.setattr(statusline_hc_lanes, "load_live_hc_lanes", lambda _b, now=0.0, trigger_refresh=False: seen.append(bool(trigger_refresh)) or [])
    statusline_dash.collect_live_state(cwd=str(tmp_path), tab=0)
    statusline_dash.collect_live_state(cwd=str(tmp_path), tab=2)
    statusline_dash.collect_live_state(cwd=str(tmp_path), tab=1)
    assert seen == [False, False, True]
