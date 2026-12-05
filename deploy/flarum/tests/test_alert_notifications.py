from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


OPS = Path(__file__).resolve().parents[3] / 'deploy/flarum/operations'
SPEC = importlib.util.spec_from_file_location('alert_policy_under_test', OPS / 'alert_policy.py')
assert SPEC and SPEC.loader
POLICY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(POLICY)


class AlertNotificationPolicyTests(unittest.TestCase):
    def decide(self, current, previous, critical=0, previous_critical=0, now=8000):
        return POLICY.decide_notification(
            current_count=len(current), current_fingerprint=POLICY.alert_fingerprint(current),
            previous_fingerprint=POLICY.alert_fingerprint(previous), last_sent_epoch=100,
            current_epoch=now, cooldown_seconds=3600,
            current_critical_count=critical, previous_critical_count=previous_critical,
        )

    def test_warning_does_not_repeat_after_cooldown_or_report_healthy_recovery(self):
        warning = ['WARNING:http:ai-orchestration:000']
        self.assertEqual('alert', self.decide(warning, []))
        self.assertEqual('none', self.decide(warning, warning))
        self.assertEqual('none', self.decide([], warning))
        self.assertEqual('none', self.decide([], []))

    def test_diagnostic_value_and_order_changes_do_not_become_new_incidents(self):
        before = ['WARNING:http:ai-orchestration:000', 'WARNING:capacity:filesystem:70/1']
        after = ['WARNING:capacity:filesystem:72/1', 'WARNING:http:ai-orchestration:502/curl-0']
        self.assertEqual(POLICY.alert_fingerprint(before), POLICY.alert_fingerprint(after))
        self.assertEqual('none', self.decide(after, before))

    def test_critical_incidents_still_notify_remind_and_recover_once(self):
        critical = ['CRITICAL:service:nginx:inactive']
        self.assertEqual('alert', self.decide(critical, [], critical=1))
        self.assertEqual('none', self.decide(critical, critical, critical=1, previous_critical=1, now=200))
        self.assertEqual('alert', self.decide(critical, critical, critical=1, previous_critical=1))
        self.assertEqual('recovery', self.decide([], critical, previous_critical=1))
        self.assertEqual('none', self.decide([], []))

    def test_escalation_new_component_and_lower_severity_are_state_changes(self):
        warning = ['WARNING:http:ai-orchestration:502']
        critical = ['CRITICAL:http:ai-orchestration:502']
        self.assertEqual('alert', self.decide(critical, warning, critical=1))
        self.assertEqual('alert', self.decide(warning + ['WARNING:logs:critical-lines:1'], warning))

    def test_acknowledged_legacy_warning_migrates_without_a_new_push(self):
        alerts = ['WARNING:http:ai-orchestration:000']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'status.json').write_text(json.dumps({'alerts': alerts}))
            (root / 'last-alert.fingerprint').write_text(hashlib.sha256((alerts[0] + '\n').encode()).hexdigest())
            fingerprint, critical = POLICY.previous_checkpoint(root)
            self.assertEqual(POLICY.alert_fingerprint(['WARNING:http:ai-orchestration:502/curl-0']), fingerprint)
            self.assertEqual(0, critical)

    def test_failed_delivery_and_corrupt_snapshot_do_not_acknowledge_new_alerts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'last-alert.fingerprint').write_text('older-acknowledged-state')
            (root / 'last-alert.critical-count').write_text('1')
            for payload in ('{invalid', json.dumps({'alerts': ['CRITICAL:service:nginx:failed']})):
                (root / 'status.json').write_text(payload)
                self.assertEqual(('older-acknowledged-state', 1), POLICY.previous_checkpoint(root))

    def test_ai_failures_escalate_and_reset_without_faking_health(self):
        self.assertEqual(('WARNING', 1), POLICY.ai_health_state(502, 0))
        self.assertEqual(('WARNING', 2), POLICY.ai_health_state(0, 1))
        self.assertEqual(('CRITICAL', 3), POLICY.ai_health_state(502, 2))
        self.assertEqual(('CRITICAL', 3), POLICY.ai_health_state(502, 100))
        self.assertEqual(('none', 0), POLICY.ai_health_state(200, 3))
        self.assertEqual(('WARNING', 1), POLICY.ai_health_state(200, 0, curl_exit=28))
        for code, prior, threshold in ((999, 0, 3), (502, -1, 3), (502, 0, 0)):
            with self.assertRaises(ValueError):
                POLICY.ai_health_state(code, prior, threshold)


