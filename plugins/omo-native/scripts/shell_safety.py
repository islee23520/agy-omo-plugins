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

from shell_parse import (  # noqa: F401
    GIT_VALUE_FLAGS as _GIT_VALUE_FLAGS,
    SHELL_WRAPPERS,
    ends_with_background_op,
    extract_git_subcommand,
    split_shell_segments,
    split_shell_segments_meta,
    strip_env_wrappers as _strip_env_wrappers,
    strip_quotes,
    unwrap_shell_arg as _unwrap_shell_arg,
)

DB_CLIS: Final[frozenset[str]] = frozenset({"psql", "mysql", "sqlite3", "sqlcmd", "mongosh"})
CATASTROPHIC_RM_TARGETS: Final[frozenset[str]] = frozenset(
    {"/", "/*", "~", "~/", "$HOME", "${HOME}", "%USERPROFILE%", ".", "..", "\\"}
)


class GuardDecision(TypedDict, total=False):
    decision: str
    reason: str


def _check_rm_segment(cmd_base: str, args: List[str]) -> Optional[GuardDecision]:
    plain = [strip_quotes(a) for a in args]
    if cmd_base in ("rm", "rm.exe"):
        flags = "".join(a for a in plain if a.startswith("-"))
        if ("r" in flags or "R" in flags or "--recursive" in plain) and ("f" in flags or "--force" in plain):
            for tgt in (a for a in plain if not a.startswith("-")):
                norm = tgt.rstrip("/") or "/"
                if norm in CATASTROPHIC_RM_TARGETS or re.match(r"^[a-zA-Z]:[/\\]?$", norm):
                    return {"decision": "deny", "reason": f"DestructiveCommandGuard blocked catastrophic `rm -rf {tgt}`."}
    if cmd_base in ("rd", "rmdir", "del") and any(a.lower() in ("/s", "/q", "/f") for a in plain):
        for tgt in plain:
            if not tgt.startswith("/") and re.match(r"^(?:[a-zA-Z]:[/\\]?|%USERPROFILE%|~)$", tgt, re.IGNORECASE):
                return {"decision": "deny", "reason": f"DestructiveCommandGuard blocked `{cmd_base} {tgt}`."}
    return None


def _resolve_git_effective_cwd(args: List[str], base_cwd: str) -> str:
    """Resolve effective working directory across any leading `git -C <dir>` flags."""
    cur = base_cwd
    i = 0
    while i < len(args):
        tok = strip_quotes(args[i])
        if tok == "-C" and i + 1 < len(args):
            d = strip_quotes(args[i + 1])
            cur = d if os.path.isabs(d) else (os.path.join(cur, d) if cur else d)
            i += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            d = tok[2:]
            cur = d if os.path.isabs(d) else (os.path.join(cur, d) if cur else d)
            i += 1
            continue
        if tok in _GIT_VALUE_FLAGS:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        break
    return cur


def _check_git_segment(args: List[str], cwd: str = "") -> Optional[GuardDecision]:
    sub, rest = extract_git_subcommand(args)
    if not sub:
        return None
    if sub == "push":
        has_force = any(a in ("-f", "--force") for a in rest)
        has_lease = any(a.startswith("--force-with-lease") for a in rest)
        if has_force and not has_lease:
            is_protected = any(a in ("main", "master") or a.endswith((":main", ":master")) for a in rest)
            if is_protected:
                return {"decision": "deny", "reason": "DestructiveCommandGuard blocked force-push to main/master."}
            return {"decision": "force_ask", "reason": "Force-push (`git push --force`) requires confirmation."}
    elif sub == "worktree" and rest:
        wsub = strip_quotes(rest[0]).lower()
        wargs = [strip_quotes(a) for a in rest[1:]]
        if wsub == "add":
            for i, tok in enumerate(wargs):
                if tok in ("-b", "-B") and i + 1 < len(wargs) and ":" in wargs[i + 1]:
                    return {"decision": "deny", "reason": f"WorktreeGuard blocked invalid branch name with colon (`{wargs[i + 1]}`)."}
                if tok.startswith(("-b", "-B")) and len(tok) > 2 and ":" in tok[2:]:
                    return {"decision": "deny", "reason": f"WorktreeGuard blocked invalid branch name with colon (`{tok[2:]}`)."}
        elif wsub == "remove" and cwd:
            from worktree_hygiene import is_cwd_inside_path, resolve_worktree_remove_target  # noqa: PLC0415

            git_cwd = _resolve_git_effective_cwd(args, cwd)
            for tok in (a for a in wargs if not a.startswith("-")):
                target = resolve_worktree_remove_target(git_cwd or cwd, tok, caller_cwd=cwd)
                if is_cwd_inside_path(cwd, target):
                    return {"decision": "force_ask", "reason": f"WorktreeGuard: current shell cwd is inside `{tok}`; removing it can brick subsequent commands."}
    elif sub == "reset" and "--hard" in rest:
        return {"decision": "force_ask", "reason": "`git reset --hard` discards uncommitted changes; confirm."}
    elif sub == "clean" and any(a.startswith("-f") or "--force" in a for a in rest):
        return {"decision": "force_ask", "reason": "`git clean -f` deletes untracked files; confirm."}
    elif sub == "checkout" and "--" in rest and "." in rest:
        return {"decision": "force_ask", "reason": "`git checkout -- .` discards working-tree edits; confirm."}
    elif sub == "restore" and "." in rest:
        return {"decision": "force_ask", "reason": "`git restore .` discards working-tree edits; confirm."}
    elif sub == "branch" and "-D" in rest:
        return {"decision": "force_ask", "reason": "`git branch -D` force-deletes a branch; confirm."}
    return None


