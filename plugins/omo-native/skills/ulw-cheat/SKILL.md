---
name: ulw-cheat
description: "사용자의 이상적 상태를 기준으로 조사, 상세 계획, goal 기반 실행, 작은 quick 작업의 병렬 워크플로, 엄격한 실제 표면 QA 및 UI/UX · HIG · Visual QA(Before/After PR 포함)를 끝까지 수행한다. 사용자가 ulw-cheat, ulwcheat, 또는 마법프롬트를 명시적으로 호출하거나 이 전체 실행 절차를 요청할 때 사용한다. 계획 승인을 반복해서 묻지 않는다."
metadata:
  short-description: 이상적 상태와 증거를 기준으로 끝까지 실행
---

# ulwcheat (`ulw-cheat` / 마법프롬트)

> **Antigravity (`agy`) Native Substrate Mapping (`omo-native`):**
> - **조사 (`eval` / `explore` / `librarian`)**: 병렬 `run_command`/`rg`/`omo-bundle_ast-grep`/`omo-native_lsp` + `invoke_subagent(TypeName="explore" | "librarian")` 또는 `omo-native_agents` `hc` 레인.
> - **계획·목표 (`ulw-plan` / `create_goal` / `ulw-loop` / `todo`)**: `update_steps` + 네이티브 `/goal` + `agy-omo loop create-goals --session "<conversationId>"` (`.omo/ulw-loop/`) + `.omo/plans/` (`ulw-plan`).
> - **실행 (`task` / `quick` / `mass-ulw` / `OMO_DAG_SDK_ROOT`)**: `run_workflow` (`agy-dag` / `agy-omo dag`) 또는 `swarm` + `quick`/`quick-worker` 또는 `omo-native_agents` `hc` 인터랙티브 레인(`codex-quick`/`claude-quick`, `Workspace="branch"` 격리); 필요 시 `SubagentModelTierGuard` 준수(`Model="pro"` on Frontier).
> - **브라우저 (`Aside` / CodeMode / QA)**: 네이티브 `/browser` + `omo-bundle_bsk` (`focused: false`, `bsk_assist` 휴먼 핸드오프) + 실기기/실표면 증거 수집 후 즉시 정리.

이 스킬은 실행 워크플로다. 사용자가 함께 제공한 작업을 조사하고 계획하고 구현하고 검증한다. 스킬의 설치·설명·검토만 요청했다면 그 요청만 수행하고 아래 워크플로를 시작하지 않는다. 작업 인자가 없으면 임의의 제품이나 목표를 만들지 말고 수행할 작업을 요청한다.

사용자 원문은 [references/original-prompt.md](references/original-prompt.md)에 보존되어 있다. 계획과 증거 기록은 [references/plan-and-evidence.md](references/plan-and-evidence.md)의 양식을 사용한다. 상대 경로는 이 SKILL.md가 있는 디렉터리 기준이다.

## 실행 계약

- 영향을 받는 최종 사용자가 실제 고객인지, 프로그래머인지, 코드·에이전트 소비자인지 구분한다. 현재 사용 방식과 변경 후 사용 방식을 구체적으로 기술한다.
- 요청 범위 내에서 걸림, 이상한 동작, 리그레션, 경험의 열화가 없는 이상적 상태를 관찰 가능한 속성으로 정의한다. 각 속성에 이유를 붙인다. 현재 상태와의 모든 확인된 차이를 gap ID로 관리한다.
- 이상적 상태 → 차이 → 계획 작업 → QA 시나리오 → 증거를 1:1로 추적한다. 통과하지 못한 속성은 예외 없이 남은 작업으로 등록하고 해결한다. 확인할 수 없는 항목을 통과로 바꾸지 않는다.
- 계획 승인은 이 스킬 호출로 사전 승인된 것으로 취급한다. 같은 계획 승인을 재질문하지 않는다. 다만 호출은 파괴적 작업, 유료 지출, 외부 게시·배포, 권한 변경 등에 대한 포괄 승인이 아니다. 상위 지침과 사용자의 실제 권한을 지킨다. 발견 가능한 사실을 사용자에게 묻지 않는다.
- 완벽함은 정의된 속성과 실행 증거의 전부 통과로 판단한다. 유한한 QA로 모든 미래 동작의 무결함을 보증했다고 표현하지 않는다. 관찰된 미달 사항은 재계획·수정·재검증한다.
- 내장 스킬을 복사하거나 수정하지 않는다. 없는 도구·SDK·역할을 있는 것처럼 호출하지 않는다. 상위 지침 및 명시적 사용자 요청이 우선한다.

