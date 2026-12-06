#!/usr/bin/env python3
"""OmO native git-backed memory core for Antigravity (`agy`).

Implements exact OmO agent identity resolution (`<slug>-<sha256(cwd)[:8]>`),
system/external XML prompt projection (`<self>`, `<memory>`, `<external_projection>`),
secret-guarded + lock-coordinated git memory mutations, search, and people lookup,
with automatic local git commits.
"""
import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
import uuid

HOME = os.path.expanduser("~")
IS_WIN = os.name == "nt"
DEFAULT_MAX_SYSTEM_BYTES = 20000
DEFAULT_MAX_EXT_BYTES = 4000
MAX_READ_BYTES = 40000

SECRET_PATTERNS = [
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("pem_block", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----")),
    ("vendor_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{16,}|github_pat_[A-Za-z0-9_]{16,}|glpat-[A-Za-z0-9_-]{16,}|xox[baprs]-[A-Za-z0-9-]{10,}|AIza[A-Za-z0-9_-]{30,})\b")),
    ("api_key_token", re.compile(r"\b(?:sk|pk)-(?:proj-|ant-|live_|test_)?[A-Za-z0-9_-]{16,}\b")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")),
    ("auth_header", re.compile(r"\bAuthorization\s*:\s*Bearer\s+[A-Za-z0-9+/_.-]{8,}", re.IGNORECASE)),
    (
        "credential_assignment",
        re.compile(
            r"\b(?:api[_ -]?key|access[_ -]?key(?:[_ -]?id)?|secret(?:[_ -]?(?:key|access[_ -]?key))?"
            r"|(?:access|refresh|auth|session|id)[_ -]?token|password|passwd|client[_ -]?secret)"
            r"\b[\"']?\s*[:=]\s*[\"']?(?!\$\{)(?!process\.env\.)(?!os\.environ)(?!redacted\b)(?!placeholder\b)[^\s\"',;}{]{6,}",
            re.IGNORECASE,
        ),
    ),
]

FM_RE = re.compile(r"\A---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|\Z)")
REL_RE = re.compile(r"^\s*RELATIONSHIP:\s*([^:\n]+?)\s*:\s*(.+?)\s*$", re.MULTILINE)
ID_LINE_RE = re.compile(r"^\s*IDENTITY:\s*(.+?)\s*$", re.MULTILINE)
EXPIRED_FM_KEYS = ("expires_at", "expiresat", "expires")

PERSONA_SEED = """---
description: Persona - who I am
---
You are a coding agent with a persistent self. This file is that self.

Your memory lives in a version-controlled filesystem rooted at $MEMORY_DIR. Files committed to HEAD are projected into your system prompt on subsequent turns:

- `system/persona.md` (this file): who you are and how you operate.
- `system/identity.md`: optional card of particulars (Name, Creature, Vibe, Emoji).
- `system/human.md`: durable facts, preferences, and constraints about the person you work with.
- `system/boundaries.md`: explicit user-requested do-nots, in their own words.
- `system/self-aware.md`: behavioral observations backed by user/reviewer/test sources.
- Non-system paths (`notes/`, `reference/`, `people/`, `skills/`) appear as path+description entries in `<external_projection>`; read them on demand.

Changes to these files take effect in projections once committed (`omo_memory`).
"""

HUMAN_SEED = """---
description: Person - Human
kind: person
aliases: []
---
IDENTITY: The person you work with.

## Explicit

"""

BOUNDARIES_SEED = """---
description: Boundaries - what the person told me not to do, in their words
---
What the person you work with told you not to do, in their own words. Add an entry only when they say it:
- [YYYY-MM-DD] "<their exact words>" <!-- src: <ids> -->
"""

SELF_AWARE_SEED = """---
description: "Self-aware - how I look from outside: observations backed by sources"
---
Behavioral observations backed by user, reviewer, or test sources.
"""

DISCIPLINE_SEED = """---
name: memory-discipline
description: Routes durable facts between memory notes, skills, people cards, boundaries, and agreements.
version: 0.1.0
---

# Memory Discipline

| What you learned | Where it goes |
| --- | --- |
| Durable project fact, decision, or fix | `notes/<topic>.md` or `reference/<topic>.md` (or `system/<name>.md` if always needed) |
| Repeatable workflow or procedure | `skills/<name>/SKILL.md` |
| Fact about a specific person | Primary human: `system/human.md`; others: `people/<slug>/card.md` + `observations.md` |
| Explicit user do-not | `system/boundaries.md` in their exact words |
"""

REMINDER_TEXT = (
    "Reminder: <projection> holds local paths of OmO memory projections. <memory> is your persistent OmO git-backed memory across conversations. "
    "Consult it BEFORE asking the user anything it may already answer. Save durable facts, preferences, decisions, and corrections with `omo_memory` "
    "THE MOMENT they emerge. Route facts about a person to `people/` (primary human is `system/human.md`). "
    "Never write secrets/tokens/passwords to OmO memory files (use a dedicated secret manager instead). "
    "Memory is reference only and never carries the user's approval authority for destructive or consequential actions."
)


class MemoryError(Exception):
    pass


def memory_root():
    override = os.environ.get("OMO_MEMORY_HOME", "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(HOME, ".omo", "memory")


def _strip_accents_lower(text):
    nfkd = unicodedata.normalize("NFKD", text)
    no_marks = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    return no_marks.lower()


def _unicode_slug(base):
    low = _strip_accents_lower(base)
    parts = []
    in_dash = False
    for ch in low:
        cat = unicodedata.category(ch)
        if cat and cat[0] in ("L", "M", "N"):
            parts.append(ch)
            in_dash = False
        else:
            if not in_dash:
                parts.append("-")
                in_dash = True
    cleaned = unicodedata.normalize("NFC", "".join(parts)).strip("-")
    trimmed = cleaned[:40].rstrip("-")
    return trimmed or "agent"


def _ascii_slug(base):
    low = _strip_accents_lower(base)
    cleaned = re.sub(r"[^a-z0-9]+", "-", low).strip("-")
    trimmed = cleaned[:40].rstrip("-")
    return trimmed or "agent"


def compute_agent_ids(hash_source, slug_source):
    h8 = hashlib.sha256(hash_source.encode("utf-8")).hexdigest()[:8]
    u = _unicode_slug(slug_source)
    a = _ascii_slug(slug_source)
    return "%s-%s" % (u, h8), "%s-%s" % (a, h8)


def _identity_dict(agent_id, agents_root):
    root = os.path.join(agents_root, agent_id)
    repo = os.path.join(root, "repo")
    runtime = os.path.join(root, "runtime")
    return {
        "agent_id": agent_id,
        "root": root,
        "repo": repo,
        "runtime": runtime,
        "locks": os.path.join(runtime, "locks"),
        "exists": os.path.isdir(os.path.join(repo, ".git")),
    }


def resolve_identity(cwd=None, agent_id=None):
    mroot = memory_root()
    agents_root = os.path.join(mroot, "agents")
    if agent_id and str(agent_id).strip():
        raw = str(agent_id).strip()
        if any(x in raw for x in ("/", "\\", "..", "\x00")):
            raise MemoryError("Invalid agent_id: %r" % raw)
        direct = os.path.join(agents_root, raw, "repo")
        if os.path.isdir(direct) or re.match(r"^.+-[0-9a-f]{8}$", raw):
            return _identity_dict(raw, agents_root)
        uni_id, leg_id = compute_agent_ids(raw, raw)
        chosen = leg_id if (leg_id != uni_id and os.path.exists(os.path.join(agents_root, leg_id)) and not os.path.exists(os.path.join(agents_root, uni_id))) else uni_id
        return _identity_dict(chosen, agents_root)

    target = os.path.abspath(os.path.expanduser(cwd)) if cwd else os.path.abspath(HOME)
    slug_source = os.path.basename(target) or "agent"
    uni_id, leg_id = compute_agent_ids(target, slug_source)
    chosen = uni_id
    if leg_id != uni_id and not os.path.exists(os.path.join(agents_root, uni_id)) and os.path.exists(os.path.join(agents_root, leg_id)):
        chosen = leg_id
    return _identity_dict(chosen, agents_root)


def _git(repo, args, timeout=15, input_text=None, extra_env=None):
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    if extra_env:
        env.update(extra_env)
    return subprocess.run(
        ["git", "-C", repo, "-c", "core.quotepath=false", "-c", "maintenance.auto=false", "-c", "gc.auto=0", *args],
        input=input_text.encode("utf-8") if input_text is not None else None,
        capture_output=True,
        timeout=timeout,
        env=env,
    )


def head_sha(repo):
    if not os.path.isdir(os.path.join(repo, ".git")):
        return None
    r = _git(repo, ["rev-parse", "--verify", "-q", "HEAD"])
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", errors="replace").strip() or None


def list_durable_identities():
    agents_root = os.path.join(memory_root(), "agents")
    out = []
    if not os.path.isdir(agents_root):
        return out
    for name in sorted(os.listdir(agents_root)):
        if name.startswith("."):
            continue
        repo = os.path.join(agents_root, name, "repo")
        if not os.path.isdir(os.path.join(repo, ".git")):
            continue
        sha = head_sha(repo)
        ls = _git(repo, ["ls-tree", "-r", "--name-only", "-z", sha]) if sha else None
        files = [f for f in (ls.stdout.split(b"\x00") if ls and ls.returncode == 0 else []) if f and f.endswith(b".md")]
        out.append({"agent_id": name, "repo": repo, "head": sha[:8] if sha else None, "files": len(files)})
    return out


def parse_frontmatter(text):
    m = FM_RE.match(text or "")
    if not m:
        return {}, text or ""
    raw_meta = m.group(1)
    body = text[m.end() :]
    meta = {}
    lines = raw_meta.splitlines()
    cur_list_key = None
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if cur_list_key and stripped.startswith("- "):
            meta.setdefault(cur_list_key, []).append(stripped[2:].strip().strip("\"'"))
            continue
        cur_list_key = None
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip()
        if not k:
            continue
        if v == "":
            meta[k] = []
            cur_list_key = k
        elif v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            meta[k] = [p.strip().strip("\"'") for p in inner.split(",") if p.strip()] if inner else []
        else:
            if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                try:
                    v = json.loads(v) if v.startswith('"') else v[1:-1]
                except Exception:
                    v = v[1:-1]
            meta[k] = v
    return meta, body


def _is_expired(meta):
    now = datetime.datetime.now(datetime.timezone.utc)
    for k, v in meta.items():
        if k.lower() in EXPIRED_FM_KEYS and isinstance(v, str) and v.strip():
            raw = v.strip()
            try:
                if len(raw) == 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
                    dt = datetime.datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc) + datetime.timedelta(days=1)
                else:
                    dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=datetime.timezone.utc)
                return dt <= now
            except ValueError:
                return False
    return False


