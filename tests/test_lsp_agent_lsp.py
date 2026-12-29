from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import time
import zipfile
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import lsp_installer  # noqa: E402
import lsp_mcp  # noqa: E402


def _make_tar_gz(entries: List[Tuple[str, bytes]], symlinks: List[Tuple[str, str]] = ()) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in entries:
            info = tarfile.TarInfo(name=name)
            info.size = len(data)
            info.mode = 0o755
            tf.addfile(info, io.BytesIO(data))
        for name, target in symlinks:
            info = tarfile.TarInfo(name=name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tf.addfile(info)
    return buf.getvalue()


def _make_zip(entries: List[Tuple[str, bytes]], symlinks: List[Tuple[str, str]] = ()) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
        for name, target in symlinks:
            zi = zipfile.ZipInfo(name)
            zi.external_attr = (stat.S_IFLNK | 0o777) << 16
            zf.writestr(zi, target)
    return buf.getvalue()


def test_lsp_mcp_missing_binary_serves_fallback_status_hermetic(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        {
            "HOME": str(tmp_path),
            "OMO_HOME": str(tmp_path / ".omo"),
            "OMO_AI_ROOT": "/nonexistent",
            "AGY_LSP_BIN": "",
            "AGY_LSP_ARGS": "",
            "PATH": os.path.dirname(sys.executable),
        }
    )
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "lsp_status", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "lsp_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    assert [m["id"] for m in lines] == [1, 2, 3]
    assert lines[0]["result"]["serverInfo"]["name"] == "omo-bundle-lsp-fallback"
    assert [t["name"] for t in lines[1]["result"]["tools"]] == ["lsp_status"]
    call_res = lines[2]["result"]
    assert call_res["isError"] is True
    msg = call_res["content"][0]["text"]
    assert "agy-omo lsp install" in msg
    assert "blackwell-systems/agent-lsp" in msg


def test_lsp_installer_clean_tar_install_and_tamper_rejection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_bytes = b"#!/bin/sh\necho fake-agent-lsp\n"
    archive = _make_tar_gz([("agent-lsp_0.30.1/agent-lsp", bin_bytes)])
    archive_sha = hashlib.sha256(archive).hexdigest()

    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.setenv("AGY_LSP_BIN", "")
    monkeypatch.setattr(lsp_installer, "IS_WIN", False)
    monkeypatch.setattr(lsp_installer, "detect_host", lambda: "darwin-arm64")
    monkeypatch.setattr(
        lsp_installer,
        "PINNED_ASSETS",
        {"darwin-arm64": ("agent-lsp_darwin_arm64.tar.gz", archive_sha)},
    )
    monkeypatch.setattr(lsp_installer, "fetch_bytes", lambda _url: archive)

    res = lsp_installer.install_agent_lsp(version="0.30.1")
    assert res["installed"] is True
    assert res["version"] == "0.30.1"
    assert res["sha256"] == archive_sha
    dest = Path(res["path"])
    assert dest.is_file()
    assert dest.read_bytes() == bin_bytes
    assert os.access(str(dest), os.X_OK)
    meta = json.loads((dest.parent / "release.json").read_text(encoding="utf-8"))
    assert meta["version"] == "0.30.1"
    assert meta["sha256"] == archive_sha
    assert lsp_installer.find_lsp_binary() == str(dest)

    res2 = lsp_installer.install_agent_lsp(version="0.30.1", force=False)
    assert res2["installed"] is True
    assert res2["up_to_date"] is True

    tampered = _make_tar_gz([("agent-lsp", b"TAMPERED")])
    monkeypatch.setattr(lsp_installer, "fetch_bytes", lambda _url: tampered)
    with pytest.raises(lsp_installer.LspInstallError, match="SHA-256 mismatch"):
        lsp_installer.install_agent_lsp(version="0.30.1", force=True)
    assert dest.read_bytes() == bin_bytes


def test_lsp_installer_custom_version_verifies_checksums_txt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_bytes = b"AGENT-LSP-0.30.2"
    archive = _make_tar_gz([("agent-lsp", bin_bytes)])
    sha = hashlib.sha256(archive).hexdigest()

    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.setattr(lsp_installer, "IS_WIN", False)
    monkeypatch.setattr(lsp_installer, "detect_host", lambda: "linux-x64")

    def fake_fetch(url: str) -> bytes:
        if url.endswith("/checksums.txt"):
            return f"{sha}  agent-lsp_linux_amd64.tar.gz\n".encode("utf-8")
        return archive

    monkeypatch.setattr(lsp_installer, "fetch_bytes", fake_fetch)
    res = lsp_installer.install_agent_lsp(version="0.30.2")
    assert res["installed"] is True
    assert res["version"] == "0.30.2"
    assert Path(res["path"]).read_bytes() == bin_bytes

    monkeypatch.setattr(
        lsp_installer,
        "fetch_bytes",
        lambda u: b"0000000000000000000000000000000000000000000000000000000000000000  other.tar.gz\n"
        if u.endswith("/checksums.txt")
        else archive,
    )
    with pytest.raises(lsp_installer.LspInstallError, match="Checksum entry not found"):
        lsp_installer.install_agent_lsp(version="0.30.3")


def test_lsp_installer_rejects_zip_and_tar_path_traversal_and_symlinks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))

    for bad_tar, pattern in (
        (_make_tar_gz([("../evil", b"x"), ("agent-lsp", b"y")]), "Unsafe tar member path"),
        (_make_tar_gz([("/etc/passwd", b"x"), ("agent-lsp", b"y")]), "Unsafe tar member path"),
        (_make_tar_gz([("agent-lsp", b"y")], symlinks=[("link", "/etc/passwd")]), "Unsafe link in tar archive"),
    ):
        sha = hashlib.sha256(bad_tar).hexdigest()
        monkeypatch.setattr(lsp_installer, "IS_WIN", False)
        monkeypatch.setattr(lsp_installer, "detect_host", lambda: "darwin-arm64")
        monkeypatch.setattr(lsp_installer, "PINNED_ASSETS", {"darwin-arm64": ("agent-lsp_darwin_arm64.tar.gz", sha)})
        monkeypatch.setattr(lsp_installer, "fetch_bytes", lambda _u, data=bad_tar: data)
        with pytest.raises(lsp_installer.LspInstallError, match=pattern):
            lsp_installer.install_agent_lsp(version="0.30.1", force=True)

    for bad_zip, pattern in (
        (_make_zip([("../evil.exe", b"x"), ("agent-lsp.exe", b"y")]), "Unsafe zip member path"),
        (_make_zip([(r"..\evil.exe", b"x"), ("agent-lsp.exe", b"y")]), "Unsafe zip member path"),
        (_make_zip([("agent-lsp.exe", b"y")], symlinks=[("link.exe", "target")]), "Unsafe symlink in zip archive"),
    ):
        sha = hashlib.sha256(bad_zip).hexdigest()
        monkeypatch.setattr(lsp_installer, "IS_WIN", True)
        monkeypatch.setattr(lsp_installer, "detect_host", lambda: "win32-x64")
        monkeypatch.setattr(lsp_installer, "PINNED_ASSETS", {"win32-x64": ("agent-lsp_windows_amd64.zip", sha)})
        monkeypatch.setattr(lsp_installer, "fetch_bytes", lambda _u, data=bad_zip: data)
        with pytest.raises(lsp_installer.LspInstallError, match=pattern):
            lsp_installer.install_agent_lsp(version="0.30.1", force=True)


