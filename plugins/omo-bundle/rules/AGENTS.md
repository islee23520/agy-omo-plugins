# OmO Bundle Rules for Antigravity (`agy`)

## Browser Automation (Native `/browser` + Standalone MIT `Tencent/BrowserSkill`)
- Use Antigravity's native `/browser` subagent (App built-in browser or CLI Chrome DevTools MCP) freely for DevTools profiling, Lighthouse audits, traces, and quick interactive checks, and pair it with the `browser` skill (`omo-bundle_bsk` MCP) whenever attached signed-in Chrome/Edge/Firefox tabs, cooperation sync, or `bsk_assist` human handoff are needed.
- Use the standalone MIT `omo-bundle_bsk` MCP server (`bsk_session`, `bsk_page`, `bsk_inspect`, `bsk_interact`, `bsk_tabs`, `bsk_assist`, `bsk_debug`, `bsk_plan`, `bsk_record`, `bsk_video`, `bsk_ledger`) for attached BrowserSkill control. Check local readiness with `agy-omo browser doctor`. Never use cloak/fingerprint evasion or any WAF/anti-bot/CAPTCHA bypass.
- `ultimate-browser` / `ultimate-browsing` are compatibility aliases for permitted `browser` / `web-reader` use. Any bypass or stealth workflow is disabled, including delegation through `hc` or other agents. Stop at access denials or anti-bot gates; request human help (`bsk_assist`) instead of trying an alternate route to evade a restriction.
- Anything needing the user's logged-in session must use the attached BrowserSkill engine (`focused: false`); never silently fall back to a headless browser when the attached browser is missing.
- Never extract passwords, cookies, or tokens from a page, and never clear the user's browser profile data. Always close/stop sessions when done.

## Standalone v4.0 MIT Bundled Skills & Tools
- `omo-bundle` ships 21 standalone, clean-room MIT skills on disk (`browser`, `ast-grep`, `coding-agent-sessions`, `data-scientist`, `debugging`, `eval-integrity`, `frontend`, `git`, `github`, `hyperplan`, `init-deep`, `lsp-setup`, `programming`, `refactor`, `remove-ai-slops`, `review-work`, `ultrawork`, `ulw-execute`, `ulw-plan`, `ulw-research`, `visual-qa`) with zero proprietary runtime dependency.
- Always invoke bundled CLI helpers via the short `agy-omo` wrapper (`agy-omo gh`, `agy-omo browser doctor`, `agy-omo sessions`, `agy-omo query`, `agy-omo lsp`, `agy-omo desktop`, `agy-omo loop`, `agy-omo ledger`, `agy-omo dag`, `agy-omo memory`) instead of long inline interpreter commands or raw plugin script paths so Active Tasks stay concise.
- Use `omo-bundle_ast-grep` (`search`, `rewrite`, `scan` wrapping MIT `ast-grep`) for structural multi-file AST queries and preview-first codemods.
- For fleet commands, remote files, and threads, use `omo-native_relay` MCP over `hc`. For visual previews and diffs, pair native `generative_ui` (Antigravity App) and CLI `/diff` with `omo-native_visualize` MCP for self-contained offline HTML previews rather than cloud/desktop-only RPCs.

## Local Git-Backed Memory (`omo-bundle_omo-memory` / `memfs`)
- Persistent local git-backed memory (`~/.omo/memory/agents/<agentId>/repo/`) is automatically projected (`<self>`, `<memory>`, `<external_projection>`) into `agy` sessions on start, new commits, and after compaction.
- Use the standalone MIT `omo-bundle_omo-memory` MCP tools (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`, `omo_memory_record_fact`, `omo_memory_record_agreement`, `omo_memory_nudge`, `omo_memory_prepare_run`) to inspect or edit memory blocks (`notes/`, `reference/`, `people/`, `system/`). Every mutation auto-commits to the local git memory repository; never store plaintext secrets or tokens in git memory.

## Commit & Verification Discipline
- Do not add `Co-Authored-By` trailers to git commits unless explicitly requested.
- Keep comments concise and non-redundant; remove AI-slop narrating comments that merely restate code.
- Base completion claims strictly on observed tool/command outputs rather than assumptions.
