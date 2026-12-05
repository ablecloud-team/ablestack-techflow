# Community 반복 운영 경보 보완

관련 작업: [Issue #175](https://github.com/ablecloud-team/ablestack-techflow/issues/175).

## 원인

기존 감시는 WARNING과 CRITICAL을 구분하지 않고 같은 경보도 3,600초가 지나면 재발송했다. 따라서 같은 AI Health 경고가 매시간 반복됐다. 또한 `curl -f`의 실패 결과를 모두 `000 15`로 덮어써 실제 HTTP 502와 연결 시간 초과를 구분할 수 없었다. 알림 Fingerprint에는 HTTP 코드·용량·오류 건수까지 들어 있어 수치 변화도 새 경보로 볼 수 있었다.

확인 당시 Community의 Nginx·PHP-FPM·MariaDB, 백업 무결성, 용량은 정상이었다. 다만 공개 AI Health는 502였고 AI 운영 VM은 내부 SSH/Health와 같은 대역 ARP에도 응답하지 않았다. 사용자는 계획된 중지가 아니라고 확인했다. 관리 화면에서는 해당 VM이 Running이었다. 이는 게스트 OS·가상 NIC·네트워크의 정상 동작을 보장하지 않으며, 게스트 콘솔은 브라우저 인증서 경고로 내부 상태를 확인하지 못했다. 전원·가상 네트워크를 임의로 바꾸지 않았다.

## 알림 정책

- 최초 정상·정상 유지: 보내지 않음.
- 새 WARNING 종류: 한 번 발송. 동일 WARNING과 진단 수치만 변한 WARNING: 주기 재발송 없음.
- WARNING만 해제: 일반 정상/복구 메시지 없음.
- 새 CRITICAL·승격: 즉시 발송. 동일 CRITICAL: 기존 cooldown 재알림 유지.
- CRITICAL이 있었던 경보가 모두 해제: 복구 한 번, 이후 정상 유지 무발송.
- AI Health: 기본 3회 연속 실패 시 CRITICAL로 승격, 정상 응답 시 횟수 초기화.

HTTP 응답 코드와 curl 종료 코드를 함께 보존하고, 전송 실패가 있는 HTTP 200도 정상으로 처리하지 않는다. HTTPS 인증서 검증을 유지한다. 기존 상태는 마지막 확정 Fingerprint와 관측이 일치할 때만 조건 단위로 변환하여 업그레이드 알림을 억제한다. 전송 실패는 성공으로 기록하지 않는다.

## 검증과 배포 경계

- Windows에서 38개 중 순수 정책/기존 계약 32개 통과, Linux 전용 6개 제외.
- Linux에서 전체 38개 통과. 합성 명령과 가짜 Webhook만 사용하는 완전 격리 shell 시험 6개 포함.
- 정상 반복 무발송, WARNING 값 변경·회복 무발송, 실제 CRITICAL/복구, 기존 상태 변환, Webhook 실패 재시도, HTTP 502·DNS 오류·부분 전송 구분 확인.
- Bash 문법 검사와 `git diff --check` 통과.
- 운영 변경은 감시 스크립트·공통 변수·정책 파일 3개만 대상으로 한다. Chat 비밀 설정·Community 콘텐츠·DB·테마·서비스 설정은 보존하며 백업과 롤백 경계를 둔다.
- AI 운영 VM의 실제 접속 불가 원인은 별도 콘솔 진단 대상으로 유지한다. 경보 억제로 복구했다고 보고하지 않는다.
