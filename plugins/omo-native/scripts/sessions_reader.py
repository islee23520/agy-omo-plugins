#!/usr/bin/env python3
"""Clean-room read-only session & transcript reader for the 6 core coding harnesses."""
from __future__ import annotations

import glob, json, os, shutil, sqlite3, subprocess, sys, urllib.parse  # noqa: E401
from datetime import datetime, timezone
from typing import Dict, Final, List, Optional, Sequence, Set, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

import log_redactor  # noqa: E402

CORE_SOURCES: Final[Tuple[str, ...]] = ("agy", "codex", "claude", "opencode", "hc", "fap-drivers")
MAX_SLICE_BYTES: Final[int] = 262144
JsonDict = Dict[str, object]  # noqa: OBJECT_OK


def _home() -> str: return os.path.expanduser("~")
def _agy_root() -> str: return os.environ.get("AGY_DATA_DIR") or os.environ.get("ANTIGRAVITY_CLI_DIR") or os.path.join(_home(), ".gemini", "antigravity-cli")
def _codex_root() -> str: return os.environ.get("CODEX_HOME") or os.path.join(_home(), ".codex")
def _fap_threads_dir() -> str: return os.environ.get("FAP_THREADS_DIR") or os.path.join(os.environ.get("FAP_STATE_DIR") or os.path.join(_home(), ".local", "state", "fap-drivers"), "threads")
def _opencode_db_path() -> str:
    d = os.environ.get("OPENCODE_HOME", "").strip()
    return (d if d.endswith(".db") else os.path.join(d, "opencode.db")) if d else os.path.join(_home(), ".local", "share", "opencode", "opencode.db")


def _claude_roots() -> List[str]:
    env_dir = os.environ.get("CLAUDE_HOME") or os.environ.get("CLAUDE_CONFIG_DIR")
    if env_dir: return [env_dir]
    roots = [os.path.join(_home(), ".claude")]
    if os.name == "nt" and os.environ.get("APPDATA", "").strip(): roots.append(os.path.join(os.environ["APPDATA"].strip(), "Claude"))
    return roots


def _hc_bin() -> Optional[str]:
    if "HC_BIN" not in os.environ: return shutil.which("hc")
    val = os.environ["HC_BIN"].strip()
    return val if (val and os.path.isfile(val)) else None


def _sqlite_ro_uri(path: str) -> str:
    norm = os.path.abspath(path).replace("\\", "/")
    return "file:" + urllib.parse.quote(norm if norm.startswith("/") else "/" + norm, safe="/:") + "?mode=ro"


def query_sqlite_ro(path: str, sql: str, params: Sequence[object] = ()) -> List[JsonDict]:  # noqa: OBJECT_OK
    """Execute a read-only SQLite query (`?mode=ro`, 0.5s timeout) without creating WAL."""
    if not path or not os.path.isfile(path): return []
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(_sqlite_ro_uri(path), uri=True, timeout=0.5)
        conn.row_factory = sqlite3.Row
        return [dict(row) for row in conn.execute(sql, tuple(params)).fetchall()]
    except (sqlite3.Error, OSError): return []
    finally:
        if conn is not None:
            try: conn.close()
            except sqlite3.Error: conn = None


def _table_columns(path: str, table: str) -> Set[str]:
    return {str(r.get("name") or "") for r in query_sqlite_ro(path, f"PRAGMA table_info({table})") if r.get("name")}


def _select_existing(path: str, table: str, cols: Sequence[str], required: str) -> List[JsonDict]:
    present = _table_columns(path, table)
    wanted = [c for c in cols if c in present]
    return query_sqlite_ro(path, f"SELECT {', '.join(wanted)} FROM {table}") if required in wanted else []


def _norm_ts(raw: object) -> Tuple[str, float]:  # noqa: OBJECT_OK
    if raw is None or raw == "": return "", 0.0
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        sec = float(raw) / 1000.0 if float(raw) > 1e11 else float(raw)
        try: return datetime.fromtimestamp(sec, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), sec
        except (OverflowError, OSError, ValueError): return str(raw), 0.0
    text = str(raw).strip()
    if not text: return "", 0.0
    try: return _norm_ts(float(text))
    except ValueError: iso = text.replace(" ", "T")
    iso = (iso[:-1] + "+00:00") if iso.endswith("Z") else iso
    try:
        dt = datetime.fromisoformat(iso)
        dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ"), dt.timestamp()
    except ValueError: return text, 0.0