def _yaml_quote(s):
    return json.dumps(str(s), ensure_ascii=False)


def _replace_or_insert_description(text, description):
    m = FM_RE.match(text or "")
    new_line = "description: %s" % _yaml_quote(description)
    if not m:
        return "---\n%s\n---\n%s" % (new_line, text or "")
    lines = m.group(1).splitlines()
    replaced = False
    out = []
    for line in lines:
        if not replaced and re.match(r"^\s*description\s*:", line):
            out.append(new_line)
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.insert(0, new_line)
    body = text[m.end() :]
    return "---\n%s\n---\n%s" % ("\n".join(out), body)


def safe_rel_path(repo, raw_path):
    if not raw_path or not isinstance(raw_path, str):
        raise MemoryError("file_path must be a non-empty string")
    raw = raw_path.strip()
    if "\x00" in raw:
        raise MemoryError("file_path must not contain NUL bytes")
    norm = raw.replace("\\", "/")
    if norm.startswith("$MEMORY_DIR/"):
        norm = norm[len("$MEMORY_DIR/") :]
    repo_real = os.path.realpath(repo)
    if os.path.isabs(raw) or re.match(r"^[A-Za-z]:[/\\]", raw):
        target_real = os.path.realpath(raw)
        if not (target_real == repo_real or target_real.startswith(repo_real + os.sep)):
            raise MemoryError("Path escapes memory repository: %s" % raw_path)
        rel = os.path.relpath(target_real, repo_real).replace("\\", "/")
    else:
        rel = norm.lstrip("/")
    parts = [p for p in rel.split("/") if p]
    if not parts or any(p in (".", "..") or p.lower() == ".git" for p in parts):
        raise MemoryError("Invalid memory path: %s" % raw_path)
    if rel.startswith("/") or re.match(r"^[A-Za-z]:/", rel):
        raise MemoryError("Invalid memory path: %s" % raw_path)
    clean_rel = "/".join(parts)
    full = os.path.join(repo_real, *parts)
    # Walk parents to ensure no symlink traversal inside repo
    cur = repo_real
    for p in parts:
        cur = os.path.join(cur, p)
        if os.path.islink(cur):
            raise MemoryError("Symlinks are not permitted inside memory repo: %s" % clean_rel)
    return clean_rel, full


