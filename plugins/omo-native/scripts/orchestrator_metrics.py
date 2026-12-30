#!/usr/bin/env python3
"""Read-only orchestrator metrics, usage telemetry, and deterministic recommendations."""
from __future__ import annotations

import argparse, datetime, json, math, os, sys, time  # noqa: E401
from collections import deque
from typing import Dict, Final, List, Optional, Sequence, Tuple

_SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import agy_omo_config, hook_state, log_redactor, omo_paths, orchestrator_telemetry, plugin_error_log  # noqa: E401, E402

_TERM_LANE_STATUSES: Final[Tuple[str, ...]] = ("done", "completed", "failed", "blocked", "error")
_ALLOWED_LANE_STATUSES: Final[frozenset[str]] = frozenset({"running", "working", "busy", "idle", "done", "completed", "finished", "failed", "blocked", "error", "killed", "rejected", "unknown"})
_OVERDUE_DREAM_SECONDS: Final[int] = 7 * 86400


def _read_json_dict(path: str) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _bundle_scripts_dir() -> str:
    env_dir = os.environ.get("OMO_BUNDLE_SCRIPTS_DIR", "").strip()
    if env_dir:
        return os.path.abspath(os.path.expanduser(env_dir))
    sibling = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(_SCRIPT_DIR)), "omo-bundle", "scripts"))
    return sibling if os.path.isdir(sibling) else os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-bundle", "scripts")


def _percentile(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, max(0, int(math.ceil(pct * len(ordered))) - 1))], 1)


def _parse_iso_epoch(raw: Optional[str]) -> Optional[float]:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    text = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.datetime.fromisoformat(text)
    except ValueError:
        return None
    return (dt if dt.tzinfo is not None else dt.replace(tzinfo=datetime.timezone.utc)).timestamp()


def collect_error_log_metrics(log_path: Optional[str] = None, max_lines: int = 2000) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Summarize bounded error and slow-path telemetry from `agy-omo-errors.jsonl`."""
    raw_path = (log_path or "").strip() or os.environ.get("AGY_OMO_ERROR_LOG_PATH", "").strip()
    target = os.path.expanduser(raw_path) if raw_path else os.path.join(omo_paths.omo_home(), "logs", "agy-omo-errors.jsonl")
    total, errors, slow_events, comp_counts, comp_ms = 0, 0, 0, {}, {}
    available = os.path.isfile(target)
    if available:
        try:
            with open(target, "r", encoding="utf-8", errors="replace") as fh:
                lines = deque(fh, maxlen=max(1, int(max_lines)))
        except OSError:
            lines, available = deque(), False
        for line in lines:
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                obj = json.loads(s)
            except (ValueError, RecursionError):
                continue
            if not isinstance(obj, dict):
                continue
            total += 1
            comp = log_redactor.redact_text(str(obj.get("component") or "unknown")).strip()[:64] or "unknown"
            level = log_redactor.redact_text(str(obj.get("level") or "")).strip().lower()
            event = log_redactor.redact_text(str(obj.get("event") or "")).strip().lower()
            bucket = comp_counts.setdefault(comp, {"errors": 0, "slow": 0})
            is_err = level == "error"
            is_slow = level == "slow" or event in ("slow_path", "slow_execution")
            if is_err:
                errors += 1; bucket["errors"] += 1
            if is_slow:
                slow_events += 1; bucket["slow"] += 1
            if is_err or is_slow:
                raw_ms = obj.get("elapsed_ms") if obj.get("elapsed_ms") is not None else obj.get("elapsedMs")
                clean_ms = plugin_error_log.sanitize_elapsed_ms(raw_ms)
                if clean_ms is not None:
                    comp_ms.setdefault(comp, []).append(clean_ms)
    components: Dict[str, Dict[str, object]] = {}  # noqa: OBJECT_OK
    hotspots: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for comp, counts in comp_counts.items():
        p50_val, p95_val = _percentile(comp_ms.get(comp, []), 0.50), _percentile(comp_ms.get(comp, []), 0.95)
        components[comp] = {"errors": counts["errors"], "slow": counts["slow"], "p50_ms": p50_val, "p95_ms": p95_val}
        hotspots.append({"component": comp, "errors": counts["errors"], "slow": counts["slow"], "p50_ms": p50_val, "p95_ms": p95_val})
    hotspots.sort(key=lambda r: (-(int(r["errors"]) + int(r["slow"])), -(float(r["p95_ms"]) if r["p95_ms"] is not None else -1.0), str(r["component"])))
    return {"available": available, "latency_scope": "slow_and_error_events_only", "total_entries": total, "errors": errors, "slow_events": slow_events, "components": components, "top_hotspots": hotspots[:5]}


def _valid_iso(raw: object) -> Optional[str]:  # noqa: OBJECT_OK
    return raw.strip() if isinstance(raw, str) and _parse_iso_epoch(raw) is not None else None


def _top_usage_entries(data: Optional[Dict[str, object]], key_field: str, redact_key: bool) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    if not isinstance(data, dict):
        return []
    rows: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for key, val in data.items():
        cnt = val.get("count") if isinstance(key, str) and isinstance(val, dict) else None
        if isinstance(cnt, int) and not isinstance(cnt, bool):
            rows.append({key_field: log_redactor.redact_text(key) if redact_key else key, "count": cnt, "lastUsedAt": _valid_iso(val.get("lastUsedAt")) or ""})
    rows.sort(key=lambda r: str(r[key_field]))
    rows.sort(key=lambda r: str(r["lastUsedAt"]), reverse=True)
    rows.sort(key=lambda r: int(r["count"]), reverse=True)
    return rows[:10]


def collect_memory_usage_metrics(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Read `skills-usage.json`, `memory-usage.json`, and `dream/state.json` for this identity."""
    bdir = _bundle_scripts_dir()
    if not os.path.isfile(os.path.join(bdir, "omo_memory_core.py")):
        return {"available": False}
    if bdir not in sys.path:
        sys.path.append(bdir)
    try:
        import omo_memory_core  # noqa: PLC0415

        identity = omo_memory_core.resolve_identity(cwd=cwd or os.getcwd())
    except (ImportError, OSError, ValueError, TypeError):
        return {"available": False}
    rt = str(identity.get("runtime") or "") if isinstance(identity, dict) else ""
    if not rt or not os.path.isdir(rt):
        return {"available": False}
    ds = _read_json_dict(os.path.join(rt, "dream", "state.json")) or {}
    return {
        "available": True,
        "top_skills": _top_usage_entries(_read_json_dict(os.path.join(rt, "skills-usage.json")), "skill", True),
        "top_notes": _top_usage_entries(_read_json_dict(os.path.join(rt, "memory-usage.json")), "path", True),
        "dream_state": {k: _valid_iso(ds.get(k)) for k in ("lastDreamAt", "lastReflectionAt", "lastFactsAt")},
    }


