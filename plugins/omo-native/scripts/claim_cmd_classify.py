#!/usr/bin/env python3
"""Structural shell-command classifier for OmO `claim-receipt` verification."""
from __future__ import annotations

import os
import re
from typing import Final, List, Optional, Tuple

from shell_safety import ends_with_background_op, split_shell_segments, split_shell_segments_meta, strip_quotes

_GLOBAL_INFO_FLAGS: Final[frozenset[str]] = frozenset({"--help", "-h", "-?", "--version", "--versions", "--help-all"})
_PY_INFO_FLAGS: Final[frozenset[str]] = frozenset({"-V", "-VV", "--help-env", "--help-xoptions"})
_NODE_INFO_FLAGS: Final[frozenset[str]] = frozenset({"-v", "--v8-options", "--completion-bash", "--check", "-c"})
_JS_VER_RUNNERS: Final[frozenset[str]] = frozenset({"npm", "pnpm", "yarn", "bun", "npx", "bunx", "pnpx"})
_PYTEST_NOEXEC: Final[frozenset[str]] = frozenset({"--collect-only", "--collectonly", "--co", "--markers", "--fixtures", "--fixtures-per-test", "--funcargs", "--setup-plan", "--setup-only", "--cache-show"})


def _clean_tok(tok: str) -> str:
    q, out, hit_redir = None, [], False
    for ch in tok:
        if q is not None:
            if ch == q: q = None
            else: out.append(ch)
        elif ch in ("'", '"'): q = ch
        elif ch in (">", "<"):
            if out and out[-1] == "&": out.pop()
            hit_redir = True; break
        else: out.append(ch)
    res = "".join(out)
    return "" if (hit_redir and res.isdigit()) else res


_NODE_VAL_FLAGS: Final[frozenset[str]] = frozenset({"-r", "--require", "--import", "--loader", "--experimental-loader", "-C", "--conditions", "--env-file", "--env-file-if-exists", "--test-name-pattern", "--test-reporter", "--test-reporter-destination", "--test-shard", "--test-concurrency", "--test-timeout"})


def _node_has_test_flag(raw_args: List[str]) -> bool:
    i = 0
    while i < len(raw_args):
        a = raw_args[i]
        if not a: i += 1; continue
        al = a.lower()
        if al == "--test": return True
        if a == "--" or not a.startswith("-") or a == "-": return False
        i += 2 if ((a in ("-r", "-C") or al in _NODE_VAL_FLAGS) and i + 1 < len(raw_args)) else 1
    return False


_TSC_NOEXEC: Final[frozenset[str]] = frozenset({"--dry", "--showconfig", "--init", "--all", "--clean", "--listfilesonly", "--print-config"})


def _is_zero_int(s: str) -> bool:
    s = s.strip().lstrip("+").replace("_", "")
    if not s: return False
    try: return (int(s, 10) if s.isdigit() else int(s, 0)) == 0
    except ValueError: return False


def _go_non_exec(plain: List[str], sub: str) -> bool:
    for i, t in enumerate(plain):
        if not t.startswith("-"): continue
        g = re.sub(r"^--?(?:test\.)?", "", t)
        if g == "n" or (g.startswith("n=") and g.split("=", 1)[1] not in ("false", "0", "f")): return True
        if sub == "test":
            if g in ("c", "list") or g.startswith("list=") or (g.startswith("c=") and g.split("=", 1)[1] not in ("false", "0", "f")): return True
            if (g.startswith("count=") and _is_zero_int(g.split("=", 1)[1])) or (g == "count" and i + 1 < len(plain) and _is_zero_int(plain[i + 1])): return True
    return False


def _has_info_flag(raw_args: List[str], extra_raw: frozenset[str] = frozenset(), allow_short_bundle: bool = True) -> bool:
    return any(t.lower() in _GLOBAL_INFO_FLAGS or t == "-V" or (allow_short_bundle and t.startswith("-") and not t.startswith("--") and any(c in t[1:] for c in "Vh")) or t in extra_raw for t in raw_args)

