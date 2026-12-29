# OmO Bundle Rules for Antigravity (`agy`)

## Browser Automation (`/browser` + MIT `omo-bundle_bsk`)
- Use native `/browser` for quick checks/DevTools, and pair with `browser` (`omo-bundle_bsk` MCP, `agy-omo browser doctor`) for attached signed-in Chrome/Edge/Firefox tabs (`focused: false`) or `bsk_assist` human handoff. Never silently fall back to headless when an attached logged-in session is required.
- `ultimate-browser` / `ultimate-browsing` redirect strictly to permitted `browser` / `web-reader` use. Never use stealth/cloak/WAF/CAPTCHA bypass (including via `hc`), extract passwords/cookies/tokens, or clear profile data; stop at access denials and request human handoff (`bsk_assist`). Always close sessions when done.

## Standalone v4.1 MIT Skills, AST & Git Memory
- `omo-bundle` ships 21 clean-room MIT skills on disk with zero proprietary runtime dependency. Run CLI helpers via `agy-omo` (`gh`, `browser`, `sessions`, `query`, `lsp`, `desktop`, `loop`, `ledger`, `dag`, `memory`).
- Use `omo-bundle_ast-grep` (`search`, `rewrite`, `scan`) for structural AST queries and preview-first codemods.
- Local git memory (`~/.omo/memory/agents/<agentId>/repo/`) is managed via `omo-bundle_omo-memory` (`omo_memory*`) and projected automatically; every mutation auto-commits — never store plaintext secrets or tokens.

## Commit & Verification Discipline
- Never add `Co-Authored-By` trailers unless explicitly requested. Keep comments concise (remove AI-slop narrating comments). Base completion claims strictly on observed tool/command outputs.
