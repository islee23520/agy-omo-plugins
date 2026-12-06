# agy-omo-plugins

**Google Antigravity (`agy`)** 를 OmO(`omo.dev`) 스타일의 멀티 에이전트 오케스트레이션 도구로 쓰기 위한 **원라인 설치형 컴패니언 플러그인 번들**(`omo-native` v2.4.0 + `omo-bundle` + `herdr-core` 템플릿 + `agy-omo` CLI)입니다.

> **필수 선행 조건 & 라이선스 안내 — `omo.dev` (`omo-ai`) 별도 설치 필요**
> 이 저장소는 MIT 라이선스로 배포되는 **독립 컴패니언 플러그인**이며, **`omo.dev` (`omo-ai`)** 의 독점 프롬프트·스킬·런타임 바이너리를 재배포하지 않습니다.
> 설치 시(`install.py` / `omo_sync.py`) 사용자 본인의 로컬 `omo-ai` 설치본으로부터 21개 파생 에이전트를 생성하고 24개 스킬을 연결하여 아래 기능과 함께 동작합니다:
> - `omo-bundle` 25종 내장 스킬 (`ast-grep`, `git`, `github`, `coding-agent-sessions`, `ulw-plan`, `ulw-execute`, `review-work`, `visual-qa` 등)
> - `ast_grep_mcp.py` (`omo-ai/plugin/runtime/ast-grep-mcp/cli.js`)
> - `lsp_mcp.py` (`omo-ai/plugin/runtime/lsp-daemon/dist/cli.js`)
> - `sessions_mcp.py` (`omo-ai/plugin/skills/coding-agent-sessions/scripts/cli.ts`)
> - `omowright_run.mjs` (`omo-ai/plugin/skills/browser/scripts/omowright.mjs` + `bsk`)
> - `computer_use_mcp.py` (`senpi-desktop-engine`)

---

## 1. 한 줄 설치 (One-Line Install)

> **권한 설정 안내 (`--with-full-permissions`)**
> `install.sh` / `install.ps1`는 기본적으로 `AGY_OMO_FULL_PERMISSIONS=1`, `AGY_DANGEROUSLY_SKIP_PERMISSIONS=1`, `CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS=1` 환경변수, 셸 래퍼(`agy`/`claude`), `~/.claude/settings.json`(`bypassPermissions`), `hc` 템플릿(`--dangerously-skip-permissions`)을 함께 등록합니다. 원하지 않으면 `install.sh --no-full-permissions` 또는 `install.ps1 -NoFullPermissions`로 제외할 수 있습니다.

### macOS / Linux

```bash
curl -fsSL https://raw.githubusercontent.com/islee23520/agy-omo-plugins/main/install.sh | bash -s -- --install-omo
```

*(Private 저장소 접근 시 `gh api repos/islee23520/agy-omo-plugins/contents/install.sh -H "Accept: application/vnd.github.raw" | bash -s -- --install-omo` 사용)*

### Windows (PowerShell)

```powershell
irm https://raw.githubusercontent.com/islee23520/agy-omo-plugins/main/install.ps1 | iex
```

*(이미 클론한 경우 `python3 install.py --install-omo --with-hc-templates --with-statusline --install-cli --with-full-permissions` 로 실행할 수 있습니다. Windows는 `python` 사용)*

---

## 2. `agy-omo` CLI 사용법

설치 후 `~/.local/bin/agy-omo` (`Windows`: `%USERPROFILE%\.local\bin\agy-omo.cmd`) 가 설치됩니다.

```bash
agy-omo                    # omo.dev·에이전트 가용성 진단 + 최신 OmO 업데이트 확인 후 agy 실행
agy-omo --omo-orchestrator # OmO 네이티브 최상위 오케스트레이터(`--agent omo-orchestrator`)로 agy 실행
agy-omo status             # omo-ai 동기화 상태 + 사용 가능 에이전트 + OmO 5.1.99 라우팅 조회
agy-omo harness            # OmO 5.1.99 전체 확장/런타임/스킬 분류 및 32종 네이티브 에이전트 동기화 감사
agy-omo sync-agents        # 설치된 omo-ai 기준으로 32종 네이티브 agy 에이전트 재컴파일
agy-omo probe --live       # codex / claude / agy 3P Claude 쿼타 / hc 실제 인증·가용 상태 실시간 점검
agy-omo route              # 현재 호스트 기준 카테고리별 모델 라우팅 테이블 확인
agy-omo update --fleet     # 로컬 omo-ai 업그레이드 + 연결된 hc 전체 머신 동기화 및 핫 리로드
agy-omo doctor             # 전체 플러그인·MCP·훅·스크립트 진단
```

---

## 3. 자동 감지 및 세션 시작 훅 동작

