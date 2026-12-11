---
name: ulw-cheat
description: "마법프롬트(`ulwcheat`) 핵심 철학 기반의 레퍼런스 적응형 실행 워크플로. 최종 사용자 중심 이상적 상태 정의, 제공 레퍼런스의 보편 원칙화, 1:1 Gap·위반 감사, 검증 장치 포함 `ulw-plan`, 작은 `quick` 병렬 실행, 엄격한 실표면 QA 및 Before/After PR까지 수행한다. `ulw-cheat`, `ulwcheat`, `마법프롬트` 요청 시 사용한다."
metadata:
  short-description: 핵심 철학·레퍼런스 적응형 이상적 상태 실행 스킬
---

# `ulw-cheat` (`ulwcheat` / 마법프롬트)

> **호출 가드**: 스킬 설명·설치·검토만 요청되면 그 요청만 처리하고 아래 워크플로를 시작하지 않는다. 수행할 대상 작업 없이 호출되면 임의 목표를 만들지 말고 작업을 먼저 요청한다.

## 1. 핵심 철학 (6원칙)

1. **사용자 모델 우선**: 실제 고객·개발자·후속 에이전트 중 영향 대상을 특정하고, 현재 흐름→문제→개선 여정을 이유와 함께 정의한다.
2. **레퍼런스 보편 원칙화**: 제공된 레퍼런스에서 타사·플랫폼 고유 장식을 걷어내고 우리 제품 사용자에게 맞는 보편·측정 기준으로 번역한다.
3. **무타협 이상적 상태 & 1:1 Gap/위반 감사**: 걸림·이상함·리그레션·열화가 0인 이상적 상태(`P-*`)를 정의하고 현재 차이(`G-*`)·스킬 위반(`V-*`)을 전수 나열한다.
4. **검증 장치 포함 결정-완료 계획**: 수정안과 "고쳐졌음을 확인하는 장치(`H-*`)"를 `.omo/plans/`에 결합해 기록한다(계획 승인은 사전 허가, 단 파괴·유료·외부배포·권한 제외).
5. **작은 `quick` 미세 분할 최대 병렬 + 수시 보고**: 근거·범위 확정 단위로 쪼개 `quick` / `mass-ulw` / `hc` 병렬 실행하고, `todo`와 전체 진척률(완료/진행/잔여)을 수시 보고한다.
6. **1:1 100% 실표면 일치**: 모든 속성이 실표면 증거로 PASS될 때까지 미달 항목을 예외·핑계 없이 재계획→수정→재검증한다.

## 2. 상황·레퍼런스별 로드 매트릭스 (필요 모듈만 선택)

| 작업 맥락 / 제공 레퍼런스 | 반드시 읽을 `references/*.md` | 목적 |
|---|---|---|
| **항상 기본 (필수)** | [core-philosophy.md](references/core-philosophy.md), [plan-and-evidence.md](references/plan-and-evidence.md) | 6원칙·1:1 추적 계약 및 `.omo/` 계획·증거 표 작성 |
| **외부/내부 레퍼런스 제공 시** (URL·HIG·KB·시안·스펙 또는 미제공 기본 추출) | [reference-ingestion.md](references/reference-ingestion.md) | 분할 과수집(`mass-ulw`/`librarian`/`external-kb`/`multimodal-looker`) → 고유 장식 제거 → 보편 기준표 도출 |
| **조사·계획·병렬 실행·보고** (복수 작업·`quick` 분할·`ulw-loop`) | [execution-and-parallelism.md](references/execution-and-parallelism.md) | `explore`/`librarian` wave, `/goal`+`agy-omo loop`, `quick` 병렬(`mass-ulw`/`swarm`/`hc`), 수시 보고 |
| **검증 장치·실표면 QA·PR** (전 기능·다중 PR·Before/After) | [qa-and-pr-evidence.md](references/qa-and-pr-evidence.md) | `READ→Baseline→CHANGE→RUN→CLEAN→VERIFY`, 검증 장치, 실표면 증거, teardown, PR Before/After |
| **UI/UX · HIG · AI slop · Visual QA** | [ui-hig-visual-qa.md](references/ui-hig-visual-qa.md) | Apple HIG 등 보편화, `frontend`/`visual-qa`/`remove-ai-slops` 위반 전수 감사, 스크린샷 `ulw-loop` 기록, 다중 Before/After PR |
| **원문 3종 확인** | [original-prompt.md](references/original-prompt.md) | 기본·확장·UI/HIG 마법프롬트 원문 대조 |

## 3. 5단계 적응형 실행 엔진

- **Phase 0 (분류 & 모듈 로드)**: 작업 성격(일반/로직/API/UI·HIG)과 제공 레퍼런스 유무·유형을 식별해 위 표의 해당 `references/*.md`만 로드한다.
- **Phase 1 (레퍼런스 증류 & 과수집)**: 제공 레퍼런스를 분할 수집·보편 원칙화하고(`reference-ingestion.md`), 코드·테스트·KB를 `explore`/`librarian` 병렬 wave로 조사해 사용자 모델을 확정한다.
- **Phase 2 (이상적 상태 vs 현재 1:1 감사)**: `P-*` ↔ `G-*`/`V-*` 표를 완성한다. UI/시각 작업은 실제 화면 스크린샷을 찍어 `ulw-loop`에 위반 증거를 남긴다.
- **Phase 3 (계획·Goal·검증 장치 등록)**: `.omo/plans/`에 검증 장치(`H-*`) 및 QA 시나리오(`QA-*`)를 포함한 계획을 적고 `/goal` + `agy-omo loop create-goals` + `update_steps`를 등록한다(계획 재질문 없음).
- **Phase 4 (`quick` 최대 병렬 구현 & 수시 보고)**: 설계·보안 결정은 전문 역할(`Model="pro"`)이 확정한 뒤, 쓰기 범위가 분리된 작은 `quick` 단위로 병렬 실행(`run_workflow`/`swarm`/`hc`)하며 진척률과 `todo`를 자주 보고한다.
- **Phase 5 (1:1 100% 실표면 검증 & 전달)**: 검증 장치와 실표면 QA를 실행하고 임시 자원을 정리(teardown)한다. 미달이 있으면 루프로 되돌려 완결한 뒤, (필요 시 Before/After 포함 다중 PR로) 검증된 결과만 보고·종료한다.

## 4. Antigravity (`agy`) 네이티브 기판 매핑

- **조사 (`eval`/`explore`/`librarian`)**: 병렬 `run_command`/`rg`/`ast-grep`/`omo-native_lsp` + `explore`/`librarian` + `multimodal-looker`
- **계획·목표 (`ulw-plan`/`ulw-loop`/`todo`)**: `.omo/plans/` + `update_steps` + 네이티브 `/goal` + `agy-omo loop`
- **병렬 실행 (`quick`/`mass-ulw`)**: `run_workflow`(`agy-dag`) / `swarm` + `quick` 또는 `omo-native_agents` `hc` 인터랙티브 레인(`Workspace="branch"` 격리, `SubagentModelTierGuard` 준수)
- **브라우저·시각 QA**: 네이티브 `/browser` + `omo-bundle_bsk`(`focused: false`, `bsk_assist` 핸드오프) + 실기기·실표면 증거
