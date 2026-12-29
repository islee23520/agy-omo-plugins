#!/usr/bin/env python3
"""OmO 5.1.101 memory repository remote, recompile, sleeptime, facts status, and `agy-omo memory` CLI."""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import uuid
from typing import Dict, List, Optional, Set, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_memory_core as core  # noqa: E402
import omo_memory_doctor as doc  # noqa: E402
import omo_memory_memfs as memfs  # noqa: E402
import omo_memory_recall as recall  # noqa: E402
import omo_paths  # noqa: E402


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
    rt = str(identity["runtime"])
    nonce = uuid.uuid4().hex[:12]
    path = os.path.join(rt, "recompile.json")
    core.atomic_write_json(path, {"nonce": nonce, "updatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat()})
    return {"ok": True, "agent_id": identity["agent_id"], "nonce": nonce, "head": (core.head_sha(str(identity["repo"])) or "")[:8]}


_JSONC_COMMENT_RE = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*[\s\S]*?(?:\*/|$)')
_JSONC_COMMA_RE = re.compile(r'"(?:\\.|[^"\\])*"|(,\s*(?=[}\]]))')


def _strip_jsonc(raw: str) -> str:
    no_comments = _JSONC_COMMENT_RE.sub(lambda m: m.group(0) if m.group(0).startswith('"') else "", raw)
    return _JSONC_COMMA_RE.sub(lambda m: "" if m.group(1) else m.group(0), no_comments)


def _deep_merge(base: Dict[str, object], over: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    merged: Dict[str, object] = dict(base)  # noqa: OBJECT_OK
    for k, v in over.items():
        prev = merged.get(k)
        merged[k] = _deep_merge(prev, v) if (isinstance(v, dict) and isinstance(prev, dict)) else v
    return merged


def _load_jsonc_file(target: str) -> Dict[str, object]:  # noqa: OBJECT_OK
    if not target or not os.path.isfile(target):
        return {}
    try:
        with open(target, "r", encoding="utf-8-sig") as fh:
            raw = fh.read()
        if not raw.strip():
            return {}
        parsed = json.loads(_strip_jsonc(raw))
        return parsed if isinstance(parsed, dict) else {}
    except (OSError, ValueError):
        return {}


def _find_project_cfg(cwd: Optional[str], names: Tuple[str, ...]) -> Optional[str]:
    if not cwd or not os.path.isdir(cwd):
        return None
    cur = os.path.abspath(cwd)
    home_real = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    omo_real = os.path.normcase(os.path.realpath(omo_paths.omo_home()))
    for _ in range(8):
        if os.path.normcase(os.path.realpath(cur)) == home_real:
            break
        dot_omo = os.path.join(cur, ".omo")
        if os.path.normcase(os.path.realpath(dot_omo)) != omo_real:
            for name in names:
                cand = os.path.join(dot_omo, name)
                if os.path.isfile(cand):
                    return cand
        parent = os.path.dirname(cur)
        if os.path.exists(os.path.join(cur, ".git")) or parent == cur:
            break
        cur = parent
    return None


def _resolve_global_cfg(primary: str, alt: str, env_key: Optional[str] = None) -> str:
    if env_key:
        env_p = os.environ.get(env_key, "").strip()
        if env_p:
            return os.path.expanduser(env_p)
    base = omo_paths.omo_home()
    p1 = os.path.join(base, primary)
    if os.path.isfile(p1):
        return p1
    p2 = os.path.join(base, alt)
    return p2 if os.path.isfile(p2) else p1


def _load_od3_config(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    env_explicit = os.environ.get("OMO_CONFIG_PATH", "").strip()
    if env_explicit:
        return _load_jsonc_file(os.path.expanduser(env_explicit))
    layers: List[Optional[str]] = [
        _resolve_global_cfg("omo.jsonc", "omo.json"),
        _resolve_global_cfg("agy-omo.jsonc", "agy-omo.json", env_key="AGY_OMO_CONFIG_PATH"),
        _find_project_cfg(cwd, ("omo.jsonc", "omo.json")),
        _find_project_cfg(cwd, ("agy-omo.jsonc", "agy-omo.json")),
    ]
    cfg: Dict[str, object] = {}  # noqa: OBJECT_OK
    seen: Set[str] = set()
    for target in layers:
        if not target:
            continue
        try:
            key = os.path.normcase(os.path.realpath(target))
        except (OSError, ValueError):
            key = target
        if key in seen:
            continue
        seen.add(key)
        part = _load_jsonc_file(target)
        if part:
            cfg = _deep_merge(cfg, part)
    return cfg


def resolved_sleeptime_settings(identity: Optional[Dict[str, object]] = None, cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Return resolved `reflection`, `dream`, `nudge`, `facts`, `recall`, and `projection` settings."""
    ident = identity if identity is not None else core.resolve_identity(cwd=cwd or os.getcwd())
    cfg = _load_od3_config(cwd=cwd)
    mcfg = cfg.get("memory") if isinstance(cfg.get("memory"), dict) else {}
    agents_map = mcfg.get("agents") if isinstance(mcfg.get("agents"), dict) else {}
    acfg = agents_map.get(str(ident["agent_id"])) if isinstance(agents_map.get(str(ident["agent_id"])), dict) else {}
    merged = {k: (acfg[k] if k in acfg else mcfg.get(k)) for k in ("enabled", "reflection", "dream", "nudge", "facts", "recall", "projection")}
    ledgers = recall.load_runtime_ledgers(ident)
    return {"ok": True, "agent_id": ident["agent_id"], "settings": merged, "dream_state": ledgers.get("dream_state") or {}}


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
