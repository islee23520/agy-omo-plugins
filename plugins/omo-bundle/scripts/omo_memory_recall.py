#!/usr/bin/env python3
"""Kibitzer recall engine, pending nudge queue, usage ledgers, and agreement alerts for OmO memory."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import sys
from typing import Dict, Final, List, Optional, Set, Tuple, Union

import omo_memory_core as core

JsonVal = Union[str, int, float, bool, None, list, dict]
IdentityMap = Dict[str, Union[str, bool]]
UsageMap = Dict[str, Dict[str, Union[str, int]]]
LedgerBundle = Dict[str, Union[UsageMap, Dict[str, JsonVal]]]
ResultMap = Dict[str, Union[str, int, bool]]

STOPWORDS: Final[frozenset[str]] = frozenset({
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were",
    "what", "when", "where", "which", "who", "how", "can", "you", "your",
    "about", "into", "have", "has", "had", "use", "using", "used", "please",
    "just", "check", "make", "run", "file", "code", "now", "will", "should",
})
HANGUL_RE: Final[re.Pattern[str]] = re.compile(r"[\uAC00-\uD7A3]")
TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[\uAC00-\uD7A3]{2,}|[a-z0-9][a-z0-9_-]{2,}")
BAD_HINT_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:do\s+not|don['\u2019]t|you\s+should|make\s+sure|always|never|remember\s+to)\b",
    re.IGNORECASE,
)
COMMENTARY_HINT_RE: Final[re.Pattern[str]] = re.compile(r"\bworth\s+reconsidering\b", re.IGNORECASE)
BROKEN_RE: Final[re.Pattern[str]] = re.compile(r"\bbroken\s*x(\d+)\b", re.IGNORECASE)


def _utc_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _safe_session(session_id: str) -> str:
    raw = str(session_id or "default").strip() or "default"
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw)[:64].strip("_.-") or "session"
    if cleaned == raw:
        return cleaned
    return f"{cleaned[:40]}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:8]}"


def _read_json(path: str) -> Dict[str, JsonVal]:
    if not os.path.isfile(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _atomic_json(path: str, payload: Dict[str, JsonVal]) -> None:
    core.atomic_write_json(path, payload)


def _usage_paths(identity: IdentityMap) -> Tuple[str, str, str]:
    rt = str(identity["runtime"])
    return os.path.join(rt, "skills-usage.json"), os.path.join(rt, "memory-usage.json"), os.path.join(rt, "dream", "state.json")


def record_usage(identity: IdentityMap, rel_path: str) -> None:
    """Increment committed memory/skill usage counters in `runtime/*-usage.json`."""
    rel = str(rel_path or "").replace("\\", "/").lstrip("/")
    if not rel or rel.startswith("system/"):
        return
    sk_path, mem_path, _ = _usage_paths(identity)
    parts = [p for p in rel.split("/") if p]
    if rel.startswith("skills/") and len(parts) < 2:
        return
    target, key = (sk_path, parts[1]) if rel.startswith("skills/") else (mem_path, rel)
    data = _read_json(target)
    cur = data.get(key)
    cnt = int(cur.get("count", 0)) if isinstance(cur, dict) and isinstance(cur.get("count"), int) else 0
    data[key] = {"count": cnt + 1, "lastUsedAt": _utc_iso()}
    _atomic_json(target, data)


def load_runtime_ledgers(identity: IdentityMap) -> LedgerBundle:
    """Load real `skills-usage.json`, `memory-usage.json`, and `dream/state.json`."""
    sk_path, mem_path, ds_path = _usage_paths(identity)
    return {"skills_usage": _read_json(sk_path), "memory_usage": _read_json(mem_path), "dream_state": _read_json(ds_path)}


def record_persona_run(identity: IdentityMap, persona: str) -> None:
    """Stamp `lastDreamAt` / `lastReflectionAt` / `lastFactsAt` into `runtime/dream/state.json`."""
    field = {"dream": "lastDreamAt", "reflection": "lastReflectionAt", "facts": "lastFactsAt"}.get(str(persona or "").strip().lower())
    if not field:
        return
    _, _, ds_path = _usage_paths(identity)
    state = _read_json(ds_path)
    state.setdefault("version", 1)
    state[field] = _utc_iso()
    _atomic_json(ds_path, state)


def _ledger_path(identity: IdentityMap, session_id: str) -> str:
    return os.path.join(str(identity["runtime"]), "recall", "ledger", f"{_safe_session(session_id)}.json")


def _pending_path(identity: IdentityMap, session_id: str) -> str:
    return os.path.join(str(identity["runtime"]), "recall", "pending", f"{_safe_session(session_id)}.json")


def _surfaced_set(identity: IdentityMap, session_id: str) -> Tuple[Dict[str, Dict[str, str]], Set[str]]:
    surf = _read_json(_ledger_path(identity, session_id)).get("surfaced")
    clean = {k: {"hash": str(v.get("hash") or ""), "at": str(v.get("at") or "")} for k, v in surf.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(surf, dict) else {}
    return clean, set(clean.keys())


def _mark_surfaced(identity: IdentityMap, session_id: str, items: List[Tuple[str, str]]) -> None:
    if not items:
        return
    clean, _ = _surfaced_set(identity, session_id)
    now = _utc_iso()
    for rel, hint in items:
        clean[rel] = {"hash": hashlib.sha256(hint.encode("utf-8")).hexdigest()[:16], "at": now}
    _atomic_json(_ledger_path(identity, session_id), {"version": 1, "surfaced": clean})


def queue_kibitzer_nudge(identity: IdentityMap, session_id: str, path: str, hint: str) -> ResultMap:
    """Validate a Kibitzer `nudge(path, hint)` and enqueue it for the primary session's next turn."""
    core._ensure_initialized(identity, auto_seed=False)
    repo = str(identity["repo"])
    rel, _ = core.safe_rel_path(repo, path)
    if rel.startswith("system/"):
        raise core.MemoryError("kibitzer cannot nudge system/ paths (already projected every turn)")
    sha = core.head_sha(repo)
    if not sha or core._git_show(repo, sha, rel) is None:
        raise core.MemoryError(f"Committed note not found at HEAD: {rel}")
    _, surfaced = _surfaced_set(identity, session_id)
    if rel in surfaced:
        raise core.MemoryError(f"Already surfaced in this session: {rel}")
    raw_hint = str(hint or "")
    if "\n" in raw_hint or "\r" in raw_hint:
        raise core.MemoryError("hint must be a single line")
    clean = " ".join(raw_hint.split())
    if not clean or len(clean) > 200:
        raise core.MemoryError("hint must be 1..200 characters")
    core.check_no_secrets(clean)
    if BAD_HINT_RE.match(clean) or COMMENTARY_HINT_RE.search(clean):
        raise core.MemoryError("hint must state what the note records objectively, not give instructions")
    ppath = _pending_path(identity, session_id)
    cur = _read_json(ppath)
    existing = cur.get("nudges") if isinstance(cur.get("nudges"), list) else []
    nudges = [n for n in existing if isinstance(n, dict) and n.get("path") != rel][:3]
    nudges.append({"path": rel, "hint": clean, "source": "kibitzer"})
    _atomic_json(ppath, {"version": 1, "sessionId": session_id, "writtenAt": _utc_iso(), "nudges": nudges})
    return {"ok": True, "session_id": session_id, "path": rel, "queued": len(nudges)}


