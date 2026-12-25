#!/usr/bin/env python3
"""Durable `update_steps` todo recovery and interrupted-session auto-resume helpers."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import time
from typing import Dict, Final, List, Optional, Tuple, Union

import hook_state
import omo_state_resume as resume
import proc_liveness
import transcript_scan

HOME: Final[str] = os.path.expanduser("~")
ACTIVE_STATES: Final[frozenset[str]] = frozenset({"pending", "in_progress"})
INTERRUPT_STOP_REASONS: Final[frozenset[str]] = frozenset(
    {"USER_CANCELED", "ERROR", "MAX_INVOCATIONS", "MAX_FORCED_INVOCATIONS", "MAX_TOKEN_BUDGET_EXCEEDED"}
)
PidValue = Union[int, str, bool, float, None]
StateMap = Dict[str, Union[str, int, bool, List[str], Dict[str, str]]]
CwdTodoHit = Dict[str, Union[str, int, List[Dict[str, str]]]]


def parse_steps_payload(raw_json: str, raw_fallback: str = "") -> Optional[List[Dict[str, str]]]:
    """Parse serialized `update_steps` list into normalized `[{'title', 'status'}]` dicts."""
    parsed = None
    for text in (c.strip() for c in (raw_json, raw_fallback) if (c or "").strip()):
        for loader in (json.loads, ast.literal_eval):
            try:
                parsed = loader(text); break
            except (ValueError, TypeError, SyntaxError):
                continue
        if parsed is not None:
            break
    return [{"title": str(x.get("title")).strip()[:160], "status": str(x.get("status") or "pending").strip().lower()} for x in parsed if isinstance(x, dict) and str(x.get("title") or "").strip()] if isinstance(parsed, list) else None


def _filter_incomplete(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    return [{"title": str(x.get("title") or ""), "status": str(x.get("status") or "pending")} for x in items if isinstance(x, dict) and str(x.get("title") or "").strip() and str(x.get("status") or "") in ACTIVE_STATES]


def _cwd_todo_path(cwd: str) -> str:
    return os.path.join(hook_state.SURFACE_BASE, "_cwd_todos", f"{hashlib.sha256(os.path.normcase(os.path.realpath(cwd or HOME)).encode('utf-8', errors='replace')).hexdigest()[:12]}.json")


def _int_field(rec: Dict[str, object], key: str, default: int) -> int:  # noqa: OBJECT_OK
    val = rec.get(key)
    return int(val) if isinstance(val, int) and not isinstance(val, bool) else default


def _read_fresh_todo_rec(path: str, max_age_sec: int) -> Optional[Tuple[str, List[Dict[str, str]], float, int, int, int, str]]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            rec = json.load(f)
        ts = float(rec.get("ts") or 0.0) if isinstance(rec, dict) else 0.0
        items = json.loads(str(rec.get("incomplete_json") or "")) if (ts > 0 and (time.time() - ts) <= max_age_sec) else None
        return (str(rec.get("convId") or ""), _filter_incomplete(items), ts, _int_field(rec, "step_idx", -1), _int_field(rec, "call_pos", -1), _int_field(rec, "tr_size", -1), str(rec.get("cwd") or "")) if isinstance(items, list) else None
    except (OSError, ValueError, TypeError):
        return None


def _read_complete_lines(path: str, start: int = 0, skip_first: bool = False, needles: Optional[Tuple[bytes, ...]] = None) -> Tuple[List[Tuple[int, bytes]], int]:
    out: List[Tuple[int, bytes]] = []
    with open(path, "rb") as f:
        f.seek(start)
        if skip_first and not f.readline().endswith(b"\n"):
            return [], -1
        pos = f.tell()
        for ln in f:
            if not ln.endswith(b"\n"):
                break
            if needles is None or any(t in ln for t in needles):
                out.append((pos, ln))
            pos += len(ln)
    return out, pos


def _post_planner_cursor(transcript_path: str, step_idx: int, norm: List[Dict[str, str]]) -> Tuple[int, int, int]:
    if not transcript_path or not os.path.isfile(transcript_path):
        return step_idx, -1, -1
    try:
        size = os.path.getsize(transcript_path)
        start, last_end = max(0, size - transcript_scan.COMPACT_TAIL_BYTES), 0
        for sc_start, sc_skip in [(start, start > 0)] + ([(0, False)] if start > 0 else []):
            rows, end_pos = _read_complete_lines(transcript_path, sc_start, skip_first=sc_skip, needles=(b"update_steps",))
            last_end = end_pos if end_pos >= 0 else last_end
            for l_off, raw in reversed(rows):
                try:
                    o = json.loads(raw.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                tcs = o.get("tool_calls") if (isinstance(o, dict) and o.get("type") == "PLANNER_RESPONSE" and isinstance(o.get("tool_calls"), list)) else None
                p_step = int(o["step_index"]) if (tcs is not None and isinstance(o.get("step_index"), int)) else step_idx
                upos = [i for i, tc in enumerate(tcs) if isinstance(tc, dict) and tc.get("name") == "update_steps" and isinstance(tc.get("args"), dict)] if (tcs is not None and (step_idx < 0 or p_step <= step_idx <= p_step + len(tcs))) else []
                if upos:
                    slot = (step_idx - p_step - 1) if (step_idx > p_step) else -1
                    matched = slot if slot in upos else next((i for i in upos if parse_steps_payload(json.dumps(tcs[i]["args"].get("steps"), ensure_ascii=False) if isinstance(tcs[i]["args"].get("steps"), list) else str(tcs[i]["args"].get("steps") or "")) == norm), upos[0])
                    return p_step, matched, (l_off if matched < upos[-1] else (end_pos if end_pos >= 0 else l_off))
        return (step_idx if last_end >= size else -1), -1, last_end
    except OSError:
        return step_idx, -1, -1


def persist_todos(
    conv_id: str, raw_json: str, raw_fallback: str = "", cwd: str = "", step_idx: int = -1, transcript_path: str = ""
) -> None:
    """Persist `update_steps` incomplete items, step/call cursor, and complete-line transcript offset."""
    norm = parse_steps_payload(raw_json, raw_fallback)
    if norm is None:
        return
    eff_s = int(step_idx) if isinstance(step_idx, int) and not isinstance(step_idx, bool) else -1
    inc, (c_step, c_pos, tr_size), abs_cwd = _filter_incomplete(norm), _post_planner_cursor(transcript_path, eff_s, norm), (os.path.abspath(cwd) if cwd else "")
    payload: Dict[str, hook_state.JsonScalar] = {"convId": conv_id, "incomplete_json": json.dumps(inc, ensure_ascii=False), "incomplete_count": len(inc), "total": len(norm), "ts": time.time(), "step_idx": c_step, "call_pos": c_pos, "tr_size": tr_size, **({"cwd": abs_cwd} if abs_cwd else {})}
    hook_state.write_turn_state(conv_id, "active_todos", payload)
    if abs_cwd:
        hook_state.atomic_write_json(_cwd_todo_path(abs_cwd), payload)


def _is_errored_step(obj: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    if obj.get("error") or str(obj.get("status") or "").upper() in ("ERROR", "FAILED", "CANCELED", "CANCELLED"):
        return True
    return str(obj.get("type") or "").upper() == "GENERIC" and next((s for ln in str(obj.get("content") or "").splitlines() for s in (ln.strip(),) if s and not s.startswith(("Created At:", "Completed At:", "Duration:"))), "").startswith(("Error", "Failed", "Validation error"))


def _scan_lines_for_update_steps_checked(
    raw_lines: List[bytes], min_step: int = -1, min_pos: int = -1, require_step: bool = False, require_terminal: bool = False
) -> Optional[Tuple[int, int, List[Dict[str, str]], bool]]:
    objs, id_st, slot_st, saw_unresolved = list(transcript_scan._iter_rev_dicts(raw_lines)), {}, {}, False
    for o in objs:
        typ = str(o.get("type") or "").upper()
        if typ == "GENERIC" or "TOOL" in typ:
            tid, st = str(o.get("tool_call_id") or o.get("toolCallId") or ""), str(o.get("status") or "").upper()
            v = "bad" if _is_errored_step(o) else ("pend" if st in ("PENDING", "RUNNING") else ("ok" if st in ("DONE", "COMPLETED", "SUCCESS") else ""))
            if v and tid:
                id_st.setdefault(tid, v)
            elif v and isinstance(o.get("step_index"), int):
                slot_st.setdefault(int(o["step_index"]), v)
    for obj in objs:
        if obj.get("type") != "PLANNER_RESPONSE" or not isinstance(obj.get("tool_calls"), list) or _is_errored_step(obj):
            continue
        sidx = obj.get("step_index") if isinstance(obj.get("step_index"), int) else -1
        if min_step >= 0 and (sidx < min_step if min_pos >= 0 else sidx <= min_step) and (require_step or sidx >= 0):
            continue
        for pos, tc in reversed(list(enumerate(obj["tool_calls"]))):
            if not (isinstance(tc, dict) and tc.get("name") == "update_steps" and isinstance(tc.get("args"), dict)) or (min_step >= 0 and min_pos >= 0 and sidx == min_step and pos <= min_pos):
                continue
            tcid = str(tc.get("id") or "")
            eff_st = (id_st.get(tcid) if tcid else None) or (slot_st.get(sidx + pos + 1) if sidx >= 0 else None)
            if eff_st == "bad":
                continue
            if eff_st == "pend" or (require_terminal and eff_st != "ok"):
                saw_unresolved = True; continue
            raw_steps = tc["args"].get("steps")
            norm = parse_steps_payload(json.dumps(raw_steps, ensure_ascii=False) if isinstance(raw_steps, list) else str(raw_steps or ""))
            if norm is not None:
                return sidx, pos, _filter_incomplete(norm), saw_unresolved
    return None


def _extract_update_steps_with_step(
    transcript_path: str, min_offset: int = 0, min_step: int = -1, min_pos: int = -1, require_terminal: bool = False
) -> Optional[Tuple[int, int, List[Dict[str, str]], bool, int]]:
    if not transcript_path or not os.path.isfile(transcript_path):
        return None
    needles = (b"update_steps", b"ERROR", b"FAILED", b"PENDING", b"RUNNING", b"DONE", b"GENERIC", b"TOOL")
    try:
        size, req_step = os.path.getsize(transcript_path), ((min_step >= 0) if min_offset <= 0 else False)
        if min_offset > 0 and size <= min_offset:
            return None
        start = max(min_offset, size - transcript_scan.PRIOR_READ_TAIL_BYTES)
        rows, end_pos = _read_complete_lines(transcript_path, start, skip_first=(start > min_offset))
        hit = _scan_lines_for_update_steps_checked([ln for _, ln in rows], min_step=min_step, min_pos=min_pos, require_step=req_step, require_terminal=require_terminal) if end_pos >= 0 else None
        if (hit is not None and end_pos >= 0) or (start == min_offset and end_pos >= 0):
            return (*hit, end_pos) if hit is not None else None
        f_rows, f_end = _read_complete_lines(transcript_path, min_offset, skip_first=False, needles=needles)
        hit2 = _scan_lines_for_update_steps_checked([ln for _, ln in f_rows], min_step=min_step, min_pos=min_pos, require_step=req_step, require_terminal=require_terminal)
        return (*hit2, f_end) if hit2 is not None else None
    except OSError:
        return None


def extract_latest_update_steps(transcript_path: str) -> Optional[List[Dict[str, str]]]:
    """Recover the latest successful `update_steps` incomplete items directly from `transcript.jsonl`."""
    hit = _extract_update_steps_with_step(transcript_path)
    return hit[2] if hit is not None else None


def load_effective_todos(conv_id: str, transcript_path: str = "", max_age_sec: int = 21600) -> List[Dict[str, str]]:
    """Load fresh `active_todos`, reconciling against demonstrably newer terminal transcript updates."""
    fresh, min_off, min_step, min_pos, saved_cwd = _read_fresh_todo_rec(os.path.join(hook_state.conv_dir(conv_id), "active_todos.json"), max_age_sec), 0, -1, -1, ""
    if fresh is not None:
        _, items, _, rec_step, rec_pos, rec_size, saved_cwd = fresh
        try:
            if not transcript_path or not os.path.isfile(transcript_path) or (rec_size < 0 and rec_step < 0) or (rec_size >= 0 and os.path.getsize(transcript_path) <= rec_size):
                return items
        except OSError:
            return items
        min_off, min_step, min_pos = max(0, rec_size), rec_step, rec_pos
    hit = _extract_update_steps_with_step(transcript_path, min_offset=min_off, min_step=min_step, min_pos=min_pos, require_terminal=(fresh is not None)) if transcript_path else None
    if hit is None:
        return fresh[1] if fresh is not None else []
    tr_step, tr_pos, rec, has_pending, scanned_end = hit
    payload: Dict[str, hook_state.JsonScalar] = {"convId": conv_id, "incomplete_json": json.dumps(rec, ensure_ascii=False), "incomplete_count": len(rec), "total": len(rec), "ts": time.time(), "step_idx": tr_step, "call_pos": tr_pos, "tr_size": (min_off if has_pending else scanned_end), **({"cwd": saved_cwd} if saved_cwd else {})}
    hook_state.write_turn_state(conv_id, "active_todos", payload)
    if saved_cwd:
        hook_state.atomic_write_json(_cwd_todo_path(saved_cwd), payload)
    return rec


def load_interrupted_cwd_todos(cwd: str, current_conv_id: str, max_age_sec: int = 86400) -> Optional[CwdTodoHit]:
    """Return unfinished todos from a prior session in `cwd` if fresh and distinct from `current_conv_id`."""
    hit = _read_fresh_todo_rec(_cwd_todo_path(cwd), max_age_sec)
    return {"convId": hit[0], "items": hit[1], "count": len(hit[1])} if (hit and hit[0] != current_conv_id and hit[1]) else None


def mark_interrupted(conv_id: str, reason: str, step_num: int = 0) -> None:
    """Record an interrupted turn so the next invocation knows to resume unfinished work."""
    hook_state.write_turn_state(conv_id, "interrupted", {"reason": reason, "step": step_num, "ts": time.time()})


def _latest_interrupt_step(transcript_path: str) -> int:
    if not transcript_path or not os.path.isfile(transcript_path):
        return -1
    try:
        _, raw_lines = transcript_scan.read_aligned_tail_lines(transcript_path, transcript_scan.COMPACT_TAIL_BYTES)
    except OSError:
        return -1
    return next((int(o["step_index"]) for o in transcript_scan._iter_rev_dicts(raw_lines) if isinstance(o.get("step_index"), int) and (str(o.get("status") or "").upper() == "CANCELED" or "stopped due to server restart" in str(o.get("content") or "").lower())), -1)


def consume_interrupted_resume(
    conv_id: str, transcript_path: str, state: StateMap, cur_ppid: Optional[int] = None
) -> str:
    """Detect whether the current invocation is resuming after an interrupt or `agy` process restart."""
    hit, rec = False, hook_state.read_turn_state(conv_id, "interrupted")
    if isinstance(rec, dict) and rec.get("reason"):
        hook_state.write_turn_state(conv_id, "interrupted", {}); hit = True
    c_step, prev_c = _latest_interrupt_step(transcript_path), state.get("lastInterruptedStep")
    if c_step >= 0 and (not isinstance(prev_c, int) or c_step > prev_c):
        state["lastInterruptedStep"], hit = c_step, True
    ppid, prev_ppid = (os.getppid() if cur_ppid is None else cur_ppid), state.get("lastParentPid")
    state["lastParentPid"] = ppid
    return "interrupt-resume" if (hit or (isinstance(prev_ppid, int) and prev_ppid > 0 and ppid != prev_ppid)) else ""


def _parse_resume_conv_id(launch_args: List[str], cwd: str) -> Optional[str]:
    if any(a in ("-p", "--print", "--prompt", "-i", "--prompt-interactive", "--no-auto-resume") or str(a).startswith(("--prompt=", "--prompt-interactive=")) for a in launch_args):
        return None
    want_c = False
    for idx, tok in enumerate(launch_args):
        if tok in ("-r", "--resume", "--conversation") and idx + 1 < len(launch_args):
            return str(launch_args[idx + 1]).strip() or None
        pref_hit = next((str(tok[len(p):]).strip() for p in ("--resume=", "--conversation=") if str(tok).startswith(p)), None)
        if pref_hit is not None:
            return pref_hit or None
        want_c = want_c or tok in ("-c", "--continue")
    cwd_hit = _read_fresh_todo_rec(_cwd_todo_path(cwd), 86400) if want_c else None
    if cwd_hit and cwd_hit[0] and cwd_hit[1]:
        return cwd_hit[0]
    brain = os.path.join(HOME, ".gemini", "antigravity-cli", "brain")
    fresh = [(os.path.getmtime(tp), e) for e in (os.listdir(brain) if (want_c and os.path.isdir(brain)) else ()) for tp in (os.path.join(brain, e, ".system_generated", "logs", "transcript.jsonl"),) if os.path.isfile(tp) and (time.time() - os.path.getmtime(tp)) <= 86400]
    return max(fresh)[1] if fresh else None


def _is_pid_alive(pid: PidValue) -> bool:
    return proc_liveness.is_pid_alive(pid)


def _is_session_interrupted(conv_id: str, transcript_path: str) -> bool:
    rec = hook_state.read_turn_state(conv_id, "interrupted")
    if (isinstance(rec, dict) and rec.get("reason")) or _latest_interrupt_step(transcript_path) >= 0:
        return True
    last_pid = resume.load_hook_state(resume.hook_state_path(conv_id)).get("lastParentPid")
    if _is_pid_alive(last_pid) or not transcript_path or not os.path.isfile(transcript_path):
        return False
    pid_dead = isinstance(last_pid, int) and not isinstance(last_pid, bool) and last_pid > 0
    try:
        return False if (not pid_dead and (time.time() - os.path.getmtime(transcript_path)) < 5.0) else next((not (o.get("type") == "PLANNER_RESPONSE" and not o.get("tool_calls")) for o in transcript_scan._iter_rev_dicts(transcript_scan.read_aligned_tail_lines(transcript_path, 8192)[1])), False)
    except OSError:
        return False


def resolve_auto_resume_prompt(launch_args: List[str], cwd: str) -> Optional[str]:
    """Return an auto-resume `-i` prompt for `agy-omo -c/-r` when interrupted todos/goals remain."""
    conv_id = _parse_resume_conv_id(launch_args, cwd)
    tp = os.path.join(HOME, ".gemini", "antigravity-cli", "brain", conv_id, ".system_generated", "logs", "transcript.jsonl") if conv_id else ""
    todos, roots = (load_effective_todos(conv_id, tp), resume.candidate_roots({"cwd": cwd})) if conv_id else ([], [])
    snap = resume.collect_resume_snapshot(roots, conv_id) if (conv_id and roots) else {}
    if not conv_id or (not (snap.get("own_goal_loop") or snap.get("own_boulder")) and not (todos and _is_session_interrupted(conv_id, tp))):
        return None
    parts = ([f"{len(todos)} unfinished update_steps item(s): " + "; ".join(f"[{t['status']}] {t['title'][:45]}" for t in todos[:3])] if todos else []) + (["active ulw-loop goal"] if snap.get("own_goal_loop") else []) + (["active bound boulder plan"] if snap.get("own_boulder") else [])
    return "[omo-native auto-resume] Resuming interrupted session (" + ", ".join(parts) + "). Continue executing the remaining steps immediately without asking."
