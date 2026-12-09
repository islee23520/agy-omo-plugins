#!/usr/bin/env python3
"""Cross-platform 1:1 port of statusline.sh for Antigravity CLI."""
from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import tempfile
import time
from typing import Dict, List, Optional, Tuple, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_agents  # noqa: E402
import statusline_omo  # noqa: E402

ESC = "\u001b["
RESET = ESC + "0m"
DIM = ESC + "2m"
GREEN = ESC + "32m"
YELLOW = ESC + "33m"
RED = ESC + "31m"
CYAN = ESC + "36m"
RAINBOW_RGB: Tuple[Tuple[int, int, int], ...] = (
    (255, 85, 85), (255, 165, 65), (255, 235, 85), (85, 235, 130), (65, 220, 255), (105, 155, 255), (205, 120, 255),
)
KEYWORD_TTL_SECONDS = 1800

Number = Union[int, float]
Scalar = Union[None, bool, int, float, str]
BucketMap = Dict[str, Union[Scalar, List[Scalar], Dict[str, Scalar]]]
PayloadMap = Dict[str, Union[Scalar, List[Scalar], BucketMap]]


def jround(val: Number) -> int:
    """Round halfway away from zero, matching jq/JS rounding."""
    if val >= 0:
        return int(math.floor(val + 0.5))
    return -int(math.floor(-val + 0.5))


def fmt_tok(val: Number) -> str:
    """Format a token count compactly (e.g. `1.2M`, `45k`)."""
    if val >= 1000000:
        n = jround(val / 100000) / 10
        s = str(int(n)) if n == int(n) else str(n)
        return f"{s}M"
    if val >= 1000:
        return f"{jround(val / 1000)}k"
    return str(jround(val))


def fmt_usd(val: Number) -> str:
    """Format a USD dollar figure to two decimal places."""
    s = str(jround(val * 100))
    if len(s) == 1:
        return "0.0" + s
    if len(s) == 2:
        return "0." + s
    return s[:-2] + "." + s[-2:]


def fmt_dur(sec: Number) -> str:
    """Format a countdown duration cleanly (`2d3h`, `1h5m`, `12m`)."""
    if sec >= 86400:
        return f"{int(math.floor(sec / 86400))}d{int(math.floor((sec % 86400) / 3600))}h"
    if sec >= 3600:
        return f"{int(math.floor(sec / 3600))}h{int(math.floor((sec % 3600) / 60))}m"
    return f"{int(math.ceil(sec / 60))}m"


def pct_used_color(p: Number) -> str:
    """Choose ANSI color for context-window usage percentage."""
    if p >= 85:
        return RED
    if p >= 60:
        return YELLOW
    return GREEN


def pct_rem_color(p: Number) -> str:
    """Choose ANSI color for remaining quota percentage."""
    if p < 20:
        return RED
    if p < 50:
        return YELLOW
    return GREEN


def bucket_label(k: str) -> str:
    """Map quota bucket keys to short display labels."""
    return {"gemini-5h": "G5h", "gemini-weekly": "G7d", "3p-5h": "3P5h", "3p-weekly": "3P7d"}.get(k, k)


def _as_num(v: Union[Scalar, List[Scalar], Dict[str, Scalar], BucketMap]) -> Optional[Number]:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return v
    return None


def _render_ctx_and_tok(cw: BucketMap, width: Number) -> Tuple[str, Optional[str]]:
    in_tok = _as_num(cw.get("total_input_tokens")) or 0
    out_tok = _as_num(cw.get("total_output_tokens")) or 0
    win = _as_num(cw.get("context_window_size")) or 0
    used_pct = _as_num(cw.get("used_percentage"))
    if used_pct is None and win > 0:
        used_pct = (in_tok + out_tok) * 100 / win

    if used_pct is not None:
        pct_r = jround(used_pct * 10) / 10
        pct_r_str = str(int(pct_r)) if pct_r == int(pct_r) else str(pct_r)
        ctx_part = f"{CYAN}Ctx{RESET} {pct_used_color(used_pct)}{pct_r_str}%{RESET}"
        if win > 0:
            used_approx = win * used_pct / 100
            ctx_part += f" {DIM}({fmt_tok(used_approx)}/{fmt_tok(win)}){RESET}"
    else:
        ctx_part = f"{CYAN}Ctx{RESET} {DIM}--{RESET}"

    if width >= 95 and (in_tok + out_tok) > 0:
        cu = cw.get("current_usage")
        cache = (_as_num(cu.get("cache_read_input_tokens")) if isinstance(cu, dict) else None) or 0
        tok_part: Optional[str] = f"{CYAN}Tok{RESET} {fmt_tok(in_tok)}↑/{fmt_tok(out_tok)}↓"
        if cache > 0:
            tok_part += f" {DIM}({fmt_tok(cache)}⚡){RESET}"
    else:
        tok_part = None
    return ctx_part, tok_part


