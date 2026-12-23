from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import Dict, List, Optional, Set, Tuple

_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)")
_BUN_RELS = ((".bun", "install", "global", "node_modules", "omo-ai"), (".cache", ".bun", "install", "global", "node_modules", "omo-ai"))


def omo_home() -> str:
    raw = os.environ.get("OMO_HOME", "").strip()
    return os.path.abspath(os.path.expanduser(raw)) if raw else os.path.join(os.path.expanduser("~"), ".omo")


def parse_semver(raw: Optional[str]) -> Optional[Tuple[int, int, int]]:
    match = _SEMVER_RE.search(raw) if raw else None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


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
    valid = [(v, os.path.join(runtime_dir, n)) for n in names for v in (parse_semver(n),) if v is not None and os.path.isdir(os.path.join(runtime_dir, n, "plugin"))]
    return max(valid, key=lambda item: (item[0], item[1]))[1] if valid else None


def resolve_omo_install() -> Tuple[Optional[str], str]:
    env_root = os.environ.get("OMO_AI_ROOT", "").strip()
    if env_root:
        expanded = os.path.abspath(os.path.expanduser(env_root))
        return (expanded, "env") if os.path.isdir(expanded) else (expanded, "missing")
    ohome = omo_home()
    runtime_dir = os.path.join(ohome, "binary-runtime")
    meta = _read_json_str(os.path.join(ohome, "install.json"))
    version = meta.get("version", "").strip()
    if meta.get("method") == "standalone" and version and os.path.isdir(os.path.join(runtime_dir, version, "plugin")):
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
        return _read_json_str(os.path.join(root, "package.json")).get("version") or None
    return _read_json_str(os.path.join(omo_home(), "install.json")).get("version") or None if method == "standalone" else None
