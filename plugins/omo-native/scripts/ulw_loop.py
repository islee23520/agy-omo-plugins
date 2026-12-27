#!/usr/bin/env python3
"""OmO-compatible Goal Loop state machine CLI & facade for Antigravity (`omo-native`)."""
from __future__ import annotations

import argparse
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from ulw_loop_ops import (  # noqa: E402, F401
    cmd_add_goal,
    cmd_checkpoint,
    cmd_complete_next,
    cmd_create_goals,
    cmd_criteria,
    cmd_dori_receipt,
    cmd_ledger_tail,
    cmd_record_evidence,
    cmd_sessions,
    cmd_status,
    cmd_steer,
    cmd_stop,
)
from ulw_loop_store import (  # noqa: E402, F401
    UlwLoopError,
    envelope as _envelope,
    git_tree_sha,
    session_paths as _session_paths,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="OmO-compatible ulw-loop CLI for Antigravity.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_cg = sub.add_parser("create-goals")
    p_cg.add_argument("--session", required=True)
    p_cg.add_argument("--brief", required=True)
    p_cg.add_argument("--when-to-stop", default=None)
    p_cg.add_argument("--goals-json", default=None)
    p_cg.add_argument("--force", action="store_true")
    p_cg.add_argument("--cwd", default=None)

    p_ag = sub.add_parser("add-goal")
    for flag in ("--session", "--title", "--objective"):
        p_ag.add_argument(flag, required=True)
    p_ag.add_argument("--criteria-json", default=None)
    p_ag.add_argument("--cwd", default=None)

    for cname in ("status", "criteria"):
        sp = sub.add_parser(cname)
        sp.add_argument("--session", required=True)
        if cname == "criteria":
            sp.add_argument("--goal-id", required=True)
        sp.add_argument("--cwd", default=None)

    p_re = sub.add_parser("record-evidence")
    for flag in ("--session", "--goal-id", "--criterion-id", "--evidence"):
        p_re.add_argument(flag, required=True)
    p_re.add_argument("--status", required=True, choices=["pass", "fail", "blocked"])
    p_re.add_argument("--artifacts", action="append", default=None)
    p_re.add_argument("--notes", default=None)
    p_re.add_argument("--cwd", default=None)

    p_cp = sub.add_parser("checkpoint")
    for flag in ("--session", "--goal-id", "--evidence"):
        p_cp.add_argument(flag, required=True)
    p_cp.add_argument("--status", required=True, choices=["complete", "failed", "blocked"])
    p_cp.add_argument("--cwd", default=None)

    p_cn = sub.add_parser("complete-next")
    p_cn.add_argument("--session", required=True)
    p_cn.add_argument("--retry-failed", action="store_true")
    p_cn.add_argument("--cwd", default=None)

    p_sr = sub.add_parser("steer")
    for flag in ("--session", "--goal-id", "--evidence", "--rationale"):
        p_sr.add_argument(flag, required=True)
    p_sr.add_argument("--kind", required=True, choices=["revise_criterion", "add_criterion", "note"])
    for flag in ("--criterion-id", "--scenario", "--expected", "--cwd"):
        p_sr.add_argument(flag, default=None)

    p_sp = sub.add_parser("stop")
    p_sp.add_argument("--session", required=True)
    p_sp.add_argument("--status", default="paused", choices=["paused", "completed"])
    p_sp.add_argument("--reason", default=None)
    p_sp.add_argument("--cwd", default=None)

    sub.add_parser("sessions").add_argument("--cwd", default=None)
    p_lt = sub.add_parser("ledger-tail")
    p_lt.add_argument("--session", required=True)
    p_lt.add_argument("--limit", type=int, default=20)
    p_lt.add_argument("--cwd", default=None)
    p_dr = sub.add_parser("dori-receipt")
    p_dr.add_argument("--session", required=True)
    p_dr.add_argument("--cwd", default=None)
    return parser


def main() -> int:
    args = _build_parser().parse_args()
    handlers = {
        "create-goals": cmd_create_goals,
        "add-goal": cmd_add_goal,
        "status": cmd_status,
        "criteria": cmd_criteria,
        "record-evidence": cmd_record_evidence,
        "checkpoint": cmd_checkpoint,
        "complete-next": cmd_complete_next,
        "steer": cmd_steer,
        "stop": cmd_stop,
        "sessions": cmd_sessions,
        "ledger-tail": cmd_ledger_tail,
        "dori-receipt": cmd_dori_receipt,
    }
    try:
        out, code = handlers[args.command](args)
    except (UlwLoopError, OSError, json.JSONDecodeError, ValueError) as exc:
        out = _envelope(False, args.command, code="ULW_LOOP_EXCEPTION", message=str(exc))
        code = 1
    print(json.dumps(out, ensure_ascii=False))
    return code


if __name__ == "__main__":
    sys.exit(main())
