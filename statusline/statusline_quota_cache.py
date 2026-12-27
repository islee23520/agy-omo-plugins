#!/usr/bin/env python3
"""Fast read-only quota cache readers, timestamp normalization, and non-blocking refresh trigger."""
from __future__ import annotations

import json, math, os, re, subprocess, sys  # noqa: E401
from typing import Dict, List, Optional, Tuple, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

CODEX_TTL_SEC = 120.0
CODEX_COOLDOWN_SEC = 60.0
CODEX_MAX_AGE_SEC = 1800.0
CLAUDE_MAX_AGE_SEC = 21600.0
AGY_TTL_SEC = 300.0
AGY_COOLDOWN_SEC = 120.0
AGY_MAX_AGE_SEC = 900.0
STALE_FUTURE_RESET_MAX_AGE_SEC = 21600.0
_ISO_FRAC_RE, _NUM_RE = re.compile(r"\.\d+"), re.compile(r"^[+-]?\d+(?:\.\d+)?$")
_WIN_SPAWN_BUDGET, _WIN_SPAWN_USED, _WIN_IN_JOB_CACHE = 1, 0, None  # type: Optional[bool]


def _is_finite_num(val: JsonVal) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def parse_epoch(val: JsonVal) -> Optional[float]:
    """Parse Unix epoch (s or ms), numeric string, or ISO-8601 timestamp into UTC seconds."""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        num = float(val)
        return ((num / 1000.0) if num > 1e12 else (num if num > 0 else None)) if math.isfinite(num) else None
    text = val.strip() if isinstance(val, str) else ""
    if not text:
        return None
    if _NUM_RE.match(text):
        num = float(text)
        return ((num / 1000.0) if num > 1e12 else (num if num > 0 else None)) if math.isfinite(num) else None
    try:
        import datetime  # noqa: PLC0415
        dt = datetime.datetime.fromisoformat(_ISO_FRAC_RE.sub("", text[:-1] + "+00:00" if text[-1] in ("Z", "z") else text))
        ts = (dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt).timestamp()
        return ts if (math.isfinite(ts) and ts > 0) else None
    except ValueError:
        return None


def _cache_path(env_key: str, filename: str) -> Optional[str]:
    ov = os.environ.get(env_key, "").strip()
    if ov:
        return ov
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return None
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "cache", filename)


def codex_rate_limits_path() -> Optional[str]: return _cache_path("OMO_CODEX_RATE_LIMITS_PATH", "codex-rate-limits.json")
def claude_rate_limits_path() -> Optional[str]: return _cache_path("OMO_CLAUDE_RATE_LIMITS_PATH", "claude-rate-limits.json")
def claude_usage_cache_path() -> Optional[str]: return _cache_path("OMO_CLAUDE_USAGE_CACHE_PATH", "claude-usage-cache.json")
def agy_usage_cache_path() -> Optional[str]: return _cache_path("OMO_AGY_USAGE_CACHE_PATH", "agy-usage.json")


def read_json(path: Optional[str]) -> Optional[JsonMap]:
    """Read a JSON dict file cleanly, returning None on missing or malformed JSON."""
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _norm_codex_win(raw: JsonVal) -> Optional[JsonMap]:
    if not isinstance(raw, dict):
        return None
    used = raw.get("usedPercent") if "usedPercent" in raw else raw.get("used_percent")
    w_min = raw.get("windowDurationMins") if "windowDurationMins" in raw else raw.get("window_minutes")
    if not (_is_finite_num(used) and _is_finite_num(w_min)):
        return None
    resets = parse_epoch(raw.get("resetsAt") if "resetsAt" in raw else raw.get("resets_at"))
    return {"used_percent": float(used), "window_minutes": float(w_min), **({"resets_at": resets} if resets is not None else {})}


