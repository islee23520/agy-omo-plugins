#!/usr/bin/env python3
"""Goal Loop command handlers for `.omo/ulw-loop/` sessions."""
from __future__ import annotations

import json
import os

import ulw_loop_store as store


def _load_doc(args, op: str):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    _, _, gp, lp, rev_dir = store.session_paths(cwd, args.session)
    if not os.path.isfile(gp):
        return cwd, gp, lp, rev_dir, None, store.envelope(False, op, code="ULW_LOOP_NOT_FOUND", message=f"No goals.json for '{args.session}'")
    return cwd, gp, lp, rev_dir, store.read_json(gp), None


def _load_goal(args, op: str):
    cwd, gp, lp, rev_dir, doc, err = _load_doc(args, op)
    if err is not None or doc is None:
        return cwd, gp, lp, rev_dir, None, None, err
    goal = store.find_goal(doc, args.goal_id)
    if not goal:
        return cwd, gp, lp, rev_dir, doc, None, store.envelope(False, op, code="ULW_LOOP_GOAL_NOT_FOUND", message=f"Goal '{args.goal_id}' not found")
    return cwd, gp, lp, rev_dir, doc, goal, None


def _make_goal(gid: str, title: str, objective: str, active: bool, raw_crit, now: str) -> dict:  # noqa: DICT_OK
    return {
        "id": gid, "title": title, "objective": objective, "status": "in_progress" if active else "pending",
        "successCriteria": store.normalize_criteria(raw_crit, title), "attempt": 0,
        "createdAt": now, "updatedAt": now, "startedAt": now if active else None, "completedAt": None, "evidence": None,
    }


