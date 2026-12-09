#!/usr/bin/env python3
"""Renderers for OmO Native auto-resume and compaction state messages."""
from __future__ import annotations

import ast
import json
import os
import re
import time
from typing import Dict, Final, List, Optional, Union

import hook_state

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


def persist_active_todos(conv_id: str, raw_json: str, raw_fallback: str = "") -> None:
    """Persist `update_steps` incomplete checklist items for Stop continuation and compaction resume."""
    parsed = None
    for cand in (raw_json, raw_fallback):
        text = (cand or "").strip()
        if not text:
            continue
        try:
            parsed = json.loads(text)
            break
        except (ValueError, TypeError):
            try:
                parsed = ast.literal_eval(text)
                break
            except (ValueError, SyntaxError):
                continue
    if not isinstance(parsed, list):
        return
    norm: List[Dict[str, str]] = []
    for item in parsed:
        if isinstance(item, dict) and str(item.get("title") or "").strip():
            norm.append({"title": str(item.get("title")).strip()[:160], "status": str(item.get("status") or "pending").strip().lower()})
    incomplete = [s for s in norm if s["status"] in ("pending", "in_progress")]
    hook_state.write_turn_state(conv_id, "active_todos", {"incomplete_json": json.dumps(incomplete, ensure_ascii=False), "incomplete_count": len(incomplete), "total": len(norm), "ts": time.time()})


def load_active_todos(conv_id: str, max_age_sec: int = 21600) -> List[Dict[str, str]]:
    """Return unfinished (`pending`/`in_progress`) steps for `conv_id` if fresh."""
    rec = hook_state.read_turn_state(conv_id, "active_todos")
    if not rec:
        return []
    try:
        ts = float(rec.get("ts") or 0.0)
    except (TypeError, ValueError):
        return []
    if ts <= 0 or (time.time() - ts) > max_age_sec:
        return []
    try:
        items = json.loads(str(rec.get("incomplete_json") or ""))
    except (ValueError, TypeError):
        return []
    if not isinstance(items, list):
        return []
    return [
        {"title": str(x.get("title") or ""), "status": str(x.get("status") or "pending")}
        for x in items
        if isinstance(x, dict) and str(x.get("title") or "").strip() and str(x.get("status") or "") in ("pending", "in_progress")
    ]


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
        if len(notices) > 8:
            n_lines.append(f"- ...and {len(notices) - 8} more item(s) under `.omo/`.")
        parts.append(
            "[omo-native workspace-state] Existing `.omo/` work detected in workspace "
            "(informational only — do NOT hijack or auto-resume unless the user explicitly asks):\n"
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
