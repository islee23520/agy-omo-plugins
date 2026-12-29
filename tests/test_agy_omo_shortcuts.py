from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import agy_omo  # noqa: E402
import agy_omo_shortcuts  # noqa: E402


def test_shortcuts_have_zero_omo_ai_or_omowright_coupling() -> None:
    src = (NATIVE_SCRIPTS / "agy_omo_shortcuts.py").read_text(encoding="utf-8")
    assert "OMO_AI_ROOT" not in src
    assert "omo-ai" not in src
    assert "omowright" not in src
    for removed in ("_GH_EVAL_RUNNER", "_find_omo_ai_root", "_find_omowright_run"):
        assert not hasattr(agy_omo_shortcuts, removed)
    for dropped in ("sync", "omo-isolated"):
        assert dropped not in agy_omo_shortcuts.SHORTCUT_NAMES
        assert dropped not in agy_omo_shortcuts.PY_SCRIPT_MAP
    for expected in ("gh", "github", "query", "sessions", "lsp", "desktop", "browser", "bsk"):
        assert expected in agy_omo_shortcuts.SHORTCUT_NAMES


def test_standalone_shortcut_dispatch_without_bun_or_omo_ai(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMO_AI_ROOT", "/nonexistent")
    monkeypatch.setattr(agy_omo_shortcuts, "_find_bun", lambda: None)

    calls: list[tuple[list[str], dict[str, str] | None]] = []

    def fake_call(cmd: list[str], env: dict[str, str] | None = None) -> int:
        calls.append((list(cmd), env))
        return 7

    monkeypatch.setattr(agy_omo_shortcuts.subprocess, "call", fake_call)

    cases = [
        ("gh", ["pr", "view"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "gh_shortcut.py"), "pr", "view"]),
        ("github", ["issue", "list"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "gh_shortcut.py"), "issue", "list"]),
        ("query", ["--doctor"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "query_shortcut.py"), "--doctor"]),
        ("sessions", ["list"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "sessions_cli.py"), "list"]),
        ("lsp", ["doctor"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "lsp_installer.py"), "doctor"]),
        ("desktop", ["doctor"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "engine_installer.py"), "doctor"]),
        ("loop", ["status"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), "status"]),
        ("ulw", ["status"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), "status"]),
        ("ledger", ["boulder-status"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "omo_ledger.py"), "boulder-status"]),
        ("dag", ["list"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "dag_store.py"), "list"]),
        ("palace", ["--mode", "diff"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "palace_diff_render.py"), "--mode", "diff"]),
        ("reload", [], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "hot_reload_lanes.py")]),
        ("fleet", ["--dry-run"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "deploy_hc_fleet.py"), "--dry-run"]),
        ("unpublished", ["--cwd", "."], [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "plugins/omo-native/skills/get-unpublished-changes/scripts/unpublished_changes.py"), "--cwd", "."]),
    ]

    for alias, args, expected in cases:
        calls.clear()
        monkeypatch.setattr(sys, "argv", ["agy-omo", alias, *args])
        rc = agy_omo.main()
        assert rc == 7, f"alias={alias}"
        assert len(calls) == 1
        assert calls[0][0] == expected


def test_browser_and_bsk_standalone_helper_doctor_install_eval_and_passthrough(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OMO_AI_ROOT", "/nonexistent")
    monkeypatch.setattr(agy_omo_shortcuts, "_find_bun", lambda: None)

    fake_bsk = tmp_path / "bsk"
    fake_bsk.write_text("#!/bin/sh\n", encoding="utf-8")
    fake_bsk.chmod(0o755)

    monkeypatch.setattr(agy_omo_shortcuts, "_find_bsk", lambda: str(fake_bsk))
    monkeypatch.setattr(sys, "argv", ["agy-omo", "browser", "doctor"])
    assert agy_omo.main() == 0
    doc_ok = json.loads(capsys.readouterr().out)
    assert doc_ok["ok"] is True
    assert doc_ok["binary"] == str(fake_bsk)
    assert doc_ok["repo"] == "Tencent/BrowserSkill"
    assert doc_ok["license"] == "MIT"

    monkeypatch.setattr(agy_omo_shortcuts, "_find_bsk", lambda: None)
    monkeypatch.setattr(sys, "argv", ["agy-omo", "bsk", "doctor"])
    assert agy_omo.main() == 0
    doc_missing = json.loads(capsys.readouterr().out)
    assert doc_missing["ok"] is False
    assert doc_missing["binary"] is None

    monkeypatch.setattr(sys, "argv", ["agy-omo", "browser", "install"])
    assert agy_omo.main() == 0
    install_out = capsys.readouterr().out
    assert "Tencent/BrowserSkill/main/install.sh" in install_out
    assert "Tencent/BrowserSkill/main/install.ps1" in install_out
    assert "chrome://extensions" in install_out

    monkeypatch.setattr(sys, "argv", ["agy-omo", "browser", "eval", "return 1"])
    assert agy_omo.main() == 2
    eval_err = capsys.readouterr().err
    assert "omo-bundle_bsk" in eval_err
    assert "/browser" in eval_err

    monkeypatch.setattr(sys, "argv", ["agy-omo", "bsk", "tabs"])
    assert agy_omo.main() == 1
    assert "BrowserSkill CLI" in capsys.readouterr().err

    calls: list[list[str]] = []
    monkeypatch.setattr(agy_omo_shortcuts, "_find_bsk", lambda: str(fake_bsk))
    monkeypatch.setattr(agy_omo_shortcuts.subprocess, "call", lambda cmd, env=None: calls.append(list(cmd)) or 0)
    monkeypatch.setattr(sys, "argv", ["agy-omo", "bsk", "tabs", "--json"])
    assert agy_omo.main() == 0
    assert calls == [[str(fake_bsk), "tabs", "--json"]]
