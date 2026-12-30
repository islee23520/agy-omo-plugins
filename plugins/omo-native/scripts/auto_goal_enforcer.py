#!/usr/bin/env python3
"""Organic Auto-Goal & premature-stop continuation enforcer for `omo-native`."""
from __future__ import annotations

import datetime, json, os, re, time  # noqa: E401
from typing import Callable, Dict, Final, List, Optional, Set, Tuple, Union

import dori_handshake, hook_state, omo_state_resume as resume, stop_drivers, transcript_scan  # noqa: E401

AUTO_GOAL_ORIGIN: Final[str] = "auto_goal"
STOPPED_STATUSES: Final[frozenset[str]] = frozenset({"completed", "paused", "stopped"})
DEBT_ACTIVE_STATUSES: Final[frozenset[str]] = frozenset({"active", "paused"})

_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
_INLINE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)")
_BLOCKQUOTE_RE: Final[re.Pattern[str]] = re.compile(r"^\s*>.*$", re.MULTILINE)
_DOUBLE_QUOTE_RE: Final[re.Pattern[str]] = re.compile(r'"[^"\n]{1,300}"|\u201C[^\u201D\n]{1,300}\u201D')
_SINGLE_QUOTE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![\w'])'[^'\n]{1,300}'(?![\w])|\u2018[^\u2019\n]{1,300}\u2019|[\u300C\u300E][^\u300D\u300F\n]{1,300}[\u300D\u300F]"
)
_EN_TAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:\s+(?:of|the|remaining|next|rest|plan|steps?|tasks?|work|changes?|fix(?:es)?|verification|tests?|build|lint|pr|deploy\w*|now))*$",
    re.IGNORECASE,
)
_APOSTROPHE_TRANS: Final[Dict[int, int]] = str.maketrans("\u2019\u2018\u02bc", "'''")
_SEMANTIC_FIELDS: Final[Tuple[str, ...]] = ("driverStatus", "activeGoalId", "pauseReason", "manualStop", "manualStopEditStep", "goals", "trigger", "triggerWorkSig", "triggerEditStep", "editedPaths")
_CLAUSE_SPLIT_RE: Final[re.Pattern[str]] = re.compile(r"(?:[\n.!?。;]+|,\s*(?:but|however)\b)", re.IGNORECASE)
_NEGATED_APPROVAL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:no|without|not|never|doesn't|does\s+not|don't|do\s+not)\s+(?:(?:human|manual|your|explicit|user|further|additional)\s+)?(?:approval|confirmation|captcha|intervention|handoff|verification|login)\b(?:\s+(?:is\s+)?(?:required|needed))?|\b(?:(?:human|manual|your|explicit|user)\s+)?(?:approval|confirmation|captcha)\s+(?:is\s+)?not\s+(?:required|needed)\b|승인(?:이)?\s*(?:필요하지\s*않|불필요)",
    re.IGNORECASE,
)
_RESOLVED_PAST_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:fix(?:ed|ing)|resolv(?:ed|ing)|updat(?:ed|ing)|patch(?:ed|ing)|handl(?:ed|ing)|correct(?:ed|ing)|address(?:ed|ing)|eliminat(?:ed|ing)|prevent(?:ed|ing)|verif(?:ied|ying)|test(?:ed|ing)|add(?:ed|ing)\s+(?:(?:a|the)\s+)?(?:test|check|guard|handling)\s+(?:for|on))\s+(?:(?:the|a|an|this|that|all|any|some|my|our)\s+){0,2}|(?:수정했|해결했|고쳤|처리했|반영했|추가했|테스트했|검증했)\s*)$",
    re.IGNORECASE,
)
_REFUSAL_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:cannot|can't)\s+(?:bypass|circumvent|assist|help|proceed|continue|complete|perform|fulfill)\b|\b(?:refuse\s+to|unable\s+to\s+(?:proceed|continue))\b|\b(?:awaiting\s+(?:your\s+|human\s+|manual\s+)?(?:approval|confirmation)|(?:please\s+)?confirm\s+before\b|please\s+(?:approve|confirm)\b|(?:do|would|could|can|will)\s+you\s+(?:approve|confirm)\b|(?:need|require)s?\s+(?:your\s+|human\s+|manual\s+)?(?:approval|confirmation)\b|(?:need|ask(?:ing)?)\s+you\s+to\s+(?:approve|confirm)\b|\bapprove\b[^.!?]{0,60}\bbefore\s+(?:I\s+(?:can\s+)?)?(?:proceed|continu|deploy))|우회할\s*수\s*없|수동\s*(?:로그인|인증|확인|개입|승인)|승인을\s*기다|승인(?:해\s*주(?:세요|십시오|실|시겠|시기|시면|시길)|하시겠)|(?:진행|계속|도와드릴)\s*할?\s*수\s*없)",
    re.IGNORECASE,
)
_ERROR_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:blocked|gated|stopped|challenged)\s+by\s+(?:policy|security|waf|captcha|cloudflare|turnstile|auth|permission|access)\b|\b(?:(?:human|manual|your|explicit|user)\s+(?:intervention|handoff|verification|login|approval|confirmation)|approval|confirmation|captcha)\s+(?:is\s+)?(?:required|needed)\b|\b(?:terms\s+of\s+service|tos|access\s+denied|permission\s+denied|403\s+forbidden|unauthorized|(?:cloudflare|turnstile)\s+(?:captcha|challenge|waf|block\w*|gate|protection|403))\b|이용\s*약관|정책\s*위반|권한이\s*없|접근이?\s*(?:거부|차단)|승인(?:이)?\s*필요|캡차)",
    re.IGNORECASE,
)
_WORK_SIG_RE: Final[re.Pattern[str]] = re.compile(r"^(?:p:\d+:s:(-?\d+):o:(-?\d+):r:\d+|(-?\d+):(-?\d+))$")

