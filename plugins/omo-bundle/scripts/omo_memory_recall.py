#!/usr/bin/env python3
"""Kibitzer recall engine, pending nudge queue, usage ledgers, and agreement alerts for OmO memory."""
from __future__ import annotations

import datetime, hashlib, json, os, re, sys, threading, time  # noqa: E401
from typing import Callable, Dict, Final, List, Optional, Set, Tuple, TypeVar, Union

import omo_memory_core as core

JsonVal = Union[str, int, float, bool, None, list, dict]
IdentityMap = Dict[str, Union[str, bool]]
UsageMap = Dict[str, Dict[str, Union[str, int]]]
LedgerBundle = Dict[str, Union[UsageMap, Dict[str, JsonVal]]]
ResultMap = Dict[str, Union[str, int, bool]]
_T = TypeVar("_T")
_LEDGER_THREAD_LOCK: Final[threading.RLock] = threading.RLock()
MAX_PENDING_NUDGES: Final[int] = 16
CLAIM_TTL_SEC: Final[float] = 35.0

STOPWORDS: Final[frozenset[str]] = frozenset({"the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "what", "when", "where", "which", "who", "how", "can", "you", "your", "about", "into", "have", "has", "had", "use", "using", "used", "please", "just", "check", "make", "run", "file", "code", "now", "will", "should"})
HANGUL_RE: Final[re.Pattern[str]] = re.compile(r"[\uAC00-\uD7A3]")
TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[\uAC00-\uD7A3]{2,}|[a-z0-9][a-z0-9_-]{2,}")
BAD_HINT_RE: Final[re.Pattern[str]] = re.compile(r"^(?:do\s+not|don['\u2019]t|you\s+should|make\s+sure|always|never|remember\s+to)\b", re.IGNORECASE)
COMMENTARY_HINT_RE: Final[re.Pattern[str]] = re.compile(r"\bworth\s+reconsidering\b", re.IGNORECASE)
BROKEN_RE: Final[re.Pattern[str]] = re.compile(r"\bbroken\s*x(\d+)\b", re.IGNORECASE)


def _safe_session(session_id: str) -> str:
    raw = str(session_id or "default").strip() or "default"
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw)[:64].strip("_.-") or "session"
    return cleaned if cleaned == raw else f"{cleaned[:40]}-{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:8]}"


def _read_pending_strict(ppath: str) -> Dict[str, JsonVal]:
    try:
        with open(ppath, "r", encoding="utf-8", errors="replace") as f: data = json.load(f)
    except FileNotFoundError: return {}
    if not isinstance(data, dict): raise core.MemoryError("corrupt pending nudge queue")
    return data


def _read_json(path: str) -> Dict[str, JsonVal]:
    try: return _read_pending_strict(path)
    except (OSError, ValueError, TypeError, core.MemoryError): return {}


def _atomic_json(path: str, payload: Dict[str, JsonVal]) -> None: core.atomic_write_json(path, payload)
def _utc_iso() -> str: return datetime.datetime.now(datetime.timezone.utc).isoformat()
def _ledger_path(identity: IdentityMap, session_id: str) -> str: return os.path.join(str(identity["runtime"]), "recall", "ledger", f"{_safe_session(session_id)}.json")
def _pending_path(identity: IdentityMap, session_id: str) -> str: return os.path.join(str(identity["runtime"]), "recall", "pending", f"{_safe_session(session_id)}.json")
def _claims_path(identity: IdentityMap, session_id: str) -> str: return os.path.join(str(identity["runtime"]), "recall", "claims", f"{_safe_session(session_id)}.json")


def _with_ledger_lock(identity: IdentityMap, fn: Callable[[], _T], timeout_s: float = 5.0) -> _T:
    """Serialize runtime ledger read-modify-writes via in-process RLock + kernel file lock (`flock`/`msvcrt`)."""
    locks_dir = str(identity.get("locks") or os.path.join(str(identity["runtime"]), "locks"))
    with _LEDGER_THREAD_LOCK:
        os.makedirs(locks_dir, mode=0o700, exist_ok=True)
        fd, deadline, locked, mod = os.open(os.path.join(locks_dir, "runtime-ledger.lock"), os.O_CREAT | os.O_RDWR, 0o600), time.monotonic() + timeout_s, False, __import__("msvcrt" if os.name == "nt" else "fcntl")
        try:
            while not locked:
                try:
                    if os.name == "nt": os.lseek(fd, 0, os.SEEK_SET); mod.locking(fd, mod.LK_NBLCK, 1)
                    else: mod.flock(fd, mod.LOCK_EX | mod.LOCK_NB)
                    locked = True
                except (BlockingIOError, OSError):
                    if time.monotonic() >= deadline: raise core.MemoryError(f"runtime-ledger lock busy after {timeout_s:.1f}s")
                    time.sleep(0.01)
            return fn()
        finally:
            if locked:
                try:
                    if os.name == "nt": os.lseek(fd, 0, os.SEEK_SET); mod.locking(fd, mod.LK_UNLCK, 1)
                    else: mod.flock(fd, mod.LOCK_UN)
                except OSError: pass
            try: os.close(fd)
            except OSError: pass


def _usage_paths(identity: IdentityMap) -> Tuple[str, str, str]:
    rt = str(identity["runtime"]); return os.path.join(rt, "skills-usage.json"), os.path.join(rt, "memory-usage.json"), os.path.join(rt, "dream", "state.json")


def record_usage(identity: IdentityMap, rel_path: str) -> None:
    """Increment committed memory/skill usage counters atomically in `runtime/*-usage.json`."""
    rel = str(rel_path or "").replace("\\", "/").lstrip("/"); parts = [p for p in rel.split("/") if p]
    if not rel or rel.startswith("system/") or (rel.startswith("skills/") and len(parts) < 2): return
    sk_path, mem_path, _ = _usage_paths(identity); target, key = (sk_path, parts[1]) if rel.startswith("skills/") else (mem_path, rel)
    def _upd() -> None:
        data = _read_json(target); cur = data.get(key)
        data[key] = {"count": (cur["count"] if isinstance(cur, dict) and isinstance(cur.get("count"), int) else 0) + 1, "lastUsedAt": _utc_iso()}
        _atomic_json(target, data)
    _with_ledger_lock(identity, _upd)


def record_skills_usage(identity: IdentityMap, skill_names: List[str]) -> None:
    """Batch-increment mounted skill usage counters in `runtime/skills-usage.json` under one lock."""
    clean = [str(s).strip() for s in skill_names if isinstance(s, str) and str(s).strip() and "/" not in str(s) and not str(s).startswith("builtin:")]
    if not clean: return
    sk_path = _usage_paths(identity)[0]
    def _upd() -> None:
        data, now = _read_json(sk_path), _utc_iso()
        for key in clean:
            cur = data.get(key)
            data[key] = {"count": (cur["count"] if isinstance(cur, dict) and isinstance(cur.get("count"), int) else 0) + 1, "lastUsedAt": now}
        _atomic_json(sk_path, data)
    _with_ledger_lock(identity, _upd)


def _surfaced_set(identity: IdentityMap, session_id: str, strict: bool = False) -> Tuple[Dict[str, Dict[str, str]], Set[str]]:
    lp = _ledger_path(identity, session_id)
    if not strict:
        surf = _read_json(lp).get("surfaced")
        clean = {k: {"hash": str(v.get("hash") or ""), "at": str(v.get("at") or "")} for k, v in surf.items() if isinstance(k, str) and isinstance(v, dict)} if isinstance(surf, dict) else {}
        return clean, set(clean.keys())
    try: os.lstat(lp)
    except FileNotFoundError: return {}, set()
    except OSError as exc: raise core.MemoryError(f"cannot stat recall surfaced ledger: {exc}") from exc
    surf = _read_pending_strict(lp).get("surfaced")
    if not isinstance(surf, dict) or any(not isinstance(k, str) or not isinstance(v, dict) or not isinstance(v.get("hash"), str) or not isinstance(v.get("at"), str) for k, v in surf.items()): raise core.MemoryError("malformed recall surfaced ledger")
    return {k: {"hash": v["hash"], "at": v["at"]} for k, v in surf.items()}, set(surf.keys())


def _mark_surfaced(identity: IdentityMap, session_id: str, items: List[Tuple[str, str]]) -> None:
    if not items: return
    clean, _ = _surfaced_set(identity, session_id, strict=True); now = _utc_iso()
    clean.update({rel: {"hash": _hint_hash(hint), "at": now} for rel, hint in items}); _atomic_json(_ledger_path(identity, session_id), {"version": 1, "surfaced": clean})


def _active_claims(identity: IdentityMap, session_id: str) -> Dict[str, Dict[str, object]]:  # noqa: OBJECT_OK
    raw, now = (_read_pending_strict(_claims_path(identity, session_id)).get("claims") or {}), time.time()
    return {k: v for k, v in raw.items() if isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("until"), (int, float)) and float(v["until"]) > now and bool(v.get("claimId"))} if isinstance(raw, dict) else {}


