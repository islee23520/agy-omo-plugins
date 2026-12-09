from __future__ import annotations

import importlib.util
import io
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import agy_omo  # noqa: E402
import agy_omo_shortcuts  # noqa: E402


def _load_bundle_compiler():
    spec = importlib.util.spec_from_file_location(
        "bundle_skill_compiler_shortcuts_test", str(BUNDLE_SCRIPTS / "skill_compiler.py")
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _make_fake_omo(tmp_path: Path) -> Path:
    omo_root = tmp_path / "omo-ai"
    gh_scripts = omo_root / "plugin" / "skills" / "github" / "scripts"
    sess_scripts = omo_root / "plugin" / "skills" / "coding-agent-sessions" / "scripts"
    ds_scripts = omo_root / "plugin" / "skills" / "data-scientist" / "scripts"
    for d in (gh_scripts, sess_scripts, ds_scripts):
        d.mkdir(parents=True, exist_ok=True)
    (gh_scripts / "cli.ts").write_text("// cli\n", encoding="utf-8")
    (gh_scripts / "sdk.ts").write_text("// sdk\n", encoding="utf-8")
    (sess_scripts / "cli.ts").write_text("// sessions\n", encoding="utf-8")
    (ds_scripts / "quick-query.py").write_text("# query\n", encoding="utf-8")
    return omo_root


def test_shortcut_dispatch_for_all_aliases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    omo_root = _make_fake_omo(tmp_path)
    bun_bin = tmp_path / "bun"
    bun_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    omowright = tmp_path / "omowright_run.mjs"
    omowright.write_text("// browser\n", encoding="utf-8")

    monkeypatch.setenv("OMO_AI_ROOT", str(omo_root))
    monkeypatch.setattr(agy_omo_shortcuts, "_find_bun", lambda: str(bun_bin))
    monkeypatch.setattr(agy_omo_shortcuts, "_find_omowright_run", lambda _sd: str(omowright))

    calls: list[tuple[list[str], dict[str, str] | None]] = []

    def fake_call(cmd: list[str], env: dict[str, str] | None = None) -> int:
        calls.append((list(cmd), env))
        return 7

    monkeypatch.setattr(agy_omo_shortcuts.subprocess, "call", fake_call)

    cases = [
        ("gh", ["pr", "view"], [str(bun_bin), str(omo_root / "plugin/skills/github/scripts/cli.ts"), "pr", "view"]),
        ("github", ["issue", "list"], [str(bun_bin), str(omo_root / "plugin/skills/github/scripts/cli.ts"), "issue", "list"]),
        ("browser", ["doctor"], [str(bun_bin), str(omowright), "doctor"]),
        ("bsk", ["install"], [str(bun_bin), str(omowright), "install"]),
        ("sessions", ["list"], [str(bun_bin), str(omo_root / "plugin/skills/coding-agent-sessions/scripts/cli.ts"), "list"]),
        ("loop", ["status"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), "status"]),
        ("ulw", ["status"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), "status"]),
        ("ledger", ["boulder-status"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "omo_ledger.py"), "boulder-status"]),
        ("dag", ["list"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "dag_store.py"), "list"]),
        ("palace", ["--mode", "diff"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "palace_diff_render.py"), "--mode", "diff"]),
        ("sync", ["--check"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "omo_sync.py"), "--check"]),
        ("reload", [], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "hot_reload_lanes.py")]),
        ("fleet", ["--dry-run"], [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "deploy_hc_fleet.py"), "--dry-run"]),
        ("unpublished", ["--cwd", "."], [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "plugins/omo-native/skills/get-unpublished-changes/scripts/unpublished_changes.py"), "--cwd", "."]),
        ("query", ["a.csv"], [sys.executable, "-X", "utf8", "-I", str(omo_root / "plugin/skills/data-scientist/scripts/quick-query.py"), "a.csv"]),
    ]

    for alias, args, expected in cases:
        calls.clear()
        monkeypatch.setattr(sys, "argv", ["agy-omo", alias, *args])
        rc = agy_omo.main()
        assert rc == 7
        assert len(calls) == 1
        assert calls[0][0] == expected


def test_gh_eval_modes_and_empty_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    omo_root = _make_fake_omo(tmp_path)
    bun_bin = tmp_path / "bun"
    bun_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("OMO_AI_ROOT", str(omo_root))
    monkeypatch.setattr(agy_omo_shortcuts, "_find_bun", lambda: str(bun_bin))

    calls: list[tuple[list[str], dict[str, str]]] = []

    def fake_call(cmd: list[str], env: dict[str, str] | None = None) -> int:
        assert env is not None
        calls.append((list(cmd), dict(env)))
        return 0

    monkeypatch.setattr(agy_omo_shortcuts.subprocess, "call", fake_call)

    script_file = tmp_path / "check.ts"
    script_file.write_text("return typeof client.pr.view;", encoding="utf-8")

    # 1. -f <file>
    monkeypatch.setattr(sys, "argv", ["agy-omo", "gh", "eval", "-f", str(script_file)])
    assert agy_omo.main() == 0
    assert calls[-1][0][:2] == [str(bun_bin), "-e"]
    assert calls[-1][1]["OMO_GH_SDK"] == (omo_root / "plugin/skills/github/scripts/sdk.ts").resolve().as_uri()
    assert calls[-1][1]["OMO_GH_CODE"] == "return typeof client.pr.view;"

    # 2. Inline code
    monkeypatch.setattr(sys, "argv", ["agy-omo", "gh", "eval", "return 42"])
    assert agy_omo.main() == 0
    assert calls[-1][1]["OMO_GH_CODE"] == "return 42"

    # 3. Stdin with '-'
    monkeypatch.setattr(sys, "stdin", io.StringIO("return 'ok'\n"))
    monkeypatch.setattr(sys, "argv", ["agy-omo", "gh", "eval", "-"])
    assert agy_omo.main() == 0
    assert calls[-1][1]["OMO_GH_CODE"] == "return 'ok'\n"

    # 4. Empty code returns rc=2
    monkeypatch.setattr(sys, "stdin", io.StringIO("   \n"))
    monkeypatch.setattr(sys, "argv", ["agy-omo", "gh", "eval"])
    assert agy_omo.main() == 2
    assert "Usage: agy-omo gh eval" in capsys.readouterr().err


def test_shortcut_missing_bun_or_omo_returns_rc1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    omo_root = _make_fake_omo(tmp_path)
    monkeypatch.setenv("OMO_AI_ROOT", str(omo_root))
    monkeypatch.setattr(agy_omo_shortcuts, "_find_bun", lambda: None)

    monkeypatch.setattr(sys, "argv", ["agy-omo", "gh", "pr", "list"])
    assert agy_omo.main() == 1
    assert "`bun` binary not found" in capsys.readouterr().err

    monkeypatch.setattr(agy_omo_shortcuts, "_find_omo_ai_root", lambda: None)
    monkeypatch.setattr(sys, "argv", ["agy-omo", "gh", "pr", "list"])
    assert agy_omo.main() == 1
    assert "`omo-ai` installation not found" in capsys.readouterr().err


def test_skill_compiler_github_uses_short_agy_omo_cli() -> None:
    sc = _load_bundle_compiler()
    compiled, _ = sc.compile_skill_markdown("github", "---\nname: github\ndescription: g\n---\n# GitHub\n", "5.1.99")
    assert "agy-omo gh" in compiled
    assert "agy-omo gh eval" in compiled
    assert "~/.bun/bin/bun -e" not in compiled
