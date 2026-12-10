#!/usr/bin/env python3
"""Memfs backup/restore/reset/diff/sync/adopt and transcript distillation for OmO memory."""
from __future__ import annotations

import datetime
import glob
import json
import os
import re
import shutil
import tarfile
import uuid
from typing import Dict, Final, List, Optional

import omo_memory_core as core
import omo_memory_doctor as doc

BACKUP_RE: Final[re.Pattern[str]] = re.compile(r"^backup-\d{8}-\d{6}(?:-[0-9a-f]{4,8})?\.tar\.gz$")
URL_CRED_RE: Final[re.Pattern[str]] = re.compile(r"^([a-z][a-z0-9+.-]*://)([^/@\s]+@)", re.IGNORECASE)


def ensure_repo(identity: Dict[str, object]) -> str:  # noqa: OBJECT_OK
    """Ensure the identity's git memory repository exists or raise `MemoryError`."""
    if not identity.get("exists"):
        raise core.MemoryError(f"No memory repository for {identity['agent_id']} at {identity['repo']}; run /memfs init first.")
    return str(identity["repo"])


def redact_url(url: str) -> str:
    """Redact embedded credentials in a git remote URL."""
    return URL_CRED_RE.sub(r"\1***@", url.strip())


def adopt_external_edits(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Stage and commit external working-tree edits in `$MEMORY_DIR` with secret scanning."""
    repo = ensure_repo(identity)
    with core.RepoWriteLock(identity["locks"], "agy-memory-adopt"):
        st = core._git(repo, ["status", "--porcelain", "-uall"]).stdout.decode("utf-8", errors="replace").splitlines()
        paths = [ln[3:].strip().split(" -> ")[-1] for ln in st if ln.strip()]
        if not paths:
            return {"ok": True, "status": "clean", "agent_id": identity["agent_id"]}
        for rel in paths:
            full = os.path.join(repo, rel)
            if os.path.isfile(full):
                try:
                    core.check_no_secrets(open(full, "r", encoding="utf-8", errors="replace").read())
                except OSError:
                    continue
        r_add = core._git(repo, ["add", "-A"])
        if r_add.returncode != 0:
            raise core.MemoryError(f"git add failed: {r_add.stderr.decode('utf-8', errors='replace')}")
        r_cm = core._git(repo, ["-c", "user.name=Human", "-c", "user.email=human@omo.local", "commit", "-m", "memory: adopt external edits"])
        if r_cm.returncode != 0:
            raise core.MemoryError(f"git commit failed: {r_cm.stderr.decode('utf-8', errors='replace')}")
        sha = (core.head_sha(repo) or "")[:8]
    return {"ok": True, "status": "adopted", "agent_id": identity["agent_id"], "sha": sha, "paths": paths}


def memfs_diff(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Return uncommitted git diff and short status for `$MEMORY_DIR`."""
    repo = ensure_repo(identity)
    return {
        "ok": True,
        "agent_id": identity["agent_id"],
        "diff": core._git(repo, ["diff"]).stdout.decode("utf-8", errors="replace"),
        "status": core._git(repo, ["status", "--short", "-uall"]).stdout.decode("utf-8", errors="replace"),
    }


def _backups_dir(identity: Dict[str, object]) -> str:  # noqa: OBJECT_OK
    return os.path.join(str(identity["root"]), "backups")


def memfs_list_backups(identity: Dict[str, object]) -> List[str]:  # noqa: OBJECT_OK
    """Return sorted archive filenames in `<agent_root>/backups/`."""
    bdir = _backups_dir(identity)
    if not os.path.isdir(bdir):
        return []
    return sorted(fn for fn in os.listdir(bdir) if BACKUP_RE.match(fn) and os.path.isfile(os.path.join(bdir, fn)))


def memfs_backup(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Create a `.tar.gz` backup archive of `$MEMORY_DIR` atomically."""
    repo = ensure_repo(identity)
    bdir = _backups_dir(identity)
    os.makedirs(bdir, mode=0o700, exist_ok=True)
    name = f"backup-{datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}.tar.gz"
    dst = os.path.join(bdir, name)
    tmp = f"{dst}.{os.getpid()}.tmp"
    try:
        with tarfile.open(tmp, "w:gz") as tf:
            tf.add(repo, arcname="repo")
        os.replace(tmp, dst)
    except (OSError, tarfile.TarError) as exc:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise core.MemoryError(f"Backup failed: {exc}") from exc
    return {"ok": True, "agent_id": identity["agent_id"], "backup_name": name, "path": dst}


def memfs_restore(identity: Dict[str, object], backup_name: str = "") -> Dict[str, object]:  # noqa: OBJECT_OK
    """Restore `$MEMORY_DIR` from a named backup after creating a safety backup."""
    avail = memfs_list_backups(identity)
    if not backup_name.strip():
        return {"ok": True, "action": "list", "available": avail}
    bname = backup_name.strip()
    if bname not in avail:
        raise core.MemoryError(f"Unknown backup {bname!r}; available: {', '.join(avail) or 'none'}")
    src_arc = os.path.join(_backups_dir(identity), bname)
    safety = memfs_backup(identity)["backup_name"] if identity.get("exists") else None
    stage = os.path.join(str(identity["root"]), f".restore-{uuid.uuid4().hex[:6]}")
    os.makedirs(stage, mode=0o700, exist_ok=True)
    stage_real = os.path.realpath(stage)
    try:
        with tarfile.open(src_arc, "r:gz") as tf:
            members = tf.getmembers()
            for m in members:
                if m.issym() or m.islnk():
                    raise core.MemoryError(f"Refusing symlink in backup archive: {m.name}")
                dest = os.path.realpath(os.path.join(stage_real, m.name))
                if not (dest == stage_real or dest.startswith(stage_real + os.sep)):
                    raise core.MemoryError(f"Archive path escapes target: {m.name}")
            tf.extractall(stage_real, members=members)
        extracted_repo = os.path.join(stage_real, "repo")
        if not os.path.isdir(extracted_repo):
            raise core.MemoryError("Backup archive does not contain repo/ directory.")
        repo = str(identity["repo"])
        if os.path.exists(repo):
            shutil.rmtree(repo)
        os.replace(extracted_repo, repo)
    finally:
        if os.path.exists(stage):
            shutil.rmtree(stage, ignore_errors=True)
    return {"ok": True, "restored": bname, "safety_backup": safety, "head": (core.head_sha(str(identity["repo"])) or "")[:8]}


def memfs_reset(identity: Dict[str, object], force: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Backup `$MEMORY_DIR`, delete history, and reinitialize a fresh repository."""
    repo = ensure_repo(identity)
    if not force:
        raise core.MemoryError("memfs reset requires --force (writes a backup first).")
    bkp = memfs_backup(identity)
    shutil.rmtree(repo)
    init_res = core.init_repo(identity)
    return {"ok": True, "backup": bkp["backup_name"], "head": init_res.get("head"), "repo": repo}


def memfs_repair(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run safe memory repairs (stale locks + skill frontmatter) and return doctor summary."""
    return doc.run_memory_doctor(identity, fix=True)


def memfs_sync(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Pull/rebase and push `$MEMORY_DIR` when `origin` remote is configured."""
    repo = ensure_repo(identity)
    cur = core._git(repo, ["remote", "get-url", "origin"])
    if cur.returncode != 0:
        return {"ok": False, "configured": False, "detail": "No origin remote configured; run /memory-repository set <url> first."}
    r_pull = core._git(repo, ["pull", "--rebase", "--autostash", "origin", "HEAD"], timeout=30)
    r_push = core._git(repo, ["push", "-u", "origin", "HEAD"], timeout=30)
    return {
        "ok": r_pull.returncode == 0 and r_push.returncode == 0,
        "configured": True,
        "redacted_url": redact_url(cur.stdout.decode("utf-8", errors="replace").strip()),
        "pulled": r_pull.returncode == 0,
        "pushed": r_push.returncode == 0,
        "detail": (r_pull.stderr + r_push.stderr).decode("utf-8", errors="replace").strip(),
    }


def _transcript_targets(transcript_path: Optional[str], recent_sessions: Optional[int], conversation_ids: Optional[List[str]]) -> List[str]:
    if transcript_path and os.path.isfile(transcript_path):
        return [transcript_path]
    pattern = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "brain", "*", ".system_generated", "logs", "transcript.jsonl")
    cands = sorted(glob.glob(pattern), key=lambda p: os.path.getmtime(p) if os.path.isfile(p) else 0.0, reverse=True)
    if conversation_ids:
        wanted = {str(c).strip() for c in conversation_ids if str(c).strip()}
        matched = [p for p in cands if os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(p)))) in wanted]
        if matched:
            return matched
    limit = max(1, min(10, int(recent_sessions))) if isinstance(recent_sessions, int) and recent_sessions > 0 else 1
    return cands[:limit]


