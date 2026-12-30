#!/usr/bin/env python3
"""Monotonic orchestration focus envelope (`seq`, `focus_hint`, `activity`) and background-safe workflow mirroring."""
from __future__ import annotations

import hashlib, json, os, re  # noqa: E401
from typing import Dict, Final, List, Mapping, Optional, Tuple

import dag_orchestration as orch
from dag_orchestration import JsonMap, utc_now

FOCUS_SCHEMA_VERSION: Final[int] = 1
VALID_FOCUS_KINDS: Final[frozenset[str]] = frozenset({"started", "running", "blocked", "failed", "completed"})
_FAIL_STATUSES: Final[frozenset[str]] = frozenset({"failed", "failure", "error", "cancelled", "canceled", "aborted", "timed_out", "timeout"})
_TERM_STATUSES: Final[frozenset[str]] = frozenset({"completed", "done", "success", "passed"}) | _FAIL_STATUSES
_BG_STATUSES: Final[frozenset[str]] = frozenset({"running", "pending", "background", "in_progress", "queued"})
_INELIGIBLE_STATUSES: Final[frozenset[str]] = frozenset({"paused", "superseded", "cancelled", "canceled"})
_EXIT_CODE_KEYS: Final[Tuple[str, ...]] = ("exitCode", "exit_code", "returncode", "returnCode")
_UNWRAP_KEYS: Final[Tuple[str, ...]] = ("result", "toolResult", "toolResponse", "toolOutput", "response", "data", "structuredContent", "output", "stdout", "content", "text")
_PAYLOAD_ARG_KEYS: Final[Tuple[str, ...]] = ("_hook_top_meta", "_hook_result", "_hook_extra_results", "output", "result", "response")
_INT_STR_RE: Final[re.Pattern[str]] = re.compile(r"^-?\d+$")
_BG_RESULT_RE: Final[re.Pattern[str]] = re.compile(r"(?:running\s+(?:as\s+a\s+|in\s+(?:the\s+)?)?background|background\s+task\s+with\s+task\s+id|started\s+in\s+(?:the\s+)?background)", re.IGNORECASE)
_TERM_RESULT_RE: Final[re.Pattern[str]] = re.compile(r"(?:finished\s+with\s+result|command\s+exited\s+with\s+code|(?:workflow|task)\s+(?:completed|finished|failed))", re.IGNORECASE)
_FAIL_RESULT_RE: Final[re.Pattern[str]] = re.compile(r"(?:(?:workflow|task)\s+failed\b|command\s+exited\s+with\s+code\s+[1-9]\d*|traceback\s+\(most\s+recent\s+call\s+last\))", re.IGNORECASE)
_NODE_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_-]+")


def _pos_int(raw: object) -> int: return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else 0  # noqa: OBJECT_OK
def _parse_exit_code(val: object) -> Optional[int]: return val if (isinstance(val, int) and not isinstance(val, bool)) else (int(val.strip()) if isinstance(val, str) and _INT_STR_RE.match(val.strip()) else None)  # noqa: OBJECT_OK
def _has_truthy_error(val: object) -> bool: return False if (val is None or val is False) else (bool(val.strip()) if isinstance(val, str) else ((val != 0) if (isinstance(val, (int, float)) and not isinstance(val, bool)) else bool(val)))  # noqa: OBJECT_OK


def _redact_text(text: str, *, limit: int = 240, fallback: str = "[redacted]") -> str:
    """Redact secrets via `log_redactor`; fail closed to `fallback` if redactor errors."""
    if not (raw := str(text or "").strip()): return ""
    try: return str(__import__("log_redactor").redact_text(raw))[:limit]
    except Exception: return fallback  # noqa: BROAD_EXCEPT_OK


def safe_workflow_desc(args: Mapping[str, str]) -> str:
    """Return secret-redacted display description for a `run_workflow` call."""
    raw = str(args.get("Description") or "").strip() or (os.path.basename(str(args.get("ScriptPath"))) if args.get("ScriptPath") else "")
    return (_redact_text(raw, limit=80, fallback="workflow") or "workflow") if raw else "workflow"


def next_monotonic_seq(prev_doc: Optional[Mapping[str, object]], cur_doc: Mapping[str, object]) -> int:  # noqa: OBJECT_OK
    """Return strictly increasing integer sequence number across prior and current snapshots."""
    return max((_pos_int(prev_doc.get("seq")) if isinstance(prev_doc, Mapping) else 0), _pos_int(cur_doc.get("seq"))) + 1


