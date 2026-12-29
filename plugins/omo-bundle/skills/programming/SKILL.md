---
name: programming
description: "Applies strict modern engineering standards across Python, Rust, TypeScript, JavaScript, and Go (typed errors, exhaustive handling, Python 3.8+ compatibility & 250-LOC modularity hygiene, and the 4-question meaningful-test gate). Use when writing, modifying, or reviewing production code or tests."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Strict Modern Programming & Test Engineering

Apply disciplined, strongly typed, maintainable code standards and meaningful verification whenever authoring or reviewing `.py`, `.rs`, `.ts`, `.js`, or `.go` files and test suites.

## 1. Core Engineering Standards (All Languages)
- **Make illegal states unrepresentable**: Model domain states with tagged unions / enums / dataclasses / `TypedDict` / structs rather than loose stringly-typed dicts or magic flags.
- **Typed, actionable errors**: Never swallow exceptions with bare `except:` or empty `catch {}`. Propagate typed errors with context, handle boundary failures explicitly, and fail closed on security or integrity checks.
- **Small, cohesive modules**: Keep functions focused and files modular (in Python plugin/tooling codebases, respect the `<= 250` pure-LOC ceiling and split cleanly by responsibility rather than cramming logic).
- **Exhaustive branching**: Handle every enum/union variant explicitly (Rust `match`, TypeScript `never` exhaustiveness check, Python explicit validation) so adding a new variant triggers a compile or type error rather than silent fallthrough.
- **Cross-OS & resource safety**: Close handles/processes cleanly (`with` / `defer` / `finally` / RAII), normalize paths cleanly across POSIX and Windows, use atomic writes (`temp + os.replace`) for state files, and never use blind `sleep()` to synchronize concurrency.

## 2. Language-Specific Hygiene
- **Python**: Maintain compatibility with the repo's minimum version (e.g., Python 3.8+ with `from __future__ import annotations`, avoiding `str.removeprefix`, runtime `A | B` in `isinstance`, and backslashes inside f-string `{...}` expressions when targeting 3.8/3.9). Type-annotate public signatures; avoid unannotated `Any`/`dict`/`object` escapes.
- **TypeScript / JavaScript**: Prefer `strict: true`, `unknown` over `any` at boundaries, explicit schema validation on external inputs, and `AbortSignal`/cleanup for async operations.
- **Rust**: Avoid `.unwrap()`/`.expect()` on fallible runtime input (use `?` and typed `thiserror`/`Result`), keep `unsafe` isolated with explicit `// SAFETY:` invariants, run `cargo clippy`.
- **Go**: Check every `error`, wrap with `fmt.Errorf("...: %w", err)`, propagate `context.Context`, avoid goroutine leaks, run `go vet` and `-race`.

## 3. The 4-Question Meaningful-Test Gate

Before adding, editing, or keeping any test, it MUST pass all four questions:
1. **What real user-visible or contract behavior fails if this test breaks?** (If none, do not write it.)
2. **Could a real bug slip past this test because it mocks the unit under test?** (Test real logic and real state transitions; mock only external network/OS boundaries.)
3. **Does this test break on harmless refactoring?** (Never pin prose wording, internal helper names, regex greps over source text, or copied constant inventories.)
4. **Did I observe this test fail when the bug/missing feature is present, and pass after the fix?** (Verify both directions where practical.)

### Forbidden Junk-Test Classes
- **Prose pins**: asserting exact copy/doc strings instead of behavior.
- **Source greps**: reading `.py`/`.ts` files as text to check whether a function name appears instead of executing the code.
- **Mock echoes**: mocking a function to return `X` and asserting the mock returned `X`.
- **Copied inventories**: duplicating a production list verbatim in a test to assert `PROD == COPY`.