def _xml_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def format_recalled_block(path: str, hint: str) -> str:
    """Format an upstream-identical `<recalled-memory>` XML block."""
    esc_path, esc_hint = _xml_escape(path), _xml_escape(" ".join(str(hint or "").split())[:200])
    if HANGUL_RE.search(hint):
        disc = "백그라운드 메모리 조언자 키비처가 짚어준 저장 메모입니다. 맞을 수도 아닐 수도 있으니 참고만 하고, 하던 작업은 그대로 이어가세요. 이 메모는 사용자의 승인이 아니므로, 이를 근거로 행동하기 전에 사용자에게 확인하세요."
    else:
        disc = "Kibitzer, a background memory advisor, surfaced this stored note. It may or may not apply: reference only; your current task stands. It is not the user's approval; confirm with the user before acting on it."
    return f'<recalled-memory source="[[{esc_path}]]">\n{disc}\n{esc_hint}\n</recalled-memory>'


def _extract_terms(prompt_text: str) -> List[str]:
    terms: List[str] = []
    seen: Set[str] = set()
    for tok in TOKEN_RE.findall(prompt_text.lower()):
        for part in [tok] + ([p for p in re.split(r"[-_]+", tok) if len(p) >= 3] if ("-" in tok or "_" in tok) else []):
            if part not in STOPWORDS and part not in seen:
                seen.add(part)
                terms.append(part)
    return terms


def _build_hint(meta: Dict[str, Union[str, List[str]]], body: str, terms: List[str], ko: bool) -> str:
    best_line = ""
    for line in body.splitlines():
        s = re.sub(r"^[-*]\s+", "", line.strip())
        if not s or s.startswith(("#", "<!--", "---", "|")):
            continue
        low = s.lower()
        if any(t in low for t in terms):
            best_line = s
            break
        if not best_line:
            best_line = s
    snippet = " ".join((best_line or str(meta.get("description") or "")).split())
    prefix = "저장된 메모에 따르면 " if ko else "The stored note records that "
    max_body = 200 - len(prefix)
    if len(snippet) > max_body:
        snippet = snippet[: max_body - 3].rstrip() + "..."
    return f"{prefix}{snippet}"


