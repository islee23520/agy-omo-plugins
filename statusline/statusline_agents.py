#!/usr/bin/env python3
"""Read-only local agent quota, usage, and cooldown summary for Antigravity statusline."""
from __future__ import annotations

import json, math, os, time  # noqa: E401
from typing import Dict, List, Mapping, Optional, Tuple, Union

import statusline_native_dedupe, statusline_prefs, statusline_quota_cache as qc  # noqa: E401
from statusline_prefs import CYAN, DIM, GREEN, RED, RESET, YELLOW

Scalar = Union[None, bool, int, float, str]
JsonMap = Dict[str, Union[Scalar, list, dict]]
WINDOWS_SEC: Dict[str, float] = {"5h": 18000.0, "weekly": 604800.0}


def _fmt_dur(sec: float) -> str:
    s = max(0, int(sec))
    if s >= 86400:
        return f"{s // 86400}d{(s % 86400) // 3600}h"
    if s >= 3600:
        return f"{s // 3600}h{(s % 3600) // 60}m"
    return f"{max(1, int(math.ceil(s / 60.0)))}m"


def _fmt_tok(val: int) -> str:
    if val >= 1000000:
        n = int(val / 100000.0 + 0.5) / 10.0
        return f"{int(n) if n == int(n) else n}M"
    if val >= 1000:
        return f"{int(val / 1000.0 + 0.5)}k"
    return str(val)


def _rem_color(pct: int) -> str:
    return RED if pct < 20 else (YELLOW if pct < 50 else GREEN)


_newest_codex_files = qc.newest_codex_files


def _is_win_prod() -> bool:
    return os.name == "nt" and not os.environ.get("PYTEST_CURRENT_TEST", "").strip()


def _detect_local_codex_usable(cdx_home: str, now: float) -> bool:
    if any(os.path.isfile(os.path.join(cdx_home, fn)) for fn in ("auth.json", "models_cache.json")) or os.environ.get("OPENAI_API_KEY") or os.environ.get("CODEX_API_KEY"):
        return True
    if qc.load_cached_codex_rate_limits(now)[0]:
        return True
    if _is_win_prod():
        qc.maybe_spawn_codex_refresh(now)
        return os.path.isdir(os.path.join(cdx_home, "sessions"))
    return bool(_newest_codex_files(cdx_home, limit=1))


def _detect_local_claude_usable(cld_home: str, now: float) -> bool:
    if os.path.isfile(os.path.join(cld_home, ".credentials.json")) or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return True
    if qc.load_cached_claude_rate_limits(now):
        return True
    cj = qc.read_json(os.path.join(os.path.dirname(os.path.abspath(cld_home)), ".claude.json"))
    if cj and cj.get("oauthAccount"):
        return True
    proj_dir = os.path.join(cld_home, "projects")
    if _is_win_prod():
        return os.path.isdir(proj_dir)
    try:
        return any(os.path.isdir(os.path.join(proj_dir, sub)) and any(fn.endswith(".jsonl") for fn in os.listdir(os.path.join(proj_dir, sub))) for sub in (os.listdir(proj_dir) if os.path.isdir(proj_dir) else ()))
    except OSError:
        return False


def _format_rate_window(
    label: str, used: float, resets: Optional[float], now: float, bar_width: int = 0, show_reset: bool = True
) -> str:
    if resets is not None and (not math.isfinite(resets) or resets <= now):
        bar = f" {statusline_prefs.render_bar(100, bar_width)}" if bar_width > 0 else ""
        return f"{label} {GREEN}100%{RESET}{bar}"
    rem = max(0, min(100, int(round(100.0 - float(used))))) if math.isfinite(float(used)) else 0
    bar = f" {statusline_prefs.render_bar(rem, bar_width)}" if bar_width > 0 else ""
    rst = f" {DIM}{_fmt_dur(resets - now)}{RESET}" if show_reset and resets is not None and resets > now else ""
    return f"{label} {_rem_color(rem)}{rem}%{RESET}{bar}{rst}"


def _format_codex_window(win: JsonMap, now: float, bar_width: int = 0, window: str = "weekly", show_reset: bool = True) -> Optional[str]:
    used, w_min = win.get("used_percent"), win.get("window_minutes")
    if not (qc._is_finite_num(used) and qc._is_finite_num(w_min)):
        return None
    is_5h, is_weekly = float(w_min) <= 360, float(w_min) >= 7200
    if (window == "weekly" and not is_weekly) or (window == "5h" and not is_5h):
        return None
    label = "5h" if is_5h else ("7d" if is_weekly else f"{max(1, int(float(w_min) // 60))}h")
    resets = qc.parse_epoch(win.get("resets_at"))
    return _format_rate_window(label, float(used), resets, now, bar_width=bar_width, show_reset=show_reset)


