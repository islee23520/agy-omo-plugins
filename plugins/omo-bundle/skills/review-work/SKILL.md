---
name: review-work
description: "Post-implementation gate: run real-surface manual QA yourself, then launch ONE skeptical gate-reviewer to audit fidelity, security, and evidence."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Review Work (Real-Surface QA + Single Independent Gate Reviewer)

Before declaring significant implementation complete or opening a PR, run hands-on verification on the real surface and pass the complete diff + QA evidence through **one** independent, skeptical gate reviewer.

## Phase 1 — Hands-On Real-Surface QA (You Run This First)
Do not delegate blind sign-off before testing the real thing yourself:
1. **Inspect the actual diff**: Run `git status -sb` and `git diff` (against base branch) to confirm every modified/untracked file belongs in scope.
2. **Run automated checks after the final edit**: Execute the relevant unit/integration tests, typechecker, linter, and build commands — record exact commands, exit codes, and counts.
3. **Exercise the real surface**:
   - **CLI / backend / scripts**: Run the real CLI commands, hooks, or MCP tools with realistic inputs and edge cases (error paths, missing files, invalid arguments).
   - **Web / UI**: Inspect the rendered app in a real browser (`visual-qa` skill: desktop + mobile, light + dark, console/network errors, interactive flows).
   - **Cross-OS / config**: Check path handling, permissions, redaction, and schema validation (`agy plugin validate --strict` if editing plugins).
4. **Assemble concrete QA evidence**: Exact commands run, observed outputs/exit codes, screenshots/traces if UI, and any known limitations or untested environments.

## Phase 2 — Launch ONE Independent Gate Reviewer (Never a Panel)
Follow `[omo-native dispatch]` for `gate-reviewer` / `omo-native-gate-reviewer` (under `omo-hybrid`, an independent cross-model `omo-native_agents.run(category="gate-reviewer")` Codex read-only lane; otherwise `invoke_subagent(TypeName="omo-native-gate-reviewer", Model="Gemini Carbon (High)")`).

Provide the gate reviewer a concise, self-contained audit packet:
- **Goal & acceptance criteria** (user request or plan section).
- **Explicit constraints & invariants** (compatibility floors, security/ToS boundaries, privacy rules, file-size limits).
- **Exact diff scope** (base ref / commit range / file list) so the reviewer inspects the real files on disk.
- **Your observed QA evidence** from Phase 1.

Instruct the reviewer to audit across 6 axes and return `APPROVE` or `REQUEST CHANGES` with concrete `file:line` findings:
1. **Goal & completeness**: Does the change actually solve every requirement, including edge cases?
2. **Correctness & concurrency**: Bugs, race conditions, state corruption, error-swallowing, cross-OS traps.
3. **Security & privacy**: Secret leaks, injection vectors, path traversal, privilege escalation, private-infra exposure.
4. **Code quality & maintainability**: Dead code, duplication, over-engineering, AI-slop comments, junk tests.
5. **Missed context**: Unupdated callers, docs, schemas, manifests, or sibling copies.
6. **QA sufficiency**: Are the observed tests and real-surface checks actually strong enough to trust the fix?

## Phase 3 — Close Every Finding Cleanly
- Fix every blocker and legitimate issue found by the gate reviewer.
- Re-run impacted tests and real-surface checks after the final edit.
- If substantive code changed, re-run the gate reviewer on the updated diff until `APPROVE` is earned. Never fabricate or self-sign a gate pass.

## Optional Structured Findings Envelope (for `/reflect`)
When closing a substantive review with recurring lessons, append a trailing `## Structured Findings` fenced JSON block (`{"findings": [{"check": "...", "severity": "high|medium|low", "file_path": "...", "evidence": "...", "suggested_action": "..."}], "checks_run": [...], "summary": "..."}`) without emitting `recurrence` or `risk_level` (computed downstream by `/reflect`).
