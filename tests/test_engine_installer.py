from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Dict, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import computer_use_mcp  # noqa: E402
import engine_installer  # noqa: E402


def _make_zip_archive(entries: Dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


def _make_targz_archive(entries: Dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in entries.items():
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _setup_mock_win_zip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, binary_bytes: bytes
) -> Tuple[Path, bytes, str]:
    host = "win32-x64"
    asset = "cua-driver-rs-0.88.0-windows-x86_64-binary.zip"
    archive = _make_zip_archive({"bin/cua-driver.exe": binary_bytes})
    sha = hashlib.sha256(archive).hexdigest()

    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("AGY_DESKTOP_MCP_BIN", raising=False)
    monkeypatch.delenv("AGY_DESKTOP_MCP_ARGS", raising=False)
    monkeypatch.delenv("SENPI_DESKTOP_ENGINE", raising=False)
    monkeypatch.setattr(engine_installer, "IS_WIN", True)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: host)
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    monkeypatch.setitem(engine_installer.CUA_DRIVER_ASSETS, host, (asset, sha))
    monkeypatch.setattr(engine_installer, "fetch_bytes", lambda _url: archive)

    dest_dir = tmp_path / ".omo" / "engines" / "cua-driver" / host
    dest_dir.mkdir(parents=True, exist_ok=True)
    return dest_dir, archive, sha


def test_pinned_mit_cua_driver_assets_and_zero_legacy_downloader_refs() -> None:
    assert engine_installer.CUA_DRIVER_REPO == "trycua/cua"
    assert engine_installer.CUA_DRIVER_VERSION == "0.88.0"
    assert engine_installer.CUA_DRIVER_TAG == "cua-driver-rs-v0.88.0"
    expected = {
        "darwin-arm64": ("cua-driver-rs-0.88.0-darwin-arm64-binary.tar.gz", "cd97829dfbddcea47e58fd77c0e2dd4e5ff35165a9ed0beb9cf923423c406c76"),
        "darwin-x64": ("cua-driver-rs-0.88.0-darwin-x86_64-binary.tar.gz", "8c67a51469fc4bf734ce6b3c242d331f6a708290f82722eddc1ff2e1dcace40a"),
        "linux-arm64": ("cua-driver-rs-0.88.0-linux-arm64-binary.tar.gz", "bbebfdf1d8426045f975826513cef30d98cc0d56d6a7455b42d3bdac3e535298"),
        "linux-x64": ("cua-driver-rs-0.88.0-linux-x86_64-binary.tar.gz", "44585fb79cc717f5fb336ebf3c62c60dfc6e656ef522fe65f9bfe2e096bf3610"),
        "win32-arm64": ("cua-driver-rs-0.88.0-windows-arm64-binary.zip", "8ed1c57cf7768e3a400fad53de8717ba76d031e78790bba823bf8d639ac31966"),
        "win32-x64": ("cua-driver-rs-0.88.0-windows-x86_64-binary.zip", "2a0ef06e7daf2ad653a978a4bf9e11d0dcc6da8a25f5cd40fb59ac76d8fcbfcd"),
    }
    assert engine_installer.CUA_DRIVER_ASSETS == expected

    for rel in (
        "plugins/omo-native/scripts/engine_installer.py",
        "plugins/omo-native/scripts/computer_use_mcp.py",
        "plugins/omo-native/skills/computer-use/SKILL.md",
    ):
        src = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "oh-my-openagent" not in src
        assert "resolve_omo_version" not in src
        assert "senpi-desktop-engine-checksums.txt" not in src


