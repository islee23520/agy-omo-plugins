from __future__ import annotations

import functools
import json
import os
import re
import shutil
import subprocess
from typing import Dict, List, Optional, Set, Tuple

_SEMVER_RE = re.compile(r"([0-9]+)\.([0-9]+)\.([0-9]+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?")
_STRICT_SEMVER_RE = re.compile(
    r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-((?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
_BUN_RELS = ((".bun", "install", "global", "node_modules", "omo-ai"), (".cache", ".bun", "install", "global", "node_modules", "omo-ai"))


def omo_home() -> str:
    raw = os.environ.get("OMO_HOME", "").strip()
    return os.path.abspath(os.path.expanduser(raw)) if raw else os.path.join(os.path.expanduser("~"), ".omo")


def omo_memory_home() -> str:
    raw = os.environ.get("OMO_MEMORY_HOME", "").strip()
    return os.path.abspath(os.path.expanduser(raw)) if raw else os.path.join(omo_home(), "memory")


def parse_semver(raw: Optional[str]) -> Optional[Tuple[int, int, int]]:
    match = _SEMVER_RE.search(raw) if raw else None
    if not match:
        return None
    try:
        return (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def _parse_semver_full(raw: Optional[str]) -> Optional[Tuple[Tuple[int, int, int], Tuple[Tuple[int, object], ...]]]:  # noqa: OBJECT_OK
    match = _STRICT_SEMVER_RE.fullmatch(raw.strip()) if isinstance(raw, str) else None
    if not match:
        return None
    try:
        core = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
        pre_raw = match.group(4)
        if not pre_raw:
            return core, ()
        parts: List[Tuple[int, object]] = []  # noqa: OBJECT_OK
        for tok in pre_raw.split("."):
            parts.append((0, int(tok)) if tok.isascii() and tok.isdigit() else (1, tok))
        return core, tuple(parts)
    except ValueError:
        return None


def compare_semver(left: Optional[str], right: Optional[str]) -> Optional[int]:
    """Compare two SemVer 2.0.0 strings including prerelease precedence (-1, 0, 1, or None)."""
    pl, pr = _parse_semver_full(left), _parse_semver_full(right)
    if pl is None or pr is None:
        return None
    if pl[0] != pr[0]:
        return -1 if pl[0] < pr[0] else 1
    lpre, rpre = pl[1], pr[1]
    if not lpre and not rpre:
        return 0
    if not lpre:
        return 1
    if not rpre:
        return -1
    for lp, rp in zip(lpre, rpre):
        if lp != rp:
            if lp[0] != rp[0]:
                return -1 if lp[0] < rp[0] else 1
            return -1 if str(lp[1]) < str(rp[1]) and lp[0] == 1 else (1 if lp[0] == 1 else (-1 if int(str(lp[1])) < int(str(rp[1])) else 1))
    return 0 if len(lpre) == len(rpre) else (-1 if len(lpre) < len(rpre) else 1)


def bun_meets_min(version: Optional[str], minimum: Tuple[int, int, int] = (1, 5, 0)) -> bool:
    parsed = parse_semver(version)
    return parsed is not None and parsed >= minimum


def extended_env(extra_dirs: Tuple[str, ...] = ()) -> Dict[str, str]:
    env = dict(os.environ)
    home = os.path.expanduser("~")
    defaults = [os.path.join(home, ".local", "bin"), os.path.join(home, ".bun", "bin")] + ([] if os.name == "nt" else ["/opt/homebrew/bin", "/usr/local/bin"])
    existing = env.get("PATH", "")
    parts: List[str] = []
    seen: Set[str] = set()
    for entry in (existing.split(os.pathsep) if existing else []) + defaults + list(extra_dirs):
        if entry:
            norm = os.path.normpath(entry)
            key = os.path.normcase(norm) if os.name == "nt" else norm
            if key not in seen:
                seen.add(key)
                parts.append(entry)
    env["PATH"] = os.pathsep.join(parts)
    return env


def _is_exec(path: str) -> bool:
    return os.path.isfile(path) and (os.name == "nt" or os.access(path, os.X_OK))


def find_bun() -> Optional[str]:
    bun_dir = os.path.join(os.path.expanduser("~"), ".bun", "bin")
    names = ("bun.exe", "bun") if os.name == "nt" else ("bun",)
    hit = next((p for p in (os.path.join(bun_dir, n) for n in names) if _is_exec(p)), None)
    if hit:
        return hit
    found = shutil.which("bun", path=extended_env()["PATH"])
    if found:
        return found
    return None if os.name == "nt" else next((p for p in ("/opt/homebrew/bin/bun", "/usr/local/bin/bun") if _is_exec(p)), None)


def read_bun_version(bun_bin: Optional[str]) -> Optional[str]:
    if not bun_bin:
        return None
    try:
        proc = subprocess.run([bun_bin, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    return (proc.stdout.strip() or None) if proc.returncode == 0 else None


def _read_json_str(path: str) -> Dict[str, str]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else {}


def _scan_standalone(runtime_dir: str) -> Optional[str]:
    try:
        names = os.listdir(runtime_dir)
    except OSError:
        return None
    valid = [(n, os.path.join(runtime_dir, n)) for n in names if _parse_semver_full(n) is not None and os.path.isdir(os.path.join(runtime_dir, n, "plugin"))]
    if not valid:
        return None
    def _cmp(a: Tuple[str, str], b: Tuple[str, str]) -> int:
        res = compare_semver(a[0], b[0])
        return res if res not in (None, 0) else (-1 if a[1] < b[1] else (1 if a[1] > b[1] else 0))
    return max(valid, key=functools.cmp_to_key(_cmp))[1]


def resolve_omo_install() -> Tuple[Optional[str], str]:
    env_root = os.environ.get("OMO_AI_ROOT", "").strip()
    if env_root:
        expanded = os.path.abspath(os.path.expanduser(env_root))
        return (expanded, "env") if os.path.isdir(expanded) else (expanded, "missing")
    ohome = omo_home()
    runtime_dir = os.path.join(ohome, "binary-runtime")
    meta = _read_json_str(os.path.join(ohome, "install.json"))
    version = meta.get("version", "").strip()
    if meta.get("method") in ("standalone", "native") and version and os.path.isdir(os.path.join(runtime_dir, version, "plugin")):
        return (os.path.join(runtime_dir, version), "standalone")
    home = os.path.expanduser("~")
    for rel in _BUN_RELS:
        cand = os.path.join(home, *rel)
        if os.path.isdir(cand):
            return (cand, "bun")
    scanned = _scan_standalone(runtime_dir)
    if scanned is not None:
        return (scanned, "standalone")
    omo_bin = shutil.which("omo", path=extended_env()["PATH"])
    if omo_bin:
        cand = os.path.realpath(omo_bin)
        for _ in range(3):
            cand = os.path.dirname(cand)
            if os.path.isdir(os.path.join(cand, "plugin", "skills")):
                return (cand, "path")
    return (None, "missing")


def resolve_omo_root() -> str:
    return resolve_omo_install()[0] or os.path.join(os.path.expanduser("~"), *_BUN_RELS[0])


def resolve_omo_plugin_dir() -> str:
    return os.path.join(resolve_omo_root(), "plugin")


def resolve_omo_version() -> Optional[str]:
    root, method = resolve_omo_install()
    if root is not None:
        pkg_ver = _read_json_str(os.path.join(root, "package.json")).get("version") or None
        if pkg_ver:
            return pkg_ver
    return _read_json_str(os.path.join(omo_home(), "install.json")).get("version") or None if method == "standalone" else None