def _pick_target_node(doc: Mapping[str, object], preferred: str = "") -> str:  # noqa: OBJECT_OK
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), Mapping) else {}
    if preferred and preferred in nodes: return preferred
    for target_st in ("running", "failed"):
        cands = [(str(ent.get("updated_at") or ent.get("started_at") or ""), str(nid)) for nid, ent in nodes.items() if isinstance(ent, Mapping) and str(ent.get("status") or "").lower() == target_st]
        if cands: return max(cands)[1]
    return ""


def _derive_focus_kind(doc: Mapping[str, object], explicit: str = "") -> str:  # noqa: OBJECT_OK
    exp = str(explicit or "").strip().lower()
    if exp in VALID_FOCUS_KINDS: return exp
    st = str(doc.get("status") or "").strip().lower()
    return "failed" if st == "failed" else ("blocked" if st == "paused" else ("completed" if st in ("completed", "superseded", "cancelled", "canceled") else "running"))


def sync_activity_field(doc: JsonMap, *, phase: str = "", tool: str = "", now: str = "") -> None:
    """Update live `activity` while running and force-clear it on every non-running status."""
    st, nodes = str(doc.get("status") or "").strip().lower(), (doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {})
    for ent in nodes.values():
        if isinstance(ent, dict) and str(ent.get("status") or "").strip().lower() != "running": ent.pop("activity", None)
    if st != "running": doc.pop("activity", None); return
    eff_now = now or str(doc.get("updated_at") or "") or utc_now()
    prev_act = doc.get("activity") if isinstance(doc.get("activity"), dict) else {}
    since, eff_phase = str(prev_act.get("since") or doc.get("created_at") or eff_now), str(phase or doc.get("phase") or prev_act.get("phase") or "").strip()[:120]
    run_srcs = {str(e.get("source") or "") for e in nodes.values() if isinstance(e, dict) and str(e.get("status") or "").lower() == "running"}
    prev_tool = str(prev_act.get("tool") or "").strip()
    if tool: eff_tool = tool
    elif prev_tool == "run_workflow" and "workflow" not in run_srcs: eff_tool = "swarm" if "swarm" in run_srcs else ""
    elif prev_tool == "swarm" and "swarm" not in run_srcs: eff_tool = "run_workflow" if "workflow" in run_srcs else ""
    elif not prev_tool: eff_tool = "run_workflow" if "workflow" in run_srcs else ("swarm" if "swarm" in run_srcs else "")
    else: eff_tool = prev_tool
    doc["activity"] = {"phase": eff_phase, "tool": eff_tool.strip()[:64], "since": since, "last_at": eff_now}


def stamp_focus_envelope(
    doc: JsonMap, prev_doc: Optional[Mapping[str, object]] = None, *, preferred_node: str = "", kind: str = "", by: str = "", tool: str = "",  # noqa: OBJECT_OK
) -> JsonMap:
    """Stamp monotonic `seq`, advisory `focus_hint`, and running-only `activity` onto `doc`."""
    now, seq = (str(doc.get("updated_at") or "") or utc_now()), next_monotonic_seq(prev_doc, doc)
    doc["seq"] = seq
    sync_activity_field(doc, tool=tool, now=now)
    existing_hint = doc.get("focus_hint") if isinstance(doc.get("focus_hint"), Mapping) else {}
    fresh = bool(existing_hint) and existing_hint.get("seq") is None
    eff_pref = str(preferred_node or (existing_hint.get("target_node") if fresh else "") or "").strip()
    eff_kind = _derive_focus_kind(doc, explicit=kind or (str(existing_hint.get("kind") or "") if fresh else ""))
    eff_by = str(by or (existing_hint.get("by") if fresh else "") or "coordinator").strip()[:48] or "coordinator"
    doc["focus_hint"] = {"version": FOCUS_SCHEMA_VERSION, "target_key": str(doc.get("key") or ""), "target_node": _pick_target_node(doc, preferred=eff_pref), "kind": eff_kind, "seq": seq, "at": now, "by": eff_by}
    return doc


