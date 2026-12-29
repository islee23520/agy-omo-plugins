---
name: github
description: "Performs GitHub operations (PRs, reviews, CI check waiting, safe head-SHA merges, issues, Actions logs, releases, and REST API calls) through the standalone MIT `agy-omo gh` wrapper with automatic token redaction and safety guards. Use for all GitHub work; use `git` for local commits and rebases."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# GitHub Workflow (`agy-omo gh` Standalone MIT Wrapper)

Use `agy-omo gh` for all GitHub interactions. It wraps the official GitHub CLI (`gh`) with automatic credential/token redaction, non-interactive pager hygiene (`GH_PAGER=cat`, `NO_COLOR=1`), structured JSON CI waiters (`pr-wait`, `run-wait`), head-SHA-locked merges (`pr-merge`), and clean REST API calls (`api rest`).

## 1. Authentication & Readiness

```bash
agy-omo gh auth status
```

If `gh` is missing, install it from `https://cli.github.com/` (`brew install gh`, `winget install GitHub.cli`, or OS package manager) and authenticate with `gh auth login`.

## 2. Core Commands

### Pull Requests
```bash
# View PR metadata, diff, files, and review threads
agy-omo gh pr view <number> -R <owner/repo> --json number,title,state,headRefOid,url,reviews,comments
agy-omo gh pr diff <number> -R <owner/repo>
agy-omo gh pr checks <number> -R <owner/repo>

# Create a PR cleanly (body from file or stdin; never leak secrets)
agy-omo gh pr create -R <owner/repo> --title "..." --body-file /tmp/pr-body.md

# Wait for all PR checks to settle (structured JSON; exit 0=pass, 1=fail, 124=timeout)
agy-omo gh pr-wait <number> -R <owner/repo> --timeout 600 --interval 10

# Safe merge locked to the exact verified head commit SHA (fails closed if new commits arrived)
agy-omo gh pr-merge <number> -R <owner/repo> --match-head-sha <40-hex-sha> --squash --delete-branch
```

### Actions & CI Debugging
```bash
# List recent runs & wait on a workflow run
agy-omo gh run list -R <owner/repo> --limit 10
agy-omo gh run-wait <run-id> -R <owner/repo> --timeout 600 --interval 10

# Inspect failed job logs only
agy-omo gh run view <run-id> -R <owner/repo> --log-failed
```

### Issues & Releases
```bash
agy-omo gh issue list -R <owner/repo> --state open --limit 30
agy-omo gh issue view <number> -R <owner/repo>
agy-omo gh issue create -R <owner/repo> --title "..." --body "..."
agy-omo gh release list -R <owner/repo> --limit 10
```

### Typed REST API (`api rest`)
```bash
# GET with query parameters
agy-omo gh api rest GET repos/<owner>/<repo>/pulls/<number>/comments --query per_page=50

# POST/PATCH with JSON payload
agy-omo gh api rest POST repos/<owner>/<repo>/issues/<number>/labels --body-json '{"labels":["bug"]}'
```

## 3. Safety & Hygiene Rules
- **Always lock merges with `--match-head-sha`**: Fetch `headRefOid` after QA/CI passes and pass it to `agy-omo gh pr-merge` so unreviewed force-pushes cannot sneak into a merge.
- **No external mutation without intent**: Do not merge PRs, close issues, edit branch protection, or publish releases unless explicitly requested by the user or required by the active task.
- **No secret or private-infra leaks**: Redact tokens, local absolute paths, and internal hostnames before posting any issue body, PR comment, or public log snippet.
- **Use background `run_command` for long CI waits**: When running `pr-wait` / `run-wait`, let background command completion notify you instead of writing manual `sleep` polling loops.
