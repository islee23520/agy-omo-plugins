#!/usr/bin/env python3
"""OmO-compatible Goal Loop state machine for Antigravity (`omo-native`).

Reads and writes `.omo/ulw-loop/<session>/` in OmO's exact directory layout
(`brief.md`, `goals.json`, `ledger.jsonl`, `revisions/<rev:08d>.json`) while
remaining backward-compatible with existing OmO `goals.json` sessions.
"""
import argparse
import collections
import datetime
import json
import os
import re
import subprocess
import sys


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_name(value):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "default").strip())
    cleaned = cleaned.strip("._") or "default"
    return cleaned[:120]


def _atomic_write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _atomic_write_json(path, data):
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _append_ledger(ledger_path, record):
    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
    with open(ledger_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def git_tree_sha(cwd):
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD^{tree}"],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=3,
        )
        if res.returncode == 0:
            sha = res.stdout.strip()
            return sha or None
    except Exception:
        pass
    return None


def _base_dir(cwd):
    return os.path.join(os.path.abspath(cwd or os.getcwd()), ".omo", "ulw-loop")


def _session_dir(cwd, session):
    return os.path.join(_base_dir(cwd), _safe_name(session))


def _session_paths(cwd, session):
    sdir = _session_dir(cwd, session)
    return (
        sdir,
        os.path.join(sdir, "brief.md"),
        os.path.join(sdir, "goals.json"),
        os.path.join(sdir, "ledger.jsonl"),
        os.path.join(sdir, "revisions"),
    )


def _infer_driver_status(doc):
    explicit = doc.get("driverStatus")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()
    goals = doc.get("goals") or []
    if goals and all(isinstance(g, dict) and g.get("status") == "complete" for g in goals):
        return "completed"
    return "active"


def _goal_criteria(goal):
    crit = goal.get("successCriteria")
    if isinstance(crit, list):
        return crit
    crit = goal.get("criteria")
    return crit if isinstance(crit, list) else []


def _find_goal(doc, goal_id):
    for g in doc.get("goals") or []:
        if isinstance(g, dict) and g.get("id") == goal_id:
            return g
    return None


def _next_goal_id(doc):
    existing = {g.get("id") for g in (doc.get("goals") or []) if isinstance(g, dict)}
    idx = len(existing) + 1
    while f"G{idx:03d}" in existing:
        idx += 1
    return f"G{idx:03d}"


def _normalize_criteria(raw_criteria, goal_title):
    if not raw_criteria:
        return [
            {
                "id": "C001",
                "scenario": f"Real-surface verification for: {goal_title[:120]}",
                "userModel": "happy",
                "expectedEvidence": "Observed command/tool output and existing artifact path",
                "essential": True,
                "capturedEvidence": None,
                "status": "pending",
                "capturedAt": None,
                "artifacts": [],
                "treeSha": None,
            }
        ]
    norm = []
    for idx, c in enumerate(raw_criteria, 1):
        if not isinstance(c, dict):
            continue
        norm.append(
            {
                "id": str(c.get("id") or f"C{idx:03d}"),
                "scenario": str(c.get("scenario") or f"Criterion {idx}"),
                "userModel": str(c.get("userModel") or c.get("user_model") or "happy"),
                "expectedEvidence": str(
                    c.get("expectedEvidence") or c.get("expected_evidence") or "Observed artifact/output"
                ),
                "essential": bool(c.get("essential", True)),
                "capturedEvidence": None,
                "status": "pending",
                "capturedAt": None,
                "artifacts": [],
                "treeSha": None,
            }
        )
    return norm or _normalize_criteria(None, goal_title)


def _envelope(ok, operation, result=None, next_actions=None, code=None, message=None):
    out = {"ok": ok, "operation": operation}
    if ok:
        out["result"] = result if result is not None else {}
        out["next_actions"] = next_actions or []
    else:
        out["error"] = {"code": code or "ULW_LOOP_ERROR", "message": message or "Unknown error"}
        out["next_actions"] = next_actions or []
    return out


