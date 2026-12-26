#!/usr/bin/env python3
"""Collect, deduplicate, triage, and report `agy-omo-plugins` error/debug logs across local & `hc` fleet."""
from __future__ import annotations

import argparse, json, os, re, subprocess, sys, time
from typing import Dict, Final, List, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

import cli_log_scanner as scanner, hc_fleet_transport as transport, hook_state, omo_paths, plugin_error_log as pel  # noqa: E401, E402

JsonMap = pel.JsonMap
aggregate_events = scanner.aggregate_events
parse_cli_log_line = scanner.parse_cli_log_line
scan_local_cli_logs = scanner.scan_local_cli_logs


def inbox_dir(override: Optional[str] = None) -> Optional[str]:
    """Return local directory storing collected fleet triage snapshots."""
    raw = (override or "").strip() or os.environ.get("AGY_OMO_LOG_INBOX_DIR", "").strip()
    if raw: return os.path.expanduser(raw)
    return None if os.environ.get("PYTEST_CURRENT_TEST", "").strip() else os.path.join(omo_paths.omo_home(), "logs", "fleet-inbox")


def _parse_jsonl_bytes(raw: bytes, machine: str, since_ts: float, bad_out: Optional[List[str]] = None) -> List[JsonMap]:
    out: List[JsonMap] = []
    for ln in raw.decode("utf-8", errors="replace").split("\n"):
        s = ln.strip()
        if not s.startswith("{"): continue
        try: obj = json.loads(s)
        except ValueError: continue
        except RecursionError:
            if bad_out is not None: bad_out.append("RecursionError")
            continue
        if isinstance(obj, dict) and (ts := pel.safe_ts(obj.get("ts"))) is not None and ts >= since_ts:
            rec = dict(obj); rec["ts"], rec["machine"], rec["source"] = ts, machine, "plugin-jsonl"; out.append(rec)
    return out


def _collect_remote_machine(machine: str, since_ts: float, include_cli_logs: bool) -> Tuple[List[JsonMap], Optional[str]]:
    events: List[JsonMap] = []; errs: List[str] = []
    for rel in (".omo/logs/agy-omo-errors.jsonl.1", ".omo/logs/agy-omo-errors.jsonl"):
        st, raw = transport.remote_read_checked(machine, rel)
        if st == "ok" and raw:
            bad: List[str] = []; events.extend(_parse_jsonl_bytes(raw, machine, since_ts, bad)); (errs.append(f"plugin-log parse failed ({rel})") if bad else None)
        elif st == "error": errs.append(f"plugin-log read failed ({rel})")
    if include_cli_logs:
        cli_evs, cli_err = scanner.scan_remote_cli_logs(machine, since_ts); events.extend(cli_evs)
        if cli_err: errs.append(f"cli-log scan failed: {cli_err}")
    return events, ("; ".join(errs) if errs else None)


_ANON_HOST_RE: Final[re.Pattern[str]] = re.compile(r"^host-[0-9a-f]{8}$"); _SEMVER_RE: Final[re.Pattern[str]] = re.compile(r"^(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)(?:-(?:alpha|beta|rc)\.(?:0|[1-9][0-9]*))?$", re.ASCII)


def _is_anon_host(val: str) -> bool: return bool(_ANON_HOST_RE.fullmatch(val))


def _scrub_hosts_in_str(text: str, raw_hosts: List[str]) -> str:
    hp, hm = pel._red.build_host_matcher(raw_hosts); out = pel.redact_text(text)
    return hp.sub(lambda m: hm.get(m.group(0).lower(), m.group(0)), out) if hp is not None else out


