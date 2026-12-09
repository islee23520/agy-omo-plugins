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
        return None
    return [
        {"title": str(x.get("title")).strip()[:160], "status": str(x.get("status") or "pending").strip().lower()}
        for x in parsed
        if isinstance(x, dict) and str(x.get("title") or "").strip()
    ]


def _filter_incomplete(items: List[Dict[str, str]]) -> List[Dict[str, str]]:
    return [
        {"title": str(x.get("title") or ""), "status": str(x.get("status") or "pending")}
        for x in items
        if isinstance(x, dict) and str(x.get("title") or "").strip() and str(x.get("status") or "") in ACTIVE_STATES
    ]


def _cwd_todo_path(cwd: str) -> str:
    norm = os.path.normcase(os.path.realpath(cwd or HOME))
    key = hashlib.sha256(norm.encode("utf-8", errors="replace")).hexdigest()[:12]
    return os.path.join(hook_state.SURFACE_BASE, "_cwd_todos", f"{key}.json")


def _read_fresh_todo_rec(path: str, max_age_sec: int) -> Optional[Tuple[str, List[Dict[str, str]]]]:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            rec = json.load(f)
        ts = float(rec.get("ts") or 0.0) if isinstance(rec, dict) else 0.0
        if ts <= 0 or (time.time() - ts) > max_age_sec:
            return None
        items = json.loads(str(rec.get("incomplete_json") or ""))
        if not isinstance(items, list):
            return None
        return str(rec.get("convId") or ""), _filter_incomplete(items)
    except (OSError, ValueError, TypeError):
        return None


def persist_todos(conv_id: str, raw_json: str, raw_fallback: str = "", cwd: str = "") -> None:
    """Persist `update_steps` incomplete items per-session and per-workspace."""
    norm = parse_steps_payload(raw_json, raw_fallback)
    if norm is None:
        return
    inc = _filter_incomplete(norm)
    payload: Dict[str, hook_state.JsonScalar] = {
        "convId": conv_id, "incomplete_json": json.dumps(inc, ensure_ascii=False),
        "incomplete_count": len(inc), "total": len(norm), "ts": time.time(),
    }
    hook_state.write_turn_state(conv_id, "active_todos", payload)
    if cwd:
        hook_state.atomic_write_json(_cwd_todo_path(cwd), {**payload, "cwd": os.path.abspath(cwd)})


def _parse_json_lines_rev(raw_lines: List[bytes]):
    for raw_bytes in reversed(raw_lines):
        s = raw_bytes.strip()
        if not s.startswith(b"{"):
            continue
        try:
            obj = json.loads(s.decode("utf-8", errors="replace"))
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(obj, dict):
            yield obj


def _scan_lines_for_update_steps(raw_lines: List[bytes]) -> Optional[List[Dict[str, str]]]:
    for obj in _parse_json_lines_rev(raw_lines):
        if obj.get("type") != "PLANNER_RESPONSE" or not isinstance(obj.get("tool_calls"), list):
            continue
        for tc in reversed(obj["tool_calls"]):
            if isinstance(tc, dict) and tc.get("name") == "update_steps" and isinstance(tc.get("args"), dict):
                raw_steps = tc["args"].get("steps")
                norm = parse_steps_payload(json.dumps(raw_steps, ensure_ascii=False) if isinstance(raw_steps, list) else str(raw_steps or ""))
                if norm is not None:
                    return _filter_incomplete(norm)
    return None


