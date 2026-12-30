#!/usr/bin/env python3
"""Fail-safe, secret-redacted, lock-coordinated rotating JSONL logger for `agy-omo-plugins`."""
from __future__ import annotations

import datetime
import json
import math
import os
import platform
import stat
import sys
import time
import traceback
from typing import Dict, Final, List, Mapping, Optional

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT: Final[str] = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import log_redactor as _red  # noqa: E402
import omo_paths  # noqa: E402

MAX_LOG_BYTES: Final[int] = 2 * 1024 * 1024
MAX_ELAPSED_MS: Final[float] = 600_000.0
JsonVal = _red.JsonVal
JsonMap = _red.JsonMap
anonymize_host = _red.anonymize_host
redact_text = _red.redact_text
compute_fingerprint = _red.compute_fingerprint
_PLUGIN_VER_CACHE: Optional[str] = None


def _os_tag() -> str:
    return "windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux")


def plugin_version() -> str:
    """Return installed `omo-native` version from `plugin.json` (cached per process)."""
    global _PLUGIN_VER_CACHE
    if _PLUGIN_VER_CACHE is not None:
        return _PLUGIN_VER_CACHE
    try:
        with open(os.path.join(PLUGIN_ROOT, "plugin.json"), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        _PLUGIN_VER_CACHE = str(data.get("version") or "unknown") if isinstance(data, dict) else "unknown"
    except (OSError, ValueError):
        _PLUGIN_VER_CACHE = "unknown"
    return _PLUGIN_VER_CACHE


def error_log_path(override: Optional[str] = None) -> Optional[str]:
    """Resolve active JSONL log file path (disabled under pytest unless overridden)."""
    if os.environ.get("AGY_OMO_DISABLE_ERROR_LOG", "").strip() == "1":
        return None
    raw = (override or "").strip() or os.environ.get("AGY_OMO_ERROR_LOG_PATH", "").strip()
    if raw:
        return os.path.expanduser(raw)
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return None
    return os.path.join(omo_paths.omo_home(), "logs", "agy-omo-errors.jsonl")


def _is_win_lock_err(exc: OSError) -> bool:
    return os.name == "nt" and (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32))


def _acquire_log_lock(lock_dir: str, timeout: float = 1.0) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.mkdir(lock_dir, 0o700)
            return True
        except FileExistsError:
            try:
                if (time.time() - os.path.getmtime(lock_dir)) > 5.0:
                    os.rmdir(lock_dir)
                    os.mkdir(lock_dir, 0o700)
                    return True
            except OSError:
                _ = lock_dir
        except OSError:
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.005)


def _rotate_if_needed(path: str, max_bytes: Optional[int] = None) -> bool:
    limit = MAX_LOG_BYTES if max_bytes is None else max_bytes
    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size < limit:
            return True
    except FileNotFoundError:
        return True
    except OSError:
        return False
    for attempt in range(5):
        try:
            os.replace(path, path + ".1")
            return True
        except OSError as exc:
            if _is_win_lock_err(exc) and attempt < 4:
                time.sleep(0.015 * (attempt + 1))
                continue
            return False
    return False


def _redact_extra(extra: Optional[Mapping[str, JsonVal]]) -> Dict[str, JsonVal]:
    res = _red.sanitize_val(extra, 0) if isinstance(extra, Mapping) else {}
    return res if isinstance(res, dict) else {}


def _write_all(fd: int, raw: bytes) -> bool:
    view, written = memoryview(raw), 0
    while written < len(raw):
        n = os.write(fd, view[written:])
        if n <= 0:
            return False
        written += n
    return True


def _append_line(path: str, line: str) -> bool:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), mode=0o700, exist_ok=True)
    except OSError:
        return False
    lock_dir = path + ".lock"
    if not _acquire_log_lock(lock_dir):
        return False
    rotated, wrote, unlocked = True, False, True
    try:
        rotated = _rotate_if_needed(path)
        raw, flags = (line + "\n").encode("utf-8", errors="replace"), os.O_WRONLY | os.O_CREAT | os.O_APPEND
        for attempt in range(5):
            try:
                fd = os.open(path, flags, 0o600)
                try:
                    wrote = _write_all(fd, raw)
                    break
                finally:
                    os.close(fd)
            except OSError as exc:
                if _is_win_lock_err(exc) and attempt < 4:
                    time.sleep(0.015 * (attempt + 1))
                    continue
                break
    finally:
        try:
            os.rmdir(lock_dir)
        except OSError:
            unlocked = False
    return rotated and wrote and unlocked


