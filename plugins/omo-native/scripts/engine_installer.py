#!/usr/bin/env python3
"""Cross-platform installer, SHA-256 verifier, and doctor for MIT `trycua/cua` `cua-driver`."""
from __future__ import annotations

import argparse, hashlib, io, json, os, platform, shlex, shutil, sys, tarfile, tempfile, time, urllib.request, zipfile  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple, TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

IS_WIN: Final[bool] = os.name == "nt"
RETRY_BACKOFFS: Final[Tuple[float, ...]] = (0.1, 0.25, 0.5)
CUA_DRIVER_REPO: Final[str] = "trycua/cua"
CUA_DRIVER_VERSION: Final[str] = "0.88.0"
CUA_DRIVER_TAG: Final[str] = "cua-driver-rs-v0.88.0"
MACOS_APP_PATH: str = "/Applications/CuaDriver.app"

CUA_DRIVER_ASSETS: Dict[str, Tuple[str, str]] = {
    "darwin-arm64": ("cua-driver-rs-0.88.0-darwin-arm64-binary.tar.gz", "cd97829dfbddcea47e58fd77c0e2dd4e5ff35165a9ed0beb9cf923423c406c76"),
    "darwin-x64": ("cua-driver-rs-0.88.0-darwin-x86_64-binary.tar.gz", "8c67a51469fc4bf734ce6b3c242d331f6a708290f82722eddc1ff2e1dcace40a"),
    "linux-arm64": ("cua-driver-rs-0.88.0-linux-arm64-binary.tar.gz", "bbebfdf1d8426045f975826513cef30d98cc0d56d6a7455b42d3bdac3e535298"),
    "linux-x64": ("cua-driver-rs-0.88.0-linux-x86_64-binary.tar.gz", "44585fb79cc717f5fb336ebf3c62c60dfc6e656ef522fe65f9bfe2e096bf3610"),
    "win32-arm64": ("cua-driver-rs-0.88.0-windows-arm64-binary.zip", "8ed1c57cf7768e3a400fad53de8717ba76d031e78790bba823bf8d639ac31966"),
    "win32-x64": ("cua-driver-rs-0.88.0-windows-x86_64-binary.zip", "2a0ef06e7daf2ad653a978a4bf9e11d0dcc6da8a25f5cd40fb59ac76d8fcbfcd"),
}


class EngineInstallError(Exception):
    """Raised when downloading, verifying, or extracting `cua-driver` fails."""


class InstallResult(TypedDict, total=False):
    installed: bool; up_to_date: bool; busy: bool; replaced_while_running: bool; restart_required: bool
    path: str; version: Optional[str]; target_version: str; tag: str; asset: str; sha256: str
    license: str; macos_app_present: bool; macos_app_hint: str; error: str


class DoctorReport(TypedDict, total=False):
    ready: bool; binary: Optional[str]; kind: Optional[str]; command: List[str]; host: Optional[str]
    version: Optional[str]; pinned_version: str; pinned_tag: str; repo: str; license: str
    macos_app_present: Optional[bool]; macos_app_path: str; platform_hint: str; install_hint: str


def detect_host() -> Optional[str]:
    mach = platform.machine().lower()
    arch = "arm64" if mach in ("arm64", "aarch64") else ("x64" if mach in ("x86_64", "amd64", "x64") else "")
    os_key = "darwin" if sys.platform == "darwin" else ("linux" if sys.platform.startswith("linux") else ("win32" if IS_WIN else ""))
    return f"{os_key}-{arch}" if (arch and os_key) else None


def engine_filename() -> str:
    return "cua-driver.exe" if IS_WIN else "cua-driver"


def senpi_desktop_filename() -> str:
    return "senpi-desktop-engine.exe" if IS_WIN else "senpi-desktop-engine"


def senpi_desktop_dir(host: Optional[str] = None) -> Optional[str]:
    h = host or detect_host()
    return os.path.join(omo_paths.omo_home(), "engines", "senpi-desktop-engine", h) if h else None


def senpi_desktop_bin(host: Optional[str] = None) -> Optional[str]:
    h = host or detect_host()
    if not h: return None
    fname = senpi_desktop_filename()
    for base in ("engines", "cache"):
        cand = os.path.join(omo_paths.omo_home(), base, "senpi-desktop-engine", h, fname)
        if _is_exec(cand): return cand
    return None


def _is_exec(path: str) -> bool:
    return os.path.isfile(path) and (IS_WIN or os.access(path, os.X_OK))


def _parse_mcp_args(raw: str) -> List[str]:
    text = raw.strip()
    if not text: return []
    if text.startswith("["):
        try:
            loaded = json.loads(text)
            if isinstance(loaded, list): return [str(item) for item in loaded]
        except ValueError as exc: print(f"warning: invalid JSON in AGY_DESKTOP_MCP_ARGS: {exc}", file=sys.stderr)
    return shlex.split(text, posix=(not IS_WIN))