def _format_codex_rl(rl: JsonMap, now: float, bar_width: int = 0, window: str = "weekly", show_reset: bool = True) -> Optional[str]:
    parts = [s for k in ("primary", "secondary") if isinstance(rl.get(k), dict) for s in (_format_codex_window(rl[k], now, bar_width=bar_width, window=window, show_reset=show_reset),) if s]
    return " ".join(parts) if parts else None


def _read_codex_rate_limits(codex_home: str, now: float, bar_width: int = 0, window: str = "weekly", show_reset: bool = True) -> Optional[str]:
    qc.maybe_spawn_codex_refresh(now)
    cached_rl, cache_ts = qc.load_cached_codex_rate_limits(now)
    if _is_win_prod():
        return _format_codex_rl(cached_rl, now, bar_width=bar_width, window=window, show_reset=show_reset) if cached_rl else None
    files = qc.newest_codex_files(codex_home, limit=8)
    newer_rl, _ = qc.read_codex_rollout_rl_with_mtime(files, min_mtime=cache_ts if cached_rl else 0.0, now=now) if files else (None, 0.0)
    chosen = newer_rl or cached_rl
    return _format_codex_rl(chosen, now, bar_width=bar_width, window=window, show_reset=show_reset) if chosen else None


_claude_cache_path = qc.claude_usage_cache_path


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


def _read_claude_usage(claude_home: str, now: float, window_sec: float, allow_sync: bool = False) -> Tuple[int, int]:
    proj_dir = os.path.join(claude_home, "projects")
    if not os.path.isdir(proj_dir):
        return 0, 0
    cpath = _claude_cache_path()
    croot = (qc.read_json(cpath) or {}) if cpath else {}
    hkey = os.path.realpath(claude_home)
    hcache = croot.get(hkey) if isinstance(croot.get(hkey), dict) else {}
    summaries = hcache.get("summaries") if isinstance(hcache.get("summaries"), dict) else {}
    wkey = str(int(window_sec))
    cent = summaries.get(wkey) if isinstance(summaries.get(wkey), dict) else None
    age = (now - float(cent.get("ts") or 0.0)) if cent else float("inf")
    if cent and age < 30.0:
        return int(cent.get("tok") or 0), int(cent.get("files") or 0)
    if _is_win_prod() and not allow_sync:
        qc.maybe_spawn_claude_usage_refresh(now)
        return (int(cent.get("tok") or 0), int(cent.get("files") or 0)) if (cent and age <= 1800.0) else (0, 0)

    cutoff, t0, partial = now - window_sec, time.monotonic(), False
    cands: List[Tuple[float, int, str, str]] = []
    try:
        with os.scandir(proj_dir) as subs:
            for sub_ent in subs:
                if not sub_ent.is_dir():
                    continue
                if (time.monotonic() - t0) >= 0.08:
                    partial = True
                    break
                with os.scandir(sub_ent.path) as entries:
                    for ent in entries:
                        if not ent.name.endswith(".jsonl"):
                            continue
                        try:
                            st = ent.stat()
                        except OSError:
                            continue
                        if st.st_mtime >= cutoff:
                            cands.append((st.st_mtime, st.st_size, os.path.join(sub_ent.name, ent.name), ent.path))
                        if (time.monotonic() - t0) >= 0.08:
                            partial = True
                            break
                if partial:
                    break
    except OSError:
        return 0, 0

    cands.sort(key=lambda item: item[0], reverse=True)
    fcache = hcache.get("files") if isinstance(hcache.get("files"), dict) else {}
    prune_cut = now - 691200.0
    fcache = {k: v for k, v in fcache.items() if isinstance(v, dict) and float(v.get("mt") or 0.0) >= prune_cut}
    tok_sum, parsed = 0, 0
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
        croot["ts"] = now
        croot[hkey] = {"files": fcache, "summaries": summaries}
        try:
            statusline_prefs._atomic_write_json(cpath, croot)
        except OSError:
            return tok_sum, len(cands)
    return tok_sum, len(cands)


def _format_claude_bridged(now: float, bar_width: int, window: str, show_reset: bool) -> Optional[str]:
    rl = qc.load_cached_claude_rate_limits(now, trigger_refresh=True)
    if not rl:
        return None
    want = (("five_hour", "5h"),) if window == "5h" else ((("five_hour", "5h"), ("seven_day", "7d")) if window == "all" else (("seven_day", "7d"),))
    parts: List[str] = []
    for key, lbl in want:
        ent = rl.get(key)
        if isinstance(ent, dict) and isinstance(ent.get("used_percentage"), (int, float)):
            parts.append(_format_rate_window(lbl, float(ent["used_percentage"]), qc.parse_epoch(ent.get("resets_at")), now, bar_width=bar_width, show_reset=show_reset))
    return f"{CYAN}claude{RESET} {' '.join(parts)}" if parts else None


