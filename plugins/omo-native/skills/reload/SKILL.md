---
name: reload
description: "Hot-reload `omo-native` rules, skills, agents, `.omo/` ledger state, and optionally sibling `agy` lanes or the `hc` fleet without restarting `agy`. Triggered by `/reload`, `/reload lanes`, or `/reload fleet`."
---

# `/reload` — Live Hot-Reload for `omo-native`

Use this skill whenever the user invokes `/reload`, `/reload lanes`, `/reload all`, or `/reload fleet` to reload plugin rules, skills, agents, and `.omo/` state in a running `agy` session without restarting.

## Modes

1. **Default (`/reload`)**:
   - Adopt the updated `rules/AGENTS.md` injected by `[omo-native /reload]` (or read `~/.gemini/config/plugins/omo-native/rules/AGENTS.md` if not yet injected).
   - Run the health check to verify live plugin version, skills, agents, and MCP configs:
     ```sh
     agy-omo doctor
     ```
   - If `.omo/` exists in the current workspace, inspect live ledger state:
     ```sh
     agy-omo ledger boulder-status
     agy-omo ledger loop-sessions
     ```
   - Report concisely: reloaded version & digest, skills/agents/MCP counts, `.omo/` summary (if present), and remind the user to run `/mcp` only if `mcp_config.json` changed and needs immediate server reconnection.

2. **`/reload lanes` or `/reload all`**:
   - Perform the default reload above, then broadcast a non-disruptive hot-reload notice to all live sibling `agy` terminals (automatically excluding this terminal):
     ```sh
     agy-omo reload
     ```

3. **`/reload fleet`**:
   - Perform the default reload above, then deploy `omo-native` across all reachable `hc` machines and hot-reload live sibling `agy` lanes:
     ```sh
     agy-omo fleet --hot-reload-lanes
     ```

4. **`omo-ai` Version Sync & Adapter Check**:
   - Check latest `omo-ai` npm version, `senpi-desktop-engine` match, and adapter contracts (`ast-grep`, `lsp-daemon`, `sessions`, `omowright`, linked skills, runtime drift):
     ```sh
     agy-omo sync --check
     agy-omo sync --sync
     agy-omo sync --upgrade
     ```
   - Upgrade `omo-ai` + sync adapters + hot-reload across the whole `hc` fleet:
     ```sh
     agy-omo fleet --upgrade-omo --hot-reload-lanes
     ```
