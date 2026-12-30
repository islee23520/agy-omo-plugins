#!/usr/bin/env python3
"""Swarm x Dynamic Workflow (agy-dag / run_workflow) superset schema & orchestration mirror."""
from __future__ import annotations

import contextlib, datetime, hashlib, json, os, re, tempfile, threading, time  # noqa: E401
from typing import Dict, Final, Iterator, List, Mapping, Optional, Tuple, Union

SCHEMA_VERSION: Final[int] = 1
VALID_MODES: Final[Tuple[str, ...]] = ("agent", "hc_lane", "swarm_group")
VALID_KINDS: Final[Tuple[str, ...]] = ("dag", "swarm", "hybrid")
BOARD_TAIL_LIMIT: Final[int] = 30
BOARD_TEXT_MAX: Final[int] = 280
MAX_SWARM_BATCH: Final[int] = 32
_VALID_ID_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
_LOCK_OWNERS: Dict[str, Tuple[int, int, str]] = {}
_PENDING_RELEASES: Dict[str, Tuple[int, int, str]] = {}
_PATH_LOCKS: Dict[str, threading.Lock] = {}
_LOCK_GUARD = threading.Lock()

JsonVal = Union[None, bool, int, float, str, list, dict]
JsonMap = Dict[str, JsonVal]


class OrchestrationError(ValueError):
    """Raised when an orchestration graph mutation receives an invalid node reference."""


def utc_now() -> str: return datetime.datetime.now(datetime.timezone.utc).isoformat()


def normalize_mode(raw: Optional[str]) -> str:
    val = str(raw or "").strip().lower()
    return "swarm_group" if val in ("swarm", "swarm_group", "swarm-group") else ("hc_lane" if val in ("hc", "hc_lane", "hc-lane") else "agent")


def _num(val: JsonVal) -> Optional[float]: return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None
def normalize_budget(raw: Optional[Mapping[str, JsonVal]]) -> JsonMap:
    src = raw if isinstance(raw, Mapping) else {}
    tok, mtok, el, msec = _num(src.get("tokens_used")), _num(src.get("max_tokens")), _num(src.get("elapsed_seconds")), _num(src.get("max_seconds"))
    return {"tokens_used": int(tok) if tok is not None and tok > 0 else 0, "max_tokens": int(mtok) if mtok is not None and int(mtok) > 0 else None, "elapsed_seconds": round(max(0.0, el), 3) if el is not None else 0.0, "max_seconds": int(msec) if msec is not None and int(msec) > 0 else None}


def compute_counts(nodes: Mapping[str, JsonVal]) -> Dict[str, int]:
    c = {"total": 0, "completed": 0, "running": 0, "pending": 0, "failed": 0, "skipped": 0, "other": 0}
    for e in nodes.values():
        if isinstance(e, Mapping): c["total"] += 1; st = str(e.get("status") or "other").lower(); c[st if st in ("completed", "running", "pending", "failed", "skipped") else "other"] += 1
    return c


def norm_board_entry(raw: Mapping[str, JsonVal]) -> JsonMap:
    ch, k = str(raw.get("channel") or "#default").strip(), str(raw.get("kind") or "post").strip().lower()
    return {"ts": str(raw.get("ts") or utc_now()), "sender": str(raw.get("sender") or "coordinator").strip()[:48] or "coordinator", "channel": (("#" + ch) if ch and not ch.startswith("#") else (ch or "#default"))[:48], "kind": k if k in ("post", "mention", "fork", "verifier", "system") else "post", "text": " ".join(str(raw.get("text") or "").split())[:BOARD_TEXT_MAX]}