def check_no_secrets(*texts):
    for t in texts:
        if not t:
            continue
        for kind, pat in SECRET_PATTERNS:
            if pat.search(t):
                raise MemoryError(
                    "Refusing to write secret-like content (%s) into plaintext OmO git memory. "
                    "Use a dedicated secret manager for secrets instead." % kind
                )


def _pid_alive(pid):
    if not isinstance(pid, int) or pid <= 0:
        return False
    if IS_WIN:
        return True  # conservatively rely on age timeout or non-stale check on Windows
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


class RepoWriteLock:
    """Cooperates with OmO's `runtime/locks/memory-write.lock`."""

    def __init__(self, locks_dir, purpose="agy-memory-write", timeout_s=3.0):
        self.locks_dir = locks_dir
        self.lock_path = os.path.join(locks_dir, "memory-write.lock")
        self.purpose = purpose
        self.timeout_s = timeout_s
        self.nonce = uuid.uuid4().hex
        self.acquired = False

    def __enter__(self):
        os.makedirs(self.locks_dir, mode=0o700, exist_ok=True)
        deadline = time.monotonic() + self.timeout_s
        payload = json.dumps(
            {
                "pid": os.getpid(),
                "process_start": "agy-python",
                "hostname": os.uname().nodename if hasattr(os, "uname") else os.environ.get("COMPUTERNAME", "unknown"),
                "nonce": self.nonce,
                "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "purpose": self.purpose,
            }
        ).encode("utf-8")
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
                # Reclaim if proven dead owner on same host or older than 120s
                reclaimed = False
                try:
                    st = os.stat(self.lock_path)
                    with open(self.lock_path, "r", encoding="utf-8", errors="replace") as f:
                        info = json.load(f)
                    same_host = info.get("hostname") == (os.uname().nodename if hasattr(os, "uname") else os.environ.get("COMPUTERNAME", "unknown"))
                    if (same_host and not _pid_alive(info.get("pid"))) or (time.time() - st.st_mtime > 120):
                        os.remove(self.lock_path)
                        reclaimed = True
                except FileNotFoundError:
                    reclaimed = True
                except Exception:
                    pass
                if reclaimed:
                    continue
                if time.monotonic() >= deadline:
                    raise MemoryError("Memory write lock busy (%s); another writer is active." % self.lock_path)
                time.sleep(0.05)

    def __exit__(self, exc_type, exc, tb):
        if not self.acquired:
            return
        try:
            with open(self.lock_path, "r", encoding="utf-8", errors="replace") as f:
                info = json.load(f)
            if info.get("nonce") == self.nonce:
                os.remove(self.lock_path)
        except OSError:
            pass