def test_hermetic_missing_engine_returns_computer_status_over_stdio(tmp_path: Path) -> None:
    scrubbed_env = {
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "OMO_HOME": str(tmp_path / ".omo"),
        "PATH": os.path.dirname(sys.executable),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
    }
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "computer_status", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "computer_use_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        env=scrubbed_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    resps = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    assert [r["id"] for r in resps] == [1, 2, 3]
    assert resps[0]["result"]["serverInfo"]["name"] == "omo-bundle-computer-fallback"
    assert [t["name"] for t in resps[1]["result"]["tools"]] == ["computer_status"]
    status_text = resps[2]["result"]["content"][0]["text"]
    assert "agy-omo desktop install" in status_text
    assert "AGY_DESKTOP_MCP_BIN" in status_text
    assert "oh-my-openagent" not in status_text


def test_mocked_agy_desktop_mcp_bin_live_stdio_initialize_and_tools_list(tmp_path: Path) -> None:
    mock_server = tmp_path / "mock_desktop_mcp.py"
    mock_server.write_text(
        "\n".join([
            "import json, sys",
            "for line in sys.stdin:",
            "    line = line.strip()",
            "    if not line: continue",
            "    msg = json.loads(line)",
            "    mid, method = msg.get('id'), msg.get('method')",
            "    if mid is None: continue",
            "    if method == 'initialize':",
            "        res = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {'listChanged': False}}, 'serverInfo': {'name': 'mock-cua-desktop', 'version': '0.88.0'}}",
            "    elif method == 'tools/list':",
            "        res = {'tools': [{'name': 'screenshot', 'description': 'Capture screen', 'inputSchema': {'type': 'object', 'properties': {}}}]}",
            "    else:",
            "        res = {}",
            "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')",
            "    sys.stdout.flush()",
        ]) + "\n",
        encoding="utf-8",
    )
    env = {
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "OMO_HOME": str(tmp_path / ".omo"),
        "PATH": os.path.dirname(sys.executable),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "AGY_DESKTOP_MCP_BIN": sys.executable,
        "AGY_DESKTOP_MCP_ARGS": json.dumps(["-I", str(mock_server)]),
    }
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "computer_use_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    resps = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    assert [r["id"] for r in resps] == [1, 2]
    assert resps[0]["result"]["serverInfo"]["name"] == "mock-cua-desktop"
    assert [t["name"] for t in resps[1]["result"]["tools"]] == ["screenshot"]


def test_windows_rename_aside_replaces_running_cua_driver_and_sets_restart_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    new_bytes = b"NEW-CUA-DRIVER-0.88.0"
    dest_dir, _archive, expected_sha = _setup_mock_win_zip(tmp_path, monkeypatch, new_bytes)
    dest_bin = dest_dir / "cua-driver.exe"
    dest_bin.write_bytes(b"OLD-CUA-DRIVER-0.87.0")
    (dest_dir / "release.json").write_text(json.dumps({"version": "0.87.0"}), encoding="utf-8")
    stale_old = dest_dir / "cua-driver.exe.old.999.1"
    stale_old.write_bytes(b"STALE")

    real_replace = engine_installer.os.replace
    first_dest_replace = {"done": False}

    def simulated_ntfs_replace(src: str, dst: str) -> None:
        if dst == str(dest_bin) and src.endswith(".tmp") and not first_dest_replace["done"]:
            first_dest_replace["done"] = True
            raise PermissionError("WinError 5: file in use by running daemon")
        real_replace(src, dst)

    monkeypatch.setattr(engine_installer.os, "replace", simulated_ntfs_replace)

    res = computer_use_mcp.install_engine(target_version="0.88.0", if_outdated=True)
    assert res["installed"] is True
    assert res["version"] == "0.88.0"
    assert res["sha256"] == expected_sha
    assert res["license"] == "MIT"
    assert res["replaced_while_running"] is True
    assert res["restart_required"] is True
    assert dest_bin.read_bytes() == new_bytes
    assert json.loads((dest_dir / "release.json").read_text(encoding="utf-8"))["version"] == "0.88.0"
    assert not stale_old.exists()