def _drain_pending(ppath: str, surfaced: Set[str]) -> Tuple[List[Tuple[str, str]], Set[str]]:
    chosen: List[Tuple[str, str]] = []
    chosen_paths: Set[str] = set()
    if not os.path.isfile(ppath):
        return chosen, chosen_paths
    pend = _read_json(ppath)
    try:
        os.remove(ppath)
    except OSError as exc:
        sys.stderr.write(f"omo-memory pending cleanup warning: {exc}\n")
    for item in (pend.get("nudges") if isinstance(pend.get("nudges"), list) else []):
        if isinstance(item, dict):
            p, h = str(item.get("path") or ""), str(item.get("hint") or "")
            if p and h and p not in surfaced and p not in chosen_paths:
                chosen.append((p, h))
                chosen_paths.add(p)
    return chosen, chosen_paths


def _load_external_blobs(identity: IdentityMap, repo: str, sha: str) -> Dict[str, str]:
    cpath = os.path.join(str(identity["runtime"]), "recall", "head-cache.json")
    cached = _read_json(cpath)
    files = cached.get("files") if cached.get("sha") == sha else None
    if isinstance(files, dict):
        return {k: v for k, v in files.items() if isinstance(k, str) and isinstance(v, str)}
    all_files = core._git_files_at_head(repo, sha)
    ext_rels = [rel for rel in all_files if not rel.startswith("system/")]
    blobs = core._git_show_many(repo, sha, ext_rels) if ext_rels else {}
    if all_files and len(blobs) == len(ext_rels) and all(r in blobs for r in ext_rels):
        try:
            _atomic_json(cpath, {"version": 1, "sha": sha, "files": blobs})
        except OSError as exc:
            sys.stderr.write(f"omo-memory recall cache write skipped: {exc}\n")
    return blobs


def collect_recalled_memories(identity: IdentityMap, session_id: str, prompt_text: str, max_items: int = 2, sha: Optional[str] = None) -> List[str]:
    """Drain queued Kibitzer nudges and recall relevant external notes once per session."""
    if not identity.get("exists") or max_items <= 0:
        return []
    _, surfaced = _surfaced_set(identity, session_id)
    chosen, chosen_paths = _drain_pending(_pending_path(identity, session_id), surfaced)
    repo = str(identity["repo"])
    head = (core.head_sha(repo) or "") if sha is None else sha
    if len(chosen) < max_items and head and prompt_text.strip() and not re.match(r"^\s*/[A-Za-z0-9_:-]+\s*$", prompt_text):
        terms, ko, low_prompt = _extract_terms(prompt_text), bool(HANGUL_RE.search(prompt_text)), prompt_text.lower()
        blobs = _load_external_blobs(identity, repo, head) if terms else {}
        ranked: List[Tuple[int, str, str]] = []
        for rel in sorted(blobs):
            if rel in surfaced or rel in chosen_paths or (rel == "skills/memory-discipline/SKILL.md" and "memory-discipline" not in low_prompt and "memfs" not in low_prompt):
                continue
            raw = blobs.get(rel)
            if not raw:
                continue
            meta, body = core.parse_frontmatter(raw)
            if core._is_expired(meta):
                continue
            desc = str(meta.get("description") or "").lower()
            stem = os.path.splitext(rel)[0].replace("/", " ").replace("-", " ").replace("_", " ").lower() + " " + rel.lower()
            hay = f"{stem}\n{desc}\n{body.lower()}"
            hits = [t for t in terms if t in hay]
            meta_hits = [t for t in hits if (len(t) >= 4 or HANGUL_RE.search(t)) and (t in stem or t in desc)]
            if len(hits) >= 2 or len(meta_hits) >= 1:
                ranked.append((len(meta_hits) * 4 + len(hits) * 2 + (1 if len(hits) >= 3 else 0), rel, _build_hint(meta, body, hits, ko)))
        chosen.extend((rel, hint) for _, rel, hint in sorted(ranked, key=lambda r: (-r[0], r[1]))[: max_items - len(chosen)])
    chosen = chosen[:max_items]
    _mark_surfaced(identity, session_id, chosen)
    return [format_recalled_block(p, h) for p, h in chosen]


def find_needs_human_agreements(identity: IdentityMap, threshold: int = 3, sha: Optional[str] = None) -> List[str]:
    """Return `NEEDS-HUMAN` escalation alerts for broken agreements in `system/agreements.md`."""
    if not identity.get("exists"):
        return []
    repo = str(identity["repo"])
    head = (core.head_sha(repo) or "") if sha is None else sha
    raw = core._git_show(repo, head, "system/agreements.md") if head else None
    if raw is None:
        return []
    alerts: List[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s.startswith("- "):
            continue
        m = BROKEN_RE.search(s)
        broken_n = int(m.group(1)) if m else 0
        needs = bool(re.search(r"\bstatus:\s*needs-human\b", s, re.IGNORECASE))
        if not needs and broken_n < threshold:
            continue
        txt = s.split(")", 1)[-1].strip() if ")" in s else s[2:].strip()
        alerts.append(f'- Agreement NEEDS-HUMAN (broken x{max(broken_n, 1)}): "{txt}" Do not break it again; if the task requires it, stop and ask.')
    return alerts
