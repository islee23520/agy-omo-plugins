---
name: memory-doctor
description: "Run deterministic OmO memory health checks (repo, locks, system tokens, projection limits, wikilinks, skill frontmatter) with optional --fix."
---

# `/memory-doctor` — Deterministic Memory Health Check

Run deterministic memory diagnostics and optional safe repairs:

1. Call `omo_memory_admin(action="doctor", fix=<bool>)` or run `agy-omo memory doctor [--fix] [--json]`.
2. Report each check (`repo`, `working-tree`, `locks`, `tokens`, `projection`, `audit:*`, `skills`, `runtime-size`) with its `ok`/`warn`/`fail` status and remediation if needed.