def test_lsp_installer_windows_rename_aside_and_rollback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    new_bin = b"NEW-WIN-LSP-0.30.1"
    archive = _make_zip([("agent-lsp.exe", new_bin)])
    sha = hashlib.sha256(archive).hexdigest()

    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.setattr(lsp_installer, "IS_WIN", True)
    monkeypatch.setattr(lsp_installer, "detect_host", lambda: "win32-x64")
    monkeypatch.setattr(lsp_installer, "PINNED_ASSETS", {"win32-x64": ("agent-lsp_windows_amd64.zip", sha)})
    monkeypatch.setattr(lsp_installer, "fetch_bytes", lambda _u: archive)
    monkeypatch.setattr(time, "sleep", lambda _s: None)

    dest_dir = tmp_path / ".omo" / "engines" / "agent-lsp" / "win32-x64"
    dest_dir.mkdir(parents=True)
    dest_bin = dest_dir / "agent-lsp.exe"
    dest_bin.write_bytes(b"OLD-WIN-LSP")
    stale_old = dest_dir / "agent-lsp.exe.old.123.1"
    stale_old.write_bytes(b"STALE")

    real_replace = lsp_installer.os.replace
    triggered = {"done": False}

    def sim_ntfs_lock(src: str, dst: str) -> None:
        if dst == str(dest_bin) and src.endswith(".tmp") and not triggered["done"]:
            triggered["done"] = True
            raise PermissionError("WinError 5: file in use")
        real_replace(src, dst)

    monkeypatch.setattr(lsp_installer.os, "replace", sim_ntfs_lock)
    res = lsp_installer.install_agent_lsp(version="0.30.1", force=True)
    assert res["installed"] is True
    assert res["replaced_while_running"] is True
    assert res["restart_required"] is True
    assert dest_bin.read_bytes() == new_bin
    assert not stale_old.exists()

    def always_locked(src: str, dst: str) -> None:
        if dst == str(dest_bin) and src.endswith(".tmp"):
            raise PermissionError("WinError 32: AV lock")
        real_replace(src, dst)

    monkeypatch.setattr(lsp_installer.os, "replace", always_locked)
    res_busy = lsp_installer.install_agent_lsp(version="0.30.1", force=True)
    assert res_busy["installed"] is False
    assert res_busy["busy"] is True
    assert "rolled back" in str(res_busy.get("error") or "")
    assert dest_bin.read_bytes() == new_bin


