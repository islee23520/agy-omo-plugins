#!/usr/bin/env python3
"""Renderers for OmO Native auto-resume and compaction state messages."""
from __future__ import annotations

import os
import re
from typing import Dict, Final, List, Optional, Union

import transcript_scan

FENCE_OPEN_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})(.*)$")
FENCE_CLOSE_RE: Final[re.Pattern[str]] = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})[ \t]*$")
TOP_CHECKBOX_RE: Final[re.Pattern[str]] = re.compile(r"^[-*][ \t]*\[[ \t]*([xX~]?)[ \t]*\][ \t]+(.+)$")
SECTION_HEADING_RE: Final[re.Pattern[str]] = re.compile(r"^#{1,2}(?:[ \t]+|$)")
TODO_SEC_RE: Final[re.Pattern[str]] = re.compile(r"^##[ \t]+TODOs(?:[ \t]+#+)?[ \t]*$", re.IGNORECASE)
FINAL_SEC_RE: Final[re.Pattern[str]] = re.compile(r"^##[ \t]+Final Verification Wave(?:[ \t]+#+)?[ \t]*$", re.IGNORECASE)

StateNode = Dict[str, Union[str, int, List[str], Dict[str, Union[str, int]]]]


def _resolve_plan_path(root: str, active_plan: str, worktree_path: Optional[str]) -> str:
    raw = active_plan.strip()
    abs_plan = os.path.normpath(raw if os.path.isabs(raw) else os.path.join(root, raw))
    wt = worktree_path.strip() if isinstance(worktree_path, str) else ""
    if wt:
        wt_abs = os.path.normpath(wt if os.path.isabs(wt) else os.path.join(root, wt))
        try:
            rel = os.path.relpath(abs_plan, os.path.normpath(root))
        except ValueError:
            rel = ""
        if rel and rel != "." and not rel.startswith("..") and not os.path.isabs(rel):
            wt_cand = os.path.join(wt_abs, rel)
            if os.path.isfile(wt_cand):
                return wt_cand
    return abs_plan if os.path.isfile(abs_plan) else ""


def _parse_plan_checkboxes(content: str, scoped_sections: bool) -> Dict[str, Union[str, int]]:
    unchecked, checked, blocked = 0, 0, 0
    next_task = ""
    fence_char, fence_len = "", 0
    section = "other"
    for line in content.splitlines():
        if fence_char:
            cm = FENCE_CLOSE_RE.match(line)
            if cm and cm.group(1)[0] == fence_char and len(cm.group(1)) >= fence_len:
                fence_char, fence_len = "", 0
            continue
        om = FENCE_OPEN_RE.match(line)
        if om:
            marker, tail = om.group(1), om.group(2)
            if not (marker[0] == "`" and "`" in tail):
                fence_char, fence_len = marker[0], len(marker)
                continue
        if scoped_sections and SECTION_HEADING_RE.match(line):
            section = "todo" if TODO_SEC_RE.match(line) else ("final-wave" if FINAL_SEC_RE.match(line) else "other")
            continue
        if scoped_sections and section == "other":
            continue
        cb = TOP_CHECKBOX_RE.match(line)
        if not cb:
            continue
        state, label = cb.group(1).lower(), cb.group(2).strip()
        if state == "x":
            checked += 1
        elif state == "~":
            blocked += 1
        else:
            unchecked += 1
            if not next_task:
                next_task = label[:120]
    return {"unchecked": unchecked, "checked": checked, "blocked": blocked, "total": unchecked + checked + blocked, "next_task": next_task}


def plan_counts(root: str, active_plan: Optional[str], worktree_path: Optional[str] = None) -> Optional[Dict[str, Union[str, int]]]:
    """Count top-level markdown checkboxes outside fenced blocks (matching `omo.js` `a_e`)."""
    if not isinstance(active_plan, str) or not active_plan.strip():
        return None
    plan_path = _resolve_plan_path(root, active_plan, worktree_path)
    if not plan_path:
        return None
    try:
        with open(plan_path, "r", encoding="utf-8", errors="ignore") as f:
            content = f.read()
    except OSError:
        return None
    counts = _parse_plan_checkboxes(content, scoped_sections=True)
    if int(counts["total"]) == 0:
        counts = _parse_plan_checkboxes(content, scoped_sections=False)
    counts["path"] = plan_path
    return counts


def persist_active_todos(conv_id: str, raw_json: str, raw_fallback: str = "", cwd: str = "", step_idx: int = -1, transcript_path: str = "") -> None:
    """Persist `update_steps` incomplete checklist items for Stop continuation and resume."""
    import todo_resume

    todo_resume.persist_todos(conv_id, raw_json, raw_fallback, cwd, step_idx, transcript_path)


