from __future__ import annotations

import http.server
import json
import os
import plistlib
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo  # noqa: E402
import full_permissions as fp  # noqa: E402
import gui_bridge as gb  # noqa: E402
import gui_handoff as gh  # noqa: E402
import gui_hub_ctl as ghc  # noqa: E402
import gui_hub_proc as ghp  # noqa: E402
import proc_liveness  # noqa: E402


@pytest.mark.parametrize(
    ("version", "expected_supported", "expected_status", "expect_hint"),
    [
        ("2.38.0", False, "unsupported", True),
        ("2.42.9", False, "unsupported", True),
        ("2.43.0", True, "supported", False),
        ("2.44.1", True, "supported", False),
    ],
)
def test_desktop_app_version_threshold_detects_sidebar_support_on_macos(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    version: str,
    expected_supported: bool,
    expected_status: str,
    expect_hint: bool,
) -> None:
    app_bundle = tmp_path / "Antigravity.app"
    plist_path = app_bundle / "Contents" / "Info.plist"
    plist_path.parent.mkdir(parents=True)
    with open(plist_path, "wb") as fh:
        plistlib.dump({"CFBundleShortVersionString": version}, fh)

    monkeypatch.setattr(gh.sys, "platform", "darwin")
    monkeypatch.setenv("OMO_ANTIGRAVITY_APP_PATH", str(app_bundle))

    info = gh.detect_desktop_app()
    assert info["installed"] is True
    assert info["version"] == version
    assert info["versionKnown"] is True
    assert info["sidebarSupported"] is expected_supported
    assert info["sidebarStatus"] == expected_status
    assert bool(info["updateHint"]) is expect_hint
    if expect_hint:
        assert "2.43.0" in info["updateHint"] and "gui hub" in info["updateHint"]


def test_desktop_app_non_macos_reads_electron_package_and_marks_unknown_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gh.sys, "platform", "linux")
    monkeypatch.setattr(gh.os, "name", "posix")

    app_dir = tmp_path / "opt-agy"
    exe = app_dir / "antigravity"
    pkg = app_dir / "resources" / "app" / "package.json"
    pkg.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\n", encoding="utf-8")
    pkg.write_text(json.dumps({"version": "2.43.1"}), encoding="utf-8")
    monkeypatch.setenv("OMO_ANTIGRAVITY_APP_PATH", str(exe))

    detected = gh.detect_desktop_app()
    assert detected["installed"] is True and detected["version"] == "2.43.1"
    assert detected["versionKnown"] is True and detected["sidebarSupported"] is True and detected["sidebarStatus"] == "supported"

    pkg.unlink()
    unknown = gh.detect_desktop_app()
    assert unknown["installed"] is True and unknown["versionKnown"] is False
    assert unknown["sidebarStatus"] == "unknown" and "version unknown" in unknown["updateHint"]

    monkeypatch.setenv("OMO_ANTIGRAVITY_APP_PATH", str(tmp_path / "missing-bin"))
    missing = gh.detect_desktop_app()
    assert missing["installed"] is False and missing["sidebarStatus"] == "not_installed"


