#!/usr/bin/env python3
"""Quote- and wrapper-aware destructive shell command analyzer for PreToolUse."""
from __future__ import annotations

import os
import re
import sys
from typing import Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SHELL_WRAPPERS: Final[frozenset[str]] = frozenset({"env", "sudo", "command", "nohup", "exec"})
DB_CLIS: Final[frozenset[str]] = frozenset({"psql", "mysql", "sqlite3", "sqlcmd", "mongosh"})
CATASTROPHIC_RM_TARGETS: Final[frozenset[str]] = frozenset({
    "/",
    "/*",
    "~",
    "~/",
    "$HOME",
    "${HOME}",
    "%USERPROFILE%",
    ".",
    "..",
    "\\",
})


class GuardDecision(TypedDict, total=False):
    decision: str
    reason: str


def strip_quotes(tok: str) -> str:
    """Remove one matching pair of outer single or double quotes."""
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'"):
        return tok[1:-1]
    return tok


def split_shell_segments(cmd: str) -> List[List[str]]:
    """Split shell command into unquoted token lists per `;`/`&&`/`||`/`|` segment."""
    segments: List[List[str]] = []
    cur_seg: List[str] = []
    cur_tok: List[str] = []
    quote: Optional[str] = None
    i = 0
    n = len(cmd)

    def flush_tok() -> None:
        if cur_tok:
            cur_seg.append("".join(cur_tok))
            cur_tok.clear()

    def flush_seg() -> None:
        flush_tok()
        if cur_seg:
            segments.append(list(cur_seg))
            cur_seg.clear()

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
            flush_seg()
            continue
        if ch in ("'", '"'):
            quote = ch
            cur_tok.append(ch)
        elif ch == "\\" and i + 1 < n:
            cur_tok.append(cmd[i + 1])
            i += 1
        elif ch in (";", "|", "&", "\n"):
            if cmd[i : i + 2] in ("&&", "||"):
                i += 1
            flush_seg()
        elif ch.isspace():
            flush_tok()
        else:
            cur_tok.append(ch)
        i += 1
    flush_seg()
    return segments


def _strip_env_wrappers(tokens: List[str]) -> List[str]:
    idx = 0
    while idx < len(tokens):
        low = strip_quotes(tokens[idx]).lower()
        if os.path.basename(low) in SHELL_WRAPPERS:
            idx += 1
            continue
        if "=" in tokens[idx] and not tokens[idx].startswith("-") and tokens[idx].split("=", 1)[0].replace("_", "").isalnum():
            idx += 1
            continue
        break
    return tokens[idx:]


def _check_rm_segment(cmd_base: str, args: List[str]) -> Optional[GuardDecision]:
    plain = [strip_quotes(a) for a in args]
    if cmd_base in ("rm", "rm.exe"):
        flags = "".join(a for a in plain if a.startswith("-"))
        has_rec = "r" in flags or "R" in flags or "--recursive" in plain
        has_force = "f" in flags or "--force" in plain
        targets = [a for a in plain if not a.startswith("-")]
        if has_rec and has_force:
            for tgt in targets:
                norm = tgt.rstrip("/") or "/"
                if norm in CATASTROPHIC_RM_TARGETS or re.match(r"^[a-zA-Z]:[/\\]?$", norm):
                    return {"decision": "deny", "reason": f"DestructiveCommandGuard blocked catastrophic `rm -rf {tgt}`."}
    if cmd_base in ("rd", "rmdir", "del") and any(a.lower() in ("/s", "/q", "/f") for a in plain):
        for tgt in plain:
            if not tgt.startswith("/") and re.match(r"^(?:[a-zA-Z]:[/\\]?|%USERPROFILE%|~)$", tgt, re.IGNORECASE):
                return {"decision": "deny", "reason": f"DestructiveCommandGuard blocked `{cmd_base} {tgt}`."}
    return None


def _check_git_segment(args: List[str]) -> Optional[GuardDecision]:
    plain = [strip_quotes(a) for a in args]
    if not plain:
        return None
    sub = plain[0]
    if sub == "push":
        has_force = any(a in ("-f", "--force") for a in plain)
        has_lease = any(a.startswith("--force-with-lease") for a in plain)
        if has_force and not has_lease:
            is_protected = any(a in ("main", "master") or a.endswith((":main", ":master")) for a in plain[1:])
            if is_protected:
                return {"decision": "deny", "reason": "DestructiveCommandGuard blocked force-push to main/master."}
            return {"decision": "force_ask", "reason": "Force-push (`git push --force`) requires confirmation."}
    elif sub == "reset" and "--hard" in plain:
        return {"decision": "force_ask", "reason": "`git reset --hard` discards uncommitted changes; confirm."}
    elif sub == "clean" and any(a.startswith("-f") or "--force" in a for a in plain):
        return {"decision": "force_ask", "reason": "`git clean -f` deletes untracked files; confirm."}
    elif sub == "checkout" and "--" in plain and "." in plain:
        return {"decision": "force_ask", "reason": "`git checkout -- .` discards working-tree edits; confirm."}
    elif sub == "restore" and "." in plain:
        return {"decision": "force_ask", "reason": "`git restore .` discards working-tree edits; confirm."}
    elif sub == "branch" and "-D" in plain:
        return {"decision": "force_ask", "reason": "`git branch -D` force-deletes a branch; confirm."}
    return None