@pytest.mark.parametrize(
    ("raw_args", "expected_argv"),
    [
        ('["--workspace", "/tmp/demo", "--verbose"]', ["--workspace", "/tmp/demo", "--verbose"]),
        ('--log-level debug --label "my proj"', ["--log-level", "debug", "--label", "my proj"]),
    ],
)
def test_lsp_mcp_forwards_output_format_env_and_args(
    tmp_path: Path, raw_args: str, expected_argv: List[str]
) -> None:
    fake_bin = tmp_path / "fake-agent-lsp"
    fake_bin.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "for raw in sys.stdin:\n"
        "    raw = raw.strip()\n"
        "    if not raw: continue\n"
        "    msg = json.loads(raw)\n"
        "    mid = msg.get('id')\n"
        "    if mid is None: continue\n"
        "    m = msg.get('method')\n"
        "    if m == 'initialize':\n"
        "        res = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}}, 'serverInfo': {'name': 'agent-lsp', 'version': '0.30.1'}}\n"
        "    elif m == 'tools/list':\n"
        "        res = {'tools': [{'name': 'echo_env', 'description': 'echo', 'inputSchema': {'type': 'object'}}]}\n"
        "    else:\n"
        "        payload = {'fmt': os.environ.get('AGENT_LSP_OUTPUT_FORMAT'), 'argv': sys.argv[1:], 'path': os.environ.get('PATH', '')}\n"
        "        res = {'content': [{'type': 'text', 'text': json.dumps(payload)}]}\n"
        "    sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': mid, 'result': res}) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    os.chmod(fake_bin, 0o755)

    env: Dict[str, str] = dict(os.environ)
    env.update(
        {
            "HOME": str(tmp_path),
            "OMO_HOME": str(tmp_path / ".omo"),
            "OMO_AI_ROOT": "/nonexistent",
            "AGY_LSP_BIN": str(fake_bin),
            "AGY_LSP_ARGS": raw_args,
            "PATH": os.path.dirname(sys.executable),
        }
    )
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo_env", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "lsp_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    assert [m["id"] for m in lines] == [1, 2, 3]
    payload = json.loads(lines[2]["result"]["content"][0]["text"])
    assert payload["fmt"] == "json"
    assert payload["argv"] == expected_argv
    path_entries = payload["path"].split(os.pathsep)
    assert str(tmp_path / ".cargo" / "bin") in path_entries
    assert str(tmp_path / "go" / "bin") in path_entries
    assert str(tmp_path / ".local" / "bin") in path_entries
    if os.name != "nt":
        assert "/opt/homebrew/bin" in path_entries


def test_lsp_doctor_cli_and_no_legacy_omo_refs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.setenv("AGY_LSP_BIN", "")
    monkeypatch.setenv("AGY_LSP_ARGS", '["--test"]')
    rc = lsp_installer.main(["doctor"])
    assert rc == 0
    report = json.loads(capsys.readouterr().out)
    assert report["pinned_version"] == "0.30.1"
    assert report["repo"] == "blackwell-systems/agent-lsp"
    assert report["args"] == ["--test"]
    for srv in ("pyright-langserver", "rust-analyzer", "typescript-language-server", "gopls", "clangd"):
        assert srv in report["language_servers"]

    mcp_src = (SCRIPTS_DIR / "lsp_mcp.py").read_text(encoding="utf-8")
    inst_src = (SCRIPTS_DIR / "lsp_installer.py").read_text(encoding="utf-8")
    for forbidden in ("resolve_omo_plugin_dir", "lsp-daemon", "omo-ai"):
        assert forbidden not in mcp_src
        assert forbidden not in inst_src
    assert lsp_mcp.build_lsp_env()["AGENT_LSP_OUTPUT_FORMAT"] == "json"
