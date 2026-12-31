#!/usr/bin/env python3
"""Cross-host quota fleet sync, live AGY quota persistence, and OS binary lookup dirs."""
from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Callable, List, Optional, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
import statusline_quota_cache as qc  # noqa: E402
from statusline_quota_cache import JsonMap, JsonVal  # noqa: E402

LIVE_AGY_PERSIST_INTERVAL_SEC = 60.0
AGY_ACCOUNT_TTL_SEC = 120.0
AGY_ACCOUNT_NEG_TTL_SEC = 600.0
AGY_ACCOUNT_COOLDOWN_SEC = 60.0
AGY_ACCOUNT_MAX_AGE_SEC = 3600.0
_AGY_ACCOUNT_RE = re.compile(r"(?i)signed\s+in\s+as\s+([^\s()]+)(?:\s*\(([^)]+)\))?")


def extra_bin_dirs(is_win: bool, home: str) -> List[str]:
    """Return additional OS-specific CLI binary directories for `agy` and `codex`."""
    import glob  # noqa: PLC0415

    env_extra = [p.strip() for p in os.environ.get("AGY_EXTRA_BIN_DIRS", "").split(os.pathsep) if p.strip()]
    if is_win:
        appdata = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        localapp = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        dirs = [
            *env_extra,
            os.path.join(home, ".local", "bin"),
            os.path.join(home, ".bun", "bin"),
            os.path.join(appdata, "npm"),
            os.path.join(localapp, "Programs", "OpenAI", "Codex", "bin"),
            os.path.join(localapp, "Microsoft", "WinGet", "Links"),
        ]
        dirs.extend(sorted(glob.glob(os.path.join(localapp, "Microsoft", "WinGet", "Packages", "Google.AntigravityCLI_*"))))
        return dirs
    state_bins = sorted(glob.glob(os.path.join(home, ".local", "state", "*", "agent-accounts", "bin")))
    return [
        *env_extra,
        os.path.join(home, ".local", "bin"),
        os.path.join(home, ".bun", "bin"),
        *state_bins,
        "/opt/homebrew/bin",
        "/usr/local/bin",
    ]


def _pull_freshest_fleet_cache(rel_path: str, validator_fn: Callable[[JsonMap], Optional[JsonMap]], best_ts: float) -> Optional[JsonMap]:
    for sdir in (
        os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-native", "scripts"),
        os.path.join(os.path.dirname(_THIS_DIR), "plugins", "omo-native", "scripts"),
    ):
        if os.path.isfile(os.path.join(sdir, "hc_fleet_transport.py")) and sdir not in sys.path:
            sys.path.insert(0, sdir)
    try:
        import subprocess  # noqa: PLC0415
        import hc_fleet_transport  # noqa: PLC0415

        machines = hc_fleet_transport.list_machines()
    except (ImportError, OSError, ValueError, Exception):  # noqa: BROAD_EXCEPT_OK
        return None
    best_obj: Optional[JsonMap] = None
    for m in machines:
        name = str(m.get("name") or "")
        if not name or m.get("state") != "connected":
            continue
        try:
            raw = hc_fleet_transport.remote_read(name, rel_path)
            if not raw:
                continue
            obj = json.loads(raw.decode("utf-8", errors="ignore"))
        except (OSError, ValueError, subprocess.SubprocessError, hc_fleet_transport.FleetDeployError):
            continue
        ts_raw = obj.get("ts") if isinstance(obj, dict) else None
        if not isinstance(obj, dict) or not qc._is_finite_num(ts_raw) or float(ts_raw) <= best_ts:
            continue
        norm = validator_fn(obj)
        if norm is not None:
            best_ts, best_obj = float(ts_raw), norm
    return best_obj


def pull_claude_rate_limits_from_fleet(write_cache: bool = True) -> Optional[JsonMap]:
    """Pull the freshest bridged `claude-rate-limits.json` from connected `hc` fleet machines."""
    cpath = qc.claude_rate_limits_path()
    cur = qc.read_json(cpath)
    best_ts = float(cur["ts"]) if (cur and qc._is_finite_num(cur.get("ts"))) else 0.0

    def _valid(obj: JsonMap) -> Optional[JsonMap]:
        ok = any(isinstance(obj.get(k), dict) and qc._is_finite_num(obj[k].get("used_percentage")) for k in ("seven_day", "five_hour"))
        return obj if ok else None

    best_obj = _pull_freshest_fleet_cache(".gemini/antigravity-cli/cache/claude-rate-limits.json", _valid, best_ts)
    if best_obj and write_cache and cpath:
        try:
            statusline_prefs._atomic_write_json(cpath, best_obj)
        except OSError:
            return best_obj
    return best_obj


