#!/usr/bin/env python3
"""Cross-platform pinned SHA-256 installer and doctor for MIT `blackwell-systems/agent-lsp`."""
from __future__ import annotations

import argparse, hashlib, io, json, os, platform, shlex, shutil, stat, sys  # noqa: E401
import tarfile, tempfile, time, urllib.error, urllib.request, zipfile  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Tuple, TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

IS_WIN: Final[bool] = os.name == "nt"
AGENT_LSP_REPO: Final[str] = "blackwell-systems/agent-lsp"
AGENT_LSP_VERSION: Final[str] = "0.30.1"
RETRY_BACKOFFS: Final[Tuple[float, ...]] = (0.1, 0.25, 0.5)
SYSTEM_LSP_SERVERS: Final[Tuple[str, ...]] = (
    "pyright-langserver", "basedpyright-langserver", "rust-analyzer",
    "typescript-language-server", "gopls", "clangd",
)
PINNED_ASSETS: Final[Dict[str, Tuple[str, str]]] = {
    "darwin-arm64": ("agent-lsp_darwin_arm64.tar.gz", "3fba487530a0b8c4dc64e33f8643d79f7ff43e661ffb0eeafc75112b47399198"),
    "darwin-x64": ("agent-lsp_darwin_amd64.tar.gz", "3c8f2e1255d59677f11c2b737337582bb420724b903bc0a2249f7dfdd321b938"),
    "linux-arm64": ("agent-lsp_linux_arm64.tar.gz", "15621b8ad00ac94254b0e5992b142f560e0260fb96c2fdc6bf897c52f40ff86e"),
    "linux-x64": ("agent-lsp_linux_amd64.tar.gz", "f70164e39fd3cb6460ccc4e092167d1f660862c602bf9e9cc05317d8da830b59"),
    "win32-arm64": ("agent-lsp_windows_arm64.zip", "9f5e8fb5a767eb48998c5f97d941176ddbd835702cc9b15016fadc0a5de325b3"),
    "win32-x64": ("agent-lsp_windows_amd64.zip", "19c8f45f5dc32c8a1cb035453f93d6bf15a55c32501a96673430d85077a9f584"),
}


class LspInstallError(Exception):
    """Raised when downloading, verifying, or extracting `agent-lsp` fails."""


class InstallResult(TypedDict, total=False):
    installed: bool; up_to_date: bool; busy: bool; replaced_while_running: bool; restart_required: bool
    path: str; version: Optional[str]; target_version: str; sha256: str; host: str; asset: str; error: str


class DoctorReport(TypedDict):
    host: Optional[str]; binary: Optional[str]; installed: bool; installed_version: Optional[str]
    pinned_version: str; repo: str; args: List[str]; language_servers: Dict[str, Optional[str]]


def detect_host() -> Optional[str]:
    mach = platform.machine().lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else ("x64" if mach in ("x86_64", "amd64", "x64") else "")
    if not arch:
        return None
    if IS_WIN or sys.platform == "win32":
        return f"win32-{arch}"
    if sys.platform == "darwin":
        return f"darwin-{arch}"
    return f"linux-{arch}" if sys.platform.startswith("linux") else None


def binary_filename(host: Optional[str] = None) -> str:
    return "agent-lsp.exe" if (host.startswith("win32-") if host else IS_WIN) else "agent-lsp"


def lsp_extended_env() -> Dict[str, str]:
    home = os.path.expanduser("~")
    return omo_paths.extended_env(extra_dirs=(os.path.join(home, ".cargo", "bin"), os.path.join(home, "go", "bin")))


def parse_lsp_args(raw: Optional[str] = None) -> List[str]:
    text = (os.environ.get("AGY_LSP_ARGS", "") if raw is None else raw).strip()
    if not text:
        return []
    if text.startswith("["):
        try:
            loaded = json.loads(text)
        except ValueError:
            loaded = None
        if isinstance(loaded, list):
            return [str(item) for item in loaded]
    try:
        return shlex.split(text, posix=(not IS_WIN))
    except ValueError:
        return text.split()


def find_lsp_binary() -> Optional[str]:
    override = os.environ.get("AGY_LSP_BIN", "").strip()
    if override and os.path.isfile(override):
        return override
    host = detect_host()
    if host:
        cand = os.path.join(omo_paths.omo_home(), "engines", "agent-lsp", host, binary_filename(host))
        if os.path.isfile(cand) and (IS_WIN or host.startswith("win32-") or os.access(cand, os.X_OK)):
            return cand
    return shutil.which("agent-lsp", path=omo_paths.extended_env()["PATH"])


