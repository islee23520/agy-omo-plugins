#!/usr/bin/env python3
"""Agent-invocable compaction controller (`agy-omo compact`): idle CLI compact, checkpoints & rotation."""
from __future__ import annotations

import argparse, json, os, re, subprocess, sys, time  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import context_efficiency as ce, gui_bridge as gb, gui_handoff as gh, hook_state, omo_state_resume as resume  # noqa: E401, E402

JsonVal = Union[None, bool, int, float, str, list, dict]
JsonMap = Dict[str, JsonVal]
CHECKPOINT_TTL_SEC: Final[float] = 86_400.0 * 7.0
_MATCH_HDR_RE: Final[re.Pattern[str]] = re.compile(r"Matched\s+(\d+)\s+conversation\(s\)\s+to\s+compact\s*\(([\d.]+)\s*(KB|MB|GB|B)", re.IGNORECASE)
_ROW_RE: Final[re.Pattern[str]] = re.compile(r"^\s+([0-9a-f]{8}-[0-9a-f-]{27}|[A-Za-z0-9_-]{8,64})\s+([\d.]+)\s*(KB|MB|GB|B)\s+(\d{4}-\d{2}-\d{2})\s+(.*)$", re.IGNORECASE)
_SKIP_RE: Final[re.Pattern[str]] = re.compile(r"Skipping\s+(\d+)\s+conversation\(s\)\s+open", re.IGNORECASE)
_BACKUP_RE: Final[re.Pattern[str]] = re.compile(r"backups\s+in\s+(\S+)", re.IGNORECASE)
_COMPACTED_CNT_RE: Final[re.Pattern[str]] = re.compile(r"Compacted\s+(\d+)\s+conversation", re.IGNORECASE)


def _to_mb(val: float, unit: str) -> float:
    u = unit.upper()
    return round(val * 1024.0 if u == "GB" else (val if u == "MB" else (val / 1024.0 if u == "KB" else val / (1024.0 * 1024.0))), 2)


def parse_compact_dry_run(text: str) -> JsonMap:
    """Parse official `agy conversations compact --dry-run` output into structured JSON."""
    raw = (text or "").strip()
    m_hdr, m_skip, m_bak = _MATCH_HDR_RE.search(raw), _SKIP_RE.search(raw), _BACKUP_RE.search(raw)
    items: List[JsonMap] = []
    for ln in raw.splitlines():
        rm = _ROW_RE.match(ln)
        if rm:
            sz_mb = _to_mb(float(rm.group(2)), rm.group(3))
            items.append({"id": rm.group(1), "size": f"{rm.group(2)} {rm.group(3)}", "sizeMb": sz_mb, "modified": rm.group(4), "title": rm.group(5).strip()[:100]})
    total_mb = _to_mb(float(m_hdr.group(2)), m_hdr.group(3)) if m_hdr else round(sum(float(i["sizeMb"]) for i in items), 2)
    return {
        "matchedCount": int(m_hdr.group(1)) if m_hdr else len(items),
        "totalMb": total_mb,
        "skippedOpenCount": int(m_skip.group(1)) if m_skip else 0,
        "backupDir": m_bak.group(1).rstrip(".") if m_bak else "",
        "items": items,
    }


def _git_head_info(cwd: str) -> Tuple[str, str]:
    try:
        br = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=2.0)
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cwd, capture_output=True, text=True, timeout=2.0)
        return (br.stdout.strip() if br.returncode == 0 else ""), (sha.stdout.strip() if sha.returncode == 0 else "")
    except (OSError, subprocess.SubprocessError):
        return "", ""


def checkpoint_path(cwd: str, conv_id: str) -> str:
    """Return `.omo/checkpoints/<safe_conv_id>.json` path under workspace `cwd`."""
    return os.path.join(os.path.abspath(cwd or os.getcwd()), ".omo", "checkpoints", f"{resume.safe_name(conv_id or 'default')}.json")