## 1. 조사하고 사용자 모델을 확정한다

1. 요청, 저장소 지침, 관련 메모리, 기존 변경 상태를 읽는다. 관련 내장 스킬 설명을 확인하고 실제 수행할 워크플로의 본문만 읽는다.
2. 독립적인 첫 조사 항목은 한 JS eval 셀에서 병렬 실행한다. 심볼은 LSP, 코드 구조는 ast-grep, 문자열·경로·이력은 텍스트 검색과 Git으로 조사한다. 파일은 read로 읽는다.
3. 내부 코드·테스트·관례·흐름은 실제 `explore` 에이전트로, 외부 API·문서·계약은 `librarian`으로 읽기 전용 조사한다. 원문의 `explorian`은 실행 도구상의 `explore`를 뜻한다. 독립된 조사 영역은 같은 wave에서 백그라운드로 실행한다. 조사량은 결정에 필요한 근거의 충분성으로 판단한다. 같은 질문에 두 wave가 새 근거를 주지 않으면 검색을 중단하고 근거 또는 미확정 사항을 기록한다.
4. 자식 프롬프트는 영어로 작성하고 `TASK:`, `DELIVERABLE`, `SCOPE`, `VERIFY`, `STOP WHEN`을 포함한다. 조사 자식은 읽기 전용으로 제한한다. 반환값은 주장으로 취급하고 핵심 결론을 직접 근거와 대조한다.
5. 사용자별 현재 사용 흐름·문제·변경 후 사용 흐름을 기록한다. 이상적 속성, 이유, 현재 근거, 차이, 해결 방법을 빠짐없이 연결한다. 확인되지 않은 사실은 미확정으로 표시한다.

## 2. 상세 계획과 goal을 등록한다

1. 설치된 `ulw-loop`를 읽고 해당 환경의 SDK로 목표를 만든다. OMO native에서는 JS eval에서 `OMO_AGENT_TOOLKIT_SDK_ROOT`의 `sdk.js`를 import하고 `agentToolkit.createGoals({ brief })`를 사용한다. 세션 ID를 임의로 전달하거나 loop 상태 파일을 직접 수정하지 않는다.
2. 반환된 handoff에 따라 `create_goal({ objective })`로 전체 목표를 등록한다. 이미 같은 실행의 goal이 있다면 중복 생성하지 않는다. 목표에는 사용자에게 보이는 결과, 정확한 QA 호출·이진 통과 조건·증거 경로, 완료 시점을 명시한다. loop ledger가 goal과 notepad의 단일 소유자다.
3. 작업 규모를 LIGHT/HEAVY로 분류하고 이유를 기록한다. 보안·인증·권한, 데이터 마이그레이션, 동시성, 새로운 외부 통합, 새 계층, 경계 간 리팩터링 또는 엄격한 검토 요구는 HEAVY다. 중간에 위험이 발견되면 상향하고 누락된 검증을 보충한다.
4. `ulw-plan` 수준의 결정 완료 계획을 작업 저장소의 `.omo/`에 작성한다. 사용자 모델, 이상적 상태와 이유, 현재 차이와 이유, 정확한 경로·인터페이스·의존성·수정 범위, 금지할 범위 확대, 테스트 전략, QA, 증거, 정리 절차를 포함한다. 이는 계획 문서의 상세도를 뜻한다. 이 실행 스킬이 자동으로 계획 전용 모드로 바뀌거나 승인 대기를 반복하는 뜻은 아니다. 사용자가 별도로 ulw-plan을 호출했다면 그 모드의 실행 경계를 따른다.
5. 모든 원자 작업을 단계별 todo에 등록한다. 파일 계획과 todo의 작업 식별자를 맞춘다. 작업 시작·완료·추가·포기 순간에 todo를 갱신한다. 의존 작업은 선행 결과가 검증되기 전에 시작하지 않는다.
6. reviewer가 필요한지는 실제 적용되는 워크플로의 gate를 따른다. plan-reviewer/plan-consultant의 계획 gate를 우회하지 않는다. gate가 없으면 diff, 진단, 속성별 증거를 직접 검토해 기록한다.

