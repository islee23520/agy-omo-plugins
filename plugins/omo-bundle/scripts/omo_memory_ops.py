#!/usr/bin/env python3
"""Native OmO memory persona operations (`dream`/`reflection`/`facts`/`kibitzer`) for `agy`."""
from __future__ import annotations

import datetime
import glob
import hashlib
import json
import os
import re
import uuid
from typing import Dict, Final, List, Optional, Tuple, Union

import omo_memory_core as core
import omo_paths
from omo_memory_memfs import distill_agy_transcript  # noqa: F401

DEFAULT_SYSTEM_TOKEN_BUDGET: Final[int] = 5000
DEFAULT_SYSTEM_TOKEN_TARGET: Final[int] = 4000
MAX_LIVE_PERSONA_CHARS: Final[int] = 2800
WIKILINK_RE: Final[re.Pattern[str]] = re.compile(r"\[\[([^\[\]\n]+?)\]\]")
COUNT_RE: Final[re.Pattern[str]] = re.compile(r"\bcount:\s*(\d+)")


def _load_live_omo_persona(persona: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Read live `omo` `<persona>-persona.md` when installed, falling back to `None` standalone."""
    key = str(persona or "").strip().lower()
    if key not in ("kibitzer", "dream", "facts", "reflection"):
        return None, None, None
    root, method = omo_paths.resolve_omo_install()
    if not root or method == "missing":
        return None, None, None
    plugin_dir = os.path.join(root, "plugin")
    ext_dir = os.path.join(plugin_dir, "extensions")
    cand = os.path.join(ext_dir, f"{key}-persona.md")
    if os.path.islink(plugin_dir) or os.path.islink(ext_dir) or os.path.islink(cand) or not os.path.isfile(cand):
        return None, None, None
    try:
        base_r, cand_r = os.path.realpath(ext_dir), os.path.realpath(cand)
        if os.path.commonpath([base_r, cand_r]) != base_r or cand_r == base_r:
            return None, None, None
        raw = open(cand_r, "r", encoding="utf-8", errors="replace").read().strip()
    except (OSError, ValueError):
        return None, None, None
    if not raw:
        return None, None, None
    excerpt = raw[:MAX_LIVE_PERSONA_CHARS] + ("\n... (truncated; read full file if needed)" if len(raw) > MAX_LIVE_PERSONA_CHARS else "")
    return omo_paths.resolve_omo_version(), cand_r, excerpt


class MemoryOpsError(Exception):
    """Raised on invalid `omo_memory_ops` inputs or repository state."""


def _ensure_repo(identity: Dict[str, object]) -> None:  # noqa: OBJECT_OK
    if not identity.get("exists"):
        core.init_repo(identity)
        identity["exists"] = True


def _append_or_create(identity: Dict[str, object], rel: str, desc: str, bullet: str, reason: str, src: str, quote: Optional[str]) -> Dict[str, object]:  # noqa: OBJECT_OK
    _, full = core.safe_rel_path(identity["repo"], rel)
    if os.path.isfile(full):
        with open(full, encoding="utf-8", errors="replace") as f:
            line_count = len(f.read().splitlines())
        return core.mutate_memory(identity, "insert", reason, file_path=rel, insert_line=line_count, insert_text=bullet)
    return core.mutate_memory(identity, "create", reason, file_path=rel, description=desc, file_text=bullet, source=src, user_quote=quote)


def _slugify_person(name: str) -> str:
    cleaned = re.sub(r"[^a-z0-9가-힣_-]+", "-", name.strip().lower()).strip("-")
    return (cleaned[:40].rstrip("-") or "person")


def record_fact(identity: Dict[str, object], scope: str, text: str, date: Optional[str] = None, source: str = "agent", user_quote: Optional[str] = None, person: Optional[Dict[str, object]] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Persist an atomic durable fact to `notes/facts/` or `system/human.md` / `people/<slug>/`."""
    clean_text = " ".join(str(text or "").split())
    if not clean_text:
        raise MemoryOpsError("text must be non-empty")
    core.check_no_secrets(clean_text, user_quote)
    _ensure_repo(identity)
    fact_date = str(date or datetime.date.today().isoformat()).strip()
    provenance = f"source={source}" + (f'; quote="{str(user_quote)[:160]}"' if user_quote else "")
    bullet = f"- [{fact_date}] {clean_text} <!-- {provenance} -->"

    if scope == "person":
        pinfo = person if isinstance(person, dict) else {}
        pname = str(pinfo.get("name") or "").strip()
        if not pname or pname.lower() in ("human", "user", "owner"):
            res = _append_or_create(identity, "system/human.md", "Person - Human", bullet, f"fact(human): {clean_text[:45]}", source, user_quote)
            return {"ok": True, "scope": "person", "file_path": "system/human.md", "mutation": res}
        slug = _slugify_person(pname)
        card_rel = f"people/{slug}/card.md"
        _, card_full = core.safe_rel_path(identity["repo"], card_rel)
        if not os.path.isfile(card_full):
            aliases = [str(a) for a in (pinfo.get("aliases") or []) if str(a).strip()]
            card_body = f"IDENTITY: {pname}\naliases: {json.dumps(aliases, ensure_ascii=False)}\n"
            core.mutate_memory(identity, "create", f"person card: {pname}", file_path=card_rel, description=f"Person - {pname}", file_text=card_body, source=source)
        obs_rel = f"people/{slug}/observations.md"
        res = _append_or_create(identity, obs_rel, f"Observations for {pname}", bullet, f"fact({slug}): {clean_text[:45]}", source, user_quote)
        return {"ok": True, "scope": "person", "slug": slug, "file_path": obs_rel, "mutation": res}

    ym = fact_date[:7] if re.match(r"^\d{4}-\d{2}", fact_date) else datetime.date.today().strftime("%Y-%m")
    rel = f"notes/facts/{ym}.md"
    res = _append_or_create(identity, rel, f"Durable project facts ({ym})", bullet, f"fact: {clean_text[:45]}", source, user_quote)
    return {"ok": True, "scope": "project", "file_path": rel, "mutation": res}


def record_agreement(identity: Dict[str, object], action: str, text: Optional[str] = None, agreement_id: Optional[str] = None, applies: str = "global", date: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Add or reaffirm an agent working agreement in `system/agreements.md` with git commit."""
    _ensure_repo(identity)
    repo = str(identity["repo"])
    rel, full = core.safe_rel_path(repo, "system/agreements.md")
    today = str(date or datetime.date.today().isoformat()).strip()
    act = str(action or "").strip().lower()
    if act not in ("new", "reaffirm"):
        raise MemoryOpsError(f"Unsupported agreement action: {action}")

    with core.RepoWriteLock(identity["locks"], f"agy-agreement-{act}"):
        cur = open(full, encoding="utf-8", errors="replace").read() if os.path.isfile(full) else "---\ndescription: Working agreements between human and agent\n---\n"
        os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
        if act == "new":
            clean_txt = " ".join(str(text or "").split())
            if not clean_txt or len(clean_txt) > 1200:
                raise MemoryOpsError("Agreement text must be 1..1200 chars.")
            core.check_no_secrets(clean_txt)
            aid = hashlib.sha256(clean_txt.encode("utf-8")).hexdigest()[:8]
            scope_lbl = "project" if applies == "project" else "global"
            line = f"- [{aid}] ({scope_lbl}; since {today}; count: 1; status: active) {clean_txt}\n"
            updated = cur.rstrip("\n") + "\n" + line
            commit_msg = f"agreement new [{aid}]"
            count_val = 1
        else:
            aid = str(agreement_id or "").strip()
            if not aid:
                raise MemoryOpsError("agreement_id is required for reaffirm")
            lines = cur.splitlines()
            found_idx = next((i for i, ln in enumerate(lines) if f"[{aid}]" in ln), None)
            if found_idx is None:
                raise MemoryOpsError(f"Agreement id not found: {aid}")
            old_ln = lines[found_idx]
            m_cnt = COUNT_RE.search(old_ln)
            count_val = (int(m_cnt.group(1)) + 1) if m_cnt else 2
            new_ln = COUNT_RE.sub(f"count: {count_val}", old_ln) if m_cnt else f"{old_ln} (count: {count_val}; reaffirmed {today})"
            if text and str(text).strip():
                core.check_no_secrets(str(text))
                prefix = new_ln.split(")", 1)[0] + ") " if ")" in new_ln else f"- [{aid}] (count: {count_val}) "
                new_ln = prefix + " ".join(str(text).split())[:1200]
            lines[found_idx] = new_ln
            updated = "\n".join(lines) + "\n"
            commit_msg = f"agreement reaffirm [{aid}] (count={count_val})"

        with open(full, "w", encoding="utf-8") as f:
            f.write(updated)
        core._git(repo, ["add", "--", rel])
        core._git(repo, core._git_commit_args(identity["agent_id"], commit_msg))
    return {"ok": True, "action": act, "agreement_id": aid, "count": count_val, "head": (core.head_sha(repo) or "")[:8]}


def audit_memfs(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Audit memfs markdown files for missing frontmatter, expired system blocks, and dangling `[[links]]`."""
    repo = str(identity["repo"])
    issues: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    counts: Dict[str, int] = {}
    if not os.path.isdir(repo):
        return {"version": 1, "generatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(), "issues": [], "counts": {}}

    all_paths: List[str] = []
    for cur_dir, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if d not in (".git", ".tmp"))
        for fname in sorted(files):
            if fname.endswith(".md"):
                all_paths.append(os.path.relpath(os.path.join(cur_dir, fname), repo).replace("\\", "/"))
    path_set = set(all_paths)

    for rel in sorted(all_paths):
        try:
            raw = open(os.path.join(repo, rel), encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        meta, body = core.parse_frontmatter(raw)
        if not str(meta.get("description") or "").strip():
            issues.append({"code": "frontmatter_invalid", "path": rel, "detail": "Missing YAML description frontmatter"})
            counts["frontmatter_invalid"] = counts.get("frontmatter_invalid", 0) + 1
        if rel.startswith("system/") and core._is_expired(meta):
            issues.append({"code": "expired_system", "path": rel, "detail": "System memory block has expired"})
            counts["expired_system"] = counts.get("expired_system", 0) + 1
        for link in WIKILINK_RE.findall(body):
            target = link.split("|", 1)[0].split("#", 1)[0].strip().lstrip("/")
            if target and target not in path_set and f"{target}.md" not in path_set:
                issues.append({"code": "link_dangling", "path": rel, "detail": f"Dangling wikilink [[{link}]]", "related": [target]})
                counts["link_dangling"] = counts.get("link_dangling", 0) + 1
    return {"version": 1, "generatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(), "issues": issues, "counts": counts}


def _write_json(path: str, payload: Union[Dict[str, object], List[object]]) -> str:  # noqa: OBJECT_OK
    return core.atomic_write_json(path, payload)


def prepare_persona_run(
    identity: Dict[str, object],  # noqa: OBJECT_OK
    persona: str,
    cwd: str,
    transcript_path: Optional[str] = None,
    recent_sessions: Optional[int] = None,
    conversation_ids: Optional[List[str]] = None,
    target_doc: Optional[str] = None,
    focus: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Materialize `$TRANSCRIPT_PATH`, `$AUDIT_PATH`, `$SYSTEM_TOKENS_PATH`, and context for memory personas."""
    _ensure_repo(identity)
    repo = str(identity["repo"])
    rel_target_doc: Optional[str] = None
    if target_doc and str(target_doc).strip():
        rel_target_doc, _ = core.safe_rel_path(repo, str(target_doc).strip())
        if not rel_target_doc.endswith(".md"):
            raise MemoryOpsError("target_doc must target a .md document in the memory repo")
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    run_dir = os.path.join(core.memory_root(), "runtime", "agy-runs", f"{persona}-{stamp}")
    os.makedirs(run_dir, mode=0o700, exist_ok=True)

    sha = core.head_sha(repo)
    sys_files: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for rel in (core._git_files_at_head(repo, sha) if sha else []):
        if rel.startswith("system/"):
            data = (core._git_show(repo, sha, rel) or "").encode("utf-8")
            sys_files.append({"path": rel, "bytes": len(data), "tokens": len(data) // 4})
    sys_files.sort(key=lambda item: int(str(item["tokens"])), reverse=True)
    total_tokens = sum(int(str(item["tokens"])) for item in sys_files)

    entries = distill_agy_transcript(transcript_path=transcript_path, recent_sessions=recent_sessions, conversation_ids=conversation_ids)
    t_path = os.path.join(run_dir, "transcript.jsonl")
    with open(t_path, "w", encoding="utf-8") as f:
        for item in entries:
            f.write(json.dumps(item, ensure_ascii=False) + "\n")

    import omo_memory_recall as recall  # noqa: PLC0415

    ledgers = recall.load_runtime_ledgers(identity)
    recall.record_persona_run(identity, persona)
    sys_path = _write_json(os.path.join(run_dir, "system_tokens.json"), {"totalTokens": total_tokens, "files": sys_files})
    aud_path = _write_json(os.path.join(run_dir, "audit.json"), audit_memfs(identity))
    sk_path = _write_json(os.path.join(run_dir, "skills_usage.json"), ledgers["skills_usage"])
    mem_path = _write_json(os.path.join(run_dir, "memory_usage.json"), ledgers["memory_usage"])
    state_path = _write_json(os.path.join(run_dir, "dream_state.json"), ledgers["dream_state"])
    pol_path = _write_json(os.path.join(run_dir, "dream_policy.json"), {"version": 1, "people": {"enabled": True, "max_entries": 50, "max_entry_chars": 400}})

    extra_lines = ""
    if rel_target_doc:
        extra_lines += f"- TARGET_DOC={rel_target_doc}\n"
    if focus and str(focus).strip():
        extra_lines += f"- FOCUS={str(focus).strip()}\n"
    write_scope = f"- ALLOWED_WRITE_ROOTS={repo} (strictly isolated to $MEMORY_DIR; never modify workspace code)\n" if persona in ("dream", "reflection") else "- ALLOWED_WRITE_ROOTS=NONE (read-only/structured MCP tools only)\n"
    up_ver, up_path, up_excerpt = _load_live_omo_persona(persona)
    adapted_block = (
        f"\n[Live Adapted OmO Persona: `{persona}` from omo {up_ver or 'installed'} ({up_path}) — "
        f"map `memory`->`omo_memory*`, `nudge`->`omo_memory_nudge`, `read`->`read_file`]\n{up_excerpt}\n"
        if up_excerpt else ""
    )
    ctx = (
        f"[OmO Memory Persona Runtime: `{persona}`]\n"
        f"- AGENT_ID: {identity['agent_id']}\n- $MEMORY_DIR={repo}\n- $TRANSCRIPT_PATH={t_path} ({len(entries)} entries)\n"
        f"- $SYSTEM_TOKENS_PATH={sys_path} (totalTokens={total_tokens}, budget={DEFAULT_SYSTEM_TOKEN_BUDGET}, target={DEFAULT_SYSTEM_TOKEN_TARGET})\n"
        f"- $AUDIT_PATH={aud_path}\n- $SKILLS_USAGE_PATH={sk_path}\n- $MEMORY_USAGE_PATH={mem_path}\n"
        f"- $DREAM_STATE_PATH={state_path}\n- $DREAM_POLICY_PATH={pol_path}\n- WORKSPACE_CWD={cwd}\n"
        + write_scope + extra_lines
        + "Commit memfs mutations via `omo-bundle_omo-memory` (`omo_memory`, `omo_memory_record_fact`, `omo_memory_record_agreement`)."
        + adapted_block
    )
    return {
        "ok": True, "persona": persona, "agent_id": identity["agent_id"], "memoryDir": repo, "runDir": run_dir,
        "transcriptPath": t_path, "transcriptEntries": len(entries), "systemTokensPath": sys_path,
        "systemTotalTokens": total_tokens, "auditPath": aud_path, "skillsUsagePath": sk_path,
        "memoryUsagePath": mem_path, "dreamStatePath": state_path, "dreamPolicyPath": pol_path,
        "targetDoc": rel_target_doc, "focus": str(focus).strip() if focus else None,
        "upstreamPersonaVersion": up_ver, "upstreamPersonaPath": up_path, "personaContext": ctx,
    }