def installed_version(host: Optional[str] = None) -> Optional[str]:
    resolved = host or detect_host()
    if not resolved:
        return None
    meta_path = os.path.join(omo_paths.omo_home(), "engines", "agent-lsp", resolved, "release.json")
    if not os.path.isfile(meta_path):
        return None
    try:
        with open(meta_path, encoding="utf-8") as fh:
            ver = json.load(fh).get("version")
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
    except (OSError, ValueError):
        return None


def fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "agy-omo-plugins-lsp/4.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return bytes(resp.read())


def _is_safe_member_name(name: str) -> bool:
    norm = name.replace("\\", "/")
    return bool(norm) and not norm.startswith("/") and not (len(norm) >= 2 and norm[1] == ":") and ".." not in norm.split("/")


def _extract_zip_binary(archive_bytes: bytes, asset_name: str, bin_name: str) -> bytes:
    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
            target: Optional[zipfile.ZipInfo] = None
            for info in zf.infolist():
                if not _is_safe_member_name(info.filename):
                    raise LspInstallError(f"Unsafe zip member path: {info.filename}")
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise LspInstallError(f"Unsafe symlink in zip archive: {info.filename}")
                if not info.is_dir() and os.path.basename(info.filename.replace("\\", "/")) == bin_name:
                    target = info
            if target is None:
                raise LspInstallError(f"Binary {bin_name} not found in {asset_name}")
            return zf.read(target)
    except zipfile.BadZipFile as exc:
        raise LspInstallError(f"Corrupt zip archive {asset_name}: {exc}") from exc


def _extract_tar_binary(archive_bytes: bytes, asset_name: str, bin_name: str) -> bytes:
    try:
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:*") as tf:
            target: Optional[tarfile.TarInfo] = None
            for member in tf.getmembers():
                if not _is_safe_member_name(member.name):
                    raise LspInstallError(f"Unsafe tar member path: {member.name}")
                if member.issym() or member.islnk():
                    raise LspInstallError(f"Unsafe link in tar archive: {member.name}")
                if member.isfile() and os.path.basename(member.name.replace("\\", "/")) == bin_name:
                    target = member
            if target is None:
                raise LspInstallError(f"Binary {bin_name} not found in {asset_name}")
            extracted = tf.extractfile(target)
            if extracted is None:
                raise LspInstallError(f"Unable to read {bin_name} from {asset_name}")
            return extracted.read()
    except tarfile.TarError as exc:
        raise LspInstallError(f"Corrupt tar archive {asset_name}: {exc}") from exc


def _extract_binary(archive_bytes: bytes, asset_name: str, bin_name: str) -> bytes:
    return _extract_zip_binary(archive_bytes, asset_name, bin_name) if asset_name.endswith(".zip") else _extract_tar_binary(archive_bytes, asset_name, bin_name)


def _resolve_expected_sha(ver: str, base_url: str, asset_name: str, pinned_sha: str) -> str:
    if ver == AGENT_LSP_VERSION:
        expected = pinned_sha.strip().lower()
        if len(expected) != 64:
            raise LspInstallError(f"Invalid pinned SHA-256 for {asset_name}")
        return expected
    text = fetch_bytes(f"{base_url}/checksums.txt").decode("utf-8", errors="replace")
    for line in text.splitlines():
        parts = line.strip().split()
        cand = parts[0].strip().lower() if len(parts) >= 2 else ""
        if len(parts) >= 2 and parts[1].strip().lstrip("*") == asset_name and len(cand) == 64 and all(c in "0123456789abcdef" for c in cand):
            return cand
    raise LspInstallError(f"Checksum entry not found for {asset_name} in v{ver}")


def _safe_unlink(path: str) -> None:
    try:
        if os.path.exists(path):
            os.unlink(path)
    except OSError:
        return


def _replace_with_rename_aside(tmp_bin: str, dest_bin: str) -> Tuple[bool, bool, str]:
    try:
        os.replace(tmp_bin, dest_bin)
        return True, False, ""
    except PermissionError as first_exc:
        if not os.path.exists(dest_bin):
            _safe_unlink(tmp_bin)
            return False, False, str(first_exc)
        old_bin = f"{dest_bin}.old.{os.getpid()}.{int(time.time())}"
        try:
            os.replace(dest_bin, old_bin)
        except (OSError, PermissionError) as rename_exc:
            _safe_unlink(tmp_bin)
            return False, False, f"rename-aside failed: {rename_exc}"
        last_err = ""
        for delay in RETRY_BACKOFFS:
            try:
                os.replace(tmp_bin, dest_bin)
                _safe_unlink(old_bin)
                return True, True, ""
            except PermissionError as retry_exc:
                last_err = str(retry_exc)
                time.sleep(delay)
        try:
            os.replace(old_bin, dest_bin)
        except OSError as rb_exc:
            _safe_unlink(tmp_bin)
            return False, False, f"replace failed ({last_err}) and rollback failed ({rb_exc})"
        _safe_unlink(tmp_bin)
        return False, False, f"replace failed after rename-aside retries (rolled back): {last_err}"