def test_windows_rename_aside_rolls_back_when_all_retries_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    new_bytes = b"NEW-CUA-DRIVER-0.88.0"
    old_bytes = b"OLD-CUA-DRIVER-0.87.0"
    dest_dir, _archive, _sha = _setup_mock_win_zip(tmp_path, monkeypatch, new_bytes)
    dest_bin = dest_dir / "cua-driver.exe"
    dest_bin.write_bytes(old_bytes)
    (dest_dir / "release.json").write_text(json.dumps({"version": "0.87.0"}), encoding="utf-8")

    real_replace = engine_installer.os.replace

    def persistent_av_lock_replace(src: str, dst: str) -> None:
        if dst == str(dest_bin) and src.endswith(".tmp"):
            raise PermissionError("WinError 32: AV lock")
        real_replace(src, dst)

    monkeypatch.setattr(engine_installer.os, "replace", persistent_av_lock_replace)

    res = engine_installer.install_engine(target_version="0.88.0")
    assert res["installed"] is False
    assert res["busy"] is True
    assert "rolled back" in str(res.get("error") or "")
    assert dest_bin.read_bytes() == old_bytes
    assert json.loads((dest_dir / "release.json").read_text(encoding="utf-8"))["version"] == "0.87.0"


def test_install_engine_rejects_sha256_tamper_and_path_traversal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest_dir, _archive, _sha = _setup_mock_win_zip(tmp_path, monkeypatch, b"GOOD-BIN")
    dest_bin = dest_dir / "cua-driver.exe"
    dest_bin.write_bytes(b"ORIG")

    monkeypatch.setattr(engine_installer, "fetch_bytes", lambda _u: b"TAMPERED-ARCHIVE")
    with pytest.raises(engine_installer.EngineInstallError, match="SHA-256 mismatch"):
        engine_installer.install_engine(target_version="0.88.0")
    assert dest_bin.read_bytes() == b"ORIG"

    evil_zip = _make_zip_archive({"../escape.exe": b"BAD", "cua-driver.exe": b"OK"})
    evil_sha = hashlib.sha256(evil_zip).hexdigest()
    monkeypatch.setitem(
        engine_installer.CUA_DRIVER_ASSETS,
        "win32-x64",
        ("cua-driver-rs-0.88.0-windows-x86_64-binary.zip", evil_sha),
    )
    monkeypatch.setattr(engine_installer, "fetch_bytes", lambda _u: evil_zip)
    with pytest.raises(engine_installer.EngineInstallError, match="path traversal"):
        engine_installer.install_engine(target_version="0.88.0")
    assert dest_bin.read_bytes() == b"ORIG"

    monkeypatch.setattr(engine_installer, "IS_WIN", False)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: "linux-x64")
    evil_tar = _make_targz_archive({"../escape": b"BAD", "cua-driver": b"OK"})
    monkeypatch.setitem(
        engine_installer.CUA_DRIVER_ASSETS,
        "linux-x64",
        ("cua-driver-rs-0.88.0-linux-x86_64-binary.tar.gz", hashlib.sha256(evil_tar).hexdigest()),
    )
    monkeypatch.setattr(engine_installer, "fetch_bytes", lambda _u: evil_tar)
    with pytest.raises(engine_installer.EngineInstallError, match="path traversal"):
        engine_installer.install_engine(target_version="0.88.0")

    with pytest.raises(engine_installer.EngineInstallError, match="Unpinned"):
        engine_installer.install_engine(target_version="0.99.0")


