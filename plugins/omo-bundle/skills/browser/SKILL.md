---
name: browser
description: "Drives the user's Chrome browser via BrowserSkill (omowright attached engine & omo-bundle-bsk MCP) and owned Chromium browsers via omowright. Use for signed-in sites, interactive forms/clicks, JS-rendered pages, screenshots, web QA, extension popups, or human handoff (login/OTP/CAPTCHA). Not for plain web search or unblocked static fetches."
---

# Browser (`omowright` + Chrome BrowserSkill for `agy`)

This skill adapts OmO's bundled `browser` skill (`~/.bun/install/global/node_modules/omo-ai/plugin/skills/browser/`) for Antigravity (`agy`).

## Access Boundaries

Use only site-permitted automation within the user's authorization. Stop at explicit access denials, WAF/anti-bot gates, paywalls, and rate-limit responses; use `bsk_assist` for human login/OTP/CAPTCHA handling. Do not use cloak/fingerprint evasion, automated CAPTCHA solving, credential extraction/injection, identity rotation, or the original `ultimate-browsing` engine. Do not delegate those actions to another agent or `hc` lane. An owned browser is for permitted public/local QA, not a fallback around denied access.

## Choose the Engine First

| Need | Engine | How to run in `agy` |
|---|---|---|
| Quick interactive check, DevTools trace, Lighthouse audit, or App built-in browser | **Native `/browser`** (App built-in / CLI Chrome DevTools MCP) | Run native `/browser <task>` unobstructed |
| Site the user is signed into, open tabs, extension popup, cooperation sync, human handoff | **Attached** (Chrome BrowserSkill 0.6.0) | `omo-bundle_bsk` MCP tools (`bsk_session`, `bsk_page`, `bsk_inspect`, `bsk_interact`, `bsk_tabs`, `bsk_assist`) OR `omowright_run.mjs` (`connectBrowserSkill`) |
| Local/public QA, device screenshots, scraping, network capture, headless runs | **Owned** (throwaway Chromium profile) | `omowright_run.mjs` with `omowright.connectPipe()` |

**Never substitute a headless browser when the user's signed-in attached browser is required.** If attached BrowserSkill is not ready, run the doctor first and relay the single next step to the user.

## 1. Quick Health Check / Setup

Run via `run_command`:

```bash
~/.bun/bin/bun ~/.gemini/config/plugins/omo-bundle/scripts/omowright_run.mjs doctor
```

If `state` is not `ready`, inspect `~/.bun/install/global/node_modules/omo-ai/plugin/skills/browser/references/install.md` or run:

```bash
~/.bun/bin/bun ~/.gemini/config/plugins/omo-bundle/scripts/omowright_run.mjs install --browser=chrome --json
```

## 2. Attached Chrome via `omo-bundle_bsk` MCP (Preferred in `agy`)

The plugin registers the `omo-bundle_bsk` MCP server (`bsk mcp`, BrowserSkill 0.6.0 / protocol 2.0) exposing 11 tools:
- `bsk_session`: start/status/stop sessions (always pass `focused: false` so you do not steal focus; always stop when finished).
- `bsk_page`: navigate, back, forward, reload, resize, emulate, wait.
- `bsk_inspect`: `observe` (keep token budget small, e.g. `maxTokens: 4000`), `snapshot`, `read`, `extract`, `screenshot`.
- `bsk_interact`: `click`, `fill`, `hover`, `press`, `select`, `scroll`, `drag`, `wheel`, `evaluate`.
- `bsk_tabs`: list/borrow/return user tabs explicitly (never invent tab IDs or repeat a denied borrow).
- `bsk_assist`: `request_help` for login, CAPTCHA, OTP, or payment confirmation.
- `bsk_plan`, `bsk_ledger`, `bsk_debug`, `bsk_video`, `bsk_record`: multi-step plans, console/network diagnostics, and recording.

### Cooperation & Safety Rules (BrowserSkill 0.6.0)
1. **Wait for state, never a fixed sleep.** Use wait primitives rather than `sleep`.
2. **Respect cooperation sync.** Under `strict` policy, sync before gated actions and pass `expect` preconditions when targeting dynamic DOM elements; if the user is interacting (`cooperation_sync_required`), wait and re-observe instead of blindly retrying.
3. **Read within a token budget.** Prefer `observe` / targeted `read` / `extract` over dumping full HTML or `innerText`.
4. **Two identical failures mean change approach, not retry.**
5. **Always stop the session** on both success and failure so borrowed tabs are returned and the debugger detaches cleanly.

## 3. Multi-Step `omowright` JS Scripts (Attached or Owned Engine)

When you need OmO's full `omowright` v0.3.15 JS API (`connectBrowserSkill`, `connectPipe`, `emulate`, `compactSnapshot`, `createNetworkSnoop`, `collectWhileScrolling`), execute a script with `omowright_run.mjs`:

```bash
~/.bun/bin/bun ~/.gemini/config/plugins/omo-bundle/scripts/omowright_run.mjs eval <<'EOF'
const session = await omowright.connectBrowserSkill({ name: "agy-task", focused: false });
try {
  await session.navigate("https://example.com/", { waitUntil: "load" });
  const vom = await session.observe({ maxTokens: 4000 });
  console.log(JSON.stringify({ url: vom.url, title: vom.title }));
} finally {
  await session.stop();
}
EOF
```

`omowright_run.mjs` automatically loads OmO's live `scripts/omowright.mjs` (`~/.bun/install/global/node_modules/omo-ai/plugin/skills/browser/scripts/omowright.mjs`) and injects `omowright`, `loadOmowright`, and `browserSkillDir` into the async script scope.

## 4. Non-Negotiable Safety Rules
- **Never read credentials through the page** (no `evaluate` extracting passwords, tokens, cookies, or recovery codes).
- **Never clear cookies, cache, or site data** in the user's attached Chrome profile.
- **Never bypass CAPTCHA / anti-bot gates**; use `bsk_assist` / `requestHelp` for human handoff.
- **Never use `connectCloakProfile()` or WAF/anti-bot bypasses**; stop and report or hand off to the user via `bsk_assist` when gated.

## 5. Safe Reference & Layered Web Reading
For public articles, APIs, and media before escalating to a browser, follow the native `web-reader` skill (`~/.gemini/config/plugins/omo-native/skills/web-reader/SKILL.md`).
Detailed command and installation docs for ToS-compliant attached/owned Chrome flows:
- `~/.bun/install/global/node_modules/omo-ai/plugin/skills/browser/references/commands.md`
- `~/.bun/install/global/node_modules/omo-ai/plugin/skills/browser/references/install.md`
