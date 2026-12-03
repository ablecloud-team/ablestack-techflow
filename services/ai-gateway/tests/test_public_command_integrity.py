import unittest

from app.versioned_assist import _format_copyable_cli, format_public_answer, sanitize_public_text


class PublicCommandIntegrityTests(unittest.TestCase):
    def test_exact_qemu_executable_survives_in_a_copyable_block(self):
        command = 'sudo /usr/bin/qemu-img info --output=json <IMAGE>'
        self.assertIn(command, sanitize_public_text('```bash\n'+command+'\n```'))

    def test_qemu_lookalikes_and_repository_paths_are_not_whitelisted(self):
        for path in ('/usr/bin/qemu-img/private.java', '/usr/bin/qemu-img.old',
                     '/opt/private/usr/bin/qemu-img', '/repo/private/KVMStorageProcessor.java'):
            self.assertNotIn(path, sanitize_public_text(path))
        self.assertNotIn('github.com', sanitize_public_text('https://github.com/private/repo '+('a'*40)))

    def test_prohibited_delete_stays_inline(self):
        for text in ('`qemu-img snapshot -d`를 실행하지 마십시오.',
                     '수동 `qemu-img snapshot -d`는 사용하지 마십시오.',
                     '`qemu-img snapshot -d`를 반복하지 말고 지원센터에 문의하십시오.'):
            self.assertEqual(text, _format_copyable_cli(text))

    def test_failure_stderr_and_instead_referral_stay_inline(self):
        for text in ('실패한 `qemu-img snapshot -d`의 표준 오류를 알려주세요.',
                     '직접 `qemu-img snapshot -d` 대신 기술지원센터에 요청하십시오.'):
            self.assertEqual(text, _format_copyable_cli(text))

    def test_actual_inline_readonly_command_remains_copyable(self):
        self.assertIn('```bash\nqemu-img snapshot -l <IMAGE>',
                      _format_copyable_cli('KVM 호스트에서 `qemu-img snapshot -l <IMAGE>`를 조회하십시오.'))

    def test_full_public_answer_preserves_execution_and_prohibition(self):
        answer = format_public_answer({'state':'ANSWERED','report':{
            'summary':'같은 이미지의 조회 결과를 대조합니다.',
            'recommendedActions':[
                'KVM 호스트에서 다음 조회만 합니다.\n```bash\nsudo /usr/bin/qemu-img info --output=json <IMAGE>\n```',
                '조회가 성공했고 이름이 없다면 `qemu-img snapshot -d`를 다시 실행하지 마십시오.',
            ], 'unknowns':['실패한 `qemu-img snapshot -d`의 표준 오류는 기술지원센터에 전달합니다.']}})
        self.assertIn('sudo /usr/bin/qemu-img info --output=json <IMAGE>', answer)
        self.assertNotIn('제품 내부 경로', answer)
        self.assertIn('`qemu-img snapshot -d`', answer)
        self.assertNotIn('```bash\nqemu-img snapshot -d', answer)
