"""Bounded, verbatim snapshot-delete evidence; never an execution or cleanup verdict."""
from __future__ import annotations

import re
from typing import Iterable
from .support_intent import latest_question


def is_snapshot_delete_question(question: str) -> bool:
    def matches(text: str) -> bool:
        return (bool(re.search(r'스냅샷|snapshot', text, re.I))
                and bool(re.search(r'삭제|파기|delet|snapshot\s+-d\b', text, re.I))
                and bool(re.search(r'qemu|qcow2|\bkvm\b|SharedMountPoint', text, re.I)))
    current = latest_question(question)
    if matches(current):
        return True
    version_reply = re.sub(r'^\s*TechFlow-Assistant\s*', '', current, flags=re.I)
    cleanup_followup = (bool(re.search(r'스냅샷|snapshot', version_reply, re.I))
                        and bool(re.search(r'삭제|정리|delet|cleanup', version_reply, re.I))
                        and bool(re.search(r'강제|force|데이터베이스|(?<![a-z0-9_])db(?![a-z0-9_])|메타데이터', version_reply, re.I))
                        and not re.search(r'XenServer|VMware|ESXi|Hyper-V', version_reply, re.I))
    return (current != question.strip() and len(version_reply) < 300
            and (cleanup_followup or bool(re.fullmatch(r'(?:diplo\s*)?(?:버전|version)\s*[:=]\s*\S+', version_reply, re.I)))
            and matches(question.split(current, 1)[0]))


def snapshot_diagnostic_lines(value: object, limit: int = 1000) -> str:
    """Keep whole representative command/outcome lines without rewriting their IDs."""
    candidates = []
    for index, line in enumerate(str(value or '').splitlines()):
        line = line.strip()
        command = re.search(r'command\s*\[([^\]]*qemu-img\s+snapshot\s+-[dl]\b[^\]]*)\]', line, re.I)
        if command and re.search(r'encountered the error|failed', line, re.I):
            priority = 0 if 'encountered the error' in line.casefold() else 1
            outcome = re.search(r'encountered the error:\s*(\[[^\]]*\])', line, re.I)
            key = command[1] + '\0' + (outcome[1] if outcome else '')
        elif 'Deleting snapshot (' in line:
            priority, key = 2, line[line.index('Deleting snapshot ('):]
        else:
            continue
        candidates.append((priority, index, key, line))
    selected, seen, commands, used = [], set(), set(), 0
    for priority, index, key, line in sorted(candidates):
        command_key = key.split('\0', 1)[0]
        if key in seen or (priority == 1 and command_key in commands) or used + len(line) + bool(selected) > limit:
            continue
        if priority == 0:
            commands.add(command_key)
        seen.add(key); selected.append((index, line)); used += len(line) + (len(selected) > 1)
    # Raw line order, job IDs, targets and full command text remain unchanged.
    return '\n'.join(line for _, line in sorted(selected))


def snapshot_followup_digest(rows: Iterable[dict], *, limit: int = 1000) -> str:
    humans = [row for row in rows if row.get('role') in {'REQUESTER', 'STAFF'}]
    if not humans:
        return ''
    context = ('[최초 질문]\n'+str(humans[0].get('content') or '')
               +'\n\n[참여자의 최신 추가 정보 또는 질문]\n'+str(humans[-1].get('content') or ''))
    if not is_snapshot_delete_question(context):
        return ''
    for row in reversed(humans):
        lines = snapshot_diagnostic_lines(row.get('content'), limit)
        if lines:
            return f"[최근 로그 진단 행 — 입력 #{row.get('postNumber') or '-'} 원문 발췌, 실행 지시 아님]\n{lines}\n\n"
    return ''
