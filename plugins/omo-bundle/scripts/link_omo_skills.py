#!/usr/bin/env python3
"""Syncs OmO's bundled skills into `omo-bundle/skills/` live.

On POSIX: creates symlinks (`skills/<name> -> ~/.bun/.../omo-ai/plugin/skills/<name>`).
On Windows: maintains version-tracked directory copies (`shutil.copytree`) instead of
NTFS directory junctions (`mklink /J`), avoiding `OSError: [WinError 448]` errors.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict


class LinkReport(TypedDict, total=False):
    linked: int
    version: str
    mode: str
    source: str
    skipped: str

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
PLUGIN_ROOT: Final[str] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SKILLS_DIR: Final[str] = os.path.join(PLUGIN_ROOT, "skills")
MANIFEST_FILE: Final[str] = os.path.join(PLUGIN_ROOT, ".linked-omo-skills.json")

# Excluded: `browser` is provided natively by omo-bundle/skills/browser/SKILL.md;
# `onboarding` and `give-me-tips` are OmO TUI-specific; `ultimate-browsing` is disabled by ToS policy.
EXCLUDED: Final[frozenset[str]] = frozenset({"browser", "give-me-tips", "onboarding", "ultimate-browsing"})
LEGACY_STALE_SKILLS: Final[Tuple[str, ...]] = ("ultimate-browsing", "give-me-tips", "onboarding")


def omo_ai_root() -> str:
    override = os.environ.get("OMO_AI_ROOT", "").strip()
    return override or os.path.join(HOME, ".bun", "install", "global", "node_modules", "omo-ai")


def omo_skills_root() -> str:
    return os.path.join(omo_ai_root(), "plugin", "skills")


def omo_pkg_version() -> str:
    pkg = os.path.join(omo_ai_root(), "package.json")
    try:
        with open(pkg, "r", encoding="utf-8") as f:
            data = json.load(f)
            return str(data.get("version") or "")
    except (OSError, json.JSONDecodeError):
        return ""


def _safe_has_skill_md(path: str) -> bool:
    try:
        return os.path.isfile(os.path.join(path, "SKILL.md"))
    except OSError:
        return False


def remove_entry(path: str) -> None:
    if os.path.islink(path):
        os.unlink(path)
        return
    if not os.path.lexists(path):
        return
    if IS_WIN:
        res = subprocess.run(["cmd", "/c", "rmdir", path], capture_output=True)
        if res.returncode == 0 and not os.path.lexists(path):
            return
    shutil.rmtree(path, ignore_errors=True)


def create_entry(src: str, dst: str) -> str:
    if IS_WIN:
        shutil.copytree(src, dst)
        return "copy"
    os.symlink(src, dst)
    return "symlink"


def _load_manifest() -> Tuple[Optional[str], Optional[str], List[str]]:
    if not os.path.isfile(MANIFEST_FILE):
        return None, None, []
    try:
        with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, list):
            return None, None, [str(x) for x in raw]
        if isinstance(raw, dict):
            skills = [str(x) for x in (raw.get("skills") or [])]
            ver = raw.get("version")
            mode = raw.get("mode")
            return str(ver) if ver else None, str(mode) if mode else None, skills
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"warning: unreadable link manifest {MANIFEST_FILE}: {exc}\n")
    return None, None, []


def _cleanup_legacy_stale() -> None:
    for name in LEGACY_STALE_SKILLS:
        stale_path = os.path.join(SKILLS_DIR, name)
        if os.path.lexists(stale_path):
            remove_entry(stale_path)


def _sync_one_skill(name: str, src: str, win_ctx: Tuple[Optional[str], str, set]) -> Tuple[bool, Optional[str]]:
    prev_mode, pkg_ver_prev, prev_set = win_ctx
    dst = os.path.join(SKILLS_DIR, name)
    if IS_WIN:
        prev_ver, cur_ver = pkg_ver_prev.split("|", 1)
        if (
            prev_mode == "copy"
            and cur_ver
            and prev_ver == cur_ver
            and name in prev_set
            and not os.path.islink(dst)
            and _safe_has_skill_md(dst)
        ):
            return True, None
        if os.path.lexists(dst):
            if name in prev_set or not _safe_has_skill_md(dst):
                remove_entry(dst)
            else:
                return False, None
    else:
        if os.path.islink(dst):
            if os.path.realpath(dst) == os.path.realpath(src):
                return True, None
            os.unlink(dst)
        elif os.path.exists(dst):
            if name in prev_set:
                remove_entry(dst)
            else:
                return False, None
    return True, create_entry(src, dst)


def sync_links() -> LinkReport:
    src_root = omo_skills_root()
    if not os.path.isdir(src_root):
        return {"linked": 0, "skipped": "omo-ai skills directory not found"}
    os.makedirs(SKILLS_DIR, exist_ok=True)
    _cleanup_legacy_stale()

    pkg_ver = omo_pkg_version()
    prev_ver, prev_mode, prev_skills = _load_manifest()
    prev_set = set(prev_skills)
    target_mode = "copy" if IS_WIN else "symlink"

    wanted: Dict[str, str] = {}
    for name in sorted(os.listdir(src_root)):
        if name in EXCLUDED or name.startswith("."):
            continue
        src = os.path.join(src_root, name)
        if os.path.isdir(src) and os.path.isfile(os.path.join(src, "SKILL.md")):
            wanted[name] = src

    for name in prev_skills:
        if name not in wanted:
            remove_entry(os.path.join(SKILLS_DIR, name))

    linked: List[str] = []
    used_mode: Optional[str] = None
    win_ctx = (prev_mode, f"{prev_ver or ''}|{pkg_ver}", prev_set)
    for name, src in wanted.items():
        keep, mode_used = _sync_one_skill(name, src, win_ctx)
        if keep:
            linked.append(name)
        if mode_used:
            used_mode = mode_used

    with open(MANIFEST_FILE, "w", encoding="utf-8") as f:
        json.dump({"version": pkg_ver, "mode": target_mode, "skills": linked}, f, indent=2)
    return {"linked": len(linked), "version": pkg_ver, "mode": used_mode or "up-to-date", "source": src_root}


if __name__ == "__main__":
    print(json.dumps(sync_links()))