def test_macos_targz_install_and_doctor_reports_missing_vs_present_cuadriver_app(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = "darwin-arm64"
    asset = "cua-driver-rs-0.88.0-darwin-arm64-binary.tar.gz"
    bin_bytes = b"#!/bin/sh\necho cua-driver\n"
    archive = _make_targz_archive({"cua-driver-rs/cua-driver": bin_bytes})
    archive_sha = hashlib.sha256(archive).hexdigest()

    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("AGY_DESKTOP_MCP_BIN", raising=False)
    monkeypatch.delenv("AGY_DESKTOP_MCP_ARGS", raising=False)
    monkeypatch.delenv("SENPI_DESKTOP_ENGINE", raising=False)
    monkeypatch.setattr(engine_installer, "IS_WIN", False)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: host)
    monkeypatch.setitem(engine_installer.CUA_DRIVER_ASSETS, host, (asset, archive_sha))
    monkeypatch.setattr(engine_installer, "fetch_bytes", lambda _url: archive)

    fake_app = tmp_path / "Applications" / "CuaDriver.app"
    monkeypatch.setattr(engine_installer, "MACOS_APP_PATH", str(fake_app))

    res = engine_installer.install_engine(target_version="0.88.0")
    assert res["installed"] is True
    assert res["macos_app_present"] is False
    assert "cua-driver permissions grant" in str(res.get("macos_app_hint") or "")
    assert Path(res["path"]).read_bytes() == bin_bytes

    doc_missing = engine_installer.doctor_status()
    assert doc_missing["binary"] == res["path"]
    assert doc_missing["kind"] == "cua-driver"
    assert doc_missing["command"] == [res["path"], "mcp"]
    assert doc_missing["host"] == host
    assert doc_missing["version"] == "0.88.0"
    assert doc_missing["macos_app_present"] is False
    assert doc_missing["ready"] is False
    assert "CuaDriver.app" in doc_missing["platform_hint"]
    assert "cua-driver permissions grant" in doc_missing["platform_hint"]

    fake_app.mkdir(parents=True)
    doc_ready = engine_installer.doctor_status()
    assert doc_ready["macos_app_present"] is True
    assert doc_ready["ready"] is True

    monkeypatch.setattr(engine_installer, "fetch_bytes", lambda _u: (_ for _ in ()).throw(AssertionError("should not fetch")))
    up_to_date = engine_installer.install_engine(target_version="0.88.0", if_outdated=True)
    assert up_to_date["installed"] is True
    assert up_to_date["up_to_date"] is True
    assert up_to_date["macos_app_present"] is True


def test_resolution_order_and_platform_doctor_hints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("AGY_DESKTOP_MCP_BIN", raising=False)
    monkeypatch.delenv("AGY_DESKTOP_MCP_ARGS", raising=False)
    monkeypatch.delenv("SENPI_DESKTOP_ENGINE", raising=False)
    monkeypatch.setattr(engine_installer, "IS_WIN", False)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: "linux-x64")

    # Tier 0: none installed
    monkeypatch.setattr(engine_installer.shutil, "which", lambda _name, path=None: None)
    assert engine_installer.resolve_desktop_command() is None

    # Tier 5: cua-driver on PATH
    path_cua = tmp_path / "path-bin" / "cua-driver"
    path_cua.parent.mkdir(parents=True)
    path_cua.write_text("#!/bin/sh\n", encoding="utf-8")
    path_cua.chmod(0o755)
    monkeypatch.setattr(
        engine_installer.shutil,
        "which",
        lambda name, path=None: str(path_cua) if name == "cua-driver" else None,
    )
    assert engine_installer.resolve_desktop_command() == ([str(path_cua), "mcp"], "cua-driver-path")

    # Tier 4: managed MIT cua-driver beats PATH cua-driver
    managed = tmp_path / ".omo" / "engines" / "cua-driver" / "linux-x64" / "cua-driver"
    managed.parent.mkdir(parents=True)
    managed.write_text("#!/bin/sh\n", encoding="utf-8")
    managed.chmod(0o755)
    assert engine_installer.resolve_desktop_command() == ([str(managed), "mcp"], "cua-driver")

    # Tier 3: local senpi-desktop-engine beats managed cua-driver
    local_senpi = tmp_path / ".omo" / "engines" / "senpi-desktop-engine" / "linux-x64" / "senpi-desktop-engine"
    local_senpi.parent.mkdir(parents=True)
    local_senpi.write_text("#!/bin/sh\n", encoding="utf-8")
    local_senpi.chmod(0o755)
    assert engine_installer.senpi_desktop_dir() == str(local_senpi.parent)
    assert engine_installer.senpi_desktop_bin() == str(local_senpi)
    assert engine_installer.resolve_desktop_command() == ([str(local_senpi), "--enable-daemon", "--mcp"], "senpi-desktop-engine")
    assert engine_installer.find_engine() == str(local_senpi)

    # Tier 2: SENPI_DESKTOP_ENGINE env var beats local senpi-desktop-engine
    senpi_bin = tmp_path / "manual-senpi"
    senpi_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    senpi_bin.chmod(0o755)
    monkeypatch.setenv("SENPI_DESKTOP_ENGINE", str(senpi_bin))
    assert engine_installer.resolve_desktop_command() == ([str(senpi_bin), "--enable-daemon", "--mcp"], "manual-senpi")

    # Tier 1: AGY_DESKTOP_MCP_BIN env var beats all
    custom = tmp_path / "custom-desktop-mcp"
    custom.write_text("#!/bin/sh\n", encoding="utf-8")
    custom.chmod(0o755)
    monkeypatch.setenv("AGY_DESKTOP_MCP_BIN", str(custom))
    monkeypatch.setenv("AGY_DESKTOP_MCP_ARGS", "--stdio --flag=1")
    assert engine_installer.resolve_desktop_command() == ([str(custom), "--stdio", "--flag=1"], "custom")

    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert "Wayland" in engine_installer.doctor_status()["platform_hint"]

    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    assert "X11" in engine_installer.doctor_status()["platform_hint"]

    monkeypatch.setattr(engine_installer, "detect_host", lambda: "win32-x64")
    assert "UIA" in engine_installer.doctor_status()["platform_hint"]