def test_parse_server_remote_control_and_session_attachment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    srv = gb.parse_server_status("Status: running\nMode: local\nPID: 4242\nActive turns: 2\n")
    assert srv["status"] == "running" and srv["mode"] == "local" and srv["pid"] == 4242 and srv["activeTurns"] == 2

    rc_on = gb.parse_remote_control_status("Daemon status: Running\nInstance name: dev-box\n")
    assert rc_on["running"] is True and rc_on["instanceName"] == "dev-box"

    rc_mac = gb.parse_remote_control_status("Daemon state = running\nDaemon pid = 56174\nDaemon state = active\nInstance name: not assigned yet\n")
    assert rc_mac["running"] is True and rc_mac["state"] == "running" and rc_mac["instanceName"] == ""

    for bad_rc in (
        "Daemon status: Unknown\nInstance name: stopped\n",
        "Daemon status: not stopped\n",
        "Daemon status: running (previously stopped)\n",
        "Daemon status:\nInstance name: stopped\n",
        "Daemon state = stopped\nDaemon state = \n",
    ):
        assert gb.parse_remote_control_status(bad_rc)["state"] == "unknown"

    rc_conflict = gb.parse_remote_control_status("Daemon state = stopped\nDaemon state = running\n")
    assert rc_conflict["state"] == "unknown" and rc_conflict["running"] is True

    rc_off = gb.parse_remote_control_status("Daemon status: Not running\nInstance name: Not assigned yet\n")
    assert rc_off["running"] is False and rc_off["instanceName"] == ""

    settings = tmp_path / "settings.json"
    daemon_file = tmp_path / "daemon" / "cli-server.json"
    daemon_file.parent.mkdir(parents=True)
    daemon_file.write_text(json.dumps({"httpPort": 51234}), encoding="utf-8")

    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings))
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-gui-1")
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:51234")
    assert gb.probe_current_session()["attachment"] == "shared-server"

    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "127.0.0.1:59999")
    assert gb.probe_current_session()["attachment"] == "standalone"

    monkeypatch.delenv("ANTIGRAVITY_CONVERSATION_ID", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    assert gb.probe_current_session()["attachment"] == "none"


def test_enable_live_sync_protects_active_turns_and_disable_propagates_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = tmp_path / "settings.json"
    bridge_state = tmp_path / "cache" / "gui-bridge-state.json"
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings))
    monkeypatch.setenv("OMO_GUI_BRIDGE_STATE_PATH", str(bridge_state))
    monkeypatch.setattr(gb, "find_agy_bin", lambda: "/usr/local/bin/agy")

    calls: List[List[str]] = []
    server_state = {"text": "Status: running\nMode: local\nPID: 99\nActive turns: 1\n"}
    rc_state = {"text": "Daemon status: Not running\nInstance name: Not assigned yet\n"}
    fail_stop = {"flag": False}

    def fake_run_agy(args: List[str], timeout: float = 12.0, agy_bin: str = "") -> Tuple[int, str, str]:
        calls.append(list(args))
        if args == ["--version"]:
            return 0, "1.6.4", ""
        if args == ["server", "status"]:
            return 0, server_state["text"], ""
        if args == ["remote-control", "status"]:
            return 0, rc_state["text"], ""
        if args[:2] == ["server", "stop"]:
            server_state["text"] = "Status: stopped\n"
            return 0, "stopped", ""
        if args[:2] == ["remote-control", "start"]:
            server_state["text"] = "Status: running\nMode: remote-control\nPID: 100\nActive turns: 0\n"
            rc_state["text"] = "Daemon status: Running\nInstance name: studio-box\n"
            return 0, "started", ""
        if args[:2] == ["remote-control", "stop"]:
            if fail_stop["flag"]:
                return 1, "", "permission denied stopping daemon"
            rc_state["text"] = "Daemon status: Not running\nInstance name: Not assigned yet\n"
            return 0, "stopped", ""
        return 0, "", ""

    monkeypatch.setattr(gb, "run_agy", fake_run_agy)

    blocked = gb.enable_live_sync(name="studio-box", start_daemon=True, restart_local_server=False)
    assert blocked["ok"] is False and "active turn" in str(blocked["message"])
    assert ["server", "stop"] not in calls
    assert json.loads(settings.read_text(encoding="utf-8"))["sharedServer"] == "auto-start"

    calls.clear()
    server_state["text"] = "Status: running\nMode: local\nPID: 99\nActive turns: 0\n"
    enabled = gb.enable_live_sync(name="studio-box", start_daemon=True)
    assert enabled["ok"] is True and ["server", "stop"] in calls and ["remote-control", "start", "--name", "studio-box"] in calls

    fail_stop["flag"] = True
    failed_dis = gb.disable_live_sync(stop_daemon=True)
    assert failed_dis["ok"] is False and "permission denied" in str(failed_dis["message"])
    assert json.loads(settings.read_text(encoding="utf-8"))["sharedServer"] == "auto-start"

    def _zero_stop_still_running(args: List[str], timeout: float = 12.0, agy_bin: str = "") -> Tuple[int, str, str]:
        if args[:2] == ["remote-control", "stop"]:
            return 0, "ok", ""
        if args[:2] == ["remote-control", "status"]:
            return 0, "Daemon status: Running\nInstance name: studio-box\n", ""
        return fake_run_agy(args, timeout, agy_bin)

    monkeypatch.setattr(gb, "run_agy", _zero_stop_still_running)
    still_run = gb.disable_live_sync(stop_daemon=True)
    assert still_run["ok"] is False and "still running" in str(still_run["message"])
    assert json.loads(settings.read_text(encoding="utf-8"))["sharedServer"] == "auto-start"

    for bad_status_out in (
        "Daemon status: Unknown\nInstance name: stopped\n",
        "Daemon status: not stopped\n",
        "Daemon status: running (previously stopped)\n",
        "Daemon status:\nInstance name: stopped\n",
        "Daemon state = stopped\nDaemon state = \n",
        "Daemon state = stopped\nDaemon state = running\n",
    ):
        monkeypatch.setattr(gb, "run_agy", lambda a, timeout=12.0, agy_bin="", out=bad_status_out: (0, out, "") if a == ["remote-control", "status"] else fake_run_agy(a, timeout, agy_bin))
        bad_dis = gb.disable_live_sync(stop_daemon=True)
        assert bad_dis["ok"] is False and json.loads(settings.read_text(encoding="utf-8"))["sharedServer"] == "auto-start"

    monkeypatch.setattr(gb, "run_agy", fake_run_agy)
    fail_stop["flag"] = False
    disabled = gb.disable_live_sync(stop_daemon=True)
    assert disabled["ok"] is True and json.loads(settings.read_text(encoding="utf-8"))["sharedServer"] == "off"