def _collect_payload(val: object, dicts: List[Dict[str, object]], texts: List[str], depth: int = 0) -> None:  # noqa: OBJECT_OK
    if depth > 5 or val is None: return
    if isinstance(val, str):
        if not (s := val.strip()): return
        if s.startswith(("{", "[")):
            try:
                if isinstance((parsed := json.loads(s)), (dict, list)): _collect_payload(parsed, dicts, texts, depth + 1); return
            except ValueError: pass
        texts.append(s)
    elif isinstance(val, list):
        for item in val: _collect_payload(item, dicts, texts, depth + 1)
    elif isinstance(val, dict):
        dicts.append(val)
        for key in _UNWRAP_KEYS:
            if val.get(key) is not None: _collect_payload(val[key], dicts, texts, depth + 1)


def _unpack_args_payload(args: Mapping[str, str]) -> Tuple[List[Dict[str, object]], List[str]]:  # noqa: OBJECT_OK
    dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    texts: List[str] = []
    for key in _PAYLOAD_ARG_KEYS:
        if raw := str(args.get(key) or "").strip(): _collect_payload(raw, dicts, texts)
    return dicts, texts


def detect_workflow_failure(args: Mapping[str, str], raw_err: str = "") -> str:
    """Detect terminal workflow failure from explicit error, structured payload/exitCode, or result text."""
    if (raw_err or "").strip(): return raw_err.strip()
    dicts, texts = _unpack_args_payload(args)
    for d in dicts:
        bad_ec = next((ec for k in _EXIT_CODE_KEYS if k in d and (ec := _parse_exit_code(d[k])) is not None and ec != 0), None)
        if (any(d.get(k) is True for k in ("isError", "is_error", "errored")) or any(d.get(k) is False for k in ("ok", "success", "passed"))
                or _has_truthy_error(d.get("error")) or str(d.get("status") or "").strip().lower() in _FAIL_STATUSES or bad_ec is not None):
            msg = next((str(d[k]).strip() for k in ("error", "reason", "message", "detail", "stderr") if isinstance(d.get(k), str) and str(d[k]).strip()), "")
            return msg or (f"exitCode {bad_ec}" if bad_ec is not None else "workflow failed")
    return next((t for t in texts if _FAIL_RESULT_RE.search(t)), "")


def is_background_workflow_launch(args: Mapping[str, str]) -> bool:
    """Return True when `PostToolUse(run_workflow)` observed an async background launch rather than completion."""
    dicts, texts = _unpack_args_payload(args)
    for d in dicts:
        if (str(d.get("status") or "").strip().lower() in _TERM_STATUSES
                or any(d.get(k) is True for k in ("ended", "done", "completed", "isError", "is_error", "errored"))
                or any(d.get(k) is False for k in ("ok", "success", "passed"))
                or _has_truthy_error(d.get("error")) or any(_parse_exit_code(d[k]) is not None for k in _EXIT_CODE_KEYS if k in d)):
            return False
    if any(_TERM_RESULT_RE.search(t) for t in texts): return False
    if any(any(d.get(k) is True for k in ("pending", "stillRunning", "background")) or str(d.get("status") or "").strip().lower() in _BG_STATUSES for d in dicts):
        return True
    return any(_BG_RESULT_RE.search(t) for t in texts)


def workflow_identity(args: Mapping[str, str]) -> str:
    """Return collision-resistant SHA-256 identity key independent of ASCII display slug."""
    desc, sp = str(args.get("Description") or "").strip(), str(args.get("ScriptPath") or "").strip()
    if not desc and not sp: return "wf-run"
    return hashlib.sha256(f"{desc}\x00{sp}".encode("utf-8", errors="replace")).hexdigest()[:16]


def workflow_node_id(args: Mapping[str, str]) -> str:
    """Derive a valid, redacted base node id for a live native `run_workflow` call."""
    raw = str(args.get("Description") or "").strip() or (os.path.splitext(os.path.basename(str(args.get("ScriptPath"))))[0] if args.get("ScriptPath") else "")
    if not raw: return "wf-run"
    safe = _redact_text(raw, limit=60, fallback="")
    slug = _NODE_SLUG_RE.sub("-", safe.lower()).strip("-_")[:40]
    return f"wf-{slug}" if slug else f"wf-{workflow_identity(args)[:8]}"


def _matches_wf_node(nid: str, ent: Mapping[str, object], ident: str, base_id: str) -> bool:  # noqa: OBJECT_OK
    wb = str(ent.get("workflow_base") or "").strip()
    return (wb in (ident, base_id)) if wb else (nid == base_id)


