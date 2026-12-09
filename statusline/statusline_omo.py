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

ESC = "\u001b["
RESET, DIM, GREEN, YELLOW, RED, CYAN, MAGENTA = ESC + "0m", ESC + "2m", ESC + "32m", ESC + "33m", ESC + "31m", ESC + "36m", ESC + "35m"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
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
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _read_json(path: str) -> Optional[JsonMap]:
    raw = _read_text(path) if path else ""
    try:
        obj = json.loads(raw) if raw else None
        return obj if isinstance(obj, dict) else None
    except (ValueError, TypeError):
        return None


def _vis_trunc(text: str, width: int) -> str:
    limit = max(24, int(width))
    if len(ANSI_RE.sub("", text)) <= limit:
        return text
    out, vis, i, n = [], 0, 0, len(text)
    while i < n and vis < limit - 1:
        m = ANSI_RE.match(text, i) if text[i] == "\x1b" else None
        if m:
            out.append(m.group(0))
            i = m.end()
        else:
            out.append(text[i])
            vis += 1
            i += 1
    out.append("…" + (RESET if "\x1b[" in "".join(out) else ""))
    return "".join(out)


def _fmt_dur(sec: float, exact: bool = False) -> str:
    s = max(0, int(sec))
    if exact:
        return f"{s}s" if s < 60 else f"{s // 60}m {s % 60}s"
    return (f"{s}s" if s < 60 else f"{s // 60}m") if s < 3600 else (f"{s // 3600}h" if s < 86400 else f"{s // 86400}d")


def _iso_ts(raw: object) -> Optional[float]:  # noqa: OBJECT_OK
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        return (dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt).timestamp()
    except ValueError:
        return None


def _conv_id(data: JsonMap) -> str:
    return next((str(data[k]).strip() for k in ("conversation_id", "conversationId", "session_id", "sessionId") if isinstance(data.get(k), str) and str(data[k]).strip()), "")


def _find_roots(data: JsonMap) -> List[str]:
    ws = data.get("workspace") if isinstance(data.get("workspace"), dict) else {}
    seeds = [str(v).strip() for v in (data.get("cwd"), ws.get("current_dir"), ws.get("project_dir")) if isinstance(v, str) and v.strip()]
    roots, seen = [], set()

    def _add(p: Optional[str]) -> None:
        if p and os.path.isdir(p) and os.path.realpath(p) not in seen:
            seen.add(os.path.realpath(p))
            roots.append(os.path.abspath(p))

    for s in seeds:
        cur = os.path.abspath(s)
        _add(cur)
        for _ in range(10):
            if os.path.isdir(os.path.join(cur, ".omo")) or os.path.exists(os.path.join(cur, ".git")):
                _add(cur)
            dg = os.path.join(cur, ".git")
            ln = (_read_text(dg).splitlines()[0].strip() if os.path.isfile(dg) else "")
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
    return (
        f"{unicodedata.normalize('NFC', re.sub(r'[^\\w]+', '-', low)).strip('-')[:40].rstrip('-') or 'agent'}-{h8}",
        f"{re.sub(r'[^a-z0-9]+', '-', low).strip('-')[:40].rstrip('-') or 'agent'}-{h8}",
    )


def _memfs_chip(roots: List[str], conv_id: str, base: str) -> Optional[str]:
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
    return f"{MAGENTA}mem:{_short(aid.rsplit('-', 1)[0], 16)}{RESET} {_fmt_dur(time.time() - mt)}{DIM}{extra}{RESET}"


def _active_loop(roots: List[str], conv_id: str) -> Optional[Tuple[str, int, int, str, int]]:
    scid = re.sub(r"[^A-Za-z0-9._-]+", "_", (conv_id or "").strip()).strip("._")[:120] if conv_id else ""
    for r in roots:
        ldir = os.path.join(r, ".omo", "ulw-loop")
        for sname in ([scid] if scid else (sorted(os.listdir(ldir)) if os.path.isdir(ldir) else [])):
            doc = _read_json(os.path.join(ldir, sname, "goals.json"))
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


def _active_plan(roots: List[str], conv_id: str) -> Optional[str]:
    for r in roots:
        b = _read_json(os.path.join(r, ".omo", "boulder.json"))
        if b:
            works = b.get("works") if isinstance(b.get("works"), dict) else {}
            aid = b.get("active_work_id") or b.get("activeWorkId")
            ent = works.get(aid) if (works and aid and isinstance(works.get(aid), dict)) else (next(iter(works.values())) if works else b)
            sids = ent.get("session_ids") if isinstance(ent, dict) else None
            if isinstance(ent, dict) and str(ent.get("status") or "").lower() not in ("completed", "done", "paused", "cancelled", "canceled"):
                if not (conv_id and isinstance(sids, list) and sids and conv_id not in sids and f"agy:{conv_id}" not in sids):
                    ap = str(ent.get("active_plan") or ent.get("activePlan") or ent.get("plan_path") or "")
                    txt = _read_text(ap if os.path.isabs(ap) else os.path.join(r, ap))
                    chk, unchk = len(CHK_ON_RE.findall(txt)), len(CHK_OFF_RE.findall(txt))
                    if unchk > 0:
                        return f"{CYAN}plan:{_short(str(ent.get('plan_name') or os.path.basename(ap)), 20)}{RESET} {chk}/{chk + unchk}"
        pdir = os.path.join(r, ".omo", "plans")
        for fn in (sorted(n for n in os.listdir(pdir) if n.endswith(".md")) if os.path.isdir(pdir) else []):
            txt = _read_text(os.path.join(pdir, fn))
            chk, unchk = len(CHK_ON_RE.findall(txt)), len(CHK_OFF_RE.findall(txt))
            if unchk > 0:
                return f"{CYAN}plan:{_short(fn[:-3], 20)}{RESET} {chk}/{chk + unchk}"
    return None


