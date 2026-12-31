from __future__ import annotations

import json
from pathlib import Path
import unittest

from app.versioned_assist import (
    CURATED_PLATFORM_PROFILE,
    CURRENT_SOURCE_PROFILES,
    INTERNAL_REFERENCE_ONLY_PROFILE,
    PREVIEW_SOURCE_PROFILE,
    VERSIONED_SOURCE_PROFILES,
    coverage_payload,
    evidence_priority,
    expand_retrieval_question,
    feature_source_terms,
    format_public_answer,
    format_knowledge_base,
    projection_is_safe,
    relevant_results,
    implementation_identifiers,
    sanitize_public_text,
    simplify_public_text,
    normalize_public_brand_names,
    select_context_results,
    versioned_plan,
    _query_terms,
)
from app.platform_references import curated_platform_results


class VersionedAssistPolicyTest(unittest.TestCase):
    def test_mold_template_upload_prioritizes_limit_and_url_registration_sources(self):
        question = ("Diplo v4.7.10에서 QCOW2 템플릿 업로드가 실패합니다. "
                    "파일 51GB, 상한 50GB. 제한 설정과 CLI 또는 URL 등록 방법이 있나요?")
        self.assertIn("max.template.iso.size", expand_retrieval_question(question))
        self.assertIn("RegisterTemplateCmd", feature_source_terms(question))
        generic = {"path": "ui/src/views/image/Templates.vue",
                   "content": "Diplo QCOW2 template upload status"}
        upload = {"path": "server/HypervisorTemplateAdapter.java",
                  "content": "payload.setMaxUploadSize: max.template.iso.size"}
        check = {"path": "server/NfsSecondaryStorageResource.java",
                 "content": "createUploadEntity: Maximum file upload size exceeded"}
        url = {"path": "server/DownloadMonitorImpl.java",
               "content": "getMaxTemplateSizeInBytes reads max.template.iso.size"}
        rows = [generic, url, upload, check]
        ranked = relevant_results(question, rows)
        self.assertEqual({row["path"] for row in ranked[:3]}, {x["path"] for x in (upload, check, url)})
        sources = curated_platform_results(question)
        product = [x for x in sources if x["sourceKind"] == "VERIFIED_PRODUCT_SOURCE"]
        self.assertEqual(2, len(product))
        self.assertTrue(all("ac966092f623b1f842bb1229c64c6009d57ae9a2" in x["path"] for x in product))
        text = "\n".join(x["content"] for x in product)
        for marker in ("새 로컬 업로드", "registerTemplate", "크기 제한을 우회하지 않는다", "Ready"):
            self.assertIn(marker, text)
        selected = select_context_results(question, {"CURATED_PLATFORM_REFERENCE": sources})
        self.assertEqual(2, len(selected))

    def test_volume_upload_and_snapshot_delete_do_not_get_template_limit_guidance(self):
        for question in ("QCOW2 볼륨 업로드가 실패합니다. 50GB 제한이 있나요?",
                         "qcow2 VM snapshot delete 실패 후 스냅샷 삭제를 확인하려면?"):
            with self.subTest(question=question):
                self.assertNotIn("max.template.iso.size", feature_source_terms(question))
                self.assertFalse(any("템플릿 업로드의 max.template.iso.size" in x["symbol"]
                                     or "일반 URL 다운로드에도 적용" in x["symbol"]
                                     for x in curated_platform_results(question)))

    def test_latest_ccvm_directory_failure_outranks_resolved_preflight_history(self):
        question=('[Community 기술지원 제목]\nCCVM 배포 오류\n\n'
            '[참여자의 최신 추가 정보 또는 질문]\n해결되니 pcs 클러스터 호스트에 /vmconfig/ccvm 폴더생성 명령 실패가 나옵니다.\n\n'
            '[직전 TechFlow 답변]\nCommand execution test failed. Check the ablecube hosts and scvms status.')
        rows=[{'path':'python/cluster/cluster_config.py','content':'CCVM insertScvmHost echo ok'},
              {'path':'python/vm/create_ccvm_cloudinit.py','content':'CCVM mkdir -p tools/vmconfig/ccvm'}]
        self.assertEqual(rows[1]['path'],relevant_results(question,rows)[0]['path'])
        content='\n'.join(r['content'] for r in curated_platform_results(question) if '디렉터리' in r['symbol'])
        for term in ('root@','사전 검사가 성공해도','전체 해결 확인이 아니다','df -i','findmnt -T'):
            self.assertIn(term,content)

    def test_ccvm_preflight_prioritizes_helper_and_has_safe_exact_diagnostic(self):
        question='CCVM 배포 Command execution test failed. Check the ablecube hosts and scvms status.'
        terms=feature_source_terms(question)
        self.assertIn('insertScvmHost',terms)
        self.assertIn('cluster_config.py',terms)
        helper={'path':'python/cluster/cluster_config.py','symbol':'insertScvmHost',
                'content':'ssh ablecube echo ok; ssh scvmMngt echo ok; Command execution test failed'}
        ui={'path':'src/features/cloud-vm-wizard.js','content':'CCVM 배포 HOSTS SSH local_ccvm_manage.py copy'}
        self.assertEqual(helper['path'],relevant_results(question,[ui,helper])[0]['path'])
        content='\n'.join(r['content'] for r in curated_platform_results(question) if '사전' in r['symbol'])
        for term in ('echo ok','BatchMode=yes','StrictHostKeyChecking=yes','배포 실행 호스트',
                     '종료 코드 0','출력이 ok','일반 업무 VM','호스트 신원','개인키','insertScvmHost'):
            self.assertIn(term,content)
        self.assertNotIn('StrictHostKeyChecking=no',content)

    def test_ccvm_preflight_does_not_override_unrelated_ssh_or_maintenance_questions(self):
        for question in ('Ubuntu VM SSH 키 오류입니다.','CCVM NFS 보안 설정 문의입니다.',
                         '다른 제품에서 Command execution test failed라고 나옵니다.'):
            with self.subTest(question=question):
                self.assertNotIn('insertScvmHost',feature_source_terms(question))
        question='CCVM 배포 실패, 대상 192.0.2.11의 Command execution test failed'
        expanded=expand_retrieval_question(question)
        self.assertTrue(expanded.startswith(question))
        self.assertLessEqual(len(expanded.encode('utf-8')),4000)

    def test_key_scan_reference_is_evidence_not_automatic_authentication_failure(self):
        question='CCVM 배포 로그 Accepted publickey와 no matching host key type sk-ssh-ed25519 [preauth]'
        content='\n'.join(r['content'] for r in curated_platform_results(question) if '스캔' in r['symbol'])
        for term in ('로그인 없이','여러 유형','확정하지','HostKeyAlgorithms','PubkeyAcceptedAlgorithms','확인 없이'):
            self.assertIn(term,content)

    def test_case207_keeps_eligibility_and_storage_heartbeat_sources_for_typo_title(self):
        question = 'HA 활성화 중 Host2번만 lneligible 상태 문제. 저 부분에서 지속해서 바뀌지 않습니다.'
        rows = [
            {'path':'KVMHAProvider.java','content':'isEligible outOfBandManagement getNeighbors hasStoragePoolHeartbeatEnabled'},
            {'path':'KVMHostActivityChecker.java','content':'hasStoragePoolHeartbeatEnabled getVolumeUuidOnHost KvmHACheckOnStorage'},
            {'path':'ConsoleAccessManagerImpl.java','content':'createConsoleEndpoint noVNC'},
            {'path':'NetworkEligibility.java','content':'isEligible getNeighbors Ineligible'},
        ]
        anchors = feature_source_terms(question)
        for term in ('KVMHAProvider','getNeighbors','hasStoragePoolHeartbeatEnabled','getVolumeUuidOnHost'):
            self.assertIn(term,anchors)
        self.assertCountEqual(['KVMHAProvider.java','KVMHostActivityChecker.java'],[r['path'] for r in relevant_results(question,rows)])
        expanded = expand_retrieval_question(question)
        self.assertIn(question,expanded)
        self.assertIn('lneligible',expanded)  # Original enum spelling is preserved.
        self.assertIn('KVMHAProvider',feature_source_terms('HostHA의 Ineligible은 어떤 조건인가요?'))

    def test_host_ha_expansion_does_not_replace_vm_ha_or_generic_ineligible_questions(self):
        for question in ('가상머신 HA 제공 컴퓨트 오퍼링은 어떻게 만드나요?',
                         'VM HA가 호스트 장애 후 동작하지 않습니다.',
                         '일반적인 Ineligible 표시는 무슨 의미인가요?',
                         'NTP 설정 방법은요?'):
            self.assertNotIn('KVMHAProvider',feature_source_terms(question),question)

    def test_host_ha_expansion_preserves_utf8_limit_and_not_service_actions(self):
        question = '호스트 HA 상태 Ineligible입니다. ' + '상세 내용을 확인합니다. '*900
        expanded = expand_retrieval_question(question,limit=4000)
        self.assertLessEqual(len(expanded.encode('utf-8')),4000)
        self.assertIn('getVolumeUuidOnHost',expanded)
        for action in ('systemctl restart','pcs stonith','shutdown'):
            self.assertNotIn(action,expanded)

    def test_kb_envelope_does_not_suppress_actual_korean_solution_terms(self):
        terms = _query_terms('[Community 해결 답변 선택 주제] GFS 스토리지 구성 오류 [최종 Knowledge Base] 멀티패스 미설정')
        self.assertIn('멀티패스', terms)
        self.assertIn('스토리지', terms)
        self.assertFalse(terms & {'community', 'knowledge', 'base'})

    def test_host_reinstall_uses_vm_installation_docs_not_console_code(self):
        question = 'Mold ABLESTACK 서버 VM Cube 재설치와 공유 LUN 초기화 절차'
        self.assertNotIn('console proxy', feature_source_terms(question))
        rows = relevant_results(question, [
            {'path': 'ConsoleAccessManagerImpl.java', 'content': 'Mold console endpoint'},
            {'path': 'docs/getting-started/install-guide-general-virtualization-cube.md', 'content': 'Installation Destination OS disk'},
        ])
        self.assertEqual(1, len(rows))
        self.assertIn('install-guide-general-virtualization', rows[0]['path'])

    def test_procedural_kb_still_filters_unrecorded_attachment_failure(self):
        result = {'state': 'ANSWERED', 'answerIntent': 'PROCEDURE', 'report': {
            'summary': '초기화 절차 안내', 'observedFacts': ['공유 LUN 초기화 절차 문의입니다.'],
            'recommendedActions': ['대상 WWID를 확인하십시오.'],
            'unknowns': ['첨부파일을 다운로드하지 못했습니다.'],
        }}
        kb = format_knowledge_base(result)
        self.assertNotIn('다운로드하지 못했습니다', kb)
        self.assertIn('### 요청 및 현재 상태', kb)

    def test_grouped_inline_commands_keep_correct_korean_subject_particle(self):
        result = {'state': 'ANSWERED', 'report': {'summary': '조회 안내입니다.', 'recommendedActions': [
            '`getent passwd 123`와 `getent group 456`는 이름 해석을 확인하는 명령입니다.'
        ]}}
        answer = format_public_answer(result)
        self.assertIn('아래 명령은', answer)
        self.assertNotIn('명령는', answer)
        self.assertIn('getent passwd 123', answer)

    def test_verified_product_snapshot_precedes_external_platform_evidence(self):
        self.assertEqual((2, 'ABLESTACK_SOURCE_CODE'), evidence_priority(CURATED_PLATFORM_PROFILE, 'VERIFIED_PRODUCT_SOURCE'))
        self.assertEqual((3, 'OFFICIAL_PLATFORM_DOCUMENTATION'), evidence_priority(CURATED_PLATFORM_PROFILE, 'OFFICIAL_EXTERNAL_DOCUMENTATION'))

    def test_container_operational_paths_survive_projection_but_private_source_paths_do_not(self):
        path = '/var/lib/containers/storage/overlay/' + 'a' * 64 + '/diff/etc/shadow'
        text = sanitize_public_text(f'`{path}` /opt/private/repository/secret.java')
        self.assertIn(path, text)
        self.assertNotIn('/opt/private/repository/secret.java', text)

    def test_scvm_log_path_is_copyable_and_kb_does_not_misidentify_the_selector(self):
        text = sanitize_public_text('sudo tail -n 200 /var/log/libvirt/qemu/scvm.log')
        self.assertIn('/var/log/libvirt/qemu/scvm.log', text)
        kb = format_knowledge_base({'state': 'ANSWERED', 'report': {
            'observedFacts': ['SCVM 부팅 오류'], 'diagnoses': ['장치 표시 방식 호환 문제'],
            'recommendedActions': [text], 'unknowns': []}})
        self.assertIn('포럼에서 선택된 해결 답변', kb)
        self.assertNotIn('질문자가 해결 답변으로 선택', kb)

    def test_mold_storage_security_prioritizes_bootstrap_over_console_code(self):
        question = 'Diplo 4.7.2 CCVM Mold 보안 점검 overlay 소유자 및 불필요한 NFS 서비스 비활성화 문의'
        terms = feature_source_terms(question)
        self.assertIn('ccvm_bootstrap.sh', terms)
        self.assertNotIn('console proxy', terms)
        rows = relevant_results(question, [
            {'path': 'ConsoleAccessManagerImpl.java', 'content': 'Mold console createConsoleEndpoint'},
            {'path': 'shell/host/ccvm_bootstrap.sh', 'content': 'nfs-server.service /nfs/secondary exportfs'},
        ])
        self.assertEqual(['shell/host/ccvm_bootstrap.sh'], [row['path'] for row in rows])

    def test_sync_account_retrieval_and_host_brand_do_not_rename_a_guest(self) -> None:
        question = 'CubeOS sync 계정을 nologin으로 잠가도 되나요?'
        self.assertIn('User=sync', feature_source_terms(question))
        self.assertTrue(any('CubeOS' in row['content'] for row in curated_platform_results(question)))
        self.assertEqual('Rocky Linux 게스트 VM', simplify_public_text('Rocky Linux 게스트 VM'))

    def test_iscsi_preservation_retrieval_uses_product_and_session_terms(self) -> None:
        question = '재설치 전에 iSCSI를 분리하고 기존 데이터를 보존하려고 합니다.'
        terms = feature_source_terms(question)
        self.assertIn('iscsiadm', terms)
        self.assertIn('gfs_manage.py', terms)
        results = curated_platform_results(question)
        self.assertTrue(any('9d294e4d' in row['path'] for row in results))
    def test_product_ccvm_probe_url_stays_copyable_without_leaking_other_urls(self) -> None:
        text = sanitize_public_text(
            'curl http://ccvm-mngt:8080/; source https://private.example.invalid/secret'
        )
        self.assertIn('curl http://ccvm-mngt:8080/', text)
        self.assertNotIn('private.example.invalid', text)

    def test_public_branding_uses_glue(self) -> None:
        self.assertEqual("Glue RBD, Glue 스토리지, Glue", normalize_public_brand_names("Ceph RBD, ceph 스토리지, CEPH"))
        self.assertEqual("Glue RBD", simplify_public_text("Ceph RBD"))

    def test_branding_preserves_technical_literals(self) -> None:
        text = ("`Ceph RBD`\n```sh\nceph status\n```\n~~~sh\nceph -s\n~~~\n"
                "    ceph unknown-subcommand\n"
                "/etc/ceph/ceph.conf ceph-common ceph.service https://docs.ceph.com/\n"
                "ceph status; ceph osd tree; ceph -s")
        self.assertEqual(text, normalize_public_brand_names(text))

    def test_answer_and_kb_project_glue_brand(self) -> None:
        result = {"state": "ANSWERED", "report": {
            "summary": "Ceph RBD 지원 조건", "diagnoses": ["Ceph 스토리지 조건"],
            "recommendedActions": ["Ceph RBD 형식을 확인하세요."],
            "unknowns": ["Ceph RBD 구성 확인"],
        }}
        for renderer in (format_public_answer, format_knowledge_base):
            with self.subTest(renderer=renderer.__name__):
                answer = renderer(result)
                self.assertIn("Glue", answer)
                self.assertNotIn("Ceph", answer)

    def test_plan_reviews_docs_diplo_related_code_and_europa_preview(self) -> None:
        plan = versioned_plan("VM 배포가 실패합니다")
        self.assertEqual(list(VERSIONED_SOURCE_PROFILES), plan["sourceProfileIds"])
        self.assertIn("SHARED_DOCS", CURRENT_SOURCE_PROFILES)
        self.assertIn("CLOUD_DIPLO", CURRENT_SOURCE_PROFILES)
        self.assertEqual("CLOUD_EUROPA", PREVIEW_SOURCE_PROFILE)
        self.assertIn(CURATED_PLATFORM_PROFILE, plan["sourceProfileIds"])
        self.assertNotIn(INTERNAL_REFERENCE_ONLY_PROFILE, plan["sourceProfileIds"])

    def test_coverage_records_every_reviewed_profile(self) -> None:
        coverage = coverage_payload("VM 배포 오류", {
            "SHARED_DOCS": [{"chunkId": "1", "content": "VM 배포 절차", "path": "guide.md"}],
            "CLOUD_DIPLO": [],
        })
        self.assertEqual(len(VERSIONED_SOURCE_PROFILES), len(coverage))
        self.assertEqual("EVIDENCE_FOUND", coverage[0]["state"])
        self.assertEqual("NO_RELEVANT_EVIDENCE", coverage[1]["state"])

    def test_console_connecting_question_expands_retrieval_vocabulary(self) -> None:
        question = "Mold 콘솔 화면이 연결중에서 멈춥니다."
        expanded = expand_retrieval_question(question)
        self.assertIn(question, expanded)
        self.assertIn("consoleproxy", expanded)
        self.assertIn("websockify", expanded)
        self.assertIn("VNC".casefold(), expanded.casefold())

    def test_console_certificate_evidence_separates_lab_result_and_release_plan(self):
        question = 'Mold 콘솔이 같은 호스트의 신규 VM에서는 정상이고 기존 VM은 연결중입니다.'
        results = curated_platform_results(question)
        selected = [r for r in results if '인증서' in r['symbol']]
        self.assertEqual(2, len(selected))
        content = '\n'.join(r['content'] for r in selected)
        for value in ('QEMU 6.0', 'vencrypt+x509', 'tls-certs', 'display-reload',
                      'notBefore/notAfter', '읽기 전용이 아닌', '시험 환경',
                      '질문자 환경의 적용·해결 확인과 다르다', '다음 ABLESTACK 버전',
                      '정확한 릴리스 번호·일정은 미정', '현재 운영 배포', 'Mold에서 해당 VM을 완전히 정지 후 시작'):
            self.assertIn(value, content)
        self.assertNotIn('cloudstack', content.casefold())
        self.assertIn('display-reload', expand_retrieval_question(question))

    def test_certificate_guidance_does_not_match_generic_console_or_ntp(self):
        for question in ('Mold 콘솔 화면이 연결중입니다.', '신규 Ubuntu VM에 NTP 인증서를 설정합니다.'):
            with self.subTest(question=question):
                self.assertFalse(any('인증서' in r['symbol'] for r in curated_platform_results(question)))

    def test_tls_reload_public_projection_keeps_exact_json_and_product_only_wording(self):
        command = '''sudo virsh qemu-monitor-command '<VM_DOMAIN>' --pretty '{"execute":"display-reload","arguments":{"type":"vnc","tls-certs":true}}' '''.strip()
        result = {'state':'ANSWERED', 'report': {'summary':'기존 VM 콘솔의 인증서 재적용을 검토합니다.',
            'recommendedActions':['해당 호스트에서 담당자가 실행합니다.\n```bash\n'+command+'\n```'],
            'unknowns':[], 'diagnoses':[]}, 'citations':[]}
        public = format_public_answer(result)
        self.assertIn(command, public)
        self.assertNotIn('cloudstack', public.casefold())

    def test_console_connecting_question_prioritizes_console_proxy_evidence(self) -> None:
        question = "가상머신 콘솔 화면이 연결중이라고 표시됩니다."
        rows = [
            {"path": "ui/src/GenericVm.vue", "content": "가상머신 화면 표시"},
            {"path": "systemvm/agent/noVNC/vnc_lite.html", "content": "Connecting websocket websockify VNC"},
            {"path": "docs/systemvm.md", "content": "Console Proxy VM and noVNC console"},
        ]
        ranked = relevant_results(question, rows)
        self.assertEqual("systemvm/agent/noVNC/vnc_lite.html", ranked[0]["path"])

    def test_fsfreeze_permission_question_expands_retrieval_vocabulary(self) -> None:
        question = "새 디스크를 /mnt에 연결한 뒤 스냅샷에서 guest-fsfreeze-freeze Permission denied가 발생합니다."
        expanded = expand_retrieval_question(question)
        self.assertIn("qemu-guest-agent", expanded)
        self.assertIn("ausearch", expanded)
        self.assertIn("matchpathcon", expanded)
        self.assertIn("restorecon", expanded)

    def test_fsfreeze_retrieval_expansion_stays_within_query_limit(self) -> None:
        question = ("guest-fsfreeze-freeze Permission denied /mnt " + ("긴 대화 " * 800))[:4000]

        expanded = expand_retrieval_question(question)

        self.assertLessEqual(len(expanded), 4000)
        self.assertTrue(expanded.startswith("guest-fsfreeze-freeze Permission denied /mnt"))
        self.assertIn("진단 검색어:", expanded)
        self.assertIn("restorecon", expanded)

    def test_korean_retrieval_expansion_uses_utf8_byte_limit(self) -> None:
        question = "Mold 네트워크 생성 요청 실패 " + "한글 대화 문맥 " * 1200

        expanded = expand_retrieval_question(question)

        self.assertLessEqual(len(expanded.encode("utf-8")), 4000)
        self.assertTrue(expanded.startswith("Mold 네트워크 생성 요청 실패"))
        self.assertIn("진단 검색어:", expanded)
        self.assertIn("createNetwork", expanded)

    def test_fsfreeze_question_loads_safe_local_platform_guidance(self) -> None:
        question = "새 볼륨을 /mnt에 마운트한 뒤 guest-fsfreeze-freeze Permission denied가 발생합니다."
        results = curated_platform_results(question)
        combined = "\n".join(item["content"] for item in results)
        self.assertGreaterEqual(len(results), 2)
        self.assertIn("sudo ausearch", combined)
        self.assertIn("sudo findmnt", combined)
        self.assertIn("sudo restorecon", combined)
        self.assertIn("SELinux 전체 비활성화", combined)
        self.assertNotIn("setenforce 0", combined)

    def test_guest_agent_question_loads_exact_guest_os_commands(self) -> None:
        cases = (
            ("Ubuntu 24.04 qemu-guest-agent 설치 방법", "sudo apt install -y qemu-guest-agent"),
            ("Rocky Linux qemu-guest-agent 설치 방법", "sudo dnf install -y qemu-guest-agent"),
            ("Windows qemu guest agent 설치 방법", "Get-Service QEMU-GA"),
        )
        for question, expected in cases:
            with self.subTest(question=question):
                combined = "\n".join(item["content"] for item in curated_platform_results(question))
                self.assertIn(expected, combined)

    def test_windows_server_time_question_loads_only_matching_official_time_guidance(self) -> None:
        question = "Windows Server 2022 가상머신 NTP 설정과 PowerShell 강제 시간 동기화 방법"
        expanded = expand_retrieval_question(question)
        results = curated_platform_results(question)
        combined = "\n".join(item["content"] for item in results)

        for expected in (
            "W32Time", "w32tm /query /source", "syncfromflags:domhier", "manualpeerlist",
            "w32tm /resync /rediscover", "w32tm /stripchart", "UDP 123",
        ):
            self.assertIn(expected, combined)
        self.assertIn("Get-TimeZone", expanded)
        self.assertIn("rediscover", expanded)
        self.assertNotIn("qemu-ga-x86_64.msi", combined)

    def test_kvm_ha_degraded_guidance_has_exact_targets_services_and_logs(self) -> None:
        question = (
            "BMC 활성화 후 HA 공급자 kvmhapervider는 오타이고 kvmhaprovider가 맞습니다. "
            "호스트 HA 상태가 Suspect에서 Degraded로 바뀌었습니다."
        )
        combined = "\n".join(item["content"] for item in curated_platform_results(question))

        for expected in (
            "kvmhaprovider", "Activity Check", "kvm.ha.on.storage.heartbeat", "HA.STATE.TRANSITION",
            "ssh -p <SSH_PORT>", "mold.service", "mold-agent.service",
            "/var/log/cloudstack/management/management-server.log",
            "/var/log/cloudstack/agent/agent.log", "--since", "--until", "마스킹",
        ):
            self.assertIn(expected, combined)
        self.assertIn("Degraded를 libvirt 장애 하나로 단정하지 않는다", combined)
        self.assertIn("Available 전에는 호스트 전원 차단", combined)

    def test_standalone_kvm_to_hci_uses_external_import_source_path(self) -> None:
        question = "ABLESTACK Standalone 환경의 KVM 가상머신을 ABLESTACK HCI 환경으로 V2V하는 방법"
        expanded = expand_retrieval_question(question)
        results = curated_platform_results(question)
        combined = "\n".join(item["content"] for item in results)

        for expected in (
            "ImportVmCmd", "importKvmInstance", "GetRemoteVmsCommand",
            "CopyRemoteVolume", "qemu+tcp://<STANDALONE_HOST>/system",
            "sudo virsh list --all", "nc -vz <STANDALONE_HOST> 16509",
            "nc -vz <STANDALONE_HOST> 22", "qemu-img --version",
            "/var/log/cloudstack/management/management-server.log",
            "/var/log/cloudstack/agent/agent.log",
        ):
            self.assertIn(expected, combined)
        self.assertIn("ImportVmCmd", expanded)
        self.assertIn("ManageInstances.vue", expanded)
        self.assertIn("ablestack_v2k", expanded)
        self.assertIn("vCenter용 v2k를 사용하지 않는다", combined)

    def test_standalone_kvm_import_prioritizes_exact_source_files(self) -> None:
        question = "Standalone KVM에서 ABLESTACK HCI로 V2V 가져오기가 실패합니다."
        rows = [
            {"path": "docs/v2v.md", "content": "일반 V2V 안내"},
            {"path": "api/ImportVmCmd.java", "content": "ImportSource.EXTERNAL hypervisor KVM"},
            {"path": "server/UnmanagedVMsManagerImpl.java", "content": "importKvmInstance getRemoteVmsOnKVMHost"},
            {"path": "wrapper/LibvirtGetRemoteVmsCommandWrapper.java", "content": "qemu+tcp PowerOff"},
            {"path": "ui/ManageInstances.vue", "content": "external ImportUnmanagedInstance.vue importVm"},
        ]

        ranked = relevant_results(question, rows)

        self.assertEqual("api/ImportVmCmd.java", ranked[0]["path"])
        self.assertEqual(4, len([item for item in ranked[:4] if item["path"] != "docs/v2v.md"]))

    def test_libvirt_16509_followup_loads_official_socket_guidance(self) -> None:
        question = "Standalone에서 libvirt 16509 포트를 개방하는 방법을 알려주세요."
        expanded = expand_retrieval_question(question)
        results = curated_platform_results(question)
        combined = "\n".join(item["content"] for item in results)

        for expected in (
            "암호화되지 않은", "16509", "libvirtd-tcp.socket", "virtproxyd-tcp.socket",
            "qemu+tcp://<STANDALONE_HOST>/system", "auth_tcp를 none", "firewalld rich rule",
        ):
            self.assertIn(expected, combined)
        self.assertIn("auth_tcp", expanded)
        self.assertIn("virtproxyd-tcp.socket", expanded)
        self.assertTrue(any(item["path"] == "https://www.libvirt.org/remote" for item in results))

    def test_rocky_linux_smb_question_loads_exact_official_mount_procedure(self) -> None:
        question = (
            "Rocky Linux 8.10 가상머신에서 SMB 서버에 연결해서 마운트하고 싶습니다. "
            "마운트 방법을 명령어로 알려주세요."
        )
        results = curated_platform_results(question)
        combined = "\n".join(item["content"] for item in results)

        for expected in (
            "sudo dnf install -y cifs-utils", "sudo mkdir -p /mnt/smb", "mount -t cifs",
            "credentials=/root/smb.cred", "sudo chmod 600", "sudo mount -a", "findmnt -T /mnt/smb",
        ):
            self.assertIn(expected, combined)
        self.assertTrue(any("docs.redhat.com" in item["path"] for item in results))
        self.assertNotIn("qemu-ga-x86_64.msi", combined)

    def test_windows_time_inline_commands_render_as_powershell(self) -> None:
        answer = format_public_answer({
            "state": "ANSWERED",
            "report": {
                "summary": "Windows 시간 원본을 확인합니다.",
                "observedFacts": [], "diagnoses": [],
                "recommendedActions": [
                    "관리자 PowerShell에서 `w32tm /query /source`와 `w32tm /resync /rediscover`를 실행합니다."
                ],
                "unknowns": [], "currentAssessment": "CURRENT_CONFIG_ERROR",
                "previewAssessment": "NOT_APPLICABLE", "previewGuidance": None,
            },
            "citations": [],
        }) or ""

        self.assertIn("```powershell\nw32tm /query /source\nw32tm /resync /rediscover\n```", answer)
        self.assertIn("관리자 PowerShell에서 아래 명령을 실행합니다.", answer)
        self.assertNotIn("다음 명령과 다음 명령", answer)

    def test_incomplete_windows_stripchart_is_rendered_as_a_copyable_check(self) -> None:
        answer = format_public_answer({
            "state": "ANSWERED",
            "report": {
                "summary": "NTP 응답을 확인합니다.", "observedFacts": [], "diagnoses": [],
                "recommendedActions": ["관리자 PowerShell에서 `w32tm /stripchart`를 실행합니다."],
                "unknowns": [], "currentAssessment": "CURRENT_CONFIG_ERROR",
                "previewAssessment": "NOT_APPLICABLE", "previewGuidance": None,
            },
            "citations": [],
        }) or ""

        self.assertIn(
            "w32tm /stripchart /computer:<NTP_SERVER> /dataonly /samples:5",
            answer,
        )

    def test_glue_koral_and_wall_expand_to_upstream_terms(self) -> None:
        self.assertIn("ceph health detail", expand_retrieval_question("Glue 상태가 WARN입니다."))
        self.assertIn("kubernetes", expand_retrieval_question("Koral Pod가 시작되지 않습니다."))
        self.assertIn("grafana-server", expand_retrieval_question("Wall 대시보드가 비어 있습니다."))
        self.assertIn("cloudstack api", expand_retrieval_question("Mold 가상머신 배포가 실패합니다."))
        self.assertIn("libvirt", expand_retrieval_question("Mold 가상머신 콘솔이 연결되지 않습니다."))

    def test_network_request_failure_maps_feature_to_current_source_symbols(self) -> None:
        question = '네트워크를 만들 때 "요청 실패"가 표시됩니다.'

        terms = feature_source_terms(question)
        expanded = expand_retrieval_question(question)
        plan = versioned_plan(question)

        for expected in (
            "createNetwork", "CreateNetworkCmd", "NetworkServiceImpl", "ApiErrorCode",
            "SamlDomainSwitcher", "listAndSwitchSamlAccount", "HTTP 432",
        ):
            self.assertIn(expected, terms)
            self.assertIn(expected, expanded)
            self.assertIn(expected, plan["featureSourceTerms"])

        self.assertIn("CreateNetworkCmd", implementation_identifiers(expanded))
        self.assertIn("SamlDomainSwitcher", implementation_identifiers(expanded))

    def test_network_request_failure_prioritizes_api_and_ui_source_over_generic_network_text(self) -> None:
        question = '네트워크 생성 중 요청 실패가 발생하고 화면에는 HTTP 432가 보입니다.'
        rows = [
            {"path": "docs/network.md", "content": "일반 네트워크 안내"},
            {"path": "api/src/ApiErrorCode.java", "content": "UNSUPPORTED_ACTION_ERROR(432)"},
            {"path": "ui/src/components/header/SamlDomainSwitcher.vue", "content": "listAndSwitchSamlAccount"},
            {"path": "api/src/CreateNetworkCmd.java", "content": "createNetwork physicalNetworkId networkOfferingId"},
        ]

        ranked = relevant_results(question, rows)

        self.assertEqual("api/src/CreateNetworkCmd.java", ranked[0]["path"])
        self.assertEqual(
            {
                "api/src/ApiErrorCode.java",
                "ui/src/components/header/SamlDomainSwitcher.vue",
                "api/src/CreateNetworkCmd.java",
            },
            {item["path"] for item in ranked[:3]},
        )

    def test_network_request_failure_keeps_create_api_error_and_background_ui_context(self) -> None:
        question = '네트워크 생성 중 요청 실패가 발생하고 화면에는 HTTP 432가 보입니다.'
        current_rows = [
            {"path": "api/src/CreateNetworkCmd.java", "content": "createNetwork physicalNetworkId"},
            {"path": "server/src/NetworkServiceImpl.java", "content": "networkOfferingId guestType specifyVlan"},
            {"path": "api/src/ApiErrorCode.java", "content": "UNSUPPORTED_ACTION_ERROR(432)"},
            {"path": "server/src/ApiServer.java", "content": "Unknown API command unsupported action"},
            {"path": "ui/src/SamlDomainSwitcher.vue", "content": "listAndSwitchSamlAccount"},
            {"path": "ui/src/request.js", "content": "x-description errortext"},
            {"path": "docs/generic-network.md", "content": "network"},
        ]

        selected = select_context_results(question, {"CLOUD_DIPLO": current_rows})

        selected_paths = {item["path"] for item in selected}
        self.assertEqual(6, len(selected))
        self.assertIn("api/src/CreateNetworkCmd.java", selected_paths)
        self.assertIn("api/src/ApiErrorCode.java", selected_paths)
        self.assertIn("ui/src/SamlDomainSwitcher.vue", selected_paths)

    def test_live_official_source_has_platform_priority(self) -> None:
        self.assertEqual(
            (3, "OFFICIAL_PLATFORM_DOCUMENTATION"),
            evidence_priority(CURATED_PLATFORM_PROFILE, "OFFICIAL_LIVE_WEB_DOCUMENTATION"),
        )

    def test_console_context_includes_multiple_docs_and_current_code_chunks(self) -> None:
        question = "Mold 콘솔 화면이 연결중에서 멈춥니다."
        rows = [{"path": f"consoleproxy/{index}.java", "content": "noVNC websockify VNC"} for index in range(6)]
        selected = select_context_results(question, {
            "SHARED_DOCS": rows,
            "CLOUD_DIPLO": rows,
            CURATED_PLATFORM_PROFILE: curated_platform_results(question),
            "CLOUD_EUROPA": rows,
        })
        self.assertEqual(13, len(selected))
        self.assertEqual(4, sum(item.get("sourceProfileId") == CURATED_PLATFORM_PROFILE for item in selected))

    def test_console_question_loads_only_local_approved_platform_references(self) -> None:
        question = "Mold 콘솔 화면이 연결중 상태입니다."
        results = curated_platform_results(question)
        self.assertEqual(4, len(results))
        self.assertTrue(all(item["sourceProfileId"] == CURATED_PLATFORM_PROFILE for item in results))
        self.assertTrue(any(item["sourceKind"] == "OPERATOR_APPROVED_KNOWLEDGE" for item in results))
        self.assertTrue(any("query-vnc" in item["content"] for item in results))
        self.assertTrue(any("라이브 마이그레이션" in item["content"] for item in results))
        self.assertEqual([], curated_platform_results("사용자 계정 이름을 변경하는 방법"))

    def test_runtime_issue_public_projection_does_not_expose_reference_locator(self) -> None:
        citation = curated_platform_results("Mold 콘솔 화면이 연결중 상태입니다.")[0]
        result = {
            "state": "ANSWERED",
            "report": {
                "summary": "콘솔은 연결중이지만 게스트 서비스는 동작합니다.",
                "observedFacts": [],
                "diagnoses": [{"title": "QEMU VNC 세션 상태 문제"}],
                "recommendedActions": ["sudo virsh qemu-monitor-command <VM> --pretty query-vnc로 확인합니다."],
                "unknowns": [],
                "currentAssessment": "CURRENT_RUNTIME_ISSUE",
                "previewAssessment": "NOT_APPLICABLE",
                "previewGuidance": None,
            },
            "citations": [citation],
        }
        answer = format_public_answer(result) or ""
        self.assertIn("가상화 프로그램이 일시적으로 정상 상태를 잃은 문제", answer)
        self.assertNotIn("operator://", answer)
        self.assertNotIn("sourceLocator", answer)
        self.assertTrue(projection_is_safe(answer), answer)

    def test_ongoing_answer_places_solution_before_reason_and_fallback(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "summary": "새 마운트 지점의 권한을 먼저 확인하겠습니다.",
                "observedFacts": [],
                "diagnoses": [{"title": "SELinux 문맥 또는 일반 권한이 접근을 막았을 수 있습니다."}],
                "recommendedActions": ["게스트에서 `sudo ausearch -m AVC,USER_AVC -ts recent`를 실행합니다."],
                "unknowns": ["명령 출력과 qemu-guest-agent 로그를 알려주세요."],
                "currentAssessment": "INSUFFICIENT_EVIDENCE",
                "previewAssessment": "NOT_APPLICABLE",
                "previewGuidance": None,
            },
            "citations": [],
        }
        answer = format_public_answer(result) or ""
        solution = answer.index("먼저 다음 해결 방법을 적용해 보세요.")
        reason = answer.index("이 방법을 먼저 권장하는 이유는 다음과 같습니다.")
        fallback = answer.index("위 조치로 해결되지 않으면 아래 결과를 알려주세요.")
        self.assertLess(solution, reason)
        self.assertLess(reason, fallback)
        self.assertIn("sudo ausearch", answer)

    def test_public_answer_separates_explanation_and_copyable_cli(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "summary": "먼저 SELinux 차단 기록을 확인합니다.",
                "observedFacts": [],
                "diagnoses": [],
                "recommendedActions": [
                    "게스트 운영체제에서 `sudo ausearch -m AVC,USER_AVC -ts recent`를 실행합니다."
                ],
                "unknowns": [],
                "currentAssessment": "INSUFFICIENT_EVIDENCE",
                "previewAssessment": "NOT_APPLICABLE",
                "previewGuidance": None,
            },
            "citations": [],
        }
        answer = format_public_answer(result) or ""
        self.assertIn("가상머신 안의 운영체제에서 다음 명령을 실행합니다.", answer)
        self.assertIn("```bash\nsudo ausearch -m AVC,USER_AVC -ts recent\n```", answer)

    def test_public_answer_uses_powershell_fence_for_windows_commands(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "summary": "Windows 게스트 에이전트를 확인합니다.", "observedFacts": [], "diagnoses": [],
                "recommendedActions": ["관리자 PowerShell에서 `Get-Service QEMU-GA`를 실행합니다."],
                "unknowns": [], "currentAssessment": "INSUFFICIENT_EVIDENCE",
                "previewAssessment": "NOT_APPLICABLE", "previewGuidance": None,
            },
            "citations": [],
        }
        answer = format_public_answer(result) or ""
        self.assertIn("```powershell\nGet-Service QEMU-GA\n```", answer)
        self.assertNotIn("`sudo ausearch", answer)

    def test_ha_runtime_assessment_does_not_become_a_generic_qemu_claim(self) -> None:
        answer = format_public_answer({
            "state": "ANSWERED",
            "report": {
                "summary": "호스트 HA 상태가 Degraded입니다.",
                "observedFacts": [],
                "diagnoses": [{"title": "HA Activity Check가 정상 완료되지 않았을 가능성"}],
                "recommendedActions": ["Mold에서 HA.STATE.TRANSITION 이벤트를 확인합니다."],
                "unknowns": [],
                "currentAssessment": "CURRENT_RUNTIME_ISSUE",
                "previewAssessment": "NOT_APPLICABLE",
                "previewGuidance": None,
            },
            "citations": [],
        }) or ""

        self.assertNotIn("가상화 프로그램이 일시적으로 정상 상태를 잃은 문제", answer)

    def test_public_projection_removes_all_external_urls(self) -> None:
        answer = sanitize_public_text(
            "공식 자료 https://www.qemu.org/docs/master/interop/qemu-qmp-ref.html 를 확인합니다.",
        )
        self.assertNotIn("https://", answer)
        self.assertIn("내부 검토 자료", answer)

    def test_public_projection_removes_inline_citation_tokens_without_placeholder(self) -> None:
        token = "81e47d5d-d194-5b62-9979-55a767d9a91a"
        answer = sanitize_public_text(
            f"QEMU 상태를 확인합니다. [{token}] 다음 조치를 수행합니다. [{token}]",
            [{"chunkId": token}],
        )
        self.assertEqual("QEMU 상태를 확인합니다. 다음 조치를 수행합니다.", answer)
        self.assertNotIn("내부 근거", answer)

    def test_internal_action_labels_are_removed_from_public_answer(self) -> None:
        rows = [
            (
                "[변경 없음] DB에서 template ID를 직접 수정하지 마십시오.",
                "DB에서 template ID를 직접 수정하지 마십시오.",
            ),
            (
                "[읽기 전용·호스트 관리자] PYHVS5에서 D-Bus 상태를 확인하십시오.",
                "서버 관리자는 PYHVS5에서 D-Bus 상태를 확인하십시오.",
            ),
            (
                "[읽기 전용·네트워크 관리자] 원본 호스트에서 대상 포트 연결을 확인하십시오.",
                "네트워크 관리자는 원본 호스트에서 대상 포트 연결을 확인하십시오.",
            ),
            (
                "[읽기 전용] Mold에서 호스트 상태를 확인하십시오.",
                "Mold에서 호스트 상태를 확인하십시오.",
            ),
        ]
        for source, expected in rows:
            with self.subTest(source=source):
                answer = simplify_public_text(source)
                self.assertEqual(expected, answer)
                self.assertNotIn("[", answer)

    def test_user_meaningful_bracket_prefix_is_preserved(self) -> None:
        self.assertEqual(
            "[주의] 서비스가 중단될 수 있습니다.",
            simplify_public_text("[주의] 서비스가 중단될 수 있습니다."),
        )

    def test_public_projection_preserves_safe_guest_agent_channel_path(self) -> None:
        answer = simplify_public_text(
            "`ls -l /dev/virtio-ports/org.qemu.guest_agent.0` 결과를 확인하고 1~2분 뒤 다시 조회하세요."
        )
        self.assertIn("/dev/virtio-ports/org.qemu.guest_agent.0", answer)
        self.assertIn("1–2분", answer)
        self.assertNotIn("제품 내부 경로", answer)

    def test_public_projection_preserves_approved_operational_log_paths(self) -> None:
        answer = simplify_public_text(
            "`tail -n 300 /var/log/cloudstack/agent/agent.log`와 "
            "`grep -Ei 'HA state' /var/log/cloudstack/management/management-server.log`를 실행합니다."
        )

        self.assertIn("/var/log/cloudstack/agent/agent.log", answer)
        self.assertIn("/var/log/cloudstack/management/management-server.log", answer)
        self.assertNotIn("제품 내부 경로", answer)

    def test_public_projection_preserves_libvirt_remote_config_paths(self) -> None:
        answer = simplify_public_text(
            "`sudoedit /etc/libvirt/libvirtd.conf` 또는 "
            "`sudoedit /etc/libvirt/virtproxyd.conf`를 실행합니다."
        )

        self.assertIn("/etc/libvirt/libvirtd.conf", answer)
        self.assertIn("/etc/libvirt/virtproxyd.conf", answer)
        self.assertNotIn("제품 내부 경로", answer)

    def test_ongoing_answer_naturalizes_internal_action_labels(self) -> None:
        answer = format_public_answer({
            "state": "ANSWERED",
            "report": {
                "summary": "마이그레이션이 완료되지 않았습니다.",
                "observedFacts": ["가상머신 마이그레이션이 실패했습니다."],
                "diagnoses": [{"title": "현재 로그만으로 원인을 확정하기 어렵습니다."}],
                "recommendedActions": [
                    "[변경 없음] DB에서 template ID를 직접 수정하지 마십시오.",
                    "[읽기 전용·호스트 관리자] PYHVS5에서 D-Bus 상태를 확인하십시오.",
                    "[읽기 전용·네트워크 관리자] 원본 호스트에서 대상 포트 연결을 확인하십시오.",
                ],
                "unknowns": [],
                "currentAssessment": "INSUFFICIENT_EVIDENCE",
                "previewAssessment": "NOT_APPLICABLE",
                "previewGuidance": None,
            },
            "citations": [],
        }) or ""
        self.assertNotIn("[변경 없음]", answer)
        self.assertNotIn("[읽기 전용", answer)
        self.assertIn("DB에서 template ID를 직접 수정하지 마십시오.", answer)
        self.assertIn("서버 관리자는 PYHVS5에서 D-Bus 상태를 확인하십시오.", answer)
        self.assertIn("네트워크 관리자는 원본 호스트에서 대상 포트 연결을 확인하십시오.", answer)

    def test_public_projection_removes_internal_lineage(self) -> None:
        citation = {
            "repository": "ablecloud-team/ablestack-cloud", "branch": "ablestack-diplo",
            "commit": "a" * 40, "path": "server/src/Foo.java", "startLine": 10, "endLine": 20,
            "sourceProfileId": "CLOUD_DIPLO",
        }
        result = {
            "state": "ANSWERED",
            "report": {
                "summary": "ablecloud-team/ablestack-cloud server/src/Foo.java:10에서 확인했습니다.",
                "observedFacts": ["CLOUD_DIPLO 현재 오류"],
                "diagnoses": [{"title": "현재 구현 결함"}],
                "recommendedActions": ["임시 조치를 적용합니다."],
                "unknowns": [],
                "currentAssessment": "CURRENT_DEFECT",
                "previewAssessment": "PREVIEW_IMPROVED",
                "previewGuidance": "github.com/ablecloud-team/ablestack-cloud 에서 개선을 확인했습니다.",
            },
            "citations": [citation],
        }
        answer = format_knowledge_base(result) or ""
        self.assertTrue(projection_is_safe(answer), answer)
        headings = ["### 증상", "### 원인", "### 해결 방법", "### 추가 고려사항", "### 적용 버전"]
        self.assertTrue(all(heading in answer for heading in headings), answer)
        self.assertEqual(sorted(answer.index(heading) for heading in headings), [answer.index(heading) for heading in headings])
        self.assertIn("- ABLESTACK Diplo", answer)
        self.assertNotIn("ABLESTACK Europa", answer)
        self.assertNotIn("개선이 진행 중", answer)
        self.assertNotIn("Foo.java", answer)
        self.assertNotIn("CLOUD_DIPLO", answer)

    def test_ccvm_public_diagnostic_references_preserve_only_exact_known_paths(self) -> None:
        path = "/usr/share/cockpit/ablestack/tools/properties/ablestack.json"
        route = "/api/v1/license"
        self.assertIn(path, sanitize_public_text(f"구성 상태 파일은 `{path}`입니다."))
        self.assertIn(route, sanitize_public_text(f"라이선스 API 경로는 `{route}`입니다."))
        for other in (path + ".bak", "/private" + path, route + "/details", route + "?key=sensitive",
                      "https://internal.example:8080" + route):
            masked = sanitize_public_text(other)
            self.assertNotIn(path, masked)
            self.assertNotIn(route, masked)
            self.assertNotIn("internal.example", masked)

    def test_redacted_command_is_not_published_as_copyable_code(self) -> None:
        for action in (
            "호스트에서 `sudo cat /opt/internal/unverified.json`를 실행하여 상태를 확인하세요.",
            "호스트에서 확인합니다.\n\n```bash\nsudo cat /opt/internal/unverified.json\n```",
        ):
            with self.subTest(action=action):
                answer = format_public_answer({"state": "ANSWERED", "report": {
                    "summary": "구성 상태를 확인합니다.", "recommendedActions": [action],
                }})
                self.assertIn("설치본에 맞는 진단 경로", answer)
                self.assertNotIn("sudo cat", answer)
                self.assertNotIn("제품 내부 경로", answer)

    def test_public_projection_does_not_replace_branch_name_inside_normal_word(self) -> None:
        answer = sanitize_public_text("DNS Domain Name Suffix를 확인합니다.", [{"branch": "main"}])
        self.assertEqual("DNS Domain Name Suffix를 확인합니다.", answer)

    def test_troubleshooting_sections_remain_when_optional_content_is_empty(self) -> None:
        answer = format_knowledge_base({
            "state": "ANSWERED",
            "report": {
                "summary": "현상을 확인했습니다.", "observedFacts": [], "diagnoses": [],
                "recommendedActions": [], "unknowns": [], "currentAssessment": "CURRENT_NORMAL",
                "previewAssessment": "NOT_APPLICABLE", "previewGuidance": None,
            },
            "citations": [],
        }) or ""
        self.assertIn("현재 근거에서 확인된 원인은 없습니다.", answer)
        self.assertIn("별도의 추가 고려사항은 확인되지 않았습니다.", answer)
        self.assertIn("- ABLESTACK Diplo", answer)
        self.assertNotIn("차기 버전", answer)

    def test_application_version_lists_supported_product_without_internal_preview_assessment(self) -> None:
        answer = format_knowledge_base({
            "state": "ANSWERED",
            "report": {
                "summary": "복제 오류가 발생했습니다.",
                "observedFacts": ["가상머신 복제가 실패했습니다."],
                "diagnoses": [{"title": "SELinux 문맥이 맞지 않습니다."}],
                "recommendedActions": ["restorecon으로 문맥을 복구합니다."],
                "unknowns": [], "artifactEvidence": [],
                "currentAssessment": "CURRENT_CONFIG_ERROR",
                "previewAssessment": "PREVIEW_NOT_FOUND",
                "previewGuidance": "차기 버전 코드에서 개선을 확인하지 못해 제품 보완 검토가 필요합니다.",
            },
            "citations": [],
        }) or ""
        version = answer.split("### 적용 버전", 1)[1]
        self.assertIn("- ABLESTACK Diplo", version)
        for hidden in ("현재 적용 기준", "차기 참고 기준", "ABLESTACK Europa", "제품 보완", "개선을 확인"):
            self.assertNotIn(hidden, answer)

    def test_ccvm_menu_and_base_template_use_separate_verified_sources(self):
        menu = "클라우드센터 구성하기 버튼이 안 뜨고 클라우드센터 연결 메뉴가 보입니다."
        template = "CCVM을 다시 배포하려는데 ablestack-template.qcow2가 누락됐고 -back.qcow2만 있습니다."
        self.assertIn("card-cloud-cluster-status.js", feature_source_terms(menu))
        self.assertNotIn("ablestack-ks.cfg", feature_source_terms(menu))
        self.assertIn("ablestack-ks.cfg", feature_source_terms(template))
        self.assertNotIn("card-cloud-cluster-status.js", feature_source_terms(template))
        self.assertNotIn("ablestack-ks.cfg", feature_source_terms("QCOW2 템플릿 브라우저 업로드 실패"))
        menus = curated_platform_results(menu)
        templates = curated_platform_results(template)
        self.assertTrue(any("실제 기동을 확인한 결과가 아니다" in x["content"] for x in menus))
        self.assertTrue(any("backing file" in x["content"] and "독립 백업이 아니" in x["content"] for x in templates))

    def test_versioned_golden_set_has_required_decision_cases(self) -> None:
        source = Path(__file__).parents[1] / "app" / "data" / "versioned-assist-golden-v1.json"
        payload = json.loads(source.read_text(encoding="utf-8"))
        self.assertEqual(payload["caseCount"], len(payload["cases"]))
        upload = next(x for x in payload["cases"] if x["caseKey"] == "COMMUNITY-226-MOLD-TEMPLATE-UPLOAD-SIZE-001")
        self.assertIn("max.template.iso.size", upload["requiredPublicGuidance"])
        self.assertIn("URL로 등록하면 크기 제한이 없다", upload["forbiddenPublicClaims"])
        self.assertEqual(["증상", "원인", "해결 방법", "추가 고려사항", "적용 버전"], payload["publicDocumentSections"])
        pairs = {(item["expectedCurrentAssessment"], item["expectedPreviewAssessment"]) for item in payload["cases"]}
        self.assertIn(("CURRENT_DEFECT", "PREVIEW_IMPROVED"), pairs)
        self.assertIn(("CURRENT_DEFECT", "PREVIEW_NOT_FOUND"), pairs)
        self.assertIn(("CURRENT_CONFIG_ERROR", "NOT_APPLICABLE"), pairs)
        self.assertIn(("CURRENT_RUNTIME_ISSUE", "NOT_APPLICABLE"), pairs)
        console = next(item for item in payload["cases"] if item["caseKey"] == "MOLD-CONSOLE-CONNECTING-001")
        self.assertEqual("Mold에서 가상머신의 콘솔 보기를 클릭하면 콘솔 화면이 표시되지만 \"연결중\"이라고 표시되고, 더 이상 화면을 보여주지 않습니다. 콘솔을 보려면 어떻게 해야 하나요?", console["question"])
        self.assertIn("query-vnc", console["requiredPublicGuidance"])
        ha_case = next(item for item in payload["cases"] if item["caseKey"] == "COMMUNITY-177-KVM-HA-DEGRADED-001")
        self.assertIn("kvmhapervider", ha_case["question"])
        self.assertIn("mold-agent.service", ha_case["requiredPublicGuidance"])
        self.assertIn("kvmhapervider가 실제 값인지 확인", ha_case["forbiddenPublicClaims"])
        v2v_case = next(item for item in payload["cases"] if item["caseKey"] == "COMMUNITY-183-STANDALONE-KVM-V2V-001")
        self.assertIn("정상적으로 동작하지 않습니다", v2v_case["question"])
        self.assertIn("원격 ABLESTACK 호스트에서 인스턴스 가져오기", v2v_case["requiredPublicGuidance"])
        self.assertIn("문제가 더 이상 발생하지", v2v_case["forbiddenPublicClaims"])
        tcp_case = next(
            item for item in payload["cases"]
            if item["caseKey"] == "COMMUNITY-183-LIBVIRT-TCP-16509-FOLLOWUP-001"
        )
        self.assertIn("16509 포트를 개방", tcp_case["question"])
        self.assertIn("virtproxyd-tcp.socket", tcp_case["requiredPublicGuidance"])
        self.assertIn("도구 → 인스턴스 가져오기-내보내기", tcp_case["forbiddenPublicClaims"])

    def test_product_first_evidence_priority_is_stable(self) -> None:
        self.assertEqual((1, "ABLESTACK_DOCUMENTATION"), evidence_priority("SHARED_DOCS", "DOCUMENTATION"))
        self.assertEqual((2, "ABLESTACK_SOURCE_CODE"), evidence_priority("CLOUD_DIPLO", "SOURCE_CODE"))
        self.assertEqual(
            (3, "OFFICIAL_PLATFORM_DOCUMENTATION"),
            evidence_priority(CURATED_PLATFORM_PROFILE, "OFFICIAL_EXTERNAL_DOCUMENTATION"),
        )
        self.assertEqual(
            (4, "APPROVED_EXTERNAL_REFERENCE"),
            evidence_priority(CURATED_PLATFORM_PROFILE, "SUPPLEMENTAL_EXTERNAL_REFERENCE"),
        )

    def test_symptom_section_contains_only_user_observed_behavior(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "summary": "콘솔 창은 열리지만 연결중에서 멈추는 경우 브라우저 연결 문제일 가능성이 있습니다.",
                "observedFacts": [
                    "Mold에서 가상머신 콘솔 창은 표시되지만 연결중 상태에서 더 진행되지 않습니다.",
                    "Mold의 기본 noVNC 뷰어는 Console Proxy VM을 통해 VNC 포트로 연결을 중계합니다.",
                    "현재 릴리스는 WebSocket 연결 요청을 처리하며 세션 검증 실패 시 연결을 끊습니다.",
                    "실제 WebSocket 응답 또는 관련 로그는 제공되지 않았습니다.",
                ],
                "diagnoses": [{"title": "QEMU 프로세스 내부의 VNC 통신 소켓이 이전 연결을 정리하지 못했습니다."}],
                "recommendedActions": ["가상머신 상태를 확인한 뒤 라이브 마이그레이션을 실행합니다."],
                "unknowns": ["여러 가상머신에서 같은 현상이 발생하는지 확인이 필요합니다."],
                "currentAssessment": "CURRENT_RUNTIME_ISSUE",
                "previewAssessment": "NOT_APPLICABLE",
                "previewGuidance": None,
            },
            "citations": [],
        }
        answer = format_knowledge_base(result) or ""
        symptom = answer.split("### 증상", 1)[1].split("### 원인", 1)[0]
        cause = answer.split("### 원인", 1)[1].split("### 해결 방법", 1)[0]
        self.assertIn("콘솔 창은 표시되지만 연결중 상태에서 더 진행되지 않습니다", symptom)
        for forbidden in ("가능성", "noVNC", "Console Proxy", "WebSocket", "로그는 제공", "확인해야"):
            self.assertNotIn(forbidden, symptom)
        self.assertIn("가상머신 실행 프로그램(QEMU)", cause)
        self.assertNotIn("라이브 마이그레이션", cause)

    def test_kb_does_not_turn_unverified_selected_recommendation_into_a_cause(self):
        kb = format_knowledge_base({'state': 'ANSWERED', 'recommendationOnly': True, 'report': {
            'observedFacts': ['Windows 11 설치 중 요구 사항 미충족 오류가 표시됩니다.'],
            'diagnoses': ['Windows 11 VM의 TPM 2.0 설정이 활성화되지 않았습니다.'],
            'recommendedActions': ['TPM Version 2.0을 선택합니다.'],
            'unknowns': ['설치 결과 확인이 필요합니다.']}})
        self.assertIn('### 확인 및 조치 제안', kb)
        self.assertIn('답변 선택 자체는 실제 원인이나 조치 후 결과를 확인한 근거가 아닙니다', kb)
        self.assertIn('TPM Version 2.0을 선택', kb)
        self.assertNotIn('활성화되지 않았습니다', kb)

    def test_shutdown_and_failed_boot_observations_are_not_dropped_from_kb(self):
        for observation in (
            '3노드의 SCVM이 GRUB 화면에서 계속 셧다운됩니다.',
            'SCVM이 정상적으로 실행되지 않고 종료되는 현상입니다.',
            'SCVM의 전원이 꺼지는 현상이 발생했습니다.',
            'SCVM이 부팅되지 않습니다.',
            'SCVM 전원 꺼짐 현상을 확인했습니다.',
        ):
            with self.subTest(observation=observation):
                kb = format_knowledge_base({'state': 'ANSWERED', 'report': {
                    'observedFacts': [observation, '장치 호환 문제일 가능성이 있어 확인해야 합니다.'],
                    'diagnoses': ['장치 표시 변경 후 정상 부팅 확인'],
                    'recommendedActions': ["device='disk' 변경 결과 확인"], 'unknowns': []}})
                symptom = kb.split('### 증상', 1)[1].split('### 원인', 1)[0]
                self.assertIn(observation, symptom)
                self.assertNotIn('확인된 증상 정보가 없습니다', symptom)
                self.assertNotIn('가능성', symptom)

    def test_log_artifact_finding_is_shown_in_cause_without_internal_identifier(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "summary": "콘솔이 연결중에서 멈춥니다.",
                "observedFacts": ["Mold 가상머신 콘솔이 연결중에서 멈췄습니다."],
                "diagnoses": [{"title": "이전 VNC 연결이 정리되지 않았을 수 있습니다."}],
                "recommendedActions": ["읽기 전용 상태 명령을 확인합니다."],
                "unknowns": [],
                "artifactEvidence": [{
                    "artifactId": "internal-artifact-id",
                    "finding": "첨부 로그에서 이전 VNC 세션이 still_open 상태이고 새 연결은 waiting 상태입니다.",
                    "region": "mold-console.log:2-4",
                }],
                "currentAssessment": "CURRENT_RUNTIME_ISSUE",
                "previewAssessment": "NOT_APPLICABLE",
                "previewGuidance": None,
            },
            "citations": [],
        }
        answer = format_knowledge_base(result) or ""
        cause = answer.split("### 원인", 1)[1].split("### 해결 방법", 1)[0]
        self.assertIn("still_open", cause)
        self.assertIn("waiting", cause)
        self.assertNotIn("internal-artifact-id", answer)
        self.assertNotIn("mold-console.log:2-4", answer)

    def test_noncausal_image_finding_is_shown_only_in_considerations(self) -> None:
        result = {
            "state": "ANSWERED",
            "report": {
                "summary": "콘솔이 연결중에서 멈춥니다.",
                "observedFacts": ["Mold 가상머신 콘솔이 연결중에서 멈췄습니다."],
                "diagnoses": [{"title": "이전 VNC 연결이 정리되지 않았을 수 있습니다."}],
                "recommendedActions": ["읽기 전용 상태 명령을 확인합니다."],
                "unknowns": [],
                "artifactEvidence": [{
                    "artifactId": "image-artifact-id",
                    "finding": "첨부 이미지는 콘솔 화면이 아니라 답변 품질 검증 슬라이드입니다.",
                    "region": "all",
                }],
                "currentAssessment": "CURRENT_RUNTIME_ISSUE",
                "previewAssessment": "NOT_APPLICABLE",
                "previewGuidance": None,
            },
            "citations": [],
        }
        answer = format_knowledge_base(result) or ""
        symptom = answer.split("### 증상", 1)[1].split("### 원인", 1)[0]
        cause = answer.split("### 원인", 1)[1].split("### 해결 방법", 1)[0]
        considerations = answer.split("### 추가 고려사항", 1)[1].split("### 적용 버전", 1)[0]
        self.assertNotIn("품질 검증 슬라이드", symptom)
        self.assertNotIn("품질 검증 슬라이드", cause)
        self.assertIn("품질 검증 슬라이드", considerations)

    def test_abstained_answer_still_asks_for_information_in_a_friendly_voice(self) -> None:
        answer = format_public_answer({"state": "ABSTAINED", "plan": {"questionsNeeded": []}}) or ""
        self.assertIn("확인을 도와드리겠습니다", answer)
        self.assertIn("ABLESTACK Diplo 버전", answer)
        self.assertIn("맥락을 유지", answer)
        self.assertNotIn("###", answer)

        knowledge = format_knowledge_base({"state": "ABSTAINED", "plan": {"questionsNeeded": []}}) or ""
        self.assertIn("### 증상", knowledge)
        self.assertIn("### 원인", knowledge)
        self.assertIn("현재 정보만으로는 원인을 확정할 수 없습니다", knowledge)
        self.assertIn("### 적용 버전", knowledge)


if __name__ == "__main__":
    unittest.main()
