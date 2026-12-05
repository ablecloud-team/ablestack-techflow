#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys


EMPTY_FINGERPRINT = hashlib.sha256(b"").hexdigest()


def alert_fingerprint(alerts: list[str]) -> str:
    """Identify conditions, not fluctuating HTTP codes, percentages or counts."""
    keys = sorted({':'.join(alert.split(':')[:3]) for alert in alerts if alert})
    return hashlib.sha256(''.join(key + '\n' for key in keys).encode()).hexdigest()


def previous_checkpoint(root: Path) -> tuple[str, int]:
    fingerprint_path = root / 'last-alert.fingerprint'
    fingerprint = fingerprint_path.read_text().strip() if fingerprint_path.exists() else ''
    count_path = root / 'last-alert.critical-count'
    count = count_path.read_text().strip() if count_path.exists() else '0'
    critical = int(count) if count.isdigit() else 0
    try:
        alerts = json.loads((root / 'status.json').read_text())['alerts']
        if not isinstance(alerts, list) or not all(isinstance(row, str) for row in alerts):
            return fingerprint, critical
        legacy = hashlib.sha256(''.join(row + '\n' for row in alerts if row).encode()).hexdigest()
        canonical = alert_fingerprint(alerts)
        # Migrate only an acknowledged observation. Failed deliveries must retry.
        if fingerprint and fingerprint in {legacy, canonical}:
            return canonical, sum(row.startswith('CRITICAL:') for row in alerts)
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return fingerprint, critical


def ai_health_state(code: int, previous_failures: int, threshold: int = 3, curl_exit: int = 0) -> tuple[str, int]:
    if (code != 0 and not 100 <= code < 600) or previous_failures < 0 or not 1 <= threshold <= 120 or curl_exit < 0:
        raise ValueError('invalid AI health policy input')
    if code == 200 and curl_exit == 0:
        return 'none', 0
    failures = min(previous_failures + 1, threshold)
    return ('CRITICAL' if failures >= threshold else 'WARNING'), failures


def decide_notification(
    *,
    current_count: int,
    current_fingerprint: str,
    previous_fingerprint: str,
    last_sent_epoch: int,
    current_epoch: int,
    cooldown_seconds: int,
    current_critical_count: int | None = None,
    previous_critical_count: int | None = None,
) -> str:
    """Return alert, recovery, or none for the observed state transition."""
    state_changed = current_fingerprint != previous_fingerprint
    previous_alerting = bool(previous_fingerprint) and previous_fingerprint != EMPTY_FINGERPRINT
    critical = current_count if current_critical_count is None else current_critical_count
    previous_critical = previous_alerting if previous_critical_count is None else previous_critical_count > 0

    if current_count > 0:
        if state_changed or (critical > 0 and current_epoch - last_sent_epoch >= cooldown_seconds):
            return "alert"
        return "none"

    if previous_alerting and previous_critical and state_changed:
        return "recovery"
    return "none"


def main() -> int:
    if sys.argv[1:2] == ['fingerprint']:
        parser = argparse.ArgumentParser(description='Stable Community alert condition fingerprint')
        parser.add_argument('--alerts-file', required=True, type=Path)
        args = parser.parse_args(sys.argv[2:])
        print(alert_fingerprint(args.alerts_file.read_text().splitlines()))
        return 0
    if sys.argv[1:2] == ['checkpoint']:
        parser = argparse.ArgumentParser(description='Read acknowledged alert state with legacy migration')
        parser.add_argument('--state-root', required=True, type=Path)
        args = parser.parse_args(sys.argv[2:])
        fingerprint, critical = previous_checkpoint(args.state_root)
        print(f'{fingerprint or "-"} {critical}')
        return 0
    if sys.argv[1:2] == ['ai-health']:
        parser = argparse.ArgumentParser(description='Consecutive AI health failure severity')
        parser.add_argument('--code', required=True, type=int)
        parser.add_argument('--previous-failures', type=int, default=0)
        parser.add_argument('--threshold', type=int, default=3)
        parser.add_argument('--curl-exit', type=int, default=0)
        args = parser.parse_args(sys.argv[2:])
        severity, failures = ai_health_state(args.code, args.previous_failures, args.threshold, args.curl_exit)
        print(f'{severity} {failures}')
        return 0
    parser = argparse.ArgumentParser(description="Community alert transition policy")
    parser.add_argument("--current-count", required=True, type=int)
    parser.add_argument("--current-fingerprint", required=True)
    parser.add_argument("--previous-fingerprint", default="")
    parser.add_argument("--last-sent-epoch", default=0, type=int)
    parser.add_argument("--current-epoch", required=True, type=int)
    parser.add_argument("--cooldown-seconds", required=True, type=int)
    parser.add_argument("--current-critical-count", type=int)
    parser.add_argument("--previous-critical-count", type=int)
    args = parser.parse_args()
    print(
        decide_notification(
            current_count=args.current_count,
            current_fingerprint=args.current_fingerprint,
            previous_fingerprint=args.previous_fingerprint,
            last_sent_epoch=args.last_sent_epoch,
            current_epoch=args.current_epoch,
            cooldown_seconds=args.cooldown_seconds,
            current_critical_count=args.current_critical_count,
            previous_critical_count=args.previous_critical_count,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
