#!/usr/bin/env python3
"""Native Rust `agy-omo-core` binary builder, cache resolver, and hooks.json accelerator."""
from __future__ import annotations

import json, os, platform, re, shutil, stat, subprocess  # noqa: E401
from typing import Final, Optional

import hc_fleet_transport

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
CORE_VERSION: Final[str] = "4.1.3"
_CARGO_VER_RE: Final[re.Pattern[str]] = re.compile(r'^\s*version\s*=\s*"([^"]+)"\s*$', re.MULTILINE)
CACHE_ROOT: Final[str] = os.path.join(os.path.expanduser("~"), ".omo", "cache", "native-core")
_PRE_HOOK_RE: Final[re.Pattern[str]] = re.compile(
    r'("command"\s*:\s*")(?:'
    r'python3?\s+-X\s+utf8\s+-I\s+\./scripts/hook_pre_tool\.py'
    r'|(?:\./bin/agy-omo-core|\.\\{1,2}bin\\{1,2}agy-omo-core\.exe)\s+hook\s+pre-tool'
    r')(")'
)
_POST_HOOK_RE: Final[re.Pattern[str]] = re.compile(
    r'("command"\s*:\s*")(?:'
    r'python3?\s+-X\s+utf8\s+-I\s+\./scripts/hook_post_tool\.py'
    r'|(?:\./bin/agy-omo-core|\.\\{1,2}bin\\{1,2}agy-omo-core\.exe)\s+hook\s+post-tool'
    r')(")'
)


def _decode_out(raw: object) -> str:  # noqa: OBJECT_OK
    return raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw or "")


def expected_core_version(repo_root: Optional[str] = None) -> Optional[str]:
    """Read expected `agy-omo-core` SemVer from `crates/agy-omo-core/Cargo.toml` (or `CORE_VERSION` on installed hosts)."""
    if repo_root is None:
        return CORE_VERSION or None
    cargo_toml = os.path.join(repo_root, "crates", "agy-omo-core", "Cargo.toml")
    if not os.path.isfile(cargo_toml):
        return None
    try:
        m = _CARGO_VER_RE.search(open(cargo_toml, encoding="utf-8").read())
        return m.group(1).strip() if m and m.group(1).strip() else None
    except OSError:
        return None


def _version_matches(stdout_text: str, expected_ver: Optional[str]) -> bool:
    return bool(expected_ver) and stdout_text.strip() == f"agy-omo-core {expected_ver}"


def normalize_target_tag(sysname: str, machine: str) -> Optional[str]:
    """Map OS/arch strings to a canonical `<os>-<arch>` native binary cache tag."""
    os_low = (sysname or "").strip().lower()
    arch_low = (machine or "").strip().lower()
    if "darwin" in os_low or "mac" in os_low:
        os_key = "darwin"
    elif "win" in os_low or "mingw" in os_low or "msys" in os_low:
        os_key = "windows"
    elif "linux" in os_low:
        os_key = "linux"
    else:
        return None
    if arch_low in ("arm64", "aarch64"):
        arch_key = "arm64"
    elif arch_low in ("x86_64", "amd64", "x64"):
        arch_key = "x86_64"
    else:
        return None
    return f"{os_key}-{arch_key}"


def local_target_tag() -> Optional[str]:
    """Return canonical `<os>-<arch>` tag for the current host."""
    return normalize_target_tag(platform.system(), platform.machine())


def binary_filename(os_kind: str) -> str:
    """Return executable filename for `os_kind` (`windows` vs `unix`)."""
    return "agy-omo-core.exe" if os_kind == "windows" else "agy-omo-core"


def cached_binary_path(target_tag: str, cache_root: str = CACHE_ROOT) -> str:
    """Return cached binary path for `target_tag`."""
    os_kind = "windows" if target_tag.startswith("windows-") else "unix"
    return os.path.join(cache_root, target_tag, binary_filename(os_kind))


