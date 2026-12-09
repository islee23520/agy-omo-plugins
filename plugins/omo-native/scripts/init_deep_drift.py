#!/usr/bin/env python3
"""Repository coverage-gap and `.omo/init-deep.json` git drift analyzer (OmO 5.1 parity)."""
from __future__ import annotations

import hashlib
import json
import math
import os
import subprocess
import sys
import time
import uuid
from typing import Dict, Final, List, Optional, Tuple, Union

SOURCE_EXTS: Final[frozenset[str]] = frozenset({
    ".ts", ".tsx", ".js", ".jsx", ".py", ".go", ".rs", ".java", ".kt", ".swift",
    ".rb", ".php", ".c", ".cpp", ".cs", ".scala", ".lua", ".ex", ".exs", ".zig", ".dart",
})
SKIP_DIRS: Final[frozenset[str]] = frozenset({
    "node_modules", ".git", "dist", "build", "vendor", ".next", "__pycache__",
    ".venv", "venv", "target", "coverage", "third_party", ".omo",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", ".gradle", ".idea", ".vscode",
})
GIT_EXCLUDES: Final[Tuple[str, ...]] = (":(exclude)AGENTS.md", ":(exclude,glob)**/AGENTS.md", ":(exclude).omo/init-deep.json")
SNAPSHOT_REL: Final[str] = os.path.join(".omo", "init-deep.json")
MIN_DIR_FILES: Final[int] = 8
MIN_DIR_LOC: Final[int] = 500
MAX_SCAN_DEPTH: Final[int] = 3
FLAT_MIN_FILES: Final[int] = 10
COVERAGE_GAP_THRESHOLD: Final[float] = 0.50
DRIFT_COMMITS: Final[int] = 30
DRIFT_TOUCHED_RATIO: Final[float] = 0.15
DRIFT_LOC_CHURN: Final[float] = 0.25
DRIFT_AGE_DAYS: Final[float] = 90.0
MS_PER_DAY: Final[float] = 86_400_000.0

Scalar = Union[str, int, float, bool, None]
InfoMap = Dict[str, Scalar]
TriggerResult = Dict[str, Union[str, InfoMap]]