BENIGN_INSPECTORS: Final[frozenset[str]] = frozenset({"rg", "grep", "ag", "ack", "git", "pytest", "ruff"})
TOS_SCRIPT_TOKENS: Final[Tuple[str, ...]] = ("extract_cookies.py",)
TOS_UPSTREAM_RE: Final[re.Pattern[str]] = re.compile(r"[/\\]ultimate[-_]brows(?:ing|er)[/\\]", re.IGNORECASE)
TOS_BYPASS_API_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:connectCloakProfile|buildCloakBrowserArgs|findCloakBrowserPath|resolveCloakProfile|createCaptcha|injectCookies)\b")
TOS_INLINE_RUNNERS: Final[frozenset[str]] = frozenset({"bun", "bun.exe", "node", "node.exe", "python", "python3", "python.exe", "sh", "bash", "zsh", "pwsh", "powershell"})
GH_REMIND_SUBCMDS: Final[frozenset[str]] = frozenset({"pr", "issue", "api", "run", "repo", "release", "workflow", "search", "secret", "ruleset"})
_SHELL_C_FLAG_RE: Final[re.Pattern[str]] = re.compile(r"^-[a-z]*c[a-z]*$", re.IGNORECASE)


def is_raw_gh_cli_command(cmd: str) -> bool:
    """Return True when `cmd` directly invokes GitHub CLI (`gh pr|issue|api|...`) rather than the `github` skill."""
    if not cmd or "gh" not in cmd.lower():
        return False
    for seg in split_shell_segments(cmd):
        core = _strip_env_wrappers(seg)
        if len(core) < 2:
            continue
        base = os.path.basename(strip_quotes(core[0])).lower()
        sub = strip_quotes(core[1]).lower()
        if base in ("gh", "gh.exe") and sub in GH_REMIND_SUBCMDS:
            return True
    return False


def _check_tos_violation(raw_cmd: str, base: str, args: List[str]) -> Optional[GuardDecision]:
    plain = [strip_quotes(a) for a in args]
    joined = " ".join(plain)
    if base in BENIGN_INSPECTORS or base.startswith("python") and ("-m" in plain and "pytest" in plain):
        return None
    for tok in TOS_SCRIPT_TOKENS:
        if any(tok in p for p in ([raw_cmd, base] + plain)):
            return {"decision": "deny", "reason": f"ToSGuard blocked cookie extraction tool `{tok}`."}
    if TOS_UPSTREAM_RE.search(raw_cmd) or (
        base in TOS_INLINE_RUNNERS
        and (TOS_BYPASS_API_RE.search(joined) or TOS_UPSTREAM_RE.search(joined) or ("omowright" in joined and "cloak" in joined.lower()))
    ):
        return {"decision": "deny", "reason": "ToSGuard blocked prohibited Cloak/CAPTCHA/cookie or upstream ultimate-browsing invocation; use `omo-bundle_bsk` (`focused: false`) + `bsk_assist` human handoff."}
    return None


