---
name: onboarding
description: "Guide a user through agy-omo v4.0 standalone setup: MIT engines (agent-lsp, cua-driver, bsk, gh), codex/claude/hc readiness, statusline, memfs init, init-deep, and hc fleet sync."
---

# `/onboarding` — Guided `agy-omo` Workspace Setup

Walk the user through setup in their language, checking real state first:

1. Run `agy-omo status` (or `agy-omo doctor`) to inspect `codex`, `claude`, `agy` 3P, `hc` fleet, `gh`, `ast-grep`, `agent-lsp` (`agy-omo lsp doctor`), `cua-driver` (`agy-omo desktop doctor`), and `bsk` (`agy-omo browser doctor`).
2. Check local git-backed memory (`omo_memory_status()`): if uninitialized, offer `/memory` / `omo_memory(command="init")` and record initial preferences via `omo_memory_record_fact`.
3. Check project `AGENTS.md` coverage (`agy-omo init-deep status --root .`): if `coverage-gap` or drift triggers, offer `/init-deep`.
4. Offer optional `/sl` statusline configuration, missing MIT engine installs (`agy-omo lsp install`, `agy-omo desktop install`), and `hc` fleet sync (`agy-omo fleet --hot-reload-lanes`) via `ask_question`.