def load_checkpoint(roots: Sequence[str], conv_id: str) -> Optional[JsonMap]:
    """Load the freshest non-expired compaction checkpoint for `conv_id` across `roots`."""
    if not conv_id:
        return None
    sname, now = resume.safe_name(conv_id), time.time()
    for root in roots:
        p = os.path.join(root, ".omo", "checkpoints", f"{sname}.json")
        if not os.path.isfile(p):
            continue
        try:
            doc = json.load(open(p, "r", encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        if not isinstance(doc, dict):
            continue
        ts = float(doc.get("ts") or 0.0)
        if ts > 0.0 and (now - ts) > CHECKPOINT_TTL_SEC:
            continue
        if str(doc.get("conv_id") or "") not in ("", conv_id):
            continue
        return doc
    return None


def save_checkpoint(
    focus: str,
    summary: str = "",
    files: Optional[List[str]] = None,
    cwd: Optional[str] = None,
    conv_id: Optional[str] = None,
    tag_conversation: bool = True,
) -> JsonMap:
    """Persist a lossless compaction checkpoint under `.omo/checkpoints/` and optionally tag conversation."""
    work_dir = os.path.abspath(cwd or os.getcwd())
    cid = (conv_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")).strip() or "default"
    clean_focus = (focus or "").strip()[:400]
    if not clean_focus:
        return {"ok": False, "error": "--focus is required to save a compaction checkpoint"}
    branch, head = _git_head_info(work_dir)
    pct = ce.read_live_context_pct(conv_id=(cid if cid != "default" else None))
    clean_files = [f.strip() for f in (files or []) if f.strip()][:20]
    doc: JsonMap = {
        "schemaVersion": 1, "conv_id": cid, "ts": time.time(), "cwd": work_dir,
        "git_branch": branch, "git_head": head, "context_pct": pct,
        "focus": clean_focus, "summary": (summary or "").strip()[:1200], "files": clean_files,
    }
    cp_path = checkpoint_path(work_dir, cid)
    hook_state.atomic_write_json(cp_path, doc)
    tagged = False
    if tag_conversation and cid != "default":
        meta = gh.fetch_current_conversation_meta(cid)
        if meta.get("_loaded"):
            cur_tags = list(meta.get("tags") or []) if isinstance(meta.get("tags"), list) else []
            merged = list(dict.fromkeys([*cur_tags, "compact-checkpoint"]))
            upd = gh.update_conversation_annotations({"tags": merged}, conversation_id=cid)
            tagged = bool(upd.get("ok"))
    return {"ok": True, "checkpointPath": cp_path, "tagged": tagged, "checkpoint": doc}


def request_compact(
    focus: str, summary: str = "", files: Optional[List[str]] = None, cwd: Optional[str] = None, conv_id: Optional[str] = None
) -> JsonMap:
    """Save lossless checkpoint and record a per-conversation `/compact <focus>` handoff request."""
    saved = save_checkpoint(focus=focus, summary=summary, files=files, cwd=cwd, conv_id=conv_id)
    if not saved.get("ok"):
        return saved
    cid = (conv_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")).strip() or "default"
    clean_focus = focus.strip()[:200]
    hook_state.write_turn_state(cid, "compact_request", {"ts": time.time(), "focus": clean_focus, "checkpointPath": str(saved["checkpointPath"])})
    return {
        "ok": True, "action": "request", "slashCommand": f"/compact {clean_focus}",
        "checkpointPath": saved["checkpointPath"], "tagged": saved["tagged"],
        "message": f"Checkpoint saved; ask user to run `/compact {clean_focus}` or call `agy-omo compact rotate --focus ...` for autonomous fresh-context continuation.",
    }


def rotate_conversation(
    focus: str,
    summary: str = "",
    files: Optional[List[str]] = None,
    model: str = "",
    title: str = "",
    archive_current: bool = False,
    dry_run: bool = False,
    cwd: Optional[str] = None,
    conv_id: Optional[str] = None,
) -> JsonMap:
    """Autonomous agent-invoked fresh-context continuation via official `ConversationService/CreateConversation`."""
    clean_focus = (focus or "").strip()[:400]
    if not clean_focus:
        return {"ok": False, "error": "--focus is required to rotate conversation"}
    work_dir = os.path.abspath(cwd or os.getcwd())
    cid = (conv_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")).strip() or "default"
    prev_cp = load_checkpoint([work_dir], cid) if cid != "default" else None
    eff_summary = (summary or "").strip() or (str(prev_cp.get("summary") or "").strip() if isinstance(prev_cp, dict) else "")
    eff_files = [f.strip() for f in (files or []) if f.strip()] or ([str(f).strip() for f in (prev_cp.get("files") or []) if str(f).strip()] if isinstance(prev_cp, dict) and isinstance(prev_cp.get("files"), list) else [])
    cp_path = checkpoint_path(work_dir, cid)
    branch, head = _git_head_info(work_dir)
    meta = gh.fetch_current_conversation_meta(cid if cid != "default" else None)
    base_title = title.strip() or (f"[Cont] {meta['title']}" if meta.get("title") else f"[Cont] {os.path.basename(work_dir)}")
    lines = [f"Resume compacted work in `{work_dir}` from checkpoint `{cp_path}`.", f"- Next focus: {clean_focus}"]
    if branch or head: lines.append(f"- Git: branch `{branch or '?'}` @ `{head or '?'}`")
    if eff_summary: lines.append(f"- Completed summary: {eff_summary[:800]}")
    if eff_files: lines.append("- Key files: " + ", ".join(f"`{f}`" for f in eff_files[:12]))
    lines.append("- Inspect the checkpoint JSON and `.omo/` state if present, verify current workspace state, and continue directly.")
    prompt_text = "\n".join(lines)[:2000]
    if dry_run:
        return {"ok": True, "dryRun": True, "title": base_title[:140], "promptPreview": prompt_text, "checkpointPath": cp_path}
    saved = save_checkpoint(focus=clean_focus, summary=eff_summary, files=eff_files, cwd=work_dir, conv_id=cid)
    if not saved.get("ok"):
        return saved
    created = gh.create_continuation_conversation(title=base_title, prompt_text=prompt_text, tags=["omo-compact-handoff"], model=model)
    if not created.get("ok"):
        return {"ok": False, "error": str(created.get("error") or "CreateConversation failed"), "checkpointPath": saved["checkpointPath"]}
    archived_old = False
    if archive_current and cid != "default":
        ann: Dict[str, Union[str, bool, List[str]]] = {"archived": True}
        meta_now = gh.fetch_current_conversation_meta(cid)
        if meta_now.get("_loaded"):
            cur_tags = list(meta_now.get("tags") or []) if isinstance(meta_now.get("tags"), list) else []
            ann["tags"] = list(dict.fromkeys([*cur_tags, "compacted-source"]))
        archived_old = bool(gh.update_conversation_annotations(ann, conversation_id=cid).get("ok"))
    return {
        "ok": True, "action": "rotate", "newConversationId": created["conversationId"],
        "previousConversationId": cid if cid != "default" else "", "archivedPrevious": archived_old,
        "title": created["title"], "checkpointPath": saved["checkpointPath"],
    }


def compact_idle(
    ids: Optional[List[str]] = None, dry_run: bool = False, yes: bool = False, min_mb: float = 0.0,
    undo: bool = False, delete_backups: bool = False, active_conv_id: Optional[str] = None,
) -> JsonMap:
    """Safely invoke official `agy conversations compact` on idle conversations (excluding active session)."""
    if undo and delete_backups: return {"ok": False, "error": "`--undo` and `--delete-backups` are mutually exclusive"}
    if not (agy_bin := gb.find_agy_bin()): return {"ok": False, "error": "agy binary not found"}
    cur_cid = (active_conv_id if active_conv_id is not None else os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")).strip()
    if any(not str(i).strip() for i in (ids or [])):
        return {"ok": False, "error": "refusing operation: blank conversation ID supplied"}
    explicit_ids = [i.strip() for i in (ids or [])]
    safe_ids = [i for i in explicit_ids if i != cur_cid]
    if explicit_ids and not safe_ids:
        return {"ok": False, "error": "refusing operation: all explicitly supplied conversation IDs matched the active session"}
    if undo:
        if not explicit_ids: return {"ok": False, "error": "`undo` requires at least one conversation id"}
        if cur_cid and cur_cid in explicit_ids: return {"ok": False, "error": "refusing to `--undo` the active conversation (would discard current turns)"}
        if dry_run or not yes: return {"ok": True, "dryRun": True, "action": "undo", "targetIds": safe_ids, "excludedActiveId": cur_cid}
        code, out, err = gb.run_agy(["conversations", "compact", "--undo", *safe_ids], timeout=60.0, agy_bin=agy_bin)
        return {"ok": code == 0, "action": "undo", "ids": safe_ids, "output": (out or err).strip()}
    if delete_backups:
        if dry_run: return {"ok": True, "dryRun": True, "action": "delete-backups", "targetIds": safe_ids, "excludedActiveId": cur_cid}
        if not yes: return {"ok": False, "error": "pass `--yes` to confirm `--delete-backups`"}
        code, out, err = gb.run_agy(["conversations", "compact", "--delete-backups", "-y", *safe_ids], timeout=60.0, agy_bin=agy_bin)
        return {"ok": code == 0, "action": "delete-backups", "output": (out or err).strip()}
    d_code, d_out, d_err = gb.run_agy(["conversations", "compact", "--dry-run", *safe_ids], timeout=25.0, agy_bin=agy_bin)
    if d_code != 0:
        return {"ok": False, "error": (d_err or d_out).strip() or f"dry-run rc={d_code}"}
    parsed = parse_compact_dry_run(d_out)
    items = [it for it in (parsed["items"] if isinstance(parsed.get("items"), list) else []) if isinstance(it, dict)]
    filtered = [it for it in items if str(it.get("id") or "") != cur_cid and float(it.get("sizeMb") or 0.0) >= float(min_mb or 0.0)]
    target_ids = [str(it["id"]) for it in filtered]
    if dry_run or not yes:
        return {"ok": True, "dryRun": True, "excludedActiveId": cur_cid, "matchedCount": len(filtered), "totalMb": round(sum(float(i["sizeMb"]) for i in filtered), 2), "skippedOpenCount": parsed["skippedOpenCount"], "backupDir": parsed["backupDir"], "items": filtered}
    if not target_ids:
        return {"ok": True, "dryRun": False, "compactedCount": 0, "message": "no matching idle conversations to compact", "skippedOpenCount": parsed["skippedOpenCount"]}
    code, out, err = gb.run_agy(["conversations", "compact", "-y", *target_ids], timeout=120.0, agy_bin=agy_bin)
    combined = "\n".join(p for p in ((out or "").strip(), (err or "").strip()) if p)
    m_cnt = _COMPACTED_CNT_RE.search(combined)
    done_cnt: Optional[int] = (int(m_cnt.group(1)) if m_cnt else (0 if re.search(r"\bno\s+conversations?\b", combined, re.IGNORECASE) else None)) if code == 0 else 0
    return {"ok": code == 0, "dryRun": False, "compactedCount": done_cnt, "requestedCount": len(target_ids), "targetIds": target_ids, "backupDir": parsed["backupDir"], "output": combined, **({} if code == 0 else {"error": (err or out).strip()})}


def compact_status(cwd: Optional[str] = None, home: Optional[str] = None, conv_id: Optional[str] = None) -> JsonMap:
    """Return live context band, saved checkpoint state, and idle compactable conversation summary."""
    work_dir = os.path.abspath(cwd or os.getcwd())
    cid = (conv_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")).strip()
    pct = ce.read_live_context_pct(conv_id=cid or None, home=home)
    band = ce.classify_context_band(pct)
    cp = load_checkpoint([work_dir], cid) if cid else None
    idle = compact_idle(dry_run=True, active_conv_id=cid) if gb.find_agy_bin() else {"ok": False, "matchedCount": 0, "totalMb": 0.0}
    rec = "rotate_or_compact_now" if band == "critical" else ("checkpoint_and_compact_soon" if band == "compact_recommended" else ("compact_idle_disk" if float(idle.get("totalMb") or 0.0) >= 200.0 else "optimal"))
    return {
        "ok": True, "conversationId": cid, "contextPct": pct, "band": band,
        "checkpoint": cp, "idleCompactable": {"matchedCount": idle.get("matchedCount", 0), "totalMb": idle.get("totalMb", 0.0), "skippedOpenCount": idle.get("skippedOpenCount", 0)},
        "recommendedAction": rec,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `agy-omo compact`."""
    p = argparse.ArgumentParser(prog="agy-omo compact", description="Agent-invocable compaction, checkpoints, rotation & idle conversation shrinking.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status").add_argument("--json", action="store_true")
    p_idle = sub.add_parser("idle")
    p_idle.add_argument("ids", nargs="*")
    for fl in ("--dry-run", "--yes", "-y", "--undo", "--delete-backups", "--json"):
        p_idle.add_argument(fl, action="store_true")
    p_idle.add_argument("--min-mb", type=float, default=0.0)
    for name in ("checkpoint", "request", "rotate"):
        sp = sub.add_parser(name)
        sp.add_argument("--focus", required=True)
        sp.add_argument("--summary", default="")
        sp.add_argument("--files", default="")
        sp.add_argument("--cwd", default=None)
        sp.add_argument("--json", action="store_true")
        if name == "rotate":
            sp.add_argument("--model", default="")
            sp.add_argument("--title", default="")
            sp.add_argument("--archive-current", action="store_true")
            sp.add_argument("--dry-run", action="store_true")
    args = p.parse_args(argv)
    cmd = args.cmd or "status"
    if cmd == "status":
        res = compact_status()
    elif cmd == "idle":
        res = compact_idle(ids=args.ids, dry_run=args.dry_run, yes=bool(args.yes or args.y), min_mb=args.min_mb, undo=args.undo, delete_backups=args.delete_backups)
    else:
        flist = [f.strip() for f in (args.files or "").split(",") if f.strip()]
        if cmd == "checkpoint": res = save_checkpoint(focus=args.focus, summary=args.summary, files=flist, cwd=args.cwd)
        elif cmd == "request": res = request_compact(focus=args.focus, summary=args.summary, files=flist, cwd=args.cwd)
        else: res = rotate_conversation(focus=args.focus, summary=args.summary, files=flist, model=args.model, title=args.title, archive_current=args.archive_current, dry_run=args.dry_run, cwd=args.cwd)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
