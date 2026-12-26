#!/usr/bin/env python3
"""Non-blocking live `hc` (`herdr-core`) child-lane probe and exact model/category extractor."""
from __future__ import annotations

import glob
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

from statusline_hc_format import DONE_RETAIN_SEC, INACTIVE_STATUSES, fmt_hc_row, merge_hc_lanes  # noqa: E402, F401
import statusline_prefs  # noqa: E402
import statusline_quota_cache as qc  # noqa: E402

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

LIVE_TTL_SEC, IDLE_LIVE_TTL_SEC, LIVE_COOLDOWN_SEC, LIVE_MAX_AGE_SEC, MAX_ENRICH, MAX_DEPTH = (6.0 if os.name == "nt" else 4.0), (30.0 if os.name == "nt" else 15.0), (5.0 if os.name == "nt" else 3.0), 120.0, 6, 3
AGENT_APPS = frozenset({"claude-code", "claude", "codex", "antigravity", "agy", "omo", "opencode", "gemini", "aider", "amp", "cursor"})
GENERIC_TITLES = frozenset({"codex", "claude", "claude code", "antigravity", "agy", "execute", "node", "cmd", "cmd.exe", "pwsh", "pwsh.exe", "powershell", "powershell.exe", "bash", "zsh", "sh", "sh.exe"})
GENERIC_SPINNERS = frozenset({"working", "thinking", "running", "processing"})
TMPL_CATEGORIES: Dict[str, str] = {
    "codex-reviewer": "gate-reviewer", "claude-reviewer": "gate-reviewer", "claude-architect": "architect",
    "codex-astra": "deep-high", "codex-sol": "deep-low", "codex-sol-fast": "deep-low", "codex-quick": "quick", "codex-quick-fast": "quick", "claude-quick": "quick",
    "claude-opus": "unspecified-high", "claude-fable": "artistry", "claude-worker": "unspecified-low", "agy-carbon": "visual-engineering",
    "agy-orch": "orchestrator", "agy-neon": "orchestrator", "agy-lane": "orchestrator",
}
SPINNER_LINE_RE = re.compile(r"^[◦•✶✻✢✽·⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏]\s+(.+?)\s*\(\d+[smhd].*?\)")
SPINNER_LEAD_RE = re.compile(r"^[◦•✶✻✢✽·⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏\s]+")
MODEL_ARG_RE = re.compile(r"(?:^|\s)(?:-m|--model)\s+([^\s\"']+|\"[^\"]+\"|'[^']+')")
EFFORT_ARG_RE = re.compile(r"(?:model_reasoning_effort\s*=\s*[\"']?([a-z0-9_-]+)[\"']?|--effort\s+([a-z0-9_-]+))")
TIER_ARG_RE = re.compile(r"service_tier\s*=\s*[\"']?([a-z0-9_-]+)[\"']?")
CODEX_BAR_RE = re.compile(r"^\s*(GPT-[0-9A-Za-z._-]+(?:\s+(?:low|medium|high|xhigh|max))?)\s+·\s+Context", re.MULTILINE | re.IGNORECASE)


def _win_flags(detached: bool = False) -> Dict[str, int]:
    if os.name != "nt":
        return {}
    det = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200) if detached else 0
    return {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | det}


def _find_hc_bin() -> Optional[str]:
    is_win, home = os.name == "nt", os.path.expanduser("~")
    cands = (os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), "Programs", "herdr-core", "hc.exe"), os.path.join(home, ".local", "bin", "hc.exe"), os.path.join(home, ".bun", "bin", "hc.exe")) if is_win else (os.path.join(home, ".local", "bin", "hc"), os.path.join(home, ".bun", "bin", "hc"), "/opt/homebrew/bin/hc", "/usr/local/bin/hc")
    direct = next((p for p in cands if os.path.isfile(p) and (is_win or os.access(p, os.X_OK))), None)
    return direct or next((f for nm in (("hc.exe", "hc") if is_win else ("hc",)) for f in (shutil.which(nm),) if f), None)


def _hc_live_cache_path(base: str, hc_tid: str) -> str:
    ov = os.environ.get("OMO_HC_LIVE_CACHE_PATH", "").strip()
    return ov or os.path.join(base, f"_hc_live_{re.sub(r'[^A-Za-z0-9._-]+', '_', hc_tid).strip('._') or 'unknown'}.json")


def _norm_status(raw: JsonVal) -> str:
    val = (raw.get("state") or raw.get("status") or "") if isinstance(raw, dict) else (raw or "")
    s = str(val).strip().lower()
    return "done" if s in ("finished", "completed") else ("failed" if s == "error" else (s or "idle"))