## 3. 작은 quick 작업으로 실행한다

1. 설치된 `mass-ulw`와 그 `references/planning.md`를 읽은 뒤 그래프를 정의한다. workflow는 여러 실행 도구 중 하나다. 전체 프로젝트를 한 거대한 run으로 고정하지 않는다.
2. 각 goal/phase의 의존 작업을 한 workflow run으로 실행하고, 검증된 결과로 다음 phase의 새 run을 만든다. 독립 phase는 쓰기 범위가 완전히 분리될 때만 동시에 실행한다. 순서 없는 독립 작업은 백그라운드 task batch로 처리한다.
3. `unspecified-low`에 넓은 구현을 맡기는 대신, 근거·정확한 수정 범위·성공 조건이 확정된 작은 작업으로 분해하여 `quick`에 맡긴다. 각 자식에게 경로, 수정 금지 범위, 입력·출력 계약, 테스트, 실제 QA, 증거 경로, 종료 조건을 제공한다. 같은 파일의 동시 수정을 금지한다.
4. quick이 결정할 수 없는 설계·복잡한 알고리즘·보안 판단은 더 잘게 나누는 것만으로 해결되지 않는다. 먼저 책임자가 판단하거나 적합한 전문 역할로 해당 판단만 해결하고, 결정된 구현을 작은 quick 작업으로 돌린다. 작업 생성·통합 비용이 더 큰 단일 작업은 직접 수행한다.
5. workflow SDK는 환경의 `OMO_DAG_SDK_ROOT`에서 import한다. 정의, 시작, 재시도, 수정, 조향은 실제 설치 버전의 API를 확인해 사용한다. node의 `dependsOn`은 순서만 보장하므로 출력 전달을 암묵적으로 가정하지 않는다. 선행 증거·artifact를 후속 프롬프트에 명시한다.
6. 진행 중 자식의 범위를 감독한다. 실패 시 원인을 바꾸고 해당 node 또는 영향을 받는 의존 node만 재시도한다. 완료한 node를 불필요하게 다시 실행하지 않는다. 자식 완료 보고만으로 기능을 통과 처리하지 않는다.
7. 기다림은 monitor 또는 백그라운드 완료 알림으로 처리한다. 상태 polling, 고정 sleep, 대기 전용 자식을 만들지 않는다. 독립 작업이 없다면 turn을 끝내고 알림으로 재개한다.

## 4. 엄격한 QA로 이상적 상태와 대조한다

각 작업은 READ → 재현/기준선 → CHANGE → RUN → CLEAN → VERIFY 순서를 따른다.

- 기존 테스트를 먼저 읽고 의도를 기록한다. 버그는 수정 전 실패를 재현한다. 기존의 잘못된 테스트를 green으로 만들기 위해 변경하지 않는다. 회귀를 놓칠 때만 주변 관례에 맞는 테스트를 추가한다. 순수 문구·문서 변경에는 문장 고정 테스트를 만들지 않는다.
- 시나리오마다 정확한 도구와 호출, URL·payload·selector·키 입력 등 실제 입력, 하나의 PASS/FAIL 관찰값, 증거 경로를 실행 전에 적는다. happy path, 실패/경계, 인접 기능의 회귀를 다룬다. HEAVY는 적대적 입력과 관련 위험까지 포함한다.
- 변경 동작을 실제 표면에서 직접 실행한다. HTTP는 상태·헤더·본문, 브라우저는 실제 페이지의 action log와 screenshot, GUI는 실행 앱의 action log와 screenshot, TUI는 실제 PTY와 xterm.js 렌더 screenshot 및 transcript를 확보한다. CLI·데이터 작업은 실제 stdout·parsed config·DB diff가 유효한 표면이다. dry-run이나 테스트 통과만으로 사용자 동작을 증명하지 않는다.
- 브라우저는 머신의 설치 상태와 사용자 지침을 따른다. Aside가 설치된 환경은 native Aside/검증된 CodeMode를 사용하며 연결 실패를 다른 브라우저로 우회할 이유로 삼지 않는다. 사용자의 프로필·쿠키·로그인을 보존한다.
- frontend는 변경 뒤 screenshot을 보고 다음 변경을 한다. desktop/mobile을 확인한다. 공간·3D 작업은 여러 각도로 렌더링한다.
- QA가 만든 서버·브라우저 세션·컨테이너·포트·임시 파일은 즉시 teardown todo를 등록하고 정리한다. 증거 artifact는 보존하고 QA용 자원만 제거한다. 정리 결과를 기록하지 않은 시나리오는 완료하지 않는다.
- 수정 파일의 LSP 진단, 관련 테스트, 저장소 필수 검사를 실행한다. 실패·lint·타입 오류를 숨기거나 skip/xfail로 바꾸지 않는다. 비동기 테스트는 이벤트 구독 후 동작을 일으키고 bounded timeout으로 await한다. 고정 sleep으로 통과시키지 않는다.
- 각 이상적 속성의 증거를 직접 비교한다. FAIL이면 todo와 loop 기준에 반영하고 재계획·수정·재실행한다. 입력이 바뀐 증거는 재수집한다. 불변 입력의 증거는 이유와 함께 재사용한다.
- loop evidence/checkpoint는 설치된 SDK를 통해 기록한다. commit·merge는 사용자의 실제 승인과 저장소 정책에 따른다. 미확인 타인의 변경이나 stash를 삭제하지 않는다.