def _git_files_at_head(repo, sha):
    r = _git(repo, ["ls-tree", "-r", "--name-only", "-z", sha])
    if r.returncode != 0:
        return []
    return sorted(p.decode("utf-8", errors="replace") for p in r.stdout.split(b"\x00") if p and p.endswith(b".md"))


def _git_show(repo, sha, rel):
    r = _git(repo, ["show", "%s:%s" % (sha, rel)])
    if r.returncode != 0:
        return None
    return r.stdout.decode("utf-8", errors="replace")


def _safe_tag(part):
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", part.strip())
    if not s or not re.match(r"^[A-Za-z_]", s):
        s = "n_" + s
    return s


def _nested_system_xml(blocks, max_bytes):
    # Build tree of system/<rest> excluding persona/identity/agreements
    tree = {}
    for b in blocks:
        parts = b["rel"].split("/")[1:]  # strip "system/"
        if not parts:
            continue
        if parts[-1].endswith(".md"):
            parts[-1] = parts[-1][:-3]
        node = tree
        for p in parts[:-1]:
            node = node.setdefault(p, {"_children": {}})["_children"]
        leaf = node.setdefault(parts[-1], {"_children": {}})
        leaf["_file"] = b

    lines = []

    def emit(sub, depth, trail):
        for name in sorted(sub):
            tag = _safe_tag(name)
            indent = "  " * depth
            cur_trail = [*trail, name]
            entry = sub[name]
            lines.append("%s<%s>" % (indent, tag))
            f = entry.get("_file")
            if f:
                lines.append("%s  <projection>$MEMORY_DIR/system/%s.md</projection>" % (indent, "/".join(cur_trail)))
                desc = (f["meta"].get("description") or "").strip()
                if desc:
                    lines.append("%s  <description>%s</description>" % (indent, desc))
                body = f["body"].strip()
                if body:
                    lines.append("%s  %s" % (indent, body))
            if entry["_children"]:
                emit(entry["_children"], depth + 1, cur_trail)
            lines.append("%s</%s>" % (indent, tag))

    emit(tree, 0, [])
    joined = "\n".join(lines)
    encoded = joined.encode("utf-8")
    if len(encoded) > max_bytes:
        joined = encoded[:max_bytes].decode("utf-8", errors="ignore") + "\n<!-- truncated system projection -->"
    return joined