def _collect_descendants(terminals: List[JsonMap], parent_id: str) -> List[Tuple[int, JsonMap]]:
    live = [t for t in terminals if isinstance(t, dict) and str(t.get("state") or "").lower() == "live" and t.get("address")]
    queue, visited, out = [(1, parent_id)], {parent_id}, []
    while queue:
        depth, pid = queue.pop(0)
        for t in live:
            addr, p = str(t.get("address") or ""), str(t.get("parent") or "").strip()
            if not addr or addr in visited or not p or (p != pid and not p.endswith("/" + pid)):
                continue
            visited.add(addr)
            if str(t.get("template") or "").strip() or t.get("status") is not None or str(t.get("agent") or "").strip().lower() in AGENT_APPS:
                out.append((depth, t))
            if depth < MAX_DEPTH:
                queue.append((depth + 1, addr))
    return out


def _claude_jsonl_model(alias: str) -> str:
    chome = os.environ.get("OMO_CLAUDE_HOME", "").strip()
    if not chome and os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return ""
    root = chome or os.path.join(os.path.expanduser("~"), ".claude")
    files = sorted(glob.glob(os.path.join(root, "projects", "*", "*.jsonl")), key=os.path.getmtime, reverse=True)[:3]
    for fp in files:
        try:
            with open(fp, "r", encoding="utf-8", errors="ignore") as f:
                chunk = f.read(65536)
        except OSError:
            continue
        for m in re.finditer(r'"model"\s*:\s*"(claude-[^"]+)"', chunk):
            if alias in m.group(1).lower():
                return m.group(1)
    return ""


def _resolve_claude_alias(alias: str, bare_addr: str, cld_cache: Optional[JsonMap], now: float) -> str:
    terms = cld_cache.get("terminals") if isinstance(cld_cache, dict) and isinstance(cld_cache.get("terminals"), dict) else {}
    ent = terms.get(bare_addr)
    if isinstance(ent, dict) and ent.get("id") and (now - float(ent.get("ts") or 0.0)) < 21600:
        return str(ent["id"])
    aliases = cld_cache.get("aliases") if isinstance(cld_cache, dict) and isinstance(cld_cache.get("aliases"), dict) else {}
    if isinstance(aliases.get(alias), str) and aliases[alias].strip():
        return aliases[alias].strip()
    return _claude_jsonl_model(alias) or f"claude-{alias}"


def _extract_model(term: JsonMap, detail: Optional[JsonMap], screen_text: str, cld_cache: Optional[JsonMap], now: float) -> str:
    src = detail if isinstance(detail, dict) else term
    bare = str(src.get("address") or term.get("address") or "").split("/")[-1]
    terms = cld_cache.get("terminals") if isinstance(cld_cache, dict) and isinstance(cld_cache.get("terminals"), dict) else {}
    ent = terms.get(bare)
    if isinstance(ent, dict) and str(ent.get("id") or "").strip() and (now - float(ent.get("ts") or 0.0)) < 21600:
        return str(ent["id"]).strip()
    fg = src.get("foreground") if isinstance(src.get("foreground"), dict) else {}
    for raw_argv in (fg.get("argv"), src.get("argv")):
        if isinstance(raw_argv, list) and raw_argv:
            cmd_s = " ".join(str(x) for x in raw_argv)
            mm, em, tm = MODEL_ARG_RE.search(cmd_s), EFFORT_ARG_RE.search(cmd_s), TIER_ARG_RE.search(cmd_s)
            eff = ((em.group(1) or em.group(2) or "").strip() if em else "")
            tier = (tm.group(1).strip("\"'").lower() if tm else "")
            if mm:
                mdl = mm.group(1).strip("\"'").rsplit("/", 1)[-1]
                if mdl.lower() in ("fable", "opus", "sonnet", "haiku"):
                    mdl = _resolve_claude_alias(mdl.lower(), bare, cld_cache, now)
                tag = f"{eff}, {tier}" if (eff and tier in ("fast", "priority")) else (eff or (tier if tier in ("fast", "priority") else ""))
                return f"{mdl} ({tag})" if (tag and tag.lower() not in mdl.lower()) else mdl
    bm = CODEX_BAR_RE.search(screen_text or "")
    if bm:
        parts = bm.group(1).split()
        return f"{parts[0].lower()} ({parts[1].lower()})" if len(parts) > 1 else parts[0].lower()
    return str(src.get("template") or term.get("template") or src.get("agent") or term.get("agent") or "hc").strip()


def _extract_category(term: JsonMap, detail: Optional[JsonMap]) -> str:
    for obj in (detail, term):
        lbl = obj.get("labels") if isinstance(obj, dict) else None
        if isinstance(lbl, dict) and str(lbl.get("category") or "").strip():
            return str(lbl["category"]).strip()
    src = detail if isinstance(detail, dict) else term
    tmpl = str(src.get("template") or term.get("template") or "").strip()
    return TMPL_CATEGORIES.get(tmpl, tmpl)


