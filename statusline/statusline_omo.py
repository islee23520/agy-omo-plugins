#!/usr/bin/env python3
"""Pi/OmO-parity multi-line status, DAG/workflow tree, MemFS/Kibitzer, and `.omo/` renderer."""
from __future__ import annotations

import hashlib, json, os, re, time, unicodedata  # noqa: E401
from typing import Dict, List, Optional, Tuple, Union

import statusline_anim, statusline_dynamic, statusline_hc_format, statusline_prefs, statusline_quota_cache  # noqa: E401
from statusline_prefs import CYAN, DIM, GREEN, MAGENTA, RED, RESET, YELLOW

SPINNERS: Tuple[str, ...] = ("⠋", "⠸", "⠴", "⠇")
ADE: Dict[str, str] = {"running": "▶", "pending": "◌", "scheduled": "◔", "blocked": "⊟", "completed": "✓", "failed": "✗", "skipped": "⊘", "cancelled": "⊘", "paused": "⏸"}
NODE_PRIO: Dict[str, int] = {"running": 0, "pending": 1, "scheduled": 1, "blocked": 1, "paused": 1, "failed": 2, "completed": 3, "skipped": 4, "cancelled": 4}
CHK_ON_RE, CHK_OFF_RE = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+", re.MULTILINE), re.compile(r"^\s*[-*]\s+\[\s\]\s+", re.MULTILINE)
JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]
DagTuple = Tuple[str, str, List[Tuple[str, JsonMap]], int, int, int, str]


def _short(text: str, max_len: int) -> str:
    return statusline_hc_format.vis_short(text, max_len)


def _read_text(path: str) -> str:
    if not path:
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _read_json(path: str) -> Optional[JsonMap]:
    return statusline_quota_cache.read_json(path)


def _fmt_dur(sec: float, exact: bool = False) -> str:
    return statusline_hc_format._fmt_dur(sec, exact=exact)


def _iso_ts(raw: object) -> Optional[float]:  # noqa: OBJECT_OK
    if not (isinstance(raw, str) and raw.strip()): return None
    import statusline_graph  # noqa: PLC0415
    return statusline_graph._iso_ts(raw)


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
    adir = os.path.join(os.environ.get("OMO_MEMORY_HOME", "").strip() or os.path.join(os.path.expanduser(os.environ.get("OMO_HOME", "").strip()) or os.path.join(os.path.expanduser("~"), ".omo"), "memory"), "agents")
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


def _collect_dags(roots: List[str], now: float, conv_id: str) -> Tuple[int, List[DagTuple]]:
    if not conv_id:
        return 0, []
    dags: List[DagTuple] = []
    empty_cnt = 0
    for r in roots:
        rdir = os.path.join(r, ".omo", "dags", "runs")
        try:
            ents = sorted((e for e in os.scandir(rdir) if e.name.endswith(".json")), key=lambda e: e.name) if os.path.isdir(rdir) else []
        except OSError:
            continue
        for ent in ents:
            try:
                mt = ent.stat().st_mtime
            except OSError:
                continue
            if (now - mt) > 1800:
                continue
            doc = _read_json(ent.path)
            nodes, dst = (doc.get("nodes") if doc else None), (str(doc.get("status") or "").lower() if doc else "")
            if not doc or not isinstance(nodes, dict) or dst in ("completed", "cancelled", "canceled", "superseded"):
                continue
            owner, doc_ts = str(doc.get("conv_id") or doc.get("conversation_id") or doc.get("session_id") or "").strip(), (_iso_ts(doc.get("updated_at")) or mt)
            if not owner or not _sid_matches(owner, conv_id) or (now - doc_ts) > 1800:
                continue
            vals = [(k, v) for k, v in nodes.items() if isinstance(v, dict)]
            if not vals:
                empty_cnt += int(dst == "running")
                continue
            run_c = sum(1 for _, v in vals if v.get("status") == "running")
            comp, fail = sum(1 for _, v in vals if v.get("status") == "completed"), sum(1 for _, v in vals if v.get("status") == "failed")
            if comp < len(vals) or fail > 0:
                dkey = str(doc.get("key") or ent.name[:-5])
                dags.append((str(doc.get("name") or dkey), dst, vals, comp, run_c, fail, dkey))
    return empty_cnt, dags


def _fmt_hc_row(ln: JsonMap, spin: str, now: float, avail: int = 120) -> str:
    return statusline_hc_format.fmt_hc_row(ln, spin, now, avail)


def _fmt_sub_row(s: JsonMap, spin: str, avail: int = 120) -> str:
    return statusline_hc_format.fmt_sub_row(s, spin, avail)


