#!/usr/bin/env python3
"""3-layer `hc` child-lane lifecycle guard: parent binding, MCP EOF cleanup, and orphan pruning."""
from __future__ import annotations

import argparse, atexit, json, os, signal, subprocess, sys, threading  # noqa: E401
from typing import Dict, Final, List, Mapping, Optional, Set, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import dori_handshake, hook_state, proc_liveness  # noqa: E401, E402
from harness_probe import _extended_env, find_binary  # noqa: E402

OWNER_LABEL_KEY: Final[str] = "omo_owner"
OWNER_LABEL_VAL: Final[str] = "agy-omo"
_PARENT_ENV_KEYS: Final[Tuple[str, ...]] = ("HERDR_TERMINAL", "HC_TERMINAL", "DORI_TERMINAL")
_TERM_ABSENT_MARKERS: Final[Tuple[str, ...]] = (
    "terminal_not_found", "terminal not found", "no terminal", "no such terminal", "unknown terminal", "terminal does not exist",
)
_TRACKER_LOCK: Final[threading.Lock] = threading.Lock()
_OWNED_LANES: Set[str] = set()
_HANDLERS_INSTALLED: bool = False


def _run_hc_json(hc_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:  # noqa: OBJECT_OK
    try:
        proc = subprocess.run([hc_bin, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=_extended_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, {}, str(exc)
    raw, err = (proc.stdout or "").strip(), (proc.stderr or "").strip()
    try:
        parsed = json.loads(raw) if raw else {}
        return proc.returncode, (parsed if isinstance(parsed, dict) else {}), raw or err
    except json.JSONDecodeError:
        return proc.returncode, {}, raw or err


def _is_not_found(data: Mapping[str, object], raw: str) -> bool:  # noqa: OBJECT_OK
    blob = f"{json.dumps(dict(data), ensure_ascii=False) if data else ''} {raw}".lower()
    if any(m in blob for m in _TERM_ABSENT_MARKERS):
        return True
    err = data.get("error")
    code = str(data.get("code") or (err.get("code") if isinstance(err, Mapping) else "") or "").strip().lower()
    return code in ("not_found", "terminal_not_found") and "machine" not in blob and "host" not in blob


def _ancestor_pids(max_depth: int = 12) -> List[int]:
    if os.name == "nt":
        return [os.getpid(), os.getppid()] if os.getppid() > 0 else [os.getpid()]
    pids, cur = [], os.getpid()
    while cur > 1 and len(pids) < max_depth and cur not in pids:
        pids.append(cur)
        try:
            out = subprocess.run(["ps", "-o", "ppid=", "-p", str(cur)], capture_output=True, text=True, timeout=1).stdout.strip()
            nxt = int(out) if out.isdigit() else 0
        except (OSError, subprocess.SubprocessError, ValueError):
            break
        if nxt <= 1 or nxt == cur: break
        cur = nxt
    return pids


def _norm_dir(path: Optional[str]) -> str:
    if not path or not str(path).strip(): return ""
    try: return os.path.normcase(os.path.realpath(os.path.expanduser(str(path).strip())))
    except OSError: return os.path.normcase(os.path.abspath(str(path).strip()))


def _status_str(term: Mapping[str, object]) -> str:  # noqa: OBJECT_OK
    st = term.get("status")
    return str(st.get("state") or "").strip().lower() if isinstance(st, Mapping) else str(st or "").strip().lower()


def _valid_ls_terminals(rc: int, data: Mapping[str, object]) -> Optional[List[Dict[str, object]]]:  # noqa: OBJECT_OK
    if rc != 0 or data.get("ok") is False or not isinstance(data.get("terminals"), list):
        return None
    out: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for t in data["terminals"]:
        if not isinstance(t, dict) or not isinstance(t.get("address"), str) or not t["address"].strip():
            return None
        out.append(t)
    return out


def _local_live_terminals(hc_bin: str) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    rc, data, _ = _run_hc_json(hc_bin, ["ls", "--json"], timeout=8)
    terms = _valid_ls_terminals(rc, data) or []
    return [t for t in terms if "/" not in str(t["address"]) and str(t.get("state") or "live").strip().lower() == "live"]


def resolve_parent_terminal(hc_bin: Optional[str], cwd: Optional[str] = None) -> Optional[str]:
    """Resolve the enclosing local `hc` parent terminal safely (env -> nearest unique ancestor PID -> unambiguous cwd)."""
    for key in _PARENT_ENV_KEYS:
        val = (os.environ.get(key) or "").strip()
        if val and "/" not in val: return val
    if not hc_bin: return None
    live = _local_live_terminals(hc_bin)
    if not live: return None
    anc_dist = {pid: idx for idx, pid in enumerate(_ancestor_pids())}
    pid_hits: List[Tuple[int, str]] = []
    for t in live:
        addr = str(t["address"])
        rc, detail, _ = _run_hc_json(hc_bin, ["get", "--json", addr], timeout=4)
        if rc != 0 or not detail or detail.get("ok") is False: continue
        t_pid = detail.get("pid")
        fg = detail.get("foreground") if isinstance(detail.get("foreground"), Mapping) else {}
        fg_pid = fg.get("pid")
        dists = [anc_dist[p] for p in (t_pid, fg_pid) if isinstance(p, int) and p in anc_dist]
        if dists: pid_hits.append((min(dists), addr))
    if pid_hits:
        min_d = min(d for d, _ in pid_hits)
        nearest = [a for d, a in pid_hits if d == min_d]
        return nearest[0] if len(nearest) == 1 else None
    target_cwd = _norm_dir(cwd)
    if not target_cwd: return None
    agy_matches = [t for t in live if str(t.get("agent") or "").strip().lower() == "antigravity" and _norm_dir(str(t.get("cwd") or "")) == target_cwd]
    if len(agy_matches) == 1: return str(agy_matches[0]["address"])
    working = [t for t in agy_matches if _status_str(t) == "working"]
    return str(working[0]["address"]) if len(working) == 1 else None


def build_spawn_flags(hc_bin: Optional[str], cwd: Optional[str] = None, target_machine: Optional[str] = None, outlive_parent: bool = False, conv_id: Optional[str] = None) -> Tuple[List[str], Optional[str]]:
    """Build `--parent` / `--outlive-parent` and ownership `--label` flags for `hc run --bg`."""
    is_remote = bool(target_machine and target_machine != "local")
    parent_addr = None if (is_remote or outlive_parent) else resolve_parent_terminal(hc_bin, cwd=cwd)
    flags: List[str] = ["--outlive-parent"] if outlive_parent else (["--parent", parent_addr] if parent_addr else [])
    labels = [f"{OWNER_LABEL_KEY}={OWNER_LABEL_VAL}", f"omo_origin_host={dori_handshake.anonymize_host()}", f"omo_mcp_pid={os.getpid()}"]
    if parent_addr: labels.append(f"omo_parent={parent_addr}")
    if outlive_parent: labels.append("omo_outlive=1")
    if conv_id and str(conv_id).strip():
        safe_conv = "".join(ch for ch in str(conv_id).strip() if ch.isalnum() or ch in ("-", "_"))[:48]
        if safe_conv: labels.append(f"omo_conv={safe_conv}")
    for lbl in labels: flags.extend(["--label", lbl])
    return flags, parent_addr


def register_owned_lane(address: str, outlive: bool = False) -> None:
    """Register a confirmed child `hc` lane spawned by this MCP process for automatic shutdown cleanup."""
    if not address or outlive: return
    with _TRACKER_LOCK: _OWNED_LANES.add(address)


def unregister_owned_lane(address: str) -> None:
    """Unregister a lane after explicit kill/removal."""
    if not address: return
    with _TRACKER_LOCK: _OWNED_LANES.discard(address)


def list_owned_lanes() -> List[str]:
    with _TRACKER_LOCK: return sorted(_OWNED_LANES)


def _kill_and_remove(hc_bin: str, addr: str, kill_first: bool = True) -> bool:
    k_ok = True
    if kill_first:
        rc_k, d_k, raw_k = _run_hc_json(hc_bin, ["kill", "--json", addr], timeout=8)
        k_ok = (rc_k == 0 and d_k.get("ok") is not False) or _is_not_found(d_k, raw_k)
    rc_r, d_r, raw_r = _run_hc_json(hc_bin, ["rm", "--json", addr], timeout=8)
    r_ok = (rc_r == 0 and d_r.get("ok") is not False) or _is_not_found(d_r, raw_r)
    if k_ok and r_ok: hook_state.update_hc_lane_state(addr, status="killed")
    return k_ok and r_ok


def cleanup_owned_lanes(hc_bin: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Idempotently and synchronously kill & remove all non-outlive child `hc` lanes owned by this process."""
    if os.environ.get("OMO_DISABLE_MCP_EXIT_CLEANUP", "").strip() == "1":
        return {"ok": True, "skipped": "disabled_by_env", "cleaned": [], "failed": []}
    with _TRACKER_LOCK:
        addrs = sorted(_OWNED_LANES); _OWNED_LANES.clear()
    if not addrs: return {"ok": True, "cleaned": [], "failed": []}
    resolved = hc_bin or find_binary("hc")
    if not resolved: return {"ok": False, "error": "hc binary not found", "cleaned": [], "failed": addrs}
    cleaned: List[str] = []
    failed: List[str] = []
    for addr in addrs:
        try: (cleaned if _kill_and_remove(resolved, addr, True) else failed).append(addr)
        except (OSError, subprocess.SubprocessError): failed.append(addr)
    return {"ok": not failed, "cleaned": sorted(cleaned), "failed": sorted(failed), "requested": addrs}


def install_shutdown_handlers(hc_bin: Optional[str] = None) -> None:
    """Install idempotent `atexit` and `SIGTERM` cleanup handlers for MCP server exit."""
    global _HANDLERS_INSTALLED
    with _TRACKER_LOCK:
        if _HANDLERS_INSTALLED: return
        _HANDLERS_INSTALLED = True
    atexit.register(cleanup_owned_lanes, hc_bin)
    if os.name != "nt":
        prev_term = signal.getsignal(signal.SIGTERM)

        def _on_term(signum: int, frame: object) -> None:  # noqa: OBJECT_OK
            cleanup_owned_lanes(hc_bin)
            if callable(prev_term): prev_term(signum, frame)
            raise SystemExit(128 + signum)

        try: signal.signal(signal.SIGTERM, _on_term)
        except (ValueError, OSError): return


def _is_orphan_live(addr: str, detail: Mapping[str, object], live_addrs: Optional[Set[str]], local_host_id: str) -> Optional[str]:  # noqa: OBJECT_OK
    labels = detail.get("labels") if isinstance(detail.get("labels"), Mapping) else {}
    if str(labels.get("omo_outlive") or "").strip() == "1": return None
    origin, raw_pid = str(labels.get("omo_origin_host") or "").strip(), str(labels.get("omo_mcp_pid") or "").strip()
    if origin == local_host_id and raw_pid.isdigit():
        mcp_pid = int(raw_pid)
        if mcp_pid > 1 and not proc_liveness.is_pid_alive(mcp_pid): return f"dead_mcp_pid:{mcp_pid}"
    parent_lbl = str(labels.get("omo_parent") or detail.get("parent") or "").strip()
    if live_addrs is not None and "/" not in addr and parent_lbl and "/" not in parent_lbl:
        if (not origin or origin == local_host_id) and parent_lbl not in live_addrs:
            return f"dead_parent:{parent_lbl}"
    return None


def prune_orphan_lanes(hc_bin: Optional[str] = None, dry_run: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Reap dead-owner / dead-parent live `omo-native` lanes and finished `omo-native` records."""
    resolved = hc_bin or find_binary("hc")
    if not resolved: return {"ok": True, "skipped": "hc_not_found", "pruned": [], "kept": [], "errors": []}
    rc_all, data_all, _ = _run_hc_json(resolved, ["ls", "--label", f"{OWNER_LABEL_KEY}={OWNER_LABEL_VAL}", "--all", "--json"], timeout=10)
    owned = _valid_ls_terminals(rc_all, data_all)
    if owned is None: return {"ok": False, "error": "hc ls failed", "pruned": [], "kept": [], "errors": []}
    rc_live, data_live, _ = _run_hc_json(resolved, ["ls", "--json"], timeout=10)
    live_list = _valid_ls_terminals(rc_live, data_live)
    live_addrs: Optional[Set[str]] = ({str(t["address"]) for t in live_list if str(t.get("state") or "live").strip().lower() == "live"} if live_list is not None else None)
    local_host_id = dori_handshake.anonymize_host()
    pruned: List[Dict[str, str]] = []
    kept: List[Dict[str, str]] = []
    errors: List[Dict[str, str]] = []
    for item in owned:
        addr, state = str(item["address"]), str(item.get("state") or "").strip().lower()
        if state != "live":
            if dry_run or _kill_and_remove(resolved, addr, kill_first=False):
                pruned.append({"address": addr, "reason": f"finished:{state or 'done'}"})
            else:
                errors.append({"address": addr, "reason": "rm_failed"})
            continue
        rc_g, detail, _ = _run_hc_json(resolved, ["get", "--json", addr], timeout=5)
        if rc_g != 0 or not detail or detail.get("ok") is False: kept.append({"address": addr, "reason": "get_failed"}); continue
        why = _is_orphan_live(addr, detail, live_addrs, local_host_id)
        if why:
            if dry_run or _kill_and_remove(resolved, addr, kill_first=True): pruned.append({"address": addr, "reason": why})
            else: errors.append({"address": addr, "reason": f"kill_failed:{why}"})
        else:
            kept.append({"address": addr, "reason": "alive"})
    return {"ok": not errors, "dry_run": dry_run, "pruned": pruned, "kept": kept, "errors": errors}


def spawn_background_orphan_prune() -> bool:
    """Spawn a detached non-blocking orphan prune on interactive session start."""
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip() or os.environ.get("OMO_DISABLE_ORPHAN_PRUNE", "").strip() == "1" or not find_binary("hc"):
        return False
    cmd = [sys.executable, "-X", "utf8", "-I", os.path.abspath(__file__), "prune"]
    kw: Dict[str, object] = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": _extended_env()}  # noqa: OBJECT_OK
    if os.name == "nt": kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    else: kw["start_new_session"] = True
    try: subprocess.Popen(cmd, **kw); return True  # type: ignore[arg-type]
    except OSError: return False


def main(argv: Optional[List[str]] = None) -> int:
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(description="Inspect and prune orphan/zombie `hc` child lanes owned by `omo-native`.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status", help="Dry-run scan of live and orphan `omo-native` `hc` lanes.")
    p_pr = sub.add_parser("prune", help="Kill & remove orphan/finished `omo-native` `hc` lanes.")
    p_pr.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    dry = True if args.cmd in (None, "status") else bool(getattr(args, "dry_run", False))
    res = prune_orphan_lanes(dry_run=dry)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") is True else 1


if __name__ == "__main__":
    sys.exit(main())
