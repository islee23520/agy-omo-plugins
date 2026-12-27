#!/usr/bin/env python3
"""Standalone lock-coordinated, secret-redacted JSONL logger for `statusline.py` (zero cross-plugin imports)."""
from __future__ import annotations

import datetime
import json
import os
import platform
import stat
import sys
import time
import traceback
from typing import Dict, Final, Mapping, Optional

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import statusline_log_redactor as _red  # noqa: E402

MAX_LOG_BYTES: Final[int] = 2 * 1024 * 1024
JsonVal = _red.JsonVal
_redact = _red.redact_text


def _log_path(override: Optional[str] = None) -> Optional[str]:
    if os.environ.get("AGY_OMO_DISABLE_ERROR_LOG", "").strip() == "1":
        return None
    raw = (override or "").strip() or os.environ.get("AGY_OMO_ERROR_LOG_PATH", "").strip()
    if raw:
        return os.path.expanduser(raw)
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return None
    omo_home = os.path.expanduser(os.environ.get("OMO_HOME", "").strip() or "~/.omo")
    return os.path.join(omo_home, "logs", "agy-omo-errors.jsonl")


def _is_win_lock(exc: OSError) -> bool:
    return os.name == "nt" and (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32))


def silence_broken_stdout() -> None:
    """Redirect a broken non-TTY stdout fd to devnull so interpreter shutdown exits 0 cleanly."""
    try:
        fd = sys.stdout.fileno()
        if isinstance(fd, int) and fd >= 0 and not os.isatty(fd):
            dn = os.open(os.devnull, os.O_WRONLY)
            try:
                os.dup2(dn, fd)
            finally:
                os.close(dn)
    except (AttributeError, OSError, ValueError):
        return


def _acquire_lock(lock_dir: str, timeout: float = 0.4) -> bool:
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


def _rotate_locked(path: str) -> bool:
    try:
        st = os.stat(path)
        if not stat.S_ISREG(st.st_mode) or st.st_size < MAX_LOG_BYTES:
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
            if _is_win_lock(exc) and attempt < 4:
                time.sleep(0.015 * (attempt + 1))
                continue
            return False
    return False


def _write_all(fd: int, raw: bytes) -> bool:
    view, written = memoryview(raw), 0
    while written < len(raw):
        n = os.write(fd, view[written:])
        if n <= 0:
            return False
        written += n
    return True


def _append(path: str, line: str, lock_timeout: float = 0.4) -> bool:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), mode=0o700, exist_ok=True)
    except OSError:
        return False
    lock_dir = path + ".lock"
    if not _acquire_lock(lock_dir, timeout=lock_timeout):
        return False
    rotated, wrote, unlocked = True, False, True
    try:
        rotated = _rotate_locked(path)
        raw = (line + "\n").encode("utf-8", errors="replace")
        for attempt in range(5):
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
                try:
                    wrote = _write_all(fd, raw)
                    break
                finally:
                    os.close(fd)
            except OSError as exc:
                if _is_win_lock(exc) and attempt < 4:
                    time.sleep(0.015 * (attempt + 1))
                    continue
                break
    finally:
        try:
            os.rmdir(lock_dir)
        except OSError:
            unlocked = False
    return rotated and wrote and unlocked


def log_statusline_event(
    event: str,
    message: str,
    *,
    level: str = "error",
    exc: Optional[BaseException] = None,
    elapsed_ms: Optional[float] = None,
    extra: Optional[Mapping[str, JsonVal]] = None,
    log_path: Optional[str] = None,
    lock_timeout: float = 0.4,
) -> bool:
    """Append one redacted JSONL event to `~/.omo/logs/agy-omo-errors.jsonl` without raising."""
    try:
        target = _log_path(log_path)
        if not target:
            return False
        now = time.time()
        lvl_raw = str(level or "error").strip().lower()
        lvl_clean = lvl_raw if lvl_raw in ("error", "warn", "slow", "info", "debug") else "error"
        ev_clean = _redact(str(event or "error")).strip()[:64] or "error"
        msg = _redact(message or (f"{type(exc).__name__}: {exc}" if exc else "")).strip()[:600]
        rec: Dict[str, JsonVal] = {
            "ts": round(now, 3),
            "iso": datetime.datetime.fromtimestamp(now, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "host": _red.anonymize_host(),
            "os": "windows" if os.name == "nt" else ("macos" if sys.platform == "darwin" else "linux"),
            "platform": platform.platform()[:80],
            "py": platform.python_version(),
            "component": "statusline",
            "level": lvl_clean,
            "event": ev_clean,
            "fingerprint": _red.compute_fingerprint("statusline", ev_clean, msg),
            "message": msg,
        }
        if exc is not None:
            rec["traceback"] = _redact("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))[-1500:]
        if elapsed_ms is not None:
            rec["elapsedMs"] = round(float(elapsed_ms), 1)
        san = _red.sanitize_val(extra, 0) if (isinstance(extra, Mapping) and extra) else None
        if isinstance(san, dict) and san:
            rec["extra"] = san
        return _append(target, json.dumps(rec, ensure_ascii=False), lock_timeout=lock_timeout)
    except Exception:  # noqa: BROAD_EXCEPT_OK
        return False
