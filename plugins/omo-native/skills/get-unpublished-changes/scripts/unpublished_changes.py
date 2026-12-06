#!/usr/bin/env python3
"""Deterministic git inventory for unpublished local edits, commits, stashes, and worktrees."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Final, List, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

TIMEOUT_SECONDS: Final[int] = 15


class WorktreeReport(TypedDict):
    path: str
    branch: str
    head: str
    dirty_files: List[str]
    dirty_count: int


class BranchDivergence(TypedDict):
    branch: str
    upstream: str
    ahead: int
    behind: int


class UnpublishedReport(TypedDict):
    ok: bool
    repo_root: str
    current_branch: str
    worktrees: List[WorktreeReport]
    unpushed_commits: List[str]
    branch_divergence: List[BranchDivergence]
    stashes: List[str]
    has_unpublished: bool
    error: str


def _run_git(cwd: str, args: List[str]) -> Tuple[int, str, str]:
    proc = subprocess.run(
        ["git", "-C", cwd, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=TIMEOUT_SECONDS,
    )
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def _parse_worktrees(repo_root: str) -> List[WorktreeReport]:
    rc, raw, _ = _run_git(repo_root, ["worktree", "list", "--porcelain"])
    if rc != 0 or not raw:
        return []
    blocks = raw.split("\n\n")
    reports: List[WorktreeReport] = []
    for block in blocks:
        wt_path = ""
        branch = "(detached)"
        head = ""
        for line in block.splitlines():
            if line.startswith("worktree "):
                wt_path = line[9:].strip()
            elif line.startswith("HEAD "):
                head = line[5:13].strip()
            elif line.startswith("branch refs/heads/"):
                branch = line[len("branch refs/heads/") :].strip()
        if not wt_path:
            continue
        dirty_lines: List[str] = []
        if os.path.isdir(wt_path):
            s_rc, s_out, _ = _run_git(wt_path, ["status", "--porcelain"])
            if s_rc == 0 and s_out:
                dirty_lines = [ln for ln in s_out.splitlines() if ln.strip()]
        reports.append({
            "path": wt_path,
            "branch": branch,
            "head": head,
            "dirty_files": dirty_lines[:40],
            "dirty_count": len(dirty_lines),
        })
    return reports


def _collect_branch_divergence(repo_root: str) -> List[BranchDivergence]:
    rc, raw, _ = _run_git(
        repo_root,
        ["for-each-ref", "--format=%(refname:short)|%(upstream:short)", "refs/heads"],
    )
    if rc != 0 or not raw:
        return []
    out: List[BranchDivergence] = []
    for line in raw.splitlines():
        if "|" not in line:
            continue
        branch, upstream = line.split("|", 1)
        if not upstream.strip():
            continue
        c_rc, c_out, _ = _run_git(repo_root, ["rev-list", "--left-right", "--count", f"{upstream}...{branch}"])
        if c_rc == 0 and c_out:
            parts = c_out.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                behind, ahead = int(parts[0]), int(parts[1])
                if ahead > 0 or behind > 0:
                    out.append({"branch": branch, "upstream": upstream, "ahead": ahead, "behind": behind})
    return out


def collect_unpublished(cwd: str = ".") -> UnpublishedReport:
    """Inspect worktrees, unpushed commits, branch divergence, and stashes."""
    target = os.path.abspath(os.path.expanduser(cwd))
    rc, root_out, err = _run_git(target, ["rev-parse", "--show-toplevel"])
    if rc != 0 or not root_out:
        return {
            "ok": False,
            "repo_root": target,
            "current_branch": "",
            "worktrees": [],
            "unpushed_commits": [],
            "branch_divergence": [],
            "stashes": [],
            "has_unpublished": False,
            "error": err or "not a git repository",
        }

    _, branch_out, _ = _run_git(root_out, ["rev-parse", "--abbrev-ref", "HEAD"])
    worktrees = _parse_worktrees(root_out)
    _, unpushed_raw, _ = _run_git(root_out, ["log", "--oneline", "--branches", "--not", "--remotes", "-n", "30"])
    unpushed = [ln for ln in unpushed_raw.splitlines() if ln.strip()] if unpushed_raw else []
    divergence = _collect_branch_divergence(root_out)
    _, stash_raw, _ = _run_git(root_out, ["stash", "list"])
    stashes = [ln for ln in stash_raw.splitlines() if ln.strip()] if stash_raw else []

    has_dirty = any(wt["dirty_count"] > 0 for wt in worktrees)
    has_unpublished = bool(has_dirty or unpushed or stashes or any(d["ahead"] > 0 for d in divergence))
    return {
        "ok": True,
        "repo_root": root_out,
        "current_branch": branch_out or "HEAD",
        "worktrees": worktrees,
        "unpushed_commits": unpushed,
        "branch_divergence": divergence,
        "stashes": stashes,
        "has_unpublished": has_unpublished,
        "error": "",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect unpublished local git changes across worktrees.")
    parser.add_argument("--cwd", default=".", help="Workspace directory inside the target git repo.")
    args = parser.parse_args()
    report = collect_unpublished(args.cwd)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
