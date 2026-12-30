---
name: dream
description: "Run multi-conversation OmO memory consolidation (dream) with optional --auto, --recent N, --conversation, --to <doc>, and focus."
---

# `/dream` — Multi-Conversation Memory Consolidation

1. Call `omo_memory_prepare_run(persona="dream", recent_sessions=..., conversation_ids=..., target_doc=..., focus=...)` via `omo-bundle_omo-memory` (mapping `--recent N`, `--conversation <ids>`, `--to <doc>`, and `[focus]` when supplied).
2. Invoke `invoke_subagent(TypeName="dream", Role="Memory Dream Consolidator", Prompt=...)` passing the returned `personaContext` and instructing it to consolidate `notes/`/`people/`/`system/` via `omo_memory*` using `expected_sha256` from `omo_memory_read` on edits/deletes/renames, while treating `delete`/`merge`/`system/*` edits as high-risk (curator-reviewed before applying) and respecting token budgets.
3. Summarize the resulting commits and `system/` token budget.