def distill_agy_transcript(
    transcript_path: Optional[str] = None,
    max_entries: int = 80,
    recent_sessions: Optional[int] = None,
    conversation_ids: Optional[List[str]] = None,
) -> List[Dict[str, str]]:
    """Extract compact `{kind, content, ts, sessionId}` turns from one or more Antigravity transcripts."""
    entries: List[Dict[str, str]] = []
    for target in _transcript_targets(transcript_path, recent_sessions, conversation_ids):
        if not os.path.isfile(target):
            continue
        sid = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(target))))
        try:
            with open(target, encoding="utf-8", errors="replace") as f:
                for raw in f:
                    raw_s = raw.strip()
                    if not raw_s.startswith("{"):
                        continue
                    try:
                        obj = json.loads(raw_s)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(obj, dict):
                        continue
                    typ, src = str(obj.get("type") or ""), str(obj.get("source") or "")
                    content = str(obj.get("content") or obj.get("text") or "").strip()
                    if not content:
                        continue
                    kind = "user" if (typ == "USER_INPUT" or src == "USER") else ("assistant" if (typ == "PLANNER_RESPONSE" or src == "MODEL") else "")
                    if kind:
                        entries.append({"kind": kind, "content": content[:4000], "ts": str(obj.get("timestamp") or ""), "sessionId": sid})
        except OSError:
            continue
    return entries[-int(max_entries):]
