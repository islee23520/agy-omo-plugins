#!/usr/bin/env python3
"""Cross-platform stdio MCP server exposing OmO's native git-backed memory to Antigravity (`agy`)."""
import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_memory_admin as admin  # noqa: E402
import omo_memory_core as core  # noqa: E402
import omo_memory_doctor as mem_doc  # noqa: E402
import omo_memory_memfs as memfs  # noqa: E402
import omo_memory_ops as ops  # noqa: E402
import omo_memory_recall as recall  # noqa: E402
from omo_memory_mcp_schema import MEMORY_TOOLS as TOOLS  # noqa: E402


class UnknownMemoryToolError(Exception):
    """Raised when an unknown `omo-memory` MCP tool is requested."""


def _first(args, *keys):
    for k in keys:
        val = args.get(k)
        if val is not None and (not isinstance(val, str) or val.strip()):
            return val
    return None


def _resolve(args):
    return core.resolve_identity(cwd=args.get("cwd") or os.getcwd(), agent_id=args.get("agent_id"))


def handle_call(name, args):
    identity = _resolve(args)
    if name == "omo_memory":
        cmd = str(_first(args, "command", "action", "cmd") or "").strip().lower()
        if cmd in ("log", "status"):
            return core.memory_status(identity, include_log=True)
        fp = _first(args, "file_path", "path", "file", "key")
        if cmd == "read":
            return core.read_note(identity, fp, args.get("start_line"), args.get("end_line"))
        reason = str(args.get("reason") or ("omo memory %s" % cmd))
        return core.mutate_memory(
            identity,
            cmd,
            reason,
            file_path=fp,
            old_path=args.get("old_path"),
            new_path=args.get("new_path"),
            old_string=args.get("old_string"),
            new_string=args.get("new_string"),
            insert_line=args.get("insert_line"),
            insert_text=args.get("insert_text"),
            description=args.get("description"),
            file_text=_first(args, "file_text", "content"),
            source=args.get("source"),
            user_quote=args.get("user_quote"),
            agreements_action=args.get("agreements_action"),
            applies=_first(args, "applies", "scope"),
            text=_first(args, "text", "agreement", "fact", "rule", "content"),
            agreement_id=args.get("agreement_id"),
        )
    if name == "omo_memory_read":
        return core.read_note(identity, _first(args, "file_path", "path", "file", "key"), args.get("start_line"), args.get("end_line"))
    if name == "omo_memory_search":
        return core.search_notes(identity, _first(args, "query", "q", "text"), bool(args.get("all_agents", False)), int(args.get("limit") or 25))
    if name == "omo_memory_people":
        return core.people_info(identity, args.get("name"))
    if name == "omo_memory_status":
        return core.memory_status(identity, include_log=True)
    if name == "omo_memory_record_fact":
        return ops.record_fact(
            identity,
            scope=str(args.get("scope") or "project"),
            text=str(_first(args, "text", "fact", "content", "summary") or ""),
            date=args.get("date"),
            source=str(args.get("source") or "agent"),
            user_quote=args.get("user_quote"),
            person=args.get("person"),
        )
    if name == "omo_memory_record_agreement":
        return ops.record_agreement(
            identity,
            action=str(_first(args, "action", "command") or "new"),
            text=_first(args, "text", "agreement", "rule", "content", "summary"),
            agreement_id=args.get("agreement_id"),
            applies=str(_first(args, "applies", "scope") or "global"),
            date=args.get("date"),
        )
    if name == "omo_memory_prepare_run":
        cwd = str(args.get("cwd") or os.getcwd())
        cids = args.get("conversation_ids")
        return ops.prepare_persona_run(
            identity,
            persona=str(args.get("persona") or "reflection"),
            cwd=cwd,
            transcript_path=args.get("transcript_path"),
            recent_sessions=args.get("recent_sessions"),
            conversation_ids=cids if isinstance(cids, list) else None,
            target_doc=args.get("target_doc"),
            focus=args.get("focus"),
        )
    if name == "omo_memory_nudge":
        sid = str(args.get("session_id") or os.environ.get("AGY_CONVERSATION_ID") or "default")
        return recall.queue_kibitzer_nudge(identity, sid, str(_first(args, "path", "file_path") or ""), str(_first(args, "hint", "text", "note") or ""))
    if name == "omo_memory_admin":
        return _handle_admin(identity, args)
    raise UnknownMemoryToolError("Unknown tool: %s" % name)


def _handle_admin(identity, args):
    act = str(args.get("action") or "").strip().lower()
    cwd = str(args.get("cwd") or os.getcwd())
    dispatch = {
        "doctor": lambda: mem_doc.run_memory_doctor(identity, fix=bool(args.get("fix", False))),
        "adopt": lambda: memfs.adopt_external_edits(identity),
        "unlock": lambda: mem_doc.unlock_lock(identity, lock_path=str(args.get("lock_path") or ""), force=bool(args.get("force", False))),
        "memfs_diff": lambda: memfs.memfs_diff(identity),
        "memfs_tokens": lambda: mem_doc.system_tokens_summary(identity),
        "memfs_backup": lambda: memfs.memfs_backup(identity),
        "memfs_restore": lambda: memfs.memfs_restore(identity, backup_name=str(args.get("backup_name") or "")),
        "memfs_reset": lambda: memfs.memfs_reset(identity, force=bool(args.get("force", False))),
        "memfs_repair": lambda: memfs.memfs_repair(identity),
        "memfs_sync": lambda: memfs.memfs_sync(identity),
        "repo_status": lambda: admin.memory_repository(identity, "status"),
        "repo_set": lambda: admin.memory_repository(identity, "set", url=args.get("url")),
        "repo_unset": lambda: admin.memory_repository(identity, "unset"),
        "repo_push": lambda: admin.memory_repository(identity, "push"),
        "recompile": lambda: admin.bust_projection_cache(identity),
        "sleeptime": lambda: admin.resolved_sleeptime_settings(identity, cwd=cwd),
        "facts_status": lambda: admin.facts_status(identity),
    }
    fn = dispatch.get(act)
    if fn is None:
        raise UnknownMemoryToolError("Unknown admin action: %s" % act)
    return fn()


def handle_message(message):
    method, mid, params = message.get("method"), message.get("id"), message.get("params") or {}
    if mid is None:
        return None
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "omo-memory", "version": "1.1.0"},
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        try:
            data = handle_call(name, args)
            text = json.dumps(data, indent=2, ensure_ascii=False)
            return {"content": [{"type": "text", "text": text[:core.MAX_READ_BYTES]}]}
        except (core.MemoryError, ops.MemoryOpsError, UnknownMemoryToolError, OSError, ValueError, TypeError) as e:
            return {"content": [{"type": "text", "text": "%s: %s" % (type(e).__name__, e)}], "isError": True}
    raise KeyError(method)


def main():
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except OSError as exc:
                sys.stderr.write("omo-memory stdio reconfigure skipped: %s\n" % exc)
    for line in sys.stdin:
        if not line.strip():
            continue
        message = json.loads(line)
        try:
            result = handle_message(message)
            reply = None if result is None else {"jsonrpc": "2.0", "id": message.get("id"), "result": result}
        except KeyError as e:
            reply = {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32601, "message": "Method not found: %s" % e}}
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