def test_senpi_auto_detect_doctor_status_release_json_and_win_exe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("AGY_DESKTOP_MCP_BIN", raising=False)
    monkeypatch.delenv("AGY_DESKTOP_MCP_ARGS", raising=False)
    monkeypatch.delenv("SENPI_DESKTOP_ENGINE", raising=False)
    monkeypatch.setattr(engine_installer, "IS_WIN", False)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: "darwin-arm64")
    monkeypatch.setattr(engine_installer, "MACOS_APP_PATH", str(tmp_path / "MissingCuaDriver.app"))
    monkeypatch.setattr(engine_installer.shutil, "which", lambda _name, path=None: None)

    # Managed cua-driver with its own release.json should NOT leak version when senpi is active
    cua_dir = tmp_path / ".omo" / "engines" / "cua-driver" / "darwin-arm64"
    cua_dir.mkdir(parents=True)
    cua_bin = cua_dir / "cua-driver"
    cua_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    cua_bin.chmod(0o755)
    (cua_dir / "release.json").write_text(json.dumps({"version": "0.88.0"}), encoding="utf-8")

    senpi_dir = tmp_path / ".omo" / "engines" / "senpi-desktop-engine" / "darwin-arm64"
    senpi_dir.mkdir(parents=True)
    senpi_bin = senpi_dir / "senpi-desktop-engine"
    senpi_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    senpi_bin.chmod(0o755)

    # Without release.json: ready=True, version=None, no false CuaDriver.app requirement
    doc_no_meta = engine_installer.doctor_status()
    assert doc_no_meta["ready"] is True
    assert doc_no_meta["kind"] == "senpi-desktop-engine"
    assert doc_no_meta["binary"] == str(senpi_bin)
    assert doc_no_meta["command"] == [str(senpi_bin), "--enable-daemon", "--mcp"]
    assert doc_no_meta["version"] is None
    assert "CuaDriver.app" not in doc_no_meta["platform_hint"]
    assert "Accessibility" in doc_no_meta["platform_hint"]
    assert "Screen Recording" in doc_no_meta["platform_hint"]

    # Non-dict JSON in release.json is ignored gracefully
    (senpi_dir / "release.json").write_text('["not-a-dict"]', encoding="utf-8")
    assert engine_installer.doctor_status()["version"] is None

    # Valid release.json populates version
    (senpi_dir / "release.json").write_text(json.dumps({"version": "5.1.195"}), encoding="utf-8")
    doc_with_meta = engine_installer.doctor_status()
    assert doc_with_meta["ready"] is True
    assert doc_with_meta["kind"] == "senpi-desktop-engine"
    assert doc_with_meta["version"] == "5.1.195"

    # manual-senpi reads sibling release.json and reports ready=True without CuaDriver.app
    manual_dir = tmp_path / "manual-senpi-dir"
    manual_dir.mkdir()
    manual_bin = manual_dir / "senpi-desktop-engine"
    manual_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    manual_bin.chmod(0o755)
    (manual_dir / "release.json").write_text(json.dumps({"version": "5.1.200"}), encoding="utf-8")
    monkeypatch.setenv("SENPI_DESKTOP_ENGINE", str(manual_bin))
    doc_manual = engine_installer.doctor_status()
    assert doc_manual["ready"] is True
    assert doc_manual["kind"] == "manual-senpi"
    assert doc_manual["version"] == "5.1.200"
    assert "CuaDriver.app" not in doc_manual["platform_hint"]

    # Windows .exe detection under <omo_home>/engines/senpi-desktop-engine/win32-x64/
    monkeypatch.delenv("SENPI_DESKTOP_ENGINE", raising=False)
    monkeypatch.setattr(engine_installer, "IS_WIN", True)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: "win32-x64")
    win_senpi = tmp_path / ".omo" / "engines" / "senpi-desktop-engine" / "win32-x64" / "senpi-desktop-engine.exe"
    win_senpi.parent.mkdir(parents=True)
    win_senpi.write_bytes(b"MZ-stub")
    assert engine_installer.senpi_desktop_bin() == str(win_senpi)
    assert engine_installer.resolve_desktop_command() == ([str(win_senpi), "--enable-daemon", "--mcp"], "senpi-desktop-engine")


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable bit check only applies on non-Windows hosts")
def test_non_executable_senpi_on_posix_skipped_and_falls_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("AGY_DESKTOP_MCP_BIN", raising=False)
    monkeypatch.delenv("AGY_DESKTOP_MCP_ARGS", raising=False)
    monkeypatch.delenv("SENPI_DESKTOP_ENGINE", raising=False)
    monkeypatch.setattr(engine_installer, "IS_WIN", False)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: "darwin-arm64")
    monkeypatch.setattr(engine_installer.shutil, "which", lambda _name, path=None: None)

    # Non-executable local senpi-desktop-engine must be skipped cleanly
    non_exec_local = tmp_path / ".omo" / "engines" / "senpi-desktop-engine" / "darwin-arm64" / "senpi-desktop-engine"
    non_exec_local.parent.mkdir(parents=True)
    non_exec_local.write_text("#!/bin/sh\n", encoding="utf-8")
    non_exec_local.chmod(0o644)

    # Non-executable SENPI_DESKTOP_ENGINE must also be skipped cleanly
    non_exec_env = tmp_path / "non-exec-senpi"
    non_exec_env.write_text("#!/bin/sh\n", encoding="utf-8")
    non_exec_env.chmod(0o644)
    monkeypatch.setenv("SENPI_DESKTOP_ENGINE", str(non_exec_env))

    assert engine_installer.senpi_desktop_bin() is None
    assert engine_installer.resolve_desktop_command() is None

    # Falls through cleanly to managed MIT cua-driver
    managed = tmp_path / ".omo" / "engines" / "cua-driver" / "darwin-arm64" / "cua-driver"
    managed.parent.mkdir(parents=True)
    managed.write_text("#!/bin/sh\n", encoding="utf-8")
    managed.chmod(0o755)
    assert engine_installer.resolve_desktop_command() == ([str(managed), "mcp"], "cua-driver")