## 5. 보고와 종료

보고는 계획 등록, phase 전환, blocker·계획 변경, 최종 전달 시점에 한다. 결과를 먼저 쓰고 완료 수, 기준별 PASS/FAIL, 증거 경로, 현재 작업, 다음 작업을 제공한다. todo는 보고 직전이 아니라 상태가 바뀌는 즉시 갱신한다.

완료 조건: 요청한 이상적 속성이 모두 실제 표면 증거로 PASS, 관련 검사 결과가 clean 또는 기존 실패로 명확히 설명됨, 새 회귀 없음, QA 자원 정리 완료, 계획·todo·loop ledger가 현재 상태와 일치함. 필수 review gate가 있다면 통과해야 한다. 조건을 만족하면 결과·기준별 증거·잔여 제약·허가된 commit 내역을 전달하고 즉시 멈춘다. 미달 항목이나 외부 blocker를 완료로 포장하지 않는다.

## 6. UI/UX · HIG · Visual QA 모드 (디자인·프론트엔드 작업 시)

디자인·웹/앱 UI·사용성 개선 작업에서 마법프롬트([references/original-prompt.md](references/original-prompt.md) 3절)를 적용할 때는 위 일반 계약에 더해 아래 4단계를 따른다:

1. **보편 HIG 추출 + 디자인 `ulw-explore`**: `mass-ulw`(`run_workflow` / `agy-dag`)로 Apple Human Interface Guidelines(`developer.apple.com/design/human-interface-guidelines`) 등 기준 문서의 핵심 요소를 분할 추출한 뒤, 애플 고유 플랫폼 장식을 제외한 **보편 인터페이스 가이드라인(페르소나·사용자 경험·여정)** 을 도출하고 현재 제품 UI/UX를 `ulw-explore`로 전수 조사한다.
2. **이상적 상태 정의 + 무타협 위반 감사 + 스크린샷 기록**: 보편 가이드라인 기반으로 제품의 가장 이상적인 상태를 정의하고, 현재와의 모든 차이를 가차없이 나열한다. `frontend`, `visual-qa`, `remove-ai-slops` 등 프론트엔드 관련 스킬과 레퍼런스를 모두 읽고 위반사항까지 빠짐없이 목록화하며, 실제 화면 **스크린샷을 직접 촬영**하고 `ulw-loop`(`agy-omo loop`) 기록·증거로 모든 위반사항을 캡처·보존한다.
3. **검증 장치 포함 `ulw-plan`**: 수정 계획에 "고쳐졌음을 확인하는 장치"와 `visual-qa` 세부 조건을 하나도 빠짐없이 포함해 `.omo/plans/`에 명시한다.
4. **최대 병렬 실행 + 다중 Before/After PR + 수시 현황 보고**: 추가 질문 없이 계획대로 `mass-ulw` + `ulw-loop` + `ulw-execute`를 최대 병렬로 실행·검증한다. 논리적 개선 단위별로 여러 PR을 구성해 PR 본문에 **Before/After 스크린샷**을 직접 첨부하여(GitHub user attachment 규칙 준수) 개선을 명확히 드러내고, 진행 중 **전체 작업 중 완료·진행·잔여 비중과 현황을 자주 보고**한다.