def _read_screen(hc_bin: str, addr: str) -> str:
    try:
        res = subprocess.run([hc_bin, "read", "--lines", "14", addr], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2.0, **_win_flags())
        return res.stdout if res.returncode == 0 and res.stdout else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _extract_activity(term: JsonMap, detail: Optional[JsonMap], screen_text: str) -> str:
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
    for ln in reversed((screen_text or "").splitlines()):
        m = SPINNER_LINE_RE.match(ln.strip())
        if m:
            txt = " ".join(m.group(1).split())
            if txt and txt.lower().rstrip(".") not in GENERIC_SPINNERS:
                return txt
    title = SPINNER_LEAD_RE.sub("", " ".join(str(src.get("title") or "").split())).strip()
    if " | " in title:
        title = title.rsplit(" | ", 1)[0].strip()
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
    """Query `hc ls` + `hc get` (+ screen fallback) for live descendant lanes with exact model/category."""
    hc_bin = _find_hc_bin() if parent_id else None
    ls_obj = _run_hc_json(hc_bin, ["ls", "--json"], 5.0) if hc_bin else None
    raw_terms = (ls_obj.get("terminals") if isinstance(ls_obj, dict) else ls_obj) if ls_obj is not None else None
    if not hc_bin or not isinstance(raw_terms, list):
        return []
    desc = _collect_descendants([t for t in raw_terms if isinstance(t, dict)], parent_id)
    prio = lambda st: 0 if st not in INACTIVE_STATUSES else (1 if st in ("failed", "blocked") else 2)
    desc.sort(key=lambda item: (prio(_norm_status(item[1].get("status"))), item[0], str(item[1].get("address") or "")))
    rl_p = qc.claude_rate_limits_path()
    cld_cache = qc.read_json(os.environ.get("OMO_CLAUDE_MODELS_PATH", "").strip() or (os.path.join(os.path.dirname(rl_p), "hc-claude-models.json") if rl_p else None))
    now, lanes = time.time(), []
    for depth, term in desc[:MAX_ENRICH]:
        addr = str(term.get("address") or "")
        det_raw = _run_hc_json(hc_bin, ["get", addr, "--json"], 2.0)
        det = (det_raw.get("terminal") if isinstance(det_raw.get("terminal"), dict) else det_raw) if isinstance(det_raw, dict) else None
        src = det if isinstance(det, dict) else term
        norm_st = _norm_status(src.get("status") if src.get("status") is not None else term.get("status"))
        pre_act, pre_mdl = _extract_activity(term, det, ""), _extract_model(term, det, "", cld_cache, now)
        tmpl, agt = str(src.get("template") or term.get("template") or "").strip(), str(src.get("agent") or term.get("agent") or "").strip()
        scr = _read_screen(hc_bin, addr) if (norm_st in ("working", "running", "waiting") and (not pre_act or pre_mdl in ("", "hc", tmpl, agt))) else ""
        name, act = str(src.get("name") or term.get("name") or "").strip(), (_extract_activity(term, det, scr) if scr else pre_act)
        c_ms, s_ms = src.get("created_ms"), src.get("status_ms")
        st_at = (float(s_ms) / 1000.0) if qc._is_finite_num(s_ms) and float(s_ms) > 0 else now
        lanes.append({"lane_id": addr, "name": name, "template": tmpl, "category": _extract_category(term, det), "model": (_extract_model(term, det, scr, cld_cache, now) if scr else pre_mdl), "machine": addr.split("/", 1)[0] if "/" in addr else "local", "status": norm_st, "activity": act, "task": act or name, "cwd": str(src.get("cwd") or term.get("cwd") or ""), "started_at": (float(c_ms) / 1000.0) if qc._is_finite_num(c_ms) and float(c_ms) > 0 else st_at, "status_at": st_at, "ts": now, "depth": depth, "live": True})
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
        return qc.spawn_detached([sys.executable, "-X", "utf8", "-I", os.path.abspath(__file__), "--refresh", "--parent", hc_tid, "--cache", cpath])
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
    raw_lanes = obj.get("lanes") if obj else None
    lanes = [ln for ln in raw_lanes if isinstance(ln, dict)] if isinstance(raw_lanes, list) else []
    has_active = any(str(ln.get("status") or "").lower() not in INACTIVE_STATUSES for ln in lanes)
    hl_p = os.path.join(base, "_hc_lanes.json")
    hl_new = os.path.isfile(hl_p) and os.path.getmtime(hl_p) > ts
    eff_ttl = (LIVE_TTL_SEC if os.name == "nt" else 4.0) if (has_active or hl_new) else (30.0 if os.name == "nt" else 15.0)
    if trigger_refresh and (not valid_owner or ts <= 0.0 or (cur_now - ts) >= eff_ttl):
        _spawn_hc_refresh(cpath, tid, cur_now)
    return [] if (not valid_owner or ts <= 0.0 or (cur_now - ts) > LIVE_MAX_AGE_SEC) else lanes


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
