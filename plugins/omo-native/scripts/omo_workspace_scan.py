#!/usr/bin/env python3
"""`.gitignore`-immune `.omo/` workspace, worktree, and ledger discovery helpers."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Dict, Final, List, Optional, Set, Tuple, Union

PLAN_CHECKED_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+", re.MULTILINE)
PLAN_UNCHECKED_RE: Final[re.Pattern[str]] = re.compile(r"^\s*[-*]\s+\[\s\]\s+", re.MULTILINE)

JsonVal = Union[str, int, bool, None, List[str], Dict[str, Union[str, int, bool, None]]]
ScanResult = Dict[str, Union[str, int, bool, List[Dict[str, Union[str, int, bool]]], List[str], Dict[str, Union[str, int, bool]]]]


def _read_json(path: str) -> Optional[Dict[str, Union[str, int, bool, list, dict, None]]]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def find_enclosing_git_root(path: str) -> Optional[str]:
    """Walk upward from `path` to locate the enclosing `.git` directory or worktree file."""
    if not path:
        return None
    cur = os.path.abspath(path)
    if os.path.isfile(cur):
        cur = os.path.dirname(cur)
    while True:
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent


def worktree_main_root(git_root: Optional[str]) -> Optional[str]:
    """Resolve the main repository root when `git_root` is a linked `git worktree`."""
    if not git_root:
        return None
    dot_git = os.path.join(git_root, ".git")
    if not os.path.isfile(dot_git):
        return None
    try:
        with open(dot_git, "r", encoding="utf-8", errors="ignore") as f:
            m = re.match(r"^gitdir:\s*(.+)$", f.readline().strip())
        if not m:
            return None
        gdir = os.path.abspath(os.path.join(git_root, m.group(1).strip()))
        with open(os.path.join(gdir, "commondir"), "r", encoding="utf-8", errors="ignore") as f:
            common = os.path.abspath(os.path.join(gdir, f.readline().strip()))
        return os.path.dirname(common) if os.path.basename(common) == ".git" else None
    except OSError:
        return None


def resolve_omo_root(cwd: Optional[str] = None) -> str:
    """Resolve the workspace root containing `.omo/`, traversing subdirectories and git worktrees."""
    start = os.path.abspath(cwd or os.getcwd())
    cur = os.path.dirname(start) if os.path.isfile(start) else start
    git_root = find_enclosing_git_root(cur)
    probe = cur
    for _ in range(12):
        if os.path.isdir(os.path.join(probe, ".omo")):
            return probe
        if git_root and os.path.realpath(probe) == os.path.realpath(git_root):
            break
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    main_root = worktree_main_root(git_root)
    if main_root and os.path.isdir(os.path.join(main_root, ".omo")):
        return main_root
    return git_root or start


def discover_omo_roots(raw_paths: List[str]) -> List[str]:
    """Expand workspace paths to include enclosing `.omo/`, git roots, and worktree main roots."""
    roots: List[str] = []
    seen: Set[str] = set()

    def _add(cand: Optional[str]) -> None:
        if not cand or not os.path.isdir(cand):
            return
        real = os.path.realpath(cand)
        if real not in seen:
            seen.add(real)
            roots.append(os.path.abspath(cand))

    for raw in raw_paths:
        if not raw:
            continue
        norm = os.path.abspath(raw)
        _add(norm)
        _add(resolve_omo_root(norm))
        g_root = find_enclosing_git_root(norm)
        _add(g_root)
        _add(worktree_main_root(g_root))
    return roots


def is_omo_gitignored(root: str) -> bool:
    """Return `True` when `.omo` is ignored by git in `root` (informational only)."""
    if not find_enclosing_git_root(root):
        return False
    try:
        res = subprocess.run(["git", "-C", root, "check-ignore", "-q", ".omo"], capture_output=True, timeout=1.5)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"omo_workspace_scan check-ignore skipped: {exc}\n")
        return False


def count_plan_checkboxes(path: str) -> Tuple[int, int, int]:
    """Count `- [x]` and `- [ ]` tasks directly from a markdown plan file."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return 0, 0, 0
    checked = len(PLAN_CHECKED_RE.findall(text))
    unchecked = len(PLAN_UNCHECKED_RE.findall(text))
    return checked, unchecked, checked + unchecked


