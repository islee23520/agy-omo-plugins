#!/usr/bin/env python3
"""Startup `init-deep` advisor: suggests `/init-deep` once per non-trivial git repo lacking `AGENTS.md`."""
from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Dict, Final, List, Optional

HOME: Final[str] = os.path.expanduser("~")
CACHE_PATH: str = os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "init-deep-advised.json")
COOLDOWN_SECONDS: Final[int] = 7 * 86400
MIN_SOURCE_FILES: Final[int] = 10
SKIP_DIRS: Final[frozenset[str]] = frozenset({
    ".git",
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".omo",
    "dist",
    "build",
    "target",
})


def _find_git_root(path: str) -> Optional[str]:
    cur = os.path.abspath(path)
    for _ in range(8):
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def _bounded_count_files(root: str, limit: int = MIN_SOURCE_FILES) -> int:
    count = 0
    stack = [(root, 0)]
    while stack and count < limit:
        cur, depth = stack.pop()
        try:
            entries = list(os.scandir(cur))
        except OSError:
            continue
        for entry in entries:
            if entry.name.startswith(".") and entry.name != ".agents":
                continue
            if entry.is_file(follow_symlinks=False):
                count += 1
                if count >= limit:
                    return count
            elif entry.is_dir(follow_symlinks=False) and depth < 2 and entry.name not in SKIP_DIRS:
                stack.append((entry.path, depth + 1))
    return count


def _load_cache() -> Dict[str, float]:
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict):
            return {str(k): float(v) for k, v in loaded.items() if isinstance(v, (int, float))}
    except (OSError, json.JSONDecodeError, ValueError):
        return {}
    return {}


def _save_cache(data: Dict[str, float]) -> None:
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    tmp = f"{CACHE_PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, CACHE_PATH)


def should_advise(roots: List[str]) -> Optional[str]:
    """Return a concise one-time `/init-deep` suggestion if the repo lacks `AGENTS.md`."""
    if not roots:
        return None
    git_root = _find_git_root(roots[0])
    if not git_root:
        return None
    if os.path.isfile(os.path.join(git_root, "AGENTS.md")) or os.path.isfile(os.path.join(git_root, "GEMINI.md")):
        return None
    if os.path.normcase(os.path.realpath(git_root)) == os.path.normcase(os.path.realpath(os.path.join(HOME, ".gemini"))):
        return None

    repo_key = hashlib.sha256(os.path.realpath(git_root).encode("utf-8", errors="replace")).hexdigest()[:16]
    cache = _load_cache()
    now = time.time()
    last_seen = cache.get(repo_key, 0.0)
    if now - last_seen < COOLDOWN_SECONDS:
        return None

    if _bounded_count_files(git_root) < MIN_SOURCE_FILES:
        return None

    cache[repo_key] = now
    try:
        _save_cache(cache)
    except OSError:
        return None
    repo_name = os.path.basename(git_root) or git_root
    return (
        f"[omo-native init-deep-advisor] Repository `{repo_name}` has no root `AGENTS.md`. "
        "Run `/init-deep` when ready to index structure, build/test commands, and local conventions."
    )