def _trim_utf8_tail(data: bytes) -> bytes:
    n, idx = len(data), len(data) - 1
    scan = max(0, n - 4)
    while idx >= scan and (data[idx] & 0xC0) == 0x80: idx -= 1
    if n == 0 or idx < scan: return data
    b = data[idx]
    need = 1 if b < 0x80 else (2 if (b & 0xE0) == 0xC0 else (3 if (b & 0xF0) == 0xE0 else (4 if (b & 0xF8) == 0xF0 else 1)))
    return data[:idx] if (n - idx < need and idx > 0) else data


def _skip_utf8_head(data: bytes) -> int:
    cut, lim = 0, min(len(data), 4)
    while cut < lim and (data[cut] & 0xC0) == 0x80: cut += 1
    return cut if cut < len(data) else 0


def _finalize_slice(raw: bytes, total: int, start: int, off: int, from_end: bool) -> JsonDict:
    if total == 0 or not raw:
        return {"ok": True, "fromEnd": bool(from_end), "offset": off if from_end else min(off, total), "nextOffset": total, "totalBytes": total, "hasMore": False, "content": ""}
    if from_end:
        nl = raw.find(b"\n") if start > 0 else -1
        cut = ((nl + 1) if (nl != -1 and nl + 1 < len(raw)) else _skip_utf8_head(raw)) if start > 0 else 0
        actual_start, chunk = start + cut, _trim_utf8_tail(raw[cut:])
        return {"ok": True, "fromEnd": True, "offset": off, "nextOffset": total - actual_start, "totalBytes": total, "hasMore": actual_start > 0, "content": log_redactor.redact_text(chunk.decode("utf-8", errors="replace"))}
    lead = _skip_utf8_head(raw) if start > 0 else 0
    chunk = raw[lead:]
    if start + len(raw) < total:
        nl = chunk.rfind(b"\n")
        chunk = chunk[:nl + 1] if nl != -1 else _trim_utf8_tail(chunk)
    next_off = start + lead + len(chunk)
    next_off = min(total, start + len(raw)) if next_off <= start else next_off
    return {"ok": True, "fromEnd": False, "offset": start, "nextOffset": next_off, "totalBytes": total, "hasMore": next_off < total, "content": log_redactor.redact_text(chunk.decode("utf-8", errors="replace"))}


def slice_utf8_bytes(data: bytes, from_end: bool = True, offset: int = 0, max_bytes: int = 32768) -> JsonDict:
    """Slice UTF-8 bytes from head or tail with multibyte/line alignment and secret redaction."""
    total, limit, off = len(data), max(1, min(int(max_bytes), MAX_SLICE_BYTES)), max(0, int(offset))
    end_pos = max(0, total - off)
    start, end = (max(0, end_pos - limit), end_pos) if from_end else (min(off, total), min(total, min(off, total) + limit))
    return _finalize_slice(data[start:end], total, start, off, bool(from_end))


def read_transcript_slice(path: str, from_end: bool = True, offset: int = 0, max_bytes: int = 32768) -> JsonDict:
    """Read a multibyte-safe UTF-8 slice from a transcript file and redact secrets."""
    if not path or not os.path.isfile(path): return {"ok": False, "error": f"Transcript file not found: {path}"}
    try:
        total, limit, off = os.path.getsize(path), max(1, min(int(max_bytes), MAX_SLICE_BYTES)), max(0, int(offset))
        end_pos = max(0, total - off)
        start, length = (max(0, end_pos - limit), end_pos - max(0, end_pos - limit)) if from_end else (min(off, total), limit)
        with open(path, "rb") as fh:
            fh.seek(start)
            raw = fh.read(max(0, length))
        return _finalize_slice(raw, total, start, off, bool(from_end))
    except OSError as exc: return {"ok": False, "error": f"Failed to read transcript: {exc}"}


def _first_workspace(raw: object) -> str:  # noqa: OBJECT_OK
    text = str(raw or "").strip()
    if text.startswith("["):
        try:
            arr = json.loads(text)
            if isinstance(arr, list) and arr: text = str(arr[0])
        except ValueError: text = text
    return text[7:] if text.startswith("file://") else text


def _make_record(source: str, sid: str, title: str, preview: str, cwd: str, status: str, updated_raw: object, tpath: str = "", has_t: bool = False) -> JsonDict:  # noqa: OBJECT_OK
    ts_iso, ts_num = _norm_ts(updated_raw)
    resolved = tpath if (tpath and os.path.isfile(tpath)) else ""
    return {"id": sid, "source": source, "title": title[:400], "preview": preview[:480], "cwd": cwd, "status": status, "updatedAt": ts_iso, "_sortTs": ts_num, "_transcriptPath": resolved, "hasTranscript": bool(resolved or has_t)}


