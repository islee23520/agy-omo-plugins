#!/usr/bin/env python3
"""Pi/OmO-parity multi-line status, progress, MemFS/Kibitzer, DAG, and `.omo/` renderer."""
from __future__ import annotations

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
ULW_DOTS: Tuple[str, ...] = ("⚡ ultraworking   ", "⚡ ultraworking.  ", "⚡ ultraworking.. ", "⚡ ultraworking...")
CHK_ON_RE = re.compile(r"^\s*[-*]\s+\[[xX]\]\s+", re.MULTILINE)
CHK_OFF_RE = re.compile(r"^\s*[-*]\s+\[\s\]\s+", re.MULTILINE)

Scalar = Union[None, bool, int, float, str]
JsonMap = Dict[str, Union[Scalar, list, dict]]


def _read_text(path: str) -> str:
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read()
    except OSError:
        return ""


def _read_json(path: str) -> Optional[JsonMap]:
    raw = _read_text(path)
    if not raw:
        return None
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else None
    except (ValueError, TypeError):
        return None


def _vis_trunc(text: str, width: int) -> str:
    limit = max(24, int(width))
    if len(ANSI_RE.sub("", text)) <= limit:
        return text
    out: List[str] = []
    vis, i, n = 0, 0, len(text)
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
    if s < 3600:
        return f"{s}s" if s < 60 else f"{s // 60}m"
    return f"{s // 3600}h" if s < 86400 else f"{s // 86400}d"


def _conv_id(data: JsonMap) -> str:
    for k in ("conversation_id", "conversationId", "session_id", "sessionId"):
        v = data.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _worktree_main(dot_git: str) -> Optional[str]:
    if not os.path.isfile(dot_git):
        return None
    ln = _read_text(dot_git).splitlines()[0].strip() if _read_text(dot_git) else ""
    if not ln.startswith("gitdir:"):
        return None
    gd = os.path.abspath(os.path.join(os.path.dirname(dot_git), ln[7:].strip()))
    cd = _read_text(os.path.join(gd, "commondir")).strip()
    cm = os.path.abspath(os.path.join(gd, cd)) if cd else ""
    return os.path.dirname(cm) if os.path.basename(cm) == ".git" else None


def _find_roots(data: JsonMap) -> List[str]:
    ws = data.get("workspace") if isinstance(data.get("workspace"), dict) else {}
    seeds = [str(v).strip() for v in (data.get("cwd"), ws.get("current_dir"), ws.get("project_dir")) if isinstance(v, str) and v.strip()]
    roots: List[str] = []
    seen: set = set()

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
            _add(_worktree_main(os.path.join(cur, ".git")))
            par = os.path.dirname(cur)
            if par == cur:
                break
            cur = par
    return roots


def _memfs_ids(path_str: str) -> Tuple[str, str]:
    low = "".join(c for c in unicodedata.normalize("NFKD", os.path.basename(path_str) or "agent") if not unicodedata.combining(c)).lower()
    h8 = hashlib.sha256(path_str.encode("utf-8")).hexdigest()[:8]
    uni = unicodedata.normalize("NFC", re.sub(r"[^\w]+", "-", low)).strip("-")[:40].rstrip("-") or "agent"
    asc = re.sub(r"[^a-z0-9]+", "-", low).strip("-")[:40].rstrip("-") or "agent"
    return f"{uni}-{h8}", f"{asc}-{h8}"


def _memfs_chip(roots: List[str], conv_id: str, base: str) -> Optional[str]:
    mhome = os.environ.get("OMO_MEMORY_HOME", "").strip() or os.path.join(os.path.expanduser("~"), ".omo", "memory")
    adir = os.path.join(mhome, "agents")
    if not roots or not os.path.isdir(adir):
        return None
    aid = next((sid for r in roots for cand in (r, os.path.realpath(r)) for sid in _memfs_ids(cand) if os.path.isdir(os.path.join(adir, sid, "repo", ".git"))), "")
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
    extra = (f" (+{steps})" if steps > 0 else "") + (f" kibitz:{kib_n}" if kib_n > 0 else "")
    return f"{MAGENTA}mem:{aid.rsplit('-', 1)[0][:14]}{RESET} {_fmt_dur(time.time() - mt)}{DIM}{extra}{RESET}"


