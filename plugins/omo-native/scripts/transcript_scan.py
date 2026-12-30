#!/usr/bin/env python3
"""Aligned `transcript.jsonl` tail scanner shared by `omo-native` hooks."""
from __future__ import annotations

import json, os, re  # noqa: E401
from typing import Callable, Dict, Final, Iterator, List, Optional, Tuple, Union

COMPACT_TAIL_BYTES: Final[int] = 65536
STEP_INSPECT_TAIL_BYTES: Final[int] = 524288
PRIOR_READ_TAIL_BYTES: Final[int] = 262144
MAX_FALLBACK_SCAN_BYTES: Final[int] = 2 * 1024 * 1024
MAX_DEEP_SCAN_BYTES: Final[int] = 32 * 1024 * 1024

EXIT_CODE_RE: Final[re.Pattern[str]] = re.compile(r"Command exited with code (\d+)", re.IGNORECASE)
BG_TASK_ID_RE: Final[re.Pattern[str]] = re.compile(r"Tool is running as a background task with task id:\s*([^\s\r\n]+)", re.IGNORECASE)
BG_FAIL_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:failed|killed|cancelled|canceled|timed out|error)\b", re.IGNORECASE)
INCOMPLETE_CMD_RE: Final[re.Pattern[str]] = re.compile(r"Tool is running as a background task|still running in the background|Command timed out", re.IGNORECASE)
LSP_DIAG_ERR_RE: Final[re.Pattern[str]] = re.compile(r"(?:^\s*error(?:\[[^\]]*\])?(?:\s*\([^)]*\))?\s+at\s+\d+:\d+:|Files with errors:\s*[1-9]|\bFound [1-9]\d* errors?\b|\berror TS\d+)", re.IGNORECASE | re.MULTILINE)
_COMPACT_BYTES_RE: Final[re.Pattern[bytes]] = re.compile(rb"checkpoint|compaction|resuming from a compaction|deterministically compacted|context compacted", re.IGNORECASE)
_COMPACT_PLAIN_RE: Final[re.Pattern[bytes]] = re.compile(rb"context compacted|compaction", re.IGNORECASE)
PRIOR_READ_RE: Final[re.Pattern[str]] = re.compile(r'"name"\s*:\s*"(?:read_file|view_file)"[^}]{0,400}?"(?:Path|AbsolutePath|TargetFile|path)"\s*:\s*"((?:[^"\\]|\\.)+)"')
_INT_STR_RE: Final[re.Pattern[str]] = re.compile(r"^-?\d+$")
_ENVELOPE_KEYS: Final[Tuple[str, ...]] = ("result", "toolResult", "toolResponse", "toolOutput", "response", "data", "structuredContent")
_EXIT_CODE_KEYS: Final[Tuple[str, ...]] = ("exitCode", "exit_code", "returncode", "returnCode")
_PENDING_STATUSES: Final[frozenset[str]] = frozenset({"pending", "running", "background", "in_progress", "queued"})
_FAIL_STATUSES: Final[frozenset[str]] = frozenset({"error", "failed", "failure", "cancelled", "canceled", "timed_out", "timeout", "aborted"})
_OK_STATUSES: Final[frozenset[str]] = frozenset({"completed", "success", "passed", "ok"})

StateVal = Union[str, int, bool, List[str], Dict[str, str]]
StopPayload = Dict[str, Union[str, int, bool, List[str]]]


def read_aligned_tail_lines(path: str, max_bytes: int = COMPACT_TAIL_BYTES) -> Tuple[int, List[bytes]]:
    """Read raw byte lines from the last `max_bytes`, discarding a leading fragment only if mid-line."""
    start = max(0, os.path.getsize(path) - max_bytes)
    with open(path, "rb") as f:
        if start > 0:
            f.seek(start - 1)
            offset = start if f.read(1) == b"\n" else (start + len(f.readline()))
        else: offset = 0
        return offset, f.readlines()


