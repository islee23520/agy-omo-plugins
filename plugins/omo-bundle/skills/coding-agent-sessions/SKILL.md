---
name: coding-agent-sessions
description: "Finds, searches, and reads past coding-agent sessions and transcripts across the 6 core harnesses (`agy`, `codex`, `claude`, `opencode`, `hc`, `fap-drivers`) via `omo-native_sessions` MCP and `agy-omo sessions`. Use when recovering prior session context, decisions, errors, or subagent output."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Coding-Agent Sessions (`omo-native_sessions` + `agy-omo sessions`)

Inspect local session history and transcripts across the 6 core coding-agent harnesses using the standalone MIT `omo-native_sessions` MCP server and its matching `agy-omo sessions` CLI. Pair with Antigravity's native `conversations` view when inspecting active `agy` threads.

## Supported Core Harnesses (6 Sources)

| Source | Covers |
|---|---|
| `agy` | Antigravity CLI & App local conversation transcripts |
| `codex` | OpenAI Codex CLI session logs |
| `claude` | Claude Code local project session JSONL logs |
| `opencode` | OpenCode local session store |
| `hc` | Live and historical `herdr-core` (`hc`) terminal logs |
| `fap-drivers` | Optional local For Agent Protocol (`fap-drivers`) child threads |

## MCP Tools (`omo-native_sessions`)

All responses are read-only and secret-redacted automatically before leaving the server.

1. **`sources_list()`**: Check which of the 6 harnesses have readable sessions on this machine and how many sessions are indexed.
2. **`sessions_list(source?, limit?, offset?, cwd?, query?)`**: List sessions newest-first (default `limit: 20`, max `200`). Filter by `cwd` (substring of project directory) or `query` (metadata search).
3. **`sessions_search(query, source?, limit?, cwd?)`**: Search session titles, previews, and redacted transcript tails across one or all harnesses.
4. **`sessions_get(sessionId, source?)`**: Retrieve full metadata and transcript path for a specific session ID.
5. **`transcript_read(sessionId?, source?, path?, fromEnd?, offset?, maxBytes?)`**: Read a multibyte-safe UTF-8 slice of a transcript (`fromEnd: true` reads the tail first; `maxBytes` defaults to `32768`, max `262144`).

## CLI Parity (`agy-omo sessions`)

The CLI emits identical redacted JSON payloads when operating from shell commands:

```bash
agy-omo sessions sources
agy-omo sessions list --source agy --cwd my-repo --limit 15
agy-omo sessions search "migration rollback" --limit 10
agy-omo sessions get <session-id> --source codex
agy-omo sessions transcript <session-id> --source agy --from-end --max-bytes 32768
agy-omo sessions transcript <session-id> --from-start --offset 0 --max-bytes 16384
```

## Recovery Workflow

1. **Scope narrow first**: Pass `cwd` (current repo name or path) and `source` when known so you avoid scanning unrelated workspaces.
2. **Locate before reading**: Run `sessions_search` or `sessions_list` to pinpoint the exact `sessionId` and timestamp.
3. **Read bounded slices**: Start with `transcript_read(..., fromEnd=true, maxBytes=32768)` to inspect outcomes, then page backwards with `offset` or switch to `fromEnd=false` for initial goals and constraints.
4. **Never leak secrets**: Even though `omo-native_sessions` redacts known token/key patterns, avoid quoting raw environment dumps or credentials into summaries or memory files.
5. **Verify against current disk state**: Past transcripts describe historical intent, not guaranteed current code. Always verify claims against the live repository (`git status`, `read_file`) before acting.