def load_active_todos(conv_id: str, max_age_sec: int = 21600, transcript_path: str = "") -> List[Dict[str, str]]:
    """Return unfinished (`pending`/`in_progress`) steps for `conv_id` if fresh or in transcript."""
    import todo_resume

    return todo_resume.load_effective_todos(conv_id, transcript_path, max_age_sec)


def format_own_state_lines(snapshot: Dict[str, Union[Optional[StateNode], List[StateNode]]]) -> List[str]:
    """Format owned Goal Loop and Boulder lines for session-start or compaction resume."""
    lines: List[str] = []
    gl = snapshot.get("own_goal_loop")
    if isinstance(gl, dict):
        counts = gl.get("counts") if isinstance(gl.get("counts"), dict) else {}
        c_done = counts.get("complete", 0)
        lines.append(
            f"- Goal Loop (`{gl['session']}`, rev {gl['revision']}, {c_done}/{gl['total']} complete): "
            f"active `{gl['activeGoalId']}` — {gl['activeGoalTitle']}"
        )
        crit = gl.get("criteriaSummary")
        if isinstance(crit, list) and crit:
            lines.append(f"  - Criteria: {', '.join(str(x) for x in crit)}")
        if gl.get("whenToStop"):
            lines.append(f"  - Stop condition: {str(gl['whenToStop'])[:180]}")
        if int(gl.get("staleCount") or 0) > 0:
            lines.append(
                f"  - WARNING: {gl['staleCount']} passed criterion/criteria have stale treeSha (re-verify before checkpoint)."
            )
        recent = gl.get("recentLedger")
        if isinstance(recent, list) and recent:
            ev_txt = "; ".join(
                f"{e.get('kind')}({e.get('goalId') or '-'}:{e.get('status') or '-'})"
                for e in recent
                if isinstance(e, dict)
            )
            lines.append(f"  - Recent ledger: {ev_txt}")

    ob = snapshot.get("own_boulder")
    if isinstance(ob, dict):
        cnt = ob.get("counts") if isinstance(ob.get("counts"), dict) else {}
        lines.append(
            f"- Bound Boulder (`{ob['work_id']}` -> `{ob['plan_name']}`): "
            f"{cnt.get('unchecked', 0)} unchecked `- [ ]`, {cnt.get('checked', 0)} checked, {cnt.get('blocked', 0)} blocked"
        )
        recent_ex = ob.get("recentLedger")
        if isinstance(recent_ex, list) and recent_ex:
            ex_txt = "; ".join(
                f"{e.get('event')}(task={e.get('task') or '-'})" for e in recent_ex if isinstance(e, dict)
            )
            lines.append(f"  - Recent ulw-execute ledger: {ex_txt}")

    oc = snapshot.get("own_checkpoint")
    if isinstance(oc, dict) and str(oc.get("focus") or "").strip():
        br, hd = str(oc.get("git_branch") or ""), str(oc.get("git_head") or "")
        lines.append(f"- Saved Compaction Checkpoint{f' ({br}@{hd})' if (br or hd) else ''}: next focus -> {str(oc['focus'])[:240]}")
        if str(oc.get("summary") or "").strip(): lines.append(f"  - Summary: {str(oc['summary'])[:320]}")
        if isinstance(files := oc.get("files"), list) and files: lines.append("  - Key files: " + ", ".join(f"`{f}`" for f in files[:8]))
    return lines


def render_session_start_message(snapshot: Dict[str, Union[Optional[StateNode], List[StateNode]]], conv_id: str) -> Optional[str]:
    """Render session-start auto-resume and informational workspace notices."""
    own_lines = format_own_state_lines(snapshot)
    raw_notices = snapshot.get("workspace_notices")
    notices = raw_notices if isinstance(raw_notices, list) else []
    if not own_lines and not notices:
        return None

    parts: List[str] = []
    if own_lines:
        parts.append(
            f"[omo-native auto-resume] Active durable state detected for session `{conv_id}`. "
            "Continue directly from this saved state without re-planning from scratch:\n"
            + "\n".join(own_lines)
        )

    if notices:
        n_lines: List[str] = []
        for n in notices[:8]:
            if not isinstance(n, dict):
                continue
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
            elif t == "plan":
                n_lines.append(f"- Plan `.omo/plans/{n['file']}` has {n['unchecked']}/{n['total']} unchecked task(s).")
            elif t == "notepads":
                n_lines.append(f"- Accumulated learnings in `.omo/notepads/` ({n['count']} file(s): {n['sample']}).")
        if len(notices) > 8:
            n_lines.append(f"- ...and {len(notices) - 8} more item(s) under `.omo/`.")
        parts.append(
            "[omo-native workspace-state] Existing `.omo/` work detected in workspace "
            "(read `.omo/` directly — `.omo/` is often gitignored so default `rg`/`git` skips it; "
            "do NOT hijack or auto-resume unless the user explicitly asks):\n"
            + "\n".join(n_lines)
        )

    return "\n\n".join(parts)


