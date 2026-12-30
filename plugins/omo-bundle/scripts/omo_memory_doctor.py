#!/usr/bin/env python3
"""Deterministic OmO memory doctor, lock inspector/unlocker, and skill frontmatter repair."""
from __future__ import annotations

import datetime
import json
import os
import platform
import re
import time
from typing import Dict, Final, List, Optional, Tuple

import omo_memory_core as core
import omo_memory_ops as ops
import omo_memory_recall as recall
from omo_memory_win import pid_alive as _pid_alive

SYSTEM_TOKEN_WARN: Final[int] = 5000
RUNTIME_MB_WARN: Final[float] = 100.0
RECENT_LOCK_MS: Final[int] = 60_000
STALE_LOCK_MS: Final[int] = 120_000
FM_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^name\s*:", re.MULTILINE)
LEVEL_RANK: Final[Dict[str, int]] = {"ok": 0, "warn": 1, "fail": 2}


def _is_kernel_ledger_lock(path: str, identity: Optional[Dict[str, object]] = None) -> bool:  # noqa: OBJECT_OK
    if os.path.basename(path).lower() == "runtime-ledger.lock":
        return True
    if identity is not None:
        kpath = os.path.join(str(identity["locks"]), "runtime-ledger.lock")
        try:
            if os.path.exists(path) and os.path.exists(kpath) and os.path.samefile(path, kpath):
                return True
        except OSError:
            pass
    return False


def _lock_candidates(identity: Dict[str, object]) -> List[str]:  # noqa: OBJECT_OK
    rt = str(identity["runtime"])
    found: List[str] = []
    locks_dir = str(identity["locks"])
    if os.path.isdir(locks_dir):
        for fn in sorted(os.listdir(locks_dir)):
            fp = os.path.join(locks_dir, fn)
            if fn.lower().endswith(".lock") and not _is_kernel_ledger_lock(fp, identity):
                found.append(fp)
    active_lock = os.path.join(rt, "reflection", "active.lock")
    if os.path.isfile(active_lock):
        found.append(active_lock)
    return found


def _inspect_lock_file(path: str, now_ms: float) -> Dict[str, object]:  # noqa: OBJECT_OK
    if _is_kernel_ledger_lock(path):
        return {"path": path, "status": "kernel", "stale": False, "pid": None, "detail": "OS-managed kernel lock"}
    host = platform.node()
    try:
        raw = open(path, "r", encoding="utf-8", errors="replace").read()
        data = json.loads(raw) if raw.strip() else {}
    except (OSError, json.JSONDecodeError):
        return {"path": path, "status": "corrupt", "stale": True, "detail": "invalid JSON"}
    if not isinstance(data, dict):
        return {"path": path, "status": "corrupt", "stale": True, "detail": "non-object JSON"}
    pid = data.get("pid") if data.get("pid") is not None else data.get("launcherPid")
    lhost = str(data.get("hostname") or data.get("launcherHostname") or "")
    ts_raw = data.get("created_at") or data.get("reservedAt") or ""
    age_ms: Optional[float] = None
    if isinstance(ts_raw, str) and ts_raw.strip():
        try:
            dt = datetime.datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            age_ms = max(0.0, now_ms - dt.timestamp() * 1000.0)
        except ValueError:
            age_ms = None
    if age_ms is None:
        try:
            age_ms = max(0.0, now_ms - os.path.getmtime(path) * 1000.0)
        except OSError:
            age_ms = None
    if age_ms is not None and age_ms <= RECENT_LOCK_MS:
        return {"path": path, "status": "live", "stale": False, "pid": pid, "detail": "recent lock"}
    if lhost and lhost != host:
        stale = age_ms is not None and age_ms > STALE_LOCK_MS
        return {"path": path, "status": "foreign-stale" if stale else "foreign", "stale": stale, "hostname": lhost, "detail": f"owned by {lhost}"}
    alive = _pid_alive(pid)
    return {
        "path": path,
        "status": "live" if alive else "stale",
        "stale": not alive,
        "pid": pid,
        "detail": f"pid {pid} alive" if alive else f"dead pid {pid}",
    }


