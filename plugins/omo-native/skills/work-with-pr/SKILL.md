---
name: work-with-pr
description: >-
  End-to-end pull request workflow: read PR diff/checks via OmO's github Bun
  SDK, address review feedback with tests, and verify CI without raw gh CLI.
---

# Work With PR

Execute pull request inspection, review remediation, and CI verification using OmO 5.1.99's `github` skill and native verification loop.

## Workflow
1. **Inspect PR via `agy-omo gh` (`github` skill)** (never raw `gh` CLI or long `bun -e 'import("/.../omo-ai/...")'` commands):
   - Use short typed commands (`agy-omo gh pr view --repo o/n --number N`, `agy-omo gh pr reviews`, `agy-omo gh pr checks`, or `agy-omo gh eval <<'EOF'`) following `~/.gemini/config/plugins/omo-bundle/skills/github/SKILL.md`.
   - Fetch PR metadata, changed files, inline review comments, and Actions check runs/logs.
2. **Reproduce & Plan Fixes**:
   - Read every touched file in full context (`read_file`), correlate review threads, and reproduce any failing test locally (`run_command`).
   - Delegate heavy media/UI artifacts to `multimodal-looker` and independent code fixes to `deep-low` / `codex-worker` / `claude-worker`.
3. **Verify on Real Surface**:
   - Re-run impacted unit/integration tests, typechecks, and linters after final edits.
   - Follow `git` skill for clean commits (never add `Co-Authored-By` trailers unless requested).
4. **Update PR & Publish Evidence**:
   - Push only when requested/part of PR remediation; reply to review threads concisely with observed verification outputs.
   - Attach or link screenshots, videos, and QA verification evidence directly in the PR or team channel.
