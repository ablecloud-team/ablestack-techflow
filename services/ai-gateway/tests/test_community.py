from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from app.community import FlarumClient, FlarumResourceNotFound, conversationalize_answer, format_draft, profiles_for_tags
from app.versioned_assist import format_knowledge_base
from app.config import Settings
from app.provider import ComprehensiveResponsesResult, ContextChunk, MockResponsesAdapter
from app.main import _available_conversation_artifact_ids, _resolution_administrator_ids, create_app
from app.store import KB_SOLUTION_CONFIRMED_EVENT, MemoryStore, NotFoundError


HEADERS = {"X-Correlation-Id": "community-test-0001", "Idempotency-Key": "community-test-idempotency-0001"}


class FakeResponse:
    def __init__(self, payload: dict) -> None:
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self) -> bytes:
        return json.dumps(self.payload).encode()


class CommunityTests(unittest.TestCase):
    def test_repeated_api_request_is_rewritten_before_publication_or_rejected(self):
        repeated = {'state': 'ANSWERED', 'summary': '같은 호스트의 VM별 차이를 확인합니다.',
                    'recommendedActions': ['이번에는 `createConsoleEndpoint` 응답과 `WebSocket` 코드를 각각 알려 주세요.'],
                    'unknowns': []}
        advanced = {'state': 'ANSWERED', 'summary': '공통 장애로 단정하지 않고 두 VM의 표시 정보를 비교합니다.',
                    'recommendedActions': [
                        '동일한 CubeOS 호스트에 ssh admin@<HOST>로 접속하고 sudo 권한으로 조회합니다.',
                        '해당 호스트에서 VM별로 다음을 확인합니다.\n```bash\nsudo virsh domdisplay <VM_DOMAIN> --type vnc\n```\n'
                        '정상 기준은 두 실행 중 VM의 VNC 표시 주소가 조회되는 것입니다. 조회 성공은 화면 연결 성공의 증명이 아닙니다.'],
                    'unknowns': []}
        for retry_succeeds in (True, False):
            with self.subTest(retry_succeeds=retry_succeeds):
                store = MemoryStore()
                flarum = FlarumClient('http://forum', 'https://forum', None, True)
                first = {'discussionId': '204', 'discussionUrl': 'https://community.ablecloud.io/d/204',
                         'authorId': '116', 'postAuthorId': '116', 'title': '콘솔 보기 불가',
                         'question': '신규 VM은 정상, 기존 VM은 연결중입니다. libvirtd 재시작도 동일합니다.',
                         'postId': '1', 'postNumber': 1}
                old = '정상 신규 VM과 실패 기존 VM의 createConsoleEndpoint 응답과 WebSocket 코드를 비교해 주세요.'
                case = store.create_community_case(first,
                    {'draftAnswer': old, 'answerState': 'ANSWERED', 'citations': []}, 'first-console', 'first-console-correlation')
                store.mark_community_auto_published(case['caseId'], old,
                    {'postId': '2', 'postUrl': 'https://community.ablecloud.io/d/204/2'}, 'first-console-publication')
                store.record_community_turn({**first, 'postId': '2', 'postNumber': 2,
                    'postAuthorId': '40', 'turnRole': 'ASSISTANT', 'question': old}, 'old-console', 'old-console-correlation')
                adapter = MockResponsesAdapter()
                reports = [repeated, advanced if retry_succeeds else repeated]
                generated = [ComprehensiveResponsesResult(report=dict(report), citations_used=(),
                    requested_model_id='mock', returned_model_id='mock', request_id=f'mock-{i}', response_id=f'mock-{i}')
                    for i, report in enumerate(reports)]
                chunk = ContextChunk('mock-console', 'D0', 'synthetic', 'main', '0'*40, 'console.txt', 'Synthetic console evidence')
                client = TestClient(create_app(Settings(community_auto_publish_enabled=True, community_publish_enabled=True,
                    flarum_api_key_file='/unused/key', flarum_assistant_user_id_file='/unused/assistant',
                    flarum_solution_selector_user_id_file='/unused/selector'), store,
                    responses_adapter=adapter, flarum_client_instance=flarum))
                with patch.object(flarum, 'post_is_visible', return_value=True), \
                        patch.object(flarum, 'visible_post_ids', return_value={'1','2','3','4'}), \
                        patch.object(flarum, 'publish_assistant_reply', return_value={
                            'postId':'4', 'postUrl':'https://community.ablecloud.io/d/204/4'}) as publication, \
                        patch('app.main.context_from_results', return_value=(chunk,)), \
                        patch.object(adapter, 'generate_comprehensive', side_effect=generated) as provider:
                    payload = {**first, 'postId': '3', 'postNumber': 3,
                               'question': '정상 신규 VM과 실패 기존 VM은 같은 호스트입니다.'}
                    response = client.post('/v1/community/cases', json=payload, headers=HEADERS)
                    self.assertEqual(2, provider.call_count)
                    self.assertIn('진행성 재작성 필수', provider.call_args_list[1].args[0].question)
                    if retry_succeeds:
                        self.assertEqual(201, response.status_code, response.text)
                        self.assertIn('virsh domdisplay', response.json()['data']['draftAnswer'])
                        self.assertNotIn('각각 알려 주세요', response.json()['data']['draftAnswer'])
                        again = client.post('/v1/community/cases', json=payload, headers=HEADERS)
                        self.assertEqual('4', again.json()['data']['publishedPostId'])
                        publication.assert_called_once()
                        self.assertEqual(2, provider.call_count)
                    else:
                        self.assertEqual(503, response.status_code, response.text)
                        self.assertEqual('COMMUNITY_RESPONSE_NOT_PROGRESSING', response.json()['detail']['code'])
                        publication.assert_not_called()

    def test_case204_bounded_journal_publishes_once_without_unnecessary_model_rewrite(self):
        store = MemoryStore()
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        answer = {'state': 'ANSWERED', 'report': {'summary': '모든 VM의 공통 콘솔 경로부터 확인합니다.',
            'recommendedActions': [
                'KVM 호스트에 ssh admin@<HOST>로 접속하고 관리자 권한으로 확인합니다.',
                "해당 호스트에서 sudo journalctl -u libvirtd.service --since '-15 min' --no-pager로 로그를 조회합니다. "
                '정상 기준은 VM 콘솔 표시 성공입니다. 토큰과 비밀번호는 마스킹합니다.'],
            'unknowns': []}, 'citations': []}
        payload = {'discussionId': '204', 'discussionUrl': 'https://community.ablecloud.io/d/204-konsol-bogi-bulga',
            'authorId': '116', 'postId': '560', 'postNumber': 1, 'postAuthorId': '116',
            'title': '콘솔 보기 불가', 'question': '모든 VM의 콘솔이 연결중에서 멈춥니다. libvirtd 재시작 후에도 동일합니다.'}
        client = TestClient(create_app(Settings(community_auto_publish_enabled=True, community_publish_enabled=True,
            flarum_api_key_file='/unused/key', flarum_assistant_user_id_file='/unused/assistant',
            flarum_solution_selector_user_id_file='/unused/selector'), store,
                                        flarum_client_instance=flarum))
        with patch.object(flarum, 'post_is_visible', return_value=True), \
                patch.object(flarum, 'visible_post_ids', return_value={'560','561'}), \
                patch.object(flarum, 'publish_assistant_reply', return_value={
                    'postId':'561','postUrl':'https://community.ablecloud.io/d/204/2'}) as publication, \
                patch('app.main.standalone_libvirt_tcp_result', return_value=answer), \
                patch('app.main.build_progression_retry_question', side_effect=AssertionError('false-positive rewrite')):
            response = client.post('/v1/community/cases', json=payload, headers=HEADERS)
            self.assertEqual(201, response.status_code, response.text)
            self.assertEqual('PUBLISHED', response.json()['data']['state'])
            self.assertIn("--since '-15 min'", response.json()['data']['draftAnswer'])
            again = client.post('/v1/community/cases', json=payload, headers=HEADERS)
            self.assertEqual('561', again.json()['data']['publishedPostId'])
            publication.assert_called_once()

    def test_live_resolution_authority_requires_matching_selection_and_admin_group(self):
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        discussion = {'data': {'id': '184', 'relationships': {
            'bestAnswerPost': {'data': {'id': '478'}}, 'bestAnswerUser': {'data': {'id': '12'}}}}}
        identity = {'data': {'id': '12', 'relationships': {'groups': {'data': [{'type': 'groups', 'id': '1'}]}}}}
        with patch.object(flarum, '_request', side_effect=[discussion, identity]):
            self.assertTrue(flarum.resolution_selected_by_administrator('184', '478', '12'))
        with patch.object(flarum, '_request', return_value=discussion) as request:
            self.assertFalse(flarum.resolution_selected_by_administrator('184', '479', '12'))
            self.assertEqual(1, request.call_count)
        identity['data']['relationships']['groups']['data'] = [{'type': 'groups', 'id': '5'}]
        with patch.object(flarum, '_request', side_effect=[discussion, identity]):
            self.assertFalse(flarum.resolution_selected_by_administrator('184', '478', '12'))
        with patch.object(flarum, '_request', side_effect=[discussion, {'data': {'id': '12'}}]):
            with self.assertRaises(RuntimeError):
                flarum.resolution_selected_by_administrator('184', '478', '12')

    def test_selected_answer_read_uses_current_markdown_and_rejects_hidden_or_foreign_source(self):
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        post = {'data': {'id': '478', 'attributes': {'contentType': 'comment', 'content': "변경 후 device='disk' 정상 부팅"},
                         'relationships': {'discussion': {'data': {'id': '184'}}}}}
        with patch.object(flarum, '_request', return_value=post):
            self.assertIn("device='disk'", flarum.visible_post_content('184', '478'))
            with self.assertRaises(RuntimeError):
                flarum.visible_post_content('185', '478')
            post['data']['attributes']['isHidden'] = True
            with self.assertRaises(RuntimeError):
                flarum.visible_post_content('184', '478')

    def test_selected_post_details_explicitly_requests_author_relationship(self):
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        def payload_for_path(path, **kwargs):
            relationships = {'discussion': {'data': {'type': 'discussions', 'id': '204'}}}
            if 'user' in path.split('include=', 1)[-1].split(','):
                relationships['user'] = {'data': {'type': 'users', 'id': '40'}}
            return {'data': {'id': '580', 'attributes': {'contentType': 'comment', 'content': 'AI 답변'},
                             'relationships': relationships}}
        with patch.object(flarum, '_request', side_effect=payload_for_path) as request:
            self.assertEqual('40', flarum.visible_post_details('204', '580')['authorUserId'])
            request.assert_called_once_with('/api/posts/580?include=discussion,user', as_solution_selector=True)

    def test_verified_admin_rechecks_old_review_required_event_without_erasing_its_audit(self):
        store = MemoryStore()
        first = {**self.payload(), 'postId': '100', 'postNumber': 1}
        case = store.create_community_case(first, {'draftAnswer': '답변', 'answerState': 'ANSWERED'}, 'admin-case', 'admin-case')
        resolution = {**first, 'bestAnswerPostId': '478', 'bestAnswerUserId': '12', 'resolutionOnly': True, 'responseRequested': False}
        old = store.sync_community_resolution(resolution, 'same-admin-resolution', 'old-admin')
        self.assertEqual('WAITING_RESOLUTION', old['conversationState'])
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        client = TestClient(create_app(Settings(), store, flarum_client_instance=flarum))
        with patch.object(flarum, 'resolution_selected_by_administrator', return_value=True):
            for _ in range(2):
                response = client.post('/v1/community/cases', headers={**HEADERS, 'Idempotency-Key': 'same-admin-resolution'}, json=resolution)
                self.assertEqual(201, response.status_code, response.text)
                self.assertEqual('RESOLVED', response.json()['data']['conversationState'])
        types = [e['eventType'] for e in store.list_community_case_events(case['caseId'], 20)]
        self.assertIn('RESOLUTION_REVIEW_REQUIRED', types)
        self.assertEqual(1, types.count('RESOLVED_BY_ADMINISTRATOR'))

    def test_authority_transport_failure_does_not_mark_resolution_complete(self):
        store = MemoryStore()
        first = {**self.payload(), 'postId': '100', 'postNumber': 1}
        store.create_community_case(first, {'draftAnswer': '답변', 'answerState': 'ANSWERED'}, 'admin-error', 'admin-error')
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        client = TestClient(create_app(Settings(), store, flarum_client_instance=flarum))
        with patch.object(flarum, 'resolution_selected_by_administrator', side_effect=RuntimeError('offline')):
            response = client.post('/v1/community/cases', headers=HEADERS, json={**first, 'resolutionOnly': True,
                'responseRequested': False, 'bestAnswerPostId': '478', 'bestAnswerUserId': '12'})
        self.assertEqual(503, response.status_code)
        self.assertNotEqual('RESOLVED', store.get_community_case_by_discussion('901')['conversationState'])

    def test_kb_synthesis_reads_edited_selected_answer_before_publication_and_selection(self):
        from app.conversation import build_knowledge_base_question
        store = MemoryStore()
        first = {**self.payload(), 'postId': '100', 'postNumber': 1}
        store.create_community_case(first, {'draftAnswer': '답변', 'answerState': 'ANSWERED'}, 'edited-first', 'edited-first')
        store.record_community_turn({**first, 'postId': '478', 'postNumber': 3, 'postAuthorId': '21',
            'turnRole': 'STAFF', 'question': '편집 전 자료 요청'}, 'edited-staff', 'edited-staff')
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        settings = Settings(community_auto_publish_enabled=True, community_publish_enabled=True,
            flarum_api_key_file='/unused/key', flarum_assistant_user_id_file='/unused/assistant',
            flarum_solution_selector_user_id_file='/unused/selector')
        client = TestClient(create_app(settings, store, flarum_client_instance=flarum))
        result = {'state': 'ANSWERED', 'report': {'summary': 'SCVM 부팅 오류',
            'observedFacts': ['SCVM 부팅 오류'], 'diagnoses': ['장치 호환 문제'],
            'recommendedActions': ["device='disk' 변경 후 정상 부팅 확인"], 'unknowns': [], 'artifactEvidence': []}}
        with patch.object(flarum, 'resolution_selected_by_administrator', return_value=True), \
                patch.object(flarum, 'visible_post_ids', return_value={'100', '478'}), \
                patch.object(flarum, 'visible_post_content', return_value="편집 후 device='disk' 안내"), \
                patch('app.main.build_knowledge_base_question', wraps=build_knowledge_base_question) as question, \
                patch('app.main.reinstall_reset_result', return_value=result), \
                patch.object(flarum, 'publish_assistant_reply', return_value={'postId': '600', 'postUrl': 'https://forum/d/901/6'}) as publish, \
                patch.object(flarum, 'select_solution', return_value={'postId': '600', 'selectedByUserId': '1'}) as select:
            response = client.post('/v1/community/cases', headers=HEADERS, json={**first, 'resolutionOnly': True,
                'responseRequested': False, 'bestAnswerPostId': '478', 'bestAnswerUserId': '12'})
        self.assertEqual(201, response.status_code, response.text)
        selected_turn = next(t for t in question.call_args.args[1] if t['sourcePostId'] == '478')
        self.assertEqual("편집 후 device='disk' 안내", selected_turn['content'])
        self.assertEqual('600', response.json()['data']['knowledgeBasePostId'])
        self.assertIsNotNone(response.json()['data']['knowledgeBaseSolutionSelectedAt'])
        publish.assert_called_once()
        select.assert_called_once_with('901', '600')

    def test_kb_resolution_route_keeps_selected_advice_unconfirmed(self):
        store = MemoryStore()
        initial = {**self.payload(), 'discussionId': '203', 'title': 'Windows 11 설치',
                   'question': 'Diplo 4.3에서 Windows 11 설치가 막힙니다.', 'postId': '553', 'postNumber': 1}
        store.create_community_case(initial, {'draftAnswer': '설정 확인', 'answerState': 'ANSWERED'}, 'win11-initial', 'win11-initial')
        store.record_community_turn({**initial, 'postId': '557', 'postNumber': 5, 'postAuthorId': '21',
            'turnRole': 'STAFF', 'question': 'TPM도 활성화해서 설치하세요.'}, 'win11-staff', 'win11-staff')
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        settings = Settings(community_auto_publish_enabled=True, community_publish_enabled=True,
            flarum_api_key_file='/unused/key', flarum_assistant_user_id_file='/unused/assistant',
            flarum_solution_selector_user_id_file='/unused/selector')
        client = TestClient(create_app(settings, store, flarum_client_instance=flarum))
        synthesis = {'state': 'ANSWERED', 'report': {
            'observedFacts': ['Windows 11 설치 오류가 표시됩니다.'],
            'diagnoses': ['TPM 2.0이 비활성화됐습니다.'], 'recommendedActions': ['TPM Version 2.0을 선택합니다.']}}
        with patch.object(flarum, 'resolution_selected_by_administrator', return_value=True), \
                patch.object(flarum, 'visible_post_ids', return_value={'553', '557'}), \
                patch.object(flarum, 'visible_post_content', return_value='TPM도 활성화해서 설치하세요.'), \
                patch('app.main.reinstall_reset_result', return_value=synthesis), \
                patch.object(flarum, 'publish_assistant_reply', return_value={'postId': '558', 'postUrl': 'https://forum/d/203/6'}) as publish, \
                patch.object(flarum, 'select_solution', return_value={'postId': '558', 'selectedByUserId': '1'}) as select:
            response = client.post('/v1/community/cases', headers=HEADERS, json={**initial,
                'discussionUrl': 'https://community.ablecloud.io/d/203', 'resolutionOnly': True, 'responseRequested': False,
                'bestAnswerPostId': '557', 'bestAnswerUserId': '12'})
        self.assertEqual(201, response.status_code, response.text)
        self.assertEqual('558', response.json()['data']['knowledgeBasePostId'])
        self.assertIn('### 확인 및 조치 제안', publish.call_args.args[1])
        self.assertNotIn('비활성화됐습니다', publish.call_args.args[1])
        select.assert_called_once_with('203', '558')

    def test_withdrawn_queued_source_does_not_generate_or_persist_a_case(self):
        store = MemoryStore()
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        client = TestClient(create_app(Settings(), store, flarum_client_instance=flarum))
        with patch.object(flarum, 'post_is_visible', return_value=False):
            response = client.post('/v1/community/cases', headers=HEADERS,
                                   json={**self.payload(), 'postId': '514', 'postNumber': 1})
        self.assertEqual(201, response.status_code, response.text)
        self.assertTrue(response.json()['data']['cancelled'])
        with self.assertRaises(NotFoundError):
            store.get_community_case_by_discussion('901')

    def test_visibility_transport_failure_retries_instead_of_cancelling(self):
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        client = TestClient(create_app(Settings(), MemoryStore(), flarum_client_instance=flarum))
        with patch.object(flarum, 'post_is_visible', side_effect=RuntimeError('temporary')):
            response = client.post('/v1/community/cases', headers=HEADERS,
                                   json={**self.payload(), 'postId': '514', 'postNumber': 1})
        self.assertEqual(503, response.status_code)

    def test_reset_goal_is_not_overridden_by_old_preservation_reply(self):
        store = MemoryStore()
        first = {**self.payload(), 'discussionId': '194', 'title': 'ABLESTACK VM 재설치',
                 'question': '공유 LUN을 초기화해 공 디스크 상태로 재설치하고 싶습니다. 보존 절차는 필요 없습니다.',
                 'postId': '517', 'postNumber': 3}
        case = store.create_community_case(first, {'draftAnswer': '기존 LUN 데이터를 보존하십시오.',
            'answerState': 'ANSWERED', 'citations': []}, 'reset-old', 'reset-old')
        store.mark_community_auto_published(case['caseId'], '기존 LUN 데이터를 보존하십시오.',
            {'postId': '518', 'postUrl': 'https://community.ablecloud.io/d/194/4'}, 'reset-old-pub')
        client = TestClient(create_app(Settings(), store))
        follow = client.post('/v1/community/cases', headers={**HEADERS, 'Idempotency-Key': 'reset-followup-519'}, json={
            **first, 'postId': '519', 'postNumber': 5,
            'question': '현재 공유 LUN이고 GFS의 ISCSI와 마운트를 해제했지만 VM을 정지하였는지 확인하지 않았음. 올바른 재설치 방법 안내.',
        })
        self.assertEqual(201, follow.status_code, follow.text)
        answer = follow.json()['data']['draftAnswer']
        self.assertIn('올바른 재설치 준비 순서가 아닙니다', answer)
        self.assertIn('공 디스크', answer)
        self.assertNotIn('기존 LUN 데이터를 보존하는 절차를 안내', answer)

    def test_hci_redeployment_followup_answers_procedure_without_provider(self):
        store = MemoryStore()
        first = {**self.payload(), 'discussionId': '200', 'title': 'CCVM 초기화, SCVM 초기화 방안',
                 'question': 'ABLESTACK HCI 3노드에서 CCVM, SCVM을 다시 구성하는 방법이 있나요?',
                 'postId': '544', 'postNumber': 1}
        case = store.create_community_case(first, {'draftAnswer': '오류 시각을 알려주세요.',
            'answerState': 'ABSTAINED'}, 'hci-redeploy-first', 'hci-redeploy-first')
        store.mark_community_auto_published(case['caseId'], '오류 시각을 알려주세요.',
            {'postId': '545', 'postUrl': 'https://community.ablecloud.io/d/200/2'}, 'hci-redeploy-old')
        client = TestClient(create_app(Settings(), store))
        response = client.post('/v1/community/cases', headers={**HEADERS, 'Idempotency-Key': 'hci-redeploy-followup'}, json={
            **first, 'postId': '546', 'postNumber': 3,
            'question': 'ABLESTACK 4.7.4 버전이며 클라우드센터와 스토리센터를 재배포하려고 합니다.',
        })
        self.assertEqual(201, response.status_code, response.text)
        data = response.json()['data']
        self.assertEqual('ANSWERED', data['answerState'])
        self.assertIn('스토리지센터VM 삭제', data['draftAnswer'])
        self.assertIn('python/vm/reset_cloud_center.py', {citation['path'] for citation in data['citations']})
        self.assertNotIn('오류 시각을 알려', data['draftAnswer'])

    def test_in_place_kb_correction_updates_its_existing_assistant_turn(self):
        store = MemoryStore()
        first = {**self.payload(), 'postId': '100', 'postNumber': 1}
        case = store.create_community_case(first, {'draftAnswer': '답변', 'answerState': 'ANSWERED'}, 'kb-old-case', 'kb-old-case')
        store.sync_community_resolution({**first, 'bestAnswerPostId': '200', 'bestAnswerUserId': first['authorId']}, 'kb-resolve', 'kb-resolve')
        pub = {'postId': '201', 'postUrl': 'https://community.ablecloud.io/d/901/3'}
        store.mark_community_knowledge_published(case['caseId'], '이전 KB', pub, 'kb-first')
        store.record_community_turn({**first, 'postId': '201', 'postNumber': 3, 'turnRole': 'ASSISTANT',
            'postAuthorId': '40', 'question': '이전 KB'}, 'kb-turn', 'kb-turn')
        revised = store.mark_community_knowledge_published(case['caseId'], '초기화 신규 설치 KB', pub, 'kb-correct')
        self.assertEqual('201', revised['knowledgeBasePostId'])
        self.assertEqual('초기화 신규 설치 KB', next(t['content'] for t in store.list_community_turns('901') if t['sourcePostId'] == '201'))
    def test_ccvm_security_request_is_answered_with_paths_and_correct_nfs_dependency(self):
        client = TestClient(create_app(Settings(), MemoryStore()))
        response = client.post('/v1/community/cases', headers=HEADERS, json={
            **self.payload(), 'discussionId': '196', 'title': 'Diplo 4.7.2 Mold 보안조치',
            'question': 'CCVM 보안조치: /var/lib/containers/storage/overlay/aedc/diff/etc/shadow 소유자가 없습니다. NFS nfsd가 없어 예외 가능한가요?',
        })
        self.assertEqual(201, response.status_code, response.text)
        self.assertIn('nfs-server.service', response.json()['data']['draftAnswer'])
        self.assertIn('/var/lib/containers/storage/overlay', response.json()['data']['draftAnswer'])

    def test_published_correction_replaces_stale_evidence_without_a_new_post(self):
        store = MemoryStore()
        case = store.create_community_case(self.payload(), {
            'draftAnswer': '이전 답변', 'answerState': 'ANSWERED',
            'citations': [{'path': 'ConsoleAccessManagerImpl.java'}],
            'evidenceLedger': {'citations': [{'path': 'ConsoleAccessManagerImpl.java'}]},
        }, 'evidence-first', 'evidence-first')
        pub = {'postId': '530', 'postUrl': 'https://community.ablecloud.io/d/196/2'}
        store.mark_community_auto_published(case['caseId'], '이전 답변', pub, 'evidence-publish')
        evidence = {'citations': [{'path': 'ccvm_bootstrap.sh'}], 'evidenceLedger': {'policy': 'PRODUCT_FIRST_EVIDENCE_V2'}}
        corrected = store.mark_community_auto_published(case['caseId'], '보완 답변', pub, 'evidence-correct', correction_evidence=evidence)
        self.assertEqual('530', corrected['publishedPostId'])
        self.assertEqual(1, corrected['draftVersion'])
        self.assertEqual(evidence['citations'], corrected['citations'])
        self.assertEqual(evidence['evidenceLedger'], corrected['evidenceLedger'])
        again = store.mark_community_auto_published(case['caseId'], '보완 답변', pub, 'evidence-correct', correction_evidence=evidence)
        self.assertEqual(corrected, again)
        revised = {**evidence, 'evidenceLedger': {'policy': 'PRODUCT_FIRST_EVIDENCE_V2', 'reviewed': True}}
        same_body = store.mark_community_auto_published(case['caseId'], '보완 답변', pub, 'evidence-only-correct', correction_evidence=revised)
        self.assertEqual(revised['evidenceLedger'], same_body['evidenceLedger'])

    def test_sync_account_followup_is_actionable_instead_of_abstaining(self):
        store = MemoryStore()
        client = TestClient(create_app(Settings(), store))
        base = {**self.payload(), 'discussionId': '197', 'title': 'Sync 계정 문의',
                'question': 'CubeOS sync 계정을 잠그거나 nologin으로 변경해도 되나요? sync:*:19820:0:99999:7::: 입니다.',
                'postId': '531', 'postNumber': 1}
        first = client.post('/v1/community/cases', headers=HEADERS, json=base)
        self.assertEqual(201, first.status_code, first.text)
        case = first.json()['data']
        store.mark_community_auto_published(UUID(case['caseId']), case['draftAnswer'],
            {'postId': '532', 'postUrl': 'https://community.ablecloud.io/d/197/2'}, 'sync-first-published')
        follow = client.post('/v1/community/cases', headers={**HEADERS, 'Idempotency-Key': 'sync-followup-533'},
            json={**base, 'postId': '533', 'postNumber': 3,
                  'question': 'ablecube-v4.7.2-260902.x86.64이며 취약한 비밀번호 암호화 알고리즘 항목에서 sync:*가 나옵니다.'})
        self.assertEqual(201, follow.status_code, follow.text)
        answer = follow.json()['data']['draftAnswer']
        self.assertIn('CubeOS', answer)
        self.assertIn('sudo usermod -L -s /sbin/nologin sync', answer)
        self.assertNotIn('Rocky Linux', answer)
        self.assertEqual('ANSWERED', follow.json()['data']['answerState'])
    def test_iscsi_reinstall_followup_does_not_switch_to_incident_log_request(self):
        store = MemoryStore()
        client = TestClient(create_app(Settings(), store))
        first = {**self.payload(), 'discussionId': '192', 'title': '초기 설치 재시도 전 iSCSI 분리',
                 'question': '초기 설치 중 CCVM 구성이 실패해 재설치 전에 iSCSI를 분리하고 싶습니다. 기존 데이터는 보존해야 합니다.',
                 'postId': '509', 'postNumber': 1}
        response = client.post('/v1/community/cases', headers=HEADERS, json=first)
        self.assertEqual(201, response.status_code, response.text)
        case = response.json()['data']
        store.mark_community_auto_published(UUID(case['caseId']), case['draftAnswer'],
            {'postId': '510', 'postUrl': 'https://community.ablecloud.io/d/192/2'}, 'iscsi-first-published')
        followup = client.post('/v1/community/cases', headers={**HEADERS, 'Idempotency-Key': 'iscsi-followup-511'},
            json={**first, 'postId': '511', 'postNumber': 3,
                  'question': 'Diplo v4.7.2이며 2026-10-01 16:30 ~ 17:30에 구성을 세 호스트에서 눌렀습니다. ccvm 상태 확인 명령을 알려주세요.'})
        self.assertEqual(201, followup.status_code, followup.text)
        answer = followup.json()['data']['draftAnswer']
        self.assertIn('--logout', answer)
        self.assertIn('domstate ccvm', answer)
        self.assertNotIn('journalctl', answer)

    def test_ccvm_connection_log_followup_is_answered_without_rejection(self):
        store = MemoryStore()
        first = {**self.payload(), 'discussionId': '191',
                 'discussionUrl': 'https://community.ablecloud.io/d/191',
                 'title': 'ABLESTACK VM 클라우드센터 연결실패',
                 'question': 'CCVM 배포 후 클라우드센터 연결이 되지 않습니다.',
                 'postId': '505', 'postNumber': 1, 'authorId': '51',
                 'postAuthorId': '51', 'turnRole': 'REQUESTER', 'responseRequested': True}
        case = store.create_community_case(first, {
            'draftAnswer': '콘솔 연결 코드를 확인하고 오류 본문을 요청합니다.',
            'answerState': 'ANSWERED', 'citations': []}, 'ccvm-first', 'ccvm-first')
        store.mark_community_auto_published(case['caseId'],
            '콘솔 연결 코드를 확인하고 오류 본문을 요청합니다.',
            {'postId': '506', 'postUrl': 'https://community.ablecloud.io/d/191/2'},
            'ccvm-first-published')
        followup = {**first, 'postId': '507', 'postNumber': 3,
                    'question': ('클라우드센터에 정상적으로 연결되지 않습니다. '
                                 'ccvmStatus.ccvm = true; statusResource: '
                                 '{"code":200,"val":{"active":"true"}}; '
                                 'step8 :: false')}
        client = TestClient(create_app(Settings(), store))
        response = client.post('/v1/community/cases',
            headers={**HEADERS, 'Idempotency-Key': 'ccvm-followup-507'}, json=followup)
        self.assertEqual(201, response.status_code, response.text)
        answer = response.json()['data']['draftAnswer']
        self.assertIn('ccvm-mngt', answer)
        self.assertIn('mold.service', answer)
        self.assertIn('HTTP GET', answer)
        self.assertNotIn('createConsoleEndpoint', answer)
        self.assertEqual('507', store.list_community_turns('191')[-1]['sourcePostId'])

    def test_memory_snapshot_followup_explains_storage_support(self):
        client = TestClient(create_app(Settings(), MemoryStore()))
        base = {**self.payload(), 'title':'VM 메모리 스냅샷', 'postId':'9011', 'postNumber':1,
                'question':'Failed to create vm snapshot: KVM does not support the type of snapshot requested'}
        first = client.post('/v1/community/cases', headers=HEADERS, json=base)
        self.assertEqual(201, first.status_code, first.text)
        follow = client.post('/v1/community/cases', headers={**HEADERS,'Idempotency-Key':'memory-followup-9012'},
                             json={**base,'postId':'9012','postNumber':2,
                                   'question':'메모리를 포함해서 VM 스냅샷을 생성하려고 합니다. 메모리 OFF는 정상이고 Agent는 8.2.0입니다.'})
        self.assertEqual(201, follow.status_code, follow.text)
        answer=follow.json()['data']['draftAnswer']
        self.assertIn('QCOW2',answer)
        self.assertIn('RBD',answer)
        self.assertIn('kvm.vmstoragesnapshot.enabled',answer)
        self.assertNotIn('끄고 다시 생성',answer)

    def test_visible_history_excludes_deleted_hidden_and_unapproved_posts(self):
        client = FlarumClient('http://forum', 'https://forum', None, True)
        payload = {'data': [
            {'id': '479', 'attributes': {'contentType':'comment'}},
            {'id': '480', 'attributes': {'contentType':'comment'}},
            {'id': '485', 'attributes': {'contentType':'comment', 'hiddenAt':'2026-09-23'}},
            {'id': '486', 'attributes': {'contentType':'comment', 'isHidden':True}},
            {'id': '487', 'attributes': {'contentType':'comment', 'isApproved':False}},
            {'id': '488', 'attributes': {'contentType':'comment'}}]}
        with patch.object(client, '_request', return_value=payload):
            self.assertEqual({'479','480','488'}, client.visible_post_ids('186'))
        with patch.object(client, '_request', side_effect=RuntimeError('offline')):
            with self.assertRaises(RuntimeError):
                client.visible_post_ids('186')

    def test_visible_history_paginates_without_losing_older_posts(self):
        client = FlarumClient('http://forum', 'https://forum', None, True)
        first = {'data':[{'id':str(i),'attributes':{'contentType':'comment'}} for i in range(1,51)]}
        second = {'data':[{'id':'51','attributes':{'contentType':'comment'}}]}
        with patch.object(client, '_request', side_effect=[first,second]) as request:
            self.assertEqual(51,len(client.visible_post_ids('186')))
            self.assertIn('page%5Boffset%5D=50',request.call_args.args[0])

    def payload(self) -> dict:
        return {
            "discussionId": "901", "discussionUrl": "https://community.ablecloud.io/d/901",
            "title": "VM 배포가 실패합니다", "question": "어떤 로그를 확인해야 하나요?",
            "authorId": "42", "tagSlugs": ["mold"], "artifactIds": [],
        }

    def test_tag_mapping_is_deterministic(self) -> None:
        self.assertEqual(["CLOUD_DIPLO", "SHARED_DOCS"], profiles_for_tags(["mold", "cube", "mold"]))
        self.assertEqual(["SHARED_DOCS"], profiles_for_tags(["unknown-tag"]))

    def test_format_draft_is_safe_public_projection(self) -> None:
        draft = format_draft({
            "state": "ANSWERED", "report": {"summary": "원인을 확인했습니다.", "observedFacts": ["오류가 있습니다."],
                "currentAssessment": "CURRENT_DEFECT", "previewAssessment": "PREVIEW_IMPROVED",
                "previewGuidance": "개선 검증이 진행 중입니다."},
            "citations": [{"repository": "ablecloud-team/ablestack-docs", "commit": "a" * 40,
                           "path": "docs/test.md", "startLine": 1, "endLine": 3}],
        })
        self.assertTrue(draft.startswith("원인을 확인했습니다."))
        self.assertNotIn("## ABLESTACK 트러블슈팅 가이드", draft)
        self.assertNotIn("### 적용 버전", draft)
        self.assertNotIn("github.com", draft)
        self.assertNotIn("docs/test.md", draft)
        self.assertNotIn("a" * 40, draft)

    def test_case_requires_approval_before_publish(self) -> None:
        client = TestClient(create_app(Settings(), MemoryStore()))
        created = client.post("/v1/community/cases", headers=HEADERS, json=self.payload())
        self.assertEqual(201, created.status_code)
        case = created.json()["data"]
        self.assertEqual("DRAFT_PENDING", case["state"])
        by_discussion = client.get("/v1/community/discussions/901/case", headers=HEADERS)
        self.assertEqual(case["caseId"], by_discussion.json()["data"]["caseId"])
        publish = client.post(
            f"/v1/community/cases/{case['caseId']}/publish",
            headers={**HEADERS, "Idempotency-Key": "community-publish-before-approval"},
            json={"requestedBy": "dhslove"},
        )
        self.assertEqual(409, publish.status_code)

    def test_attachment_processing_warning_does_not_modify_stored_question(self) -> None:
        store = MemoryStore()
        client = TestClient(create_app(Settings(), store))
        payload = {
            **self.payload(),
            "artifactWarnings": ["첨부자료가 본문에 있지만 분석 대상으로 가져오지 못했습니다."],
        }
        created = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "community-warning-original-question"},
            json=payload,
        )
        self.assertEqual(201, created.status_code)
        turns = store.list_community_turns("901")
        self.assertEqual(self.payload()["question"], turns[0]["content"])
        self.assertNotIn("[첨부 처리 안내]", turns[0]["content"])

    def test_standalone_kvm_v2v_case_uses_reviewed_baseline_before_provider(self) -> None:
        store = MemoryStore()
        client = TestClient(create_app(Settings(), store))
        payload = {
            **self.payload(),
            "discussionId": "183",
            "discussionUrl": "https://community.ablecloud.io/d/183",
            "title": "ABLESTACK Standalone에서 ABLESTACK HCI로 V2V",
            "question": (
                "Standalone KVM의 가상머신을 HCI로 V2V하려고 했지만 "
                "내장 툴이 정상적으로 동작하지 않습니다."
            ),
            "postId": "462",
            "postNumber": 3,
        }

        response = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "community-v2v-reviewed-baseline"},
            json=payload,
        )

        self.assertEqual(201, response.status_code, response.text)
        answer = response.json()["data"]["draftAnswer"]
        self.assertIn("원격 ABLESTACK 호스트에서 인스턴스 가져오기", answer)
        self.assertIn("sudo virsh list --all", answer)
        self.assertIn("nc -vz <STANDALONE_HOST> 16509", answer)
        self.assertNotIn("문제가 더 이상 발생하지", answer)

    def test_libvirt_16509_followup_does_not_repeat_initial_v2v_baseline(self) -> None:
        store = MemoryStore()
        first = {
            **self.payload(),
            "discussionId": "183",
            "discussionUrl": "https://community.ablecloud.io/d/183",
            "title": "ABLESTACK Standalone에서 ABLESTACK HCI로 V2V",
            "question": "Standalone KVM의 가상머신을 HCI로 V2V하는 방법을 알려주세요.",
            "postId": "460", "postNumber": 1, "postAuthorId": "46",
        }
        case = store.create_community_case(
            first,
            {"draftAnswer": "초기 V2V 안내", "answerState": "ANSWERED", "citations": []},
            "v2v-followup-first", "v2v-followup-first-correlation",
        )
        store.mark_community_auto_published(
            case["caseId"], "초기 V2V 안내",
            {"postId": "463", "postUrl": "https://community.ablecloud.io/d/183/463"},
            "v2v-followup-published",
        )
        store.record_community_turn(
            {
                "discussionId": "183", "postId": "463", "postNumber": 4,
                "postAuthorId": "40", "authorId": "46", "turnRole": "ASSISTANT",
                "question": "초기 V2V 안내", "artifactIds": [],
            },
            "v2v-followup-assistant", "v2v-followup-assistant-correlation",
        )
        client = TestClient(create_app(Settings(), store))

        response = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "community-v2v-16509-followup"},
            json={
                **first,
                "question": "아니요. Standalone에서 16509 포트를 개방하는 방법을 알려주세요.",
                "postId": "468", "postNumber": 7,
            },
        )

        self.assertEqual(201, response.status_code, response.text)
        answer = response.json()["data"]["draftAnswer"]
        self.assertIn("libvirtd-tcp.socket", answer)
        self.assertIn("virtproxyd-tcp.socket", answer)
        self.assertIn("<HCI_MGMT_IP>/32", answer)
        self.assertNotIn("인스턴스 가져오기-내보내기", answer)
        self.assertNotIn("qemu-img --version", answer)

    def test_staff_reply_is_recorded_without_creating_an_ai_draft(self) -> None:
        store = MemoryStore()
        client = TestClient(create_app(Settings(), store))
        created = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "community-staff-silence-first"},
            json={**self.payload(), "postId": "100", "postNumber": 1},
        )
        self.assertEqual(201, created.status_code, created.text)
        case = created.json()["data"]

        response = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "community-staff-silence-second"},
            json={
                **self.payload(),
                "question": "관리자가 질문자에게 직접 안내했습니다.",
                "postId": "101", "postNumber": 2, "postAuthorId": "7",
                "turnRole": "STAFF", "responseRequested": False,
                "responseReason": "STAFF_RECORDED",
            },
        )

        self.assertEqual(201, response.status_code, response.text)
        result = response.json()["data"]
        self.assertEqual(1, result["draftVersion"])
        self.assertEqual("101", result["lastSeenPostId"])
        self.assertTrue(result["turnCreated"])
        self.assertEqual(["100", "101"], [item["sourcePostId"] for item in store.list_community_turns("901")])
        events = store.list_community_case_events(UUID(case["caseId"]), 10)
        recorded = next(item for item in events if item["eventType"] == "TURN_RECORDED")
        self.assertEqual("STAFF_RECORDED", recorded["details"]["responseReason"])

    def test_legacy_flow_infers_staff_suppression_reason(self) -> None:
        store = MemoryStore()
        first = {
            **self.payload(), "postId": "100", "postNumber": 1,
            "postAuthorId": "42", "turnRole": "REQUESTER", "responseRequested": True,
        }
        case = store.create_community_case(
            first,
            {"draftAnswer": "초기 답변", "answerState": "ANSWERED", "citations": []},
            "community-legacy-reason-first", "community-legacy-reason-correlation",
        )
        client = TestClient(create_app(Settings(), store))

        response = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "community-legacy-reason-staff"},
            json={
                **self.payload(), "question": "관리자가 직접 답변했습니다.",
                "postId": "101", "postNumber": 2, "postAuthorId": "7",
                "turnRole": "STAFF", "responseRequested": False,
            },
        )

        self.assertEqual(201, response.status_code, response.text)
        events = store.list_community_case_events(case["caseId"], 10)
        recorded = next(item for item in events if item["eventType"] == "TURN_RECORDED")
        self.assertEqual("STAFF_RECORDED", recorded["details"]["responseReason"])

    def test_edited_answer_can_be_approved_but_disabled_publish_fails_closed(self) -> None:
        client = TestClient(create_app(Settings(), MemoryStore()))
        case = client.post("/v1/community/cases", headers=HEADERS, json=self.payload()).json()["data"]
        approved = client.post(
            f"/v1/community/cases/{case['caseId']}/decision",
            headers={**HEADERS, "Idempotency-Key": "community-approve-idempotency-0001"},
            json={"decision": "APPROVE", "reviewer": "dhslove", "expectedDraftVersion": 1,
                  "editedAnswer": "담당자가 검토한 답변입니다.", "note": "test"},
        )
        self.assertEqual("APPROVED", approved.json()["data"]["state"])
        publish = client.post(
            f"/v1/community/cases/{case['caseId']}/publish",
            headers={**HEADERS, "Idempotency-Key": "community-publish-idempotency-0001"},
            json={"requestedBy": "dhslove"},
        )
        self.assertEqual(400, publish.status_code)

    def test_empty_visual_flow_edit_uses_existing_draft(self) -> None:
        store = MemoryStore()
        case = store.create_community_case(
            self.payload(),
            {"draftAnswer": "기존 AI 답변 초안", "answerState": "ANSWERED", "citations": []},
            "community-empty-edit-case-0001",
            "community-empty-edit-correlation",
        )
        client = TestClient(create_app(Settings(), store))
        approved = client.post(
            f"/v1/community/cases/{case['caseId']}/decision",
            headers={**HEADERS, "Idempotency-Key": "community-approve-empty-edit-0001"},
            json={"decision": "APPROVE", "reviewer": "chat:ceo", "expectedDraftVersion": 1,
                  "editedAnswer": "", "note": "visual flow optional field"},
        )
        self.assertEqual(200, approved.status_code)
        self.assertEqual("APPROVED", approved.json()["data"]["state"])
        self.assertEqual(case["draftAnswer"], approved.json()["data"]["draftAnswer"])
        retried = client.post(
            f"/v1/community/cases/{case['caseId']}/decision",
            headers={**HEADERS, "Idempotency-Key": "community-approve-empty-edit-retry-0001"},
            json={"decision": "APPROVE", "reviewer": "chat:ceo", "expectedDraftVersion": 1,
                  "editedAnswer": "", "note": "publish retry"},
        )
        self.assertEqual(200, retried.status_code)
        self.assertEqual(1, retried.json()["data"]["approvalVersion"])

    def test_rejected_case_cannot_publish(self) -> None:
        client = TestClient(create_app(Settings(), MemoryStore()))
        case = client.post("/v1/community/cases", headers=HEADERS, json=self.payload()).json()["data"]
        rejected = client.post(
            f"/v1/community/cases/{case['caseId']}/decision",
            headers={**HEADERS, "Idempotency-Key": "community-reject-idempotency-0001"},
            json={"decision": "REJECT", "reviewer": "dhslove", "expectedDraftVersion": 1, "note": "unsafe"},
        )
        self.assertEqual("REJECTED", rejected.json()["data"]["state"])

    def test_already_published_case_is_returned_without_reposting(self) -> None:
        store = MemoryStore()
        client = TestClient(create_app(Settings(), store))
        case = client.post("/v1/community/cases", headers=HEADERS, json=self.payload()).json()["data"]
        client.post(
            f"/v1/community/cases/{case['caseId']}/decision",
            headers={**HEADERS, "Idempotency-Key": "community-approve-replay-test"},
            json={"decision": "APPROVE", "reviewer": "dhslove", "expectedDraftVersion": 1,
                  "editedAnswer": "검토된 답변", "note": "test"},
        )
        store.mark_community_published(
            UUID(case["caseId"]),
            {"postId": "311", "postUrl": "https://community.ablecloud.io/d/142/311"},
            "community-published-replay-test",
        )
        repeated = client.post(
            f"/v1/community/cases/{case['caseId']}/publish",
            headers={**HEADERS, "Idempotency-Key": "community-publish-replay-test"},
            json={"requestedBy": "dhslove"},
        )
        self.assertEqual(200, repeated.status_code)
        self.assertEqual("311", repeated.json()["data"]["publishedPostId"])

    def test_flarum_publish_reuses_marker(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            key_file.write_text("a" * 40)
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), True
            )
            with patch("urllib.request.urlopen", return_value=FakeResponse({
                "data": [{"id": "77", "attributes": {"contentHtml": "<!-- marker -->"}}]
            })) as opened:
                result = client.publish_reply("901", "answer", "<!-- marker -->")
            self.assertTrue(result["reused"])
            self.assertTrue(result["postUrl"].startswith("https://community.ablecloud.io/"))
            self.assertEqual(1, opened.call_count)

    def test_flarum_idempotency_marker_is_not_visible_text(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            assistant_file = Path(directory) / "assistant"
            key_file.write_text("a" * 40)
            assistant_file.write_text("40")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), True,
                str(assistant_file), False,
            )
            marker = "<!-- techflow-answer:case:v1 -->"
            responses = [
                FakeResponse({"data": []}),
                FakeResponse({"data": {"id": "78", "attributes": {"isApproved": True}}}),
            ]
            with patch("urllib.request.urlopen", side_effect=responses) as opened:
                client.publish_assistant_reply("901", "친절한 답변입니다.", marker)
            posted = json.loads(opened.call_args_list[1].args[0].data.decode("utf-8"))
            content = posted["data"]["attributes"]["content"]
            self.assertNotIn(marker, content)
            self.assertIn("/_techflow/", content)
            self.assertIn("\u200b", content)

    def test_legacy_sectioned_draft_becomes_a_friendly_reply(self) -> None:
        answer = conversationalize_answer(
            "### 증상\n- 콘솔이 연결중에서 멈춥니다.\n\n"
            "### 원인\n- 이전 VNC 연결이 남아 있을 수 있습니다.\n\n"
            "### 해결 방법\n- 먼저 라이브 마이그레이션을 실행합니다.\n\n"
            "### 추가로 필요한 정보\n- 조치 결과를 알려주세요."
        )
        self.assertTrue(answer.startswith("말씀해 주신 현상을 확인해 보겠습니다."))
        self.assertIn("먼저 다음 해결 방법을 적용해 보세요.", answer)
        self.assertLess(answer.index("먼저 다음 해결 방법"), answer.index("이 방법을 먼저 권장하는 이유"))
        self.assertIn("위 조치로 해결되지 않으면 아래 결과를 알려주세요.", answer)
        self.assertNotIn("###", answer)

    def test_assistant_reply_is_automatically_made_public(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            user_file = Path(directory) / "assistant-user-id"
            selector_file = Path(directory) / "solution-selector-user-id"
            key_file.write_text("a" * 40, encoding="utf-8")
            user_file.write_text("40", encoding="utf-8")
            selector_file.write_text("1", encoding="utf-8")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), True,
                str(user_file), False, str(selector_file),
            )
            responses = [
                FakeResponse({"data": []}),
                FakeResponse({"data": {"id": "89", "attributes": {"isApproved": False}}}),
                FakeResponse({"data": {"id": "89", "attributes": {"isApproved": True}}}),
            ]
            with patch("urllib.request.urlopen", side_effect=responses) as opened:
                result = client.publish_assistant_reply("901", "친절한 답변", "<!-- answer -->")
            self.assertTrue(result["isApproved"])
            self.assertEqual("https://community.ablecloud.io/d/901/89", result["postUrl"])
            self.assertEqual("PATCH", opened.call_args_list[2].args[0].method)
            self.assertEqual(
                "Token " + "a" * 40 + "; userId=1",
                opened.call_args_list[2].args[0].headers["Authorization"],
            )

    def test_knowledge_base_post_is_selected_and_verified_as_solution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            selector_file = Path(directory) / "solution-selector-user-id"
            key_file.write_text("a" * 40, encoding="utf-8")
            selector_file.write_text("1", encoding="utf-8")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), True,
                solution_selector_user_id_file=str(selector_file),
            )
            responses = [
                FakeResponse({"data": {"relationships": {"bestAnswerPost": {"data": {"id": "200"}}}}}),
                FakeResponse({"data": {"id": "901"}}),
                FakeResponse({"data": {"relationships": {
                    "bestAnswerPost": {"data": {"id": "201"}},
                    "bestAnswerUser": {"data": {"id": "1"}},
                }}}),
            ]
            with patch("urllib.request.urlopen", side_effect=responses) as opened:
                result = client.select_solution("901", "201")
            self.assertEqual("201", result["postId"])
            self.assertEqual("1", result["selectedByUserId"])
            self.assertFalse(result["reused"])
            patched = opened.call_args_list[1].args[0]
            self.assertEqual("PATCH", patched.method)
            payload = json.loads(patched.data.decode("utf-8"))
            self.assertEqual(201, payload["data"]["attributes"]["bestAnswerPostId"])
            self.assertEqual("Token " + "a" * 40 + "; userId=1", patched.headers["Authorization"])

    def test_assistant_owned_knowledge_base_can_be_updated_in_place(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            assistant_file = Path(directory) / "assistant-user-id"
            key_file.write_text("a" * 40, encoding="utf-8")
            assistant_file.write_text("40", encoding="utf-8")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), True,
                str(assistant_file), False,
            )
            responses = [
                FakeResponse({"data": {"id": "384", "relationships": {"user": {"data": {"id": "40"}}}}}),
                FakeResponse({"data": {"id": "384", "attributes": {"isApproved": True}}}),
            ]
            with patch("urllib.request.urlopen", side_effect=responses) as opened:
                result = client.update_assistant_reply(
                    "167", "384", "### 적용 버전\n- ABLESTACK Diplo", "<!-- techflow-kb -->",
                )
            self.assertTrue(result["reused"])
            self.assertTrue(result["isApproved"])
            updated = opened.call_args_list[1].args[0]
            self.assertEqual("PATCH", updated.method)
            payload = json.loads(updated.data.decode("utf-8"))
            self.assertIn("ABLESTACK Diplo", payload["data"]["attributes"]["content"])

    def test_solution_selection_reuses_already_selected_knowledge_base(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            selector_file = Path(directory) / "solution-selector-user-id"
            key_file.write_text("a" * 40, encoding="utf-8")
            selector_file.write_text("1", encoding="utf-8")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), True,
                solution_selector_user_id_file=str(selector_file),
            )
            response = FakeResponse({"data": {"relationships": {
                "bestAnswerPost": {"data": {"id": "201"}},
                "bestAnswerUser": {"data": {"id": "1"}},
            }}})
            with patch("urllib.request.urlopen", return_value=response) as opened:
                result = client.select_solution("901", "201")
            self.assertTrue(result["reused"])
            self.assertEqual(1, opened.call_count)

    def test_assistant_review_reply_is_held_for_moderator_approval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            user_file = Path(directory) / "assistant-user-id"
            key_file.write_text("a" * 40, encoding="utf-8")
            user_file.write_text("40", encoding="utf-8")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), False,
                str(user_file), True,
            )
            responses = [
                FakeResponse({"data": []}),
                FakeResponse({"data": {"id": "88", "attributes": {"isApproved": False}}}),
            ]
            with patch("urllib.request.urlopen", side_effect=responses) as opened:
                result = client.publish_review_reply("901", "전체 검토 답변", "<!-- review -->")
            self.assertFalse(result["isApproved"])
            self.assertEqual("88", result["postId"])
            create_request = opened.call_args_list[1].args[0]
            self.assertEqual("Token " + "a" * 40 + "; userId=40", create_request.headers["Authorization"])
            lookup_request = opened.call_args_list[0].args[0]
            self.assertEqual("Token " + "a" * 40 + "; userId=40", lookup_request.headers["Authorization"])

    def test_review_approval_poll_uses_assistant_identity(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            user_file = Path(directory) / "assistant-user-id"
            key_file.write_text("a" * 40, encoding="utf-8")
            user_file.write_text("40", encoding="utf-8")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), False,
                str(user_file), True,
            )
            with patch("urllib.request.urlopen", return_value=FakeResponse({
                "data": {"id": "88", "attributes": {"isApproved": False}},
            })) as opened:
                self.assertFalse(client.review_post_is_approved("88"))
            request = opened.call_args.args[0]
            self.assertEqual("Token " + "a" * 40 + "; userId=40", request.headers["Authorization"])

    def test_removed_review_post_is_reported_without_breaking_reconciliation(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            user_file = Path(directory) / "assistant-user-id"
            key_file.write_text("a" * 40, encoding="utf-8")
            user_file.write_text("40", encoding="utf-8")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), False,
                str(user_file), True,
            )
            with patch.object(client, "_request", side_effect=FlarumResourceNotFound("gone")):
                self.assertIsNone(client.review_post_is_approved("88"))

    def test_review_reply_ignores_matching_marker_from_a_different_author(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            key_file = Path(directory) / "key"
            user_file = Path(directory) / "assistant-user-id"
            key_file.write_text("a" * 40, encoding="utf-8")
            user_file.write_text("40", encoding="utf-8")
            client = FlarumClient(
                "http://172.16.0.234", "https://community.ablecloud.io", str(key_file), False,
                str(user_file), True,
            )
            responses = [
                FakeResponse({"data": [{
                    "id": "77", "attributes": {"contentHtml": "<!-- review -->", "isApproved": True},
                    "relationships": {"user": {"data": {"type": "users", "id": "32"}}},
                }]}),
                FakeResponse({"data": {"id": "88", "attributes": {"isApproved": False}}}),
            ]
            with patch("urllib.request.urlopen", side_effect=responses) as opened:
                result = client.publish_review_reply("901", "전체 검토 답변", "<!-- review -->")
            self.assertEqual("88", result["postId"])
            self.assertEqual(2, opened.call_count)

    def test_memory_case_tracks_flarum_review_approval(self) -> None:
        store = MemoryStore()
        case = store.create_community_case(
            self.payload(), {"draftAnswer": "전체 답변", "answerState": "ANSWERED", "citations": []},
            "review-case-create", "review-case-correlation",
        )
        attached = store.attach_community_review(
            case["caseId"], {"postId": "88", "postUrl": "https://community.ablecloud.io/d/901/88"},
            "review-case-attach",
        )
        self.assertEqual("DRAFT_PENDING", attached["state"])
        self.assertEqual("88", attached["reviewPostId"])
        approved = store.mark_community_review_approved(case["caseId"], "review-case-approved")
        self.assertEqual("PUBLISHED", approved["state"])
        self.assertEqual("WAITING_RESOLUTION", approved["conversationState"])
        self.assertEqual("flarum:moderator", approved["reviewer"])

    def test_missing_information_is_an_optional_section_without_document_title(self) -> None:
        draft = format_draft({
            "state": "NEEDS_INFORMATION",
            "userQuestion": "가상머신 콘솔이 연결중에서 멈춥니다.",
            "plan": {"questionsNeeded": ["문제가 발생한 시각과 libvirt 로그를 첨부해 주세요."]},
        })
        self.assertTrue(draft.startswith("확인을 도와드리겠습니다."))
        self.assertIn("아래 정보를 알려주시면", draft)
        self.assertIn("libvirt 로그", draft)
        self.assertNotIn("트러블슈팅 가이드", draft)

    def test_followup_turn_keeps_context_and_creates_a_new_review_version(self) -> None:
        store = MemoryStore()
        first = {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42",
                 "turnRole": "REQUESTER", "responseRequested": True}
        case = store.create_community_case(
            first, {"draftAnswer": "로그를 첨부해 주세요.", "answerState": "ANSWERED", "citations": []},
            "conversation-first-post", "conversation-first-correlation",
        )
        store.attach_community_review(
            case["caseId"], {"postId": "200", "postUrl": "https://community.ablecloud.io/d/901/200"},
            "conversation-first-review",
        )
        published = store.mark_community_review_approved(case["caseId"], "conversation-first-approved")
        self.assertEqual("WAITING_RESOLUTION", published["conversationState"])

        followup = {**self.payload(), "question": "요청한 로그를 첨부했습니다.", "postId": "101",
                    "postNumber": 3, "postAuthorId": "42", "turnRole": "REQUESTER",
                    "responseRequested": True, "artifactIds": []}
        updated = store.create_community_case(
            followup, {"draftAnswer": "로그를 반영한 후속 답변", "answerState": "ANSWERED", "citations": []},
            "conversation-followup-post", "conversation-followup-correlation",
        )
        self.assertFalse(updated["created"])
        self.assertTrue(updated["turnCreated"])
        self.assertEqual(2, updated["draftVersion"])
        self.assertEqual(2, updated["contextVersion"])
        self.assertEqual("ANALYZING", updated["conversationState"])
        self.assertEqual(["100", "101"], [item["sourcePostId"] for item in store.list_community_turns("901")])

        duplicate = store.create_community_case(
            followup, {"draftAnswer": "중복", "answerState": "ANSWERED", "citations": []},
            "conversation-followup-duplicate", "conversation-followup-correlation",
        )
        self.assertFalse(duplicate["turnCreated"])
        self.assertEqual(2, duplicate["draftVersion"])

    def test_successful_requester_update_bypasses_rag_and_creates_resolution_acknowledgment(self) -> None:
        store = MemoryStore()
        first = {
            **self.payload(), "postId": "415", "postNumber": 1,
            "postAuthorId": "42", "turnRole": "REQUESTER", "responseRequested": True,
        }
        case = store.create_community_case(
            first,
            {"draftAnswer": "태그 값을 확인해 주세요.", "answerState": "ANSWERED", "citations": []},
            "resolution-progress-first", "resolution-progress-first-correlation",
        )
        store.mark_community_auto_published(
            case["caseId"], "태그 값을 확인해 주세요.",
            {"postId": "418", "postUrl": "https://community.ablecloud.io/d/901/418"},
            "resolution-progress-first-published",
        )
        client = TestClient(create_app(Settings(), store))

        response = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "resolution-progress-followup"},
            json={
                **first,
                "question": (
                    "물리네트워크의 태그와 네트워크 오퍼링 태그를 맞춘 후 해당 문제가 더 이상 발생하지 않습니다."
                ),
                "postId": "419", "postNumber": 5,
            },
        )

        self.assertEqual(201, response.status_code, response.text)
        result = response.json()["data"]
        self.assertEqual("ANSWERED", result["answerState"])
        self.assertEqual("419", result["lastSeenPostId"])
        self.assertIn("태그를 일치시킨 뒤", result["draftAnswer"])
        self.assertEqual("419", store.list_community_turns("901")[-1]["sourcePostId"])

    def test_expired_conversation_artifact_does_not_block_final_kb_synthesis(self) -> None:
        retained = uuid4()
        expired = uuid4()

        class EvidenceStore:
            def get(self, artifact_id):
                if artifact_id == expired:
                    raise NotFoundError("artifact not found")
                return object()

        available, unavailable = _available_conversation_artifact_ids(
            [
                {"artifactIds": [str(expired), str(retained)]},
                {"artifactIds": [str(retained)]},
            ],
            EvidenceStore(),
        )

        self.assertEqual([retained], available)
        self.assertEqual(1, unavailable)

    def test_followup_with_expired_prior_attachment_does_not_return_404(self) -> None:
        store = MemoryStore()
        first = {**self.payload(), "postId": "101", "postNumber": 1, "artifactIds": [str(uuid4())]}
        case = store.create_community_case(first, {"draftAnswer": "이전 분석 요약", "answerState": "ANSWERED",
                                          "citations": [], "evidenceLedger": {}}, "expired-first", "expired-first")
        store.mark_community_auto_published(case['caseId'], '이전 분석 요약',
                                           {'postId':'103','postUrl':'https://community.ablecloud.io/d/901/2'}, 'expired-published')
        client = TestClient(create_app(Settings(), store))
        with patch('app.main.standalone_libvirt_tcp_result', return_value={
            "state": "ANSWERED", "report": {"summary": "새 자료를 확인했습니다.",
            "recommendedActions": ["스토리지 담당자에게 포트 상태 확인을 요청합니다."], "unknowns": []}}):
            reply = client.post('/v1/community/cases', headers={**HEADERS, 'Idempotency-Key': 'expired-next-followup'},
                                json={**self.payload(), 'postId': '102', 'postNumber': 2})
        self.assertEqual(201, reply.status_code, reply.text)

    def test_failed_followup_draft_can_be_retried_without_duplicate_turn(self) -> None:
        store = MemoryStore()
        first = {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42",
                 "turnRole": "REQUESTER", "responseRequested": True}
        store.create_community_case(
            first, {"draftAnswer": "초기 답변", "answerState": "ANSWERED", "citations": []},
            "retry-first-post", "retry-first-correlation",
        )
        followup = {**self.payload(), "question": "보완 로그입니다.", "postId": "101",
                    "postNumber": 2, "postAuthorId": "42", "turnRole": "REQUESTER",
                    "responseRequested": True, "artifactIds": []}
        failed = store.create_community_case(
            followup, {"draftAnswer": None, "answerState": "FAILED", "citations": []},
            "retry-failed-post", "retry-failed-correlation",
        )
        self.assertEqual("FAILED", failed["answerState"])
        retried = store.retry_failed_community_case(
            followup, {"draftAnswer": "보완 로그를 반영한 답변", "answerState": "ANSWERED", "citations": []},
            "retry-success-post", "retry-success-correlation",
        )
        self.assertTrue(retried["turnCreated"])
        self.assertEqual(2, retried["draftVersion"])
        self.assertEqual("ANSWERED", retried["answerState"])
        self.assertEqual(2, len(store.list_community_turns("901")))
        events = store.list_community_case_events(retried["caseId"], 10)
        self.assertIn("FAILED_DRAFT_RETRIED", [item["eventType"] for item in events])

    def test_reused_assistant_post_correction_updates_case_response_and_turn(self) -> None:
        store = MemoryStore()
        case = store.create_community_case(
            {**self.payload(), "postId": "430", "postNumber": 9, "postAuthorId": "46", "turnRole": "REQUESTER"},
            {"draftAnswer": "이전 실행 안내", "answerState": "ANSWERED", "citations": []},
            "correction-create", "correction-create-correlation",
        )
        publication = {"postId": "431", "postUrl": "https://community.ablecloud.io/d/177/431"}
        store.mark_community_auto_published(case["caseId"], "이전 실행 안내", publication, "correction-publish")
        store.record_community_turn(
            {
                "discussionId": "901", "postId": "431", "postNumber": 10,
                "postAuthorId": "40", "authorId": "40", "turnRole": "ASSISTANT",
                "question": "이전 실행 안내", "artifactIds": [],
            },
            "correction-turn", "correction-turn-correlation",
        )

        updated = store.mark_community_auto_published(
            case["caseId"], "접속·로그 경로를 포함한 보완 답변", publication, "correction-update",
        )

        self.assertEqual("접속·로그 경로를 포함한 보완 답변", updated["draftAnswer"])
        assistant = next(item for item in store.list_community_turns("901") if item["sourcePostId"] == "431")
        self.assertEqual("접속·로그 경로를 포함한 보완 답변", assistant["content"])
        events = store.list_community_case_events(case["caseId"], 20)
        self.assertIn("AUTO_PUBLISHED_CORRECTED", [item["eventType"] for item in events])

    def test_requester_best_answer_resolves_and_unset_reopens_conversation(self) -> None:
        store = MemoryStore()
        first = {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42"}
        case = store.create_community_case(
            first, {"draftAnswer": "답변", "answerState": "ANSWERED", "citations": []},
            "resolution-first-post", "resolution-first-correlation",
        )
        resolved = store.sync_community_resolution(
            {**first, "bestAnswerPostId": "200", "bestAnswerUserId": "42"},
            "resolution-selected", "resolution-selected-correlation",
        )
        self.assertEqual("RESOLVED", resolved["conversationState"])
        self.assertEqual("200", resolved["resolvedPostId"])

        reopened = store.sync_community_resolution(
            {**first, "bestAnswerPostId": None, "bestAnswerUserId": None},
            "resolution-unset", "resolution-unset-correlation",
        )
        self.assertEqual("ANALYZING", reopened["conversationState"])
        self.assertIsNotNone(reopened["reopenedAt"])
        events = store.list_community_case_events(case["caseId"], 10)
        self.assertIn("RESOLUTION_UNSET_REOPENED", [item["eventType"] for item in events])

    def test_configured_administrator_best_answer_resolves_conversation(self) -> None:
        store = MemoryStore()
        first = {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42"}
        case = store.create_community_case(
            first, {"draftAnswer": "답변", "answerState": "ANSWERED", "citations": []},
            "administrator-resolution-first", "administrator-resolution-correlation",
        )
        result = store.sync_community_resolution(
            {
                **first, "bestAnswerPostId": "200", "bestAnswerUserId": "1",
                "bestAnswerSelectedByAdministrator": True,
            },
            "administrator-resolution-selected", "administrator-resolution-selected-correlation",
        )
        self.assertEqual("RESOLVED", result["conversationState"])
        self.assertEqual("200", result["resolvedPostId"])
        self.assertEqual("1", result["resolvedByUserId"])
        events = store.list_community_case_events(case["caseId"], 10)
        resolved_event = next(item for item in events if item["eventType"] == "RESOLVED_BY_ADMINISTRATOR")
        self.assertEqual("ADMINISTRATOR", resolved_event["details"]["resolutionActorRole"])

    def test_gateway_derives_administrator_role_from_operator_configuration(self) -> None:
        store = MemoryStore()
        client = TestClient(create_app(Settings(flarum_resolution_admin_user_ids=("1",)), store))
        first = {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42"}
        created = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "administrator-gateway-first"},
            json=first,
        )
        self.assertEqual(201, created.status_code)
        selected = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "administrator-gateway-resolution"},
            json={
                **first, "question": "Community 해결 상태가 변경되었습니다.",
                "resolutionOnly": True, "responseRequested": False,
                "bestAnswerPostId": "200", "bestAnswerUserId": "1",
            },
        )
        self.assertEqual(201, selected.status_code)
        self.assertEqual("RESOLVED", selected.json()["data"]["conversationState"])

    def test_inbound_event_cannot_claim_administrator_role(self) -> None:
        client = TestClient(create_app(Settings(), MemoryStore()))
        attempted = client.post(
            "/v1/community/cases",
            headers={**HEADERS, "Idempotency-Key": "administrator-role-forgery"},
            json={
                **self.payload(), "postId": "200", "postNumber": 2, "postAuthorId": "1",
                "resolutionOnly": True, "responseRequested": False,
                "bestAnswerPostId": "200", "bestAnswerUserId": "1",
                "bestAnswerSelectedByAdministrator": True,
            },
        )
        self.assertEqual(422, attempted.status_code)

    def test_solution_selector_identity_is_an_implicit_administrator(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            selector = Path(directory) / "selector-user-id"
            selector.write_text("1", encoding="utf-8")
            identities = _resolution_administrator_ids(Settings(
                flarum_solution_selector_user_id_file=str(selector),
                flarum_resolution_admin_user_ids=("7",),
            ))
        self.assertEqual({"1", "7"}, identities)

    def test_abstained_kb_keeps_the_selected_answer_and_does_not_retry(self) -> None:
        store = MemoryStore()
        first = {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42"}
        case = store.create_community_case(
            first, {"draftAnswer": "기존 답변입니다.", "answerState": "ANSWERED", "citations": []},
            "kb-defer-first", "kb-defer-first-corr",
        )
        store.mark_community_auto_published(
            case["caseId"], "기존 답변입니다.",
            {"postId": "200", "postUrl": "https://community.ablecloud.io/d/901/200"},
            "kb-defer-auto-published",
        )
        flarum = FlarumClient('http://forum', 'https://forum', None, True)
        client = TestClient(create_app(Settings(community_auto_publish_enabled=True, community_publish_enabled=True,
            flarum_api_key_file='/unused/key', flarum_assistant_user_id_file='/unused/assistant',
            flarum_solution_selector_user_id_file='/unused/selector'), store, flarum_client_instance=flarum))
        payload = {**first, "resolutionOnly": True, "bestAnswerPostId": "200", "bestAnswerUserId": "42"}
        with patch.object(flarum, 'visible_post_ids', return_value={'100', '200'}), \
             patch.object(flarum, 'visible_post_content', return_value='기존 답변입니다.'), \
             patch.object(flarum, 'knowledge_base_is_selected', return_value=True), \
             patch.object(flarum, 'publish_assistant_reply') as publish, \
             patch.object(flarum, 'update_assistant_reply') as edit, \
             patch.object(flarum, 'select_solution') as select, \
             patch('app.main.context_from_results', return_value=()) as context:
            for _ in range(2):
                response = client.post('/v1/community/cases', json=payload, headers=HEADERS)
                self.assertEqual(201, response.status_code, response.text)
                concise = response.json()['data']
                self.assertEqual("200", concise['resolvedPostId'])
                self.assertIsNone(concise['knowledgeBasePostId'])
                self.assertEqual({"sourcePostId": "200", "contextVersion": concise['contextVersion']},
                                 concise['knowledgeBaseDeferred'])
            publish.assert_not_called()
            edit.assert_not_called()
            select.assert_not_called()
            context.assert_called_once()

    def test_resolved_conversation_publishes_a_versioned_knowledge_base(self) -> None:
        store = MemoryStore()
        first = {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42"}
        case = store.create_community_case(
            first, {"draftAnswer": "먼저 로그를 확인해 주세요.", "answerState": "ANSWERED", "citations": []},
            "kb-first-post", "kb-first-correlation",
        )
        store.mark_community_auto_published(
            case["caseId"], "먼저 로그를 확인해 주세요.",
            {"postId": "200", "postUrl": "https://community.ablecloud.io/d/901/200"},
            "kb-auto-published",
        )
        resolved = store.sync_community_resolution(
            {**first, "bestAnswerPostId": "200", "bestAnswerUserId": "42"},
            "kb-resolved", "kb-resolved-correlation",
        )
        knowledge = format_knowledge_base({
            "state": "ANSWERED",
            "report": {
                "summary": "가상머신 시작 오류가 발생했습니다.",
                "observedFacts": ["가상머신 시작 오류가 표시됩니다."],
                "diagnoses": [{"title": "호스트 자원이 부족했습니다."}],
                "recommendedActions": ["여유 자원이 있는 호스트에서 다시 시작합니다."],
                "unknowns": [], "artifactEvidence": [],
                "currentAssessment": "CURRENT_RUNTIME_ISSUE", "previewAssessment": "NOT_APPLICABLE",
            },
            "citations": [],
        })
        published = store.mark_community_knowledge_published(
            resolved["caseId"], knowledge,
            {"postId": "201", "postUrl": "https://community.ablecloud.io/d/901/201"},
            "kb-published",
        )
        self.assertEqual("201", published["knowledgeBasePostId"])
        self.assertEqual("200", published["knowledgeBaseSourcePostId"])
        self.assertEqual(1, published["knowledgeBaseVersion"])
        self.assertTrue(knowledge.startswith("### 증상"))
        self.assertNotIn("담당자 승인", knowledge)

        selected = store.mark_community_knowledge_solution_selected(
            published["caseId"],
            {"postId": "201", "postUrl": "https://community.ablecloud.io/d/901/201",
             "selectedByUserId": "1", "reused": False},
            "kb-solution-selected",
        )
        self.assertIsNotNone(selected["knowledgeBaseSolutionSelectedAt"])
        self.assertEqual("1", selected["knowledgeBaseSolutionSelectedByUserId"])
        events = store.list_community_case_events(selected["caseId"], 10)
        self.assertIn("KNOWLEDGE_BASE_SOLUTION_SELECTED", [item["eventType"] for item in events])

        confirmed = store.sync_community_resolution(
            {**first, "bestAnswerPostId": "201", "bestAnswerUserId": "1"},
            "kb-solution-confirmed", "kb-solution-confirmed-correlation",
        )
        self.assertEqual("RESOLVED", confirmed["conversationState"])
        self.assertEqual("200", confirmed["resolvedPostId"])
        self.assertEqual("201", confirmed["knowledgeBasePostId"])
        self.assertLessEqual(len(KB_SOLUTION_CONFIRMED_EVENT), 32)

    def test_knowledge_base_removes_unverified_attachment_download_claim(self) -> None:
        result = {
            "state": "ANSWERED",
            "attachmentFailureRecorded": False,
            "report": {
                "summary": "Windows 설치 중 디스크가 보이지 않습니다.",
                "observedFacts": ["Windows 설치 중 설치 대상 디스크가 보이지 않습니다."],
                "diagnoses": [{"title": "VirtIO SCSI 드라이버가 로드되지 않았습니다."}],
                "recommendedActions": ["VirtIO SCSI 드라이버를 불러온 뒤 디스크 목록을 새로 고칩니다."],
                "unknowns": ["첨부파일을 내려받지 못해 원래 화면은 확인할 수 없습니다."],
                "artifactEvidence": [],
            },
            "citations": [],
        }
        knowledge = format_knowledge_base(result)
        self.assertIsNotNone(knowledge)
        self.assertNotIn("첨부파일을 내려받지 못", knowledge)

        result["attachmentFailureRecorded"] = True
        knowledge_with_failure = format_knowledge_base(result)
        self.assertIn("첨부파일을 내려받지 못", knowledge_with_failure)

    def test_legacy_review_publication_can_be_migrated_once_to_auto_publish(self) -> None:
        store = MemoryStore()
        case = store.create_community_case(
            {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42"},
            {"draftAnswer": "### 증상\n- 시작할 수 없습니다.", "answerState": "ANSWERED", "citations": []},
            "legacy-auto-first", "legacy-auto-correlation",
        )
        store.attach_community_review(
            case["caseId"],
            {"postId": "200", "postUrl": "https://community.ablecloud.io/d/901/200"},
            "legacy-review-attached",
        )
        legacy = store.mark_community_review_approved(case["caseId"], "legacy-review-approved")
        self.assertEqual("flarum:moderator", legacy["reviewer"])

        migrated = store.mark_community_auto_published(
            case["caseId"], "먼저 시작 실패 시각의 로그를 확인해 주세요.",
            {"postId": "201", "postUrl": "https://community.ablecloud.io/d/901/201"},
            "legacy-auto-migrated",
        )
        self.assertEqual("techflow:auto", migrated["reviewer"])
        self.assertEqual("201", migrated["publishedPostId"])
        self.assertEqual("먼저 시작 실패 시각의 로그를 확인해 주세요.", migrated["draftAnswer"])

    def test_abstained_case_can_publish_a_safe_information_request(self) -> None:
        store = MemoryStore()
        case = store.create_community_case(
            {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42"},
            {"draftAnswer": None, "answerState": "ABSTAINED", "citations": []},
            "abstained-auto-first", "abstained-auto-correlation",
        )
        published = store.mark_community_auto_published(
            case["caseId"], "사용 중인 버전과 오류 시각을 알려주세요.",
            {"postId": "202", "postUrl": "https://community.ablecloud.io/d/901/202"},
            "abstained-auto-published",
        )
        self.assertEqual("PUBLISHED", published["state"])
        self.assertEqual("techflow:auto", published["reviewer"])
        self.assertEqual("사용 중인 버전과 오류 시각을 알려주세요.", published["draftAnswer"])

    def test_unconfigured_participant_best_answer_does_not_resolve_conversation(self) -> None:
        store = MemoryStore()
        first = {**self.payload(), "postId": "100", "postNumber": 1, "postAuthorId": "42"}
        store.create_community_case(
            first, {"draftAnswer": "답변", "answerState": "ANSWERED", "citations": []},
            "moderator-resolution-first", "moderator-resolution-correlation",
        )
        result = store.sync_community_resolution(
            {**first, "bestAnswerPostId": "200", "bestAnswerUserId": "1"},
            "moderator-resolution-selected", "moderator-resolution-selected-correlation",
        )
        self.assertEqual("WAITING_RESOLUTION", result["conversationState"])
        self.assertIsNone(result["resolvedAt"])

    def test_missing_review_post_is_failed_closed_and_audited(self) -> None:
        store = MemoryStore()
        case = store.create_community_case(
            {**self.payload(), "postId": "100", "postNumber": 1},
            {"draftAnswer": "답변", "answerState": "ANSWERED", "citations": []},
            "missing-review-first", "missing-review-correlation",
        )
        store.attach_community_review(
            case["caseId"], {"postId": "200", "postUrl": "https://community.ablecloud.io/d/901/200"},
            "missing-review-attached",
        )
        rejected = store.mark_community_review_missing(case["caseId"], "missing-review-reconciled")
        self.assertEqual("REJECTED", rejected["state"])
        self.assertEqual("ANALYZING", rejected["conversationState"])
        events = store.list_community_case_events(case["caseId"], 5)
        self.assertIn("REVIEW_POST_MISSING", [item["eventType"] for item in events])


if __name__ == "__main__":
    unittest.main()
