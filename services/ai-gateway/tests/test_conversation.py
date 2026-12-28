from __future__ import annotations

import unittest
from uuid import uuid4

from app.conversation import (
    ACTIONABILITY_RETRY_INSTRUCTION,
    PROGRESSION_RETRY_INSTRUCTION,
    build_conversation_question,
    build_chat_question,
    build_knowledge_base_question,
    selected_resolution_is_unverified_recommendation,
    windows11_diplo43_tpm_result,
    build_progression_retry_question,
    _support_excerpt,
    community_actionability_issues,
    community_result_advances,
    conversation_artifact_ids,
    is_resolution_progress_update,
    probable_identifier_typos,
    resolution_progress_result,
    standalone_libvirt_tcp_result,
    standalone_kvm_import_result,
    migration_option_explanation,
    snapshot_memory_support_result,
    cloud_center_connection_result,
    storage_preserving_reinstall_result,
    sync_account_hardening_result,
    classify_shadow_password_field,
    ccvm_storage_security_result,
    infer_reinstall_goal,
    reinstall_reset_result,
    hci_center_redeployment_result,
    is_confirmed_resolution_report,
)
from app.embedding import MAX_INPUT_BYTES, validate_inputs
from app.models import CommunityCaseCreateRequest, ComprehensiveQueryRequest, ComprehensiveSynthesisRequest
from app.responses import COMPREHENSIVE_SYSTEM_POLICY
from app.versioned_assist import format_public_answer, format_knowledge_base


