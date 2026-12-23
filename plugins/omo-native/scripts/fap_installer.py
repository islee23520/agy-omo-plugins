#!/usr/bin/env python3
"""Cross-platform locator, status probe, and installer for FAP (`fap-drivers`).

Follows `islee23520/fap` (spec) and `sisyphuslabs/fap-drivers` (reference host)
conventions (`~/.fap-drivers-skill-src` symlinked into `~/.agents/skills/fap-drivers`
and `~/.claude/skills/fap-drivers`).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
BUN_MIN_VERSION: Final[Tuple[int, int, int]] = (1, 5, 0)
BUN_MIN_VERSION_STR: Final[str] = "1.5.0"
DEFAULT_FAP_DRIVERS_REPO: Final[str] = "https://github.com/sisyphuslabs/fap-drivers.git"
DEFAULT_FAP_SPEC_REPO: Final[str] = "https://github.com/islee23520/fap"
PLATFORM_FALLBACK_HINT: Final[str] = (
    "On Windows, use `omo-native_relay` over `hc` to run threads on POSIX fleet machines, "
    "or native `agy` `invoke_subagent`/`swarm`."
)
PLATFORM_UNSUPPORTED_REASON: Final[str] = (
    "Local `fap-drivers` runtime requires POSIX (macOS/Linux): upstream `openat-ffi.ts` "
    '(`dlopen("libSystem.B.dylib")` on macOS / `dlopen("libc.so.6")` on Linux) and '
    "`exec-harness.ts` (`fchdir`/`execve`) are POSIX-only."
)


def is_local_fap_supported() -> bool:
    """Return True when the local OS can run `fap-drivers` directly (POSIX only)."""
    return not IS_WIN


def platform_unsupported_reason() -> str:
    """Return a user-facing explanation and fallback hint for unsupported platforms."""
    return f"{PLATFORM_UNSUPPORTED_REASON} {PLATFORM_FALLBACK_HINT}"


def find_bun() -> Optional[str]:
    """Locate the `bun` executable across `PATH` and standard install folders."""
    return omo_paths.find_bun()


def _read_bun_version(bun_bin: Optional[str]) -> Optional[str]:
    return omo_paths.read_bun_version(bun_bin)


def bun_unsupported_reason(bun_ver: Optional[str], has_bun: bool = True) -> str:
    """Return a user-facing explanation when Bun is missing or below the minimum version."""
    if not has_bun:
        return f"Bun not found; install Bun >= {BUN_MIN_VERSION_STR} (https://bun.sh)"
    return f"fap-drivers requires Bun >= {BUN_MIN_VERSION_STR} (found {bun_ver or 'unknown'}); run: bun upgrade"


def _inspect_defaults(defaults_path: str) -> Tuple[Optional[bool], Optional[str]]:
    if not os.path.isfile(defaults_path):
        return (None, None)
    try:
        with open(defaults_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return (False, f"invalid defaults.json: {exc}")
    if isinstance(data, dict):
        return (True, None)
    return (False, "invalid defaults.json: expected JSON object")


def _candidate_roots() -> List[str]:
    override = os.environ.get("FAP_DRIVERS_ROOT", "").strip()
    roots: List[str] = []
    if override:
        roots.append(os.path.expanduser(override))
    roots.extend([
        os.path.join(HOME, ".agents", "skills", "fap-drivers"),
        os.path.join(HOME, ".fap-drivers-skill-src"),
        os.path.join(HOME, ".claude", "skills", "fap-drivers"),
        os.path.join(HOME, ".local", "share", "fap-drivers"),
    ])
    return roots


def find_fap_drivers_root() -> Optional[str]:
    """Return the first valid `fap-drivers` root containing `scripts/cli.ts`."""
    for root in _candidate_roots():
        cli_ts = os.path.join(root, "scripts", "cli.ts")
        if os.path.isfile(cli_ts):
            return root
    return None


def _read_git_head(root: Optional[str]) -> Optional[str]:
    if not root or not os.path.isdir(os.path.join(root, ".git")):
        return None
    try:
        proc = subprocess.run(
            ["git", "-C", root, "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        sha = (proc.stdout or "").strip()
        return sha if proc.returncode == 0 and sha else None
    except (OSError, subprocess.SubprocessError):
        return None


def _link_state(link_path: str) -> Dict[str, object]:  # noqa: OBJECT_OK
    exists = os.path.lexists(link_path)
    target = os.readlink(link_path) if os.path.islink(link_path) else None
    return {"path": link_path, "exists": exists, "target": target}


def status() -> Dict[str, object]:  # noqa: OBJECT_OK
    """Report local `fap-drivers` installation, Bun, skill symlinks, and defaults config."""
    root = find_fap_drivers_root()
    cli_path = os.path.join(root, "scripts", "cli.ts") if root else None
    sdk_path = os.path.join(root, "scripts", "sdk.ts") if root else None
    bun = find_bun()
    bun_ver = _read_bun_version(bun)
    bun_ok = bool(bun and omo_paths.bun_meets_min(bun_ver, BUN_MIN_VERSION))
    defaults_path = os.path.join(HOME, ".config", "fap-drivers", "defaults.json")
    d_ok, d_warn = _inspect_defaults(defaults_path)
    cli_present = bool(root and cli_path and os.path.isfile(cli_path))
    supported = is_local_fap_supported()
    return {
        "installed": cli_present,
        "cli_present": cli_present,
        "local_acp_supported": supported,
        "usable": bool(cli_present and bun_ok and supported),
        "platform_reason": None if supported else platform_unsupported_reason(),
        "fallback_hint": None if supported else PLATFORM_FALLBACK_HINT,
        "root": root,
        "cli_path": cli_path if cli_path and os.path.isfile(cli_path) else None,
        "sdk_path": sdk_path if sdk_path and os.path.isfile(sdk_path) else None,
        "bun": bun,
        "bun_version": bun_ver,
        "bun_min_version": BUN_MIN_VERSION_STR,
        "bun_supported": bun_ok,
        "bun_reason": None if bun_ok else bun_unsupported_reason(bun_ver, has_bun=bool(bun)),
        "git_head": _read_git_head(root),
        "skill_links": [
            _link_state(os.path.join(HOME, ".agents", "skills", "fap-drivers")),
            _link_state(os.path.join(HOME, ".claude", "skills", "fap-drivers")),
            _link_state(os.path.join(HOME, ".codex", "skills", "fap-drivers")),
        ],
        "defaults_path": defaults_path,
        "defaults_exists": os.path.isfile(defaults_path),
        "defaults_valid": d_ok,
        "defaults_warning": d_warn,
        "omo_skills_bin": shutil.which("omo-skills", path=omo_paths.extended_env()["PATH"]),
        "spec_repo": DEFAULT_FAP_SPEC_REPO,
        "drivers_repo": DEFAULT_FAP_DRIVERS_REPO,
    }


def _ensure_skill_link(src: str, dst: str) -> Dict[str, object]:  # noqa: OBJECT_OK
    parent = os.path.dirname(dst)
    os.makedirs(parent, exist_ok=True)
    if os.path.islink(dst):
        cur = os.readlink(dst)
        if os.path.realpath(cur) == os.path.realpath(src):
            return {"path": dst, "status": "ok", "target": cur}
        os.unlink(dst)
    elif os.path.exists(dst):
        return {"path": dst, "status": "kept_existing"}
    try:
        os.symlink(src, dst)
        return {"path": dst, "status": "linked", "target": src}
    except OSError as exc:
        if IS_WIN:
            shutil.copytree(src, dst, dirs_exist_ok=True)
            return {"path": dst, "status": "copied", "note": str(exc)}
        return {"path": dst, "status": "error", "error": str(exc)}


def install_or_update(
    repo_url: str = DEFAULT_FAP_DRIVERS_REPO,
    dest: Optional[str] = None,
    link_skills: bool = True,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Clone or fast-forward `fap-drivers` and wire `~/.agents/skills/fap-drivers`."""
    if not is_local_fap_supported():
        return {"ok": False, "unsupported_os": True, "error": platform_unsupported_reason()}
    target_dir = os.path.expanduser(dest) if dest else os.path.join(HOME, ".fap-drivers-skill-src")
    git_bin = shutil.which("git")
    if not git_bin:
        return {"ok": False, "error": "`git` binary not found on PATH."}

    if os.path.isdir(os.path.join(target_dir, ".git")):
        proc = subprocess.run(
            [git_bin, "-C", target_dir, "pull", "--ff-only"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        action = "updated"
    elif os.path.exists(target_dir) and os.listdir(target_dir):
        return {"ok": False, "error": f"Destination exists and is not a git repo: {target_dir}"}
    else:
        os.makedirs(os.path.dirname(target_dir), exist_ok=True)
        proc = subprocess.run(
            [git_bin, "clone", repo_url, target_dir],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        action = "installed"

    if proc.returncode != 0:
        return {
            "ok": False,
            "action": action,
            "error": (proc.stderr or proc.stdout).strip() or f"git exited {proc.returncode}",
        }

    links: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    if link_skills:
        links.append(_ensure_skill_link(target_dir, os.path.join(HOME, ".agents", "skills", "fap-drivers")))
        for dotdir in (".claude", ".codex"):
            if os.path.isdir(os.path.join(HOME, dotdir)):
                links.append(_ensure_skill_link(target_dir, os.path.join(HOME, dotdir, "skills", "fap-drivers")))

    rep = status()
    return {
        "ok": bool(rep.get("installed")),
        "action": action,
        "links": links,
        "status": rep,
    }


def main() -> int:
    """CLI entrypoint for `fap_installer.py` (`status` | `install` | `update`)."""
    parser = argparse.ArgumentParser(description="Inspect, install, or update FAP (`fap-drivers`).")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("status", help="Show local fap-drivers readiness JSON.")
    for name in ("install", "update"):
        p = sub.add_parser(name, help=f"{name.title()} fap-drivers and link skill directories.")
        p.add_argument("--repo", default=DEFAULT_FAP_DRIVERS_REPO)
        p.add_argument("--dest", default=None)
        p.add_argument("--no-link", action="store_true")
    args = parser.parse_args()
    cmd = args.cmd or "status"
    if cmd == "status":
        print(json.dumps(status(), indent=2, ensure_ascii=False))
        return 0
    res = install_or_update(repo_url=args.repo, dest=args.dest, link_skills=not args.no_link)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
