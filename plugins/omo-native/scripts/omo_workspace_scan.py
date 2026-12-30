#!/usr/bin/env python3
"""`.gitignore`-immune `.omo/` workspace, worktree, and ledger discovery helpers."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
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
        if not isinstance(nodes, dict) or not nodes or str(doc.get("status") or "").strip().lower() in ("superseded", "cancelled", "canceled"):
            continue
        vals = [n for n in nodes.values() if isinstance(n, dict)]
        out.append({
            "key": str(doc.get("key") or os.path.splitext(fname)[0]),
            "path": fpath,
            "total": len(vals),
            "running": sum(1 for n in vals if n.get("status") == "running"),
            "completed": sum(1 for n in vals if n.get("status") == "completed"),
            "failed": sum(1 for n in vals if n.get("status") == "failed"),
            "pending": sum(1 for n in vals if n.get("status") not in ("completed", "failed", "running", "skipped")),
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


def _read_head(path: str, limit: int = 16384) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read(limit)
    except OSError:
        return ""


def scan_omo_workspace(cwd: Optional[str] = None) -> ScanResult:
    """Scan `<root>/.omo/` directly (unaffected by `.gitignore`) and summarize all artifacts."""
    root = resolve_omo_root(cwd)
    omo_dir = os.path.join(root, ".omo")
    bp = os.path.join(omo_dir, "boulder.json")
    bdoc = _read_json(bp) if os.path.isfile(bp) else None
    works_n = len(bdoc["works"]) if (bdoc and isinstance(bdoc.get("works"), dict) and bdoc["works"]) else (1 if bdoc else 0)

    pdir, ddir, ndir = os.path.join(omo_dir, "plans"), os.path.join(omo_dir, "drafts"), os.path.join(omo_dir, "notepads")
    plans = [
        {"file": fn, "path": os.path.join(pdir, fn), "checked": c, "unchecked": u, "total": t}
        for fn in (sorted(n for n in os.listdir(pdir) if n.endswith(".md")) if os.path.isdir(pdir) else [])
        for c, u, t in (count_plan_checkboxes(os.path.join(pdir, fn)),)
    ]
    drafts = [
        {"file": fn, "awaitingApproval": "status: awaiting-approval" in _read_head(os.path.join(ddir, fn), 4096)}
        for fn in (sorted(n for n in os.listdir(ddir) if n.endswith(".md")) if os.path.isdir(ddir) else [])
    ]
    notepads = [
        os.path.relpath(os.path.join(rdir, f), omo_dir).replace("\\", "/")
        for rdir, _, files in (sorted(os.walk(ndir)) if os.path.isdir(ndir) else ())
        for f in sorted(files) if f.endswith(".md")
    ]
    ev_dir = os.path.join(omo_dir, "evidence")
    ex_raw = _read_head(os.path.join(omo_dir, "ulw-execute", "ledger.jsonl"), 1048576)
    return {
        "root": root, "omoDir": omo_dir, "exists": os.path.isdir(omo_dir), "gitignored": is_omo_gitignored(root),
        "boulder": {"exists": bool(bdoc), "path": bp, "works_count": works_n},
        "plans": plans, "ulwLoops": _scan_loops(omo_dir), "dags": _scan_dags(omo_dir),
        "drafts": drafts, "notepads": notepads,
        "evidenceCount": sum(len(fs) for _, _, fs in os.walk(ev_dir)) if os.path.isdir(ev_dir) else 0,
        "executeLedgerEntries": sum(1 for ln in ex_raw.splitlines() if ln.strip()),
    }


def parse_workflow_phases(args: Dict[str, str]) -> Tuple[List[str], List[Dict[str, Union[str, List[str]]]]]:
    """Parse and redact `phase(...)` and `role=...` metadata from `run_workflow` args."""
    ofoc, sp = __import__("orchestration_focus"), (args.get("ScriptPath") or "").strip()
    src = str(args.get("Script") or "") or _read_head(sp, 16384)
    matches = list(re.finditer(r"""\bphase\(\s*['"]([^'"]+)['"]""", src))
    phases = [ofoc._redact_text(m.group(1), limit=28, fallback="phase") for m in matches[:6]]
    phase_meta: List[Dict[str, Union[str, List[str]]]] = []
    for idx, m in enumerate(matches[:6]):
        seg = src[m.end() : matches[idx + 1].start() if idx + 1 < len(matches) else len(src)]
        mode = "parallel" if "parallel(" in seg else ("pipeline" if "pipeline(" in seg else "single")
        roles = [ofoc._redact_text(r, limit=24, fallback="role") for r in re.findall(r"""\brole\s*=\s*['"]([^'"]+)['"]""", seg)[:4] if r.strip()]
        phase_meta.append({"name": phases[idx], "mode": mode, "roles": roles})
    return phases, phase_meta


def track_workflow_start_from_args(surface_base: str, conv_id: str, args: Dict[str, str]) -> None:
    """Parse `run_workflow` PreToolUse args and record redacted active workflow phases cleanly."""
    phases, phase_meta = parse_workflow_phases(args)
    update_workflow_state(surface_base, conv_id, __import__("orchestration_focus").safe_workflow_desc(args), phases=phases, status="running", phase_meta=phase_meta)


def update_workflow_state(
    surface_base: str, conv_id: str, name: str, phases: Optional[List[str]] = None, status: str = "running",
    phase_meta: Optional[List[Dict[str, Union[str, List[str]]]]] = None, started_at: Optional[float] = None,
) -> None:
    """Record or clear an active native `run_workflow` run in `_active_workflows.json` under a shared registry lock."""
    if not conv_id: return
    path, orch = os.path.join(surface_base, "_active_workflows.json"), __import__("dag_orchestration")
    lock_p = path + ".lock"
    if not orch.acquire_lock_dir(lock_p): return
    try:
        r_st, r_doc = orch.read_prev_mirror_checked(path)
        if r_st not in ("ok", "absent"): return
        now, doc = time.time(), (r_doc if isinstance(r_doc, dict) else {})
        if r_st == "ok" and not isinstance(doc.get("workflows"), dict): return
        raw_wfs = doc.get("workflows") if r_st == "ok" else {}
        wfs: Dict[str, Dict[str, Union[str, float, List[str], List[Dict[str, Union[str, List[str]]]]]]] = {}
        for k, v in raw_wfs.items():
            if not isinstance(v, dict): return
            raw_ts = v.get("ts")
            if not isinstance(raw_ts, (int, float)) or isinstance(raw_ts, bool): return
            try: ts_val = float(raw_ts)
            except (TypeError, ValueError, OverflowError): return
            if not __import__("math").isfinite(ts_val): return
            if (now - ts_val) < 1800: wfs[k] = v
        if status in ("completed", "failed", "removed"): wfs.pop(conv_id, None)
        else:
            prev_e = wfs.get(conv_id) if isinstance(wfs.get(conv_id), dict) else {}
            eff_phases = [str(p)[:28] for p in phases[:6]] if phases is not None else list(prev_e.get("phases") or [])[:6]
            eff_meta = phase_meta[:6] if phase_meta is not None else prev_e.get("phase_meta")
            eff_started = float(started_at) if isinstance(started_at, (int, float)) else (prev_e.get("started_at") if (phases is None and phase_meta is None and prev_e.get("started_at")) else now)
            entry: Dict[str, Union[str, float, List[str], List[Dict[str, Union[str, List[str]]]]]] = {"conv_id": conv_id, "name": (name or "workflow")[:48], "phases": eff_phases, "status": "running", "started_at": eff_started, "ts": now}
            if eff_meta: entry["phase_meta"] = eff_meta
            wfs[conv_id] = entry
        try: __import__("hook_state").atomic_write_text(path, json.dumps({"workflows": wfs}, ensure_ascii=False))
        except OSError as exc: sys.stderr.write(f"omo_workspace_scan workflow state skipped: {exc}\n")
    finally: orch.release_lock_dir(lock_p)
