#!/usr/bin/env python3
"""Fast in-process post-edit syntax diagnostics (`.py`, `.json`, `.jsonc`) and edit-pair extraction."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import time
from typing import Dict, Final, List, Optional, Tuple

import hook_state
import omo_config

ALLOWED_EXTS: Final[frozenset[str]] = frozenset({".py", ".json", ".jsonc"})
MAX_SYNTAX_BYTES: Final[int] = 32_768
MAX_BYTES: Final[int] = MAX_SYNTAX_BYTES
PRE_EDIT_BUDGET_MS: Final[float] = 35.0
_WRITE_TOOLS: Final[frozenset[str]] = frozenset({"write_file", "write_to_file"})
_JSONC_TOK_RE: Final[re.Pattern[str]] = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?\*/')
_TRAILING_COMMA_RE: Final[re.Pattern[str]] = re.compile(r'"(?:\\.|[^"\\])*"|(,\s*(?=[}\]]))')
_NON_NEWLINE_RE: Final[re.Pattern[str]] = re.compile(r"[^\n]")
_LIST_EDIT_SPECS: Final[Tuple[Tuple[str, Tuple[str, ...], Tuple[str, ...]], ...]] = (
    ("edits_json", ("Target", "target", "old_string"), ("Replacement", "replacement", "new_string")),
    ("Edits", ("Target", "target", "old_string"), ("Replacement", "replacement", "new_string")),
    ("replacement_chunks_json", ("TargetContent", "Target"), ("ReplacementContent", "Replacement")),
    ("ReplacementChunks", ("TargetContent", "Target"), ("ReplacementContent", "Replacement")),
)


def extract_edit_pairs(tool_name: str, args: Dict[str, str]) -> List[Tuple[str, str]]:
    """Extract structured `(old, new)` pairs preserving empty replacements and multi-edits."""
    if tool_name in _WRITE_TOOLS:
        return [("", args[k])] if (k := next((k for k in ("Content", "CodeContent", "content") if k in args), "")) else []
    for raw_key, old_keys, new_keys in _LIST_EDIT_SPECS:
        blob = args.get(raw_key, "")
        if not blob or not blob.lstrip().startswith("["):
            continue
        try:
            loaded = json.loads(blob)
        except ValueError:
            continue
        if isinstance(loaded, list):
            pairs = [
                (
                    next((str(it[k]) for k in old_keys if k in it and it[k] is not None), ""),
                    next((str(it[k]) for k in new_keys if k in it and it[k] is not None), ""),
                )
                for it in loaded if isinstance(it, dict)
            ]
            if pairs:
                return pairs
    for ok, nk in (("Target", "Replacement"), ("TargetContent", "ReplacementContent")):
        if ok in args or nk in args:
            return [(args.get(ok, ""), args.get(nk, ""))]
    return []


def strip_jsonc_preserving_lines(text: str) -> str:
    """Strip `//` and `/* */` comments and trailing commas without altering strings or line numbers."""
    no_comments = _JSONC_TOK_RE.sub(lambda m: m.group(0) if m.group(0).startswith('"') else _NON_NEWLINE_RE.sub(" ", m.group(0)), text)
    return _TRAILING_COMMA_RE.sub(lambda m: m.group(0) if m.group(1) is None else m.group(1)[1:], no_comments)


def _check_syntax(ext: str, text: str, filename: str) -> Optional[Tuple[int, str]]:
    if len(text.encode("utf-8")) > MAX_SYNTAX_BYTES:
        return None
    if ext == ".py":
        try:
            ast.parse(text, filename=filename)
            return None
        except SyntaxError as exc:
            return int(exc.lineno or 1), str(exc.msg or "invalid syntax")
    try:
        json.loads(text if ext == ".json" else strip_jsonc_preserving_lines(text))
        return None
    except json.JSONDecodeError as exc:
        return int(exc.lineno or 1), str(exc.msg or f"invalid {ext[1:].upper()}")


def _is_preexisting_error(
    ext: str,
    text: str,
    filename: str,
    err: Tuple[int, str],
    edit_pairs: List[Tuple[str, str]],
    started_at: Optional[float] = None,
) -> bool:
    if started_at is not None and (time.monotonic() - started_at) * 1000.0 > PRE_EDIT_BUDGET_MS:
        return False
    prev = text
    for old_s, new_s in reversed(edit_pairs):
        if old_s != new_s and new_s and new_s in prev:
            prev = prev.replace(new_s, old_s, 1)
            if len(prev.encode("utf-8")) > MAX_SYNTAX_BYTES:
                return False
    if prev == text or len(prev.encode("utf-8")) > MAX_SYNTAX_BYTES:
        return False
    if started_at is not None and (time.monotonic() - started_at) * 1000.0 > PRE_EDIT_BUDGET_MS:
        return False
    prev_err = _check_syntax(ext, prev, filename)
    if prev_err is None or prev_err[1] != err[1]:
        return False
    return prev_err[0] in (err[0], err[0] - (text.count("\n") - prev.count("\n")))


def check_post_edit_syntax(
    conv_id: str, target: str, tool_name: str, cwd: str, edit_pairs: Optional[List[Tuple[str, str]]] = None
) -> Optional[str]:
    """Check edited `.py`/`.json`/`.jsonc` file in-process; silent on green, never writes claim receipts."""
    t0 = time.monotonic()
    ext = os.path.splitext(target)[1].lower() if target else ""
    if not conv_id or ext not in ALLOWED_EXTS or omo_config.is_hook_disabled("post-edit-syntax", cwd=cwd):
        return None
    try:
        if not os.path.isfile(target) or os.path.getsize(target) > MAX_SYNTAX_BYTES:
            return None
        with open(target, "rb") as fh:
            raw = fh.read(MAX_SYNTAX_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_SYNTAX_BYTES:
        return None
    content_hash, key = hashlib.sha256(raw).hexdigest()[:16], hook_state.path_hash16(target)[:10]
    tag, checked = f"syntax_{key}", hook_state.read_turn_state(conv_id, "syntax_checked") or {}
    if checked.get(key) == content_hash:
        return None
    text = ""
    try:
        text = raw.decode("utf-8-sig")
        if len(text.encode("utf-8")) > MAX_SYNTAX_BYTES:
            return None
        err = _check_syntax(ext, text, target)
    except UnicodeDecodeError as exc:
        err = (1, f"invalid UTF-8: {exc.reason}")
    updated = dict(checked)
    updated[key] = content_hash
    hook_state.write_turn_state(conv_id, "syntax_checked", updated)
    if err is None:
        hook_state.clear_advisories_for_tag(conv_id, tag)
        return None
    if text and tool_name not in _WRITE_TOOLS and edit_pairs and _is_preexisting_error(ext, text, target, err, edit_pairs, started_at=t0):
        return None
    msg = f"[omo-native post-edit-syntax] `{os.path.basename(target)}` line {err[0]}: {err[1]}. Fix this syntax error before running checks."
    hook_state.queue_advisory(conv_id, tag, msg)
    return msg