WorkSigArg = Union[str, Callable[[], str]]
AllowFn = Callable[[str, str, str], bool]
StopPayload = Dict[str, Union[str, int, bool, List[str]]]


def _utc_now() -> str: return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
def _resolve_ws(work_sig: WorkSigArg) -> str: return work_sig() if callable(work_sig) else work_sig


def _parse_watermark(sig: str) -> Optional[Tuple[int, int]]:
    m = _WORK_SIG_RE.match((sig or "").strip())
    if not m: return None
    return (int(m.group(1)), int(m.group(2))) if m.group(1) is not None else (int(m.group(3)), int(m.group(4)))


def _has_watermark_advanced(cur_sig: str, trigger_sig: str) -> bool:
    cur, trig = _parse_watermark(cur_sig), _parse_watermark(trigger_sig)
    return cur is not None and trig is not None and cur[0] >= 0 and cur > trig


def _int_val(rec: Dict[str, object], key: str) -> int: return int(val) if isinstance(val := rec.get(key), int) and not isinstance(val, bool) else 0  # noqa: OBJECT_OK
def _str_list(raw: object) -> List[str]: return [str(p) for p in raw if isinstance(p, str) and p.strip()] if isinstance(raw, list) else []  # noqa: OBJECT_OK
def _goals_path(root: str, conv_id: str) -> str: return os.path.join(root, ".omo", "ulw-loop", resume.safe_name(conv_id), "goals.json")


def _read_json_dict(path: str) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh: data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError): return None


def _semantic_fingerprint(doc: Dict[str, object]) -> str:  # noqa: OBJECT_OK
    snap = {k: (doc.get(k) or []) if k == "editedPaths" else doc.get(k) for k in _SEMANTIC_FIELDS}
    return json.dumps(snap, sort_keys=True, ensure_ascii=False)


def _write_goals_doc(gp: str, doc: Dict[str, object], prev_fp: Optional[str] = None) -> bool:  # noqa: OBJECT_OK
    if prev_fp is None and os.path.isfile(gp) and isinstance(ex := _read_json_dict(gp), dict) and _is_auto_goal_doc(ex): prev_fp = _semantic_fingerprint(ex)
    if prev_fp is not None and _is_auto_goal_doc(doc) and _semantic_fingerprint(doc) == prev_fp: return True
    try: hook_state.atomic_write_text(gp, json.dumps(doc, indent=2, ensure_ascii=False) + "\n"); return True
    except OSError: return False


