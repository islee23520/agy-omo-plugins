---
name: remove-deadcode
description: >-
  Safely detect and remove unused exports, orphan files, dead branches, and
  obsolete tests using LSP references, AST search, and test verification.
---

# Remove Deadcode

Safely prune dead code and redundant shims behind passing tests, zero guesswork.

## Protocol
1. **Verify Zero Callers First**:
   - Use `omo-native_lsp` (`lsp_find_references`, `lsp_symbols`) and `rg` / `omo-bundle_ast-grep` across the entire repo (and plugin/config strings) before marking any symbol unused.
   - Check dynamic entrypoints (`hooks.json`, `mcp_config.json`, CLI `__main__`, `tests/`, reflection/import tables) so runtime-loaded helpers are never deleted.
2. **Remove Cleanly in Small Batches**:
   - Delete dead functions, imports, unused variables, and obsolete feature flags via `edit_file`.
   - For AI-generated boilerplate and junk tests, also apply `remove-ai-slops`.
3. **Lock With Real Verification**:
   - Run full test suite, typecheck, and linter after every removal batch (`run_command`).
   - Confirm `git diff` removes only verified unreachable code and preserves public contracts and documentation integrity.
