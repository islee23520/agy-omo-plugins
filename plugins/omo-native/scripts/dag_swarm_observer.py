#!/usr/bin/env python3
"""PostToolUse observer projecting native `swarm`, `post_message`, and `run_workflow` into `orchestration.json`."""
from __future__ import annotations

import json
import os
from typing import List, Mapping, Optional, Tuple

import dag_orchestration as orch
from dag_orchestration import JsonMap, MAX_SWARM_BATCH, _VALID_ID_RE, utc_now


def _load_surface_doc(path: str, conv_id: str, default_kind: str = "swarm") -> Optional[JsonMap]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict) and isinstance(loaded.get("nodes"), dict):
            return loaded
    except (FileNotFoundError, ValueError):
        loaded = None
    except OSError:
        return None
    now = utc_now()
    name = "Live Swarm" if default_kind == "swarm" else "Live Workflow"
    return {"key": f"{default_kind}-{conv_id[:8]}", "name": name, "conv_id": conv_id, "kind": default_kind, "created_at": now, "updated_at": now, "nodes": {}, "board_tail": []}


def _swarm_batch_names(name: str, args: Mapping[str, str]) -> List[str]:
    cnt = 1
    if str(args.get("tasks_json") or "").strip():
        try:
            parsed = json.loads(args["tasks_json"])
            if isinstance(parsed, list) and parsed:
                cnt = len(parsed)
        except ValueError:
            cnt = 1
    elif str(args.get("n") or "").isdigit() and int(args["n"]) > 1:
        cnt = int(args["n"])
    cnt = max(1, min(cnt, MAX_SWARM_BATCH))
    return [f"{name}-{i}" for i in range(1, cnt + 1)] if cnt > 1 else [name]


def _is_swarm_owned(entry: object) -> bool:  # noqa: OBJECT_OK
    return isinstance(entry, dict) and entry.get("source") == "swarm"


def _resolve_channel(args: Mapping[str, str]) -> str:
    direct = str(args.get("channel") or "").strip()
    if direct:
        return direct
    if str(args.get("channels_json") or "").strip():
        try:
            parsed = json.loads(args["channels_json"])
            if isinstance(parsed, list):
                first = next((str(c).strip() for c in parsed if str(c).strip()), "")
                if first:
                    return first
        except ValueError:
            return "#default"
    return "#default"


def _handle_swarm(doc: JsonMap, args: Mapping[str, str]) -> bool:
    act, name = str(args.get("action") or "").strip().lower(), str(args.get("name") or "").strip()
    ch = _resolve_channel(args)
    if act == "title" and args.get("title"):
        doc["name"] = doc["phase"] = str(args["title"]).strip()[:80]
        orch.append_board_event(doc, "coordinator", f"swarm titled: {doc['name']}", channel=ch, kind="system")
        return True
    if act == "add" and _VALID_ID_RE.match(name):
        nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
        ver = [k for k in nodes if "verifier" not in k] if "verifier" in name.lower() else None
        fk = str(args.get("fork") or "").strip() or None
        mutated = False
        for nm in _swarm_batch_names(name, args):
            existing = nodes.get(nm)
            if existing is not None and not _is_swarm_owned(existing):
                continue
            orch.add_dynamic_node(doc, nm, route="swarm", model=str(args.get("model") or ""), mode="swarm_group", channel=ch, fork_of=fk, verifier_for=ver, status="running", source="swarm", allow_overwrite=True)
            mutated = True
        return mutated
    if act in ("model", "kill") and name:
        nodes = doc.get("nodes") if isinstance(doc.get("nodes"), dict) else {}
        cands = list(nodes.keys()) if (act == "model" and name == "all") else [k for k in nodes if k == name or (k.startswith(name + "-") and k[len(name) + 1 :].isdigit())]
        targets = [k for k in cands if _is_swarm_owned(nodes.get(k))]
        for k in targets:
            ent = nodes[k]
            ent["updated_at"] = utc_now()
            if act == "model":
                ent["model"] = str(args.get("model") or "")
            else:
                ent["status"], ent["completed_at"] = "completed", ent["updated_at"]
        if targets:
            msg = f"switched {name} model -> {args.get('model') or 'default'}" if act == "model" else f"closed worker {name}"
            orch.append_board_event(doc, "coordinator", msg, channel=ch, kind="system")
        return bool(targets)
    return False


def observe_tool_event(inp: object) -> Optional[str]:  # noqa: OBJECT_OK
    """Project live native `swarm`, `post_message`, and `run_workflow` calls into `orchestration.json`."""
    tool = str(getattr(inp, "tool_name", "") or "")
    if getattr(inp, "error", "") or tool not in ("swarm", "post_message", "run_workflow"):
        return None
    conv_id = str(getattr(inp, "conv_id", "") or "").strip()
    path = orch.surface_orchestration_path(conv_id)
    if not path:
        return None
    args = getattr(inp, "args", {}) or {}
    lock_path = path + ".lock"
    if not orch.acquire_lock_dir(lock_path):
        return None
    try:
        doc = _load_surface_doc(path, conv_id, default_kind=("dag" if tool == "run_workflow" else "swarm"))
        if doc is None:
            return None
        if tool == "swarm":
            if not _handle_swarm(doc, args):
                return None
        elif tool == "post_message":
            msg = next((str(args.get(k) or "").strip() for k in ("text", "message", "Message", "content") if str(args.get(k) or "").strip()), "")
            if not msg:
                return None
            orch.append_board_event(doc, "coordinator", msg, channel=_resolve_channel(args), kind=("mention" if "@" in msg else "post"))
        else:
            desc = str(args.get("Description") or "workflow").strip()[:80]
            doc["phase"] = f"completed: {desc}"
            if not doc.get("nodes"):
                doc["status"] = "completed"
            orch.append_board_event(doc, "coordinator", f"workflow finished: {desc}", kind="system")
        doc["updated_at"] = utc_now()
        return orch.mirror_orchestration(doc, merge_existing=False, locked=True)
    finally:
        orch.release_lock_dir(lock_path)
