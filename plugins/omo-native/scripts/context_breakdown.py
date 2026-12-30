#!/usr/bin/env python3
"""Read-only bounded transcript breakdown of context-window consumers (`agy-omo metrics context`).

Classifies system-injected context generically (`omo_native_hooks`, `memfs_projection`,
`external_hook_injections`, `user_inputs`, `assistant_outputs`, `tool_io`) without
hardcoding any private servers or external tool names.
"""
from __future__ import annotations

import json, os, re  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple

MAX_SESSIONS_DEFAULT: Final[int] = 5
MAX_BYTES_PER_TRANSCRIPT: Final[int] = 4_000_000
MAX_EXTERNAL_TAGS: Final[int] = 8
XML_TAG_RE: Final[re.Pattern[str]] = re.compile(r"<([a-zA-Z][a-zA-Z0-9_-]{1,40})>")
WRAPPER_TAGS: Final[frozenset[str]] = frozenset({"system_message", "user_request", "additional_metadata"})
OMO_NATIVE_MARKERS: Final[Tuple[str, ...]] = ("[omo-native ", "<omo-senpi-", "# OmO Native Rules")
MEMFS_MARKERS: Final[Tuple[str, ...]] = ("<memory>", "<memory_metadata>", "<external_projection>", "<self>")
TASK_MSG_MARKER: Final[str] = "[Message] timestamp="


