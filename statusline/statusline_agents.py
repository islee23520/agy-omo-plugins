#!/usr/bin/env python3
"""Read-only local agent quota, usage, and cooldown summary for Antigravity statusline."""
from __future__ import annotations

import json
import math
import os
import time
from typing import Dict, List, Optional, Tuple, Union

import statusline_prefs

ESC = "\u001b["
RESET, DIM, GREEN, YELLOW, RED, CYAN = ESC + "0m", ESC + "2m", ESC + "32m", ESC + "33m", ESC + "31m", ESC + "36m"

Scalar = Union[None, bool, int, float, str]
JsonMap = Dict[str, Union[Scalar, list, dict]]
WINDOWS_SEC: Dict[str, float] = {"5h": 18000.0, "weekly": 604800.0}


def _read_json(path: str) -> Optional[JsonMap]:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _fmt_dur(sec: float) -> str:
    s = max(0, int(sec))
    if s >= 86400:
        return f"{s // 86400}d{(s % 86400) // 3600}h"
    if s >= 3600:
        return f"{s // 3600}h{(s % 3600) // 60}m"
    return f"{max(1, int(math.ceil(s / 60.0)))}m"


def _fmt_tok(val: int) -> str:
    if val >= 1000000:
        n = round(val / 100000.0) / 10.0
        return f"{int(n) if n == int(n) else n}M"
    if val >= 1000:
        return f"{int(round(val / 1000.0))}k"
    return str(val)


def _rem_color(pct: int) -> str:
    return RED if pct < 20 else (YELLOW if pct < 50 else GREEN)


def _newest_codex_files(codex_home: str, limit: int = 8) -> List[str]:
    sess_dir = os.path.join(codex_home, "sessions")
    if not os.path.isdir(sess_dir):
        return []
    found: List[str] = []
    for y in sorted((d for d in os.listdir(sess_dir) if d.isdigit()), reverse=True):
        yd = os.path.join(sess_dir, y)
        for m in (sorted((d for d in os.listdir(yd) if d.isdigit()), reverse=True) if os.path.isdir(yd) else []):
            md = os.path.join(yd, m)
            for day in (sorted((d for d in os.listdir(md) if d.isdigit()), reverse=True) if os.path.isdir(md) else []):
                dd = os.path.join(md, day)
                files = sorted((f for f in os.listdir(dd) if f.startswith("rollout-") and f.endswith(".jsonl")), reverse=True) if os.path.isdir(dd) else []
                for fn in files:
                    found.append(os.path.join(dd, fn))
                    if len(found) >= limit:
                        return found
    return found


def _detect_local_codex_usable(cdx_home: str) -> bool:
    if any(os.path.isfile(os.path.join(cdx_home, fn)) for fn in ("auth.json", "models_cache.json")) or os.environ.get("OPENAI_API_KEY") or os.environ.get("CODEX_API_KEY"):
        return True
    return bool(_newest_codex_files(cdx_home, limit=1))


def _detect_local_claude_usable(cld_home: str) -> bool:
    if os.path.isfile(os.path.join(cld_home, ".credentials.json")) or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return True
    cj = _read_json(os.path.join(os.path.dirname(os.path.abspath(cld_home)), ".claude.json"))
    if cj and cj.get("oauthAccount"):
        return True
    proj_dir = os.path.join(cld_home, "projects")
    try:
        return any(os.path.isdir(os.path.join(proj_dir, sub)) and any(fn.endswith(".jsonl") for fn in os.listdir(os.path.join(proj_dir, sub))) for sub in (os.listdir(proj_dir) if os.path.isdir(proj_dir) else ()))
    except OSError:
        return False


def _format_codex_window(win: JsonMap, now: float, bar_width: int = 0, window: str = "weekly", show_reset: bool = True) -> Optional[str]:
    used, w_min = win.get("used_percent"), win.get("window_minutes")
    if not isinstance(used, (int, float)) or isinstance(used, bool) or not isinstance(w_min, (int, float)):
        return None
    is_5h, is_weekly = w_min <= 360, w_min >= 7200
    if (window == "weekly" and not is_weekly) or (window == "5h" and not is_5h):
        return None
    label = "5h" if is_5h else ("7d" if is_weekly else f"{max(1, int(w_min // 60))}h")
    resets = win.get("resets_at")
    if isinstance(resets, (int, float)) and resets <= now:
        bar = f" {statusline_prefs.render_bar(100, bar_width)}" if bar_width > 0 else ""
        return f"{label} {GREEN}100%{RESET}{bar}"
    rem = max(0, min(100, int(round(100.0 - float(used)))))
    bar = f" {statusline_prefs.render_bar(rem, bar_width)}" if bar_width > 0 else ""
    rst = f" {DIM}{_fmt_dur(float(resets) - now)}{RESET}" if show_reset and isinstance(resets, (int, float)) and resets > now else ""
    return f"{label} {_rem_color(rem)}{rem}%{RESET}{bar}{rst}"