def install_agent_lsp(version: str = AGENT_LSP_VERSION, force: bool = False) -> InstallResult:
    host = detect_host()
    if not host or host not in PINNED_ASSETS:
        raise LspInstallError(f"Unsupported platform/arch: {sys.platform}/{platform.machine()}")
    ver = (version or AGENT_LSP_VERSION).strip().lstrip("v") or AGENT_LSP_VERSION
    asset_name, pinned_sha = PINNED_ASSETS[host]
    bin_name = binary_filename(host)
    dest_dir = os.path.join(omo_paths.omo_home(), "engines", "agent-lsp", host)
    dest_bin = os.path.join(dest_dir, bin_name)
    if not force and os.path.isfile(dest_bin) and installed_version(host) == ver:
        return {"installed": True, "up_to_date": True, "path": dest_bin, "version": ver, "host": host, "asset": asset_name}

    base_url = f"https://github.com/{AGENT_LSP_REPO}/releases/download/v{ver}"
    expected_sha = _resolve_expected_sha(ver, base_url, asset_name, pinned_sha)
    archive_bytes = fetch_bytes(f"{base_url}/{asset_name}")
    actual_sha = hashlib.sha256(archive_bytes).hexdigest().lower()
    if actual_sha != expected_sha:
        raise LspInstallError(f"SHA-256 mismatch for {asset_name}: expected {expected_sha}, got {actual_sha}")

    payload = _extract_binary(archive_bytes, asset_name, bin_name)
    os.makedirs(dest_dir, exist_ok=True)
    for entry in os.listdir(dest_dir):
        if entry.startswith(bin_name) and (".old." in entry or entry.endswith(".tmp")):
            _safe_unlink(os.path.join(dest_dir, entry))
    fd, tmp_bin = tempfile.mkstemp(prefix=f"{bin_name}.", suffix=".tmp", dir=dest_dir)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
        if not IS_WIN and not host.startswith("win32-"):
            os.chmod(tmp_bin, 0o755)
    except OSError:
        _safe_unlink(tmp_bin)
        raise

    ok, replaced_running, err = _replace_with_rename_aside(tmp_bin, dest_bin)
    if not ok:
        return {"installed": False, "busy": True, "path": dest_bin, "version": installed_version(host), "target_version": ver, "error": err}

    import hook_state  # noqa: PLC0415

    meta = {"version": ver, "sha256": actual_sha, "asset": asset_name, "host": host, "repo": AGENT_LSP_REPO}
    hook_state.atomic_write_text(os.path.join(dest_dir, "release.json"), json.dumps(meta, ensure_ascii=False))
    out: InstallResult = {"installed": True, "path": dest_bin, "version": ver, "sha256": actual_sha, "host": host, "asset": asset_name}
    if replaced_running:
        out["replaced_while_running"] = True
        out["restart_required"] = True
    return out


def doctor() -> DoctorReport:
    host, binary, path_env = detect_host(), find_lsp_binary(), lsp_extended_env()["PATH"]
    return {
        "host": host, "binary": binary, "installed": bool(binary), "installed_version": installed_version(host),
        "pinned_version": AGENT_LSP_VERSION, "repo": AGENT_LSP_REPO, "args": parse_lsp_args(),
        "language_servers": {srv: shutil.which(srv, path=path_env) for srv in SYSTEM_LSP_SERVERS},
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="agy-omo lsp", description="Install or inspect MIT blackwell-systems/agent-lsp.")
    sub = parser.add_subparsers(dest="cmd")
    p_inst = sub.add_parser("install", help="Download and install pinned agent-lsp binary.")
    p_inst.add_argument("--version", default=AGENT_LSP_VERSION)
    p_inst.add_argument("--force", action="store_true")
    sub.add_parser("doctor", help="Show resolved agent-lsp binary and detected language servers.")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.cmd == "install":
        try:
            res = install_agent_lsp(version=args.version, force=bool(args.force))
        except (LspInstallError, OSError, urllib.error.URLError) as exc:
            print(json.dumps({"installed": False, "error": str(exc)}, ensure_ascii=False, indent=2))
            return 1
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0 if res.get("installed") else 1
    print(json.dumps(doctor(), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