def _goal_session_counts(cwd: Optional[str]) -> Dict[str, int]:
    counts: Dict[str, int] = {"active": 0, "completed": 0, "paused": 0}
    loop_dir = os.path.join(os.path.abspath(cwd or os.getcwd()), ".omo", "ulw-loop")
    if not os.path.isdir(loop_dir):
        return counts
    try:
        entries = sorted(os.listdir(loop_dir))
    except OSError:
        return counts
    for name in entries:
        doc = _read_json_dict(os.path.join(loop_dir, name, "goals.json"))
        if doc is None:
            continue
        explicit = doc.get("driverStatus")
        goals = doc.get("goals") or []
        status = explicit.strip().lower() if isinstance(explicit, str) and explicit.strip() else (
            "completed" if goals and all(isinstance(g, dict) and g.get("status") == "complete" for g in goals) else "active"
        )
        if status in counts:
            counts[status] += 1
    return counts


def _hc_lanes_snapshot() -> Dict[str, object]:  # noqa: OBJECT_OK
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or hook_state.SURFACE_BASE
    doc = _read_json_dict(os.path.join(base, "_hc_lanes.json")) or {}
    raw_lanes = doc.get("lanes") if isinstance(doc.get("lanes"), dict) else {}
    now, by_status, active_count = time.time(), {}, 0
    for rec in raw_lanes.values():
        if not isinstance(rec, dict):
            continue
        raw_st = str(rec.get("status") or "unknown").strip().lower() or "unknown"
        st = raw_st if raw_st in _ALLOWED_LANE_STATUSES else "unknown"
        ts_raw = rec.get("ts")
        if isinstance(ts_raw, (int, float)) and not isinstance(ts_raw, bool) and (now - float(ts_raw)) >= (120 if st in _TERM_LANE_STATUSES else 1800):
            continue
        by_status[st] = by_status.get(st, 0) + 1
        active_count += 0 if st in _TERM_LANE_STATUSES else 1
    return {"active_count": active_count, "by_status": by_status, "scope": "current_active_snapshot"}