1. **설치된 외부 에이전트 실사용 가능성 자동 감지 (`[omo-native agent-matrix]`)**
   - `external_agents.py probe`가 매 세션 시작 시 `codex`, `claude`, `agy` 3P Claude 쿼타, `hc`, `omo.dev`의 **바이너리 존재 + 인증 마커(토큰 원문 비열람) + 쿼타 쿨다운**을 확인해 `[omo-native agent-matrix]`로 주입합니다.
   - `agy`는 이를 기반으로 현재 머신에서 실제로 쓸 수 있는 `codex` / `claude` 서브에이전트 및 `hc` 워커를 자동 선택해 오케스트레이션합니다.
2. **`agy` 세션 시작 시 OmO 최신 버전 체크 + 인터랙티브 업데이트 질문 (`[omo-native omo-update-prompt]`)**
   - `SessionStart` 훅(`hook_session_start.py`)이 매 세션 시작마다 npm 레지스트리(`omo-ai/latest`), `senpi-desktop-engine`, 스킬 링크 드리프트를 검사합니다.
   - 업데이트가 감지되면 대화형 세션 첫 턴에 `ask_question`으로 아래 3가지를 사용자에게 직접 묻습니다:
     1. `(Recommended) 지금 이 머신 OmO 자동 업데이트` (`omo_sync.py --upgrade`)
     2. `이 머신 + 연결된 hc 전체 머신 동시 업데이트` (`omo_sync.py --upgrade` + `deploy_hc_fleet.py --upgrade-omo --hot-reload-lanes`)
     3. `이번 세션은 건너뛰기`
3. **AGY-First 네이티브 오케스트레이션 (`Orchestrator (Neon)` 기본 + 선택적 `Carbon` 프론티어, 보조 Codex/Claude)**
   - **일상 오케스트레이터 (`Orchestrator (Neon)`) + 선택적 `Carbon` 승격**: OmO의 Fable/Astra 모델 매칭 철학을 `agy`에 맞게 이식했습니다. 일상적인 계획·조율은 가성비/속도가 균형 잡힌 **`Orchestrator (Neon)`** (`gemini-pro-orchestrator-neon`)이 담당하고, 고난도 추론·아키텍처·설계·최종 게이트 리뷰(`ultrabrain`, `deep-high`, `architect`, `plan-consultant`, `plan-reviewer`, `gate-reviewer`, `visual-engineering`, `artistry`)에만 비용이 높은 **`Carbon`** (`pro` → `gemini-4-carbon-high`, `agy-omo --carbon`, `hc run agy-carbon`)을 선택적으로 할당하며, 단순 탐색·작업은 **`Hydrogen`** (`flash`/`flash_lite`)으로 배분합니다.
   - **보조 크로스-하니스 (`codex` / `claude` / `hc`)**: 다른 모델 관점의 교차 검증, 원격 `hc` 머신 오프로딩, 장기 백그라운드 터미널, 쿼타 분산이 필요할 때 보조 수단으로 활용합니다 (`hc` 하위 일반 워커로 `agy` 실행은 차단, 멀티 레인 예외만 허용).
   - **`claude` CLI 불가 시**: 미설치, 15분 쿼타 쿨다운, 런타임 rate-limit/인증 오류 발생 시 **`agy -p`의 3P Claude 쿼타(`claude-opus-5-5-*` / `claude-sonnet-5-5-*`)** 로 자동 전환합니다.

---

## 4. 디렉토리 구조

| 경로 | 설명 |
|---|---|
| `install.sh` / `install.ps1` | macOS·Linux / Windows 원라인 부트스트랩 설치 스크립트 |
| `install.py` | `omo.dev` 필수 검사, 플러그인/템플릿/크로스 플랫폼 `statusline.py`/`agy-omo`/풀퍼미션 등록 설치기 |
| `plugins/omo-native/` (`v2.4.0`) | OmO 5.1.99 네이티브 32종 에이전트(저장소 11종 + `omo_sync.py` 로컬 생성 21종), 14종 네이티브 스킬(`teammode`, `work-with-pr`, `tech-debt-audit`, `remove-deadcode`, `github-triage`, `get-unpublished-changes` 포함), 8종 MCP, 표면 가드레일(`PreToolUse`/`PostToolUse`), `omo.dev` 패리티(`claim-receipt`, `init-deep-advisor`, 17+ 슬래시 커맨드, `/palace`, `/side-panel-diff`, 유니버설 `/<skill>`/`$<skill>` 마운트), `full_permissions.py`, Windows NTFS live-swap 엔진 업데이터, 플릿 배포기 |
| `plugins/omo-bundle/` (`v1.0.0`) | `omo-ai` 24종 스킬 자동 링크(ToS 위반 `ultimate-browsing` 제외), `bsk`, `ast-grep`, `omo-memory`(memfs) MCP 및 단독/보조 가드 훅 |
| `templates/herdr-core/` | `hc` 14종 표준 에이전트 템플릿 (`agy`/`agy-carbon`/`claude` 포함, 읽기 전용 리뷰어/아키텍트는 `--permission-mode plan` / `--sandbox read-only` 유지) |
| `statusline/statusline.py` | Antigravity CLI 크로스 플랫폼 상태 표시줄 스크립트 (`Python 3.8.2+`, `jq` 불필요; POSIX/Windows 공용) |
