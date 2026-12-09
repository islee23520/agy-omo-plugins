#!/usr/bin/env python3
"""Read-only official local detection and concise usage chips for installed coding agents."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from typing import Dict, List, Mapping, Optional, Tuple, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
from statusline_prefs import CYAN, DIM, GREEN, RESET  # noqa: E402

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

CACHE_TTL_SEC = 60.0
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
        n = round(val / 100000.0) / 10.0
        return f"{int(n) if n == int(n) else n}M"
    return f"{int(round(val / 1000.0))}k" if val >= 1000 else str(val)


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


def _count_recent_entries(directory: str, cutoff: float, suffix: str = "") -> int:
    if not os.path.isdir(directory):
        return 0
    cnt = 0
    try:
        for entry in os.scandir(directory):
            if suffix and not entry.name.endswith(suffix):
                continue
            try:
                if entry.stat().st_mtime >= cutoff:
                    cnt += 1
            except OSError:
                continue
    except OSError:
        return 0
    return cnt


def _scan_gemini_cli_chats(home: str, cutoff: float) -> Tuple[int, int]:
    tmp_root = os.path.join(home, ".gemini", "tmp")
    if not os.path.isdir(tmp_root):
        return 0, 0
    toks, sessions = 0, 0
    try:
        for sub in os.scandir(tmp_root):
            cdir = os.path.join(sub.path, "chats")
            if not sub.is_dir() or not os.path.isdir(cdir):
                continue
            for fn in os.scandir(cdir):
                if not fn.name.endswith(".json"):
                    continue
                try:
                    st = fn.stat()
                    if st.st_mtime < cutoff:
                        continue
                    sessions += 1
                    if st.st_size <= 524288:
                        with open(fn.path, "r", encoding="utf-8", errors="ignore") as f:
                            obj = json.load(f)
                        msgs = obj.get("messages") if isinstance(obj, dict) else None
                        if isinstance(msgs, list):
                            for m in msgs:
                                tk = m.get("tokens") if isinstance(m, dict) else None
                                if isinstance(tk, dict):
                                    toks += int(tk.get("input") or 0) + int(tk.get("output") or 0)
                except (OSError, ValueError, TypeError):
                    continue
    except OSError:
        return 0, 0
    return toks, sessions


def _probe_one_agent(agent_id: str, binary: str, home: str, now: float) -> Optional[JsonMap]:
    if not _find_bin(binary, home):
        return None
    cut_5h, cut_7d = now - WINDOWS_SEC["5h"], now - WINDOWS_SEC["weekly"]
    configured = False
    s5, s7, t5, t7 = 0, 0, 0, 0
    if agent_id == "copilot":
        base = os.path.join(home, ".copilot")
        configured = any(os.path.exists(os.path.join(base, p)) for p in ("config.json", "settings.json", "session-store.db", "session-state")) or bool(os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN"))
        s5 = _count_recent_entries(os.path.join(base, "session-state"), cut_5h) or _count_recent_entries(os.path.join(base, "logs"), cut_5h, ".log")
        s7 = _count_recent_entries(os.path.join(base, "session-state"), cut_7d) or _count_recent_entries(os.path.join(base, "logs"), cut_7d, ".log")
    elif agent_id == "gemini_cli":
        base = os.path.join(home, ".gemini")
        configured = any(os.path.exists(os.path.join(base, p)) for p in ("settings.json", "oauth_creds.json", "google_accounts.json", "tmp")) or bool(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
        t5, s5 = _scan_gemini_cli_chats(home, cut_5h)
        t7, s7 = _scan_gemini_cli_chats(home, cut_7d)
    elif agent_id == "cursor":
        base = os.path.join(home, ".cursor")
        configured = any(os.path.exists(os.path.join(base, p)) for p in ("agent-cli-state.json", "cli-config.json", "projects")) or bool(os.environ.get("CURSOR_API_KEY"))
        s5 = _count_recent_entries(os.path.join(base, "projects"), cut_5h)
        s7 = _count_recent_entries(os.path.join(base, "projects"), cut_7d)
    elif agent_id == "opencode":
        data_d, cfg_d = os.path.join(home, ".local", "share", "opencode"), os.path.join(home, ".config", "opencode")
        alt_d = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), "opencode") if os.name == "nt" else ""
        configured = any(os.path.exists(p) for d in (data_d, alt_d) if d for p in (os.path.join(d, "opencode.db"), os.path.join(d, "storage"))) or any(os.path.exists(os.path.join(cfg_d, fn)) for fn in ("opencode.json", "config.json"))
        s5 = _count_recent_entries(os.path.join(data_d, "storage"), cut_5h) or (_count_recent_entries(os.path.join(alt_d, "storage"), cut_5h) if alt_d else 0)
        s7 = _count_recent_entries(os.path.join(data_d, "storage"), cut_7d) or (_count_recent_entries(os.path.join(alt_d, "storage"), cut_7d) if alt_d else 0)
    elif agent_id == "amp":
        data_d, cfg_d = os.path.join(home, ".local", "share", "amp"), os.path.join(home, ".config", "amp")
        alt_d = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(home, "AppData", "Local"), "amp") if os.name == "nt" else ""
        configured = any(os.path.exists(os.path.join(d, fn)) for d in (data_d, alt_d) if d for fn in ("accounts.json", "session.json", "secrets.json")) or os.path.exists(os.path.join(cfg_d, "settings.json")) or bool(os.environ.get("AMP_API_KEY"))
        s5 = _count_recent_entries(os.path.join(data_d, "last-threads"), cut_5h, ".json") or (_count_recent_entries(os.path.join(alt_d, "last-threads"), cut_5h, ".json") if alt_d else 0)
        s7 = _count_recent_entries(os.path.join(data_d, "last-threads"), cut_7d, ".json") or (_count_recent_entries(os.path.join(alt_d, "last-threads"), cut_7d, ".json") if alt_d else 0)
    return {"installed": True, "configured": configured, "s5": s5, "s7": s7, "t5": t5, "t7": t7}


def detect_other_agents(now: Optional[float] = None) -> Dict[str, JsonMap]:
    """Detect installed official coding agents and local window usage with a fast TTL cache."""
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not any(os.environ.get(k, "").strip() for k in ("OMO_OTHER_AGENTS_HOME", "OMO_OTHER_AGENTS_BINS", "OMO_OTHER_AGENTS_CACHE_PATH")):
        return {}
    ts_now = time.time() if now is None else float(now)
    home = os.environ.get("OMO_OTHER_AGENTS_HOME", "").strip() or os.path.expanduser("~")
    cpath = _cache_path()
    if cpath and os.path.isfile(cpath):
        try:
            with open(cpath, "r", encoding="utf-8", errors="ignore") as f:
                cached = json.load(f)
            if isinstance(cached, dict) and cached.get("home") == home and isinstance(cached.get("ts"), (int, float)) and (ts_now - float(cached["ts"])) < CACHE_TTL_SEC and isinstance(cached.get("agents"), dict):
                return {k: v for k, v in cached["agents"].items() if isinstance(v, dict)}
        except (OSError, ValueError, TypeError):
            cached = None
    found: Dict[str, JsonMap] = {}
    for aid, _lbl, binary, _pref in AGENT_SPECS:
        ent = _probe_one_agent(aid, binary, home, ts_now)
        if ent is not None:
            found[aid] = ent
    if cpath:
        try:
            statusline_prefs._atomic_write_json(cpath, {"ts": ts_now, "home": home, "agents": found})
        except OSError:
            return found
    return found


def _format_window_val(lbl: str, tok: int, sess: int) -> str:
    if tok > 0:
        return f"{lbl} {GREEN}{_fmt_tok(tok)}{RESET}"
    return f"{lbl} {GREEN}{sess}s{RESET}" if sess > 0 else ""


def render_other_agent_chips(window: str = "weekly", prefs: Optional[Mapping[str, Union[str, bool, int]]] = None) -> List[str]:
    """Render concise status/usage chips for installed official coding agents."""
    if prefs is not None and not bool(prefs.get("show_other_agents", False)):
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