def extract_latest_update_steps(transcript_path: str) -> Optional[List[Dict[str, str]]]:
    """Recover the latest `update_steps` incomplete items directly from `transcript.jsonl`."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return None
    try:
        offset, raw_lines = transcript_scan.read_aligned_tail_lines(transcript_path, transcript_scan.PRIOR_READ_TAIL_BYTES)
        hit = _scan_lines_for_update_steps(raw_lines)
        if hit is not None or offset == 0:
            return hit
        with open(transcript_path, "rb") as f:
            return _scan_lines_for_update_steps([line for line in f if b"update_steps" in line])
    except OSError:
        return None


def load_effective_todos(conv_id: str, transcript_path: str = "", max_age_sec: int = 21600) -> List[Dict[str, str]]:
    """Load fresh `active_todos`, falling back to `transcript.jsonl` when missing or expired."""
    fresh = _read_fresh_todo_rec(os.path.join(hook_state.conv_dir(conv_id), "active_todos.json"), max_age_sec)
    if fresh is not None:
        return fresh[1]
    rec = extract_latest_update_steps(transcript_path) if transcript_path else None
    if rec is None:
        return []
    hook_state.write_turn_state(conv_id, "active_todos", {
        "incomplete_json": json.dumps(rec, ensure_ascii=False), "incomplete_count": len(rec), "total": len(rec), "ts": time.time(),
    })
    return rec


def load_interrupted_cwd_todos(cwd: str, current_conv_id: str, max_age_sec: int = 86400) -> Optional[CwdTodoHit]:
    """Return unfinished todos from a prior session in `cwd` if fresh and distinct from `current_conv_id`."""
    hit = _read_fresh_todo_rec(_cwd_todo_path(cwd), max_age_sec)
    if not hit or hit[0] == current_conv_id or not hit[1]:
        return None
    return {"convId": hit[0], "items": hit[1], "count": len(hit[1])}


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
    for obj in _parse_json_lines_rev(raw_lines):
        if isinstance(obj.get("step_index"), int) and (
            str(obj.get("status") or "").upper() == "CANCELED"
            or "stopped due to server restart" in str(obj.get("content") or "").lower()
        ):
            return int(obj["step_index"])
    return -1


def consume_interrupted_resume(
    conv_id: str, transcript_path: str, state: StateMap, cur_ppid: Optional[int] = None
) -> str:
    """Detect whether the current invocation is resuming after an interrupt or `agy` process restart."""
    hit = False
    rec = hook_state.read_turn_state(conv_id, "interrupted")
    if isinstance(rec, dict) and rec.get("reason"):
        hook_state.write_turn_state(conv_id, "interrupted", {})
        hit = True
    c_step = _latest_interrupt_step(transcript_path)
    prev_c = state.get("lastInterruptedStep")
    if c_step >= 0 and (not isinstance(prev_c, int) or c_step > prev_c):
        state["lastInterruptedStep"] = c_step
        hit = True
    ppid = os.getppid() if cur_ppid is None else cur_ppid
    prev_ppid = state.get("lastParentPid")
    state["lastParentPid"] = ppid
    if isinstance(prev_ppid, int) and prev_ppid > 0 and ppid != prev_ppid:
        hit = True
    return "interrupt-resume" if hit else ""


def _parse_resume_conv_id(launch_args: List[str], cwd: str) -> Optional[str]:
    if any(a in ("-p", "--print", "--prompt", "-i", "--prompt-interactive", "--no-auto-resume") or str(a).startswith(("--prompt=", "--prompt-interactive=")) for a in launch_args):
        return None
    want_continue = False
    for idx, tok in enumerate(launch_args):
        if tok in ("-r", "--resume", "--conversation") and idx + 1 < len(launch_args):
            return str(launch_args[idx + 1]).strip() or None
        for pref in ("--resume=", "--conversation="):
            if str(tok).startswith(pref):
                return str(tok[len(pref) :]).strip() or None
        if tok in ("-c", "--continue"):
            want_continue = True
    if not want_continue:
        return None
    cwd_hit = _read_fresh_todo_rec(_cwd_todo_path(cwd), 86400)
    if cwd_hit and cwd_hit[0] and cwd_hit[1]:
        return cwd_hit[0]
    brain = os.path.join(HOME, ".gemini", "antigravity-cli", "brain")
    best_cid, best_mt = None, 0.0
    if os.path.isdir(brain):
        for entry in os.listdir(brain):
            tp = os.path.join(brain, entry, ".system_generated", "logs", "transcript.jsonl")
            if os.path.isfile(tp):
                mt = os.path.getmtime(tp)
                if mt > best_mt and (time.time() - mt) <= 86400:
                    best_mt, best_cid = mt, entry
    return best_cid


def _is_pid_alive(pid: PidValue) -> bool:
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 or os.name == "nt":
        return False
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def _is_session_interrupted(conv_id: str, transcript_path: str) -> bool:
    rec = hook_state.read_turn_state(conv_id, "interrupted")
    if (isinstance(rec, dict) and rec.get("reason")) or _latest_interrupt_step(transcript_path) >= 0:
        return True
    last_pid = resume.load_hook_state(resume.hook_state_path(conv_id)).get("lastParentPid")
    if _is_pid_alive(last_pid):
        return False
    pid_known_dead = os.name != "nt" and isinstance(last_pid, int) and not isinstance(last_pid, bool) and last_pid > 0
    if not transcript_path or not os.path.isfile(transcript_path):
        return False
    try:
        if not pid_known_dead and (time.time() - os.path.getmtime(transcript_path)) < 5.0:
            return False
        _, raw_lines = transcript_scan.read_aligned_tail_lines(transcript_path, 8192)
        for obj in _parse_json_lines_rev(raw_lines):
            return not (obj.get("type") == "PLANNER_RESPONSE" and not obj.get("tool_calls"))
    except OSError:
        return False
    return False


def resolve_auto_resume_prompt(launch_args: List[str], cwd: str) -> Optional[str]:
    """Return an auto-resume `-i` prompt for `agy-omo -c/-r` when interrupted todos/goals remain."""
    conv_id = _parse_resume_conv_id(launch_args, cwd)
    if not conv_id:
        return None
    tp = os.path.join(HOME, ".gemini", "antigravity-cli", "brain", conv_id, ".system_generated", "logs", "transcript.jsonl")
    todos = load_effective_todos(conv_id, tp)
    roots = resume.candidate_roots({"cwd": cwd})
    snap = resume.collect_resume_snapshot(roots, conv_id) if roots else {}
    has_own = bool(snap.get("own_goal_loop") or snap.get("own_boulder"))
    if not has_own and not (todos and _is_session_interrupted(conv_id, tp)):
        return None
    parts: List[str] = []
    if todos:
        parts.append(f"{len(todos)} unfinished update_steps item(s): " + "; ".join(f"[{t['status']}] {t['title'][:45]}" for t in todos[:3]))
    if snap.get("own_goal_loop"):
        parts.append("active ulw-loop goal")
    if snap.get("own_boulder"):
        parts.append("active bound boulder plan")
    return "[omo-native auto-resume] Resuming interrupted session (" + ", ".join(parts) + "). Continue executing the remaining steps immediately without asking."