def _scan_agy() -> Tuple[bool, List[JsonDict]]:
    root = _agy_root()
    db_path, brain_dir = os.path.join(root, "conversation_summaries.db"), os.path.join(root, "brain")
    if not (os.path.isfile(db_path) or os.path.isdir(brain_dir)): return False, []
    out, seen = [], set()
    for row in _select_existing(db_path, "conversation_summaries", ("conversation_id", "title", "preview", "last_modified_time", "workspace_uris", "status"), "conversation_id"):
        cid = str(row.get("conversation_id") or "").strip()
        if not cid or cid in seen: continue
        seen.add(cid)
        tpath = os.path.join(brain_dir, cid, ".system_generated", "logs", "transcript.jsonl")
        tpath = tpath if os.path.isfile(tpath) else os.path.join(brain_dir, cid, "transcript.jsonl")
        out.append(_make_record("agy", cid, str(row.get("title") or cid), str(row.get("preview") or ""), _first_workspace(row.get("workspace_uris")), str(row.get("status") or ""), row.get("last_modified_time"), tpath))
    for tpath in glob.glob(os.path.join(brain_dir, "*", ".system_generated", "logs", "transcript.jsonl")):
        cid = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(tpath))))
        if cid and cid not in seen:
            seen.add(cid); out.append(_make_record("agy", cid, cid, "", "", "", os.path.getmtime(tpath), tpath))
    return True, out


def _scan_codex() -> Tuple[bool, List[JsonDict]]:
    root = _codex_root()
    dbs = sorted(glob.glob(os.path.join(root, "state_*.sqlite")), reverse=True)
    if os.path.isfile(os.path.join(root, "state.sqlite")): dbs.append(os.path.join(root, "state.sqlite"))
    rollouts = glob.glob(os.path.join(root, "sessions", "**", "rollout-*.jsonl"), recursive=True)
    if not dbs and not rollouts: return False, []
    out, seen, used_paths = [], set(), set()
    for db_path in dbs:
        for row in _select_existing(db_path, "threads", ("id", "rollout_path", "updated_at", "created_at", "cwd", "title", "preview", "first_user_message"), "id"):
            tid = str(row.get("id") or "").strip()
            if not tid or tid in seen: continue
            seen.add(tid)
            rpath = str(row.get("rollout_path") or "")
            if not os.path.isfile(rpath): rpath = next((p for p in rollouts if tid in os.path.basename(p)), "")
            if rpath: used_paths.add(os.path.abspath(rpath))
            out.append(_make_record("codex", tid, str(row.get("title") or tid), str(row.get("preview") or row.get("first_user_message") or ""), str(row.get("cwd") or ""), "", row.get("updated_at") or row.get("created_at"), rpath))
    for rpath in rollouts:
        if os.path.abspath(rpath) in used_paths: continue
        stem = os.path.splitext(os.path.basename(rpath))[0]
        if stem not in seen:
            seen.add(stem); out.append(_make_record("codex", stem, stem, "", "", "", os.path.getmtime(rpath), rpath))
    return True, out


def _extract_claude_meta(path: str) -> JsonDict:
    stem = os.path.splitext(os.path.basename(path))[0]
    sid, cwd, title, ts_val = stem, "", "", None
    try:
        with open(path, "rb") as fh:
            lines = fh.read(16384).decode("utf-8", errors="replace").splitlines()[:25]
        for line in lines:
            if not line.strip(): continue
            try: obj = json.loads(line)
            except ValueError: continue
            if not isinstance(obj, dict): continue
            if sid == stem and isinstance(obj.get("sessionId"), str) and obj["sessionId"].strip(): sid = obj["sessionId"].strip()
            if not cwd and isinstance(obj.get("cwd"), str): cwd = obj["cwd"]
            if ts_val is None and obj.get("timestamp"): ts_val = obj.get("timestamp")
            if not title:
                msg = obj.get("message")
                content = msg.get("content") if isinstance(msg, dict) else obj.get("content")
                if isinstance(content, str) and content.strip(): title = content.strip().splitlines()[0]
    except OSError: title = title or stem
    return _make_record("claude", sid, title or sid, title, cwd, "", ts_val or (os.path.getmtime(path) if os.path.isfile(path) else 0.0), path)


def _scan_claude() -> Tuple[bool, List[JsonDict]]:
    files, any_root = [], False
    for root in _claude_roots():
        proj = os.path.join(root, "projects")
        if os.path.isdir(proj): any_root = True; files.extend(glob.glob(os.path.join(proj, "**", "*.jsonl"), recursive=True))
    if not any_root and not files: return False, []
    seen, out = set(), []
    for path in sorted(files):
        rec = _extract_claude_meta(path)
        sid = str(rec["id"])
        if sid not in seen: seen.add(sid); out.append(rec)
    return True, out


