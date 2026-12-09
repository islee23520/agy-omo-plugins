#!/usr/bin/env python3
"""Structural shell-command classifier for OmO `claim-receipt` verification."""
from __future__ import annotations

import os
import re
from typing import Final, List, Optional

from shell_safety import split_shell_segments, strip_quotes

WRAPPERS: Final[frozenset[str]] = frozenset(
    {"env", "sudo", "command", "nohup", "exec", "time", "nice", "npx", "bunx", "pnpx"}
)
RUN_WRAPPERS: Final[frozenset[str]] = frozenset({"uv", "poetry", "pdm", "pipx", "hatch", "rye"})
NON_CHECK_CMDS: Final[frozenset[str]] = frozenset({
    "ls", "dir", "cat", "head", "tail", "rg", "grep", "egrep", "find", "fd", "pwd", "which", "echo", "printf",
    "cd", "mkdir", "rm", "mv", "cp", "touch", "chmod", "chown", "ln", "export", "unset", "true", "false", "sleep",
    "wc", "sort", "uniq", "awk", "sed", "cut", "tr", "jq", "git", "git.exe",
})
SHELL_CMDS: Final[frozenset[str]] = frozenset({"bash", "sh", "zsh"})
PKG_RUNNERS: Final[frozenset[str]] = frozenset({"bun", "npm", "pnpm", "yarn", "make", "just", "task", "vp"})
LOOKUP_CMDS: Final[frozenset[str]] = frozenset({"rg", "grep", "egrep", "cat", "head", "tail", "ls", "find", "fd", "sg", "ast-grep"})
SSH_ARG_FLAGS: Final[frozenset[str]] = frozenset(list("BbcDEeFIiJLlmOoPpQRSWw"))
HC_EXEC_ARG_FLAGS: Final[frozenset[str]] = frozenset({"--on", "-m", "--machine", "--cwd", "--timeout", "-t"})
GH_CHECK_API_RE: Final[re.Pattern[str]] = re.compile(r"(?:check-runs|check-suites|/status(?:es)?\b)", re.IGNORECASE)


def _strip_wrappers(tokens: List[str]) -> List[str]:
    idx = 0
    while idx < len(tokens):
        low = os.path.basename(strip_quotes(tokens[idx]).lower())
        if low in WRAPPERS:
            idx += 1
            while idx < len(tokens) and strip_quotes(tokens[idx]).startswith("-"):
                idx += 1
            continue
        if low == "timeout":
            idx += 1
            while idx < len(tokens) and strip_quotes(tokens[idx]).startswith("-"):
                idx += 2 if strip_quotes(tokens[idx]) in ("-k", "-s", "--kill-after", "--signal") else 1
            idx += 1
            continue
        if low in RUN_WRAPPERS and idx + 1 < len(tokens) and strip_quotes(tokens[idx + 1]).lower() == "run":
            idx += 2
            continue
        if (low == "bun" and idx + 1 < len(tokens) and strip_quotes(tokens[idx + 1]).lower() == "x") or (
            low == "pnpm" and idx + 1 < len(tokens) and strip_quotes(tokens[idx + 1]).lower() == "exec"
        ):
            idx += 2
            continue
        if "=" in tokens[idx] and not tokens[idx].startswith("-"):
            idx += 1
            continue
        break
    return tokens[idx:]


def _script_target_cat(name: str) -> Optional[str]:
    low = name.lower()
    if re.match(r"^test(?::|$)", low):
        return "test"
    if re.match(r"^(?:typecheck|type-check|check)(?::|$)", low):
        return "typecheck"
    if re.match(r"^lint(?::|$)", low):
        return "lint"
    if re.match(r"^build(?::|$)", low):
        return "build"
    return None


def _unwrap_ssh(args: List[str]) -> Optional[str]:
    idx = 0
    while idx < len(args) and strip_quotes(args[idx]).startswith("-"):
        tok = strip_quotes(args[idx])
        idx += 2 if (len(tok) == 2 and tok[1] in SSH_ARG_FLAGS) else 1
    if idx >= len(args):
        return None
    rest = args[idx + 1 :]
    if rest and strip_quotes(rest[0]) == "--":
        rest = rest[1:]
    return " ".join(strip_quotes(t) for t in rest) if rest else None


def _unwrap_hc_exec(args: List[str]) -> Optional[str]:
    if not args or strip_quotes(args[0]).lower() != "exec":
        return None
    idx = 1
    while idx < len(args) and strip_quotes(args[idx]).startswith("-"):
        tok = strip_quotes(args[idx]).lower()
        idx += 2 if tok in HC_EXEC_ARG_FLAGS else 1
    rest = args[idx:]
    return " ".join(strip_quotes(t) for t in rest) if rest else None