def normalize_codex_rate_limits(raw: JsonVal) -> Optional[JsonMap]:
    """Normalize official `codex app-server` or rollout rate_limits into canonical snake_case."""
    if not isinstance(raw, dict):
        return None
    cands: List[JsonMap] = [raw]
    by_id = raw.get("rateLimitsByLimitId")
    if isinstance(by_id, dict):
        if isinstance(by_id.get("codex"), dict):
            cands.append(by_id["codex"])
        cands.extend(v for k, v in by_id.items() if k != "codex" and isinstance(v, dict))
    for src in cands:
        out = {k: win for k in ("primary", "secondary") for win in (_norm_codex_win(src.get(k)),) if win is not None}
        if out:
            return out
    return None


def newest_codex_files(codex_home: str, limit: int = 8) -> List[str]:
    """Return newest local `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` paths."""
    sess_dir = os.path.join(codex_home, "sessions")
    if not os.path.isdir(sess_dir):
        return []
    found: List[str] = []
    _dirs = lambda p: sorted((d for d in os.listdir(p) if d.isdigit()), reverse=True) if os.path.isdir(p) else []
    for y in _dirs(sess_dir):
        for m in _dirs(os.path.join(sess_dir, y)):
            for day in _dirs(os.path.join(sess_dir, y, m)):
                dd = os.path.join(sess_dir, y, m, day)
                for fn in sorted((f for f in os.listdir(dd) if f.startswith("rollout-") and f.endswith(".jsonl")), reverse=True):
                    found.append(os.path.join(dd, fn))
                    if len(found) >= limit:
                        return found
    return found


def has_future_codex_reset(rl: Optional[JsonMap], now: float) -> bool:
    """Return True if at least one normalized Codex rate-limit window resets in the future."""
    return isinstance(rl, dict) and any(
        isinstance(rl.get(k), dict) and (parse_epoch(rl[k].get("resets_at")) or 0.0) > now
        for k in ("primary", "secondary")
    )


def _has_future_agy_reset(q: Dict[str, JsonMap], now: float) -> bool:
    return any(isinstance(b, dict) and (parse_epoch(b.get("reset_time")) or 0.0) > now for b in q.values())


def read_codex_rollout_rl_with_mtime(files: List[str], min_mtime: float = 0.0, now: Optional[float] = None) -> Tuple[Optional[JsonMap], float]:
    """Read newest active `rate_limits` record and its file mtime from Codex rollout JSONL files."""
    stamped: List[Tuple[float, str]] = []
    for fp in files:
        try:
            mt = os.path.getmtime(fp)
            if mt > min_mtime:
                stamped.append((mt, fp))
        except OSError:
            continue
    for mt, fp in sorted(stamped, key=lambda item: item[0], reverse=True):
        try:
            with open(fp, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 65536))
                lines = f.read().splitlines()
        except OSError:
            continue
        for raw in reversed(lines):
            if b"rate_limits" not in raw:
                continue
            try:
                obj = json.loads(raw.decode("utf-8", errors="ignore"))
            except ValueError:
                continue
            pl = obj.get("payload") if isinstance(obj, dict) else None
            rl = normalize_codex_rate_limits(pl.get("rate_limits") if isinstance(pl, dict) else None)
            if rl and (now is None or has_future_codex_reset(rl, now)):
                return rl, mt
    return None, 0.0


def read_codex_rollout_rl(files: List[str]) -> Optional[JsonMap]:
    """Read newest `rate_limits` record from Codex rollout JSONL files."""
    return read_codex_rollout_rl_with_mtime(files)[0]


def load_cached_codex_rate_limits(now: float, max_age: float = CODEX_MAX_AGE_SEC) -> Tuple[Optional[JsonMap], float]:
    """Read cached `codex app-server` rate limits if fresh or still within an active future reset."""
    obj = read_json(codex_rate_limits_path())
    ts_raw = obj.get("ts") if obj else None
    ts = float(ts_raw) if _is_finite_num(ts_raw) else 0.0
    if not obj or ts <= 0.0:
        return None, 0.0
    rl = normalize_codex_rate_limits(obj.get("rate_limits"))
    age = now - ts
    eff_max = STALE_FUTURE_RESET_MAX_AGE_SEC if (max_age == CODEX_MAX_AGE_SEC and has_future_codex_reset(rl, now)) else max_age
    return (rl, ts) if age <= eff_max else (None, 0.0)


