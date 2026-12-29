#!/usr/bin/env python3
"""Read-only official local detection and concise usage chips for installed coding agents."""
from __future__ import annotations

import json, os, shutil, sys, time
from typing import Dict, List, Mapping, Optional, Tuple, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path: sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
from statusline_prefs import CYAN, DIM, GREEN, RESET  # noqa: E402

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

CACHE_TTL_SEC, PARTIAL_BACKOFF_SEC, SCAN_BUDGET_SEC = (300.0 if os.name == "nt" else 60.0), (15.0 if os.name == "nt" else 0.0), 0.06
WINDOWS_SEC: Dict[str, float] = {"5h": 18000.0, "weekly": 604800.0}
AGENT_SPECS: Tuple[Tuple[str, str, str, str], ...] = (
    ("copilot", "copilot", "copilot", "show_copilot"),
    ("gemini_cli", "gcli", "gemini", "show_gemini_cli"),
    ("cursor", "cursor", "cursor-agent", "show_cursor"),
    ("opencode", "opencode", "opencode", "show_opencode"),
    ("amp", "amp", "amp", "show_amp"),
)


def _fmt_tok(val: int) -> str:
    if val >= 1000000:
        n = int(val / 100000.0 + 0.5) / 10.0
        return f"{int(n) if n == int(n) else n}M"
    return f"{int(val / 1000.0 + 0.5)}k" if val >= 1000 else str(val)


def _cache_path() -> Optional[str]:
    ov = os.environ.get("OMO_OTHER_AGENTS_CACHE_PATH", "").strip()
    if ov:
        return ov
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return None
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "cache", "other-agents.json")