def _crate_newest_mtime(crate_dir: str) -> float:
    newest = 0.0
    for name in ("Cargo.toml", "Cargo.lock"):
        p = os.path.join(crate_dir, name)
        if os.path.isfile(p):
            newest = max(newest, os.path.getmtime(p))
    src_dir = os.path.join(crate_dir, "src")
    if os.path.isdir(src_dir):
        for root, _, files in os.walk(src_dir):
            for fn in files:
                if fn.endswith(".rs"):
                    newest = max(newest, os.path.getmtime(os.path.join(root, fn)))
    return newest


def _verify_local_binary(bin_path: str, expected_ver: Optional[str]) -> bool:
    if not os.path.isfile(bin_path):
        return False
    try:
        res = subprocess.run([bin_path, "--version"], capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0 and _version_matches(_decode_out(res.stdout), expected_ver)


def _remove_stale_file(path: str) -> None:
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError:
        return


def _cache_version_path(bin_path: str) -> str:
    return os.path.join(os.path.dirname(bin_path), "version.txt")


def _write_cache_version(bin_path: str, version: str) -> None:
    try:
        with open(_cache_version_path(bin_path), "w", encoding="utf-8") as fh:
            fh.write(f"{version}\n")
    except OSError:
        return


def _cached_version_matches(bin_path: str, expected_ver: str) -> bool:
    ver_file = _cache_version_path(bin_path)
    if not os.path.isfile(ver_file): return True
    try:
        with open(ver_file, encoding="utf-8") as fh: return fh.read().strip() == expected_ver
    except (OSError, UnicodeDecodeError): return False


def ensure_local_binary(repo_root: str, cache_root: str = CACHE_ROOT) -> Optional[str]:
    """Build (when `cargo` is available and stale) or locate a version-verified local binary."""
    tag = local_target_tag()
    if not tag:
        return None
    os_kind = "windows" if tag.startswith("windows-") else "unix"
    bname = binary_filename(os_kind)
    cached = cached_binary_path(tag, cache_root=cache_root)
    crate_dir = os.path.join(repo_root, "crates", "agy-omo-core")
    rel_bin = os.path.join(crate_dir, "target", "release", bname)
    exp_ver = expected_core_version(repo_root)
    if not exp_ver:
        return None
    cargo = shutil.which("cargo")
    if cargo and os.path.isfile(os.path.join(crate_dir, "Cargo.toml")):
        newest = _crate_newest_mtime(crate_dir)
        need_build = (not os.path.isfile(rel_bin)) or (os.path.getmtime(rel_bin) < newest)
        if need_build:
            try:
                res = subprocess.run([cargo, "build", "--release"], cwd=crate_dir, capture_output=True, timeout=180)
            except (OSError, subprocess.SubprocessError):
                _remove_stale_file(cached)
                _remove_stale_file(_cache_version_path(cached))
                return None
            if res.returncode != 0:
                _remove_stale_file(cached)
                _remove_stale_file(_cache_version_path(cached))
                return None
        if _verify_local_binary(rel_bin, exp_ver):
            os.makedirs(os.path.dirname(cached), exist_ok=True)
            shutil.copy2(rel_bin, cached)
            if os_kind != "windows":
                os.chmod(cached, os.stat(cached).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
            _write_cache_version(cached, exp_ver)
            return cached
        _remove_stale_file(cached)
        _remove_stale_file(_cache_version_path(cached))
        return None
    if _verify_local_binary(rel_bin, exp_ver):
        return rel_bin
    return cached if _verify_local_binary(cached, exp_ver) else None


def render_hooks_for_os(hooks_text: str, os_kind: str, has_native_bin: bool) -> bytes:
    """Idempotently render `hooks.json` for `os_kind` with native binary or Python fallback."""
    rendered = hc_fleet_transport.render_python_commands(hooks_text, os_kind).decode("utf-8")
    py_exe = "python" if os_kind == "windows" else "python3"
    if has_native_bin:
        bin_ref = r".\\bin\\agy-omo-core.exe" if os_kind == "windows" else "./bin/agy-omo-core"
        pre_cmd = f"{bin_ref} hook pre-tool"
        post_cmd = f"{bin_ref} hook post-tool"
    else:
        pre_cmd = f"{py_exe} -X utf8 -I ./scripts/hook_pre_tool.py"
        post_cmd = f"{py_exe} -X utf8 -I ./scripts/hook_post_tool.py"
    rendered = _PRE_HOOK_RE.sub(lambda m: f"{m.group(1)}{pre_cmd}{m.group(2)}", rendered)
    rendered = _POST_HOOK_RE.sub(lambda m: f"{m.group(1)}{post_cmd}{m.group(2)}", rendered)
    return rendered.encode("utf-8")


def detect_remote_target_tag(machine: str, os_kind: str) -> Optional[str]:
    """Detect canonical `<os>-<arch>` tag on a remote `hc` machine (returns None on probe failure)."""
    try:
        if os_kind == "windows":
            res = hc_fleet_transport.run_hc(["exec", "--on", machine, "cmd /c echo %PROCESSOR_ARCHITECTURE%"], timeout=15)
            if res.returncode != 0:
                return None
            arch = _decode_out(res.stdout).strip()
            return normalize_target_tag("windows", arch) if arch else None
        res = hc_fleet_transport.run_hc(["exec", "--on", machine, "--", "sh", "-c", "uname -s && uname -m"], timeout=15)
        if res.returncode != 0:
            return None
        lines = [ln.strip() for ln in _decode_out(res.stdout).splitlines() if ln.strip()]
        return normalize_target_tag(lines[0], lines[1]) if len(lines) >= 2 else None
    except (OSError, subprocess.SubprocessError, hc_fleet_transport.FleetDeployError):
        return None


def _cleanup_remote_new(machine: str, os_kind: str, rel_dst: str) -> None:
    try:
        if os_kind == "windows":
            rm_py = "import os; n=os.path.expanduser('~/.gemini/config/plugins/omo-native/bin/agy-omo-core.exe.new'); os.path.isfile(n) and os.remove(n)"
            hc_fleet_transport.run_hc(["exec", "--on", machine, f'python -c "{rm_py}"'], timeout=10)
        else:
            hc_fleet_transport.run_hc(["exec", "--on", machine, "--", "sh", "-c", f'rm -f "$HOME/{rel_dst}.new"'], timeout=10)
    except (OSError, subprocess.SubprocessError, hc_fleet_transport.FleetDeployError): return


def _win_swap_script(exp_ver: str) -> str:
    return (
        "import os,subprocess,sys; "
        "d=os.path.expanduser('~/.gemini/config/plugins/omo-native/bin/agy-omo-core.exe'); "
        f"n,o,a,e=d+'.new',d+'.old','--version','agy-omo-core {exp_ver}'; "
        "exec('v=chr(0)[:0]\\ntry:\\n r=subprocess.run([n,a],capture_output=True,text=True,timeout=8)\\n v=(r.stdout or v).strip() if r.returncode==0 else v\\nexcept Exception:\\n pass\\nok=(v==e)\\nif ok:\\n mv=False\\n try:\\n  os.path.isfile(o) and os.remove(o)\\n  if os.path.isfile(d): os.replace(d,o); mv=True\\n  os.replace(n,d)\\n except Exception:\\n  if mv and os.path.isfile(o) and not os.path.isfile(d):\\n   try: os.replace(o,d)\\n   except Exception: pass\\n  ok=False\\nif not ok and os.path.isfile(n):\\n try: os.remove(n)\\n except Exception: pass\\nprint(v); sys.exit(0 if ok else 1)')"
    )


def deploy_remote_binary(machine: str, os_kind: str, cache_root: str = CACHE_ROOT) -> bool:
    """Upload and version-verify cached native binary for `machine`; return True only if runnable."""
    exp_ver = expected_core_version()
    if not exp_ver: return False
    tag = detect_remote_target_tag(machine, os_kind)
    if not tag: return False
    local_bin = cached_binary_path(tag, cache_root=cache_root)
    if not os.path.isfile(local_bin) or not _cached_version_matches(local_bin, exp_ver): return False
    if tag == local_target_tag() and not _verify_local_binary(local_bin, exp_ver): return False
    rel_dst = f".gemini/config/plugins/omo-native/bin/{binary_filename(os_kind)}"
    uploaded, ok = False, False
    try:
        with open(local_bin, "rb") as fh: blob = fh.read()
        uploaded = True
        hc_fleet_transport.remote_write(machine, f"{rel_dst}.new", blob)
        if os_kind == "windows":
            ver_res = hc_fleet_transport.run_hc(["exec", "--on", machine, f'python -c "{_win_swap_script(exp_ver)}"'], timeout=15)
            ok = ver_res.returncode == 0 and _version_matches(_decode_out(ver_res.stdout), exp_ver)
        else:
            sh_cmd = (
                f'chmod +x "$HOME/{rel_dst}.new" '
                f'&& v=$("$HOME/{rel_dst}.new" --version 2>/dev/null) '
                f'&& [ "$v" = "agy-omo-core {exp_ver}" ] '
                f'&& mv -f "$HOME/{rel_dst}.new" "$HOME/{rel_dst}" '
                f'&& printf "%s\\n" "$v" '
                f'|| {{ rm -f "$HOME/{rel_dst}.new"; exit 1; }}'
            )
            ch_res = hc_fleet_transport.run_hc(["exec", "--on", machine, "--", "sh", "-c", sh_cmd], timeout=15)
            ok = ch_res.returncode == 0 and _version_matches(_decode_out(ch_res.stdout), exp_ver)
        return ok
    except (OSError, subprocess.SubprocessError, hc_fleet_transport.FleetDeployError): return False
    finally:
        if uploaded and not ok: _cleanup_remote_new(machine, os_kind, rel_dst)


def install_local_native_core(repo_root: str, plugin_dst_dir: str, is_win: bool) -> Optional[str]:
    """Install version-verified local binary into `plugin_dst_dir/bin/` and rewrite `hooks.json`."""
    os_kind = "windows" if is_win else "unix"
    exp_ver = expected_core_version(repo_root)
    bin_src = ensure_local_binary(repo_root) if exp_ver else None
    hooks_p = os.path.join(plugin_dst_dir, "hooks.json")
    if not exp_ver or not bin_src or not os.path.isfile(bin_src):
        if os.path.isfile(hooks_p):
            with open(hooks_p, encoding="utf-8") as fh:
                rendered = render_hooks_for_os(fh.read(), os_kind, has_native_bin=False)
            with open(hooks_p, "wb") as fh:
                fh.write(rendered)
        return None
    dst_bin = os.path.join(plugin_dst_dir, "bin", binary_filename(os_kind))
    os.makedirs(os.path.dirname(dst_bin), exist_ok=True)
    tmp_bin = f"{dst_bin}.new"
    shutil.copy2(bin_src, tmp_bin)
    if not is_win:
        os.chmod(tmp_bin, os.stat(tmp_bin).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    else:
        old_bin = f"{dst_bin}.old"
        if os.path.isfile(old_bin):
            _remove_stale_file(old_bin)
        if os.path.isfile(dst_bin):
            os.replace(dst_bin, old_bin)
    os.replace(tmp_bin, dst_bin)
    verified = _verify_local_binary(dst_bin, exp_ver)
    if os.path.isfile(hooks_p):
        with open(hooks_p, encoding="utf-8") as fh:
            rendered = render_hooks_for_os(fh.read(), os_kind, has_native_bin=verified)
        with open(hooks_p, "wb") as fh:
            fh.write(rendered)
    return dst_bin if verified else None
