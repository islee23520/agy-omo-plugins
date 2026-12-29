from __future__ import annotations

import io
import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import harness_probe  # noqa: E402
import hook_session_start as hss  # noqa: E402
import tool_updates  # noqa: E402
import tool_updates_fleet  # noqa: E402


def test_parse_semver_and_is_update_available() -> None:
    assert tool_updates.parse_semver("2.1.339 (Claude Code)") == (2, 1, 339)
    assert tool_updates.parse_semver("codex-cli 0.174.0") == (0, 174, 0)
    assert tool_updates.parse_semver("invalid") is None
    assert tool_updates.is_update_available("2.1.339", "2.1.337") is False
    assert tool_updates.is_update_available("2.1.337", "2.1.339") is True
    assert tool_updates.is_update_available("0.174.0", "0.175.0") is True
    assert tool_updates.is_update_available("5.1.101", "5.1.101") is False


def test_detect_pkg_method_variants(tmp_path: Path) -> None:
    assert tool_updates._detect_pkg_method("/opt/homebrew/bin/codex", "/opt/homebrew/Caskroom/codex/0.174.0/codex", "standalone", False) == "homebrew"
    assert tool_updates._detect_pkg_method("/Users/x/.bun/bin/claude", "/Users/x/.bun/bin/claude", "native", True) == "bun"
    assert tool_updates._detect_pkg_method("/usr/local/bin/claude", "/usr/local/lib/node_modules/@anthropic-ai/claude-code/cli.js", "native", True) == "npm"
    assert tool_updates._detect_pkg_method("/Users/x/.local/bin/claude", "/Users/x/.local/share/claude/versions/2.1.339", "native", True) == "native"
    assert tool_updates._detect_pkg_method("/Users/x/.local/bin/codex", "/Users/x/.codex/packages/standalone/releases/0.174.0-arm64/bin/codex", "standalone", False) == "standalone"

    fake_pacman = tmp_path / "claude"
    fake_pacman.write_text("#!/bin/bash\nexport DISABLE_UPDATES=1\nexec /usr/lib/claude-code/claude\n", encoding="utf-8")
    # Real /usr/bin/claude detection triggers on /usr/bin/claude path
    assert tool_updates._detect_pkg_method("/usr/bin/claude", "/usr/bin/claude", "native", True) == "pacman"