class ConversationProgressionTest(unittest.TestCase):
    def test_resolved_preflight_then_directory_failure_is_not_a_resolution(self):
        question='해결되니 pcs 클러스터 호스트에 /vmconfig/ccvm 폴더생성 명령 실패 이 오류가 발생해'
        self.assertIsNone(resolution_progress_result(question))

    def test_support_excerpt_is_bounded_and_keeps_short_text_unchanged(self):
        short='Accepted publickey; no matching host key type found'
        self.assertEqual(short,_support_excerpt(short,300))
        text='PREFIX\n'+'x'*2000+' no matching host key type found. Their offer: sk-ssh-ed25519 [preauth] '+'y'*2000+'\nEND'
        for limit in (300,500,900,1200):
            value=_support_excerpt(text,limit)
            self.assertLessEqual(len(value),limit)
            self.assertIn('no matching host key type found',value)
            self.assertIn('PREFIX',value)
            self.assertIn('END',value)
            self.assertIn('…',value)  # Cropped peer/line fragments must not look complete.

    def test_new_ssh_diagnostic_advances_but_same_command_or_bare_identifier_does_not(self):
        command="ssh -o BatchMode=yes -o ConnectTimeout=5 '<TARGET>' 'echo ok'"
        previous=[{'role':'ASSISTANT','content':'대상 상태를 확인해 주세요.'}]
        report={'state':'ANSWERED','report':{'recommendedActions':['```bash\n'+command+'\n```'],'unknowns':[]}}
        self.assertTrue(community_result_advances(report,previous))
        self.assertFalse(community_result_advances(report,[{'role':'ASSISTANT','content':command}]))
        report['report']['recommendedActions']=['`ssh` 상태를 알려주세요.']
        self.assertFalse(community_result_advances(report,previous))

    def test_ssh_policy_keeps_peers_and_ip_addresses_distinct(self):
        self.assertIn('source/target/account/time',COMPREHENSIVE_SYSTEM_POLICY)
        self.assertIn('Interpret IP addresses as whole endpoints',COMPREHENSIVE_SYSTEM_POLICY)
        self.assertIn('arbitrary tenant VMs',COMPREHENSIVE_SYSTEM_POLICY)

    def test_middle_ssh_failure_survives_human_log_compaction_and_retry(self):
        raw = ('로그 시작: Accepted publickey for root\n' + '반복 상태 행입니다.\n'*120
               + 'sshd: no matching host key type found. Their offer: sk-ssh-ed25519@openssh.com [preauth]\n'
               + '반복 상태 행입니다.\n'*120 + '로그 끝: 이제 어느 대상을 확인해야 하나요?')
        turns=[{'sourcePostId':'1','postNumber':1,'role':'REQUESTER','content':'CCVM 배포 오류입니다.'},
               {'sourcePostId':'2','postNumber':2,'role':'ASSISTANT','content':'배포 상태를 알려주세요.'}]
        incoming={'postId':'3','postNumber':3,'turnRole':'REQUESTER','question':raw}
        for prompt in (build_conversation_question('CCVM 배포 오류',turns,incoming),
                       build_progression_retry_question('CCVM 배포 오류',turns,incoming)):
            self.assertLessEqual(len(prompt),4000)
            self.assertIn('Accepted publickey',prompt)
            self.assertIn('no matching host key type found',prompt)
            self.assertIn('어느 대상을 확인',prompt)

    def test_resolution_report_is_not_general_requirement_or_proven_root_cause(self):
        turns = [{'sourcePostId':'566','postNumber':1,'role':'REQUESTER','content':'Host2가 Ineligible입니다.'},
                 {'sourcePostId':'568','postNumber':3,'role':'REQUESTER','content':'가상머신이 1개씩 필요하다는 것을 알아 해결했습니다.'}]
        prompt = build_knowledge_base_question('호스트 HA Ineligible',turns,'568')
        self.assertIn('특정 조치 후 해결됐다고 보고해도',prompt)
        self.assertIn('제품 전체의 필수 조건',prompt)
        self.assertIn('첨부에 반례',prompt)
        self.assertIn(turns[1]['content'],prompt)

    def test_hci_center_redeployment_answers_initial_and_clarifying_requests(self):
        initial = 'ABLESTACK HCI 3노드에서 CCVM과 SCVM을 초기화하고 다시 구성하는 방법을 알려주세요.'
        followup = 'ABLESTACK 4.7.4 버전이며, 클라우드센터와 스토리센터를 다시 재배포하려고 합니다.'
        turns = [{'role': 'REQUESTER', 'content': initial},
                 {'role': 'ASSISTANT', 'content': '버전과 오류 시각을 알려주세요.'}]
        for result in (hci_center_redeployment_result(initial), hci_center_redeployment_result(followup, turns)):
            self.assertEqual('PROCEDURE', result['answerIntent'])
            answer = format_public_answer(result)
            for expected in ('구성 전', '스토리지센터VM 삭제', '백엔드 명령으로 우회하지', 'Glue RBD', 'Mold에 접속'):
                self.assertIn(expected, answer)
            for excluded in ('rbd rm', 'virsh destroy', 'rm -rf', '오류 시각을 알려'):
                self.assertNotIn(excluded, answer)
            self.assertEqual((), community_actionability_issues(result))
            self.assertTrue(community_result_advances(result, turns))

    def test_hci_center_redeployment_does_not_reuse_unrelated_context_or_version(self):
        initial = 'ABLESTACK HCI의 CCVM과 SCVM을 초기화하는 방법을 알려주세요.'
        for question in ('SCVM 재배포 후 오류가 납니다. 해결 방법?', 'SCVM 재배포 방법은? 버전 4.7.2입니다.',
                         'CCVM 접속이 안 됩니다. 로그는 어디인가요?'):
            self.assertIsNone(hci_center_redeployment_result(question, [{'role': 'REQUESTER', 'content': initial}]))
        self.assertIsNone(hci_center_redeployment_result('SCVM 초기화 방법?', [{'role': 'ASSISTANT', 'content': initial}]))

    def test_explicit_requester_reset_goal_survives_assistant_preservation_advice(self):
        turns = [
            {'role': 'REQUESTER', 'content': 'VM Cube를 재설치하고 싶습니다.'},
            {'role': 'REQUESTER', 'content': '모든 스토리지를 공 디스크로 만들고 보존하는 절차가 필요 없이 초기화하려고 합니다.'},
            {'role': 'ASSISTANT', 'content': '기존 데이터를 보존하고 재사용하십시오.'},
        ]
        question = '현재 공유 LUN 방식이고 GFS의 ISCSI와 마운트를 해제했지만 VM을 정지하였는지 확인하지 않았음. 올바른 재설치 방법 안내.'
        self.assertEqual('RESET', infer_reinstall_goal(question, turns))
        result = reinstall_reset_result(question, turns)
        answer = format_public_answer(result)
        self.assertIn('올바른 재설치 준비 순서가 아닙니다', answer)
        self.assertIn('빈 LUN', answer)
        self.assertIn('초기화', answer)
        self.assertNotIn('기존 LUN 데이터를 보존하는 절차를 안내', answer)
        self.assertNotIn('wipefs -a', answer)
        self.assertIsNone(storage_preserving_reinstall_result(question, 'iSCSI 재설치', primary_goal='RESET'))
        self.assertEqual((), community_actionability_issues(result))
        kb = format_knowledge_base(result)
        self.assertIn('### 요청 및 현재 상태', kb)
        self.assertIn('### 절차 판단', kb)
        self.assertIn('```bash', kb)
        self.assertIn('실제 초기화 작업을 완료했다는 근거는 아직 없습니다', kb)
        self.assertNotIn('확인된 증상 정보가 없습니다', kb)

    def test_latest_requester_can_change_reset_goal_to_preservation(self):
        turns = [{'role': 'REQUESTER', 'content': '공유 LUN을 공디스크로 초기화하고 재설치하려고 합니다.'}]
        question = '계획을 바꿨습니다. iSCSI 기존 데이터를 보존하고 싶습니다.'
        self.assertEqual('PRESERVE', infer_reinstall_goal(question, turns))
        self.assertIsNone(reinstall_reset_result(question, turns))
        prompt = build_knowledge_base_question('재설치', [*turns, {'role': 'REQUESTER', 'content': question}], '999')
        self.assertIn('질문자는 기존 데이터를 보존한 재설치를 원합니다', prompt)
    def test_ccvm_overlay_and_nfs_security_uses_product_dependencies(self):
        question = ('Diplo 4.7.2 CCVM 보안조치입니다. /var/lib/containers/storage/overlay/aedc/diff/etc/shadow '
                    '소유자가 없다고 합니다. 불필요한 NFS를 비활성화하려는데 nfsd가 없습니다.')
        result = ccvm_storage_security_result(question, '기존 답변은 ConsoleAccessManagerImpl을 근거로 설명했습니다.')
        answer = format_public_answer(result)
        for text in ('CCVM은 Mold 관리 서버', '숫자 UID/GID', 'GraphDriver.Data', 'nfs-server.service',
                     '/nfs/secondary', 'active (exited)', '필요한 서비스로 소명', 'ID 매핑'):
            self.assertIn(text, answer)
        self.assertNotIn('ConsoleAccessManagerImpl', answer)
        self.assertNotIn('제품 내부 경로', answer)
        for unsafe in ('systemctl disable', 'podman system prune', 'sudo chown', 'sudo rm '):
            self.assertNotIn(unsafe, answer)
        self.assertEqual((), community_actionability_issues(result))

    def test_ccvm_nfs_only_answer_does_not_request_overlay_ownership(self):
        result = ccvm_storage_security_result('Mold CCVM NFS 불필요한 서비스 보안 예외 문의입니다. nfsd 서비스가 없습니다.')
        answer = format_public_answer(result)
        self.assertIn('exportfs -v', answer)
        self.assertNotIn('FULL_OVERLAY_PATH', answer)
        self.assertIsNone(ccvm_storage_security_result('Mold 콘솔 연결 오류입니다.'))
        self.assertIsNone(ccvm_storage_security_result('Diplo 4.8.0 CCVM NFS 보안조치입니다.'))

    def test_sync_disabled_marker_is_not_a_hash_and_keeps_cubeos_wording(self):
        result = sync_account_hardening_result('sync 계정을 잠그거나 nologin으로 변경해도 되나요? shadow는 sync:*:19820:0:99999:7::: 입니다.')
        answer = format_public_answer(result)
        self.assertIn('CubeOS', answer)
        self.assertNotIn('Rocky Linux', answer)
        self.assertIn('sudo usermod -L -s /sbin/nologin sync', answer)
        self.assertIn('비밀번호 해시가 아니라', answer)
        self.assertIn('별도 자동화', answer)
        self.assertNotIn('passwd -d', answer)
        self.assertEqual((), community_actionability_issues(result))

    def test_sync_followup_answers_security_finding_without_incident_logs(self):
        result = sync_account_hardening_result('버전은 ablecube-v4.7.2-260902.x86.64고, [locked or disabled user] sync:*가 원인이라고 나옵니다.', 'sync 계정을 잠그거나 nologin 처리 가능한지 문의합니다.')
        answer = format_public_answer(result)
        self.assertIn('상태 설명인지 실제 취약 판정 조건인지', answer)
        self.assertIn('getent passwd sync', answer)
        self.assertNotIn('journalctl', answer)
        self.assertNotIn('발생한 시각을 알려', answer)
        self.assertEqual((), community_actionability_issues(result))

    def test_locked_hash_and_disabled_marker_have_different_classifications(self):
        self.assertEqual('EMPTY_PASSWORD', classify_shadow_password_field(''))
        for marker in ('*', '!', '!!', '!*'):
            self.assertEqual('PASSWORD_AUTH_DISABLED', classify_shadow_password_field(marker))
        self.assertEqual('LOCKED_HASH', classify_shadow_password_field('!$1$redacted'))
        self.assertEqual('PASSWORD_HASH', classify_shadow_password_field('$6$redacted'))
        self.assertIsNone(sync_account_hardening_result('sync 계정의 shadow는 sync:!$1$redacted: 입니다.'))
        self.assertIsNone(sync_account_hardening_result('Rocky Linux VM에서 chrony time sync 방법은?'))
        self.assertIsNone(sync_account_hardening_result('AD LDAP sync 계정 암호 변경 방법은?'))
        self.assertIsNone(sync_account_hardening_result('rsync 계정 로그인 방법은?'))
    def test_initial_reinstall_answers_targeted_iscsi_disconnection(self):
        result = storage_preserving_reinstall_result('초기 설치를 재시도하기 전에 iSCSI를 분리하고 기존 데이터를 보존하려고 합니다.')
        answer = format_public_answer(result)
        for expected in ('TARGET_IQN', 'PORTAL_IP', 'node.startup', 'node.conn[0].startup', '--logout',
                         'pcs cluster stop --all', '외부 LUN', '신규 GFS'):
            self.assertIn(expected, answer)
        self.assertNotIn('--logoutall', answer)
        self.assertEqual((), community_actionability_issues(result))

    def test_ccvm_status_followup_keeps_iscsi_goal(self):
        context = '초기 설치를 다시 하기 전 iSCSI 연결을 분리하고 데이터를 보존하고 싶습니다.'
        result = storage_preserving_reinstall_result('Diplo v4.7.2입니다. ccvm의 상태를 확인하는 명령어를 알려주세요.', context)
        answer = format_public_answer(result)
        self.assertIn('--logout', answer)
        self.assertIn('domstate ccvm', answer)
        self.assertNotIn('journalctl', answer)
        self.assertEqual((), community_actionability_issues(result))
        self.assertIsNone(storage_preserving_reinstall_result('Windows NTP 설정 방법을 알려주세요.', context))

    def test_iscsi_boot_session_is_excluded_from_online_logout(self):
        result = storage_preserving_reinstall_result('재설치 전 iSCSI 연결을 해제하려고 합니다. 현재 OS는 iSCSI로 부팅합니다.')
        answer = format_public_answer(result)
        self.assertNotIn('--logout', answer)
        self.assertIn('호스트를 종료', answer)

    def test_ccvm_connection_message_uses_cube_http_path_and_passes_actionability(self):
        question = ('클라우드센터에 정상적으로 연결되지 않습니다. '
                    'ccvmStatus.ccvm = true; "active" : "true"; step8 :: false')
        result = cloud_center_connection_result(question, 'ABLESTACK VM 클라우드센터 연결실패')
        self.assertIsNotNone(result)
        answer = format_public_answer(result)
        for expected in ('ccvm-mngt', '8080', 'getent hosts', 'curl -sS',
                         'mold.service', 'journalctl', 'step8=false',
                         'http://ccvm-mngt:8080/', '--until "now"'):
            self.assertIn(expected, answer)
        self.assertNotIn('내부 검토 자료', answer)
        self.assertNotIn('명령로', answer)
        self.assertNotIn('createConsoleEndpoint', answer)
        self.assertEqual((), community_actionability_issues(result))
        self.assertTrue(community_result_advances(result, [
            {'role': 'ASSISTANT', 'content': 'createConsoleEndpoint와 콘솔 연결을 확인하세요.'},
        ]))
        self.assertIsNone(cloud_center_connection_result('CCVM 배포 후 연결이 되지 않습니다.'))
        self.assertIsNone(cloud_center_connection_result('클라우드센터 연결이 정상입니다.'))

    def test_memory_snapshot_error_requires_storage_format_matrix(self):
        r = snapshot_memory_support_result('KVM does not support the type of snapshot requested')
        text = format_public_answer(r)
        for expected in ('QCOW2', 'RAW', 'RBD', '모든', 'kvm.vmstoragesnapshot.enabled', '기본 스토리지', '정지'):
            self.assertIn(expected,text)
        self.assertEqual((), community_actionability_issues(r))
        self.assertIn('같은 목적의 해결책이 아닙니다',text)
        self.assertNotIn('끄고 다시 생성',text)

    def test_memory_goal_followup_uses_prior_error_but_not_unrelated_question(self):
        context='KVM does not support the type of snapshot requested'
        self.assertIsNotNone(snapshot_memory_support_result('스냅샷 메모리를 포함하려고 합니다. 에이전트는 8.2.0입니다.',context))
        self.assertIsNone(snapshot_memory_support_result('네트워크 변경 문의',context))

    def test_migration_option_explanation_answers_both_fields_without_logs(self):
        result = migration_option_explanation('스토리지 마이그레이션 필요 기준과 스토리지와 함께 마이그레이션 토글 설명')
        answer = format_public_answer(result)
        self.assertIn('각 항목은', answer)
        self.assertIn('토글을 꺼도', answer)
        self.assertIn('존 범위', answer)
        self.assertNotIn('먼저 다음 해결 방법', answer)
        self.assertEqual([], result['report']['unknowns'])

    def test_usage_clarification_reuses_question_but_not_unrelated_followup(self):
        context='스토리지 마이그레이션 필요(예/아니오) 항목'
        self.assertIsNotNone(migration_option_explanation('장애가 아니라 제품 사용 설명 문의입니다', context))
        self.assertIsNone(migration_option_explanation('백업이 실패합니다', context))
        self.assertIsNone(migration_option_explanation('스토리지 마이그레이션 필요가 예인데 오류가 발생합니다', context))

    def test_new_explanation_without_command_counts_as_progress(self):
        result={'state':'ANSWERED','userQuestion':'옵션의 의미와 사용 설명입니다',
                'report':{'summary':'이 항목은 저장소의 접근 범위와 대상 호스트 조건으로 계산하는 값이며, 단순한 클러스터 이름 비교가 아닙니다.',
                          'recommendedActions':[], 'unknowns':[]}}
        # An explanation is useful even without Linux commands or action verbs.
        self.assertTrue(community_result_advances(result,[{'role':'ASSISTANT','content':'버전과 로그를 보내 주세요.'}]))
    def test_chat_prompt_preserves_latest_question_when_history_is_long(self) -> None:
        turns = [
            {"role": "USER" if index % 2 == 0 else "ASSISTANT", "content": f"이전 {index} " + "긴 내용 " * 1500}
            for index in range(12)
        ]
        prompt = build_chat_question(turns, "현재 첨부파일 형식 지원 여부를 확인해 줘.")
        self.assertLessEqual(len(prompt.encode("utf-8")), MAX_INPUT_BYTES)
        self.assertTrue(prompt.endswith("현재 첨부파일 형식 지원 여부를 확인해 줘."))
        self.assertIn("현재 질문:", prompt)

    def test_chat_prompt_compacts_korean_history_by_utf8_bytes(self) -> None:
        turns = [
            {
                "role": "USER" if index % 2 == 0 else "ASSISTANT",
                "content": f"이전 대화 {index}: " + "가상머신 시간 동기화와 네트워크 오류 확인 " * 18,
            }
            for index in range(11)
        ]
        self.assertGreater(sum(len(item["content"].encode("utf-8")) for item in turns), MAX_INPUT_BYTES)

        current = "같은 가상머신에서 Linux 시간 동기화 방법도 알려줘."
        prompt = build_chat_question(turns, current)

        self.assertLessEqual(len(prompt.encode("utf-8")), MAX_INPUT_BYTES)
        self.assertTrue(prompt.endswith(current))
        self.assertIn("이전 대화:", prompt)
        self.assertEqual((prompt,), validate_inputs([prompt]))

    def test_probable_product_identifier_typo_is_non_blocking_context(self) -> None:
        turns = [
            {
                "sourcePostId": "423", "postNumber": 2, "role": "ASSISTANT",
                "content": "정상 HA 공급자는 kvmhaprovider이며 상태는 Available입니다.",
            }
        ]
        incoming = {
            "discussionId": "177", "postId": "424", "postNumber": 3,
            "turnRole": "REQUESTER",
            "question": "BMC 활성화 후 HA 공급자: kvmhapervider까지 확인했지만 HA 상태는 Suspect입니다.",
        }

        self.assertEqual(
            (("kvmhapervider", "kvmhaprovider"),),
            probable_identifier_typos(turns, incoming["question"]),
        )
        prompt = build_conversation_question("호스트 HA 상태 확인", turns, incoming)
        self.assertIn("`kvmhapervider` → `kvmhaprovider`", prompt)
        self.assertIn("오타로 보고 진행", prompt)
        self.assertIn(incoming["question"], prompt)
        self.assertIn("오타 확인만을 위해 답변을 중단하지 마십시오", prompt)

    def test_status_and_literal_log_values_are_never_typo_candidates(self) -> None:
        turns = [{
            "role": "ASSISTANT",
            "content": "정상 상태는 Available이며 관리 서비스는 mold-agent입니다.",
        }]

        self.assertEqual((), probable_identifier_typos(turns, "현재 상태는 Availble이 아니라 Degrded입니다."))
        self.assertEqual((), probable_identifier_typos(turns, "로그에는 `mold-agnet`가 표시됩니다."))

    def setUp(self) -> None:
        self.turns = [
            {
                "sourcePostId": "373",
                "postNumber": 1,
                "role": "REQUESTER",
                "content": "스냅샷 중 /mnt Permission denied가 발생합니다.",
            },
            {
                "sourcePostId": "374",
                "postNumber": 2,
                "role": "ASSISTANT",
                "content": "QEMU Guest Agent 상태와 마운트 정보, SELinux 로그를 확인해 주세요.",
            },
        ]

    def test_prompt_separates_latest_requester_delta_and_previous_assistant(self) -> None:
        incoming = {
            "discussionId": "166",
            "postId": "375",
            "postNumber": 3,
            "turnRole": "REQUESTER",
            "question": "새 디스크를 연결한 뒤부터입니다. SELinux가 원인일 수 있나요?",
        }
        prompt = build_conversation_question("스냅샷 생성 실패", self.turns, incoming)
        self.assertIn("[참여자의 최신 추가 정보 또는 질문]", prompt)
        self.assertIn("SELinux가 원인일 수 있나요?", prompt)
        self.assertIn("[직전 TechFlow 답변]", prompt)
        self.assertIn("QEMU Guest Agent 상태와 마운트 정보", prompt)
        self.assertIn("정확한 CLI 명령", prompt)
        self.assertIn("직전 TechFlow 답변의 원인 설명이나 점검 목록을 다시 말하지 마십시오", prompt)

    def test_prompt_requires_source_grounded_baseline_before_requesting_more_material(self) -> None:
        turns = [
            {
                "sourcePostId": "415", "postNumber": 1, "role": "REQUESTER",
                "content": "네트워크 생성 중 요청 실패가 나옵니다.",
                "artifactIds": ["screen-1"],
            },
            {
                "sourcePostId": "416", "postNumber": 2, "role": "ASSISTANT",
                "content": "제품 버전과 로그를 알려주세요.",
            },
        ]
        incoming = {
            "discussionId": "176", "postId": "417", "postNumber": 3, "turnRole": "REQUESTER",
            "question": "최신 Diplo입니다. 어떤 상태에서 발생하는지 알려주세요.",
        }

        prompt = build_conversation_question("네트워크 요청 실패", turns, incoming)

        self.assertIn("제품 기능, API 명령, UI 컴포넌트와 Source 근거", prompt)
        self.assertIn("기초 진단을 먼저 설명", prompt)
        self.assertIn("추가 자료 요청으로 답변을 시작하지 마십시오", prompt)
        self.assertIn("이미 제공된 제품 버전, 첨부 화면, 시각 또는 로그를 다시 요청하지 마십시오", prompt)
        self.assertIn("배경에서 실패한 API 호출", prompt)

    def test_follow_up_reuses_prior_conversation_artifacts_for_image_grounding(self) -> None:
        turns = [
            {"sourcePostId": "415", "postNumber": 1, "role": "REQUESTER", "artifactIds": ["image-1", "image-2"]},
            {"sourcePostId": "416", "postNumber": 2, "role": "ASSISTANT", "artifactIds": []},
        ]
        incoming = {
            "discussionId": "176", "postId": "417", "postNumber": 3, "turnRole": "REQUESTER",
            "artifactIds": [],
        }

        self.assertEqual(["image-1", "image-2"], conversation_artifact_ids(turns, incoming))

    def test_provider_policy_requires_artifact_to_source_analysis_before_followup_request(self) -> None:
        self.assertIn("This evidence-backed baseline answer MUST appear before any request", COMPREHENSIVE_SYSTEM_POLICY)
        self.assertIn("visible status code, API command, component or stack-frame name", COMPREHENSIVE_SYSTEM_POLICY)
        self.assertIn("failing background request from the user's target operation", COMPREHENSIVE_SYSTEM_POLICY)
        self.assertIn("only for an exact item that was not already supplied", COMPREHENSIVE_SYSTEM_POLICY)

    def test_chat_guest_os_question_requires_official_procedure_before_product_logs(self) -> None:
        prompt = build_chat_question(
            [],
            "Windows Server 2022 가상머신의 NTP 설정과 PowerShell 강제 동기화 방법을 알려줘.",
        )

        self.assertIn("승인된 공식 문서나 도메인 제한 공식 검색 결과", prompt)
        self.assertIn("실행 가능한 명령과 확인 기준을 먼저", prompt)
        self.assertIn("ABLESTACK 버전이나 관리 서버·호스트 로그를 먼저 요구하지 마세요", prompt)
        self.assertTrue(prompt.endswith("PowerShell 강제 동기화 방법을 알려줘."))

    def test_successful_tag_correction_gets_deterministic_resolution_progress_answer(self) -> None:
        update = (
            "물리네트워크의 태그와 네트워크 오퍼링 태그를 맞춘 후 해당 문제가 더 이상 발생하지 않습니다."
        )

        self.assertTrue(is_resolution_progress_update(update))
        result = resolution_progress_result(update) or {}
        self.assertEqual("ANSWERED", result["state"])
        self.assertFalse(result["generationProviderCalled"])
        self.assertIn("태그를 일치시킨 뒤", result["report"]["summary"])
        self.assertIn("태그 불일치", result["report"]["diagnoses"][0]["title"])
        self.assertTrue(any("해결 답변으로 선택" in item for item in result["report"]["recommendedActions"]))

    def test_negative_working_statement_is_not_treated_as_resolution(self) -> None:
        update = "해당 내장 툴을 사용하여 V2V를 시도하였지만 정상적으로 동작하지 않습니다."

        self.assertFalse(is_resolution_progress_update(update))
        self.assertIsNone(resolution_progress_result(update))

    def test_community_223_v2k_questions_are_not_a_success_report(self) -> None:
        question = (
            "ablestack_v2k tool 사용시 몇가지 궁금사항이 있어 문의드립니다.\n"
            "1. 툴 실행 시 env 파일이 여러 번 뜨는데 정상 동작인지\n"
            "2. VMware에서 꺼진 VM 이관 시 옵션 --split phase1 은 정상동작을 하지않던데, "
            "꺼진 상태에서는 --split full 옵션만 사용해야하는지\n"
            "3. 이관 도중 VMware 호스트 연결이 잠시 꺼지면 이관하던 host에서는 어떻게동작하는지"
        )
        self.assertFalse(is_resolution_progress_update(question))
        self.assertFalse(is_confirmed_resolution_report(question))
        self.assertIsNone(resolution_progress_result(question))

    def test_only_affirmative_user_report_can_short_circuit_analysis(self) -> None:
        for text in (
            "env 파일이 여러 번 뜨는데 정상 동작인지",
            "VMware에서 phase1은 정상동작을 하지않던데",
            "정상 동작하는 조건을 알려주세요.",
            "정상 동작을 기대합니다.",
            "> 조치 후 정상 동작합니다.\n다른 환경에서 실패했습니다.",
            "[quote]문제가 해결되었습니다.[/quote]\n제 환경에서는 다릅니다.",
            "설정을 변경하면 정상 동작한다고 합니다.",
            "설치가 정상적으로 완료됐습니다라는 메시지가 표시되는지",
            "v2k v0.9.5에서 .env가 vi로 열리고 편집기를 닫기 전에는 이관이 멈춥니다. 확인 가능할까요",
        ):
            with self.subTest(text=text):
                self.assertFalse(is_resolution_progress_update(text))
                self.assertFalse(is_confirmed_resolution_report(text))
                self.assertIsNone(resolution_progress_result(text))

        for text in (
            "조치 후 정상 동작합니다.",
            "재시도해서 마이그레이션에 성공했습니다.",
            "같은 설정으로 돌렸더니 더 이상 발생하지 않습니다.",
        ):
            with self.subTest(text=text):
                self.assertTrue(is_resolution_progress_update(text))
                self.assertTrue(is_confirmed_resolution_report(text))
                result = resolution_progress_result(text)
                self.assertIsNotNone(result)
                self.assertNotIn("네트워크", " ".join(result["report"]["recommendedActions"]))

    def test_confirmed_outcome_does_not_replace_a_new_question(self) -> None:
        text = "CCVM이 정상 동작합니다. 다음 설정은 어떻게 변경하나요?"
        self.assertTrue(is_confirmed_resolution_report(text))
        self.assertIsNone(resolution_progress_result(text))

    def test_vmware_ovf_export_is_not_a_completed_import(self) -> None:
        for text in (
            "VMware에서는 OVF내보내기까지 성공했습니다.",
            "가져오는데 실패가 일어납니다. VMware에서는 OVF 내보내기까지 성공했습니다.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(resolution_progress_result(text))
                self.assertFalse(is_confirmed_resolution_report(text))
        self.assertTrue(is_confirmed_resolution_report(
            "OVF 내보내기는 성공했습니다. KVM 가져오기도 정상 동작합니다."
        ))

    def test_continuing_failure_is_not_treated_as_resolution(self) -> None:
        for update in (
            "조치했지만 아직 정상 동작하지 못하고 있습니다.",
            "여전히 오류가 발생하여 문제가 해결되지 않았습니다.",
            "복구되지 않아 계속 실패합니다.",
        ):
            with self.subTest(update=update):
                self.assertFalse(is_resolution_progress_update(update))

    def test_how_to_prompt_requires_supported_path_before_incident_details(self) -> None:
        incoming = {
            "discussionId": "183", "postId": "462", "postNumber": 3,
            "turnRole": "REQUESTER",
            "question": "내장 툴로 V2V를 시도했지만 정상적으로 동작하지 않습니다.",
        }
        prompt = build_conversation_question(
            "ABLESTACK Standalone에서 ABLESTACK HCI로 V2V",
            [{
                "sourcePostId": "460", "postNumber": 1, "role": "REQUESTER",
                "content": "Standalone에서 HCI로 V2V하는 방법이 궁금합니다.", "artifactIds": [],
            }],
            incoming,
        )

        self.assertIn("지원하는 기능 경로와 사전 조건", prompt)
        self.assertIn("해결된 것으로 해석하지 마십시오", prompt)

    def test_standalone_kvm_import_has_reviewed_baseline_without_provider(self) -> None:
        result = standalone_kvm_import_result(
            "ABLESTACK Standalone KVM에서 ABLESTACK HCI로 V2V를 시도했지만 정상적으로 동작하지 않습니다."
        ) or {}
        report = result["report"]
        combined = "\n".join([
            report["summary"], *report["recommendedActions"], *report["unknowns"],
        ])

        self.assertEqual("ANSWERED", result["state"])
        self.assertFalse(result["generationProviderCalled"])
        for expected in (
            "원격 ABLESTACK 호스트에서 인스턴스 가져오기",
            "sudo virsh list --all", "16509", "22", "qemu-img --version",
            "management-server.log", "agent.log", "작업 시각 전후", "마스킹",
        ):
            self.assertIn(expected, combined)
        self.assertNotIn("문제가 더 이상 발생하지", combined)
        self.assertEqual((), community_actionability_issues(result))
        answer = format_public_answer(result) or ""
        self.assertIn("```bash\nnc -vz <STANDALONE_HOST> 16509", answer)
        self.assertIn("qemu-img --version\ndf -h <TEMP_PATH>\n```", answer)

    def test_libvirt_16509_followup_gets_focused_security_bounded_answer(self) -> None:
        result = standalone_libvirt_tcp_result(
            "아니요. Standalone에서 16509 포트를 개방하는 방법을 알려주세요."
        ) or {}
        report = result["report"]
        combined = "\n".join([
            report["summary"], *report["recommendedActions"], *report["unknowns"],
        ])

        self.assertEqual("ANSWERED", result["state"])
        self.assertFalse(result["generationProviderCalled"])
        for expected in (
            "암호화되지 않은", "libvirtd-tcp.socket", "virtproxyd-tcp.socket",
            'auth_tcp = "none"', "<HCI_MGMT_IP>/32", "--timeout=4h",
            "qemu+tcp://<STANDALONE_MGMT_IP>/system", "disable --now",
        ):
            self.assertIn(expected, combined)
        self.assertNotIn("인스턴스 가져오기-내보내기", combined)
        self.assertEqual((), community_actionability_issues(result))
        answer = format_public_answer(result) or ""
        self.assertIn("```ini\nlisten_tls = 0", answer)
        self.assertIn("/etc/libvirt/libvirtd.conf", answer)
        self.assertIn("/etc/libvirt/virtproxyd.conf", answer)
        self.assertNotIn("제품 내부 경로", answer)
        self.assertIn("sudo firewall-cmd --zone=<MGMT_ZONE>", answer)

    def test_unrelated_port_question_does_not_use_libvirt_followup(self) -> None:
        self.assertIsNone(standalone_libvirt_tcp_result("웹 서버 16509 포트가 열려 있는지 확인해 주세요."))

    def test_new_concrete_cli_step_advances_follow_up(self) -> None:
        result = {
            "report": {
                "recommendedActions": [
                    "게스트에서 `sudo ausearch -m AVC,USER_AVC -ts recent`를 실행해 SELinux 거부 기록을 확인합니다."
                ],
                "unknowns": [],
            }
        }
        self.assertTrue(community_result_advances(result, self.turns))

    def test_code_formatted_identifiers_are_not_concrete_cli_progress(self) -> None:
        turns = [{'role': 'ASSISTANT', 'content':
                  '정상 신규 VM과 실패 기존 VM의 createConsoleEndpoint 응답과 WebSocket 코드를 비교해 주세요.'}]
        for identifier in ('`createConsoleEndpoint`', '`WebSocket`', '`log.txt`', '`AgentBasedConsoleProxyManager.getVncPort`'):
            with self.subTest(identifier=identifier):
                result = {'state': 'ANSWERED', 'report': {'recommendedActions': [
                    f'이번에는 {identifier} 응답이나 내용을 각각 알려 주세요.'], 'unknowns': []}}
                self.assertFalse(community_result_advances(result, turns))

    def test_rephrasing_same_cli_command_does_not_advance(self) -> None:
        turns = [{'role': 'ASSISTANT', 'content':
                  '해당 호스트에서 `sudo virsh domdisplay <VM_DOMAIN> --type vnc`로 확인해 주세요.'}]
        result = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            '다시 비교하려면 다음을 실행합니다.\n```bash\nsudo virsh domdisplay <VM_DOMAIN> --type vnc\n```'], 'unknowns': []}}
        self.assertFalse(community_result_advances(result, turns))

    def test_new_read_only_vm_comparison_command_advances(self) -> None:
        turns = [{'role': 'ASSISTANT', 'content': 'createConsoleEndpoint 응답과 WebSocket 코드를 비교해 주세요.'}]
        result = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            '같은 CubeOS 호스트에서 확인합니다.\n```bash\nsudo virsh domdisplay <VM_DOMAIN> --type vnc\n```'], 'unknowns': []}}
        self.assertTrue(community_result_advances(result, turns))

    def test_latest_outcome_and_unavailable_ui_guidance_survive_compaction_and_retry(self) -> None:
        turns = [{'sourcePostId': '1', 'postNumber': 1, 'role': 'REQUESTER',
                  'content': '모든 VM 콘솔이 연결중입니다. libvirtd 재시작도 동일합니다.'},
                 {'sourcePostId': '2', 'postNumber': 2, 'role': 'ASSISTANT',
                  'content': '공통 장애를 의심합니다. createConsoleEndpoint 응답을 확인하십시오. ' * 100},
                 {'sourcePostId': '3', 'postNumber': 3, 'role': 'REQUESTER',
                  'content': 'createConsoleEndpoint 응답을 찾을 수 없습니다. 신규 VM은 정상이고 기존 VM만 실패합니다.'}]
        incoming = {'postId': '4', 'postNumber': 4, 'turnRole': 'REQUESTER',
                    'question': '정상 신규 VM과 실패 기존 VM은 같은 호스트입니다.'}
        for prompt in (build_conversation_question('콘솔 보기 불가', turns, incoming),
                       build_conversation_question('콘솔 보기 불가', turns, incoming, limit=3600),
                       build_progression_retry_question('콘솔 보기 불가', turns, incoming)):
            self.assertIn('같은 호스트입니다', prompt)
            self.assertIn('최신 결과로 이전 가설을 갱신', prompt)
            self.assertIn('찾지 못한 UI 자료', prompt)
            self.assertIn('읽기 전용 대안', prompt)

    def test_staff_followup_becomes_latest_human_question(self) -> None:
        incoming = {
            "discussionId": "167",
            "postId": "380",
            "postNumber": 3,
            "turnRole": "STAFF",
            "question": "새 디스크를 마운트한 뒤 오류가 발생합니다. SELinux 문제일 가능성이 높은가요?",
        }
        prompt = build_conversation_question("가상머신 스냅샷 오류", self.turns, incoming)
        self.assertIn("[참여자의 최신 추가 정보 또는 질문]", prompt)
        self.assertIn("새 디스크를 마운트한 뒤 오류가 발생합니다", prompt)
        self.assertIn("독립된 ```bash 코드 블록", prompt)

    def test_requester_followup_keeps_prior_staff_guidance_in_context(self) -> None:
        prior_turns = [
            *self.turns,
            {
                "sourcePostId": "379", "postNumber": 3, "role": "STAFF",
                "content": "관리자가 네트워크 오퍼링 태그를 먼저 확인하라고 안내했습니다.",
                "artifactIds": [],
            },
        ]
        incoming = {
            "discussionId": "167", "postId": "380", "postNumber": 4,
            "turnRole": "REQUESTER", "question": "태그를 맞췄지만 요청 실패가 계속됩니다.",
        }

        prompt = build_conversation_question("네트워크 생성 오류", prior_turns, incoming)

        self.assertIn("관리자가 네트워크 오퍼링 태그를 먼저 확인", prompt)
        self.assertIn("태그를 맞췄지만 요청 실패가 계속", prompt)

    def test_repeated_generic_checklist_does_not_advance_follow_up(self) -> None:
        repeated = "QEMU Guest Agent 상태와 마운트 정보, SELinux 로그를 확인해 주세요."
        result = {"report": {"recommendedActions": [repeated], "unknowns": [repeated]}}
        self.assertFalse(community_result_advances(result, self.turns))

    def test_rephrased_generic_checklist_does_not_advance_follow_up(self) -> None:
        result = {
            "report": {
                "recommendedActions": ["게스트 에이전트 서비스 상태와 /mnt 마운트 상태를 확인해 주세요."],
                "unknowns": ["SELinux 관련 로그와 운영체제 버전을 알려주세요."],
            }
        }
        self.assertFalse(community_result_advances(result, self.turns))

    def test_follow_up_abstention_is_never_published_as_another_information_request(self) -> None:
        result = {
            "state": "ABSTAINED",
            "report": {
                "recommendedActions": [],
                "unknowns": ["제품 버전과 발생 시각, 관련 로그를 알려주세요."],
            },
        }

        self.assertFalse(community_result_advances(result, self.turns))

    def test_progression_retry_reserves_instruction_space_at_question_limit(self) -> None:
        long_turns = [
            *self.turns,
            {
                "sourcePostId": "381",
                "postNumber": 4,
                "role": "ASSISTANT",
                "content": "직전의 긴 기술지원 답변입니다. " * 300,
            },
        ]
        incoming = {
            "discussionId": "167",
            "postId": "382",
            "postNumber": 5,
            "turnRole": "REQUESTER",
            "question": (
                "restorecon 명령으로 해결했습니다. /mnt에 디스크를 마운트한 것이 문제인가요? "
                "볼륨을 추가한 뒤 수동 복구를 반복하지 않으려면 어떻게 해야 하나요?"
            ),
        }

        prompt = build_progression_retry_question("가상머신 복제 및 스냅샷 생성 시 오류", long_turns, incoming)

        self.assertLessEqual(len(prompt), 4000)
        self.assertIn("restorecon 명령으로 해결했습니다", prompt)
        self.assertTrue(prompt.endswith(PROGRESSION_RETRY_INSTRUCTION))

    def test_actionability_gate_rejects_commands_without_access_and_exact_logs(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "recommendedActions": [
                    "systemctl status libvirtd와 virsh list --all을 실행하십시오. 정상인지 확인하십시오."
                ],
                "unknowns": ["Mold 관리 서버의 HA 로그를 보내 주세요. BMC 암호는 제거하십시오."],
            },
        }

        issues = community_actionability_issues(result)

        for expected in (
            "missing-access-example", "missing-execution-target", "missing-service-unit",
            "missing-success-criteria", "missing-log-source", "missing-time-window",
        ):
            self.assertIn(expected, issues)

    def test_windows_event_log_does_not_require_linux_services(self) -> None:
        result = {"state": "ANSWERED", "report": {"recommendedActions": [
            "Windows 가상머신에 원격 데스크톱으로 접속해 관리자 PowerShell에서 "
            "Get-WinEvent -FilterHashtable @{LogName='System'; Id=41,1074,6008}로 발생 시각 전후 로그를 확인하세요."
        ]}}
        self.assertEqual((), community_actionability_issues(result))

    def test_kernel_journal_does_not_require_service_unit(self) -> None:
        result = {"state": "ANSWERED", "report": {"recommendedActions": [
            "KVM 호스트에 ssh root@<HOST>로 접속해 관리자 권한으로 확인합니다.",
            "sudo journalctl -k --since '<전>' --until '<후>' 로그를 확인합니다. "
            "정상 기준은 OOM이 없는 것입니다. 비밀번호와 토큰은 마스킹합니다."
        ]}}
        self.assertEqual((), community_actionability_issues(result))

    def test_actionability_gate_accepts_targeted_copyable_diagnostics(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "recommendedActions": [
                    "KVM 호스트에 `ssh -p <SSH_PORT> <HOST_ADMIN>@<HOST_MANAGEMENT_IP>`로 접속하고 "
                    "관리자 권한에서 `sudo systemctl status mold-agent.service --no-pager -l`과 "
                    "`sudo virsh -c qemu:///system list --all`을 실행하십시오. 오류 없이 VM 목록을 반환하면 정상 기준을 충족합니다."
                ],
                "unknowns": [
                    "관리 서버에 `ssh -p <SSH_PORT> <MANAGEMENT_ADMIN>@<MOLD_MANAGEMENT_IP>`로 접속한 뒤 "
                    "`sudo journalctl -u mold.service --since '<상태 변경 10분 전>' --until '<상태 변경 10분 후>' --no-pager`와 "
                    "`/var/log/cloudstack/management/management-server.log` 결과를 확인하십시오. "
                    "BMC 암호, API Key, Token, Cookie와 내부 IP는 마스킹하십시오."
                ],
            },
        }

        self.assertEqual((), community_actionability_issues(result))

    def test_case204_relative_journal_window_ends_at_now_without_until(self):
        for since in ("'-15 min'", '"-15min"', "'15 minutes ago'", '-10m', '"-2 hours"', "'30 seconds ago'"):
            with self.subTest(since=since):
                result = {'state': 'ANSWERED', 'report': {'recommendedActions': [
                    '대표 VM의 현재 KVM 호스트에 ssh <HOST_ADMIN>@<HOST_IP>로 접속해 관리자 권한을 사용합니다.',
                    f"해당 호스트에서 sudo journalctl -u libvirtd.service --since {since} --no-pager를 확인합니다. "
                    '정상 기준은 대표 VM 콘솔이 표시되는 것이며 로그만으로 정상이라고 단정하지 않습니다. '
                    '토큰과 비밀번호는 마스킹합니다.',
                ]}}
                self.assertEqual((), community_actionability_issues(result))

    def test_relative_window_does_not_accept_absolute_future_unknown_or_unbounded_logs(self):
        for option in ('', "--since '2026-11-12 09:45'", "--since '+15 min'", "--since '0 min'",
                       "--since '<발생 시각>'", "--since 'all'", '--since -15 min', "--since '15'", "--since 'recently'"):
            with self.subTest(option=option):
                result = {'state': 'ANSWERED', 'report': {'recommendedActions': [
                    'KVM 호스트에 ssh admin@<HOST>로 접속하고 관리자 권한을 사용합니다.',
                    f'해당 호스트에서 sudo journalctl -u libvirtd.service {option} --no-pager 로그를 확인합니다. '
                    '정상 기준은 콘솔 표시 성공입니다. 비밀번호와 토큰은 마스킹합니다.',
                ]}}
                self.assertIn('missing-time-window', community_actionability_issues(result))

    def test_relative_journal_window_does_not_waive_other_operational_requirements(self):
        result = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            "journalctl -u libvirtd --since '-15 min' --no-pager 로그를 보내 주세요."]}}
        issues = community_actionability_issues(result)
        self.assertNotIn('missing-time-window', issues)
        for expected in ('missing-service-unit', 'missing-access-example', 'missing-execution-target',
                         'missing-required-role', 'missing-success-criteria', 'missing-redaction-guidance'):
            self.assertIn(expected, issues)

    def test_following_journal_is_not_a_bounded_snapshot(self):
        result = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            "KVM 호스트에 ssh admin@<HOST>로 접속해 관리자 권한으로 "
            "sudo journalctl -u libvirtd.service --since '-15 min' --follow를 실행합니다. "
            '정상 기준은 오류 없음입니다. 토큰은 마스킹합니다.']}}
        self.assertIn('missing-time-window', community_actionability_issues(result))

    def test_actionability_gate_keeps_target_context_for_following_exact_units(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "recommendedActions": [
                    "Mold 관리 서버에는 `ssh -p <SSH_PORT> <MANAGEMENT_ADMIN>@<MOLD_MANAGEMENT_IP>`로 접속하고 관리자 권한을 사용합니다.",
                    "같은 시간 범위에 `sudo journalctl -u mold.service --since '<전>' --until '<후>' --no-pager`와 "
                    "`/var/log/cloudstack/management/management-server.log`를 확인합니다. 오류 없이 상태를 반환하면 정상 기준입니다.",
                    "각 대상 호스트에는 `ssh -p <SSH_PORT> <HOST_ADMIN>@<HOST_MANAGEMENT_IP>`로 접속합니다.",
                    "대상 호스트의 `sudo journalctl -u mold-agent.service --since '<전>' --until '<후>' --no-pager`와 "
                    "`sudo virsh -c qemu:///system list --all`을 확인합니다. 오류 없이 VM 목록이 나오면 정상 기준입니다.",
                ],
                "unknowns": [
                    "BMC 암호, API Key, Token, Cookie와 내부 IP를 일관된 별칭으로 마스킹하십시오."
                ],
            },
        }

        self.assertEqual((), community_actionability_issues(result))

    def test_actionability_retry_lists_missing_contract_items(self) -> None:
        prompt = build_progression_retry_question(
            "호스트 HA 상태 확인",
            self.turns,
            {
                "discussionId": "177", "postId": "424", "postNumber": 3,
                "turnRole": "REQUESTER", "question": "HA 상태가 Degraded입니다.",
            },
            actionability_issues=("missing-access-example", "missing-log-source"),
        )

        self.assertIn(ACTIONABILITY_RETRY_INSTRUCTION, prompt)
        self.assertTrue(prompt.endswith("missing-access-example, missing-log-source"))

    def test_win11_tpm_guidance_uses_explicit_43_context_without_guessing_failure(self):
        initial = 'Ablestack Diplo 4.3버전에서 Windows 11을 설치 중인데 지원하지 않는 걸까요?'
        turns = [{'role': 'REQUESTER', 'content': initial},
                 {'role': 'ASSISTANT', 'content': 'TPM이 필요한지 확인할 수 없습니다.'}]
        for result in (windows11_diplo43_tpm_result(initial), windows11_diplo43_tpm_result('TPM도 활성화해야하나요?', turns)):
            answer = format_public_answer(result)
            for expected in ('가상 TPM 2.0이 필요', 'TPM Version 2.0', '고급 설정 표시', 'SECURE', '64GB', '100GB', '알 수 없습니다'):
                self.assertIn(expected, answer)
            self.assertTrue(community_result_advances(result, turns))
            self.assertEqual((), community_actionability_issues(result))
        self.assertIsNone(windows11_diplo43_tpm_result('TPM 설정 방법? Diplo 4.7.4입니다.', turns))
        self.assertIsNone(windows11_diplo43_tpm_result('VirtIO 드라이버를 어디서 구하나요?', turns))
        self.assertIsNone(windows11_diplo43_tpm_result('TPM은 활성화해야 하나요?', turns[1:]))

    def test_selected_tpm_advice_is_not_confirmation_even_when_assistant_guesses(self):
        turns = [{'role': 'REQUESTER', 'sourcePostId': '553', 'postNumber': 1, 'content': 'Windows 11 설치가 막혔습니다.'},
                 {'role': 'STAFF', 'sourcePostId': '557', 'postNumber': 5, 'content': 'TPM도 활성화해서 설치하세요.'},
                 {'role': 'ASSISTANT', 'sourcePostId': '558', 'postNumber': 6, 'content': '문제가 해결되었습니다.'}]
        self.assertTrue(selected_resolution_is_unverified_recommendation(turns, '557'))
        self.assertIn('선택은 조치 시행이나 성공을 증명하지 않습니다',
                      build_knowledge_base_question('Windows 11 설치', turns, '557'))
        self.assertTrue(selected_resolution_is_unverified_recommendation(
            [*turns, {'role': 'REQUESTER', 'content': 'TPM을 켜면 설치가 완료됐다고 볼 수 있나요?'}], '557'))
        self.assertFalse(selected_resolution_is_unverified_recommendation(
            [*turns, {'role': 'REQUESTER', 'content': 'TPM을 켜고 설치가 완료됐습니다.'}], '557'))

    def test_knowledge_base_prompt_preserves_selected_solution_within_model_limit(self) -> None:
        turns = [
            {
                "sourcePostId": str(378 + index),
                "postNumber": index + 1,
                "role": "ASSISTANT" if index % 2 else "REQUESTER",
                "content": (f"{index + 1}번째 긴 대화 내용입니다. " * 120),
            }
            for index in range(6)
        ]

        prompt = build_knowledge_base_question("가상머신 복제 및 스냅샷 생성 시 오류", turns, "383")

        self.assertLessEqual(len(prompt), 16000)
        self.assertGreater(len(prompt), 4000)
        self.assertIn("[포럼에서 선택한 해결 답변]", prompt)
        self.assertIn("#6 TechFlow-Assistant", prompt)
        self.assertIn("첨부 처리 실패가 명시적으로 기록되지 않았다면", prompt)
        self.assertTrue(prompt.endswith("제목은 만들지 마십시오."))
        ComprehensiveSynthesisRequest(
            queryId=uuid4(), question=prompt, actorId="community-kb:12",
            productVersion="diplo", artifactIds=[], locale="ko-KR", classification="D0",
        )

        with self.assertRaises(ValueError):
            ComprehensiveQueryRequest(
                queryId=uuid4(), question=prompt, actorId="community:12",
                productVersion="diplo", artifactIds=[], locale="ko-KR", classification="D0",
            )

    def test_long_community_post_is_stored_but_compacted_for_the_query_contract(self) -> None:
        long_question = "처음 오류 메시지입니다. " + ("상세 로그 한 줄입니다. " * 500) + "마지막 질문과 오류 코드 E-COMPLETE"
        artifact_id = uuid4()
        incoming = CommunityCaseCreateRequest(
            discussionId="167", discussionUrl="https://community.ablecloud.io/d/167",
            title="가상머신 복제 및 스냅샷 생성 시 오류", question=long_question,
            authorId="12", postId="384", postNumber=11, postAuthorId="12",
            turnRole="REQUESTER", responseRequested=True, artifactIds=[artifact_id],
        )
        prior_turns = [
            {
                "sourcePostId": str(300 + index), "postNumber": index + 1,
                "role": "ASSISTANT" if index % 2 else "REQUESTER",
                "content": f"이전 {index + 1}번 기술지원 내용 " * 100,
            }
            for index in range(10)
        ]

        prompt = build_conversation_question(incoming.title, prior_turns, incoming.model_dump(by_alias=True))

        self.assertEqual(long_question, incoming.question)
        self.assertEqual([artifact_id], incoming.artifact_ids)
        self.assertLessEqual(len(prompt), 4000)
        self.assertIn("처음 오류 메시지입니다", prompt)
        self.assertIn("마지막 질문과 오류 코드 E-COMPLETE", prompt)
        self.assertIn("[긴 내용 자동 압축]", prompt)
        self.assertIn("(첨부자료 포함)", prompt)
        self.assertTrue(prompt.endswith("직전 답변을 반복하지 마십시오."))
        ComprehensiveQueryRequest(
            queryId=uuid4(), question=prompt, actorId="community:12",
            productVersion="diplo", artifactIds=[], locale="ko-KR", classification="D0",
        )


if __name__ == "__main__":
    unittest.main()
