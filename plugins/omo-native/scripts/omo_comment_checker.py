#!/usr/bin/env python3
"""Standalone `comment-checker` runner (opt-in binary with diff-only English/Korean regex fallback)."""
from __future__ import annotations

from collections import Counter
import hashlib, json, os, re, shutil, subprocess  # noqa: E401
from typing import Callable, Dict, Final, List, Optional, Tuple, Union

import hook_state
import omo_config
import omo_paths

HOME: Final[str] = os.path.expanduser("~")
CODE_EXTS: Final[frozenset[str]] = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs",
    ".java", ".kt", ".swift", ".c", ".cpp", ".h", ".cs", ".rb", ".sh",
})
_BACKTICK_EXTS: Final[frozenset[str]] = frozenset({".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".sh"})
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
_BOILERPLATE_HDR_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:COMMENT/DOCSTRING\s+DETECTED|PRIORITY-BASED\s+ACTION\s+GUIDELINES|IMMEDIATE\s+ACTION\s+REQUIRED"
    r"|RECOMMENDED\s+ACTIONS?|ACTION\s+GUIDELINES|WHY\s+THIS\s+MATTERS|HOW\s+TO\s+FIX|DETECTED\s+COMMENTS?\s*:?)\b",
    re.IGNORECASE,
)
_BOILERPLATE_PROSE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:Your\s+recent\s+edit|Remove\s+comments\s+that|Keep\s+docstrings\s+only"
    r"|Keep\s+directive\s+comments|Please\s+review|Remember\s*:|\d+\.\s+(?:Remove|Keep|Review|Check|Ensure|Only|Avoid)\b)",
    re.IGNORECASE,
)
_FINDING_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?:[-*•]\s*)?(?:[^\s:]+:\d+(?::\d+)?\s*:|[^\s:]+\s*\(line\s+\d+\)\s*:|line\s+\d+\s*:)",
    re.IGNORECASE,
)
MAX_BINARY_FINDINGS: Final[int] = 3
MAX_BINARY_CHARS: Final[int] = 1200


