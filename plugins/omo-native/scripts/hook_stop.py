#!/usr/bin/env python3
"""Stop hook for `omo-native`: Goal Loop, Boulder, and `claim-receipt` driver."""
from __future__ import annotations

import hashlib, json, os, sys  # noqa: E401
from typing import Callable, Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import omo_config  # noqa: E402
import omo_state_resume as resume  # noqa: E402
import stop_drivers  # noqa: E402
import todo_resume  # noqa: E402

DONE_STATUSES: Final[frozenset[str]] = frozenset({"completed", "done", "paused", "cancelled", "canceled"})
LOOP_STOP_STATUSES: Final[frozenset[str]] = frozenset({"paused", "stopped", "completed"})
MAX_CONSECUTIVE_CONTINUATIONS: Final[int] = 12


def _stop_state_path(conv_id: str) -> str:
    return os.path.join(hook_state.conv_dir(conv_id), "stop_state.json")


def reset_turn_stop_state(conv_id: str) -> None:
    """Reset per-user-turn continuation counters and tool watermark on new user input."""
    sp = _stop_state_path(conv_id)
    if os.path.isfile(sp):
        try:
            hook_state.atomic_write_json(sp, {"consecutive": 0})
        except OSError as exc:
            sys.stderr.write(f"warning: stop state reset: {exc}\n")
    try:
        stop_drivers.reset_tool_watermark(conv_id)
    except OSError as exc:
        sys.stderr.write(f"warning: tool watermark reset: {exc}\n")
    hook_state.write_turn_state(conv_id, "stale_restart_guard", {})


def allow_continue(conv_id: str, source: str, progress_token: str) -> bool:
    """Anti-spin gate allowing up to 2 stagnant stops per source and 12 consecutive continuations per user turn."""
    sp = _stop_state_path(conv_id)
    state: Dict[str, hook_state.JsonScalar] = {
        k: v for k, v in resume.load_hook_state(sp).items() if isinstance(v, (str, int, float, bool))
    }
    consecutive = int(state.get("consecutive") or 0)
    if consecutive >= MAX_CONSECUTIVE_CONTINUATIONS:
        return False
    tok_key, stag_key = f"tok:{source}", f"stag:{source}"
    stagnant = (int(state.get(stag_key) or 0) + 1) if state.get(tok_key) == progress_token else 0
    if stagnant >= 2:
        state[stag_key] = stagnant
        _save_stop_state(sp, state)
        return False
    state[tok_key], state[stag_key], state["consecutive"] = progress_token, stagnant, consecutive + 1
    _save_stop_state(sp, state)
    return True


def _save_stop_state(sp: str, state: Dict[str, hook_state.JsonScalar]) -> None:
    try:
        hook_state.atomic_write_json(sp, state)
    except OSError as exc:
        sys.stderr.write(f"warning: stop state write: {exc}\n")


WorkSigArg = Union[str, Callable[[], str]]


def _resolve_ws(work_sig: WorkSigArg) -> str:
    return work_sig() if callable(work_sig) else work_sig


def _check_goal_loop(roots: List[str], conv_id: str, work_sig: WorkSigArg = "") -> Tuple[bool, Optional[Dict[str, str]]]:
    safe_sid = resume.safe_name(conv_id)
    for root in roots:
        gp = os.path.join(root, ".omo", "ulw-loop", safe_sid, "goals.json")
        if not os.path.isfile(gp): continue
        doc = resume.load_hook_state(gp)
        if not doc or str(doc.get("origin") or "").strip().lower() == "auto_goal" or str(doc.get("driverStatus") or "").strip().lower() in LOOP_STOP_STATUSES: continue
        agg = doc.get("aggregateCompletion")
        if isinstance(agg, dict) and str(agg.get("status") or "").strip().lower() == "complete": continue
        parsed = resume._parse_goal_loop_doc(root, safe_sid, doc, lambda r=root: resume.git_tree_sha(r))
        if not parsed: continue
        active_id, rev = str(parsed.get("activeGoalId") or "G001"), int(parsed.get("revision") or 0)
        counts = parsed.get("counts") if isinstance(parsed.get("counts"), dict) else {}
        rem = int(counts.get("pending") or 0) + int(counts.get("in_progress") or 0)
        stale = int(parsed.get("staleCount") or 0)
        if not allow_continue(conv_id, "ulw-loop", f"rev:{rev}:rem:{rem}:stale:{stale}:{_resolve_ws(work_sig)}"):
            return True, None
        stale_note = f" ({stale} passed criterion/criteria have stale treeSha — re-verify)" if stale > 0 else ""
        return True, {
            "decision": "continue",
            "reason": (
                f"[omo-native goal-driver] Active goal loop '{conv_id}' (rev {rev}) has "
                f"{rem} unfinished goal(s) (active: {active_id}){stale_note}. Keep executing, "
                f"record real-surface evidence via ulw_loop.py, and checkpoint complete — "
                f"or run `ulw_loop.py stop --session {conv_id}` if blocked."
            ),
        }
    return False, None