WRAPPERS: Final[frozenset[str]] = frozenset({"env", "sudo", "command", "nohup", "exec", "time", "nice", "npx", "bunx", "pnpx"})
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
                tok = strip_quotes(tokens[idx])
                if _has_info_flag([tok]) or (low == "command" and not tok.startswith("--") and any(c in tok[1:] for c in "vV")) or (low in _JS_VER_RUNNERS and tok.lower() == "-v"): return []
                idx += 1
            continue
        if low == "timeout":
            idx += 1
            while idx < len(tokens) and strip_quotes(tokens[idx]).startswith("-"):
                tok = strip_quotes(tokens[idx])
                if _has_info_flag([tok]): return []
                idx += 2 if tok in ("-k", "-s", "--kill-after", "--signal") else 1
            idx += 1
            continue
        if low in RUN_WRAPPERS:
            j = idx + 1
            while j < len(tokens) and strip_quotes(tokens[j]).startswith("-"):
                if _has_info_flag([strip_quotes(tokens[j])]): return []
                j += 1
            if j < len(tokens) and strip_quotes(tokens[j]).lower() == "run": idx = j + 1; continue
        if (low == "bun" and idx + 1 < len(tokens) and strip_quotes(tokens[idx + 1]).lower() == "x") or (low == "pnpm" and idx + 1 < len(tokens) and strip_quotes(tokens[idx + 1]).lower() == "exec"): idx += 2; continue
        if "=" in tokens[idx] and not tokens[idx].startswith("-"): idx += 1; continue
        break
    return tokens[idx:]


def _script_target_cat(name: str) -> Optional[str]:
    low = name.lower()
    for pat, cat in ((r"^test(?::|$)", "test"), (r"^(?:typecheck|type-check|check)(?::|$)", "typecheck"), (r"^lint(?::|$)", "lint"), (r"^build(?::|$)", "build")):
        if re.match(pat, low): return cat
    return None


def _unwrap_ssh(args: List[str]) -> Optional[str]:
    idx = 0
    while idx < len(args) and strip_quotes(args[idx]).startswith("-"):
        tok = strip_quotes(args[idx])
        if _has_info_flag([tok]): return None
        idx += 2 if (len(tok) == 2 and tok[1] in SSH_ARG_FLAGS) else 1
    if idx >= len(args): return None
    rest = args[idx + 1 :]
    if rest and strip_quotes(rest[0]) == "--": rest = rest[1:]
    return " ".join(strip_quotes(t) for t in rest) if rest else None


def _unwrap_hc_exec(args: List[str]) -> Optional[str]:
    if not args or strip_quotes(args[0]).lower() != "exec": return None
    idx = 1
    while idx < len(args) and strip_quotes(args[idx]).startswith("-"):
        idx += 2 if strip_quotes(args[idx]).lower() in HC_EXEC_ARG_FLAGS else 1
    return " ".join(strip_quotes(t) for t in args[idx:]) if idx < len(args) else None