def _render_quota(qobj: BucketMap) -> Optional[str]:
    has_gemini = any(k.startswith("gemini-") for k in qobj)
    base_order = ["gemini-5h", "gemini-weekly", "3p-5h", "3p-weekly"]
    ordered_keys = base_order + sorted(k for k in qobj if k not in base_order)

    quota_items: List[str] = []
    for k in ordered_keys:
        b = qobj.get(k)
        if not isinstance(b, dict) or (b.get("disabled") is True):
            continue
        rem_frac = _as_num(b.get("remaining_fraction"))
        rem_amt = _as_num(b.get("remaining_amount"))
        if rem_frac is not None:
            reset_raw = b.get("reset_time")
            reset_time = reset_raw if isinstance(reset_raw, str) else ""
            if k.startswith("3p-") and has_gemini and rem_frac >= 0.999 and (reset_time == "" or reset_time.startswith("1970")):
                continue
            rem_pct = jround(rem_frac * 100)
            ris = _as_num(b.get("reset_in_seconds"))
            rst = f" {DIM}{fmt_dur(ris)}{RESET}" if (ris is not None and ris > 0 and not reset_time.startswith("1970")) else ""
            quota_items.append(f"{bucket_label(k)} {pct_rem_color(rem_pct)}{rem_pct}%{RESET}{rst}")
        elif rem_amt is not None:
            quota_items.append(f"{bucket_label(k)} {rem_amt}")

    return " · ".join(quota_items) if quota_items else None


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


def _read_kw_file(path: str, now: float) -> Tuple[float, List[str]]:
    if not os.path.isfile(path):
        return 0.0, []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        if not isinstance(obj, dict):
            return 0.0, []
        ts = float(obj.get("ts") or 0.0)
        if ts <= 0 or (now - ts) > KEYWORD_TTL_SECONDS:
            return 0.0, []
        raw = obj.get("keywords")
        items = raw if isinstance(raw, list) else str(raw or "").split(",")
        return ts, [str(x).strip().upper() for x in items if str(x).strip()]
    except (OSError, ValueError, TypeError):
        return 0.0, []


def _load_active_keywords(data: PayloadMap, max_items: int = 2) -> List[str]:
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
    now = time.time()
    conv_cands: List[str] = []
    for k in ("conversation_id", "conversationId", "session_id", "sessionId"):
        v = data.get(k)
        if isinstance(v, str) and v.strip():
            h = hashlib.sha256(v.strip().encode("utf-8", errors="replace")).hexdigest()[:24]
            conv_cands.append(os.path.join(base, h, "active_keyword.json"))
    best_ts, best_kws = 0.0, []
    for path in conv_cands:
        ts, kws = _read_kw_file(path, now)
        if ts > best_ts:
            best_ts, best_kws = ts, kws
    if best_ts > 0.0:
        return best_kws[:max_items]
    ws = data.get("workspace")
    ws_cwd = ws.get("current_dir") if isinstance(ws, dict) else None
    for v in (data.get("cwd"), ws_cwd):
        if isinstance(v, str) and v.strip():
            norm = os.path.normcase(os.path.realpath(v.strip()))
            ch = hashlib.sha256(norm.encode("utf-8", errors="replace")).hexdigest()[:12]
            ts, kws = _read_kw_file(os.path.join(base, "_cwd_keywords", f"{ch}.json"), now)
            if ts > best_ts:
                best_ts, best_kws = ts, kws
    return best_kws[:max_items]


def render(data: Union[PayloadMap, Scalar, List[Scalar]]) -> str:
    """Render an Antigravity CLI status payload dict into a formatted ANSI line."""
    if not isinstance(data, dict):
        return ""

    width = _as_num(data.get("terminal_width"))
    eff_width: Number = 120 if width is None else width
    cw = data.get("context_window")
    ctx_part, tok_part = _render_ctx_and_tok(cw if isinstance(cw, dict) else {}, eff_width)

    q = data.get("quota")
    quota_part = _render_quota(q if isinstance(q, dict) else {})

    cost = data.get("cost")
    cost_part: Optional[str] = None
    if isinstance(cost, dict):
        total_usd = _as_num(cost.get("total_usd"))
        if total_usd is not None and total_usd > 0:
            cost_part = f"${fmt_usd(total_usd)}"
            sub_usd = _as_num(cost.get("subagent_usd"))
            if sub_usd is not None and sub_usd > 0:
                cost_part += f" {DIM}(sub ${fmt_usd(sub_usd)}){RESET}"

    kws = _load_active_keywords(data, max_items=1 if eff_width < 95 else 2)
    kw_part: Optional[str] = rainbow_text("✦ " + "·".join(kws)) if kws else None
    agent_usage = statusline_agents.render_agent_usage(eff_width)
    agent_l1 = agent_usage if (agent_usage and eff_width >= 105) else None
    agent_l2 = agent_usage if (agent_usage and eff_width < 105) else None

    parts = [p for p in (kw_part, ctx_part, tok_part, quota_part, agent_l1, cost_part) if p is not None]
    head = f" {DIM}│{RESET} ".join(parts)
    has_ulw_kw = any(k in ("ULW", "ULTRAWORK", "ULW-LOOP") for k in kws)
    extra = statusline_omo.render_omo_lines(data, eff_width, has_ulw_kw=has_ulw_kw, agent_usage=agent_l2)
    return "\n".join([head, *extra]) if extra else head


def main() -> int:
    """Read status JSON from stdin and write the formatted statusline to stdout."""
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    try:
        payload = sys.stdin.read()
        data = json.loads(payload) if payload.strip() else None
        if data is not None:
            sys.stdout.write(render(data) + "\n")
    except (OSError, json.JSONDecodeError, ValueError, BrokenPipeError):
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
