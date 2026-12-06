#!/usr/bin/env python3
"""Strictly read-only `.omo/` state scanner and resume-context renderer."""
import collections
import hashlib
import json
import os
import re
import subprocess
import tempfile

UNCHECKED_RE = re.compile(r"^\s*[-*]\s*\[\s\]\s+", re.MULTILINE)
CHECKED_RE = re.compile(r"^\s*[-*]\s*\[[xX]\]\s+", re.MULTILINE)
BLOCKED_RE = re.compile(r"^\s*[-*]\s*\[~\]\s+", re.MULTILINE)

DONE_BOULDER = {"completed", "done", "paused", "cancelled", "canceled"}
STOPPED_LOOP = {"completed", "paused", "stopped"}


def hook_state_path(conv_id):
    base = os.path.join(tempfile.gettempdir(), "omo-native-state")
    os.makedirs(base, mode=0o700, exist_ok=True)
    key = hashlib.sha256((conv_id or "default").encode("utf-8")).hexdigest()[:24]
    return os.path.join(base, f"{key}.json")


def load_hook_state(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_hook_state(path, data):
    tmp = f"{path}.{os.getpid()}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(tmp, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def compute_bundle_digest(plugin_root):
    h = hashlib.sha256()
    targets = [
        os.path.join(plugin_root, "plugin.json"),
        os.path.join(plugin_root, "rules", "AGENTS.md"),
    ]
    skills_dir = os.path.join(plugin_root, "skills")
    if os.path.isdir(skills_dir):
        for name in sorted(os.listdir(skills_dir)):
            md = os.path.join(skills_dir, name, "SKILL.md")
            if os.path.isfile(md):
                targets.append(md)
    for path in targets:
        rel = os.path.relpath(path, plugin_root).replace("\\", "/")
        h.update(rel.encode("utf-8"))
        h.update(b"\x00")
        try:
            with open(path, "rb") as f:
                h.update(f.read())
        except OSError:
            pass
        h.update(b"\x00")
    return h.hexdigest()[:24]


def safe_name(value):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "default").strip())
    cleaned = cleaned.strip("._") or "default"
    return cleaned[:120]


def candidate_roots(payload):
    roots = []
    seen = set()
    candidates = []
    cwd = payload.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        candidates.append(cwd.strip())
    for wp in payload.get("workspacePaths") or []:
        if isinstance(wp, str) and wp.strip():
            candidates.append(wp.strip())
    for raw in candidates:
        norm = os.path.abspath(raw)
        if norm not in seen and os.path.isdir(norm):
            seen.add(norm)
            roots.append(norm)
    return roots


def git_tree_sha(cwd):
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD^{tree}"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=2,
        )
        if res.returncode == 0:
            return res.stdout.strip() or None
    except Exception:
        pass
    return None


def _read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else None
    except Exception:
        return None


def _tail_jsonl(path, limit=3, filter_fn=None):
    if not os.path.isfile(path):
        return []
    buf = collections.deque(maxlen=max(1, limit))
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


def _goal_criteria(goal):
    crit = goal.get("successCriteria")
    if isinstance(crit, list):
        return crit
    crit = goal.get("criteria")
    return crit if isinstance(crit, list) else []


def _parse_goal_loop_doc(root, session_name, doc, cur_sha):
    driver_status = str(doc.get("driverStatus") or "").strip().lower()
    if driver_status in STOPPED_LOOP:
        return None
    goals = [g for g in (doc.get("goals") or []) if isinstance(g, dict)]
    unfinished = [g for g in goals if g.get("status") in ("pending", "in_progress")]
    if not unfinished:
        return None

    counts = {"pending": 0, "in_progress": 0, "complete": 0, "failed": 0, "blocked": 0}
    stale_count = 0
    for g in goals:
        st = g.get("status") or "pending"
        counts[st] = counts.get(st, 0) + 1
        for c in _goal_criteria(g):
            if not isinstance(c, dict):
                continue
            c_sha = c.get("treeSha") or c.get("tree_sha")
            if c.get("status") == "pass" and cur_sha and c_sha and c_sha != cur_sha:
                stale_count += 1

    active = next((g for g in unfinished if g.get("status") == "in_progress"), unfinished[0])
    crit_summary = []
    for c in _goal_criteria(active)[:8]:
        if isinstance(c, dict):
            crit_summary.append(f"{c.get('id', '?')}:{c.get('status', 'pending')}")

    ledger_path = os.path.join(root, ".omo", "ulw-loop", session_name, "ledger.jsonl")
    recent_raw = _tail_jsonl(ledger_path, limit=3)
    recent = []
    for ev in recent_raw:
        recent.append(
            {
                "at": ev.get("at") or ev.get("timestamp"),
                "kind": ev.get("kind") or ev.get("event"),
                "goalId": ev.get("goalId") or ev.get("goal_id"),
                "status": ev.get("status") or ev.get("criterionStatus"),
            }
        )

    return {
        "root": root,
        "session": session_name,
        "revision": int(doc.get("revision") or 0),
        "whenToStop": doc.get("whenToStop") or "",
        "total": len(goals),
        "counts": counts,
        "activeGoalId": active.get("id") or "G001",
        "activeGoalTitle": str(active.get("title") or "")[:120],
        "criteriaSummary": crit_summary,
        "staleCount": stale_count,
        "recentLedger": recent,
    }