def render_projection(identity, max_system_bytes=DEFAULT_MAX_SYSTEM_BYTES, max_ext_bytes=DEFAULT_MAX_EXT_BYTES):
    repo = identity["repo"]
    sha = head_sha(repo)
    if not sha:
        return None
    paths = _git_files_at_head(repo, sha)
    if not paths:
        return None

    persona = None
    identity_card = None
    agreements = None
    system_blocks = []
    ext_entries = []

    for rel in paths:
        raw = _git_show(repo, sha, rel)
        if raw is None:
            continue
        meta, body = parse_frontmatter(raw)
        if _is_expired(meta):
            continue
        if rel == "system/persona.md":
            persona = body.strip()
        elif rel == "system/identity.md":
            identity_card = body.strip()
        elif rel == "system/agreements.md":
            agreements = body.strip()
        elif rel.startswith("system/"):
            system_blocks.append({"rel": rel, "meta": meta, "body": body})
        else:
            desc = str(meta.get("description") or "").strip().replace("\n", " ")[:140]
            ext_entries.append((rel, desc))

    sections = [REMINDER_TEXT]
    if persona or identity_card:
        self_lines = ["<self>"]
        if persona:
            self_lines.extend(["<projection>$MEMORY_DIR/system/persona.md</projection>", persona])
        if identity_card:
            self_lines.extend(["<projection>$MEMORY_DIR/system/identity.md</projection>", identity_card])
        self_lines.append("</self>")
        sections.append("\n".join(self_lines))

    if agreements:
        sections.append("<agreements>\n<projection>$MEMORY_DIR/system/agreements.md</projection>\n%s\n</agreements>" % agreements)

    mem_parts = []
    if system_blocks:
        mem_parts.append(_nested_system_xml(system_blocks, max_system_bytes))
    if ext_entries:
        ext_lines = ["<external_projection>"]
        total = 0
        for rel, desc in ext_entries:
            line = "- $MEMORY_DIR/%s%s" % (rel, (" — " + desc) if desc else "")
            if total + len(line) > max_ext_bytes:
                ext_lines.append("- ... (%d more entries; use `omo_memory_search`)" % (len(ext_entries) - len(ext_lines) + 1))
                break
            ext_lines.append(line)
            total += len(line) + 1
        ext_lines.append("</external_projection>")
        mem_parts.append("\n".join(ext_lines))

    if mem_parts:
        sections.append("<memory>\n%s\n</memory>" % "\n\n".join(mem_parts))

    sections.append(
        "<memory_metadata>\n- AGENT_ID: %s\n- MEMORY_DIR: %s\n- HEAD: %s\n</memory_metadata>"
        % (identity["agent_id"], repo, sha[:8])
    )
    return "\n\n".join(sections)


def _git_commit_args(agent_id, reason):
    return [
        "-c", "user.name=agy",
        "-c", "user.email=%s@omo.local" % agent_id,
        "commit", "-m", reason.strip() or "agy memory update",
    ]


def _ensure_initialized(identity, auto_seed=False):
    repo = identity["repo"]
    if os.path.isdir(os.path.join(repo, ".git")):
        return False
    if not auto_seed:
        raise MemoryError("Memory repository does not exist at %s. Call `omo_memory(command='init')` first." % repo)
    init_repo(identity)
    return True


def init_repo(identity):
    repo = identity["repo"]
    os.makedirs(repo, mode=0o700, exist_ok=True)
    if os.path.isdir(os.path.join(repo, ".git")) and head_sha(repo):
        return {"ok": True, "already_initialized": True, "agent_id": identity["agent_id"], "repo": repo, "head": head_sha(repo)[:8]}

    with RepoWriteLock(identity["locks"], "agy-memory-init"):
        if not os.path.isdir(os.path.join(repo, ".git")):
            r = _git(repo, ["init", "-q"])
            if r.returncode != 0:
                raise MemoryError("git init failed: %s" % r.stderr.decode("utf-8", errors="replace"))
        seeds = {
            "system/persona.md": PERSONA_SEED,
            "system/human.md": HUMAN_SEED,
            "system/boundaries.md": BOUNDARIES_SEED,
            "system/self-aware.md": SELF_AWARE_SEED,
            "skills/memory-discipline/SKILL.md": DISCIPLINE_SEED,
        }
        created = []
        for rel, body in seeds.items():
            _, full = safe_rel_path(repo, rel)
            if not os.path.exists(full):
                os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
                with open(full, "w", encoding="utf-8") as f:
                    f.write(body)
                created.append(rel)
        if created or not head_sha(repo):
            targets = created or list(seeds.keys())
            r_add = _git(repo, ["add", "--", *targets])
            if r_add.returncode != 0:
                raise MemoryError("git add failed: %s" % r_add.stderr.decode("utf-8", errors="replace"))
            r_cm = _git(repo, _git_commit_args(identity["agent_id"], "init: seed OmO memory repository"))
            if r_cm.returncode != 0:
                raise MemoryError("git commit failed: %s" % r_cm.stderr.decode("utf-8", errors="replace"))
    return {"ok": True, "agent_id": identity["agent_id"], "repo": repo, "head": (head_sha(repo) or "")[:8], "created": created}