def _load_todos(base: str, conv_id: str, roots: List[str]) -> Optional[Tuple[int, int, str]]:
    now = time.time()
    cands = [(_read_json(os.path.join(base, hashlib.sha256(conv_id.encode("utf-8", errors="replace")).hexdigest()[:24], "active_todos.json")), True)] if conv_id else []
    cands.extend((_read_json(os.path.join(base, "_cwd_todos", f"{hashlib.sha256(os.path.normcase(os.path.realpath(r)).encode('utf-8', errors='replace')).hexdigest()[:12]}.json")), False) for r in roots[:2])
    for doc, strict_own in cands:
        if not doc or (now - float(doc.get("ts") or 0.0)) > 21600:
            continue
        if not strict_own and conv_id and doc.get("convId") != conv_id:
            continue
        inc, tot = int(doc.get("incomplete_count") or 0), int(doc.get("total") or 0)
        if inc <= 0:
            if strict_own:
                return None
            continue
        try:
            items = json.loads(str(doc.get("incomplete_json") or "[]"))
        except ValueError:
            items = []
        act = next((str(x.get("title") or "") for x in items if isinstance(x, dict) and x.get("status") == "in_progress"), str(items[0].get("title") or "") if items and isinstance(items[0], dict) else "")
        return max(0, tot - inc), max(tot, inc), act
    return None


def _dag_rows(roots: List[str], now: float) -> Tuple[int, List[str]]:
    dags: List[Tuple[str, List[Tuple[str, JsonMap]]]] = []
    for r in roots:
        rdir = os.path.join(r, ".omo", "dags", "runs")
        for fn in (sorted(os.listdir(rdir)) if os.path.isdir(rdir) else []):
            doc = _read_json(os.path.join(rdir, fn)) if fn.endswith(".json") else None
            nodes = doc.get("nodes") if doc else None
            if not isinstance(nodes, dict) or not nodes:
                continue
            vals = [(k, v) for k, v in nodes.items() if isinstance(v, dict)]
            comp = sum(1 for _, v in vals if v.get("status") == "completed")
            fail = sum(1 for _, v in vals if v.get("status") == "failed")
            if comp < len(vals) or fail > 0:
                dags.append((str(doc.get("name") or doc.get("key") or fn[:-5]), vals))
    rows: List[str] = []
    for name, vals in dags[:2]:
        comp = sum(1 for _, v in vals if v.get("status") == "completed")
        run_c = sum(1 for _, v in vals if v.get("status") == "running")
        fail_c = sum(1 for _, v in vals if v.get("status") == "failed")
        waves = sorted({int(v["wave"]) for _, v in vals if isinstance(v.get("wave"), int)})
        w_idx = next((i + 1 for i, w in enumerate(waves) if any(v.get("wave") == w and v.get("status") not in ("completed", "failed", "skipped", "cancelled") for _, v in vals)), len(waves))
        w_txt = f" wave {w_idx}/{len(waves)} ·" if waves else ""
        st_lbl = f"{RED}failed{RESET}" if fail_c and not run_c else (f"{YELLOW}running{RESET}" if run_c else f"{CYAN}pending{RESET}")
        counts = f"{comp}/{len(vals)} done" + (f", {run_c} running" if run_c else "") + (f", {RED}{fail_c} failed{RESET}" if fail_c else "")
        rows.append(f"{YELLOW if run_c else CYAN}{ADE['running'] if run_c else ADE['pending']}{RESET} {_short(name, 26)} {st_lbl}{w_txt} {counts}")
        for nid, v in sorted(vals, key=lambda kv: (NODE_PRIO.get(str(kv[1].get("status") or "pending"), 1), kv[0]))[:4]:
            st = str(v.get("status") or "pending")
            rt = str(v.get("route") or "")
            ts0, ts1 = _iso_ts(v.get("started_at")), _iso_ts(v.get("completed_at"))
            tail = _fmt_dur((ts1 or now) - ts0, exact=True) if ts0 else ("waiting" if st in ("pending", "scheduled") else "")
            meta = f" {DIM}·{RESET} ".join(p for p in (_short(rt, 16) if rt else "", tail) if p)
            col = RED if st == "failed" else (GREEN if st == "completed" else (YELLOW if st == "running" else DIM))
            rows.append(f"  {col}{ADE.get(st, '◌')}{RESET} {_short(nid, 16)}" + (f" {DIM}·{RESET} {meta}" if meta else ""))
    return len(dags), rows