def run_git(root: str, args: List[str], timeout: float = 4.0) -> Optional[str]:
    """Run a git subcommand in `root` and return stdout, or `None` on failure."""
    try:
        proc = subprocess.run(["git", *args], cwd=root, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return proc.stdout.decode("utf-8", errors="replace") if proc.returncode == 0 else None


def find_git_root(path: str) -> Optional[str]:
    """Locate the enclosing git repository/worktree root for `path`, or `None`."""
    cur = os.path.abspath(path)
    for _ in range(10):
        if os.path.exists(os.path.join(cur, ".git")):
            return cur
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return None


def repo_common_hash(root: str) -> str:
    """Return a worktree-shared SHA-256 hex digest keyed on git common dir."""
    out = run_git(root, ["rev-parse", "--git-common-dir"])
    raw = out.strip() if out else ""
    resolved = os.path.realpath(raw if os.path.isabs(raw) else os.path.join(root, raw)) if raw else os.path.realpath(root)
    return hashlib.sha256(os.path.normcase(resolved).encode("utf-8", errors="replace")).hexdigest()


def git_head_sha(root: str) -> Optional[str]:
    """Return full HEAD commit SHA for `root`, or `None` if unborn/non-git."""
    out = run_git(root, ["rev-parse", "HEAD"])
    return out.strip() if (out and out.strip()) else None


def suggested_mode(root: str) -> str:
    """Suggest `committed` when root `AGENTS.md` is git-tracked, else `local`."""
    return "committed" if run_git(root, ["ls-files", "--error-unmatch", "AGENTS.md"]) is not None else "local"


def _has_ancestor_agents_md(root: str, directory: str) -> bool:
    cur, root_abs = os.path.abspath(directory), os.path.abspath(root)
    while True:
        if os.path.isfile(os.path.join(cur, "AGENTS.md")):
            return True
        if cur == root_abs:
            return os.path.isfile(os.path.join(root_abs, "GEMINI.md"))
        parent = os.path.dirname(cur)
        if parent == cur:
            return False
        cur = parent


def _count_file_lines(path: str) -> int:
    try:
        with open(path, "rb") as f:
            data = f.read()
        return data.count(b"\n") + (1 if data else 0)
    except OSError:
        return 0


def _bounded_flat_count(root: str, limit: int = FLAT_MIN_FILES) -> int:
    count, stack = 0, [(root, 0)]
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


def scan_coverage(root: str, budget_sec: float = 1.5) -> Optional[InfoMap]:
    """Scan up to depth 3 for candidate source directories lacking `AGENTS.md` coverage."""
    candidates: List[bool] = []
    stack: List[Tuple[str, int]] = [(root, 0)]
    deadline = time.monotonic() + max(0.05, budget_sec)
    while stack:
        if time.monotonic() > deadline:
            break
        cur, depth = stack.pop()
        if depth > MAX_SCAN_DEPTH:
            continue
        try:
            entries = list(os.scandir(cur))
        except OSError:
            continue
        if depth >= 1:
            src_files = [e.path for e in entries if e.is_file(follow_symlinks=False) and os.path.splitext(e.name)[1].lower() in SOURCE_EXTS]
            qualifies = len(src_files) >= MIN_DIR_FILES
            if not qualifies and src_files:
                loc = 0
                for p in src_files:
                    if time.monotonic() > deadline:
                        break
                    loc += _count_file_lines(p)
                    if loc >= MIN_DIR_LOC:
                        qualifies = True
                        break
            if qualifies:
                candidates.append(_has_ancestor_agents_md(root, cur))
        if depth < MAX_SCAN_DEPTH:
            stack.extend((e.path, depth + 1) for e in entries if e.is_dir(follow_symlinks=False) and e.name not in SKIP_DIRS)
    if candidates:
        covered, total = sum(1 for c in candidates if c), len(candidates)
        return {"candidateDirs": total, "coveredDirs": covered, "coverage": covered / total, "missingRatio": 1.0 - (covered / total)}
    if not _has_ancestor_agents_md(root, root) and _bounded_flat_count(root) >= FLAT_MIN_FILES:
        return {"candidateDirs": 1, "coveredDirs": 0, "coverage": 0.0, "missingRatio": 1.0}
    return None


def load_snapshot(root: str) -> Tuple[str, Optional[InfoMap]]:
    """Load and validate `.omo/init-deep.json`, returning `('missing'|'invalid'|'valid', doc)`."""
    snap_path = os.path.join(root, SNAPSHOT_REL)
    if not os.path.exists(snap_path):
        return "missing", None
    try:
        with open(snap_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, json.JSONDecodeError):
        return "invalid", None
    if not isinstance(doc, dict):
        return "invalid", None
    sha, fc, loc, ts, mode = doc.get("commitSha"), doc.get("fileCount"), doc.get("loc"), doc.get("timestamp"), doc.get("mode")
    valid_nums = all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v >= 0 for v in (fc, loc, ts))
    if not isinstance(sha, str) or not sha.strip() or not valid_nums or mode not in ("local", "committed"):
        return "invalid", None
    return "valid", {"commitSha": sha.strip(), "fileCount": int(fc), "loc": int(loc), "timestamp": float(ts), "mode": str(mode)}


