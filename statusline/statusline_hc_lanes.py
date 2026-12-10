#!/usr/bin/env python3
"""Non-blocking live `hc` (`herdr-core`) child-lane probe, cache, and merger for statusline."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from typing import Dict, List, Optional, Set, Tuple, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
import statusline_quota_cache as qc  # noqa: E402

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

LIVE_TTL_SEC, LIVE_COOLDOWN_SEC, LIVE_MAX_AGE_SEC, DONE_RETAIN_SEC, MAX_ENRICH, MAX_DEPTH = 4.0, 3.0, 120.0, 1800.0, 6, 3
AGENT_APPS = frozenset({"claude-code", "claude", "codex", "antigravity", "agy", "omo", "opencode", "gemini", "aider", "amp", "cursor"})
GENERIC_TITLES = frozenset({"codex", "claude", "claude code", "antigravity", "agy", "node", "cmd", "cmd.exe", "pwsh", "pwsh.exe", "powershell", "powershell.exe", "bash", "zsh", "sh", "sh.exe"})
TMPL_MODELS: Dict[str, str] = {
    "codex-astra": "codex/astra", "codex-reviewer": "codex/astra", "codex-sol": "codex/sol", "codex-quick": "codex/luna",
    "claude-opus": "claude/opus", "claude-architect": "claude/opus", "claude-reviewer": "claude/opus",
    "claude-worker": "claude/sonnet", "claude-quick": "claude/haiku",
}
INACTIVE_STATUSES = frozenset({"done", "completed", "failed", "blocked", "idle"})
SPINNER_LINE_RE = re.compile(r"^[◦•✶✻✢✽·⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]\s+(.+?)\s*\(\d+[smhd].*?\)")
SPINNER_LEAD_RE = re.compile(r"^[◦•✶✻✢✽·⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏\s]+")
MODEL_ARG_RE = re.compile(r"(?:^|\s)(?:-m|--model)\s+([^\s\"']+|\"[^\"]+\"|'[^']+')")


def _win_flags(detached: bool = False) -> Dict[str, int]:
    if os.name != "nt":
        return {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | (getattr(subprocess, "DETACHED_PROCESS", 0x00000008) if detached else 0)
    return {"creationflags": flags}


def _find_hc_bin() -> Optional[str]:
    is_win = os.name == "nt"
    for nm in (("hc.exe", "hc") if is_win else ("hc",)):
        found = shutil.which(nm)
        if found:
            return found
    home = os.path.expanduser("~")
    if is_win:
        la = os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local")
        cands = (os.path.join(la, "Programs", "herdr-core", "hc.exe"), os.path.join(home, ".local", "bin", "hc.exe"), os.path.join(home, ".bun", "bin", "hc.exe"))
    else:
        cands = (os.path.join(home, ".local", "bin", "hc"), "/opt/homebrew/bin/hc", "/usr/local/bin/hc")
    return next((p for p in cands if os.path.isfile(p) and (is_win or os.access(p, os.X_OK))), None)


def _hc_live_cache_path(base: str, hc_tid: str) -> str:
    ov = os.environ.get("OMO_HC_LIVE_CACHE_PATH", "").strip()
    return ov or os.path.join(base, f"_hc_live_{re.sub(r'[^A-Za-z0-9._-]+', '_', hc_tid).strip('._') or 'unknown'}.json")


def _norm_status(raw: JsonVal) -> str:
    val = (raw.get("state") or raw.get("status") or "") if isinstance(raw, dict) else (raw or "")
    s = str(val).strip().lower()
    return "done" if s in ("finished", "completed") else ("failed" if s == "error" else (s or "idle"))


def _is_agent_terminal(term: JsonMap) -> bool:
    return bool(str(term.get("template") or "").strip() or term.get("status") is not None or str(term.get("agent") or "").strip().lower() in AGENT_APPS)


def _collect_descendants(terminals: List[JsonMap], parent_id: str) -> List[Tuple[int, JsonMap]]:
    live = [t for t in terminals if isinstance(t, dict) and str(t.get("state") or "").lower() == "live" and t.get("address")]
    queue: List[Tuple[int, str]] = [(1, parent_id)]
    visited: Set[str] = {parent_id}
    out: List[Tuple[int, JsonMap]] = []
    while queue:
        depth, pid = queue.pop(0)
        for t in live:
            addr, p = str(t.get("address") or ""), str(t.get("parent") or "").strip()
            if not addr or addr in visited or not p or (p != pid and not p.endswith("/" + pid)):
                continue
            visited.add(addr)
            if _is_agent_terminal(t):
                out.append((depth, t))
            if depth < MAX_DEPTH:
                queue.append((depth + 1, addr))
    return out


def _extract_model(term: JsonMap, detail: Optional[JsonMap]) -> str:
    src = detail if isinstance(detail, dict) else term
    tmpl = str(src.get("template") or term.get("template") or "").strip()
    if tmpl in TMPL_MODELS:
        return TMPL_MODELS[tmpl]
    app = str(src.get("agent") or term.get("agent") or "").strip().lower()
    fg = src.get("foreground") if isinstance(src.get("foreground"), dict) else {}
    for raw_argv in (fg.get("argv"), src.get("argv")):
        if isinstance(raw_argv, list) and raw_argv:
            m = MODEL_ARG_RE.search(" ".join(str(x) for x in raw_argv))
            if m:
                mdl = m.group(1).strip("\"'")
                return f"{app}/{mdl}" if (app in ("codex", "claude", "agy") and "/" not in mdl) else mdl
    return tmpl or app or "hc"


def _read_screen_activity(hc_bin: str, addr: str) -> str:
    try:
        res = subprocess.run([hc_bin, "read", "--lines", "14", addr], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2.0, **_win_flags())
    except (OSError, subprocess.SubprocessError):
        return ""
    if res.returncode != 0 or not res.stdout:
        return ""
    for ln in reversed(res.stdout.splitlines()):
        m = SPINNER_LINE_RE.match(ln.strip())
        if m:
            return " ".join(m.group(1).split())
    return ""


def _extract_activity(hc_bin: str, addr: str, term: JsonMap, detail: Optional[JsonMap], norm_st: str) -> str:
    src = detail if isinstance(detail, dict) else term
    st_obj = src.get("status") if isinstance(src.get("status"), dict) else (term.get("status") if isinstance(term.get("status"), dict) else None)
    if st_obj and str(st_obj.get("msg") or "").strip():
        return " ".join(str(st_obj.get("msg")).split())
    recs = src.get("records")
    for r in (list(recs.values()) if isinstance(recs, dict) else (recs if isinstance(recs, list) else [])):
        if isinstance(r, dict) and str(r.get("state") or "").lower() in ("working", "running"):
            txt = " ".join(str(r.get("title") or r.get("msg") or "").split())
            if txt:
                return txt
    if norm_st in ("working", "running", "waiting"):
        scr = _read_screen_activity(hc_bin, addr)
        if scr:
            return scr
    title = SPINNER_LEAD_RE.sub("", " ".join(str(src.get("title") or "").split())).strip()
    if title and title.lower() not in GENERIC_TITLES:
        return title
    where = str(src.get("where") or term.get("where") or "")
    if " / " in where:
        tail = " ".join(where.rsplit(" / ", 1)[1].split())
        if tail and tail.lower() not in GENERIC_TITLES:
            return tail
    return ""


def _run_hc_json(hc_bin: str, args: List[str], timeout: float) -> Optional[JsonVal]:
    try:
        res = subprocess.run([hc_bin, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **_win_flags())
        return json.loads(res.stdout) if (res.returncode == 0 and (res.stdout or "").strip()) else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def probe_live_hc_children(parent_id: str, cache_path: Optional[str] = None) -> List[JsonMap]:
    """Query `hc ls` + `hc get` (+ screen fallback) for live descendant lanes of `parent_id`."""
    hc_bin = _find_hc_bin() if parent_id else None
    ls_obj = _run_hc_json(hc_bin, ["ls", "--json"], 5.0) if hc_bin else None
    raw_terms = (ls_obj.get("terminals") if isinstance(ls_obj, dict) else ls_obj) if ls_obj is not None else None
    if not hc_bin or not isinstance(raw_terms, list):
        return []
    desc = _collect_descendants([t for t in raw_terms if isinstance(t, dict)], parent_id)
    prio = lambda st: 0 if st not in INACTIVE_STATUSES else (1 if st in ("failed", "blocked") else 2)
    desc.sort(key=lambda item: (prio(_norm_status(item[1].get("status"))), item[0], str(item[1].get("address") or "")))
    now, lanes = time.time(), []
    for depth, term in desc[:MAX_ENRICH]:
        addr = str(term.get("address") or "")
        det_raw = _run_hc_json(hc_bin, ["get", addr, "--json"], 2.0)
        det = (det_raw.get("terminal") if isinstance(det_raw.get("terminal"), dict) else det_raw) if isinstance(det_raw, dict) else None
        src = det if isinstance(det, dict) else term
        norm_st = _norm_status(src.get("status") if src.get("status") is not None else term.get("status"))
        name = str(src.get("name") or term.get("name") or "").strip()
        act = _extract_activity(hc_bin, addr, term, det, norm_st)
        c_ms, s_ms = src.get("created_ms"), src.get("status_ms")
        st_at = (float(s_ms) / 1000.0) if qc._is_finite_num(s_ms) and float(s_ms) > 0 else now
        lanes.append({
            "lane_id": addr, "name": name, "template": str(src.get("template") or term.get("template") or ""),
            "model": _extract_model(term, det), "machine": addr.split("/", 1)[0] if "/" in addr else "local",
            "status": norm_st, "activity": act, "task": act or name, "cwd": str(src.get("cwd") or term.get("cwd") or ""),
            "started_at": (float(c_ms) / 1000.0) if qc._is_finite_num(c_ms) and float(c_ms) > 0 else st_at,
            "status_at": st_at, "ts": now, "depth": depth, "live": True,
        })
    if cache_path:
        try:
            statusline_prefs._atomic_write_json(cache_path, {"ts": now, "parent_id": parent_id, "lanes": lanes})
        except OSError:
            return lanes
    return lanes


def _spawn_hc_refresh(cpath: str, hc_tid: str, now: float) -> bool:
    if (os.environ.get("PYTEST_CURRENT_TEST", "").strip() and os.environ.get("OMO_ALLOW_HC_PROBE_IN_TEST", "").strip() != "1") or not _find_hc_bin():
        return False
    lock_path = cpath + ".lock"
    try:
        if os.path.isfile(lock_path) and (now - os.path.getmtime(lock_path)) < LIVE_COOLDOWN_SEC:
            return False
        os.makedirs(os.path.dirname(os.path.abspath(lock_path)), mode=0o700, exist_ok=True)
        with open(lock_path, "w", encoding="utf-8") as f:
            f.write(f"{now:.3f}\n")
        cmd = [sys.executable, "-X", "utf8", "-I", os.path.abspath(__file__), "--refresh", "--parent", hc_tid, "--cache", cpath]
        kw = _win_flags(detached=True) if os.name == "nt" else {"start_new_session": True}
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=(os.name != "nt"), **kw)
        return True
    except OSError:
        return False


def load_live_hc_lanes(base: str, now: Optional[float] = None, hc_tid: Optional[str] = None, trigger_refresh: bool = True) -> List[JsonMap]:
    """Return cached live `hc` child lanes for `HC_TERMINAL_ID`, spawning background refresh when stale."""
    tid = (hc_tid if hc_tid is not None else os.environ.get("HC_TERMINAL_ID", "")).strip()
    if not tid:
        return []
    cur_now, cpath = time.time() if now is None else float(now), _hc_live_cache_path(base, tid)
    obj = qc.read_json(cpath)
    ts_raw = obj.get("ts") if obj else None
    ts = float(ts_raw) if qc._is_finite_num(ts_raw) else 0.0
    valid_owner = bool(obj and str(obj.get("parent_id") or "") == tid)
    if trigger_refresh and (not valid_owner or ts <= 0.0 or (cur_now - ts) >= LIVE_TTL_SEC):
        _spawn_hc_refresh(cpath, tid, cur_now)
    if not valid_owner or ts <= 0.0 or (cur_now - ts) > LIVE_MAX_AGE_SEC:
        return []
    raw_lanes = obj.get("lanes") if obj else None
    return [ln for ln in raw_lanes if isinstance(ln, dict)] if isinstance(raw_lanes, list) else []


def _lane_key(ln: JsonMap) -> str:
    lid, mach = str(ln.get("lane_id") or "").strip(), str(ln.get("machine") or "local").strip()
    return lid if ("/" in lid or not mach or mach == "local") else f"{mach}/{lid}"


def merge_hc_lanes(file_lanes: List[JsonMap], live_lanes: List[JsonMap], now: float) -> List[JsonMap]:
    """Merge `_hc_lanes.json` records with live `hc` children, deduplicating and sorting active-first."""
    merged: Dict[str, JsonMap] = {_lane_key(ln): dict(ln) for ln in file_lanes if isinstance(ln, dict) and ln.get("lane_id")}
    for lv in live_lanes:
        if not isinstance(lv, dict) or not lv.get("lane_id"):
            continue
        st, sat = str(lv.get("status") or "idle").lower(), float(lv.get("status_at") or lv.get("ts") or 0.0)
        if st in ("done", "completed", "idle") and sat > 0.0 and (now - sat) > DONE_RETAIN_SEC:
            continue
        k = _lane_key(lv)
        prev = merged.get(k) or {}
        entry = dict(prev)
        entry.update({fld: lv[fld] for fld in ("lane_id", "name", "template", "model", "machine", "status", "activity", "cwd", "status_at", "ts", "depth", "live") if lv.get(fld) not in (None, "")})
        entry["task"] = str(lv.get("activity") or prev.get("task") or lv.get("name") or "")
        entry["started_at"] = min(float(prev.get("started_at") or now), float(lv.get("started_at") or now)) if prev.get("started_at") else float(lv.get("started_at") or now)
        merged[k] = entry
    rank = lambda v: 0 if str(v.get("status") or "").lower() not in INACTIVE_STATUSES else (1 if str(v.get("status") or "").lower() in ("failed", "blocked") else 2)
    return sorted(merged.values(), key=lambda v: (rank(v), int(v.get("depth") or 1), -float(v.get("status_at") or v.get("ts") or 0.0)))


def fmt_hc_row(ln: JsonMap, spin: str, now: float, avail: int = 120) -> str:
    """Format a single `hc` child-lane statusline row with live activity, model, status, and duration."""
    from statusline_prefs import CYAN, DIM, GREEN, RED, RESET, YELLOW  # noqa: PLC0415
    import statusline_omo  # noqa: PLC0415

    raw_st = str(ln.get("status") or "running").lower()
    st_lbl = "done" if raw_st == "completed" else raw_st
    col = GREEN if st_lbl == "done" else (RED if st_lbl in ("failed", "blocked") else (DIM if st_lbl == "idle" else YELLOW))
    icon = {"done": "✓", "failed": "✗", "blocked": "⊟", "idle": "·"}.get(st_lbl, spin)
    mdl, mach = str(ln.get("model") or ln.get("template") or "hc"), str(ln.get("machine") or "local")
    agent = f"{mdl}@{mach}" if mach and mach != "local" else mdl
    nm, act, raw_tsk = str(ln.get("name") or "").strip(), str(ln.get("activity") or "").strip(), str(ln.get("task") or "").strip()
    desc = f"{nm}: {act}" if (nm and act and nm.lower() not in act.lower()) else (act or raw_tsk or nm)
    tsk, lid = statusline_omo._short(desc, max(28, min(72, avail - 46))), statusline_omo._short(str(ln.get("lane_id") or ""), 14)
    if ln.get("live"):
        dur = statusline_omo._fmt_dur(now - float(ln.get("status_at") or ln.get("ts") or now), exact=False) if st_lbl in ("done", "failed", "blocked", "idle") else statusline_omo._fmt_dur(now - float(ln.get("status_at") or ln.get("started_at") or now), exact=True)
    else:
        dur = statusline_omo._fmt_dur((float(ln.get("completed_at") or now) if st_lbl in ("done", "failed", "blocked") else now) - float(ln.get("started_at") or now), exact=True)
    indent = "  " if int(ln.get("depth") or 1) > 1 else ""
    head = f"{indent}{col}{icon}{RESET} {tsk}" if tsk else f"{indent}{col}{icon}{RESET} {CYAN}{statusline_omo._short(agent, 22)}{RESET}"
    rest = [p for p in ((f"{CYAN}{statusline_omo._short(agent, 22)}{RESET}" if tsk else ""), f"{col}{st_lbl}{RESET}", f"{DIM}{lid}{RESET}" if lid else "", f"{DIM}{dur}{RESET}") if p]
    return f"{head} {DIM}·{RESET} " + f" {DIM}·{RESET} ".join(rest)


def main(argv: List[str]) -> int:
    """CLI entrypoint for detached background `--refresh` probes."""
    if "--refresh" not in argv:
        return 0
    pid = argv[argv.index("--parent") + 1] if ("--parent" in argv and argv.index("--parent") + 1 < len(argv)) else os.environ.get("HC_TERMINAL_ID", "").strip()
    cpath = argv[argv.index("--cache") + 1] if ("--cache" in argv and argv.index("--cache") + 1 < len(argv)) else None
    if pid:
        probe_live_hc_children(pid, cache_path=cpath)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