def test_cli_doctor_and_install_error_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("AGY_DESKTOP_MCP_BIN", raising=False)
    monkeypatch.delenv("SENPI_DESKTOP_ENGINE", raising=False)
    monkeypatch.setattr(engine_installer.shutil, "which", lambda _name, path=None: None)

    rc = engine_installer.main(["doctor"])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ready"] is False
    assert report["pinned_tag"] == "cua-driver-rs-v0.88.0"

    rc_err = engine_installer.main(["install", "--version", "9.9.9"])
    assert rc_err == 1
    err_out = json.loads(capsys.readouterr().out)
    assert err_out["installed"] is False
    assert "Unpinned" in err_out["error"]


def test_corrupt_utf8_release_json_and_custom_override_no_version_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("AGY_DESKTOP_MCP_BIN", raising=False)
    monkeypatch.delenv("AGY_DESKTOP_MCP_ARGS", raising=False)
    monkeypatch.delenv("SENPI_DESKTOP_ENGINE", raising=False)
    monkeypatch.setattr(engine_installer, "IS_WIN", False)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: "darwin-arm64")
    monkeypatch.setattr(engine_installer.shutil, "which", lambda _name, path=None: None)

    # Seed managed cua-driver release.json so any accidental leak is detected immediately.
    managed_dir = tmp_path / ".omo" / "engines" / "cua-driver" / "darwin-arm64"
    managed_dir.mkdir(parents=True)
    (managed_dir / "release.json").write_text(json.dumps({"version": "0.88.0"}), encoding="utf-8")

    # 1. Invalid UTF-8 in release.json returns None instead of raising UnicodeDecodeError.
    senpi_dir = tmp_path / ".omo" / "engines" / "senpi-desktop-engine" / "darwin-arm64"
    senpi_dir.mkdir(parents=True)
    senpi_bin = senpi_dir / "senpi-desktop-engine"
    senpi_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    senpi_bin.chmod(0o755)
    (senpi_dir / "release.json").write_bytes(b"\xff\xfe\x80\x81")
    doc_bad_utf8 = engine_installer.doctor_status()
    assert doc_bad_utf8["kind"] == "senpi-desktop-engine"
    assert doc_bad_utf8["ready"] is True
    assert doc_bad_utf8["version"] is None

    # 2. Custom AGY_DESKTOP_MCP_BIN without sibling release.json returns None (never leaks managed 0.88.0).
    custom_dir = tmp_path / "custom-engine"
    custom_dir.mkdir()
    custom_bin = custom_dir / "my-desktop-mcp"
    custom_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    custom_bin.chmod(0o755)
    monkeypatch.setenv("AGY_DESKTOP_MCP_BIN", str(custom_bin))
    doc_custom_none = engine_installer.doctor_status()
    assert doc_custom_none["kind"] == "custom"
    assert doc_custom_none["ready"] is True
    assert doc_custom_none["version"] is None

    # 3. Custom AGY_DESKTOP_MCP_BIN with sibling release.json reads its own version.
    (custom_dir / "release.json").write_text(json.dumps({"version": "5.2.0"}), encoding="utf-8")
    doc_custom_ver = engine_installer.doctor_status()
    assert doc_custom_ver["version"] == "5.2.0"

    # 4. PATH cua-driver does not leak managed cua-driver release.json version.
    monkeypatch.delenv("AGY_DESKTOP_MCP_BIN", raising=False)
    senpi_bin.unlink()
    path_bin = tmp_path / "usr-bin" / "cua-driver"
    path_bin.parent.mkdir()
    path_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    path_bin.chmod(0o755)
    monkeypatch.setattr(engine_installer.shutil, "which", lambda name, path=None: str(path_bin) if name == "cua-driver" else None)
    doc_path = engine_installer.doctor_status()
    assert doc_path["kind"] == "cua-driver-path"
    assert doc_path["version"] is None