def _session_matches(entry: Dict[str, Union[str, List[str]]], conv_id: str) -> bool:
    sids = entry.get("session_ids")
    if not isinstance(sids, list):
        return False
    return f"agy:{conv_id}" in sids or conv_id in sids


def _matched_boulder_work(
    boulder: Dict[str, Union[str, int, bool, List[str], Dict[str, str]]], conv_id: str
) -> Optional[Dict[str, str]]:
    works = boulder.get("works")
    if isinstance(works, dict) and works:
        active_id = boulder.get("active_work_id") or boulder.get("activeWorkId")
        ordered = ([works[active_id]] if active_id and isinstance(works.get(active_id), dict) else []) + [
            entry for wid, entry in works.items() if wid != active_id and isinstance(entry, dict)
        ]
        return next((entry for entry in ordered if _session_matches(entry, conv_id)), None)
    return boulder if _session_matches(boulder, conv_id) else None


def _check_boulder(roots: List[str], conv_id: str, work_sig: WorkSigArg = "") -> Tuple[bool, Optional[Dict[str, str]]]:
    for root in roots:
        bp = os.path.join(root, ".omo", "boulder.json")
        if not os.path.isfile(bp): continue
        boulder = resume.load_hook_state(bp)
        work = _matched_boulder_work(boulder, conv_id) if boulder else None
        status = str(work.get("status") or "").strip().lower() if work else ""
        if not work or status in DONE_STATUSES: continue
        active_plan = work.get("active_plan") or work.get("activePlan") or work.get("plan_path")
        if not isinstance(active_plan, str) or not active_plan.strip(): continue
        wt = work.get("worktree_path") or work.get("worktreePath")
        counts = resume._plan_counts(root, active_plan, wt if isinstance(wt, str) else None)
        if not counts: continue
        rem, checked, blocked = int(counts["unchecked"]), int(counts["checked"]), int(counts.get("blocked") or 0)
        total, next_task = int(counts.get("total") or (rem + checked + blocked)), str(counts.get("next_task") or "")
        plan_name = work.get("plan_name") or os.path.basename(str(counts["path"]))
        wt_note = f" Worktree: `{wt}`." if isinstance(wt, str) and wt.strip() else ""
        if rem > 0:
            if not allow_continue(conv_id, "boulder", f"plan:{plan_name}:rem:{rem}:{next_task[:40]}:{_resolve_ws(work_sig)}"):
                return True, None
            nxt_note = f" Next: `{next_task}`." if next_task else ""
            return True, {
                "decision": "continue",
                "reason": (
                    f"[omo-native boulder-driver] Bound plan '{plan_name}' ({checked}/{total} complete) still has {rem} "
                    f"unchecked task(s).{nxt_note}{wt_note} Read `{counts['path']}` and `.omo/ulw-execute/ledger.jsonl` "
                    "and continue, or unbind/pause boulder if blocked."
                ),
            }
        if status == "active" and total > 0:
            if not allow_continue(conv_id, "boulder", f"plan:{plan_name}:final_gate:{checked}:{blocked}:{_resolve_ws(work_sig)}"):
                return True, None
            detail = f"0 unchecked tasks remain ({checked} done, {blocked} in-progress/blocked)" if blocked > 0 else f"All top-level checkboxes in bound plan '{plan_name}' ({checked}/{total}) are checked"
            return True, {
                "decision": "continue",
                "reason": (
                    f"[omo-native boulder-driver] {detail}, but boulder status for '{plan_name}' is still `active`."
                    f"{wt_note} Finish any in-progress items, run the Final Verification Wave, and mark boulder completed."
                ),
            }
    return False, None