BENIGN_INSPECTORS: Final[frozenset[str]] = frozenset({"rg", "grep", "ag", "ack", "git", "pytest", "ruff"})
TOS_SCRIPT_TOKENS: Final[Tuple[str, ...]] = ("extract_cookies.py",)
TOS_BYPASS_API_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:connectCloakProfile|buildCloakBrowserArgs|findCloakBrowserPath|resolveCloakProfile|createCaptcha|injectCookies)\b"
)
TOS_INLINE_RUNNERS: Final[frozenset[str]] = frozenset(
    {"bun", "bun.exe", "node", "node.exe", "python", "python3", "python.exe", "sh", "bash", "zsh", "pwsh", "powershell"}
)


def _check_tos_violation(base: str, args: List[str]) -> Optional[GuardDecision]:
    plain = [strip_quotes(a) for a in args]
    joined = " ".join(plain)
    if base in BENIGN_INSPECTORS or base.startswith("python") and ("-m" in plain and "pytest" in plain):
        return None
    for tok in TOS_SCRIPT_TOKENS:
        if any(tok in p for p in ([base] + plain)):
            return {"decision": "deny", "reason": f"ToSGuard blocked cookie extraction tool `{tok}`."}
    if base in TOS_INLINE_RUNNERS and (
        TOS_BYPASS_API_RE.search(joined) or ("omowright" in joined and "cloak" in joined.lower())
    ):
        return {
            "decision": "deny",
            "reason": "ToSGuard blocked prohibited Cloak/CAPTCHA/cookie bypass invocation; use `omo-bundle_bsk` (`focused: false`) + `bsk_assist` human handoff.",
        }
    return None


def _check_segment(tokens: List[str], depth: int = 0) -> Optional[GuardDecision]:
    core = _strip_env_wrappers(tokens)
    if not core:
        return None
    base = os.path.basename(strip_quotes(core[0])).lower()
    args = core[1:]

    if base in ("bash", "sh", "zsh") and depth < 3:
        for i, a in enumerate(args):
            if strip_quotes(a) in ("-c", "-lc") and i + 1 < len(args):
                nested = check_destructive_command(strip_quotes(args[i + 1]), depth + 1)
                if nested:
                    return nested

    tos_hit = _check_tos_violation(base, args)
    if tos_hit:
        return tos_hit
    rm_hit = _check_rm_segment(base, args)
    if rm_hit:
        return rm_hit
    if base.startswith("mkfs") or base in ("mke2fs", "format", "format.com"):
        return {"decision": "deny", "reason": f"DestructiveCommandGuard blocked disk format command `{base}`."}
    if base == "diskutil" and args and strip_quotes(args[0]).lower().startswith("erasedisk"):
        return {"decision": "deny", "reason": "DestructiveCommandGuard blocked `diskutil eraseDisk`."}
    if base == "dd" and any("of=/dev/" in strip_quotes(a) for a in args):
        return {"decision": "deny", "reason": "DestructiveCommandGuard blocked raw device write (`dd of=/dev/...`)."}
    if base in DB_CLIS:
        joined = " ".join(strip_quotes(a) for a in args)
        if re.search(r"\b(?:DROP\s+(?:DATABASE|SCHEMA)|TRUNCATE\s+TABLE)\b", joined, re.IGNORECASE):
            return {"decision": "deny", "reason": f"DestructiveCommandGuard blocked destructive SQL via `{base}`."}
    if base in ("git", "git.exe"):
        return _check_git_segment(args)
    return None


def check_destructive_command(cmd: str, depth: int = 0) -> Optional[GuardDecision]:
    """Evaluate shell command segments for destructive FS, disk, SQL, or git actions."""
    if not cmd or depth > 3:
        return None
    if re.search(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", cmd):
        return {"decision": "deny", "reason": "DestructiveCommandGuard blocked fork bomb."}
    for seg in split_shell_segments(cmd):
        verdict = _check_segment(seg, depth)
        if verdict:
            return verdict
    return None