def test_managed_hub_lifecycle_security_reap_denied_stop_and_print_url(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if os.name != "nt":
        ok_tmp, _, err_tmp = ghp.ensure_private_hub_dir("/tmp/agy-hub-state.json")
        assert ok_tmp is False and "world-writable" in err_tmp

    import types  # noqa: PLC0415

    win_dir = tmp_path / "win-cache"
    win_dir.mkdir()
    monkeypatch.setattr(ghp.os, "name", "nt")
    fake_ctypes = types.ModuleType("ctypes")
    k32_state = {"attrs": -1, "err": 5}
    fake_ctypes.windll = types.SimpleNamespace(
        kernel32=types.SimpleNamespace(
            GetFileAttributesW=lambda _p: k32_state["attrs"],
            GetLastError=lambda: k32_state["err"],
        )
    )
    monkeypatch.setitem(sys.modules, "ctypes", fake_ctypes)
    monkeypatch.setattr(ghp.os.path, "islink", lambda _p: True)
    assert ghp._is_win_reparse(str(win_dir / "dangling-link")) is True
    monkeypatch.setattr(ghp.os.path, "islink", lambda _p: False)
    assert ghp._is_win_reparse(str(win_dir / "inaccessible")) is True
    k32_state["err"] = 2
    assert ghp._is_win_reparse(str(win_dir / "confirmed-absent")) is False
    k32_state["attrs"] = 0x0410
    assert ghp._is_win_reparse(str(win_dir / "junction")) is True
    ok_rep, _, err_rep = ghp.ensure_private_hub_dir(str(win_dir / "state.json"))
    assert ok_rep is False and "reparse" in err_rep
    k32_state["attrs"] = 0x0010
    acl_cmds: List[List[str]] = []
    monkeypatch.setattr(ghp.subprocess, "run", lambda cmd, **_kw: acl_cmds.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, "", ""))
    ok_win, _, _ = ghp.ensure_private_hub_dir(str(win_dir / "state.json"))
    assert ok_win is True and acl_cmds and acl_cmds[0][0] == "powershell"
    assert "SetAccessRuleProtection($true,$false)" in acl_cmds[0][-1] and "ResetAccessRule" in acl_cmds[0][-1] and "$bad.Count -gt 0" in acl_cmds[0][-1]
    monkeypatch.undo()

    monkeypatch.setattr(ghp.proc_liveness, "is_pid_alive", lambda _p: True)
    for bad_cmd in (
        "/usr/bin/other --hub-port 14400 --label agy",
        "/usr/local/bin/agy --hub --hub-port 44001",
        "/usr/bin/python3 /tmp/other.py agy --hub --hub-port 4400",
        "/usr/bin/python3 -B -I -X agy - --hub --hub-port 4400",
        "/usr/bin/python3 -c agy --hub --hub-port 4400",
        "/usr/bin/python3 -m agy --hub --hub-port 4400",
        "/usr/bin/python3 - agy --hub --hub-port 4400",
        "/bin/bash -s agy --hub --hub-port=4400",
        "/bin/bash -c agy --hub --hub-port=4400",
        "/bin/bash /tmp/other.sh agy --hub --hub-port=4400",
        "/usr/bin/env -u agy python3 /tmp/other.py --hub --hub-port 4400",
        "/usr/local/bin/agy --hub=garbage --hub-port 4400",
    ):
        monkeypatch.setattr(ghp, "_read_process_cmdline", lambda _p, c=bad_cmd: c)
        assert ghp.verify_hub_process(4242, 4400, "agy") == "mismatch", bad_cmd
    for good_cmd in (
        "/usr/local/bin/agy --hub --hub-port 4400",
        "/usr/bin/python3 -B -I /tmp/agy --hub --hub-port 4400",
        "/usr/bin/env FOO=1 /usr/bin/python3 /tmp/agy --hub --hub-port=4400",
        "/bin/sh /tmp/agy --hub --hub-port 4400",
    ):
        monkeypatch.setattr(ghp, "_read_process_cmdline", lambda _p, c=good_cmd: c)
        assert ghp.verify_hub_process(4242, 4400, "agy") == "verified", good_cmd
    monkeypatch.setattr(ghp, "_read_process_cmdline", lambda _p: "")
    assert ghp.verify_hub_process(4242, 4400, "agy") == "unknown"
    alive_seq = iter([True, False])
    monkeypatch.setattr(ghp.proc_liveness, "is_pid_alive", lambda _p: next(alive_seq))
    monkeypatch.setattr(ghp, "_read_process_cmdline", lambda _p: None)
    assert ghp.verify_hub_process(4242, 4400, "agy") == "mismatch"
    monkeypatch.setattr(ghp.proc_liveness, "is_pid_alive", lambda _p: True)
    monkeypatch.setattr(ghp, "_read_process_cmdline", lambda _p: "/usr/bin/other --hub --hub-port 4400")
    assert ghp.verify_hub_process(4242, 4400, "") == "unknown"
    monkeypatch.setattr(ghp, "_read_process_cmdline", lambda _p: "/usr/local/bin/agy --hub --hub-port 9999")
    assert ghp.verify_hub_process(4242, 0, "agy") == "unknown"
    monkeypatch.undo()

    fake_agy = tmp_path / "fake-agy.py"
    fake_agy.write_text(
        "#!/usr/bin/env python3\n"
        "import signal, socket, sys, threading\n"
        "if '--version' in sys.argv:\n"
        "    print('1.6.4'); sys.exit(0)\n"
        "if 'status' in sys.argv:\n"
        "    print('Status: stopped'); sys.exit(0)\n"
        "port = int(sys.argv[sys.argv.index('--hub-port') + 1]) if '--hub-port' in sys.argv else 4400\n"
        "srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
        "srv.bind(('127.0.0.1', port))\n"
        "srv.listen(4)\n"
        "print('CLI version: 1.6.4', flush=True)\n"
        "print('Server version: 2.43.0', flush=True)\n"
        "print(f'Open in your browser: http://localhost:{port}/#t=secret_hub_token_987', flush=True)\n"
        "stop_evt = threading.Event()\n"
        "signal.signal(signal.SIGTERM, lambda *_a: stop_evt.set())\n"
        "stop_evt.wait(30.0)\n"
        "srv.close()\n",
        encoding="utf-8",
    )
    fake_agy.chmod(0o755)

    settings = tmp_path / "settings.json"
    hub_state = tmp_path / "cache" / "agy-hub-state.json"
    bridge_state = tmp_path / "cache" / "gui-bridge-state.json"
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings))
    monkeypatch.setenv("OMO_GUI_HUB_STATE_PATH", str(hub_state))
    monkeypatch.setenv("OMO_GUI_BRIDGE_STATE_PATH", str(bridge_state))
    monkeypatch.setattr(gb, "find_agy_bin", lambda: str(fake_agy))

    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(ghc.webbrowser, "open", lambda u: (_ for _ in ()).throw(RuntimeError(f"cannot open {u}")))
    started = ghc.hub_start(port=14497, open_browser=True)
    pid = int(started.get("pid") or 0)
    try:
        assert started["ok"] is True and started["reused"] is False and started["running"] is True
        assert started["urlRedacted"] == "http://localhost:14497/#t=<redacted>"
        assert "url" not in started
        assert "secret_hub_token_987" not in json.dumps(started)
        assert "#t=<redacted>" in str(started["openMessage"])
        assert "#t=<redacted>" in ghc._format_human(started)

        priv_dir = tmp_path / "cache" / "hub-private"
        log_path = priv_dir / "agy-hub-14497.log"
        assert hub_state.is_file() and log_path.is_file()
        if os.name != "nt":
            assert stat.S_IMODE(priv_dir.stat().st_mode) == 0o700
            assert stat.S_IMODE(hub_state.stat().st_mode) == 0o600
            assert stat.S_IMODE(log_path.stat().st_mode) == 0o600

        reused = ghc.hub_start(port=14497, open_browser=False, print_token_url=True)
        assert reused["ok"] is True and reused["reused"] is True and reused["pid"] == pid
        assert reused["url"] == "http://localhost:14497/#t=secret_hub_token_987"
        assert "secret_hub_token_987" in ghc._format_human(reused)
        bdoc = json.loads(bridge_state.read_text(encoding="utf-8"))
        assert bdoc["hubRunning"] is True and bdoc["hubPort"] == 14497 and bdoc["hubPid"] == pid and isinstance(bdoc["ts"], float)

        monkeypatch.setattr(ghc.os, "kill", lambda *_a: (_ for _ in ()).throw(PermissionError("denied")))
        denied = ghc.hub_stop()
        assert denied["ok"] is False and denied["running"] is True and denied["stopped"] is False
        assert hub_state.is_file() and log_path.is_file()

        kill_called: List[int] = []
        monkeypatch.setattr(ghc.os, "kill", lambda p, *_a: kill_called.append(int(p)))
        monkeypatch.setattr(ghp, "verify_hub_process", lambda *_a: "unknown")
        indet = ghc.hub_stop()
        assert indet["ok"] is False and indet["running"] is True and indet["stopped"] is False
        assert kill_called == [] and hub_state.is_file() and log_path.is_file()

        orig_log = log_path.read_text(encoding="utf-8")
        indet_start = ghc.hub_start(port=14497, open_browser=False)
        assert indet_start["ok"] is False and log_path.read_text(encoding="utf-8") == orig_log
    finally:
        monkeypatch.undo()
        monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings))
        monkeypatch.setenv("OMO_GUI_HUB_STATE_PATH", str(hub_state))
        monkeypatch.setenv("OMO_GUI_BRIDGE_STATE_PATH", str(bridge_state))
        stopped = ghc.hub_stop()

    assert stopped["ok"] is True and stopped["running"] is False
    if pid > 0:
        assert proc_liveness.is_pid_alive(pid) is False
    assert not hub_state.exists()
    assert not (tmp_path / "cache" / "hub-private" / "agy-hub-14497.log").exists()

    hub_state.write_text(json.dumps({"pid": os.getpid(), "port": 14497}), encoding="utf-8")
    kill_inc: List[Tuple[int, int]] = []
    monkeypatch.setattr(ghc.os, "kill", lambda p, sig=0: kill_inc.append((int(p), int(sig))) if int(sig) != 0 else None)
    inc_no_hint = ghc.hub_stop()
    assert inc_no_hint["ok"] is False and inc_no_hint["stopped"] is False and kill_inc == [] and hub_state.is_file()
    hub_state.write_text(json.dumps({"pid": os.getpid(), "port": 0, "cmdHint": "agy"}), encoding="utf-8")
    inc_no_port = ghc.hub_stop()
    assert inc_no_port["ok"] is False and inc_no_port["stopped"] is False and kill_inc == [] and hub_state.is_file()
    hub_state.unlink()
    monkeypatch.undo()
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings))
    monkeypatch.setenv("OMO_GUI_HUB_STATE_PATH", str(hub_state))
    monkeypatch.setenv("OMO_GUI_BRIDGE_STATE_PATH", str(bridge_state))

    hub_state.write_text(json.dumps({"pid": 99999999, "port": 14497}), encoding="utf-8")
    stale_read = gb.read_live_hub_state()
    assert stale_read["running"] is False and hub_state.is_file()
    hub_state.unlink()

    monkeypatch.setattr(gb, "find_agy_bin", lambda: str(fake_agy))
    orig_probe = gb.probe_bridge_status
    killed_once = {"done": False}

    def _kill_during_refresh(ov: str | None = None, persist_cache: bool = True) -> dict[str, object]:
        res = orig_probe(ov, persist_cache=persist_cache)
        if not killed_once["done"] and hub_state.is_file():
            killed_once["done"] = True
            hdoc = json.loads(hub_state.read_text(encoding="utf-8"))
            with socket.create_connection(("127.0.0.1", 14494), timeout=2.0) as probe_sock:
                os.kill(int(hdoc["pid"]), signal.SIGKILL)
                probe_sock.settimeout(2.0)
                try:
                    probe_sock.recv(1)
                except OSError:
                    pass
        return res

    monkeypatch.setattr(gb, "probe_bridge_status", _kill_during_refresh)
    try:
        mid_crash = ghc.hub_start(port=14494, open_browser=False)
    finally:
        monkeypatch.setattr(gb, "probe_bridge_status", orig_probe)
    assert killed_once["done"] is True
    assert mid_crash["ok"] is False and mid_crash["running"] is False
    assert not hub_state.exists()
    assert not (tmp_path / "cache" / "hub-private" / "agy-hub-14494.log").exists()
    assert json.loads(bridge_state.read_text(encoding="utf-8"))["hubRunning"] is False

    for idx, (port_num, line_txt, tok) in enumerate((
        (14496, "boom http://localhost:14496/#t=leaked_token_12345 " + ("x" * 400), "leaked_token_12345"),
        (14495, "Open in your browser: http://localhost:14495/#t=leaked_token_67890", "leaked_token_67890"),
    )):
        gate_srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        gate_srv.bind(("127.0.0.1", 0))
        gate_srv.listen(1)
        gate_srv.settimeout(5.0)
        gate_port = gate_srv.getsockname()[1]
        crash_agy = tmp_path / f"crash-agy-{idx}.py"
        crash_agy.write_text(
            "#!/usr/bin/env python3\n"
            "import socket, sys\n"
            f"print({line_txt!r}, flush=True)\n"
            f"s = socket.create_connection(('127.0.0.1', {gate_port}), timeout=5.0)\n"
            "s.recv(1)\n"
            "s.close()\n"
            "sys.exit(2)\n",
            encoding="utf-8",
        )
        crash_agy.chmod(0o755)
        monkeypatch.setattr(gb, "find_agy_bin", lambda p=str(crash_agy): p)
        orig_extract = ghc._extract_url_from_file
        released = {"done": False, "polls": 0}

        def _spy_extract(lp: str, ep: int = 0) -> Tuple[str, str, str]:
            res = orig_extract(lp, ep)
            if not released["done"] and os.path.isfile(lp) and tok in Path(lp).read_text(encoding="utf-8"):
                released["polls"] += 1
                if released["polls"] >= 2:
                    conn, _ = gate_srv.accept()
                    conn.close()
                    released["done"] = True
            return res

        monkeypatch.setattr(ghc, "_extract_url_from_file", _spy_extract)
        try:
            failed = ghc.hub_start(port=port_num, open_browser=False)
        finally:
            monkeypatch.setattr(ghc, "_extract_url_from_file", orig_extract)
            gate_srv.close()
        assert released["done"] is True
        assert failed["ok"] is False and tok not in str(failed.get("error") or "")
        assert not hub_state.exists()
        assert not (tmp_path / "cache" / "hub-private" / f"agy-hub-{port_num}.log").exists()