def _scrub_extra(val: pel.JsonVal, hosts: List[str], anon: bool, depth: int = 0) -> pel.JsonVal:
    if isinstance(val, float) and not (val == val and abs(val) != float("inf")): return None
    if depth > 4: return "<redacted>" if isinstance(val, (dict, list, tuple, str)) else val
    if isinstance(val, dict): return {(_scrub_hosts_in_str(str(k), hosts) if anon else pel.redact_text(str(k))): _scrub_extra(v, hosts, anon, depth + 1) for k, v in val.items()}
    if isinstance(val, (list, tuple)): return [_scrub_extra(x, hosts, anon, depth + 1) for x in val[:32]]
    if isinstance(val, str): return _scrub_hosts_in_str(val, hosts) if anon else pel.redact_text(val)
    return val if (isinstance(val, (int, float, bool)) or val is None) else (_scrub_hosts_in_str(str(val), hosts) if anon else pel.redact_text(str(val)))


def _sanitize_tail_event(ev: JsonMap, anonymize: bool = True) -> JsonMap:
    raw_h, raw_m = str(ev.get("host") or "").strip(), str(ev.get("machine") or "").strip()
    hosts = [h for h in (raw_h, raw_m) if h and h not in ("local", "unknown") and not _is_anon_host(h.lower())]
    cln = (lambda t: _scrub_hosts_in_str(t, hosts)) if anonymize else pel.redact_text
    ts = max(0.0, pel.safe_ts(ev.get("ts")) or 0.0); iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)) if ts > 0.0 else ""
    raw_os, raw_lvl = str(ev.get("os") or "unknown").strip().lower(), str(ev.get("level") or "error").strip().lower()
    comp, evn, msg = cln(str(ev.get("component") or "unknown"))[:64], cln(str(ev.get("event") or "error"))[:64], cln(str(ev.get("message") or ""))[:500]
    rfp = str(ev.get("fingerprint") or "").strip().lower()
    out: JsonMap = {"ts": ts, "iso": iso, "host": ((raw_h.lower() if _is_anon_host(raw_h.lower()) else pel.anonymize_host(raw_h or "local")) if anonymize else (raw_h or "local")), "os": ("windows" if raw_os in ("nt", "win32") else (raw_os if raw_os in scanner._VALID_OSES else "unknown")), "component": comp, "level": (raw_lvl if raw_lvl in scanner._SEV_RANK else "error"), "event": evn, "fingerprint": (rfp if scanner._FP_HEX_RE.fullmatch(rfp) else pel.compute_fingerprint(comp, evn, msg)), "message": msg}
    if isinstance(ev.get("pluginVersion"), str) and _SEMVER_RE.fullmatch(ev["pluginVersion"].strip()): out["pluginVersion"] = ev["pluginVersion"].strip()
    if ev.get("traceback"): out["traceback"] = cln(str(ev["traceback"]))[:1200]
    if (el := pel.safe_ts(ev.get("elapsedMs"))) is not None: out["elapsedMs"] = round(max(0.0, el), 2)
    if isinstance(ev.get("extra"), dict): out["extra"] = pel._red.sanitize_val(_scrub_extra(ev["extra"], hosts, anonymize))
    return out


