#!/usr/bin/env python3
"""OmO 5.1.101 memory repository remote, recompile, sleeptime, facts status, and `agy-omo memory` CLI."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import uuid
from typing import Dict, List, Optional, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
NATIVE_SCRIPTS_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(SCRIPT_DIR)), "omo-native", "scripts"))
if os.path.isdir(NATIVE_SCRIPTS_DIR) and NATIVE_SCRIPTS_DIR not in sys.path:
    sys.path.append(NATIVE_SCRIPTS_DIR)

import omo_memory_core as core  # noqa: E402
import omo_memory_doctor as doc  # noqa: E402
import omo_memory_memfs as memfs  # noqa: E402
import omo_memory_recall as recall  # noqa: E402


def memory_repository(identity: Dict[str, object], action: str, url: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Manage `origin` remote for `$MEMORY_DIR` (`status`, `set`, `unset`, `push`)."""
    repo = memfs.ensure_repo(identity)
    act = (action or "status").strip().lower()
    cur = core._git(repo, ["remote", "get-url", "origin"])
    has_origin = cur.returncode == 0
    cur_url = cur.stdout.decode("utf-8", errors="replace").strip() if has_origin else ""
    if act == "status":
        return {"ok": True, "configured": has_origin, "redacted_url": memfs.redact_url(cur_url) if has_origin else None}
    if act == "unset":
        if not has_origin:
            return {"ok": True, "configured": False, "detail": "origin remote already unset"}
        core._git(repo, ["remote", "remove", "origin"])
        return {"ok": True, "configured": False, "detail": "removed origin remote"}
    if act == "set":
        raw_url = str(url or "").strip()
        if not raw_url:
            raise core.MemoryError("Remote repository URL is required for set.")
        cmd = ["remote", "set-url", "origin", raw_url] if has_origin else ["remote", "add", "origin", raw_url]
        r_set = core._git(repo, cmd)
        if r_set.returncode != 0:
            raise core.MemoryError(f"Failed to set origin: {r_set.stderr.decode('utf-8', errors='replace').strip()}")
        r_push = core._git(repo, ["push", "-u", "origin", "HEAD"], timeout=30)
        return {
            "ok": True,
            "configured": True,
            "redacted_url": memfs.redact_url(raw_url),
            "pushed": r_push.returncode == 0,
            "detail": (r_push.stdout + r_push.stderr).decode("utf-8", errors="replace").strip(),
        }
    if act == "push":
        if not has_origin:
            raise core.MemoryError("No origin remote configured; run /memory-repository set <url> first.")
        r_push = core._git(repo, ["push", "-u", "origin", "HEAD"], timeout=30)
        if r_push.returncode != 0:
            raise core.MemoryError(f"git push failed: {r_push.stderr.decode('utf-8', errors='replace').strip()}")
        return {"ok": True, "pushed": True, "redacted_url": memfs.redact_url(cur_url)}
    raise core.MemoryError(f"Unknown memory-repository action: {action}")


