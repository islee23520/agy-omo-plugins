---
name: fap
description: "Run coding agents locally or across the Doriterm/hc mesh via FAP (For Agent Protocol, islee23520/fap) and its reference host `fap-drivers` (sisyphuslabs/fap-drivers), with `omo-skills` memory/skill handover. Use when delegating structured background threads across agy, Claude Code, Codex, omp, omo, OpenCode, or T3 Code, calling `omo-native_fap` MCP tools, running `agy-omo fap`, or installing/checking `fap-drivers`."
---

# FAP (`For Agent Protocol`) & `fap-drivers`

FAP ([`islee23520/fap`](https://github.com/islee23520/fap), upstream [`sisyphuslabs/fap`](https://github.com/sisyphuslabs/fap)) defines one thread wire for running coding agents in the background on this machine or across remote machines. [`sisyphuslabs/fap-drivers`](https://github.com/sisyphuslabs/fap-drivers) is the reference host supporting `agy`, `agy-acp`, `claude`, `claude-acp`, `codex`, `fx`, `omp`, `omo`, `omo-compatible`, `opencode`, and `t3code`.

## Three Ways to Use FAP in `agy-omo-plugins`

1. **MCP server (`omo-native_fap`)**:
   - Exposes `fap-drivers` directly as stdio MCP tools (`harnesses`, `models`, `fleet`, `devices`, `thread_create`, `thread_send`, `thread_read`, `thread_interrupt`, `thread_close`, `thread_list`, `lane_*`, `request_answer`, `sessions`).
   - If `bun` or `fap-drivers` is missing, falls back cleanly to `fap_status` with install instructions.
2. **Short CLI (`agy-omo fap`)**:
   ```sh
   agy-omo fap status              # check bun, fap-drivers root, links, defaults.json
   agy-omo fap install             # clone sisyphuslabs/fap-drivers & link skill dirs
   agy-omo fap update              # git pull --ff-only
   agy-omo fap harnesses           # list available local drivers and probe reasons
   agy-omo fap fleet               # inspect threads across machines
   agy-omo fap thread list
   ```
3. **Typed Bun SDK (`agy-omo fap eval`)**:
   ```sh
   agy-omo fap eval <<'EOF'
   const fap = connect();
   const made = await fap.thread_create({
     harness: "codex",
     cwd: process.cwd(),
     json_schema: REPORT_SCHEMA,
     prompt: brief({ goal: "Inspect failing test", verify: ["bun test"], done: ["Report root cause"] }),
   });
   if (made.kind === "error") throw new Error(`${made.error.code}: ${made.error.next_action}`);
   return await fap.thread_read({ thread: made.thread.thread, wait_ms: 60_000 });
   EOF
   ```
   `connect`, `brief`, `REPORT_SCHEMA`, and `parseReport` are pre-imported from `fap-drivers/scripts/sdk.ts`.

## Cross-Machine Threads Over Doriterm / `hc` Mesh

Combine FAP with [`sisyphuslabs/doriterm`](https://github.com/sisyphuslabs/doriterm) (`hc machine ls`):

```js
const fap = connect();
const far = fap.device("ilseoblees-mac-mini"); // any connected hc mesh machine
const made = await far.thread_create({ harness: "codex", prompt: "Reply with: pong" });
```

Install `fap-drivers` on remote peers with `agy-omo fap install` (or `fap.device("<name>").install()`).

## Pairing with `omo-skills`

To automatically hand live OmO skills and memory to non-OmO child threads on a machine, configure `~/.config/fap-drivers/defaults.json` on that host:

```json
{
  "skills": ["omo-skills"],
  "preamble": "Load the project's memory before starting."
}
```
(`omo` and `omo-compatible` threads are skipped automatically.)

## Discipline

- Never pass secrets in `preamble` or prompts.
- Settle the contract (files, types, verification commands) before spawning a child thread, and verify the child's work yourself on the real surface.
- When `fap-drivers` returns `{ kind: "error", error: { code, message, next_action } }`, act on `next_action` instead of retrying blindly.
