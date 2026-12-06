#!/usr/bin/env python3
"""Renderers for OmO Native auto-resume and compaction state messages."""
from __future__ import annotations

from typing import Dict, List, Optional, Union

StateNode = Dict[str, Union[str, int, List[str], Dict[str, Union[str, int]]]]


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