def _scan_dags(omo_dir: str) -> List[Dict[str, Union[str, int, bool]]]:
    runs_dir = os.path.join(omo_dir, "dags", "runs")
    out: List[Dict[str, Union[str, int, bool]]] = []
    if not os.path.isdir(runs_dir):
        return out
    for fname in sorted(os.listdir(runs_dir)):
        if not fname.endswith(".json"):
            continue
        fpath = os.path.join(runs_dir, fname)
        doc = _read_json(fpath)
        nodes = doc.get("nodes") if doc else None
        if not isinstance(nodes, dict) or not nodes:
            continue
        vals = [n for n in nodes.values() if isinstance(n, dict)]
        out.append({
            "key": str(doc.get("key") or os.path.splitext(fname)[0]),
            "path": fpath,
            "total": len(vals),
            "running": sum(1 for n in vals if n.get("status") == "running"),
            "completed": sum(1 for n in vals if n.get("status") == "completed"),
            "failed": sum(1 for n in vals if n.get("status") == "failed"),
            "pending": sum(1 for n in vals if n.get("status") not in ("completed", "failed", "running")),
        })
    return out


def _scan_loops(omo_dir: str) -> List[Dict[str, Union[str, int, bool]]]:
    loop_dir = os.path.join(omo_dir, "ulw-loop")
    out: List[Dict[str, Union[str, int, bool]]] = []
    if not os.path.isdir(loop_dir):
        return out
    for sname in sorted(os.listdir(loop_dir)):
        doc = _read_json(os.path.join(loop_dir, sname, "goals.json"))
        goals = doc.get("goals") if doc else None
        if not isinstance(goals, list) or not goals:
            continue
        comp = sum(1 for g in goals if isinstance(g, dict) and g.get("status") == "complete")
        active = next((g for g in goals if isinstance(g, dict) and g.get("status") != "complete"), goals[0])
        out.append({
            "session": sname,
            "revision": int(doc.get("revision") or 0),
            "activeGoalId": str(active.get("id") or "G001") if isinstance(active, dict) else "G001",
            "complete": comp,
            "total": len(goals),
            "status": str(doc.get("driverStatus") or ("completed" if comp == len(goals) else "active")),
        })
    return out


def scan_omo_workspace(cwd: Optional[str] = None) -> ScanResult:
    """Scan `<root>/.omo/` directly (unaffected by `.gitignore`) and summarize all artifacts."""
    root = resolve_omo_root(cwd)
    omo_dir = os.path.join(root, ".omo")
    exists = os.path.isdir(omo_dir)
    bp = os.path.join(omo_dir, "boulder.json")
    bdoc = _read_json(bp) if os.path.isfile(bp) else None
    works_n = len(bdoc["works"]) if (bdoc and isinstance(bdoc.get("works"), dict) and bdoc["works"]) else (1 if bdoc else 0)

    plans: List[Dict[str, Union[str, int, bool]]] = []
    pdir = os.path.join(omo_dir, "plans")
    if os.path.isdir(pdir):
        for fname in sorted(n for n in os.listdir(pdir) if n.endswith(".md")):
            fpath = os.path.join(pdir, fname)
            chk, unchk, tot = count_plan_checkboxes(fpath)
            plans.append({"file": fname, "path": fpath, "checked": chk, "unchecked": unchk, "total": tot})

    drafts: List[Dict[str, Union[str, int, bool]]] = []
    ddir = os.path.join(omo_dir, "drafts")
    if os.path.isdir(ddir):
        for fname in sorted(n for n in os.listdir(ddir) if n.endswith(".md")):
            try:
                with open(os.path.join(ddir, fname), "r", encoding="utf-8", errors="ignore") as f:
                    head = f.read(4096)
            except OSError:
                head = ""
            drafts.append({"file": fname, "awaitingApproval": "status: awaiting-approval" in head})

    notepads: List[str] = []
    ndir = os.path.join(omo_dir, "notepads")
    if os.path.isdir(ndir):
        for rdir, _, files in sorted(os.walk(ndir)):
            notepads.extend(os.path.relpath(os.path.join(rdir, f), omo_dir).replace("\\", "/") for f in sorted(files) if f.endswith(".md"))

    ev_dir = os.path.join(omo_dir, "evidence")
    ev_count = sum(len(fs) for _, _, fs in os.walk(ev_dir)) if os.path.isdir(ev_dir) else 0
    ex_lp = os.path.join(omo_dir, "ulw-execute", "ledger.jsonl")
    ex_cnt = 0
    if os.path.isfile(ex_lp):
        try:
            with open(ex_lp, "r", encoding="utf-8", errors="ignore") as f:
                ex_cnt = sum(1 for ln in f if ln.strip())
        except OSError:
            ex_cnt = 0

    return {
        "root": root,
        "omoDir": omo_dir,
        "exists": exists,
        "gitignored": is_omo_gitignored(root),
        "boulder": {"exists": bool(bdoc), "path": bp, "works_count": works_n},
        "plans": plans,
        "ulwLoops": _scan_loops(omo_dir),
        "dags": _scan_dags(omo_dir),
        "drafts": drafts,
        "notepads": notepads,
        "evidenceCount": ev_count,
        "executeLedgerEntries": ex_cnt,
    }