def _find_session_goals(roots: List[str], conv_id: str) -> Optional[Tuple[str, str, Dict[str, object]]]:  # noqa: OBJECT_OK
    for root in roots:
        if os.path.isfile(gp := _goals_path(root, conv_id)): return root, gp, (_read_json_dict(gp) or {})
    return None


def _is_auto_goal_doc(doc: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    return str(doc.get("origin") or "").strip().lower() == AUTO_GOAL_ORIGIN


def _strip_quoted_code(text: str) -> str:
    cleaned = _BLOCKQUOTE_RE.sub(" ", _INLINE_CODE_RE.sub(" ", _FENCE_RE.sub(" ", text)))
    return _SINGLE_QUOTE_RE.sub(" ", _DOUBLE_QUOTE_RE.sub(" ", cleaned))


def _has_routine_deferral(prose: str) -> bool:
    if not prose: return False
    cleaned = _strip_quoted_code(re.sub(r"\\\r?\n", "", prose))
    if not cleaned.strip() or not stop_drivers._ROUTINE_CTX_RE.search(cleaned): return False
    tail = cleaned[-400:].strip().rstrip("*`\"')> ")
    sents = [s.strip().strip("*`\"'() ") for s in re.split(r"[\n.!?。]+", tail) if s.strip().strip("*`\"'() ")]
    last_sent = sents[-1] if sents else ""
    if not last_sent: return False
    if stop_drivers._KO_DEFER_RE.fullmatch(last_sent) or stop_drivers._EN_DEFER_RE.fullmatch(last_sent): return True
    m_ko = stop_drivers._KO_DEFER_RE.search(last_sent)
    if m_ko is not None and m_ko.end() == len(last_sent): return True
    m_en = stop_drivers._EN_DEFER_RE.search(last_sent)
    return bool(m_en is not None and _EN_TAIL_RE.fullmatch(last_sent[m_en.end():]) and len(last_sent) <= 160)


def is_genuine_refusal_or_approval(text: str) -> bool:
    """Return True only for active refusals, blockers, or explicit approval requests outside code/quotes."""
    if not text: return False
    cleaned = _strip_quoted_code(re.sub(r"\\\r?\n", "", text).translate(_APOSTROPHE_TRANS))
    for clause in _CLAUSE_SPLIT_RE.split(cleaned):
        s = _NEGATED_APPROVAL_RE.sub(" ", clause).strip()
        if not s: continue
        if _REFUSAL_BLOCK_RE.search(s) or any(not _RESOLVED_PAST_RE.search(s[:m.start()]) for m in _ERROR_BLOCK_RE.finditer(s)): return True
    return False


def _has_defer_suppressor(prose: str) -> bool:
    if not prose: return False
    unwrapped = _FENCE_RE.sub(" ", re.sub(r"\\\r?\n", "", prose)).translate(_APOSTROPHE_TRANS)
    return bool(stop_drivers._DEFER_BLOCK_RE.search(unwrapped))


def _pause_doc(gp: str, doc: Dict[str, object], reason: str, edit_step: int = 0, work_sig: str = "") -> bool:  # noqa: OBJECT_OK
    new_step, prev_ws = max(_int_val(doc, "triggerEditStep"), max(0, int(edit_step))), str(doc.get("triggerWorkSig") or "")
    new_ws = work_sig if (work_sig and (not prev_ws or _has_watermark_advanced(work_sig, prev_ws))) else prev_ws
    if str(doc.get("driverStatus") or "").strip().lower() == "paused" and str(doc.get("pauseReason") or "") == reason and _int_val(doc, "triggerEditStep") == new_step and prev_ws == new_ws: return False
    prev_fp = _semantic_fingerprint(doc)
    doc["driverStatus"], doc["pauseReason"], doc["triggerEditStep"], doc["triggerWorkSig"] = "paused", reason, new_step, new_ws
    if _semantic_fingerprint(doc) == prev_fp: return False
    doc["revision"], doc["updatedAt"] = _int_val(doc, "revision") + 1, _utc_now()
    return _write_goals_doc(gp, doc, prev_fp=prev_fp)


def pause_active_auto_goal_if_any(roots: List[str], conv_id: str, reason: str = "paused") -> bool:
    """Pause any active `origin: 'auto_goal'` `goals.json` without touching user-created goals."""
    if not roots or not conv_id: return False
    hit = _find_session_goals(roots, conv_id)
    if hit is None or not _is_auto_goal_doc(hit[2]): return False
    if str(hit[2].get("driverStatus") or "").strip().lower() in STOPPED_STATUSES: return False
    return _pause_doc(hit[1], hit[2], reason)


def maybe_reset_edit_verify_state(roots: List[str], conv_id: str) -> bool:
    """Reset `edit_verify_state` unless an active/paused auto-goal holds unverified edit debt."""
    if not conv_id: return False
    ev = hook_state.read_turn_state(conv_id, "edit_verify_state") or {}
    code_edit, last_ver = _int_val(ev, "code_edit_step"), _int_val(ev, "last_verified_step")
    if code_edit > 0 and code_edit > last_ver and roots:
        hit = _find_session_goals(roots, conv_id)
        if hit is not None and _is_auto_goal_doc(hit[2]) and str(hit[2].get("driverStatus") or "").strip().lower() in DEBT_ACTIVE_STATUSES:
            return False
    hook_state.write_turn_state(conv_id, "edit_verify_state", {})
    return True


def _todos_moved_terminal(conv_id: str, doc: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    rec = hook_state.read_turn_state(conv_id, "active_todos")
    if not isinstance(rec, dict): return False
    try:
        rec_ts, trig_ts = float(rec.get("ts") or 0.0), float(doc.get("triggerTs") or 0.0)
    except (TypeError, ValueError):
        return False
    return _int_val(rec, "total") > 0 and _int_val(rec, "incomplete_count") == 0 and rec_ts > trig_ts


def _complete_auto_goal(gp: str, doc: Dict[str, object], reason: str) -> None:  # noqa: OBJECT_OK
    prev_fp = _semantic_fingerprint(doc)
    now = _utc_now()
    doc["driverStatus"] = "completed"
    doc["aggregateCompletion"] = {"status": "complete", "completedAt": now, "reason": reason}
    doc.pop("pauseReason", None)
    for g in (doc.get("goals") if isinstance(doc.get("goals"), list) else ()):
        if isinstance(g, dict):
            g["status"] = "completed"
            for c in (g.get("successCriteria") if isinstance(g.get("successCriteria"), list) else ()):
                if isinstance(c, dict) and c.get("status") == "pending":
                    c["status"], c["capturedAt"] = "pass", now
    if _semantic_fingerprint(doc) == prev_fp:
        return
    doc["revision"], doc["updatedAt"] = _int_val(doc, "revision") + 1, now
    _write_goals_doc(gp, doc, prev_fp=prev_fp)


def _build_auto_goal_doc(
    conv_id: str, trigger: str, work_sig: str, edited_paths: List[str], prev: Optional[Dict[str, object]] = None, edit_step: int = 0  # noqa: OBJECT_OK
) -> Dict[str, object]:  # noqa: OBJECT_OK
    now, names = _utc_now(), ", ".join(os.path.basename(p) for p in edited_paths[-3:] if p)
    title = (f"Verify edited code ({names})" if names else "Verify edited code before stopping") if trigger == "unverified_edit" else "Finish remaining work and verify completion"
    scenario = "Run relevant test/lint/build/typecheck checks on modified files and observe exit code 0" if trigger == "unverified_edit" else "Complete remaining steps and observe verification output"
    crit = {"id": "C001", "scenario": scenario, "userModel": "happy", "expectedEvidence": "Observed passing verification command or completed step output", "essential": True, "capturedEvidence": None, "status": "pending", "capturedAt": None, "artifacts": [], "treeSha": None, "stale": False}
    return {
        "version": 1, "session": conv_id, "origin": AUTO_GOAL_ORIGIN, "trigger": trigger,
        "triggerWorkSig": work_sig, "triggerEditStep": max(0, int(edit_step)), "triggerTs": time.time(), "driverStatus": "active",
        "editedPaths": list(edited_paths[-8:]),
        "revision": (_int_val(prev, "revision") if isinstance(prev, dict) else 0) + 1,
        "createdAt": str(prev.get("createdAt") or now) if isinstance(prev, dict) else now,
        "updatedAt": now, "activeGoalId": "G001",
        "whenToStop": "All edited code is verified by a passing check and no routine work remains",
        "goals": [{"id": "G001", "title": title, "status": "in_progress", "successCriteria": [crit]}],
    }


def _continue_decision(trigger: str, edited_paths: List[str]) -> Dict[str, str]:
    if trigger == "unverified_edit":
        names = ", ".join(os.path.basename(p) for p in edited_paths[-4:] if p)
        note = f" ({names})" if names else ""
        return {"decision": "continue", "reason": f"[omo-native auto-goal] Unverified code edit detected{note}. Register/sync remaining checklist via `update_steps`, finish remaining work, and run verification checks (test/lint/build/typecheck) observing exit code 0 before stopping."}
    return {"decision": "continue", "reason": "[omo-native auto-goal] Routine continuation deferral detected. Do not pause to ask permission for routine next steps — register/sync remaining checklist via `update_steps`, finish remaining work, and run verification before stopping."}


def evaluate_auto_goal(
    roots: List[str], conv_id: str, payload: StopPayload, work_sig: WorkSigArg, allow_continue: AllowFn, dis_hooks: Set[str]
) -> Optional[Dict[str, str]]:
    """Evaluate organic auto-goal promotion, continuation, completion, or abstention."""
    if not roots or not conv_id: return None
    hit = _find_session_goals(roots, conv_id)
    if hit is not None and not _is_auto_goal_doc(hit[2]): return None
    gp = hit[1] if hit is not None else _goals_path(roots[0], conv_id)
    doc = hit[2] if hit is not None else None
    is_active = bool(doc is not None and str(doc.get("driverStatus") or "").strip().lower() not in STOPPED_STATUSES)

    ev = hook_state.read_turn_state(conv_id, "edit_verify_state") or {}
    code_edit, last_ver = _int_val(ev, "code_edit_step"), _int_val(ev, "last_verified_step")
    if code_edit > 0 and code_edit > last_ver and (tpath := str(payload.get("transcriptPath") or "")):
        for r in reversed(hook_state.load_receipts(conv_id)):
            sidx = r.get("stepIdx")
            if r.get("kind") != "check" or r.get("errored") or not isinstance(sidx, int) or sidx < code_edit or not any(c in ("test", "lint", "build", "typecheck") for c in (r.get("categories") or [])): continue
            bg = str(r.get("bgTaskId") or "").strip()
            if bg: ok = transcript_scan.inspect_bg_task_outcome(tpath, bg) is None
            else:
                t_err, t_bg, t_ok, _ = transcript_scan.inspect_step_verification(tpath, sidx)
                ok = (transcript_scan.inspect_bg_task_outcome(tpath, t_bg) is None) if (t_bg and not t_err) else (not t_err and t_ok)
            if ok: last_ver = max(last_ver, sidx); __import__("hook_post_tool").update_edit_verify_state(conv_id, last_ver, verified_success=True); break
    if "auto-goal" in dis_hooks or not dori_handshake.is_interactive_session(payload):
        if is_active and doc is not None: _pause_doc(gp, doc, "disabled_or_non_interactive", edit_step=code_edit, work_sig=_resolve_ws(work_sig))
        return None

    has_unverified_edit, edited_paths = (code_edit > 0 and code_edit > last_ver), _str_list(ev.get("edited_paths"))
    prose = transcript_scan.extract_assistant_prose(payload)
    has_genuine_blocker = is_genuine_refusal_or_approval(prose)
    if has_genuine_blocker:
        if is_active and doc is not None: _pause_doc(gp, doc, "blocked_or_refusal", edit_step=code_edit, work_sig=_resolve_ws(work_sig))
        return None
    has_deferral = _has_routine_deferral(prose) and not _has_defer_suppressor(prose)

    if is_active and doc is not None:
        trig = str(doc.get("trigger") or "unverified_edit")
        if trig == "unverified_edit" and code_edit > 0 and last_ver >= code_edit and not has_deferral:
            _complete_auto_goal(gp, doc, "verified_after_edit"); return None
        if trig == "routine_deferral":
            ws_now = _resolve_ws(work_sig)
            work_adv = _has_watermark_advanced(ws_now, str(doc.get("triggerWorkSig") or ""))
            if (work_adv or _todos_moved_terminal(conv_id, doc)) and not has_deferral and not has_unverified_edit:
                _complete_auto_goal(gp, doc, "post_trigger_work_verified"); return None

    if is_active and doc is not None:
        eff_trig = "unverified_edit" if has_unverified_edit else ("routine_deferral" if has_deferral else str(doc.get("trigger") or "routine_deferral"))
        ws_now = _resolve_ws(work_sig)
        if not allow_continue(conv_id, "auto-goal", f"{eff_trig}:e{code_edit}:v{last_ver}:{ws_now}"):
            _pause_doc(gp, doc, "anti_spin_cap"); return None
        if (eff_trig != doc.get("trigger") or (eff_trig == "unverified_edit" and _int_val(doc, "triggerEditStep") < code_edit)) and not _write_goals_doc(gp, _build_auto_goal_doc(conv_id, eff_trig, ws_now, edited_paths, doc, edit_step=code_edit), prev_fp=_semantic_fingerprint(doc)):
            return None
        return _continue_decision(eff_trig, edited_paths)

    st_low = str(doc.get("driverStatus") or "").strip().lower() if isinstance(doc, dict) else ""
    manual_stop = isinstance(doc, dict) and (bool(doc.get("manualStop")) or (st_low in ("completed", "stopped")) or (st_low == "paused" and not str(doc.get("pauseReason") or "").strip()))
    stop_wm = max(_int_val(doc, "triggerEditStep"), _int_val(doc, "manualStopEditStep")) if isinstance(doc, dict) else 0
    if has_deferral:
        ws_now, mstop_ts = _resolve_ws(work_sig), (float(doc["manualStopAt"]) if (isinstance(doc, dict) and isinstance(doc.get("manualStopAt"), (int, float)) and not isinstance(doc.get("manualStopAt"), bool)) else 0.0)
        cur_wm, post_stop = _parse_watermark(ws_now), (code_edit > stop_wm or (mstop_ts > 0.0 and any(r.get("kind") == "edit" and float(r.get("ts") or 0.0) > mstop_ts for r in hook_state.load_receipts(conv_id))))
        if manual_stop and not post_stop and (bool(doc.get("manualStop")) or not _has_watermark_advanced(ws_now, str(doc.get("triggerWorkSig") or "")) or (cur_wm is not None and stop_wm > 0 and cur_wm[0] <= stop_wm)): return None
        new_trig = "routine_deferral"
    elif has_unverified_edit:
        if manual_stop and stop_wm >= code_edit: return None
        new_trig = "unverified_edit"
    else:
        if doc is not None and str(doc.get("driverStatus") or "").strip().lower() == "paused" and str(doc.get("trigger") or "") == "unverified_edit" and code_edit > 0 and last_ver >= code_edit:
            _complete_auto_goal(gp, doc, "verified_after_pause")
        return None

    ws_now = _resolve_ws(work_sig)
    if not allow_continue(conv_id, "auto-goal", f"{new_trig}:e{code_edit}:v{last_ver}:{ws_now}"): return None
    prev_fp = _semantic_fingerprint(doc) if doc is not None else None
    if not _write_goals_doc(gp, _build_auto_goal_doc(conv_id, new_trig, ws_now, edited_paths, doc, edit_step=code_edit), prev_fp=prev_fp): return None
    return _continue_decision(new_trig, edited_paths)
