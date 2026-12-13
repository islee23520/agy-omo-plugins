#!/usr/bin/env python3
"""Quota-aware Codex/Claude work allocator driven by official statusline rate-limit caches."""
from __future__ import annotations

import datetime
import json
import math
import os
import re
import sys
import time
from typing import Callable, Dict, List, Optional, Tuple, cast

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

import agy_omo_config
import omo_config
import omo_model_policy as mp
from agent_routing_data import AGY_GUIDE_FIRST_CATEGORIES, CATEGORY_ROUTING, CLAUDE_GUIDE_FIRST_CATEGORIES, ROLE_DEFAULT_ROUTING
from harness_probe import find_binary, probe_harnesses, resolve_codex_model
from omo_harness_catalog import normalize_agent_alias

CODEX_MAX_AGE_SEC, CLAUDE_MAX_AGE_SEC = 1800.0, 21600.0
MIN_MARGIN_PCT, LOW_QUOTA_PCT, LOW_SHIFT_MARGIN_PCT, GENEROUS_FLOOR_PCT = 10.0, 20.0, 5.0, 25.0
_ISO_FRAC_RE, _NUM_RE = re.compile(r"\.\d+"), re.compile(r"^[+-]?\d+(?:\.\d+)?$")


class QuotaInfo(TypedDict):
    remainingPct: float
    windows: Dict[str, float]


def is_quota_balance_enabled(cwd: Optional[str] = None) -> bool:
    """Return True unless quota-aware routing is disabled via env, `agy-omo.jsonc`, or legacy `omo.jsonc`."""
    if os.environ.get("OMO_QUOTA_BALANCE", "").strip().lower() in ("0", "false", "off", "no"):
        return False
    agy_cfg, _ = agy_omo_config.load_agy_omo_config(cwd=cwd)
    if "quota_balance" in agy_cfg:
        return agy_cfg.get("quota_balance") is not False
    cfg, _ = omo_config.load_omo_config(cwd=cwd)
    return cfg.get("quota_balance") is not False


def _cache_path(env_key: str, filename: str) -> Optional[str]:
    ov = os.environ.get(env_key, "").strip()
    if ov or os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return ov or None
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "cache", filename)


def _read_json(path: Optional[str]) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    try:
        with open(path or "", "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _finite(val: object) -> Optional[float]:  # noqa: OBJECT_OK
    return float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)) else None


def _parse_epoch(val: object) -> Optional[float]:  # noqa: OBJECT_OK
    num = _finite(val)
    if num is None and isinstance(val, str) and _NUM_RE.match(val.strip()):
        num = float(val.strip())
    if num is not None:
        return (num / 1000.0) if num > 1e12 else (num if num > 0 else None)
    if not isinstance(val, str) or not val.strip():
        return None
    txt = val.strip()
    iso = _ISO_FRAC_RE.sub("", txt[:-1] + "+00:00" if txt[-1] in ("Z", "z") else txt)
    try:
        dt = datetime.datetime.fromisoformat(iso)
        return (dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt).timestamp()
    except ValueError:
        return None


def _rem_pct(used: object, resets_at: object, now: float) -> Optional[float]:  # noqa: OBJECT_OK
    resets = _parse_epoch(resets_at)
    if resets is not None and resets <= now:
        return 100.0
    u = _finite(used)
    return max(0.0, min(100.0, 100.0 - u)) if u is not None else None


def _norm_codex_rl(raw: object, now: float) -> Optional[Dict[str, float]]:  # noqa: OBJECT_OK
    if not isinstance(raw, dict):
        return None
    by_id = raw.get("rateLimitsByLimitId")
    cands = [raw] + ([by_id["codex"]] if isinstance(by_id, dict) and isinstance(by_id.get("codex"), dict) else [])
    if isinstance(by_id, dict):
        cands.extend(v for k, v in by_id.items() if k != "codex" and isinstance(v, dict))
    for src in cands:
        wins: Dict[str, float] = {}
        for k in ("primary", "secondary"):
            w = src.get(k)
            if not isinstance(w, dict):
                continue
            wm = _finite(w.get("windowDurationMins") if "windowDurationMins" in w else w.get("window_minutes"))
            rem = _rem_pct(w.get("usedPercent") if "usedPercent" in w else w.get("used_percent"), w.get("resetsAt") if "resetsAt" in w else w.get("resets_at"), now)
            if wm is not None and rem is not None:
                lbl = "5h" if wm <= 360 else ("7d" if wm >= 7200 else f"{max(1, int(wm // 60))}h")
                wins[lbl] = min(wins[lbl], rem) if lbl in wins else rem
        if wins:
            return wins
    return None