def pull_codex_rate_limits_from_fleet(write_cache: bool = True, now: Optional[float] = None) -> Optional[JsonMap]:
    """Pull freshest active `codex-rate-limits.json` (with future reset) from connected `hc` machines."""
    cur_now = time.time() if now is None else float(now)
    cpath = qc.codex_rate_limits_path()
    cur = qc.read_json(cpath)
    cur_rl = qc.normalize_codex_rate_limits(cur.get("rate_limits")) if cur else None
    cur_ts = float(cur["ts"]) if (cur and qc._is_finite_num(cur.get("ts")) and qc.has_future_codex_reset(cur_rl, cur_now)) else 0.0

    def _valid(obj: JsonMap) -> Optional[JsonMap]:
        rl = qc.normalize_codex_rate_limits(obj.get("rate_limits"))
        if not rl or not qc.has_future_codex_reset(rl, cur_now):
            return None
        out: JsonMap = {"ts": float(obj["ts"]), "source": str(obj.get("source") or "hc-fleet"), "rate_limits": rl}
        if isinstance(obj.get("plan_type"), str) and obj.get("plan_type"):
            out["plan_type"] = obj["plan_type"]
        return out

    best_obj = _pull_freshest_fleet_cache(".gemini/antigravity-cli/cache/codex-rate-limits.json", _valid, cur_ts)
    if not best_obj:
        return None
    rl_out = best_obj.get("rate_limits")
    if write_cache and cpath:
        try:
            statusline_prefs._atomic_write_json(cpath, best_obj)
        except OSError:
            return rl_out if isinstance(rl_out, dict) else None
    return rl_out if isinstance(rl_out, dict) else None


def persist_live_agy_quota(quota_obj: JsonVal, now: float) -> bool:
    """Persist live `agy` statusline `quota` payload to `agy-usage.json` (throttled)."""
    if not isinstance(quota_obj, dict) or not quota_obj:
        return False
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip() and os.environ.get("OMO_ALLOW_LIVE_AGY_PERSIST_IN_TEST", "").strip() != "1":
        return False
    cpath = qc.agy_usage_cache_path()
    if not cpath:
        return False
    cur = qc.read_json(cpath)
    cur_ts = float(cur["ts"]) if (cur and qc._is_finite_num(cur.get("ts"))) else 0.0
    if cur_ts > 0.0 and (now - cur_ts) < LIVE_AGY_PERSIST_INTERVAL_SEC:
        return False
    try:
        statusline_prefs._atomic_write_json(cpath, {"ts": now, "source": "agy-statusline-payload", "quota": quota_obj}, retries=1)
        return True
    except OSError:
        return False


def resolve_agy_quota_dict(q: JsonVal, qmode: str, now: float, persist_live: bool = True) -> JsonMap:
    """Persist live `agy` quota if provided, else load cached quota when `qmode != 'off'`."""
    if isinstance(q, dict) and q:
        if persist_live:
            persist_live_agy_quota(q, now)
        return q
    if qmode == "off":
        return {}
    return qc.load_cached_agy_quota(now, trigger_refresh=persist_live) or {}


def agy_account_cache_path() -> Optional[str]:
    """Return path to cached official `agy login --status` account JSON."""
    return qc._cache_path("OMO_AGY_ACCOUNT_CACHE_PATH", "agy-account.json")


def parse_agy_account_output(stdout: str, stderr: str = "") -> Optional[Tuple[str, str]]:
    """Parse `Signed in as <email> (<method>).` from unmodified `agy login --status` output."""
    for raw in (stdout or "", stderr or ""):
        m = _AGY_ACCOUNT_RE.search(raw)
        if m:
            acct = m.group(1).strip().rstrip(".,;:")
            method = (m.group(2) or "").strip()
            if acct:
                return acct, method
    return None


def load_cached_agy_account(now: float, trigger_refresh: bool = False) -> Optional[str]:
    """Load cached active `agy` account email, optionally spawning a detached background refresh."""
    cpath = agy_account_cache_path()
    obj = qc.read_json(cpath)
    if trigger_refresh and cpath:
        eff_ttl = AGY_ACCOUNT_NEG_TTL_SEC if (isinstance(obj, dict) and obj.get("signed_in") is False) else (300.0 if os.name == "nt" else AGY_ACCOUNT_TTL_SEC)
        qc._maybe_spawn_refresh(cpath, "--agy-account", now, eff_ttl, AGY_ACCOUNT_COOLDOWN_SEC)
    ts_raw = obj.get("ts") if obj else None
    ts = float(ts_raw) if qc._is_finite_num(ts_raw) else 0.0
    if not obj or ts <= 0.0 or (now - ts) > AGY_ACCOUNT_MAX_AGE_SEC:
        return None
    if obj.get("signed_in") is False:
        return None
    acct = obj.get("account")
    return acct.strip() if isinstance(acct, str) and acct.strip() else None


