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

    def test_cited_failed_commands_and_requested_stderr_are_not_new_execution_steps(self):
        report = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            'KVM 호스트에서 관리자 권한으로 ssh admin@<HOST>에 접속합니다.\n'
            '```bash\nsudo qemu-img snapshot -l <IMAGE>\n```\n'
            '두 조회가 모두 종료 코드 0이어야 합니다.',
            '`qemu-img info` 또는 목록 조회가 실패하면 빈 목록으로 해석하지 마십시오.',
            '실패한 `qemu-img snapshot -d`의 표준 오류와 위 두 조회 결과를 기술지원센터에 전달합니다.',
        ], 'unknowns': ['종료 코드 1과 함께 반환된 `qemu-img snapshot -d`의 표준 오류 내용']}}
        self.assertEqual((), community_actionability_issues(report))

    def test_prohibition_does_not_hide_a_different_actual_command(self):
        report = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            '`qemu-img snapshot -d`는 실행하지 마십시오. sudo qemu-img snapshot -l <IMAGE>를 조회합니다.'
        ]}}
        issues = community_actionability_issues(report)
        for expected in ('missing-execution-target', 'missing-access-example', 'missing-success-criteria'):
            self.assertIn(expected, issues)

    def test_bare_copyable_command_still_requires_context(self):
        report = {'state': 'ANSWERED', 'report': {'recommendedActions': ['sudo qemu-img info <IMAGE>']}}
        self.assertIn('missing-execution-target', community_actionability_issues(report))

    def test_unclassified_and_destructive_instructions_are_not_an_escape(self):
        for command in ('sudo qemu-img snapshot -d <SNAPSHOT> <IMAGE>로 삭제하십시오.',
                        'sudo qemu-img info <IMAGE> 명령을 사용하세요.',
                        'sudo qemu-img info <IMAGE> 입력.',
                        '`qemu-img info <IMAGE>`를 조회 해주세요.'):
            report = {'state': 'ANSWERED', 'report': {'recommendedActions': [command]}}
            self.assertIn('missing-execution-target', community_actionability_issues(report))

    def test_error_exit_or_negated_zero_is_not_a_success_criterion(self):
        for outcome in ('종료 코드 1이면 실패합니다.', '종료 코드 0이어도 실패할 수 있습니다.'):
            report = {'state': 'ANSWERED', 'report': {'recommendedActions': [
                'KVM 호스트에서 ssh admin@<HOST>로 접속해 sudo qemu-img info <IMAGE>를 조회합니다. '+outcome
            ]}}
            self.assertIn('missing-success-criteria', community_actionability_issues(report))

    def test_existing_log_reference_and_multiple_stderr_citations_do_not_request_new_logs(self):
        report = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            'CubeOS의 해당 KVM 호스트에서 root 권한으로 접속합니다. 로그와 Mold 볼륨 정보로 확인한 동일 경로를 사용합니다. '
            '두 종료 코드가 모두 0이고 형식이 qcow2이며 목록에 이름이 없어야 미존재로 판정합니다.\n'
            '```bash\nssh admin@<HOST>\nsudo qemu-img info <IMAGE>\nsudo qemu-img snapshot -l <IMAGE>\n```',
        ], 'unknowns': ['동일 이미지에서 실행한 `qemu-img info` 및 `qemu-img snapshot -l`의 표준 출력·표준 오류와 종료 코드가 필요합니다.']}}
        self.assertEqual((), community_actionability_issues(report))
        for request in ('실패 로그를 수집해 제공해 주세요.', '실패 로그가 필요합니다.', '실패 로그도 보내 주세요.'):
            report['report']['unknowns'][-1] = request+' 토큰은 마스킹합니다.'
            self.assertIn('missing-log-source', community_actionability_issues(report))
            self.assertIn('missing-time-window', community_actionability_issues(report))

    def test_instead_of_a_cited_delete_is_not_a_request_to_execute_it(self):
        report = {'state': 'ANSWERED', 'report': {'recommendedActions': [
            'KVM 호스트에서 관리자 권한으로 확인합니다. 정상 기준은 종료 코드 0입니다.\n'
            '```bash\nssh admin@<HOST>\nqemu-img snapshot -l <IMAGE>\n```',
            '표준 삭제가 실패하면 수동 `qemu-img -d` 대신 삭제 응답의 표준 오류를 기술지원센터에 전달해 승인된 절차를 확인하십시오.',
        ]}}
        self.assertEqual((), community_actionability_issues(report))
        report['report']['recommendedActions'][1] = '`qemu-img snapshot -d <NAME> <IMAGE>`를 실행하세요.'
        self.assertIn('missing-execution-target', community_actionability_issues(report))
