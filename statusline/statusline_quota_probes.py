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
from statusline_quota_cache import JsonMap, JsonVal  # noqa: E402


def _find_bin(name: str) -> Optional[str]:
    is_win = os.name == "nt"
    home = os.path.expanduser("~")
    if is_win:
        appdata = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        extras = [os.path.join(home, ".local", "bin"), os.path.join(home, ".bun", "bin"), os.path.join(appdata, "npm"), os.path.join(home, "AppData", "Local", "Microsoft", "WinGet", "Links")]
    else:
        extras = [os.path.join(home, ".local", "bin"), os.path.join(home, ".bun", "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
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
    """Terminate or kill `proc` (and its Windows child tree) safely without touching Python IO buffers."""
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=2.0, **_win_flags())
        proc.terminate()
        proc.wait(timeout=1.5)
    except (OSError, subprocess.SubprocessError):
        try:
            proc.kill()
        except OSError:
            return


def _close_proc(proc: Optional[subprocess.Popen[str]]) -> None:
    if proc is None:
        return
    _kill_proc(proc)
    for stream in (proc.stdin, proc.stdout):
        if stream is not None:
            try:
                stream.close()
            except OSError:
                continue


def probe_codex_rate_limits(timeout: float = 6.0, write_cache: bool = True) -> Optional[JsonMap]:
    """Query unmodified `codex app-server` via official stdio JSON-RPC `account/rateLimits/read`."""
    cbin = _find_bin("codex")
    if not cbin:
        return None
    proc: Optional[subprocess.Popen[str]] = None
    timer: Optional[threading.Timer] = None
    try:
        proc = subprocess.Popen(
            _cmd_for(cbin, "app-server"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", **_win_flags(),
        )
        if not proc.stdin or not proc.stdout:
            return None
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
            return None
        rl_raw = result.get("rateLimits")
        rl = qc.normalize_codex_rate_limits(rl_raw) or qc.normalize_codex_rate_limits(result)
        if not rl:
            return None
        plan = rl_raw.get("planType") if isinstance(rl_raw, dict) else None
        payload: JsonMap = {"ts": time.time(), "source": "codex-app-server", "rate_limits": rl}
        if isinstance(plan, str) and plan:
            payload["plan_type"] = plan
        cpath = qc.codex_rate_limits_path() if write_cache else None
        if cpath:
            statusline_prefs._atomic_write_json(cpath, payload)
        return rl
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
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


def pull_claude_rate_limits_from_fleet(write_cache: bool = True) -> Optional[JsonMap]:
    """Pull the freshest bridged `claude-rate-limits.json` from connected `hc` fleet machines (zero tokens)."""
    for sdir in (os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-native", "scripts"), os.path.join(os.path.dirname(_THIS_DIR), "plugins", "omo-native", "scripts")):
        if os.path.isfile(os.path.join(sdir, "hc_fleet_transport.py")) and sdir not in sys.path:
            sys.path.insert(0, sdir)
    try:
        import hc_fleet_transport  # noqa: PLC0415
        machines = hc_fleet_transport.list_machines()
    except (ImportError, OSError, ValueError, subprocess.SubprocessError):
        return None
    cpath = qc.claude_rate_limits_path()
    cur = qc.read_json(cpath)
    best_ts = float(cur["ts"]) if (cur and qc._is_finite_num(cur.get("ts"))) else 0.0
    best_obj: Optional[JsonMap] = None
    for m in machines:
        name = str(m.get("name") or "")
        if not name or m.get("state") != "connected":
            continue
        try:
            raw = hc_fleet_transport.remote_read(name, ".gemini/antigravity-cli/cache/claude-rate-limits.json")
            if not raw:
                continue
            obj = json.loads(raw.decode("utf-8", errors="ignore"))
        except (OSError, ValueError, subprocess.SubprocessError, hc_fleet_transport.FleetDeployError):
            continue
        ts_raw = obj.get("ts") if isinstance(obj, dict) else None
        if not isinstance(obj, dict) or not qc._is_finite_num(ts_raw) or float(ts_raw) <= best_ts:
            continue
        if any(isinstance(obj.get(k), dict) and qc._is_finite_num(obj[k].get("used_percentage")) for k in ("seven_day", "five_hour")):
            best_ts, best_obj = float(ts_raw), obj
    if best_obj and write_cache and cpath:
        try:
            statusline_prefs._atomic_write_json(cpath, best_obj)
        except OSError:
            return best_obj
    return best_obj


def refresh_all(timeout: float = 15.0) -> JsonMap:
    """Synchronously refresh official Codex (`app-server`), Antigravity (`agy usage --json`), and fleet Claude caches."""
    cdx = probe_codex_rate_limits(timeout=min(timeout, 8.0), write_cache=True)
    agy = probe_agy_usage(timeout=timeout, write_cache=True)
    cld = pull_claude_rate_limits_from_fleet(write_cache=True)
    return {"codex": bool(cdx), "agy": bool(agy), "claude_fleet": bool(cld), "codex_rate_limits": cdx, "agy_quota_buckets": sorted(agy.keys()) if agy else []}


def main(argv: List[str]) -> int:
    """CLI entrypoint for detached background refresh or explicit `agy-omo sl refresh`."""
    if "--codex" in argv:
        res = probe_codex_rate_limits()
        out: JsonVal = {"ok": bool(res), "rate_limits": res}
    elif "--agy" in argv:
        res = probe_agy_usage()
        out = {"ok": bool(res), "quota": res}
    elif "--claude-fleet" in argv:
        res = pull_claude_rate_limits_from_fleet()
        out = {"ok": bool(res), "rate_limits": res}
    else:
        out = refresh_all()
    if "--json" in argv:
        ind = None if any(f in argv for f in ("--codex", "--agy", "--claude-fleet")) else 2
        print(json.dumps(out, indent=ind, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