def format_agy_account_chip(avail: int, now: float, show_account: bool = True) -> Optional[str]:
    """Format a compact ANSI chip for the active signed-in `agy` account."""
    if not show_account:
        return None
    acct = load_cached_agy_account(now, trigger_refresh=True)
    if not acct:
        return None
    max_len = 36 if avail >= 76 else 20
    lbl = acct if len(acct) <= max_len else (acct[: max_len - 1] + "…")
    return f"{statusline_prefs.DIM}agy{statusline_prefs.RESET} {statusline_prefs.CYAN}{lbl}{statusline_prefs.RESET}"


_SEMVER_RE = re.compile(
    r"^v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-((?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9][0-9]*|[0-9]*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
_NumKey = Tuple[int, str]
_PreIdent = Tuple[int, int, str]


def _strip_single_v(raw: str) -> str:
    s = raw.strip()
    return s[1:] if s.startswith("v") else s


def _parse_semver(raw: object) -> Optional[Tuple[_NumKey, _NumKey, _NumKey, int, Tuple[_PreIdent, ...]]]:  # noqa: OBJECT_OK
    if not isinstance(raw, str):
        return None
    s = raw.strip()
    if len(s) > 256:
        return None
    m = _SEMVER_RE.match(s)
    if not m:
        return None
    pre = m.group(4) or ""
    idents: Tuple[_PreIdent, ...] = tuple(
        (0, len(tok), tok) if (tok.isascii() and tok.isdigit()) else (1, 0, tok) for tok in pre.split(".")
    ) if pre else ()
    g1, g2, g3 = m.group(1), m.group(2), m.group(3)
    return (len(g1), g1), (len(g2), g2), (len(g3), g3), (0 if pre else 1), idents


def format_plugin_update_chip(now: Optional[float] = None) -> Optional[str]:
    """Render compact non-blocking plugin update chip (`↻ vX.Y.Z` or `↑vX.Y.Z`) from local caches only."""
    cur_now = time.time() if now is None else float(now)
    base_cache = os.path.join(os.path.dirname(os.path.abspath(statusline_prefs.prefs_path())), "cache")
    ap_path = os.environ.get("OMO_PLUGIN_APPLY_STATE_PATH", "").strip() or os.path.join(base_cache, "plugin-auto-update.json")
    ck_path = os.environ.get("OMO_PLUGIN_UPDATE_STATE_PATH", "").strip() or os.path.join(base_cache, "plugin-update-state.json")
    pj_path = os.environ.get("OMO_NATIVE_PLUGIN_JSON_PATH", "").strip() or os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-native", "plugin.json")
    ap = qc.read_json(ap_path)
    raw_ts = ap.get("ts") if isinstance(ap, dict) else None
    ts_ok = isinstance(raw_ts, (int, float)) and not isinstance(raw_ts, bool) and raw_ts == raw_ts and -1e12 < raw_ts < 1e12
    if isinstance(ap, dict) and ap.get("status") == "running" and ts_ok:
        age = cur_now - float(raw_ts)
        if -60.0 <= age < 600.0:
            raw_pid = ap.get("pid")
            pid = int(raw_pid) if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) and 0 <= raw_pid <= 2_147_483_647 else -1
            alive = (pid == 0 and age <= 5.0)
            if pid > 0:
                import statusline_native_dedupe as _snd  # noqa: PLC0415

                try: alive = _snd._pid_alive(pid)
                except (OSError, OverflowError, ValueError): alive = False
            if alive:
                raw_t = str(ap.get("target") or "").strip()
                return f"{statusline_prefs.YELLOW}↻ v{_strip_single_v(raw_t)}{statusline_prefs.RESET}" if _parse_semver(raw_t) else f"{statusline_prefs.YELLOW}↻ upd{statusline_prefs.RESET}"
    ck, pj = qc.read_json(ck_path), qc.read_json(pj_path)
    lat_raw = str(ck.get("target") or "").strip() if isinstance(ck, dict) else ""
    inst_raw = str(pj.get("version") or "").strip() if isinstance(pj, dict) else ""
    lat_v, inst_v = _parse_semver(lat_raw), _parse_semver(inst_raw)
    if lat_v and inst_v and lat_v > inst_v:
        return f"{statusline_prefs.YELLOW}↑v{_strip_single_v(lat_raw)}{statusline_prefs.RESET}"
    return None