def _classify_segment(seg: List[str], depth: int = 0) -> List[str]:
    core = _strip_wrappers(seg)
    if not core:
        return []
    base = os.path.basename(strip_quotes(core[0])).lower()
    plain = [strip_quotes(t).lower() for t in core[1:]]
    if base in ("ssh", "ssh.exe") and depth < 3:
        inner = _unwrap_ssh(core[1:])
        return classify_command(inner, _depth=depth + 1) if inner else []
    if base in ("hc", "hc.exe") and depth < 3:
        inner = _unwrap_hc_exec(core[1:])
        return classify_command(inner, _depth=depth + 1) if inner else []
    if base in SHELL_CMDS:
        c_idx = next((i for i, t in enumerate(plain) if re.match(r"^-[a-z]*c$", t)), -1)
        if c_idx >= 0 and c_idx + 2 < len(core) and depth < 3:
            return classify_command(strip_quotes(core[c_idx + 2]), _depth=depth + 1)
        return ["run"] if plain else []
    if re.match(r"^python(?:3(?:\.\d+)?)?(?:\.exe)?$", base):
        if "-m" in plain:
            m_idx = plain.index("-m")
            return _classify_segment(core[m_idx + 2 :], depth + 1) if m_idx + 2 < len(core) else []
        if any(os.path.basename(t).startswith(("check-no-excuse-rules", "check-test-junk")) for t in plain):
            return ["lint"]
        return ["run"] if plain else []
    if base in NON_CHECK_CMDS:
        return []
    sub = next((t for t in plain if not t.startswith("-")), "")
    if base in ("pytest", "vitest", "jest", "mocha", "unittest") or (base in ("playwright", "cargo", "go", "deno") and sub == "test"):
        return ["test"]
    if base in ("gh", "gh.exe") and (
        (sub == "pr" and ("checks" in plain or ("view" in plain and any("statuscheckrollup" in t for t in plain))))
        or (sub == "run" and any(x in plain for x in ("view", "watch")))
        or (sub == "api" and any(GH_CHECK_API_RE.search(t) for t in plain))
    ):
        return ["test"]
    if base == "tsc" and ("-b" in plain or "--build" in plain):
        return ["build"]
    if base in ("tsc", "tsgo", "mypy", "pyright", "basedpyright") or (base == "cargo" and sub == "check"):
        return ["typecheck"]
    if (
        base in ("ruff", "eslint", "oxlint", "flake8", "clippy")
        or (base == "biome" and sub in ("check", "lint", "ci"))
        or (base == "cargo" and sub == "clippy")
        or (base == "go" and sub == "vet")
        or (base == "agy" and sub == "plugin" and "validate" in plain)
    ):
        return ["lint"]
    if (base in ("build", "vite", "next") and (base == "build" or sub == "build")) or (base in ("cargo", "go") and sub == "build"):
        return ["build"]
    if base == "vp":
        if sub == "test":
            return ["test"]
        if sub == "check":
            return ["typecheck", "lint"]
        if sub == "lint":
            return ["lint"]
        if sub == "run":
            pos = [t for t in plain if not t.startswith("-")]
            cat = _script_target_cat(pos[1]) if len(pos) > 1 else None
            return [cat] if cat else []
    if base in PKG_RUNNERS:
        pos = [t for t in plain if not t.startswith("-")]
        target = pos[1] if (pos and pos[0] == "run" and len(pos) > 1) else (pos[0] if pos else "")
        cat = _script_target_cat(target)
        return [cat] if cat else (["run"] if target else [])
    if base in ("node", "deno", "tsx", "agy", "curl") or "/" in strip_quotes(core[0]):
        return ["run"]
    return []


def is_lookup_command(cmd: str, _depth: int = 0) -> bool:
    """Return True when `cmd` runs a codebase inspection/lookup command (`rg`, `grep`, `git grep`/`show`, etc.)."""
    if not cmd or not cmd.strip() or _depth > 3:
        return False
    for seg in split_shell_segments(cmd):
        core = _strip_wrappers(seg)
        if not core:
            continue
        base = os.path.basename(strip_quotes(core[0])).lower()
        if base in ("ssh", "ssh.exe") and _depth < 3:
            inner = _unwrap_ssh(core[1:])
            if inner and is_lookup_command(inner, _depth=_depth + 1):
                return True
            continue
        if base in ("hc", "hc.exe") and _depth < 3:
            inner = _unwrap_hc_exec(core[1:])
            if inner and is_lookup_command(inner, _depth=_depth + 1):
                return True
            continue
        if base in SHELL_CMDS and _depth < 3:
            plain = [strip_quotes(t).lower() for t in core[1:]]
            c_idx = next((i for i, t in enumerate(plain) if re.match(r"^-[a-z]*c$", t)), -1)
            if c_idx >= 0 and c_idx + 2 < len(core) and is_lookup_command(strip_quotes(core[c_idx + 2]), _depth=_depth + 1):
                return True
            continue
        if base in LOOKUP_CMDS:
            return True
        if base in ("git", "git.exe"):
            plain = [strip_quotes(t).lower() for t in core[1:] if not strip_quotes(t).startswith("-")]
            if plain and plain[0] in ("grep", "show", "ls-files"):
                return True
    return False


def classify_command(cmd: str, _depth: int = 0) -> List[str]:
    """Classify shell command structurally into OmO check categories (`test`/`typecheck`/`lint`/`build`/`run`)."""
    if not cmd or not cmd.strip() or _depth > 3:
        return []
    categories: List[str] = []
    for seg in split_shell_segments(cmd):
        categories.extend(_classify_segment(seg, _depth))
    return sorted(set(categories))
