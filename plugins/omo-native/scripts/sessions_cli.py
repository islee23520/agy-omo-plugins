#!/usr/bin/env python3
"""Clean-room CLI & shared facade for `omo-native_sessions` (core 6 harnesses)."""
from __future__ import annotations

import argparse, json, os, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

import log_redactor  # noqa: E402
import sessions_reader as sr  # noqa: E402

JsonDict = Dict[str, object]  # noqa: OBJECT_OK
DEFAULT_LIMIT: Final[int] = 20
MAX_LIMIT: Final[int] = 200
DEFAULT_MAX_BYTES: Final[int] = 32768


def _validate_source(source: Optional[str]) -> Tuple[Optional[Tuple[str, ...]], Optional[JsonDict]]:
    if not source or not str(source).strip():
        return sr.CORE_SOURCES, None
    name = str(source).strip().lower()
    if name not in sr.CORE_SOURCES:
        return None, {"ok": False, "error": f"Unknown source: {name}", "validSources": list(sr.CORE_SOURCES)}
    return (name,), None


def _public_session(rec: JsonDict, include_path: bool = False) -> JsonDict:
    out: JsonDict = {
        "id": rec.get("id", ""),
        "source": rec.get("source", ""),
        "title": log_redactor.redact_text(str(rec.get("title") or ""))[:200],
        "preview": log_redactor.redact_text(str(rec.get("preview") or ""))[:240],
        "cwd": rec.get("cwd", ""),
        "status": rec.get("status", ""),
        "updatedAt": rec.get("updatedAt", ""),
        "hasTranscript": bool(rec.get("hasTranscript", False)),
    }
    if include_path and rec.get("_transcriptPath"):
        out["transcriptPath"] = rec["_transcriptPath"]
    return out


def _collect_records(sources: Sequence[str]) -> List[JsonDict]:
    items: List[JsonDict] = []
    for name in sources:
        _, rows = sr.scan_source(name)
        items.extend(rows)
    items.sort(key=lambda r: (float(str(r.get("_sortTs") or 0.0)), str(r.get("id") or "")), reverse=True)
    return items


def _read_session_slice(rec: JsonDict, from_end: bool, offset: int, max_bytes: int) -> JsonDict:
    src, sid = str(rec.get("source") or ""), str(rec.get("id") or "")
    tpath = str(rec.get("_transcriptPath") or "")
    if tpath:
        res = sr.read_transcript_slice(tpath, from_end=from_end, offset=offset, max_bytes=max_bytes)
    elif src == "opencode":
        raw = sr.read_opencode_transcript(sid)
        res = sr.slice_utf8_bytes(raw, from_end=from_end, offset=offset, max_bytes=max_bytes) if raw is not None else {"ok": False, "error": f"No opencode transcript for {sid}"}
    elif src == "hc":
        raw = sr.read_hc_transcript(sid)
        res = sr.slice_utf8_bytes(raw, from_end=from_end, offset=offset, max_bytes=max_bytes) if raw is not None else {"ok": False, "error": f"Failed to read hc terminal: {sid}"}
    else:
        return {"ok": False, "error": f"Transcript unavailable for {src}:{sid}"}
    if res.get("ok"):
        res["source"], res["sessionId"] = src, sid
    return res


def sources_list() -> JsonDict:
    """List the 6 core session sources with availability and session counts."""
    items: List[JsonDict] = []
    for name in sr.CORE_SOURCES:
        avail, rows = sr.scan_source(name)
        items.append({"name": name, "available": bool(avail), "sessionCount": len(rows)})
    return {"ok": True, "sources": items}


def sessions_list(
    source: Optional[str] = None,
    limit: int = DEFAULT_LIMIT,
    offset: int = 0,
    cwd: Optional[str] = None,
    query: Optional[str] = None,
) -> JsonDict:
    """List sessions across one or all 6 core harnesses, sorted newest-first."""
    targets, err = _validate_source(source)
    if err is not None or targets is None: return err or {"ok": False, "error": "Invalid source"}
    lim = max(1, min(int(limit), MAX_LIMIT))
    off = max(0, int(offset))
    cwd_f = (cwd or "").strip().lower()
    q_f = (query or "").strip().lower()
    rows = _collect_records(targets)
    if cwd_f:
        rows = [r for r in rows if cwd_f in str(r.get("cwd") or "").lower()]
    if q_f:
        rows = [
            r for r in rows
            if q_f in f"{r.get('id', '')} {r.get('title', '')} {r.get('preview', '')} {r.get('cwd', '')}".lower()
            and q_f in f"{r.get('id', '')} {log_redactor.redact_text(str(r.get('title') or ''))} {log_redactor.redact_text(str(r.get('preview') or ''))} {r.get('cwd', '')}".lower()
        ]
    page = [_public_session(r) for r in rows[off:off + lim]]
    return {"ok": True, "total": len(rows), "offset": off, "limit": lim, "sessions": page}


def _extract_snippet(text: str, needle_lower: str) -> str:
    idx = text.lower().find(needle_lower)
    if idx == -1: return ""
    lo, hi = max(0, idx - 80), min(len(text), idx + len(needle_lower) + 120)
    return " ".join(text[lo:hi].split())