def _find_bin(name: str, home: str) -> Optional[str]:
    bins_ov = os.environ.get("OMO_OTHER_AGENTS_BINS", "").strip()
    if bins_ov:
        names = {x.strip() for x in bins_ov.split(",") if x.strip()}
        return name if name in names else None
    is_win = os.name == "nt"
    if is_win:
        appdata = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        extras = [os.path.join(home, ".local", "bin"), os.path.join(home, ".bun", "bin"), os.path.join(appdata, "npm"), os.path.join(home, "AppData", "Local", "Microsoft", "WinGet", "Links")]
    else:
        extras = [os.path.join(home, ".local", "bin"), os.path.join(home, ".bun", "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    exts = (".exe", ".cmd", ".bat", "") if is_win else ("",)
    for d in extras:
        for ext in exts:
            cand = os.path.join(d, name + ext)
            if os.path.isfile(cand) and (is_win or os.access(cand, os.X_OK)):
                return cand
    return next((f for ext in exts for f in (shutil.which(name + ext),) if f), None)


def _count_recent_windows(directory: str, cut_5h: float, cut_7d: float, suffix: str = "", deadline: float = 0.0) -> Tuple[int, int, bool]:
    if not os.path.isdir(directory):
        return 0, 0, False
    s5, s7 = 0, 0
    try:
        with os.scandir(directory) as it:
            for entry in it:
                if deadline and time.monotonic() >= deadline:
                    return s5, s7, True
                if suffix and not entry.name.endswith(suffix):
                    continue
                try:
                    mt = entry.stat().st_mtime
                except OSError:
                    continue
                if deadline and time.monotonic() >= deadline:
                    return s5, s7, True
                if mt >= cut_7d:
                    s7 += 1
                    if mt >= cut_5h:
                        s5 += 1
    except OSError:
        return s5, s7, False
    return s5, s7, bool(deadline and time.monotonic() >= deadline)


def _scan_gemini_cli_windows(home: str, cut_5h: float, cut_7d: float, deadline: float = 0.0) -> Tuple[int, int, int, int, bool]:
    tmp_root = os.path.join(home, ".gemini", "tmp")
    if not os.path.isdir(tmp_root):
        return 0, 0, 0, 0, False
    t5, s5, t7, s7 = 0, 0, 0, 0
    try:
        with os.scandir(tmp_root) as subs:
            for sub in subs:
                if deadline and time.monotonic() >= deadline:
                    return t5, s5, t7, s7, True
                cdir = os.path.join(sub.path, "chats")
                if not sub.is_dir() or not os.path.isdir(cdir):
                    continue
                with os.scandir(cdir) as files:
                    for fn in files:
                        if deadline and time.monotonic() >= deadline:
                            return t5, s5, t7, s7, True
                        if not fn.name.endswith(".json"):
                            continue
                        try:
                            st = fn.stat()
                            if deadline and time.monotonic() >= deadline:
                                return t5, s5, t7, s7, True
                            if st.st_mtime < cut_7d:
                                continue
                            in_5h = st.st_mtime >= cut_5h
                            s7 += 1
                            if in_5h:
                                s5 += 1
                            if st.st_size <= 524288:
                                with open(fn.path, "r", encoding="utf-8", errors="ignore") as f:
                                    obj = json.load(f)
                                msgs = obj.get("messages") if isinstance(obj, dict) else None
                                if isinstance(msgs, list):
                                    for m in msgs:
                                        tk = m.get("tokens") if isinstance(m, dict) else None
                                        if isinstance(tk, dict):
                                            nt = int(tk.get("input") or 0) + int(tk.get("output") or 0)
                                            t7 += nt
                                            if in_5h:
                                                t5 += nt
                        except (OSError, ValueError, TypeError):
                            continue
    except OSError:
        return t5, s5, t7, s7, False
    return t5, s5, t7, s7, bool(deadline and time.monotonic() >= deadline)


def _scan_gemini_cli_chats(home: str, cutoff: float, deadline: float = 0.0) -> Tuple[int, int]:
    t5, s5, _t7, _s7, _trunc = _scan_gemini_cli_windows(home, cutoff, cutoff, deadline=deadline)
    return t5, s5


def _count_with_fallback(
    primary: str, fallback: str, cut_5h: float, cut_7d: float, ext: str = "", deadline: float = 0.0, fb_ext: Optional[str] = None,
) -> Tuple[int, int, bool]:
    s5, s7, trunc = _count_recent_windows(primary, cut_5h, cut_7d, ext, deadline=deadline)
    if not trunc and fallback and (s5 == 0 or s7 == 0):
        f5, f7, trunc = _count_recent_windows(fallback, cut_5h, cut_7d, ext if fb_ext is None else fb_ext, deadline=deadline)
        s5, s7 = (f5 if s5 == 0 else s5), (f7 if s7 == 0 else s7)
    return s5, s7, trunc


def _probe_one_agent(agent_id: str, binary: str, home: str, now: float, deadline: float = 0.0) -> Tuple[Optional[JsonMap], bool]:
    if deadline and time.monotonic() >= deadline:
        return None, True
    if not _find_bin(binary, home):
        return None, False
    if deadline and time.monotonic() >= deadline:
        return None, True
    cut_5h, cut_7d = now - WINDOWS_SEC["5h"], now - WINDOWS_SEC["weekly"]
    configured, s5, s7, t5, t7, trunc = False, 0, 0, 0, 0, False
    if agent_id == "copilot":
        base = os.path.join(home, ".copilot")
        configured = any(os.path.exists(os.path.join(base, p)) for p in ("config.json", "settings.json", "session-store.db", "session-state")) or bool(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
        s5, s7, trunc = _count_with_fallback(os.path.join(base, "session-state"), os.path.join(base, "logs"), cut_5h, cut_7d, "", deadline, ".log")
    elif agent_id == "gemini_cli":
        base = os.path.join(home, ".gemini")
        configured = any(os.path.isfile(os.path.join(base, p)) for p in ("settings.json", "oauth_creds.json", "google_accounts.json")) or bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or os.environ.get("GOOGLE_GENAI_USE_VERTEXAI") or os.environ.get("GOOGLE_GENAI_USE_GCA"))
        t5, s5, t7, s7, trunc = _scan_gemini_cli_windows(home, cut_5h, cut_7d, deadline=deadline) if configured else (0, 0, 0, 0, False)
    elif agent_id == "cursor":
        base = os.path.join(home, ".cursor")
        configured = any(os.path.exists(os.path.join(base, p)) for p in ("agent-cli-state.json", "cli-config.json", "projects")) or bool(os.environ.get("CURSOR_API_KEY"))
        s5, s7, trunc = _count_recent_windows(os.path.join(base, "projects"), cut_5h, cut_7d, deadline=deadline)
    elif agent_id == "opencode":
        data_d, cfg_d = os.path.join(home, ".local", "share", "opencode"), os.path.join(home, ".config", "opencode")
        alt_d = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), "opencode") if os.name == "nt" else ""
        configured = any(os.path.exists(p) for d in (data_d, alt_d) if d for p in (os.path.join(d, "opencode.db"), os.path.join(d, "storage"))) or any(os.path.exists(os.path.join(cfg_d, fn)) for fn in ("opencode.json", "config.json"))
        s5, s7, trunc = _count_with_fallback(os.path.join(data_d, "storage"), os.path.join(alt_d, "storage") if alt_d else "", cut_5h, cut_7d, "", deadline)
    elif agent_id == "amp":
        data_d, cfg_d = os.path.join(home, ".local", "share", "amp"), os.path.join(home, ".config", "amp")
        alt_d = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), "amp") if os.name == "nt" else ""
        configured = any(os.path.exists(os.path.join(d, fn)) for d in (data_d, alt_d) if d for fn in ("accounts.json", "session.json", "secrets.json")) or os.path.exists(os.path.join(cfg_d, "settings.json")) or bool(os.environ.get("AMP_API_KEY"))
        s5, s7, trunc = _count_with_fallback(os.path.join(data_d, "last-threads"), os.path.join(alt_d, "last-threads") if alt_d else "", cut_5h, cut_7d, ".json", deadline)
    trunc = trunc or bool(deadline and time.monotonic() >= deadline)
    return {"installed": True, "configured": configured, "s5": s5, "s7": s7, "t5": t5, "t7": t7}, trunc


