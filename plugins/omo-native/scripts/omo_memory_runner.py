#!/usr/bin/env python3
"""CLI wrapper for OmO memory persona preparation, structural audit, and status."""
from __future__ import annotations

import argparse
import json
import os
import sys

from typing import Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_memory_bridge  # noqa: E402


def _load_mem_modules() -> Tuple[Optional[object], Optional[object], str]:  # noqa: OBJECT_OK
    bdir = omo_memory_bridge._bundle_scripts_dir()
    if not os.path.isfile(os.path.join(bdir, "omo_memory_core.py")) or not os.path.isfile(os.path.join(bdir, "omo_memory_ops.py")):
        return None, None, bdir
    if bdir not in sys.path:
        sys.path.append(bdir)
    try:
        import omo_memory_core as core  # noqa: E402
        import omo_memory_ops as ops  # noqa: E402

        return core, ops, bdir
    except ImportError:
        return None, None, bdir


def main() -> int:
    parser = argparse.ArgumentParser(description="OmO native memory persona runner and audit CLI.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_prep = sub.add_parser("prepare")
    p_prep.add_argument("--persona", choices=("dream", "reflection", "facts", "kibitzer"), required=True)
    p_prep.add_argument("--cwd", default=None)
    p_prep.add_argument("--transcript", default=None)

    p_aud = sub.add_parser("audit")
    p_aud.add_argument("--cwd", default=None)

    p_stat = sub.add_parser("status")
    p_stat.add_argument("--cwd", default=None)

    args = parser.parse_args()
    core, ops, bdir = _load_mem_modules()
    if core is None or ops is None:
        err = {
            "ok": False,
            "error": "omo-bundle memory runtime unavailable (missing omo-bundle/scripts)",
            "reason": "missing_bundle_scripts",
            "bundleScriptsDir": bdir,
            "hint": "Install the standalone profile (`python3 install.py --profile standalone`) to enable omo-bundle memory.",
        }
        print(json.dumps(err, indent=2, ensure_ascii=False))
        return 1
    cwd = os.path.abspath(os.path.expanduser(args.cwd or os.getcwd()))
    identity = core.resolve_identity(cwd=cwd)

    handlers = {
        "prepare": lambda: ops.prepare_persona_run(identity, persona=args.persona, cwd=cwd, transcript_path=args.transcript),
        "audit": lambda: ops.audit_memfs(identity),
        "status": lambda: core.memory_status(identity, include_log=True),
    }
    out = handlers[args.cmd]()
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