def unlock_lock(identity: Dict[str, object], lock_path: str = "", force: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """List or remove a stale (or forced) lock inside `identity['runtime']`."""
    rt_real = os.path.realpath(str(identity["runtime"]))
    now_ms = time.time() * 1000.0
    if not lock_path.strip():
        locks = [_inspect_lock_file(p, now_ms) for p in _lock_candidates(identity)]
        return {"ok": True, "action": "list", "locks": locks}
    raw = os.path.expanduser(lock_path.strip())
    cand = raw if os.path.isabs(raw) else os.path.join(rt_real, raw)
    target = os.path.realpath(cand)
    if not (target == rt_real or target.startswith(rt_real + os.sep)):
        raise core.MemoryError(f"Lock path escapes memory runtime directory: {lock_path}")
    if not os.path.isfile(target):
        raise core.MemoryError(f"Lock file not found: {target}")
    if _is_kernel_ledger_lock(target, identity):
        raise core.MemoryError("runtime-ledger.lock is an OS-managed kernel lock and cannot be unlinked.")
    info = _inspect_lock_file(target, now_ms)
    if not info["stale"] and not force:
        raise core.MemoryError(f"Lock is active ({info['detail']}); pass --force to remove anyway.")
    os.remove(target)
    return {"ok": True, "action": "unlocked", "path": target, "forced": bool(force), "previous": info}


def repair_skill_frontmatter(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Scan `skills/*/SKILL.md` in `$MEMORY_DIR` and repair missing `name:` YAML keys."""
    repo = str(identity["repo"])
    skills_root = os.path.join(repo, "skills")
    if not os.path.isdir(skills_root):
        return {"scanned": 0, "repaired": [], "skipped": []}
    repaired: List[str] = []
    skipped: List[Dict[str, str]] = []
    scanned = 0
    pending: List[Tuple[str, str, str, str]] = []
    for entry in sorted(os.listdir(skills_root)):
        skill_md = os.path.join(skills_root, entry, "SKILL.md")
        if not os.path.isfile(skill_md):
            continue
        scanned += 1
        rel = f"skills/{entry}/SKILL.md"
        try:
            raw = open(skill_md, "r", encoding="utf-8", errors="replace").read()
        except OSError as exc:
            skipped.append({"path": rel, "reason": str(exc)})
            continue
        m = core.FM_RE.match(raw)
        if not m:
            new_raw = f"---\nname: {entry}\ndescription: {json.dumps(f'Skill {entry}')}\n---\n{raw.lstrip()}"
        elif FM_NAME_RE.search(m.group(1)):
            continue
        else:
            fm_body = m.group(1).strip("\n")
            rest = raw[m.end() :]
            new_raw = f"---\nname: {entry}\n{fm_body}\n---\n{rest}"
        pending.append((skill_md, new_raw, entry, rel))
    if pending:
        with core.RepoWriteLock(identity["locks"], "agy-memory-skill-repair"):
            changed_rels: List[str] = []
            for skill_md, new_raw, entry, rel in pending:
                if not os.path.isfile(skill_md):
                    skipped.append({"path": rel, "reason": "file vanished before lock"})
                    continue
                try:
                    with open(skill_md, "w", encoding="utf-8") as f:
                        f.write(new_raw)
                except OSError as exc:
                    skipped.append({"path": rel, "reason": str(exc)})
                    continue
                repaired.append(entry)
                changed_rels.append(rel)
            if changed_rels:
                core._git(repo, ["add", "--", *changed_rels])
                core._git(repo, core._git_commit_args(identity["agent_id"], f"repair: add missing skill frontmatter ({len(repaired)})"))
    return {"scanned": scanned, "repaired": repaired, "skipped": skipped}


def system_tokens_summary(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Compute per-file byte and token estimates for committed `system/` files."""
    repo = str(identity["repo"])
    sha = core.head_sha(repo)
    files: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    total_bytes = 0
    for rel in (core._git_files_at_head(repo, sha) if sha else []):
        if rel.startswith("system/"):
            data = (core._git_show(repo, sha, rel) or "").encode("utf-8")
            b = len(data)
            total_bytes += b
            files.append({"path": rel, "bytes": b, "tokens": b // 4})
    files.sort(key=lambda item: (-int(str(item["tokens"])), str(item["path"])))
    return {"total_tokens": total_bytes // 4, "total_bytes": total_bytes, "warn_threshold": SYSTEM_TOKEN_WARN, "files": files}


def _runtime_size_mb(rt: str) -> float:
    total = 0
    for cur, _dirs, files in os.walk(rt):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(cur, fn))
            except OSError:
                continue
    return round(total / (1024.0 * 1024.0), 2)


def run_memory_doctor(identity: Dict[str, object], fix: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run deterministic health checks on OmO memory repository and runtime state."""
    checks: List[Dict[str, str]] = []
    if not identity.get("exists"):
        checks.append({"name": "repo", "level": "fail", "detail": f"no memory repository at {identity['repo']}; run /memfs init"})
        return {"ok": False, "identity": identity["agent_id"], "level": "fail", "checks": checks, "audit": {"issues": [], "counts": {}}, "skills": {"scanned": 0, "repaired": [], "skipped": []}}
    repo = str(identity["repo"])
    sha = core.head_sha(repo)
    checks.append({"name": "repo", "level": "ok" if sha else "warn", "detail": f"HEAD {(sha or 'unborn')[:8]} at {repo}"})

    st_res = core._git(repo, ["status", "--porcelain"])
    dirty = [ln for ln in st_res.stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()]
    checks.append({"name": "working-tree", "level": "warn" if dirty else "ok", "detail": f"{len(dirty)} uncommitted change(s)" if dirty else "clean"})

    now_ms = time.time() * 1000.0
    reclaimed: List[str] = []
    lock_infos = [_inspect_lock_file(p, now_ms) for p in _lock_candidates(identity)]
    stale_locks = [x for x in lock_infos if x["stale"]]
    if fix and stale_locks:
        for item in stale_locks:
            try:
                os.remove(str(item["path"]))
                reclaimed.append(os.path.basename(str(item["path"])))
            except OSError:
                continue
        lock_infos = [_inspect_lock_file(p, now_ms) for p in _lock_candidates(identity)]
        stale_locks = [x for x in lock_infos if x["stale"]]
    checks.append({
        "name": "locks",
        "level": "warn" if stale_locks else "ok",
        "detail": f"{len(stale_locks)} stale lock(s) found" if stale_locks else (f"reclaimed {len(reclaimed)} stale lock(s)" if reclaimed else f"{len(lock_infos)} active lock(s), none stale"),
    })

    tok = system_tokens_summary(identity)
    t_cnt = int(str(tok["total_tokens"]))
    checks.append({"name": "tokens", "level": "warn" if t_cnt >= SYSTEM_TOKEN_WARN else "ok", "detail": f"~{t_cnt} tokens in system/ (warn at {SYSTEM_TOKEN_WARN})"})

    audit = ops.audit_memfs(identity)
    issues = audit.get("issues") if isinstance(audit.get("issues"), list) else []
    if not issues:
        checks.append({"name": "audit", "level": "ok", "detail": "no structural issues"})
    else:
        counts = audit.get("counts") if isinstance(audit.get("counts"), dict) else {}
        for code, cnt in counts.items():
            if code == "frontmatter_invalid" or not cnt:
                continue
            checks.append({"name": f"audit:{code}", "level": "warn", "detail": f"{cnt} {code} issue(s)"})

    skills_res = repair_skill_frontmatter(identity) if fix else {"scanned": len([d for d in os.listdir(os.path.join(repo, "skills")) if os.path.isfile(os.path.join(repo, "skills", d, "SKILL.md"))]) if os.path.isdir(os.path.join(repo, "skills")) else 0, "repaired": [], "skipped": []}
    checks.append({"name": "skills", "level": "ok", "detail": f"scanned {skills_res['scanned']} skill(s), repaired {len(skills_res['repaired'])}"})

    rt_mb = _runtime_size_mb(str(identity["runtime"]))
    checks.append({"name": "runtime-size", "level": "warn" if rt_mb >= RUNTIME_MB_WARN else "ok", "detail": f"{rt_mb} MB"})

    ledgers = recall.load_runtime_ledgers(identity)
    top_level = max(checks, key=lambda c: LEVEL_RANK.get(c["level"], 0))["level"]
    return {
        "ok": top_level != "fail",
        "identity": identity["agent_id"],
        "level": top_level,
        "checks": checks,
        "reclaimed_locks": reclaimed,
        "audit": audit,
        "skills": skills_res,
        "dream_state": ledgers.get("dream_state") or {},
    }
