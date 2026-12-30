#!/usr/bin/env python3
"""Git-backed initialization and atomic memory mutations for OmO memory."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil

from omo_memory_git import (
    MemoryError,
    RepoWriteLock,
    check_no_secrets,
    git_commit_args,
    git_run,
    head_sha,
    safe_rel_path,
)
from omo_memory_projection import (
    BOUNDARIES_SEED,
    DISCIPLINE_SEED,
    HUMAN_SEED,
    PERSONA_SEED,
    SELF_AWARE_SEED,
    replace_or_insert_description,
)


def _yaml_quote(s: str) -> str:
    return json.dumps(str(s), ensure_ascii=False)


def ensure_initialized(identity: dict, auto_seed: bool = False) -> bool:  # noqa: DICT_OK
    repo = identity["repo"]
    if os.path.isdir(os.path.join(repo, ".git")):
        return False
    if not auto_seed:
        raise MemoryError(f"Memory repository does not exist at {repo}. Call `omo_memory(command='init')` first.")
    init_repo(identity)
    return True


def init_repo(identity: dict) -> dict:  # noqa: DICT_OK
    repo = identity["repo"]
    os.makedirs(repo, mode=0o700, exist_ok=True)
    if os.path.isdir(os.path.join(repo, ".git")) and head_sha(repo):
        return {"ok": True, "already_initialized": True, "agent_id": identity["agent_id"], "repo": repo, "head": (head_sha(repo) or "")[:8]}

    with RepoWriteLock(identity["locks"], "agy-memory-init"):
        if not os.path.isdir(os.path.join(repo, ".git")):
            r = git_run(repo, ["init", "-q"])
            if r.returncode != 0:
                raise MemoryError(f"git init failed: {r.stderr.decode('utf-8', errors='replace')}")
        seeds = {
            "system/persona.md": PERSONA_SEED, "system/human.md": HUMAN_SEED,
            "system/boundaries.md": BOUNDARIES_SEED, "system/self-aware.md": SELF_AWARE_SEED,
            "skills/memory-discipline/SKILL.md": DISCIPLINE_SEED,
        }
        created = []
        for rel, body in seeds.items():
            _, full = safe_rel_path(repo, rel)
            if not os.path.exists(full):
                os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
                with open(full, "w", encoding="utf-8") as f:
                    f.write(body)
                created.append(rel)
        if created or not head_sha(repo):
            r_add = git_run(repo, ["add", "--", *(created or list(seeds.keys()))])
            if r_add.returncode != 0:
                raise MemoryError(f"git add failed: {r_add.stderr.decode('utf-8', errors='replace')}")
            r_cm = git_run(repo, git_commit_args(identity["agent_id"], "init: seed OmO memory repository"))
            if r_cm.returncode != 0:
                raise MemoryError(f"git commit failed: {r_cm.stderr.decode('utf-8', errors='replace')}")
    return {"ok": True, "agent_id": identity["agent_id"], "repo": repo, "head": (head_sha(repo) or "")[:8], "created": created}


def _provenance_footer(source: str | None = None, user_quote: str | None = None) -> str:
    if not source and not user_quote:
        return ""
    parts = [f"source={(source or 'inferred').strip()}"]
    if user_quote:
        parts.append('quote="%s"' % " ".join(str(user_quote).split())[:200].replace('"', "'"))
    return "\n<!-- provenance: %s -->\n" % "; ".join(parts)


def _op_create(repo: str, params: dict) -> list:
    rel, full = safe_rel_path(repo, params.get("file_path"))
    desc, body = params.get("description"), params.get("file_text")
    if body is None:
        raise MemoryError("file_text is required for create")
    if not desc or not str(desc).strip():
        raise MemoryError("description is required for create")
    check_no_secrets(desc, body, params.get("user_quote"))
    if os.path.exists(full):
        raise MemoryError(f"File already exists: {rel} (use str_replace or insert instead)")
    os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
    footer = _provenance_footer(params.get("source"), params.get("user_quote"))
    with open(full, "w", encoding="utf-8") as f:
        f.write(f"---\ndescription: {_yaml_quote(desc.strip())}\n---\n{body.rstrip(chr(10))}\n{footer}")
    return [rel]


def _verify_expected_sha256(full: str, rel: str, params: dict) -> None:
    if "expected_sha256" not in params or params.get("expected_sha256") is None: return
    raw = params.get("expected_sha256")
    if not isinstance(raw, str): raise MemoryError(f"invalid base_hash for {rel}: expected hex string")
    expected = raw.strip().lower()
    if not (8 <= len(expected) <= 64) or any(c not in "0123456789abcdef" for c in expected):
        raise MemoryError(f"invalid base_hash for {rel}: must be 8..64 hex characters")
    if not os.path.isfile(full): raise MemoryError(f"base_hash mismatch for {rel}: target file does not exist")
    with open(full, "r", encoding="utf-8", errors="replace") as f: actual = hashlib.sha256(f.read().encode("utf-8")).hexdigest()
    if not actual.startswith(expected):
        raise MemoryError(f"base_hash mismatch for {rel}: expected {expected[:16]}, actual {actual[:16]} (re-read before mutating)")


def _op_str_replace(repo: str, params: dict) -> list:
    rel, full = safe_rel_path(repo, params.get("file_path"))
    old, new = params.get("old_string"), params.get("new_string")
    if old is None or new is None:
        raise MemoryError("old_string and new_string are required for str_replace")
    check_no_secrets(new, params.get("user_quote"))
    if not os.path.isfile(full):
        raise MemoryError(f"File not found: {rel}")
    _verify_expected_sha256(full, rel, params)
    with open(full, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    count = text.count(old)
    if count != 1:
        raise MemoryError(f"old_string not found in {rel}" if count == 0 else f"old_string matched {count} times in {rel}; include more surrounding context")
    with open(full, "w", encoding="utf-8") as f:
        f.write(text.replace(old, new, 1))
    return [rel]


def _op_insert(repo: str, params: dict) -> list:
    rel, full = safe_rel_path(repo, params.get("file_path"))
    line_no, ins_text = params.get("insert_line"), params.get("insert_text")
    if line_no is None or ins_text is None:
        raise MemoryError("insert_line and insert_text are required for insert")
    check_no_secrets(ins_text)
    if not os.path.isfile(full):
        raise MemoryError(f"File not found: {rel}")
    _verify_expected_sha256(full, rel, params)
    with open(full, "r", encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    idx = max(0, min(len(lines), int(line_no)))
    with open(full, "w", encoding="utf-8") as f:
        f.write("\n".join(lines[:idx] + str(ins_text).splitlines() + lines[idx:]) + "\n")
    return [rel]


def _op_update_description(repo: str, params: dict) -> list:
    rel, full = safe_rel_path(repo, params.get("file_path"))
    desc = params.get("description")
    if not desc or not str(desc).strip():
        raise MemoryError("description is required for update_description")
    check_no_secrets(desc)
    if not os.path.isfile(full):
        raise MemoryError(f"File not found: {rel}")
    _verify_expected_sha256(full, rel, params)
    with open(full, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    with open(full, "w", encoding="utf-8") as f:
        f.write(replace_or_insert_description(text, desc.strip()))
    return [rel]


def _op_delete(repo: str, params: dict) -> list:
    rel, full = safe_rel_path(repo, params.get("file_path"))
    if not os.path.isfile(full):
        raise MemoryError(f"File not found: {rel}")
    _verify_expected_sha256(full, rel, params)
    if git_run(repo, ["rm", "-f", "--", rel]).returncode != 0:
        os.remove(full)
        return [rel]
    return []


def _op_rename(repo: str, params: dict) -> list:
    old_rel, old_full = safe_rel_path(repo, params.get("old_path"))
    new_rel, new_full = safe_rel_path(repo, params.get("new_path"))
    if not os.path.isfile(old_full):
        raise MemoryError(f"old_path not found: {old_rel}")
    if os.path.exists(new_full):
        raise MemoryError(f"new_path already exists: {new_rel}")
    _verify_expected_sha256(old_full, old_rel, params)
    os.makedirs(os.path.dirname(new_full), mode=0o700, exist_ok=True)
    if git_run(repo, ["mv", "--", old_rel, new_rel]).returncode != 0:
        shutil.move(old_full, new_full)
        return [old_rel, new_rel]
    return []


def _handle_agreements(identity: dict, params: dict, reason: str) -> dict:  # noqa: DICT_OK
    repo = identity["repo"]
    rel, full = safe_rel_path(repo, "system/agreements.md")
    action = (params.get("agreements_action") or "list").strip().lower()
    if action == "list":
        if not os.path.isfile(full):
            return {"agreements": [], "note": "system/agreements.md does not exist yet."}
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            return {"agreements_raw": f.read()}
    if not os.path.isfile(full):
        _verify_expected_sha256(full, rel, params)
        os.makedirs(os.path.dirname(full), mode=0o700, exist_ok=True)
        current = "---\ndescription: Working agreements between human and agent\n---\n"
    else:
        _verify_expected_sha256(full, rel, params)
        with open(full, "r", encoding="utf-8", errors="replace") as f:
            current = f.read()

    if action == "add":
        txt = " ".join(str(params.get("text") or "").split())
        if not txt or len(txt) > 1200:
            raise MemoryError("Agreement text must be 1..1200 chars.")
        check_no_secrets(txt)
        aid = hashlib.sha256(txt.encode("utf-8")).hexdigest()[:8]
        scope_lbl = "project" if str(params.get("applies") or "global").strip().lower() == "project" else "global"
        updated = current.rstrip("\n") + f"\n- [{aid}] ({scope_lbl}; since {datetime.date.today().isoformat()}; status: active) {txt}\n"
    elif action in ("ack", "drop"):
        aid = str(params.get("agreement_id") or "").strip()
        if not aid:
            raise MemoryError(f"agreement_id is required for {action}")
        new_lines, found = [], False
        for line in current.splitlines():
            if f"[{aid}]" in line:
                found = True
                if action == "drop":
                    continue
                if "status: needs-human" in line or "status: needs_human" in line:
                    line = line.replace("status: needs-human", "status: active").replace("status: needs_human", "status: active")
                else:
                    line = line.replace("status: active", "status: acked")
            new_lines.append(line)
        if not found:
            raise MemoryError(f"No agreement with id {aid}")
        updated = "\n".join(new_lines) + "\n"
    else:
        raise MemoryError(f"Unknown agreements_action: {action}")

    with open(full, "w", encoding="utf-8") as f:
        f.write(updated)
    if git_run(repo, ["add", "--", rel]).returncode != 0:
        raise MemoryError("git add failed")
    if not git_run(repo, ["diff", "--cached", "--name-only"]).stdout.strip():
        return {"ok": True, "changed": False, "action": action, "agent_id": identity["agent_id"], "head": (head_sha(repo) or "")[:8]}
    if git_run(repo, git_commit_args(identity["agent_id"], reason or f"agreements {action}")).returncode != 0:
        raise MemoryError("git commit failed")
    return {"ok": True, "action": action, "agent_id": identity["agent_id"], "head": (head_sha(repo) or "")[:8]}


def mutate_memory(identity: dict, command: str, reason: str, **params) -> dict:  # noqa: DICT_OK
    ensure_initialized(identity, auto_seed=(command == "init"))
    if command == "init":
        return init_repo(identity)
    repo = identity["repo"]
    if not reason or not str(reason).strip():
        raise MemoryError("reason (commit message) is required")
    ops = {
        "create": _op_create, "str_replace": _op_str_replace, "insert": _op_insert,
        "update_description": _op_update_description, "delete": _op_delete, "rename": _op_rename,
    }
    with RepoWriteLock(identity["locks"]):
        if command == "agreements":
            return _handle_agreements(identity, params, reason)
        fn = ops.get(command)
        if fn is None:
            raise MemoryError(f"Unsupported command: {command}")
        stage_paths = fn(repo, params)
        if stage_paths:
            r_add = git_run(repo, ["add", "-A", "--", *stage_paths])
            if r_add.returncode != 0:
                raise MemoryError(f"git add failed: {r_add.stderr.decode('utf-8', errors='replace')}")
        if not git_run(repo, ["diff", "--cached", "--name-only"]).stdout.strip():
            return {"ok": True, "changed": False, "agent_id": identity["agent_id"], "head": (head_sha(repo) or "")[:8], "message": "No effective change to commit."}
        r_cm = git_run(repo, git_commit_args(identity["agent_id"], reason))
        if r_cm.returncode != 0:
            raise MemoryError(f"git commit failed: {r_cm.stderr.decode('utf-8', errors='replace')}")
    return {"ok": True, "changed": True, "agent_id": identity["agent_id"], "head": (head_sha(repo) or "")[:8], "command": command}
