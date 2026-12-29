#!/usr/bin/env python3
"""Clean-room MIT runner wrapping the official `ast-grep` binary."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from typing import Dict, Final, FrozenSet, List, Optional, Sequence, Set, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.append(SCRIPT_DIR)

import omo_paths  # noqa: E402

DEFAULT_MAX_MATCHES: Final[int] = 50
HARD_MAX_MATCHES: Final[int] = 500
MAX_INLINE_RULES_BYTES: Final[int] = 64 * 1024
DEFAULT_TIMEOUT_SEC: Final[int] = 60
INSTALL_HINT: Final[str] = (
    "ast-grep binary not found on PATH. Install the MIT ast-grep CLI via: "
    "brew install ast-grep (macOS/Linux), cargo install ast-grep, "
    "winget install ast-grep.ast-grep (Windows), or npm i -g @ast-grep/cli."
)
ResultDict = Dict[str, object]  # noqa: OBJECT_OK
_SG_NAMES: Final[FrozenSet[str]] = frozenset({"sg", "sg.exe", "sg.cmd"})


def _utf8_env() -> Dict[str, str]:
    env = omo_paths.extended_env()
    env["PYTHONUTF8"] = "1"
    env.setdefault("NO_COLOR", "1")
    return env


def _is_exec(path: str) -> bool:
    return os.path.isfile(path) and (os.name == "nt" or os.access(path, os.X_OK))


def _is_ast_grep_binary(candidate: str) -> bool:
    try:
        proc = subprocess.run([candidate, "--version"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, env=_utf8_env())
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and "ast-grep" in f"{proc.stdout or ''}\n{proc.stderr or ''}".lower()


def _iter_path_candidates(path_str: str, names: Tuple[str, ...]) -> List[str]:
    found: List[str] = []
    seen: Set[str] = set()
    for raw_dir in path_str.split(os.pathsep):
        if not raw_dir:
            continue
        for name in names:
            cand = os.path.join(raw_dir, name)
            key = os.path.normcase(os.path.normpath(cand)) if os.name == "nt" else os.path.normpath(cand)
            if key not in seen:
                seen.add(key)
                if _is_exec(cand):
                    found.append(cand)
    return found


def find_ast_grep(search_path: Optional[str] = None) -> Optional[str]:
    if search_path is None:
        env_bin = os.environ.get("AST_GREP_BIN", "").strip()
        if env_bin:
            expanded = os.path.abspath(os.path.expanduser(env_bin))
            if not _is_exec(expanded):
                return None
            return (expanded if _is_ast_grep_binary(expanded) else None) if os.path.basename(expanded).lower() in _SG_NAMES else expanded
        path_str = omo_paths.extended_env()["PATH"]
    else:
        path_str = search_path
    primary = ("ast-grep.exe", "ast-grep.cmd", "ast-grep") if os.name == "nt" else ("ast-grep",)
    fallback = ("sg.exe", "sg.cmd", "sg") if os.name == "nt" else ("sg",)
    for cand in _iter_path_candidates(path_str, primary):
        return cand
    for cand in _iter_path_candidates(path_str, fallback):
        if _is_ast_grep_binary(cand):
            return cand
    return None


def clamp_max_matches(raw: object) -> int:  # noqa: OBJECT_OK
    parsed = DEFAULT_MAX_MATCHES
    if raw is not None and not isinstance(raw, bool):
        try:
            parsed = int(str(raw).strip())
        except ValueError:
            parsed = DEFAULT_MAX_MATCHES
    return max(1, min(parsed, HARD_MAX_MATCHES))


def _prepare(path: str, paths: Optional[Sequence[str]], max_matches: int, binary: Optional[str]) -> Tuple[Optional[str], int, List[str]]:
    exe = binary or find_ast_grep()
    cleaned = [str(item).strip() for item in paths if isinstance(item, str) and item.strip()] if paths is not None else []
    targets = cleaned if cleaned else [path.strip() or "."]
    return exe, clamp_max_matches(max_matches), targets


def _exec(cmd: List[str], timeout: int = DEFAULT_TIMEOUT_SEC) -> Tuple[Optional[subprocess.CompletedProcess[str]], Optional[str]]:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=_utf8_env()), None
    except subprocess.TimeoutExpired:
        return None, f"ast-grep timed out after {timeout}s"
    except OSError as exc:
        return None, f"Failed to execute ast-grep: {exc}"


def _parse_json_matches(proc: subprocess.CompletedProcess[str], subcmd: str) -> Tuple[Optional[List[object]], Optional[str]]:  # noqa: OBJECT_OK
    stdout, stderr = (proc.stdout or "").strip(), (proc.stderr or "").strip()
    lower_err = stderr.lower()
    if proc.returncode == 0:
        try:
            items: object = [] if not stdout else json.loads(stdout)  # noqa: OBJECT_OK
        except ValueError as exc:
            return None, stderr or f"Invalid JSON from ast-grep: {exc}"
        if not isinstance(items, list):
            return None, stderr or "Unexpected non-list JSON output from ast-grep"
        if not items and ("pattern contains an error node" in lower_err or "error:" in lower_err):
            return None, stderr
        return items, None
    if proc.returncode == 1 and subcmd == "run":
        if "error:" in lower_err or "pattern contains an error node" in lower_err:
            return None, stderr
        if stdout in ("", "[]"):
            return [], None
        try:
            parsed = json.loads(stdout)
            if isinstance(parsed, list):
                return parsed, None
        except ValueError as exc:
            return None, stderr or f"Invalid JSON from ast-grep: {exc}"
    return None, stderr or stdout or f"ast-grep exited with code {proc.returncode}"


def _summarize_match(raw: object) -> ResultDict:  # noqa: OBJECT_OK
    if not isinstance(raw, dict):
        return {"text": str(raw)}
    rng = raw.get("range")
    start = rng.get("start") if isinstance(rng, dict) else None
    end = rng.get("end") if isinstance(rng, dict) else None
    entry: ResultDict = {
        "file": str(raw.get("file") or ""),
        "line": (int(start.get("line", 0)) + 1) if isinstance(start, dict) else 0,
        "column": (int(start.get("column", 0)) + 1) if isinstance(start, dict) else 0,
        "endLine": (int(end.get("line", 0)) + 1) if isinstance(end, dict) else 0,
        "endColumn": (int(end.get("column", 0)) + 1) if isinstance(end, dict) else 0,
        "text": str(raw.get("text") or ""),
        "lines": str(raw.get("lines") or ""),
    }
    for key in ("replacement", "ruleId", "severity", "message"):
        if raw.get(key) is not None:
            entry[key] = str(raw.get(key))
    return entry


def _finalize_mutation(items: List[object], limit: int, apply: bool, apply_cmd: List[str], require_replacement: bool) -> ResultDict:  # noqa: OBJECT_OK
    total = len(items)
    shown = [_summarize_match(m) for m in items[:limit]]
    if not apply:
        return {"ok": True, "applied": False, "dryRun": True, "matches": shown, "matchCount": len(shown), "totalMatches": total, "truncated": total > limit}
    if total == 0:
        return {"ok": True, "applied": False, "dryRun": False, "changedFiles": [], "matches": [], "matchCount": 0, "totalMatches": 0, "truncated": False}
    if total >= limit:
        return {"ok": False, "applied": False, "error": f"Refusing apply=true: {total} matches hit maxMatches cap ({limit}). Narrow scope or raise maxMatches.", "totalMatches": total, "maxMatches": limit, "truncated": True}
    aproc, aerr = _exec(apply_cmd)
    if aerr or aproc is None:
        return {"ok": False, "applied": False, "error": aerr or "ast-grep apply failed"}
    if aproc.returncode != 0:
        return {"ok": False, "applied": False, "error": (aproc.stderr or aproc.stdout or f"ast-grep exited with code {aproc.returncode}").strip()}
    changed = sorted({str(m.get("file") or "") for m in items if isinstance(m, dict) and m.get("file") and (not require_replacement or m.get("replacement") is not None)})
    return {"ok": True, "applied": True if changed else False, "dryRun": False, "changedFiles": changed, "matches": shown, "matchCount": total, "totalMatches": total, "truncated": False, "summary": (aproc.stderr or aproc.stdout or f"Applied {total} changes").strip()}


def run_search(pattern: str, lang: str, path: str = ".", max_matches: int = DEFAULT_MAX_MATCHES, paths: Optional[Sequence[str]] = None, binary: Optional[str] = None) -> ResultDict:
    if not isinstance(pattern, str) or not pattern.strip():
        return {"ok": False, "error": "pattern must be a non-empty string."}
    if not isinstance(lang, str) or not lang.strip():
        return {"ok": False, "error": "lang must be a non-empty string."}
    exe, limit, targets = _prepare(path, paths, max_matches, binary)
    if not exe:
        return {"ok": False, "error": INSTALL_HINT}
    proc, err = _exec([exe, "run", f"--pattern={pattern}", f"--lang={lang.strip()}", "--json=compact", "--"] + targets)
    if err or proc is None:
        return {"ok": False, "error": err or "ast-grep execution failed"}
    items, perr = _parse_json_matches(proc, "run")
    if perr is not None or items is None:
        return {"ok": False, "error": perr or "ast-grep search failed"}
    shown = [_summarize_match(m) for m in items[:limit]]
    return {"ok": True, "matches": shown, "matchCount": len(shown), "totalMatches": len(items), "truncated": len(items) > limit}


def run_rewrite(pattern: str, rewrite: str, lang: str, path: str = ".", apply: bool = False, max_matches: int = DEFAULT_MAX_MATCHES, paths: Optional[Sequence[str]] = None, binary: Optional[str] = None) -> ResultDict:
    if not isinstance(pattern, str) or not pattern.strip():
        return {"ok": False, "error": "pattern must be a non-empty string."}
    if not isinstance(rewrite, str):
        return {"ok": False, "error": "rewrite must be a string."}
    if not isinstance(lang, str) or not lang.strip():
        return {"ok": False, "error": "lang must be a non-empty string."}
    exe, limit, targets = _prepare(path, paths, max_matches, binary)
    if not exe:
        return {"ok": False, "error": INSTALL_HINT}
    base = [exe, "run", f"--pattern={pattern}", f"--rewrite={rewrite}", f"--lang={lang.strip()}"]
    proc, err = _exec(base + ["--json=compact", "--"] + targets)
    if err or proc is None:
        return {"ok": False, "error": err or "ast-grep preview failed"}
    items, perr = _parse_json_matches(proc, "run")
    if perr is not None or items is None:
        return {"ok": False, "error": perr or "ast-grep preview failed"}
    return _finalize_mutation(items, limit, bool(apply), base + ["--update-all", "--"] + targets, require_replacement=False)


def run_scan(rule_file: Optional[str] = None, inline_rules: Optional[str] = None, path: str = ".", apply: bool = False, max_matches: int = DEFAULT_MAX_MATCHES, paths: Optional[Sequence[str]] = None, binary: Optional[str] = None) -> ResultDict:
    has_file = isinstance(rule_file, str) and bool(rule_file.strip())
    has_inline = isinstance(inline_rules, str) and bool(inline_rules.strip())
    if has_file and has_inline:
        return {"ok": False, "error": "Provide either ruleFile or inlineRules, not both."}
    if not has_file and not has_inline:
        return {"ok": False, "error": "One of ruleFile or inlineRules is required."}
    exe, limit, targets = _prepare(path, paths, max_matches, binary)
    if not exe:
        return {"ok": False, "error": INSTALL_HINT}
    tmp_path: Optional[str] = None
    try:
        if has_inline:
            assert inline_rules is not None
            raw_bytes = inline_rules.encode("utf-8")
            if len(raw_bytes) > MAX_INLINE_RULES_BYTES:
                return {"ok": False, "error": f"inlineRules exceeds {MAX_INLINE_RULES_BYTES} byte limit ({len(raw_bytes)} bytes)."}
            with tempfile.NamedTemporaryFile(mode="wb", suffix=".yml", prefix="agy-ast-grep-", delete=False) as tf:
                tf.write(raw_bytes)
                tmp_path = tf.name
            active_rule = tmp_path
        else:
            assert rule_file is not None
            active_rule = rule_file.strip()
            if not os.path.isfile(active_rule):
                return {"ok": False, "error": f"Rule file not found: {active_rule}"}
        proc, err = _exec([exe, "scan", f"--rule={active_rule}", "--json=compact", f"--max-results={limit + 1}", "--"] + targets)
        if err or proc is None:
            return {"ok": False, "error": err or "ast-grep scan failed"}
        items, perr = _parse_json_matches(proc, "scan")
        if perr is not None or items is None:
            return {"ok": False, "error": perr or "ast-grep scan failed"}
        return _finalize_mutation(items, limit, bool(apply), [exe, "scan", f"--rule={active_rule}", "--update-all", "--"] + targets, require_replacement=True)
    finally:
        if tmp_path is not None and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError as exc:
                sys.stderr.write(f"ast_grep_runner: cleanup skipped for {tmp_path}: {exc}\n")
