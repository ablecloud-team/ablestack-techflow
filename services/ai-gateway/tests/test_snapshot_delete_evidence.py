import unittest
from app.platform_references import curated_platform_results
from app.versioned_assist import feature_source_terms, relevant_results, select_context_results, expand_retrieval_question
from app.conversation import build_conversation_question, build_progression_retry_question
from app.snapshot_evidence import snapshot_diagnostic_lines, snapshot_followup_digest

QUESTION='VM QCOW2 스냅샷 삭제 오류입니다. qemu-img snapshot -d가 실패하고 snapshot -l 출력은 비어 있습니다. 공식 정리 절차나 패치를 요청합니다.'


class SnapshotDeleteEvidenceTests(unittest.TestCase):
    def test_force_metadata_followup_preserves_same_incident_not_another_hypervisor(self):
        for current in ('스냅샷이 없으면 DB에서 삭제해도 되나요?', '스냅샷 강제 정리 방법을 알려주세요.'):
            wrapped='[최초 질문]\n'+QUESTION+'\n\n[참여자의 최신 추가 정보 또는 질문]\n'+current
            self.assertIn('LibvirtDeleteVMSnapshotCommandWrapper',feature_source_terms(wrapped))
            self.assertNotIn('deleteSnapshotFile',feature_source_terms(current))
        wrapped='[최초 질문]\n'+QUESTION+'\n\n[참여자의 최신 추가 정보 또는 질문]\nXenServer 스냅샷 강제 삭제 방법은?'
        self.assertNotIn('deleteSnapshotFile',feature_source_terms(wrapped))

    def test_middle_commands_and_distinct_jobs_survive_version_followup_and_byte_limit(self):
        started='INFO (logid:job-new) Deleting snapshot (name=snap-new, path=/test/image@snap-new, storage type=SharedMountPoint)'
        failed_a='WARN (logid:job-a) Process for command [/usr/bin/qemu-img snapshot -d snap-a /test/image] encountered the error: [1].'
        failed_b='WARN (logid:job-b) Process for command [/usr/bin/qemu-img snapshot -d snap-b /test/image] encountered the error: [1].'
        raw=('HEALTH_OK\n'*200)+started+'\n'+failed_a+'\n'+failed_b+'\n'+failed_a+'\n'+('HEALTH_OK\n'*200)
        turns=[{'postNumber':1,'sourcePostId':'1','role':'REQUESTER','content':QUESTION+' 설명'*600},
               {'postNumber':2,'sourcePostId':'2','role':'ASSISTANT','content':'이전 안내 '*1000},
               {'postNumber':3,'sourcePostId':'3','role':'REQUESTER','content':raw}]
        incoming={'postId':'4','postNumber':4,'turnRole':'REQUESTER','question':'diplo 버전 = agent-4.21.0.0-example'}
        for build in (build_conversation_question,build_progression_retry_question):
            prompt=build('VM 스냅샷 삭제 오류',turns,incoming)
            final=expand_retrieval_question(prompt)
            self.assertLessEqual(len(prompt),4000)
            self.assertLessEqual(len(final.encode()),4000)
            for line in (started,failed_a,failed_b):
                self.assertIn(line,final)
            self.assertIn(incoming['question'],final)
            self.assertIn('원문 발췌',final)
            self.assertLess(final.index(failed_a),final.index('[직전 TechFlow 답변]'))

    def test_diagnostic_excerpt_keeps_complete_identifiers_and_deduplicates_retries(self):
        lines=['WARN (logid:a) command [/usr/bin/qemu-img snapshot -d a /test/A] encountered the error: [1].',
               'WARN (logid:b) command [/usr/bin/qemu-img snapshot -d b /test/B] encountered the error: [1].']
        result=snapshot_diagnostic_lines('\n'.join(lines+lines),1000)
        self.assertEqual('\n'.join(lines),result)
        other_outcome=lines[0].replace('(logid:a)', '(logid:c)').replace('[1].', '[2].')
        self.assertEqual('\n'.join(lines+[other_outcome]),snapshot_diagnostic_lines('\n'.join(lines+[other_outcome]),1000))
        small=snapshot_diagnostic_lines('\n'.join(lines),len(lines[0]))
        self.assertEqual(lines[0],small)  # Never crop a target/name/ID to fit.
        self.assertEqual('',snapshot_diagnostic_lines('x'*2000,1000))

    def test_new_topic_and_ai_only_commands_do_not_inject_old_diagnostic_digest(self):
        log='WARN (logid:a) command [/usr/bin/qemu-img snapshot -d a /test/A] encountered the error: [1].'
        rows=[{'role':'REQUESTER','content':QUESTION},
              {'role':'ASSISTANT','content':log},
              {'role':'REQUESTER','content':'diplo 버전 = agent-4.21.0.0-example'}]
        self.assertEqual('',snapshot_followup_digest(rows))
        rows[1]['role']='REQUESTER'
        rows[-1]['content']='Ubuntu에 qemu-guest-agent를 설치하는 방법은?'
        self.assertEqual('',snapshot_followup_digest(rows))

    def test_recovery_reference_distinguishes_vm_state_force_api_and_database_dependencies(self):
        refs=curated_platform_results(QUESTION)
        content='\n'.join(row['content'] for row in refs)
        for term in ('빈 문자열','null','마지막 grep','조회 자체의 성공','vmsnapshotid',
                     'force 옵션이 없다','VM 자체','Stopped/Running','expungeVirtualMachine',
                     'vm_snapshots','vm_snapshot_details','parent/current','사용량 이벤트','기술지원센터'):
            self.assertIn(term,content)

    def test_delete_route_does_not_expand_to_fsfreeze_or_console(self):
        terms=feature_source_terms(QUESTION)
        self.assertIn('KVMStorageProcessor',terms)
        self.assertIn('StorageVMSnapshotStrategy',terms)
        self.assertNotIn('guest-fsfreeze-freeze',terms)
        self.assertNotIn('console proxy',terms)

    def test_released_delete_sources_outrank_freeze_and_console(self):
        rows=[{'path':'ConsoleAccessManagerImpl.java','content':'VM snapshot console'},
              {'path':'qemu-ga-ref.html','content':'QCOW2 guest-fsfreeze-freeze snapshot'},
              {'path':'KVMStorageProcessor.java','content':'deleteSnapshot deleteSnapshotFile SharedMountPoint'},
              {'path':'StorageVMSnapshotStrategy.java','content':'deleteDiskSnapshot deleteSnapshot'}]
        ranked=relevant_results(QUESTION,rows)
        self.assertEqual(rows[2]['path'],ranked[0]['path'])
        self.assertNotIn(rows[0],ranked)
        self.assertNotIn(rows[1],ranked)
        selected=select_context_results(QUESTION,{'CLOUD_DIPLO':rows,
            'CURATED_PLATFORM_REFERENCE':curated_platform_results(QUESTION)})
        self.assertTrue(any('KVMStorageProcessor' in row['path'] for row in selected))

    def test_version_only_reply_keeps_delete_incident(self):
        wrapped=('[최초 질문]\n'+QUESTION+'\n\n[참여자의 최신 추가 정보 또는 질문]\n'
                 'TechFlow-Assistant\ndiplo 버전 = agent-4.21.0.0-Mold.Diplo.example\n\n'
                 '[직전 TechFlow 답변]\n버전을 알려주세요.')
        self.assertIn('KVMStorageProcessor',feature_source_terms(wrapped))

    def test_substantive_new_topic_does_not_inherit_old_deletion(self):
        for current in ('Ubuntu에 qemu-guest-agent를 설치하는 방법은?',
                        'VM 콘솔 화면이 안 보입니다.', 'Nginx 부하분산 방법은?'):
            wrapped='[최초 질문]\n'+QUESTION+'\n\n[참여자의 최신 추가 정보 또는 질문]\n'+current
            self.assertNotIn('deleteSnapshotFile',feature_source_terms(wrapped))

    def test_create_freeze_and_other_hypervisors_keep_existing_routes(self):
        for question in ('QCOW2 스냅샷 생성 방법', 'VM guest-fsfreeze-freeze /mnt Permission denied',
                         'XenServer 스냅샷 삭제 오류', 'Diplo version = 4.21.0.0'):
            self.assertNotIn('deleteSnapshotFile',feature_source_terms(question))
        self.assertIn('guest-fsfreeze-freeze',feature_source_terms('VM guest-fsfreeze-freeze /mnt Permission denied'))

    def test_reference_preserves_safety_and_installed_build_limits(self):
        ref=next(row for row in curated_platform_results(QUESTION) if '공식 정리 절차' in row['symbol'])
        self.assertEqual('VERIFIED_PRODUCT_SOURCE',ref['sourceKind'])
        for term in ('코드1만으로','외부 스냅샷','설치된 이전 에이전트','일반화하지',
                     '다시 요구하지','기술지원센터','DB DELETE/UPDATE','잠금 우회','해결 증거'):
            self.assertIn(term,ref['content'])

    def test_reference_does_not_match_routine_creation_or_unrelated_delete(self):
        for question in ('QCOW2 snapshot 생성 방법', '게스트 파일 삭제 오류'):
            self.assertFalse(any('공식 정리 절차' in row['symbol'] for row in curated_platform_results(question)))

    def test_expansion_keeps_byte_boundary(self):
        expanded=expand_retrieval_question(QUESTION+' 한글'*5000)
        self.assertLessEqual(len(expanded.encode('utf-8')),4000)
        self.assertIn('deleteSnapshotFile',expanded)
