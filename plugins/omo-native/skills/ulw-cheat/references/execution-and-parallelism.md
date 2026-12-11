# 조사·계획·병렬 실행·보고 프로토콜 (Execution & Parallelism)

이 문서는 조사 과수집, `ulw-plan` / `ulw-loop` 등록, 작은 `quick` 작업 최대 병렬화, 수시 현황 보고의 구체적 절차를 정의한다.

## 1. 조사 Phase (`ulw explore` + `librarian` 과수집)

1. 요청, 저장소 `AGENTS.md`, 관련 메모리(`omo_memory` / `external-kb`), 기존 변경(`git status`)을 먼저 읽는다.
2. 독립적인 첫 조사는 병렬로 한 번에 실행한다(`rg`, `omo-bundle_ast-grep`, `omo-native_lsp`, `git log`, `read_file`).
3. 내부 코드·테스트·관례는 `explore`(읽기 전용)로, 외부 API·문서·가이드라인은 `librarian`으로 같은 wave에서 병렬 실행한다(원문의 `explorian`은 `explore`를 뜻함).
4. 자식 프롬프트는 영어로 작성하고 `TASK:`, `DELIVERABLE`, `SCOPE`, `VERIFY`, `STOP WHEN`을 반드시 포함한다.
5. 자식의 반환값은 사실이 아니라 **주장**으로 취급하고, 핵심 파일 경로·라인·심볼·동작을 직접 검증한 뒤 계획에 반영한다.

## 2. 상세 계획 & Goal 등록 (`ulw-plan` + `/goal` + `ulw-loop`)

1. 환경에 맞게 네이티브 `/goal`과 함께 `agy-omo loop create-goals --session "<conversationId>"`로 지속 목표를 등록한다(이미 같은 실행의 goal이 있으면 중복 생성 금지; `.omo/ulw-loop/` 상태 파일 수동 편집 금지, CLI/SDK만 사용).
2. 작업 규모를 `LIGHT` 또는 `HEAVY`로 분류하고 이유를 적는다:
   - **HEAVY**: 보안·인증·권한·RLS, DB 마이그레이션, 동시성/캐시, 신규 외부 연동/계층, 경계 간 대규모 리팩터링, 다중 화면 UI/UX 개편, 엄격한 리뷰 요구. 중간에 위험이 보이면 상향만 허용한다.
3. `.omo/plans/<plan-name>.md`에 `ulw-plan` 수준(실제로는 바로 실행 가능한 결정-완료 계획)으로 작성한다:
   - 사용자 모델, 보편 원칙화된 이상적 상태(`P-*`), 현재 Gap/위반(`G-*`/`V-*`), 작업별 정확한 허용/금지 경로, 인터페이스 계약, 테스트 전략, 검증 장치(`H-*`), 실표면 QA(`QA-*`), 정리(teardown) 절차를 빠짐없이 적는다.
4. 모든 원자 작업을 `update_steps`에 등록하고, 작업 식별자(`T-*`)를 계획서와 맞춘다. 상태 변화 순간마다 즉시 갱신한다.
5. 적용 가능한 계획/리뷰 게이트(`plan-consultant`, `plan-reviewer`, `gate-reviewer` — Frontier는 `Model="pro"` 또는 `hc` 전문 레인)를 우회하지 않는다.
6. 계획 승인은 `ulw-cheat`/마법프롬트 호출로 사전 허가된 것으로 보고 재질문하지 않는다(단, 파괴적 작업·유료 크레딧/지출·무단 외부 배포·권한 변경 제외).

## 3. 작은 `quick` 미세 분할 & 최대 병렬 실행 (`mass-ulw` / `swarm` / `hc`)

1. `unspecified-low`에 넓은 구현을 통째로 넘기지 않는다. 조사로 근거·정확한 수정 파일·입출력 계약·검증 장치가 확정된 작은 작업으로 쪼개 `quick`(`quick` / `quick-worker` 또는 `hc`의 `codex-quick`/`claude-quick`)에 맡긴다.
2. 각 `quick` 자식에게는 반드시 **허용 파일 경로, 수정 금지 범위, 입출력 계약, 단위 테스트, 검증 장치/QA, 증거 경로, 종료 조건**을 명시한다. **같은 파일을 두 작업이 동시에 수정하지 않게** 워크트리(`Workspace="branch"`) 또는 파일 소유권을 분리한다.
3. `quick`이 스스로 판단할 수 없는 설계·복잡한 알고리즘·보안 결정은 먼저 오케스트레이터나 Frontier 전문 역할(`architect` / `ultrabrain` / `Model="pro"`)이 결정한 뒤, 확정된 구현 명세만 작은 `quick` 단위로 병렬 위임한다. 생성·통합 오버헤드가 더 큰 1회성 소작업은 직접 처리한다.
4. `mass-ulw`(`run_workflow` / `agy-dag`)를 사용할 때는 전체 프로젝트를 거대한 단일 run에 묶지 말고, phase별 run으로 실행하며 선행 phase의 검증된 증거·산출물을 후속 프롬프트에 명시한다(`dependsOn`은 순서만 보장할 뿐 출력 전달을 보장하지 않는다).
5. 대기는 `manage_task` / `hc wait` / `schedule` 알림으로 처리한다. polling 루프나 `sleep`, 대기 전용 자식을 만들지 않는다.

## 4. 수시 현황 보고 규약 (Frequent Progress Reporting)

사용자가 전체 흐름 중 현재 위치와 완료도를 계속 파악할 수 있도록 아래 시점마다 보고한다:
- **보고 시점**: 계획/Goal 등록 직후, 각 Phase 전환 시, 병렬 Wave/배치 완료 시, Blocker·미달 재계획 발생 시, PR 단위 생성·업데이트 시, 최종 완료 시.
- **필수 포함 항목**:
  1. **결론 선행 한 줄 요약**
  2. **전체 진행률**: `전체 N개 중 완료 X / 진행 중 Y / 미달·잔여 Z`
  3. **기준별 상태**: 이상적 속성(`P-*`) / QA(`QA-*`)별 `PASS` / `FAIL` / `PENDING` 및 증거 경로
  4. **다음 액션**: 방금 끝난 항목 → 지금 돌고 있는 레인 → 다음 실행할 항목
