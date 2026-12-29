---
name: ulw-research
description: "Runs deep, multi-track saturation research with parallel independent investigators, primary-source verification, data-first evidence checking, and a cited synthesis deliverable. Use when explicitly asked for deep research, technical investigation, comparative analysis, or `ulw-research`."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# ULW-Research (Multi-Track Saturation Investigation)

Conduct thorough, verifiable technical or domain research by decomposing questions into independent investigation tracks, enforcing primary-source verification, and synthesizing a cited, auditable deliverable.

## 1. Frame the Research Question & Scope
Before fanning out:
- Clarify the decision this research must unlock, the target audience, time/recency bounds, and explicit non-goals (use `ask_question` if key constraints are ambiguous).
- Break the topic into **3–6 orthogonal sub-questions** (e.g., official architecture/docs, live codebase/API evidence, benchmarks & failure modes, alternatives & trade-offs, security/licensing/maintenance risk).

## 2. Parallel Multi-Track Investigation
Dispatch independent read-only tracks in parallel across complementary sources:
- **Codebase & Local Evidence**: `explore` subagents, `omo-bundle_ast-grep`, `omo-native_lsp`, `agy-omo query` (data-first: inspect real logs, metrics, datasets before theorizing).
- **Official Library & API Docs**: `librarian` + `omo-native_context7` (`resolve-library-id`, `query-docs`) + `omo-native_grep_app` (`searchGitHub`).
- **Live Web & Public APIs**: native `research` / `search_web` + `web-reader` skill (official REST/JSON endpoints, papers, release notes, issue trackers; ToS-compliant only, never bypass paywalls or WAFs).
- **Heavy Media / PDFs / Screenshots**: isolate in `multimodal-looker` to keep the main synthesis context clean.

## 3. Data-First & Claim-Verification Discipline
Every material claim in the final deliverable must pass strict verification:
1. **Primary sources beat secondary summaries**: Prefer official docs, RFCs, source code, release tags, changelogs, and reproduced local measurements over blog posts or hearsay.
2. **Independent counter-check**: Actively search for disconfirming evidence — GitHub issues, breaking changes, deprecations, platform caveats (macOS/Linux/Windows), license incompatibilities, and hidden operational costs.
3. **Explicit confidence & gaps**: Tag claims clearly when evidence is **Observed/Verified** (`file:line`, command output, official URL + date), **Inferred**, or **Unverified/Unknown**. Never paper over missing data.
4. **Cross-check synthesis**: For high-stakes technical conclusions, have a fresh `ultrabrain` or `plan-reviewer` lane audit the draft claims for logical leaps, stale versions, or uncited assertions.

## 4. Deliverable Structure
Present (or write to an artifact/report if extensive, with `RequestFeedback: false`):
- **Executive Recommendation**: Clear answer up front with decision criteria.
- **Evidence Matrix**: Side-by-side comparison table across alternatives (licensing, maintenance, cross-OS support, complexity, risks).
- **Key Findings with Citations**: Every factual claim linked to its exact primary URL, `file:line`, or observed command/query output.
- **Open Risks & Next Steps**: Concrete validation experiments or migration steps to de-risk execution.