def _check_todo_continuation(conv_id: str, transcript_path: str = "", work_sig: WorkSigArg = "") -> Tuple[bool, Optional[Dict[str, str]]]:
    todos = todo_resume.load_effective_todos(conv_id, transcript_path)
    if not todos:
        return False, None
    digest = hashlib.sha256(json.dumps(todos, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
    if not allow_continue(conv_id, "todo-continuation", f"rem:{len(todos)}:{digest}:{_resolve_ws(work_sig)}"):
        return True, None
    preview = "; ".join(f"[{t['status']}] {t['title'][:50]}" for t in todos[:4])
    if len(todos) > 4:
        preview += f"; ... (+{len(todos) - 4} more)"
    return True, {
        "decision": "continue",
        "reason": (
            f"[omo-native todo-continuation] You still have {len(todos)} unfinished step(s) in `update_steps`: "
            f"{preview}. Continue executing remaining pending/in_progress steps and update them via `update_steps` "
            "(or mark `skipped`/`failed` if genuinely blocked)."
        ),
    }


def _pause_auto_goal(roots: List[str], conv_id: str, reason: str) -> None:
    if roots: __import__("auto_goal_enforcer").pause_active_auto_goal_if_any(roots, conv_id, reason=reason)


def evaluate_stop(payload: Dict[str, Union[str, int, bool, List[str]]]) -> Dict[str, str]:
    """Evaluate Stop payload across Boulder, Goal Loop, Todo Continuation, Auto-Goal, and Claim Receipt."""
    conv_id = str(payload.get("conversationId") or "").strip()
    if not conv_id: return {}
    roots = resume.candidate_roots(payload)
    term = payload.get("terminationReason")
    if term in todo_resume.INTERRUPT_STOP_REASONS or payload.get("aborted") is True:
        todo_resume.mark_interrupted(conv_id, str(term or "ABORTED"))
        _pause_auto_goal(roots, conv_id, str(term or "aborted").lower())
        return {}
    if term not in ("NO_TOOL_CALL", None, "") or payload.get("fullyIdle") is False or payload.get("willRetry") is True:
        return {}
    tpath = str(payload.get("transcriptPath") or "")
    if payload.get("hasPendingQuestion") is True:
        _pause_auto_goal(roots, conv_id, "pending_question")
        return {}
    guard_rec = hook_state.read_turn_state(conv_id, "stale_restart_guard")
    if (isinstance(guard_rec, dict) and guard_rec.get("active") is True) or tpath:
        import stale_restart_guard as srg  # noqa: PLC0415

        if srg.is_guard_active(conv_id, tpath):
            _pause_auto_goal(roots, conv_id, "stale_restart_guard")
            return {}
    if tpath:
        import omo_resume_render as rr  # noqa: PLC0415

        if rr.has_unanswered_question_or_abort(tpath):
            _pause_auto_goal(roots, conv_id, "unanswered_question_or_abort")
            return {}
    try:
        if int(payload.get("executionNum") or 0) >= 15:
            return {}
    except (TypeError, ValueError):
        return {}

    first_root = roots[0] if roots else None
    dis_hooks = {omo_config._norm_hook_id(h) for h in omo_config.get_disabled_hooks(cwd=first_root)}
    ws_box: List[str] = []

    def _ws() -> str:
        if not ws_box:
            ws_box.append(stop_drivers.latest_tool_progress(conv_id, tpath))
        return ws_box[0]

    res: Optional[Dict[str, str]] = None
    last_out = stop_drivers.transcript_scan.extract_assistant_prose(payload)
    driver_yielded = bool(last_out and __import__("auto_goal_enforcer").is_genuine_refusal_or_approval(last_out))
    if driver_yielded:
        _pause_auto_goal(roots, conv_id, "blocked_or_refusal")
    if roots and not driver_yielded:
        if "boulder-driver" not in dis_hooks and "ulw-execute-continuation" not in dis_hooks:
            active_b, res = _check_boulder(roots, conv_id, _ws)
            driver_yielded = active_b and res is None
        if res is None and not driver_yielded and "goal-driver" not in dis_hooks and "ulw-loop" not in dis_hooks:
            active_g, res = _check_goal_loop(roots, conv_id, _ws)
            driver_yielded = active_g and res is None
        if res is None and not driver_yielded and "dag-driver" not in dis_hooks and any(os.path.isdir(os.path.join(r, ".omo", "dags", "runs")) for r in roots):
            active_d, res = stop_drivers.check_dag_runs(roots, conv_id, _ws(), allow_continue)
            driver_yielded = active_d and res is None
    lanes_f = os.path.join(os.environ.get("OMO_SURFACE_BASE", "").strip() or hook_state.SURFACE_BASE, "_hc_lanes.json")
    if res is None and not driver_yielded and "hc-lane-driver" not in dis_hooks and os.path.isfile(lanes_f):
        active_h, res = stop_drivers.check_active_hc_lanes(conv_id, _ws(), allow_continue)
        driver_yielded = active_h and res is None
    if res is None and not driver_yielded and "todo-continuation" not in dis_hooks:
        active_t, res = _check_todo_continuation(conv_id, tpath, _ws)
        driver_yielded = active_t and res is None
    if res is None and not driver_yielded and "ultrawork-continuation" not in dis_hooks and (hook_state.read_turn_state(conv_id, "ultrawork_armed") or {}).get("armed") is True:
        res = stop_drivers.check_ultrawork_deferral(conv_id, payload, _ws(), allow_continue)
    if res is None and not driver_yielded and roots:
        res = __import__("auto_goal_enforcer").evaluate_auto_goal(roots, conv_id, payload, _ws, allow_continue, dis_hooks)
    if res is None and "claim-receipt" not in dis_hooks and (tpath or bool(last_out) or hook_state.load_receipts(conv_id)):
        import claim_receipt  # noqa: PLC0415

        cr = claim_receipt.check_stop_claim(payload)
        if cr is not None:
            return dict(cr)
    return res or {}


def main() -> None:
    import time  # noqa: PLC0415

    t0 = time.monotonic()
    hook_state.configure_stdio()
    try:
        payload = json.load(sys.stdin)
        out = evaluate_stop(payload) if isinstance(payload, dict) else {}
        print(json.dumps(out, ensure_ascii=False))
        elapsed = (time.monotonic() - t0) * 1000.0
        if elapsed >= 2000.0:
            import plugin_error_log as pel  # noqa: PLC0415

            pel.log_slow("hook_stop", elapsed, 2000.0)
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        import plugin_error_log as pel  # noqa: PLC0415

        pel.log_event("hook_stop", "hook_exception", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        sys.stderr.write(f"omo-native hook_stop warning: {exc}\n")
        print("{}")


if __name__ == "__main__":
    main()
