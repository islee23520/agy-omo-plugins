#!/usr/bin/env python3
"""Pi/OmO-parity multi-line status, DAG/workflow tree, MemFS/Kibitzer, and `.omo/` renderer."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import tempfile
import time
import unicodedata
from typing import Dict, List, Optional, Tuple, Union

import statusline_prefs
from statusline_prefs import CYAN, DIM, GREEN, MAGENTA, RED, RESET, YELLOW

SPINNERS: Tuple[str, ...] = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")
ADE: Dict[str, str] = {"running": "▶", "pending": "◌", "scheduled": "◔", "blocked": "⊟", "completed": "✓", "failed": "✗", "skipped": "⊘", "cancelled": "⊘", "paused": "⏸"}
NODE_PRIO: Dict[str, int] = {"running": 0, "pending": 1, "scheduled": 1, "blocked": 1, "paused": 1, "failed": 2, "completed": 3, "skipped": 4, "cancelled": 4}
CHK_ON_RE, CHK_OFF_RE = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+", re.MULTILINE), re.compile(r"^\s*[-*]\s+\[\s\]\s+", re.MULTILINE)
JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]


def _short(text: str, max_len: int) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= max_len else (clean[: max(1, max_len - 1)].rstrip("-_ ") or clean[: max_len - 1]) + "…"


def _read_text(path: str) -> str:
    try:
        return open(path, "r", encoding="utf-8", errors="ignore").read() if path else ""
    except OSError:
        return ""


def _read_json(path: str) -> Optional[JsonMap]:
    try:
        obj = json.loads(_read_text(path)) if path else None
        return obj if isinstance(obj, dict) else None
    except (ValueError, TypeError):
        return None


def _fmt_dur(sec: float, exact: bool = False) -> str:
    s = max(0, int(sec))
    return (f"{s}s" if s < 60 else f"{s // 60}m {s % 60}s") if exact else ((f"{s}s" if s < 60 else f"{s // 60}m") if s < 3600 else (f"{s // 3600}h" if s < 86400 else f"{s // 86400}d"))


def _iso_ts(raw: object) -> Optional[float]:  # noqa: OBJECT_OK
    try:
        dt = datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00")) if isinstance(raw, str) and raw.strip() else None
        return (dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt).timestamp() if dt else None
    except ValueError:
        return None


def _conv_id(data: JsonMap) -> str:
    return next((str(data[k]).strip() for k in ("conversation_id", "conversationId", "session_id", "sessionId") if isinstance(data.get(k), str) and str(data[k]).strip()), "")


def _find_roots(data: JsonMap) -> List[str]:
    ws = data.get("workspace") if isinstance(data.get("workspace"), dict) else {}
    seeds = [str(v).strip() for v in (data.get("cwd"), ws.get("current_dir"), ws.get("project_dir")) if isinstance(v, str) and v.strip()]
    roots, seen = [], set()
    _add = lambda p: (seen.add(os.path.realpath(p)), roots.append(os.path.abspath(p))) if (p and os.path.isdir(p) and os.path.realpath(p) not in seen) else None
    for s in seeds:
        cur = os.path.abspath(s)
        _add(cur)
        for _ in range(10):
            if os.path.isdir(os.path.join(cur, ".omo")) or os.path.exists(os.path.join(cur, ".git")):
                _add(cur)
            dg = os.path.join(cur, ".git")
            ln = _read_text(dg).splitlines()[0].strip() if os.path.isfile(dg) else ""
            if ln.startswith("gitdir:"):
                gd = os.path.abspath(os.path.join(cur, ln[7:].strip()))
                cm = os.path.abspath(os.path.join(gd, _read_text(os.path.join(gd, "commondir")).strip() or "."))
                if os.path.basename(cm) == ".git":
                    _add(os.path.dirname(cm))
            if os.path.dirname(cur) == cur:
                break
            cur = os.path.dirname(cur)
    return roots


def _memfs_ids(path_str: str) -> Tuple[str, str]:
    low = "".join(c for c in unicodedata.normalize("NFKD", os.path.basename(path_str) or "agent") if not unicodedata.combining(c)).lower()
    h8 = hashlib.sha256(path_str.encode("utf-8")).hexdigest()[:8]
    uni_slug = unicodedata.normalize("NFC", re.sub(r"[^\w]+", "-", low)).strip("-")[:40].rstrip("-") or "agent"
    asc_slug = re.sub(r"[^a-z0-9]+", "-", low).strip("-")[:40].rstrip("-") or "agent"
    return f"{uni_slug}-{h8}", f"{asc_slug}-{h8}"


def _memfs_chip(roots: List[str], conv_id: str, base: str, max_len: int = 16) -> Optional[str]:
    adir = os.path.join(os.environ.get("OMO_MEMORY_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".omo", "memory"), "agents")
    aid = next((sid for r in roots for cand in (r, os.path.realpath(r)) for sid in _memfs_ids(cand) if os.path.isdir(os.path.join(adir, sid, "repo", ".git"))), "") if roots and os.path.isdir(adir) else ""
    if not aid:
        return None
    gdir = os.path.join(adir, aid, "repo", ".git")
    hd = _read_text(os.path.join(gdir, "HEAD")).strip()
    rf = os.path.join(gdir, hd[5:].strip()) if hd.startswith("ref: ") else ""
    mt = os.path.getmtime(rf) if (rf and os.path.isfile(rf)) else os.path.getmtime(gdir)
    steps, kib_n = 0, 0
    if conv_id:
        rs = _read_json(os.path.join(base, hashlib.sha256(conv_id.encode("utf-8", errors="replace")).hexdigest()[:24], "resume_state.json")) or {}
        steps = int(rs.get("memStepsSinceReflection") or 0)
        sc = re.sub(r"[^A-Za-z0-9_.-]+", "_", conv_id)[:64].strip("_.-") or "session"
        if sc != conv_id:
            sc = f"{sc[:40]}-{hashlib.sha256(conv_id.encode('utf-8')).hexdigest()[:8]}"
        lg = _read_json(os.path.join(adir, aid, "runtime", "recall", "ledger", f"{sc}.json")) or {}
        kib_n = len(lg["surfaced"]) if isinstance(lg.get("surfaced"), dict) else 0
    extra = (f" (+{steps})" if steps >= 15 else "") + (f" kibitz:{kib_n}" if kib_n > 0 else "")
    return f"{MAGENTA}mem:{_short(aid.rsplit('-', 1)[0], max_len)}{RESET} {_fmt_dur(time.time() - mt)}{DIM}{extra}{RESET}"


def _active_loop(roots: List[str], conv_id: str) -> Optional[Tuple[str, int, int, str, int]]:
    scid = re.sub(r"[^A-Za-z0-9._-]+", "_", (conv_id or "").strip()).strip("._")[:120] if conv_id else ""
    if not scid:
        return None
    for r in roots:
        doc = _read_json(os.path.join(r, ".omo", "ulw-loop", scid, "goals.json"))
        goals = doc.get("goals") if doc else None
        if not isinstance(goals, list) or not goals:
            continue
        ds = str(doc.get("driverStatus") or "").strip().lower()
        comp = sum(1 for g in goals if isinstance(g, dict) and g.get("status") == "complete")
        if ds in ("completed", "paused", "stopped") or comp >= len(goals):
            continue
        act = next((g for g in goals if isinstance(g, dict) and g.get("status") != "complete"), goals[0])
        stale = sum(1 for c in (act.get("successCriteria") or []) if isinstance(c, dict) and c.get("stale"))
        return str(act.get("id") or "G001"), comp, len(goals), str(act.get("title") or ""), stale
    return None


def _sid_matches(raw: Union[None, str, list], conv_id: str) -> bool:
    targets = (conv_id, f"agy:{conv_id}", f"senpi:{conv_id}") if conv_id else ()
    return bool(targets) and any(isinstance(x, str) and x.strip() in targets for x in (raw if isinstance(raw, list) else [raw]))


def _active_plan(roots: List[str], conv_id: str, max_len: int = 20) -> Optional[str]:
    if not conv_id:
        return None
    for r in roots:
        b = _read_json(os.path.join(r, ".omo", "boulder.json")) or {}
        works = b.get("works") if isinstance(b.get("works"), dict) else {}
        aid = b.get("active_work_id") or b.get("activeWorkId")
        cands = (([works[aid]] if aid and isinstance(works.get(aid), dict) else []) + [v for k, v in works.items() if k != aid and isinstance(v, dict)]) if works else ([b] if b else [])
        for ent in cands:
            if str(ent.get("status") or "").lower() in ("completed", "done", "paused", "cancelled", "canceled") or not _sid_matches(ent.get("session_ids"), conv_id):
                continue
            ap = str(ent.get("active_plan") or ent.get("activePlan") or ent.get("plan_path") or "")
            txt = _read_text(ap if os.path.isabs(ap) else os.path.join(r, ap)) if ap else ""
            chk, unchk = len(CHK_ON_RE.findall(txt)), len(CHK_OFF_RE.findall(txt))
            if unchk > 0:
                return f"{CYAN}plan:{_short(str(ent.get('plan_name') or os.path.basename(ap)), max_len)}{RESET} {chk}/{chk + unchk}"
    return None


def _load_todos(base: str, conv_id: str, roots: List[str]) -> Optional[Tuple[int, int, str]]:
    if not conv_id:
        return None
    doc = _read_json(os.path.join(base, hashlib.sha256(conv_id.encode("utf-8", errors="replace")).hexdigest()[:24], "active_todos.json"))
    inc, tot = (int(doc.get("incomplete_count") or 0), int(doc.get("total") or 0)) if doc and (time.time() - float(doc.get("ts") or 0.0)) <= 21600 else (0, 0)
    if inc <= 0:
        return None
    try:
        items = json.loads(str(doc.get("incomplete_json") or "[]")) if doc else []
    except ValueError:
        items = []
    act = next((str(x.get("title") or "") for x in items if isinstance(x, dict) and x.get("status") == "in_progress"), str(items[0].get("title") or "") if items and isinstance(items[0], dict) else "")
    return max(0, tot - inc), max(tot, inc), act


def _dag_rows(roots: List[str], now: float, conv_id: str = "") -> Tuple[int, bool, bool, List[str]]:
    if not conv_id:
        return 0, False, False, []
    dags: List[Tuple[str, str, List[Tuple[str, JsonMap]], int, int, int]] = []
    empty_cnt = 0
    for r in roots:
        rdir = os.path.join(r, ".omo", "dags", "runs")
        for fn in (sorted(os.listdir(rdir)) if os.path.isdir(rdir) else []):
            fpath = os.path.join(rdir, fn)
            doc = _read_json(fpath) if fn.endswith(".json") else None
            nodes = doc.get("nodes") if doc else None
            dst = str(doc.get("status") or "").lower() if doc else ""
            if not doc or not isinstance(nodes, dict) or dst in ("completed", "cancelled", "canceled"):
                continue
            owner = str(doc.get("conv_id") or doc.get("conversation_id") or doc.get("session_id") or "").strip()
            doc_ts = _iso_ts(doc.get("updated_at")) or (os.path.getmtime(fpath) if os.path.isfile(fpath) else 0.0)
            if not owner or not _sid_matches(owner, conv_id) or (now - doc_ts) > 1800:
                continue
            vals = [(k, v) for k, v in nodes.items() if isinstance(v, dict)]
            if not vals:
                empty_cnt += int(dst == "running")
                continue
            run_c = sum(1 for _, v in vals if v.get("status") == "running")
            comp, fail = sum(1 for _, v in vals if v.get("status") == "completed"), sum(1 for _, v in vals if v.get("status") == "failed")
            if comp < len(vals) or fail > 0:
                dags.append((str(doc.get("name") or doc.get("key") or fn[:-5]), dst, vals, comp, run_c, fail))
    rows: List[str] = []
    any_run, any_fail = False, False
    for name, dst, vals, comp, run_c, fail_c in dags[:2]:
        any_run, any_fail = any_run or run_c > 0, any_fail or fail_c > 0
        waves = sorted({int(v["wave"]) for _, v in vals if isinstance(v.get("wave"), int)})
        w_idx = next((i + 1 for i, w in enumerate(waves) if any(v.get("wave") == w and v.get("status") not in ("completed", "failed", "skipped", "cancelled") for _, v in vals)), len(waves))
        w_txt = f" wave {w_idx}/{len(waves)}" if waves else ""
        icon = "·" if dst == "paused" else (ADE["running"] if run_c else (ADE["failed"] if fail_c else ADE["pending"]))
        st_lbl = f"{DIM}paused{RESET}" if dst == "paused" else (f"{RED}failed{RESET}" if fail_c and not run_c else (f"{YELLOW}running{RESET}" if run_c else f"{CYAN}pending{RESET}"))
        counts = f"{comp}/{len(vals)} done" + (f", {run_c} running" if run_c else "") + (f", {RED}{fail_c} failed{RESET}" if fail_c else "")
        rows.append(f"{RED if fail_c and not run_c else (YELLOW if run_c else CYAN)}{icon}{RESET} {_short(name, 26)} {st_lbl}{w_txt} {counts}")
        for nid, v in sorted(vals, key=lambda kv: (NODE_PRIO.get(str(kv[1].get("status") or "pending"), 1), kv[0]))[:4]:
            st = str(v.get("status") or "pending")
            rt, mdl = str(v.get("route") or ""), str(v.get("model") or "")
            att = f"x{v['attempt']}" if isinstance(v.get("attempt"), int) and v["attempt"] > 1 else ""
            ts0, ts1 = _iso_ts(v.get("started_at")), _iso_ts(v.get("completed_at"))
            tail = _fmt_dur((ts1 or now) - ts0, exact=True) if ts0 else ("waiting" if st in ("pending", "scheduled") else st)
            st_tag = st if (ts0 and st in ("running", "failed")) else ""
            meta = f" {DIM}·{RESET} ".join(p for p in (_short(rt, 16) if rt else "", _short(mdl, 18) if mdl else "", att, st_tag, tail) if p)
            col = RED if st == "failed" else (GREEN if st == "completed" else (YELLOW if st == "running" else DIM))
            rows.append(f"  {col}{ADE.get(st, '◌')}{RESET} {_short(nid, 16)}" + (f" {DIM}·{RESET} {meta}" if meta else ""))
        if len(vals) > 4:
            rows.append(f"  {DIM}+{len(vals) - 4} more{RESET}")
    if not rows and empty_cnt > 0:
        rows.append(f"{CYAN}◌ tracking {empty_cnt} dag {'run' if empty_cnt == 1 else 'runs'}{RESET}")
    return len(dags) + empty_cnt, any_run, any_fail, rows


def _fmt_hc_row(ln: JsonMap, spin: str, now: float) -> str:
    raw_st = str(ln.get("status") or "running").lower()
    st_lbl = "done" if raw_st == "completed" else raw_st
    col = GREEN if st_lbl == "done" else (RED if st_lbl in ("failed", "blocked") else (DIM if st_lbl == "idle" else YELLOW))
    icon = {"done": "✓", "failed": "✗", "blocked": "⊟", "idle": "·"}.get(st_lbl, spin)
    mdl, mach = str(ln.get("model") or ln.get("template") or "hc"), str(ln.get("machine") or "local")
    agent = f"{mdl}@{mach}" if mach and mach != "local" else mdl
    tsk, lid = _short(str(ln.get("task") or ""), 28), _short(str(ln.get("lane_id") or ""), 14)
    dur = _fmt_dur((float(ln.get("completed_at") or now) if st_lbl in ("done", "failed", "blocked") else now) - float(ln.get("started_at") or now), exact=True)
    head = f"{col}{icon}{RESET} {tsk}" if tsk else f"{col}{icon}{RESET} {CYAN}{_short(agent, 22)}{RESET}"
    rest = [p for p in ((f"{CYAN}{_short(agent, 22)}{RESET}" if tsk else ""), f"{col}{st_lbl}{RESET}", f"{DIM}{lid}{RESET}" if lid else "", f"{DIM}{dur}{RESET}") if p]
    return f"{head} {DIM}·{RESET} " + f" {DIM}·{RESET} ".join(rest)


def _fmt_sub_row(s: JsonMap, spin: str) -> str:
    st = str(s.get("status") or "running").lower()
    col, icon = (DIM, "‖") if st == "paused" else (YELLOW, spin)
    parts = [p for p in (_short(str(s.get("model") or ""), 18) if s.get("model") else "", _short(str(s.get("role") or st), 24), st if s.get("role") else "") if p]
    return f"{col}{icon}{RESET} {_short(str(s.get('name') or 'subagent'), 16)} {DIM}·{RESET} " + f" {DIM}·{RESET} ".join(parts)


def render_omo_lines(data: JsonMap, width: Union[int, float] = 120, active_kws: Optional[List[str]] = None, show_mem: bool = True) -> List[str]:
    """Render native `omo.dev`-style footer strip and indented workflow/DAG progress tree."""
    now, avail = time.time(), max(32, int(width) - 2)
    spin = SPINNERS[int(now * 4) % len(SPINNERS)]
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
    cid, roots = _conv_id(data), _find_roots(data)
    loop, plan, todos = _active_loop(roots, cid), _active_plan(roots, cid, max_len=min(20, max(10, avail // 5))), _load_todos(base, cid, roots)
    dag_cnt, dag_run, dag_fail, dag_rows = _dag_rows(roots, now, cid)
    hdoc, wdoc = _read_json(os.path.join(base, "_hc_lanes.json")), _read_json(os.path.join(base, "_active_workflows.json"))
    term_st = ("done", "completed", "failed", "blocked")
    hc_raw = [v for v in (hdoc.get("lanes") if hdoc and isinstance(hdoc.get("lanes"), dict) else {}).values() if isinstance(v, dict) and bool(cid) and bool(v.get("conv_id")) and _sid_matches(str(v.get("conv_id")), cid) and (now - float(v.get("ts") or 0)) < (120 if str(v.get("status") or "").lower() in term_st else 1800)]
    hc_lanes = sorted(hc_raw, key=lambda v: (1 if str(v.get("status") or "").lower() in term_st else 0, -float(v.get("ts") or 0)))
    wfs = [v for v in (wdoc.get("workflows") if wdoc and isinstance(wdoc.get("workflows"), dict) else {}).values() if isinstance(v, dict) and v.get("status") == "running" and (now - float(v.get("ts") or 0)) < 1800 and bool(cid) and bool(v.get("conv_id")) and _sid_matches(str(v.get("conv_id")), cid)]
    subs = [s for s in (data.get("subagents") or []) if isinstance(s, dict) and str(s.get("status") or "").lower() in ("running", "paused")] if isinstance(data.get("subagents"), list) else []
    task_n = int(data.get("task_count") or 0) if isinstance(data.get("task_count"), int) else 0
    mem = _memfs_chip(roots, cid, base, max_len=min(16, max(8, avail // 6))) if show_mem else None
    is_armed = bool((_read_json(os.path.join(base, hashlib.sha256(cid.encode("utf-8", errors="replace")).hexdigest()[:24], "ultrawork_armed.json")) or {}).get("armed")) if cid else False

    chips = statusline_prefs.format_mode_chips(active_kws or [], now, bool(loop), is_armed, dag_cnt > 0, bool(plan))
    goal_chip = (f"{CYAN}goal{RESET} {loop[0]} {GREEN}{loop[1]}/{loop[2]}{RESET}" + (f" {YELLOW}stale {loop[4]}{RESET}" if loop[4] > 0 else "")) if loop else None
    dag_chip = f"{RED if dag_fail and not dag_run else (YELLOW if dag_run else CYAN)}{'▶' if dag_run else ('✗' if dag_fail else '◌')} dag {dag_cnt}{RESET}" if dag_cnt else None
    hc_act = sum(1 for ln in hc_lanes if str(ln.get("status") or "").lower() not in term_st)
    hc_chip = f"hc {YELLOW}{hc_act}{RESET}" if hc_act > 0 else (f"hc {RED if any(str(ln.get('status') or '').lower() in ('failed', 'blocked') for ln in hc_lanes) else GREEN}{len(hc_lanes)}{RESET}" if hc_lanes else None)
    chips.extend(v for v in (goal_chip, dag_chip, f"{YELLOW}▶ wf {len(wfs)}{RESET}" if wfs else None, plan, f"todo {CYAN}{todos[0]}/{todos[1]}{RESET}" if todos else None, f"sub {YELLOW}{len(subs)}{RESET}" if subs else None, hc_chip, f"bg {CYAN}{task_n}{RESET}" if task_n > 0 else None, mem) if v)
    if not chips:
        return []

    rows = list(dag_rows)
    rows.extend(f"{YELLOW}{ADE['running']}{RESET} {_short(str(wf.get('name') or 'workflow'), 24)} {YELLOW}running{RESET}" + (f" {DIM}·{RESET} {_short(' → '.join(str(p) for p in (wf.get('phases') or [])[:4]), 30)}" if wf.get("phases") else "") + f" {DIM}·{RESET} {_fmt_dur(now - float(wf.get('started_at') or now), exact=True)}" for wf in wfs[:2])
    rows.extend(_fmt_sub_row(s, spin) for s in subs)
    rows.extend(_fmt_hc_row(ln, spin, now) for ln in hc_lanes)
    todo_lim = max(16, avail - 3)
    if todos and todos[2]:
        rows.append(f"{CYAN}▸{RESET} {_short(todos[2], todo_lim)}")
    elif loop and loop[3]:
        rows.append(f"{YELLOW}▸ goal {loop[0]}:{RESET} {_short(loop[3], max(12, todo_lim - 11))}")
    head_chips = statusline_prefs.pack_sections([(chips, statusline_prefs.PIPE_SEP)], avail)
    out = [*head_chips, *(statusline_prefs.vis_trunc(r, avail) for r in rows[:5]), *([statusline_prefs.vis_trunc(f"{DIM}+{len(rows) - 5} more{RESET}", avail)] if len(rows) > 5 else [])]
    return [statusline_prefs.strip_ansi(line) for line in out] if statusline_prefs.no_color() else out
