#!/usr/bin/env python3
"""Lock-free per-conversation hook state under `<temp>/omo-native-surface/`."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from typing import Dict, Final, List, Optional, TypedDict, Union

SURFACE_BASE: str = os.path.join(tempfile.gettempdir(), "omo-native-surface")
TTL_SECONDS: Final[int] = 7 * 86400
PRUNE_INTERVAL_SECONDS: Final[int] = 3600

JsonScalar = Union[str, int, float, bool]


class AdvisoryRecord(TypedDict):
    tag: str
    text: str
    ts: float


class ReceiptRecord(TypedDict, total=False):
    kind: str
    command: str
    categories: List[str]
    path: str
    relevant: bool
    errored: bool
    bgTaskId: str
    stepIdx: int
    ts: float


def configure_stdio() -> None:
    """Ensure UTF-8 stdio handling on all hosts (including Windows CP949/CP1252)."""
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError) as exc:
                sys.stderr.write(f"warning: reconfigure {stream_name}: {exc}\n")


def _safe_makedirs(path: str) -> None:
    os.makedirs(path, mode=0o700, exist_ok=True)


def _prune_old_dirs(base_dir: str) -> int:
    stamp = os.path.join(base_dir, ".pruned")
    now = time.time()
    try:
        if os.path.isfile(stamp) and now - os.path.getmtime(stamp) < PRUNE_INTERVAL_SECONDS:
            return 0
        with open(stamp, "w", encoding="utf-8") as f:
            f.write(str(int(now)))
    except OSError:
        return 0

    removed, deadline = 0, time.monotonic() + 0.15
    try:
        with os.scandir(base_dir) as it:
            for ent in it:
                if removed >= 25 or time.monotonic() >= deadline:
                    break
                try:
                    if not ent.name.startswith(".") and ent.is_dir() and now - ent.stat().st_mtime > TTL_SECONDS:
                        shutil.rmtree(ent.path, ignore_errors=True)
                        removed += 1
                except OSError:
                    continue
    except OSError:
        return removed
    return removed


def conv_dir(conv_id: str) -> str:
    """Return lock-free state directory for `conv_id`, creating subdirs atomically."""
    _safe_makedirs(SURFACE_BASE)
    _prune_old_dirs(SURFACE_BASE)
    key = hashlib.sha256((conv_id or "default").encode("utf-8", errors="replace")).hexdigest()[:24]
    root = os.path.join(SURFACE_BASE, key)
    for sub in ("", "advisories", "receipts", "reads"):
        _safe_makedirs(os.path.join(root, sub) if sub else root)
    return root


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
                    sys.stderr.write(f"warning: cleanup failed for {tmp}: {rm_exc}\n")
            raise


def atomic_write_text(path: str, text: str) -> None:
    """Atomically write UTF-8 text (`0o600`) via an exclusive unique sibling temp file."""
    raw, parent = text.encode("utf-8"), os.path.dirname(os.path.abspath(path))
    _safe_makedirs(parent)
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=parent)
    replaced = False
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(raw)
        atomic_replace(tmp, path)
        replaced = True
    finally:
        if not replaced and os.path.exists(tmp):
            os.remove(tmp)


def atomic_write_json(path: str, payload: Union[AdvisoryRecord, ReceiptRecord, Dict[str, JsonScalar]]) -> None:
    """Atomically write JSON with `0o600` permissions via sibling temp file."""
    atomic_write_text(path, json.dumps(payload, ensure_ascii=False))


def _unique_event_name(tag: str) -> str:
    ns = time.time_ns() if hasattr(time, "time_ns") else int(time.time() * 1e9)
    safe_tag = "".join(ch for ch in tag if ch.isalnum() or ch in ("_", "-"))[:48] or "evt"
    return f"{ns:020d}_{os.getpid()}_{safe_tag}.json"


def queue_advisory(conv_id: str, tag: str, text: str) -> str:
    """Queue an advisory message for next `PreInvocation` without file locks."""
    adv_dir = os.path.join(conv_dir(conv_id), "advisories")
    clear_advisories_for_tag(conv_id, tag)
    target = os.path.join(adv_dir, _unique_event_name(tag))
    atomic_write_json(target, {"tag": tag, "text": text, "ts": time.time()})
    return target


def clear_advisories_for_tag(conv_id: str, tag: str) -> int:
    """Remove pending advisories matching `_<tag>.json` (e.g., after edit recovery)."""
    adv_dir = os.path.join(conv_dir(conv_id), "advisories")
    safe_tag = "".join(ch for ch in tag if ch.isalnum() or ch in ("_", "-"))[:48] or "evt"
    suffix = f"_{safe_tag}.json"
    removed = 0
    for name in sorted(os.listdir(adv_dir)):
        if not name.endswith(suffix):
            continue
        try:
            os.unlink(os.path.join(adv_dir, name))
            removed += 1
        except FileNotFoundError:
            removed += 0
    return removed


def drain_advisories(conv_id: str) -> List[str]:
    """Consume and return deduplicated pending advisories for `conv_id`."""
    adv_dir, texts, seen = os.path.join(conv_dir(conv_id), "advisories"), [], set()
    for name in sorted(os.listdir(adv_dir)):
        if not name.endswith(".json"):
            continue
        fpath = os.path.join(adv_dir, name)
        try:
            with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                data = json.load(f)
            os.unlink(fpath)
        except (OSError, json.JSONDecodeError):
            continue
        text = str(data.get("text") or "").strip() if isinstance(data, dict) else ""
        if text and text not in seen:
            seen.add(text)
            texts.append(text)
    return texts


def record_receipt(conv_id: str, kind: str, detail: ReceiptRecord) -> str:
    """Persist an atomic check or edit receipt under `receipts/`."""
    target = os.path.join(conv_dir(conv_id), "receipts", _unique_event_name(kind))
    atomic_write_json(target, {**detail, "kind": kind, "ts": time.time()})
    return target


def load_receipts(conv_id: str) -> List[ReceiptRecord]:
    """Load chronological check/edit receipts for `conv_id`."""
    rec_dir, out = os.path.join(conv_dir(conv_id), "receipts"), []
    for name in sorted(os.listdir(rec_dir)):
        if not name.endswith(".json"):
            continue
        try:
            with open(os.path.join(rec_dir, name), "r", encoding="utf-8", errors="replace") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                out.append(loaded)
        except (OSError, json.JSONDecodeError):
            continue
    return out


def path_hash16(abs_path: str) -> str:
    """Return stable 16-char hash for a normalized filesystem path."""
    norm = os.path.normcase(os.path.realpath(abs_path))
    return hashlib.sha256(norm.encode("utf-8", errors="replace")).hexdigest()[:16]


def has_read_flag(conv_id: str, abs_path: str) -> bool:
    """Return True if O(1) read flag exists for `abs_path` in `conv_id`."""
    flag = os.path.join(conv_dir(conv_id), "reads", f"{path_hash16(abs_path)}.flag")
    return os.path.isfile(flag)


def mark_read_flag(conv_id: str, abs_path: str) -> str:
    """Create 0-byte read marker flag atomically for `abs_path`."""
    flag = os.path.join(conv_dir(conv_id), "reads", f"{path_hash16(abs_path)}.flag")
    if os.path.isfile(flag):
        return flag
    tmp = f"{flag}.{os.getpid()}.tmp"
    os.close(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
    atomic_replace(tmp, flag)
    return flag


def read_turn_state(conv_id: str, name: str) -> Optional[Dict[str, JsonScalar]]:
    """Read a small per-conversation state JSON file."""
    try:
        with open(os.path.join(conv_dir(conv_id), f"{name}.json"), "r", encoding="utf-8", errors="replace") as f:
            loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def write_turn_state(conv_id: str, name: str, data: Dict[str, JsonScalar]) -> str:
    """Atomically write a small per-conversation state JSON file."""
    path = os.path.join(conv_dir(conv_id), f"{name}.json")
    atomic_write_json(path, data)
    return path


def update_hc_lane_state(
    lane_id: str, template: str = "", machine: str = "local", status: str = "running",
    cwd: str = "", conv_id: str = "", model: str = "", task: str = "", category: str = "",
) -> None:
    """Record or clear an active `hc` child lane in `_hc_lanes.json` for live statusline tracking."""
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or SURFACE_BASE
    if not lane_id or (os.environ.get("PYTEST_CURRENT_TEST", "").strip() and base == os.path.join(tempfile.gettempdir(), "omo-native-surface")):
        return
    path, now, term_st = os.path.join(base, "_hc_lanes.json"), time.time(), ("done", "completed", "failed", "blocked")
    lanes: Dict[str, Dict[str, JsonScalar]] = {}
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            loaded = json.load(f)
        if isinstance(loaded, dict) and isinstance(loaded.get("lanes"), dict):
            lanes = {k: v for k, v in loaded["lanes"].items() if isinstance(v, dict) and v.get("conv_id") and (now - float(v.get("ts") or 0.0)) < (120 if str(v.get("status") or "").lower() in term_st else 1800)}
    except (OSError, ValueError):
        lanes = {}
    if status in ("killed", "removed"):
        lanes.pop(lane_id, None)
        lanes.pop(lane_id.split("/")[-1], None)
    else:
        prev = lanes.get(lane_id) or {}
        eff_cid = conv_id or str(prev.get("conv_id") or "")
        if not eff_cid:
            return
        lanes[lane_id] = {
            "lane_id": lane_id, "template": template or str(prev.get("template") or ""), "model": model or str(prev.get("model") or ""),
            "task": (" ".join(str(task).split())[:64] if task else str(prev.get("task") or "")), "machine": machine or str(prev.get("machine") or "local"),
            "status": status, "cwd": cwd or str(prev.get("cwd") or ""), "conv_id": eff_cid, "category": category or str(prev.get("category") or ""),
            "started_at": float(prev.get("started_at") or now), "ts": now, "completed_at": now if status.lower() in term_st else 0.0,
        }
    try:
        atomic_write_json(path, {"lanes": lanes})
    except OSError as exc:
        sys.stderr.write(f"warning: hc lane state update skipped: {exc}\n")


def extract_mcp_conv_id(params: object) -> str:  # noqa: OBJECT_OK
    """Extract owning conversation/session ID from MCP `params._meta` or env fallback."""
    meta = params.get("_meta") if isinstance(params, dict) else None
    if isinstance(meta, dict):
        for key in ("antigravity.google/root_conversation_id", "conversation_id", "conversationId", "session_id", "sessionId"):
            val = meta.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return str(os.environ.get("AGY_CONVERSATION_ID") or os.environ.get("OMO_CONVERSATION_ID") or "").strip()