def _active_loop(roots: List[str], conv_id: str) -> Optional[Tuple[str, int, int, str, int]]:
    scid = re.sub(r"[^A-Za-z0-9._-]+", "_", (conv_id or "").strip()).strip("._")[:120] if conv_id else ""
    best: Optional[Tuple[int, str, int, int, str, int]] = None
    for r in roots:
        ldir = os.path.join(r, ".omo", "ulw-loop")
        for sname in (sorted(os.listdir(ldir)) if os.path.isdir(ldir) else []):
            doc = _read_json(os.path.join(ldir, sname, "goals.json"))
            goals = doc.get("goals") if doc else None
            if not isinstance(goals, list) or not goals:
                continue
            ds = str(doc.get("driverStatus") or "").strip().lower()
            comp = sum(1 for g in goals if isinstance(g, dict) and g.get("status") == "complete")
            if ds in ("completed", "paused", "stopped") or comp >= len(goals):
                continue
            act = next((g for g in goals if isinstance(g, dict) and g.get("status") != "complete"), goals[0])
            prio = 2 if (scid and sname == scid) else 1
            cand = (prio, str(act.get("id") or "G001"), comp, len(goals), str(act.get("title") or ""), sum(1 for c in (act.get("successCriteria") or []) if isinstance(c, dict) and c.get("stale")))
            if best is None or cand[0] > best[0]:
                best = cand
    return best[1:] if best else None


def _active_boulder_or_plan(roots: List[str]) -> Optional[str]:
    for r in roots:
        b = _read_json(os.path.join(r, ".omo", "boulder.json"))
        if b:
            works = b.get("works") if isinstance(b.get("works"), dict) else {}
            aid = b.get("active_work_id") or b.get("activeWorkId")
            ent = works.get(aid) if (works and aid and isinstance(works.get(aid), dict)) else (next(iter(works.values())) if works else b)
            if isinstance(ent, dict) and str(ent.get("status") or "").lower() not in ("completed", "done", "paused", "cancelled", "canceled"):
                ap = str(ent.get("active_plan") or ent.get("activePlan") or ent.get("plan_path") or "")
                pp = ap if os.path.isabs(ap) else os.path.join(r, ap)
                txt = _read_text(pp)
                chk, unchk = len(CHK_ON_RE.findall(txt)), len(CHK_OFF_RE.findall(txt))
                if unchk > 0:
                    return f"🪨 {CYAN}{str(ent.get('plan_name') or os.path.basename(pp))[:18]}{RESET} {chk}/{chk + unchk}"
        pdir = os.path.join(r, ".omo", "plans")
        for fn in (sorted(n for n in os.listdir(pdir) if n.endswith(".md")) if os.path.isdir(pdir) else []):
            txt = _read_text(os.path.join(pdir, fn))
            chk, unchk = len(CHK_ON_RE.findall(txt)), len(CHK_OFF_RE.findall(txt))
            if unchk > 0:
                return f"📋 {CYAN}{fn[:-3][:18]}{RESET} {chk}/{chk + unchk}"
    return None


def _load_todos(base: str, conv_id: str, roots: List[str]) -> Optional[Tuple[int, int, str]]:
    cands = [os.path.join(base, hashlib.sha256(conv_id.encode("utf-8", errors="replace")).hexdigest()[:24], "active_todos.json")] if conv_id else []
    cands.extend(os.path.join(base, "_cwd_todos", f"{hashlib.sha256(os.path.normcase(os.path.realpath(r)).encode('utf-8', errors='replace')).hexdigest()[:12]}.json") for r in roots[:2])
    for p in cands:
        doc = _read_json(p)
        if not doc or (time.time() - float(doc.get("ts") or 0.0)) > 21600 or int(doc.get("incomplete_count") or 0) <= 0:
            continue
        inc_cnt, tot = int(doc.get("incomplete_count") or 0), int(doc.get("total") or 0)
        try:
            items = json.loads(str(doc.get("incomplete_json") or "[]"))
        except ValueError:
            items = []
        act = next((str(x.get("title") or "") for x in items if isinstance(x, dict) and x.get("status") == "in_progress"), str(items[0].get("title") or "") if items and isinstance(items[0], dict) else "")
        return max(0, tot - inc_cnt), max(tot, inc_cnt), act
    return None