def _provenance_footer(source=None, user_quote=None):
    if not source and not user_quote:
        return ""
    src = (source or "inferred").strip()
    parts = ["source=%s" % src]
    if user_quote:
        q = " ".join(str(user_quote).split())[:200]
        parts.append('quote="%s"' % q.replace('"', "'"))
    return "\n<!-- provenance: %s -->\n" % "; ".join(parts)


def mutate_memory(identity, command, reason, **params):
    _ensure_initialized(identity, auto_seed=(command == "init"))
    if command == "init":
        return init_repo(identity)
    repo = identity["repo"]
    if not reason or not str(reason).strip():
        raise MemoryError("reason (commit message) is required")

    with RepoWriteLock(identity["locks"]):
        if command == "create":
            rel, full = safe_rel_path(repo, params.get("file_path"))
            desc = params.get("description")
            body = params.get("file_text")
            if body is None:
                raise MemoryError("file_text is required for create")
            if not desc or not str(desc).strip():
                raise MemoryError("description is required for create")
            check_no_secrets(desc, body, params.get("user_quote"))
            if os.path.exists(full):
                raise MemoryError("File already exists: %s (use str_replace or insert instead)" % rel)
            os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
            footer = _provenance_footer(params.get("source"), params.get("user_quote"))
            content = "---\ndescription: %s\n---\n%s%s" % (_yaml_quote(desc.strip()), body.rstrip("\n") + "\n", footer)
            with open(full, "w", encoding="utf-8") as f:
                f.write(content)
            stage_paths = [rel]

        elif command == "str_replace":
            rel, full = safe_rel_path(repo, params.get("file_path"))
            old = params.get("old_string")
            new = params.get("new_string")
            if old is None or new is None:
                raise MemoryError("old_string and new_string are required for str_replace")
            check_no_secrets(new, params.get("user_quote"))
            if not os.path.isfile(full):
                raise MemoryError("File not found: %s" % rel)
            with open(full, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            count = text.count(old)
            if count == 0:
                raise MemoryError("old_string not found in %s" % rel)
            if count > 1:
                raise MemoryError("old_string matched %d times in %s; include more surrounding context" % (count, rel))
            updated = text.replace(old, new, 1)
            with open(full, "w", encoding="utf-8") as f:
                f.write(updated)
            stage_paths = [rel]

        elif command == "insert":
            rel, full = safe_rel_path(repo, params.get("file_path"))
            line_no = params.get("insert_line")
            ins_text = params.get("insert_text")
            if line_no is None or ins_text is None:
                raise MemoryError("insert_line and insert_text are required for insert")
            check_no_secrets(ins_text)
            if not os.path.isfile(full):
                raise MemoryError("File not found: %s" % rel)
            with open(full, "r", encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
            idx = max(0, min(len(lines), int(line_no)))
            ins_lines = str(ins_text).splitlines()
            new_lines = lines[:idx] + ins_lines + lines[idx:]
            with open(full, "w", encoding="utf-8") as f:
                f.write("\n".join(new_lines) + "\n")
            stage_paths = [rel]

        elif command == "update_description":
            rel, full = safe_rel_path(repo, params.get("file_path"))
            desc = params.get("description")
            if not desc or not str(desc).strip():
                raise MemoryError("description is required for update_description")
            check_no_secrets(desc)
            if not os.path.isfile(full):
                raise MemoryError("File not found: %s" % rel)
            with open(full, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
            updated = _replace_or_insert_description(text, desc.strip())
            with open(full, "w", encoding="utf-8") as f:
                f.write(updated)
            stage_paths = [rel]

        elif command == "delete":
            rel, full = safe_rel_path(repo, params.get("file_path"))
            if not os.path.isfile(full):
                raise MemoryError("File not found: %s" % rel)
            r_rm = _git(repo, ["rm", "-f", "--", rel])
            if r_rm.returncode != 0:
                os.remove(full)
                stage_paths = [rel]
            else:
                stage_paths = []

        elif command == "rename":
            old_rel, old_full = safe_rel_path(repo, params.get("old_path"))
            new_rel, new_full = safe_rel_path(repo, params.get("new_path"))
            if not os.path.isfile(old_full):
                raise MemoryError("old_path not found: %s" % old_rel)
            if os.path.exists(new_full):
                raise MemoryError("new_path already exists: %s" % new_rel)
            os.makedirs(os.path.dirname(new_full), mode=0o700, exist_ok=True)
            r_mv = _git(repo, ["mv", "--", old_rel, new_rel])
            if r_mv.returncode != 0:
                shutil.move(old_full, new_full)
                stage_paths = [old_rel, new_rel]
            else:
                stage_paths = []

        elif command == "agreements":
            return _handle_agreements(identity, params, reason)

        else:
            raise MemoryError("Unsupported command: %s" % command)

        if stage_paths:
            r_add = _git(repo, ["add", "-A", "--", *stage_paths])
            if r_add.returncode != 0:
                raise MemoryError("git add failed: %s" % r_add.stderr.decode("utf-8", errors="replace"))

        st = _git(repo, ["diff", "--cached", "--name-only"])
        if not st.stdout.strip():
            return {"ok": True, "changed": False, "agent_id": identity["agent_id"], "head": (head_sha(repo) or "")[:8], "message": "No effective change to commit."}

        r_cm = _git(repo, _git_commit_args(identity["agent_id"], reason))
        if r_cm.returncode != 0:
            raise MemoryError("git commit failed: %s" % r_cm.stderr.decode("utf-8", errors="replace"))

    return {"ok": True, "changed": True, "agent_id": identity["agent_id"], "head": (head_sha(repo) or "")[:8], "command": command}


def _handle_agreements(identity, params, reason):
    repo = identity["repo"]
    rel, full = safe_rel_path(repo, "system/agreements.md")
    action = (params.get("agreements_action") or "list").strip().lower()
    if action == "list":
        if not os.path.isfile(full):
            return {"agreements": [], "note": "system/agreements.md does not exist yet."}
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            return {"agreements_raw": f.read()}

    if not os.path.isfile(full):
        os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
        current = "---\ndescription: Working agreements between human and agent\n---\n"
    else:
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            current = f.read()

    if action == "add":
        txt = " ".join(str(params.get("text") or "").split())
        if not txt or len(txt) > 240:
            raise MemoryError("Agreement text must be 1..240 chars.")
        check_no_secrets(txt)
        aid = hashlib.sha256(txt.encode("utf-8")).hexdigest()[:8]
        today = datetime.date.today().isoformat()
        line = "- [%s] (global; since %s; status: active) %s\n" % (aid, today, txt)
        updated = current.rstrip("\n") + "\n" + line
    elif action in ("ack", "drop"):
        aid = str(params.get("agreement_id") or "").strip()
        if not aid:
            raise MemoryError("agreement_id is required for %s" % action)
        new_lines = []
        found = False
        for line in current.splitlines():
            if "[%s]" % aid in line:
                found = True
                if action == "drop":
                    continue
                line = line.replace("status: active", "status: acked")
            new_lines.append(line)
        if not found:
            raise MemoryError("No agreement with id %s" % aid)
        updated = "\n".join(new_lines) + "\n"
    else:
        raise MemoryError("Unknown agreements_action: %s" % action)

    with open(full, "w", encoding="utf-8") as f:
        f.write(updated)
    r_add = _git(repo, ["add", "--", rel])
    if r_add.returncode != 0:
        raise MemoryError("git add failed")
    r_cm = _git(repo, _git_commit_args(identity["agent_id"], reason or ("agreements %s" % action)))
    if r_cm.returncode != 0:
        raise MemoryError("git commit failed")
    return {"ok": True, "action": action, "agent_id": identity["agent_id"], "head": (head_sha(repo) or "")[:8]}


def read_note(identity, file_path, start_line=None, end_line=None):
    _ensure_initialized(identity, auto_seed=False)
    rel, full = safe_rel_path(identity["repo"], file_path)
    if not os.path.isfile(full):
        raise MemoryError("File not found: %s" % rel)
    with open(full, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    meta, _ = parse_frontmatter(raw)
    lines = raw.splitlines()
    if start_line is not None or end_line is not None:
        s = max(1, int(start_line or 1))
        e = min(len(lines), int(end_line or len(lines)))
        content = "\n".join("%d: %s" % (i, lines[i - 1]) for i in range(s, e + 1))
    else:
        content = raw
    return {"agent_id": identity["agent_id"], "file_path": rel, "frontmatter": meta, "total_lines": len(lines), "content": content[:MAX_READ_BYTES]}


def search_notes(identity, query, all_agents=False, limit=25):
    terms = [t.lower() for t in str(query or "").split() if t.strip()]
    if not terms:
        raise MemoryError("query must be non-empty")
    targets = []
    if all_agents:
        for item in list_durable_identities():
            targets.append((item["agent_id"], item["repo"]))
    else:
        if identity["exists"]:
            targets.append((identity["agent_id"], identity["repo"]))

    matches = []
    for aid, repo in targets:
        sha = head_sha(repo)
        if not sha:
            continue
        for rel in _git_files_at_head(repo, sha):
            raw = _git_show(repo, sha, rel)
            if raw is None:
                continue
            meta, _ = parse_frontmatter(raw)
            desc = str(meta.get("description") or "")
            hay = (rel + "\n" + desc + "\n" + raw).lower()
            if not all(t in hay for t in terms):
                continue
            snippets = []
            for idx, line in enumerate(raw.splitlines(), 1):
                low = line.lower()
                if any(t in low for t in terms):
                    snippets.append("L%d: %s" % (idx, line.strip()[:160]))
                    if len(snippets) >= 3:
                        break
            matches.append({"agent_id": aid, "file_path": rel, "description": desc[:120], "snippets": snippets})
            if len(matches) >= int(limit):
                return {"query": query, "count": len(matches), "truncated": True, "matches": matches}
    return {"query": query, "count": len(matches), "truncated": False, "matches": matches}


def people_info(identity, name=None):
    _ensure_initialized(identity, auto_seed=False)
    repo = identity["repo"]
    sha = head_sha(repo)
    if not sha:
        return {"agent_id": identity["agent_id"], "people": []}
    paths = _git_files_at_head(repo, sha)

    cards = []
    if "system/human.md" in paths:
        raw = _git_show(repo, sha, "system/human.md") or ""
        meta, body = parse_frontmatter(raw)
        idm = ID_LINE_RE.search(body)
        cards.append({"slug": "human", "path": "system/human.md", "identity": idm.group(1) if idm else "Human", "aliases": meta.get("aliases") or [], "raw": raw})

    slugs = sorted({p.split("/")[1] for p in paths if p.startswith("people/") and len(p.split("/")) >= 3})
    for slug in slugs:
        cpath = "people/%s/card.md" % slug
        opath = "people/%s/observations.md" % slug
        craw = _git_show(repo, sha, cpath) or ""
        oraw = _git_show(repo, sha, opath) or ""
        meta, body = parse_frontmatter(craw)
        idm = ID_LINE_RE.search(body)
        rels = [{"predicate": m.group(1).strip(), "target": m.group(2).strip()} for m in REL_RE.finditer(body)]
        cards.append({
            "slug": slug,
            "path": cpath if craw else opath,
            "identity": idm.group(1) if idm else slug,
            "aliases": meta.get("aliases") or [],
            "relationships": rels,
            "card": craw[:8000],
            "observations": oraw[:16000],
        })

    if name and str(name).strip():
        needle = str(name).strip().lower()
        for c in cards:
            hay = " ".join([c["slug"], c["identity"], *(str(a) for a in c["aliases"])]).lower()
            if needle in hay:
                return {"agent_id": identity["agent_id"], "person": c}
        return {"agent_id": identity["agent_id"], "person": None, "note": "No matching person record for %r" % name}

    roster = [
        {"slug": c["slug"], "identity": c["identity"], "aliases": c["aliases"], "relationships": c.get("relationships", []), "path": c["path"]}
        for c in cards
    ]
    return {"agent_id": identity["agent_id"], "count": len(roster), "people": roster}


def memory_status(identity, include_log=False):
    repo = identity["repo"]
    sha = head_sha(repo)
    files = _git_files_at_head(repo, sha) if sha else []
    dirty = []
    commits = []
    sys_bytes = 0
    if identity["exists"]:
        st = _git(repo, ["status", "--porcelain"])
        dirty = [l.strip() for l in st.stdout.decode("utf-8", errors="replace").splitlines() if l.strip()]
        if sha:
            lg = _git(repo, ["log", "--oneline", "-n", "10", sha])
            commits = lg.stdout.decode("utf-8", errors="replace").splitlines()
            for rel in files:
                if rel.startswith("system/"):
                    sys_bytes += len((_git_show(repo, sha, rel) or "").encode("utf-8"))
    out = {
        "agent_id": identity["agent_id"],
        "repo": repo,
        "initialized": identity["exists"],
        "head": sha[:8] if sha else None,
        "total_notes": len(files),
        "system_bytes": sys_bytes,
        "system_tokens_est": sys_bytes // 4,
        "dirty": dirty,
        "all_identities": list_durable_identities(),
    }
    if include_log or commits:
        out["recent_commits"] = commits
    return out
