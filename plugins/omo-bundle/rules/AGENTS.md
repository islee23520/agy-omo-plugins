# OmO Bundle Rules for Antigravity (`agy`)

## Browser Automation (Native `/browser` + `omowright` / Chrome BrowserSkill)
- Use Antigravity's native `/browser` subagent (App built-in browser or CLI Chrome DevTools MCP) freely for DevTools profiling, Lighthouse audits, traces, and quick interactive checks, and pair it with the `browser` skill (`omo-bundle_bsk` / `omowright_run.mjs`) whenever attached signed-in Chrome tabs, cooperation sync, `bsk_assist` human handoff, or multi-step `omowright` JS scripts are needed.
- Use the `omo-bundle_bsk` MCP server (`bsk_session`, `bsk_page`, `bsk_inspect`, `bsk_interact`, `bsk_tabs`, etc.) for attached Chrome BrowserSkill control, or run `omowright_run.mjs` for full `omowright` JS API (`connectBrowserSkill`, `connectPipe`). Never use `connectCloakProfile()` or any WAF/anti-bot/CAPTCHA bypass.
- `ultimate-browser` / `ultimate-browsing` are compatibility aliases for permitted `browser` / `web-reader` use. Original upstream execution and bypass workflows are disabled, including delegation through `hc` or other agents. Stop at access denials or anti-bot gates; request human help instead of trying an alternate route to evade a restriction.
- Anything needing the user's logged-in session must use the attached BrowserSkill engine (`focused: false`); never silently fall back to a headless browser when the attached browser is missing.
- Never extract passwords, cookies, or tokens from a page, and never clear the user's browser profile data. Always close/stop sessions when done.

## OmO Bundled Skills & Tools
- OmO's portable bundled skills (`~/.bun/install/global/node_modules/omo-ai/plugin/skills`) are mounted inside the `omo-bundle` plugin (`ulw-plan`, `ulw-execute`, `ulw-research`, `visual-qa`, `debugging`, `programming`, `refactor`, `remove-ai-slops`, `review-work`, `github`, `git`, `ast-grep`, `coding-agent-sessions`, `data-scientist`, `frontend`, `hyperplan`, `init-deep`, `lsp-setup`, `mass-ulw`, `omo-relay`, `visualize`, `eval-integrity`, `ultrawork`, `ulw-loop`).
- Always invoke OmO CLI/SDK helpers via the short `agy-omo` wrapper (`agy-omo gh`, `agy-omo gh eval`, `agy-omo browser`, `agy-omo sessions`, `agy-omo query`, `agy-omo loop`, `agy-omo ledger`, `agy-omo dag`) instead of long `bun -e 'import("/.../omo-ai/...")'` or `~/.gemini/config/plugins/...` paths so Active Tasks stay concise.
- Prefer `omo-bundle_ast-grep` (`search`, `rewrite`, `scan`) for structural multi-file AST queries/refactors.
- For `omo-relay` (fleet commands, remote files, threads), use `omo-native_relay` MCP over `hc`. For `visualize` (`show_html_page` / `desktop_html_preview`), pair native `generative_ui` (Antigravity App) and CLI `/diff` with `omo-native_visualize` MCP for self-contained offline HTML previews rather than OmO cloud/desktop-only RPCs.

## OmO Native Memory (`memfs`)
- OmO's persistent git-backed memory (`~/.omo/memory/agents/<agentId>/repo/`) is automatically projected (`<self>`, `<memory>`, `<external_projection>`) into `agy` sessions on start, new commits, and after compaction.
- Use the `omo-bundle_omo-memory` MCP tools (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`) to inspect or edit OmO native memory blocks (`notes/`, `reference/`, `people/`, `system/`). Every mutation auto-commits to the local git memory repository; never store plaintext secrets or tokens in git memory.

## Commit & Verification Discipline
- Do not add `Co-Authored-By` trailers to git commits unless explicitly requested (matching `omo.jsonc` `git_master.include_co_authored_by: false`).
- Keep comments concise and non-redundant; remove AI-slop narrating comments that merely restate code.
- Base completion claims on observed tool/command outputs rather than assumptions.
