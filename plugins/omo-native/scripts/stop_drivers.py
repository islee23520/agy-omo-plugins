#!/usr/bin/env python3
"""Active-work Stop continuation drivers: monotonic tool watermark, DAG runs, `hc` lanes, and `ulw` deferral."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Callable, Dict, Final, List, Optional, Tuple, Union

import hook_state
import transcript_scan

ACTIVE_WORK_TTL_SEC: Final[int] = 1800
FUTURE_SKEW_SEC: Final[float] = 60.0
MAX_DAG_FILES_SCAN: Final[int] = 200
MAX_DAG_FILE_BYTES: Final[int] = 2 * 1024 * 1024
TERMINAL_DAG_STATUSES: Final[frozenset[str]] = frozenset(
    {"paused", "superseded", "completed", "done", "failed", "error", "cancelled", "canceled"}
)
TERMINAL_LANE_STATUSES: Final[frozenset[str]] = frozenset(
    {"done", "completed", "failed", "blocked", "idle", "killed", "removed", "stopped", "cancelled", "canceled"}
)

_DEFER_BLOCK_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"방식|어떻게|어떤|어느|중\s*(?:어느|어떤|무엇|하나)|선택|고르|A안|B안|옵션\s*[12]|또는|아니면|"
    r"추가로|추가\s*작업|다른\s*작업|더\s*(?:필요|도와|수정)|(?:작업|변경|수정)(?:을|이)?\s*(?:모두\s*)?완료|"
    r"영구|삭제|초기화|덮어쓰|되돌릴\s*수\s*없|복구\s*불가|승인|강제\s*푸시|프로덕션|운영\s*(?:서버|DB|환경)|비밀번호|토큰|인증|인증서|로그인|권한|개인\s*키|"
    r"which|what\s+(?:approach|method|way|option|style|format)|how\s+(?:should|would)|please\s+choose|prefer|\bor\b|"
    r"all\s+(?:requested\s+)?(?:changes|tasks|steps|work)\s+(?:are|is)\s+(?:complete|done|finished)|"
    r"new\s+feature|anything\s+else|something\s+else|further\s+(?:changes|help|assistance)|"
    r"permanently|erase|wipe|destroy|overwrite|truncate|irreversible|cannot\s+be\s+undone|destructive|approv(?:e|al)|confirm(?:ation)?|"
    r"force[- ]?push|--force\b|git\s+clean\b|git\s+reset\b|delete|\bdrop\b|\brm\s+(?:[^\n;|&]*\s)?(?:-[a-zA-Z]*[rf][a-zA-Z]*|--recursive|--force)\b|kubectl\s+delete|terraform\s+destroy|reset\s+--hard|\bproduction\b|\bprod\b|staging|"
    r"credential|password|secret|token|(?:api|private|ssh|access|signing)[- ]?key|certificate|oauth|login|sign[- ]?in|\bauth\b|2fa|\botp\b|captcha"
    r")",
    re.IGNORECASE,
)
_ROUTINE_CTX_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:"
    r"이어서|계속|남은|다음\s*단계|반영|구현|수정|검증|테스트|빌드|린트|배포|리뷰|머지|커밋|푸시|\bPR\b|\bCI\b|"
    r"remaining|next\s+step|rest\s+of|implement\w*|refactor\w*|verif(?:y|ication)|tests?|build|lint|pull\s+request|commit|plan|steps?|tasks?|fix(?:es|ing)?"
    r")",
    re.IGNORECASE,
)
_KO_DEFER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?:(?:이어서|계속|바로|이제|다음\s*단계(?:로|를)?)\s*)?(?:진행|계속)|(?:이어서|계속)\s*(?:반영|작업|실행|처리))"
    r"\s*(?:할까요|해\s*볼까요|해도\s*될까요|해\s*드릴까요)"
)
_EN_DEFER_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?:shall|should)\s+i|(?:would\s+you\s+like|do\s+you\s+want|want)\s+me\s+to|ready\s+for\s+me\s+to)\s+"
    r"(?:continue|proceed|go\s+ahead|keep\s+going|carry\s+on)"
    r"(?:\s+(?:with\s+(?:the\s+)?(?:remaining|next|rest|plan|steps?|tasks?|fix|verification|tests?|pr|deploy\w*)|now))?",
    re.IGNORECASE,
)

AllowFn = Callable[[str, str, str], bool]
StopPayload = Dict[str, Union[str, int, bool, List[str]]]


def bump_tool_watermark(conv_id: str, step_idx: int = -1) -> None:
    """Monotonically advance per-turn PostToolUse watermark via `hook_state`."""
    if conv_id:
        hook_state.bump_tool_watermark(conv_id, step_idx)


def _scan_turn_tool_highwater(transcript_path: str) -> Tuple[int, int]:
    if not transcript_path or not os.path.isfile(transcript_path):
        return -1, -1
    try:
        offset, raw_lines = transcript_scan.read_aligned_tail_lines(transcript_path, transcript_scan.STEP_INSPECT_TAIL_BYTES)
    except OSError:
        return -1, -1
    positioned, pos = [], offset
    for raw_bytes in raw_lines:
        line_pos, pos, s = pos, pos + len(raw_bytes), raw_bytes.strip()
        if s.startswith(b"{"):
            try:
                obj = json.loads(s.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(obj, dict):
                positioned.append((line_pos, obj))
    for line_pos, obj in reversed(positioned):
        typ, src = str(obj.get("type") or "").upper(), str(obj.get("source") or "").upper()
        if typ == "USER_INPUT" or src in ("USER", "USER_EXPLICIT"):
            break
        tcs = obj.get("tool_calls")
        if typ == "PLANNER_RESPONSE" and isinstance(tcs, list) and tcs:
            sidx = obj.get("step_index")
            return (sidx if isinstance(sidx, int) else -1), line_pos
    return -1, -1


def _int_opt(rec: Dict[str, hook_state.JsonScalar], key: str, default: int = -1) -> int:
    val = rec.get(key)
    return int(val) if isinstance(val, int) and not isinstance(val, bool) else default


def reset_tool_watermark(conv_id: str) -> None:
    """Clear lock-free `wm/` markers and `turn_tool_wm.json` on a new user turn."""
    wm_dir = os.path.join(hook_state.conv_dir(conv_id), "wm")
    for name in (os.listdir(wm_dir) if os.path.isdir(wm_dir) else ()):
        if name.endswith(".wm"):
            try:
                os.unlink(os.path.join(wm_dir, name))
            except FileNotFoundError:
                continue
    hook_state.write_turn_state(conv_id, "turn_tool_wm", {})


def _read_wm_dir(conv_id: str) -> Tuple[int, int]:
    wm_dir, cnt, max_step = os.path.join(hook_state.conv_dir(conv_id), "wm"), 0, -1
    try:
        for name in os.listdir(wm_dir):
            if name.endswith(".wm"):
                cnt += 1
                head = name.split("_", 1)[0]
                max_step = max(max_step, int(head)) if head.isdigit() else max_step
    except OSError:
        return 0, -1
    return cnt, max_step


def latest_tool_progress(conv_id: str, transcript_path: str = "") -> str:
    """Return a lock-free monotonic per-turn tool/receipt fingerprint invariant to text-only replies and window slides."""
    post_cnt, wm_step = _read_wm_dir(conv_id)
    prev = hook_state.read_turn_state(conv_id, "turn_tool_wm") or {}
    prev_step, prev_off = _int_opt(prev, "max_step", -1), _int_opt(prev, "max_off", -1)
    sc_step, sc_off = _scan_turn_tool_highwater(transcript_path)
    max_step, max_off = max(prev_step, wm_step, sc_step), max(prev_off, sc_off)
    if max_step > prev_step or max_off > prev_off:
        try:
            hook_state.write_turn_state(conv_id, "turn_tool_wm", {"max_step": max_step, "max_off": max_off})
        except OSError as exc:
            sys.stderr.write(f"warning: tool watermark write: {exc}\n")
    rec_dir = os.path.join(hook_state.conv_dir(conv_id), "receipts")
    try:
        rc_count = sum(1 for name in os.listdir(rec_dir) if name.endswith(".json"))
    except OSError:
        rc_count = 0
    return f"p:{post_cnt}:s:{max_step}:o:{max_off}:r:{rc_count}"


def _owner_matches(raw_owner: object, conv_id: str) -> bool:  # noqa: OBJECT_OK
    owner = str(raw_owner or "").strip()
    return bool(owner) and owner in (conv_id, f"agy:{conv_id}")


def _is_fresh_ts(ts: float, now: float) -> bool:
    age = now - ts
    return ts > 0.0 and -FUTURE_SKEW_SEC <= age <= ACTIVE_WORK_TTL_SEC


def check_dag_runs(
    roots: List[str], conv_id: str, work_sig: str, allow_fn: AllowFn
) -> Tuple[bool, Optional[Dict[str, str]]]:
    """Continue Stop if this conversation owns a fresh, non-terminal `.omo/dags/runs/*.json` with active nodes."""
    now = time.time()
    candidates: List[Tuple[float, str]] = []
    for root in roots:
        runs_dir = os.path.join(root, ".omo", "dags", "runs")
        if not os.path.isdir(runs_dir):
            continue
        try:
            for name in os.listdir(runs_dir):
                if not name.endswith(".json"):
                    continue
                fpath = os.path.join(runs_dir, name)
                try:
                    st = os.stat(fpath)
                except OSError:
                    continue
                if st.st_size <= MAX_DAG_FILE_BYTES and _is_fresh_ts(st.st_mtime, now):
                    candidates.append((st.st_mtime, fpath))
        except OSError:
            continue

    candidates.sort(key=lambda item: item[0], reverse=True)
    for _, fpath in candidates[:MAX_DAG_FILES_SCAN]:
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                doc = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        if not _owner_matches(doc.get("conv_id") or doc.get("conversation_id") or doc.get("session_id"), conv_id):
            continue
        if str(doc.get("status") or "").strip().lower() in TERMINAL_DAG_STATUSES or doc.get("budget_exceeded") is True:
            continue
        nodes = doc.get("nodes")
        if not isinstance(nodes, dict) or not nodes:
            continue
        running = sorted(str(nid) for nid, ent in nodes.items() if isinstance(ent, dict) and str(ent.get("status") or "").lower() == "running")
        pending = sorted(str(nid) for nid, ent in nodes.items() if isinstance(ent, dict) and str(ent.get("status") or "").lower() == "pending")
        failed = any(isinstance(ent, dict) and str(ent.get("status") or "").lower() == "failed" for ent in nodes.values())
        if (not running and not pending) or (failed and not running):
            continue
        key = str(doc.get("key") or os.path.splitext(os.path.basename(fpath))[0])
        if not allow_fn(conv_id, "dag-driver", f"dag:{key}:r{len(running)}:p{len(pending)}:{','.join(running[:4])}:{work_sig}"):
            return True, None
        parts = ([f"{len(running)} running ({', '.join(running[:4])})"] if running else []) + ([f"{len(pending)} pending ({', '.join(pending[:4])})"] if pending else [])
        return True, {
            "decision": "continue",
            "reason": (
                f"[omo-native dag-driver] Owned DAG/Swarm run '{key}' still has {', '.join(parts)}. "
                "Continue executing or awaiting remaining nodes and update run status (or mark paused/failed if blocked)."
            ),
        }
    return False, None


def _load_lanes_file() -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    path = os.path.join(os.environ.get("OMO_SURFACE_BASE", "").strip() or hook_state.SURFACE_BASE, "_hc_lanes.json")
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            loaded = json.load(f)
        return loaded.get("lanes") if isinstance(loaded, dict) and isinstance(loaded.get("lanes"), dict) else None
    except (OSError, ValueError):
        return None


def check_active_hc_lanes(
    conv_id: str, work_sig: str, allow_fn: AllowFn
) -> Tuple[bool, Optional[Dict[str, str]]]:
    """Continue Stop if this conversation still owns fresh non-terminal `hc` child lanes in `_hc_lanes.json`."""
    raw_lanes = _load_lanes_file()
    if not raw_lanes:
        return False, None
    now, active = time.time(), []
    for lane_id, entry in sorted(raw_lanes.items()):
        if not isinstance(entry, dict) or not _owner_matches(entry.get("conv_id"), conv_id) or entry.get("owned") is False:
            continue
        status = str(entry.get("status") or "").strip().lower()
        if not status or status in TERMINAL_LANE_STATUSES:
            continue
        try:
            ts = float(entry.get("ts") or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        if _is_fresh_ts(ts, now):
            active.append({"lane_id": str(entry.get("lane_id") or lane_id), "template": str(entry.get("template") or ""), "status": status})
    if not active:
        return False, None
    sig = ",".join(f"{item['lane_id']}:{item['status']}" for item in active[:6])
    if not allow_fn(conv_id, "hc-lane-driver", f"hc:{len(active)}:{sig}:{work_sig}"):
        return True, None
    summary = "; ".join(f"{item['lane_id']}({item['template'] or 'lane'}:{item['status']})" for item in active[:4]) + (f"; ... (+{len(active) - 4} more)" if len(active) > 4 else "")
    return True, {"decision": "continue", "reason": f"[omo-native hc-lane-driver] You still own {len(active)} active `hc` child lane(s): {summary}. Wait for results (`hc_wait` / `hc_status`), integrate outputs, and clean up finished lanes (`hc_kill`) before stopping."}


def check_ultrawork_deferral(
    conv_id: str, payload: StopPayload, work_sig: str, allow_fn: AllowFn
) -> Optional[Dict[str, str]]:
    """In armed `ultrawork` sessions, continue automatically only on unambiguous routine continuation deferrals."""
    armed = hook_state.read_turn_state(conv_id, "ultrawork_armed")
    if not isinstance(armed, dict) or armed.get("armed") is not True:
        return None
    prose = re.sub(r"\\\r?\n", "", transcript_scan.extract_assistant_prose(payload))
    if not prose or _DEFER_BLOCK_RE.search(prose) or not _ROUTINE_CTX_RE.search(prose):
        return None
    tail = prose[-400:].strip().rstrip("*`\"')> ")
    sents = [s.strip().strip("*`\"'() ") for s in re.split(r"[\n.!?]+", tail) if s.strip().strip("*`\"'() ")]
    last_sent = sents[-1] if sents else ""
    if not last_sent or not (_KO_DEFER_RE.fullmatch(last_sent) or _EN_DEFER_RE.fullmatch(last_sent)):
        return None
    if not allow_fn(conv_id, "ultrawork-continuation", f"defer:{work_sig}"):
        return None
    return {
        "decision": "continue",
        "reason": (
            "[omo-native ultrawork-continuation] Ultrawork mode is armed — do not pause to ask permission "
            "for routine continuation. Execute the remaining steps end-to-end and verify completion before stopping "
            "(only stop if genuinely blocked on an external credential, destructive confirmation, or ambiguous choice)."
        ),
    }
