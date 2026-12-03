import unittest
from app.platform_references import curated_platform_results
from app.versioned_assist import feature_source_terms, relevant_results, select_context_results, expand_retrieval_question

QUESTION='VM QCOW2 스냅샷 삭제 오류입니다. qemu-img snapshot -d가 실패하고 snapshot -l 출력은 비어 있습니다. 공식 정리 절차나 패치를 요청합니다.'


class SnapshotDeleteEvidenceTests(unittest.TestCase):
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
