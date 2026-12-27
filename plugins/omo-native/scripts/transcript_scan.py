#!/usr/bin/env python3
"""Aligned `transcript.jsonl` tail scanner shared by `omo-native` hooks."""
from __future__ import annotations

import json
import os
import re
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
PRIOR_READ_RE: Final[re.Pattern[str]] = re.compile(r'"name"\s*:\s*"(?:read_file|view_file)"[^}]{0,400}?"(?:Path|AbsolutePath|TargetFile|path)"\s*:\s*"((?:[^"\\]|\\.)+)"')

StateVal = Union[str, int, bool, List[str], Dict[str, str]]
StopPayload = Dict[str, Union[str, int, bool, List[str]]]


def read_aligned_tail_lines(path: str, max_bytes: int = COMPACT_TAIL_BYTES) -> Tuple[int, List[bytes]]:
    """Read raw byte lines from the last `max_bytes`, discarding any leading mid-line fragment."""
    size = os.path.getsize(path)
    start = max(0, size - max_bytes)
    with open(path, "rb") as f:
        f.seek(start)
        offset = start
        if start > 0:
            offset += len(f.readline())
        lines = f.readlines()
    return offset, lines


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


def detect_compaction(transcript_path: str, state: Dict[str, StateVal]) -> bool:
    """Detect new compaction events in `transcript_path` without false-triggering on mid-line seeks."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return False
    try:
        size = os.path.getsize(transcript_path)
        if size <= 0 or size == state.get("lastCompactMarkerSize"):
            return False
        offset, raw_lines = read_aligned_tail_lines(transcript_path, COMPACT_TAIL_BYTES)
        state["lastCompactMarkerSize"] = size
        latest_step, latest_pos, plain_pos, saw_json = -1, -1, -1, False
        for raw_bytes in raw_lines:
            line_pos = offset
            offset += len(raw_bytes)
            s = raw_bytes.strip()
            if s.startswith(b"{"):
                try:
                    obj = json.loads(s.decode("utf-8", errors="ignore"))
                except json.JSONDecodeError:
                    obj = None
                if isinstance(obj, dict):
                    saw_json = True
                    if is_compaction_record(obj):
                        sidx = obj.get("step_index")
                        if isinstance(sidx, int) and sidx > latest_step:
                            latest_step = sidx
                        latest_pos = line_pos
            elif b"Context compacted" in raw_bytes or b"COMPACTION" in raw_bytes:
                plain_pos = line_pos
        if latest_step >= 0 and latest_step > int(state.get("lastCompactStep") or -1):
            state["lastCompactStep"] = latest_step
            state["lastCompactPos"] = max(latest_pos, int(state.get("lastCompactPos") or -1))
            return True
        eff_pos = latest_pos if saw_json else max(latest_pos, plain_pos)
        if latest_step < 0 and eff_pos > int(state.get("lastCompactPos") or -1):
            state["lastCompactPos"] = eff_pos
            return True
    except OSError:
        return False
    return False


def _iter_rev_dicts(raw_lines: List[bytes]) -> Iterator[Dict[str, object]]:  # noqa: OBJECT_OK
    for raw_bytes in reversed(raw_lines):
        s = raw_bytes.strip()
        if not s.startswith(b"{"): continue
        try: obj = json.loads(s.decode("utf-8", errors="replace"))
        except json.JSONDecodeError: continue
        if isinstance(obj, dict): yield obj


def _stream_filtered_window(
    path: str, start: int, end: int, needles: Tuple[bytes, ...], pat: Optional[re.Pattern[bytes]] = None
) -> Tuple[int, List[bytes]]:
    out: List[bytes] = []
    with open(path, "rb") as f:
        f.seek(start)
        if start > 0: f.readline()
        aligned = f.tell()
        while f.tell() < end:
            line = f.readline()
            if not line: break
            if all(n in line for n in needles) and (pat is None or pat.search(line) is not None):
                out.append(line)
    return aligned, out


def _stream_filtered_lines(path: str, needles: Tuple[bytes, ...], max_bytes: int = MAX_FALLBACK_SCAN_BYTES) -> List[bytes]:
    size = os.path.getsize(path)
    return _stream_filtered_window(path, max(0, size - max_bytes), size, needles)[1]


def _latest_user_step_in_lines(raw_lines: List[bytes]) -> Optional[int]:
    for obj in _iter_rev_dicts(raw_lines):
        if obj.get("type") == "USER_INPUT" or obj.get("source") in ("USER", "USER_EXPLICIT"):
            sidx = obj.get("step_index")
            return sidx if isinstance(sidx, int) else None
    return None


def latest_user_input_step(transcript_path: str) -> Optional[int]:
    """Return the `step_index` of the latest `USER_INPUT` record in `transcript_path`, or `None`."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return None
    try:
        offset, raw_lines = read_aligned_tail_lines(transcript_path, COMPACT_TAIL_BYTES)
        hit = _latest_user_step_in_lines(raw_lines)
        if hit is not None or offset == 0:
            return hit
        return _latest_user_step_in_lines(_stream_filtered_lines(transcript_path, (b"USER",)))
    except OSError:
        return None


