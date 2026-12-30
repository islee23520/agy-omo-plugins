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
import time
from typing import Callable, Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import omo_workspace_scan as ws_scan  # noqa: E402
import transcript_scan  # noqa: E402
from omo_resume_render import (  # noqa: E402, F401
    plan_counts as _plan_counts,
    render_compaction_resume_message,
    render_session_start_message,
)

DONE_BOULDER: Final[frozenset[str]] = frozenset({"completed", "done", "paused", "cancelled", "canceled"})
STOPPED_LOOP: Final[frozenset[str]] = frozenset({"completed", "paused", "stopped"})
BUNDLE_DIGEST_TTL_SEC: Final[float] = 5.0
TAIL_JSONL_BYTES: Final[int] = 65536
MAX_DAG_SCAN_BYTES: Final[int] = 2 * 1024 * 1024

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


def _stat_tok(path: str) -> str:
    try:
        st = os.stat(path)
        return f"{st.st_mtime_ns}:{st.st_size}:{st.st_ino}"
    except OSError:
        return "0"


def _bundle_stat_sig(plugin_root: str) -> str:
    return "|".join(_stat_tok(os.path.join(plugin_root, rel)) for rel in ("plugin.json", os.path.join("rules", "AGENTS.md"), "skills"))


def compute_bundle_digest(plugin_root: str, *, force: bool = False) -> str:
    """Compute a 24-char digest over `plugin.json`, `AGENTS.md`, and installed `SKILL.md` files (TTL+stat cached)."""
    real_root, sig, now = os.path.realpath(plugin_root), _bundle_stat_sig(plugin_root), time.time()
    cache_path = os.path.join(hook_state.SURFACE_BASE, f"_bundle_digest_{hashlib.sha256(real_root.encode('utf-8', errors='replace')).hexdigest()[:12]}.json")
    if not force:
        cached = _read_json(cache_path)
        ts = cached.get("ts") if cached else None
        if cached and cached.get("sig") == sig and isinstance(cached.get("digest"), str) and isinstance(ts, (int, float)) and 0.0 <= (now - float(ts)) < BUNDLE_DIGEST_TTL_SEC:
            return str(cached["digest"])
    h = hashlib.sha256()
    skills_dir = os.path.join(plugin_root, "skills")
    targets = [os.path.join(plugin_root, "plugin.json"), os.path.join(plugin_root, "rules", "AGENTS.md")]
    if os.path.isdir(skills_dir):
        targets.extend(md for name in sorted(os.listdir(skills_dir)) for md in (os.path.join(skills_dir, name, "SKILL.md"),) if os.path.isfile(md))
    for path in targets:
        h.update(os.path.relpath(path, plugin_root).replace("\\", "/").encode("utf-8") + b"\x00")
        try:
            with open(path, "rb") as f:
                h.update(f.read())
        except OSError as exc:
            sys.stderr.write(f"omo_state_resume digest warning: {exc}\n")
        h.update(b"\x00")
    digest = h.hexdigest()[:24]
    try: hook_state.atomic_write_json(cache_path, {"ts": now, "sig": sig, "digest": digest})
    except OSError: return digest
    return digest


def safe_name(value: str) -> str:
    """Sanitize conversation/session identifier for filesystem safety."""
    return (re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "default").strip()).strip("._") or "default")[:120]


def candidate_roots(payload: Dict[str, Union[str, List[str]]]) -> List[str]:
    """Collect normalized existing workspace directories, enclosing `.omo/` roots, and git worktree roots."""
    cwd = payload.get("cwd")
    raw_list = ([cwd.strip()] if isinstance(cwd, str) and cwd.strip() else []) + [wp.strip() for wp in (payload.get("workspacePaths") or []) if isinstance(wp, str) and wp.strip()]
    return ws_scan.discover_omo_roots(raw_list)


def git_tree_sha(cwd: str) -> Optional[str]:
    """Return short tree SHA of `HEAD^{tree}`, or `None` outside git repos."""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        res = subprocess.run(["git", "rev-parse", "--short", "HEAD^{tree}"], cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=(1.0 if os.name == "nt" else 2.0), creationflags=flags)
        return res.stdout.strip() or None if res.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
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
    lim, out = max(1, limit), []
    for win in ((TAIL_JSONL_BYTES, 262144) if filter_fn is not None else (TAIL_JSONL_BYTES,)):
        try:
            offset, raw_lines = transcript_scan.read_aligned_tail_lines(path, win)
        except OSError:
            return []
        buf: collections.deque[JsonDict] = collections.deque(maxlen=lim)
        for raw in raw_lines:
            s = raw.strip()
            if not s.startswith(b"{"):
                continue
            try: obj = json.loads(s.decode("utf-8", errors="ignore"))
            except json.JSONDecodeError: continue
            if isinstance(obj, dict) and (filter_fn is None or filter_fn(obj)):
                buf.append(obj)
        out = list(buf)
        if len(out) >= lim or offset == 0:
            break
    return out