@unittest.skipIf(sys.platform == 'win32' or not shutil.which('bash'), 'isolated shell tests require Linux Bash')
class MonitorNotificationIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='techflow-monitor-test-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        scripts = self.root / 'scripts'
        scripts.mkdir()
        for filename in ('community-monitor.sh', 'alert_policy.py'):
            shutil.copyfile(OPS / filename, scripts / filename)
        common = '''
APP_ROOT="$TEST_ROOT/app"
BACKUP_ROOT="$TEST_ROOT/backups"
STATE_ROOT="$TEST_ROOT/state"
LOG_ROOT="$TEST_ROOT/logs"
PHP_FPM_SERVICE=php-test
FLARUM_LOCAL_URL=http://local/
FLARUM_PUBLIC_URL=http://public/
FLARUM_HOST_HEADER=synthetic.invalid
AI_HEALTH_URL=http://ai/health
DISK_WARN_PERCENT=70
DISK_CRITICAL_PERCENT=85
ALERT_COOLDOWN_SECONDS=3600
AI_FAILURE_THRESHOLD=${TEST_AI_THRESHOLD:-3}
ALLOWED_MAIL_DRIVERS=smtp
ALERT_CONFIG="$TEST_ROOT/alert.env"
require_root() { :; }
prepare_runtime_dirs() { mkdir -p "$APP_ROOT/public/assets" "$BACKUP_ROOT" "$STATE_ROOT" "$LOG_ROOT"; }
load_database_config() { DB_PREFIX=test_; DB_DATABASE=synthetic; DB_PASSWORD=not-a-secret; }
make_client_config() { : > "$1"; }
'''
        (scripts / 'community-ops-common.sh').write_text(common)
        self.stub(scripts, 'community-verify-backup.sh', 'exit 0')
        fakebin = self.root / 'bin'
        fakebin.mkdir()
        self.stub(fakebin, 'systemctl', 'echo active')
        self.stub(fakebin, 'flock', 'exit 0')
        self.stub(fakebin, 'chown', 'exit 0')
        self.stub(fakebin, 'install', 'cp -- "${@: -2:1}" "${@: -1}"')
        self.stub(fakebin, 'df', "printf 'Filesystem blocks Used Available Use%% Mounted\\n/dev/test 100 5 95 5%% /test\\n'")
        self.stub(fakebin, 'du', "printf '123 synthetic\\n'")
        self.stub(fakebin, 'journalctl', 'exit 0')
        self.stub(fakebin, 'mariadb', 'echo smtp')
        self.stub(fakebin, 'curl', '''
if [[ " $* " == *" -X POST "* ]]; then
 printf 'attempt\\n' >> "$TEST_ROOT/send-attempts"
 [[ ${TEST_SEND_FAIL:-0} != 1 ]] || exit 7
 printf 'sent\\n' >> "$TEST_ROOT/sent"
 exit 0
fi
url=${!#}
if [[ "$url" == http://ai/health ]]; then
 printf '%s 0.015' "${TEST_AI_CODE:-200}"
 exit "${TEST_AI_CURL_EXIT:-0}"
fi
printf '200 0.010'
''')
        (self.root / 'alert.env').write_text('TECHFLOW_CHAT_WEBHOOK_URL=http://synthetic.invalid/webhook\n')
        manifest = self.root / 'backups/latest/manifest.json'
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{}')
        self.env = dict(os.environ, TEST_ROOT=str(self.root), PATH=str(fakebin) + os.pathsep + os.environ['PATH'])
        self.monitor = scripts / 'community-monitor.sh'

    @staticmethod
    def stub(directory, name, body):
        target = directory / name
        target.write_text('#!/usr/bin/env bash\n' + body.strip() + '\n')
        target.chmod(0o700)

    def run_monitor(self, **values):
        result = subprocess.run(['bash', str(self.monitor)], env=dict(self.env, **values), capture_output=True, text=True)
        self.assertIn(result.returncode, (0, 2), result.stderr)
        return json.loads((self.root / 'state/status.json').read_text())

    def sends(self):
        path = self.root / 'sent'
        return len(path.read_text().splitlines()) if path.exists() else 0

    def test_repeated_healthy_monitor_runs_send_nothing(self):
        for _ in range(3):
            self.assertEqual([], self.run_monitor()['alerts'])
        self.assertEqual(0, self.sends())
        self.assertIn('notification=none sent=0', (self.root / 'logs/monitor.log').read_text())

    def test_warning_detail_changes_and_warning_recovery_are_quiet(self):
        first = self.run_monitor(TEST_AI_CODE='502', TEST_AI_THRESHOLD='5')
        self.assertEqual(502, first['http']['aiOrchestration']['code'])
        self.assertEqual(0, first['http']['aiOrchestration']['curlExit'])
        self.assertEqual(1, self.sends())
        self.run_monitor(TEST_AI_CODE='503', TEST_AI_THRESHOLD='5')
        self.run_monitor()
        self.run_monitor()
        self.assertEqual(1, self.sends())

    def test_real_ai_failure_escalates_and_critical_recovery_is_sent_once(self):
        for _ in range(3):
            status = self.run_monitor(TEST_AI_CODE='502')
        self.assertTrue(status['alerts'][0].startswith('CRITICAL:'))
        self.assertEqual(2, self.sends())  # first warning, then confirmed incident
        self.run_monitor()
        self.run_monitor()
        self.assertEqual(3, self.sends())  # one actual critical recovery only

    def test_transport_error_and_partial_200_are_not_healthy(self):
        for code, curl_exit in (('000', '6'), ('200', '28')):
            status = self.run_monitor(TEST_AI_CODE=code, TEST_AI_CURL_EXIT=curl_exit)
            self.assertTrue(status['alerts'])
            self.assertEqual(int(code), status['http']['aiOrchestration']['code'])
            self.assertEqual(int(curl_exit), status['http']['aiOrchestration']['curlExit'])

    def test_failed_webhook_does_not_acknowledge_an_unsent_condition(self):
        self.run_monitor(TEST_AI_CODE='502', TEST_SEND_FAIL='1', TEST_AI_THRESHOLD='5')
        self.assertFalse((self.root / 'state/last-alert.fingerprint').exists())
        self.assertEqual(0, self.sends())
        self.run_monitor(TEST_AI_CODE='502', TEST_AI_THRESHOLD='5')
        self.assertEqual(1, self.sends())

    def test_legacy_warning_checkpoint_does_not_push_after_upgrade(self):
        state = self.root / 'state'
        state.mkdir()
        alerts = ['WARNING:http:ai-orchestration:000']
        (state / 'status.json').write_text(json.dumps({'alerts': alerts}))
        (state / 'last-alert.fingerprint').write_text(hashlib.sha256((alerts[0] + '\n').encode()).hexdigest())
        (state / 'last-alert.epoch').write_text('1')
        self.run_monitor(TEST_AI_CODE='502')
        self.assertEqual(0, self.sends())
