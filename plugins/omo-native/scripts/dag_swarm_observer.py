#!/usr/bin/env python3
"""PostToolUse observer projecting native `swarm`, `post_message`, and `run_workflow` into `orchestration.json`."""
from __future__ import annotations

from datetime import datetime, timezone
import json, os, re, time, uuid  # noqa: E401
from typing import List, Mapping, Optional, Sequence, Tuple, Union

import dag_orchestration as orch
from dag_orchestration import JsonMap, MAX_SWARM_BATCH, _VALID_ID_RE, utc_now


def _new_surface_doc(conv_id: str, is_workflow: bool = False) -> JsonMap:
    now = utc_now()
    return {"key": f"{'workflow' if is_workflow else 'swarm'}-{conv_id[:8]}", "name": ("Live Workflow" if is_workflow else "Live Swarm"), "conv_id": conv_id, "kind": ("dag" if is_workflow else "swarm"), "synthetic": True, "created_at": now, "updated_at": now, "nodes": {}, "board_tail": []}


def _swarm_batch_names(name: str, args: Mapping[str, str]) -> List[str]:
    cnt = 1
    if str(args.get("tasks_json") or "").strip():
        try:
            if isinstance((parsed := json.loads(args["tasks_json"])), list) and parsed: cnt = len(parsed)
        except ValueError: cnt = 1
    elif str(args.get("n") or "").isdigit() and int(args["n"]) > 1: cnt = int(args["n"])
    cnt = max(1, min(cnt, MAX_SWARM_BATCH))
    return [f"{name}-{i}" for i in range(1, cnt + 1)] if cnt > 1 else [name]


def _is_swarm_owned(entry: object) -> bool:  # noqa: OBJECT_OK
    return isinstance(entry, dict) and entry.get("source") == "swarm"


def _resolve_channel(args: Mapping[str, str]) -> str:
    if (direct := str(args.get("channel") or "").strip()): return direct
    if str(args.get("channels_json") or "").strip():
        try:
            parsed = json.loads(args["channels_json"])
            if isinstance(parsed, list) and (first := next((str(c).strip() for c in parsed if str(c).strip()), "")): return first
        except ValueError: return "#default"
    return "#default"


def _handle_swarm(doc: JsonMap, args: Mapping[str, str]) -> bool:
    act, name, ch = str(args.get("action") or "").strip().lower(), str(args.get("name") or "").strip(), _resolve_channel(args)
    if act == "title" and args.get("title"):
        doc["name"] = doc["phase"] = str(args["title"]).strip()[:80]
        orch.append_board_event(doc, "coordinator", f"swarm titled: {doc['name']}", channel=ch, kind="system"); return True
    if act == "add" and _VALID_ID_RE.match(name):
        nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
        ver, fk, mutated = ([k for k in nodes if "verifier" not in k] if "verifier" in name.lower() else None), (str(args.get("fork") or "").strip() or None), False
        for nm in _swarm_batch_names(name, args):
            if (existing := nodes.get(nm)) is not None and not _is_swarm_owned(existing): continue
            orch.add_dynamic_node(doc, nm, route="swarm", model=str(args.get("model") or ""), mode="swarm_group", channel=ch, fork_of=fk, verifier_for=ver, status="running", source="swarm", allow_overwrite=True); mutated = True
        return mutated
    if act in ("model", "kill") and name:
        nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
        cands = list(nodes.keys()) if (act == "model" and name == "all") else [k for k in nodes if k == name or (k.startswith(name + "-") and k[len(name) + 1 :].isdigit())]
        targets = [k for k in cands if _is_swarm_owned(nodes.get(k))]
        for k in targets:
            ent = nodes[k]; ent["updated_at"] = utc_now()
            if act == "model": ent["model"] = str(args.get("model") or "")
            else: ent["status"], ent["completed_at"] = "completed", ent["updated_at"]
        if targets: orch.append_board_event(doc, "coordinator", (f"switched {name} model -> {args.get('model') or 'default'}" if act == "model" else f"closed worker {name}"), channel=ch, kind="system")
        return bool(targets)
    return False


