#!/usr/bin/env python3
"""Quote-, redirect-, and wrapper-aware shell tokenizer and git-flag parser."""
from __future__ import annotations

import os
from typing import Dict, Final, List, Optional, Tuple

SHELL_WRAPPERS: Final[frozenset[str]] = frozenset({"env", "sudo", "command", "nohup", "exec", "time", "nice", "timeout"})
WRAPPER_VAL_FLAGS: Final[Dict[str, frozenset[str]]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"}),
    "sudo": frozenset({"-u", "-g", "-C", "-h", "-p", "-r", "-t", "-U"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "timeout": frozenset({"-k", "-s", "--kill-after", "--signal"}),
    "exec": frozenset({"-a"}),
}
GIT_VALUE_FLAGS: Final[frozenset[str]] = frozenset(
    {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--super-prefix", "--config-env"}
)


def strip_quotes(tok: str) -> str:
    """Remove one matching pair of outer single or double quotes."""
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
        return tok[1:-1]
    return tok


def unwrap_shell_arg(tok: str) -> str:
    """Strip outer quotes and unescape `\\"` / `\\\\` inside double-quoted `-c` scripts."""
    if len(tok) >= 2 and tok[0] == tok[-1] == '"':
        return tok[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return strip_quotes(tok)


def split_shell_segments_meta(cmd: str) -> List[Tuple[List[str], str, int]]:
    """Split shell command into `(tokens, prev_op, start_idx)` per `;`/`&&`/`||`/`|`/`&` segment."""
    segments: List[Tuple[List[str], str, int]] = []
    cur_seg: List[str] = []
    cur_tok: List[str] = []
    quote: Optional[str] = None
    prev_op, seg_start, i, n = "", -1, 0, len(cmd)

    def flush_tok() -> None:
        if cur_tok:
            cur_seg.append("".join(cur_tok))
            cur_tok.clear()

    def flush_seg(next_op: str = "") -> None:
        nonlocal prev_op, seg_start
        flush_tok()
        if cur_seg:
            segments.append((list(cur_seg), prev_op, seg_start if seg_start >= 0 else i))
            cur_seg.clear()
        elif next_op == "\n" and prev_op in ("&&", "||", "|"):
            return
        prev_op, seg_start = next_op, -1

    while i < n:
        ch = cmd[i]
        if quote is not None:
            cur_tok.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < n:
                cur_tok.append(cmd[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch == "#" and not cur_tok:
            nl = cmd.find("\n", i)
            if nl == -1:
                break
            i = nl + 1
            flush_seg("\n")
            continue
        if ch in ("'", '"'):
            if seg_start < 0:
                seg_start = i
            quote = ch
            cur_tok.append(ch)
        elif ch == "\\" and i + 1 < n:
            if seg_start < 0:
                seg_start = i
            cur_tok.append(cmd[i + 1])
            i += 1
        elif ch == "&" and (cmd[i : i + 2] == "&>" or (cur_tok and cur_tok[-1] == ">")):
            if seg_start < 0:
                seg_start = i
            cur_tok.append(ch)
        elif ch in (";", "|", "&", "\n"):
            op = cmd[i : i + 2] if cmd[i : i + 2] in ("&&", "||") else ch
            if len(op) == 2:
                i += 1
            flush_seg(op)
        elif ch.isspace():
            flush_tok()
        else:
            if seg_start < 0:
                seg_start = i
            cur_tok.append(ch)
        i += 1
    flush_seg()
    return segments


def split_shell_segments(cmd: str) -> List[List[str]]:
    """Split shell command into unquoted token lists per `;`/`&&`/`||`/`|` segment."""
    return [seg for seg, _, _ in split_shell_segments_meta(cmd)]


def ends_with_background_op(cmd: str) -> bool:
    """Return True when `cmd` ends with an unquoted background `&` (ignoring trailing `#` comments)."""
    quote: Optional[str] = None
    last_tok, i, n = "", 0, len(cmd)
    while i < n:
        ch = cmd[i]
        if quote is not None:
            if ch == "\\" and quote == '"' and i + 1 < n: i += 2; continue
            if ch == quote: quote = None
            last_tok = "q"; i += 1; continue
        if ch == "#" and (i == 0 or cmd[i - 1].isspace() or cmd[i - 1] in ";|&"):
            nl = cmd.find("\n", i)
            if nl == -1: break
            i = nl + 1; continue
        if ch in ("'", '"'): quote = ch; last_tok = "q"
        elif ch == "\\" and i + 1 < n: last_tok = "w"; i += 1
        elif ch == "&":
            if cmd[i : i + 2] in ("&&", "&>"): last_tok = cmd[i : i + 2]; i += 1
            elif i > 0 and cmd[i - 1] == ">": last_tok = ">&"
            else: last_tok = "&"
        elif not ch.isspace(): last_tok = ch
        i += 1
    return last_tok == "&"


def strip_env_wrappers(tokens: List[str]) -> List[str]:
    """Strip leading shell wrappers (`env`, `sudo`, `timeout`, ...) with their flags and `VAR=val` prefixes."""
    idx = 0
    while idx < len(tokens):
        base = os.path.basename(strip_quotes(tokens[idx]).lower())
        if base in SHELL_WRAPPERS:
            val_flags = WRAPPER_VAL_FLAGS.get(base, frozenset())
            idx += 1
            while idx < len(tokens):
                flag = strip_quotes(tokens[idx])
                if flag == "--":
                    idx += 1
                    break
                if not flag.startswith("-") or flag == "-":
                    break
                idx += 2 if flag in val_flags and idx + 1 < len(tokens) else 1
            if base == "timeout" and idx < len(tokens):
                idx += 1
            continue
        if "=" in tokens[idx] and not tokens[idx].startswith("-") and tokens[idx].split("=", 1)[0].replace("_", "").isalnum():
            idx += 1
            continue
        break
    return tokens[idx:]


def extract_git_subcommand(args: List[str]) -> Tuple[str, List[str]]:
    """Skip leading git global flags (`-C <dir>`, `-c k=v`, `--no-pager`, ...) and return `(subcmd, rest)`."""
    plain = [strip_quotes(a) for a in args]
    i = 0
    while i < len(plain):
        tok = plain[i]
        if tok == "--":
            i += 1
            break
        if tok in GIT_VALUE_FLAGS:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return tok.lower(), plain[i + 1 :]
    return "", []
