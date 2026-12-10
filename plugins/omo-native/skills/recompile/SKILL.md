---
name: recompile
description: "Bust OmO's memfs projection cache so the next turn recompiles system and external memory projections fresh from HEAD."
---

# `/recompile` — Refresh Memory Prompt Projection

Use this skill when the user invokes `/recompile`:

1. Call `omo_memory_admin(action="recompile")` (or run `agy-omo memory recompile`).
2. Confirm that the projection cache nonce was updated and that the next turn will recompile `<self>`/`<memory>`/`<external_projection>` directly from `HEAD`.