def test_handoff_queries_loopback_conversation_service_and_blocks_non_loopback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: Dict[str, object] = {}

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            seen["path"] = self.path
            seen["csrf"] = self.headers.get("x-antigravity-csrf-token")
            seen["proto"] = self.headers.get("Connect-Protocol-Version")
            seen["body"] = body
            resp = json.dumps({
                "annotations": {"title": "Ship GUI Bridge"},
                "state": {"summary": "Implementing official 3-tier bridge", "runState": "IDLE"},
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

        def log_message(self, _fmt: str, *_args: object) -> None:
            return None

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", f"127.0.0.1:{port}")
        monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "csrf-local-test")
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-gui-1")

        res = gh.build_handoff_payload(cwd=str(tmp_path), open_app=False)
        assert res["ok"] is True and res["title"] == "Ship GUI Bridge"
        assert res["url"].startswith("antigravity://open?prompt=")
        decoded = urllib.parse.unquote(res["url"].split("prompt=", 1)[1])
        assert "conv-gui-1" in decoded and "Ship GUI Bridge" in decoded and "Implementing official 3-tier bridge" in decoded
        assert seen["path"] == "/product.v1.ConversationService/GetConversation"
        assert seen["csrf"] == "csrf-local-test" and seen["proto"] == "1"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)

    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "example.com:8080")
    assert gh.fetch_current_conversation_meta() == {}


