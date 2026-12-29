---
name: remove-ai-slops
description: "Removes AI-generated code smells, redundant narrating comments, speculative dead wrappers, defensive bloat, and junk tests from branch changes or target files behind regression verification. Use when asked to clean up, deslop, tighten, or prune recent code and test changes."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Remove AI Slops (Diff & Test Cleanup)

Audit a branch diff (`git diff main...HEAD`) or explicit file list and strip low-value AI-generated clutter while keeping 100% of genuine functionality and behavioral test coverage intact.

## 1. Scope & Baseline First
1. Identify exact files in scope (changed files on current branch or user-specified paths). Do not wander into unrelated legacy modules.
2. Run the current test suite and linter before editing so you have a clean baseline.

## 2. Production Code Slop Patterns to Eliminate
- **Narrating comments**: Comments that restate the next line verbatim (`# increment counter`, `// return result`, section-divider banner walls). Keep only comments that explain *why*, invariants, subtle edge cases, or safety/protocol constraints.
- **Speculative abstractions & pass-through wrappers**: Single-use helper classes, trivial 1-line delegation wrappers, unused config knobs, or `if False:` / dead fallback branches written "just in case".
- **Redundant defensive bloat**: Repeated `isinstance`/null checks on values already guaranteed by types or immediate prior validation, or broad `try/except Exception: pass` blocks that mask real failures.
- **Over-engineered verbosity**: Multi-level `if/else` chains where a small lookup dict, early return, or standard library helper is clearer and shorter.
- **Shadowed or dead symbols**: Unused imports, stale variables, leftover debug prints, and duplicate helper functions that already exist elsewhere in the repo.

## 3. Junk-Test Audit (Prove Before Cutting)
Inspect new or modified tests against the 4-question gate (`programming` skill). Only cut or rewrite a test after proving it matches a junk class:
1. **Prose pin**: Breaks if user-facing phrasing or markdown wording changes slightly without affecting semantics.
2. **Source-code grep**: Reads implementation source text to assert an identifier or literal string exists instead of executing behavior.
3. **Mock echo**: Mocks the very component under test so the assertion merely verifies the mock's own canned return value.
4. **Copied inventory**: Mirrors a production list/dict verbatim in the test and checks equality with zero behavioral exercise.
5. **Duplicate tautology**: Repeats an identical scenario already covered by a stronger end-to-end or unit test in the same suite.

When a junk test hides a real untested behavior, **replace** it with a genuine behavioral test rather than leaving a coverage hole.

## 4. Verification & Reporting
1. Re-run tests, typecheck, and linters after every cleanup batch.
2. Inspect `git diff` to verify zero unintended behavior regressions.
3. Summarize removals concisely by category (comments, dead wrappers, defensive bloat, junk tests replaced/pruned) with observed test results.