def _plan_counts(root, active_plan):
    if not isinstance(active_plan, str) or not active_plan.strip():
        return None
    plan_path = active_plan if os.path.isabs(active_plan) else os.path.join(root, active_plan)
    if not os.path.isfile(plan_path):
        return None
    try:
        with open(plan_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except OSError:
        return None
    return {
        "path": plan_path,
        "unchecked": len(UNCHECKED_RE.findall(content)),
        "checked": len(CHECKED_RE.findall(content)),
        "blocked": len(BLOCKED_RE.findall(content)),
    }


def _session_matches(entry, conv_id):
    sids = entry.get("session_ids") or []
    if not isinstance(sids, list):
        return False
    return f"agy:{conv_id}" in sids or conv_id in sids


def _boulder_works(boulder):
    works = boulder.get("works")
    if isinstance(works, dict) and works:
        active_id = boulder.get("active_work_id") or boulder.get("activeWorkId")
        out = []
        if active_id and isinstance(works.get(active_id), dict):
            out.append((active_id, works[active_id]))
        for wid, entry in works.items():
            if wid != active_id and isinstance(entry, dict):
                out.append((wid, entry))
        return out
    return [(boulder.get("work_id") or "default", boulder)]


def collect_resume_snapshot(roots, conv_id):
    safe_cid = safe_name(conv_id) if conv_id else ""
    own_goal_loop = None
    own_boulder = None
    workspace_notices = []

    for root in roots:
        cur_sha = git_tree_sha(root)

        # 1. Own Goal Loop + other workspace Goal Loops
        loop_base = os.path.join(root, ".omo", "ulw-loop")
        if os.path.isdir(loop_base):
            if safe_cid:
                own_gp = os.path.join(loop_base, safe_cid, "goals.json")
                if os.path.isfile(own_gp) and own_goal_loop is None:
                    doc = _read_json(own_gp)
                    if doc:
                        own_goal_loop = _parse_goal_loop_doc(root, safe_cid, doc, cur_sha)

            for name in sorted(os.listdir(loop_base)):
                if name == safe_cid:
                    continue
                gp = os.path.join(loop_base, name, "goals.json")
                if os.path.isfile(gp):
                    doc = _read_json(gp)
                    if doc:
                        parsed = _parse_goal_loop_doc(root, name, doc, cur_sha)
                        if parsed:
                            workspace_notices.append(
                                {
                                    "type": "ulw-loop",
                                    "session": name,
                                    "revision": parsed["revision"],
                                    "complete": parsed["counts"].get("complete", 0),
                                    "total": parsed["total"],
                                    "activeGoalId": parsed["activeGoalId"],
                                }
                            )

        # 2. Boulder (bound vs unbound active)
        bp = os.path.join(root, ".omo", "boulder.json")
        if os.path.isfile(bp):
            boulder = _read_json(bp)
            if boulder:
                exec_ledger = os.path.join(root, ".omo", "ulw-execute", "ledger.jsonl")
                for wid, entry in _boulder_works(boulder):
                    status = str(entry.get("status") or "").lower()
                    if status in DONE_BOULDER:
                        continue
                    active_plan = entry.get("active_plan") or entry.get("activePlan") or entry.get("plan_path")
                    counts = _plan_counts(root, active_plan)
                    if not counts or counts["unchecked"] <= 0:
                        continue
                    plan_name = entry.get("plan_name") or os.path.basename(counts["path"])
                    if safe_cid and _session_matches(entry, conv_id) and own_boulder is None:
                        recent_exec = _tail_jsonl(
                            exec_ledger,
                            limit=2,
                            filter_fn=lambda e, ap=active_plan: not ap or ap in str(e.get("plan") or ""),
                        )
                        own_boulder = {
                            "root": root,
                            "work_id": entry.get("work_id") or wid,
                            "plan_name": plan_name,
                            "active_plan": active_plan,
                            "counts": counts,
                            "recentLedger": [
                                {
                                    "event": e.get("event"),
                                    "task": e.get("task"),
                                    "timestamp": e.get("timestamp"),
                                }
                                for e in recent_exec
                            ],
                        }
                    else:
                        workspace_notices.append(
                            {
                                "type": "boulder",
                                "work_id": entry.get("work_id") or wid,
                                "plan_name": plan_name,
                                "unchecked": counts["unchecked"],
                            }
                        )

        # 3. Incomplete DAG runs
        runs_dir = os.path.join(root, ".omo", "dags", "runs")
        if os.path.isdir(runs_dir):
            for fname in sorted(os.listdir(runs_dir)):
                if not fname.endswith(".json"):
                    continue
                run_doc = _read_json(os.path.join(runs_dir, fname))
                if not run_doc:
                    continue
                nodes = run_doc.get("nodes") or {}
                if not isinstance(nodes, dict) or not nodes:
                    continue
                failed = sum(1 for n in nodes.values() if isinstance(n, dict) and n.get("status") == "failed")
                pending = sum(1 for n in nodes.values() if isinstance(n, dict) and n.get("status") not in ("completed", "failed"))
                if failed > 0 or pending > 0:
                    workspace_notices.append(
                        {
                            "type": "dag-run",
                            "key": run_doc.get("key") or os.path.splitext(fname)[0],
                            "total": len(nodes),
                            "failed": failed,
                            "incomplete": pending,
                        }
                    )

        # 4. Drafts awaiting approval
        drafts_dir = os.path.join(root, ".omo", "drafts")
        if os.path.isdir(drafts_dir):
            for fname in sorted(os.listdir(drafts_dir)):
                if not fname.endswith(".md"):
                    continue
                fpath = os.path.join(drafts_dir, fname)
                try:
                    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                        head = f.read(4096)
                    if "status: awaiting-approval" in head:
                        workspace_notices.append({"type": "draft", "file": fname})
                except OSError:
                    continue

    return {
        "own_goal_loop": own_goal_loop,
        "own_boulder": own_boulder,
        "workspace_notices": workspace_notices,
    }


def _format_own_state_lines(snapshot):
    lines = []
    gl = snapshot.get("own_goal_loop")
    if gl:
        c_done = gl["counts"].get("complete", 0)
        lines.append(
            f"- Goal Loop (`{gl['session']}`, rev {gl['revision']}, {c_done}/{gl['total']} complete): "
            f"active `{gl['activeGoalId']}` — {gl['activeGoalTitle']}"
        )
        if gl["criteriaSummary"]:
            lines.append(f"  - Criteria: {', '.join(gl['criteriaSummary'])}")
        if gl["whenToStop"]:
            lines.append(f"  - Stop condition: {gl['whenToStop'][:180]}")
        if gl["staleCount"] > 0:
            lines.append(
                f"  - WARNING: {gl['staleCount']} passed criterion/criteria have stale treeSha (re-verify before checkpoint)."
            )
        if gl["recentLedger"]:
            ev_txt = "; ".join(
                f"{e.get('kind')}({e.get('goalId') or '-'}:{e.get('status') or '-'})"
                for e in gl["recentLedger"]
            )
            lines.append(f"  - Recent ledger: {ev_txt}")

    ob = snapshot.get("own_boulder")
    if ob:
        cnt = ob["counts"]
        lines.append(
            f"- Bound Boulder (`{ob['work_id']}` -> `{ob['plan_name']}`): "
            f"{cnt['unchecked']} unchecked `- [ ]`, {cnt['checked']} checked, {cnt['blocked']} blocked"
        )
        if ob["recentLedger"]:
            ex_txt = "; ".join(
                f"{e.get('event')}(task={e.get('task') or '-'})" for e in ob["recentLedger"]
            )
            lines.append(f"  - Recent ulw-execute ledger: {ex_txt}")
    return lines


def render_session_start_message(snapshot, conv_id):
    own_lines = _format_own_state_lines(snapshot)
    notices = snapshot.get("workspace_notices") or []
    if not own_lines and not notices:
        return None

    parts = []
    if own_lines:
        parts.append(
            f"[omo-native auto-resume] Active durable state detected for session `{conv_id}`. "
            "Continue directly from this saved state without re-planning from scratch:\n"
            + "\n".join(own_lines)
        )

    if notices:
        n_lines = []
        for n in notices[:8]:
            t = n.get("type")
            if t == "boulder":
                n_lines.append(
                    f"- Unbound active Boulder `{n['work_id']}` (`{n['plan_name']}`): {n['unchecked']} unchecked task(s) "
                    f"(use `omo_ledger.py boulder-bind --work-id {n['work_id']} --session agy:{conv_id}` only if user asks to resume)."
                )
            elif t == "ulw-loop":
                n_lines.append(
                    f"- Existing `ulw-loop` session `{n['session']}` (rev {n['revision']}, {n['complete']}/{n['total']} complete, active `{n['activeGoalId']}` — inspect via `ulw_loop.py status --session {n['session']}`)."
                )
            elif t == "dag-run":
                n_lines.append(
                    f"- Incomplete DAG run `{n['key']}` (total {n['total']}, failed {n['failed']}, incomplete {n['incomplete']})."
                )
            elif t == "draft":
                n_lines.append(f"- Draft awaiting approval: `.omo/drafts/{n['file']}`.")
        if len(notices) > 8:
            n_lines.append(f"- ...and {len(notices) - 8} more item(s) under `.omo/`.")
        parts.append(
            "[omo-native workspace-state] Existing `.omo/` work detected in workspace "
            "(informational only — do NOT hijack or auto-resume unless the user explicitly asks):\n"
            + "\n".join(n_lines)
        )

    return "\n\n".join(parts)


def render_compaction_resume_message(snapshot, conv_id, reason):
    own_lines = _format_own_state_lines(snapshot)
    if not own_lines:
        return None
    return (
        f"[omo-native state-resume] ({reason}) Restoring durable state for session `{conv_id}`. "
        "Resume from this checkpoint without re-planning completed work:\n"
        + "\n".join(own_lines)
    )
