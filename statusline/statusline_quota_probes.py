#!/usr/bin/env python3
"""Official unmodified CLI quota probes (`codex app-server` and `agy usage --json`)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Dict, List, Optional

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
import statusline_quota_cache as qc  # noqa: E402
import statusline_quota_fleet as qf  # noqa: E402
from statusline_quota_cache import JsonMap, JsonVal  # noqa: E402

pull_claude_rate_limits_from_fleet = qf.pull_claude_rate_limits_from_fleet
pull_codex_rate_limits_from_fleet = qf.pull_codex_rate_limits_from_fleet


def _find_bin(name: str) -> Optional[str]:
    is_win = os.name == "nt"
    home = os.path.expanduser("~")
    extras = qf.extra_bin_dirs(is_win, home)
    exts = (".exe", ".cmd", ".bat", "") if is_win else ("",)
    for ext in exts:
        found = shutil.which(name + ext)
        if found:
            return found
    for d in extras:
        for ext in exts:
            cand = os.path.join(d, name + ext)
            if os.path.isfile(cand) and (is_win or os.access(cand, os.X_OK)):
                return cand
    return None


def _cmd_for(binary: str, *args: str) -> List[str]:
    return ["cmd", "/c", binary, *args] if (os.name == "nt" and binary.lower().endswith((".cmd", ".bat"))) else [binary, *args]


def _win_flags() -> Dict[str, int]:
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if os.name == "nt" else {}


def _kill_proc(proc: Optional[subprocess.Popen[str]]) -> None:
    if proc is None or proc.poll() is not None: return
    try:
        if os.name == "nt": subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0, **_win_flags())
        proc.terminate(); proc.wait(timeout=1.5)
    except (OSError, subprocess.SubprocessError):
        try: proc.kill()
        except OSError: return


def _close_proc(proc: Optional[subprocess.Popen[str]]) -> None:
    if proc is None: return
    _kill_proc(proc)
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            try: stream.close()
            except OSError: continue


def _codex_fleet_fallback(write_cache: bool) -> Optional[JsonMap]:
    if not write_cache:
        return None
    now = time.time()
    cdx_home = os.environ.get("OMO_CODEX_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".codex")
    cached_rl, cache_ts = qc.load_cached_codex_rate_limits(now)
    files = qc.newest_codex_files(cdx_home, limit=8)
    roll_rl, roll_mt = qc.read_codex_rollout_rl_with_mtime(files, min_mtime=cache_ts if cached_rl else 0.0, now=now) if files else (None, 0.0)
    if roll_rl:
        cpath = qc.codex_rate_limits_path()
        if cpath: statusline_prefs._atomic_write_json(cpath, {"ts": max(roll_mt, now), "source": "codex-rollout", "rate_limits": roll_rl})
        return roll_rl
    return None if os.environ.get("PYTEST_CURRENT_TEST", "").strip() else qf.pull_codex_rate_limits_from_fleet(write_cache=True)


def probe_codex_rate_limits(timeout: float = 6.0, write_cache: bool = True) -> Optional[JsonMap]:
    """Query unmodified `codex app-server` via official stdio JSON-RPC `account/rateLimits/read`."""
    cbin = _find_bin("codex")
    if not cbin:
        return _codex_fleet_fallback(write_cache)
    proc: Optional[subprocess.Popen[str]] = None
    timer: Optional[threading.Timer] = None
    try:
        proc = subprocess.Popen(
            _cmd_for(cbin, "app-server"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", **_win_flags(),
        )
        if not proc.stdin or not proc.stdout:
            return _codex_fleet_fallback(write_cache)
        timer = threading.Timer(max(1.0, float(timeout)), _kill_proc, args=(proc,))
        timer.daemon = True
        timer.start()
        msgs = (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"clientInfo": {"name": "agy-omo-sl", "version": "1.0"}, "capabilities": {}}},
            {"jsonrpc": "2.0", "method": "initialized", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "account/rateLimits/read", "params": {}},
        )
        for m in msgs:
            proc.stdin.write(json.dumps(m) + "\n")
        proc.stdin.flush()
        deadline = time.monotonic() + max(1.0, float(timeout))
        result: Optional[JsonMap] = None
        for _ in range(512):
            if time.monotonic() >= deadline:
                break
            line = proc.stdout.readline()
            if not line:
                break
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            if isinstance(obj, dict) and obj.get("id") == 2:
                res = obj.get("result")
                result = res if isinstance(res, dict) else None
                break
        if not result:
            return _codex_fleet_fallback(write_cache)
        rl_raw = result.get("rateLimits")
        rl = qc.normalize_codex_rate_limits(rl_raw) or qc.normalize_codex_rate_limits(result)
        if not rl:
            return _codex_fleet_fallback(write_cache)
        plan = rl_raw.get("planType") if isinstance(rl_raw, dict) else None
        payload: JsonMap = {"ts": time.time(), "source": "codex-app-server", "rate_limits": rl}
        if isinstance(plan, str) and plan:
            payload["plan_type"] = plan
        cpath = qc.codex_rate_limits_path() if write_cache else None
        if cpath:
            statusline_prefs._atomic_write_json(cpath, payload)
        return rl
    except (OSError, ValueError, subprocess.SubprocessError):
        return _codex_fleet_fallback(write_cache)
    finally:
        if timer is not None:
            timer.cancel()
        _close_proc(proc)


def parse_agy_usage_json(payload: JsonVal, now: float) -> Dict[str, JsonMap]:
    """Convert official `agy usage --json` output into statusline `quota` bucket dicts."""
    if not isinstance(payload, dict):
        return {}
    cmd_obj = payload.get("command") if isinstance(payload.get("command"), dict) else {}
    data = cmd_obj.get("data") if isinstance(cmd_obj.get("data"), dict) else payload
    groups = data.get("groups") if isinstance(data, dict) else None
    if not isinstance(groups, list):
        return {}
    out: Dict[str, JsonMap] = {}
    for grp in groups:
        for b in (grp.get("buckets") if isinstance(grp, dict) and isinstance(grp.get("buckets"), list) else ()):
            if not isinstance(b, dict):
                continue
            bid, rem = b.get("id"), b.get("remaining_fraction")
            if not isinstance(bid, str) or not bid or not qc._is_finite_num(rem):
                continue
            entry: JsonMap = {"remaining_fraction": float(rem)}
            rt = b.get("reset_time")
            if isinstance(rt, str) and rt.strip():
                entry["reset_time"] = rt.strip()
                ep = qc.parse_epoch(rt)
                if ep is not None:
                    entry["reset_in_seconds"] = max(0.0, ep - now)
            out[bid] = entry
    return out


def probe_agy_usage(timeout: float = 15.0, write_cache: bool = True) -> Optional[Dict[str, JsonMap]]:
    """Run unmodified official `agy usage --json` and cache parsed quota buckets."""
    abin = _find_bin("agy")
    if not abin:
        return None
    try:
        res = subprocess.run(_cmd_for(abin, "usage", "--json"), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **_win_flags())
        if res.returncode != 0 or not res.stdout.strip():
            return None
        parsed = parse_agy_usage_json(json.loads(res.stdout), time.time())
        if not parsed:
            return None
        cpath = qc.agy_usage_cache_path() if write_cache else None
        if cpath:
            statusline_prefs._atomic_write_json(cpath, {"ts": time.time(), "source": "agy-usage-cli", "quota": parsed})
        return parsed
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def probe_agy_account(timeout: float = 5.0, write_cache: bool = True) -> Optional[JsonMap]:
    """Run unmodified official `agy login --status` and cache the active signed-in account."""
    abin = _find_bin("agy")
    if not abin:
        return None
    try:
        res = subprocess.run(_cmd_for(abin, "login", "--status"), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **_win_flags())
        parsed = qf.parse_agy_account_output(res.stdout, res.stderr)
        if parsed is not None:
            payload: JsonMap = {"ts": time.time(), "source": "agy-login-status", "signed_in": True, "account": parsed[0], "auth_method": parsed[1]}
        elif res.returncode != 0 or "not signed in" in f"{res.stdout} {res.stderr}".lower():
            payload = {"ts": time.time(), "source": "agy-login-status", "signed_in": False, "account": "", "auth_method": ""}
        else:
            return None
        cpath = qf.agy_account_cache_path() if write_cache else None
        if cpath:
            statusline_prefs._atomic_write_json(cpath, payload)
        return payload
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def preview_payload() -> JsonMap:
    """Build a statusline preview payload from freshest snapshot, cached `agy usage`, or sample defaults."""
    cols = shutil.get_terminal_size((120, 24)).columns
    sample: JsonMap = {
        "terminal_width": cols,
        "quota": {"gemini-5h": {"remaining_fraction": 0.82, "reset_in_seconds": 11700}, "gemini-weekly": {"remaining_fraction": 0.46, "reset_in_seconds": 302400}, "3p-weekly": {"remaining_fraction": 0.88, "reset_in_seconds": 241200}},
        "context_window": {"used_percentage": 42, "context_window_size": 1000000, "total_input_tokens": 73000, "total_output_tokens": 387000},
    }
    snap = qc.read_json(statusline_prefs.snapshot_path())
    snap_q = snap.get("quota") if (snap and isinstance(snap.get("quota"), dict) and snap["quota"]) else None
    snap_ts = float(snap["ts"]) if (snap and qc._is_finite_num(snap.get("ts"))) else 0.0
    if snap and isinstance(snap.get("context_window"), dict):
        sample["context_window"] = snap["context_window"]
    cached_q, cached_ts = qc.load_cached_agy_quota_with_ts(time.time(), trigger_refresh=False)
    if cached_q and (not snap_q or cached_ts > snap_ts):
        sample["quota"] = cached_q
    elif snap_q:
        sample["quota"] = snap_q
    return sample


def refresh_all(timeout: float = 15.0) -> JsonMap:
    """Synchronously refresh official Codex (`app-server`), Antigravity (`agy usage --json`), and fleet caches."""
    cdx = probe_codex_rate_limits(timeout=min(timeout, 8.0), write_cache=True)
    if cdx is None:
        cdx = qf.pull_codex_rate_limits_from_fleet(write_cache=True)
    agy = probe_agy_usage(timeout=timeout, write_cache=True)
    acct = probe_agy_account(timeout=min(timeout, 5.0), write_cache=True)
    cld = qf.pull_claude_rate_limits_from_fleet(write_cache=True)
    return {"codex": bool(cdx), "agy": bool(agy), "agy_account": bool(acct and acct.get("signed_in")), "claude_fleet": bool(cld), "codex_rate_limits": cdx, "agy_quota_buckets": sorted(agy.keys()) if agy else []}


def probe_claude_usage() -> JsonMap:
    """Refresh local Claude project JSONL usage cache off the statusline render thread."""
    import statusline_agents  # noqa: PLC0415
    cld_home = os.environ.get("OMO_CLAUDE_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".claude")
    now = time.time()
    t5, f5 = statusline_agents._read_claude_usage(cld_home, now, statusline_agents.WINDOWS_SEC["5h"], allow_sync=True)
    t7, f7 = statusline_agents._read_claude_usage(cld_home, now, statusline_agents.WINDOWS_SEC["weekly"], allow_sync=True)
    return {"ok": True, "t5": t5, "f5": f5, "t7": t7, "f7": f7}


def main(argv: List[str]) -> int:
    """CLI entrypoint for detached background refresh or explicit `agy-omo sl refresh`."""
    if "--codex" in argv: res = probe_codex_rate_limits(); out: JsonVal = {"ok": bool(res), "rate_limits": res}
    elif "--agy" in argv: res = probe_agy_usage(); out = {"ok": bool(res), "quota": res}
    elif "--agy-account" in argv: res = probe_agy_account(); out = {"ok": bool(res), "account": res}
    elif "--claude-fleet" in argv: res = pull_claude_rate_limits_from_fleet(); out = {"ok": bool(res), "rate_limits": res}
    elif "--claude-usage" in argv: out = probe_claude_usage()
    else: out = refresh_all()
    if "--json" in argv: print(json.dumps(out, indent=(None if any(f in argv for f in ("--codex", "--agy", "--agy-account", "--claude-fleet", "--claude-usage")) else 2), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