def _in_windows_job() -> bool:
    global _WIN_IN_JOB_CACHE
    if _WIN_IN_JOB_CACHE is not None: return _WIN_IN_JOB_CACHE
    if sys.platform != "win32": return True
    try:
        import ctypes  # noqa: PLC0415
        k32, res = ctypes.windll.kernel32, ctypes.c_int(0)
        _WIN_IN_JOB_CACHE = bool(k32.IsProcessInJob(k32.GetCurrentProcess(), None, ctypes.byref(res)) and res.value)
    except (AttributeError, OSError): _WIN_IN_JOB_CACHE = False
    return _WIN_IN_JOB_CACHE


def can_spawn_bg() -> bool:
    """Return False when the per-render Windows background spawn budget is exhausted."""
    return not (os.name == "nt" and (not os.environ.get("PYTEST_CURRENT_TEST", "").strip() or os.environ.get("OMO_ENFORCE_WIN_SPAWN_BUDGET", "").strip() == "1") and _WIN_SPAWN_USED >= _WIN_SPAWN_BUDGET)


def reset_win_spawn_budget() -> None:
    """Reset the per-render Windows background probe spawn counter."""
    global _WIN_SPAWN_USED
    _WIN_SPAWN_USED = 0


def spawn_detached(cmd: List[str]) -> bool:
    """Spawn a detached background child process, avoiding unnecessary `WinError 5` breakaway retries."""
    global _WIN_SPAWN_USED
    if not can_spawn_bg(): return False
    base = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    attempts: Tuple[Dict[str, Union[bool, int]], ...] = (({"creationflags": base | 0x01000000}, {"creationflags": base}) if _in_windows_job() else ({"creationflags": base},)) if os.name == "nt" else ({"start_new_session": True},)
    for kw in attempts:
        try:
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
            if os.name == "nt": _WIN_SPAWN_USED += 1
            return True
        except OSError: continue
    return False


def _has_hc_bin() -> bool:
    import shutil  # noqa: PLC0415

    is_win, home = os.name == "nt", os.path.expanduser("~")
    cands = (os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), "Programs", "herdr-core", "hc.exe"), os.path.join(home, ".local", "bin", "hc.exe"), os.path.join(home, ".bun", "bin", "hc.exe")) if is_win else (os.path.join(home, ".local", "bin", "hc"), os.path.join(home, ".bun", "bin", "hc"), "/opt/homebrew/bin/hc", "/usr/local/bin/hc")
    return any(os.path.isfile(p) and (is_win or os.access(p, os.X_OK)) for p in cands) or bool(shutil.which("hc.exe" if is_win else "hc") or (is_win and shutil.which("hc")))


def _maybe_spawn_refresh(cpath: Optional[str], flag: str, now: float, ttl: float, cooldown: float, require_hc: bool = False) -> bool:
    if not cpath or not can_spawn_bg() or (os.environ.get("PYTEST_CURRENT_TEST", "").strip() and os.environ.get("OMO_ALLOW_BG_PROBE_IN_TEST", "").strip() != "1"):
        return False
    obj = read_json(cpath)
    ts_raw = obj.get("ts") if obj else None
    if _is_finite_num(ts_raw) and (now - float(ts_raw)) < ttl: return False
    lock_path = cpath + ".lock"
    try:
        if (os.path.isfile(lock_path) and (now - os.path.getmtime(lock_path)) < cooldown) or (require_hc and not _has_hc_bin()): return False
        os.makedirs(os.path.dirname(os.path.abspath(lock_path)), mode=0o700, exist_ok=True)
        with open(lock_path, "w", encoding="utf-8") as f: f.write(f"{now:.3f}\n")
    except OSError: return False
    probe_script = os.path.join(_THIS_DIR, "statusline_quota_probes.py")
    return os.path.isfile(probe_script) and spawn_detached([sys.executable, "-X", "utf8", "-I", "-S", probe_script, flag])