def _read_codex_rate_limits(codex_home: str, now: float, bar_width: int = 0, window: str = "weekly", show_reset: bool = True) -> Optional[str]:
    for fp in _newest_codex_files(codex_home, limit=8):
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
            rl = pl.get("rate_limits") if isinstance(pl, dict) else None
            if not isinstance(rl, dict):
                continue
            parts = [s for k in ("primary", "secondary") if isinstance(rl.get(k), dict) for s in (_format_codex_window(rl[k], now, bar_width=bar_width, window=window, show_reset=show_reset),) if s]
            if parts:
                return " ".join(parts)
            if any(isinstance(rl.get(k), dict) for k in ("primary", "secondary")):
                return None
    return None


def _claude_cache_path() -> Optional[str]:
    ov = os.environ.get("OMO_CLAUDE_USAGE_CACHE_PATH", "").strip()
    if ov:
        return ov
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return None
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "cache", "claude-usage-cache.json")


def _parse_claude_file_tokens(fp: str) -> int:
    tok = 0
    with open(fp, "rb") as f:
        f.seek(0, os.SEEK_END)
        f.seek(max(0, f.tell() - 262144))
        lines = f.read().splitlines()
    for raw in lines:
        if b'"usage"' not in raw:
            continue
        try:
            obj = json.loads(raw.decode("utf-8", errors="ignore"))
        except ValueError:
            continue
        msg = obj.get("message") if isinstance(obj, dict) else None
        u = msg.get("usage") if isinstance(msg, dict) else None
        if isinstance(u, dict):
            tok += int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
    return tok


def _read_claude_usage(claude_home: str, now: float, window_sec: float) -> Tuple[int, int]:
    proj_dir = os.path.join(claude_home, "projects")
    if not os.path.isdir(proj_dir):
        return 0, 0
    cpath = _claude_cache_path()
    croot = (_read_json(cpath) or {}) if cpath else {}
    hkey = os.path.realpath(claude_home)
    hcache = croot.get(hkey) if isinstance(croot.get(hkey), dict) else {}
    summaries = hcache.get("summaries") if isinstance(hcache.get("summaries"), dict) else {}
    wkey = str(int(window_sec))
    cent = summaries.get(wkey) if isinstance(summaries.get(wkey), dict) else None
    if cent and (now - float(cent.get("ts") or 0.0)) < (5.0 if cent.get("partial") else 30.0):
        return int(cent.get("tok") or 0), int(cent.get("files") or 0)

    cutoff = now - window_sec
    cands: List[Tuple[float, int, str, str]] = []
    try:
        for sub in os.listdir(proj_dir):
            sdir = os.path.join(proj_dir, sub)
            if not os.path.isdir(sdir):
                continue
            for fn in os.listdir(sdir):
                if not fn.endswith(".jsonl"):
                    continue
                fp = os.path.join(sdir, fn)
                st = os.stat(fp)
                if st.st_mtime >= cutoff:
                    cands.append((st.st_mtime, st.st_size, os.path.join(sub, fn), fp))
    except OSError:
        return 0, 0

    cands.sort(key=lambda item: item[0], reverse=True)
    fcache = hcache.get("files") if isinstance(hcache.get("files"), dict) else {}
    prune_cut = now - 691200.0
    fcache = {k: v for k, v in fcache.items() if isinstance(v, dict) and float(v.get("mt") or 0.0) >= prune_cut}
    tok_sum, parsed, partial, t0 = 0, 0, False, time.monotonic()
    for mt, sz, rel, fp in cands:
        fe = fcache.get(rel)
        if isinstance(fe, dict) and abs(float(fe.get("mt") or 0.0) - mt) < 1e-6 and int(fe.get("sz") or -1) == sz:
            tok_sum += int(fe.get("tok") or 0)
            continue
        if parsed >= 64 or (time.monotonic() - t0) >= 0.12:
            partial = True
            continue
        try:
            ftok = _parse_claude_file_tokens(fp)
            fcache[rel] = {"mt": mt, "sz": sz, "tok": ftok}
            tok_sum += ftok
            parsed += 1
        except OSError:
            continue
    summaries[wkey] = {"ts": now, "tok": tok_sum, "files": len(cands), "partial": partial}
    if cpath:
        croot[hkey] = {"files": fcache, "summaries": summaries}
        try:
            statusline_prefs._atomic_write_json(cpath, croot)
        except OSError:
            return tok_sum, len(cands)
    return tok_sum, len(cands)


