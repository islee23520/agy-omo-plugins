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
import shutil
import sys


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

    def __init__(self, key, cwd=None, name=None):
        self.key = str(key or "default")
        self.cwd = os.path.abspath(cwd or os.getcwd())
        self.name = name or self.key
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
                    return data
            except Exception:
                pass
        now = _utc_now()
        data = {
            "key": self.key,
            "name": self.name,
            "created_at": now,
            "updated_at": now,
            "nodes": {},
        }
        _atomic_write_json(self.path, data)
        return data

    def _reload(self):
        if os.path.isfile(self.path):
            try:
                data = _read_json(self.path)
                if isinstance(data, dict) and isinstance(data.get("nodes"), dict):
                    self._data = data
            except Exception:
                pass

    def _save(self):
        self._data["updated_at"] = _utc_now()
        _atomic_write_json(self.path, self._data)

    @staticmethod
    def fingerprint(prompt, type_name="self", model="inherit", deps=None):
        """Return a deterministic SHA-256 prefix for a node definition."""
        payload = {
            "prompt": str(prompt or ""),
            "type_name": str(type_name or "self"),
            "model": str(model or "inherit"),
            "deps": deps if deps is not None else [],
        }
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

    def set(self, node_id, fingerprint, result, status="completed", error=None):
        """Persist a node's execution outcome atomically."""
        self._reload()
        nodes = self._data.setdefault("nodes", {})
        nodes[str(node_id)] = {
            "status": str(status),
            "fingerprint": str(fingerprint),
            "result": result,
            "error": error,
            "updated_at": _utc_now(),
        }
        self._save()
        return nodes[str(node_id)]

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
        counts = {"completed": 0, "failed": 0, "skipped": 0, "other": 0}
        for entry in nodes.values():
            st = (entry or {}).get("status", "other")
            if st in counts:
                counts[st] += 1
            else:
                counts["other"] += 1
        return {
            "key": self._data.get("key", self.key),
            "name": self._data.get("name", self.name),
            "path": self.path,
            "created_at": self._data.get("created_at"),
            "updated_at": self._data.get("updated_at"),
            "counts": counts,
            "nodes": nodes,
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
    script_dest = os.path.join(lib, f"{safe}.py")
    meta_dest = os.path.join(lib, f"{safe}.json")
    _atomic_write_text(script_dest, code)
    meta = {
        "name": args.name,
        "safe_name": safe,
        "description": args.description or "",
        "script_path": script_dest,
        "saved_at": _utc_now(),
    }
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
                except Exception:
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


def main():
    parser = argparse.ArgumentParser(description="Native agy DAG cache and library CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_save = sub.add_parser("save")
    p_save.add_argument("--name", required=True)
    p_save.add_argument("--script", required=True)
    p_save.add_argument("--description", default="")
    p_save.add_argument("--cwd", default=None)

    p_list = sub.add_parser("list")
    p_list.add_argument("--cwd", default=None)

    p_show = sub.add_parser("show")
    p_show.add_argument("--name", required=True)
    p_show.add_argument("--cwd", default=None)

    p_init = sub.add_parser("run-init")
    p_init.add_argument("--key", required=True)
    p_init.add_argument("--name", default=None)
    p_init.add_argument("--cwd", default=None)

    p_chk = sub.add_parser("node-check")
    p_chk.add_argument("--key", required=True)
    p_chk.add_argument("--id", required=True)
    p_chk.add_argument("--fingerprint", required=True)
    p_chk.add_argument("--cwd", default=None)

    p_set = sub.add_parser("node-set")
    p_set.add_argument("--key", required=True)
    p_set.add_argument("--id", required=True)
    p_set.add_argument("--fingerprint", required=True)
    p_set.add_argument("--status", required=True, choices=["completed", "failed", "skipped"])
    p_set.add_argument("--result-json", default="null")
    p_set.add_argument("--error", default=None)
    p_set.add_argument("--cwd", default=None)

    p_inv = sub.add_parser("invalidate")
    p_inv.add_argument("--key", required=True)
    p_inv.add_argument("--nodes", default=None)
    p_inv.add_argument("--failed-only", action="store_true")
    p_inv.add_argument("--cwd", default=None)

    p_st = sub.add_parser("status")
    p_st.add_argument("--key", required=True)
    p_st.add_argument("--cwd", default=None)

    args = parser.parse_args()
    try:
        if args.command == "save":
            out = cmd_save(args)
        elif args.command == "list":
            out = cmd_list(args)
        elif args.command == "show":
            out = cmd_show(args)
        elif args.command == "run-init":
            cache = DagCache(args.key, cwd=args.cwd, name=args.name)
            out = cache.summary()
        elif args.command == "node-check":
            cache = DagCache(args.key, cwd=args.cwd)
            hit, res = cache.get(args.id, args.fingerprint)
            out = {"hit": hit, "id": args.id, "fingerprint": args.fingerprint, "result": res}
        elif args.command == "node-set":
            cache = DagCache(args.key, cwd=args.cwd)
            parsed_result = json.loads(args.result_json)
            entry = cache.set(args.id, args.fingerprint, parsed_result, status=args.status, error=args.error)
            out = {"id": args.id, "entry": entry}
        elif args.command == "invalidate":
            cache = DagCache(args.key, cwd=args.cwd)
            nodes = [n.strip() for n in args.nodes.split(",") if n.strip()] if args.nodes else None
            removed = cache.invalidate(node_ids=nodes, failed_only=args.failed_only)
            out = {"removed": removed, "summary": cache.summary()}
        elif args.command == "status":
            cache = DagCache(args.key, cwd=args.cwd)
            out = cache.summary()
        else:
            raise ValueError(f"Unknown command: {args.command}")
        print(json.dumps(out, ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