def _inspect_bg_task_lines(raw_lines: List[bytes], task_id: str) -> Tuple[bool, Optional[str]]:
    marker = f'Task id "{task_id}"'
    sender_re = re.compile(rf"sender={re.escape(task_id)}(?=[\s\"'\]]|$)")
    for obj in _iter_rev_dicts(raw_lines):
        if str(obj.get("type") or "").upper() != "SYSTEM_MESSAGE":
            continue
        src = str(obj.get("source") or "").upper()
        if src and src not in ("SYSTEM", "SYSTEM_SDK"):
            continue
        content = str(obj.get("content") or "")
        if marker not in content and not sender_re.search(content):
            continue
        idx = content.find(marker)
        header = (content[idx:] if idx >= 0 else content).split("\n\nCommand output:", 1)[0][:512]
        m = EXIT_CODE_RE.search(header)
        if m:
            return True, (None if int(m.group(1)) == 0 else f"exited with code {m.group(1)}")
        if BG_FAIL_RE.search(header):
            return True, f"background task failed ({task_id})"
        return True, "did not finish cleanly (missing exit code)"
    return False, "did not finish cleanly (still running in background or timed out)"


def inspect_bg_task_outcome(transcript_path: str, task_id: str) -> Optional[str]:
    """Resolve final exit outcome of a background `run_command` task from `transcript.jsonl`."""
    tid = (task_id or "").strip()
    if not tid:
        return None
    if not transcript_path or not os.path.isfile(transcript_path):
        return "did not finish cleanly (background task completion unverified)"
    try:
        offset, raw_lines = read_aligned_tail_lines(transcript_path, STEP_INSPECT_TAIL_BYTES)
        found, err = _inspect_bg_task_lines(raw_lines, tid)
        if found or offset == 0:
            return err
        _, err = _inspect_bg_task_lines(_stream_filtered_lines(transcript_path, (b"SYSTEM_MESSAGE", tid.encode("utf-8", errors="ignore"))), tid)
        return err
    except OSError:
        return "did not finish cleanly (background task completion unverified)"


def _inspect_step_lines(raw_lines: List[bytes], step_idx: int) -> Tuple[bool, Optional[str], Optional[str]]:
    for obj in _iter_rev_dicts(raw_lines):
        if obj.get("step_index") != step_idx:
            continue
        if obj.get("error") or str(obj.get("status") or "").upper() == "ERROR":
            return True, str(obj.get("error") or "step errored")[:120], None
        header = str(obj.get("content") or "").split("\n\nCommand output:", 1)[0][:512]
        m = EXIT_CODE_RE.search(header)
        if m:
            return True, (None if int(m.group(1)) == 0 else f"exited with code {m.group(1)}"), None
        bg = BG_TASK_ID_RE.search(header)
        if bg:
            return True, None, bg.group(1).strip()
        if INCOMPLETE_CMD_RE.search(header):
            return True, "did not finish cleanly (still running in background or timed out)", None
        body = str(obj.get("content") or "")[:4096]
        if LSP_DIAG_ERR_RE.search(body):
            return True, "reported diagnostics errors", None
        return True, None, None
    return False, None, None