def resolve_desktop_command() -> Optional[Tuple[List[str], str]]:
    custom_bin = os.environ.get("AGY_DESKTOP_MCP_BIN", "").strip()
    if custom_bin:
        expanded = os.path.expanduser(custom_bin)
        found = expanded if _is_exec(expanded) else shutil.which(custom_bin, path=omo_paths.extended_env()["PATH"])
        if found: return [found] + _parse_mcp_args(os.environ.get("AGY_DESKTOP_MCP_ARGS", "")), "custom"
    manual_senpi = os.environ.get("SENPI_DESKTOP_ENGINE", "").strip()
    if manual_senpi:
        expanded_senpi = os.path.expanduser(manual_senpi)
        if _is_exec(expanded_senpi): return [expanded_senpi, "--enable-daemon", "--mcp"], "manual-senpi"
    host = detect_host()
    local_senpi = senpi_desktop_bin(host) if host else None
    if local_senpi: return [local_senpi, "--enable-daemon", "--mcp"], "senpi-desktop-engine"
    if host:
        managed = os.path.join(omo_paths.omo_home(), "engines", "cua-driver", host, engine_filename())
        if _is_exec(managed): return [managed, "mcp"], "cua-driver"
    path_bin = shutil.which("cua-driver", path=omo_paths.extended_env()["PATH"])
    if path_bin: return [path_bin, "mcp"], "cua-driver-path"
    return None


def find_engine() -> Optional[str]:
    resolved = resolve_desktop_command()
    return resolved[0][0] if resolved else None


def _read_release_version(meta_path: str) -> Optional[str]:
    if not os.path.isfile(meta_path): return None
    try:
        with open(meta_path, encoding="utf-8") as f: data = json.load(f)
        ver = data.get("version") if isinstance(data, dict) else None
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"warning: unreadable {meta_path}: {exc}", file=sys.stderr)
        return None


def installed_engine_version() -> Optional[str]:
    host = detect_host()
    return _read_release_version(os.path.join(omo_paths.omo_home(), "engines", "cua-driver", host, "release.json")) if host else None


def release_asset_url(asset_name: str) -> str:
    return f"https://github.com/{CUA_DRIVER_REPO}/releases/download/{CUA_DRIVER_TAG}/{asset_name}"


def fetch_bytes(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "agy-omo-plugins-desktop/4.0"})
    with urllib.request.urlopen(req, timeout=60) as resp: return bytes(resp.read())


def _validate_member_path(name: str) -> None:
    norm = name.replace("\\", "/")
    if not norm or norm.startswith("/") or (len(norm) >= 2 and norm[1] == ":") or ".." in norm.split("/"):
        raise EngineInstallError(f"Unsafe archive path traversal: {name}")


def _extract_cua_binary(archive_bytes: bytes, asset_name: str, expected_fname: str) -> bytes:
    if asset_name.endswith(".zip"):
        try:
            with zipfile.ZipFile(io.BytesIO(archive_bytes), "r") as zf:
                hit: Optional[zipfile.ZipInfo] = None
                for info in zf.infolist():
                    _validate_member_path(info.filename)
                    if not info.is_dir() and hit is None and os.path.basename(info.filename.replace("\\", "/")).lower() == expected_fname.lower(): hit = info
                if hit is None: raise EngineInstallError(f"Archive {asset_name} missing binary '{expected_fname}'")
                return zf.read(hit)
        except zipfile.BadZipFile as exc: raise EngineInstallError(f"Invalid zip archive {asset_name}: {exc}") from exc
    try:
        with tarfile.open(fileobj=io.BytesIO(archive_bytes), mode="r:gz") as tf:
            target: Optional[tarfile.TarInfo] = None
            for m in tf.getmembers():
                _validate_member_path(m.name)
                if m.issym() or m.islnk(): _validate_member_path(m.linkname); continue
                if m.isfile() and target is None and os.path.basename(m.name.replace("\\", "/")) == expected_fname: target = m
            if target is None or (extracted := tf.extractfile(target)) is None:
                raise EngineInstallError(f"Archive {asset_name} missing binary '{expected_fname}'")
            return extracted.read()
    except (tarfile.TarError, EOFError, OSError) as exc: raise EngineInstallError(f"Invalid tar.gz archive {asset_name}: {exc}") from exc


