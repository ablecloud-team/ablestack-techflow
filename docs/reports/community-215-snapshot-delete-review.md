# Community #215 스냅샷 삭제 문의 검토

관련 Issue: #166. [질문](https://community.ablecloud.io/d/215), [기존 AI 답변](https://community.ablecloud.io/d/215/2). 기준 main `9225c7d`. 점검일 2026-12-03.

## 공개 근거와 한계

- 질문은 QCOW2 스냅샷 삭제 실패 후 Error 기록 정리와 VM 파기에 필요한 공식 절차·지원 패치 문의다. 질문자가 추가한 인라인 로그와 에이전트 버전을 실제 확인했다. 이 토론에는 이미지·파일 첨부가 없으며 미열람 첨부 분석이나 고객 호스트 조작을 주장하지 않는다.
- 삭제 명령 실패/코드1은 제공된 로그에서 확인된다. 목록이 비었다는 것은 질문자의 보고이며 실제 목록 조회의 전체 원문을 본 것은 아니다. 이 둘만으로 미존재·손상·DB 잔존을 확정하지 않는다.
- 질문자가 제공한 패키지의 정확한 구현과 공식 정리 절차·지원 패치 포함 여부는 확인하지 못했다. 현재 코드·다른 삭제 분기의 미존재 성공 처리를 고객 설치 버전의 보장으로 바꾸지 않는다.

## 엔진 상태와 복구

- 운영 엔진0.16.33의 최초 답변612는 일반 버전·시각·로그 요청이었다. 이후 사람 댓글613·614는 Poller pending 상태였고 Case에는 반영되지 않았다.
- Activepieces 실행 메타데이터와 Gateway의 정제된 오류 코드를 대조했다. 실행성/진행성 재작성 거부, Provider 일시 실패 및 일부 공식 웹 보완 실패가 반복됐다. 관찰하지 않은 생성 후보 본문을 근거로 단일 실패 원인을 단정하지 않는다. 컨테이너 healthy와 Poller failed=0만으로 후속 처리 성공이라고 판단하지 않았다.
- 공개 댓글·선택·서명과 AI 소유권·마커를 확인한 뒤 **기존 게시물612에서만** 확인된 사실, 미확인 범위, 기술지원센터 승인 절차를 요청할 항목을 보완했다. 버전·시각·로그를 다시 일반적으로 요청하지 않는다. 원문 로그·고객 식별정보는 이 보고서와 시험에 복제하지 않는다.
- 반복 실패 수동 복구는 Case 행 잠금과 예상 상태/버전 비교로 보호했다. 후속 사람 댓글을 수정하지 않고 기존 공개 입력을 엔진 Turn에 기록했으며 Case/Response/AI Turn을 동일 본문으로 동기화하고 멱등 감사 이벤트를 남겼다. 늦은 자동 실행은 기존 Turn 충돌 및 동일 v1 게시 마커를 재사용하도록 기존 코드 경로를 확인했다. Poller 상태 파일 직접 수정, 작업 중단·서비스 재시작은 하지 않았다.
- 게시 후 공개 동일 ID/작성자/내용, Case/Response/Turn 및 사람 입력 서명 유지 여부를 검증했다. 해결 선택·KB는 생성하지 않았고 `PUBLISHED/WAITING_RESOLUTION`을 유지했다. 고객 VM·스토리지·DB를 정리하거나 실제 해결 완료를 확인한 것이 아니다.
- 자동 Poller가 후속 입력을 확인해 pending2건을0건으로 해소한 것을 재조회했다. 중복 답변을 새로 만들거나 Poller 상태 파일을 직접 지우지 않았다.

## 공통 근거 선택 보완

- QCOW2/qemu와 스냅샷 키워드가 동결·콘솔 근거로 확장되며 실제 삭제 구현이 선택되지 않는 문제를 재현했다. KVM/QCOW2 삭제 전용 앵커와 소스 우선순위를 추가했다.
- 요청받은 버전만 답한 후속 댓글은 앞선 삭제 문맥을 보존한다. 명시적 새 주제, 생성·동결 문의, 다른 하이퍼바이저의 삭제는 이 경로로 강제하지 않는다.
- 검토한 고정 근거와 모델 안내는 내부 QCOW2·외부 파일·RBD 분기, 설치 빌드 차이와 공식 지원 경계를 보존한다. 코드1을 오류 원인으로 단정하거나 수동 DB 정리·잠금 우회·이미지 강제 수리 명령을 만들지 않는다.
- 실행성/진행성 안전 게이트와 Provider 실패 재시도는 변경하지 않았다. PR #163의 비장애 운영 설명 변경과 별개이며 신규 삭제 실패 보완만 포함한다.

