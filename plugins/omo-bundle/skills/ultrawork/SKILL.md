---
name: ultrawork
description: "Maximum-rigor autonomous execution mode (`ulw` / `ultrawork`): decomposes complex tasks into parallel specialist slices, tracks durable Goal Loop state (`agy-omo loop`), enforces observed verification (`claim-receipt`), and runs independent final gate review before stopping."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Ultrawork (`ulw` — Maximum-Rigor Autonomous Execution)

When `ulw` / `ultrawork` mode is active, drive the task to verified, end-to-end completion without cutting corners, guessing, or stopping prematurely on partial progress.

## 1. Register Durable Goal State Immediately
- Pair Antigravity's native `/goal` + `auto-goal` hook with durable `.omo/ulw-loop/<session>/` checkpoints via `agy-omo loop`:
  ```bash
  agy-omo loop create-goals --session "<conversationId>" --goal "<concise outcome & acceptance checks>"
  ```
- Maintain live progress in `update_steps` so every wave and verification step stays visible.
- Do **not** self-activate `ulw-plan` on a bare `ulw` prompt unless the user explicitly asks for a plan first; inspect the codebase and execute directly with clean decomposition.

## 2. Parallel Specialist Orchestration
- **Stay the Orchestrator**: Keep the main Antigravity session coordinating scope, interfaces, integration, and verification while dispatching parallel slices by category using `[omo-native dispatch]` (or `omo-native_agents.route`):
  - Discovery / docs: `explore`, `librarian`, native `research`.
  - Scoped parallel implementation: `quick`, `unspecified-low`, `unspecified-high`, `deep`, `deep-low`, `visual-engineering`.
  - Hard architecture / reasoning: `architect`, `ultrabrain`.
  - Heavy media / screenshots / PDFs: `multimodal-looker`.
- **Enforce non-overlapping file ownership**: Never assign two concurrent writers to the same file. Use `Workspace="branch"` or disjoint file lists when running parallel workers.
- **No blind polling**: Wait reactively for subagent messages and background command completions instead of `sleep` loops.

## 3. Verification & `claim-receipt` Discipline
Every completion claim MUST be backed by observed tool output captured **after** the latest edit:
1. Read files before overwriting or retrying failed edits.
2. Run real tests, typechecks, linters, builds, and real-surface QA (CLI invocations, browser checks, schema validation) after final changes.
3. For substantive changes, run **one** independent skeptical `gate-reviewer` (`review-work` skill) to audit the final diff and QA evidence; fix every real issue before closing.
4. Checkpoint the Goal Loop only once every acceptance criterion is verified on disk:
   ```bash
   agy-omo loop checkpoint --session "<conversationId>" --status complete --summary "<observed verification>"
   ```

## 4. Boundaries
- Never bypass access controls, WAF/CAPTCHA gates, or ToS boundaries; stop and report blockers cleanly.
- If a genuine owner-level trade-off or irreversible decision arises, interview the user interactively with `ask_question` rather than guessing silently.
- Never add `Co-Authored-By` trailers unless explicitly requested.
