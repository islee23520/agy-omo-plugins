#!/usr/bin/env python3
"""Cross-platform 1:1 port of statusline.sh for Antigravity CLI."""
from __future__ import annotations

import hashlib, json, math, os, sys, time  # noqa: E401
from typing import Dict, List, Optional, Tuple, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)


def _log_sl_event(event: str, message: str, *, level: str = "error", exc: Optional[BaseException] = None, elapsed_ms: Optional[float] = None, lock_timeout: float = 0.4) -> None:
    try:
        import statusline_error_log as _sel  # noqa: PLC0415
        _sel.log_statusline_event(event, message, level=level, exc=exc, elapsed_ms=elapsed_ms, lock_timeout=lock_timeout)
    except Exception:  # noqa: BROAD_EXCEPT_OK
        return


try:
    import statusline_agents, statusline_anim, statusline_dynamic, statusline_native_dedupe, statusline_omo, statusline_prefs, statusline_quota_fleet  # noqa: E401, E402
    from statusline_prefs import CYAN, DIM, ESC, GREEN, RED, RESET, YELLOW  # noqa: E402
except Exception as _imp_exc:  # noqa: BROAD_EXCEPT_OK
    if __name__ == "__main__":
        _log_sl_event("import_error", str(_imp_exc), exc=_imp_exc, lock_timeout=0.05)
        sys.exit(0)
    raise

RAINBOW_RGB: Tuple[Tuple[int, int, int], ...] = ((255, 85, 85), (255, 165, 65), (255, 235, 85), (85, 235, 130), (65, 220, 255), (105, 155, 255), (205, 120, 255))
KEYWORD_TTL_SECONDS = 1800

Number = Union[int, float]
Scalar = Union[None, bool, int, float, str]
BucketMap = Dict[str, Union[Scalar, List[Scalar], Dict[str, Scalar]]]
PayloadMap = Dict[str, Union[Scalar, List[Scalar], BucketMap]]


def jround(val: Number) -> int:
    """Round halfway away from zero, matching jq/JS rounding."""
    return int(math.floor(val + 0.5)) if val >= 0 else -int(math.floor(-val + 0.5))


def fmt_tok(val: Number) -> str:
    """Format a token count compactly (e.g. `1.2M`, `45k`)."""
    if val >= 1000000:
        n = jround(val / 100000) / 10
        return f"{int(n) if n == int(n) else n}M"
    return f"{jround(val / 1000)}k" if val >= 1000 else str(jround(val))


def fmt_usd(val: Number) -> str:
    """Format a USD dollar figure to two decimal places."""
    s = str(jround(val * 100))
    return ("0.0" + s) if len(s) == 1 else (("0." + s) if len(s) == 2 else (s[:-2] + "." + s[-2:]))


def fmt_dur(sec: Number) -> str:
    """Format a countdown duration cleanly (`2d3h`, `1h5m`, `12m`)."""
    if sec >= 86400:
        return f"{int(math.floor(sec / 86400))}d{int(math.floor((sec % 86400) / 3600))}h"
    if sec >= 3600:
        return f"{int(math.floor(sec / 3600))}h{int(math.floor((sec % 3600) / 60))}m"
    return f"{int(math.ceil(sec / 60))}m"


def pct_used_color(p: Number) -> str:
    """Choose ANSI color for context-window usage percentage."""
    return RED if p >= 85 else (YELLOW if p >= 60 else GREEN)


def pct_rem_color(p: Number) -> str:
    """Choose ANSI color for remaining quota percentage."""
    return RED if p < 20 else (YELLOW if p < 50 else GREEN)


def bucket_label(k: str) -> str:
    """Map quota bucket keys to short display labels."""
    return {"gemini-5h": "G5h", "gemini-weekly": "G7d", "3p-5h": "3P5h", "3p-weekly": "3P7d"}.get(k, k)