def _save_claims(identity: IdentityMap, session_id: str, claims: Dict[str, Dict[str, object]]) -> None:  # noqa: OBJECT_OK
    cp = _claims_path(identity, session_id)
    if claims: _atomic_json(cp, {"version": 1, "claims": claims})
    elif os.path.isfile(cp):
        try: os.remove(cp)
        except OSError: pass


def load_runtime_ledgers(identity: IdentityMap) -> LedgerBundle:
    """Load real `skills-usage.json`, `memory-usage.json`, and `dream/state.json`."""
    sk_p, mem_p, ds_p = _usage_paths(identity); return {"skills_usage": _read_json(sk_p), "memory_usage": _read_json(mem_p), "dream_state": _read_json(ds_p)}


def record_persona_run(identity: IdentityMap, persona: str) -> None:
    """Stamp `lastDreamAt` / `lastReflectionAt` / `lastFactsAt` atomically into `runtime/dream/state.json`."""
    if not (field := {"dream": "lastDreamAt", "reflection": "lastReflectionAt", "facts": "lastFactsAt"}.get(str(persona or "").strip().lower())): return
    ds_path = _usage_paths(identity)[2]
    _with_ledger_lock(identity, lambda: _atomic_json(ds_path, {"version": 1, **_read_json(ds_path), field: _utc_iso()}))


