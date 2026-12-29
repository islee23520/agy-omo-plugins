---
name: init-deep
description: "Generates and maintains a hierarchical `AGENTS.md` knowledge base across a repository (root + high-signal subdirectories), paired with `agy-omo init-deep` drift tracking and automatic nested `AGENTS.md` injection. Use when indexing a repo for agents or refreshing stale `AGENTS.md` files."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Init-Deep (Hierarchical `AGENTS.md` Knowledge Base)

Create and maintain a concise, accurate, hierarchical `AGENTS.md` map of a repository so future agent sessions orient immediately without re-scanning the whole tree.

## 1. Inspect Drift & Scope First

Check current coverage and git drift before generating or updating files:

```bash
agy-omo init-deep status --root .
```

- Respect the user's mode preference:
  - `committed`: track `AGENTS.md` files in git (best when root `AGENTS.md` is already tracked or shared with the team).
  - `local`: keep generated notes local/untracked if the repo must not add `AGENTS.md` to commits (confirm via `ask_question` when ambiguous).
- **Important**: Never overwrite live plugin system-prompt rule files (e.g., `plugins/*/rules/AGENTS.md`) as project knowledge docs — those are runtime agent instructions.

## 2. Choose Directory Placement (Signal Over Noise)

Create a root `AGENTS.md` plus child `AGENTS.md` files **only** for subdirectories that have distinct architecture, build/test commands, or domain conventions (typically 2–6 high-value subsystems):
- Skip thin wrappers, generated output (`dist/`, `build/`, `node_modules/`, `.venv/`), vendored trees, or single-file directories.
- Because `omo-native` automatically injects nested `AGENTS.md` context (`nested-agents-md`) when agents read/edit files inside a subdirectory, child `AGENTS.md` files should **never repeat** the root file — document only local architecture, local invariants, and directory-specific gotchas.

## 3. Parallel Exploration & Synthesis

For large repositories, fan out read-only `explore` subagents (or native `run_workflow`) per top-level subsystem to extract verified facts from actual files on disk:
- Entry points, module boundaries, and data flow.
- Exact build, test, lint, typecheck, and deploy commands (verified against `package.json`, `pyproject.toml`, `Cargo.toml`, `Makefile`, CI workflows).
- Non-obvious conventions, cross-OS rules, compatibility floors, and anti-patterns.

## 4. Structure of a High-Signal `AGENTS.md`

Keep root `AGENTS.md` compact (`~60–140` lines) and child `AGENTS.md` even tighter (`~30–80` lines):
- **Overview & Core Thesis**: 2–4 sentences on what the repo/module owns and does not own.
- **Structure & Where to Look**: Compact directory tree + task-to-file lookup table.
- **Conventions & Invariants**: Concrete, enforceable rules (language versions, error handling, locking, naming, safety boundaries).
- **Anti-Patterns**: Specific mistakes that break builds, tests, or contracts.
- **Commands**: Copy-pasteable commands verified to work in this repo.
- **Privacy Gate**: Never write secrets, tokens, personal hostnames, internal IPs, or user-specific absolute paths into `AGENTS.md`.

## 5. Record Snapshot After Writing

Once all `AGENTS.md` files are written and verified accurate against the repository, record the snapshot so startup drift detection resets cleanly:

```bash
agy-omo init-deep record-snapshot --root . --mode <committed|local>
```