def _as_num(v: Union[Scalar, List[Scalar], Dict[str, Scalar], BucketMap]) -> Optional[Number]:
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _render_ctx_and_tok(cw: BucketMap, width: Number) -> Tuple[str, Optional[str]]:
    in_tok, out_tok, win = _as_num(cw.get("total_input_tokens")) or 0, _as_num(cw.get("total_output_tokens")) or 0, _as_num(cw.get("context_window_size")) or 0
    used_pct = _as_num(cw.get("used_percentage"))
    used_pct = ((in_tok + out_tok) * 100 / win) if (used_pct is None and win > 0) else used_pct
    if used_pct is not None:
        pct_r = jround(used_pct * 10) / 10
        pct_r_str = str(int(pct_r)) if pct_r == int(pct_r) else str(pct_r)
        fbar = (" " + statusline_dynamic.render_fine_bar(used_pct, 6 if width < 100 else 8)) if width >= 72 else ""
        ctx_part = f"{CYAN}Ctx{RESET} {pct_used_color(used_pct)}{pct_r_str}%{RESET}{fbar}" + (f" {DIM}({fmt_tok(win * used_pct / 100)}/{fmt_tok(win)}){RESET}" if win > 0 else "")
    else:
        ctx_part = f"{CYAN}Ctx{RESET} {DIM}--{RESET}"
    if width >= 95 and (in_tok + out_tok) > 0:
        cu = cw.get("current_usage")
        cache = (_as_num(cu.get("cache_read_input_tokens")) if isinstance(cu, dict) else None) or 0
        tok_part: Optional[str] = f"{CYAN}Tok{RESET} {fmt_tok(in_tok)}↑/{fmt_tok(out_tok)}↓" + (f" {DIM}({fmt_tok(cache)}⚡){RESET}" if cache > 0 else "")
    else:
        tok_part = None
    return ctx_part, tok_part


def _render_quota_chips(
    qobj: BucketMap, bar_width: int = 0, window: str = "weekly", show_gemini: bool = True, show_3p: bool = True,
    show_reset: bool = True, suppress_quota_prefix: str = "", suppress_reset_prefix: str = "", active_bucket: str = "gemini",
) -> List[str]:
    has_gemini = any(k.startswith("gemini-") for k in qobj)
    base_order = ["3p-5h", "3p-weekly", "gemini-5h", "gemini-weekly"] if active_bucket == "3p" else ["gemini-5h", "gemini-weekly", "3p-5h", "3p-weekly"]
    ordered_keys = base_order + sorted(k for k in qobj if k not in base_order)

    quota_items: List[str] = []
    for k in ordered_keys:
        if (k.startswith("gemini-") and not show_gemini) or (k.startswith("3p-") and not show_3p):
            continue
        if (window == "weekly" and k.endswith("-5h")) or (window == "5h" and k.endswith("-weekly")):
            continue
        b = qobj.get(k)
        if not isinstance(b, dict) or (b.get("disabled") is True):
            continue
        rem_frac, rem_amt = _as_num(b.get("remaining_fraction")), _as_num(b.get("remaining_amount"))
        if rem_frac is not None:
            reset_raw = b.get("reset_time")
            reset_time = reset_raw if isinstance(reset_raw, str) else ""
            if k.startswith("3p-") and has_gemini and rem_frac >= 0.999 and (reset_time == "" or reset_time.startswith("1970")):
                continue
            ris = _as_num(b.get("reset_in_seconds"))
            sup_q = bool(suppress_quota_prefix and k.startswith(suppress_quota_prefix))
            allow_rst = show_reset and not (suppress_reset_prefix and k.startswith(suppress_reset_prefix))
            has_rst = bool(allow_rst and ris is not None and ris > 0 and not reset_time.startswith("1970"))
            if sup_q:
                if has_rst and ris is not None:
                    quota_items.append(f"{bucket_label(k)} {DIM}↻{fmt_dur(ris)}{RESET}")
                continue
            rem_pct = jround(rem_frac * 100)
            bar = f" {statusline_prefs.render_bar(rem_pct, bar_width)}" if bar_width > 0 else ""
            rst = f" {DIM}{fmt_dur(ris)}{RESET}" if (has_rst and ris is not None) else ""
            quota_items.append(f"{bucket_label(k)} {pct_rem_color(rem_pct)}{rem_pct}%{RESET}{bar}{rst}")
        elif rem_amt is not None:
            quota_items.append(f"{bucket_label(k)} {rem_amt}")

    return quota_items


def rainbow_text(text: str) -> str:
    """Apply a smooth 24-bit ANSI rainbow gradient across visible characters (respecting NO_COLOR)."""
    if not text or os.environ.get("NO_COLOR", "").strip() or os.environ.get("TERM", "") == "dumb":
        return text
    vis = [idx for idx, ch in enumerate(text) if not ch.isspace()]
    if not vis:
        return text
    stops = RAINBOW_RGB
    span = max(1, len(vis) - 1)
    out: List[str] = []
    pos = 0
    for idx, ch in enumerate(text):
        if ch.isspace():
            out.append(ch)
            continue
        t = (pos / span) * (len(stops) - 1)
        pos += 1
        lo = min(int(math.floor(t)), len(stops) - 2)
        frac = t - lo
        r = int(stops[lo][0] + (stops[lo + 1][0] - stops[lo][0]) * frac)
        g = int(stops[lo][1] + (stops[lo + 1][1] - stops[lo][1]) * frac)
        b = int(stops[lo][2] + (stops[lo + 1][2] - stops[lo][2]) * frac)
        out.append(f"{ESC}1;38;2;{r};{g};{b}m{ch}")
    out.append(RESET)
    return "".join(out)