def _scan_opencode() -> Tuple[bool, List[JsonDict]]:
    db_path = _opencode_db_path()
    if not os.path.isfile(db_path): return False, []
    return True, [_make_record("opencode", str(r["id"]).strip(), str(r.get("title") or r["id"]), "", str(r.get("directory") or r.get("path") or ""), "", r.get("time_updated") or r.get("time_created"), "", has_t=True) for r in _select_existing(db_path, "session", ("id", "title", "directory", "path", "time_updated", "time_created"), "id") if str(r.get("id") or "").strip()]


def read_opencode_transcript(session_id: str) -> Optional[bytes]:
    """Read an opencode session's messages/parts read-only from `opencode.db`."""
    db_path = _opencode_db_path()
    if not os.path.isfile(db_path): return None
    tables = {str(r.get("name") or "") for r in query_sqlite_ro(db_path, "SELECT name FROM sqlite_master WHERE type='table'")}
    for tbl in ("part", "message", "session_message"):
        tcols = _table_columns(db_path, tbl) if tbl in tables else set()
        if "session_id" in tcols:
            order = "ORDER BY time_created ASC" if "time_created" in tcols else ""
            rows = query_sqlite_ro(db_path, f"SELECT * FROM {tbl} WHERE session_id = ? {order}", (session_id,))
            if rows: return ("\n".join(json.dumps(r, ensure_ascii=False, default=str) for r in rows) + "\n").encode("utf-8")
    rows = query_sqlite_ro(db_path, "SELECT * FROM session WHERE id = ?", (session_id,))
    return (json.dumps(rows[0], ensure_ascii=False, default=str) + "\n").encode("utf-8") if rows else None


def _hc_status(item: JsonDict) -> str:
    st = item.get("status")
    val = (st.get("state") or st.get("status")) if isinstance(st, dict) else st
    return str(val or item.get("state") or "").strip()


def _scan_hc() -> Tuple[bool, List[JsonDict]]:
    hc = _hc_bin()
    if not hc: return False, []
    try:
        proc = subprocess.run([hc, "ls", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3.0)
        parsed = json.loads(proc.stdout) if (proc.returncode == 0 and proc.stdout.strip()) else None
    except (OSError, subprocess.SubprocessError, ValueError): return True, []
    items = parsed.get("terminals", []) if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
    return True, [_make_record("hc", str(i.get("address") or i.get("id")).strip(), str(i.get("title") or i.get("name") or i.get("agent") or i.get("address") or i.get("id")), str(i.get("agent") or ""), str(i.get("cwd") or ""), _hc_status(i), i.get("updated_at") or i.get("updatedAt") or i.get("created_at"), "", has_t=True) for i in items if isinstance(i, dict) and str(i.get("address") or i.get("id") or "").strip()]


def read_hc_transcript(address: str) -> Optional[bytes]:
    """Read terminal output via `hc read <addr>` when `hc` is available."""
    hc = _hc_bin()
    if not hc or not address: return None
    try:
        proc = subprocess.run([hc, "read", address], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5.0)
        return proc.stdout.encode("utf-8", errors="replace") if proc.returncode == 0 else None
    except (OSError, subprocess.SubprocessError): return None


def _scan_fap() -> Tuple[bool, List[JsonDict]]:
    tdir = _fap_threads_dir()
    if not os.path.isdir(tdir): return False, []
    out: List[JsonDict] = []
    for tjson in sorted(glob.glob(os.path.join(tdir, "*", "thread.json"))):
        parent = os.path.dirname(tjson)
        try:
            with open(tjson, encoding="utf-8", errors="replace") as fh: meta = json.load(fh)
        except (OSError, ValueError): continue
        if not isinstance(meta, dict): continue
        tid = str(meta.get("id") or meta.get("threadId") or os.path.basename(parent)).strip()
        cands = (str(meta.get("transcriptPath") or meta.get("transcript_path") or ""), os.path.join(parent, "transcript.jsonl"), os.path.join(parent, "events.jsonl"), os.path.join(parent, "output.log"), tjson)
        tpath = next((p for p in cands if p and os.path.isfile(p)), tjson)
        out.append(_make_record("fap-drivers", tid, str(meta.get("title") or meta.get("name") or tid), str(meta.get("prompt") or meta.get("summary") or ""), str(meta.get("cwd") or ""), str(meta.get("status") or meta.get("state") or ""), meta.get("updatedAt") or meta.get("updated_at") or meta.get("createdAt") or os.path.getmtime(tjson), tpath))
    return True, out


def scan_source(source: str) -> Tuple[bool, List[JsonDict]]:
    """Scan one of the 6 core session sources."""
    fn = {"agy": _scan_agy, "codex": _scan_codex, "claude": _scan_claude, "opencode": _scan_opencode, "hc": _scan_hc, "fap-drivers": _scan_fap}.get(source)
    return fn() if fn is not None else (False, [])
