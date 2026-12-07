#!/usr/bin/env python3
"""Syncs and compiles OmO's bundled skills into `omo-bundle/skills/` natively."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Set, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.append(SCRIPT_DIR)

import skill_compiler  # noqa: E402


class LinkReport(TypedDict, total=False):
    linked: int
    version: str
    adapter_version: str
    mode: str
    source: str
    skipped: str


HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
PLUGIN_ROOT: Final[str] = os.path.dirname(SCRIPT_DIR)
SKILLS_DIR: Final[str] = os.path.join(PLUGIN_ROOT, "skills")
MANIFEST_FILE: Final[str] = os.path.join(PLUGIN_ROOT, ".linked-omo-skills.json")

EXCLUDED: Final[frozenset[str]] = frozenset({
    "browser",
    "give-me-tips",
    "onboarding",
    "ultimate-browsing",
    "ultimate-browser",
    "mass-ulw",
    "ulw-loop",
    "omo-relay",
    "visualize",
    "x-search",
})
LEGACY_STALE_SKILLS: Final[Tuple[str, ...]] = (
    "ultimate-browsing",
    "ultimate-browser",
    "give-me-tips",
    "onboarding",
    "mass-ulw",
    "ulw-loop",
    "omo-relay",
    "visualize",
    "x-search",
)


def omo_ai_root() -> str:
    """Resolve the active global `omo-ai` installation directory."""
    override = os.environ.get("OMO_AI_ROOT", "").strip()
    return override or os.path.join(HOME, ".bun", "install", "global", "node_modules", "omo-ai")


def omo_skills_root() -> str:
    """Return path to `omo-ai/plugin/skills`."""
    return os.path.join(omo_ai_root(), "plugin", "skills")


def omo_pkg_version() -> str:
    """Return installed `omo-ai` semantic version or empty string."""
    pkg = os.path.join(omo_ai_root(), "package.json")
    try:
        with open(pkg, "r", encoding="utf-8") as f:
            data = json.load(f)
            return str(data.get("version") or "")
    except (OSError, json.JSONDecodeError):
        return ""


def remove_entry(path: str) -> None:
    """Safely remove a file, symlink, or directory tree across POSIX and Windows."""
    if os.path.islink(path):
        os.unlink(path)
        return
    if not os.path.lexists(path):
        return
    if IS_WIN and os.path.isdir(path):
        res = subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", path], capture_output=True)
        if res.returncode == 0 and not os.path.lexists(path):
            return
    shutil.rmtree(path, ignore_errors=True)
    if os.path.isfile(path):
        os.unlink(path)


def _load_manifest() -> Tuple[Optional[str], Optional[str], Optional[str], List[str]]:
    if not os.path.isfile(MANIFEST_FILE):
        return None, None, None, []
    try:
        with open(MANIFEST_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, list):
            return None, None, None, [str(x) for x in raw]
        if isinstance(raw, dict):
            skills = [str(x) for x in (raw.get("skills") or [])]
            return (
                str(raw["version"]) if raw.get("version") else None,
                str(raw["mode"]) if raw.get("mode") else None,
                str(raw["adapter_version"]) if raw.get("adapter_version") else None,
                skills,
            )
    except (OSError, json.JSONDecodeError) as exc:
        sys.stderr.write(f"warning: unreadable link manifest {MANIFEST_FILE}: {exc}\n")
    return None, None, None, []


def _cleanup_legacy_stale() -> None:
    for name in LEGACY_STALE_SKILLS:
        stale_path = os.path.join(SKILLS_DIR, name)
        if os.path.lexists(stale_path):
            remove_entry(stale_path)


def _write_if_changed(path: str, content: str) -> bool:
    existing: Optional[str] = None
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                existing = f.read()
        except OSError as exc:
            sys.stderr.write(f"warning: readable check failed for {path}: {exc}\n")
    if existing == content:
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return True


def _sync_sibling_references(src_ref: str, dst_ref: str, extended_md: Optional[str]) -> None:
    if os.path.islink(dst_ref):
        os.unlink(dst_ref)
    os.makedirs(dst_ref, exist_ok=True)
    wanted: Set[str] = set()
    if src_ref and os.path.isdir(src_ref):
        for cur_dir, _dirs, files in os.walk(src_ref):
            rel_dir = os.path.relpath(cur_dir, src_ref)
            for fname in files:
                rel = fname if rel_dir == "." else os.path.join(rel_dir, fname)
                wanted.add(rel)
                sfile = os.path.join(cur_dir, fname)
                dfile = os.path.join(dst_ref, rel)
                if fname.endswith(".md"):
                    with open(sfile, "r", encoding="utf-8", errors="replace") as f:
                        sanitized, _ = skill_compiler.sanitize_policy_text(f.read())
                    _write_if_changed(dfile, sanitized)
                elif IS_WIN:
                    os.makedirs(os.path.dirname(dfile), exist_ok=True)
                    shutil.copy2(sfile, dfile)
                else:
                    os.makedirs(os.path.dirname(dfile), exist_ok=True)
                    if os.path.islink(dfile) and os.path.realpath(dfile) == os.path.realpath(sfile):
                        continue
                    if os.path.lexists(dfile):
                        remove_entry(dfile)
                    os.symlink(sfile, dfile)
    if extended_md:
        wanted.add("extended-guide.md")
        _write_if_changed(os.path.join(dst_ref, "extended-guide.md"), extended_md)
    for cur_dir, _dirs, files in os.walk(dst_ref):
        rel_dir = os.path.relpath(cur_dir, dst_ref)
        for fname in files:
            rel = fname if rel_dir == "." else os.path.join(rel_dir, fname)
            if rel not in wanted:
                remove_entry(os.path.join(cur_dir, fname))


def _sync_sibling_other(src_entry: str, dst_entry: str, skip_copy: bool) -> None:
    if IS_WIN:
        if skip_copy and os.path.lexists(dst_entry) and not os.path.islink(dst_entry):
            return
        remove_entry(dst_entry)
        if os.path.isdir(src_entry):
            shutil.copytree(src_entry, dst_entry)
        else:
            shutil.copy2(src_entry, dst_entry)
    else:
        if os.path.islink(dst_entry) and os.path.realpath(dst_entry) == os.path.realpath(src_entry):
            return
        if os.path.lexists(dst_entry):
            remove_entry(dst_entry)
        os.symlink(src_entry, dst_entry)


def _materialize_compiled_skill(src: str, dst: str, name: str, pkg_ver: str, skip_win_copy: bool) -> bool:
    if os.path.islink(dst):
        os.unlink(dst)
    os.makedirs(dst, exist_ok=True)
    with open(os.path.join(src, "SKILL.md"), "r", encoding="utf-8", errors="replace") as f:
        raw_md = f.read()
    compiled_md, extended_md = skill_compiler.compile_skill_markdown(name, raw_md, pkg_ver)
    changed = _write_if_changed(os.path.join(dst, "SKILL.md"), compiled_md)

    src_entries = {e for e in os.listdir(src) if e != "SKILL.md" and not e.startswith(".")}
    if extended_md:
        src_entries.add("references")
    for existing in list(os.listdir(dst)):
        if existing != "SKILL.md" and existing not in src_entries:
            remove_entry(os.path.join(dst, existing))

    for entry in sorted(src_entries):
        s_path = os.path.join(src, entry)
        d_path = os.path.join(dst, entry)
        if entry == "references":
            _sync_sibling_references(s_path if os.path.isdir(s_path) else "", d_path, extended_md)
        elif os.path.lexists(s_path):
            _sync_sibling_other(s_path, d_path, skip_win_copy)
    return changed


def sync_links() -> LinkReport:
    """Compile eligible `omo-ai` skills into `omo-bundle/skills/` and prune stale entries."""
    src_root = omo_skills_root()
    if not os.path.isdir(src_root):
        return {"linked": 0, "skipped": "omo-ai skills directory not found"}
    os.makedirs(SKILLS_DIR, exist_ok=True)
    _cleanup_legacy_stale()

    pkg_ver = omo_pkg_version()
    prev_ver, prev_mode, prev_adapter, prev_skills = _load_manifest()
    skip_win_copy = (
        IS_WIN
        and prev_mode == "compiled"
        and bool(pkg_ver)
        and prev_ver == pkg_ver
        and prev_adapter == skill_compiler.ADAPTER_VERSION
    )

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
    any_changed = False
    for name, src in wanted.items():
        if _materialize_compiled_skill(src, os.path.join(SKILLS_DIR, name), name, pkg_ver, skip_win_copy and name in prev_skills):
            any_changed = True
        linked.append(name)

    with open(MANIFEST_FILE, "w", encoding="utf-8") as f:
        json.dump(
            {"version": pkg_ver, "mode": "compiled", "adapter_version": skill_compiler.ADAPTER_VERSION, "skills": linked},
            f,
            indent=2,
        )
    return {
        "linked": len(linked),
        "version": pkg_ver,
        "adapter_version": skill_compiler.ADAPTER_VERSION,
        "mode": "compiled" if any_changed or prev_mode != "compiled" else "up-to-date",
        "source": src_root,
    }


if __name__ == "__main__":
    print(json.dumps(sync_links()))
