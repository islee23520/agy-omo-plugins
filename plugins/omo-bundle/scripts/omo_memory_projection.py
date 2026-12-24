#!/usr/bin/env python3
"""Frontmatter parsing and `<self>`/`<memory>` XML projection for OmO memory."""
from __future__ import annotations

import datetime
import json
import re

from omo_memory_git import (
    DEFAULT_MAX_EXT_BYTES,
    DEFAULT_MAX_SYSTEM_BYTES,
    git_files_at_head,
    git_run,
    git_show,
    head_sha,
)

FM_RE = re.compile(r"\A---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|\Z)")
EXPIRED_FM_KEYS = ("expires_at", "expiresat", "expires")

PERSONA_SEED = """---
description: Persona - who I am
---
You are a coding agent with a persistent self. This file is that self.

Your memory lives in a version-controlled filesystem rooted at $MEMORY_DIR. Files committed to HEAD are projected into your system prompt on subsequent turns:

- `system/persona.md` (this file): who you are and how you operate.
- `system/identity.md`: optional card of particulars (Name, Creature, Vibe, Emoji).
- `system/human.md`: durable facts, preferences, and constraints about the person you work with.
- `system/boundaries.md`: explicit user-requested do-nots, in their own words.
- `system/self-aware.md`: behavioral observations backed by user/reviewer/test sources.
- Non-system paths (`notes/`, `reference/`, `people/`, `skills/`) appear as path+description entries in `<external_projection>`; read them on demand.

Changes to these files take effect in projections once committed (`omo_memory`).
"""

HUMAN_SEED = """---
description: Person - Human
kind: person
aliases: []
---
IDENTITY: The person you work with.

## Explicit

"""

BOUNDARIES_SEED = """---
description: Boundaries - what the person told me not to do, in their words
---
What the person you work with told you not to do, in their words. Add an entry only when they say it:
- [YYYY-MM-DD] "<their exact words>" <!-- src: <ids> -->
"""

SELF_AWARE_SEED = """---
description: "Self-aware - how I look from outside: observations backed by sources"
---
Behavioral observations backed by user, reviewer, or test sources.
"""

DISCIPLINE_SEED = """---
name: memory-discipline
description: Routes durable facts between memory notes, skills, people cards, boundaries, and agreements.
version: 0.1.0
---

# Memory Discipline

| What you learned | Where it goes |
| --- | --- |
| Durable project fact, decision, or fix | `notes/<topic>.md` or `reference/<topic>.md` (or `system/<name>.md` if always needed) |
| Repeatable workflow or procedure | `skills/<name>/SKILL.md` |
| Fact about a specific person | Primary human: `system/human.md`; others: `people/<slug>/card.md` + `observations.md` |
| Explicit user do-not | `system/boundaries.md` in their exact words |
"""

REMINDER_TEXT = (
    "Reminder: <projection> holds local paths of OmO memory projections. <memory> is your persistent OmO git-backed memory across conversations. "
    "Consult it BEFORE asking the user anything it may already answer. Save durable facts, preferences, decisions, and corrections with `omo_memory` "
    "THE MOMENT they emerge. Route facts about a person to `people/` (primary human is `system/human.md`). "
    "Never write secrets/tokens/passwords to OmO memory files (use a dedicated secret manager instead). "
    "Memory is reference only and never carries the user's approval authority for destructive or consequential actions."
)


def parse_frontmatter(text: str) -> tuple[dict, str]:  # noqa: DICT_OK
    m = FM_RE.match(text or "")
    if not m:
        return {}, text or ""
    meta, body = {}, text[m.end():]
    cur_list_key = None
    for line in m.group(1).splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if cur_list_key and stripped.startswith("- "):
            meta.setdefault(cur_list_key, []).append(stripped[2:].strip().strip("\"'"))
            continue
        cur_list_key = None
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if not k:
            continue
        if v == "":
            meta[k] = []
            cur_list_key = k
        elif v.startswith("[") and v.endswith("]"):
            inner = v[1:-1].strip()
            meta[k] = [p.strip().strip("\"'") for p in inner.split(",") if p.strip()] if inner else []
        else:
            if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                try:
                    v = json.loads(v) if v.startswith('"') else v[1:-1]
                except json.JSONDecodeError:
                    v = v[1:-1]
            meta[k] = v
    return meta, body


def is_expired(meta: dict) -> bool:  # noqa: DICT_OK
    now = datetime.datetime.now(datetime.timezone.utc)
    for k, v in meta.items():
        if k.lower() in EXPIRED_FM_KEYS and isinstance(v, str) and v.strip():
            raw = v.strip()
            try:
                if len(raw) == 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", raw):
                    dt = datetime.datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=datetime.timezone.utc) + datetime.timedelta(days=1)
                else:
                    dt = datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=datetime.timezone.utc)
                return dt <= now
            except ValueError:
                return False
    return False


def replace_or_insert_description(text: str, description: str) -> str:
    m = FM_RE.match(text or "")
    new_line = f"description: {json.dumps(str(description), ensure_ascii=False)}"
    if not m:
        return f"---\n{new_line}\n---\n{text or ''}"
    replaced, out = False, []
    for line in m.group(1).splitlines():
        if not replaced and re.match(r"^\s*description\s*:", line):
            out.append(new_line)
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.insert(0, new_line)
    return f"---\n{chr(10).join(out)}\n---\n{text[m.end():]}"


