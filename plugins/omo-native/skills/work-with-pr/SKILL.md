---
name: work-with-pr
description: >-
  End-to-end pull request workflow: read PR diff/checks via the standalone MIT
  `agy-omo gh` wrapper, address review feedback with tests, and verify CI safely
  with `pr-wait` and `--match-head-sha` merges.
---

# Work With PR

Execute pull request inspection, review remediation, and CI verification using the standalone MIT `github` skill (`agy-omo gh`) and native verification loop.

## Workflow
1. **Inspect PR via `agy-omo gh` (`github` skill)**:
   - Use short typed commands (`agy-omo gh pr view <N> -R o/n --json number,title,state,headRefOid,reviews,comments`, `agy-omo gh pr diff <N> -R o/n`, `agy-omo gh pr checks <N> -R o/n`, `agy-omo gh pr-wait <N> -R o/n`, or `agy-omo gh api rest GET repos/o/n/pulls/<N>/comments`) following `plugins/omo-bundle/skills/github/SKILL.md`.
   - Fetch PR metadata, changed files, inline review comments, and Actions check runs/logs with automatic token redaction.
2. **Reproduce & Plan Fixes**:
   - Read every touched file in full context (`read_file`), correlate review threads, and reproduce any failing test locally (`run_command`).
   - Delegate heavy media/UI artifacts to `multimodal-looker` and independent code fixes to `deep-low` / `codex-worker` / `claude-worker`.
3. **Verify on Real Surface**:
   - Re-run impacted unit/integration tests, typechecks, and linters after final edits.
   - Follow `git` skill for clean commits (never add `Co-Authored-By` trailers unless requested).
4. **Update PR, Wait for CI & Publish Evidence**:
   - Push only when requested/part of PR remediation; reply to review threads concisely with observed verification outputs.
   - Use `agy-omo gh pr-wait <N> -R o/n` to verify green CI and `agy-omo gh pr-merge <N> -R o/n --match-head-sha <sha>` whenever merging so unreviewed force-pushes are blocked.
   - Attach or link screenshots, videos, and QA verification evidence directly in the PR or team channel.