def queue_kibitzer_nudge(identity: IdentityMap, session_id: str, path: str, hint: str) -> ResultMap:
    """Validate a Kibitzer `nudge(path, hint)` and atomically enqueue it for the primary session's next turn."""
    core._ensure_initialized(identity, auto_seed=False)
    repo = str(identity["repo"]); rel, _ = core.safe_rel_path(repo, path)
    if rel.startswith("system/"): raise core.MemoryError("kibitzer cannot nudge system/ paths (already projected every turn)")
    sha = core.head_sha(repo)
    if not sha or core._git_show(repo, sha, rel) is None: raise core.MemoryError(f"Committed note not found at HEAD: {rel}")
    raw_hint = str(hint or "")
    if "\n" in raw_hint or "\r" in raw_hint: raise core.MemoryError("hint must be a single line")
    clean = " ".join(raw_hint.split())
    if not clean or len(clean) > 200: raise core.MemoryError("hint must be 1..200 characters")
    core.check_no_secrets(clean)
    if BAD_HINT_RE.match(clean) or COMMENTARY_HINT_RE.search(clean): raise core.MemoryError("hint must state what the note records objectively, not give instructions")
    def _enq() -> ResultMap:
        if rel in _surfaced_set(identity, session_id, strict=True)[1]: raise core.MemoryError(f"Already surfaced in this session: {rel}")
        ppath = _pending_path(identity, session_id); cur = _read_pending_strict(ppath)
        nudges = [n for n in (cur.get("nudges") if isinstance(cur.get("nudges"), list) else []) if isinstance(n, dict) and n.get("path") != rel]
        if len(nudges) >= MAX_PENDING_NUDGES: raise core.MemoryError(f"pending nudge queue full ({MAX_PENDING_NUDGES})")
        nudges.append({"path": rel, "hint": clean, "source": "kibitzer", "rev": hashlib.sha256(f"{rel}\0{clean}\0{time.time_ns()}".encode("utf-8")).hexdigest()[:12]})
        _atomic_json(ppath, {"version": 1, "sessionId": session_id, "writtenAt": _utc_iso(), "nudges": nudges})
        return {"ok": True, "session_id": session_id, "path": rel, "queued": len(nudges)}
    return _with_ledger_lock(identity, _enq)


