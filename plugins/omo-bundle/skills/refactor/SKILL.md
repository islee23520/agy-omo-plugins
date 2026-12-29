---
name: refactor
description: "Executes safe, behavior-preserving code refactoring and structural cleanup using LSP reference analysis, AST search, and test-locked incremental steps. Use when simplifying complex modules, splitting oversized files, removing duplication, or modernizing interfaces without changing observable behavior."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Behavior-Preserving Refactoring

Refactor code cleanly with zero accidental behavior changes. Pair Antigravity's native `teamwork` / `swarm` primitives (for multi-module migrations) with `omo-native_lsp`, `omo-bundle_ast-grep`, and strict test-locked checkpoints.

## 1. Lock Behavior Before Touching Structure
1. **Define the exact scope & boundary**: State what is changing structurally and what external contracts (CLI flags, JSON schemas, exports, exit codes, file formats) MUST remain 100% invariant.
2. **Run baseline verification first**: Execute the existing test suite, typechecker, and linter (`pytest`, `npm test`, `cargo test`, `go test`) and confirm green (or record exact pre-existing failures).
3. **Fill characterization gaps**: If the target code lacks coverage around its public behavior, add targeted behavioral tests *before* moving code so regressions surface immediately.

## 2. Map Blast Radius Mechanically
Never refactor by guessing call sites:
- Use `omo-native_lsp` (`find_references`, `symbols`, `prepare_rename`, `rename`) to locate every typed caller, export, and override.
- Use `omo-bundle_ast-grep` (`search`, `rewrite` with `apply: false` preview) for structural syntax migrations across files.
- Use `rg` to check dynamic references: config files, CLI entrypoints, docs, plugin JSON manifests, serialization keys, and test fixtures.

## 3. Decompose by Responsibility, Not Arbitrary Line Counts
Good refactoring improves cohesion and reduces cognitive load:
- **Split along natural seams**: pure domain logic vs. I/O/subprocess boundaries, data models vs. orchestration, parsing vs. rendering.
- **Preserve backward-compatible facades** when external callers import top-level symbols (re-export intentionally if part of public API; delete dead internal helpers cleanly instead of hoarding compatibility shims).
- **Avoid premature abstraction**: Extract a shared helper only when 2+ real callers share the same invariant, not to hide 3 lines behind indirection.
- **Keep steps atomic**: Prefer small, reviewable transformations where tests pass after each step rather than one giant tangled diff.

## 4. Post-Refactor Verification
1. Re-run `omo-native_lsp` `diagnostics` across all touched files (zero new type/import errors).
2. Re-run the full relevant test suite, linter, and build after the final edit.
3. Review `git diff --stat` and `git diff` to confirm:
   - No unintended behavior changes or silent error-handling regressions.
   - No orphaned imports, dead helpers, or half-migrated call sites.
   - Comments remain concise and non-redundant.
