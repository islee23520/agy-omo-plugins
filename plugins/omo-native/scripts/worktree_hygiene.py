#!/usr/bin/env python3
"""Patch-equivalence safe git worktree pruner (`agy-omo wt-prune`) & worktree path guards.

Prune-safe invariant:
- Never prune the main worktree or any worktree containing the caller's current `cwd`.
- Never prune a dirty worktree (`git status --porcelain` non-empty).
- Prune a branch worktree iff `git cherry <base> <head_sha>` produces zero `+` lines
  and revalidation immediately prior to removal confirms unchanged branch, HEAD, and clean state.
"""
from __future__ import annotations

import argparse, json, os, subprocess, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Tuple

INVALID_BRANCH_CHARS: Final[Tuple[str, ...]] = (":", "..", "~", "^", "?", "*", "[", "\\", " ")


def validate_branch_name(name: str) -> Tuple[bool, str]:
    """Validate branch/worktree names; reject colons and git-invalid ref tokens."""
    raw = str(name or "").strip()
    if not raw:
        return False, "empty branch name"
    for ch in INVALID_BRANCH_CHARS:
        if ch in raw:
            return False, f"branch name contains forbidden token {ch!r}"
    if raw.startswith(("/", "-", ".")) or raw.endswith(("/", ".", ".lock")):
        return False, "branch name has invalid leading/trailing ref characters"
    return True, ""


def is_cwd_inside_path(cwd: str, target_path: str) -> bool:
    """Return True if `cwd` is equal to or inside `target_path` (prevents shell CWD death)."""
    if not cwd or not target_path:
        return False
    try:
        c_real = os.path.realpath(os.path.abspath(cwd))
        t_real = os.path.realpath(os.path.abspath(target_path))
        return os.path.commonpath([c_real, t_real]) == t_real
    except (OSError, ValueError):
        return False