def derive_kind(nodes: Mapping[str, JsonVal], board_tail: List[JsonMap], explicit: str = "") -> str:
    exp, has_dag = str(explicit or "").strip().lower(), False
    has_swarm = any(str(e.get("kind") or "") in ("post", "mention", "fork", "verifier") for e in board_tail if isinstance(e, Mapping))
    for entry in nodes.values():
        if isinstance(entry, Mapping):
            mode, is_wf = normalize_mode(str(entry.get("mode") or "")), (str(entry.get("source") or "") == "workflow")
            has_swarm = has_swarm or mode == "swarm_group" or bool(entry.get("fork_of") or entry.get("verifier_for") or (entry.get("dynamic") and not is_wf))
            has_dag = has_dag or mode in ("agent", "hc_lane") or bool(entry.get("deps")) or (isinstance(entry.get("wave"), int) and int(entry["wave"]) > 1)
    return "hybrid" if (has_swarm and has_dag) else ("swarm" if has_swarm else (exp if exp in VALID_KINDS else "dag"))


def derive_status(nodes: Mapping[str, JsonVal], current: str = "", budget_exceeded: bool = False) -> str:
    cur, c = str(current or "").strip().lower(), compute_counts(nodes)
    if cur in ("paused", "superseded", "cancelled", "canceled"): return cur
    if budget_exceeded or c["failed"] > 0: return "failed" if (budget_exceeded or c["running"] == 0) else "running"
    return "running" if c["running"] > 0 else (("completed" if (c["completed"] + c["skipped"]) >= c["total"] else "pending") if c["total"] > 0 else (cur if cur in ("pending", "running", "completed", "failed", "paused") else "pending"))


def enrich_run_doc(doc: JsonMap) -> JsonMap:
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
    doc["nodes"] = nodes
    for raw in nodes.values():
        if isinstance(raw, dict):
            deps = raw.get("deps") if isinstance(raw.get("deps"), list) else raw.get("dependsOn")
            if isinstance(deps, list): raw["deps"] = [str(d) for d in deps if str(d).strip()]
            raw["mode"] = normalize_mode(str(raw.get("mode") or "")); raw.setdefault("cached", False)
    raw_tail = doc.get("board_tail")
    tail = [norm_board_entry(e) for e in raw_tail if isinstance(e, Mapping)][-BOARD_TAIL_LIMIT:] if isinstance(raw_tail, list) else []
    doc["schemaVersion"], doc["board_tail"] = SCHEMA_VERSION, tail
    doc["budget"], doc["counts"] = normalize_budget(doc.get("budget") if isinstance(doc.get("budget"), Mapping) else None), compute_counts(nodes)
    doc["kind"], doc["status"], doc["phase"] = derive_kind(nodes, tail, str(doc.get("kind") or "")), derive_status(nodes, str(doc.get("status") or ""), budget_exceeded=bool(doc.get("budget_exceeded"))), str(doc.get("phase") or "")
    return doc


def surface_orchestration_path(conv_id: str) -> Optional[str]:
    cid, override = str(conv_id or "").strip(), os.environ.get("OMO_SURFACE_BASE", "").strip()
    if not cid or (os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not override): return None
    return os.path.join(override or os.path.join(tempfile.gettempdir(), "omo-native-surface"), hashlib.sha256(cid.encode("utf-8", errors="replace")).hexdigest()[:24], "orchestration.json")


def atomic_write_text(path: str, text: str, mode: int = 0o600) -> None:
    """Atomically write UTF-8 text via an exclusive unique sibling temp file with Windows lock retry."""
    raw, parent = text.encode("utf-8"), os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=(0o700 if mode == 0o600 else 0o755), exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=parent); replaced = False
    try:
        with os.fdopen(fd, "wb") as fh: fh.write(raw)
        for attempt in range(5):
            try: os.replace(tmp, path); replaced = True; return
            except OSError as exc:
                if os.name == "nt" and isinstance(exc, PermissionError) and attempt < 4: time.sleep(0.02 * (attempt + 1)); continue
                raise
    finally:
        if not replaced and os.path.exists(tmp): os.remove(tmp)


