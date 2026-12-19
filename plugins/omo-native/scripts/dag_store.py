#!/usr/bin/env python3
"""Native Antigravity DAG cache, run journal, and saved-workflow library.

Importable from `run_workflow` Python scripts via `DagCache` and runnable as a
CLI for saving/inspecting reusable DAG definitions under `<cwd>/.omo/dags/`.
"""
import argparse
import datetime
import hashlib
import json
import os
import re
import sys

class DagStoreError(Exception):
    """Raised when a DAG cache or library operation fails."""


def _utc_now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _safe_name(value):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "default").strip())
    cleaned = cleaned.strip("._") or "default"
    return cleaned[:120]


def _atomic_write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _atomic_write_json(path, data):
    _atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def _read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


class DagCache:
    """Fingerprint-addressed node cache and run journal for `run_workflow` DAGs."""

    def __init__(self, key, cwd=None, name=None, conv_id=None):
        import omo_workspace_scan as ws_scan  # noqa: PLC0415

        self.key = str(key or "default")
        raw_cwd = os.path.abspath(cwd or os.getcwd())
        resolved = ws_scan.resolve_omo_root(raw_cwd) if not os.path.isdir(os.path.join(raw_cwd, ".omo")) else raw_cwd
        self.cwd = resolved if os.path.isdir(os.path.join(resolved, ".omo")) else raw_cwd
        self.name = name or self.key
        self.conv_id = str(conv_id or os.environ.get("AGY_CONVERSATION_ID") or os.environ.get("OMO_CONVERSATION_ID") or "").strip()
        self.base_dir = os.path.join(self.cwd, ".omo", "dags")
        self.runs_dir = os.path.join(self.base_dir, "runs")
        self.path = os.path.join(self.runs_dir, f"{_safe_name(self.key)}.json")
        self._data = self._load_or_init()

    def _load_or_init(self):
        if os.path.isfile(self.path):
            try:
                data = _read_json(self.path)
                if isinstance(data, dict) and isinstance(data.get("nodes"), dict):
                    if self.name and not data.get("name"):
                        data["name"] = self.name
                    if self.conv_id and not data.get("conv_id"):
                        data["conv_id"] = self.conv_id
                    return data
            except (OSError, json.JSONDecodeError) as exc:
                sys.stderr.write(f"dag_store cache init fallback ({self.path}): {exc}\n")
        now = _utc_now()
        data = {"key": self.key, "name": self.name, "created_at": now, "updated_at": now, "nodes": {}, **({"conv_id": self.conv_id} if self.conv_id else {})}
        _atomic_write_json(self.path, data)
        return data

    def _reload(self):
        if os.path.isfile(self.path):
            try:
                data = _read_json(self.path)
                if isinstance(data, dict) and isinstance(data.get("nodes"), dict):
                    self._data = data
            except (OSError, json.JSONDecodeError) as exc:
                sys.stderr.write(f"dag_store cache reload skipped ({self.path}): {exc}\n")

    def _save(self):
        self._data["updated_at"] = _utc_now()
        _atomic_write_json(self.path, self._data)

    @staticmethod
    def fingerprint(prompt, type_name="self", model="inherit", deps=None):
        """Return a deterministic SHA-256 prefix for a node definition."""
        payload = {"prompt": str(prompt or ""), "type_name": str(type_name or "self"), "model": str(model or "inherit"), "deps": deps if deps is not None else []}
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]

    def get(self, node_id, fingerprint):
        """Return `(True, result)` on completed fingerprint hit, else `(False, None)`."""
        self._reload()
        entry = (self._data.get("nodes") or {}).get(str(node_id))
        if not isinstance(entry, dict):
            return False, None
        if entry.get("status") == "completed" and entry.get("fingerprint") == fingerprint:
            return True, entry.get("result")
        return False, None

    def declare_nodes(self, specs):
        """Pre-register planned pending nodes without overwriting existing states."""
        self._reload()
        nodes, changed = self._data.setdefault("nodes", {}), False
        items = specs.items() if isinstance(specs, dict) else ((s.get("id"), s) for s in specs if isinstance(s, dict))
        for nid, meta in items:
            if not nid or str(nid) in nodes:
                continue
            entry = {"status": "pending", "route": str(meta.get("route") or ""), "model": str(meta.get("model") or ""), "wave": meta.get("wave"), "created_at": _utc_now()}
            if isinstance(meta.get("deps"), list):
                entry["deps"] = [str(d) for d in meta["deps"]]
            nodes[str(nid)], changed = entry, True
        if changed:
            self._save()

    def mark_running(self, node_id, route="", model="", wave=None, deps=None):
        """Record a node as actively `running` with `started_at` timestamp."""
        self._reload()
        nodes = self._data.setdefault("nodes", {})
        prev = nodes.get(str(node_id)) if isinstance(nodes.get(str(node_id)), dict) else {}
        now = _utc_now()
        entry = {**prev, "status": "running", "route": str(route or prev.get("route") or ""), "model": str(model or prev.get("model") or ""), "wave": prev.get("wave") if wave is None else wave, "started_at": now, "updated_at": now}
        if deps is not None:
            entry["deps"] = [str(d) for d in deps]
        nodes[str(node_id)] = entry
        self._save()
        return entry

    def set(self, node_id, fingerprint, result, status="completed", error=None, route=None, model=None, wave=None, deps=None):
        """Persist a node's execution outcome atomically."""
        self._reload()
        nodes = self._data.setdefault("nodes", {})
        prev = nodes.get(str(node_id)) if isinstance(nodes.get(str(node_id)), dict) else {}
        now = _utc_now()
        entry = {"status": str(status), "fingerprint": str(fingerprint), "result": result, "error": error, "route": str(route if route is not None else prev.get("route") or ""), "model": str(model if model is not None else prev.get("model") or ""), "wave": prev.get("wave") if wave is None else wave, "completed_at": now, "updated_at": now}
        eff_deps = [str(d) for d in deps] if deps is not None else prev.get("deps")
        if isinstance(eff_deps, list):
            entry["deps"] = eff_deps
        if prev.get("started_at"):
            entry["started_at"] = prev["started_at"]
        nodes[str(node_id)] = entry
        self._save()
        return entry

    def invalidate(self, node_ids=None, failed_only=False):
        """Remove cached entries matching `node_ids` and/or `failed_only`."""
        self._reload()
        nodes = self._data.get("nodes") or {}
        target_set = {str(n) for n in node_ids} if node_ids else None
        removed = []
        for nid in list(nodes.keys()):
            if target_set is not None and nid not in target_set:
                continue
            if failed_only and (nodes[nid] or {}).get("status") == "completed":
                continue
            nodes.pop(nid, None)
            removed.append(nid)
        if removed:
            self._save()
        return removed

    def summary(self):
        """Return status counts and full node records for this run."""
        self._reload()
        nodes = self._data.get("nodes") or {}
        counts = {"completed": 0, "running": 0, "failed": 0, "skipped": 0, "other": 0}
        for entry in nodes.values():
            st = (entry or {}).get("status", "other")
            counts[st if st in counts else "other"] += 1
        return {
            "key": self._data.get("key", self.key), "name": self._data.get("name", self.name),
            "path": self.path, "created_at": self._data.get("created_at"),
            "updated_at": self._data.get("updated_at"), "counts": counts, "nodes": nodes,
        }