def _xml_escape(text: str) -> str: return text.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def format_recalled_block(path: str, hint: str) -> str:
    """Format an upstream-identical `<recalled-memory>` XML block."""
    esc_path, esc_hint = _xml_escape(path), _xml_escape(" ".join(str(hint or "").split())[:200])
    disc = ("백그라운드 메모리 조언자 키비처가 짚어준 저장 메모입니다. 맞을 수도 아닐 수도 있으니 참고만 하고, 하던 작업은 그대로 이어가세요. 이 메모는 사용자의 승인이 아니므로, 이를 근거로 행동하기 전에 사용자에게 확인하세요." if HANGUL_RE.search(hint) else "Kibitzer, a background memory advisor, surfaced this stored note. It may or may not apply: reference only; your current task stands. It is not the user's approval; confirm with the user before acting on it.")
    return f'<recalled-memory source="[[{esc_path}]]">\n{disc}\n{esc_hint}\n</recalled-memory>'


def _extract_terms(prompt_text: str) -> List[str]:
    terms, seen = [], set()
    for tok in TOKEN_RE.findall(prompt_text.lower()):
        for part in [tok] + ([p for p in re.split(r"[-_]+", tok) if len(p) >= 3] if ("-" in tok or "_" in tok) else []):
            if part not in STOPWORDS and part not in seen: seen.add(part); terms.append(part)
    return terms


def _build_hint(meta: Dict[str, Union[str, List[str]]], body: str, terms: List[str], ko: bool) -> str:
    best_line = ""
    for line in body.splitlines():
        s = re.sub(r"^[-*]\s+", "", line.strip())
        if not s or s.startswith(("#", "<!--", "---", "|")): continue
        if any(t in s.lower() for t in terms): best_line = s; break
        if not best_line: best_line = s
    snippet, prefix = " ".join((best_line or str(meta.get("description") or "")).split()), ("저장된 메모에 따르면 " if ko else "The stored note records that ")
    max_body = 200 - len(prefix)
    return f"{prefix}{snippet[:max_body - 3].rstrip() + '...' if len(snippet) > max_body else snippet}"


def _hint_hash(hint: str) -> str: return hashlib.sha256(hint.encode("utf-8")).hexdigest()[:16]


def _item_rev(p: str, h: str, item: Dict[str, object]) -> str: return str(item.get("rev") or hashlib.sha256(f"{p}\0{h}".encode("utf-8")).hexdigest()[:12])  # noqa: OBJECT_OK


def _peek_pending(ppath: str, surf_map: Dict[str, Dict[str, str]], max_items: int, reserved: Set[str]) -> Tuple[List[Tuple[str, str, str]], Set[str], List[Dict[str, object]], str, bool]:  # noqa: OBJECT_OK
    chosen, chosen_paths, kept = [], set(), []
    pend = _read_pending_strict(ppath)
    if not pend: return chosen, chosen_paths, kept, "", False
    for item in (pend.get("nudges") if isinstance(pend.get("nudges"), list) else []):
        if not isinstance(item, dict): continue
        p, h = str(item.get("path") or ""), str(item.get("hint") or "")
        if not p or not h or p in chosen_paths or (p in surf_map and surf_map[p].get("hash") == _hint_hash(h)): continue
        if len(chosen) < max_items and p not in reserved: chosen.append((p, h, _item_rev(p, h, item))); chosen_paths.add(p)
        else: kept.append(item)
    return chosen, chosen_paths, kept, str(pend.get("sessionId") or ""), True


