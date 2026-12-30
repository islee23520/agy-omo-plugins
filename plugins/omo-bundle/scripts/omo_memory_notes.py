#!/usr/bin/env python3
"""Read, search, people-card lookup, and status queries for OmO git memory."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time

from omo_memory_git import (
    MAX_READ_BYTES,
    MemoryError,
    git_files_at_head,
    git_run,
    git_show,
    head_sha,
    list_durable_identities,
    safe_rel_path,
)
from omo_memory_mutations import ensure_initialized
from omo_memory_projection import git_show_many, parse_frontmatter

REL_RE = re.compile(r"^\s*RELATIONSHIP:\s*([^:\n]+?)\s*:\s*(.+?)\s*$", re.MULTILINE)
ID_LINE_RE = re.compile(r"^\s*IDENTITY:\s*(.+?)\s*$", re.MULTILINE)


def read_note(identity: dict, file_path: str, start_line: int | None = None, end_line: int | None = None) -> dict:  # noqa: DICT_OK
    ensure_initialized(identity, auto_seed=False)
    rel, full = safe_rel_path(identity["repo"], file_path)
    if not os.path.isfile(full):
        raise MemoryError(f"File not found: {rel}")
    with open(full, "r", encoding="utf-8", errors="replace") as f:
        raw = f.read()
    meta, _ = parse_frontmatter(raw)
    lines = raw.splitlines()
    if start_line is not None or end_line is not None:
        s, e = max(1, int(start_line or 1)), min(len(lines), int(end_line or len(lines)))
        content = "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))
    else:
        content = raw
    try:
        import omo_memory_recall as recall  # noqa: PLC0415

        recall.record_usage(identity, rel)
    except (ImportError, OSError, ValueError, TypeError) as exc:
        sys.stderr.write(f"omo-memory usage record warning: {exc}\n")
    return {"agent_id": identity["agent_id"], "file_path": rel, "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest(), "frontmatter": meta, "total_lines": len(lines), "content": content[:MAX_READ_BYTES]}


def search_notes(identity: dict, query: str, all_agents: bool = False, limit: int = 25) -> dict:  # noqa: DICT_OK
    terms = [t.lower() for t in str(query or "").split() if t.strip()]
    if not terms:
        raise MemoryError("query must be non-empty")
    targets = [(item["agent_id"], item["repo"]) for item in list_durable_identities()] if all_agents else ([(identity["agent_id"], identity["repo"])] if identity["exists"] else [])
    matches = []
    for aid, repo in targets:
        sha = head_sha(repo)
        if not sha:
            continue
        files = git_files_at_head(repo, sha)
        blobs = git_show_many(repo, sha, files)
        for rel in files:
            raw = blobs.get(rel)
            if raw is None:
                continue
            meta, _ = parse_frontmatter(raw)
            desc = str(meta.get("description") or "")
            hay = f"{rel}\n{desc}\n{raw}".lower()
            if not all(t in hay for t in terms):
                continue
            snippets = [f"L{idx}: {line.strip()[:160]}" for idx, line in enumerate(raw.splitlines(), 1) if any(t in line.lower() for t in terms)][:3]
            matches.append({"agent_id": aid, "file_path": rel, "description": desc[:120], "snippets": snippets})
            if len(matches) >= int(limit):
                return {"query": query, "count": len(matches), "truncated": True, "matches": matches}
    return {"query": query, "count": len(matches), "truncated": False, "matches": matches}


def people_info(identity: dict, name: str | None = None) -> dict:  # noqa: DICT_OK
    ensure_initialized(identity, auto_seed=False)
    repo = identity["repo"]
    sha = head_sha(repo)
    if not sha:
        return {"agent_id": identity["agent_id"], "people": []}
    paths = git_files_at_head(repo, sha)
    cards = []
    if "system/human.md" in paths:
        raw = git_show(repo, sha, "system/human.md") or ""
        meta, body = parse_frontmatter(raw)
        idm = ID_LINE_RE.search(body)
        cards.append({"slug": "human", "path": "system/human.md", "identity": idm.group(1) if idm else "Human", "aliases": meta.get("aliases") or [], "raw": raw})
    for slug in sorted({p.split("/")[1] for p in paths if p.startswith("people/") and len(p.split("/")) >= 3}):
        cpath, opath = f"people/{slug}/card.md", f"people/{slug}/observations.md"
        craw, oraw = git_show(repo, sha, cpath) or "", git_show(repo, sha, opath) or ""
        meta, body = parse_frontmatter(craw)
        idm = ID_LINE_RE.search(body)
        rels = [{"predicate": m.group(1).strip(), "target": m.group(2).strip()} for m in REL_RE.finditer(body)]
        cards.append({"slug": slug, "path": cpath if craw else opath, "identity": idm.group(1) if idm else slug, "aliases": meta.get("aliases") or [], "relationships": rels, "card": craw[:8000], "observations": oraw[:16000]})
    if name and str(name).strip():
        needle = str(name).strip().lower()
        for c in cards:
            if needle in " ".join([c["slug"], c["identity"], *(str(a) for a in c["aliases"])]).lower():
                return {"agent_id": identity["agent_id"], "person": c}
        return {"agent_id": identity["agent_id"], "person": None, "note": f"No matching person record for {name!r}"}
    roster = [{"slug": c["slug"], "identity": c["identity"], "aliases": c["aliases"], "relationships": c.get("relationships", []), "path": c["path"]} for c in cards]
    return {"agent_id": identity["agent_id"], "count": len(roster), "people": roster}


def memory_status(identity: dict, include_log: bool = False) -> dict:  # noqa: DICT_OK
    repo = identity["repo"]
    sha = head_sha(repo)
    files = git_files_at_head(repo, sha) if sha else []
    dirty, commits, sys_bytes = [], [], 0
    if identity["exists"]:
        st = git_run(repo, ["status", "--porcelain"])
        dirty = [ln.strip() for ln in st.stdout.decode("utf-8", errors="replace").splitlines() if ln.strip()]
        if sha:
            commits = git_run(repo, ["log", "--oneline", "-n", "10", sha]).stdout.decode("utf-8", errors="replace").splitlines()
            sys_blobs = git_show_many(repo, sha, [rel for rel in files if rel.startswith("system/")])
            sys_bytes = sum(len(raw.encode("utf-8")) for raw in sys_blobs.values())
    out = {
        "agent_id": identity["agent_id"], "repo": repo, "initialized": identity["exists"], "head": sha[:8] if sha else None,
        "total_notes": len(files), "system_bytes": sys_bytes, "system_tokens_est": sys_bytes // 4,
        "dirty": dirty, "all_identities": list_durable_identities(),
    }
    if include_log or commits:
        out["recent_commits"] = commits
    return out


def atomic_replace(tmp: str, dst: str) -> None:
    """Replace `dst` with `tmp`, retrying transient Windows `PermissionError` locks."""
    for attempt in range(5):
        try:
            os.replace(tmp, dst)
            return
        except OSError as exc:
            if os.name == "nt" and isinstance(exc, PermissionError) and attempt < 4:
                time.sleep(0.02 * (attempt + 1))
                continue
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError as rm_exc:
                    sys.stderr.write(f"omo-memory temp cleanup warning: {rm_exc}\n")
            raise


def atomic_write_json(path: str, payload: object, mode: int = 0o700) -> str:  # noqa: OBJECT_OK
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, mode=mode, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
    atomic_replace(tmp, path)
    return path


def quick_memory_counts(identity: dict, sha: str | None = None) -> tuple[int, int]:  # noqa: DICT_OK
    """Return `(total_notes, system_tokens_est)` for `identity` without scanning sibling repos."""
    repo = identity.get("repo")
    eff_sha = sha or (head_sha(repo) if repo else None)
    if not eff_sha or not repo:
        return 0, 0
    files = git_files_at_head(repo, eff_sha)
    sys_blobs = git_show_many(repo, eff_sha, [rel for rel in files if rel.startswith("system/")])
    return len(files), sum(len(raw.encode("utf-8")) for raw in sys_blobs.values()) // 4