def maybe_spawn_codex_refresh(now: float, ttl: float = CODEX_TTL_SEC, cooldown: float = CODEX_COOLDOWN_SEC) -> bool: return _maybe_spawn_refresh(codex_rate_limits_path(), "--codex", now, ttl, cooldown)
def maybe_spawn_agy_refresh(now: float, ttl: float = AGY_TTL_SEC, cooldown: float = AGY_COOLDOWN_SEC) -> bool: return _maybe_spawn_refresh(agy_usage_cache_path(), "--agy", now, ttl, cooldown)
def maybe_spawn_claude_fleet_refresh(now: float, ttl: float = 300.0, cooldown: float = 300.0) -> bool: return _maybe_spawn_refresh(claude_rate_limits_path(), "--claude-fleet", now, ttl, cooldown, require_hc=True)
def maybe_spawn_claude_usage_refresh(now: float, ttl: float = 30.0, cooldown: float = 30.0) -> bool: return _maybe_spawn_refresh(claude_usage_cache_path(), "--claude-usage", now, ttl, cooldown)


def load_cached_claude_rate_limits(
    now: float, max_age: float = CLAUDE_MAX_AGE_SEC, trigger_refresh: bool = False
) -> Optional[JsonMap]:
    """Read bridged official Claude Code `statusLine` rate limits if fresh within `max_age`."""
    obj = read_json(claude_rate_limits_path())
    ts = float(obj["ts"]) if (obj and _is_finite_num(obj.get("ts"))) else 0.0
    if trigger_refresh and (not obj or ts <= 0.0 or (now - ts) > 300.0):
        maybe_spawn_claude_fleet_refresh(now)
    if not obj or ts <= 0.0 or (now - ts) > max_age:
        return None
    out: JsonMap = {}
    for k in ("five_hour", "seven_day"):
        ent = obj.get(k)
        if isinstance(ent, dict) and _is_finite_num(ent.get("used_percentage")):
            resets = parse_epoch(ent.get("resets_at"))
            out[k] = {"used_percentage": max(0.0, min(100.0, float(ent["used_percentage"]))), **({"resets_at": resets} if resets is not None else {})}
    return out or None


def load_cached_agy_quota_with_ts(
    now: float, max_age: float = AGY_MAX_AGE_SEC, trigger_refresh: bool = False
) -> Tuple[Optional[Dict[str, JsonMap]], float]:
    """Load cached `agy usage --json` quota buckets and timestamp, optionally spawning background refresh."""
    if trigger_refresh:
        maybe_spawn_agy_refresh(now)
    obj = read_json(agy_usage_cache_path())
    ts = float(obj["ts"]) if (obj and _is_finite_num(obj.get("ts"))) else 0.0
    q = obj.get("quota") if obj else None
    if not obj or ts <= 0.0 or not isinstance(q, dict) or not q:
        return None, 0.0
    eff_max = STALE_FUTURE_RESET_MAX_AGE_SEC if (max_age == AGY_MAX_AGE_SEC and _has_future_agy_reset(q, now)) else max_age
    if (now - ts) > eff_max:
        return None, 0.0
    out: Dict[str, JsonMap] = {}
    for k, b in q.items():
        if not isinstance(k, str) or not isinstance(b, dict):
            continue
        ent: JsonMap = dict(b)
        ep = parse_epoch(ent.get("reset_time"))
        if ep is not None:
            ent["reset_in_seconds"] = max(0.0, ep - now)
        out[k] = ent
    return (out, ts) if out else (None, 0.0)


def load_cached_agy_quota(now: float, max_age: float = AGY_MAX_AGE_SEC, trigger_refresh: bool = False) -> Optional[Dict[str, JsonMap]]:
    """Load cached `agy usage --json` quota buckets with live-recomputed countdown seconds."""
    return load_cached_agy_quota_with_ts(now, max_age=max_age, trigger_refresh=trigger_refresh)[0]