def test_check_all_ttl_cache_offline_and_expiry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache_file = tmp_path / "tool-updates-state.json"
    monkeypatch.setattr(tool_updates, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(
        tool_updates,
        "detect_local_tools",
        lambda: {
            "claude": ("2.1.337", "native", "/bin/claude"),
            "codex": ("0.174.0", "standalone", "/bin/codex"),
        },
    )

    fetch_calls = {"n": 0}

    def fake_fetch(timeout: float = 2.0) -> dict[str, str]:
        fetch_calls["n"] += 1
        return {"claude": "2.1.339", "codex": "0.174.0"}

    monkeypatch.setattr(tool_updates, "fetch_latest_versions", fake_fetch)

    rep1 = tool_updates.check_all()
    assert fetch_calls["n"] == 1
    assert rep1["from_cache"] is False
    assert rep1["outdated"] == ["claude"]

    rep2 = tool_updates.check_all()
    assert fetch_calls["n"] == 1
    assert rep2["from_cache"] is True
    assert rep2["outdated"] == ["claude"]

    monkeypatch.setenv("OMO_SKIP_UPDATE_CHECK", "1")
    rep3 = tool_updates.check_all(force_refresh=True)
    assert fetch_calls["n"] == 1
    assert rep3["from_cache"] is True
    monkeypatch.delenv("OMO_SKIP_UPDATE_CHECK")
    rep4 = tool_updates.check_all(force_refresh=True, offline=True)
    assert fetch_calls["n"] == 1
    assert rep4["from_cache"] is True

    cache_file.write_text(json.dumps({"checked_at": int(time.time()) - 9999, "latest": {"claude": "2.1.337", "codex": "0.174.0"}}), encoding="utf-8")
    rep5 = tool_updates.check_all()
    assert fetch_calls["n"] == 2
    assert rep5["from_cache"] is False


def test_hook_session_start_emits_tool_updates_prompt_for_claude_and_codex(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(hss.resume, "hook_state_path", lambda _cid: str(tmp_path / "hook-state.json"))
    monkeypatch.setattr(hss.resume, "candidate_roots", lambda _p: [])
    monkeypatch.setattr(hss, "_build_agent_matrix_message", lambda: "[omo-native agent-matrix] ok")
    monkeypatch.setattr(hss, "_run_plugin_self_update_check", lambda: "")

    outdated_report: tool_updates.ToolUpdatesReport = {
        "checked_at": 1000,
        "from_cache": False,
        "tools": {
            "claude": {"installed": "2.1.337", "latest": "2.1.339", "update_available": True, "method": "native", "path": "/bin/claude"},
            "codex": {"installed": "0.174.0", "latest": "0.174.0", "update_available": False, "method": "standalone", "path": "/bin/codex"},
        },
        "outdated": ["claude"],
    }
    monkeypatch.setattr(tool_updates, "check_all", lambda timeout=2.0: outdated_report)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c1"})))

    hss.main()
    out = json.loads(capsys.readouterr().out)
    sys_msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native tool-versions]" in sys_msg
    assert "[omo-native tool-updates-prompt]" in sys_msg
    assert "--upgrade claude --fleet" in sys_msg
    assert "[omo-native omo-update-prompt]" not in sys_msg

    clean_report: tool_updates.ToolUpdatesReport = {
        "checked_at": 1000,
        "from_cache": True,
        "tools": {
            "claude": {"installed": "2.1.339", "latest": "2.1.339", "update_available": False, "method": "native", "path": "/bin/claude"},
            "codex": {"installed": "0.174.0", "latest": "0.174.0", "update_available": False, "method": "standalone", "path": "/bin/codex"},
        },
        "outdated": [],
    }
    monkeypatch.setattr(tool_updates, "check_all", lambda timeout=2.0: clean_report)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c2"})))
    hss.main()
    out2 = json.loads(capsys.readouterr().out)
    sys_msg2 = out2["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native tool-versions]" in sys_msg2
    assert "[omo-native tool-updates-prompt]" not in sys_msg2


def test_fleet_upgrade_command_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    assert tool_updates_fleet._upgrade_commands("claude", "native", "/bin/claude") == [["/bin/claude", "update"]]
    assert tool_updates_fleet._upgrade_commands("claude", "pacman", "/usr/bin/claude") == [["sudo", "-n", "pacman", "-Sy", "--noconfirm", "claude-code"]]
    assert tool_updates_fleet._upgrade_commands("claude", "homebrew", "/opt/homebrew/bin/claude") == [
        ["brew", "upgrade", "--cask", "claude-code"],
        ["brew", "upgrade", "claude-code"],
    ]
    assert tool_updates_fleet._upgrade_commands("codex", "standalone", "/bin/codex") == [["/bin/codex", "update"]]

    versions = iter(["2.1.337", "2.1.339"])
    monkeypatch.setattr(tool_updates, "detect_local_tools", lambda: {
        "claude": (next(versions), "native", "/bin/claude"),
        "codex": ("0.174.0", "standalone", "/bin/codex"),
    })
    monkeypatch.setattr(tool_updates_fleet.shutil, "which", lambda cmd, path=None: cmd)
    monkeypatch.setattr(tool_updates_fleet.os.path, "isfile", lambda p: True)
    seen_cmds: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        seen_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="Successfully updated", stderr="")

    monkeypatch.setattr(tool_updates_fleet.subprocess, "run", fake_run)
    res = tool_updates_fleet.upgrade_local_tool("claude")
    assert seen_cmds == [["/bin/claude", "update"]]
    assert res["status"] == "upgraded"
    assert res["before"] == "2.1.337"
    assert res["after"] == "2.1.339"


def test_detect_pkg_method_windows_cmd_shim(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shim = tmp_path / "codex.cmd"
    shim.write_text('@echo off\ncall "C:\\nvm4w\\nodejs\\codex.cmd" %*\n', encoding="utf-8")
    monkeypatch.setattr(tool_updates.os, "name", "nt")
    assert tool_updates._detect_pkg_method(str(shim), str(shim), "standalone", False) == "npm"


def test_find_binary_windows_honors_path_order_and_pathext(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    user_bin = tmp_path / "user_bin"
    extra_dir = tmp_path / "extra_dir"
    user_bin.mkdir()
    extra_dir.mkdir()
    cmd_shim = user_bin / "codex.cmd"
    cmd_shim.write_text("@echo off\n", encoding="utf-8")

    monkeypatch.setattr(harness_probe, "IS_WIN", True)
    monkeypatch.setattr(harness_probe, "_extra_bin_dirs", lambda: [str(extra_dir)])
    monkeypatch.setenv("PATH", str(user_bin))

    ext_env = harness_probe._extended_env()
    assert ext_env["PATH"].split(harness_probe.os.pathsep) == [str(user_bin), str(extra_dir)]

    which_calls: list[str] = []

    def fake_which(name: str, path: str | None = None) -> str | None:
        which_calls.append(name)
        if name == "codex" and path and path.startswith(str(user_bin)):
            return str(cmd_shim)
        return None

    monkeypatch.setattr(harness_probe.shutil, "which", fake_which)
    assert harness_probe.find_binary("codex") == str(cmd_shim)
    assert which_calls == ["codex"]


def test_run_cmd_windows_update_prefers_system32_tar(monkeypatch: pytest.MonkeyPatch) -> None:
    import ntpath

    monkeypatch.setattr(tool_updates_fleet.os, "name", "nt")
    monkeypatch.setattr(tool_updates_fleet.os, "path", ntpath)
    monkeypatch.setattr(tool_updates_fleet.os, "pathsep", ";")
    monkeypatch.setenv("SystemRoot", r"C:\Windows")
    monkeypatch.setattr(
        harness_probe,
        "_extended_env",
        lambda: {"PATH": r"C:\Program Files\Git\usr\bin;C:\Windows\System32"},
    )
    captured_paths: list[str] = []

    def fake_run(cmd: list[str], **kwargs: dict[str, str]) -> subprocess.CompletedProcess[str]:
        env = kwargs["env"]
        assert isinstance(env, dict)
        captured_paths.append(env["PATH"])
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(tool_updates_fleet.subprocess, "run", fake_run)
    rc, _ = tool_updates_fleet._run_cmd([r"C:\dummy\codex.exe", "update"])
    assert rc == 0
    parts = captured_paths[0].split(tool_updates_fleet.os.pathsep)
    assert parts[0] == r"C:\Windows\System32"
    assert parts.index(r"C:\Windows\System32") < parts.index(r"C:\Program Files\Git\usr\bin")


def test_tool_updates_tracks_and_upgrades_optional_omo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_file = tmp_path / "tool-updates-omo.json"
    monkeypatch.setattr(tool_updates, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(
        tool_updates,
        "detect_local_tools",
        lambda: {
            "claude": ("2.1.339", "native", "/bin/claude"),
            "codex": ("0.180.0", "standalone", "/bin/codex"),
            "omo": ("5.1.195", "native", "/bin/omo"),
        },
    )
    monkeypatch.setattr(
        tool_updates,
        "fetch_latest_versions",
        lambda timeout=2.0: {"claude": "2.1.339", "codex": "0.180.0", "omo": "5.1.203"},
    )
    rep = tool_updates.check_all(force_refresh=True)
    assert rep["outdated"] == ["omo"]
    assert rep["tools"]["omo"]["installed"] == "5.1.195"
    assert rep["tools"]["omo"]["latest"] == "5.1.203"
    assert rep["tools"]["omo"]["update_available"] is True

    msg, _ = tool_updates.format_session_start_message(rep, lambda s, a: f"python3 {s} {a}")
    assert "omo=5.1.195->5.1.203 (native)" in msg
    assert "--upgrade omo --fleet" in msg
    banner = tool_updates_fleet.banner_update_lines(rep)
    assert any("omo update available: 5.1.195 -> 5.1.203 (native)" in ln for ln in banner)

    assert tool_updates_fleet._upgrade_commands("omo", "native", "/bin/omo") == [["/bin/omo", "update"]]
    assert tool_updates_fleet._upgrade_commands("omo", "bun", "/x/.bun/bin/omo")[0][-1] == "omo-ai@latest"
    assert tool_updates_fleet._upgrade_commands("omo", "npm", "/x/node_modules/.bin/omo")[0][-1] == "omo-ai@latest"

    # Prerelease-aware SemVer comparison detects beta -> stable upgrades cleanly
    assert tool_updates.is_update_available("5.1.203-beta.1", "5.1.203") is True
    assert tool_updates.is_update_available("5.1.203", "5.1.203-beta.1") is False
    assert tool_updates._extract_omo_version_str("omo 5.1.203-beta.1 (engine: x)") == "5.1.203-beta.1"