def _read_kw_file(path: str, now: float, conv_id: str = "") -> Tuple[float, List[str]]:
    if not os.path.isfile(path):
        return 0.0, []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        if not isinstance(obj, dict):
            return 0.0, []
        if conv_id and "convId" in obj and (not isinstance(obj.get("convId"), str) or obj["convId"] != conv_id):
            return 0.0, []
        raw_ts = obj.get("ts")
        if not isinstance(raw_ts, (int, float)) or isinstance(raw_ts, bool):
            return 0.0, []
        ts = float(raw_ts)
        if not (ts > 0 and (now - ts) >= 0.0 and (now - ts) <= KEYWORD_TTL_SECONDS):
            return 0.0, []
        raw = obj["items"] if isinstance(obj.get("items"), list) else obj.get("keywords")
        items = raw if isinstance(raw, list) else (raw.split(",") if isinstance(raw, str) else [])
        return ts, [x.strip().upper() for x in items if isinstance(x, str) and x.strip()]
    except (OSError, ValueError, TypeError, OverflowError):
        return 0.0, []


def _load_active_keywords(data: PayloadMap, max_items: int = 2) -> List[str]:
    base, now = statusline_anim.surface_base(), time.time()
    conv_cands: List[Tuple[str, str]] = []
    for k in ("conversation_id", "conversationId", "session_id", "sessionId"):
        v = data.get(k)
        if isinstance(v, str) and v.strip():
            cid = v.strip()
            h = hashlib.sha256(cid.encode("utf-8", errors="replace")).hexdigest()[:24]
            conv_cands.append((cid, os.path.join(base, h, "active_keyword.json")))
    if not conv_cands:
        return []
    best_ts, best_kws = 0.0, []
    for cid, path in conv_cands:
        ts, kws = _read_kw_file(path, now, conv_id=cid)
        if ts > best_ts:
            best_ts, best_kws = ts, kws
    return best_kws[:max_items]


