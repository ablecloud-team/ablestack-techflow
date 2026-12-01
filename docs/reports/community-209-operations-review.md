# Community #209 운영 문의 전환 검토

관련 Issue: #162. 사례: [HCI 종료·기동 답변](https://community.ablecloud.io/d/209/10), [웹 부하분산·CubeOS 업데이트 답변](https://community.ablecloud.io/d/209/12). 기준 코드: main `9225c7d`.

## 공개 처리

- 질문자는 이전 CCVM 배포 문제의 해결을 보고한 뒤 HCI 종료·기동, 웹 트래픽 부하분산과 CubeOS 업데이트를 문의했다. 기존 장애와 새 운영 주제를 구분했다.
- AI 게시물600·602를 같은 위치에서 교정했다. 공식 HCI 절차·자동 종료의 사전조건, Mold의 트래픽 LB와 별도 Nginx 게스트 구성, ISO 기반 업데이트와 무인 정기 업데이트의 차이를 안내했다.
- ‘관련 기능/절차를 확인하지 못했다’는 기존 설명을 교정했다. 고객 설치 버전에 기능이 포함되는지와 구성별 공식 적용 범위까지 보증하지는 않는다.
- 현재 질문599·601에는 첨부가 없다. 엔진 Turn·Artifact 등록 정보를 대조했으며 이전 배포 이미지나 로그를 현재 운영 문의의 근거로 재분석했다고 주장하지 않았다.
- 게시 직전·직후 공개 사람 댓글·해결 선택 서명을 확인하고 AI 소유권과 버전5·6을 대조했다. 현재 Case·Response·Turn과 과거 Response·Turn을 동기화하고 교정 감사 이벤트를 남겼다. 사람 댓글, 해결 선택은 변경하지 않았다.
- 이전 배포의 해결 보고를 전체 토론의 최종 해결로 처리하지 않았다. 새 운영 질문이 이어지고 해결 답변이 선택되지 않아 `WAITING_RESOLUTION`을 유지하며 KB를 임의 생성하지 않았다.
- [Community #213](https://community.ablecloud.io/d/213)은 관리자 게시물605에서 파트너 공지·기술지원센터 문의를 안내했다. 별도 AI 댓글을 추가하거나 기존 관리자 안내를 수정하지 않았다. 특정 CVE의 유효성·영향 버전을 검증 완료했다고 주장하지 않는다.

## 원인과 최소 수정

1. 원래 제목·인용한 이전 답변의 배포/마이그레이션 키워드가 현재 웹 트래픽 문의를 오염시켰다. 최신 질문의 명시적 의미 정정 뒤를 기준으로 운영 주제를 분류하고 관련 문서·소스의 검색어를 우선한다.
2. HCI 전체 재기동 문서, Mold 트래픽 LB 문서/API, Cube ISO 업데이트 구현이 검색 근거에 누락됐다. 검토한 고정 근거 네 항목을 추가했다. 미검색을 미지원의 증거로 바꾸지 않는다.
3. 비장애 운영·기능·취약 버전 적용 범위 문의가 장애 조치·시각·로그 요청 형식으로 표시됐다. 설명 의도를 전달하고 근거 부족 시 기술지원센터 안내를 사용한다. 실제 장애와 Provider 실패 경로는 유지한다.
4. 금지한 인라인 명령이 복사 가능한 실행 블록으로 바뀌었다. 금지·실행하지 말라는 문장은 그대로 보존한다.

## 검토한 고정 근거

- Docs `f25e3d652cfcc14e5b794781ead65e54d8de8bfb`: `docs/administration/system-restart-hci.md`, `docs/admin-guide/cube/cube-admin-guide-ablestack-hci.md`, `docs/administration/mold/network&traffic-mngt-guide.md` 703-737행, `docs/userGuide/3tiers/windows/windows-guide-web.md`.
- Cockpit Diplo `d0e122f01bbf3710cb926f03e0d1164d6493b4aa`: `python/host/ablestack_update.py` 44-69·389-426행, `src/features/main.js` 5422·5460·5629행, `docs/update-workflow.md`.
- Cloud Diplo `c2baaf9d507bdffa8dbafeee0c32b19c1c52f843`: `api/src/main/java/org/apache/cloudstack/api/command/user/loadbalancer/CreateLoadBalancerRuleCmd.java` 52-93행.
- Nginx 공식 [HTTP 부하분산](https://nginx.org/en/docs/http/load_balancing.html), [upstream](https://nginx.org/en/docs/http/ngx_http_upstream_module.html), [설정·기동 가이드](https://nginx.org/en/docs/beginners_guide.html).
- 공개 문서의 `latest/administration/system-restart-hci/`, `latest/administration/mold/network%26traffic-mngt-guide/` HTTP200 확인. 현재 문서의 존재와 고객 설치 릴리스의 포함 여부는 별개다.

## 시험·제한·운영 인계

- 격리 WSL ext4/Python3.12에서 전체524개 회귀시험 통과(기존515 + 신규9).
- 현재 정정 질문과 이전 CCVM 제목/인용문 경계, 실제 장애·KB 경계, 관련 소스 선택, 비장애 근거 부족 안내, 명령 금지 표현 보존, 자동 게시·중복 방지를 검증했다.
- OpenAPI39 operations와 기존 필수 필드·DB 스키마 유지. 후보 코드의 실제 운영 모델 E2E나 고객 HCI 종료·Nginx·업데이트 실행 시험을 의미하지 않는다.
- 이번 예약 작업은 개선 PR 등록까지만 수행한다. 운영 엔진은0.16.33이며 코드 병합·배포·서비스/권한/네트워크 설정 변경은 하지 않는다. 공개 답변은 기존 운영 메서드로 교정한 검토 결과이지 후보 코드가 운영 중이라는 뜻이 아니다.
- 코드 롤백은 PR 변경을 되돌린다. 공개 답변을 과거의 부정확한 내용으로 자동 복원하지 않는다. 추가 교정은 새 공개 입력을 다시 검토하고 동일 게시물에서 수행한다.

## 2026-12-02 콘솔 표시 확대 후속 검토

- [새 질문 #209/13](https://community.ablecloud.io/d/209/13)은 배포 장애나 웹 LB가 아니라 콘솔 표시 크기를 키우는 방법이다. 이미 자동 게시된 [AI 답변 #209/14](https://community.ablecloud.io/d/209/14)의 게시물 ID610을 유지해 보완했다.
- 첨부 원본을 실제 열어 Rocky Linux 10.2 설치 화면과 주변 여백을 확인했다. 현재 질문 Turn에 이미지 Artifact가 등록되어 있고 원본과 해시가 일치한다. 해당 이미지의 처리 실패 안내는 공개 답변에 없으며, 첨부에 도구 모음은 포함되지 않는다. 만료된 과거 배포 첨부를 이번 화면 분석 근거로 재열람했다고 주장하지 않는다.
- 현 엔진은 콘솔 연결 API와 일반 상위 프로젝트 문서를 근거로 수집했지만, 제품에서 숨겨진 일반 스케일 메뉴와 실제 확대 버튼의 차이를 놓쳤다. 단순 콘솔 연결·이전 CCVM 장애와 구분하는 `CONSOLE_DISPLAY` 검색 주제, 검토한 고정 근거, 모델 안내를 같은 PR #163에 추가했다. 별도 중복 PR은 만들지 않는다.
- Cloud Diplo `2a0564fa00987a1127874b954fa85c1cb9832365`를 직접 검토했다. `systemvm/agent/noVNC/vnc.html` 61-65·150-183행은 도구 모음 핸들과 `Full Screen` 버튼을 정의하고 일반 Settings/Scaling Mode는 `display:none` 영역에 둔다. `app/ui.js` 138-149행은 Safari 및 Fullscreen API 지원 여부에 따른 노출 조건이며, 1295-1323행은 버튼의 `scaleViewport` 토글과 별도 `resizeSession` 동작이다. `core/display.js` 413-432행은 화면 비율을 보존한다.
- 같은 위치의 답변에 콘솔 창 확대→도구 모음→`Full Screen` 순서, 다시 눌러 해제, 게스트 해상도·브라우저 자체 전체화면과의 차이, 여백 및 브라우저 제약을 설명했다. 고객 설치 버전이나 보이지 않는 버튼 위치까지 확인한 것으로 말하지 않으며 버튼이 없으면 기술지원센터에 확인하도록 했다. 숨김 메뉴 강제 노출·URL 수정·VM 재기동은 지시하지 않는다.
- 게시 직전 공개 댓글·선택 서명, AI 소유권·마커, 엔진 `PUBLISHED/WAITING_RESOLUTION`, 응답 버전7을 대조했다. 게시 후 동일 게시물의 공개 내용, Case/Response/Turn 동기화와 사람 입력 서명 유지 여부를 재확인했다. 고객 VM을 조작하거나 확대 성공을 대신 확인하지 않았다.
- [#214/3](https://community.ablecloud.io/d/214/3)의 담당자 영향도 안내는 그대로 유지했다. 추가 AI 게시·KB 생성·해결 선택을 하지 않았고, 향후 보안 커널 제공 계획을 완료된 패치 적용이나 실제 해결로 바꾸지 않았다.
- 새로운 회귀시험5개를 추가했다. 최신 질문/이전 장애 경계, 제품 UI 근거 우선, 숨김 메뉴·브라우저·해상도 경계, 실제 장애·KB 및 일반 연결 질문의 비대상을 검증했다. Windows 관련14개 및 격리 Linux 전체529개(기존524+신규5) 통과. OpenAPI39 operations 및 DB 스키마 유지, `git diff --check` 통과.
- 후보의 실제 운영 모델 E2E 및 고객 콘솔 조작 시험은 수행하지 않았다. 현 운영0.16.33은 유지하며 병합·엔진 배포·서비스 설정·권한 변경은 하지 않았다.
