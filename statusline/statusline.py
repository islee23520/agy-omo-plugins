#!/usr/bin/env python3
"""Cross-platform 1:1 port of statusline.sh for Antigravity CLI."""
from __future__ import annotations

import json
import math
import sys
from typing import Dict, List, Optional, Tuple, Union

ESC = "\u001b["
RESET = ESC + "0m"
DIM = ESC + "2m"
GREEN = ESC + "32m"
YELLOW = ESC + "33m"
RED = ESC + "31m"
CYAN = ESC + "36m"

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
    return {
        "gemini-5h": "G5h",
        "gemini-weekly": "G7d",
        "3p-5h": "3P5h",
        "3p-weekly": "3P7d",
    }.get(k, k)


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

    if win > 0 and used_pct is not None:
        pct_r = jround(used_pct * 10) / 10
        pct_r_str = str(int(pct_r)) if pct_r == int(pct_r) else str(pct_r)
        used_approx = win * used_pct / 100
        ctx_part = (
            f"{CYAN}Ctx{RESET} {pct_used_color(used_pct)}{pct_r_str}%{RESET} "
            f"{DIM}({fmt_tok(used_approx)}/{fmt_tok(win)}){RESET}"
        )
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

    parts = [p for p in (ctx_part, tok_part, quota_part, cost_part) if p is not None]
    return f" {DIM}│{RESET} ".join(parts)


def main() -> int:
    """Read status JSON from stdin and write the formatted statusline to stdout."""
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    try:
        payload = sys.stdin.read()
    except OSError:
        return 0
    if not payload.strip():
        return 0
    try:
        data = json.loads(payload)
    except (json.JSONDecodeError, ValueError):
        return 0

    out = render(data)
    try:
        sys.stdout.write(out + "\n")
    except BrokenPipeError:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
