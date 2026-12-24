#!/usr/bin/env python3
"""Strictly read-only `.omo/` state scanner and unified hook-state storage."""
from __future__ import annotations

import collections
import hashlib
import json
import os
import re
import subprocess
import sys
from typing import Callable, Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import omo_workspace_scan as ws_scan  # noqa: E402
from omo_resume_render import (  # noqa: E402, F401
    plan_counts as _plan_counts,
    render_compaction_resume_message,
    render_session_start_message,
)

DONE_BOULDER: Final[frozenset[str]] = frozenset({"completed", "done", "paused", "cancelled", "canceled"})
STOPPED_LOOP: Final[frozenset[str]] = frozenset({"completed", "paused", "stopped"})

JsonDict = Dict[str, Union[str, int, bool, List[str], Dict[str, str]]]


def hook_state_path(conv_id: str) -> str:
    """Return unified per-conversation resume state path under `hook_state.SURFACE_BASE`."""
    return os.path.join(hook_state.conv_dir(conv_id), "resume_state.json")


def load_hook_state(path: str) -> JsonDict:
    """Load persisted hook state JSON, returning empty dict on missing or invalid data."""
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_hook_state(path: str, data: JsonDict) -> None:
    """Atomically write hook state JSON with `0o600` permissions."""
    hook_state.atomic_write_json(path, data)


def compute_bundle_digest(plugin_root: str) -> str:
    """Compute a 24-char digest over `plugin.json`, `AGENTS.md`, and installed `SKILL.md` files."""
    h = hashlib.sha256()
    targets = [os.path.join(plugin_root, "plugin.json"), os.path.join(plugin_root, "rules", "AGENTS.md")]
    skills_dir = os.path.join(plugin_root, "skills")
    if os.path.isdir(skills_dir):
        for name in sorted(os.listdir(skills_dir)):
            md = os.path.join(skills_dir, name, "SKILL.md")
            if os.path.isfile(md):
                targets.append(md)
    for path in targets:
        h.update(os.path.relpath(path, plugin_root).replace("\\", "/").encode("utf-8") + b"\x00")
        try:
            with open(path, "rb") as f:
                h.update(f.read())
        except OSError as exc:
            sys.stderr.write(f"omo_state_resume digest warning: {exc}\n")
        h.update(b"\x00")
    return h.hexdigest()[:24]