def _newest_codex_rollout_rl(now: float, min_mtime: float) -> Optional[Dict[str, float]]:
    chome = os.environ.get("OMO_CODEX_HOME", "").strip() or ("" if os.environ.get("PYTEST_CURRENT_TEST", "").strip() else os.path.join(os.path.expanduser("~"), ".codex"))
    sdir = os.path.join(chome, "sessions") if chome else ""
    if not sdir or not os.path.isdir(sdir):
        return None
    files = [(os.path.getmtime(fp), fp) for root, _, fns in os.walk(sdir) for fn in fns if fn.startswith("rollout-") and fn.endswith(".jsonl") for fp in (os.path.join(root, fn),) if os.path.getmtime(fp) > min_mtime]
    for _, fp in sorted(files, reverse=True)[:6]:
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
                pl = obj.get("payload") if isinstance(obj, dict) else None
                wins = _norm_codex_rl(pl.get("rate_limits") if isinstance(pl, dict) else None, now)
                if wins:
                    return wins
            except ValueError:
                continue
    return None


def _read_codex_info(now: float) -> Optional[QuotaInfo]:
    p = _cache_path("OMO_CODEX_RATE_LIMITS_PATH", "codex-rate-limits.json")
    obj = _read_json(p) if p else None
    ts = _finite(obj.get("ts")) if obj else None
    cache_ts = ts if (ts is not None and ts > 0.0 and (now - ts) <= CODEX_MAX_AGE_SEC) else 0.0
    wins = _newest_codex_rollout_rl(now, cache_ts)
    if not wins and cache_ts > 0.0 and obj:
        wins = _norm_codex_rl(obj.get("rate_limits"), now)
    return {"remainingPct": round(min(wins.values()), 1), "windows": {k: round(v, 1) for k, v in wins.items()}} if wins else None


def _read_claude_info(now: float) -> Optional[QuotaInfo]:
    p = _cache_path("OMO_CLAUDE_RATE_LIMITS_PATH", "claude-rate-limits.json")
    obj = _read_json(p) if p else None
    ts = _finite(obj.get("ts")) if obj else None
    if not obj or ts is None or ts <= 0.0 or (now - ts) > CLAUDE_MAX_AGE_SEC:
        return None
    wins = {lbl: rem for key, lbl in (("five_hour", "5h"), ("seven_day", "7d")) for ent in (obj.get(key),) if isinstance(ent, dict) for rem in (_rem_pct(ent.get("used_percentage"), ent.get("resets_at"), now),) if rem is not None}
    return {"remainingPct": round(min(wins.values()), 1), "windows": {k: round(v, 1) for k, v in wins.items()}} if wins else None