def _est_tokens(chars: int) -> int:
    return max(0, (int(chars) + 3) // 4)


def _extract_text(raw: object) -> str:  # noqa: OBJECT_OK
    if isinstance(raw, str):
        return raw
    if isinstance(raw, list):
        parts: List[str] = []
        for item in raw:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                val = item.get("text") or item.get("content") or item.get("systemMessage")
                if isinstance(val, str):
                    parts.append(val)
                else:
                    try:
                        parts.append(json.dumps(item, ensure_ascii=False))
                    except (TypeError, ValueError):
                        pass
        return "\n".join(parts)
    if isinstance(raw, dict):
        for key in ("systemMessage", "text", "content", "output", "result"):
            val = raw.get(key)
            if isinstance(val, str):
                return val
        try:
            return json.dumps(raw, ensure_ascii=False)
        except (TypeError, ValueError):
            return ""
    return ""


def _brain_dir(home: Optional[str] = None) -> str:
    env = os.environ.get("AGY_BRAIN_DIR", "").strip()
    if env and not home:
        return os.path.abspath(os.path.expanduser(env))
    base = os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~")
    return os.path.join(base, ".gemini", "antigravity-cli", "brain")


def _discover_recent_transcripts(home: Optional[str] = None, max_sessions: int = MAX_SESSIONS_DEFAULT) -> List[str]:
    bdir = _brain_dir(home=home)
    if not os.path.isdir(bdir) or os.path.islink(bdir):
        return []
    found: List[Tuple[float, str]] = []
    try:
        with os.scandir(bdir) as it:
            for entry in it:
                if entry.is_symlink() or not entry.is_dir():
                    continue
                for rel in (os.path.join(".system_generated", "logs", "transcript.jsonl"), "transcript.jsonl"):
                    cand = os.path.join(entry.path, rel)
                    if not os.path.islink(cand) and os.path.isfile(cand):
                        try:
                            found.append((os.stat(cand).st_mtime, cand))
                        except OSError:
                            pass
                        break
    except OSError:
        return []
    found.sort(key=lambda pair: pair[0], reverse=True)
    return [p for _, p in found[: max(1, int(max_sessions))]]


def _classify_system_message(text: str, ext_tags: Dict[str, Dict[str, int]]) -> str:
    if any(m in text for m in MEMFS_MARKERS):
        return "memfs_projection"
    if any(m in text for m in OMO_NATIVE_MARKERS):
        return "omo_native_hooks"
    if TASK_MSG_MARKER in text[:320]:
        return "tool_io"
    tag = "untagged_system"
    for m in XML_TAG_RE.finditer(text[:480]):
        cand = m.group(1).lower()
        if cand not in WRAPPER_TAGS:
            tag = cand
            break
    slot = ext_tags.setdefault(tag, {"count": 0, "chars": 0})
    slot["count"] += 1
    slot["chars"] += len(text)
    return "external_hook_injections"


def _read_bounded_lines(path: str, max_bytes: int = MAX_BYTES_PER_TRANSCRIPT) -> List[str]:
    """Read strictly at most `max_bytes` raw bytes from `path` so huge single lines cannot exceed memory bounds."""
    with open(path, "rb") as fh:
        fsize = os.fstat(fh.fileno()).st_size
        chunk = fh.read(max_bytes)
    if fsize > max_bytes:
        nl = chunk.rfind(b"\n")
        chunk = chunk[:nl] if nl >= 0 else b""
    return chunk.decode("utf-8", errors="replace").splitlines()


def _analyze_file(path: str, cats: Dict[str, Dict[str, int]], ext_tags: Dict[str, Dict[str, int]]) -> Tuple[int, int]:
    """Scan one bounded JSONL transcript and return `(lines_read, largest_ext_chars)`."""
    lines_read, largest_ext = 0, 0
    if not os.path.isfile(path) or os.path.islink(path):
        return 0, 0
    try:
        lines = _read_bounded_lines(path, MAX_BYTES_PER_TRANSCRIPT)
    except OSError:
        return 0, 0
    for raw_line in lines:
        s = raw_line.strip()
        if not s.startswith("{"):
            continue
        try:
            entry = json.loads(s)
        except (ValueError, RecursionError):
            continue
        if not isinstance(entry, dict):
            continue
        lines_read += 1
        etype = str(entry.get("type") or entry.get("role") or "").strip().upper()
        if etype in ("USER_INPUT", "USER"):
            txt = _extract_text(entry.get("content") or entry.get("text"))
            cats["user_inputs"]["count"] += 1
            cats["user_inputs"]["chars"] += len(txt)
        elif etype in ("PLANNER_RESPONSE", "ASSISTANT"):
            txt = _extract_text(entry.get("content") or entry.get("text"))
            if txt:
                cats["assistant_outputs"]["count"] += 1
                cats["assistant_outputs"]["chars"] += len(txt)
            if entry.get("tool_calls"):
                tc_txt = _extract_text(entry.get("tool_calls"))
                cats["tool_io"]["count"] += 1
                cats["tool_io"]["chars"] += len(tc_txt)
        elif etype in ("SYSTEM_MESSAGE", "SYSTEM", "HOOK_INJECTION"):
            txt = _extract_text(entry.get("content") or entry.get("systemMessage") or entry.get("text"))
            if not txt:
                continue
            bucket = _classify_system_message(txt, ext_tags)
            cats[bucket]["count"] += 1
            cats[bucket]["chars"] += len(txt)
            if bucket == "external_hook_injections" and len(txt) > largest_ext:
                largest_ext = len(txt)
        elif etype == "GENERIC" or "TOOL" in etype or entry.get("tool_calls") or entry.get("toolName"):
            txt = _extract_text(entry.get("content") or entry.get("output") or entry.get("result") or entry.get("tool_calls"))
            cats["tool_io"]["count"] += 1
            cats["tool_io"]["chars"] += len(txt)
    return lines_read, largest_ext


def analyze_context_breakdown(
    transcript_path: Optional[str] = None,
    home: Optional[str] = None,
    max_sessions: int = MAX_SESSIONS_DEFAULT,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Return read-only character/token distribution and bloat recommendations across recent transcripts."""
    paths = [os.path.abspath(os.path.expanduser(transcript_path))] if transcript_path else _discover_recent_transcripts(home=home, max_sessions=max_sessions)
    paths = [p for p in paths if os.path.isfile(p) and not os.path.islink(p)]
    cats: Dict[str, Dict[str, int]] = {
        k: {"count": 0, "chars": 0}
        for k in ("omo_native_hooks", "memfs_projection", "external_hook_injections", "user_inputs", "assistant_outputs", "tool_io")
    }
    ext_tags: Dict[str, Dict[str, int]] = {}
    total_lines, largest_ext = 0, 0
    for path in paths:
        ln, mx = _analyze_file(path, cats, ext_tags)
        total_lines += ln
        largest_ext = max(largest_ext, mx)

    total_chars = sum(v["chars"] for v in cats.values())
    by_category: Dict[str, Dict[str, object]] = {}  # noqa: OBJECT_OK
    for key, slot in cats.items():
        pct = round((slot["chars"] / total_chars) * 100.0, 1) if total_chars > 0 else 0.0
        by_category[key] = {"count": slot["count"], "chars": slot["chars"], "est_tokens": _est_tokens(slot["chars"]), "share_pct": pct}

    top_ext = sorted(
        (
            {
                "tag": tag,
                "count": slot["count"],
                "chars": slot["chars"],
                "est_tokens": _est_tokens(slot["chars"]),
                "avg_est_tokens": _est_tokens(slot["chars"] // max(1, slot["count"])),
            }
            for tag, slot in ext_tags.items()
        ),
        key=lambda row: (-int(row["chars"]), str(row["tag"])),
    )[:MAX_EXTERNAL_TAGS]

    recs: List[str] = []
    ext_pct = float(by_category["external_hook_injections"]["share_pct"])
    if ext_pct >= 25.0 and cats["external_hook_injections"]["chars"] >= 8000:
        recs.append(f"External PreInvocation hook injections consume {ext_pct:.1f}% of scanned context; tighten project scoping, relevance cutoffs, or per-session dedup.")
    for item in top_ext[:3]:
        if int(item["avg_est_tokens"]) >= 800 and int(item["count"]) >= 3:
            recs.append(f"External tag <{item['tag']}> averages ~{item['avg_est_tokens']} est. tokens/injection across {item['count']} turns; cap per-turn tokens or switch to on-demand MCP pull.")
    if float(by_category["tool_io"]["share_pct"]) >= 60.0 and total_chars >= 40000:
        recs.append("Tool outputs exceed 60% of scanned context; isolate bulky reads/logs inside read-only subagents.")
    return {
        "available": bool(paths),
        "sessions_scanned": len(paths),
        "entries_scanned": total_lines,
        "total_chars": total_chars,
        "total_est_tokens": _est_tokens(total_chars),
        "largest_external_injection_chars": largest_ext,
        "by_category": by_category,
        "top_external_tags": top_ext,
        "recommendations": recs,
    }