def _commit_mutation(doc, gp, lp, rev_dir, ledger_events):
    rev = int(doc.get("revision") or 0) + 1
    now = _utc_now()
    doc["revision"] = rev
    doc["updatedAt"] = now
    _atomic_write_json(gp, doc)
    _atomic_write_json(os.path.join(rev_dir, f"{rev:08d}.json"), doc)
    for idx, ev in enumerate(ledger_events):
        rec = dict(ev)
        rec.setdefault("at", now)
        rec["revision"] = rev
        rec["id"] = f"{rev}-{idx}"
        _append_ledger(lp, rec)


def _goal_counts(doc):
    counts = {"pending": 0, "in_progress": 0, "complete": 0, "failed": 0, "blocked": 0}
    for g in doc.get("goals") or []:
        if not isinstance(g, dict):
            continue
        st = g.get("status") or "pending"
        counts[st] = counts.get(st, 0) + 1
    return counts


def _active_goal_id(doc):
    goals = doc.get("goals") or []
    for g in goals:
        if isinstance(g, dict) and g.get("status") == "in_progress":
            return g.get("id")
    for g in goals:
        if isinstance(g, dict) and g.get("status") == "pending":
            return g.get("id")
    return None


def cmd_create_goals(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    session = str(args.session)
    safe_sid = _safe_name(session)
    _, bp, gp, lp, rev_dir = _session_paths(cwd, session)

    if os.path.isfile(gp) and not args.force:
        existing = _read_json(gp)
        if _infer_driver_status(existing) == "completed":
            return _envelope(
                False,
                "create-goals",
                code="ULW_LOOP_PLAN_EXISTS_COMPLETE",
                message=f"Session '{session}' is already completed. Use a new --session or pass --force.",
                next_actions=["Use a fresh conversation/session id or pass --force to overwrite."],
            ), 1

    now = _utc_now()
    raw_goals = json.loads(args.goals_json) if args.goals_json else None
    goals = []
    if raw_goals is not None:
        if not isinstance(raw_goals, list):
            return _envelope(False, "create-goals", code="ULW_LOOP_INVALID_INPUT", message="--goals-json must be a JSON array"), 1
        for idx, rg in enumerate(raw_goals, 1):
            if not isinstance(rg, dict):
                continue
            gid = str(rg.get("id") or f"G{idx:03d}")
            title = str(rg.get("title") or f"Goal {idx}")
            goals.append(
                {
                    "id": gid,
                    "title": title,
                    "objective": str(rg.get("objective") or args.brief),
                    "status": "in_progress" if idx == 1 else "pending",
                    "successCriteria": _normalize_criteria(rg.get("successCriteria") or rg.get("criteria"), title),
                    "attempt": 0,
                    "createdAt": now,
                    "updatedAt": now,
                    "startedAt": now if idx == 1 else None,
                    "completedAt": None,
                    "evidence": None,
                }
            )
    if not goals:
        title = args.brief[:100]
        goals = [
            {
                "id": "G001",
                "title": title,
                "objective": args.brief,
                "status": "in_progress",
                "successCriteria": _normalize_criteria(None, title),
                "attempt": 0,
                "createdAt": now,
                "updatedAt": now,
                "startedAt": now,
                "completedAt": None,
                "evidence": None,
            }
        ]

    rel_base = os.path.join(".omo", "ulw-loop", safe_sid).replace("\\", "/")
    when_to_stop = args.when_to_stop or "All essential successCriteria pass with captured real-surface evidence and cleanup receipts."
    brief_md = f"# Goal Brief ({session})\n\n## Objective\n{args.brief}\n\n## When To Stop\n{when_to_stop}\n"
    _atomic_write_text(bp, brief_md)

    doc = {
        "version": 1,
        "revision": 0,
        "ledgerResetRevision": 0,
        "brief": args.brief,
        "whenToStop": when_to_stop,
        "driverStatus": "active",
        "evidenceLayoutVersion": 2,
        "createdAt": now,
        "updatedAt": now,
        "briefPath": f"{rel_base}/brief.md",
        "goalsPath": f"{rel_base}/goals.json",
        "ledgerPath": f"{rel_base}/ledger.jsonl",
        "goals": goals,
    }
    if os.path.isfile(lp):
        os.remove(lp)
    events = [
        {"kind": "plan_created", "message": f"{len(goals)} goal(s) created"},
        {"kind": "goal_started", "goalId": goals[0]["id"], "status": "in_progress", "message": goals[0]["title"]},
    ]
    _commit_mutation(doc, gp, lp, rev_dir, events)
    return _envelope(
        True,
        "create-goals",
        result={
            "session": session,
            "revision": doc["revision"],
            "driverStatus": doc["driverStatus"],
            "goalsPath": gp,
            "activeGoalId": goals[0]["id"],
            "goals": goals,
        },
        next_actions=[
            "Refine successCriteria via `steer` if needed, mirror steps with `update_steps`, record evidence, then `checkpoint`."
        ],
    ), 0


def cmd_add_goal(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, lp, rev_dir = _session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return _envelope(False, "add-goal", code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'"), 1
    doc = _read_json(gp)
    now = _utc_now()
    gid = _next_goal_id(doc)
    raw_crit = json.loads(args.criteria_json) if args.criteria_json else None
    has_active = any(g.get("status") == "in_progress" for g in (doc.get("goals") or []) if isinstance(g, dict))
    status = "pending" if has_active else "in_progress"
    goal = {
        "id": gid,
        "title": args.title,
        "objective": args.objective,
        "status": status,
        "successCriteria": _normalize_criteria(raw_crit, args.title),
        "attempt": 0,
        "createdAt": now,
        "updatedAt": now,
        "startedAt": now if status == "in_progress" else None,
        "completedAt": None,
        "evidence": None,
    }
    doc.setdefault("goals", []).append(goal)
    if _infer_driver_status(doc) == "completed":
        doc["driverStatus"] = "active"
    _commit_mutation(doc, gp, lp, rev_dir, [{"kind": "goal_added", "goalId": gid, "status": status, "message": args.title}])
    return _envelope(True, "add-goal", result={"revision": doc["revision"], "goal": goal}), 0


def cmd_status(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, lp, _ = _session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return _envelope(False, "status", code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'"), 1
    doc = _read_json(gp)
    cur_sha = git_tree_sha(cwd)
    stale = []
    for g in doc.get("goals") or []:
        if not isinstance(g, dict):
            continue
        for c in _goal_criteria(g):
            if not isinstance(c, dict):
                continue
            c_sha = c.get("treeSha") or c.get("tree_sha")
            if c.get("status") == "pass" and cur_sha and c_sha and c_sha != cur_sha:
                stale.append({"goalId": g.get("id"), "criterionId": c.get("id"), "capturedTree": c_sha, "currentTree": cur_sha})
    return _envelope(
        True,
        "status",
        result={
            "session": args.session,
            "revision": doc.get("revision"),
            "driverStatus": _infer_driver_status(doc),
            "activeGoalId": _active_goal_id(doc),
            "whenToStop": doc.get("whenToStop"),
            "counts": _goal_counts(doc),
            "currentTreeSha": cur_sha,
            "staleEvidence": stale,
            "goalsPath": gp,
            "ledgerPath": lp,
            "goals": doc.get("goals") or [],
        },
        next_actions=["Re-run stale criteria if tracked content changed."] if stale else [],
    ), 0


def cmd_criteria(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, _, _ = _session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return _envelope(False, "criteria", code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'"), 1
    doc = _read_json(gp)
    goal = _find_goal(doc, args.goal_id)
    if not goal:
        return _envelope(False, "criteria", code="ULW_LOOP_GOAL_NOT_FOUND", message=f"Goal '{args.goal_id}' not found"), 1
    return _envelope(True, "criteria", result={"goalId": goal["id"], "successCriteria": _goal_criteria(goal)}), 0


def cmd_record_evidence(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, lp, rev_dir = _session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return _envelope(False, "record-evidence", code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'"), 1
    doc = _read_json(gp)
    goal = _find_goal(doc, args.goal_id)
    if not goal:
        return _envelope(False, "record-evidence", code="ULW_LOOP_GOAL_NOT_FOUND", message=f"Goal '{args.goal_id}' not found"), 1
    criteria = _goal_criteria(goal)
    crit = next((c for c in criteria if isinstance(c, dict) and c.get("id") == args.criterion_id), None)
    if not crit:
        return _envelope(False, "record-evidence", code="ULW_LOOP_CRITERION_NOT_FOUND", message=f"Criterion '{args.criterion_id}' not found in '{args.goal_id}'"), 1

    artifacts = [a.strip() for a in (args.artifacts or "").split(",") if a.strip()]
    resolved_artifacts = []
    for art in artifacts:
        cand = art if os.path.isabs(art) else os.path.join(cwd, art)
        if not os.path.exists(cand):
            return _envelope(
                False,
                "record-evidence",
                code="ULW_LOOP_EVIDENCE_ARTIFACT_MISSING",
                message=f"Evidence artifact does not exist: {cand}",
            ), 1
        try:
            rel = os.path.relpath(cand, cwd)
            resolved_artifacts.append(art if os.path.isabs(art) and rel.startswith("..") else rel.replace("\\", "/"))
        except ValueError:
            resolved_artifacts.append(cand)

    now = _utc_now()
    prev_status = crit.get("status")
    tree_sha = git_tree_sha(cwd)
    crit["status"] = args.status
    crit["capturedEvidence"] = args.evidence
    crit["capturedAt"] = now
    crit["artifacts"] = resolved_artifacts
    crit["treeSha"] = tree_sha
    if args.notes:
        crit["notes"] = args.notes
    goal["updatedAt"] = now

    kind = "criterion_blocked" if args.status == "blocked" else "evidence_captured"
    ev = {
        "kind": kind,
        "goalId": args.goal_id,
        "criterionId": args.criterion_id,
        "criterionStatus": args.status,
        "evidence": args.evidence,
        "capturedEvidence": args.evidence,
        "artifacts": resolved_artifacts,
        "before": {"status": prev_status},
        "after": {
            "goalId": args.goal_id,
            "criterionId": args.criterion_id,
            "status": args.status,
            "evidence": args.evidence,
            "capturedAt": now,
            "prevStatus": prev_status,
        },
    }
    _commit_mutation(doc, gp, lp, rev_dir, [ev])
    return _envelope(True, "record-evidence", result={"revision": doc["revision"], "goalId": args.goal_id, "criterion": crit}), 0


def cmd_checkpoint(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, lp, rev_dir = _session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return _envelope(False, "checkpoint", code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'"), 1
    doc = _read_json(gp)
    goal = _find_goal(doc, args.goal_id)
    if not goal:
        return _envelope(False, "checkpoint", code="ULW_LOOP_GOAL_NOT_FOUND", message=f"Goal '{args.goal_id}' not found"), 1

    if args.status == "complete":
        unmet = [
            c.get("id")
            for c in _goal_criteria(goal)
            if isinstance(c, dict) and c.get("essential", True) and c.get("status") != "pass"
        ]
        if unmet:
            return _envelope(
                False,
                "checkpoint",
                code="ULW_LOOP_CRITERIA_UNMET",
                message=f"Essential criteria not yet passed for '{args.goal_id}': {', '.join(unmet)}",
                next_actions=[f"Run record-evidence with --status pass for: {', '.join(unmet)}"],
            ), 1

    now = _utc_now()
    goal["status"] = args.status
    goal["evidence"] = args.evidence
    goal["updatedAt"] = now
    if args.status == "complete":
        goal["completedAt"] = now

    events = [
        {
            "kind": "goal_completed" if args.status == "complete" else "goal_failed",
            "goalId": args.goal_id,
            "status": args.status,
            "evidence": args.evidence,
        }
    ]

    goals = doc.get("goals") or []
    all_complete = bool(goals) and all(isinstance(g, dict) and g.get("status") == "complete" for g in goals)
    if all_complete:
        doc["driverStatus"] = "completed"
        next_actions = ["All goals complete. Deliver final response and stop."]
    else:
        next_goal = next((g for g in goals if isinstance(g, dict) and g.get("status") == "pending"), None)
        if next_goal:
            next_goal["status"] = "in_progress"
            next_goal["startedAt"] = next_goal.get("startedAt") or now
            next_goal["updatedAt"] = now
            events.append(
                {
                    "kind": "goal_started",
                    "goalId": next_goal["id"],
                    "status": "in_progress",
                    "message": next_goal.get("title", ""),
                }
            )
            next_actions = [f"Proceed to goal '{next_goal['id']}'."]
        else:
            next_actions = ["Run complete-next --retry-failed or stop if blocked."]

    _commit_mutation(doc, gp, lp, rev_dir, events)
    return _envelope(
        True,
        "checkpoint",
        result={
            "revision": doc["revision"],
            "driverStatus": _infer_driver_status(doc),
            "activeGoalId": _active_goal_id(doc),
            "goal": goal,
        },
        next_actions=next_actions,
    ), 0


def cmd_complete_next(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, lp, rev_dir = _session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return _envelope(False, "complete-next", code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'"), 1
    doc = _read_json(gp)
    goals = doc.get("goals") or []
    target = next((g for g in goals if isinstance(g, dict) and g.get("status") == "in_progress"), None)
    if not target:
        target = next((g for g in goals if isinstance(g, dict) and g.get("status") == "pending"), None)
    if not target and args.retry_failed:
        target = next((g for g in goals if isinstance(g, dict) and g.get("status") == "failed"), None)

    if not target:
        return _envelope(
            True,
            "complete-next",
            result={"acquired": None, "driverStatus": _infer_driver_status(doc)},
            next_actions=["No eligible pending/failed goals remaining."],
        ), 0

    now = _utc_now()
    was_pending = target.get("status") != "in_progress"
    target["status"] = "in_progress"
    target["startedAt"] = target.get("startedAt") or now
    target["updatedAt"] = now
    doc["driverStatus"] = "active"
    if was_pending:
        _commit_mutation(
            doc,
            gp,
            lp,
            rev_dir,
            [{"kind": "goal_started", "goalId": target["id"], "status": "in_progress", "message": target.get("title", "")}],
        )
    return _envelope(True, "complete-next", result={"acquired": target, "activeGoalId": target["id"]}), 0


def cmd_steer(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, lp, rev_dir = _session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return _envelope(False, "steer", code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'"), 1
    doc = _read_json(gp)
    goal = _find_goal(doc, args.goal_id)
    if not goal:
        return _envelope(False, "steer", code="ULW_LOOP_GOAL_NOT_FOUND", message=f"Goal '{args.goal_id}' not found"), 1

    now = _utc_now()
    criteria = goal.setdefault("successCriteria", [])
    if args.kind == "revise_criterion":
        crit = next((c for c in criteria if isinstance(c, dict) and c.get("id") == args.criterion_id), None)
        if not crit:
            return _envelope(False, "steer", code="ULW_LOOP_CRITERION_NOT_FOUND", message=f"Criterion '{args.criterion_id}' not found"), 1
        if args.scenario:
            crit["scenario"] = args.scenario
        if args.expected:
            crit["expectedEvidence"] = args.expected
        crit["status"] = "pending"
        crit["capturedEvidence"] = None
        crit["capturedAt"] = None
        kind = "criteria_revised"
    elif args.kind == "add_criterion":
        cid = args.criterion_id or f"C{len(criteria) + 1:03d}"
        criteria.append(
            {
                "id": cid,
                "scenario": args.scenario or args.rationale,
                "userModel": "happy",
                "expectedEvidence": args.expected or "Observed real-surface evidence",
                "essential": True,
                "capturedEvidence": None,
                "status": "pending",
                "capturedAt": None,
                "artifacts": [],
                "treeSha": None,
            }
        )
        kind = "criteria_revised"
    else:
        kind = "steering_accepted"

    goal["updatedAt"] = now
    ev = {
        "kind": kind,
        "mutationKind": args.kind,
        "goalId": args.goal_id,
        "criterionId": args.criterion_id,
        "evidence": args.evidence,
        "message": args.rationale,
    }
    _commit_mutation(doc, gp, lp, rev_dir, [ev])
    return _envelope(True, "steer", result={"revision": doc["revision"], "goal": goal}), 0


def cmd_stop(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, lp, rev_dir = _session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return _envelope(False, "stop", code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'"), 1
    doc = _read_json(gp)
    doc["driverStatus"] = args.status
    if args.reason:
        doc["stopReason"] = args.reason
    _commit_mutation(
        doc,
        gp,
        lp,
        rev_dir,
        [{"kind": "loop_stopped", "status": args.status, "message": args.reason or ""}],
    )
    return _envelope(True, "stop", result={"session": args.session, "revision": doc["revision"], "driverStatus": args.status}), 0


def cmd_sessions(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    base = _base_dir(cwd)
    items = []
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            sdir = os.path.join(base, name)
            if not os.path.isdir(sdir):
                continue
            gp = os.path.join(sdir, "goals.json")
            lp = os.path.join(sdir, "ledger.jsonl")
            if os.path.isfile(gp):
                try:
                    doc = _read_json(gp)
                    counts = _goal_counts(doc)
                    items.append(
                        {
                            "session": name,
                            "format": "omo-goals",
                            "driverStatus": _infer_driver_status(doc),
                            "revision": doc.get("revision"),
                            "goalsTotal": len(doc.get("goals") or []),
                            "counts": counts,
                            "activeGoalId": _active_goal_id(doc),
                            "updatedAt": doc.get("updatedAt"),
                        }
                    )
                    continue
                except Exception:
                    pass
            if os.path.isfile(lp):
                count = 0
                last_ts = None
                try:
                    with open(lp, "r", encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            if not line.strip():
                                continue
                            count += 1
                            try:
                                obj = json.loads(line)
                                last_ts = obj.get("timestamp") or obj.get("at") or last_ts
                            except Exception:
                                pass
                except OSError:
                    pass
                items.append({"session": name, "format": "wave-ledger", "entries": count, "updatedAt": last_ts})
    return _envelope(True, "sessions", result={"baseDir": base, "sessions": items}), 0


def cmd_ledger_tail(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, _, lp, _ = _session_paths(cwd, args.session)
    if not os.path.isfile(lp):
        return _envelope(False, "ledger-tail", code="ULW_LOOP_LEDGER_NOT_FOUND", message=f"No ledger.jsonl for '{args.session}'"), 1
    buf = collections.deque(maxlen=max(1, args.limit))
    total = 0
    with open(lp, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            total += 1
            try:
                buf.append(json.loads(s))
            except json.JSONDecodeError:
                buf.append({"raw": s})
    return _envelope(True, "ledger-tail", result={"session": args.session, "totalEntries": total, "entries": list(buf)}), 0


def main():
    parser = argparse.ArgumentParser(description="OmO-compatible ulw-loop CLI for Antigravity.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_cg = sub.add_parser("create-goals")
    p_cg.add_argument("--session", required=True)
    p_cg.add_argument("--brief", required=True)
    p_cg.add_argument("--when-to-stop", default=None)
    p_cg.add_argument("--goals-json", default=None)
    p_cg.add_argument("--force", action="store_true")
    p_cg.add_argument("--cwd", default=None)

    p_ag = sub.add_parser("add-goal")
    p_ag.add_argument("--session", required=True)
    p_ag.add_argument("--title", required=True)
    p_ag.add_argument("--objective", required=True)
    p_ag.add_argument("--criteria-json", default=None)
    p_ag.add_argument("--cwd", default=None)

    p_st = sub.add_parser("status")
    p_st.add_argument("--session", required=True)
    p_st.add_argument("--cwd", default=None)

    p_cr = sub.add_parser("criteria")
    p_cr.add_argument("--session", required=True)
    p_cr.add_argument("--goal-id", required=True)
    p_cr.add_argument("--cwd", default=None)

    p_re = sub.add_parser("record-evidence")
    p_re.add_argument("--session", required=True)
    p_re.add_argument("--goal-id", required=True)
    p_re.add_argument("--criterion-id", required=True)
    p_re.add_argument("--status", required=True, choices=["pass", "fail", "blocked"])
    p_re.add_argument("--evidence", required=True)
    p_re.add_argument("--artifacts", default="")
    p_re.add_argument("--notes", default=None)
    p_re.add_argument("--cwd", default=None)

    p_cp = sub.add_parser("checkpoint")
    p_cp.add_argument("--session", required=True)
    p_cp.add_argument("--goal-id", required=True)
    p_cp.add_argument("--status", required=True, choices=["complete", "failed", "blocked"])
    p_cp.add_argument("--evidence", required=True)
    p_cp.add_argument("--cwd", default=None)

    p_cn = sub.add_parser("complete-next")
    p_cn.add_argument("--session", required=True)
    p_cn.add_argument("--retry-failed", action="store_true")
    p_cn.add_argument("--cwd", default=None)

    p_sr = sub.add_parser("steer")
    p_sr.add_argument("--session", required=True)
    p_sr.add_argument("--kind", required=True, choices=["revise_criterion", "add_criterion", "note"])
    p_sr.add_argument("--goal-id", required=True)
    p_sr.add_argument("--evidence", required=True)
    p_sr.add_argument("--rationale", required=True)
    p_sr.add_argument("--criterion-id", default=None)
    p_sr.add_argument("--scenario", default=None)
    p_sr.add_argument("--expected", default=None)
    p_sr.add_argument("--cwd", default=None)

    p_sp = sub.add_parser("stop")
    p_sp.add_argument("--session", required=True)
    p_sp.add_argument("--status", default="paused", choices=["paused", "completed"])
    p_sp.add_argument("--reason", default=None)
    p_sp.add_argument("--cwd", default=None)

    p_ls = sub.add_parser("sessions")
    p_ls.add_argument("--cwd", default=None)

    p_lt = sub.add_parser("ledger-tail")
    p_lt.add_argument("--session", required=True)
    p_lt.add_argument("--limit", type=int, default=20)
    p_lt.add_argument("--cwd", default=None)

    args = parser.parse_args()
    handlers = {
        "create-goals": cmd_create_goals,
        "add-goal": cmd_add_goal,
        "status": cmd_status,
        "criteria": cmd_criteria,
        "record-evidence": cmd_record_evidence,
        "checkpoint": cmd_checkpoint,
        "complete-next": cmd_complete_next,
        "steer": cmd_steer,
        "stop": cmd_stop,
        "sessions": cmd_sessions,
        "ledger-tail": cmd_ledger_tail,
    }
    try:
        out, code = handlers[args.command](args)
    except Exception as exc:
        out = _envelope(False, args.command, code="ULW_LOOP_EXCEPTION", message=str(exc))
        code = 1
    print(json.dumps(out, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
