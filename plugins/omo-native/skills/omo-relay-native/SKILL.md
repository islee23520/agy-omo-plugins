---
name: omo-relay-native
description: "Native Antigravity replacement for OmO's `omo-relay` (`bunshin-ts` + `thread-sdk`) backed by `omo-native_relay` MCP over `hc` (`doriface-host`) mesh."
---

# omo-relay-native — Multi-Machine Relay & Thread Control over `hc`

Use `omo-native_relay` MCP tools whenever an OmO skill (`omo-relay`) or user task targets another machine, requests a fleet fan-out, or manages cross-machine agent threads.

## Tool Mapping (`omo-relay` -> `omo-native_relay`)

| OmO Relay (`bunshin-ts` / `thread-sdk`) | `omo-native_relay` MCP Tool | Behavior |
|---|---|---|
| `fleet.listMachines()` | `relay_list_machines` | Lists `local` + all `hc machine ls` peers (`online`, `state`, `why`) |
| `m.shell(cmd, { cwd, timeoutMs })` | `relay_shell` | Runs shell command on `local` or `hc exec --on <machine>` |
| `onEveryMachine(...)` / `onMachines(...)` | `relay_fanout` | Runs in parallel across `"all"` or selected peers; skips offline peers without failing wave |
| `m.readText(path)` | `relay_read_file` | Reads file with optional `startLine` / `endLine` / `maxBytes` |
| `m.write(path, text)` | `relay_write_file` | Writes UTF-8 file with optional `createParentDirs` |
| `m.edit(path, { exact, replacement })` | `relay_edit_file` | Replaces exact unique string (`not_found` if absent) |
| `m.grep(dir, pattern)` | `relay_grep` | Regex search across directory |
| `tool.thread_list` | `relay_thread_list` | Lists persistent `hc` terminals |
| `tool.thread_create` | `relay_thread_create` | Spawns `hc run --bg` worker (`codex-*` / `claude-*`; blocks subordinate `agy-orch`/`agy-neon`) |
| `tool.thread_read` | `relay_thread_read` | Reads terminal metadata & tail output |
| `tool.thread_send` | `relay_thread_send` | Sends text to terminal (`hc send`) |
| `tool.thread_close` | `relay_thread_close` | Terminates terminal (`hc kill`) |

## Guardrails
- Always inspect every per-target `fulfilled` / `rejected` / `skipped` outcome in `relay_fanout` results.
- Never retry an entire wave because one machine failed; retry only the failed target.
- Never launch subordinate `agy-orch` / `agy-neon` threads for routine worker tasks (`policy_blocked`).
