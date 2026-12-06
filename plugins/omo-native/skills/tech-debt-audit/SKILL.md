---
name: tech-debt-audit
description: >-
  Systematic multi-angle technical debt audit combining AST pattern search, LSP
  reference analysis, complexity/coupling checks, and prioritized remediation.
---

# Tech Debt Audit

Audit a repository or subsystem for structural debt without guesswork, backing every finding with exact file paths, symbol names, and observed evidence.

## Audit Lenses
1. **Dead & Unreferenced Code**: Run `omo-native_lsp` (`lsp_find_references`, `lsp_diagnostics`) and `omo-bundle_ast-grep` (`scan` / `search`) to locate orphan exports, unreachable branches, and deprecated shims.
2. **Oversized Modules & Coupling**: Measure pure LOC, parameter counts, duplicated helpers, broad exception handlers, and weak types (`object`/`Any`/suppression comments).
3. **Test Suite Integrity**: Check for slow sleeps, skipped tests, prose pins, mock echoes, or missing boundary/failure coverage (`programming` skill testing rules).
4. **Dependency & Config Drift**: Inspect stale lockfiles, hardcoded host paths, and inconsistent environment handling across platforms.

## Deliverable Format
- Classify findings by severity (`P0` correctness/crash -> `P1` maintainability/duplication -> `P2` cleanup), citing exact `file:line` references and concrete remediation steps.
- Only propose edits after verifying current callers via LSP/grep; when fixing, follow `refactor` and `remove-ai-slops` behind green tests.
