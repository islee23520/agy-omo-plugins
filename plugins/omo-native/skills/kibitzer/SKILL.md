---
name: kibitzer
description: "Run a strictly read-only Kibitzer pass to surface relevant non-system memory observations for the active task."
---

# `/kibitzer` — Read-Only Memory Advisor

1. Call `omo_memory_prepare_run(persona="kibitzer")` via `omo-bundle_omo-memory`.
2. Invoke `invoke_subagent(TypeName="kibitzer", Role="Kibitzer Advisor", Prompt=...)` passing `personaContext` (strictly read-only; queues valid observations via `omo_memory_nudge`).
