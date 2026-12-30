#!/usr/bin/env python3
"""Snapshot backup and atomic restore for installer-managed configs and skills."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import time
from collections.abc import Iterable
from typing import Dict, Final, List, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import install_tree  # noqa: E402

MAX_SNAPSHOTS: Final[int] = 10
MANIFEST_NAME: Final[str] = "manifest.json"
MANAGED_BY: Final[str] = "agy-omo-install-backup"
_SAFE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"[^A-Za-z0-9_.-]+")


def default_backup_root(home: Optional[str] = None) -> str:
    """Return default snapshot backup directory (`~/.omo/backups`)."""
    return os.path.join(home if home is not None else os.path.expanduser("~"), ".omo", "backups")


def _safe_token(raw: str, fallback: str = "file") -> str:
    return _SAFE_NAME_RE.sub("-", raw).strip("-.")[:48] or fallback


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_stored_rel(snap_dir: str, rel: str) -> Optional[str]:
    if not rel or "\x00" in rel or rel.startswith(("/", "\\")) or os.path.splitdrive(rel)[0]:
        return None
    parts = rel.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") for p in parts):
        return None
    base_real = os.path.realpath(snap_dir)
    cand = os.path.join(base_real, *parts)
    if os.path.islink(cand) or not os.path.isfile(cand):
        return None
    cand_real = os.path.realpath(cand)
    try:
        return cand_real if os.path.commonpath([base_real, cand_real]) == base_real else None
    except ValueError:
        return None


def _is_safe_target_path(orig_path: str, allowed_root: Optional[str] = None) -> bool:
    if not orig_path or "\x00" in orig_path or not os.path.isabs(orig_path) or ".." in orig_path.replace("\\", "/").split("/"):
        return False
    if allowed_root is not None:
        try:
            r_root, r_dst = os.path.realpath(allowed_root), os.path.realpath(orig_path)
            return os.path.commonpath([r_root, r_dst]) == r_root
        except (OSError, ValueError):
            return False
    return True


def _is_managed_manifest(data: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    if data.get("managed_by") == MANAGED_BY:
        return True
    if "managed_by" in data:
        return False
    ts_val = data.get("ts")
    return (
        isinstance(data.get("files"), list)
        and isinstance(ts_val, (int, float))
        and not isinstance(ts_val, bool)
        and float(ts_val) > 0
        and isinstance(data.get("id"), str)
        and bool(data.get("id"))
    )


def list_backups(backup_root: str) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    """List valid backup snapshots sorted newest-first."""
    if not os.path.isdir(backup_root):
        return []
    found: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for entry in os.listdir(backup_root):
        snap_dir = os.path.join(backup_root, entry)
        manifest_path = os.path.join(snap_dir, MANIFEST_NAME)
        if os.path.islink(snap_dir) or not os.path.isfile(manifest_path):
            continue
        try:
            with open(manifest_path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or not _is_managed_manifest(data):
            continue
        files_list = data.get("files") if isinstance(data.get("files"), list) else []
        ts_raw = data.get("ts")
        found.append({
            "id": str(data.get("id") or entry),
            "dir_name": entry,
            "label": str(data.get("label") or "install"),
            "ts": float(ts_raw) if isinstance(ts_raw, (int, float)) else 0.0,
            "created_at": str(data.get("created_at") or ""),
            "files_count": len(files_list),
            "path": snap_dir,
        })
    found.sort(key=lambda item: (float(item["ts"]), str(item["dir_name"])), reverse=True)
    return found


def prune_backups(backup_root: str, keep: int = MAX_SNAPSHOTS) -> List[str]:
    """Prune snapshots beyond the latest `keep` entries."""
    pruned: List[str] = []
    for item in list_backups(backup_root)[max(keep, 0):]:
        shutil.rmtree(str(item["path"]), ignore_errors=True)
        pruned.append(str(item["id"]))
    return pruned


def create_backup(
    paths: Iterable[str], backup_root: str, label: str = "install", max_snapshots: int = MAX_SNAPSHOTS
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Snapshot existing target files with SHA-256 manifest and prune to latest snapshots."""
    seen: set[str] = set()
    existing: List[str] = []
    for raw in paths:
        if not raw:
            continue
        abs_p = os.path.abspath(os.path.expanduser(raw))
        if abs_p not in seen and os.path.isfile(abs_p):
            seen.add(abs_p)
            existing.append(abs_p)
    if not existing:
        return {"ok": True, "snapshot_id": None, "snapshot_dir": None, "backed_up": 0, "skipped": "no_existing_files"}

    safe_label = _safe_token(label, fallback="install")
    now = time.time()
    snap_id = f"{safe_label}-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(now))}-{secrets.token_hex(3)}"
    snap_dir = os.path.join(backup_root, snap_id)
    os.makedirs(os.path.join(snap_dir, "files"), exist_ok=True)

    entries: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for idx, src_path in enumerate(existing):
        with open(src_path, "rb") as sf:
            data = sf.read()
        rel_stored = f"files/{idx:04d}_{_safe_token(os.path.basename(src_path))}"
        install_tree.atomic_write_bytes(os.path.join(snap_dir, *rel_stored.split("/")), data)
        entries.append({
            "original_path": src_path, "stored_rel": rel_stored, "sha256": _sha256_bytes(data),
            "size": len(data), "mode": os.stat(src_path).st_mode & 0o777,
        })

    manifest: Dict[str, object] = {  # noqa: OBJECT_OK
        "managed_by": MANAGED_BY, "id": snap_id, "label": safe_label, "ts": now,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "files": entries,
    }
    manifest_path = os.path.join(snap_dir, MANIFEST_NAME)
    install_tree.atomic_write_bytes(manifest_path, (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    return {
        "ok": True, "snapshot_id": snap_id, "snapshot_dir": snap_dir, "manifest_path": manifest_path,
        "backed_up": len(entries), "files": [str(e["original_path"]) for e in entries],
        "pruned": prune_backups(backup_root, keep=max_snapshots),
    }


def _resolve_snapshot_dir(backup_root: str, snapshot_id: str) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    if snapshot_id in ("", "latest"):
        snaps = list_backups(backup_root)
        return (str(snaps[0]["path"]), str(snaps[0]["id"]), None) if snaps else (None, None, "no_backups_found")
    if "\x00" in snapshot_id or "/" in snapshot_id or "\\" in snapshot_id or ".." in snapshot_id or snapshot_id == ".":
        return None, None, "invalid_snapshot_id_path_traversal"
    root_real = os.path.realpath(backup_root)
    cand = os.path.join(root_real, snapshot_id)
    if os.path.islink(cand) or not os.path.isdir(cand):
        return None, None, f"snapshot_not_found: {snapshot_id}"
    cand_real = os.path.realpath(cand)
    try:
        if os.path.commonpath([root_real, cand_real]) != root_real or cand_real == root_real:
            return None, None, "invalid_snapshot_id_path_traversal"
    except ValueError:
        return None, None, "invalid_snapshot_id_path_traversal"
    return cand_real, snapshot_id, None


def restore_backup(
    backup_root: str, snapshot_id: str = "latest", dry_run: bool = False, allowed_root: Optional[str] = None
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Verify integrity and atomically restore files from a backup snapshot."""
    snap_dir, resolved_id, err = _resolve_snapshot_dir(backup_root, snapshot_id)
    if err or not snap_dir:
        return {"ok": False, "error": err or "snapshot_not_found", "snapshot_id": snapshot_id}
    try:
        with open(os.path.join(snap_dir, MANIFEST_NAME), encoding="utf-8") as fh:
            manifest = json.load(fh)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": f"invalid_manifest: {exc}", "snapshot_id": resolved_id}
    files_raw = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files_raw, list):
        return {"ok": False, "error": "invalid_manifest_files", "snapshot_id": resolved_id}

    planned: List[Tuple[str, bytes, int]] = []
    for item in files_raw:
        if not isinstance(item, dict):
            return {"ok": False, "error": "invalid_manifest_entry", "snapshot_id": resolved_id}
        orig_path, stored_rel = str(item.get("original_path") or ""), str(item.get("stored_rel") or "")
        expected_sha = str(item.get("sha256") or "")
        mode_raw = item.get("mode")
        stored_abs = _validate_stored_rel(snap_dir, stored_rel)
        if stored_abs is None:
            return {"ok": False, "error": f"path_traversal_in_stored_rel: {stored_rel}", "snapshot_id": resolved_id}
        if not _is_safe_target_path(orig_path, allowed_root=allowed_root):
            return {"ok": False, "error": f"path_traversal_in_target: {orig_path}", "snapshot_id": resolved_id}
        with open(stored_abs, "rb") as sf:
            data = sf.read()
        if not expected_sha or _sha256_bytes(data) != expected_sha:
            return {"ok": False, "error": f"checksum_mismatch: {stored_rel}", "snapshot_id": resolved_id}
        planned.append((orig_path, data, int(mode_raw) if isinstance(mode_raw, int) else 0))

    if not dry_run:
        for orig_path, data, mode_val in planned:
            os.makedirs(os.path.dirname(orig_path), exist_ok=True)
            install_tree.atomic_write_bytes(orig_path, data)
            if os.name != "nt" and mode_val > 0:
                try:
                    os.chmod(orig_path, mode_val & 0o777)
                except OSError as exc:
                    sys.stderr.write(f"warning: chmod failed for {orig_path}: {exc}\n")
    return {"ok": True, "snapshot_id": resolved_id, "restored": [p for p, _, _ in planned], "count": len(planned), "dry_run": dry_run}


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for `agy-omo restore [--list | --latest | <id>]`."""
    parser = argparse.ArgumentParser(prog="agy-omo restore", description="List or restore installer snapshot backups.")
    parser.add_argument("snapshot_id", nargs="?", default=None)
    parser.add_argument("--list", dest="list_only", action="store_true")
    parser.add_argument("--latest", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--backup-root", default=None)
    args = parser.parse_args(argv)
    root = args.backup_root or default_backup_root()
    if args.list_only:
        print(json.dumps({"ok": True, "backup_root": root, "backups": list_backups(root)}, indent=2, ensure_ascii=False))
        return 0
    res = restore_backup(root, snapshot_id="latest" if args.latest or not args.snapshot_id else args.snapshot_id, dry_run=args.dry_run)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
