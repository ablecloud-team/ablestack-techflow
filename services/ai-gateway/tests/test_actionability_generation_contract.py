import unittest

from app.conversation import community_actionability_issues
from app.responses import COMPREHENSIVE_SYSTEM_POLICY


class ActionabilityGenerationContractTests(unittest.TestCase):
    def test_policy_requires_target_in_each_command_item_and_scopes_log_requests(self):
        for fragment in (
            'same item', 'KVM 호스트에서', '관리 서버에서', '가상머신 안',
            'qemu-img info/snapshot', 'only for service operations',
            'already supplied logs', 'standard error, not unrelated', '오류 시각 전후',
        ):
            self.assertIn(fragment, COMPREHENSIVE_SYSTEM_POLICY)

    def test_image_query_with_local_target_does_not_require_unrelated_log_collection(self):
        report = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            'KVM 호스트에 ssh -p <SSH_PORT> <HOST_ADMIN>@<KVM_HOST>로 접속합니다. 관리자 권한을 사용합니다.',
            'KVM 호스트에서 VM 정지와 이미지 미사용을 확인한 후 sudo qemu-img info --output=json <IMAGE>를 조회합니다. '
            '정상 기준은 종료 코드 0이며 실제 파일과 체인이 일치하는 것입니다.',
            'KVM 호스트에서 sudo qemu-img snapshot -l <IMAGE>를 조회합니다. 정상 기준은 종료 코드 0입니다. '
            '해당 이름이 없으면 그 이미지의 내부 스냅샷이 표시되지 않는 것입니다. 다른 참조 부재까지 단정하지 않습니다.',
        ], 'unknowns': ['조회가 실패하면 결과와 표준 오류를 비밀번호·토큰 마스킹 후 기술지원센터에 전달합니다.']}}
        self.assertEqual((), community_actionability_issues(report))
        report['report']['recommendedActions'][1] = 'sudo qemu-img info --output=json <IMAGE>를 조회합니다.'
        self.assertIn('missing-execution-target', community_actionability_issues(report))

    def test_new_log_request_still_requires_exact_source_and_bounded_time(self):
        report = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            'KVM 호스트에 ssh admin@<HOST>로 접속해 관리자 권한으로 sudo qemu-img snapshot -l <IMAGE>를 조회합니다. '
            '정상 기준은 종료 코드 0입니다.',
        ], 'unknowns': ['실패 로그를 보내 주세요. 비밀번호와 토큰은 마스킹합니다.']}}
        issues = community_actionability_issues(report)
        self.assertIn('missing-log-source', issues)
        self.assertIn('missing-time-window', issues)
        report['report']['unknowns'] = [
            "KVM 호스트에서 sudo journalctl -u mold-agent.service --since '<시작>' --until '<종료>'로 "
            '오류 시각 전후 로그를 확인합니다. 비밀번호와 토큰은 마스킹합니다.'
        ]
        self.assertEqual((), community_actionability_issues(report))
