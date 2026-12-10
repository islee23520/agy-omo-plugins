---
name: memfs
description: "Manage OmO's git-backed memory filesystem: status, init, sync, repair, reset, backup, restore, diff, and system token usage."
---

# `/memfs` — Memory Filesystem Administration

Route `/memfs <subcommand>` to `omo_memory_admin` (`omo-bundle_omo-memory` MCP) or `agy-omo memory memfs ...`:

- `status`: `omo_memory_status()` or `agy-omo memory status`
- `init`: `omo_memory(command="init")`
- `diff`: `omo_memory_admin(action="memfs_diff")` or `agy-omo memory memfs diff`
- `tokens`: `omo_memory_admin(action="memfs_tokens")` or `agy-omo memory memfs tokens`
- `backup`: `omo_memory_admin(action="memfs_backup")` or `agy-omo memory memfs backup`
- `restore [name]`: `omo_memory_admin(action="memfs_restore", backup_name=...)` or `agy-omo memory memfs restore [name]`
- `reset --force`: ask confirmation via `ask_question` first if interactive, then `omo_memory_admin(action="memfs_reset", force=True)` or `agy-omo memory memfs reset --force`
- `repair`: `omo_memory_admin(action="memfs_repair")` or `agy-omo memory memfs repair`
- `sync`: `omo_memory_admin(action="memfs_sync")` or `agy-omo memory memfs sync`
