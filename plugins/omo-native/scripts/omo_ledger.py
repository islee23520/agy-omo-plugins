#!/usr/bin/env python3
"""Unified CLI for reading, binding, and appending `.omo/` ledgers.

Covers `.omo/boulder.json` (v1/v2), `.omo/ulw-execute/ledger.jsonl`, and
`.omo/ulw-loop/*` (delegated to `ulw_loop.py`).
"""
import argparse
import collections
import datetime
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_resume_render  # noqa: E402
import omo_workspace_scan  # noqa: E402
import ulw_loop  # noqa: E402


class LedgerError(Exception):
    """Raised when reading or updating an OmO ledger fails."""


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def _atomic_write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _boulder_path(cwd):
    return os.path.join(omo_workspace_scan.resolve_omo_root(cwd), ".omo", "boulder.json")


def _exec_ledger_path(cwd):
    return os.path.join(omo_workspace_scan.resolve_omo_root(cwd), ".omo", "ulw-execute", "ledger.jsonl")


def cmd_scan(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    return {"ok": True, "operation": "scan", "result": omo_workspace_scan.scan_omo_workspace(cwd)}, 0


def _plan_counts(cwd, active_plan, worktree_path=None):
    counts = omo_resume_render.plan_counts(cwd, active_plan, worktree_path)
    if counts is None:
        if isinstance(active_plan, str) and active_plan.strip():
            plan_path = active_plan if os.path.isabs(active_plan) else os.path.join(cwd, active_plan)
            return {"exists": False, "path": plan_path}
        return {"exists": False}
    return {"exists": True, **counts}


def cmd_boulder_status(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    bp = _boulder_path(cwd)
    if not os.path.isfile(bp):
        return {"ok": True, "operation": "boulder-status", "result": {"exists": False, "path": bp, "works": []}}, 0
    omo_root = os.path.dirname(os.path.dirname(bp))
    doc = _read_json(bp)
    works_list = []
    works = doc.get("works")
    if isinstance(works, dict) and works:
        active_id = doc.get("active_work_id") or doc.get("activeWorkId")
        for wid, entry in works.items():
            if not isinstance(entry, dict):
                continue
            ap = entry.get("active_plan") or entry.get("activePlan") or entry.get("plan_path")
            works_list.append(
                {
                    "work_id": entry.get("work_id") or wid,
                    "is_active_work": wid == active_id,
                    "status": entry.get("status"),
                    "plan_name": entry.get("plan_name"),
                    "active_plan": ap,
                    "session_ids": entry.get("session_ids") or [],
                    "worktree_path": entry.get("worktree_path"),
                    "plan_counts": _plan_counts(omo_root, ap, entry.get("worktree_path")),
                }
            )
    else:
        ap = doc.get("active_plan") or doc.get("activePlan") or doc.get("plan_path")
        works_list.append(
            {
                "work_id": doc.get("work_id") or "default",
                "is_active_work": True,
                "status": doc.get("status"),
                "plan_name": doc.get("plan_name"),
                "active_plan": ap,
                "session_ids": doc.get("session_ids") or [],
                "worktree_path": doc.get("worktree_path"),
                "plan_counts": _plan_counts(omo_root, ap, doc.get("worktree_path")),
            }
        )
    return {
        "ok": True,
        "operation": "boulder-status",
        "result": {
            "exists": True,
            "path": bp,
            "schema_version": doc.get("schema_version", 1),
            "active_work_id": doc.get("active_work_id"),
            "works": works_list,
        },
    }, 0


def _mutate_boulder_bind(cwd, work_id, session_id, bind=True):
    bp = _boulder_path(cwd)
    if not os.path.isfile(bp):
        return {"ok": False, "operation": "boulder-bind" if bind else "boulder-unbind", "error": {"code": "BOULDER_NOT_FOUND", "message": f"Not found: {bp}"}}, 1
    doc = _read_json(bp)
    works = doc.get("works")
    if isinstance(works, dict) and works:
        entry = works.get(work_id)
        if not isinstance(entry, dict):
            return {"ok": False, "operation": "boulder-bind" if bind else "boulder-unbind", "error": {"code": "WORK_NOT_FOUND", "message": f"Work '{work_id}' not found"}}, 1
        sids = entry.setdefault("session_ids", [])
        if not isinstance(sids, list):
            sids = []
            entry["session_ids"] = sids
        if bind:
            if session_id not in sids:
                sids.append(session_id)
        else:
            entry["session_ids"] = [s for s in sids if s != session_id]
        if doc.get("active_work_id") == work_id and isinstance(doc.get("session_ids"), list):
            if bind:
                if session_id not in doc["session_ids"]:
                    doc["session_ids"].append(session_id)
            else:
                doc["session_ids"] = [s for s in doc["session_ids"] if s != session_id]
        result_sids = entry["session_ids"]
    else:
        sids = doc.setdefault("session_ids", [])
        if bind:
            if session_id not in sids:
                sids.append(session_id)
        else:
            doc["session_ids"] = [s for s in sids if s != session_id]
        result_sids = doc["session_ids"]
    _atomic_write_json(bp, doc)
    return {
        "ok": True,
        "operation": "boulder-bind" if bind else "boulder-unbind",
        "result": {"work_id": work_id, "session_ids": result_sids},
    }, 0


def cmd_execute_tail(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    lp = _exec_ledger_path(cwd)
    if not os.path.isfile(lp):
        return {"ok": True, "operation": "execute-tail", "result": {"exists": False, "path": lp, "totalLines": 0, "matchedLines": 0, "entries": []}}, 0
    buf = collections.deque(maxlen=max(1, args.limit))
    total = 0
    matched = 0
    with open(lp, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            total += 1
            try:
                obj = json.loads(s)
            except json.JSONDecodeError:
                obj = {"raw": s}
            if args.plan:
                plan_val = str(obj.get("plan") or "")
                if args.plan not in plan_val:
                    continue
            matched += 1
            buf.append(obj)
    return {
        "ok": True,
        "operation": "execute-tail",
        "result": {"exists": True, "path": lp, "totalLines": total, "matchedLines": matched, "entries": list(buf)},
    }, 0


def cmd_execute_append(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    lp = _exec_ledger_path(cwd)
    if args.artifact:
        cand = args.artifact if os.path.isabs(args.artifact) else os.path.join(cwd, args.artifact)
        if not os.path.exists(cand):
            return {
                "ok": False,
                "operation": "execute-append",
                "error": {"code": "ARTIFACT_MISSING", "message": f"Artifact not found: {cand}"},
            }, 1
    rec = {
        "event": args.event,
        "timestamp": _utc_now(),
        "plan": args.plan,
        "task": args.task,
        "session_id": args.session,
        "commands": json.loads(args.commands_json) if args.commands_json else [],
        "artifact": args.artifact or "",
        "adversarial_classes": json.loads(args.adversarial_json) if args.adversarial_json else {},
        "cleanup": json.loads(args.cleanup_json) if args.cleanup_json else [],
    }
    if args.extra_json:
        extra = json.loads(args.extra_json)
        if isinstance(extra, dict):
            rec.update(extra)
    os.makedirs(os.path.dirname(lp), exist_ok=True)
    with open(lp, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    return {"ok": True, "operation": "execute-append", "result": {"path": lp, "entry": rec}}, 0


def main():
    parser = argparse.ArgumentParser(description="Unified .omo/ boulder & ledger CLI for Antigravity.")
    sub = parser.add_subparsers(dest="command", required=True)
    for cname, spec in (
        ("boulder-status", (("--cwd", False, None),)),
        ("boulder-bind", (("--work-id", True, None), ("--session", True, None), ("--cwd", False, None))),
        ("boulder-unbind", (("--work-id", True, None), ("--session", True, None), ("--cwd", False, None))),
        ("loop-sessions", (("--cwd", False, None),)),
        ("scan", (("--cwd", False, None),)),
    ):
        sp = sub.add_parser(cname)
        for flag, req, default in spec:
            sp.add_argument(flag, required=req, default=default)

    p_et = sub.add_parser("execute-tail")
    p_et.add_argument("--limit", type=int, default=20)
    p_et.add_argument("--plan", default=None)
    p_et.add_argument("--cwd", default=None)

    p_ea = sub.add_parser("execute-append")
    for flag in ("--event", "--plan", "--task", "--session"):
        p_ea.add_argument(flag, required=True)
    for flag in ("--commands-json", "--artifact", "--adversarial-json", "--cleanup-json", "--extra-json", "--cwd"):
        p_ea.add_argument(flag, default=None)

    p_lt = sub.add_parser("loop-tail")
    p_lt.add_argument("--session", required=True)
    p_lt.add_argument("--limit", type=int, default=20)
    p_lt.add_argument("--cwd", default=None)

    args = parser.parse_args()
    handlers = {
        "boulder-status": cmd_boulder_status,
        "boulder-bind": lambda a: _mutate_boulder_bind(os.path.abspath(a.cwd or os.getcwd()), a.work_id, a.session, bind=True),
        "boulder-unbind": lambda a: _mutate_boulder_bind(os.path.abspath(a.cwd or os.getcwd()), a.work_id, a.session, bind=False),
        "execute-tail": cmd_execute_tail,
        "execute-append": cmd_execute_append,
        "loop-sessions": ulw_loop.cmd_sessions,
        "loop-tail": ulw_loop.cmd_ledger_tail,
        "scan": cmd_scan,
    }
    handler = handlers.get(args.command)
    try:
        if handler is None:
            raise LedgerError(f"Unknown command: {args.command}")
        out, code = handler(args)
    except (LedgerError, OSError, json.JSONDecodeError, ValueError) as exc:
        out = {"ok": False, "operation": args.command, "error": {"code": "OMO_LEDGER_EXCEPTION", "message": str(exc)}}
        code = 1
    print(json.dumps(out, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
