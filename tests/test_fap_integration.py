from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import agy_omo  # noqa: E402
import agy_omo_shortcuts  # noqa: E402
import fap_installer  # noqa: E402
import native_substrate  # noqa: E402


def _make_fake_fap_root(tmp_path: Path) -> Path:
    root = tmp_path / "fap-drivers"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "cli.ts").write_text("// cli\n", encoding="utf-8")
    (scripts / "sdk.ts").write_text("// sdk\n", encoding="utf-8")
    return root


def test_fap_installer_locates_root_and_reports_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(fap_installer, "HOME", str(fake_home))
    monkeypatch.delenv("FAP_DRIVERS_ROOT", raising=False)
    assert fap_installer.find_fap_drivers_root() is None
    st_missing = fap_installer.status()
    assert st_missing["installed"] is False
    assert st_missing["spec_repo"] == "https://github.com/islee23520/fap"

    fap_root = _make_fake_fap_root(tmp_path)
    monkeypatch.setenv("FAP_DRIVERS_ROOT", str(fap_root))
    monkeypatch.setattr(fap_installer, "IS_WIN", False)
    monkeypatch.setattr(fap_installer, "find_bun", lambda: "/usr/bin/bun")
    monkeypatch.setattr(fap_installer, "_read_bun_version", lambda _b: "1.5.0")
    assert fap_installer.find_fap_drivers_root() == str(fap_root)
    st_ok = fap_installer.status()
    assert st_ok["installed"] is True
    assert st_ok["cli_present"] is True
    assert st_ok["local_acp_supported"] is True
    assert st_ok["bun_supported"] is True
    assert st_ok["usable"] is True
    assert st_ok["platform_reason"] is None
    assert st_ok["fallback_hint"] is None
    assert st_ok["cli_path"] == str(fap_root / "scripts" / "cli.ts")
    assert st_ok["sdk_path"] == str(fap_root / "scripts" / "sdk.ts")

    # Bun 1.4.5 negative test
    monkeypatch.setattr(fap_installer, "_read_bun_version", lambda _b: "1.4.5")
    st_old_bun = fap_installer.status()
    assert st_old_bun["bun_supported"] is False
    assert st_old_bun["usable"] is False
    assert "1.5.0" in str(st_old_bun["bun_reason"])
    assert "bun upgrade" in str(st_old_bun["bun_reason"])

    # Invalid defaults.json is non-fatal and sets defaults_valid=False + defaults_warning
    defaults_file = fake_home / ".config" / "fap-drivers" / "defaults.json"
    defaults_file.parent.mkdir(parents=True)
    defaults_file.write_text("{broken json", encoding="utf-8")
    monkeypatch.setattr(fap_installer, "_read_bun_version", lambda _b: "1.5.0")
    st_bad_defaults = fap_installer.status()
    assert st_bad_defaults["defaults_exists"] is True
    assert st_bad_defaults["defaults_valid"] is False
    assert bool(str(st_bad_defaults["defaults_warning"] or "").strip())
    assert st_bad_defaults["usable"] is True

    monkeypatch.setattr(fap_installer, "IS_WIN", True)
    st_win = fap_installer.status()
    assert st_win["cli_present"] is True
    assert st_win["local_acp_supported"] is False
    assert st_win["usable"] is False
    assert "libSystem.B.dylib" in str(st_win["platform_reason"])
    assert "libc.so.6" in str(st_win["platform_reason"])
    assert "omo-native_relay" in str(st_win["fallback_hint"])


def test_fap_mcp_fallback_exposes_fap_status(tmp_path: Path) -> None:
    env = dict(os.environ, HOME=str(tmp_path), PATH=os.path.dirname(sys.executable), FAP_DRIVERS_ROOT=str(tmp_path / "missing"))
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "fap_status", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "fap_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    resps = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert [r["id"] for r in resps] == [1, 2, 3]
    assert resps[0]["result"]["serverInfo"]["name"] == "omo-native-fap-fallback"
    assert [t["name"] for t in resps[1]["result"]["tools"]] == ["fap_status"]
    assert resps[2]["result"]["isError"] is True
    assert "agy-omo fap install" in resps[2]["result"]["content"][0]["text"]


