#!/usr/bin/env python3
"""Persistence, git tree-SHA tracking, and read-only queries for `.omo/ulw-loop/`."""
from __future__ import annotations

import collections
import datetime
import json
import os
import re
import subprocess
import sys
from typing import Any

import omo_workspace_scan as ws_scan


class UlwLoopError(Exception):
    """Raised when reading or mutating a `ulw-loop` session fails."""


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")


def safe_name(value: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "default").strip())
    return (cleaned.strip("._") or "default")[:120]


def atomic_write_text(path: str, text: str) -> None:
    import hook_state  # noqa: PLC0415

    hook_state.atomic_write_text(path, text)


def atomic_write_json(path: str, data: dict) -> None:  # noqa: DICT_OK
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def read_json(path: str) -> dict:  # noqa: DICT_OK
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def append_ledger(ledger_path: str, record: dict) -> None:  # noqa: DICT_OK
    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
    with open(ledger_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def git_tree_sha(cwd: str) -> str | None:
    """Return current git HEAD tree short SHA, or `None` outside a git repo."""
    try:
        res = subprocess.run(["git", "rev-parse", "--short", "HEAD^{tree}"], cwd=cwd, capture_output=True, text=True, timeout=3)
        if res.returncode == 0:
            return res.stdout.strip() or None
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"ulw_loop git_tree_sha skipped: {exc}\n")
    return None


def base_dir(cwd: str | None) -> str:
    raw = os.path.abspath(cwd or os.getcwd())
    if os.path.isdir(os.path.join(raw, ".omo")):
        return os.path.join(raw, ".omo", "ulw-loop")
    resolved = ws_scan.resolve_omo_root(raw)
    if os.path.isdir(os.path.join(resolved, ".omo")):
        return os.path.join(resolved, ".omo", "ulw-loop")
    return os.path.join(raw, ".omo", "ulw-loop")


def session_paths(cwd: str | None, session: str) -> tuple[str, str, str, str, str]:
    sdir = os.path.join(base_dir(cwd), safe_name(session))
    return (sdir, os.path.join(sdir, "brief.md"), os.path.join(sdir, "goals.json"), os.path.join(sdir, "ledger.jsonl"), os.path.join(sdir, "revisions"))


def infer_driver_status(doc: dict) -> str:  # noqa: DICT_OK
    explicit = doc.get("driverStatus")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()
    goals = doc.get("goals") or []
    return "completed" if goals and all(isinstance(g, dict) and g.get("status") == "complete" for g in goals) else "active"


def goal_criteria(goal: dict) -> list:  # noqa: DICT_OK
    out = []
    for k in ("successCriteria", "criteria"):
        val = goal.get(k)
        if isinstance(val, list):
            out.extend(val)
    return out


def find_goal(doc: dict, goal_id: str) -> dict | None:  # noqa: DICT_OK
    return next((g for g in (doc.get("goals") or []) if isinstance(g, dict) and g.get("id") == goal_id), None)


def next_goal_id(doc: dict) -> str:
    existing = {g.get("id") for g in (doc.get("goals") or []) if isinstance(g, dict)}
    idx = len(existing) + 1
    while f"G{idx:03d}" in existing:
        idx += 1
    return f"G{idx:03d}"


def normalize_criteria(raw_criteria: list | None, goal_title: str) -> list:  # noqa: DICT_OK
    if not raw_criteria:
        return [{
            "id": "C001", "scenario": f"Real-surface verification for: {goal_title[:120]}", "userModel": "happy",
            "expectedEvidence": "Observed command/tool output and existing artifact path", "essential": True,
            "capturedEvidence": None, "status": "pending", "capturedAt": None, "artifacts": [], "treeSha": None,
        }]
    norm = []
    for idx, c in enumerate(raw_criteria, 1):
        if not isinstance(c, dict):
            continue
        norm.append({
            "id": str(c.get("id") or f"C{idx:03d}"),
            "scenario": str(c.get("scenario") or f"Criterion {idx}"),
            "userModel": str(c.get("userModel") or c.get("user_model") or "happy"),
            "expectedEvidence": str(c.get("expectedEvidence") or c.get("expected_evidence") or "Observed artifact/output"),
            "essential": bool(c.get("essential", True)),
            "capturedEvidence": None, "status": "pending", "capturedAt": None, "artifacts": [], "treeSha": None,
        })
    return norm or normalize_criteria(None, goal_title)


def envelope(ok: bool, operation: str, result: dict | None = None, next_actions: list | None = None, code: str | None = None, message: str | None = None) -> dict:  # noqa: DICT_OK
    out = {"ok": ok, "operation": operation, "next_actions": next_actions or []}
    if ok:
        out["result"] = result if result is not None else {}
    else:
        out["error"] = {"code": code or "ULW_LOOP_ERROR", "message": message or "Unknown error"}
    return out


