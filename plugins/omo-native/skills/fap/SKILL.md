---
name: fap
description: "Run coding agents locally or across the Doriterm/hc mesh via FAP (For Agent Protocol, islee23520/fap) and its reference host `fap-drivers` (sisyphuslabs/fap-drivers), with optional `omo-skills` POSIX handover. Use when delegating structured background threads across agy, Claude Code, Codex, omp, omo, OpenCode, or T3 Code, calling `omo-native_fap` MCP tools, running `agy-omo fap`, or installing/checking `fap-drivers`."
---

# FAP (`For Agent Protocol`) & `fap-drivers`

FAP ([`islee23520/fap`](https://github.com/islee23520/fap), upstream [`sisyphuslabs/fap`](https://github.com/sisyphuslabs/fap)) defines one thread wire for running coding agents in the background on this machine or across remote machines. [`sisyphuslabs/fap-drivers`](https://github.com/sisyphuslabs/fap-drivers) (aligned with PR #114 / `171784a`) is the reference host supporting `agy`, `agy-acp`, `claude`, `claude-acp`, `codex`, `fx`, `omp`, `omo`, `omo-compatible`, `opencode`, and `t3code`.

## Platform & Runtime Requirements

- **POSIX (`macOS` / `Linux`) + `bun >= 1.5.0` required locally**: upstream `fap-drivers` relies on POSIX runtime primitives (`openat-ffi.ts`, `exec-harness.ts`).
- **Windows behavior**: `fap_installer` (`agy-omo fap install`) refuses local installation on Windows, and `omo-native_fap` MCP serves the `fap_status` fallback pointing to `omo-native_relay` over `hc` (to run threads on connected POSIX fleet hosts) or native `agy` `invoke_subagent` / `swarm`.

## Three Ways to Use FAP in `agy-omo-plugins`

1. **SDK-First Typed Bun Interface (`scripts/sdk.ts` & `agy-omo fap eval`)**:
   - Upstream `scripts/sdk.ts` exposes the SDK-first `sdk` namespace alongside `op_list()`, `harness`, `eventLine`, `LEVELS`, and `PRESETS`, plus backward-compatible top-level `connect`, `brief`, `REPORT_SCHEMA`, and `parseReport`.
   - `agy-omo fap eval` pre-imports `connect`, `brief`, `REPORT_SCHEMA`, and `parseReport`; import `scripts/sdk.ts` directly when using `op_list()`, `harness`, `eventLine`, `LEVELS`, `PRESETS`, `scripts/hc.ts`, or `scripts/borrow.ts`:
   ```sh
   agy-omo fap eval <<'EOF'
   const fap = connect();
   const made = await fap.thread_create({
     harness: "codex",
     cwd: process.cwd(),
     json_schema: REPORT_SCHEMA,
     checks: ["bun test"],
     prompt: brief({ goal: "Inspect failing test", verify: ["bun test"], done: ["Report root cause"] }),
   });
   if (made.kind === "error") throw new Error(`${made.error.code}: ${made.error.next_action}`);
   return { thread: made.thread.thread, watch_command: made.prompt.watch_command };
   EOF
   ```
   - Watch turns using `made.prompt.watch_command` (or `receipt.watch_command` from `thread_send`) via a background `run_command` task so you wake up on `turn_ended`/`idle` — **never** poll `thread_read` in a loop and **never** `sleep`.
   - Upstream capabilities supported on `thread_create` / `thread_send` / `connect`:
     - `attachments`: absolute paths on the target machine (images, audio, video, or files) passed natively rather than as prompt text.
     - `secrets`: `connect({ secrets: { HEADER: value } })` to mask constructed auth headers/tokens alongside `env`.
     - `checks`: runner-executed verification commands returning observed `turn.checks` receipts.
     - `scripts/hc.ts` & `scripts/borrow.ts`: upstream `hc` mesh bridge and borrowed-session helpers.

2. **MCP server (`omo-native_fap`)**:
   - Exposes `fap-drivers` as stdio MCP tools (`harnesses`, `models`, `fleet`, `devices`, `thread_create`, `thread_send`, `thread_read`, `thread_interrupt`, `thread_close`, `thread_list`, `thread_rename`, `thread_retract`, `thread_set_model`, `thread_set_reasoning`, `thread_config_get`, `thread_config_set`, `lane_*`, `writes_handoff`, `request_answer`, `sessions`, `install`, `account_login`, `account_logout`, `entity_cancel`).
   - If `bun`, `fap-drivers`, or a POSIX OS is missing, falls back cleanly to `fap_status` with platform/install guidance (and `omo-native_relay` over `hc` on Windows).

3. **Short CLI (`agy-omo fap`)**:
   ```sh
   agy-omo fap status              # check bun, fap-drivers root, links, defaults.json
   agy-omo fap install             # clone sisyphuslabs/fap-drivers & link skill dirs (POSIX only)
   agy-omo fap update              # git pull --ff-only
   agy-omo fap harnesses           # list available local drivers and probe reasons
   agy-omo fap fleet               # inspect threads across machines
   agy-omo fap thread list
   ```

## Cross-Machine Threads Over Doriterm / `hc` Mesh

Combine FAP with [`sisyphuslabs/doriterm`](https://github.com/sisyphuslabs/doriterm) (`hc machine ls`):

```js
const fap = connect();
const far = fap.device("<machine-name>"); // any connected hc mesh machine
const made = await far.thread_create({ harness: "codex", prompt: "Reply with: pong" });
```

Install `fap-drivers` on remote POSIX peers with `agy-omo fap install` (or `fap.device("<name>").install()`).

## `agy-omo.jsonc` Policy Reminder

- Honor `cross_harness.disabled_harnesses` in `~/.omo/agy-omo.jsonc` (e.g., do not route to disabled harnesses such as `claude`).
- Respect the Astra lane concurrency cap (`task.model_concurrency`, default `1` active Astra lane).
- Never launch subordinate `agy` / `agy-orch` / `agy-carbon` / `agy-neon` threads for routine worker, review, or research tasks (multi-lane `agy` is reserved only for genuinely independent epics/repos/worktrees).

## Optional External POSIX Handover (`omo-skills`)

`omo-skills` is an **optional external POSIX handover** for non-OmO `fap-drivers` child threads. Manage it via `agy-omo omo-skills <status|install|update|sync|uninstall>` (clones `sisyphuslabs/omo-skills`, runs upstream `install.sh`, and safely wires `~/.config/fap-drivers/defaults.json` strictly within its 4-key schema; fails closed on Windows):

```sh
agy-omo omo-skills status
agy-omo omo-skills install
agy-omo omo-skills sync
```

For project-scoped memory repos (`<slug>-<8hex>/repo`), `child_fabric.run_fap_child` passes `OMO_MEMORY_DIR` automatically when invoking FAP threads (`omo` and `omo-compatible` threads are skipped automatically by `fap-drivers`).

**NEVER** bridge raw `FAP_DRIVERS_SKILL_ROOTS` or `FAP_DRIVERS_MEMORY_ROOT` into `agy` — doing so bypasses `agy-omo`'s ToS sanitization and `RepoWriteLock` protections.

## Discipline

- Never pass secrets in `preamble` or prompts; hand credentials through `connect({ env, secrets })` read from a vault/secret manager.
- Settle the contract (files, types, verification commands) before spawning a child thread.
- Use `watch_command` instead of polling `thread_read` in a loop; **never** `sleep`.
- Verify diffs (`git diff --stat`) and checks yourself on the real surface — **never** ask the child to verify its own work. Child reports are claims; `turn.checks` receipts are observed.
- Close threads with `thread_close` once the result is accepted.
- When `fap-drivers` returns `{ kind: "error", error: { code, message, next_action } }`, act on `next_action` instead of retrying blindly.