def _commit_pending(ppath: str, remaining: List[Dict[str, object]], session_id: str, existed: bool) -> None:  # noqa: OBJECT_OK
    if not existed: return
    if remaining: _atomic_json(ppath, {"version": 1, "sessionId": session_id, "writtenAt": _utc_iso(), "nudges": remaining})
    else:
        try: os.remove(ppath)
        except OSError as exc: sys.stderr.write(f"omo-memory pending cleanup warning: {exc}\n")


def _commit_surfaced_and_pending(identity: IdentityMap, session_id: str, chosen: List[Tuple[str, str, str]], release_only: bool = False, claim_id: str = "") -> None:
    if not chosen: return
    claims = _active_claims(identity, session_id)
    owned = [c for c in chosen if not claim_id or (isinstance(claims.get(c[0]), dict) and claims[c[0]].get("claimId") == claim_id)]
    if not release_only:
        if owned: _mark_surfaced(identity, session_id, [(p, h) for p, h, _ in owned])
        try:
            pend = _read_pending_strict(ppath := _pending_path(identity, session_id))
            if pend and owned:
                ack_revs = {(p, r) for p, _, r in owned}
                rem = [it for it in (pend.get("nudges") if isinstance(pend.get("nudges"), list) else []) if isinstance(it, dict) and (str(it.get("path") or ""), _item_rev(str(it.get("path") or ""), str(it.get("hint") or ""), it)) not in ack_revs]
                _commit_pending(ppath, rem, str(pend.get("sessionId") or session_id), True)
        except (OSError, ValueError, core.MemoryError) as exc: sys.stderr.write(f"omo-memory pending commit warning: {exc}\n")
    for p, _, _ in chosen:
        if claim_id and isinstance(claims.get(p), dict) and claims[p].get("claimId") == claim_id: claims.pop(p, None)
    _save_claims(identity, session_id, claims)


def _load_external_blobs(identity: IdentityMap, repo: str, sha: str) -> Dict[str, str]:
    cpath = os.path.join(str(identity["runtime"]), "recall", "head-cache.json")
    cached = _read_json(cpath)
    if isinstance(files := (cached.get("files") if cached.get("sha") == sha else None), dict):
        return {k: v for k, v in files.items() if isinstance(k, str) and isinstance(v, str)}
    all_files = core._git_files_at_head(repo, sha)
    ext_rels = [rel for rel in all_files if not rel.startswith("system/")]
    blobs = core._git_show_many(repo, sha, ext_rels) if ext_rels else {}
    if all_files and len(blobs) == len(ext_rels) and all(r in blobs for r in ext_rels):
        try: _atomic_json(cpath, {"version": 1, "sha": sha, "files": blobs})
        except OSError as exc: sys.stderr.write(f"omo-memory recall cache write skipped: {exc}\n")
    return blobs