def read_harness_quotas(now: Optional[float] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Return live official Codex & Claude remaining-quota snapshots and preferred harness."""
    t_now = time.time() if now is None else float(now)
    codex, claude = _read_codex_info(t_now), _read_claude_info(t_now)
    preferred: Optional[str] = None
    margin = 0.0
    if codex is not None and claude is not None:
        c_rem, l_rem = codex["remainingPct"], claude["remainingPct"]
        margin = round(abs(c_rem - l_rem), 1)
        if (min(c_rem, l_rem) < LOW_QUOTA_PCT and margin >= LOW_SHIFT_MARGIN_PCT) or (margin >= MIN_MARGIN_PCT and max(c_rem, l_rem) >= GENEROUS_FLOOR_PCT):
            preferred = "codex" if c_rem > l_rem else "claude"
    parts = [f"{n} {int(round(d['remainingPct']))}%" for n, d in (("codex", codex), ("claude", claude)) if d is not None]
    summary = " vs ".join(parts) + (f" (prefer {preferred})" if preferred else (" (balanced)" if len(parts) == 2 else ""))
    return {"enabled": is_quota_balance_enabled(), "codex": codex, "claude": claude, "preferred": preferred, "marginPct": margin, "summary": summary}


def maybe_rebalance_route(
    primary_h: str, alt_h: Optional[str], alt_spec: Tuple[Optional[str], Optional[str], Optional[str]],
    norm_category: Optional[str], eff_role: str, probe: Dict[str, object],  # noqa: OBJECT_OK
    is_usable_fn: Callable[[str, Dict[str, object]], bool], find_bin_fn: Callable[[str], Optional[str]],  # noqa: OBJECT_OK
) -> Optional[Tuple[str, Optional[str], Optional[str], Optional[str], str, str]]:
    """Shift a flexible Codex/Claude route to whichever harness has more generous remaining quota."""
    pinned = AGY_GUIDE_FIRST_CATEGORIES | CLAUDE_GUIDE_FIRST_CATEGORIES | mp.DEFAULT_ASTRA_TARGETS
    if not is_quota_balance_enabled() or (norm_category or "").strip().lower() in pinned:
        return None
    if primary_h not in ("codex", "claude") or alt_h not in ("codex", "claude") or primary_h == alt_h or not is_usable_fn(alt_h, probe):
        return None
    alt_bin = find_bin_fn(alt_h)
    if not alt_bin:
        return None
    quotas = read_harness_quotas()
    cur_d, alt_d = quotas.get(primary_h), quotas.get(alt_h)
    if not isinstance(cur_d, dict) or not isinstance(alt_d, dict):
        return None
    cur_rem, alt_rem = _finite(cur_d.get("remainingPct")), _finite(alt_d.get("remainingPct"))
    if cur_rem is None or alt_rem is None:
        return None
    margin = alt_rem - cur_rem
    if not ((cur_rem < LOW_QUOTA_PCT and margin >= LOW_SHIFT_MARGIN_PCT) or (margin >= MIN_MARGIN_PCT and alt_rem >= GENEROUS_FLOOR_PCT)):
        return None
    alt_m, alt_e, alt_t = alt_spec
    non_astra_shift = (norm_category or "").strip().lower() not in mp.DEFAULT_ASTRA_TARGETS
    if alt_h == "codex" and (mp.is_astra_model(alt_m) or mp.is_astra_model(alt_t) or alt_t == "codex-reviewer") and non_astra_shift:
        alt_m, alt_t = resolve_codex_model("sol"), "codex-sol"
    elif alt_h == "codex" and alt_m:
        alt_m = resolve_codex_model(alt_m)
    return alt_h, alt_m, alt_e, alt_t, str(alt_bin), f"quota-balance ({alt_h} {int(round(alt_rem))}% > {primary_h} {int(round(cur_rem))}%)"


def _slot_spec(harness: str, norm_cat: Optional[str], eff_role: str, base: Tuple[str, ...]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    p_h, p_m, p_e, f_h, f_m, f_e, _, p_t, f_t = base
    m, e, t = (p_m, p_e, p_t) if harness == p_h else ((f_m, f_e, f_t) if harness == f_h else (("sol", "medium", "codex-sol") if harness == "codex" else ("sonnet", "medium", "claude-worker")))
    if harness == "codex":
        non_astra_shift = (norm_cat or "").strip().lower() not in mp.DEFAULT_ASTRA_TARGETS
        if (mp.is_astra_model(m) or mp.is_astra_model(t) or t == "codex-reviewer") and non_astra_shift:
            m, t = "sol", "codex-sol"
        return resolve_codex_model(m or "sol"), e, t
    return m, e, t


def allocate_tasks(count: int, role: str = "implementer", category: Optional[str] = None, probe: Optional[Dict[str, object]] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Distribute `count` parallel tasks across Codex and Claude weighted by remaining quota."""
    n, norm_cat = max(1, min(32, int(count))), normalize_agent_alias(category) if category else None
    base = CATEGORY_ROUTING[norm_cat] if (norm_cat and norm_cat in CATEGORY_ROUTING) else ROLE_DEFAULT_ROUTING.get(role, ROLE_DEFAULT_ROUTING["implementer"])
    eff_role = base[6] if (norm_cat and norm_cat in CATEGORY_ROUTING) else role
    pr = probe if probe is not None else probe_harnesses(live_check=False)
    quotas = read_harness_quotas()
    c_d, l_d = quotas.get("codex"), quotas.get("claude")
    c_p, l_p = pr.get("codex"), pr.get("claude")
    c_ok = isinstance(c_p, dict) and bool(c_p.get("usable")) and bool(find_binary("codex"))
    l_ok = isinstance(l_p, dict) and bool(l_p.get("usable")) and bool(find_binary("claude"))
    pinned = AGY_GUIDE_FIRST_CATEGORIES | CLAUDE_GUIDE_FIRST_CATEGORIES | mp.DEFAULT_ASTRA_TARGETS
    if (norm_cat or "").strip().lower() in pinned or agy_omo_config.get_routing_strategy() == "agy-native-first" or not is_quota_balance_enabled() or not (c_ok and l_ok) or not (isinstance(c_d, dict) and isinstance(l_d, dict)):
        import agent_routing  # noqa: PLC0415

        r = agent_routing.resolve_route(category=norm_cat, role=eff_role, fallback="cross", probe=cast(Dict[str, agent_routing.ProbeEntry], pr))
        h = str(r.get("harness") or base[0])
        slot = {"harness": h, "model": r.get("resolvedModel"), "effort": r.get("resolvedEffort"), "template": r.get("recommendedTemplate")}
        capped = mp.cap_astra_slots(n, slot, resolve_codex_model("sol"))
        if capped is not None:
            return {"ok": bool(r.get("ok")), "count": n, "quotas": quotas, "counts": capped[1], "slots": capped[0], "astraMaxConcurrency": capped[2], "reason": "astra-concurrency-capped"}
        return {"ok": bool(r.get("ok")), "count": n, "quotas": quotas, "counts": {h: n}, "slots": [{"index": i + 1, **slot} for i in range(n)], "reason": "pinned-or-single-harness"}

    c_rem, l_rem = max(0.0, float(c_d["remainingPct"])), max(0.0, float(l_d["remainingPct"]))
    tot = c_rem + l_rem
    if tot <= 0.0:
        c_cnt, l_cnt = (n, 0) if base[0] == "codex" else (0, n)
    else:
        c_raw, l_raw = n * c_rem / tot, n * l_rem / tot
        c_cnt, l_cnt = int(math.floor(c_raw)), int(math.floor(l_raw))
        if c_cnt + l_cnt < n and ((c_raw - c_cnt) > (l_raw - l_cnt) or (abs((c_raw - c_cnt) - (l_raw - l_cnt)) < 1e-9 and (c_rem > l_rem or (c_rem == l_rem and base[0] == "codex")))):
            c_cnt += n - c_cnt - l_cnt
        l_cnt = n - c_cnt
    acc, specs, rems = {"codex": 0, "claude": 0}, {h: _slot_spec(h, norm_cat, eff_role, base) for h in ("codex", "claude")}, {"codex": c_rem, "claude": l_rem}
    slots: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for idx in range(1, n + 1):
        acc["codex"] += c_cnt
        acc["claude"] += l_cnt
        pick = "codex" if (acc["codex"] > acc["claude"] or (acc["codex"] == acc["claude"] and (rems["codex"], base[0] == "codex") >= (rems["claude"], base[0] == "claude"))) else "claude"
        acc[pick] -= n
        m, e, t = specs[pick]
        slots.append({"index": idx, "harness": pick, "model": m, "effort": e, "template": t})
    return {"ok": True, "count": n, "quotas": quotas, "counts": {"codex": c_cnt, "claude": l_cnt}, "slots": slots, "reason": "proportional-remaining-quota"}


def format_policy_and_quota_block() -> str:
    """Format `[omo-native agy-model-policy]` + `[omo-native model-policy]` + quota hint for SessionStart."""
    agy_blk = agy_omo_config.format_agy_model_policy_block()
    pol = mp.summarize_model_policy()
    astra_txt = ", ".join(pol["astraTargets"]) if pol["astraTargets"] else "none declared"
    q = read_harness_quotas()
    q_line = f"\n- Quota-aware allocation: live {q['summary']} — `omo-native_agents` (`route`/`run`) auto-prefers the harness with more generous remaining quota on flexible tasks (`route(count=N)` splits parallel work proportionally)." if q.get("summary") else ""
    claude_line = (
        "- Claude CLI disabled in agy-omo.jsonc (subscription inactive): `architect`/`plan-consultant`/`artistry` route via `agy` 3P Claude (`claude-opus-5-5-high`) and Codex Astra.\n"
        if "claude" in agy_omo_config.get_disabled_harnesses()
        else "- Claude-first (OmO Guide #1 = Claude Fable -> fallback Codex Astra / `agy` 3P Claude): `artistry` (`fable`/`max`/`claude-fable`), `architect` (`fable`/`xhigh`/`claude-architect`), `plan-consultant` (`fable`/`max`/`claude-architect`).\n"
    )
    cap = pol.get("astraMaxConcurrency")
    cap_txt = f"Astra lane cap={cap} via `task.model_concurrency` (active Astra lanes >= {cap} are blocked with Sol/AGY fallback guidance)." if cap is not None else "Astra concurrency unrestricted."
    return (
        agy_blk + f"\n[omo-native model-policy] `~/.omo/omo.jsonc` profile={pol['modelProfile'] or 'default'}.\n"
        "- AGY-first (OmO Guide #1 = Gemini 4 / Multimodal): `visual-engineering` (`pro`/Carbon), `writing` (`flash`/Hydrogen-High), `multimodal-looker` (`flash`/Neon) run directly on native `agy` (`invoke_subagent`).\n"
        + claude_line + f"- Astra targets in omo.jsonc: {astra_txt}.\n"
        + f"- Guide Policy: follow `~/.omo/omo.jsonc` + `~/.omo/agy-omo.jsonc` Model Matching Guide; {cap_txt}" + q_line
    )