_INELIGIBLE_WF_STATUSES = frozenset({"completed", "failed", "paused", "superseded", "cancelled", "canceled"})
_WF_SIDECAR_SUFFIX_RE = re.compile(r"[0-9]{20}-[0-9]+-[0-9a-f]{8}")


def _attempt_sig(ent: Mapping[str, object]) -> str:  # noqa: OBJECT_OK
    ts = str(ent.get("started_at") or ent.get("updated_at") or "")
    gen = ent.get("generation")
    return f"g{gen}:{ts}" if (isinstance(gen, int) and not isinstance(gen, bool) and gen > 0) else ts


def _parse_ts(val: object) -> Optional[datetime]:  # noqa: OBJECT_OK
    s = str(val or "").strip()
    if not s: return None
    try:
        dt = datetime.fromisoformat((s[:-1] + "+00:00") if s.endswith("Z") else s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except ValueError: return None


def _started_after(ent: Mapping[str, object], event_now: str) -> bool:  # noqa: OBJECT_OK
    ev, st = _parse_ts(event_now), _parse_ts(ent.get("started_at") or ent.get("updated_at") or "")
    return bool(ev is not None and st is not None and st > ev)


def _wf_sidecar_new_path(jpath: str) -> str:
    return f"{jpath}.wf-complete.{time.time_ns():020d}-{os.getpid()}-{uuid.uuid4().hex[:8]}"


def _list_wf_sidecars(jpath: str) -> List[str]:
    if not jpath: return []
    rdir, base = os.path.dirname(jpath), os.path.basename(jpath)
    exact, prefix = base + ".wf-complete", base + ".wf-complete."
    try: entries = sorted(os.listdir(rdir))
    except OSError: return []
    return [os.path.join(rdir, fn) for fn in entries if (fn == exact or (fn.startswith(prefix) and bool(_WF_SIDECAR_SUFFIX_RE.fullmatch(fn[len(prefix):])))) and not os.path.islink(os.path.join(rdir, fn)) and os.path.isfile(os.path.join(rdir, fn))]


def _read_json_retry(path: str, attempts: int = 3) -> Optional[JsonMap]:
    for idx in range(max(1, attempts)):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as fh: loaded = json.load(fh)
            if isinstance(loaded, dict) and isinstance(loaded.get("nodes"), dict): return loaded
        except (OSError, ValueError): pass
        if idx + 1 < attempts: time.sleep(0.01)
    return None


def apply_workflow_completion_to_doc(
    jdoc: JsonMap, desc: str, now: str, target_attempts: Optional[Mapping[str, str]] = None, allow_empty: bool = True,
) -> bool:
    """Apply eligible `run_workflow` completion to an active run doc; return True if mutated."""
    if str(jdoc.get("status") or "").strip().lower() in _INELIGIBLE_WF_STATUSES or jdoc.get("budget_exceeded") is True: return False
    nodes = jdoc.get("nodes") if isinstance(jdoc.get("nodes"), dict) else {}
    running_non_swarm = [ent for nid, ent in nodes.items() if isinstance(ent, dict) and not _is_swarm_owned(ent) and str(ent.get("status") or "").lower() == "running" and not _started_after(ent, now) and (target_attempts is None or (str(nid) in target_attempts and _attempt_sig(ent) == str(target_attempts[str(nid)])))]
    if not running_non_swarm and (nodes or not allow_empty): return False
    for ent in running_non_swarm: ent["status"], ent["completed_at"], ent["updated_at"] = "completed", now, now
    if not nodes: jdoc["status"] = "completed"
    jdoc["phase"], jdoc["updated_at"] = f"completed: {desc}", now
    orch.append_board_event(jdoc, "coordinator", f"workflow finished: {desc}", kind="system")
    orch.enrich_run_doc(jdoc); return True


def consume_pending_workflow_completion(doc: JsonMap, jpath: str = "") -> Tuple[bool, List[str]]:
    """Replay per-run deferred `.wf-complete.*` sidecars onto `doc`; return `(mutated, consumed_paths)`."""
    cid, key = str(doc.get("conv_id") or "").strip(), str(doc.get("key") or "").strip()
    if not cid or not key: return False, []
    mutated, consumed = False, []
    for sc in _list_wf_sidecars(jpath):
        try:
            with open(sc, "r", encoding="utf-8", errors="replace") as fh: pend = json.load(fh)
        except (OSError, ValueError): continue
        if not isinstance(pend, dict) or str(pend.get("key") or "") != key or str(pend.get("conv_id") or "") != cid: continue
        raw_targets = pend.get("targets")
        if "targets" in pend and not isinstance(raw_targets, dict): consumed.append(sc); continue
        targets = raw_targets if isinstance(raw_targets, dict) else None
        if targets is None and any(isinstance(ent, dict) and isinstance(ent.get("generation"), int) and not isinstance(ent.get("generation"), bool) and int(ent["generation"]) > 0 for ent in (doc.get("nodes") or {}).values()):
            consumed.append(sc); continue
        if apply_workflow_completion_to_doc(doc, str(pend.get("desc") or "workflow").strip()[:80], str(pend.get("now") or utc_now()), target_attempts=targets, allow_empty=bool(pend.get("empty"))): mutated = True
        consumed.append(sc)
    return mutated, consumed


def ack_pending_workflow_completion(sidecar_paths: Union[str, Sequence[str]]) -> None:
    """Remove only the exact consumed per-run deferred completion sidecar files after journal commit."""
    for sc in ([sidecar_paths] if isinstance(sidecar_paths, str) else list(sidecar_paths or [])):
        if sc and os.path.isfile(sc) and not os.path.islink(sc):
            try: os.remove(sc)
            except OSError: pass


def _persist_workflow_completion(cwd: str, key: str, conv_id: str, desc: str, now: str, mirror_doc: Optional[JsonMap] = None) -> Tuple[str, Optional[JsonMap]]:
    if not cwd or not key: return "absent", None
    import omo_workspace_scan as ws_scan  # noqa: PLC0415

    raw_cwd = os.path.abspath(cwd)
    root = ws_scan.resolve_omo_root(raw_cwd) if not os.path.isdir(os.path.join(raw_cwd, ".omo")) else raw_cwd
    jpath = os.path.join(root, ".omo", "dags", "runs", f"{(re.sub(r'[^A-Za-z0-9._-]+', '_', str(key).strip()).strip('._') or 'default')[:120]}.json")
    try: os.lstat(jpath)
    except FileNotFoundError: return "absent", None
    except OSError: return "error", None
    if os.path.islink(jpath) or not os.path.isfile(jpath): return "error", None
    lock_p = jpath + ".rwlock"
    if not orch.acquire_lock_dir(lock_p, timeout=0.5):
        snap = _read_json_retry(jpath, attempts=3)
        if snap is None and isinstance(mirror_doc, dict) and isinstance(mirror_doc.get("nodes"), dict): snap = mirror_doc
        if snap is None: return "error", None
        owner, snap_st = str(snap.get("conv_id") or snap.get("conversation_id") or "").strip(), str(snap.get("status") or "").strip().lower()
        if not owner or owner != conv_id or snap_st in _INELIGIBLE_WF_STATUSES or snap.get("budget_exceeded") is True: return "ineligible", None
        snodes = snap["nodes"]
        targets = {str(nid): _attempt_sig(ent) for nid, ent in snodes.items() if isinstance(ent, dict) and not _is_swarm_owned(ent) and str(ent.get("status") or "").lower() == "running" and not _started_after(ent, now)}
        if not targets and snodes: return "ineligible", None
        try:
            orch.atomic_write_text(_wf_sidecar_new_path(jpath), json.dumps({"key": key, "conv_id": conv_id, "desc": desc, "now": now, "targets": targets, "empty": (not snodes)}, indent=2, ensure_ascii=False) + "\n")
            return "busy", None
        except OSError: return "error", None
    try:
        jdoc = _read_json_retry(jpath, attempts=3)
        if jdoc is None: return "error", None
        owner = str(jdoc.get("conv_id") or jdoc.get("conversation_id") or "").strip()
        if not owner or owner != conv_id: return "ineligible", None
        pend_mut, ack_paths = consume_pending_workflow_completion(jdoc, jpath)
        if not (apply_workflow_completion_to_doc(jdoc, desc, now) | pend_mut):
            if ack_paths: ack_pending_workflow_completion(ack_paths)
            return "ineligible", None
        orch.atomic_write_text(jpath, json.dumps(jdoc, indent=2, ensure_ascii=False) + "\n")
        if ack_paths: ack_pending_workflow_completion(ack_paths)
        return "persisted", jdoc
    except (OSError, ValueError): return "error", None
    finally: orch.release_lock_dir(lock_p)


def observe_tool_event(inp: object, norm_err: str = "") -> Optional[str]:  # noqa: OBJECT_OK
    """Project live native `swarm`, `post_message`, and `run_workflow` calls into `orchestration.json`."""
    observed_at, tool = utc_now(), str(getattr(inp, "tool_name", "") or "")
    if tool not in ("swarm", "post_message", "run_workflow"): return None
    args, eff_err = (getattr(inp, "args", {}) or {}), str(norm_err or getattr(inp, "error", "") or "").strip()
    ofoc = __import__("orchestration_focus") if tool == "run_workflow" else None
    if ofoc is not None: eff_err = ofoc.detect_workflow_failure(args, eff_err)
    elif eff_err: return None
    conv_id = str(getattr(inp, "conv_id", "") or "").strip()
    path = orch.surface_orchestration_path(conv_id)
    if not path or not orch.acquire_lock_dir(path + ".lock"): return None
    try:
        prev_st, prev = orch.read_prev_mirror_checked(path)
        if prev_st == "error": return None
        has_prev = isinstance(prev, dict) and isinstance(prev.get("nodes"), dict)
        doc: JsonMap = (dict(prev, nodes=dict(prev["nodes"])) if has_prev else _new_surface_doc(conv_id, is_workflow=(tool == "run_workflow")))
        merge_mirror = False
        if tool == "swarm":
            if not _handle_swarm(doc, args): return None
        elif tool == "post_message":
            msg = next((str(args.get(k) or "").strip() for k in ("text", "message", "Message", "content") if str(args.get(k) or "").strip()), "")
            if not msg: return None
            orch.append_board_event(doc, "coordinator", msg, channel=_resolve_channel(args), kind=("mention" if "@" in msg else "post"))
        elif ofoc is not None:
            desc, dkey = ofoc.safe_workflow_desc(args), str(doc.get("key") or "")
            if eff_err:
                if not (ofoc.retire_other_dag_workflow(doc, args, observed_at, errored=True) if ofoc.check_workflow_completion_gate(doc, args) == "matched_other_dag" else ofoc.finish_workflow_nodes(doc, desc, args, observed_at, errored=True, error_msg=eff_err)): return None
            elif ofoc.is_background_workflow_launch(args):
                bg_doc = ofoc.prepare_bg_workflow_doc(doc, conv_id, args, observed_at)
                if (out := orch.mirror_orchestration(bg_doc, merge_existing=False, locked=True, prev_doc=prev)): ofoc.sync_active_workflow_registry(conv_id, bg_doc)
                return out
            else:
                if (wf_gate := ofoc.check_workflow_completion_gate(doc, args)) == "unmatched": return None
                if wf_gate == "matched_other_dag":
                    if not ofoc.retire_other_dag_workflow(doc, args, observed_at, errored=False): return None
                else:
                    j_status, jdoc = _persist_workflow_completion(str(getattr(inp, "cwd", "") or ""), dkey, conv_id, desc, observed_at, mirror_doc=doc)
                    if j_status == "persisted" and jdoc is not None:
                        if wf_gate == "matched" and (fin_id := ofoc.finish_workflow_nodes(doc, desc, args, observed_at)) and fin_id in doc["nodes"]: jdoc.setdefault("nodes", {})[fin_id] = doc["nodes"][fin_id]
                        ofoc._record_seen_wf(jdoc, ofoc.workflow_identity(args)); doc, merge_mirror = jdoc, True
                    elif j_status in ("absent", "ineligible", "busy") and wf_gate == "matched":
                        if not ofoc.finish_workflow_nodes(doc, desc, args, observed_at): return None
                    elif j_status == "absent" and (wf_res := ofoc.finish_workflow_nodes(doc, desc, args, observed_at)) != "" and (wf_res is not None or apply_workflow_completion_to_doc(doc, desc, observed_at)):
                        ofoc._record_seen_wf(doc, ofoc.workflow_identity(args))
                    else: return None
        doc["updated_at"] = utc_now()
        if merge_mirror: doc = orch._merge_concurrent_mirror(prev, orch.enrich_run_doc(doc), conv_id)
        if (out := orch.mirror_orchestration(doc, merge_existing=False, locked=True, prev_doc=prev)) and ofoc is not None: ofoc.sync_active_workflow_registry(conv_id, doc, errored=bool(eff_err))
        return out
    finally: orch.release_lock_dir(path + ".lock")


_SKIP_SUPERSEDE_STATUSES = frozenset({"paused", "superseded", "cancelled", "canceled", "completed", "failed"})


def snapshot_prior_run_files(runs_dir: str, current_path: str) -> List[str]:
    """Snapshot existing sibling run filenames before creating `current_path`; raise OSError on unreadable dir."""
    if not runs_dir: return []
    try: os.lstat(runs_dir)
    except FileNotFoundError: return []
    if os.path.islink(runs_dir) or not os.path.isdir(runs_dir): raise OSError(f"invalid runs_dir: {runs_dir}")
    cur_real, last_err, entries = os.path.realpath(current_path), None, None
    for _ in range(2):
        try: entries = sorted(os.listdir(runs_dir)); break
        except OSError as exc: last_err = exc
    if entries is None: raise last_err or OSError(f"cannot list runs_dir: {runs_dir}")
    return [fn for fn in entries if fn.endswith(".json") and not os.path.islink(os.path.join(runs_dir, fn)) and os.path.realpath(os.path.join(runs_dir, fn)) != cur_real and os.path.isfile(os.path.join(runs_dir, fn))]


def retire_predecessors(runs_dir: str, current_path: str, new_key: str, targets: List[str]) -> List[str]:
    """Retire only the recorded predecessor filenames; return any that remain retryable due to lock/write errors."""
    remaining: List[str] = []
    if not targets or not runs_dir or not os.path.isdir(runs_dir) or os.path.islink(runs_dir): return remaining
    cur_real = os.path.realpath(current_path)
    for fn in targets:
        if not isinstance(fn, str) or not fn.endswith(".json") or "/" in fn or "\\" in fn: continue
        fp = os.path.join(runs_dir, fn)
        if os.path.islink(fp) or os.path.realpath(fp) == cur_real or not os.path.isfile(fp) or os.path.exists(fp + ".lock"): continue
        lock_p = fp + ".rwlock"
        if not orch.acquire_lock_dir(lock_p, timeout=0.3): remaining.append(fn); continue
        try:
            if os.path.exists(fp + ".lock"): continue
            with open(fp, "r", encoding="utf-8", errors="replace") as fh: doc = json.load(fh)
            if not isinstance(doc, dict) or not isinstance(doc.get("nodes"), dict): continue
            doc_st, nodes = str(doc.get("status") or "").strip().lower(), doc["nodes"]
            if doc_st in _SKIP_SUPERSEDE_STATUSES or (doc_st != "running" and not any(isinstance(n, dict) and str(n.get("status") or "").strip().lower() == "running" for n in nodes.values())): continue
            now = utc_now()
            for n in nodes.values():
                if isinstance(n, dict) and str(n.get("status") or "").strip().lower() in ("running", "pending"): n["status"], n["completed_at"], n["updated_at"] = "skipped", now, now
            doc["status"], doc["phase"], doc["updated_at"] = "superseded", f"superseded by {new_key}", now
            orch.enrich_run_doc(doc); orch.atomic_write_text(fp, json.dumps(doc, indent=2, ensure_ascii=False) + "\n")
        except OSError: remaining.append(fn)
        except ValueError: continue
        finally: orch.release_lock_dir(lock_p)
    return remaining


def drain_pending_supersede(doc: JsonMap, runs_dir: str, current_path: str, new_key: str) -> bool:
    """Retry any recorded `pending_supersede` targets on `doc`; return True if the field changed."""
    pend = doc.get("pending_supersede")
    if not isinstance(pend, list) or not pend: return False
    rem = retire_predecessors(runs_dir, current_path, new_key, list(pend))
    if rem == pend: return False
    if rem: doc["pending_supersede"] = rem
    else: doc.pop("pending_supersede", None)
    return True
