---
name: web-reader
description: >-
  Layered, ToS-compliant web, public API, and media reading workflow for
  Antigravity (agy) using search_web, official public JSON/REST APIs, yt-dlp,
  user-keyed Jina Reader, and the browser skill (bsk / omowright connectPipe +
  bsk_assist human handoff). Never uses WAF/CAPTCHA bypass or cookie extraction.
---

# Web Reader (Layered Public Web, API & Media Reading)

Use the cheapest, cleanest, ToS-compliant layer that answers the user's question without touching browser stealth or credential extraction.

## Permitted Access

Use only access and automation permitted by the target service and the user's authorization. A public URL is not by itself permission to scrape, download, or redistribute its content. Use media extractors and third-party readers only where those actions are permitted; never send private/authenticated URLs or credentials to a third-party reader. Stop on explicit access denial, 403/429, login/paywall, or anti-bot challenges. Honor published retry guidance for rate limits; do not rotate identities, spoof fingerprints, change endpoints, or delegate to another agent to evade restrictions. These boundaries apply equally to AGY and child workers; do not load the original `ultimate-browsing` skill as an alternate route.

## Decision Ladder (Follow in Order)

### Layer 0 — Instant Search & Code/Docs Lookups
- Use `search_web` for general web search and current facts.
- Use `omo-native_context7` (`resolve-library-id`, `query-docs`) for official library documentation.
- Use `omo-native_grep_app` (`searchGitHub`) for public open-source code examples.

### Layer 1 — Structured Public APIs & Media Extractors (`run_command`)
Prefer official machine-readable public endpoints before launching a browser:
- **GitHub**: Follow `github` skill (`agy-omo gh <subcommand>` or `agy-omo gh eval <<'EOF'`) instead of scraping HTML or inlining long `bun -e` imports.
- **Reddit**: Append `.json` to public post/subreddit URLs (with a standard descriptive `User-Agent`).
- **Hacker News / arXiv / Wikipedia / RSS**: Query official Firebase JSON (`hacker-news.firebaseio.com`), arXiv Atom XML (`export.arxiv.org`), Wikipedia REST (`/api/rest_v1/page/summary/...`), or RSS/Atom feeds.
- **Video / Audio Metadata & Subtitles**: Run `yt-dlp --dump-json` or `yt-dlp --write-auto-sub --skip-download` for public video captions/transcripts.
- **Clean Article Markdown**: If `JINA_API_KEY` is set in the environment, fetch `https://r.jina.ai/<url>` with `Authorization: Bearer $JINA_API_KEY` and `X-Return-Format: markdown`.

### Layer 2 — Real Browser Rendering (`browser` skill)
Escalate to the `browser` skill ONLY when JS rendering or signed-in tabs are genuinely needed:
- **User's Signed-In Chrome Tabs**: Use `omo-bundle_bsk` MCP (`bsk_session` with `focused: false`, `bsk_tabs`, `bsk_inspect` with `maxTokens: 4000`) or `agy-omo browser eval` (`connectBrowserSkill`).
- **Public SPAs & Network Inspection**: Run a scoped `agy-omo browser eval` script with `omowright.connectPipe()` (headful/headless Chromium) and `compactSnapshot()` / `createNetworkSnoop()`. Always close the session in `finally`.

## Non-Negotiable Safety & Handoff Policy
- If a page presents a **login wall, 2FA/OTP, payment confirmation, CAPTCHA, or anti-bot gate**:
  - In interactive Chrome sessions, call `bsk_assist` (`request_help`) to hand control cleanly to the user.
  - Otherwise **stop and report the exact block** to the user.
- **NEVER** attempt CAPTCHA/WAF bypass, `connectCloakProfile()`, `createCaptcha()`, `injectCookies()`, or OS cookie decryption (`extract_cookies.py`).
- **NEVER** read passwords, auth tokens, cookies, or clear browser profile data.