def find_running_workflow_node_id(nodes: Mapping[str, object], base_id: str, *, ident: str = "") -> str:  # noqa: OBJECT_OK
    """Return the latest running `source='workflow'` node id matching `ident`/`base_id`, or ''."""
    eff_ident = ident or base_id
    running = [(str(e.get("updated_at") or e.get("started_at") or ""), str(nid)) for nid, e in nodes.items() if isinstance(e, Mapping) and e.get("source") == "workflow" and str(e.get("status") or "").lower() == "running" and _matches_wf_node(str(nid), e, eff_ident, base_id)]
    return max(running)[1] if running else ""


def allocate_workflow_node_id(nodes: Mapping[str, object], base_id: str) -> str:  # noqa: OBJECT_OK
    """Strictly return an unoccupied workflow node id (never returns any existing key in `nodes`)."""
    for idx in range(1, len(nodes) + 3):
        cand = base_id if idx == 1 else f"{base_id[:72]}-{idx}"
        if cand not in nodes: return cand
    return f"{base_id[:64]}-{len(nodes) + 3}"


def merge_prev_live_nodes(prev_nodes: Mapping[str, object], mnodes: JsonMap, rem_map: Mapping[str, str], same_key: bool, target_key: str = "", target_synthetic: bool = False) -> None:  # noqa: OBJECT_OK
    """Two-pass merge preserving live swarm/workflow nodes across DAG switches without clobbering siblings."""
    eligible: List[Tuple[str, JsonMap, bool]] = []
    for nid, pnode in prev_nodes.items():
        if not isinstance(pnode, dict) or pnode.get("source") not in ("swarm", "workflow"): continue
        is_run = str(pnode.get("status") or "").lower() == "running"
        if not same_key and not is_run: continue
        del_ts = rem_map.get(str(nid))
        if del_ts and str(pnode.get("created_at") or "") <= del_ts: continue
        entry = dict(pnode)
        if pnode.get("source") == "workflow" and is_run and pnode.get("owner_synthetic") and target_key and not target_synthetic:
            entry["owner_key"], entry["owner_synthetic"] = target_key, False
        eligible.append((str(nid), entry, is_run))
    collisions: List[Tuple[str, JsonMap]] = []
    for nid, pnode, is_run in eligible:
        if nid not in mnodes: mnodes[nid] = pnode
        elif pnode.get("source") == "workflow" and is_run and isinstance(mnodes.get(nid), dict) and mnodes[nid].get("source") != "workflow":
            collisions.append((nid, pnode))
    for nid, pnode in collisions: mnodes[allocate_workflow_node_id(mnodes, nid)] = pnode


def ensure_workflow_running(doc: JsonMap, args: Mapping[str, str], now: str, *, kind: str = "running", reuse_running: bool = False) -> str:
    """Ensure a collision-safe `source='workflow'` node is running in `doc` with fresh focus/activity metadata."""
    desc, base_id, ident = safe_workflow_desc(args), workflow_node_id(args), workflow_identity(args)
    nodes = doc.setdefault("nodes", {}) if isinstance(doc.get("nodes"), dict) else {}
    doc["nodes"] = nodes
    matched = find_running_workflow_node_id(nodes, base_id, ident=ident) if reuse_running else ""
    if matched and isinstance(nodes.get(matched), dict): nid = matched; nodes[nid]["updated_at"] = now
    else:
        nid = allocate_workflow_node_id(nodes, base_id)
        prev_gen = max((_pos_int(e.get("generation")) for k, e in nodes.items() if isinstance(e, Mapping) and e.get("source") == "workflow" and _matches_wf_node(str(k), e, ident, base_id)), default=0)
        orch.add_dynamic_node(doc, nid, route="workflow", mode="agent", status="running", source="workflow", allow_overwrite=False)
        phases, pmeta = __import__("omo_workspace_scan").parse_workflow_phases(dict(args))
        if isinstance(doc["nodes"].get(nid), dict):
            doc["nodes"][nid].update({"generation": prev_gen + 1, "workflow_base": ident, "label": desc, "owner_key": str(doc.get("key") or ""), "owner_synthetic": bool(doc.get("synthetic")), "wf_phases": phases, "wf_phase_meta": pmeta, "wf_started_ts": __import__("time").time()})
    if str(doc.get("status") or "").strip().lower() in _INELIGIBLE_STATUSES: doc["status"] = ""
    prev_act = doc.get("activity") if isinstance(doc.get("activity"), dict) else {}
    doc["phase"], doc["updated_at"], doc["focus_hint"] = f"running: {desc}", now, {"target_node": nid, "kind": kind, "by": "run_workflow"}
    doc["activity"] = {"phase": doc["phase"], "tool": "run_workflow", "since": str(prev_act.get("since") or now), "last_at": now}
    return nid