def compute_drift(root: str, snapshot: InfoMap, now_ms: Optional[float] = None, budget_sec: float = 1.5) -> InfoMap:
    """Compute commit, touched-file, LOC-churn, and age drift since `snapshot.commitSha`."""
    base_sha = str(snapshot.get("commitSha") or "")
    cat_type = run_git(root, ["cat-file", "-t", base_sha])
    if not cat_type or cat_type.strip() != "commit":
        return {"kind": "stale", "stale": True}
    rev_out = run_git(root, ["rev-list", "--count", f"{base_sha}..HEAD"])
    commits_since = int(rev_out.strip()) if (rev_out and rev_out.strip().isdigit()) else 0
    names_out = run_git(root, ["diff", "--name-only", "-z", "--find-renames", base_sha, "HEAD", "--", ".", *GIT_EXCLUDES]) or ""
    touched_files = sum(1 for item in names_out.split("\0") if item)
    tracked_list = [p for p in (run_git(root, ["ls-files", "-z"]) or "").split("\0") if p]
    tracked_files = len(tracked_list)
    parts = (run_git(root, ["diff", "--numstat", "-z", "--find-renames", base_sha, "HEAD", "--", ".", *GIT_EXCLUDES]) or "").split("\0")
    churn_loc, idx = 0, 0
    while idx < len(parts):
        entry = parts[idx]
        idx += 1
        if not entry:
            continue
        cols = entry.split("\t")
        if len(cols) >= 3 and cols[2] == "":
            idx += 2
        if len(cols) >= 2 and cols[0].isdigit() and cols[1].isdigit():
            churn_loc += int(cols[0]) + int(cols[1])
    total_loc = 0
    if churn_loc > 0:
        deadline = time.monotonic() + max(0.05, budget_sec)
        for p in tracked_list:
            if os.path.splitext(p)[1].lower() not in SOURCE_EXTS:
                continue
            if time.monotonic() > deadline:
                break
            total_loc += _count_file_lines(os.path.join(root, p))
    cur_ms = float(now_ms) if now_ms is not None else time.time() * 1000.0
    days_since = max(0.0, (cur_ms - float(snapshot.get("timestamp") or 0.0)) / MS_PER_DAY)
    return {
        "kind": "valid", "commitsSince": commits_since, "touchedFiles": touched_files, "trackedFiles": tracked_files,
        "touchedRatio": touched_files / max(tracked_files, 1), "churnLoc": churn_loc, "totalLoc": total_loc,
        "churnLocRatio": (churn_loc / max(total_loc, 1)) if churn_loc > 0 else 0.0, "daysSince": days_since,
    }


def evaluate_trigger(
    root: str, head_sha: Optional[str], last_proposed_head: Optional[str], cooldown_until_ms: float, now_ms: Optional[float] = None
) -> Optional[TriggerResult]:
    """Evaluate OmO `init-deep` trigger rules (`coverage-gap`, `snapshot-invalid`, or drift)."""
    cur_ms = float(now_ms) if now_ms is not None else time.time() * 1000.0
    if cur_ms < cooldown_until_ms or (head_sha is not None and head_sha == last_proposed_head):
        return None
    kind, snap = load_snapshot(root)
    if kind == "missing":
        cov = scan_coverage(root)
        return {"trigger": "coverage-gap", "coverage": cov} if (cov and float(cov.get("missingRatio") or 0.0) >= COVERAGE_GAP_THRESHOLD) else None
    if kind == "invalid" or snap is None:
        return {"trigger": "snapshot-invalid", "drift": {"stale": True}}
    drift = compute_drift(root, snap, now_ms=cur_ms)
    if drift.get("kind") == "stale":
        return {"trigger": "snapshot-invalid", "drift": {"stale": True}}
    if int(drift.get("commitsSince") or 0) >= DRIFT_COMMITS and float(drift.get("touchedRatio") or 0.0) >= DRIFT_TOUCHED_RATIO:
        return {"trigger": "commit-and-touch", "drift": drift}
    if float(drift.get("churnLocRatio") or 0.0) >= DRIFT_LOC_CHURN:
        return {"trigger": "loc-churn", "drift": drift}
    if float(drift.get("daysSince") or 0.0) >= DRIFT_AGE_DAYS:
        return {"trigger": "snapshot-age", "drift": drift}
    return None


def write_snapshot(root: str, mode: Optional[str] = None) -> Optional[InfoMap]:
    """Write a complete `.omo/init-deep.json` snapshot for `root` (cross-platform)."""
    sha = git_head_sha(root)
    if not sha:
        return None
    tracked = [p for p in (run_git(root, ["ls-files", "-z"]) or "").split("\0") if p]
    loc = sum(_count_file_lines(os.path.join(root, p)) for p in tracked if os.path.splitext(p)[1].lower() in SOURCE_EXTS)
    eff_mode = mode if mode in ("local", "committed") else suggested_mode(root)
    doc: InfoMap = {"commitSha": sha, "fileCount": len(tracked), "loc": loc, "timestamp": int(time.time() * 1000), "mode": eff_mode}
    snap_path = os.path.join(root, SNAPSHOT_REL)
    os.makedirs(os.path.dirname(snap_path), exist_ok=True)
    tmp = f"{snap_path}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(doc, f)
        os.replace(tmp, snap_path)
    except OSError:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError as exc:
                sys.stderr.write(f"warning: failed to clean snapshot tmp {tmp}: {exc}\n")
        raise
    return doc
