---
name: onboarding
description: "Guide a user through agy-omo setup: harness readiness, statusline, memfs init, init-deep AGENTS.md indexing, and hc fleet sync."
---

# `/onboarding` — Guided `agy-omo` Workspace Setup

Walk the user through setup in their language, checking real state first:

1. Run `agy-omo status` (or `agy-omo doctor`) to inspect `omo-ai`, `codex`, `claude`, `agy` 3P, `hc` fleet, and Astra policy.
2. Check OmO memory (`omo_memory_status()`): if uninitialized, offer `/memory` / `omo_memory(command="init")` and record initial preferences via `omo_memory_record_fact`.
3. Check project `AGENTS.md` coverage (`agy-omo init-deep status --root .`): if `coverage-gap` or drift triggers, offer `/init-deep`.
4. Offer optional `/sl` statusline configuration and `hc` fleet sync (`agy-omo fleet --hot-reload-lanes`) via `ask_question`.