def safe_name(value: str) -> str:
    """Sanitize conversation/session identifier for filesystem safety."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "default").strip()).strip("._") or "default"
    return cleaned[:120]


def candidate_roots(payload: Dict[str, Union[str, List[str]]]) -> List[str]:
    """Collect normalized existing workspace directories, enclosing `.omo/` roots, and git worktree roots."""
    raw_list: List[str] = []
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        raw_list.append(cwd.strip())
    for wp in payload.get("workspacePaths") or []:
        if isinstance(wp, str) and wp.strip():
            raw_list.append(wp.strip())
    return ws_scan.discover_omo_roots(raw_list)


def git_tree_sha(cwd: str) -> Optional[str]:
    """Return short tree SHA of `HEAD^{tree}`, or `None` outside git repos."""
    try:
        res = subprocess.run(["git", "rev-parse", "--short", "HEAD^{tree}"], cwd=cwd, capture_output=True, text=True, timeout=2)
        if res.returncode == 0:
            return res.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None
    return None


def _read_json(path: str) -> Optional[JsonDict]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _tail_jsonl(path: str, limit: int = 3, filter_fn: Optional[Callable[[JsonDict], bool]] = None) -> List[JsonDict]:
    if not os.path.isfile(path):
        return []
    buf: collections.deque[JsonDict] = collections.deque(maxlen=max(1, limit))
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if not s:
                    continue
                try:
                    obj = json.loads(s)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict) and (filter_fn is None or filter_fn(obj)):
                    buf.append(obj)
    except OSError:
        return []
    return list(buf)


def _goal_criteria(goal: JsonDict) -> List[JsonDict]:
    crit = goal.get("successCriteria")
    raw = crit if isinstance(crit, list) else goal.get("criteria")
    return [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []


def _parse_goal_loop_doc(
    root: str, session_name: str, doc: JsonDict, cur_sha: Union[Optional[str], Callable[[], Optional[str]]]
) -> Optional[JsonDict]:
    if str(doc.get("driverStatus") or "").strip().lower() in STOPPED_LOOP:
        return None
    agg = doc.get("aggregateCompletion")
    if isinstance(agg, dict) and str(agg.get("status") or "").strip().lower() == "complete":
        return None
    goals = [g for g in (doc.get("goals") or []) if isinstance(g, dict)]
    unfinished = [
        g for g in goals
        if g.get("status") in ("pending", "in_progress")
        and str(g.get("steeringStatus") or "").strip().lower() not in ("superseded", "blocked")
    ]
    if not unfinished:
        return None
    counts: Dict[str, int] = {"pending": 0, "in_progress": 0, "complete": 0, "failed": 0, "blocked": 0}
    stale = 0
    resolved_sha: Optional[str] = None
    sha_loaded = not callable(cur_sha)
    if sha_loaded and isinstance(cur_sha, str):
        resolved_sha = cur_sha
    for g in goals:
        st = str(g.get("status") or "pending")
        counts[st] = counts.get(st, 0) + 1
        for c in _goal_criteria(g):
            c_sha = c.get("treeSha") or c.get("tree_sha")
            if c.get("status") == "pass" and c_sha:
                if not sha_loaded and callable(cur_sha):
                    resolved_sha = cur_sha()
                    sha_loaded = True
                if resolved_sha and c_sha != resolved_sha:
                    stale += 1
    active = next((g for g in unfinished if g.get("status") == "in_progress"), unfinished[0])
    crit_summary = [f"{c.get('id', '?')}:{c.get('status', 'pending')}" for c in _goal_criteria(active)[:8]]
    ledger = os.path.join(root, ".omo", "ulw-loop", session_name, "ledger.jsonl")
    recent = [{"at": e.get("at") or e.get("timestamp"), "kind": e.get("kind") or e.get("event"), "goalId": e.get("goalId") or e.get("goal_id"), "status": e.get("status") or e.get("criterionStatus")} for e in _tail_jsonl(ledger, limit=3)]
    return {"root": root, "session": session_name, "revision": int(doc.get("revision") or 0), "whenToStop": doc.get("whenToStop") or "", "total": len(goals), "counts": counts, "activeGoalId": active.get("id") or "G001", "activeGoalTitle": str(active.get("title") or "")[:120], "criteriaSummary": crit_summary, "staleCount": stale, "recentLedger": recent}


def _boulder_works(boulder: JsonDict) -> List[Tuple[str, JsonDict]]:
    works = boulder.get("works")
    if isinstance(works, dict) and works:
        active_id = boulder.get("active_work_id") or boulder.get("activeWorkId")
        out: List[Tuple[str, JsonDict]] = []
        if active_id and isinstance(works.get(active_id), dict):
            out.append((str(active_id), works[active_id]))
        for wid, entry in works.items():
            if wid != active_id and isinstance(entry, dict):
                out.append((str(wid), entry))
        return out
    return [(str(boulder.get("work_id") or "default"), boulder)]


def _scan_root_extras(root: str, notices: List[JsonDict], tracked_plans: set) -> None:
    runs_dir = os.path.join(root, ".omo", "dags", "runs")
    if os.path.isdir(runs_dir):
        for fname in sorted(os.listdir(runs_dir)):
            if not fname.endswith(".json"):
                continue
            run_doc = _read_json(os.path.join(runs_dir, fname))
            nodes = run_doc.get("nodes") if run_doc else None
            if not isinstance(nodes, dict) or not nodes:
                continue
            failed = sum(1 for n in nodes.values() if isinstance(n, dict) and n.get("status") == "failed")
            pending = sum(1 for n in nodes.values() if isinstance(n, dict) and n.get("status") not in ("completed", "failed"))
            if failed > 0 or pending > 0:
                notices.append({"type": "dag-run", "key": run_doc.get("key") or os.path.splitext(fname)[0], "total": len(nodes), "failed": failed, "incomplete": pending})
    drafts_dir = os.path.join(root, ".omo", "drafts")
    if os.path.isdir(drafts_dir):
        for fname in sorted(n for n in os.listdir(drafts_dir) if n.endswith(".md")):
            try:
                with open(os.path.join(drafts_dir, fname), "r", encoding="utf-8", errors="ignore") as f:
                    if "status: awaiting-approval" in f.read(4096):
                        notices.append({"type": "draft", "file": fname})
            except OSError:
                continue
    plans_dir = os.path.join(root, ".omo", "plans")
    if os.path.isdir(plans_dir):
        for fname in sorted(n for n in os.listdir(plans_dir) if n.endswith(".md")):
            fpath = os.path.join(plans_dir, fname)
            if os.path.realpath(fpath) in tracked_plans:
                continue
            _, unchk, tot = ws_scan.count_plan_checkboxes(fpath)
            if unchk > 0:
                notices.append({"type": "plan", "file": fname, "unchecked": unchk, "total": tot})
    np_dir = os.path.join(root, ".omo", "notepads")
    if os.path.isdir(np_dir):
        np_files = [os.path.relpath(os.path.join(r, f), np_dir).replace("\\", "/") for r, _, fs in sorted(os.walk(np_dir)) for f in sorted(fs) if f.endswith(".md")]
        if np_files:
            notices.append({"type": "notepads", "count": len(np_files), "sample": ", ".join(np_files[:3])})


def collect_resume_snapshot(roots: List[str], conv_id: str) -> JsonDict:
    """Scan `.omo/` directories across `roots` without mutating any workspace state."""
    safe_cid = safe_name(conv_id) if conv_id else ""
    own_gl: Optional[JsonDict] = None
    own_b: Optional[JsonDict] = None
    notices: List[JsonDict] = []
    for root in roots:
        loop_base = os.path.join(root, ".omo", "ulw-loop")
        if os.path.isdir(loop_base):
            sha_box: List[Optional[str]] = []

            def _lazy_sha(r: str = root, box: List[Optional[str]] = sha_box) -> Optional[str]:
                if not box:
                    box.append(git_tree_sha(r))
                return box[0]

            for name in sorted(os.listdir(loop_base)):
                doc = _read_json(os.path.join(loop_base, name, "goals.json"))
                parsed = _parse_goal_loop_doc(root, name, doc, _lazy_sha) if doc else None
                if not parsed:
                    continue
                if name == safe_cid and own_gl is None:
                    own_gl = parsed
                elif name != safe_cid:
                    notices.append({"type": "ulw-loop", "session": name, "revision": parsed["revision"], "complete": parsed["counts"].get("complete", 0), "total": parsed["total"], "activeGoalId": parsed["activeGoalId"]})
        bp = os.path.join(root, ".omo", "boulder.json")
        boulder = _read_json(bp) if os.path.isfile(bp) else None
        tracked_plans: set = set()
        if boulder:
            ex_ledger = os.path.join(root, ".omo", "ulw-execute", "ledger.jsonl")
            for wid, entry in _boulder_works(boulder):
                b_status = str(entry.get("status") or "").lower()
                if b_status in DONE_BOULDER:
                    continue
                ap = entry.get("active_plan") or entry.get("activePlan") or entry.get("plan_path")
                wt = entry.get("worktree_path") or entry.get("worktreePath")
                counts = _plan_counts(root, ap, wt if isinstance(wt, str) else None)
                if not counts or (int(counts["unchecked"]) <= 0 and not (b_status == "active" and int(counts.get("total") or 0) > 0)):
                    continue
                tracked_plans.add(os.path.realpath(str(counts["path"])))
                pname = entry.get("plan_name") or os.path.basename(str(counts["path"]))
                sids = entry.get("session_ids") or []
                matched = isinstance(sids, list) and (f"agy:{conv_id}" in sids or conv_id in sids)
                if safe_cid and matched and own_b is None:
                    rx = _tail_jsonl(ex_ledger, limit=2, filter_fn=lambda e, p=str(ap or ""): not p or p in str(e.get("plan") or ""))
                    own_b = {"root": root, "work_id": entry.get("work_id") or wid, "plan_name": pname, "active_plan": ap, "counts": counts, "recentLedger": [{"event": e.get("event"), "task": e.get("task"), "timestamp": e.get("timestamp")} for e in rx]}
                else:
                    notices.append({"type": "boulder", "work_id": entry.get("work_id") or wid, "plan_name": pname, "unchecked": counts["unchecked"]})
        _scan_root_extras(root, notices, tracked_plans)
    return {"own_goal_loop": own_gl, "own_boulder": own_b, "workspace_notices": notices}