def render(data: Union[PayloadMap, Scalar, List[Scalar]], persist_snapshot: bool = True) -> str:
    """Render an Antigravity CLI status payload dict into dynamic width-aware ANSI lines."""
    if not isinstance(data, dict):
        return ""

    raw_w = _as_num(data.get("terminal_width"))
    if raw_w is None:
        try:
            raw_w = int(os.environ.get("COLUMNS") or 120)
        except ValueError:
            raw_w = 120
    eff_width: Number = max(26, raw_w)
    avail = max(24, int(eff_width) - 2)

    prefs = statusline_prefs.load_prefs()
    if persist_snapshot: statusline_prefs.maybe_save_snapshot(data)
    dedupe = statusline_native_dedupe.compute_dedupe_plan(data, prefs)

    want_ctx, want_tok = bool(prefs.get("show_ctx")) and not dedupe["suppress_ctx"], bool(prefs.get("show_tok"))
    ctx_part, tok_part = (None, None)
    if want_ctx or want_tok:
        cw = data.get("context_window")
        c_val, t_val = _render_ctx_and_tok(cw if isinstance(cw, dict) else {}, eff_width)
        ctx_part, tok_part = (c_val if want_ctx else None), (t_val if want_tok else None)

    cost = data.get("cost")
    total_usd = _as_num(cost.get("total_usd")) if (prefs.get("show_cost", True) and isinstance(cost, dict)) else None
    sub_usd = _as_num(cost.get("subagent_usd")) if (isinstance(cost, dict) and total_usd is not None and total_usd > 0) else None
    cost_part: Optional[str] = (f"${fmt_usd(total_usd)}" + (f" {DIM}(sub ${fmt_usd(sub_usd)}){RESET}" if (sub_usd is not None and sub_usd > 0) else "")) if (total_usd is not None and total_usd > 0) else None

    kws = _load_active_keywords(data, max_items=3)
    pipeline_style, show_topology = str(prefs.get("pipeline_style") or "flow"), bool(prefs.get("show_topology", True))
    extra, pre_phase, pre_spin = statusline_omo.render_omo_with_phase(
        data, eff_width, active_kws=kws, show_mem=bool(prefs.get("show_mem", True)),
        pipeline_style=pipeline_style, show_topology=show_topology, anim_style=str(prefs.get("anim_style") or "smooth"),
        show_subagents=bool(prefs.get("show_subagents", False)), suppress_native_tasks=dedupe["suppress_native_tasks"],
    ) if prefs.get("show_omo", True) else ([], None, None)
    state_chips, anim_style, smooth_phase = statusline_dynamic.prepare_state_section(
        data, prefs, statusline_omo.SPINNERS, smooth_phase=pre_phase, spin_idx=pre_spin, suppress_native_meta=dedupe["suppress_native_meta"]
    )

    qmode, qwin, bw_ov, show_reset, now = str(prefs.get("quota_mode") or "bars"), str(prefs.get("quota_window") or "weekly"), int(prefs.get("bar_width") or 0), bool(prefs.get("show_reset", True)), time.time()
    bw = statusline_prefs.bar_width_for(qmode, avail, override=bw_ov)
    acct_part = statusline_quota_fleet.format_agy_account_chip(avail, now, show_account=bool(prefs.get("show_account", True)))
    gui_part = statusline_native_dedupe.format_gui_bridge_chip(show_gui=bool(prefs.get("show_gui", True)))
    upd_part = statusline_quota_fleet.format_plugin_update_chip(now)
    q_dict = statusline_quota_fleet.resolve_agy_quota_dict(data.get("quota"), qmode, now, persist_live=persist_snapshot)
    active_bucket = dedupe["active_family"]
    q_pfx = "gemini-" if dedupe["suppress_gemini_quota"] else ("3p-" if dedupe["suppress_3p_quota"] else "")
    rst_pfx = ("3p-" if active_bucket == "3p" else ("gemini-" if active_bucket == "gemini" else "")) if dedupe["suppress_agy_active_reset"] else ""
    quota_chips = [] if qmode == "off" else _render_quota_chips(
        q_dict, bar_width=bw, window=qwin,
        show_gemini=bool(prefs.get("show_gemini", True)), show_3p=bool(prefs.get("show_3p", True)),
        show_reset=show_reset, suppress_quota_prefix=q_pfx, suppress_reset_prefix=rst_pfx, active_bucket=active_bucket,
    )
    agent_chips = statusline_agents.render_agent_chips(
        bar_width=bw, window=qwin, show_codex=bool(prefs.get("show_codex", True)),
        show_claude=bool(prefs.get("show_claude", True)), show_reset=show_reset, prefs=prefs, active_bucket=active_bucket,
    ) if prefs.get("show_agents", True) else []

    chip_secs = [(agent_chips, statusline_prefs.DOT_SEP), (quota_chips, statusline_prefs.DOT_SEP)] if active_bucket == "codex" else [(quota_chips, statusline_prefs.DOT_SEP), (agent_chips, statusline_prefs.DOT_SEP)]
    state_sec = [(state_chips, statusline_prefs.DOT_SEP)] if state_chips else []
    if qmode == "detail":
        top_items = [p for p in (acct_part, gui_part, upd_part, ctx_part, tok_part, cost_part) if p is not None]
        head_lines = statusline_prefs.pack_sections([*state_sec, (top_items, statusline_prefs.PIPE_SEP)], avail) if (state_chips or top_items) else []
        if quota_chips or agent_chips:
            head_lines.extend(statusline_prefs.pack_sections([([f"{CYAN}quota{RESET}"], statusline_prefs.PIPE_SEP), *chip_secs, ([f"{DIM}/sl{RESET}"], statusline_prefs.PIPE_SEP)], avail))
    else:
        meta = [p for p in (acct_part, gui_part, upd_part, ctx_part, tok_part) if p is not None]
        head_lines = statusline_prefs.pack_sections([*state_sec, (meta, statusline_prefs.PIPE_SEP), *chip_secs, ([cost_part] if cost_part else [], statusline_prefs.PIPE_SEP)], avail)

    all_lines = [*head_lines, *extra]
    return "\n".join([statusline_prefs.strip_ansi(ln) for ln in all_lines] if statusline_prefs.no_color() else all_lines)


def main() -> int:
    """Read status JSON from stdin and write the formatted statusline to stdout."""
    t0 = time.monotonic()
    try:
        for stream in (sys.stdin, sys.stdout):
            if hasattr(stream, "reconfigure"): stream.reconfigure(encoding="utf-8", errors="replace")
        payload = sys.stdin.read(); data = json.loads(payload) if payload.strip() else None; out = render(data) if data is not None else ""
        if out:
            try: sys.stdout.write(out + "\n"); sys.stdout.flush()
            except (BrokenPipeError, OSError): statusline_anim.silence_broken_stdout(); return 0
        if (elapsed_ms := (time.monotonic() - t0) * 1000.0) >= 1200.0: _log_sl_event("slow_render", f"statusline render took {elapsed_ms:.0f}ms", level="slow", elapsed_ms=elapsed_ms, lock_timeout=0.05)
    except BrokenPipeError: statusline_anim.silence_broken_stdout()
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        if isinstance(exc, OSError) and getattr(exc, "errno", None) in (22, 32): statusline_anim.silence_broken_stdout()
        else: _log_sl_event("render_error", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0, lock_timeout=0.1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