def test_pre_invoke_gui_command_and_agy_omo_shortcut_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for mod_nm in ("hook_pre_invoke", "hook_state", "gui_bridge", "gui_hub_ctl"):
        mod = sys.modules.get(mod_nm)
        if mod is not None and not str(getattr(mod, "__file__", "")).startswith(str(SCRIPTS_DIR)):
            sys.modules.pop(mod_nm, None)
    import agy_omo_shortcuts  # noqa: PLC0415
    import hook_pre_invoke  # noqa: PLC0415
    import hook_state  # noqa: PLC0415

    surf = tmp_path / "surface"
    settings = tmp_path / "settings.json"
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings))
    monkeypatch.setenv("OMO_GUI_BRIDGE_STATE_PATH", str(tmp_path / "cache" / "gui-bridge-state.json"))
    monkeypatch.setenv("OMO_GUI_HUB_STATE_PATH", str(tmp_path / "cache" / "agy-hub-state.json"))
    monkeypatch.setattr(gb, "find_agy_bin", lambda: "")

    def _run_pre(prompt: str, idx: int) -> str:
        res = hook_pre_invoke.process_pre_invoke({
            "conversationId": "conv-gui-hook",
            "cwd": str(tmp_path),
            "workspacePaths": [str(tmp_path)],
            "lastUserInput": prompt,
            "invocationNum": 0,
            "initialNumSteps": idx,
        })
        steps = res.get("injectSteps") or []
        return str((steps[0].get("systemMessage") or {}).get("systemMessage") or "") if steps else ""

    panel = _run_pre("/gui", 1)
    assert "[omo-native /gui interactive-panel]" in panel and "ask_question" in panel

    applied = _run_pre("/gui connect --no-daemon", 2)
    assert "[omo-native /gui instant-applied]" in applied
    assert json.loads(settings.read_text(encoding="utf-8"))["sharedServer"] == "auto-start"

    calls: List[List[str]] = []
    monkeypatch.setattr(agy_omo_shortcuts.subprocess, "call", lambda cmd, env=None: calls.append(list(cmd)) or 0)
    monkeypatch.setattr(sys, "argv", ["agy-omo", "gui", "status", "--json"])
    assert agy_omo.main() == 0
    assert calls == [[sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "gui_hub_ctl.py"), "status", "--json"]]


