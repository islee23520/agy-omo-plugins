---
name: reflect
description: "Run OmO memory reflection to distill recent session transcripts into durable memory notes and skill audits."
---

# `/reflect` — Session Memory Reflection

1. Call `omo_memory_prepare_run(persona="reflection", recent_sessions=..., conversation_ids=..., focus=...)` via `omo-bundle_omo-memory`.
2. Invoke `invoke_subagent(TypeName="reflection", Role="Memory Reflection Agent", Prompt=...)` with the returned `personaContext` so durable learnings and corrections commit via `omo_memory*`.
3. Report the updated memory files and commit SHAs concisely.