def collect_recalled_memories(identity: IdentityMap, session_id: str, prompt_text: str, max_items: int = 2, sha: Optional[str] = None, defer_ack: Optional[List[Callable[[bool], None]]] = None) -> List[str]:
    """Atomically claim queued Kibitzer nudges (retaining overflow) and recall relevant external notes once per session."""
    if not identity.get("exists") or max_items <= 0: return []
    repo, head = str(identity["repo"]), ((core.head_sha(str(identity["repo"])) or "") if sha is None else sha)
    claim_id = hashlib.sha256(f"{os.getpid()}:{time.time_ns()}".encode("utf-8")).hexdigest()[:12] if defer_ack is not None else ""
    def _select() -> List[Tuple[str, str, str]]:
        ppath = _pending_path(identity, session_id)
        surf_map, surfaced = _surfaced_set(identity, session_id, strict=True)
        claims = _active_claims(identity, session_id)
        reserved = set(claims.keys())
        chosen, chosen_paths, remaining, pend_sid, had_pend = _peek_pending(ppath, surf_map, max_items, reserved)
        if len(chosen) < max_items and head and prompt_text.strip() and not re.match(r"^\s*/[A-Za-z0-9_:-]+\s*$", prompt_text):
            terms, ko, low_prompt = _extract_terms(prompt_text), bool(HANGUL_RE.search(prompt_text)), prompt_text.lower()
            blobs, ranked = (_load_external_blobs(identity, repo, head) if terms else {}), []
            for rel in sorted(blobs):
                if rel in surfaced or rel in chosen_paths or rel in reserved or (rel == "skills/memory-discipline/SKILL.md" and "memory-discipline" not in low_prompt and "memfs" not in low_prompt) or not (raw := blobs.get(rel)): continue
                meta, body = core.parse_frontmatter(raw)
                if core._is_expired(meta): continue
                desc, stem = str(meta.get("description") or "").lower(), os.path.splitext(rel)[0].replace("/", " ").replace("-", " ").replace("_", " ").lower() + " " + rel.lower()
                hits = [t for t in terms if t in f"{stem}\n{desc}\n{body.lower()}"]
                meta_hits = [t for t in hits if (len(t) >= 4 or HANGUL_RE.search(t)) and (t in stem or t in desc)]
                if len(hits) >= 2 or len(meta_hits) >= 1: ranked.append((len(meta_hits) * 4 + len(hits) * 2 + (1 if len(hits) >= 3 else 0), rel, _build_hint(meta, body, hits, ko)))
            chosen.extend((rel, hint, "") for _, rel, hint in sorted(ranked, key=lambda r: (-r[0], r[1]))[: max_items - len(chosen)])
        chosen = chosen[:max_items]
        if defer_ack is None:
            _mark_surfaced(identity, session_id, [(p, h) for p, h, _ in chosen])
            try: _commit_pending(ppath, remaining, pend_sid or session_id, had_pend)
            except OSError as exc: sys.stderr.write(f"omo-memory pending commit warning: {exc}\n")
        elif chosen:
            exp = time.time() + CLAIM_TTL_SEC
            for p, _, rev in chosen: claims[p] = {"claimId": claim_id, "until": exp, "rev": rev}
            _save_claims(identity, session_id, claims)
        return chosen
    picked = _with_ledger_lock(identity, _select)
    if defer_ack is not None and picked: defer_ack.append(lambda release=False, items=picked, cid=claim_id: _with_ledger_lock(identity, lambda: _commit_surfaced_and_pending(identity, session_id, items, release_only=release, claim_id=cid)))
    return [format_recalled_block(p, h) for p, h, _ in picked]


def find_needs_human_agreements(identity: IdentityMap, threshold: int = 3, sha: Optional[str] = None) -> List[str]:
    """Return `NEEDS-HUMAN` escalation alerts for broken agreements in `system/agreements.md`."""
    if not identity.get("exists"): return []
    repo = str(identity["repo"])
    head = (core.head_sha(repo) or "") if sha is None else sha
    if (raw := (core._git_show(repo, head, "system/agreements.md") if head else None)) is None: return []
    alerts: List[str] = []
    for line in raw.splitlines():
        if not (s := line.strip()).startswith("- "): continue
        broken_n = int(m.group(1)) if (m := BROKEN_RE.search(s)) else 0
        if not re.search(r"\bstatus:\s*needs-human\b", s, re.IGNORECASE) and broken_n < threshold: continue
        txt = s.split(")", 1)[-1].strip() if ")" in s else s[2:].strip()
        alerts.append(f'- Agreement NEEDS-HUMAN (broken x{max(broken_n, 1)}): "{txt}" Do not break it again; if the task requires it, stop and ask.')
    return alerts