def cmd_create_goals(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    session = str(args.session)
    safe_sid = store.safe_name(session)
    _, bp, gp, lp, rev_dir = store.session_paths(cwd, session)
    if os.path.isfile(gp) and not args.force and store.infer_driver_status(store.read_json(gp)) == "completed":
        return store.envelope(
            False, "create-goals", code="ULW_LOOP_PLAN_EXISTS_COMPLETE",
            message=f"Session '{session}' is already completed. Use a new --session or pass --force.",
            next_actions=["Use a fresh conversation/session id or pass --force to overwrite."],
        ), 1

    now = store.utc_now()
    raw_goals = json.loads(args.goals_json) if args.goals_json else None
    if raw_goals is not None and not isinstance(raw_goals, list):
        return store.envelope(False, "create-goals", code="ULW_LOOP_INVALID_INPUT", message="--goals-json must be a JSON array"), 1
    goals = [
        _make_goal(str(rg.get("id") or f"G{idx:03d}"), str(rg.get("title") or f"Goal {idx}"), str(rg.get("objective") or args.brief), idx == 1, rg.get("successCriteria") or rg.get("criteria"), now)
        for idx, rg in enumerate(raw_goals or [], 1) if isinstance(rg, dict)
    ] or [_make_goal("G001", args.brief[:100], args.brief, True, None, now)]

    rel_base = os.path.join(".omo", "ulw-loop", safe_sid).replace("\\", "/")
    when_to_stop = args.when_to_stop or "All essential successCriteria pass with captured real-surface evidence and cleanup receipts."
    store.atomic_write_text(bp, f"# Goal Brief ({session})\n\n## Objective\n{args.brief}\n\n## When To Stop\n{when_to_stop}\n")
    doc = {
        "version": 1, "revision": 0, "ledgerResetRevision": 0, "brief": args.brief, "whenToStop": when_to_stop,
        "driverStatus": "active", "evidenceLayoutVersion": 2, "createdAt": now, "updatedAt": now,
        "briefPath": f"{rel_base}/brief.md", "goalsPath": f"{rel_base}/goals.json", "ledgerPath": f"{rel_base}/ledger.jsonl", "goals": goals,
    }
    if os.path.isfile(lp):
        os.remove(lp)
    events = [{"kind": "plan_created", "message": f"{len(goals)} goal(s) created"}, {"kind": "goal_started", "goalId": goals[0]["id"], "status": "in_progress", "message": goals[0]["title"]}]
    store.commit_mutation(doc, gp, lp, rev_dir, events)
    return store.envelope(
        True, "create-goals",
        result={"session": session, "revision": doc["revision"], "driverStatus": doc["driverStatus"], "goalsPath": gp, "activeGoalId": goals[0]["id"], "goals": goals},
        next_actions=["Refine successCriteria via `steer` if needed, mirror steps with `update_steps`, record evidence, then `checkpoint`."],
    ), 0


def cmd_add_goal(args):
    _, gp, lp, rev_dir, doc, err = _load_doc(args, "add-goal")
    if err is not None or doc is None:
        return err, 1
    now, gid = store.utc_now(), store.next_goal_id(doc)
    has_active = any(g.get("status") == "in_progress" for g in (doc.get("goals") or []) if isinstance(g, dict))
    goal = _make_goal(gid, args.title, args.objective, not has_active, json.loads(args.criteria_json) if args.criteria_json else None, now)
    doc.setdefault("goals", []).append(goal)
    if store.infer_driver_status(doc) == "completed":
        doc["driverStatus"] = "active"
    store.commit_mutation(doc, gp, lp, rev_dir, [{"kind": "goal_added", "goalId": gid, "status": goal["status"], "message": args.title}])
    return store.envelope(True, "add-goal", result={"revision": doc["revision"], "goal": goal}), 0


def cmd_status(args):
    cwd, gp, lp, _, doc, err = _load_doc(args, "status")
    if err is not None or doc is None:
        return err, 1
    cur_sha = store.git_tree_sha(cwd)
    stale = [
        {"goalId": g.get("id"), "criterionId": c.get("id"), "capturedTree": c.get("treeSha") or c.get("tree_sha"), "currentTree": cur_sha}
        for g in (doc.get("goals") or []) if isinstance(g, dict)
        for c in store.goal_criteria(g) if isinstance(c, dict) and c.get("status") == "pass" and cur_sha and (c.get("treeSha") or c.get("tree_sha")) and (c.get("treeSha") or c.get("tree_sha")) != cur_sha
    ]
    return store.envelope(
        True, "status",
        result={
            "session": args.session, "revision": doc.get("revision"), "driverStatus": store.infer_driver_status(doc),
            "activeGoalId": store.active_goal_id(doc), "whenToStop": doc.get("whenToStop"), "counts": store.goal_counts(doc),
            "currentTreeSha": cur_sha, "staleEvidence": stale, "goalsPath": gp, "ledgerPath": lp, "goals": doc.get("goals") or [],
        },
        next_actions=["Re-run stale criteria if tracked content changed."] if stale else [],
    ), 0


def cmd_criteria(args):
    _, _, _, _, _, goal, err = _load_goal(args, "criteria")
    if err is not None or goal is None:
        return err, 1
    return store.envelope(True, "criteria", result={"goalId": goal["id"], "successCriteria": store.goal_criteria(goal)}), 0


def _refresh_dori_receipt(cwd: str, session: str, doc: dict) -> str | None:  # noqa: DICT_OK
    try:
        import dori_handshake  # noqa: PLC0415

        path, _ = dori_handshake.write_dori_receipt(cwd, session, doc)
        return dori_handshake.anonymize_receipt_path(cwd, path)
    except (ImportError, OSError, ValueError, TypeError):
        return None


def cmd_record_evidence(args):
    cwd, gp, lp, rev_dir, doc, goal, err = _load_goal(args, "record-evidence")
    if err is not None or doc is None or goal is None:
        return err, 1
    crit = next((c for c in store.goal_criteria(goal) if isinstance(c, dict) and c.get("id") == args.criterion_id), None)
    if not crit:
        return store.envelope(False, "record-evidence", code="ULW_LOOP_CRITERION_NOT_FOUND", message=f"Criterion '{args.criterion_id}' not found in '{args.goal_id}'"), 1
    resolved_artifacts, missing = store.resolve_artifacts(cwd, args.artifacts)
    if missing is not None or resolved_artifacts is None:
        return store.envelope(False, "record-evidence", code="ULW_LOOP_EVIDENCE_ARTIFACT_MISSING", message=f"Evidence artifact does not exist: {missing}"), 1
    now, prev_status = store.utc_now(), crit.get("status")
    crit.update({"status": args.status, "capturedEvidence": args.evidence, "capturedAt": now, "artifacts": resolved_artifacts, "treeSha": store.git_tree_sha(cwd)})
    if args.notes:
        crit["notes"] = args.notes
    goal["updatedAt"] = now
    ev = {
        "kind": "criterion_blocked" if args.status == "blocked" else "evidence_captured",
        "goalId": args.goal_id, "criterionId": args.criterion_id, "criterionStatus": args.status,
        "evidence": args.evidence, "capturedEvidence": args.evidence, "artifacts": resolved_artifacts,
        "before": {"status": prev_status},
        "after": {"goalId": args.goal_id, "criterionId": args.criterion_id, "status": args.status, "evidence": args.evidence, "capturedAt": now, "prevStatus": prev_status},
    }
    store.commit_mutation(doc, gp, lp, rev_dir, [ev])
    res = {"revision": doc["revision"], "goalId": args.goal_id, "criterion": crit}
    rpath = _refresh_dori_receipt(cwd, args.session, doc)
    if rpath:
        res["doriReceiptPath"] = rpath
    return store.envelope(True, "record-evidence", result=res), 0


def _current_code_edit_step(session: str) -> int:
    try:
        ev = __import__("hook_state").read_turn_state(session, "edit_verify_state") or {}
        v = ev.get("code_edit_step")
        return int(v) if isinstance(v, int) and not isinstance(v, bool) and v > 0 else 0
    except (ImportError, OSError, ValueError, TypeError):
        return 0


def cmd_checkpoint(args):
    cwd, gp, lp, rev_dir, doc, goal, err = _load_goal(args, "checkpoint")
    if err is not None or doc is None or goal is None:
        return err, 1
    if args.status == "complete":
        unmet = [c.get("id") for c in store.goal_criteria(goal) if isinstance(c, dict) and c.get("essential", True) and c.get("status") != "pass"]
        if unmet:
            return store.envelope(False, "checkpoint", code="ULW_LOOP_CRITERIA_UNMET", message=f"Essential criteria not yet passed for '{args.goal_id}': {', '.join(unmet)}", next_actions=[f"Run record-evidence with --status pass for: {', '.join(unmet)}"]), 1
    now = store.utc_now()
    goal.update({"status": args.status, "evidence": args.evidence, "updatedAt": now})
    if args.status == "complete":
        goal["completedAt"] = now
    events = [{"kind": "goal_completed" if args.status == "complete" else "goal_failed", "goalId": args.goal_id, "status": args.status, "evidence": args.evidence}]
    goals = doc.get("goals") or []
    if goals and all(isinstance(g, dict) and g.get("status") == "complete" for g in goals):
        doc["driverStatus"] = "completed"
        doc.pop("pauseReason", None)
        doc["manualStopEditStep"] = max(int(doc.get("manualStopEditStep") or 0), int(doc.get("triggerEditStep") or 0), _current_code_edit_step(args.session))
        next_actions = ["All goals complete. Deliver final response and stop."]
    else:
        nxt = next((g for g in goals if isinstance(g, dict) and g.get("status") == "pending"), None)
        if nxt:
            nxt.update({"status": "in_progress", "startedAt": nxt.get("startedAt") or now, "updatedAt": now})
            events.append({"kind": "goal_started", "goalId": nxt["id"], "status": "in_progress", "message": nxt.get("title", "")})
            next_actions = [f"Proceed to goal '{nxt['id']}'."]
        else:
            next_actions = ["Run complete-next --retry-failed or stop if blocked."]
    store.commit_mutation(doc, gp, lp, rev_dir, events)
    res = {"revision": doc["revision"], "driverStatus": store.infer_driver_status(doc), "activeGoalId": store.active_goal_id(doc), "goal": goal}
    rpath = _refresh_dori_receipt(cwd, args.session, doc)
    if rpath:
        res["doriReceiptPath"] = rpath
    return store.envelope(True, "checkpoint", result=res, next_actions=next_actions), 0


def cmd_complete_next(args):
    _, gp, lp, rev_dir, doc, err = _load_doc(args, "complete-next")
    if err is not None or doc is None:
        return err, 1
    goals = doc.get("goals") or []
    target = next((g for g in goals if isinstance(g, dict) and g.get("status") == "in_progress"), None) or next((g for g in goals if isinstance(g, dict) and g.get("status") == "pending"), None)
    if not target and args.retry_failed:
        target = next((g for g in goals if isinstance(g, dict) and g.get("status") == "failed"), None)
    if not target:
        return store.envelope(True, "complete-next", result={"acquired": None, "driverStatus": store.infer_driver_status(doc)}, next_actions=["No eligible pending/failed goals remaining."]), 0
    now, was_pending = store.utc_now(), target.get("status") != "in_progress"
    target.update({"status": "in_progress", "startedAt": target.get("startedAt") or now, "updatedAt": now})
    doc["driverStatus"] = "active"
    if was_pending:
        store.commit_mutation(doc, gp, lp, rev_dir, [{"kind": "goal_started", "goalId": target["id"], "status": "in_progress", "message": target.get("title", "")}])
    return store.envelope(True, "complete-next", result={"acquired": target, "activeGoalId": target["id"]}), 0


def _apply_steer_mutation(args, criteria: list) -> tuple[str | None, dict | None]:  # noqa: DICT_OK
    if args.kind == "revise_criterion":
        crit = next((c for c in criteria if isinstance(c, dict) and c.get("id") == args.criterion_id), None)
        if not crit:
            return None, store.envelope(False, "steer", code="ULW_LOOP_CRITERION_NOT_FOUND", message=f"Criterion '{args.criterion_id}' not found")
        if args.scenario:
            crit["scenario"] = args.scenario
        if args.expected:
            crit["expectedEvidence"] = args.expected
        crit.update({"status": "pending", "capturedEvidence": None, "capturedAt": None})
        return "criteria_revised", None
    if args.kind == "add_criterion":
        criteria.append({
            "id": args.criterion_id or f"C{len(criteria) + 1:03d}", "scenario": args.scenario or args.rationale, "userModel": "happy",
            "expectedEvidence": args.expected or "Observed real-surface evidence", "essential": True,
            "capturedEvidence": None, "status": "pending", "capturedAt": None, "artifacts": [], "treeSha": None,
        })
        return "criteria_revised", None
    return "steering_accepted", None


def cmd_steer(args):
    _, gp, lp, rev_dir, doc, goal, err = _load_goal(args, "steer")
    if err is not None or doc is None or goal is None:
        return err, 1
    kind, steer_err = _apply_steer_mutation(args, goal.setdefault("successCriteria", []))
    if steer_err is not None or kind is None:
        return steer_err, 1
    goal["updatedAt"] = store.utc_now()
    store.commit_mutation(doc, gp, lp, rev_dir, [{"kind": kind, "mutationKind": args.kind, "goalId": args.goal_id, "criterionId": args.criterion_id, "evidence": args.evidence, "message": args.rationale}])
    return store.envelope(True, "steer", result={"revision": doc["revision"], "goal": goal}), 0


def cmd_stop(args):
    _, gp, lp, rev_dir, doc, err = _load_doc(args, "stop")
    if err is not None or doc is None:
        return err, 1
    doc["driverStatus"] = args.status
    doc.pop("pauseReason", None)
    doc["manualStop"] = True
    doc["manualStopAt"] = __import__("time").time()
    doc["manualStopEditStep"] = max(int(doc.get("manualStopEditStep") or 0), int(doc.get("triggerEditStep") or 0), _current_code_edit_step(args.session))
    if args.reason:
        doc["stopReason"] = args.reason
    store.commit_mutation(doc, gp, lp, rev_dir, [{"kind": "loop_stopped", "status": args.status, "message": args.reason or ""}])
    return store.envelope(True, "stop", result={"session": args.session, "revision": doc["revision"], "driverStatus": args.status}), 0


def cmd_sessions(args):
    return store.query_sessions(os.path.abspath(args.cwd or os.getcwd()))


def cmd_ledger_tail(args):
    return store.query_ledger_tail(os.path.abspath(args.cwd or os.getcwd()), args.session, args.limit)


def cmd_dori_receipt(args):
    cwd, _, _, _, doc, err = _load_doc(args, "dori-receipt")
    if err is not None or doc is None:
        return err, 1
    import dori_handshake  # noqa: PLC0415

    path, receipt = dori_handshake.write_dori_receipt(cwd, args.session, doc)
    safe_path = dori_handshake.anonymize_receipt_path(cwd, path)
    return store.envelope(True, "dori-receipt", result={"path": safe_path, "receipt": receipt}), 0