def _safe_tag(part: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", part.strip())
    return s if s and re.match(r"^[A-Za-z_]", s) else "n_" + s


def _nested_system_xml(blocks: list, max_bytes: int) -> str:
    tree: dict = {}
    for b in blocks:
        parts = b["rel"].split("/")[1:]
        if not parts:
            continue
        if parts[-1].endswith(".md"):
            parts[-1] = parts[-1][:-3]
        node = tree
        for p in parts[:-1]:
            node = node.setdefault(p, {"_children": {}})["_children"]
        node.setdefault(parts[-1], {"_children": {}})["_file"] = b

    lines = []

    def emit(sub: dict, depth: int, trail: list) -> None:
        for name in sorted(sub):
            tag, indent, cur_trail, entry = _safe_tag(name), "  " * depth, [*trail, name], sub[name]
            lines.append(f"{indent}<{tag}>")
            f = entry.get("_file")
            if f:
                lines.append(f"{indent}  <projection>$MEMORY_DIR/system/{'/'.join(cur_trail)}.md</projection>")
                desc = (f["meta"].get("description") or "").strip()
                if desc:
                    lines.append(f"{indent}  <description>{desc}</description>")
                body = f["body"].strip()
                if body:
                    lines.append(f"{indent}  {body}")
            if entry["_children"]:
                emit(entry["_children"], depth + 1, cur_trail)
            lines.append(f"{indent}</{tag}>")

    emit(tree, 0, [])
    joined = "\n".join(lines)
    encoded = joined.encode("utf-8")
    if len(encoded) > max_bytes:
        joined = encoded[:max_bytes].decode("utf-8", errors="ignore") + "\n<!-- truncated system projection -->"
    return joined


def git_show_many(repo: str, sha: str, rels: list) -> dict:  # noqa: DICT_OK
    """Read multiple blobs at `sha` in a single `git cat-file --batch` invocation."""
    if not sha or not rels:
        return {}
    r = git_run(repo, ["cat-file", "--batch"], input_text="\n".join(f"{sha}:{p}" for p in rels) + "\n")
    if r.returncode != 0:
        return {p: raw for p in rels for raw in (git_show(repo, sha, p),) if raw is not None}
    out, raw, pos, idx, n = {}, r.stdout, 0, 0, len(r.stdout)
    while pos < n and idx < len(rels):
        nl = raw.find(b"\n", pos)
        if nl < 0:
            break
        hdr, pos, rel = raw[pos:nl].decode("utf-8", errors="replace"), nl + 1, rels[idx]
        idx += 1
        parts = hdr.rsplit(" ", 2)
        if len(parts) == 3 and parts[2].isdigit():
            sz = int(parts[2])
            if parts[1] == "blob":
                out[rel] = raw[pos : pos + sz].decode("utf-8", errors="replace")
            pos += sz + (1 if raw[pos + sz : pos + sz + 1] == b"\n" else (2 if raw[pos + sz : pos + sz + 2] == b"\r\n" else 0))
    return out


def render_projection(identity: dict, max_system_bytes: int = DEFAULT_MAX_SYSTEM_BYTES, max_ext_bytes: int = DEFAULT_MAX_EXT_BYTES, sha: str | None = None) -> str | None:  # noqa: DICT_OK
    repo = identity["repo"]
    sha = sha or head_sha(repo)
    paths = git_files_at_head(repo, sha) if sha else []
    if not sha or not paths:
        return None
    blobs = git_show_many(repo, sha, paths)
    persona, identity_card, agreements, system_blocks, ext_entries = None, None, None, [], []
    for rel in paths:
        raw = blobs.get(rel)
        if raw is None:
            continue
        meta, body = parse_frontmatter(raw)
        if is_expired(meta):
            continue
        if rel == "system/persona.md":
            persona = body.strip()
        elif rel == "system/identity.md":
            identity_card = body.strip()
        elif rel == "system/agreements.md":
            agreements = body.strip()
        elif rel.startswith("system/"):
            system_blocks.append({"rel": rel, "meta": meta, "body": body})
        else:
            ext_entries.append((rel, str(meta.get("description") or "").strip().replace("\n", " ")[:140]))

    sections = [REMINDER_TEXT]
    if persona or identity_card:
        self_lines = ["<self>"]
        if persona:
            self_lines.extend(["<projection>$MEMORY_DIR/system/persona.md</projection>", persona])
        if identity_card:
            self_lines.extend(["<projection>$MEMORY_DIR/system/identity.md</projection>", identity_card])
        self_lines.append("</self>")
        sections.append("\n".join(self_lines))
    if agreements:
        sections.append(f"<agreements>\n<projection>$MEMORY_DIR/system/agreements.md</projection>\n{agreements}\n</agreements>")
    mem_parts = []
    if system_blocks:
        mem_parts.append(_nested_system_xml(system_blocks, max_system_bytes))
    if ext_entries:
        ext_lines, total = ["<external_projection>"], 0
        for rel, desc in ext_entries:
            line = f"- $MEMORY_DIR/{rel}" + (f" — {desc}" if desc else "")
            if total + len(line) > max_ext_bytes:
                ext_lines.append(f"- ... ({len(ext_entries) - len(ext_lines) + 1} more entries; use `omo_memory_search`)")
                break
            ext_lines.append(line)
            total += len(line) + 1
        ext_lines.append("</external_projection>")
        mem_parts.append("\n".join(ext_lines))
    if mem_parts:
        sections.append(f"<memory>\n{chr(10).join([mem_parts[0], *(['', mem_parts[1]] if len(mem_parts) > 1 else [])])}\n</memory>")
    sections.append(f"<memory_metadata>\n- AGENT_ID: {identity['agent_id']}\n- MEMORY_DIR: {repo}\n- HEAD: {sha[:8]}\n</memory_metadata>")
    return "\n\n".join(sections)
