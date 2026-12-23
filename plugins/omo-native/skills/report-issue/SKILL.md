---
name: report-issue
description: File reproducible agy-omo-plugins functional bugs from any connected hc fleet session to GitHub Issues (secret-redacted, host-anonymized by default, deduplicated, auto-relayed over hc) so the configured watcher dispatches fixes to the local-policy maintainer session and redeploys across the fleet.
---

# `/report-issue` — Automated Fleet Issue Channel

Report reproducible `agy-omo-plugins` bugs from any connected `hc` machine to GitHub Issues without exposing personal infrastructure topology in public repos or issue bodies.

## Workflow
1. **Connected `hc` Session** runs `agy-omo report-issue ...` (redacts secrets, anonymizes hostname/terminal/cwd by default unless `--include-host` is passed, computes a 12-char SHA-256 fingerprint, deduplicates against open `auto-reported` issues, and relays via `hc` using `relay_machines` from local `~/.omo/maintainer-channel.json` or `AGY_OMO_RELAY_MACHINES`).
2. **Watcher Host (configured privately outside git)** polls open issues with strict author allowlisting (`allowed_authors`).
3. **Maintainer Dispatch (`<maintainer-host>/<preferred-terminal>`)** runs `agy-omo dispatch-issue dispatch --issue <N>`, routing solely from machine-local `~/.omo/maintainer-channel.json` (never hardcoded in the repository).

## Common Commands
```bash
# Configure private routing/relay policy locally (never commit to git)
agy-omo dispatch-issue init --allow-author <github-user> --machine <maintainer-host> \
  --terminal <preferred-terminal> --fallback-name agy-omo-maintainer \
  --cwd <repo-path> --relay-machine <relay-host>

# Check local GitHub auth, hc relay availability, and open auto-reported count
agy-omo report-issue status

# Dry-run preview (anonymized host-<8hex>, secret-redacted Markdown + fingerprint)
agy-omo report-issue --dry-run --title "Short title" --component cli --summary "What broke" --with-doctor

# File (or deduplicate-comment on an existing matching open issue)
agy-omo report-issue --title "Short title" --component fleet \
  --summary "What broke" --repro "Steps to reproduce" \
  --expected "Expected behavior" --actual "Actual behavior" \
  --logs "Sanitized error snippet" --with-doctor

# List auto-reported issues
agy-omo report-issue list --state open
```

## Valid `--component` Values
`hooks`, `mcp`, `cli`, `statusline`, `fleet`, `fap`, `memory`, `skills`, `other`

## Privacy, Safety & Loop Guards
- Never store real hostnames, terminal IDs, conversation IDs, or relay priorities in public repositories; keep them in machine-local `~/.omo/maintainer-channel.json` (or `AGY_OMO_RELAY_MACHINES`).
- Public issue reports anonymize `host`/`hc_machine` to `host-<8hex>` and `terminal` to `redacted` by default (`--include-host` opts in explicitly).
- Refuses to auto-file while `AGY_OMO_MAINTAINER_FIXING=1` unless `--force` is passed.
- Uses OmO's typed GitHub CLI (`agy-omo gh`) with temp `--input` JSON files across macOS, Linux, and Windows (never raw `gh` or `curl`).