def commit_mutation(doc: dict, gp: str, lp: str, rev_dir: str, ledger_events: list) -> None:
    rev = int(doc.get("revision") or 0) + 1
    now = utc_now()
    doc["revision"] = rev
    doc["updatedAt"] = now
    atomic_write_json(gp, doc)
    atomic_write_json(os.path.join(rev_dir, f"{rev:08d}.json"), doc)
    for idx, ev in enumerate(ledger_events):
        rec = dict(ev)
        rec.setdefault("at", now)
        rec["revision"] = rev
        rec["id"] = f"{rev}-{idx}"
        append_ledger(lp, rec)


def goal_counts(doc: dict) -> dict:  # noqa: DICT_OK
    counts = {"pending": 0, "in_progress": 0, "complete": 0, "failed": 0, "blocked": 0}
    for g in doc.get("goals") or []:
        if isinstance(g, dict):
            st = g.get("status") or "pending"
            counts[st] = counts.get(st, 0) + 1
    return counts


def active_goal_id(doc: dict) -> str | None:
    goals = doc.get("goals") or []
    for target in ("in_progress", "pending"):
        hit = next((g.get("id") for g in goals if isinstance(g, dict) and g.get("status") == target), None)
        if hit:
            return hit
    return None


def resolve_artifacts(
    cwd: str, raw_csv: str | list[str] | tuple[str, ...] | None
) -> tuple[list[str] | None, str | None]:
    chunks = raw_csv if isinstance(raw_csv, (list, tuple)) else [raw_csv or ""]
    items: list[str] = []
    for chunk in chunks:
        for part in str(chunk or "").split(","):
            trimmed = part.strip()
            if trimmed:
                items.append(trimmed)
    resolved: list[str] = []
    seen: set[str] = set()
    for art in items:
        cand = art if os.path.isabs(art) else os.path.join(cwd, art)
        if not os.path.exists(cand):
            return None, cand
        try:
            rel = os.path.relpath(cand, cwd)
            norm = art if os.path.isabs(art) and rel.startswith("..") else rel.replace("\\", "/")
        except ValueError:
            norm = cand
        if norm not in seen:
            seen.add(norm)
            resolved.append(norm)
    return resolved, None


def query_sessions(cwd: str) -> tuple[dict, int]:  # noqa: DICT_OK
    base = base_dir(cwd)
    items = []
    if os.path.isdir(base):
        for name in sorted(os.listdir(base)):
            sdir = os.path.join(base, name)
            if not os.path.isdir(sdir):
                continue
            gp, lp = os.path.join(sdir, "goals.json"), os.path.join(sdir, "ledger.jsonl")
            if os.path.isfile(gp):
                try:
                    doc = read_json(gp)
                    items.append({
                        "session": name, "format": "omo-goals", "driverStatus": infer_driver_status(doc),
                        "revision": doc.get("revision"), "goalsTotal": len(doc.get("goals") or []),
                        "counts": goal_counts(doc), "activeGoalId": active_goal_id(doc), "updatedAt": doc.get("updatedAt"),
                    })
                    continue
                except (OSError, json.JSONDecodeError) as exc:
                    sys.stderr.write(f"ulw_loop skipped unreadable {gp}: {exc}\n")
            if os.path.isfile(lp):
                count, last_ts = 0, None
                try:
                    with open(lp, "r", encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            if not line.strip():
                                continue
                            count += 1
                            try:
                                obj = json.loads(line)
                                last_ts = obj.get("timestamp") or obj.get("at") or last_ts
                            except json.JSONDecodeError:
                                continue
                except OSError as exc:
                    sys.stderr.write(f"ulw_loop ledger read skipped ({lp}): {exc}\n")
                items.append({"session": name, "format": "wave-ledger", "entries": count, "updatedAt": last_ts})
    return envelope(True, "sessions", result={"baseDir": base, "sessions": items}), 0


def query_ledger_tail(cwd: str, session: str, limit: int) -> tuple[dict, int]:  # noqa: DICT_OK
    _, _, _, lp, _ = session_paths(cwd, session)
    if not os.path.isfile(lp):
        return envelope(False, "ledger-tail", code="ULW_LOOP_LEDGER_NOT_FOUND", message=f"No ledger.jsonl for '{session}'"), 1
    buf: collections.deque[Any] = collections.deque(maxlen=max(1, limit))
    total = 0
    with open(lp, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            s = line.strip()
            if not s:
                continue
            total += 1
            try:
                buf.append(json.loads(s))
            except json.JSONDecodeError:
                buf.append({"raw": s})
    return envelope(True, "ledger-tail", result={"session": session, "totalEntries": total, "entries": list(buf)}), 0