def _atomic_write_0600(path: str, payload: Mapping[str, JsonVal]) -> None: atomic_write_text(path, json.dumps(dict(payload), indent=2, ensure_ascii=False) + "\n", mode=0o600)


def _read_lock_owner_checked(lock_path: str) -> Tuple[str, Optional[JsonMap]]:
    try:
        with open(os.path.join(lock_path, "owner.json"), "r", encoding="utf-8") as fh: return ("ok", m) if isinstance(m := json.load(fh), dict) else ("error", None)
    except FileNotFoundError: return "absent", None
    except (OSError, ValueError, UnicodeDecodeError): return "error", None


def _read_lock_owner(lock_path: str) -> Optional[JsonMap]: return _read_lock_owner_checked(lock_path)[1]


def _safe_rm(path: str, dfd: Optional[int] = None) -> None:
    try: (os.unlink(path, dir_fd=dfd) if dfd is not None else os.remove(path))
    except OSError: pass


def _rm_lock_dir(path: str) -> None:
    try:
        for name in os.listdir(path):
            if name in ("owner.json", "owner.tmp") or (name.startswith("owner.") and name.endswith(".tmp")): _safe_rm(os.path.join(path, name))
        os.rmdir(path)
    except OSError: pass


def _os_lock_fd(fd: int, unlock: bool = False) -> None:
    if os.name == "nt":
        import msvcrt  # noqa: PLC0415
        os.lseek(fd, 0, os.SEEK_SET); msvcrt.locking(fd, msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl  # noqa: PLC0415
        fcntl.flock(fd, fcntl.LOCK_UN if unlock else (fcntl.LOCK_EX | fcntl.LOCK_NB))


@contextlib.contextmanager
def _ctl_lock(lock_path: str, deadline: float) -> Iterator[bool]:
    key = os.path.abspath(lock_path)
    with _LOCK_GUARD: tlock = _PATH_LOCKS.setdefault(key, threading.Lock())
    if not tlock.acquire(timeout=max(0.01, deadline - time.monotonic())): yield False; return
    fd, locked_os = None, False
    try:
        os.makedirs(os.path.dirname(key), mode=0o700, exist_ok=True); fd = os.open(f"{key}.ctl", os.O_CREAT | os.O_RDWR, 0o600)
        while True:
            try: _os_lock_fd(fd, unlock=False); locked_os = True; break
            except OSError:
                if time.monotonic() >= deadline: yield False; return
                time.sleep(0.005)
        yield True
    except OSError: yield False
    finally:
        if fd is not None:
            if locked_os:
                try: _os_lock_fd(fd, unlock=True)
                except OSError: pass
            try: os.close(fd)
            except OSError: pass
        tlock.release()


def _reclaim_stale_locked(lock_path: str, stale_sec: float = 30.0) -> bool:
    try: st0 = os.stat(lock_path)
    except OSError: return False
    age, (ost, meta) = (time.time() - st0.st_mtime), _read_lock_owner_checked(lock_path)
    if ost == "error": return False
    if ost == "ok":
        pid, tok = (meta.get("pid") if isinstance(meta, dict) else None), (meta.get("token") if isinstance(meta, dict) else None)
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or pid > 0x7FFFFFFF or not isinstance(tok, str) or not tok.strip() or pid == os.getpid() or age < 1.0 or __import__("proc_liveness").is_pid_alive(pid): return False
    elif age < stale_sec: return False
    _rm_lock_dir(lock_path); return not os.path.exists(lock_path)


def _try_reclaim_stale_lock(lock_path: str, stale_sec: float = 30.0) -> bool:
    with _ctl_lock(lock_path, time.monotonic() + 1.0) as ok: return _reclaim_stale_locked(lock_path, stale_sec=stale_sec) if ok else False


def _write_owner_locked(lock_path: str, tok: str, key: str) -> bool:
    tmp_p, dst_p = os.path.join(lock_path, f"owner.{tok}.tmp"), os.path.join(lock_path, "owner.json")
    try:
        raw = json.dumps({"pid": os.getpid(), "tid": threading.get_ident(), "token": tok, "ts": time.time()}).encode("utf-8")
        with os.fdopen(os.open(tmp_p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as fh: fh.write(raw)
        os.replace(tmp_p, dst_p)
        with _LOCK_GUARD: _LOCK_OWNERS[key] = (os.getpid(), threading.get_ident(), tok)
        return True
    except OSError: _rm_lock_dir(lock_path); return False


def _drain_pending_release_locked(lock_path: str, key: str) -> None:
    with _LOCK_GUARD: pend = _PENDING_RELEASES.get(key)
    if not pend: return
    ost, meta = _read_lock_owner_checked(lock_path)
    if ost == "ok" and meta is not None and str(meta.get("token") or "") == pend[2]: _rm_lock_dir(lock_path)
    if not os.path.exists(lock_path) or (ost == "ok" and meta is not None and str(meta.get("token") or "") != pend[2]):
        with _LOCK_GUARD:
            if _PENDING_RELEASES.get(key) == pend: _PENDING_RELEASES.pop(key, None)
            if _LOCK_OWNERS.get(key) == pend: _LOCK_OWNERS.pop(key, None)


def acquire_lock_dir(lock_path: str, timeout: float = 2.0, stale_sec: float = 30.0) -> bool:
    key, deadline, tok = os.path.abspath(lock_path), time.monotonic() + max(0.05, timeout), os.urandom(8).hex()
    try: os.makedirs(os.path.dirname(key), mode=0o700, exist_ok=True)
    except OSError: return False
    while True:
        with _ctl_lock(lock_path, deadline) as got_ctl:
            if not got_ctl: return False
            _drain_pending_release_locked(lock_path, key)
            try: os.mkdir(lock_path, 0o700)
            except FileExistsError:
                if _reclaim_stale_locked(lock_path, stale_sec=stale_sec):
                    try: os.mkdir(lock_path, 0o700); return _write_owner_locked(lock_path, tok, key)
                    except OSError: pass
            except OSError: return False
            else: return _write_owner_locked(lock_path, tok, key)
        if time.monotonic() >= deadline: return False
        time.sleep(0.02)


def release_lock_dir(lock_path: str) -> None:
    key, pid, tid = os.path.abspath(lock_path), os.getpid(), threading.get_ident()
    with _LOCK_GUARD:
        if not (owned := _LOCK_OWNERS.get(key)) or owned[0] != pid or owned[1] != tid: return
        tok = owned[2]; _PENDING_RELEASES[key] = owned
    with _ctl_lock(lock_path, time.monotonic() + 3.0) as ok:
        if ok: _drain_pending_release_locked(lock_path, key)


def read_prev_mirror_checked(path: str) -> Tuple[str, Optional[JsonMap]]:
    """Read existing mirror once under lock; distinguish 'ok', 'absent', 'corrupt', and 'error'."""
    try:
        with open(path, "r", encoding="utf-8") as fh: prev = json.load(fh)
        return ("ok", prev) if isinstance(prev, dict) else ("corrupt", None)
    except FileNotFoundError: return "absent", None
    except (ValueError, UnicodeDecodeError): return "corrupt", None
    except OSError: return "error", None


_UNSET_PREV: Final[object] = object()  # noqa: OBJECT_OK


def _merge_concurrent_mirror(prev: Optional[JsonMap], doc: JsonMap, cid: str) -> JsonMap:
    if not isinstance(prev, dict): return doc
    prev_k, doc_k = str(prev.get("key") or ""), str(doc.get("key") or "")
    same_family, merged, raw_rem = ((prev_k == doc_k) or bool(prev.get("synthetic"))), dict(doc), doc.get("removed_nodes")
    rem_map: Dict[str, str] = {str(k): str(v) for k, v in raw_rem.items()} if isinstance(raw_rem, Mapping) else {str(x): "9999" for x in (raw_rem or []) if str(x)}
    mnodes = dict(doc.get("nodes") or {}) if isinstance(doc.get("nodes"), dict) else {}
    if isinstance(prev.get("nodes"), dict): __import__("orchestration_focus").merge_prev_live_nodes(prev["nodes"], mnodes, rem_map, prev_k == doc_k, target_key=doc_k, target_synthetic=bool(doc.get("synthetic")))
    merged["nodes"] = mnodes
    p_seen = [str(x) for x in (prev.get("seen_wf_ids") or []) if str(x)] if isinstance(prev.get("seen_wf_ids"), list) else []
    d_seen = [str(x) for x in (doc.get("seen_wf_ids") or []) if str(x)] if isinstance(doc.get("seen_wf_ids"), list) else []
    if p_seen or d_seen: merged["seen_wf_ids"] = list(reversed(dict.fromkeys(reversed([*p_seen, *d_seen]))))[-32:]
    if same_family:
        seen, mtail = set(), []
        for ev in (*(prev.get("board_tail") or []), *(doc.get("board_tail") or [])):
            if isinstance(ev, Mapping):
                ne = norm_board_entry(ev); sig = (ne["ts"], ne["sender"], ne["channel"], ne["kind"], ne["text"])
                if sig not in seen: seen.add(sig); mtail.append(ne)
        mtail.sort(key=lambda item: str(item.get("ts") or "")); merged["board_tail"] = mtail[-BOARD_TAIL_LIMIT:]
    return enrich_run_doc(merged)


def mirror_orchestration(doc: JsonMap, merge_existing: bool = True, locked: bool = False, prev_doc: object = _UNSET_PREV) -> Optional[str]:  # noqa: OBJECT_OK
    """Atomically mirror enriched orchestration state to `orchestration.json` with lock serialization."""
    enriched = enrich_run_doc(doc); cid = str(enriched.get("conv_id") or enriched.get("conversation_id") or "").strip(); path = surface_orchestration_path(cid)
    if not path or not (locked or acquire_lock_dir(path + ".lock")): return None
    try:
        if prev_doc is _UNSET_PREV:
            prev_status, prev = read_prev_mirror_checked(path)
            if prev_status == "error": return None
        else: prev = prev_doc if isinstance(prev_doc, dict) else None
        payload = _merge_concurrent_mirror(prev, enriched, cid) if merge_existing else enriched
        __import__("orchestration_focus").stamp_focus_envelope(payload, prev_doc=prev); _atomic_write_0600(path, payload); return path
    except OSError: return None
    finally:
        if not locked: release_lock_dir(path + ".lock")


def append_board_event(doc: JsonMap, sender: str, text: str, channel: str = "#default", kind: str = "post") -> JsonMap:
    """Append a bounded board event (`post|mention|fork|verifier|system`) to `board_tail`."""
    ev = norm_board_entry({"ts": utc_now(), "sender": sender, "channel": channel, "kind": kind, "text": text})
    doc["board_tail"] = ((doc["board_tail"] if isinstance(doc.get("board_tail"), list) else []) + [ev])[-BOARD_TAIL_LIMIT:]; return ev


def add_dynamic_node(doc: JsonMap, node_id: str, route: str = "", model: str = "", mode: str = "agent", deps: Optional[List[str]] = None, wave: Optional[int] = None, channel: str = "", fork_of: Optional[str] = None, verifier_for: Optional[List[str]] = None, lane_address: str = "", conversation_id: str = "", status: str = "pending", source: str = "", allow_overwrite: bool = False) -> JsonMap:
    """Add a dynamically spawned/forked/verifier node into the active orchestration journal."""
    if not _VALID_ID_RE.match(nid := str(node_id or "").strip()): raise OrchestrationError(f"invalid node id: {node_id!r}")
    now, nodes = utc_now(), (doc["nodes"] if isinstance(doc.get("nodes"), dict) else {})
    doc["nodes"] = nodes
    if not allow_overwrite and nid in nodes: raise OrchestrationError(f"node already exists: {nid}")
    ch = (channel if channel.startswith("#") else f"#{channel}") if channel else ""
    entry: JsonMap = {"status": str(status or "pending"), "route": str(route or ""), "model": str(model or ""), "mode": normalize_mode(mode), "wave": wave, "deps": [str(d) for d in (deps or []) if str(d).strip()], "cached": False, "dynamic": True, "created_at": now, "updated_at": now, **({"started_at": now} if status == "running" else {}), **({"channel": ch} if ch else {}), **({"fork_of": str(fork_of)} if fork_of else {}), **({"verifier_for": [str(v) for v in verifier_for if str(v).strip()]} if verifier_for else {}), **({"lane_address": str(lane_address)} if lane_address else {}), **({"conversation_id": str(conversation_id)} if conversation_id else {}), **({"source": str(source)} if source else {})}
    nodes[nid] = entry; append_board_event(doc, "coordinator", f"forked {nid} from {fork_of}" if fork_of else (f"added verifier {nid} for {','.join(verifier_for)}" if verifier_for else f"spawned {nid} ({entry['mode']})"), channel=ch or "#default", kind="fork" if fork_of else ("verifier" if verifier_for else "system"))
    return entry


def fork_node(doc: JsonMap, source_id: str, new_id: str, channel: str = "", route: str = "", model: str = "", mode: str = "") -> JsonMap:
    """Fork an existing node's metadata into a new unique dynamic node linked via `fork_of`."""
    src_id, dst_id = str(source_id or "").strip(), str(new_id or "").strip()
    if not _VALID_ID_RE.match(dst_id) or dst_id == src_id: raise OrchestrationError(f"invalid fork target: {new_id!r}")
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
    if not isinstance(src := nodes.get(src_id), dict): raise OrchestrationError(f"source node not found: {src_id}")
    if dst_id in nodes: raise OrchestrationError(f"fork target already exists: {dst_id}")
    return add_dynamic_node(doc, dst_id, route=route or str(src.get("route") or ""), model=model or str(src.get("model") or ""), mode=mode or str(src.get("mode") or "agent"), deps=list(src.get("deps") or []), wave=src.get("wave") if isinstance(src.get("wave"), int) else None, channel=channel or str(src.get("channel") or "#default"), fork_of=src_id)


def update_budget(doc: JsonMap, tokens_delta: int = 0, elapsed_seconds: Optional[float] = None, max_tokens: Optional[int] = None, max_seconds: Optional[int] = None) -> JsonMap:
    b = normalize_budget(doc.get("budget") if isinstance(doc.get("budget"), Mapping) else None)
    b["tokens_used"] = max(0, int(b["tokens_used"]) + int(tokens_delta)) if tokens_delta else b["tokens_used"]
    if elapsed_seconds is not None: b["elapsed_seconds"] = round(max(0.0, float(elapsed_seconds)), 3)
    if max_tokens is not None and int(max_tokens) > 0: b["max_tokens"] = int(max_tokens)
    if max_seconds is not None and int(max_seconds) > 0: b["max_seconds"] = int(max_seconds)
    doc["budget"] = b; return b


def check_budget(doc: JsonMap) -> Optional[str]:
    b = normalize_budget(doc.get("budget") if isinstance(doc.get("budget"), Mapping) else None)
    mtok, msec = b.get("max_tokens"), b.get("max_seconds")
    if isinstance(mtok, int) and int(b["tokens_used"]) > mtok: return f"budget exceeded: tokens_used ({b['tokens_used']}) > max_tokens ({mtok})"
    return f"budget exceeded: elapsed_seconds ({b['elapsed_seconds']:.1f}s) > max_seconds ({msec}s)" if (isinstance(msec, int) and float(b["elapsed_seconds"]) > float(msec)) else None
