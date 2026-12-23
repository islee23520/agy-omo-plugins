#!/usr/bin/env python3
"""OmO `comment-checker` runner (official binary-first with English/Korean regex fallback)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from typing import Callable, Dict, Final, List, Optional, Tuple

import hook_state
import omo_paths

HOME: Final[str] = os.path.expanduser("~")
CODE_EXTS: Final[frozenset[str]] = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs",
    ".java", ".kt", ".swift", ".c", ".cpp", ".h", ".cs", ".rb", ".sh",
})
AI_SLOP_COMMENT: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?://|#)\s*(?:"
    r"Step\s+\d+:|Initialize\s+\w+|Set\s+up\s+\w+|Return\s+the\s+result|Check\s+if\s+|Loop\s+through\s+"
    r"|Define\s+(?:the|a)\s+|Import\s+(?:required|necessary)\s+|Helper\s+function\s+to\s+"
    r"|Added\s+\w+\s+for\s+|Updated\s+\w+\s+to\s+|Changed\s+from\s+|Removed\s+old\s+|Fixed\s+bug\s+where\s+|Handle\s+the\s+case\s+where\s+"
    r"|\d+단계\s*:|결과\s*반환|초기화\s*$|변수\s*선언)",
    re.IGNORECASE,
)
COMMENT_DIRECTIVE_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:noqa|type:\s*|pragma:|pylint:|pyright:|eslint-|@ts-|TODO\(|FIXME\(|NOTE:|HACK:|SAFETY:|Copyright|SPDX-)",
    re.IGNORECASE,
)


def find_comment_checker_bin() -> Optional[str]:
    """Locate the OmO `@code-yeongyu/comment-checker` binary across env, PATH, and cache dirs."""
    env_bin = os.environ.get("OMO_COMMENT_CHECKER_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    exe = "comment-checker.exe" if os.name == "nt" else "comment-checker"
    cands: List[Optional[str]] = [
        shutil.which("comment-checker"),
        os.path.join(HOME, ".cache", "oh-my-opencode", "bin", exe),
        os.path.join(omo_paths.omo_home(), "cache", "comment-checker", exe),
        os.path.join(HOME, ".cache", "comment-checker", exe),
    ]
    local_app = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app:
        cands.insert(1, os.path.join(local_app, "oh-my-opencode", "bin", exe))
    for cand in cands:
        if cand and os.path.isfile(cand):
            return cand
    return None


def run_comment_checker_bin(
    binary: str, fpath: str, old_text: Optional[str] = None, new_text: Optional[str] = None
) -> Tuple[str, Optional[str]]:
    """Invoke `comment-checker check` with OmO's `PostToolUse` JSON schema."""
    tool_input: Dict[str, str] = {"file_path": fpath}
    if old_text is not None and new_text is not None:
        tool_name = "Edit"
        tool_input["old_string"] = old_text[:131072]
        tool_input["new_string"] = new_text[:131072]
    else:
        tool_name = "Write"
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                tool_input["content"] = f.read(131072)
        except OSError:
            return "error", None
    payload = json.dumps({"session_id": "agy", "tool_name": tool_name, "hook_event_name": "PostToolUse", "tool_input": tool_input})
    try:
        proc = subprocess.run(
            [binary, "check"],
            input=payload.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "error", None
    if proc.returncode == 0:
        return "clean", None
    if proc.returncode == 2:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        if err:
            return "hit", f"[omo-native comment-checker] {os.path.basename(fpath)}:\n{err[:600]}"
        return "clean", None
    return "error", None


def check_ai_slop_comments(
    files: List[str],
    old_text: Optional[str] = None,
    new_text: Optional[str] = None,
    find_bin: Callable[[], Optional[str]] = find_comment_checker_bin,
) -> Optional[str]:
    """Detect redundant narrating comments in edited code files (binary-first, regex fallback)."""
    code_files = [f for f in files if os.path.isfile(f) and os.path.splitext(f)[1].lower() in CODE_EXTS]
    if not code_files:
        return None
    binary = find_bin()
    if binary:
        bin_hits: List[str] = []
        any_error = False
        for idx, fp in enumerate(code_files[:4]):
            use_edit = idx == 0 and len(code_files) == 1 and old_text is not None and new_text is not None
            status, hit = run_comment_checker_bin(binary, fp, old_text if use_edit else None, new_text if use_edit else None)
            if status == "hit" and hit:
                bin_hits.append(hit)
            elif status == "error":
                any_error = True
        if bin_hits:
            return "\n".join(bin_hits)
        if not any_error:
            return None
    findings: List[str] = []
    for fpath in code_files[:6]:
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for idx, line in enumerate(f, 1):
                    if idx > 400 or len(findings) >= 5:
                        break
                    if AI_SLOP_COMMENT.search(line) and not COMMENT_DIRECTIVE_RE.search(line):
                        findings.append(f"{os.path.basename(fpath)}:{idx}: {line.strip()[:80]}")
        except OSError:
            continue
        if len(findings) >= 5:
            break
    if findings:
        return (
            "[omo-native comment-checker] Detected redundant narrating comment(s) in edited file(s):\n- "
            + "\n- ".join(findings)
            + "\nRemove comments that merely restate obvious code."
        )
    return None


def check_ai_slop_comments_once(
    conv_id: str,
    target: str,
    old_text: Optional[str] = None,
    new_text: Optional[str] = None,
    find_bin: Callable[[], Optional[str]] = find_comment_checker_bin,
) -> Optional[str]:
    """Run `check_ai_slop_comments` at most once per file per user turn."""
    state = hook_state.read_turn_state(conv_id, "comment_checked") or {}
    key = hook_state.path_hash16(target)
    if state.get(key):
        return None
    msg = check_ai_slop_comments([target], old_text=old_text, new_text=new_text, find_bin=find_bin)
    if msg:
        updated = dict(state)
        updated[key] = True
        hook_state.write_turn_state(conv_id, "comment_checked", updated)
    return msg