def bust_projection_cache(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Write a fresh recompile nonce so `project_memfs` recompiles from HEAD on the next turn."""
    rt = str(identity["runtime"])
    os.makedirs(rt, mode=0o700, exist_ok=True)
    nonce = uuid.uuid4().hex[:12]
    path = os.path.join(rt, "recompile.json")
    payload = {"nonce": nonce, "updatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f)
    os.replace(tmp, path)
    return {"ok": True, "agent_id": identity["agent_id"], "nonce": nonce, "head": (core.head_sha(str(identity["repo"])) or "")[:8]}


def resolved_sleeptime_settings(identity: Dict[str, object], cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Return resolved `reflection`, `dream`, `nudge`, `facts`, `recall`, and `projection` settings."""
    cfg: Dict[str, object] = {}  # noqa: OBJECT_OK
    try:
        import omo_config  # noqa: PLC0415

        loaded, _ = omo_config.load_omo_config(cwd=cwd)
        if isinstance(loaded, dict):
            cfg = loaded
    except ImportError:
        cfg = {}
    mcfg = cfg.get("memory") if isinstance(cfg.get("memory"), dict) else {}
    agents_map = mcfg.get("agents") if isinstance(mcfg.get("agents"), dict) else {}
    acfg = agents_map.get(str(identity["agent_id"])) if isinstance(agents_map.get(str(identity["agent_id"])), dict) else {}
    merged = {k: (acfg[k] if k in acfg else mcfg.get(k)) for k in ("enabled", "reflection", "dream", "nudge", "facts", "recall", "projection")}
    ledgers = recall.load_runtime_ledgers(identity)
    return {"ok": True, "agent_id": identity["agent_id"], "settings": merged, "dream_state": ledgers.get("dream_state") or {}}


def facts_status(identity: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Return committed `notes/facts/*.md` inventory and runtime extraction timestamps."""
    repo = str(identity["repo"])
    sha = core.head_sha(repo) if identity.get("exists") else None
    fact_files = [p for p in (core._git_files_at_head(repo, sha) if sha else []) if p.startswith("notes/facts/")]
    ledgers = recall.load_runtime_ledgers(identity)
    return {"ok": True, "agent_id": identity["agent_id"], "fact_files": fact_files, "count": len(fact_files), "dream_state": ledgers.get("dream_state") or {}}


def _dispatch_cli(ns: argparse.Namespace, identity: Dict[str, object]) -> Tuple[int, Dict[str, object]]:  # noqa: OBJECT_OK
    cmd = ns.cmd
    if cmd == "status":
        return 0, core.memory_status(identity, include_log=True)
    if cmd == "doctor":
        res = doc.run_memory_doctor(identity, fix=ns.fix)
        return (0 if res.get("ok") else 1), res
    if cmd == "adopt":
        return 0, memfs.adopt_external_edits(identity)
    if cmd == "unlock":
        return 0, doc.unlock_lock(identity, lock_path=ns.target or "", force=ns.force)
    if cmd == "recompile":
        return 0, bust_projection_cache(identity)
    if cmd == "sleeptime":
        return 0, resolved_sleeptime_settings(identity, cwd=ns.cwd)
    if cmd == "facts":
        return 0, facts_status(identity)
    if cmd == "people":
        return 0, core.people_info(identity, ns.target)
    if cmd == "agreements":
        act = ns.sub or "list"
        return 0, core.mutate_memory(identity, "agreements", f"agreements {act}", agreements_action=act, text=" ".join(ns.extra), agreement_id=ns.extra[0] if ns.extra else None, applies="project" if ns.project else "global")
    if cmd == "repo":
        return 0, memory_repository(identity, ns.sub or "status", ns.target)
    if cmd == "memfs":
        sub = (ns.sub or "status").lower()
        dispatch = {
            "status": lambda: core.memory_status(identity, include_log=False),
            "init": lambda: core.init_repo(identity),
            "diff": lambda: memfs.memfs_diff(identity),
            "tokens": lambda: doc.system_tokens_summary(identity),
            "backup": lambda: memfs.memfs_backup(identity),
            "restore": lambda: memfs.memfs_restore(identity, ns.target or ""),
            "reset": lambda: memfs.memfs_reset(identity, force=ns.force),
            "repair": lambda: memfs.memfs_repair(identity),
            "sync": lambda: memfs.memfs_sync(identity),
        }
        fn = dispatch.get(sub)
        if fn is None:
            raise core.MemoryError(f"Unknown memfs subcommand: {sub}")
        res = fn()
        return (0 if res.get("ok", True) else 1), res
    raise core.MemoryError(f"Unknown memory command: {cmd}")


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for `agy-omo memory` administration."""
    p = argparse.ArgumentParser(prog="agy-omo memory", description="OmO memory admin CLI.")
    p.add_argument("cmd", choices=("status", "doctor", "adopt", "unlock", "memfs", "repo", "recompile", "sleeptime", "facts", "people", "agreements"))
    p.add_argument("sub", nargs="?", default=None)
    p.add_argument("target", nargs="?", default=None)
    p.add_argument("extra", nargs="*")
    p.add_argument("--cwd", default=os.getcwd())
    p.add_argument("--agent-id", default=None)
    p.add_argument("--fix", action="store_true")
    p.add_argument("--force", action="store_true")
    p.add_argument("--project", action="store_true")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if args.cmd in ("unlock", "people") and args.sub and not args.target:
        args.target, args.sub = args.sub, None
    try:
        ident = core.resolve_identity(cwd=args.cwd, agent_id=args.agent_id)
        rc, out = _dispatch_cli(args, ident)
    except core.MemoryError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return rc


if __name__ == "__main__":
    sys.exit(main())
