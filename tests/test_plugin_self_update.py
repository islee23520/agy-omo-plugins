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

import hook_session_start as hss  # noqa: E402
import omo_sync  # noqa: E402
import plugin_self_update as psu  # noqa: E402
import tool_updates  # noqa: E402


def test_check_plugin_update_ttl_cache_offline_and_skip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_file = tmp_path / "plugin-update-state.json"
    monkeypatch.setattr(psu, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "2.6.1")
    calls = {"n": 0}

    def fake_fetch(_r: str | None = None, _b: str | None = None, timeout: float = 2.0) -> str:
        calls["n"] += 1
        return "2.7.0"

    monkeypatch.setattr(psu, "fetch_latest_version", fake_fetch)

    rep1 = psu.check_plugin_update()
    assert calls["n"] == 1
    assert rep1["from_cache"] is False
    assert rep1["update_available"] is True
    assert rep1["installed"] == "2.6.1" and rep1["latest"] == "2.7.0"

    rep2 = psu.check_plugin_update()
    assert calls["n"] == 1
    assert rep2["from_cache"] is True
    assert rep2["update_available"] is True

    monkeypatch.setenv("OMO_SKIP_UPDATE_CHECK", "1")
    assert psu.check_plugin_update(force_refresh=True)["from_cache"] is True
    assert calls["n"] == 1
    monkeypatch.delenv("OMO_SKIP_UPDATE_CHECK")

    assert psu.check_plugin_update(force_refresh=True, offline=True)["from_cache"] is True
    assert calls["n"] == 1

    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "2.7.0")
    cache_file.write_text(json.dumps({"ts": int(time.time()) - 9999, "target": "2.6.1"}), encoding="utf-8")
    rep3 = psu.check_plugin_update()
    assert calls["n"] == 2
    assert rep3["update_available"] is False


def test_sync_install_repo_and_run_self_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing_repo = tmp_path / "existing"
    (existing_repo / ".git").mkdir(parents=True)
    fresh_repo = tmp_path / "fresh"
    cmds: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(psu.subprocess, "run", fake_run)
    ok_pull, p1 = psu.sync_install_repo(repo_dir=str(existing_repo), repo="o/r", branch="main")
    assert ok_pull is True and p1 == str(existing_repo)
    assert cmds[:2] == [
        ["git", "-C", str(existing_repo), "fetch", "origin", "main"],
        ["git", "-C", str(existing_repo), "pull", "--ff-only", "origin", "main"],
    ]

    cmds.clear()
    ok_clone, p2 = psu.sync_install_repo(repo_dir=str(fresh_repo), repo="o/r", branch="main")
    assert ok_clone is True and p2 == str(fresh_repo)
    assert cmds == [["git", "clone", "--branch", "main", "--depth", "1", "https://github.com/o/r.git", str(fresh_repo)]]

    apply_state = tmp_path / "apply.json"
    fake_home = tmp_path / "home"
    inst_root = fake_home / ".gemini" / "config" / "plugins" / "omo-native"
    inst_root.mkdir(parents=True)
    (inst_root / "plugin.json").write_text(json.dumps({"version": "2.7.0"}), encoding="utf-8")
    monkeypatch.setattr(psu, "HOME", str(fake_home))
    monkeypatch.setattr(psu, "APPLY_STATE_PATH", str(apply_state))
    monkeypatch.setattr(psu, "get_installed_version", lambda root=psu.PLUGIN_ROOT: "2.7.0" if str(inst_root) == str(root) else "2.6.1")

    cmds.clear()
    res = psu.run_self_update(fleet=False, repo_dir=str(existing_repo), target="2.7.0")
    assert res["status"] == "ok"
    assert res["before"] == "2.6.1" and res["after"] == "2.7.0"
    install_cmd = cmds[-1]
    assert str(existing_repo / "install.py") in install_cmd
    for flag in ("--with-hc-templates", "--with-statusline", "--install-cli", "--with-full-permissions", "--no-fleet"):
        assert flag in install_cmd
    assert json.loads(apply_state.read_text(encoding="utf-8"))["after"] == "2.7.0"


def test_spawn_background_update_cooldown_and_session_start_wiring(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    apply_state = tmp_path / "apply.json"
    log_path = tmp_path / "log" / "auto.log"
    cache_file = tmp_path / "plugin-update-state.json"
    monkeypatch.setattr(psu, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(psu, "APPLY_STATE_PATH", str(apply_state))
    monkeypatch.setattr(psu, "LOG_PATH", str(log_path))
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "2.6.1")

    popen_calls: list[dict[str, object]] = []  # noqa: OBJECT_OK

    def fake_popen(cmd: list[str], **kw: object) -> object:  # noqa: OBJECT_OK
        popen_calls.append({"cmd": cmd, "kw": kw})
        return None

    monkeypatch.setattr(psu.subprocess, "Popen", fake_popen)
    assert psu.spawn_background_update("2.7.0") is True
    assert len(popen_calls) == 1
    assert "--auto-apply" in popen_calls[0]["cmd"] and "--no-fleet" in popen_calls[0]["cmd"]
    assert psu.spawn_background_update("2.7.0") is False
    assert len(popen_calls) == 1

    # Reset apply state and wire through hook_session_start.main()
    apply_state.unlink()
    monkeypatch.setattr(psu, "fetch_latest_version", lambda *_a, **_kw: "2.7.0")
    monkeypatch.setattr(hss.resume, "hook_state_path", lambda _cid: str(tmp_path / "hook-state.json"))
    monkeypatch.setattr(hss.resume, "candidate_roots", lambda _p: [])
    monkeypatch.setattr(hss, "_build_agent_matrix_message", lambda: "[omo-native agent-matrix] ok")
    clean_tools: tool_updates.ToolUpdatesReport = {
        "checked_at": 1000, "from_cache": True,
        "tools": {
            "omo-ai": {"installed": "5.1.101", "latest": "5.1.101", "update_available": False, "method": "bun", "path": "/bin/omo"},
            "claude": {"installed": "2.1.340", "latest": "2.1.340", "update_available": False, "method": "native", "path": "/bin/claude"},
            "codex": {"installed": "0.175.0", "latest": "0.175.0", "update_available": False, "method": "standalone", "path": "/bin/codex"},
        },
        "outdated": [],
    }
    monkeypatch.setattr(tool_updates, "check_all", lambda timeout=2.0: clean_tools)
    monkeypatch.setattr(hss, "_read_cached_latest", lambda _p: "5.1.101")
    monkeypatch.setattr(omo_sync, "audit_adapters", lambda latest_version=None: {"installed_version": "5.1.101", "engine_matches_omo": True, "engine_version": "5.1.101"})
    monkeypatch.setattr(omo_sync, "write_cache", lambda *_a: {})
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-psu-1"})))

    hss.main()
    sys_msg = json.loads(capsys.readouterr().out)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native plugin-auto-update]" in sys_msg and "2.6.1 -> 2.7.0" in sys_msg
    assert len(popen_calls) == 2

    # When already at 2.7.0, emits [omo-native plugin-version]
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "2.7.0")
    apply_state.unlink()
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-psu-2"})))
    hss.main()
    sys_msg2 = json.loads(capsys.readouterr().out)["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native plugin-version] agy-omo-plugins=2.7.0 (latest)" in sys_msg2
