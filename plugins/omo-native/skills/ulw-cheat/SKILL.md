---
name: ulw-cheat
description: >-
  Quick-launch cheatsheet and execution router for OmO + Antigravity (`agy`)
  orchestration: `ulw` (ultrawork), `hyperplan`, `teammode` (`/teamwork` +
  `swarm`), `run_workflow` (`agy-dag` / `mass-ulw`), `ulw-loop` (`/goal`),
  `hc-orchestration` interactive lanes, Model Matching Guide routing,
  frontier subagent tiering, and Gate 1/2 verification. Use when the user asks
  for `/ulw-cheat`, `ulw cheat`, an ultrawork cheat sheet, prompt recipes, or
  fast multi-agent workflow setup.
metadata:
  short-description: OmO + AGY ultrawork, hyperplan, workflow & hc-lane cheatsheet
---

# `ulw-cheat` — OmO + Antigravity (`agy`) Orchestration Cheatsheet

Use this skill as the fast operator reference and prompt-routing cheatsheet when launching or structuring autonomous multi-agent work on Antigravity (`agy`) with `omo-native` and `omo-bundle`.

## 1. Mode Matrix — Pick the Right Weapon

| Trigger / Mode | Native AGY Substrate | When to Use | What It Activates |
|---|---|---|---|
| `ulw` / `ultrawork` | `/goal` + `update_steps` | Single-goal end-to-end execution | 4 mandatory behaviors + Tier triage (`LIGHT` vs `HEAVY`) + real-surface QA |
| `ulw-plan` | `/plan` + `/grill-me` | Open design boundaries before coding | Explore-first interview + decision-complete plan under `.omo/plans/` |
| `ulw-execute` | `update_steps` + `hc` lanes | Executing an existing `.omo/plans/*.md` | Boulder state (`.omo/boulder.json`), evidence ledger, Gate 1/2 per wave |
| `hyperplan` | `swarm` / parallel lanes + Plan | High-risk / multi-team / architecture | 5 hostile members x 3 rounds -> Phase 5 distillation -> Phase 6 `plan-consultant` (`Model="pro"`) |
| `teammode` / `팀모드` | `teamwork` / `swarm` | Cross-milestone repo-scale coordination | Adversarial `Critic`/`Challenger`/`Auditor` or shared `swarm` board + `@verifier` |
| `run_workflow` / `agy-dag` | `run_workflow` + `agy-omo dag` | Many files/issues/staged fan-out | Python `parallel`/`pipeline`/`phase` DAG with `DagCache` & `finish` schemas |
| `ulw-loop` | `/goal` + `Stop` hook | Overnight / multi-turn durable loop | `.omo/ulw-loop/<session>/` checkpoints (`goals.json`, `treeSha` staleness) |
| `/boost` | Native deep thinking | Hard logic, subtle bugs, architecture | Deep reasoning paired with `ultrabrain` / `deep-high` |

## 2. The 4 Non-Negotiable `ulw` Behaviors & Tier Triage

When `ulw` is active, apply all four unconditionally:
1. **Over-collect context first**: Run parallel `rg`, `ast-grep`, `omo-native_lsp`, `sessions_search`, `external-kb`, and `agy-omo gh` before planning.
2. **Load every relevant skill**: Read `SKILL.md` for every matched domain (`git`, `github`, `programming`, `debugging`, `visual-qa`, `review-work`, etc.).
3. **Register binding goal & steps**: Call `update_steps` and `agy-omo loop create-goals --session "<conversationId>"` (when durable loop applies) before editing.
4. **Commit verified increments**: Commit small verified slices cleanly (never add `Co-Authored-By` unless explicitly requested).

**Tier Triage (`LIGHT` vs `HEAVY` — ratchet up only):**
- **LIGHT** (one-spot bugfix, copy/config tweak, control-plane delegation): 1–2 criteria, one real-surface proof, self-review.
- **HEAVY** (new module/layer, auth/security/RLS, external integration, DB migration, concurrency/cache, cross-domain refactor, or user care signal): 3+ criteria (happy, edge, regression), independent Gate 2 review until `APPROVE`.

## 3. `agy-omo.jsonc` (AGY-Native-First) & `hc` Model Matching Cheat Sheet

`~/.omo/agy-omo.jsonc` (`routing_strategy: "agy-native-first"`) maps OmO's Model Matching Guide directly onto **`agy`'s own available models first**, while keeping interactive `hc` child lanes (`omo-native_agents` `run`/`hc_launch` — **never** `-p` or `codex exec`) ready for explicit `harness="codex"|"claude"`, cross-model independent reviews, or `agy-omo config agy strategy hc-cross-harness`.