def _library_dir(cwd):
    return os.path.join(os.path.abspath(cwd or os.getcwd()), ".omo", "dags", "library")


def cmd_save(args):
    lib = _library_dir(args.cwd)
    safe = _safe_name(args.name)
    src = os.path.abspath(args.script)
    if not os.path.isfile(src):
        raise FileNotFoundError(f"Script not found: {src}")
    with open(src, "r", encoding="utf-8") as f:
        code = f.read()
    script_dest, meta_dest = os.path.join(lib, f"{safe}.py"), os.path.join(lib, f"{safe}.json")
    _atomic_write_text(script_dest, code)
    meta = {"name": args.name, "safe_name": safe, "description": args.description or "", "script_path": script_dest, "saved_at": _utc_now()}
    _atomic_write_json(meta_dest, meta)
    return meta


def cmd_list(args):
    lib = _library_dir(args.cwd)
    items = []
    if os.path.isdir(lib):
        for fname in sorted(os.listdir(lib)):
            if fname.endswith(".json"):
                try:
                    items.append(_read_json(os.path.join(lib, fname)))
                except (OSError, json.JSONDecodeError):
                    continue
    return {"library_dir": lib, "dags": items}


def cmd_show(args):
    lib = _library_dir(args.cwd)
    safe = _safe_name(args.name)
    meta_path = os.path.join(lib, f"{safe}.json")
    script_path = os.path.join(lib, f"{safe}.py")
    if not os.path.isfile(meta_path) and not os.path.isfile(script_path):
        raise FileNotFoundError(f"Saved DAG '{args.name}' not found in {lib}")
    meta = _read_json(meta_path) if os.path.isfile(meta_path) else {"name": args.name, "script_path": script_path}
    if os.path.isfile(script_path):
        with open(script_path, "r", encoding="utf-8") as f:
            meta["script"] = f.read()
    return meta


def main() -> int:
    parser = argparse.ArgumentParser(description="Run agy DAGs; inspect the DAG cache and script library.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, flags in (
        ("save", "name script"), ("list", ""), ("show", "name"), ("run", "file"),
        ("run-init", "key"), ("node-check", "key id fingerprint"), ("status", "key"),
        ("node-set", "key id fingerprint"), ("invalidate", "key"),
    ):
        cmd = sub.add_parser(name)
        cmd.add_argument("--cwd", default=os.getcwd())
        for flag in flags.split():
            cmd.add_argument("--" + flag, required=True)
        if name == "save":
            cmd.add_argument("--description", default="")
        elif name == "run":
            cmd.add_argument("--timeout", type=int, default=540)
        elif name == "run-init":
            cmd.add_argument("--name")
        elif name == "node-set":
            cmd.add_argument("--status", required=True, choices=("completed", "failed", "skipped"))
            cmd.add_argument("--result-json", default="null")
            cmd.add_argument("--error")
        elif name == "invalidate":
            cmd.add_argument("--nodes")
            cmd.add_argument("--failed-only", action="store_true")
    args = parser.parse_args()
    library = {"save": cmd_save, "list": cmd_list, "show": cmd_show}
    try:
        if args.command == "run":
            from dag_run import launch
            result = launch(args.file, args.cwd, args.timeout)
        elif args.command in library:
            result = library[args.command](args)
        else:
            cache = DagCache(args.key, cwd=args.cwd, name=getattr(args, "name", None))
            result = cache.summary() if args.command in ("status", "run-init") else None
            if args.command == "node-check":
                hit, value = cache.get(args.id, args.fingerprint)
                result = {"hit": hit, "id": args.id, "fingerprint": args.fingerprint, "result": value}
            if args.command == "node-set":
                entry = cache.set(args.id, args.fingerprint, json.loads(args.result_json), status=args.status, error=args.error)
                result = {"id": args.id, "entry": entry}
            if args.command == "invalidate":
                ids = [n.strip() for n in args.nodes.split(",") if n.strip()] if args.nodes else None
                result = {"removed": cache.invalidate(ids, args.failed_only), "summary": cache.summary()}
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (DagStoreError, OSError, json.JSONDecodeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    sys.modules["dag_store"] = sys.modules[__name__]
    sys.exit(main())
