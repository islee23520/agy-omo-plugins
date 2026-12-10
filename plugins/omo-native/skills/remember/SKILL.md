---
name: remember
description: "Persist a durable user or project fact into OmO's git-backed memory without storing secrets or tokens."
---

# `/remember` — Save Durable Memory

Use this skill when the user invokes `/remember <text>`.

## Steps

1. Validate `<text>` is non-empty and contains no secrets, passwords, API keys, or tokens.
2. Choose the appropriate target via `omo-bundle_omo-memory`:
   - User preference, constraint, or person fact -> `omo_memory_record_fact(scope="person", text=..., source="user", user_quote=...)`.
   - Project architecture, rule, or decision -> `omo_memory_record_fact(scope="project", text=..., source="user", user_quote=...)`.
   - Or update an existing `system/` or `notes/` block cleanly via `omo_memory(command="str_replace"|"insert"|"create", ...)` without duplicating existing entries.
3. Briefly confirm what was saved and the memory file path / commit HEAD.