def _sweep_stale_old(dest_dir: str) -> int:
    if not os.path.isdir(dest_dir): return 0
    removed = 0
    for entry in os.listdir(dest_dir):
        if entry.startswith("cua-driver") and (".old." in entry or entry.endswith(".tmp")):
            try: os.unlink(os.path.join(dest_dir, entry)); removed += 1
            except (OSError, PermissionError) as exc: print(f"note: stale engine artifact retained ({entry}): {exc}", file=sys.stderr)
    return removed


def _safe_unlink(path: str) -> None:
    try:
        if os.path.exists(path): os.unlink(path)
    except OSError as exc: print(f"note: unable to remove temp file {path}: {exc}", file=sys.stderr)


def _replace_with_rename_aside(tmp_bin: str, dest_bin: str) -> Tuple[bool, bool, str]:
    try: os.replace(tmp_bin, dest_bin); return True, False, ""
    except PermissionError as first_exc:
        if not os.path.exists(dest_bin): _safe_unlink(tmp_bin); return False, False, str(first_exc)
        old_bin = f"{dest_bin}.old.{os.getpid()}.{int(time.time())}"
        try: os.replace(dest_bin, old_bin)
        except (OSError, PermissionError) as rename_exc: _safe_unlink(tmp_bin); return False, False, f"rename-aside failed: {rename_exc}"
        last_err = ""
        for delay in RETRY_BACKOFFS:
            try: os.replace(tmp_bin, dest_bin); _safe_unlink(old_bin); return True, True, ""
            except PermissionError as retry_exc: last_err = str(retry_exc); time.sleep(delay)
        try: os.replace(old_bin, dest_bin)
        except OSError as rb_exc: _safe_unlink(tmp_bin); return False, False, f"replace failed ({last_err}) and rollback failed ({rb_exc})"
        _safe_unlink(tmp_bin)
        return False, False, f"replace failed after rename-aside retries (rolled back): {last_err}"


def _macos_app_status(host: Optional[str]) -> Tuple[Optional[bool], str]:
    if not host or not host.startswith("darwin-"): return None, ""
    if os.path.isdir(MACOS_APP_PATH): return True, ""
    return False, f"Install official MIT CuaDriver.app at {MACOS_APP_PATH} (https://github.com/{CUA_DRIVER_REPO}/releases/tag/{CUA_DRIVER_TAG}) and run `cua-driver permissions grant` for macOS Screen Recording & Accessibility (TCC)."


def _attach_macos_fields(out: InstallResult, app_present: Optional[bool], app_hint: str) -> InstallResult:
    if app_present is not None:
        out["macos_app_present"] = app_present
        if app_hint: out["macos_app_hint"] = app_hint
    return out


def install_engine(target_version: Optional[str] = CUA_DRIVER_VERSION, if_outdated: bool = False) -> InstallResult:
    host = detect_host()
    if not host or host not in CUA_DRIVER_ASSETS: raise EngineInstallError(f"Unsupported platform/arch: {sys.platform}/{platform.machine()}")
    ver = (target_version or CUA_DRIVER_VERSION).strip().lstrip("v")
    if ver != CUA_DRIVER_VERSION: raise EngineInstallError(f"Unpinned cua-driver version '{ver}'; only pinned MIT {CUA_DRIVER_VERSION} is allowed.")
    dest_dir = os.path.join(omo_paths.omo_home(), "engines", "cua-driver", host)
    dest_bin = os.path.join(dest_dir, engine_filename())
    app_present, app_hint = _macos_app_status(host)
    if if_outdated and _is_exec(dest_bin) and installed_engine_version() == ver:
        return _attach_macos_fields({"installed": True, "up_to_date": True, "path": dest_bin, "version": ver, "tag": CUA_DRIVER_TAG, "license": "MIT"}, app_present, app_hint)

    asset_name, expected_sha = CUA_DRIVER_ASSETS[host]
    archive_bytes = fetch_bytes(release_asset_url(asset_name))
    actual_sha = hashlib.sha256(archive_bytes).hexdigest().lower()
    if actual_sha != expected_sha.lower(): raise EngineInstallError(f"SHA-256 mismatch for {asset_name}: expected {expected_sha}, got {actual_sha}")
    binary_bytes = _extract_cua_binary(archive_bytes, asset_name, engine_filename())

    os.makedirs(dest_dir, exist_ok=True); _sweep_stale_old(dest_dir)
    fd, tmp_bin = tempfile.mkstemp(prefix=f"{engine_filename()}.", suffix=".tmp", dir=dest_dir)
    try:
        with os.fdopen(fd, "wb") as f: f.write(binary_bytes)
        if not IS_WIN: os.chmod(tmp_bin, 0o755)
    except OSError: _safe_unlink(tmp_bin); raise

    ok, replaced_running, err = _replace_with_rename_aside(tmp_bin, dest_bin)
    if not ok: return {"installed": False, "busy": True, "path": dest_bin, "version": installed_engine_version(), "target_version": ver, "error": err}
    import hook_state  # noqa: PLC0415

    meta: Dict[str, str] = {"version": ver, "tag": CUA_DRIVER_TAG, "repo": CUA_DRIVER_REPO, "asset": asset_name, "sha256": actual_sha, "license": "MIT"}
    hook_state.atomic_write_text(os.path.join(dest_dir, "release.json"), json.dumps(meta, ensure_ascii=False))
    out: InstallResult = {"installed": True, "path": dest_bin, "version": ver, "tag": CUA_DRIVER_TAG, "asset": asset_name, "sha256": actual_sha, "license": "MIT"}
    if replaced_running: out["replaced_while_running"] = True; out["restart_required"] = True
    return _attach_macos_fields(out, app_present, app_hint)