def _load_dags(roots: List[str]) -> List[Tuple[str, int, int, str, int]]:
    out: List[Tuple[str, int, int, str, int]] = []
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
            if comp >= len(vals) and fail == 0:
                continue
            run_n = next((k for k, v in vals if v.get("status") == "running"), next((k for k, v in vals if v.get("status") != "completed"), ""))
            out.append((str(doc.get("key") or fn[:-5]), comp, len(vals), run_n, fail))
    return out


def render_omo_lines(data: JsonMap, width: Union[int, float] = 120) -> List[str]:
    """Render `pi`-style OmO progress/status lines below the primary `agy` statusline."""
    now = time.time()
    spin = SPINNERS[int(now * 4) % len(SPINNERS)]
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
    cid, roots = _conv_id(data), _find_roots(data)
    loop, boulder, todos, dags = _active_loop(roots, cid), _active_boulder_or_plan(roots), _load_todos(base, cid, roots), _load_dags(roots)
    hdoc = _read_json(os.path.join(base, "_hc_lanes.json"))
    hc_lanes = [v for v in (hdoc.get("lanes") if hdoc and isinstance(hdoc.get("lanes"), dict) else {}).values() if isinstance(v, dict) and v.get("status") == "running" and (now - float(v.get("ts") or 0)) < 1800]
    subs = [s for s in (data.get("subagents") or []) if isinstance(s, dict)] if isinstance(data.get("subagents"), list) else []
    task_n = int(data.get("task_count") or 0) if isinstance(data.get("task_count"), int) else 0
    mem = _memfs_chip(roots, cid, base)

    chips: List[str] = []
    if loop:
        chips.append(f"{YELLOW}{ULW_DOTS[int(now * 2) % len(ULW_DOTS)]}{RESET} {loop[0]} {GREEN}{loop[1]}/{loop[2]}{RESET}" + (f" {YELLOW}stale:{loop[4]}{RESET}" if loop[4] > 0 else ""))
    if boulder:
        chips.append(boulder)
    if todos:
        chips.append(f"☑ {CYAN}{todos[0]}/{todos[1]}{RESET}")
    if subs:
        run_s = sum(1 for s in subs if s.get("status") == "running")
        chips.append(f"sub:{YELLOW if run_s else GREEN}{run_s}/{len(subs)}{RESET}")
    if hc_lanes:
        chips.append(f"hc:{YELLOW}{len(hc_lanes)}{RESET}")
    if dags:
        chips.append(f"dag:{CYAN}{len(dags)}{RESET}")
    if task_n > 0:
        chips.append(f"bg:{CYAN}{task_n}{RESET}")
    if mem:
        chips.append(mem)
    if not chips:
        return []

    rows: List[str] = []
    for s in subs:
        st = str(s.get("status") or "running")
        rows.append(f"{YELLOW + spin if st == 'running' else GREEN + '✓'}{RESET} {str(s.get('name') or 'subagent')[:16]} {DIM}·{RESET} {str(s.get('role') or st)[:24]} {DIM}·{RESET} {st}")
    for ln in hc_lanes:
        rows.append(f"{YELLOW}{spin}{RESET} hc:{str(ln.get('lane_id') or '')[:14]} {DIM}·{RESET} {ln.get('template', 'hc')}@{ln.get('machine', 'local')} {DIM}·{RESET} {_fmt_dur(now - float(ln.get('started_at') or now), exact=True)}")
    for key, comp, tot, run_n, fail in dags:
        rows.append(f"{CYAN}◌{RESET} dag:{key[:16]} {comp}/{tot}" + (f" {RED}fail:{fail}{RESET}" if fail else "") + (f" {DIM}·{RESET} {run_n[:20]}" if run_n else ""))
    if todos and todos[2]:
        rows.append(f"{CYAN}▸{RESET} {todos[2][:80]}")
    elif loop and loop[3]:
        rows.append(f"{YELLOW}▸{RESET} {loop[3][:80]}")
    out = [_vis_trunc(f" {DIM}│{RESET} ".join(chips), int(width)), *(_vis_trunc(r, int(width)) for r in rows[:5])]
    if len(rows) > 5:
        out.append(f"{DIM}+{len(rows) - 5} more{RESET}")
    return [ANSI_RE.sub("", line) for line in out] if (os.environ.get("NO_COLOR", "").strip() or os.environ.get("TERM", "") == "dumb") else out
