from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import computer_use_mcp  # noqa: E402
import engine_installer  # noqa: E402


def _setup_fake_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, binary_bytes: bytes
) -> Path:
    sha = hashlib.sha256(binary_bytes).hexdigest()
    host = "win32-x64"
    asset = "senpi-desktop-engine-win32-x64.exe"
    checksums = f"{sha}  {asset}\n".encode("utf-8")

    monkeypatch.setattr(engine_installer, "HOME", str(tmp_path))
    monkeypatch.setattr(engine_installer, "IS_WIN", True)
    monkeypatch.setattr(engine_installer, "detect_host", lambda: host)
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    def fake_fetch(url: str) -> bytes:
        if url.endswith("checksums.txt"):
            return checksums
        return binary_bytes

    monkeypatch.setattr(engine_installer, "fetch_bytes", fake_fetch)
    dest_dir = tmp_path / ".omo" / "engines" / "senpi-desktop-engine" / host
    dest_dir.mkdir(parents=True, exist_ok=True)
    return dest_dir


def test_windows_rename_aside_replaces_running_engine_and_sets_restart_required(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    new_bytes = b"NEW-ENGINE-5.1.99"
    dest_dir = _setup_fake_download(tmp_path, monkeypatch, new_bytes)
    dest_bin = dest_dir / "senpi-desktop-engine.exe"
    dest_bin.write_bytes(b"OLD-ENGINE-5.1.92")
    (dest_dir / "release.json").write_text(json.dumps({"version": "5.1.92"}), encoding="utf-8")
    stale_old = dest_dir / "senpi-desktop-engine.exe.old.999.1"
    stale_old.write_bytes(b"STALE")

    real_replace = engine_installer.os.replace
    first_dest_replace = {"done": False}

    def simulated_ntfs_replace(src: str, dst: str) -> None:
        if dst == str(dest_bin) and src.endswith(".tmp") and not first_dest_replace["done"]:
            first_dest_replace["done"] = True
            raise PermissionError("WinError 5: file in use by running daemon")
        real_replace(src, dst)

    monkeypatch.setattr(engine_installer.os, "replace", simulated_ntfs_replace)

    res = computer_use_mcp.install_engine(target_version="5.1.99", if_outdated=True)
    assert res["installed"] is True
    assert res["version"] == "5.1.99"
    assert res["replaced_while_running"] is True
    assert res["restart_required"] is True
    assert dest_bin.read_bytes() == new_bytes
    assert json.loads((dest_dir / "release.json").read_text(encoding="utf-8"))["version"] == "5.1.99"
    assert not stale_old.exists()


def test_windows_rename_aside_rolls_back_when_all_retries_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    new_bytes = b"NEW-ENGINE-5.1.99"
    old_bytes = b"OLD-ENGINE-5.1.92"
    dest_dir = _setup_fake_download(tmp_path, monkeypatch, new_bytes)
    dest_bin = dest_dir / "senpi-desktop-engine.exe"
    dest_bin.write_bytes(old_bytes)
    (dest_dir / "release.json").write_text(json.dumps({"version": "5.1.92"}), encoding="utf-8")

    real_replace = engine_installer.os.replace

    def persistent_av_lock_replace(src: str, dst: str) -> None:
        if dst == str(dest_bin) and src.endswith(".tmp"):
            raise PermissionError("WinError 32: AV lock")
        real_replace(src, dst)

    monkeypatch.setattr(engine_installer.os, "replace", persistent_av_lock_replace)

    res = engine_installer.install_engine(target_version="5.1.99")
    assert res["installed"] is False
    assert res["busy"] is True
    assert "rolled back" in str(res.get("error") or "")
    assert dest_bin.read_bytes() == old_bytes
    assert json.loads((dest_dir / "release.json").read_text(encoding="utf-8"))["version"] == "5.1.92"


def test_installed_engine_version_survives_corrupt_engines_release_and_reads_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(engine_installer, "HOME", str(tmp_path))
    monkeypatch.setattr(engine_installer, "detect_host", lambda: "darwin-arm64")
    eng = tmp_path / ".omo" / "engines" / "senpi-desktop-engine" / "darwin-arm64"
    cache = tmp_path / ".omo" / "cache" / "senpi-desktop-engine" / "darwin-arm64"
    eng.mkdir(parents=True)
    cache.mkdir(parents=True)
    (eng / "release.json").write_text("{corrupt json", encoding="utf-8")
    (cache / "release.json").write_text(json.dumps({"version": "5.1.99"}), encoding="utf-8")

    assert engine_installer.installed_engine_version() == "5.1.99"


def test_install_engine_rejects_sha256_mismatch_without_touching_dest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dest_dir = _setup_fake_download(tmp_path, monkeypatch, b"EXPECTED")
    dest_bin = dest_dir / "senpi-desktop-engine.exe"
    dest_bin.write_bytes(b"ORIG")

    monkeypatch.setattr(
        engine_installer,
        "fetch_bytes",
        lambda u: f"{'a' * 64}  senpi-desktop-engine-win32-x64.exe\n".encode("utf-8") if u.endswith("checksums.txt") else b"TAMPERED",
    )
    with pytest.raises(engine_installer.EngineInstallError):
        engine_installer.install_engine(target_version="5.1.99")
    assert dest_bin.read_bytes() == b"ORIG"