def doctor_status() -> DoctorReport:
    host, resolved = detect_host(), resolve_desktop_command()
    cmd, kind = (resolved[0], resolved[1]) if resolved else ([], None)
    binary = cmd[0] if cmd else None
    app_present, app_hint = _macos_app_status(host)
    if host and host.startswith("darwin-"):
        if kind in ("senpi-desktop-engine", "manual-senpi", "custom"):
            hint = f"macOS {kind} backend active; ensure Accessibility & Screen Recording permissions in System Settings (or `agy-omo desktop permissions`)."
        else:
            hint = app_hint if not app_present else "macOS CuaDriver.app present; ensure Screen Recording & Accessibility via `cua-driver permissions grant`."
    elif host and host.startswith("linux-"):
        xdg = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
        if xdg == "wayland" or os.environ.get("WAYLAND_DISPLAY"): hint = "Linux Wayland session detected; ensure AT-SPI (`at-spi2-core`) and xdg-desktop-portal RemoteDesktop permissions."
        elif xdg == "x11" or os.environ.get("DISPLAY"): hint = "Linux X11 session detected; ensure DISPLAY is reachable and AT-SPI (`at-spi2-core`) is active."
        else: hint = "Linux desktop session not detected (no WAYLAND_DISPLAY or DISPLAY); attach Wayland or X11 with AT-SPI."
    elif host and host.startswith("win32-"): hint = "Windows UI Automation (UIA) built in; elevated windows require matching privilege level."
    else: hint = f"Unsupported host {sys.platform}/{platform.machine()}; set AGY_DESKTOP_MCP_BIN for custom stdio MCP."
    needs_macos_app = bool(kind in ("cua-driver", "cua-driver-path") and host and host.startswith("darwin-") and not app_present)
    if kind == "cua-driver":
        version = installed_engine_version()
    elif binary and kind in ("senpi-desktop-engine", "manual-senpi", "custom"):
        version = _read_release_version(os.path.join(os.path.dirname(binary), "release.json"))
    else:
        version = None
    return {
        "ready": bool(binary) and not needs_macos_app, "binary": binary, "kind": kind, "command": cmd,
        "host": host, "version": version, "pinned_version": CUA_DRIVER_VERSION,
        "pinned_tag": CUA_DRIVER_TAG, "repo": CUA_DRIVER_REPO, "license": "MIT",
        "macos_app_present": app_present, "macos_app_path": MACOS_APP_PATH,
        "platform_hint": hint, "install_hint": "agy-omo desktop install (or set AGY_DESKTOP_MCP_BIN)",
    }


def main(argv: Optional[List[str]] = None) -> int:
    import hook_state, macos_permissions  # noqa: E401, PLC0415

    hook_state.configure_stdio()
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv[:1] == ["permissions"]:
        return macos_permissions.main(raw_argv[1:])
    parser = argparse.ArgumentParser(description="Pinned MIT trycua/cua cua-driver installer & doctor.")
    sub = parser.add_subparsers(dest="command")
    p_ins = sub.add_parser("install", help="Download, SHA-256 verify, and install pinned MIT cua-driver.")
    p_ins.add_argument("--version", default=CUA_DRIVER_VERSION); p_ins.add_argument("--if-outdated", action="store_true")
    p_ins.add_argument("--no-permissions-prompt", action="store_true")
    sub.add_parser("doctor", help="Print JSON desktop MCP readiness report.")
    sub.add_parser("permissions", help="Official macOS TCC permissions status & guided grant helper.")
    args = parser.parse_args(raw_argv)
    if args.command == "install":
        try:
            print(json.dumps(install_engine(target_version=args.version, if_outdated=args.if_outdated), ensure_ascii=False))
            macos_permissions.maybe_prompt_after_install(no_prompt=args.no_permissions_prompt)
            return 0
        except EngineInstallError as exc: print(json.dumps({"installed": False, "error": str(exc)}, ensure_ascii=False)); return 1
    print(json.dumps(doctor_status(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