@pytest.mark.parametrize("shell_bin", [s for s in ("zsh", "bash") if shutil.which(s)])
def test_wrappers_skip_dangerously_skip_permissions_and_model_for_hub_and_subcommands(
    shell_bin: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    exe = fake_bin / "agy"
    exe.write_text("#!/usr/bin/env sh\nprintf '%s\\n' \"$*\"\n", encoding="utf-8")
    exe.chmod(0o755)

    rc = tmp_path / "test.rc"
    rc.write_text(fp.render_posix_profile_block(), encoding="utf-8")
    cmd = (
        f'PATH="{fake_bin}:$PATH"; . "{rc}"; '
        'echo "HUB=$(agy --hub --hub-port 4400)"; '
        'echo "HUB_EQ=$(agy --hub=true --hub-port 4400)"; '
        'echo "SRV=$(agy server status)"; '
        'echo "SRV_DIR=$(agy --add-dir workspace server status)"; '
        'echo "AV=$(agy agentview)"; '
        'echo "RC=$(agy remote-control status)"; '
        'echo "LOGIN=$(agy login --status)"; '
        'echo "LOGOUT=$(agy logout)"; '
        'echo "AG_SB=$(agy --agent explore --sandbox -p hi)"; '
        'echo "AG_SRV=$(agy --agent explore server status)"; '
        'echo "C_SB=$(agy -c --sandbox)"; '
        'echo "C_HUB=$(agy -c --hub)"; '
        'echo "CHAT=$(agy -c)"; '
        'echo "MODELS=$(agy models)"'
    )
    proc = subprocess.run([shell_bin, "-c", cmd], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    out = dict(ln.split("=", 1) for ln in proc.stdout.strip().splitlines() if "=" in ln)
    assert out["HUB"] == "--hub --hub-port 4400"
    assert out["HUB_EQ"] == "--hub=true --hub-port 4400"
    assert out["SRV"] == "server status"
    assert out["SRV_DIR"] == "--add-dir workspace server status"
    assert out["AV"] == "agentview"
    assert out["RC"] == "remote-control status"
    assert out["LOGIN"] == "login --status"
    assert out["LOGOUT"] == "logout"
    assert out["AG_SB"] == "--agent explore --sandbox -p hi"
    assert out["AG_SRV"] == "--agent explore server status"
    assert out["C_SB"] == "-c --sandbox"
    assert out["C_HUB"] == "-c --hub"
    assert out["CHAT"] == "--dangerously-skip-permissions -c"
    assert out["MODELS"] == "--dangerously-skip-permissions models"
    ps_block = fp.render_powershell_profile_block()
    assert "--hub=*" in ps_block and '"remote-control"' in ps_block and '"server"' in ps_block
    assert "$vflags -ccontains $a" in ps_block and "$vflags -contains $a" not in ps_block

    calls: List[List[str]] = []
    monkeypatch.setattr(agy_omo, "IS_WIN", True)
    monkeypatch.setattr(agy_omo.todo_resume, "HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        agy_omo.ea,
        "probe_harnesses",
        lambda live_check=False: {"omo": {"usable": True, "version": "5.1.164"}, "agy": {"usable": True, "path": str(exe)}, "codex": {}, "claude": {}, "hc": {}},
    )
    monkeypatch.setattr(agy_omo.subprocess, "call", lambda argv: calls.append(list(argv)) or 0)
    agy_omo.cmd_start(["--hub=true", "--hub-port", "4400"], no_update_check=True)
    agy_omo.cmd_start(["--add-dir", "workspace", "server", "status"], no_update_check=True)
    agy_omo.cmd_start(["--sandbox=true", "-c"], no_update_check=True)
    assert calls[0] == [str(exe), "--hub=true", "--hub-port", "4400"]
    assert calls[1] == [str(exe), "--add-dir", "workspace", "server", "status"]
    assert calls[2] == [str(exe), "--model", "gemini-pro-orchestrator-neon", "--sandbox=true", "-c"]
    assert agy_omo._should_default_orchestrator(["--add-dir", "workspace", "server", "status"]) is False
    assert agy_omo._should_default_orchestrator(["server", "status"]) is False
    assert agy_omo._should_default_orchestrator(["agentview"]) is False
    assert agy_omo._should_default_orchestrator(["--hub=true"]) is False
    assert agy_omo._should_default_orchestrator(["--hub=false", "-c"]) is True
    assert agy_omo._should_default_orchestrator(["-c"]) is True