def sessions_search(
    query: str,
    source: Optional[str] = None,
    limit: int = DEFAULT_LIMIT,
    cwd: Optional[str] = None,
    max_bytes_per_session: int = 65536,
) -> JsonDict:
    """Search session metadata and redacted transcript slices across core harnesses."""
    q = str(query or "").strip()
    if not q: return {"ok": False, "error": "query is required"}
    targets, err = _validate_source(source)
    if err is not None or targets is None: return err or {"ok": False, "error": "Invalid source"}
    lim, q_low, cwd_f = max(1, min(int(limit), MAX_LIMIT)), q.lower(), (cwd or "").strip().lower()
    matches: List[JsonDict] = []
    for rec in _collect_records(targets):
        if cwd_f and cwd_f not in str(rec.get("cwd") or "").lower(): continue
        meta_blob = f"{rec.get('title', '')} {rec.get('preview', '')} {rec.get('id', '')} {rec.get('cwd', '')}"
        snippet = _extract_snippet(log_redactor.redact_text(meta_blob), q_low) if q_low in meta_blob.lower() else ""
        if not snippet and rec.get("hasTranscript"):
            sl = _read_session_slice(rec, from_end=True, offset=0, max_bytes=max_bytes_per_session)
            if sl.get("ok"):
                snippet = _extract_snippet(str(sl.get("content") or ""), q_low)
        if snippet:
            matches.append({
                "id": rec.get("id", ""), "source": rec.get("source", ""),
                "title": log_redactor.redact_text(str(rec.get("title") or ""))[:200],
                "cwd": rec.get("cwd", ""), "updatedAt": rec.get("updatedAt", ""),
                "snippet": log_redactor.redact_text(snippet)[:240],
            })
            if len(matches) >= lim: break
    return {"ok": True, "query": q, "total": len(matches), "matches": matches}


def sessions_get(session_id: str, source: Optional[str] = None) -> JsonDict:
    """Return metadata for a single session by ID (and optional source)."""
    sid = str(session_id or "").strip()
    if not sid: return {"ok": False, "error": "sessionId is required"}
    targets, err = _validate_source(source)
    if err is not None or targets is None: return err or {"ok": False, "error": "Invalid source"}
    for rec in _collect_records(targets):
        if str(rec.get("id") or "") == sid:
            return {"ok": True, "session": _public_session(rec, include_path=True)}
    return {"ok": False, "error": f"Session not found: {sid}"}


def transcript_read(
    session_id: Optional[str] = None,
    source: Optional[str] = None,
    path: Optional[str] = None,
    from_end: bool = True,
    offset: int = 0,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> JsonDict:
    """Read a multibyte-safe, secret-redacted transcript slice by path or sessionId."""
    if path and str(path).strip():
        res = sr.read_transcript_slice(os.path.expanduser(str(path).strip()), from_end=bool(from_end), offset=int(offset), max_bytes=int(max_bytes))
        if res.get("ok"):
            if source: res["source"] = str(source).strip().lower()
            if session_id: res["sessionId"] = str(session_id).strip()
        return res
    sid = str(session_id or "").strip()
    if not sid: return {"ok": False, "error": "Provide sessionId or path"}
    targets, err = _validate_source(source)
    if err is not None or targets is None: return err or {"ok": False, "error": "Invalid source"}
    for rec in _collect_records(targets):
        if str(rec.get("id") or "") == sid:
            return _read_session_slice(rec, from_end=bool(from_end), offset=int(offset), max_bytes=int(max_bytes))
    return {"ok": False, "error": f"Session not found: {sid}"}


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="sessions_cli.py", description="Read-only standalone sessions CLI (core 6 harnesses).")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("sources")
    p_ls = sub.add_parser("list")
    p_ls.add_argument("--source", default=None)
    p_ls.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    p_ls.add_argument("--offset", type=int, default=0)
    p_ls.add_argument("--cwd", default=None)
    p_ls.add_argument("--query", default=None)
    p_s = sub.add_parser("search")
    p_s.add_argument("query", nargs="?", default="")
    p_s.add_argument("--query", dest="query_opt", default=None)
    p_s.add_argument("--source", default=None)
    p_s.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    p_s.add_argument("--cwd", default=None)
    p_g = sub.add_parser("get")
    p_g.add_argument("session_id")
    p_g.add_argument("--source", default=None)
    p_t = sub.add_parser("transcript")
    p_t.add_argument("session_id", nargs="?", default=None)
    p_t.add_argument("--source", default=None)
    p_t.add_argument("--path", default=None)
    p_t.add_argument("--from-start", action="store_true")
    p_t.add_argument("--from-end", action="store_true")
    p_t.add_argument("--offset", type=int, default=0)
    p_t.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint returning identical JSON payloads to `omo-native_sessions` MCP."""
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    if args.cmd == "sources":
        res = sources_list()
    elif args.cmd == "list":
        res = sessions_list(source=args.source, limit=args.limit, offset=args.offset, cwd=args.cwd, query=args.query)
    elif args.cmd == "search":
        res = sessions_search(query=args.query_opt or args.query, source=args.source, limit=args.limit, cwd=args.cwd)
    elif args.cmd == "get":
        res = sessions_get(session_id=args.session_id, source=args.source)
    elif args.cmd == "transcript":
        from_end = False if args.from_start else True
        res = transcript_read(session_id=args.session_id, source=args.source, path=args.path, from_end=from_end, offset=args.offset, max_bytes=args.max_bytes)
    else:
        res = {"ok": False, "error": "Specify subcommand: sources | list | search | get | transcript"}
    sys.stdout.write(json.dumps(res, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