## 검토한 소스

Cloud Diplo `2a0564fa00987a1127874b954fa85c1cb9832365`:

- `plugins/hypervisors/kvm/src/main/java/com/cloud/hypervisor/kvm/storage/KVMStorageProcessor.java` 2960-3027행: 삭제 저장소 분기와 현재 외부 파일 삭제.
- `plugins/hypervisors/kvm/src/main/java/org/apache/cloudstack/utils/qemu/QemuImg.java` 628-648행: 명령 실행과 특정 오류 문구 처리. 모든 설치 빌드/다른 분기에 일반화하지 않는다.
- `engine/storage/snapshot/src/main/java/org/apache/cloudstack/storage/vmsnapshot/StorageVMSnapshotStrategy.java` 388-411행: VM·볼륨 스냅샷 관계별 삭제.
- `server/src/main/java/com/cloud/vm/snapshot/VMSnapshotManagerImpl.java` 616-638행: 삭제 가능 상태와 진행 중 작업 검사.
- `plugins/hypervisors/kvm/src/main/java/com/cloud/hypervisor/kvm/resource/wrapper/LibvirtDeleteVMSnapshotCommandWrapper.java` 84-130행: 별도의 레거시 VM 스냅샷 삭제 경로. 현재 고객 로그의 경로라고 단정하지 않는다.
- [QEMU 공식 qemu-img 문서](https://www.qemu.org/docs/master/tools/qemu-img.html): 목록/삭제 옵션과 사용 중인 이미지 수정 위험. 작업 명령 실행이나 고객 이미지 검사는 수행하지 않았다.

## 검증과 인계

- 신규8개 단위 회귀시험 통과. 삭제/동결 분리, 구현 선택, 버전만 제공한 후속 정보, 새 주제·다른 하이퍼바이저·생성 경계, 고정 근거의 위험/지원 한계, UTF-8 검색 한도 포함.
- 격리 Linux/Python3.12에서 전체523개(기준 main515 + 신규8) 통과. 이 수치는 별도 미병합 PR #163의 시험을 합산한 것이 아니다. OpenAPI39 operations, DB 스키마·기존 JSON 계약 유지, `git diff --check` 통과.
- 실 운영 모델 E2E, 고객 VM 삭제/복구·공식 패치 적용 시험은 수행하지 않았다. 근거 선택 개선이 모든 Provider 일시 실패를 고친다는 의미도 아니다.
- R2 답변 품질 변경. origin 작업 브랜치에서 upstream/main으로 Draft PR을 등록하며 자동 병합·운영 코드 배포·서비스 설정·권한 변경은 하지 않는다. 운영0.16.33 유지.
- 고객의 후속 해결 보고가 생기면 다시 검토한다. 코드 롤백은 PR을 되돌리며 공개 답변을 일반 정보 요청으로 자동 복원하지 않는다.

## 사용자 요청에 따른 재검토: 원인·강제 정리·이관

- 인라인 로그의 삭제 시작과 삭제 실패를 작업 식별자·스냅샷 이름별로 다시 대조했다. 서로 다른 작업의 시작 메시지를 두 실패 건의 성공/원인으로 합치지 않았다. 원문 로그나 고객 식별정보는 시험·이 보고서에 복제하지 않았다.
- `LibvirtDeleteVMSnapshotCommandWrapper` 87-116행과 `utils/src/main/java/com/cloud/utils/script/Script.java` 690-724행을 연결했다. 전자는 파이프 stdout을 null만 검사하지만 후자는 stdout이 없을 때 빈 문자열을 반환할 수 있다. 미일치 결과가 삭제 재시도로 이어질 수 있는 소스상 원인 후보이며 설치 바이너리의 확정 결함은 아니다. 앞선 목록 조회가 실패했는데 빈 출력만 보고 성공 처리하는 수정도 위험하다.
- 이미 제공된 로그가 긴 건강 상태 행에 둘러싸여, 버전만 제공한 후속 댓글과 장문의 이전 AI 답변 사이에서 사라지는 입력 경로를 보완했다. 사람 입력에서 대표 명령/결과 행을 원문 그대로 추출해 이전 AI 답변 앞에 배치한다. 완전한 대상·이름·작업 식별자를 보존하고 같은 명령이라도 다른 결과를 구분한다. 4000자 문맥과 후속4000바이트 검색 경계를 함께 시험했다. 새 주제로 바뀌었을 때나 AI가 작성한 명령만 있는 경우는 이 로그 보존 대상으로 삼지 않는다.
- 강제 정리 질문도 기존 스냅샷 사건의 후속으로 인식하고, 실제 스냅샷 존재/부재/조회 실패에 따른 사용자 확인 방법을 먼저 설명한다. 지원센터 이관만 반복하지 않되 불명확한 실체나 권한을 무시한 파괴적 명령을 만들지 않는다.
- `DeleteVMSnapshotCmd`는 vmsnapshotid만 받고 force 옵션은 없다. `VirtualMachineManagerImpl` 2363-2374행은 KVM의 일반 파기에서 스냅샷 삭제 실패를 우회하지 않는다. `UserVmManagerImpl` 6231-6249행은 VM 자체가 Destroyed/Expunging/Error일 때만 관리자 완전 삭제를 허용하고 DB 스냅샷 정리를 먼저 호출한다. 스냅샷 Error와 VM Error는 다르다. `ui/src/config/section/compute.js` 511-517행의 UI 노출 조건과 API UUID 인수도 확인했다.
- DB 메타데이터 정리를 예외적 복구 방법으로 설명하고 `VMSnapshotVO`, `VMSnapshotDetailsVO`, `DefaultVMSnapshotStrategy` 277-296·457-475행, `framework/db/src/main/java/com/cloud/utils/db/GenericDaoBase.java` 2034-2073행을 대조했다. 물리 실체·전체 볼륨/체인·parent/current/details·사용량·백업·경합 통제가 선행돼야 한다. 공개 답변에는 대상 확인용 SELECT를 제공했으며 확인되지 않은 공통 파괴적 DML이나 VM 상태 조작을 제공하지 않았다.
- 기존 AI 게시물612에서 로그 재분석, 사용 중이 아닌 동일 이미지의 조회 명령과 정상 기준, 관리자 완전 삭제 조건/API 형태, DB 복구 범위와 직접 해결되지 않을 때의 지원센터 이관을 다시 공개했다. 작성자/게시물 ID/마커·공개 사람 서명을 확인하고 Case/Response/Turn과 내부 근거를 동기화했다. 실제 고객 조회·삭제·DB 복구·공식 패치 적용은 수행하지 않았고 KB·해결 선택도 만들지 않았다.
- AI Gateway 전체528개(최초523 + 추가5)와 관련13개 회귀시험 통과. 기존 진행성/실행성 게이트·Provider 실패 경로·OpenAPI39 operations·DB 스키마는 유지했다. 실제 운영 모델 E2E나 고객 삭제 성공을 의미하지 않는다.

## 사용자 요청 추가: 로그 토론의 대형 이모지

- 운영 #215 로그 화면과 DOM/CSS에서 `img.emoji`의 원본72px 이미지가 테두리 포함74×74px로 표시됨을 재현했다. 기본 `img.emoji { height:1.5em }`을 더 구체적인 `body .Post-body img { height:auto; border:1px; border-radius:12px }`가 덮어쓴 것이 원인이다.
- 일반 첨부 스타일은 `img:not(.emoji)`에 유지하고 인라인 이모지만 1.5em·테두리 없음·인라인 기준선으로 분리했다. 사람 로그 본문을 편집하거나 이모지 기능/서비스 설정을 변경하지 않는다.
- 소스의 두 CSS 규칙을 추출한 고객 데이터 없는 로컬 브라우저 fixture에서 16px 본문 이모지74→24px, 20px 본문에서는30px를 확인했다. 일반 첨부는98×74px로 전후 동일했다. 실제 Flarum 전체 빌드나 운영 배포 검증과는 구분한다.
- Flarum 계약 시험25개(테마 관련18개 포함) 통과. 이모지를 일반 이미지 규칙에서 제외하고 본문 상대 크기·테두리·기준선을 유지하는 신규 회귀시험을 추가했다. 로컬 미리보기 서버는 시험 후 종료했다.
- **수정 CSS와 엔진 코드는 같은 Draft PR #167에 포함하며 운영에 배포하지 않았다.** 공개 기술 답변의 재게시만 운영에 반영됐으며, UI는 승인된 테마 배포 후 해당 토론·일반 첨부·모바일 화면을 재확인해야 한다.