def render_omo_lines(data: JsonMap, width: Union[int, float] = 120, has_ulw_kw: bool = False, agent_usage: Optional[str] = None) -> List[str]:
    """Render native `omo.dev`-style footer strip and indented workflow/DAG progress tree."""
    now = time.time()
    spin = SPINNERS[int(now * 4) % len(SPINNERS)]
    working = str(data.get("agent_state") or "").lower() in ("working", "tool_use", "reviewing")
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
    cid, roots = _conv_id(data), _find_roots(data)
    loop, plan, todos = _active_loop(roots, cid), _active_plan(roots, cid), _load_todos(base, cid, roots)
    dag_cnt, dag_rows = _dag_rows(roots, now)
    hdoc, wdoc = _read_json(os.path.join(base, "_hc_lanes.json")), _read_json(os.path.join(base, "_active_workflows.json"))
    hc_lanes = [v for v in (hdoc.get("lanes") if hdoc and isinstance(hdoc.get("lanes"), dict) else {}).values() if isinstance(v, dict) and v.get("status") == "running" and (now - float(v.get("ts") or 0)) < 1800]
    wfs = [v for v in (wdoc.get("workflows") if wdoc and isinstance(wdoc.get("workflows"), dict) else {}).values() if isinstance(v, dict) and v.get("status") == "running" and (now - float(v.get("ts") or 0)) < 1800 and (not cid or v.get("conv_id") == cid)]
    subs = [s for s in (data.get("subagents") or []) if isinstance(s, dict) and str(s.get("status") or "").lower() == "running"] if isinstance(data.get("subagents"), list) else []
    task_n = int(data.get("task_count") or 0) if isinstance(data.get("task_count"), int) else 0
    mem = _memfs_chip(roots, cid, base)

    chips = []
    if loop:
        lp = f"{YELLOW}{spin + ' ' if working else ''}⚡{RESET}"
        lbl = f"{lp} {loop[0]}" if has_ulw_kw else f"{lp} ultraworking {DIM}·{RESET} {loop[0]}"
        chips.append(f"{lbl} {GREEN}{loop[1]}/{loop[2]}{RESET}" + (f" {YELLOW}stale {loop[4]}{RESET}" if loop[4] > 0 else ""))
    for val in (plan, f"todo {CYAN}{todos[0]}/{todos[1]}{RESET}" if todos else None, f"sub {YELLOW}{len(subs)}{RESET}" if subs else None, f"hc {YELLOW}{len(hc_lanes)}{RESET}" if hc_lanes else None, f"dag {CYAN}{dag_cnt}{RESET}" if dag_cnt else None, f"wf {YELLOW}{len(wfs)}{RESET}" if wfs else None, f"bg {CYAN}{task_n}{RESET}" if task_n > 0 else None, agent_usage, mem):
        if val:
            chips.append(val)
    if not chips:
        return []

    rows = list(dag_rows)
    rows.extend(f"{YELLOW}{ADE['running']}{RESET} {_short(str(wf.get('name') or 'workflow'), 24)} {YELLOW}running{RESET}" + (f" {DIM}·{RESET} {_short(' → '.join(str(p) for p in (wf.get('phases') or [])[:4]), 30)}" if wf.get("phases") else "") + f" {DIM}·{RESET} {_fmt_dur(now - float(wf.get('started_at') or now), exact=True)}" for wf in wfs[:2])
    rows.extend(f"{YELLOW}{spin}{RESET} {_short(str(s.get('name') or 'subagent'), 16)} {DIM}·{RESET} {_short(str(s.get('role') or 'running'), 24)}" for s in subs)
    rows.extend(f"{YELLOW}{spin}{RESET} {ln.get('template', 'hc')}@{ln.get('machine', 'local')} {DIM}·{RESET} {_short(str(ln.get('lane_id') or ''), 14)} {DIM}·{RESET} {_fmt_dur(now - float(ln.get('started_at') or now), exact=True)}" for ln in hc_lanes)
    if todos and todos[2]:
        rows.append(f"{CYAN}▸{RESET} {_short(todos[2], 76)}")
    elif loop and loop[3]:
        rows.append(f"{YELLOW}▸{RESET} {_short(loop[3], 76)}")
    out = [_vis_trunc(f" {DIM}│{RESET} ".join(chips), int(width)), *(_vis_trunc(r, int(width)) for r in rows[:5])]
    if len(rows) > 5:
        out.append(f"{DIM}+{len(rows) - 5} more{RESET}")
    return [ANSI_RE.sub("", line) for line in out] if (os.environ.get("NO_COLOR", "").strip() or os.environ.get("TERM", "") == "dumb") else out