def _goal_criteria(goal: JsonDict) -> List[JsonDict]:
    crit = goal.get("successCriteria")
    raw = crit if isinstance(crit, list) else goal.get("criteria")
    return [c for c in raw if isinstance(c, dict)] if isinstance(raw, list) else []


def _parse_goal_loop_doc(
    root: str, session_name: str, doc: JsonDict, cur_sha: Union[Optional[str], Callable[[], Optional[str]]]
) -> Optional[JsonDict]:
    agg = doc.get("aggregateCompletion")
    if str(doc.get("driverStatus") or "").strip().lower() in STOPPED_LOOP or (isinstance(agg, dict) and str(agg.get("status") or "").strip().lower() == "complete"):
        return None
    goals = [g for g in (doc.get("goals") or []) if isinstance(g, dict)]
    unfinished = [g for g in goals if g.get("status") in ("pending", "in_progress") and str(g.get("steeringStatus") or "").strip().lower() not in ("superseded", "blocked")]
    if not unfinished:
        return None
    counts: Dict[str, int] = {"pending": 0, "in_progress": 0, "complete": 0, "failed": 0, "blocked": 0}
    stale, sha_loaded = 0, not callable(cur_sha)
    resolved_sha: Optional[str] = cur_sha if (sha_loaded and isinstance(cur_sha, str)) else None
    for g in goals:
        st = str(g.get("status") or "pending")
        counts[st] = counts.get(st, 0) + 1
        for c in _goal_criteria(g):
            c_sha = c.get("treeSha") or c.get("tree_sha")
            if c.get("status") == "pass" and c_sha:
                if not sha_loaded and callable(cur_sha):
                    resolved_sha, sha_loaded = cur_sha(), True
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
        aid = boulder.get("active_work_id") or boulder.get("activeWorkId")
        head = [(str(aid), works[aid])] if aid and isinstance(works.get(aid), dict) else []
        return head + [(str(w), e) for w, e in works.items() if w != aid and isinstance(e, dict)]
    return [(str(boulder.get("work_id") or "default"), boulder)]


def _scan_root_extras(root: str, notices: List[JsonDict], tracked_plans: set) -> None:
    runs_dir = os.path.join(root, ".omo", "dags", "runs")
    if os.path.isdir(runs_dir):
        for fname in sorted(n for n in os.listdir(runs_dir) if n.endswith(".json"))[:100]:
            fpath = os.path.join(runs_dir, fname)
            try:
                if os.path.getsize(fpath) > MAX_DAG_SCAN_BYTES: continue
            except OSError: continue
            run_doc = _read_json(fpath)
            nodes = run_doc.get("nodes") if run_doc else None
            if not isinstance(nodes, dict) or not nodes or str(run_doc.get("status") or "").strip().lower() in ("superseded", "cancelled", "canceled", "completed"):
                continue
            failed = sum(1 for n in nodes.values() if isinstance(n, dict) and n.get("status") == "failed")
            pending = sum(1 for n in nodes.values() if isinstance(n, dict) and n.get("status") not in ("completed", "failed", "skipped"))
            if failed > 0 or pending > 0:
                notices.append({"type": "dag-run", "key": run_doc.get("key") or os.path.splitext(fname)[0], "total": len(nodes), "failed": failed, "incomplete": pending})
    drafts_dir = os.path.join(root, ".omo", "drafts")
    if os.path.isdir(drafts_dir):
        for fname in sorted(n for n in os.listdir(drafts_dir) if n.endswith(".md")):
            try:
                with open(os.path.join(drafts_dir, fname), "r", encoding="utf-8", errors="ignore") as f:
                    if "status: awaiting-approval" in f.read(4096):
                        notices.append({"type": "draft", "file": fname})
            except OSError: continue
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
    own_cp: Optional[JsonDict] = None
    if safe_cid:
        for root in roots:
            cp_p = os.path.join(root, ".omo", "checkpoints", f"{safe_cid}.json")
            cp_doc = _read_json(cp_p) if os.path.isfile(cp_p) else None
            if cp_doc and str(cp_doc.get("conv_id") or "") in ("", conv_id) and str(cp_doc.get("focus") or "").strip():
                ts = float(cp_doc.get("ts") or 0.0) if isinstance(cp_doc.get("ts"), (int, float)) else 0.0
                if ts <= 0.0 or (time.time() - ts) <= (86_400.0 * 7.0):
                    own_cp = cp_doc
                    break
    return {"own_goal_loop": own_gl, "own_boulder": own_b, "own_checkpoint": own_cp, "workspace_notices": notices}