def prepare_bg_workflow_doc(doc: JsonMap, conv_id: str, args: Mapping[str, str], now: str) -> JsonMap:
    """Reset stale terminal docs if idle, preserving `seen_wf_ids`, and ensure the running workflow node exists."""
    desc = safe_workflow_desc(args)
    has_run = any(isinstance(e, dict) and str(e.get("status") or "").lower() == "running" for e in (doc.get("nodes") or {}).values())
    if str(doc.get("status") or "").strip().lower() in (_INELIGIBLE_STATUSES | {"completed", "failed"}) and not has_run:
        seen = list(doc["seen_wf_ids"])[-32:] if isinstance(doc.get("seen_wf_ids"), list) else []
        doc = {"key": f"workflow-{conv_id[:8]}", "name": desc, "conv_id": conv_id, "kind": "dag", "synthetic": True, "created_at": now, "updated_at": now, "nodes": {}, "board_tail": [], **({"seen_wf_ids": seen} if seen else {})}
    ensure_workflow_running(doc, args, now, kind="running", reuse_running=True)
    return doc


def _matching_running_wf(doc: Mapping[str, object], args: Mapping[str, str]) -> Tuple[List[Tuple[str, JsonMap]], List[Tuple[str, JsonMap]]]:  # noqa: OBJECT_OK
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
    wf_run = [(nid, ent) for nid, ent in nodes.items() if isinstance(ent, dict) and ent.get("source") == "workflow" and str(ent.get("status") or "").lower() == "running"]
    base_id, ident = workflow_node_id(args), workflow_identity(args)
    has_desc = bool(str(args.get("Description") or "").strip() or str(args.get("ScriptPath") or "").strip())
    matches = [(nid, ent) for nid, ent in wf_run if _matches_wf_node(nid, ent, ident, base_id)]
    if not matches and not has_desc and len(wf_run) == 1: matches = list(wf_run)
    matches.sort(key=lambda item: (str(item[1].get("started_at") or item[1].get("updated_at") or ""), item[0]))
    return wf_run, matches


def check_workflow_completion_gate(doc: Mapping[str, object], args: Mapping[str, str]) -> str:  # noqa: OBJECT_OK
    """Return 'matched', 'matched_other_dag', 'unmatched', or 'none' for `source='workflow'` scoping."""
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
    wf_run, matches = _matching_running_wf(doc, args)
    if wf_run:
        if not matches: return "unmatched"
        ok, dk = str(matches[0][1].get("owner_key") or ""), str(doc.get("key") or "")
        return "matched_other_dag" if (ok and dk and ok != dk and not bool(matches[0][1].get("owner_synthetic"))) else "matched"
    seen = doc.get("seen_wf_ids") if isinstance(doc.get("seen_wf_ids"), list) else []
    if workflow_identity(args) in seen or any(isinstance(e, dict) and e.get("source") == "workflow" for e in nodes.values()): return "unmatched"
    return "none"


def _surface_base() -> str: return os.environ.get("OMO_SURFACE_BASE", "").strip() or __import__("hook_state").SURFACE_BASE


def sync_active_workflow_registry(conv_id: str, doc: Mapping[str, object], *, errored: bool = False) -> None:  # noqa: OBJECT_OK
    """Reconcile `_active_workflows.json` directly from locked `doc` state, restoring per-workflow metadata."""
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), Mapping) else {}
    running = [(str(ent.get("updated_at") or ent.get("started_at") or ""), str(nid), ent) for nid, ent in nodes.items() if isinstance(ent, Mapping) and ent.get("source") == "workflow" and str(ent.get("status") or "").lower() == "running"]
    ws, base = __import__("omo_workspace_scan"), _surface_base()
    if running:
        _, nid, ent = max(running)
        ws.update_workflow_state(base, conv_id, str(ent.get("label") or nid), phases=ent.get("wf_phases"), status="running", phase_meta=ent.get("wf_phase_meta"), started_at=ent.get("wf_started_ts"))
    else: ws.update_workflow_state(base, conv_id, "", status=("failed" if (errored or str(doc.get("status") or "").lower() == "failed") else "completed"))