def _format_claude_chip(cld_home: str, now: float, window: str) -> str:
    if window == "5h":
        t5, _ = _read_claude_usage(cld_home, now, WINDOWS_SEC["5h"])
        return f"{CYAN}claude{RESET} 5h {GREEN}{_fmt_tok(t5)}{RESET}" if t5 > 0 else f"{CYAN}claude{RESET} {GREEN}ready{RESET}"
    if window == "all":
        t5, _ = _read_claude_usage(cld_home, now, WINDOWS_SEC["5h"])
        t7, _ = _read_claude_usage(cld_home, now, WINDOWS_SEC["weekly"])
        parts = [p for p in (f"5h {GREEN}{_fmt_tok(t5)}{RESET}" if t5 > 0 else "", f"7d {GREEN}{_fmt_tok(t7)}{RESET}" if t7 > 0 else "") if p]
        return f"{CYAN}claude{RESET} {' '.join(parts)}" if parts else f"{CYAN}claude{RESET} {GREEN}ready{RESET}"
    t7, _ = _read_claude_usage(cld_home, now, WINDOWS_SEC["weekly"])
    return f"{CYAN}claude{RESET} 7d {GREEN}{_fmt_tok(t7)}{RESET}" if t7 > 0 else f"{CYAN}claude{RESET} {GREEN}ready{RESET}"


def render_agent_chips(
    bar_width: int = 0, window: str = "weekly", show_codex: bool = True, show_claude: bool = True, show_reset: bool = True
) -> List[str]:
    """Return individual availability/quota/usage chips for Codex and Claude agents."""
    env_rpath = os.environ.get("OMO_AGENT_READINESS_PATH", "").strip()
    rpath = env_rpath or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "cache", "agent-readiness.json")
    cache = _read_json(rpath)
    if cache is None and env_rpath and not os.environ.get("OMO_CODEX_HOME", "").strip() and not os.environ.get("OMO_CLAUDE_HOME", "").strip():
        return []
    now = time.time()
    harnesses = cache.get("harnesses") if (cache and isinstance(cache.get("harnesses"), dict)) else {}
    cooldowns = cache.get("cooldowns") if (cache and isinstance(cache.get("cooldowns"), dict)) else {}
    cdx_home = os.environ.get("OMO_CODEX_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".codex")
    cld_home = os.environ.get("OMO_CLAUDE_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".claude")
    chips: List[str] = []

    if show_codex:
        cdx_cd = cooldowns.get("codex") if isinstance(cooldowns.get("codex"), dict) else None
        cdx_h = harnesses.get("codex") if isinstance(harnesses.get("codex"), dict) else None
        cdx_ok = bool(cdx_h.get("usable")) if cdx_h is not None else _detect_local_codex_usable(cdx_home)
        if cdx_cd and isinstance(cdx_cd.get("until"), (int, float)) and cdx_cd["until"] > now:
            chips.append(f"{CYAN}codex{RESET} {RED}cd {_fmt_dur(cdx_cd['until'] - now)}{RESET}")
        elif cdx_ok:
            rl = _read_codex_rate_limits(cdx_home, now, bar_width=bar_width, window=window, show_reset=show_reset)
            chips.append(f"{CYAN}codex{RESET} {rl}" if rl else f"{CYAN}codex{RESET} {GREEN}ready{RESET}")

    if show_claude:
        cld_cd = cooldowns.get("claude") if isinstance(cooldowns.get("claude"), dict) else None
        cld_h = harnesses.get("claude") if isinstance(harnesses.get("claude"), dict) else None
        cld_ok = bool(cld_h.get("usable")) if cld_h is not None else _detect_local_claude_usable(cld_home)
        if cld_cd and isinstance(cld_cd.get("until"), (int, float)) and cld_cd["until"] > now:
            chips.append(f"{CYAN}claude{RESET} {RED}cd {_fmt_dur(cld_cd['until'] - now)}{RESET}")
        elif cld_ok:
            chips.append(_format_claude_chip(cld_home, now, window))

    return [statusline_prefs.strip_ansi(c) for c in chips] if statusline_prefs.no_color() else chips


def render_agent_usage(width: Union[int, float] = 120, bar_width: int = 0, window: str = "weekly", show_reset: bool = True) -> Optional[str]:
    """Render compact availability/quota/usage chips for local Codex and Claude agents."""
    chips = render_agent_chips(bar_width=bar_width, window=window, show_reset=show_reset)
    if not chips:
        return None
    joined = f" {DIM}·{RESET} ".join(chips[: (1 if width < 75 else 2)])
    return statusline_prefs.strip_ansi(joined) if statusline_prefs.no_color() else joined