def test_agy_omo_fap_shortcut_dispatch_and_eval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fap_root = _make_fake_fap_root(tmp_path)
    bun_bin = tmp_path / "bun"
    bun_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    monkeypatch.setenv("FAP_DRIVERS_ROOT", str(fap_root))
    monkeypatch.setattr(agy_omo_shortcuts, "_find_bun", lambda: str(bun_bin))
    monkeypatch.setattr(fap_installer, "IS_WIN", False)
    monkeypatch.setattr(fap_installer, "_read_bun_version", lambda _b: "1.5.0")

    calls: list[tuple[list[str], dict[str, str] | None]] = []

    def fake_call(cmd: list[str], env: dict[str, str] | None = None) -> int:
        calls.append((list(cmd), dict(env) if env is not None else None))
        return 0

    monkeypatch.setattr(agy_omo_shortcuts.subprocess, "call", fake_call)

    assert "fap" in agy_omo_shortcuts.SHORTCUT_NAMES

    monkeypatch.setattr(sys, "argv", ["agy-omo", "fap", "status"])
    assert agy_omo.main() == 0
    assert calls[-1][0] == [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "fap_installer.py"), "status"]

    monkeypatch.setattr(sys, "argv", ["agy-omo", "fap", "install"])
    assert agy_omo.main() == 0
    assert calls[-1][0] == [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "fap_installer.py"), "install"]

    monkeypatch.setattr(sys, "argv", ["agy-omo", "fap", "harnesses"])
    assert agy_omo.main() == 0
    assert calls[-1][0] == [str(bun_bin), str(fap_root / "scripts" / "cli.ts"), "harnesses"]

    monkeypatch.setattr(sys, "stdin", io.StringIO("return typeof connect;"))
    monkeypatch.setattr(sys, "argv", ["agy-omo", "fap", "eval", "-"])
    assert agy_omo.main() == 0
    assert calls[-1][0][:2] == [str(bun_bin), "-e"]
    assert calls[-1][1] is not None
    assert calls[-1][1]["OMO_FAP_SDK"] == (fap_root / "scripts" / "sdk.ts").resolve().as_uri()
    assert calls[-1][1]["OMO_FAP_CODE"] == "return typeof connect;"

    monkeypatch.setattr(sys, "stdin", io.StringIO("   \n"))
    monkeypatch.setattr(sys, "argv", ["agy-omo", "fap", "eval"])
    assert agy_omo.main() == 2
    assert "Usage: agy-omo fap eval" in capsys.readouterr().err

    for sym in ("sdk", "op_list", "connect", "brief", "REPORT_SCHEMA", "parseReport"):
        assert sym in agy_omo_shortcuts._FAP_EVAL_RUNNER

    # Bun 1.4.5 rejects `agy-omo fap harnesses` with >= 1.5.0 message before calling bun
    calls_before = len(calls)
    monkeypatch.setattr(fap_installer, "_read_bun_version", lambda _b: "1.4.5")
    monkeypatch.setattr(sys, "argv", ["agy-omo", "fap", "harnesses"])
    assert agy_omo.main() != 0
    assert len(calls) == calls_before
    assert ">= 1.5.0" in capsys.readouterr().err


def test_fap_install_or_update_windows_guard_and_posix_codex_skill_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    git_calls: list[list[str]] = []

    def spy_run(cmd, **_kwargs):
        git_calls.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(fap_installer.subprocess, "run", spy_run)
    monkeypatch.setattr(fap_installer, "IS_WIN", True)
    win_res = fap_installer.install_or_update()
    assert win_res["ok"] is False
    assert win_res["unsupported_os"] is True
    assert git_calls == []

    fake_home = tmp_path / "home"
    (fake_home / ".codex").mkdir(parents=True)
    src_repo = fake_home / ".fap-drivers-skill-src"
    (src_repo / ".git").mkdir(parents=True)
    (src_repo / "scripts").mkdir(parents=True)
    (src_repo / "scripts" / "cli.ts").write_text("// cli\n", encoding="utf-8")

    monkeypatch.setattr(fap_installer, "IS_WIN", False)
    monkeypatch.setattr(fap_installer, "HOME", str(fake_home))
    monkeypatch.delenv("FAP_DRIVERS_ROOT", raising=False)
    monkeypatch.setattr(fap_installer.shutil, "which", lambda name, **_k: "/usr/bin/git" if name == "git" else None)
    monkeypatch.setattr(fap_installer, "find_bun", lambda: "/usr/bin/bun")
    monkeypatch.setattr(fap_installer, "_read_bun_version", lambda _b: "1.5.0")

    res = fap_installer.install_or_update()
    assert res["ok"] is True
    assert res["action"] == "updated"
    codex_link = fake_home / ".codex" / "skills" / "fap-drivers"
    assert codex_link.is_symlink()
    assert os.path.realpath(codex_link) == os.path.realpath(src_repo)


def test_fap_mcp_config_skill_and_substrate_wired() -> None:
    mcp_cfg = json.loads((REPO_ROOT / "plugins" / "omo-native" / "mcp_config.json").read_text(encoding="utf-8"))
    fap_srv = mcp_cfg["mcpServers"]["fap"]
    assert fap_srv["command"] == "python3"
    assert fap_srv["args"] == ["-X", "utf8", "-I", "${PLUGIN_ROOT}/scripts/fap_mcp.py"]

    skill_md = REPO_ROOT / "plugins" / "omo-native" / "skills" / "fap" / "SKILL.md"
    assert skill_md.is_file()
    text = skill_md.read_text(encoding="utf-8")
    assert "name: fap" in text
    assert "islee23520/fap" in text
    assert "sisyphuslabs/fap-drivers" in text
    assert native_substrate.get_substrate("fap") is not None
