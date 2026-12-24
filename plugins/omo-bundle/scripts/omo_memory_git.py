#!/usr/bin/env python3
"""Git repository, locking, identity resolution, and secret guards for OmO memory."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
import uuid

import omo_paths
from omo_memory_win import pid_alive as _pid_alive

HOME, IS_WIN = os.path.expanduser("~"), os.name == "nt"
_RO_GIT_CMDS = frozenset({"rev-parse", "ls-tree", "show", "status", "log", "diff", "cat-file"})
_BRANCH_WRITE_FLAGS = frozenset({"-d", "-D", "-m", "-M", "-c", "-C", "--delete", "--move", "--copy"})


def _is_ro_git_args(args: list) -> bool:
    if not args:
        return False
    cmd, rest = str(args[0]), [str(a) for a in args[1:]]
    if cmd in _RO_GIT_CMDS or (cmd == "remote" and (not rest or rest[0] in ("get-url", "show", "-v"))):
        return True
    return cmd == "branch" and all(a.startswith("-") and a not in _BRANCH_WRITE_FLAGS for a in rest)
DEFAULT_MAX_SYSTEM_BYTES, DEFAULT_MAX_EXT_BYTES, MAX_READ_BYTES = 20000, 4000, 40000

SECRET_PATTERNS = [
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("pem_block", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("vendor_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,}|glpat-[A-Za-z0-9_-]{16,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{30,})\b")),
    ("api_key_token", re.compile(r"\b(?:sk|pk)-(?:proj-|ant-|live_|test_)?[A-Za-z0-9_-]{16,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")),
    ("auth_header", re.compile(r"\bAuthorization\s*:\s*Bearer\s+[A-Za-z0-9+/_.-]{8,}", re.IGNORECASE)),
    ("credential_assignment", re.compile(r"\b(?:api[_ -]?key|access[_ -]?key(?:[_ -]?id)?|secret(?:[_ -]?(?:key|access[_ -]?key))?|(?:access|refresh|auth|session|id)[_ -]?token|password|passwd|client[_ -]?secret)\b[\"']?\s*[:=]\s*[\"']?(?!\$\{)(?!process\.env\.)(?!os\.environ)(?!redacted\b)(?!placeholder\b)[^\s\"',;}{]{6,}", re.IGNORECASE)),
]


class MemoryError(Exception):
    """Raised when an OmO memory validation, lock, or git operation fails."""


def memory_root() -> str:
    override = os.environ.get("OMO_MEMORY_HOME", "").strip()
    return os.path.abspath(os.path.expanduser(override)) if override else os.path.join(omo_paths.omo_home(), "memory")


def _resolve_memory_dir_env(agents_root: str) -> dict | None:  # noqa: DICT_OK
    raw = os.environ.get("OMO_MEMORY_DIR", "").strip()
    repo = os.path.abspath(os.path.expanduser(raw)) if raw else ""
    if not repo or not os.path.isdir(repo):
        return None
    if os.path.basename(repo) == "repo":
        parent = os.path.dirname(repo)
        return _identity_dict(os.path.basename(parent), os.path.dirname(parent))
    return _identity_dict(os.path.basename(repo) or "agent", agents_root)


def _strip_accents_lower(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _unicode_slug(base: str) -> str:
    parts, in_dash = [], False
    for ch in _strip_accents_lower(base):
        is_word = bool(unicodedata.category(ch) and unicodedata.category(ch)[0] in ("L", "M", "N"))
        if is_word or not in_dash:
            parts.append(ch if is_word else "-")
            in_dash = not is_word
    return unicodedata.normalize("NFC", "".join(parts)).strip("-")[:40].rstrip("-") or "agent"


def _ascii_slug(base: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", _strip_accents_lower(base)).strip("-")[:40].rstrip("-") or "agent"


def compute_agent_ids(hash_source: str, slug_source: str) -> tuple[str, str]:
    h8 = hashlib.sha256(hash_source.encode("utf-8")).hexdigest()[:8]
    return f"{_unicode_slug(slug_source)}-{h8}", f"{_ascii_slug(slug_source)}-{h8}"


def _identity_dict(agent_id: str, agents_root: str) -> dict:  # noqa: DICT_OK
    root = os.path.join(agents_root, agent_id)
    repo, runtime = os.path.join(root, "repo"), os.path.join(root, "runtime")
    return {"agent_id": agent_id, "root": root, "repo": repo, "runtime": runtime, "locks": os.path.join(runtime, "locks"), "exists": os.path.isdir(os.path.join(repo, ".git"))}


def find_git_root(path: str | None) -> str | None:
    if not path or not str(path).strip():
        return None
    cur = os.path.abspath(os.path.expanduser(str(path)))
    cur = os.path.dirname(cur) if os.path.isfile(cur) else cur
    while not os.path.exists(os.path.join(cur, ".git")):
        parent = os.path.dirname(cur)
        if parent == cur:
            return None
        cur = parent
    return cur


def _worktree_main_root(git_root: str) -> str | None:
    dot_git = os.path.join(git_root, ".git")
    if not os.path.isfile(dot_git):
        return None
    try:
        with open(dot_git, "r", encoding="utf-8", errors="ignore") as f:
            m = re.match(r"^gitdir:\s*(.+)$", f.readline().strip())
        if not m:
            return None
        gdir = os.path.abspath(os.path.join(git_root, m.group(1).strip()))
        with open(os.path.join(gdir, "commondir"), "r", encoding="utf-8", errors="ignore") as f:
            common = os.path.abspath(os.path.join(gdir, f.readline().strip()))
        return os.path.dirname(common) if os.path.basename(common) == ".git" else None
    except OSError:
        return None


def _identity_for_path(target: str, agents_root: str, slug_src: str | None = None) -> dict:  # noqa: DICT_OK
    uni_id, leg_id = compute_agent_ids(target, slug_src or os.path.basename(target) or "agent")
    chosen = leg_id if (leg_id != uni_id and not os.path.exists(os.path.join(agents_root, uni_id)) and os.path.exists(os.path.join(agents_root, leg_id))) else uni_id
    return _identity_dict(chosen, agents_root)


def _existing_identity(target: str, agents_root: str) -> tuple[dict, bool]:  # noqa: DICT_OK
    ident = _identity_for_path(target, agents_root)
    if ident["exists"]:
        return ident, True
    real = os.path.realpath(target)
    real_ident = _identity_for_path(real, agents_root) if real != target else ident
    return (real_ident, True) if real_ident["exists"] else (ident, False)


def resolve_identity(cwd: str | None = None, agent_id: str | None = None) -> dict:  # noqa: DICT_OK
    agents_root = os.path.join(memory_root(), "agents")
    if agent_id and str(agent_id).strip():
        raw = str(agent_id).strip()
        if any(x in raw for x in ("/", "\\", "..", "\x00")):
            raise MemoryError(f"Invalid agent_id: {raw!r}")
        if os.path.isdir(os.path.join(agents_root, raw, "repo")) or re.match(r"^.+-[0-9a-f]{8}$", raw):
            return _identity_dict(raw, agents_root)
        return _identity_for_path(raw, agents_root, raw)
    mem_env = _resolve_memory_dir_env(agents_root)
    if mem_env is not None and not cwd:
        return mem_env
    target = os.path.abspath(os.path.expanduser(cwd)) if cwd else os.path.abspath(HOME)
    direct, found = _existing_identity(target, agents_root)
    if found:
        return direct
    git_root = find_git_root(target)
    if not git_root:
        return _identity_for_path(os.path.realpath(target), agents_root)
    root_ident, found = _existing_identity(git_root, agents_root)
    if found:
        return root_ident
    main_root = _worktree_main_root(git_root)
    if main_root:
        main_ident, mfound = _existing_identity(main_root, agents_root)
        if mfound:
            return main_ident
    return _identity_for_path(os.path.realpath(main_root or git_root or target), agents_root)


def git_run(repo: str, args: list, timeout: int = 15, input_text: str | None = None, extra_env: dict | None = None):
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if _is_ro_git_args(args):
        env.setdefault("GIT_OPTIONAL_LOCKS", "0")
    if extra_env:
        env.update(extra_env)
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    return subprocess.run(
        ["git", "-C", repo, "-c", "core.quotepath=false", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
        input=input_text.encode("utf-8") if input_text is not None else None,
        capture_output=True, timeout=timeout, env=env, **kwargs,
    )


def head_sha(repo: str) -> str | None:
    if not os.path.isdir(os.path.join(repo, ".git")):
        return None
    r = git_run(repo, ["rev-parse", "--verify", "-q", "HEAD"])
    return (r.stdout.decode("utf-8", errors="replace").strip() or None) if r.returncode == 0 else None


def git_files_at_head(repo: str, sha: str) -> list:
    r = git_run(repo, ["ls-tree", "-r", "--name-only", "-z", sha])
    if r.returncode != 0:
        return []
    return sorted(p.decode("utf-8", errors="replace") for p in r.stdout.split(b"\x00") if p and p.endswith(b".md"))


def git_show(repo: str, sha: str, rel: str) -> str | None:
    r = git_run(repo, ["show", f"{sha}:{rel}"])
    return r.stdout.decode("utf-8", errors="replace") if r.returncode == 0 else None


def git_commit_args(agent_id: str, reason: str) -> list:
    return ["-c", "user.name=agy", "-c", f"user.email={agent_id}@omo.local", "commit", "-m", reason.strip() or "agy memory update"]


def list_durable_identities() -> list:
    agents_root = os.path.join(memory_root(), "agents")
    out = []
    for name in (sorted(os.listdir(agents_root)) if os.path.isdir(agents_root) else []):
        repo = os.path.join(agents_root, name, "repo")
        if name.startswith(".") or not os.path.isdir(os.path.join(repo, ".git")):
            continue
        sha = head_sha(repo)
        ls = git_run(repo, ["ls-tree", "-r", "--name-only", "-z", sha]) if sha else None
        files = [f for f in (ls.stdout.split(b"\x00") if ls and ls.returncode == 0 else []) if f and f.endswith(b".md")]
        out.append({"agent_id": name, "repo": repo, "head": sha[:8] if sha else None, "files": len(files)})
    return out


def safe_rel_path(repo: str, raw_path: str | None) -> tuple[str, str]:
    if not raw_path or not isinstance(raw_path, str):
        raise MemoryError("file_path must be a non-empty string")
    raw = raw_path.strip()
    if "\x00" in raw:
        raise MemoryError("file_path must not contain NUL bytes")
    norm = raw.replace("\\", "/")
    norm = norm[len("$MEMORY_DIR/"):] if norm.startswith("$MEMORY_DIR/") else norm
    repo_real = os.path.realpath(repo)
    if os.path.isabs(raw) or re.match(r"^[A-Za-z]:[/\\]", raw):
        target_real = os.path.realpath(raw)
        if not (target_real == repo_real or target_real.startswith(repo_real + os.sep)):
            raise MemoryError(f"Path escapes memory repository: {raw_path}")
        rel = os.path.relpath(target_real, repo_real).replace("\\", "/")
    else:
        rel = norm.lstrip("/")
    parts = [p for p in rel.split("/") if p]
    if not parts or any(p in (".", "..") or p.lower() == ".git" for p in parts) or rel.startswith("/") or re.match(r"^[A-Za-z]:/", rel):
        raise MemoryError(f"Invalid memory path: {raw_path}")
    cur = repo_real
    for p in parts:
        cur = os.path.join(cur, p)
        if os.path.islink(cur):
            raise MemoryError(f"Symlinks are not permitted inside memory repo: {'/'.join(parts)}")
    return "/".join(parts), os.path.join(repo_real, *parts)


def check_no_secrets(*texts: str | None) -> None:
    for t in (x for x in texts if x):
        for kind, pat in SECRET_PATTERNS:
            if pat.search(t):
                raise MemoryError(f"Refusing to write secret-like content ({kind}) into plaintext OmO git memory.")


class RepoWriteLock:
    """Cooperates with OmO's `runtime/locks/memory-write.lock`."""

    def __init__(self, locks_dir: str, purpose: str = "agy-memory-write", timeout_s: float = 3.0) -> None:
        self.locks_dir, self.lock_path = locks_dir, os.path.join(locks_dir, "memory-write.lock")
        self.purpose, self.timeout_s, self.nonce, self.acquired = purpose, timeout_s, uuid.uuid4().hex, False

    def __enter__(self) -> RepoWriteLock:
        os.makedirs(self.locks_dir, mode=0o700, exist_ok=True)
        deadline, host = time.monotonic() + self.timeout_s, (os.uname().nodename if hasattr(os, "uname") else os.environ.get("COMPUTERNAME", "unknown"))
        payload = json.dumps({"pid": os.getpid(), "process_start": "agy-python", "hostname": host, "nonce": self.nonce, "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "purpose": self.purpose}).encode("utf-8")
        while True:
            try:
                fd = os.open(self.lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    os.write(fd, payload)
                finally:
                    os.close(fd)
                self.acquired = True
                return self
            except FileExistsError:
                reclaimed = False
                try:
                    st, info = os.stat(self.lock_path), json.load(open(self.lock_path, "r", encoding="utf-8", errors="replace"))
                    if (info.get("hostname") == host and not _pid_alive(info.get("pid"))) or (time.time() - st.st_mtime > 120):
                        os.remove(self.lock_path)
                        reclaimed = True
                except FileNotFoundError:
                    reclaimed = True
                except (OSError, json.JSONDecodeError) as exc:
                    sys.stderr.write(f"memory lock probe deferred: {exc}\n")
                if not reclaimed and time.monotonic() >= deadline:
                    raise MemoryError(f"Memory write lock busy ({self.lock_path}); another writer is active.")
                if not reclaimed:
                    time.sleep(0.05)

    def __exit__(self, exc_type, exc, tb) -> None:
        if not self.acquired:
            return
        try:
            with open(self.lock_path, "r", encoding="utf-8", errors="replace") as f:
                if json.load(f).get("nonce") == self.nonce:
                    os.remove(self.lock_path)
        except (OSError, json.JSONDecodeError) as exc:
            sys.stderr.write(f"memory lock release warning: {exc}\n")