def inspect_step_state(transcript_path: str, step_idx: int) -> Tuple[Optional[str], Optional[str]]:
    """Inspect `step_idx` at PostToolUse time: return `(immediate_error, bg_task_id)`."""
    if not transcript_path or step_idx <= 0 or not os.path.isfile(transcript_path): return None, None
    try:
        offset, raw_lines = read_aligned_tail_lines(transcript_path, STEP_INSPECT_TAIL_BYTES)
        found, err, bg_id = _inspect_step_lines(raw_lines, step_idx)
        if found or offset == 0: return err, bg_id
        size, end, idx_b = os.path.getsize(transcript_path), offset, str(step_idx).encode("ascii")
        pat = re.compile(rb'"step_index"\s*:\s*' + idx_b + rb"(?![0-9])")
        for win in (MAX_FALLBACK_SCAN_BYTES, 8 * 1024 * 1024, MAX_DEEP_SCAN_BYTES):
            start = max(0, size - win)
            if start < end:
                end, matched = _stream_filtered_window(transcript_path, start, end, (b'"step_index"', idx_b), pat)
                found, err, bg_id = _inspect_step_lines(matched, step_idx)
                if found or end == 0: return err, bg_id
        return None, None
    except OSError: return None, None


def inspect_step_outcome(transcript_path: str, step_idx: int) -> Optional[str]:
    """Return a failure reason if `step_idx` exited non-zero, errored, or failed/pending in background."""
    err, bg_task_id = inspect_step_state(transcript_path, step_idx)
    if err:
        return err
    if bg_task_id:
        return inspect_bg_task_outcome(transcript_path, bg_task_id)
    return None


def extract_assistant_prose(payload: StopPayload) -> str:
    """Return final assistant prose from `finalModelOutput` or `<=64 KB` aligned tail of `transcriptPath`."""
    direct = payload.get("finalModelOutput")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    tpath = str(payload.get("transcriptPath") or "")
    if not tpath or not os.path.isfile(tpath):
        return ""
    try:
        _, raw_lines = read_aligned_tail_lines(tpath, COMPACT_TAIL_BYTES)
    except OSError:
        return ""
    for obj in _iter_rev_dicts(raw_lines):
        typ, src = str(obj.get("type") or ""), str(obj.get("source") or "")
        if typ == "USER_INPUT" or src in ("USER", "USER_EXPLICIT"):
            break
        if typ == "PLANNER_RESPONSE" and src == "MODEL" and not obj.get("tool_calls"):
            content = str(obj.get("content") or "").strip()
            if content:
                return content
    return ""


def transcript_has_prior_read(
    transcript_path: str, target: str, cwd: str, resolve_fn: Callable[[str, str], str]
) -> bool:
    """Fallback scan of recent `transcript.jsonl` tail for a prior `read_file`/`view_file` on `target`."""
    if not transcript_path or not os.path.isfile(transcript_path):
        return False
    norm_target = os.path.normcase(os.path.realpath(target))
    try:
        _, raw_lines = read_aligned_tail_lines(transcript_path, PRIOR_READ_TAIL_BYTES)
    except OSError:
        return False
    for raw_line in raw_lines:
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        if line.startswith("{"):
            try: obj = json.loads(line)
            except ValueError: obj = None
            if isinstance(obj, dict) and (obj.get("error") or obj.get("is_error") or str(obj.get("status") or "").lower() in ("error", "failed")):
                continue
        for m in PRIOR_READ_RE.finditer(line):
            resolved = resolve_fn(m.group(1).replace('\\"', '"').replace("\\\\", "\\"), cwd)
            if resolved and os.path.normcase(os.path.realpath(resolved)) == norm_target:
                return True
    return False