| Role / OmO Category | Primary `agy` Model (`~/.omo/agy-omo.jsonc`) | `invoke_subagent` Tier & Guardrail | Cross-Harness (`hc`) Alternative |
|---|---|---|---|
| `visual-engineering` | `gemini-4-carbon-high` | **`Model="pro"`** (Carbon) | Native `agy` first |
| `architect`, `plan-consultant`, `artistry` | `claude-opus-5-5-high` | **`Model="pro"`** (`SubagentModelTierGuard` enforces) | `claude-architect` / `claude-opus` (`max`) |
| `ultrabrain`, `deep-high`, `plan-reviewer`, `gate-reviewer` | `gemini-4-carbon-high` | **`Model="pro"`** (`task.model_concurrency: 1`) | `codex-astra` / `codex-reviewer` (`~/.omo/omo.jsonc`) |
| `unspecified-high`, `omo-native-code-reviewer` | `claude-opus-5-5-medium` | **`Model="pro"`** (`SubagentModelTierGuard` enforces) | `claude-opus` / `claude-reviewer` |
| `deep-low`, `unspecified-low`, `qa-executor`, `dream` | `gemini-4-neon-high` / `medium` | **`Model="inherit"`** (`flash`/`flash_lite` blocked) | `codex-sol` / `claude-worker` |
| `writing`, `multimodal-looker`, `quick`, `explore`, `librarian` | `gemini-4-hydrogen-high`/`medium`/`low` (`neon-medium` for multimodal) | **`flash` / `flash_lite`** | `codex-quick` / `claude-quick` |

**Config & Lane Discipline:**
- **AGY & OmO Configs**: Inspect/toggle `~/.omo/agy-omo.jsonc` via `agy-omo config agy status|init|strategy agy-native-first|hc-cross-harness` and `~/.omo/omo.jsonc` Astra policy via `agy-omo config astra open|off [--fleet]`.
- **On-Demand Codex Fast Tier**: Pass `serviceTier="fast"` to `omo-native_agents` `run` (or `hc_launch` `codex-sol-fast` / `codex-quick-fast`) whenever low-latency Codex execution is needed; default stays standard tier.
- **Frontier Tier Guard (`SubagentModelTierGuard`)**: `invoke_subagent` blocks omitting `Model` (which inherits Hydrogen on execution turns!) or passing `flash`/`flash_lite` on high-intelligence agents (`plan-consultant`, `plan-reviewer`, `architect`, `ultrabrain`, `deep-high`, `artistry`, `unspecified-high`, `visual-engineering`, `omo-native-code-reviewer`, `gate-reviewer`). Always pass `Model="pro"` or use `swarm(model=...)` / `omo-native_agents`.
- Always launch `hc` interactively (`hc run --bg` via `omo-native_agents`), verify `first_message.sent`, wait with `hc wait --children all` (never `sleep`/poll), and isolate parallel editing lanes in separate `git worktree`s (`workspace="branch"` or `git worktree add`).

## 4. 4-Phase Verification & Gate 1/2 Checklist

1. **Read-before-write**: Read target files with `read_file` before writing; check `.omo/` via `agy-omo` / `rg --no-ignore --hidden .omo/` (since `.omo/` is gitignored).
2. **Gate 1 (Local Automated Checks)**: Run exact build, vet, static lint/LOC/env gates, unit tests, and RealDB/device tests *after the final edit*. Zero skipped/weakened tests.
3. **Gate 2 (Independent Anti-Deprecation Review)**: Spawn ONE independent read-only reviewer (`claude-reviewer` or `codex-reviewer` — never a self-review) checking diff vs goal, regression, security, and anti-deprecation.
4. **Real-Surface QA & Hygiene**:
   - Prefer connected physical devices (`adb` / real browser / live gateway `curl`) over host mocks alone.
   - Upload/attach actual evidence directly; **never** cite `.omo/` or local ledger paths in GitHub issues/PRs or Notion pages.
   - Check `git diff --check`, zero `Co-Authored-By`, clean up temporary worktrees/probes on finish.

## 5. Ready-to-Use Prompt Recipes

```text
# A. Full Triage -> Hyperplan -> Workflow DAG
이전 대화와 메모리/KB를 먼저 파악하고 오픈 이슈·PR을 트리아지해.
/hyperplan 으로 5인 3라운드 교차 비판을 돌린 뒤 plan-consultant(Model="pro")로 정식 플랜을 만들고,
의존성 순서대로 run_workflow + hc 병렬 레인(worktree 격리) + Gate 1/2 + 실기기 검증까지 플랜을 세워줘. ulw

# B. Parallel Multi-Lane Feature Ship
ulw-execute <plan-name> --ship
각 도메인 워커는 별도 worktree + hc 인터랙티브 레인으로 병렬 실행하고,
Gate 1 통과 후 독립 Gate 2(claude-reviewer) APPROVE를 받아 CI 확인 및 머지·라이브 검증까지 완료해.

# C. Urgent Bugfix + Real-Device Verification
ulw 이 버그의 최근 변경/로그/DB 상태를 먼저 조사하고, 회귀 테스트를 먼저(RED) 작성한 뒤 수정해.
Gate 1 + Gate 2 통과 후 연결된 실기기(adb/브라우저)에서 직접 실측 검증하고 임시 앱은 정리해.

# D. Quick Session Bootstrap
/ulw-cheat 기준으로 현재 저장소 상태, 오픈 PR/이슈, 실행 중인 hc 레인, .omo/ 플랜 진행도를 점검하고 다음 최우선 액션을 제안해.
```