def render_omo_with_phase(
    data: JsonMap, width: Union[int, float] = 120, active_kws: Optional[List[str]] = None, show_mem: bool = True,
    pipeline_style: str = "flow", show_topology: bool = True, anim_style: str = "smooth", smooth_phase: Optional[int] = None,
    show_subagents: bool = False, suppress_native_tasks: bool = False,
) -> Tuple[List[str], Optional[int], Optional[int]]:
    """Render OmO footer/pipeline lines and return `(lines, state_phase, spin_idx)` with a single write."""
    now, avail, base = time.time(), max(24, int(width) - 2), statusline_anim.surface_base()
    cid, roots = _conv_id(data), _find_roots(data)
    loop, plan, todos = _active_loop(roots, cid), _active_plan(roots, cid, max_len=min(20, max(10, avail // 5))), _load_todos(base, cid, roots)
    empty_cnt, dags = _collect_dags(roots, now, cid)
    dag_cnt = len(dags) + empty_cnt
    hdoc, wdoc = _read_json(os.path.join(base, "_hc_lanes.json")), _read_json(os.path.join(base, "_active_workflows.json"))
    term_st, inactive_st = ("done", "completed", "failed", "blocked"), ("done", "completed", "failed", "blocked", "idle")
    hc_file = [v for v in (hdoc.get("lanes") if hdoc and isinstance(hdoc.get("lanes"), dict) else {}).values() if isinstance(v, dict) and bool(cid) and bool(v.get("conv_id")) and _sid_matches(str(v.get("conv_id")), cid) and (now - float(v.get("ts") or 0)) < (120 if str(v.get("status") or "").lower() in term_st else 1800)]
    live_hc: List[JsonMap] = []
    if cid and os.environ.get("HC_TERMINAL_ID", "").strip():
        import statusline_hc_lanes  # noqa: PLC0415
        live_hc = statusline_hc_lanes.load_live_hc_lanes(base, now=now)
    hc_lanes = statusline_hc_format.merge_hc_lanes(hc_file, live_hc, now)
    wfs = [v for v in (wdoc.get("workflows") if wdoc and isinstance(wdoc.get("workflows"), dict) else {}).values() if isinstance(v, dict) and v.get("status") == "running" and (now - float(v.get("ts") or 0)) < 1800 and bool(cid) and bool(v.get("conv_id")) and _sid_matches(str(v.get("conv_id")), cid)]
    subs = [s for s in (data.get("subagents") or []) if isinstance(s, dict) and str(s.get("status") or "").lower() in ("running", "paused")] if (show_subagents and not suppress_native_tasks and isinstance(data.get("subagents"), list)) else []
    task_n = (int(data.get("task_count") or 0) if isinstance(data.get("task_count"), int) else 0) if not suppress_native_tasks else 0
    mem = _memfs_chip(roots, cid, base, max_len=min(16, max(8, avail // 6))) if show_mem else None
    ua = _read_json(os.path.join(base, hashlib.sha256(cid.encode("utf-8", errors="replace")).hexdigest()[:24], "ultrawork_armed.json")) if cid else None
    is_armed = bool(isinstance(ua, dict) and ua.get("armed") and ("convId" not in ua or (isinstance(ua.get("convId"), str) and ua["convId"] == cid)))

    ulw_act = bool(loop) or is_armed or any(k in ("ULW", "ULTRAWORK", "ULW-LOOP") for k in (active_kws or ()))
    any_dag_run = any(d[4] > 0 for d in dags)
    need_spin = any_dag_run or bool(wfs) or any(str(s.get("status") or "").lower() != "paused" for s in subs) or any(str(ln.get("status") or "").lower() not in inactive_st for ln in hc_lanes)
    state_active = statusline_dynamic.is_active_state(data)
    if smooth_phase is None:
        phase, spin_i, ulw_i = statusline_anim.advance_all(
            base, cid, now, need_phase=(state_active or need_spin or ulw_act), need_spin=(state_active or need_spin), need_ulw=ulw_act,
            anim_style=anim_style, spin_mod=len(SPINNERS), ulw_mod=len(statusline_prefs.ULW_FRAMES),
            spin_debounce=statusline_hc_format.SPIN_DEBOUNCE_SEC, ulw_debounce=statusline_hc_format.ULW_DEBOUNCE_SEC,
        )
    else:
        spin_i, ulw_i = statusline_hc_format.next_anim_frames(base, cid, now, need_spin=(state_active or need_spin), need_ulw=ulw_act, spin_mod=len(SPINNERS), ulw_mod=len(statusline_prefs.ULW_FRAMES))
        phase = smooth_phase
    state_phase, state_spin = (phase if state_active else None), (spin_i if state_active else None)
    spin = "▶" if anim_style == "off" else SPINNERS[spin_i]
    focus = statusline_dynamic.load_focus(cid, now)
    need_graph = bool(dags or empty_cnt or wfs or (pipeline_style == "graph" and show_topology and (subs or hc_lanes)))
    if need_graph:
        import statusline_graph  # noqa: PLC0415
        dag_run, dag_fail, dag_rows = statusline_graph.render_dag_rows(dags, empty_cnt, now, spin, phase, avail, style=pipeline_style, focus=focus, anim_style=anim_style)
    else:
        dag_run, dag_fail, dag_rows = False, False, []

    chips = statusline_prefs.format_mode_chips(active_kws or [], now, bool(loop), is_armed, dag_cnt > 0, bool(plan), ulw_frame=ulw_i, anim_style=anim_style, smooth_phase=phase)
    goal_chip = (f"{CYAN}goal{RESET} {loop[0]} {GREEN}{loop[1]}/{loop[2]}{RESET}" + (f" {YELLOW}stale {loop[4]}{RESET}" if loop[4] > 0 else "")) if loop else None
    dag_chip = f"{RED if dag_fail and not dag_run else (YELLOW if dag_run else CYAN)}{'▶' if dag_run else ('✗' if dag_fail else '◌')} dag {dag_cnt}{RESET}" if dag_cnt else None
    hc_act = sum(1 for ln in hc_lanes if str(ln.get("status") or "").lower() not in inactive_st)
    hc_chip = f"hc {YELLOW}{hc_act}{RESET}" if hc_act > 0 else (f"hc {RED if any(str(ln.get('status') or '').lower() in ('failed', 'blocked') for ln in hc_lanes) else GREEN}{len(hc_lanes)}{RESET}" if hc_lanes else None)
    f_lbl = (f"{focus.get('dag')}:{focus.get('node')}" if focus and focus.get("node") else (focus.get("dag") or focus.get("lane") or focus.get("wf") if focus else ""))
    focus_chip = f"{CYAN}★ {_short(str(f_lbl), 18)}{RESET}" if f_lbl else None
    chips.extend(v for v in (goal_chip, dag_chip, f"{YELLOW}▶ wf {len(wfs)}{RESET}" if wfs else None, plan, f"todo {CYAN}{todos[0]}/{todos[1]}{RESET}" if todos else None, f"sub {YELLOW}{len(subs)}{RESET}" if subs else None, hc_chip, f"bg {CYAN}{task_n}{RESET}" if task_n > 0 else None, focus_chip, mem) if v)
    if not chips:
        return [], state_phase, state_spin

    row_groups: List[List[str]] = list(dag_rows)
    if wfs:
        row_groups.extend(statusline_graph.render_workflow_row(wf, now, spin, phase, avail, style=pipeline_style, anim_style=anim_style) for wf in wfs[:2])
    if pipeline_style == "graph" and show_topology and (subs or hc_lanes):
        row_groups.extend(statusline_graph.render_topology_groups(subs, hc_lanes, spin, now, avail, phase=phase, anim_style=anim_style))
    else:
        row_groups.extend(statusline_hc_format.fmt_sub_row_lines(s, spin, avail) for s in subs)
        row_groups.extend(statusline_hc_format.fmt_hc_row_lines(ln, spin, now, avail) for ln in hc_lanes)
    if todos and todos[2]:
        row_groups.append(statusline_hc_format.wrap_text_row(f"{CYAN}▸{RESET} ", todos[2], avail, cont_indent="  ", max_lines=2))
    elif loop and loop[3]:
        row_groups.append(statusline_hc_format.wrap_text_row(f"{YELLOW}▸ goal {loop[0]}:{RESET} ", loop[3], avail, cont_indent="  ", max_lines=2))
    head_chips = statusline_prefs.pack_sections([(chips, statusline_prefs.PIPE_SEP)], avail)
    shown = [statusline_prefs.vis_trunc(ln, avail) for grp in row_groups[:5] for ln in grp]
    out = [*head_chips, *shown, *([statusline_prefs.vis_trunc(f"{DIM}+{len(row_groups) - 5} more{RESET}", avail)] if len(row_groups) > 5 else [])]
    return ([statusline_prefs.strip_ansi(line) for line in out] if statusline_prefs.no_color() else out), state_phase, state_spin


def render_omo_lines(
    data: JsonMap, width: Union[int, float] = 120, active_kws: Optional[List[str]] = None, show_mem: bool = True,
    pipeline_style: str = "flow", show_topology: bool = True, anim_style: str = "smooth", smooth_phase: Optional[int] = None,
    show_subagents: bool = False, suppress_native_tasks: bool = False,
) -> List[str]:
    """Render native `omo.dev`-style footer strip and indented workflow/DAG progress tree."""
    return render_omo_with_phase(data, width=width, active_kws=active_kws, show_mem=show_mem, pipeline_style=pipeline_style, show_topology=show_topology, anim_style=anim_style, smooth_phase=smooth_phase, show_subagents=show_subagents, suppress_native_tasks=suppress_native_tasks)[0]
