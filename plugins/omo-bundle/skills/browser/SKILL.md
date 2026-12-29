---
name: browser
description: "Drives browser automation in Antigravity via native `/browser` and standalone MIT Tencent/BrowserSkill (`omo-bundle_bsk` MCP). Use for signed-in Chrome/Edge/Firefox tabs, interactive forms and clicks, JS-rendered pages, screenshots, web QA, extension popups, or human handoff (login/OTP/CAPTCHA). Not for plain web search or unblocked static fetches."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Browser (`native /browser` + Standalone MIT `Tencent/BrowserSkill`)

This skill pairs Antigravity's native `/browser` subagent with the standalone MIT-licensed `Tencent/BrowserSkill` CLI & MCP server (`omo-bundle_bsk`).

## Access Boundaries & Non-Negotiable Safety Rules

Use only site-permitted automation within the user's authorization:
- **Stop at access denials, WAF/anti-bot gates, paywalls, and rate limits.** Hand off login, OTP, MFA, CAPTCHA, or payment confirmation to the user via `bsk_assist` (`request_help`).
- **No WAF/CAPTCHA bypass or cloak/fingerprint evasion.** Never use automated CAPTCHA solving, fingerprint spoofing, identity rotation, or proxy circumvention, and never delegate those actions to another agent or `hc` worker.
- **No credential, cookie, or token extraction.** Never run script evaluation to read passwords, session cookies, localStorage auth tokens, or recovery codes, and never clear cookies, cache, or site data in the user's browser profile.
- **Never silently substitute a headless browser** when a task requires the user's signed-in attached browser tabs. If `bsk` is missing or not ready, run `agy-omo browser doctor` and give the user the single next setup step.

## Choose the Right Surface

| Need | Surface | How to invoke in `agy` |
|---|---|---|
| Quick interactive check, DevTools profiling, Lighthouse audit, or App built-in browser | **Native `/browser`** (App built-in / CLI Chrome DevTools MCP) | Run native `/browser <task>` unobstructed |
| Signed-in Chrome, Edge, or Firefox tabs, open sessions, extension popups, cooperation sync, human handoff | **Attached MIT `Tencent/BrowserSkill`** (`omo-bundle_bsk` MCP) | Call `omo-bundle_bsk` tools (`bsk_session`, `bsk_tabs`, `bsk_page`, `bsk_inspect`, `bsk_interact`, `bsk_assist`, ...) with `focused: false` |
| Unblocked public articles, JSON/REST APIs, or media | **Layered `web-reader`** | Follow `~/.gemini/config/plugins/omo-native/skills/web-reader/SKILL.md` before escalating to a browser |

## 1. Cross-OS MIT `bsk` Installation & Health Check

Verify local BrowserSkill readiness:

```bash
agy-omo browser doctor
```

If `bsk` is not yet installed, install the official MIT `Tencent/BrowserSkill` CLI directly:

- **macOS / Linux**:
  ```bash
  curl -fsSL https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.sh | sh
  ```
- **Windows (PowerShell)**:
  ```powershell
  irm https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.ps1 | iex
  ```

After installing, pair the browser extension with your Chrome, Edge, or Firefox profile and re-run `agy-omo browser doctor` to confirm `ready`.

## 2. Attached Browser Control via `omo-bundle_bsk` MCP (11 Tools)

When `bsk` is installed, `omo-bundle` runs `bsk mcp` over stdio as `omo-bundle_bsk`, exposing all 11 BrowserSkill tools:

| Tool | Purpose |
|---|---|
| `bsk_session` | Start, inspect, and stop attached browser sessions (always pass `focused: false` to avoid stealing window focus; always stop cleanly when done). |
| `bsk_tabs` | List, borrow, and return user tabs explicitly (never invent tab IDs or retry a denied borrow). |
| `bsk_page` | Navigate, back/forward, reload, resize viewport, emulate media/device, and wait for page state. |
| `bsk_inspect` | `observe` (keep token budgets tight, e.g. `maxTokens: 4000`), `snapshot`, `read`, `extract`, and `screenshot`. |
| `bsk_interact` | `click`, `fill`, `hover`, `press`, `select`, `scroll`, `drag`, `wheel`, and scoped `evaluate` (never for credential/cookie extraction). |
| `bsk_assist` | `request_help` for human handoff on login, OTP/2FA, CAPTCHA, or irreversible confirmation prompts. |
| `bsk_debug` | Inspect console logs, page errors, and network diagnostics for web QA. |
| `bsk_plan` | Execute structured multi-step browser plans with explicit checkpoints. |
| `bsk_record` | Capture reproducible interaction recordings for debugging or QA evidence. |
| `bsk_video` | Capture video artifacts of interactive browser flows when visual verification requires motion. |
| `bsk_ledger` | Inspect session action history and verification ledger entries. |

## 3. Attached-Tab Discipline & Cooperation Sync

1. **Always pass `focused: false`** when starting `bsk_session` so background automation does not hijack the user's active desktop window.
2. **Wait for observable state, never fixed sleeps.** Use `bsk_page` wait primitives or re-observe DOM state rather than blind timers.
3. **Honor cooperation sync.** When working alongside the user in signed-in Chrome/Edge/Firefox tabs, pass `expect` preconditions on dynamic controls; if `cooperation_sync_required` occurs, wait and re-observe instead of forcing retries.
4. **Stay within a tight read budget.** Prefer `bsk_inspect` `observe` / targeted `extract` over dumping full page HTML.
5. **Change strategy after two identical failures.** Do not loop endlessly on a blocked selector or denied permission.
6. **Always stop the session** (`bsk_session` stop) on both success and failure so borrowed tabs are returned and the browser debugger detaches cleanly.