def _record_seen_wf(doc: JsonMap, ident: str) -> None:
    if not ident: return
    seen = [str(x) for x in (doc.get("seen_wf_ids") or []) if str(x) and str(x) != ident] if isinstance(doc.get("seen_wf_ids"), list) else []
    doc["seen_wf_ids"] = (seen + [ident])[-32:]


def retire_other_dag_workflow(doc: JsonMap, args: Mapping[str, str], now: str, *, errored: bool = False) -> bool:
    """Drop a retired workflow owned by an earlier DAG without contaminating the active DAG's status/board/activity."""
    _, matches = _matching_running_wf(doc, args)
    if not matches or not isinstance(doc.get("nodes"), dict): return False
    nid, ent = matches[0]; _record_seen_wf(doc, str(ent.get("workflow_base") or workflow_identity(args)))
    doc["nodes"].pop(nid, None)
    if not doc["nodes"]: doc["status"], doc["phase"] = "pending", ""
    doc["updated_at"] = now; orch.enrich_run_doc(doc); return True


def finish_workflow_nodes(doc: JsonMap, desc: str, args: Mapping[str, str], now: str, *, errored: bool = False, error_msg: str = "") -> Optional[str]:
    """Complete/fail only the matching running `source='workflow'` node; return node id, '' on no-op, or None for legacy fallback."""
    if str(doc.get("status") or "").strip().lower() in _INELIGIBLE_STATUSES or doc.get("budget_exceeded") is True: return ""
    nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
    wf_run, matches = _matching_running_wf(doc, args)
    if not wf_run: return "" if (errored or any(isinstance(e, dict) and e.get("source") == "workflow" for e in nodes.values())) else None
    if not matches: return ""
    safe_d, (nid, ent) = safe_workflow_desc(args), matches[0]; _record_seen_wf(doc, str(ent.get("workflow_base") or workflow_identity(args)))
    ent["status"], ent["completed_at"], ent["updated_at"] = ("failed" if errored else "completed"), now, now
    if errored and error_msg: ent["error"] = _redact_text(error_msg, limit=240, fallback="workflow failed (redacted)")
    rem_run = [k for k, e in nodes.items() if isinstance(e, dict) and str(e.get("status") or "").lower() == "running"]
    if errored: doc["phase"], doc["focus_hint"] = f"failed: {safe_d}", {"target_node": nid, "kind": "failed", "by": "run_workflow"}
    else: doc["phase"], doc["focus_hint"] = (f"completed: {safe_d}" if not rem_run else f"running ({len(rem_run)} active)"), {"target_node": ("" if rem_run else nid), "kind": ("running" if rem_run else "completed"), "by": "run_workflow"}
    orch.append_board_event(doc, "coordinator", f"workflow {'failed' if errored else 'finished'}: {safe_d}", kind="system")
    doc["updated_at"] = now; orch.enrich_run_doc(doc); return nid


def mirror_workflow_start(conv_id: str, args: Mapping[str, str]) -> Optional[str]:
    """Mirror a live `running` node into `orchestration.json` during `PreToolUse(run_workflow)`."""
    cid, path = str(conv_id or "").strip(), orch.surface_orchestration_path(str(conv_id or "").strip())
    if not path or not orch.acquire_lock_dir(path + ".lock"): return None
    try:
        prev_status, prev = orch.read_prev_mirror_checked(path)
        if prev_status == "error": return None
        now, desc = utc_now(), safe_workflow_desc(args)
        if prev is not None and isinstance(prev.get("nodes"), dict) and str(prev.get("status") or "").strip().lower() in ("running", "paused", "pending"):
            doc: JsonMap = dict(prev, nodes=dict(prev.get("nodes") or {}))
        else:
            doc = {"key": f"workflow-{cid[:8]}", "name": desc, "conv_id": cid, "kind": "dag", "synthetic": True, "created_at": now, "updated_at": now, "nodes": {}, "board_tail": [], **({"seen_wf_ids": list(prev["seen_wf_ids"])[-32:]} if isinstance(prev, dict) and isinstance(prev.get("seen_wf_ids"), list) else {})}
        ensure_workflow_running(doc, args, now, kind="started", reuse_running=False)
        if (out := orch.mirror_orchestration(doc, merge_existing=False, locked=True, prev_doc=prev)): sync_active_workflow_registry(cid, doc)
        return out
    finally: orch.release_lock_dir(path + ".lock")
