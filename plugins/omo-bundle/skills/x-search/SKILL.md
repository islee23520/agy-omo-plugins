---
name: x-search
description: "Date-bounded, handle-scoped X/Twitter social-signal search using xAI x_search when connected or Antigravity search_web and web-reader fallback."
---

<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# X-Search — Structured Social Signal Research for Antigravity

Research timely public discussion on X (Twitter) with explicit date bounds, trusted-handle scoping, and cross-verification against primary web sources. Never fabricate posts or timestamps from memory.

## Tool Resolution (Antigravity Native)

1. **Check xAI `x_search` availability**: If an xAI MCP/tool exposing `x_search` is connected in the current session, invoke it with explicit `from_date`, `to_date`, and `allowed_x_handles` parameters.
2. **Native fallback when xAI is unavailable**: State clearly that direct `x_search` is not connected, then execute the same structured methodology via Antigravity `search_web` (`site:x.com` / news / primary announcements) and `web-reader` (permitted public endpoints only; never bypass login/WAF/CAPTCHA).

## Four Search Rules

1. **Date-bound every time-sensitive query**: Derive yesterday/7-day bounds from the current session date (never hardcode dates). Start narrow (`>= yesterday`) and widen to `7 days` only if signal is thin.
2. **Scope trusted accounts separately**: Pass explicit handles without `@` (or `from:<handle>` operators) in one dedicated pass rather than mixing them into a noisy broad query.
3. **Phrase for recency and signal**: Combine recency wording with search operators (`since:YYYY-MM-DD`, `until:YYYY-MM-DD`, `from:handle`, `filter:links`, `-filter:replies`, `lang:en`/`lang:ko`, `"exact phrase"`).
4. **Split, do not stack**: Run 2–3 focused searches — (a) trusted handles pass, (b) keyword/topic pass excluding replies, (c) primary-source reconciliation via `search_web` / `web-reader` to verify any market, release, or breaking claim.

## Reporting Contract

- Distinguish verified primary sources from social commentary.
- Include publication dates, handles/URLs, and explicitly note when `search_web` fallback was used instead of live xAI `x_search`.
