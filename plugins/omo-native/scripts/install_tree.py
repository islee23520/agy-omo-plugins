#!/usr/bin/env python3
"""Shared local plugin tree copy and stale/orphan file pruning helper."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Set, Tuple

STALE_AGENT_FILES: Final[Tuple[str, ...]] = ("omo-orchestrator.md", "omo.md")

STALE_SKILL_NAMES: Final[Tuple[str, ...]] = (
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


def prune_orphans(src_dir: str, dst_dir: str, pname: str) -> None:
    """Remove deleted files in `dst_dir` while preserving compiled agents/skills."""
    expected: Set[str] = set()
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        rel_root = os.path.relpath(root, src_dir)
        for fn in files:
            if fn.endswith((".pyc", ".pyo")) or fn in (".DS_Store", ".linked-omo-skills.json", ".synced-omo-agents.json"):
                continue
            rel = fn if rel_root == "." else os.path.join(rel_root, fn).replace("\\", "/")
            expected.add(rel.replace("\\", "/"))
    for root, dirs, files in os.walk(dst_dir, topdown=False):
        rel_root = os.path.relpath(root, dst_dir).replace("\\", "/")
        if rel_root == "agents" and pname == "omo-native":
            for fn in files:
                if fn in STALE_AGENT_FILES:
                    os.remove(os.path.join(root, fn))
            continue
        if (rel_root == "skills" or rel_root.startswith("skills/")) and pname == "omo-bundle":
            if rel_root == "skills":
                for d in list(dirs):
                    if d in STALE_SKILL_NAMES:
                        p = os.path.join(root, d)
                        os.unlink(p) if os.path.islink(p) else shutil.rmtree(p, ignore_errors=True)
            continue
        for fn in files:
            if fn in (".linked-omo-skills.json", ".synced-omo-agents.json"):
                continue
            rel = fn if rel_root == "." else f"{rel_root}/{fn}"
            if rel not in expected:
                os.remove(os.path.join(root, fn))


def copy_plugin_tree(src_dir: str, dst_dir: str, is_win: bool = False, pname: str = "") -> None:
    """Copy a plugin source tree cleanly and prune orphan files when `pname` is set."""
    for root, dirs, files in os.walk(src_dir):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        rel_root = os.path.relpath(root, src_dir)
        target_root = dst_dir if rel_root == "." else os.path.join(dst_dir, rel_root)
        os.makedirs(target_root, exist_ok=True)
        for fn in files:
            if fn.endswith((".pyc", ".pyo")) or fn in (".DS_Store", ".linked-omo-skills.json", ".synced-omo-agents.json"):
                continue
            src_file = os.path.join(root, fn)
            dst_file = os.path.join(target_root, fn)
            if is_win and rel_root == "." and fn in ("hooks.json", "mcp_config.json"):
                with open(src_file, encoding="utf-8") as f:
                    txt = (
                        f.read()
                        .replace('"python3"', '"python"')
                        .replace("python3 -X utf8 -I ", "python -X utf8 -I ")
                        .replace("python3 -I ", "python -I ")
                    )
                with open(dst_file, "w", encoding="utf-8") as f:
                    f.write(txt)
            else:
                shutil.copy2(src_file, dst_file)
    if pname:
        prune_orphans(src_dir, dst_dir, pname)


def run_auto_fleet_deploy(
    deploy_script: str, upgrade_omo: bool = False, sync_omo_config: bool = False, only: Optional[List[str]] = None
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run `deploy_hc_fleet.py` automatically when `hc` is installed and not already inside fleet deploy."""
    if os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() == "1":
        return {"skipped": "already_in_fleet_deploy"}
    if not shutil.which("hc") or not os.path.isfile(deploy_script):
        return {"skipped": "hc_or_deploy_script_missing"}
    cmd = [sys.executable, "-X", "utf8", "-I", deploy_script, "--hot-reload-lanes"]
    if upgrade_omo:
        cmd.append("--upgrade-omo")
    if sync_omo_config:
        cmd.append("--sync-omo-config")
    if only:
        cmd.extend(["--only", *only])
    env = dict(os.environ, OMO_IN_FLEET_DEPLOY="1")
    res = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=360)
    out = res.stdout.strip()
    parsed = None
    if out.startswith("{"):
        try:
            parsed = json.loads(out)
        except ValueError:
            parsed = None
    return {
        "ran": True,
        "returncode": res.returncode,
        "result": parsed if isinstance(parsed, dict) else out[-400:],
        "stderr": res.stderr.strip()[-300:] if res.stderr else "",
    }