def detect_other_agents(now: Optional[float] = None) -> Dict[str, JsonMap]:
    """Detect installed official coding agents and local window usage with a fast TTL cache."""
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not any(os.environ.get(k, "").strip() for k in ("OMO_OTHER_AGENTS_HOME", "OMO_OTHER_AGENTS_BINS", "OMO_OTHER_AGENTS_CACHE_PATH")):
        return {}
    ts_now = time.time() if now is None else float(now)
    home = os.environ.get("OMO_OTHER_AGENTS_HOME", "").strip() or os.path.expanduser("~")
    cpath, prev_agents, start_idx = _cache_path(), {}, 0
    if cpath and os.path.isfile(cpath):
        try:
            with open(cpath, "r", encoding="utf-8", errors="ignore") as f:
                cached = json.load(f)
            if isinstance(cached, dict) and cached.get("home") == home and isinstance(cached.get("agents"), dict):
                prev_agents = {k: v for k, v in cached["agents"].items() if isinstance(v, dict)}
                start_idx = int(cached.get("next_idx") or 0) % len(AGENT_SPECS)
                ttl = (15.0 if os.name == "nt" else 0.0) if cached.get("partial") else (300.0 if os.name == "nt" else 60.0)
                if ttl > 0.0 and isinstance(cached.get("ts"), (int, float)) and float(cached["ts"]) > 0.0 and (ts_now - float(cached["ts"])) < ttl:
                    return prev_agents
        except (OSError, ValueError, TypeError):
            prev_agents, start_idx = {}, 0
    found: Dict[str, JsonMap] = {}
    scanned, any_trunc, next_idx, deadline = set(), False, 0, time.monotonic() + SCAN_BUDGET_SEC
    for offset in range(len(AGENT_SPECS)):
        idx = (start_idx + offset) % len(AGENT_SPECS)
        aid, _lbl, binary, _pref = AGENT_SPECS[idx]
        if time.monotonic() >= deadline:
            any_trunc, next_idx = True, idx
            break
        ent, trunc = _probe_one_agent(aid, binary, home, ts_now, deadline=deadline)
        if trunc:
            any_trunc, next_idx = True, (idx + 1) % len(AGENT_SPECS)
            if aid in prev_agents:
                found[aid] = prev_agents[aid]
            elif ent is not None:
                found[aid] = ent
            break
        scanned.add(aid)
        if ent is not None:
            found[aid] = ent
    if any_trunc and prev_agents:
        for k, v in prev_agents.items():
            if k not in scanned and k not in found:
                found[k] = v
    if cpath:
        try:
            statusline_prefs._atomic_write_json(cpath, {"ts": ts_now, "partial": any_trunc, "next_idx": next_idx, "home": home, "agents": found})
        except OSError:
            return found
    return found


def _format_window_val(lbl: str, tok: int, sess: int) -> str:
    return f"{lbl} {GREEN}{_fmt_tok(tok)}{RESET}" if tok > 0 else (f"{lbl} {GREEN}{sess}s{RESET}" if sess > 0 else "")


def render_other_agent_chips(window: str = "weekly", prefs: Optional[Mapping[str, Union[str, bool, int]]] = None) -> List[str]:
    """Render concise status/usage chips for installed official coding agents."""
    if prefs is not None and not bool(prefs.get("show_other_agents", True)):
        return []
    detected = detect_other_agents()
    if not detected:
        return []
    chips: List[str] = []
    for aid, label, _binary, pref_key in AGENT_SPECS:
        if prefs is not None and not bool(prefs.get(pref_key, True)):
            continue
        ent = detected.get(aid)
        if not isinstance(ent, dict) or not ent.get("installed"):
            continue
        if not ent.get("configured"):
            chips.append(f"{CYAN}{label}{RESET} {DIM}setup{RESET}")
            continue
        s5, s7 = int(ent.get("s5") or 0), int(ent.get("s7") or 0)
        t5, t7 = int(ent.get("t5") or 0), int(ent.get("t7") or 0)
        if window == "5h":
            part = _format_window_val("5h", t5, s5)
        elif window == "all":
            part = " ".join(p for p in (_format_window_val("5h", t5, s5), _format_window_val("7d", t7, s7)) if p)
        else:
            part = _format_window_val("7d", t7, s7)
        chips.append(f"{CYAN}{label}{RESET} {part}" if part else f"{CYAN}{label}{RESET} {GREEN}ready{RESET}")
    return [statusline_prefs.strip_ansi(c) for c in chips] if statusline_prefs.no_color() else chips
