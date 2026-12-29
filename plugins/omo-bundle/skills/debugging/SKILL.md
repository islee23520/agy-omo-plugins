---
name: debugging
description: "Runs a disciplined, hypothesis-driven debugging loop across any language or runtime: deterministic reproduction, narrow localization, orthogonal root-cause verification, minimal fix, and regression test lock. Use for crashes, wrong output, race conditions, hangs, leaks, or flaky tests."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Debugging (Hypothesis-Driven Root-Cause Loop)

Pair Antigravity's native `/boost` reasoning mode with this structured debugging protocol. Never guess-and-patch blindly; prove the mechanism first, fix the root cause, and lock it with a failing-then-passing regression test.

## 1. Establish a Deterministic Reproducer First
- Capture the exact failing command, input payload, environment (OS, runtime version, working directory), full stack trace, and observed vs. expected output.
- Shrink the reproducer to the smallest command or unit test that reliably fails (`exit != 0` or wrong assertion).
- For intermittent races or flakes, run repeated iterations (e.g., 10–20 loops, stress concurrency, or deterministic seed/clock control) until you can trigger or measure failure rate reliably.
- If the bug is a regression, consider `git bisect` (`git` skill) to pinpoint the exact introducing commit.

## 2. Form and Rank Falsifiable Hypotheses
- Read the actual failing code path end-to-end (`read_file`, `omo-native_lsp` `goto_definition`/`find_references`, `omo-bundle_ast-grep`) — never rely on memory or assumed abstractions.
- Write down 2–3 concrete, mutually distinguishable hypotheses for the root cause.
- For each hypothesis, identify **one cheap observation** (targeted log, debugger breakpoint, invariant assertion, minimal probe script, or state dump) that definitively confirms or eliminates it.

## 3. Execute Tight Diagnostic Probes
- Instrument boundaries: input parsing, state transitions, lock acquisition, IPC/subprocess exit codes, network serialization, and error-swallowing `try/except` blocks.
- Watch for common root-cause classes:
  - **Concurrency / lifecycle**: race conditions, stale caches, unclosed file descriptors, orphaned subprocesses, signal handling, lock ordering.
  - **Data & encoding**: UTF-8/CRLF/path-separator differences across POSIX and Windows, timezone/DST skew, floating-point rounding, silent `None`/empty coercion.
  - **Environment / config**: PATH differences in non-login shells, symlink resolution, stale build artifacts, shadow imports.
- Escalate stubborn logic/architecture bugs to `ultrabrain` or `deep` (`omo-native_agents.run` per `[omo-native dispatch]`) with the minimal reproducer and ruled-out hypotheses so they inspect from a fresh angle.

## 4. Fix the Root Cause & Lock with a Regression Test
1. **Remove diagnostic clutter** before finalizing (keep only intentional structured logging).
2. **Apply the smallest clean fix** at the actual root cause — avoid symptom-masking retries, arbitrary `sleep()` calls, or broad exception swallowing.
3. **Write a regression test** that:
   - Fails deterministically *before* the fix (prove it catches the bug).
   - Passes *after* the fix.
   - Asserts real behavior, not mock echo or source-code grep.
4. **Verify broadly**: Run the new regression test, the full affected test suite, and typecheck/lint checks after your final edit. Report exact observed commands and exit codes.