def render_compaction_resume_message(
    snapshot: Dict[str, Union[Optional[StateNode], List[StateNode]]], conv_id: str, reason: str
) -> Optional[str]:
    """Render compaction or session-resume checkpoint message for active owned work."""
    own_lines = format_own_state_lines(snapshot)
    if not own_lines:
        return None
    return (
        f"[omo-native state-resume] ({reason}) Restoring durable state for session `{conv_id}`. "
        "Resume from this checkpoint without re-planning completed work:\n"
        + "\n".join(own_lines)
    )


def _is_ask_answer_generic(obj: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    if str(obj.get("status") or "").upper() not in ("DONE", "COMPLETED", "SUCCESS") or obj.get("error"):
        return False
    body = next((s for ln in str(obj.get("content") or "").splitlines() for s in (ln.strip(),) if s and not s.startswith(("Created At:", "Completed At:", "Duration:"))), "")
    return body.startswith("A1:") and bool(body[3:].strip())


def _load_turn_records(transcript_path: str) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    offset, raw_lines = transcript_scan.read_aligned_tail_lines(transcript_path, transcript_scan.STEP_INSPECT_TAIL_BYTES)
    def _collect(lines: List[bytes]) -> tuple[List[Dict[str, object]], bool]:  # noqa: OBJECT_OK
        out: List[Dict[str, object]] = []  # noqa: OBJECT_OK
        for obj in transcript_scan._iter_rev_dicts(lines):
            if str(obj.get("type") or "").upper() == "USER_INPUT" or str(obj.get("source") or "").upper() in ("USER", "USER_EXPLICIT"):
                return out, True
            out.append(obj)
        return out, False
    turn, found_user = _collect(raw_lines)
    if offset > 0 and not found_user:
        with open(transcript_path, "rb") as fh:
            turn, _ = _collect([ln for ln in fh if any(tok in ln for tok in (b"USER", b"PLANNER_RESPONSE", b"ask_question", b"GENERIC", b"TOOL"))])
    turn.reverse()
    return turn


def has_unanswered_question_or_abort(transcript_path: str) -> bool:
    """Return True if the latest turn ended with an aborted reply or unanswered `ask_question`."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return False
    try:
        turn_objs = _load_turn_records(transcript_path)
    except OSError:
        return False
    pending: List[tuple[str, Optional[int], Optional[int], int]] = []
    other_slots: set[int] = set()
    aborted = False
    for obj in turn_objs:
        typ, sidx = str(obj.get("type") or "").upper(), (obj.get("step_index") if isinstance(obj.get("step_index"), int) else None)
        if typ == "PLANNER_RESPONSE":
            aborted = obj.get("aborted") is True or str(obj.get("stopReason") or "").lower() == "aborted" or str(obj.get("status") or "").upper() in ("CANCELED", "CANCELLED")
            tcs = obj.get("tool_calls") if isinstance(obj.get("tool_calls"), list) else ()
            for pos, tc in enumerate(tcs):
                if isinstance(tc, dict) and tc.get("name") == "ask_question":
                    pending.append((str(tc.get("id") or ""), (sidx + pos + 1) if sidx is not None else None, sidx, len(tcs)))
                elif sidx is not None:
                    other_slots.add(sidx + pos + 1)
        elif "TOOL" in typ and pending and not (obj.get("error") or str(obj.get("status") or "").upper() in ("ERROR", "FAILED", "CANCELED", "CANCELLED", "PENDING", "RUNNING")):
            rtid = str(obj.get("tool_call_id") or obj.get("toolCallId") or "")
            if rtid:
                pending = [p for p in pending if p[0] != rtid]
            elif str(obj.get("name") or obj.get("toolName") or "") == "ask_question":
                idx = next((i for i, p in enumerate(pending) if not p[0]), -1)
                if idx >= 0:
                    pending.pop(idx)
        elif typ == "GENERIC" and pending and _is_ask_answer_generic(obj) and (sidx is None or sidx not in other_slots):
            rtid = str(obj.get("tool_call_id") or obj.get("toolCallId") or "")
            if rtid:
                pending = [p for p in pending if p[0] != rtid]
            else:
                idx = next((i for i, p in enumerate(pending) if sidx is not None and p[1] == sidx), -1)
                idx = idx if idx >= 0 else next((i for i, p in enumerate(pending) if p[3] <= 1 and (p[2] is None or sidx is None or sidx > p[2])), -1)
                if idx >= 0:
                    pending.pop(idx)
    return aborted or bool(pending)
