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
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import ulw_loop  # noqa: E402

UNCHECKED_RE = re.compile(r"^\s*[-*]\s*\[\s\]\s+", re.MULTILINE)
CHECKED_RE = re.compile(r"^\s*[-*]\s*\[[xX]\]\s+", re.MULTILINE)
BLOCKED_RE = re.compile(r"^\s*[-*]\s*\[~\]\s+", re.MULTILINE)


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
    return os.path.join(os.path.abspath(cwd or os.getcwd()), ".omo", "boulder.json")


def _exec_ledger_path(cwd):
    return os.path.join(os.path.abspath(cwd or os.getcwd()), ".omo", "ulw-execute", "ledger.jsonl")


def _plan_counts(cwd, active_plan):
    if not isinstance(active_plan, str) or not active_plan.strip():
        return {"exists": False}
    plan_path = active_plan if os.path.isabs(active_plan) else os.path.join(cwd, active_plan)
    if not os.path.isfile(plan_path):
        return {"exists": False, "path": plan_path}
    with open(plan_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
    return {
        "exists": True,
        "path": plan_path,
        "unchecked": len(UNCHECKED_RE.findall(content)),
        "checked": len(CHECKED_RE.findall(content)),
        "blocked": len(BLOCKED_RE.findall(content)),
    }


def cmd_boulder_status(args):
    cwd = os.path.abspath(args.cwd or os.getcwd())
    bp = _boulder_path(cwd)
    if not os.path.isfile(bp):
        return {"ok": True, "operation": "boulder-status", "result": {"exists": False, "path": bp, "works": []}}, 0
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
                    "plan_counts": _plan_counts(cwd, ap),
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
                "plan_counts": _plan_counts(cwd, ap),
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

    p_bs = sub.add_parser("boulder-status")
    p_bs.add_argument("--cwd", default=None)

    p_bb = sub.add_parser("boulder-bind")
    p_bb.add_argument("--work-id", required=True)
    p_bb.add_argument("--session", required=True)
    p_bb.add_argument("--cwd", default=None)

    p_bu = sub.add_parser("boulder-unbind")
    p_bu.add_argument("--work-id", required=True)
    p_bu.add_argument("--session", required=True)
    p_bu.add_argument("--cwd", default=None)

    p_et = sub.add_parser("execute-tail")
    p_et.add_argument("--limit", type=int, default=20)
    p_et.add_argument("--plan", default=None)
    p_et.add_argument("--cwd", default=None)

    p_ea = sub.add_parser("execute-append")
    p_ea.add_argument("--event", required=True)
    p_ea.add_argument("--plan", required=True)
    p_ea.add_argument("--task", required=True)
    p_ea.add_argument("--session", required=True)
    p_ea.add_argument("--commands-json", default=None)
    p_ea.add_argument("--artifact", default=None)
    p_ea.add_argument("--adversarial-json", default=None)
    p_ea.add_argument("--cleanup-json", default=None)
    p_ea.add_argument("--extra-json", default=None)
    p_ea.add_argument("--cwd", default=None)

    p_ls = sub.add_parser("loop-sessions")
    p_ls.add_argument("--cwd", default=None)

    p_lt = sub.add_parser("loop-tail")
    p_lt.add_argument("--session", required=True)
    p_lt.add_argument("--limit", type=int, default=20)
    p_lt.add_argument("--cwd", default=None)

    args = parser.parse_args()
    try:
        if args.command == "boulder-status":
            out, code = cmd_boulder_status(args)
        elif args.command == "boulder-bind":
            out, code = _mutate_boulder_bind(os.path.abspath(args.cwd or os.getcwd()), args.work_id, args.session, bind=True)
        elif args.command == "boulder-unbind":
            out, code = _mutate_boulder_bind(os.path.abspath(args.cwd or os.getcwd()), args.work_id, args.session, bind=False)
        elif args.command == "execute-tail":
            out, code = cmd_execute_tail(args)
        elif args.command == "execute-append":
            out, code = cmd_execute_append(args)
        elif args.command == "loop-sessions":
            out, code = ulw_loop.cmd_sessions(args)
        elif args.command == "loop-tail":
            out, code = ulw_loop.cmd_ledger_tail(args)
        else:
            raise ValueError(f"Unknown command: {args.command}")
    except Exception as exc:
        out = {"ok": False, "operation": args.command, "error": {"code": "OMO_LEDGER_EXCEPTION", "message": str(exc)}}
        code = 1
    print(json.dumps(out, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
