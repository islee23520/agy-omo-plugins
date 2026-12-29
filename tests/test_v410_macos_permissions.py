"""Tests for Task T7: Official macOS TCC permissions guided helper (`macos_permissions.py`)."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo_shortcuts  # noqa: E402
import doctor  # noqa: E402
import engine_installer  # noqa: E402
import fabric_subsystems  # noqa: E402
import macos_permissions  # noqa: E402


@pytest.mark.parametrize("plat", ["linux", "win32"])
def test_non_macos_clean_noop(plat: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(macos_permissions.sys, "platform", plat)
    calls: List[Tuple[List[str], Optional[str]]] = []
    monkeypatch.setattr(macos_permissions, "_run_cmd", lambda cmd, input_text=None: calls.append((list(cmd), input_text)) or True)

    assert macos_permissions.check_accessibility(prompt=False) is None
    assert macos_permissions.check_accessibility(prompt=True) is None
    assert macos_permissions.check_screen_recording(prompt=False) is None
    assert macos_permissions.check_screen_recording(prompt=True) is None

    st = macos_permissions.permission_status()
    assert st == {"applicable": False, "platform": plat, "ready": True, "permissions": {}, "targets": []}

    gr = macos_permissions.run_guided_grant(pane="all", wait=True)
    assert gr["applicable"] is False and gr["ready"] is True and gr["actions"] == []

    for argv in (["status", "--json"], ["open", "accessibility", "--json"], ["reveal", "--json"]):
        assert macos_permissions.main(argv) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["applicable"] is False and payload["platform"] == plat and payload["ready"] is True
    assert calls == []


@pytest.mark.parametrize(
    ("label", "env_overrides", "stdin_tty", "stderr_tty", "isolated", "no_prompt", "expected_reason"),
    [
        ("ssh_connection", {"SSH_CONNECTION": "10.0.0.1 12345 10.0.0.2 22"}, True, True, False, False, "ssh_session"),
        ("ssh_tty", {"SSH_TTY": "/dev/ttys001"}, True, True, False, False, "ssh_session"),
        ("ssh_client", {"SSH_CLIENT": "10.0.0.1 12345 22"}, True, True, False, False, "ssh_session"),
        ("ci", {"CI": "1"}, True, True, False, False, "non_interactive_env"),
        ("github_actions", {"GITHUB_ACTIONS": "true"}, True, True, False, False, "non_interactive_env"),
        ("fleet_deploy", {"OMO_IN_FLEET_DEPLOY": "1"}, True, True, False, False, "non_interactive_env"),
        ("dori_lane", {"DORI_LANE": "1"}, True, True, False, False, "non_interactive_env"),
        ("agy_headless", {"AGY_HEADLESS": "1"}, True, True, False, False, "non_interactive_env"),
        ("omo_non_interactive", {"OMO_NON_INTERACTIVE": "1"}, True, True, False, False, "non_interactive_env"),
        ("isolated_target_home", {}, True, True, True, False, "isolated_target_home"),
        ("no_prompt_flag", {}, True, True, False, True, "no_prompt_flag"),
        ("non_tty_stdin", {}, False, True, False, False, "non_tty"),
        ("non_tty_stderr", {}, True, False, False, False, "non_tty"),
    ],
)
def test_interactive_guard_negative_matrix_never_prompts_or_invokes_gui(
    label: str,
    env_overrides: Dict[str, str],
    stdin_tty: bool,
    stderr_tty: bool,
    isolated: bool,
    no_prompt: bool,
    expected_reason: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(macos_permissions.sys, "platform", "darwin")
    monkeypatch.setattr(macos_permissions, "check_accessibility", lambda prompt=False: False)
    monkeypatch.setattr(macos_permissions, "check_screen_recording", lambda prompt=False: False)
    cmd_calls: List[List[str]] = []
    monkeypatch.setattr(macos_permissions, "_run_cmd", lambda cmd, input_text=None: cmd_calls.append(list(cmd)) or True)

    clean_env = dict(env_overrides)
    assert macos_permissions.is_interactive_macos_gui(
        env=clean_env, stdin_isatty=stdin_tty, stderr_isatty=stderr_tty, isolated=isolated, no_prompt=no_prompt,
    ) is False, f"guard unexpectedly allowed {label}"

    def _forbid_input() -> str:
        raise AssertionError(f"input_fn must never be called for {label}")

    res = macos_permissions.maybe_prompt_after_install(
        isolated=isolated, no_prompt=no_prompt, env=clean_env,
        stdin_isatty=stdin_tty, stderr_isatty=stderr_tty, input_fn=_forbid_input,
    )
    assert res == {"prompted": False, "skipped_reason": expected_reason}
    assert cmd_calls == []


def test_discover_permission_targets_terminal_and_cua_without_personal_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    apps_dir = tmp_path / "Applications"
    ghostty_app = apps_dir / "Ghostty.app"
    agy_app = apps_dir / "Antigravity.app"
    cua_app = apps_dir / "CuaDriver.app"
    for bundle in (ghostty_app, agy_app, cua_app):
        bundle.mkdir(parents=True)

    omo_home = tmp_path / ".omo"
    cua_bin = omo_home / "engines" / "cua-driver" / "darwin-arm64" / "cua-driver"
    cua_bin.parent.mkdir(parents=True)
    cua_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    cua_bin.chmod(0o755)

    monkeypatch.setattr(macos_permissions, "APP_SEARCH_DIRS", (str(apps_dir),))
    monkeypatch.setattr(macos_permissions, "MACOS_CUA_APP_PATH", str(cua_app))
    monkeypatch.setattr(macos_permissions.platform, "machine", lambda: "arm64")

    env = {"TERM_PROGRAM": "ghostty", "OMO_HOME": str(omo_home)}
    targets = macos_permissions.discover_permission_targets(env=env, home=str(tmp_path))

    assert [t["kind"] for t in targets] == ["terminal", "desktop_app", "desktop_app", "desktop_binary"]
    assert targets[0] == {"kind": "terminal", "label": "Ghostty", "path": str(ghostty_app.resolve())}
    assert targets[1]["label"] == "Antigravity" and targets[1]["path"] == str(agy_app.resolve())
    assert targets[2]["label"] == "CuaDriver" and targets[2]["path"] == str(cua_app.resolve())
    assert targets[3] == {"kind": "desktop_binary", "label": "cua-driver", "path": str(cua_bin.resolve())}


def test_mocked_macos_grant_opens_only_missing_panes_reveals_copies_and_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    apps_dir = tmp_path / "Applications"
    iterm_app = apps_dir / "iTerm.app"
    iterm_app.mkdir(parents=True)

    monkeypatch.setattr(macos_permissions.sys, "platform", "darwin")
    monkeypatch.setattr(macos_permissions, "APP_SEARCH_DIRS", (str(apps_dir),))
    monkeypatch.setattr(macos_permissions, "MACOS_CUA_APP_PATH", str(tmp_path / "missing" / "CuaDriver.app"))
    monkeypatch.setattr(macos_permissions, "POLL_INTERVAL_SECONDS", 0.01)
    monkeypatch.setattr(macos_permissions.time, "sleep", lambda _s: None)

    prompt_calls: List[Tuple[str, bool]] = []
    # Accessibility is already granted; Screen Recording starts False then flips to True on 2nd poll.
    scr_seq = iter([False, False, True])

    def fake_acc(prompt: bool = False) -> Optional[bool]:
        prompt_calls.append(("accessibility", prompt))
        return True

    def fake_scr(prompt: bool = False) -> Optional[bool]:
        prompt_calls.append(("screen_recording", prompt))
        return next(scr_seq, True)

    monkeypatch.setattr(macos_permissions, "check_accessibility", fake_acc)
    monkeypatch.setattr(macos_permissions, "check_screen_recording", fake_scr)

    cmd_calls: List[Tuple[List[str], Optional[str]]] = []
    monkeypatch.setattr(macos_permissions, "_run_cmd", lambda cmd, input_text=None: cmd_calls.append((list(cmd), input_text)) or True)

    res = macos_permissions.run_guided_grant(
        pane="all",
        open_settings=True,
        reveal=True,
        copy_path=True,
        wait=True,
        timeout=5.0,
        env={"TERM_PROGRAM": "iTerm.app", "OMO_HOME": str(tmp_path / ".omo")},
        home=str(tmp_path),
        stdin_isatty=True,
        stderr_isatty=True,
    )

    # Triggered native prompt APIs initially
    assert ("accessibility", True) in prompt_calls
    assert ("screen_recording", True) in prompt_calls
    # Opened ONLY the missing ScreenCapture pane, NOT Accessibility!
    assert res["opened_panes"] == ["screen_recording"]
    assert (["open", macos_permissions.SETTINGS_URLS["screen_recording"]], None) in cmd_calls
    assert (["open", macos_permissions.SETTINGS_URLS["accessibility"]], None) not in cmd_calls
    # Revealed target in Finder and copied exact path via pbcopy
    expected_path = str(iterm_app.resolve())
    assert (["open", "-R", expected_path], None) in cmd_calls
    assert (["pbcopy"], expected_path) in cmd_calls
    # Wait loop detected grant flip and exited cleanly
    assert res["waited"] is True
    assert res["granted"] is True
    assert res["ready"] is True
    err_text = capsys.readouterr().err
    assert "Cmd+Shift+G" in err_text and expected_path in err_text


def test_interactive_prompt_accept_and_decline_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    apps_dir = tmp_path / "Applications"
    term_app = apps_dir / "Terminal.app"
    term_app.mkdir(parents=True)

    monkeypatch.setattr(macos_permissions.sys, "platform", "darwin")
    monkeypatch.setattr(macos_permissions, "APP_SEARCH_DIRS", (str(apps_dir),))
    monkeypatch.setattr(macos_permissions, "MACOS_CUA_APP_PATH", str(tmp_path / "none.app"))
    monkeypatch.setattr(macos_permissions, "check_accessibility", lambda prompt=False: False)
    monkeypatch.setattr(macos_permissions, "check_screen_recording", lambda prompt=False: True)
    cmd_calls: List[Tuple[List[str], Optional[str]]] = []
    monkeypatch.setattr(macos_permissions, "_run_cmd", lambda cmd, input_text=None: cmd_calls.append((list(cmd), input_text)) or True)

    env = {"TERM_PROGRAM": "Apple_Terminal", "OMO_HOME": str(tmp_path / ".omo")}
    declined = macos_permissions.maybe_prompt_after_install(
        isolated=False, no_prompt=False, env=env, home=str(tmp_path),
        stdin_isatty=True, stderr_isatty=True, input_fn=lambda: "n\n",
    )
    assert declined == {"prompted": True, "accepted": False, "missing": ["accessibility"]}
    assert cmd_calls == []
    assert "agy-omo permissions grant" in capsys.readouterr().err

    accepted = macos_permissions.maybe_prompt_after_install(
        isolated=False, no_prompt=False, env=env, home=str(tmp_path),
        stdin_isatty=True, stderr_isatty=True, input_fn=lambda: "y\n",
    )
    assert accepted["prompted"] is True and accepted["accepted"] is True
    assert (["open", macos_permissions.SETTINGS_URLS["accessibility"]], None) in cmd_calls
    assert (["open", "-R", str(term_app.resolve())], None) in cmd_calls
    assert (["pbcopy"], str(term_app.resolve())) in cmd_calls


def test_cli_smoke_under_python_isolated_mode_and_desktop_delegation(tmp_path: Path) -> None:
    env = {
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "OMO_HOME": str(tmp_path / ".omo"),
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "OMO_AI_ROOT": "/nonexistent",
    }
    for cmd in (
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "agy_omo.py"), "permissions", "status", "--json"],
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "agy_omo.py"), "desktop", "permissions", "status", "--json"],
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "engine_installer.py"), "permissions", "status", "--json"],
    ):
        proc = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=15)
        assert proc.returncode == 0, f"cmd={cmd} stderr={proc.stderr}"
        data = json.loads(proc.stdout)
        assert "applicable" in data and "ready" in data and "permissions" in data and "targets" in data
        assert data["applicable"] is (sys.platform == "darwin")


def test_subsystem_registry_shortcuts_and_doctor_registration() -> None:
    sub = fabric_subsystems.audit_subsystems()
    assert sub["ok"] is True, sub
    assert "macos_permissions.py" in fabric_subsystems.SUBSYSTEM_OWNERS["ops"]
    assert agy_omo_shortcuts.PY_SCRIPT_MAP["permissions"] == "macos_permissions.py"
    assert "permissions" in agy_omo_shortcuts.SHORTCUT_NAMES
    assert "macos_permissions" in doctor.REQUIRED_SCRIPTS
    assert hasattr(engine_installer, "main")


@pytest.mark.parametrize(
    ("label", "env_overrides", "stdin_tty", "stderr_tty", "expected_reason"),
    [
        ("ssh", {"SSH_CONNECTION": "10.0.0.1 51234 10.0.0.2 22"}, True, True, "ssh_session"),
        ("ci", {"CI": "1"}, True, True, "non_interactive_env"),
        ("fleet_deploy", {"OMO_IN_FLEET_DEPLOY": "1"}, True, True, "non_interactive_env"),
        ("non_tty_stdin", {}, False, True, "non_tty"),
        ("non_tty_stderr", {}, True, False, "non_tty"),
    ],
)
def test_direct_cli_grant_open_reveal_skip_under_ssh_ci_fleet_and_non_tty_unless_forced(
    label: str,
    env_overrides: Dict[str, str],
    stdin_tty: bool,
    stderr_tty: bool,
    expected_reason: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    apps_dir = tmp_path / "Applications"
    term_app = apps_dir / "Terminal.app"
    term_app.mkdir(parents=True)

    monkeypatch.setattr(macos_permissions.sys, "platform", "darwin")
    monkeypatch.setattr(macos_permissions, "APP_SEARCH_DIRS", (str(apps_dir),))
    monkeypatch.setattr(macos_permissions, "MACOS_CUA_APP_PATH", str(tmp_path / "missing.app"))
    for k in (
        "SSH_CONNECTION", "SSH_TTY", "SSH_CLIENT",
        "CI", "GITHUB_ACTIONS", "OMO_IN_FLEET_DEPLOY", "DORI_LANE", "AGY_HEADLESS", "OMO_NON_INTERACTIVE",
    ):
        monkeypatch.delenv(k, raising=False)
    for k, v in env_overrides.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("TERM_PROGRAM", "Apple_Terminal")
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))

    class _FakeStream(io.StringIO):
        def __init__(self, tty: bool) -> None:
            super().__init__()
            self._tty = tty

        def isatty(self) -> bool:
            return self._tty

    monkeypatch.setattr(macos_permissions.sys, "stdin", _FakeStream(stdin_tty))
    monkeypatch.setattr(macos_permissions.sys, "stderr", _FakeStream(stderr_tty))

    prompt_flags: List[bool] = []
    cmd_calls: List[Tuple[List[str], Optional[str]]] = []

    def _check_acc(prompt: bool = False) -> Optional[bool]:
        prompt_flags.append(prompt)
        return False

    def _check_scr(prompt: bool = False) -> Optional[bool]:
        prompt_flags.append(prompt)
        return False

    def _forbid_sleep(_sec: float) -> None:
        raise AssertionError(f"sleep/polling must never run under {label}")

    monkeypatch.setattr(macos_permissions, "check_accessibility", _check_acc)
    monkeypatch.setattr(macos_permissions, "check_screen_recording", _check_scr)
    monkeypatch.setattr(macos_permissions, "_run_cmd", lambda cmd, input_text=None: cmd_calls.append((list(cmd), input_text)) or True)
    monkeypatch.setattr(macos_permissions.time, "sleep", _forbid_sleep)

    # 1. Direct CLI grant --wait, open, and reveal MUST skip cleanly with exit 0 and zero GUI/polling side effects.
    for argv in (
        ["grant", "--wait", "--timeout", "120", "--json"],
        ["open", "accessibility", "--json"],
        ["reveal", "--json"],
    ):
        assert macos_permissions.main(argv) == 0, f"{label} {argv}"
        data = json.loads(capsys.readouterr().out)
        assert data["applicable"] is True
        assert data["platform"] == "darwin"
        assert data["skipped"] is True
        assert data["skipped_reason"] == expected_reason
        assert data["ready"] is False
        assert data["permissions"] == {"accessibility": False, "screen_recording": False}
        assert isinstance(data["targets"], list)

    assert cmd_calls == [], f"GUI commands ran unexpectedly for {label}: {cmd_calls}"
    assert True not in prompt_flags, f"prompt=True ran unexpectedly for {label}"

    # 2. Explicit --force overrides the interactive guard when requested.
    assert macos_permissions.main(["open", "accessibility", "--force", "--json"]) == 0
    forced_open = json.loads(capsys.readouterr().out)
    assert forced_open.get("skipped") is not True
    assert (["open", macos_permissions.SETTINGS_URLS["accessibility"]], None) in cmd_calls

    cmd_calls.clear()
    assert macos_permissions.main(["reveal", "--force", "--json"]) == 0
    forced_reveal = json.loads(capsys.readouterr().out)
    assert forced_reveal.get("skipped") is not True
    assert (["open", "-R", str(term_app.resolve())], None) in cmd_calls
    assert (["pbcopy"], str(term_app.resolve())) in cmd_calls

    cmd_calls.clear()
    forced_grant = macos_permissions.run_guided_grant(
        pane="accessibility", wait=False, env=dict(env_overrides, TERM_PROGRAM="Apple_Terminal"),
        home=str(tmp_path), stdin_isatty=stdin_tty, stderr_isatty=stderr_tty, force=True,
    )
    assert forced_grant.get("skipped") is not True
    assert (["open", macos_permissions.SETTINGS_URLS["accessibility"]], None) in cmd_calls