def sanitize_snapshot(snap: JsonMap, anonymize: bool = True) -> JsonMap:
    """Return a sanitized copy of a triage snapshot with explicit validated group & watermark schema."""
    raw_scanned = [m for m in snap["machinesScanned"] if isinstance(m, str) and m] if isinstance(snap.get("machinesScanned"), list) else []
    raw_errs = snap.get("collectionErrors") if isinstance(snap.get("collectionErrors"), dict) else {}
    raw_groups = snap.get("groups") if isinstance(snap.get("groups"), list) else []
    known_hosts = list({*raw_scanned, *(str(k) for k in raw_errs if str(k) != "fleet-discovery"), *(m for g in raw_groups if isinstance(g, dict) and isinstance(g.get("machines"), list) for m in g["machines"] if isinstance(m, str) and m)})
    if not anonymize: return dict(snap)
    clean_groups: List[JsonMap] = []
    for g in raw_groups:
        if not isinstance(g, dict): continue
        comp, evn = _scrub_hosts_in_str(str(g.get("component") or "unknown"), known_hosts)[:64], _scrub_hosts_in_str(str(g.get("event") or "error"), known_hosts)[:64]
        smsg, stb = _scrub_hosts_in_str(str(g.get("sampleMessage") or ""), known_hosts)[:400], _scrub_hosts_in_str(str(g.get("sampleTraceback") or ""), known_hosts)[:1200]
        rfp, rlvl = str(g.get("fingerprint") or "").strip().lower(), str(g.get("level") or "error").strip().lower()
        fp, lvl = (rfp if scanner._FP_HEX_RE.fullmatch(rfp) else pel.compute_fingerprint(comp, evn, smsg)), (rlvl if rlvl in scanner._SEV_RANK else "error")
        lts = max(0.0, pel.safe_ts(g.get("latestTs")) or 0.0); liso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(lts)) if lts > 0.0 else ""
        r_oses = g["oses"] if isinstance(g.get("oses"), list) else []; r_macs = g["machines"] if isinstance(g.get("machines"), list) else []; r_srcs = g["sources"] if isinstance(g.get("sources"), list) else []
        oses = list(dict.fromkeys(("windows" if o in ("nt", "win32") else (o if o in scanner._VALID_OSES else "unknown")) for o in (x.strip().lower() for x in r_oses if isinstance(x, str) and x)))
        srcs = list(dict.fromkeys(("cli-log" if s.startswith("cli-log") else "plugin-jsonl") for s in r_srcs if isinstance(s, str) and s))
        cnt_f = pel.safe_ts(g.get("count")); cnt = max(0, int(cnt_f)) if cnt_f is not None else 0
        clean_groups.append({"fingerprint": fp, "component": comp, "level": lvl, "event": evn, "count": cnt, "oses": oses, "machines": list(dict.fromkeys(m if _is_anon_host(m) else pel.anonymize_host(m) for m in r_macs if isinstance(m, str) and m)), "sources": srcs, "latestTs": lts, "latestIso": liso, "maxElapsedMs": max(0.0, pel.safe_ts(g.get("maxElapsedMs")) or 0.0), "sampleMessage": smsg, "sampleTraceback": stb})
    out: JsonMap = {**({"ok": bool(snap["ok"])} if "ok" in snap else {}), **{fk: max(0.0, fv) for fk in ("collectedAt", "localLatestTs", "hours") if fk in snap and (fv := pel.safe_ts(snap[fk])) is not None}, **{ik: max(0, int(iv)) for ik in ("totalEvents", "uniqueSignatures") if ik in snap and (iv := pel.safe_ts(snap[ik])) is not None}}
    if "localWatermarkCounts" in snap: out["localWatermarkCounts"] = scanner.clean_wm_counts(snap["localWatermarkCounts"])
    if isinstance(snap.get("localWatermarks"), dict): out["localWatermarks"] = {fam: {"latestTs": max(0.0, pel.safe_ts(ent.get("latestTs")) or 0.0), "counts": scanner.clean_wm_counts(ent.get("counts"))} for fam in ("plugin", "cli") if isinstance((ent := snap["localWatermarks"].get(fam)), dict)}
    out["anonymized"], out["machinesScanned"] = True, list(dict.fromkeys(m if _is_anon_host(m) else pel.anonymize_host(m) for m in raw_scanned))
    out["collectionErrors"] = {(str(k) if (str(k) == "fleet-discovery" or _is_anon_host(str(k))) else pel.anonymize_host(str(k))): _scrub_hosts_in_str(str(v), known_hosts) for k, v in raw_errs.items()}
    out["groups"] = clean_groups; return out