def find_comment_checker_bin(cwd: Optional[str] = None) -> Optional[str]:
    """Locate an opt-in `comment-checker` binary via `OMO_COMMENT_CHECKER_BIN` or `comment_checker.use_binary`."""
    env_bin = os.environ.get("OMO_COMMENT_CHECKER_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    cfg, _ = omo_config.load_omo_config(cwd=cwd)
    cc_cfg = cfg.get("comment_checker")
    if not (isinstance(cc_cfg, dict) and cc_cfg.get("use_binary") is True):
        return None
    exe = "comment-checker.exe" if os.name == "nt" else "comment-checker"
    cands = (
        shutil.which("comment-checker"),
        os.path.join(omo_paths.omo_home(), "cache", "comment-checker", exe),
        os.path.join(HOME, ".cache", "comment-checker", exe),
    )
    return next((c for c in cands if c and os.path.isfile(c)), None)


_ORIG_FIND_BIN: Final[Callable[..., Optional[str]]] = find_comment_checker_bin


def _format_binary_stderr(err: str, fpath: str) -> str:
    """Strip boilerplate prose from `comment-checker` stderr and retain up to 3 concrete findings."""
    lines = err.splitlines()
    findings = [ln.strip() for ln in lines if _FINDING_LINE_RE.match(ln)]
    if findings:
        body = "\n".join(findings[:MAX_BINARY_FINDINGS])[:MAX_BINARY_CHARS]
    else:
        cleaned: List[str] = []
        in_guidelines = False
        for raw in lines:
            s = raw.strip()
            if not s:
                in_guidelines = False; continue
            if _BOILERPLATE_HDR_RE.match(s):
                in_guidelines = "GUIDELINE" in s.upper() or "ACTION" in s.upper(); continue
            if in_guidelines or _BOILERPLATE_PROSE_RE.match(s):
                continue
            cleaned.append(s)
        body = ("\n".join(cleaned[:MAX_BINARY_FINDINGS]) if cleaned else err.strip())[:MAX_BINARY_CHARS]
    return f"[omo-native comment-checker] {os.path.basename(fpath)}:\n{body}"


def run_comment_checker_bin(
    binary: str, fpath: str, old_text: Optional[str] = None, new_text: Optional[str] = None
) -> Tuple[str, Optional[str]]:
    """Invoke `comment-checker check` with OmO's `PostToolUse` JSON schema."""
    tool_input: Dict[str, str] = {"file_path": fpath}
    if old_text is not None and new_text is not None:
        tool_name, tool_input["old_string"], tool_input["new_string"] = "Edit", old_text[:131072], new_text[:131072]
    else:
        tool_name = "Write"
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                tool_input["content"] = f.read(131072)
        except OSError:
            return "error", None
    payload = json.dumps({"session_id": "agy", "tool_name": tool_name, "hook_event_name": "PostToolUse", "tool_input": tool_input})
    try:
        proc = subprocess.run([binary, "check"], input=payload.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2.0, check=False)
    except (OSError, subprocess.SubprocessError):
        return "error", None
    if proc.returncode == 0: return "clean", None
    if proc.returncode == 2:
        err = proc.stderr.decode("utf-8", errors="replace").strip()
        return ("hit", _format_binary_stderr(err, fpath)) if err else ("clean", None)
    return "error", None


def _iter_comment_lines(text: str, allow_backtick: bool = False) -> List[Tuple[int, str]]:
    """Return `(1-based line_no, line)` for standalone `#`/`//` comment lines outside docstrings/multiline strings."""
    out: List[Tuple[int, str]] = []
    in_delim: Optional[str] = None
    for idx, line in enumerate(text.splitlines(), 1):
        if in_delim is None and line.lstrip().startswith(("#", "//")):
            out.append((idx, line)); continue
        i, n, in_quote = 0, len(line), None
        while i < n:
            ch = line[i]
            if in_delim is not None:
                if ch == "\\": i += 2; continue
                if line.startswith(in_delim, i): i += len(in_delim); in_delim = None; continue
                i += 1; continue
            if in_quote is not None:
                if ch == "\\": i += 2; continue
                if ch == in_quote: in_quote = None
                i += 1; continue
            if ch == "#" or (ch == "/" and i + 1 < n and line[i + 1] == "/"): break
            if line.startswith('"""', i) or line.startswith("'''", i):
                in_delim = line[i : i + 3]; i += 3; continue
            if allow_backtick and ch == "`":
                in_delim = "`"; i += 1; continue
            if ch in ('"', "'"): in_quote = ch
            i += 1
    return out


def _diff_slop_findings(fpath: str, pairs: List[Tuple[str, str]], allow_bt: bool, limit: int = 5) -> List[str]:
    findings, base = [], os.path.basename(fpath)
    for old_s, new_s in pairs:
        old_counts: Counter[str] = Counter(ln.strip() for _, ln in _iter_comment_lines(old_s, allow_bt))
        for idx, ln in _iter_comment_lines(new_s, allow_bt):
            key = ln.strip()
            if old_counts[key] > 0:
                old_counts[key] -= 1; continue
            if AI_SLOP_COMMENT.search(ln) and not COMMENT_DIRECTIVE_RE.search(ln):
                findings.append(f"{base}:{idx}: {key[:80]}")
                if len(findings) >= limit: return findings
    return findings


def _whole_file_slop_findings(fpath: str, allow_bt: bool, limit: int = 5) -> List[str]:
    try:
        with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
            head = [line for idx, line in enumerate(f, 1) if idx <= 400]
    except OSError:
        return []
    findings, base = [], os.path.basename(fpath)
    for idx, ln in _iter_comment_lines("".join(head), allow_bt):
        if AI_SLOP_COMMENT.search(ln) and not COMMENT_DIRECTIVE_RE.search(ln):
            findings.append(f"{base}:{idx}: {ln.strip()[:80]}")
            if len(findings) >= limit: break
    return findings


def _resolve_pairs(
    old_text: Optional[str], new_text: Optional[str], edit_pairs: Optional[List[Tuple[str, str]]]
) -> Optional[List[Tuple[str, str]]]:
    if edit_pairs is not None: return [(str(o or ""), str(n or "")) for o, n in edit_pairs]
    if old_text is not None or new_text is not None: return [(old_text or "", new_text or "")]
    return None


def check_ai_slop_comments(
    files: List[str], old_text: Optional[str] = None, new_text: Optional[str] = None,
    find_bin: Optional[Callable[[], Optional[str]]] = None, edit_pairs: Optional[List[Tuple[str, str]]] = None,
) -> Optional[str]:
    """Detect redundant narrating comments in edited code files (opt-in binary, diff-only regex fallback)."""
    code_files = [f for f in files if os.path.isfile(f) and os.path.splitext(f)[1].lower() in CODE_EXTS]
    if not code_files: return None
    pairs = _resolve_pairs(old_text, new_text, edit_pairs)
    resolver = find_comment_checker_bin if find_bin is None else find_bin
    binary = resolver(cwd=os.path.dirname(os.path.abspath(code_files[0]))) if resolver is _ORIG_FIND_BIN else resolver()
    if binary:
        bin_hits, any_error = [], False
        b_old = "\n".join(o for o, _ in pairs) if pairs else old_text
        b_new = "\n".join(n for _, n in pairs) if pairs else new_text
        for idx, fp in enumerate(code_files[:4]):
            use_edit = idx == 0 and len(code_files) == 1 and b_old is not None and b_new is not None
            status, hit = run_comment_checker_bin(binary, fp, b_old if use_edit else None, b_new if use_edit else None)
            if status == "hit" and hit: bin_hits.append(hit)
            elif status == "error": any_error = True
        if bin_hits: return "\n".join(bin_hits)
        if not any_error: return None
    findings: List[str] = []
    if pairs is not None:
        findings.extend(_diff_slop_findings(code_files[0], pairs, os.path.splitext(code_files[0])[1].lower() in _BACKTICK_EXTS))
    else:
        for fpath in code_files[:6]:
            findings.extend(_whole_file_slop_findings(fpath, os.path.splitext(fpath)[1].lower() in _BACKTICK_EXTS, limit=5 - len(findings)))
            if len(findings) >= 5: break
    if findings:
        return (
            "[omo-native comment-checker] Detected redundant narrating comment(s) in edited file(s):\n- "
            + "\n- ".join(findings) + "\nRemove comments that merely restate obvious code."
        )
    return None


def _diff_or_file_hash(
    target: str, old_text: Optional[str], new_text: Optional[str], edit_pairs: Optional[List[Tuple[str, str]]]
) -> str:
    h = hashlib.sha256()
    if edit_pairs is not None:
        h.update(b"pairs:" + json.dumps(edit_pairs, ensure_ascii=False).encode("utf-8", errors="replace"))
    elif old_text is not None or new_text is not None:
        h.update(b"diff:" + (old_text or "").encode("utf-8", errors="replace") + b"\0" + (new_text or "").encode("utf-8", errors="replace"))
    else:
        h.update(b"file:")
        try:
            with open(target, "rb") as f: h.update(f.read(65536))
        except OSError:
            h.update(b"missing")
    return h.hexdigest()[:16]


def check_ai_slop_comments_once(
    conv_id: str, target: Union[str, List[str]], old_text: Optional[str] = None, new_text: Optional[str] = None,
    find_bin: Optional[Callable[[], Optional[str]]] = None, edit_pairs: Optional[List[Tuple[str, str]]] = None,
) -> Optional[str]:
    """Run `check_ai_slop_comments` at most once per `(file, diff_or_file_hash)` per user turn."""
    files = [target] if isinstance(target, str) else [str(f) for f in target if f]
    if not files: return None
    primary = files[0]
    state = hook_state.read_turn_state(conv_id, "comment_checked") or {}
    cache_key = f"{hook_state.path_hash16(primary)}:{_diff_or_file_hash(primary, old_text, new_text, edit_pairs)}"
    if cache_key in state: return None
    msg = check_ai_slop_comments(files, old_text=old_text, new_text=new_text, find_bin=find_bin, edit_pairs=edit_pairs)
    updated = dict(list(state.items())[-48:]) if len(state) >= 64 else dict(state)
    updated[cache_key] = "hit" if msg else "clean"
    hook_state.write_turn_state(conv_id, "comment_checked", updated)
    return msg