def collect_policy_and_work_snapshot(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Capture active `agy-omo.jsonc` policy, goal-loop counts, and live `_hc_lanes.json` snapshot."""
    import quota_allocator  # noqa: PLC0415

    cfg, _ = agy_omo_config.load_agy_omo_config(cwd=cwd)
    pol = agy_omo_config.get_session_policy(cwd=cwd)
    strat = agy_omo_config.get_routing_strategy(cwd=cwd) or str(cfg.get("routing_strategy") or "auto")
    policy: Dict[str, object] = {  # noqa: OBJECT_OK
        "routing_strategy": strat,
        "reasoning_floor": str(pol.get("reasoning_floor") or "standard"),
        "disabled_harnesses": sorted(agy_omo_config.get_disabled_harnesses(cwd=cwd)),
        "quota_balance": quota_allocator.is_quota_balance_enabled(cwd=cwd),
    }
    return {"policy": policy, "goal_sessions": _goal_session_counts(cwd), "hc_lanes": _hc_lanes_snapshot()}


def build_recommendations(err_m: Dict[str, object], mem_m: Dict[str, object], snap: Dict[str, object]) -> List[str]:  # noqa: OBJECT_OK
    """Generate deterministic, redacted operational recommendations from observed metrics."""
    recs: List[str] = []
    for item in (err_m.get("top_hotspots") if isinstance(err_m.get("top_hotspots"), list) else []):
        if not isinstance(item, dict):
            continue
        comp, errs, p95_val = str(item.get("component") or "unknown"), int(item.get("errors") or 0), item.get("p95_ms")
        if errs >= 3:
            recs.append(f"Triage recurring errors in '{comp}' ({errs} errors in recent log window).")
        if isinstance(p95_val, (int, float)) and not isinstance(p95_val, bool) and float(p95_val) > 1500.0:
            recs.append(f"Investigate slow-path hotspot in '{comp}' (p95={float(p95_val):.1f}ms > 1500ms).")
    if mem_m.get("available"):
        ds = mem_m.get("dream_state")
        dream_ts = _parse_iso_epoch(ds.get("lastDreamAt") if isinstance(ds, dict) else None)
        if dream_ts is None:
            recs.append("Run /dream memory consolidation (no lastDreamAt recorded yet).")
        elif (time.time() - dream_ts) > _OVERDUE_DREAM_SECONDS:
            recs.append("Dream consolidation is overdue (>7 days since lastDreamAt); run /dream.")
        if isinstance(mem_m.get("top_skills"), list) and not mem_m["top_skills"]:
            recs.append("No skill usage recorded yet; invoke skills or verify skills-usage.json tracking.")
    pol = snap.get("policy")
    if isinstance(pol, dict):
        disabled = pol.get("disabled_harnesses")
        if isinstance(disabled, list) and disabled:
            recs.append(f"Disabled harnesses active ({', '.join(str(x) for x in disabled)}); fallback routing is engaged.")
        if pol.get("quota_balance") is True and pol.get("routing_strategy") == "agy-native-first":
            recs.append("quota_balance=true is idle under agy-native-first routing; disable quota_balance or switch strategy.")
    if not recs:
        recs.append("No recurring error hotspots, slow paths, or overdue maintenance detected.")
    return [log_redactor.redact_text(r) for r in recs]


def collect_metrics(cwd: Optional[str] = None, log_path: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Collect error logs, memory usage, context health, context breakdown, policy/work snapshot, and recommendations."""
    import context_breakdown, context_efficiency  # noqa: E401, PLC0415

    err_m, mem_m, snap = collect_error_log_metrics(log_path=log_path), collect_memory_usage_metrics(cwd=cwd), collect_policy_and_work_snapshot(cwd=cwd)
    ctx_h, h_tel = context_efficiency.audit_context_health(cwd=cwd), orchestrator_telemetry.collect_harness_telemetry()
    ctx_b = context_breakdown.analyze_context_breakdown()
    recs = build_recommendations(err_m, mem_m, snap)
    extra_recs = [log_redactor.redact_text(str(r)) for r in (*(ctx_h.get("recommendations") or []), *(ctx_b.get("recommendations") or [])) if str(r).strip()]
    if extra_recs:
        recs = [r for r in recs if r != "No recurring error hotspots, slow paths, or overdue maintenance detected."] + extra_recs
    return {"ok": True, "error_logs": err_m, "memory_usage": mem_m, "context_health": ctx_h, "context_breakdown": ctx_b, "harness_telemetry": h_tel, "policy_and_work": snap, "recommendations": recs}


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `agy-omo metrics|bench [status|recommend|context]`."""
    hook_state.configure_stdio()
    parser = argparse.ArgumentParser(prog="agy-omo metrics", description="Orchestrator metrics and recommendations.")
    parser.add_argument("command", nargs="?", choices=("status", "recommend", "context"), default="status")
    parser.add_argument("--cwd", default=None, help="Target workspace directory.")
    parser.add_argument("--log-path", default=None, help="Override error JSONL log path.")
    parser.add_argument("--transcript", default=None, help="Specific transcript.jsonl path for `context` breakdown.")
    parser.add_argument("--max-sessions", type=int, default=5, help="Max recent sessions to scan for `context` breakdown.")
    args = parser.parse_args(argv)
    if args.command == "context":
        import context_breakdown  # noqa: PLC0415

        print(json.dumps({"ok": True, **context_breakdown.analyze_context_breakdown(transcript_path=args.transcript, max_sessions=args.max_sessions)}, indent=2, ensure_ascii=False))
        return 0
    data = collect_metrics(cwd=args.cwd, log_path=args.log_path)
    pol_work = data["policy_and_work"]
    out = {"ok": True, "policy": pol_work.get("policy") if isinstance(pol_work, dict) else {}, "recommendations": data["recommendations"]} if args.command == "recommend" else data
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