def is_compaction_record(obj: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    """Return True only for genuine Antigravity compaction records, never tool output or subagent messages."""
    typ = str(obj.get("type") or "").upper()
    if typ in ("CHECKPOINT", "COMPACTION", "CONTEXT_COMPACTION"): return True
    if typ == "SYSTEM_MESSAGE" and str(obj.get("source") or "").upper() in ("SYSTEM", "SYSTEM_SDK"):
        content = str(obj.get("content") or "")
        if any(tok in content for tok in ("[Message]", "[omo-native", "PreInvocation hook:", "SessionStart hook:")): return False
        low = content.lower()
        return "# resuming from a compaction" in low or "deterministically compacted" in low or low.lstrip().startswith("context compacted")
    return False


def _opt_int(val: object, default: int) -> int:  # noqa: OBJECT_OK
    return val if isinstance(val, int) and not isinstance(val, bool) else default


def detect_compaction(transcript_path: str, state: Dict[str, StateVal]) -> bool:
    """Detect new compaction events in `transcript_path` without false-triggering on mid-line seeks."""
    if not transcript_path or not os.path.isfile(transcript_path): return False
    try:
        size, prev_sz = os.path.getsize(transcript_path), _opt_int(state.get("lastCompactMarkerSize"), 0)
        if size <= 0 or size == prev_sz: return False
        offset, raw_lines = read_aligned_tail_lines(transcript_path, COMPACT_TAIL_BYTES)
        state["lastCompactMarkerSize"] = size
        latest_step, latest_pos, plain_pos, saw_json = -1, -1, -1, False
        prev_step, prev_pos = _opt_int(state.get("lastCompactStep"), -1), _opt_int(state.get("lastCompactPos"), -1)
        def _scan_pairs(pairs: List[Tuple[int, bytes]]) -> None:
            nonlocal latest_step, latest_pos, plain_pos, saw_json
            for line_pos, raw_bytes in pairs:
                s = raw_bytes.strip()
                if s.startswith(b"{"):
                    try: obj = json.loads(s.decode("utf-8", errors="ignore"))
                    except json.JSONDecodeError: obj = None
                    if isinstance(obj, dict):
                        saw_json = True
                        if is_compaction_record(obj):
                            sidx = obj.get("step_index")
                            if isinstance(sidx, int) and not isinstance(sidx, bool) and sidx > latest_step: latest_step = sidx
                            latest_pos = max(latest_pos, line_pos)
                elif _COMPACT_PLAIN_RE.search(raw_bytes): plain_pos = max(plain_pos, line_pos)
        tail_pairs, cur = [], offset
        for ln in raw_lines: tail_pairs.append((cur, ln)); cur += len(ln)
        _scan_pairs(tail_pairs)
        if latest_step <= prev_step and latest_pos <= prev_pos and plain_pos <= prev_pos and offset > 0 and (size - prev_sz) > COMPACT_TAIL_BYTES:
            fb_start = max(0, min(max(0, prev_sz - 4096), size - COMPACT_TAIL_BYTES), size - MAX_DEEP_SCAN_BYTES)
            _scan_pairs(_stream_filtered_window_pairs(transcript_path, fb_start, offset, (), _COMPACT_BYTES_RE)[1])
        eff_pos = latest_pos if saw_json else max(latest_pos, plain_pos)
        if (latest_step >= 0 and latest_step > prev_step) or eff_pos > prev_pos:
            if latest_step >= 0: state["lastCompactStep"] = max(latest_step, prev_step)
            if eff_pos >= 0: state["lastCompactPos"] = max(eff_pos, prev_pos)
            return True
    except OSError: return False
    return False


def _iter_rev_dicts(raw_lines: List[bytes]) -> Iterator[Dict[str, object]]:  # noqa: OBJECT_OK
    for raw_bytes in reversed(raw_lines):
        s = raw_bytes.strip()
        if not s.startswith(b"{"): continue
        try: obj = json.loads(s.decode("utf-8", errors="replace"))
        except json.JSONDecodeError: continue
        if isinstance(obj, dict): yield obj


def _stream_filtered_window_pairs(path: str, start: int, end: int, needles: Tuple[bytes, ...], pat: Optional[re.Pattern[bytes]] = None) -> Tuple[int, List[Tuple[int, bytes]]]:
    out: List[Tuple[int, bytes]] = []
    with open(path, "rb") as f:
        if start > 0:
            f.seek(start - 1)
            if f.read(1) != b"\n": f.readline()
        else: f.seek(0)
        aligned = f.tell()
        while (pos := f.tell()) < end and (line := f.readline()):
            if all(n in line for n in needles) and (pat is None or pat.search(line) is not None): out.append((pos, line))
    return aligned, out


def _stream_filtered_window(path: str, start: int, end: int, needles: Tuple[bytes, ...], pat: Optional[re.Pattern[bytes]] = None) -> Tuple[int, List[bytes]]:
    aligned, pairs = _stream_filtered_window_pairs(path, start, end, needles, pat)
    return aligned, [ln for _, ln in pairs]


def _stream_filtered_lines(path: str, needles: Tuple[bytes, ...], max_bytes: int = MAX_FALLBACK_SCAN_BYTES) -> List[bytes]:
    return _stream_filtered_window(path, max(0, os.path.getsize(path) - max_bytes), os.path.getsize(path), needles)[1]


def _latest_user_step_in_lines(raw_lines: List[bytes]) -> Optional[int]:
    for obj in _iter_rev_dicts(raw_lines):
        if obj.get("type") == "USER_INPUT" or obj.get("source") in ("USER", "USER_EXPLICIT"):
            sidx = obj.get("step_index")
            return sidx if isinstance(sidx, int) else None
    return None


def latest_user_input_step(transcript_path: str) -> Optional[int]:
    """Return the `step_index` of the latest `USER_INPUT` record in `transcript_path`, or `None`."""
    if not transcript_path or not os.path.isfile(transcript_path): return None
    try:
        offset, raw_lines = read_aligned_tail_lines(transcript_path, COMPACT_TAIL_BYTES)
        hit = _latest_user_step_in_lines(raw_lines)
        return hit if (hit is not None or offset == 0) else _latest_user_step_in_lines(_stream_filtered_lines(transcript_path, (b"USER",)))
    except OSError: return None


def _inspect_bg_task_lines(raw_lines: List[bytes], task_id: str) -> Tuple[bool, Optional[str]]:
    marker = f'Task id "{task_id}"'
    sender_re = re.compile(rf"sender={re.escape(task_id)}(?=[\s\"'\]]|$)")
    for obj in _iter_rev_dicts(raw_lines):
        if str(obj.get("type") or "").upper() != "SYSTEM_MESSAGE": continue
        src = str(obj.get("source") or "").upper()
        if src and src not in ("SYSTEM", "SYSTEM_SDK"): continue
        content = str(obj.get("content") or "")
        if marker not in content and not sender_re.search(content): continue
        idx = content.find(marker)
        header = (content[idx:] if idx >= 0 else content).split("\n\nCommand output:", 1)[0][:512]
        m = EXIT_CODE_RE.search(header)
        if m: return True, (None if int(m.group(1)) == 0 else f"exited with code {m.group(1)}")
        if BG_FAIL_RE.search(header): return True, f"background task failed ({task_id})"
        return True, "did not finish cleanly (missing exit code)"
    return False, "did not finish cleanly (still running in background or timed out)"


def inspect_bg_task_outcome(transcript_path: str, task_id: str) -> Optional[str]:
    """Resolve final exit outcome of a background `run_command` task from `transcript.jsonl`."""
    tid = (task_id or "").strip()
    if not tid: return None
    if not transcript_path or not os.path.isfile(transcript_path): return "did not finish cleanly (background task completion unverified)"
    try:
        offset, raw_lines = read_aligned_tail_lines(transcript_path, STEP_INSPECT_TAIL_BYTES)
        found, err = _inspect_bg_task_lines(raw_lines, tid)
        if found or offset == 0: return err
        return _inspect_bg_task_lines(_stream_filtered_lines(transcript_path, (b"SYSTEM_MESSAGE", tid.encode("utf-8", errors="ignore"))), tid)[1]
    except OSError: return "did not finish cleanly (background task completion unverified)"


def _parse_ec(val: object) -> Optional[int]:  # noqa: OBJECT_OK
    return val if isinstance(val, int) and not isinstance(val, bool) else (int(val.strip()) if isinstance(val, str) and _INT_STR_RE.match(val.strip()) else None)


def _is_truthy_err(val: object) -> bool:  # noqa: OBJECT_OK
    if val is None or val is False: return False
    return bool(val.strip()) if isinstance(val, str) else ((val != 0) if (isinstance(val, (int, float)) and not isinstance(val, bool)) else ((len(val) > 0) if isinstance(val, (list, dict)) else True))


def _unpack_step(val: object, dicts: List[Dict[str, object]], texts: List[str], depth: int = 0, depth_hit: Optional[List[bool]] = None) -> None:  # noqa: OBJECT_OK
    if val is None: return
    if val is False: dicts.append({"ok": False}); return
    if depth > 16:
        if depth_hit is not None: depth_hit.append(True)
        return
    if isinstance(val, str):
        if not (s := val.strip()): return
        if s[0] in "{[":
            try: sub = json.loads(s)
            except ValueError: sub = None
            if isinstance(sub, (dict, list)): _unpack_step(sub, dicts, texts, depth + 1, depth_hit); return
        elif s.lower() == "false": dicts.append({"ok": False}); return
        texts.append(s[:4096]); return
    if isinstance(val, list):
        for it in val: _unpack_step(it, dicts, texts, depth, depth_hit)
        return
    if not isinstance(val, dict): return
    dicts.append(val)
    for ek in _ENVELOPE_KEYS:
        if val.get(ek) is not None: _unpack_step(val[ek], dicts, texts, depth + 1, depth_hit)
    if str(val.get("type") or "").upper() != "TOOL_CALL":
        for ok_key in ("stdout", "output", "content", "text"):
            if isinstance(ov := val.get(ok_key), (str, dict, list)): _unpack_step(ov, dicts, texts, depth + 1, depth_hit)


def _inspect_step_lines(raw_lines: List[bytes], step_idx: int) -> Tuple[bool, Optional[str], Optional[str], bool, str]:
    for obj in _iter_rev_dicts(raw_lines):
        if obj.get("step_index") != step_idx: continue
        dicts, texts, depth_hit = [], [], []; _unpack_step(obj, dicts, texts, 0, depth_hit)
        step_body = json.dumps({k: (v[:4096] if isinstance(v, str) and len(v) > 4096 else v) for k, v in obj.items()}, ensure_ascii=False)
        err_msg, bg_tid, pending, saw_zero_ec, explicit_pass, ok_status = ("nested step outcome exceeded depth limit" if depth_hit else None), None, False, False, False, False
        for d in dicts:
            is_tc, st = str(d.get("type") or "").upper() == "TOOL_CALL", str(d.get("status") or "").strip().lower()
            if _is_truthy_err(d.get("error")): err_msg = err_msg or str(d.get("error"))[:120]
            if any(d.get(k) is True for k in ("isError", "is_error", "errored", "refused", "dry_run", "dryRun", "patch_only", "patchOnly")): err_msg = err_msg or f"step {st or 'errored'}"[:120]
            if st in _FAIL_STATUSES or st in ("refused", "rejected", "denied", "blocked", "forbidden", "unauthorized", "dry_run", "preview", "patch_only", "skipped", "noop", "no_op", "no_changes", "unchanged"): err_msg = err_msg or f"step {st}"[:120]
            if not is_tc and any(d.get(k) is False for k in ("ok", "passed", "success")): err_msg = err_msg or "step failed"
            if st in _PENDING_STATUSES or d.get("background") is True or d.get("pending") is True or d.get("stillRunning") is True or (not is_tc and any(d.get(k) is False for k in ("done", "completed", "ended"))): pending = True
            if d_bg := str(d.get("bgTaskId") or d.get("taskId") or "").strip(): bg_tid, pending = (bg_tid or d_bg), True
            if not is_tc and st in _OK_STATUSES: ok_status = True
            if not is_tc and any(d.get(k) is True for k in ("ok", "passed", "success")): explicit_pass = True
            for ek in _EXIT_CODE_KEYS:
                if ek in d and (ec := _parse_ec(d[ek])) is not None:
                    if ec != 0: err_msg = err_msg or f"exited with code {ec}"
                    else: saw_zero_ec = True
        for txt in texts:
            header = txt.split("\n\nCommand output:", 1)[0][:512]
            if m := EXIT_CODE_RE.search(header):
                if (code := int(m.group(1))) != 0: err_msg = err_msg or f"exited with code {code}"
                else: saw_zero_ec = True
            if bg := BG_TASK_ID_RE.search(header): bg_tid, pending = (bg_tid or bg.group(1).strip()), True
            if INCOMPLETE_CMD_RE.search(header): pending = True
        if err_msg: return True, err_msg, None, False, step_body
        if pending: return True, (None if bg_tid else "did not finish cleanly (still running in background or timed out)"), bg_tid, False, step_body
        if not saw_zero_ec and any(LSP_DIAG_ERR_RE.search(t) for t in texts): return True, "reported diagnostics errors", None, False, step_body
        return True, None, None, (saw_zero_ec or explicit_pass or (ok_status and any(t.strip().lower() not in ("", "false", "null", "none") for t in texts))), ("" if (str(obj.get("type") or "").upper() == "TOOL_CALL" and not any(obj.get(k) is not None for k in _ENVELOPE_KEYS + _EXIT_CODE_KEYS + ("stdout", "output", "content", "text"))) else step_body)
    return False, None, None, False, ""


def inspect_step_verification(transcript_path: str, step_idx: int) -> Tuple[Optional[str], Optional[str], bool, str]:
    """Inspect `step_idx` returning `(immediate_error, bg_task_id, confirmed_terminal_success, body)`."""
    if not transcript_path or step_idx <= 0 or not os.path.isfile(transcript_path): return None, None, False, ""
    try:
        offset, raw_lines = read_aligned_tail_lines(transcript_path, STEP_INSPECT_TAIL_BYTES)
        found, err, bg_id, ok, body = _inspect_step_lines(raw_lines, step_idx)
        if found or offset == 0: return err, bg_id, ok, body
        size, end, idx_b = os.path.getsize(transcript_path), offset, str(step_idx).encode("ascii")
        pat = re.compile(rb'"step_index"\s*:\s*' + idx_b + rb"(?![0-9])")
        for win in (MAX_FALLBACK_SCAN_BYTES, 8 * 1024 * 1024, MAX_DEEP_SCAN_BYTES):
            start = max(0, size - win)
            if start < end:
                end, matched = _stream_filtered_window(transcript_path, start, end, (b'"step_index"', idx_b), pat)
                found, err, bg_id, ok, body = _inspect_step_lines(matched, step_idx)
                if found or end == 0: return err, bg_id, ok, body
        return None, None, False, ""
    except OSError: return None, None, False, ""


def inspect_step_state(transcript_path: str, step_idx: int) -> Tuple[Optional[str], Optional[str]]:
    """Inspect `step_idx` at PostToolUse time: return `(immediate_error, bg_task_id)`."""
    return inspect_step_verification(transcript_path, step_idx)[:2]


def inspect_step_outcome(transcript_path: str, step_idx: int) -> Optional[str]:
    """Return a failure reason if `step_idx` exited non-zero, errored, or failed/pending in background."""
    err, bg_task_id = inspect_step_state(transcript_path, step_idx)
    return err or (inspect_bg_task_outcome(transcript_path, bg_task_id) if bg_task_id else None)


def extract_assistant_prose(payload: StopPayload) -> str:
    """Return final assistant prose from `finalModelOutput` or `<=64 KB` aligned tail of `transcriptPath`."""
    if isinstance(direct := payload.get("finalModelOutput"), str) and direct.strip(): return direct.strip()
    tpath = str(payload.get("transcriptPath") or "")
    if not tpath or not os.path.isfile(tpath): return ""
    try: _, raw_lines = read_aligned_tail_lines(tpath, COMPACT_TAIL_BYTES)
    except OSError: return ""
    for obj in _iter_rev_dicts(raw_lines):
        typ, src = str(obj.get("type") or ""), str(obj.get("source") or "")
        if typ == "USER_INPUT" or src in ("USER", "USER_EXPLICIT"): break
        if typ == "PLANNER_RESPONSE" and src == "MODEL" and not obj.get("tool_calls") and (content := str(obj.get("content") or "").strip()): return content
    return ""


def transcript_has_prior_read(transcript_path: str, target: str, cwd: str, resolve_fn: Callable[[str, str], str]) -> bool:
    """Fallback scan of recent `transcript.jsonl` tail for a prior `read_file`/`view_file` on `target`."""
    if not transcript_path or not os.path.isfile(transcript_path): return False
    norm_target = os.path.normcase(os.path.realpath(target))
    try: _, raw_lines = read_aligned_tail_lines(transcript_path, PRIOR_READ_TAIL_BYTES)
    except OSError: return False
    for raw_line in raw_lines:
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line: continue
        if line.startswith("{"):
            try: obj = json.loads(line)
            except ValueError: obj = None
            if isinstance(obj, dict) and (obj.get("error") or obj.get("is_error") or str(obj.get("status") or "").lower() in ("error", "failed")): continue
        for m in PRIOR_READ_RE.finditer(line):
            resolved = resolve_fn(m.group(1).replace('\\"', '"').replace("\\\\", "\\"), cwd)
            if resolved and os.path.normcase(os.path.realpath(resolved)) == norm_target: return True
    return False