def sanitize_elapsed_ms(val: object) -> Optional[float]:  # noqa: OBJECT_OK
    """Accept finite non-negative durations up to `MAX_ELAPSED_MS`, rejecting bools, overflow, and bogus uptime deltas."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    try:
        out = float(val)
    except (OverflowError, ValueError):
        return None
    return round(out, 1) if (math.isfinite(out) and 0.0 <= out <= MAX_ELAPSED_MS) else None


def log_event(
    component: str,
    event: str,
    message: str,
    *,
    level: str = "error",
    exc: Optional[BaseException] = None,
    elapsed_ms: Optional[float] = None,
    extra: Optional[Mapping[str, JsonVal]] = None,
    log_path: Optional[str] = None,
) -> bool:
    """Append one redacted JSONL error/warn/slow event without ever raising."""
    try:
        target = error_log_path(log_path)
        if not target:
            return False
        now = time.time()
        comp_clean = redact_text(str(component or "unknown")).strip()[:64] or "unknown"
        lvl_raw = str(level or "error").strip().lower()
        lvl_clean = lvl_raw if lvl_raw in ("error", "warn", "slow", "info", "debug") else "error"
        ev_clean = redact_text(str(event or "error")).strip()[:64] or "error"
        msg_clean = redact_text(message or (f"{type(exc).__name__}: {exc}" if exc else "")).strip()[:600]
        rec: JsonMap = {
            "ts": round(now, 3),
            "iso": datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "host": anonymize_host(),
            "os": _os_tag(),
            "platform": platform.platform()[:80],
            "py": platform.python_version(),
            "pluginVersion": plugin_version(),
            "component": comp_clean,
            "level": lvl_clean,
            "event": ev_clean,
            "fingerprint": compute_fingerprint(comp_clean, ev_clean, msg_clean),
            "message": msg_clean,
        }
        if exc is not None:
            rec["traceback"] = redact_text("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))[-1500:]
        if elapsed_ms is not None:
            clean_ms = sanitize_elapsed_ms(elapsed_ms)
            if clean_ms is not None:
                rec["elapsedMs"] = clean_ms
        clean_extra = _redact_extra(extra)
        if clean_extra:
            rec["extra"] = clean_extra
        return _append_line(target, json.dumps(rec, ensure_ascii=False))
    except Exception:  # noqa: BROAD_EXCEPT_OK
        return False


def log_slow(
    component: str,
    elapsed_ms: float,
    threshold_ms: float,
    extra: Optional[Mapping[str, JsonVal]] = None,
    log_path: Optional[str] = None,
) -> bool:
    """Record a `slow_execution` event when `elapsed_ms >= threshold_ms` and within sanity bounds."""
    clean_ms = sanitize_elapsed_ms(elapsed_ms)
    if clean_ms is None or clean_ms < threshold_ms:
        return False
    return log_event(
        component, "slow_execution", f"{component} took {clean_ms:.0f}ms (threshold {threshold_ms:.0f}ms)",
        level="slow", elapsed_ms=clean_ms, extra=extra, log_path=log_path,
    )


def safe_ts(val: JsonVal) -> Optional[float]:
    """Parse finite timestamp/numeric scalar rejecting bools, NaN, Inf, and overflow."""
    if isinstance(val, bool) or not isinstance(val, (int, float, str)):
        return None
    try:
        out = float(val)
        return out if (math.isfinite(out) and 0.0 <= out <= 4102444800.0) else None
    except (ValueError, OverflowError):
        return None


def read_local_events(
    path: Optional[str] = None,
    since_ts: float = 0.0,
    limit: int = 500,
    errors_out: Optional[List[str]] = None,
) -> List[JsonMap]:
    """Read recent JSONL events from `.jsonl.1` and `.jsonl`, recording any read/stat errors."""
    target = path or error_log_path()
    if not target:
        return []
    out: List[JsonMap] = []
    for cand, label in ((target + ".1", "agy-omo-errors.jsonl.1"), (target, "agy-omo-errors.jsonl")):
        try:
            if not stat.S_ISREG(os.stat(cand).st_mode):
                continue
            with open(cand, "r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    s = line.strip()
                    if not s.startswith("{"):
                        continue
                    try:
                        obj = json.loads(s)
                    except (ValueError, RecursionError):
                        continue
                    ts = safe_ts(obj.get("ts")) if isinstance(obj, dict) else None
                    if ts is not None and ts >= since_ts:
                        out.append(obj)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            if errors_out is not None:
                errors_out.append(f"{label}: {type(exc).__name__}")
    return out[-max(1, int(limit)):]
