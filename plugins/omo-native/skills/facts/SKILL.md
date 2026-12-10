---
name: facts
description: "Show OmO facts-extraction status and durable fact files, or extract/retry facts into notes/facts/."
---

# `/facts` — Durable Facts Ledger and Extraction

- Default (`/facts`): call `omo_memory_admin(action="facts_status")` (or `agy-omo memory facts`) to inspect `notes/facts/*.md` and `lastFactsAt`.
- Extraction / `/facts retry`: call `omo_memory_prepare_run(persona="facts")` then `invoke_subagent(TypeName="facts", Role="Facts Extractor", Prompt=...)` with `personaContext` to commit atomic facts via `omo_memory_record_fact` / `omo_memory_record_agreement`.
