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
    if pct < 20:
        return RED
    return YELLOW if pct < 50 else GREEN


def _newest_codex_files(codex_home: str, limit: int = 3) -> List[str]:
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


def _format_codex_window(win: JsonMap, now: float, bar_width: int = 0) -> Optional[str]:
    used = win.get("used_percent")
    w_min = win.get("window_minutes")
    if not isinstance(used, (int, float)) or isinstance(used, bool) or not isinstance(w_min, (int, float)):
        return None
    label = "5h" if w_min <= 360 else ("7d" if w_min >= 7200 else f"{max(1, int(w_min // 60))}h")
    resets = win.get("resets_at")
    if isinstance(resets, (int, float)) and resets <= now:
        bar = f" {statusline_prefs.render_bar(100, bar_width)}" if bar_width > 0 else ""
        return f"{label} {GREEN}100%{RESET}{bar}"
    rem = max(0, min(100, int(round(100.0 - float(used)))))
    bar = f" {statusline_prefs.render_bar(rem, bar_width)}" if bar_width > 0 else ""
    rst = f" {DIM}{_fmt_dur(float(resets) - now)}{RESET}" if isinstance(resets, (int, float)) and resets > now else ""
    return f"{label} {_rem_color(rem)}{rem}%{RESET}{bar}{rst}"


def _read_codex_rate_limits(codex_home: str, now: float, bar_width: int = 0) -> Optional[str]:
    for fp in _newest_codex_files(codex_home):
        try:
            with open(fp, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 65536))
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
            parts = [s for k in ("primary", "secondary") if isinstance(rl.get(k), dict) for s in (_format_codex_window(rl[k], now, bar_width=bar_width),) if s]
            if parts:
                return " ".join(parts)
    return None


def _read_claude_recent_usage(claude_home: str, now: float) -> Tuple[int, int]:
    proj_dir = os.path.join(claude_home, "projects")
    if not os.path.isdir(proj_dir):
        return 0, 0
    cutoff = now - 18000.0
    cands: List[Tuple[float, str]] = []
    try:
        for sub in os.listdir(proj_dir):
            sdir = os.path.join(proj_dir, sub)
            if not os.path.isdir(sdir):
                continue
            for fn in os.listdir(sdir):
                if not fn.endswith(".jsonl"):
                    continue
                fp = os.path.join(sdir, fn)
                mt = os.path.getmtime(fp)
                if mt >= cutoff:
                    cands.append((mt, fp))
    except OSError:
        return 0, 0
    cands.sort(key=lambda pair: pair[0], reverse=True)
    tok_sum, turns = 0, 0
    for _, fp in cands[:8]:
        try:
            with open(fp, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 262144))
                lines = f.read().splitlines()
        except OSError:
            continue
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
                tok_sum += int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0) + int(u.get("cache_read_input_tokens") or 0)
                turns += 1
    return tok_sum, turns


def render_agent_chips(bar_width: int = 0) -> List[str]:
    """Return individual availability/quota/5h-usage chips for Codex and Claude agents."""
    rpath = os.environ.get("OMO_AGENT_READINESS_PATH", "").strip() or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "cache", "agent-readiness.json")
    cache = _read_json(rpath)
    if not cache:
        return []
    now = time.time()
    harnesses = cache.get("harnesses") if isinstance(cache.get("harnesses"), dict) else {}
    cooldowns = cache.get("cooldowns") if isinstance(cache.get("cooldowns"), dict) else {}
    chips: List[str] = []

    cdx_cd = cooldowns.get("codex") if isinstance(cooldowns.get("codex"), dict) else None
    cdx_h = harnesses.get("codex") if isinstance(harnesses.get("codex"), dict) else None
    if cdx_cd and isinstance(cdx_cd.get("until"), (int, float)) and cdx_cd["until"] > now:
        chips.append(f"{CYAN}codex{RESET} {RED}cd {_fmt_dur(cdx_cd['until'] - now)}{RESET}")
    elif cdx_h and cdx_h.get("usable"):
        cdx_home = os.environ.get("OMO_CODEX_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".codex")
        rl_txt = _read_codex_rate_limits(cdx_home, now, bar_width=bar_width)
        chips.append(f"{CYAN}codex{RESET} {rl_txt}" if rl_txt else f"{CYAN}codex{RESET} {GREEN}ready{RESET}")

    cld_cd = cooldowns.get("claude") if isinstance(cooldowns.get("claude"), dict) else None
    cld_h = harnesses.get("claude") if isinstance(harnesses.get("claude"), dict) else None
    if cld_cd and isinstance(cld_cd.get("until"), (int, float)) and cld_cd["until"] > now:
        chips.append(f"{CYAN}claude{RESET} {RED}cd {_fmt_dur(cld_cd['until'] - now)}{RESET}")
    elif cld_h and cld_h.get("usable"):
        cld_home = os.environ.get("OMO_CLAUDE_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".claude")
        tok_5h, _ = _read_claude_recent_usage(cld_home, now)
        chips.append(f"{CYAN}claude{RESET} 5h {GREEN}{_fmt_tok(tok_5h)}{RESET}" if tok_5h > 0 else f"{CYAN}claude{RESET} {GREEN}ready{RESET}")

    return [statusline_prefs.strip_ansi(c) for c in chips] if statusline_prefs.no_color() else chips


def render_agent_usage(width: Union[int, float] = 120, bar_width: int = 0) -> Optional[str]:
    """Render compact availability/quota/5h-usage chips for local Codex and Claude agents."""
    chips = render_agent_chips(bar_width=bar_width)
    if not chips:
        return None
    joined = f" {DIM}·{RESET} ".join(chips[: (1 if width < 75 else 2)])
    return statusline_prefs.strip_ansi(joined) if statusline_prefs.no_color() else joined