def _classify_segment(seg: List[str], depth: int = 0) -> List[str]:
    core = _strip_wrappers(seg)
    if not core:
        return []
    base = os.path.basename(strip_quotes(core[0])).lower()
    raw_args = [_clean_tok(t) for t in core[1:]]
    plain = [t.lower() for t in raw_args]
    if base in ("ssh", "ssh.exe") and depth < 3:
        inner = _unwrap_ssh(core[1:])
        return classify_command(inner, _depth=depth + 1) if inner else []
    if base in ("hc", "hc.exe") and depth < 3:
        if _has_info_flag(raw_args[:1]): return []
        inner = _unwrap_hc_exec(core[1:])
        return classify_command(inner, _depth=depth + 1) if inner else []
    if base in SHELL_CMDS:
        i = 0
        while i < len(raw_args):
            a, al = raw_args[i], plain[i]
            if a == "--" or not a.startswith("-") or a == "-": break
            if _has_info_flag([a]) or a in ("--noexec", "--dump-strings", "--dump-po-strings") or al == "-onoexec" or (not a.startswith("--") and any(c in a[1:] for c in "nD")): return []
            if a == "-o" and i + 1 < len(raw_args):
                if plain[i + 1] == "noexec": return []
                i += 2; continue
            if re.match(r"^-[a-z]*c$", al):
                return classify_command(strip_quotes(core[i + 2]), _depth=depth + 1) if (i + 2 < len(core) and depth < 3) else []
            i += 1
        return ["run"] if plain else []
    if re.match(r"^python(?:3(?:\.\d+)?)?(?:\.exe)?$", base):
        if _has_info_flag(raw_args, _PY_INFO_FLAGS): return []
        i = 0
        while i < len(raw_args):
            a = raw_args[i]
            if a == "-m": return _classify_segment(core[i + 2 :], depth + 1) if i + 2 < len(core) else []
            if a == "--" or not a.startswith("-") or a == "-": break
            if not a.startswith("--") and any(c in a[1:] for c in "Vhc"): return []
            i += 2 if a in ("-W", "-X") else 1
        if any(os.path.basename(t).startswith(("check-no-excuse-rules", "check-test-junk")) for t in plain):
            return ["lint"]
        return ["run"] if plain else []
    if base in NON_CHECK_CMDS:
        return []
    if _has_info_flag(raw_args, allow_short_bundle=(base not in ("go", "go.exe"))) or (base in ("node", "node.exe", "tsc", "tsgo") and any(t in ("-v", "-c") or t.lower() in _NODE_INFO_FLAGS - {"-v", "-c"} for t in raw_args)) or (base in ("tsc", "tsgo") and any(t in _TSC_NOEXEC for t in plain)) or (base in _JS_VER_RUNNERS and "-v" in plain):
        return []
    sub = next((t for t in plain if not t.startswith("-")), "")
    node_test = base in ("node", "node.exe") and _node_has_test_flag(raw_args)
    go_exec_ok = base in ("go", "go.exe") and not _go_non_exec(plain, sub)
    cargo_test_ok = base == "cargo" and sub == "test" and not any(t in ("--no-run", "--list") for t in plain)
    if (
        (base in ("pytest", "vitest", "jest", "mocha", "unittest") and not any(t in _PYTEST_NOEXEC or t.startswith("--cache-show=") for t in plain))
        or (go_exec_ok and sub == "test") or cargo_test_ok
        or (base in ("playwright", "deno", "flutter", "flutter.bat", "dart", "dart.exe") and sub == "test")
        or node_test
    ):
        return ["test"]
    if base in ("gh", "gh.exe") and (
        (sub == "pr" and ("checks" in plain or ("view" in plain and any("statuscheckrollup" in t for t in plain))))
        or (sub == "run" and any(x in plain for x in ("view", "watch")))
        or (sub == "api" and any(GH_CHECK_API_RE.search(t) for t in plain))
    ):
        return ["test"]
    if base in ("tsc", "tsgo") and ("-b" in plain or "--build" in plain):
        return [] if "-d" in plain else ["build"]
    if base in ("tsc", "tsgo", "mypy", "pyright", "basedpyright") or (base == "cargo" and sub == "check"): return ["typecheck"]
    if base in ("ruff", "eslint", "oxlint", "flake8", "clippy") or (base == "biome" and sub in ("check", "lint", "ci")) or (base == "cargo" and sub == "clippy") or (go_exec_ok and sub == "vet") or (base in ("flutter", "flutter.bat", "dart", "dart.exe") and sub == "analyze") or (base in ("dart", "dart.exe") and sub == "format" and "--set-exit-if-changed" in plain) or (base == "agy" and sub == "plugin" and "validate" in plain): return ["lint"]
    if (base in ("build", "vite", "next") and (base == "build" or sub == "build")) or (base == "cargo" and sub == "build") or (go_exec_ok and sub == "build") or (base in ("flutter", "flutter.bat") and sub == "build") or (base in ("dart", "dart.exe") and sub == "compile"): return ["build"]
    if base == "vp":
        if sub in ("test", "lint"): return [sub]
        if sub == "check": return ["typecheck", "lint"]
        if sub == "run":
            pos = [t for t in plain if not t.startswith("-")]
            cat = _script_target_cat(pos[1]) if len(pos) > 1 else None
            return [cat] if cat else []
    if base in PKG_RUNNERS:
        if base == "make" and any(t in ("-n", "-t", "-q", "--just-print", "--dry-run", "--recon", "--touch", "--question") or (t.startswith("-") and not t.startswith("--") and any(c in t[1:] for c in "ntq")) for t in plain): return []
        pos = [t for t in plain if not t.startswith("-")]
        target = pos[1] if (pos and pos[0] == "run" and len(pos) > 1) else (pos[0] if pos else "")
        cat = _script_target_cat(target)
        return [cat] if cat else (["run"] if target else [])
    return ["run"] if (base in ("node", "deno", "tsx", "agy", "curl") or "/" in strip_quotes(core[0])) else []