def _heredoc_has_co_authored_by(cmd_slice: str, rest: List[str]) -> bool:
    delim = ""
    for i, tok in enumerate(rest):
        pos = tok.find("<<")
        if pos >= 0:
            raw = tok[pos + 2 :].lstrip("-")
            delim = strip_quotes(raw) if raw else (strip_quotes(rest[i + 1]) if i + 1 < len(rest) else "")
            if delim:
                break
    if not delim:
        return False
    m = re.search(rf"<<-?\s*['\"]?{re.escape(delim)}['\"]?[^\n]*\n([\s\S]*?)(?:\n[ \t]*{re.escape(delim)}(?:\s|$)|\Z)", cmd_slice)
    return bool(m and "co-authored-by:" in m.group(1).lower())


def _reads_stdin_commit_msg(rest: List[str]) -> bool:
    for i, tok in enumerate(rest):
        if tok in ("-F-", "--file=-") or (tok in ("-F", "--file") and i + 1 < len(rest) and rest[i + 1] == "-"):
            return True
    return False


def has_git_commit_co_authored_by(cmd: str, depth: int = 0) -> bool:
    """Return True only when an actual `git commit` segment (or nested shell `-c`) carries `Co-Authored-By:`."""
    if not cmd or depth > 3 or "co-authored-by:" not in cmd.lower():
        return False
    pipe_has_cab = False
    for seg, prev_op, seg_start in split_shell_segments_meta(cmd):
        seg_has_cab = "co-authored-by:" in " ".join(seg).lower()
        core = _strip_env_wrappers(seg)
        if not core:
            pipe_has_cab = (pipe_has_cab or seg_has_cab) if prev_op == "|" else seg_has_cab
            continue
        base = os.path.basename(strip_quotes(core[0])).lower()
        args = core[1:]
        if base in ("bash", "sh", "zsh") and depth < 3:
            for i, a in enumerate(args):
                if _SHELL_C_FLAG_RE.match(strip_quotes(a)) and i + 1 < len(args) and has_git_commit_co_authored_by(_unwrap_shell_arg(args[i + 1]), depth + 1):
                    return True
        if base in ("git", "git.exe"):
            sub, rest = extract_git_subcommand(args)
            if sub == "commit" and (
                "co-authored-by:" in " ".join(rest).lower()
                or _heredoc_has_co_authored_by(cmd[seg_start:], rest)
                or (prev_op == "|" and pipe_has_cab and _reads_stdin_commit_msg(rest))
            ):
                return True
        pipe_has_cab = (pipe_has_cab or seg_has_cab) if prev_op == "|" else seg_has_cab
    return False


def _check_segment(tokens: List[str], depth: int = 0, cwd: str = "") -> Optional[GuardDecision]:
    core = _strip_env_wrappers(tokens)
    if not core:
        return None
    raw_cmd = strip_quotes(core[0])
    base = os.path.basename(raw_cmd).lower()
    args = core[1:]

    if base in ("bash", "sh", "zsh") and depth < 3:
        for i, a in enumerate(args):
            if _SHELL_C_FLAG_RE.match(strip_quotes(a)) and i + 1 < len(args):
                nested = check_destructive_command(_unwrap_shell_arg(args[i + 1]), depth + 1, cwd=cwd)
                if nested:
                    return nested
    for hit in (_check_tos_violation(raw_cmd, base, args), _check_rm_segment(base, args)):
        if hit:
            return hit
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
        return _check_git_segment(args, cwd=cwd)
    return None


def check_destructive_command(cmd: str, depth: int = 0, cwd: str = "") -> Optional[GuardDecision]:
    """Evaluate shell command segments for destructive FS, disk, SQL, or git actions (`deny` beats `force_ask`)."""
    if not cmd or depth > 3:
        return None
    if re.search(r":\(\)\s*\{\s*:\s*\|\s*:\s*&\s*\}\s*;\s*:", cmd):
        return {"decision": "deny", "reason": "DestructiveCommandGuard blocked fork bomb."}
    first_ask: Optional[GuardDecision] = None
    for seg in split_shell_segments(cmd):
        verdict = _check_segment(seg, depth, cwd=cwd)
        if not verdict:
            continue
        if verdict.get("decision") == "deny":
            return verdict
        if first_ask is None:
            first_ask = verdict
    return first_ask
