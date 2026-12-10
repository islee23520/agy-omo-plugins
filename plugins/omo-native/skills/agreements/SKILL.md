---
name: agreements
description: "List, add (--project or global), acknowledge, or drop standing human-agent working agreements in OmO memory."
---

# `/agreements` — Standing Working Agreements

Manage `system/agreements.md` via `omo-bundle_omo-memory` or `agy-omo memory agreements`:

- `/agreements` or `/agreements list`: `omo_memory(command="agreements", agreements_action="list")`.
- `/agreements add [--project] <text>`: `omo_memory(command="agreements", agreements_action="add", text=..., applies="project"|"global", reason=...)`.
- `/agreements ack <id>`: `omo_memory(command="agreements", agreements_action="ack", agreement_id=<id>, reason=...)` (clears `active`/`needs-human`).
- `/agreements drop <id>`: `omo_memory(command="agreements", agreements_action="drop", agreement_id=<id>, reason=...)`.