def _git(repo: str, args: Sequence[str], timeout: int = 15) -> subprocess.CompletedProcess[str]:
    cmd = ["git", "-C", repo, *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(cmd, 124, "", f"git timed out after {exc.timeout}s")
    except OSError as exc:
        return subprocess.CompletedProcess(cmd, 127, "", f"git launch failed: {exc}")


def _parse_worktree_porcelain(raw: str, nul_delimited: bool = False) -> List[Dict[str, str]]:
    """Parse `git worktree list --porcelain [-z]` preserving exact path characters (including trailing spaces)."""
    tokens = raw.split("\x00") if nul_delimited else raw.splitlines()
    items: List[Dict[str, str]] = []
    cur: Dict[str, str] = {}
    for tok in tokens:
        if tok == "":
            if cur.get("path"):
                items.append(cur)
            cur = {}
            continue
        if tok.startswith("worktree "):
            cur["path"] = tok[len("worktree ") :]
        elif tok.startswith("HEAD "):
            cur["head"] = tok[len("HEAD ") :].strip()
        elif tok.startswith("branch "):
            ref = tok[len("branch ") :]
            cur["branch"] = ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ref
        elif tok == "detached":
            cur["detached"] = "true"
        elif tok == "bare":
            cur["bare"] = "true"
        elif tok.startswith("prunable"):
            cur["prunable"] = "true"
    if cur.get("path"):
        items.append(cur)
    return items


def _resolve_base_ref(repo: str, explicit_base: Optional[str] = None) -> str:
    if explicit_base and explicit_base.strip():
        return explicit_base.strip()
    for cand in ("main", "master", "HEAD"):
        r = _git(repo, ["rev-parse", "--verify", "-q", cand])
        if r.returncode == 0:
            return cand
    return "HEAD"


def _unlanded_commits_via_cherry(repo: str, base: str, ref: str) -> Optional[int]:
    r = _git(repo, ["cherry", base, ref])
    if r.returncode != 0:
        return None
    return sum(1 for ln in r.stdout.splitlines() if ln.startswith("+ "))


def resolve_worktree_remove_target(git_cwd: str, token: str, caller_cwd: str = "") -> str:
    """Resolve `git worktree remove <token>` matching git's order: unique registered suffix first, then direct path."""
    tok = str(token or "")
    if not tok:
        return ""
    if os.path.isabs(tok):
        return tok
    direct = os.path.join(git_cwd or caller_cwd, tok)
    norm_tok = tok.replace("\\", "/").strip("/")
    if git_cwd and os.path.isdir(git_cwd):
        entries, _ = _list_worktrees(git_cwd)
        if entries:
            matches = [e["path"] for e in entries if e["path"].replace("\\", "/").rstrip("/") == norm_tok or e["path"].replace("\\", "/").rstrip("/").endswith("/" + norm_tok)]
            if len(matches) == 1:
                return matches[0]
    if os.path.exists(direct):
        return direct
    if norm_tok and caller_cwd and not os.path.exists(git_cwd or ""):
        parts = [p for p in norm_tok.split("/") if p and p != "."]
        if parts and ".." not in parts:
            cur = os.path.abspath(caller_cwd)
            while True:
                c_norm = cur.replace("\\", "/").rstrip("/")
                if c_norm.endswith("/" + "/".join(parts)) or os.path.basename(cur) == "/".join(parts):
                    return cur
                parent = os.path.dirname(cur)
                if parent == cur:
                    break
                cur = parent
    return direct


def _list_worktrees(top: str) -> Tuple[Optional[List[Dict[str, str]]], str]:
    wt_z = _git(top, ["worktree", "list", "--porcelain", "-z"])
    if wt_z.returncode == 0:
        return _parse_worktree_porcelain(wt_z.stdout, nul_delimited=("\x00" in wt_z.stdout)), ""
    wt_r = _git(top, ["worktree", "list", "--porcelain"])
    if wt_r.returncode != 0:
        return None, (wt_r.stderr or wt_z.stderr or "git worktree list failed").strip()
    return _parse_worktree_porcelain(wt_r.stdout, nul_delimited=False), ""


def inspect_worktrees(repo: str, base: Optional[str] = None, caller_cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Classify all linked worktrees for patch-equivalent safe pruning without mutating disk."""
    root_r = _git(repo, ["rev-parse", "--show-toplevel"])
    if root_r.returncode != 0:
        return {"ok": False, "error": (root_r.stderr or "not a git repository").strip()}
    top = os.path.realpath(root_r.stdout.rstrip("\r\n"))
    eff_cwd = os.path.realpath(os.path.abspath(caller_cwd or os.getcwd()))
    eff_base = _resolve_base_ref(top, explicit_base=base)
    entries, err = _list_worktrees(top)
    if entries is None:
        return {"ok": False, "error": err}

    main_path = os.path.realpath(entries[0]["path"]) if entries else top
    candidates: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    skipped: List[Dict[str, object]] = []  # noqa: OBJECT_OK

    for idx, item in enumerate(entries):
        wpath = item["path"]
        wreal = os.path.realpath(wpath) if os.path.exists(wpath) else os.path.abspath(wpath)
        branch = item.get("branch", "")
        head_sha = item.get("head", "")
        rec: Dict[str, object] = {"path": wpath, "branch": branch or "(detached)", "head": head_sha, "prunable_meta": item.get("prunable") == "true"}  # noqa: OBJECT_OK
        if idx == 0 or wreal == main_path:
            rec["reason"] = "main_worktree"
            skipped.append(rec)
            continue
        if is_cwd_inside_path(eff_cwd, wpath):
            rec["reason"] = "caller_cwd_inside_worktree"
            skipped.append(rec)
            continue
        if not os.path.isdir(wpath):
            rec["reason"] = "missing_dir_prunable"
            candidates.append(rec)
            continue
        if not branch:
            rec["reason"] = "detached_head"
            skipped.append(rec)
            continue
        if branch == eff_base:
            rec["reason"] = "base_branch"
            skipped.append(rec)
            continue
        st = _git(wpath, ["status", "--porcelain"])
        if st.returncode != 0 or st.stdout.strip():
            rec["reason"] = "dirty_tree" if st.returncode == 0 else "status_unreadable"
            skipped.append(rec)
            continue
        unlanded = _unlanded_commits_via_cherry(top, eff_base, head_sha or branch)
        if unlanded is None:
            rec["reason"] = "cherry_check_failed"
            skipped.append(rec)
            continue
        if unlanded > 0:
            rec["reason"] = f"unlanded_commits:{unlanded}"
            skipped.append(rec)
            continue
        rec["reason"] = "patch_equivalent_clean"
        candidates.append(rec)

    return {"ok": True, "repo": top, "base": eff_base, "prune_candidates": candidates, "skipped": skipped}


def _revalidate_before_remove(top: str, base: str, wpath: str, expected_branch: str, expected_head: str, eff_cwd: str) -> Optional[str]:
    """Re-verify branch, HEAD SHA, clean status, and patch equivalence immediately before removal."""
    if is_cwd_inside_path(eff_cwd, wpath):
        return "caller_cwd_inside_worktree"
    br = _git(wpath, ["symbolic-ref", "--short", "-q", "HEAD"])
    cur_branch = br.stdout.rstrip("\r\n") if br.returncode == 0 else ""
    if not cur_branch or cur_branch != expected_branch or cur_branch == base:
        return f"branch_changed:{cur_branch or '(detached)'}"
    hd = _git(wpath, ["rev-parse", "--verify", "-q", "HEAD"])
    cur_head = hd.stdout.strip() if hd.returncode == 0 else ""
    if not cur_head or (expected_head and cur_head != expected_head):
        return "head_changed_since_inspection"
    st = _git(wpath, ["status", "--porcelain"])
    if st.returncode != 0 or st.stdout.strip():
        return "dirty_tree_since_inspection"
    unlanded = _unlanded_commits_via_cherry(top, base, cur_head)
    if unlanded is None or unlanded > 0:
        return f"unlanded_since_inspection:{unlanded}"
    return None


def prune_worktrees(repo: str, base: Optional[str] = None, apply: bool = False, caller_cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Dry-run or apply patch-equivalent safe worktree pruning with pre-remove revalidation."""
    eff_cwd = os.path.realpath(os.path.abspath(caller_cwd or os.getcwd()))
    rep = inspect_worktrees(repo, base=base, caller_cwd=eff_cwd)
    if not rep.get("ok") or not apply:
        return {**rep, "applied": False, "removed": [], "errors": []}
    top, eff_base = str(rep["repo"]), str(rep["base"])
    removed: List[str] = []
    errors: List[str] = []
    cands = rep.get("prune_candidates") if isinstance(rep.get("prune_candidates"), list) else []
    for item in cands:
        if not isinstance(item, dict):
            continue
        wpath = str(item.get("path") or "")
        if item.get("reason") == "missing_dir_prunable":
            continue
        drift = _revalidate_before_remove(top, eff_base, wpath, str(item.get("branch") or ""), str(item.get("head") or ""), eff_cwd)
        if drift:
            errors.append(f"{wpath}: skipped ({drift})")
            continue
        rm_r = _git(top, ["worktree", "remove", wpath])
        if rm_r.returncode == 0:
            removed.append(wpath)
        else:
            errors.append(f"{wpath}: {(rm_r.stderr or rm_r.stdout).strip()}")
    pr_r = _git(top, ["worktree", "prune"])
    if pr_r.returncode != 0:
        errors.append(f"worktree prune: {(pr_r.stderr or pr_r.stdout).strip()}")
    return {**rep, "applied": True, "removed": removed, "errors": errors, "ok": not errors}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="agy-omo wt-prune", description="Dry-run-first git cherry patch-equivalence worktree pruner.")
    parser.add_argument("--repo", default=os.getcwd(), help="Target git repository path.")
    parser.add_argument("--base", default=None, help="Base branch to compare patch equivalence against (default: main/master/HEAD).")
    parser.add_argument("--apply", action="store_true", help="Remove clean patch-equivalent worktrees and prune stale metadata.")
    args = parser.parse_args(argv)
    res = prune_worktrees(args.repo, base=args.base, apply=args.apply, caller_cwd=os.getcwd())
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