def collect_fleet(hours: float = 48.0, machine_filter: str = "", include_cli_logs: bool = True, anonymize: bool = True) -> JsonMap:
    """Collect structured plugin logs + CLI log errors across local and connected `hc` machines."""
    since_ts = max(0.0, time.time() - max(0.1, float(hours)) * 3600.0)
    events: List[JsonMap] = []
    scanned: List[str] = []
    errors: Dict[str, str] = {}
    if not machine_filter or machine_filter == "local":
        scanned.append("local")
        local_errs: List[str] = []
        try:
            local_evs = pel.read_local_events(since_ts=since_ts, limit=1000, errors_out=local_errs)
        except TypeError:
            local_evs = pel.read_local_events(since_ts=since_ts, limit=1000)
        for ev in local_evs:
            events.append({**ev, "machine": "local", "source": "plugin-jsonl"})
        if include_cli_logs:
            try:
                events.extend(scan_local_cli_logs(since_ts=since_ts, host_label="local", errors_out=local_errs))
            except TypeError:
                events.extend(scan_local_cli_logs(since_ts=since_ts, host_label="local"))
        if local_errs:
            errors["local"] = "; ".join(local_errs[:6])
    peers: List[str] = []
    if machine_filter != "local":
        try:
            raw_m = transport.list_machines()
            if isinstance(raw_m, list) and all(transport.is_valid_machine_entry(m) for m in raw_m):
                peers = [m["name"] for m in raw_m if m["state"] == "connected"]
            else: errors["fleet-discovery"] = "hc discovery unavailable (MalformedResponse)"
        except (OSError, ValueError, TypeError, subprocess.SubprocessError, transport.FleetDeployError) as exc:
            errors["fleet-discovery"] = f"hc discovery unavailable ({type(exc).__name__})"
        if machine_filter: peers = [p for p in peers if p == machine_filter]
    for peer in peers:
        scanned.append(peer)
        revs, rerr = _collect_remote_machine(peer, since_ts, include_cli_logs)
        events.extend(revs)
        if rerr:
            errors[peer] = rerr
    groups = aggregate_events(events, anonymize=anonymize)
    local_latest, local_wm, local_wms = scanner.local_watermark(events, include_cli_logs=include_cli_logs)
    raw_snap: JsonMap = {
        "ok": True, "collectedAt": round(time.time(), 6), "localLatestTs": local_latest, "localWatermarkCounts": local_wm, "localWatermarks": local_wms, "hours": hours, "anonymized": anonymize,
        "machinesScanned": scanned, "totalEvents": len(events), "uniqueSignatures": len(groups),
        "groups": groups, "collectionErrors": errors,
    }
    snap = sanitize_snapshot(raw_snap, anonymize=anonymize)
    idir = inbox_dir()
    if idir:
        inbox_snap = snap if anonymize else sanitize_snapshot({**raw_snap, "anonymized": True, "groups": aggregate_events(events, anonymize=True)}, anonymize=True)
        try:
            snap_txt = json.dumps(inbox_snap, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
            hook_state.atomic_write_text(os.path.join(idir, "latest.json"), snap_txt if snap_txt.isascii() else snap_txt.encode("utf-8", errors="replace").decode("utf-8"))
        except OSError: return snap
    return snap


def _format_human(snap: JsonMap) -> str:
    groups = snap.get("groups") if isinstance(snap.get("groups"), list) else []
    errs = snap.get("collectionErrors") if isinstance(snap.get("collectionErrors"), dict) else {}
    lines = [f"[agy-omo logs] scanned={len(snap.get('machinesScanned') or [])} machine(s) | events={snap.get('totalEvents', 0)} | unique={len(groups)}" + (f" | errors={len(errs)}" if errs else "")]
    for g in groups[:25]:
        if not isinstance(g, dict): continue
        el_v = pel.safe_ts(g.get("maxElapsedMs")) or 0.0; el = f" max={el_v:.0f}ms" if el_v > 0 else ""
        cnt_i = max(0, int(pel.safe_ts(g.get("count")) or 0)); o_l = g["oses"] if isinstance(g.get("oses"), list) else []; m_l = g["machines"] if isinstance(g.get("machines"), list) else []
        lines.append(f"  [{str(g.get('level') or 'error').upper():5s}] {cnt_i:4d}x | {g.get('component')} ({g.get('fingerprint')}) | os={','.join(str(x) for x in o_l)} | machines={','.join(str(x) for x in m_l)}{el}")
        lines.append(f"          {str(g.get('sampleMessage') or '')[:160]}")
    if not groups: lines.append("  (no plugin errors or slow alerts in window)")
    for host, msg in errs.items(): lines.append(f"  [WARN ] collection error ({host}): {msg}")
    return "\n".join(lines) + "\n"


def _read_inbox_snapshot() -> Tuple[Optional[JsonMap], str]:
    idir = inbox_dir(); path = os.path.join(idir, "latest.json") if idir else ""
    if not path: return None, ""
    try:
        with open(path, encoding="utf-8") as fh: loaded = json.load(fh)
        return (loaded, "") if isinstance(loaded, dict) else (None, "InvalidSnapshot")
    except FileNotFoundError: return None, ""
    except (OSError, ValueError, RecursionError) as exc:
        err_no = getattr(exc, "errno", None)
        return None, (f"{type(exc).__name__} (errno={err_no})" if err_no is not None else type(exc).__name__)


def _cmd_report(fp_filter: str, dry_run: bool) -> int:
    saved, read_err = _read_inbox_snapshot()
    if read_err: print(json.dumps({"ok": False, "error": f"unreadable inbox snapshot: {read_err}"})); return 1
    raw = saved if (saved is not None and saved.get("anonymized") is not False) else collect_fleet(hours=48.0, anonymize=True)
    snap = sanitize_snapshot(raw, anonymize=True)
    groups = [g for g in (snap.get("groups") or []) if isinstance(g, dict)]
    picked = next((g for g in groups if not fp_filter or str(g.get("fingerprint")) == fp_filter), None)
    if not picked: print(json.dumps({"ok": False, "error": "no matching error signature found"})); return 1
    import issue_report_fmt  # noqa: PLC0415
    comp_raw = str(picked.get("component") or "other").split(":", 1)[0].strip().lower()
    comp = "hooks" if comp_raw == "hook" else (comp_raw if comp_raw in issue_report_fmt.VALID_COMPONENTS else "other")
    title = pel.redact_text(f"[{','.join(picked.get('oses') or ['multi-os'])}] {picked.get('component')}: {str(picked.get('sampleMessage') or picked.get('event'))[:90]}")
    logs = pel.redact_text(f"fingerprint={picked.get('fingerprint')} count={picked.get('count')} oses={picked.get('oses')}\nmessage: {picked.get('sampleMessage')}\n{picked.get('sampleTraceback') or ''}".strip())
    cmd = [sys.executable, "-X", "utf8", "-I", os.path.join(SCRIPT_DIR, "issue_reporter.py"), "--title", title, "--component", comp, "--summary", f"Auto-collected {picked.get('count')} occurrence(s) across {picked.get('oses')}.", "--logs", logs] + (["--dry-run"] if dry_run else [])
    return subprocess.call(cmd)


def _cmd_clear(all_fleet: bool, anonymize: bool) -> int:
    cleared: List[str] = []; errors: Dict[str, str] = {}; lp = pel.error_log_path(); local_lbl = pel.anonymize_host("local") if anonymize else "local"
    for cand, fixed_rel in (((lp, ".omo/logs/agy-omo-errors.jsonl"), (lp + ".1", ".omo/logs/agy-omo-errors.jsonl.1")) if lp else ()):
        safe_cand = f"{local_lbl}:{fixed_rel}" if anonymize else pel.redact_text(cand)
        if os.path.isfile(cand):
            try: os.remove(cand); cleared.append(safe_cand)
            except OSError as exc: errors[safe_cand] = f"{type(exc).__name__} (errno={exc.errno})" if exc.errno is not None else type(exc).__name__
    if all_fleet:
        try:
            raw_m = transport.list_machines()
            if not (isinstance(raw_m, list) and all(transport.is_valid_machine_entry(m) for m in raw_m)):
                raw_m = []; errors["fleet-discovery"] = "hc discovery unavailable (MalformedResponse)"
        except (OSError, ValueError, TypeError, subprocess.SubprocessError, transport.FleetDeployError) as exc:
            raw_m = []; errors["fleet-discovery"] = f"hc discovery unavailable ({type(exc).__name__})"
        for m in raw_m:
            if not transport.is_valid_machine_entry(m) or m.get("state") != "connected": continue
            nm = str(m["name"]); lbl = pel.anonymize_host(nm) if anonymize else nm
            for rel in (".omo/logs/agy-omo-errors.jsonl", ".omo/logs/agy-omo-errors.jsonl.1"):
                try: transport.remote_write(nm, rel, b""); cleared.append(f"{lbl}:{rel}")
                except (OSError, subprocess.SubprocessError, transport.FleetDeployError) as exc: errors[f"{lbl}:{rel}"] = _scrub_hosts_in_str(str(exc), [nm]) if anonymize else pel.redact_text(str(exc))
    out = {"ok": len(errors) == 0, "cleared": cleared, "errors": errors}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["ok"] else 1


def main(argv: Optional[List[str]] = None) -> int:
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(prog="agy-omo logs", description="Collect and triage plugin debug/error logs across local & hc fleet.")
    p.add_argument("action", nargs="?", default="summary", choices=("collect", "summary", "tail", "report", "clear"))
    p.add_argument("--machine", default=""); p.add_argument("--hours", type=float, default=48.0)
    p.add_argument("--no-cli-logs", action="store_true"); p.add_argument("--anonymize", action="store_true")
    p.add_argument("--include-host", action="store_true"); p.add_argument("--json", action="store_true")
    p.add_argument("-n", "--limit", type=int, default=20); p.add_argument("--component", default="")
    p.add_argument("--fingerprint", default=""); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--all-fleet", action="store_true")
    args = p.parse_args(argv)
    anon = not args.include_host or args.anonymize
    if args.action == "collect":
        res = collect_fleet(hours=args.hours, machine_filter=args.machine, include_cli_logs=not args.no_cli_logs, anonymize=anon)
        print(json.dumps(res, indent=2, ensure_ascii=False, allow_nan=not anon)) if args.json else sys.stdout.write(_format_human(res))
        return 0
    if args.action == "summary":
        since_ts = max(0.0, time.time() - max(0.1, args.hours) * 3600.0)
        evs = [{**e, "machine": "local", "source": "plugin-jsonl"} for e in pel.read_local_events(since_ts=since_ts, limit=500)]
        if not args.no_cli_logs: evs.extend(scan_local_cli_logs(since_ts=since_ts, host_label="local"))
        saved, read_err = _read_inbox_snapshot()
        if saved is not None and isinstance(saved.get("groups"), list) and (not anon or saved.get("anonymized") is not False):
            san = sanitize_snapshot(scanner.merge_local_into_snapshot(saved, evs, anonymize=anon), anonymize=anon)
            print(json.dumps(san, indent=2, ensure_ascii=False, allow_nan=not anon)) if args.json else sys.stdout.write(_format_human(san))
            return 0
        if read_err: sys.stderr.write(f"[agy-omo logs] ignoring unreadable inbox snapshot: {read_err}\n")
        res = sanitize_snapshot({"ok": True, "machinesScanned": ["local"], "totalEvents": len(evs), "groups": aggregate_events(evs, anonymize=anon), "collectionErrors": {}}, anonymize=anon)
        print(json.dumps(res, indent=2, ensure_ascii=False, allow_nan=not anon)) if args.json else sys.stdout.write(_format_human(res))
        return 0
    if args.action == "tail":
        evs = [se for se in (_sanitize_tail_event(e, anonymize=anon) for e in pel.read_local_events(limit=max(1, args.limit) * 4)) if not args.component or args.component.lower() in str(se.get("component") or "").lower()][-max(1, args.limit):]
        print(json.dumps(evs, indent=2, ensure_ascii=False, allow_nan=False)) if args.json else sys.stdout.write("\n".join(f"{e.get('iso','')} [{e.get('level','')}] {e.get('component','')} ({e.get('fingerprint','')}): {e.get('message','')}" for e in evs) + "\n")
        return 0
    if args.action == "report":
        return _cmd_report(args.fingerprint, dry_run=args.dry_run)
    return _cmd_clear(all_fleet=args.all_fleet, anonymize=anon)


if __name__ == "__main__":
    sys.exit(main())
