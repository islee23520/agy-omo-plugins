#!/usr/bin/env python3
"""Cross-platform downloader, SHA-256 verifier, and NTFS-safe installer for `senpi-desktop-engine`."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Dict, Final, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

IS_WIN: Final[bool] = os.name == "nt"
RETRY_BACKOFFS: Final[Tuple[float, ...]] = (0.1, 0.25, 0.5)


class EngineInstallError(Exception):
    """Raised when downloading or verifying `senpi-desktop-engine` fails."""


class InstallResult(TypedDict, total=False):
    installed: bool
    up_to_date: bool
    busy: bool
    replaced_while_running: bool
    restart_required: bool
    path: str
    version: Optional[str]
    target_version: str
    resolved_version: str
    sha256: str
    error: str


def detect_host() -> Optional[str]:
    """Return `<os>-<arch>` asset key for the current machine, or `None`."""
    mach = platform.machine().lower()
    if mach in ("arm64", "aarch64"):
        arch = "arm64"
    elif mach in ("x86_64", "amd64", "x64"):
        arch = "x64"
    else:
        return None
    if sys.platform == "darwin":
        return f"darwin-{arch}"
    if sys.platform.startswith("linux"):
        return f"linux-{arch}"
    if IS_WIN:
        return f"win32-{arch}"
    return None


def omo_version() -> str:
    """Read installed `omo-ai` version, returning an empty string when unavailable."""
    return omo_paths.resolve_omo_version() or ""


def engine_filename() -> str:
    """Return OS-specific binary filename."""
    return "senpi-desktop-engine.exe" if IS_WIN else "senpi-desktop-engine"


def find_engine() -> Optional[str]:
    """Locate an installed `senpi-desktop-engine` binary (strictly read-only)."""
    override = os.environ.get("SENPI_DESKTOP_ENGINE", "").strip()
    if override and os.path.isfile(override):
        return override
    host = detect_host()
    if not host:
        return None
    fname = engine_filename()
    for base in ("engines", "cache"):
        p = os.path.join(omo_paths.omo_home(), base, "senpi-desktop-engine", host, fname)
        if os.path.isfile(p) and (IS_WIN or os.access(p, os.X_OK)):
            return p
    return None


def installed_engine_version() -> Optional[str]:
    """Return version recorded in `release.json`, checking both `engines` and `cache`."""
    host = detect_host()
    if not host:
        return None
    for base in ("engines", "cache"):
        meta_path = os.path.join(omo_paths.omo_home(), base, "senpi-desktop-engine", host, "release.json")
        if not os.path.isfile(meta_path):
            continue
        try:
            with open(meta_path, encoding="utf-8") as f:
                ver = json.load(f).get("version")
            if isinstance(ver, str) and ver.strip():
                return ver.strip()
        except (OSError, json.JSONDecodeError) as exc:
            print(f"warning: unreadable {meta_path}: {exc}", file=sys.stderr)
    return None


def fetch_bytes(url: str) -> bytes:
    """Download raw bytes from `url`."""
    req = urllib.request.Request(url, headers={"User-Agent": "omo-bundle-computer-use/1.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return bytes(resp.read())


def _fetch_latest_release_version() -> Optional[str]:
    raw = fetch_bytes("https://api.github.com/repos/code-yeongyu/oh-my-openagent/releases/latest")
    loaded = json.loads(raw.decode("utf-8", errors="replace"))
    tag = str(loaded.get("tag_name") or "").strip().lstrip("v")
    return tag or None


def _sweep_stale_old(dest_dir: str) -> int:
    """Best-effort cleanup of leftover `.old.*` and `.tmp` engine files."""
    if not os.path.isdir(dest_dir):
        return 0
    removed = 0
    for entry in os.listdir(dest_dir):
        is_stale = ".old." in entry or entry.endswith(".tmp")
        if not entry.startswith("senpi-desktop-engine") or not is_stale:
            continue
        target = os.path.join(dest_dir, entry)
        try:
            os.unlink(target)
            removed += 1
        except (OSError, PermissionError) as exc:
            print(f"note: stale engine artifact retained ({entry}): {exc}", file=sys.stderr)
    return removed


def _atomic_write_json(path: str, data: Dict[str, str]) -> None:
    import hook_state  # noqa: PLC0415

    hook_state.atomic_write_text(path, json.dumps(data, ensure_ascii=False))


def _safe_unlink(path: str) -> None:
    try:
        if os.path.exists(path):
            os.unlink(path)
    except OSError as exc:
        print(f"note: unable to remove temp file {path}: {exc}", file=sys.stderr)


def _replace_with_rename_aside(tmp_bin: str, dest_bin: str) -> Tuple[bool, bool, str]:
    """Replace `dest_bin` with `tmp_bin`; on Windows lock, rename running binary aside first."""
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


def _resolve_release_checksums(ver: str, asset_name: str) -> Tuple[str, str, str]:
    resolved_ver = ver.strip()
    if not resolved_ver:
        try:
            fetched = _fetch_latest_release_version()
        except (OSError, urllib.error.URLError, ValueError) as exc:
            raise EngineInstallError(f"Unable to resolve latest release version: {exc}") from exc
        if not fetched:
            raise EngineInstallError("Unable to resolve latest release version: empty tag")
        resolved_ver = fetched
    base_url = f"https://github.com/code-yeongyu/oh-my-openagent/releases/download/v{resolved_ver}"
    try:
        text = fetch_bytes(f"{base_url}/senpi-desktop-engine-checksums.txt").decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        fallback_ver = _fetch_latest_release_version()
        if not fallback_ver or fallback_ver == resolved_ver:
            raise
        resolved_ver = fallback_ver
        base_url = f"https://github.com/code-yeongyu/oh-my-openagent/releases/download/v{resolved_ver}"
        text = fetch_bytes(f"{base_url}/senpi-desktop-engine-checksums.txt").decode("utf-8", errors="replace")

    expected_sha = ""
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1].strip() == asset_name:
            expected_sha = parts[0].strip().lower()
            break
    if len(expected_sha) != 64:
        raise EngineInstallError(f"Checksum entry not found for {asset_name} in v{resolved_ver}")
    return resolved_ver, base_url, expected_sha


def install_engine(target_version: Optional[str] = None, if_outdated: bool = False) -> InstallResult:
    """Download, SHA-256 verify, and install `senpi-desktop-engine` cleanly."""
    host = detect_host()
    if not host:
        raise EngineInstallError(f"Unsupported platform/arch: {sys.platform}/{platform.machine()}")
    ver = (target_version or omo_version()).strip()
    existing = find_engine()
    if if_outdated and existing and ver and installed_engine_version() == ver:
        return {"installed": True, "up_to_date": True, "path": existing, "version": ver}

    asset_name = f"senpi-desktop-engine-{host}.exe" if IS_WIN else f"senpi-desktop-engine-{host}"
    resolved_ver, base_url, expected_sha = _resolve_release_checksums(ver, asset_name)
    payload = fetch_bytes(f"{base_url}/{asset_name}")
    actual_sha = hashlib.sha256(payload).hexdigest().lower()
    if actual_sha != expected_sha:
        raise EngineInstallError(f"SHA-256 mismatch for {asset_name}: expected {expected_sha}, got {actual_sha}")

    dest_dir = os.path.join(omo_paths.omo_home(), "engines", "senpi-desktop-engine", host)
    os.makedirs(dest_dir, exist_ok=True)
    _sweep_stale_old(dest_dir)
    dest_bin = os.path.join(dest_dir, engine_filename())
    fd, tmp_bin = tempfile.mkstemp(prefix=f"{engine_filename()}.", suffix=".tmp", dir=dest_dir)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
        if not IS_WIN:
            os.chmod(tmp_bin, 0o755)
    except OSError:
        _safe_unlink(tmp_bin)
        raise

    ok, replaced_running, err = _replace_with_rename_aside(tmp_bin, dest_bin)
    if not ok:
        return {
            "installed": False,
            "busy": True,
            "path": dest_bin,
            "version": installed_engine_version(),
            "target_version": resolved_ver,
            "error": err,
        }

    stored_ver = ver or resolved_ver
    meta: Dict[str, str] = {"version": stored_ver, "sha256": actual_sha}
    if resolved_ver != stored_ver:
        meta["resolved_version"] = resolved_ver
    _atomic_write_json(os.path.join(dest_dir, "release.json"), meta)

    out: InstallResult = {"installed": True, "path": dest_bin, "version": stored_ver, "sha256": actual_sha}
    if resolved_ver != stored_ver:
        out["resolved_version"] = resolved_ver
    if replaced_running:
        out["replaced_while_running"] = True
        out["restart_required"] = True
    return out