def _format_claude_chip(cld_home: str, now: float, window: str, bar_width: int = 0, show_reset: bool = True) -> str:
    bridged = _format_claude_bridged(now, bar_width=bar_width, window=window, show_reset=show_reset)
    if bridged:
        return bridged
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
    bar_width: int = 0, window: str = "weekly", show_codex: bool = True, show_claude: bool = True, show_reset: bool = True,
    prefs: Optional[Mapping[str, Union[str, bool, int]]] = None, active_bucket: Optional[str] = None, model: Optional[JsonMap] = None,
) -> List[str]:
    """Return individual availability/quota/usage chips for Codex, Claude, and other installed agents."""
    env_rpath = os.environ.get("OMO_AGENT_READINESS_PATH", "").strip()
    rpath = env_rpath or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "cache", "agent-readiness.json")
    cache = qc.read_json(rpath)
    if cache is None and env_rpath and not any(os.environ.get(k, "").strip() for k in ("OMO_CODEX_HOME", "OMO_CLAUDE_HOME", "OMO_OTHER_AGENTS_HOME", "OMO_OTHER_AGENTS_BINS")):
        return []
    now = time.time()
    harnesses = cache.get("harnesses") if (cache and isinstance(cache.get("harnesses"), dict)) else {}
    cooldowns = cache.get("cooldowns") if (cache and isinstance(cache.get("cooldowns"), dict)) else {}
    cdx_home = os.environ.get("OMO_CODEX_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".codex")
    cld_home = os.environ.get("OMO_CLAUDE_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".claude")
    cdx_chip, cld_chip = None, None

    if show_codex:
        cdx_cd = cooldowns.get("codex") if isinstance(cooldowns.get("codex"), dict) else None
        cdx_h = harnesses.get("codex") if isinstance(harnesses.get("codex"), dict) else None
        cdx_ok = bool(cdx_h.get("usable")) if cdx_h is not None else _detect_local_codex_usable(cdx_home, now)
        if cdx_cd and isinstance(cdx_cd.get("until"), (int, float)) and cdx_cd["until"] > now:
            cdx_chip = f"{CYAN}codex{RESET} {RED}cd {_fmt_dur(cdx_cd['until'] - now)}{RESET}"
        elif cdx_ok:
            rl = _read_codex_rate_limits(cdx_home, now, bar_width=bar_width, window=window, show_reset=show_reset)
            cdx_chip = f"{CYAN}codex{RESET} {rl}" if rl else f"{CYAN}codex{RESET} {GREEN}ready{RESET}"

    if show_claude:
        cld_cd = cooldowns.get("claude") if isinstance(cooldowns.get("claude"), dict) else None
        cld_h = harnesses.get("claude") if isinstance(harnesses.get("claude"), dict) else None
        cld_ok = bool(cld_h.get("usable")) if cld_h is not None else _detect_local_claude_usable(cld_home, now)
        if cld_cd and isinstance(cld_cd.get("until"), (int, float)) and cld_cd["until"] > now:
            cld_chip = f"{CYAN}claude{RESET} {RED}cd {_fmt_dur(cld_cd['until'] - now)}{RESET}"
        elif cld_ok:
            cld_chip = _format_claude_chip(cld_home, now, window, bar_width=bar_width, show_reset=show_reset)

    bucket = statusline_native_dedupe.resolve_model_quota_bucket(model if model is not None else {"quota_bucket": active_bucket}) if (model is not None or active_bucket) else ""
    chips: List[str] = [c for c in ((cld_chip, cdx_chip) if bucket == "3p" else (cdx_chip, cld_chip)) if c]

    if prefs is None or bool(prefs.get("show_other_agents", True)):
        import statusline_other_agents  # noqa: PLC0415

        chips.extend(statusline_other_agents.render_other_agent_chips(window=window, prefs=prefs))

    return [statusline_prefs.strip_ansi(c) for c in chips] if statusline_prefs.no_color() else chips


def render_agent_usage(width: Union[int, float] = 120, bar_width: int = 0, window: str = "weekly", show_reset: bool = True) -> Optional[str]:
    """Render compact availability/quota/usage chips for local Codex and Claude agents."""
    chips = render_agent_chips(bar_width=bar_width, window=window, show_reset=show_reset)
    if not chips:
        return None
    joined = f" {DIM}·{RESET} ".join(chips[: (1 if width < 75 else 2)])
    return statusline_prefs.strip_ansi(joined) if statusline_prefs.no_color() else joined