def is_lookup_command(cmd: str, _depth: int = 0) -> bool:
    """Return True when `cmd` runs a codebase inspection/lookup command (`rg`, `grep`, `git grep`/`show`, etc.)."""
    if not cmd or not cmd.strip() or _depth > 3: return False
    for seg in split_shell_segments(cmd):
        core = _strip_wrappers(seg)
        if not core: continue
        base = os.path.basename(strip_quotes(core[0])).lower()
        if base in ("ssh", "ssh.exe") and _depth < 3:
            if (inner := _unwrap_ssh(core[1:])) and is_lookup_command(inner, _depth=_depth + 1): return True
            continue
        if base in ("hc", "hc.exe") and _depth < 3:
            if (inner := _unwrap_hc_exec(core[1:])) and is_lookup_command(inner, _depth=_depth + 1): return True
            continue
        if base in SHELL_CMDS and _depth < 3:
            plain = [strip_quotes(t).lower() for t in core[1:]]
            c_idx = next((i for i, t in enumerate(plain) if re.match(r"^-[a-z]*c$", t)), -1)
            if c_idx >= 0 and c_idx + 2 < len(core) and is_lookup_command(strip_quotes(core[c_idx + 2]), _depth=_depth + 1): return True
            continue
        if base in LOOKUP_CMDS: return True
        if base in ("git", "git.exe"):
            plain = [strip_quotes(t).lower() for t in core[1:] if not strip_quotes(t).startswith("-")]
            if plain and plain[0] in ("grep", "show", "ls-files"): return True
    return False


def classify_command(cmd: str, _depth: int = 0) -> List[str]:
    """Classify shell command structurally into OmO check categories (`test`/`typecheck`/`lint`/`build`/`run`)."""
    stripped = (cmd or "").strip()
    if not stripped or _depth > 3 or ends_with_background_op(cmd): return []
    groups: List[List[Tuple[List[str], str]]] = []
    for seg, prev_op, _ in split_shell_segments_meta(cmd):
        if not groups or prev_op in (";", "\n", "&"): groups.append([(seg, prev_op)])
        else: groups[-1].append((seg, prev_op))
    if not groups: return []
    final_grp = groups[-1]
    if any(op == "||" for _, op in final_grp): return []
    categories: List[str] = []
    for idx, (seg, _) in enumerate(final_grp):
        if idx + 1 < len(final_grp) and final_grp[idx + 1][1] == "|": continue
        categories.extend(_classify_segment(seg, _depth))
    return sorted(set(categories))
