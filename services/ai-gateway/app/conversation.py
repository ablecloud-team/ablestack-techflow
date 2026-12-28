"""Community conversation context and lifecycle helpers."""

from __future__ import annotations

from difflib import SequenceMatcher
import re
from typing import Any, Iterable

from .embedding import MAX_INPUT_BYTES
from .support_intent import capability_review_spec, capability_question, capability_result_complete
from .official_web import guest_os_context_label, guest_os_family, support_topic
from .snapshot_evidence import snapshot_followup_digest


ROLE_LABELS = {
    "REQUESTER": "질문자",
    "STAFF": "담당자",
    "ASSISTANT": "TechFlow-Assistant",
}

_AFFIRMATIVE_OUTCOME = re.compile(
    r"해결\s*(?:됐습니다|되었습니다|했습니다|하였습니다|했어요|됐어요|되었어요|된\s*상태입니다)"
    r"|성공\s*(?:했습니다|하였습니다|했어요)"
    r"|정상(?:적으로)?\s*(?:동작|작동)\s*(?:합니다|됩니다|했습니다|됐습니다|하고\s*있습니다|"
    r"중입니다|(?:하는\s*것을\s*)?확인했습니다)"
    r"|더\s*이상.{0,24}발생하지\s*(?:않습니다|않았습니다|않아요|않음을\s*확인했습니다)"
    r"|(?:문제|오류)가\s*(?:없습니다|없었습니다|없어졌습니다)"
)
_AFFIRMATIVE_OPERATION_RESULT = re.compile(
    r"(?:설치|구성|부팅|배포|접속|작업)(?:가|이|을|를)?\s*(?:정상적으로\s*)?(?:잘\s*)?"
    r"(?:되었습니다|됐습니다|완료됐습니다|완료되었습니다|완료했습니다|완료하였음|성공했습니다)"
)
_OUTCOME_QUESTION = re.compile(
    r"[?？]|나요|까요|습니까|궁금|문의\s*(?:드립니다|합니다)|알려\s*주세요|"
    r"(?:인지|하는지|되는지|할지)(?:요)?\s*(?:[.!。]|$)",
    re.MULTILINE,
)
_OUTCOME_NON_REPORT = re.compile(
    r"가능성|추측|예상|기대|하세요|십시오|해\s*보세요|바랍니다|하면|한다면|"
    r"(?:다고|라는)\s*(?:합니다|들었|문구|메시지)"
)
_VMWARE_EXPORT_STAGE_ONLY = re.compile(
    r"(?<![a-z0-9_])(?:ovf|ova)[^.!?\r\n]{0,30}(?:내보내기|export)"
    r"[^.!?\r\n]{0,25}(?:성공|완료)", re.I,
)

_UNRESOLVED_UPDATE_PATTERNS = (
    re.compile(r"정상(?:적으로)?\s*(?:동작|작동)(?:을|를)?\s*(?:하|되)?지\s*(?:않|못)"),
    re.compile(r"(?:문제|오류|장애)(?:가|이)?\s*(?:해결|사라|없어)지\s*(?:않|못)"),
    re.compile(r"(?:해결|복구|성공)(?:되|하)?지\s*(?:않|못)"),
    re.compile(r"(?:계속|여전히|아직).{0,24}(?:실패|오류|문제|장애|동작하지|작동하지)"),
    re.compile(r"실패\s*(?:가|는)?\s*(?:일어납니다|발생합니다|납니다|합니다)"),
)

FOLLOWUP_OUTCOME_INSTRUCTION = (
    "최신 결과로 이전 가설을 갱신하고 확인된 사실과 추정을 구분하십시오. "
    "같은 호스트의 정상·실패 VM은 VM별 차이를 비교하되 원인을 단정하지 마십시오. "
    "찾지 못한 UI 자료 요청을 반복하지 말고, 근거 있는 읽기 전용 대안과 실행 위치·판정 기준을 먼저 안내하십시오. "
)

PROGRESSION_RETRY_INSTRUCTION = (
    "[진행성 재작성 필수]\n"
    "직전 답변의 설명과 점검 목록을 반복하지 마십시오. "
    "관련 제품 기능과 Source 근거에서 확인한 기초 진단과 해결책을 맨 먼저 쓰십시오. 첨부 화면에서는 상태 코드, "
    "API 명령, 컴포넌트 이름과 오류 문구를 읽어 Source 동작과 연결하십시오. 근거가 있는 정확한 CLI 명령, "
    "실행 위치, 정상 판정 기준을 포함하십시오. 원인을 확정하지 못해도 확인된 실패 분기와 안전한 점검 순서를 "
    "먼저 설명한 뒤, 아직 제공되지 않은 자료 한정으로 구체적인 명령 결과나 응답 본문을 요청하십시오. "
    "사용 방법이나 지원 범위를 묻는 질문은 장애 질문으로 바꾸지 말고 Source에서 확인한 기능 경로, 사전 조건, "
    "안전한 실행 순서와 성공 기준을 먼저 답하십시오."
)

ACTIONABILITY_RETRY_INSTRUCTION = (
    "[실행 안내 재작성 필수]\n"
    "Linux 운영 명령이나 로그 확인을 안내할 때는 실행 대상, SSH 또는 콘솔 접속 예시, 필요한 권한, "
    "서비스 조회일 때 정확한 systemd .service 이름, 복사 가능한 명령, 정상 판정 기준을 함께 쓰십시오. "
    "커널 로그는 journalctl -k와 시간 범위를 쓰며 서비스 이름을 요구하지 않습니다. "
    "Windows 이벤트 로그에는 Windows 접속 방법과 PowerShell 또는 이벤트 뷰어 경로를 안내하고 Linux 명령을 억지로 추가하지 마십시오. "
    "로그는 해당 OS의 정확한 로그 위치와 상태 변경 전후 시간 범위를 제시하십시오. "
    "공개 Community에 올리기 전에 BMC 암호, API Key, Token, Cookie와 내부 인프라 식별자를 마스킹하도록 안내하십시오. "
    "근거 없이 DB 수정, 서비스 재시작, 호스트 전원 작업을 제안하지 마십시오."
)

_IDENTIFIER_TOKEN = re.compile(r"(?<![A-Za-z0-9_.:/-])[A-Za-z]{8,48}(?![A-Za-z0-9_.:/-])")
_LITERAL_EVIDENCE = re.compile(r"```.*?```|`[^`]*`|https?://\S+", re.DOTALL | re.IGNORECASE)
_TYPO_PROTECTED_TERMS = {
    "available", "suspect", "checking", "degraded", "recovering", "recovered", "fencing", "fenced",
    "disabled", "enabled", "ineligible", "systemctl", "journalctl", "libvirtd", "virtqemud", "powershell",
    "community", "techflow", "assistant", "localhost",
}
_LINUX_OPERATION = re.compile(
    r"\b(?:sudo\s+)?(?:systemctl|journalctl|virsh|grep|tail|nc|qemu-img|df|iscsiadm|multipath|lsblk|pvs|lvs|pcs|usermod|passwd|podman|stat|exportfs|rpcinfo|ss|findmnt)\b",
    re.IGNORECASE,
)
_SSH_EXAMPLE = re.compile(r"\bssh(?:\s+-p\s+\S+)?\s+\S+@\S+", re.IGNORECASE)
_SERVICE_UNIT = re.compile(r"\b[a-zA-Z0-9_.@-]+\.service\b")


def _excerpt(value: object, limit: int) -> str:
    """Keep both ends of long support text so errors and final questions survive compaction."""
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    marker = "\n... [긴 내용 자동 압축] ...\n"
    if limit <= len(marker):
        return text[:limit]
    body_limit = limit - len(marker)
    head = (body_limit * 2) // 3
    return text[:head] + marker + text[-(body_limit - head):]


_SSH_DIAGNOSTIC = re.compile(
    r'no matching (?:host key type|key exchange method|cipher)|permission denied|'
    r'host key verification failed|remote host identification has changed|'
    r'connection (?:refused|timed out)|no route to host', re.IGNORECASE,
)


def _support_excerpt(value: object, limit: int) -> str:
    """Preserve bounded middle SSH failures as evidence, not just a log's healthy ends."""
    text = str(value or '').strip()
    ordinary = _excerpt(text, limit)
    if len(text) <= limit or limit < 300:
        return ordinary
    header = '\n[중간 진단 행 발췌 — 로그 자료]\n'
    budget = limit // 3 - len(header)
    snippets: list[str] = []
    for match in _SSH_DIAGNOSTIC.finditer(text):
        if budget < 64:
            break
        line_start = text.rfind('\n', 0, match.start()) + 1
        start = max(line_start, match.start() - 32)
        end = text.find('\n', match.end())
        end = len(text) if end < 0 else end
        stop = min(end, start + min(136, budget - 5))
        line = ('… ' if start > line_start else '') + text[start:stop].strip() + (' …' if stop < end else '')
        if not line or line in ordinary or line in snippets or len(line) + 1 > budget:
            continue
        snippets.append(line)
        budget -= len(line) + 1
        if len(snippets) == 2:
            break
    if not snippets:
        return ordinary
    block = header + '\n'.join(snippets)
    return _excerpt(text, limit - len(block)) + block


def _utf8_excerpt(value: object, limit: int) -> str:
    """Keep both ends of text within an exact UTF-8 byte budget."""
    text = str(value or "").strip()
    encoded = text.encode("utf-8")
    if len(encoded) <= limit:
        return text
    marker = "\n... [긴 내용 자동 압축] ...\n"
    marker_bytes = marker.encode("utf-8")
    if limit <= len(marker_bytes):
        return encoded[:limit].decode("utf-8", errors="ignore")
    body_limit = limit - len(marker_bytes)
    head_limit = (body_limit * 2) // 3
    tail_limit = body_limit - head_limit
    head = encoded[:head_limit].decode("utf-8", errors="ignore")
    tail = encoded[-tail_limit:].decode("utf-8", errors="ignore") if tail_limit else ""
    return head + marker + tail


def _plain_identifier_tokens(value: object) -> list[str]:
    text = _LITERAL_EVIDENCE.sub(" ", str(value or ""))
    return _IDENTIFIER_TOKEN.findall(text)


def probable_identifier_typos(
    prior_turns: Iterable[dict[str, Any]], current_text: object, *, limit: int = 3,
) -> tuple[tuple[str, str], ...]:
    """Find unique, low-risk identifier typos without changing the user's original text."""
    canonical: dict[str, str] = {}
    for item in prior_turns:
        if str(item.get("role") or "") != "ASSISTANT":
            continue
        for token in _plain_identifier_tokens(item.get("content")):
            canonical.setdefault(token.casefold(), token)
    if not canonical:
        return ()

    found: list[tuple[str, str]] = []
    for token in _plain_identifier_tokens(current_text):
        normalized = token.casefold()
        if normalized in canonical or normalized in _TYPO_PROTECTED_TERMS:
            continue
        candidates: list[tuple[float, str, str]] = []
        for expected, display in canonical.items():
            if expected in _TYPO_PROTECTED_TERMS or expected[:3] != normalized[:3]:
                continue
            if abs(len(expected) - len(normalized)) > 2:
                continue
            score = SequenceMatcher(None, normalized, expected).ratio()
            if score >= 0.90:
                candidates.append((score, expected, display))
        candidates.sort(key=lambda item: (-item[0], item[1]))
        if not candidates or (len(candidates) > 1 and candidates[0][0] == candidates[1][0]):
            continue
        found.append((token, candidates[0][2]))
        if len(found) == limit:
            break
    return tuple(found)


def _typo_guidance(candidates: Iterable[tuple[str, str]]) -> str:
    rows = list(candidates)
    if not rows:
        return ""
    mappings = "\n".join(f"- `{actual}` → `{expected}`" for actual, expected in rows)
    return (
        "[문맥상 오타 후보]\n"
        f"{mappings}\n"
        "원문을 변경하지 마십시오. 앞선 대화와 제공된 Source 근거가 정식 표기를 뒷받침하면 "
        "오타로 보고 진행한다고 한 문장으로 알린 뒤 핵심 증상 분석을 계속하십시오. "
        "오타 확인을 unknowns로 반복 요청하지 마십시오. 실제 화면·로그의 값일 가능성은 기초 답변 뒤에만 짧게 덧붙이십시오."
    )


def source_post_id(request: dict[str, Any]) -> str:
    """Return a stable identifier for legacy and Post-aware Community events."""
    return str(request.get("postId") or f"discussion-{request['discussionId']}-first")


def conversation_artifact_ids(
    turns: Iterable[dict[str, Any]],
    incoming: dict[str, Any],
    *,
    limit: int = 20,
) -> list[str]:
    """Keep the newest unique artifacts available throughout an unresolved conversation."""
    rows = [*list(turns), incoming]
    selected: list[str] = []
    for item in reversed(rows):
        for artifact_id in item.get("artifactIds") or []:
            value = str(artifact_id)
            if value and value not in selected:
                selected.append(value)
            if len(selected) == limit:
                return selected
    return selected


_CHAT_CONTINUATION = re.compile(
    r'앞서|방금|이어서|말한|(?:그|이)\s*(?:가상머신|VM|운영체제|명령|값|결과|출력(?:값)?)|'
    r'(?:같은|동일한|해당)\s*(?:가상머신|VM|운영체제|OS|명령)|'
    r'\b(?:that vm|same os|previous|earlier|the output|those values)\b', re.IGNORECASE)
_CHAT_TOPIC_RESET = re.compile(
    r'(?:다른|새로운?|별개|별도)\s*(?:질문|주제|가상머신|VM|운영체제|서버)|주제.{0,5}바꾸|'
    r'(?:운영체제|(?<![A-Za-z])OS)(?:를|가|이|는)?\s*(?:변경했|변경하였|변경된|변경한|변경\s*후|바꿨|바뀌었|바뀐)|'
    r'\bnew topic\b|\bunrelated\b|(?<![A-Za-z])(?:another|different|new)\s+(?:vm|machine|operating system|server|host)(?![A-Za-z])',
    re.IGNORECASE)
_CHAT_PRODUCT_SCOPE = re.compile(
    r'(?<![A-Za-z0-9_])(?:mold|cloudstack|glue|ceph|koral|kubernetes|wall|cubeos|bmc|hypervisor|host)(?![A-Za-z0-9_])|'
    r'몰드|글루|클라우드센터|관리\s*서버|KVM\s*호스트|호스트(?:에서|의|\s*운영체제)', re.IGNORECASE)
_CHAT_NEW_SUBJECT = re.compile(r'(?<![A-Za-z0-9_])(?:ssh|dns|docker|smb|cifs|mount|package)(?![A-Za-z0-9_])|네트워크|디스크|파일시스템|패키지|보안|마운트', re.IGNORECASE)
_CHAT_OUTPUT_REFERENCE = re.compile(r'출력|결과|판단|기준|해석|의미|뜻|그\s*값|이\s*값', re.IGNORECASE)
_CHAT_TOPIC_LABELS = {'TIME_SYNC': '시간 동기화', 'GUEST_AGENT': '게스트 에이전트 설치', 'SMB_MOUNT': 'SMB 공유 폴더 마운트'}


def _chat_followup_context(prior_turns: list[dict[str, Any]], question: str) -> str:
    """Carry a small user-provided environment hint only across an explicit continuation."""
    current_topic = support_topic(question)
    explicit_reference = bool(_CHAT_CONTINUATION.search(question))
    if ((not explicit_reference and current_topic not in _CHAT_TOPIC_LABELS)
            or _CHAT_TOPIC_RESET.search(question) or _CHAT_PRODUCT_SCOPE.search(question)):
        return ''
    current_family = guest_os_family(question)
    if current_family and current_family not in {'GENERIC_LINUX', 'GENERIC_GUEST_OS'}:
        return ''  # Current explicit OS/version always wins, including a change of OS.
    topic = None
    for turn in reversed(prior_turns):
        if turn.get('role') != 'USER':
            continue
        text = str(turn.get('content') or '')
        if _CHAT_PRODUCT_SCOPE.search(text):
            break
        if topic is None:
            topic = support_topic(text) or ('GENERAL_OS' if _CHAT_NEW_SUBJECT.search(text) else None)
        label = guest_os_context_label(text)
        if label:
            if not explicit_reference and topic != current_topic:
                return ''
            family = guest_os_family(label)
            if current_family == 'GENERIC_LINUX' and family in {'WINDOWS','MACOS','FREEBSD','AIX','SOLARIS'}:
                return ''
            hint = f'이전 사용자 질문에 명시된 환경(연속 질문 참고): {label}.'
            if (current_topic in {None, 'GENERAL_OS'} and topic in _CHAT_TOPIC_LABELS
                    and _CHAT_OUTPUT_REFERENCE.search(question) and not _CHAT_NEW_SUBJECT.search(question)):
                hint += f' 이전 사용자 질문 주제: {_CHAT_TOPIC_LABELS[topic]}.'
            return hint + '\n사용자의 현재 질문 원문:\n'
        if guest_os_family(text) or _CHAT_TOPIC_RESET.search(text):
            break  # Do not walk past ambiguous OS statements or an explicit topic reset.
    return ''


def build_chat_question(
    prior_turns: Iterable[dict[str, Any]],
    current_question: str,
    *,
    limit: int = MAX_INPUT_BYTES,
) -> str:
    """Build a Chat prompt bounded by the downstream embedding UTF-8 limit."""
    capability = capability_review_spec(current_question)
    if capability:
        return capability_question(capability, limit=limit)
    instruction = (
        "같은 사용자의 기술지원 대화입니다. 이전 맥락을 유지하되 현재 질문을 우선하고, "
        "DOC, ABLESTACK Diplo 현재 코드, 관련 제품 코드 전체, ABLESTACK Europa 프리뷰를 순서대로 "
        "검토해 친절하고 쉬운 말로 답하세요. 일반 가상머신 운영체제의 설정·운영 질문은 해당 운영체제의 "
        "승인된 공식 문서나 도메인 제한 공식 검색 결과를 사용해 실행 가능한 명령과 확인 기준을 먼저 답하세요. "
        "게스트 운영체제 절차를 답할 수 있는데 ABLESTACK 버전이나 관리 서버·호스트 로그를 먼저 요구하지 마세요. "
        "정보가 부족하면 기초 답변 뒤에 다음 분기를 판단하는 자료만 구체적으로 요청하세요."
    )
    current_prefix = "\n\n현재 질문:\n"
    history_prefix = "\n\n이전 대화:\n"
    fixed_bytes = len((instruction + current_prefix + history_prefix).encode("utf-8"))
    current_budget = max(0, min(limit // 2, limit - fixed_bytes))
    turns = list(prior_turns)
    context_hint = _chat_followup_context(turns, current_question)
    current = current_prefix + _utf8_excerpt(context_hint + current_question, current_budget)
    remaining = max(0, limit - len((instruction + current + history_prefix).encode("utf-8")))
    rows = [
        f"{'사용자' if item.get('role') == 'USER' else '전문 엔지니어'}: "
        f"{_utf8_excerpt(item.get('content'), 2000)}"
        for item in turns[-12:]
    ]
    while rows and len("\n".join(rows).encode("utf-8")) > remaining:
        rows.pop(0)
    joined = "\n".join(rows)
    transcript = history_prefix + joined if rows else ""
    prompt = instruction + transcript + current
    if len(prompt.encode("utf-8")) > limit:
        raise ValueError("Chat prompt exceeds the UTF-8 byte boundary")
    return prompt


def _resolution_report_text(value: object) -> str:
    text = re.sub(r'```.*?```|\[quote[^\]]*\].*?\[/quote\]|<blockquote\b[^>]*>.*?</blockquote>',
                  '', str(value or ''), flags=re.S | re.I)
    return '\n'.join(line for line in text.splitlines() if not line.lstrip().startswith('>')).strip()


def _has_affirmative_resolution(text: str, *, include_operation_result: bool) -> bool:
    if any(pattern.search(text) for pattern in _UNRESOLVED_UPDATE_PATTERNS):
        return False
    for sentence in re.split(r'(?<=[.!?。])\s+|[\r\n]+', text):
        if _OUTCOME_QUESTION.search(sentence) or _OUTCOME_NON_REPORT.search(sentence):
            continue
        if _VMWARE_EXPORT_STAGE_ONLY.search(sentence):
            # Export finished, not the VMware-to-KVM import that is being discussed.
            continue
        if _AFFIRMATIVE_OUTCOME.search(sentence) or (
            include_operation_result and _AFFIRMATIVE_OPERATION_RESULT.search(sentence)
        ):
            return True
    return False


def is_resolution_progress_update(value: object) -> bool:
    """An acknowledgment must not replace a new question in the current turn."""
    text = _resolution_report_text(value)
    return not _OUTCOME_QUESTION.search(text) and _has_affirmative_resolution(
        text, include_operation_result=False,
    )


def is_confirmed_resolution_report(value: object) -> bool:
    """Recognize an affirmative human outcome, not a question, quotation or proposed fix."""
    return _has_affirmative_resolution(_resolution_report_text(value), include_operation_result=True)


def resolution_progress_result(value: object) -> dict[str, Any] | None:
    """Return a deterministic, source-safe follow-up for a confirmed successful outcome."""
    if not is_resolution_progress_update(value):
        return None
    normalized = str(value or "").casefold()
    tag_resolution = (
        "물리네트워크" in normalized
        and "오퍼링" in normalized
        and "태그" in normalized
    )
    summary = "조치 후 문제가 더 이상 발생하지 않는다는 결과를 확인했습니다."
    diagnoses = []
    actions = [
        "실제로 적용한 조치와 정상 동작을 확인한 결과를 운영 기록에 남겨 주세요.",
        "문제 해결에 기여한 답변을 해결 답변으로 선택하면 전체 대화를 Knowledge Base 문서로 정리할 수 있습니다.",
    ]
    if tag_resolution:
        summary = (
            "물리 네트워크 태그와 네트워크 오퍼링 태그를 일치시킨 뒤 요청 실패가 더 이상 발생하지 않는다는 "
            "결과를 확인했습니다."
        )
        diagnoses.append({
            "title": "태그 불일치로 대상 물리 네트워크에 사용할 네트워크 오퍼링을 찾지 못한 설정 문제",
            "likelihood": "HIGH",
            "evidenceIds": [],
        })
        actions.insert(
            0,
            "재발을 막으려면 물리 네트워크와 네트워크 오퍼링의 태그를 동일한 값으로 관리하고 생성 전 두 값을 대조하세요.",
        )
    return {
        "state": "ANSWERED",
        "report": {
            "state": "ANSWERED",
            "summary": summary,
            "observedFacts": ["질문자가 조치 후 동일한 문제가 더 이상 발생하지 않는다고 확인했습니다."],
            "diagnoses": diagnoses,
            "recommendedActions": actions,
            "unknowns": [],
            "confidence": "HIGH" if tag_resolution else "MEDIUM",
            "citationsUsed": [],
            "artifactEvidence": [],
            "currentAssessment": "CURRENT_CONFIG_ERROR" if tag_resolution else "CURRENT_NORMAL",
            "previewAssessment": "NOT_APPLICABLE",
            "previewGuidance": None,
            "abstainReason": None,
        },
        "citations": [],
        "generationProviderCalled": False,
        "providerProfileId": None,
    }


def standalone_kvm_import_result(value: object) -> dict[str, Any] | None:
    """Return a source-reviewed baseline for Standalone KVM to HCI imports."""
    normalized = str(value or "").casefold()
    source = any(marker in normalized for marker in (
        "standalone", "스탠드얼론", "외부 kvm", "원격 ablestack", "독립 kvm", "kvm 호스트",
    ))
    destination = any(marker in normalized for marker in (
        "hci", "mold", "클러스터", "cluster", "ablestack으로", "ablestack 환경",
    ))
    migration = any(marker in normalized for marker in (
        "v2v", "가져오기", "이관", "마이그레이션", "migration", "import",
    ))
    if not (source and destination and migration):
        return None

    return {
        "state": "ANSWERED",
        "report": {
            "state": "ANSWERED",
            "summary": (
                "Standalone이 KVM/libvirt 환경이라면 VMware 전용 v2k가 아니라 Mold의 "
                "'원격 ABLESTACK 호스트에서 인스턴스 가져오기' 기능을 사용해야 합니다."
            ),
            "observedFacts": [
                "Standalone의 가상머신을 운영 중인 ABLESTACK HCI로 옮기려 합니다.",
                "내장 도구를 시도했지만 정상적으로 동작하지 않았습니다.",
            ],
            "diagnoses": [{
                "title": (
                    "외부 KVM 가져오기 경로가 아닌 VMware용 v2k를 선택했거나, "
                    "원본 VM 전원·원격 libvirt·SSH·임시 공간 조건 중 하나가 충족되지 않았을 수 있습니다."
                ),
                "likelihood": "MEDIUM",
                "evidenceIds": [],
            }],
            "recommendedActions": [
                (
                    "Mold ROOT 관리자 화면에서 도구 → 인스턴스 가져오기-내보내기 → "
                    "원격 ABLESTACK 호스트에서 인스턴스 가져오기를 선택합니다. "
                    "VMware에서 ABLESTACK 클러스터로 가져오기는 이 경우의 경로가 아닙니다."
                ),
                (
                    "원본 Standalone KVM 호스트에 `ssh -p <SSH_PORT> <HOST_ADMIN>@<STANDALONE_HOST>`로 접속해 "
                    "관리자 권한으로 `sudo virsh list --all`을 실행합니다. 가져올 VM의 State가 shut off이면 정상입니다."
                ),
                (
                    "대상 HCI KVM 호스트에서 `nc -vz <STANDALONE_HOST> 16509`와 "
                    "`nc -vz <STANDALONE_HOST> 22`를 실행합니다. 두 연결이 모두 succeeded이면 원격 libvirt 조회와 "
                    "SSH 디스크 복사 경로가 준비된 것입니다. 16509는 승인된 관리망에서만 허용하십시오."
                ),
                (
                    "원본 Standalone KVM 호스트에서 `qemu-img --version`과 `df -h <TEMP_PATH>`를 실행합니다. "
                    "버전이 출력되고 임시 경로에 가장 큰 원본 디스크의 변환본을 저장할 여유 공간이 있으면 정상입니다."
                ),
                (
                    "마법사에서 원본 VM, 대상 서비스 오퍼링, 각 데이터 디스크 오퍼링과 대상 네트워크를 매핑한 뒤 가져오기를 실행합니다. "
                    "작업 완료 후 대상 VM이 Stopped 상태로 등록되고 모든 볼륨과 NIC가 보이면 성공입니다. "
                    "대상 부팅과 네트워크 확인 전에는 원본 VM을 삭제하지 마십시오."
                ),
            ],
            "unknowns": [
                "사용한 ABLESTACK Diplo 버전과 선택한 마법사 이름을 알려주세요.",
                "실패한 마법사 단계와 화면에 표시된 오류 전문을 알려주세요. SSH 비밀번호와 API 키는 제거해 주세요.",
                (
                    "위 점검이 모두 정상이면 관리 서버의 /var/log/cloudstack/management/management-server.log와 "
                    "대상 KVM 호스트의 /var/log/cloudstack/agent/agent.log에서 작업 시각 전후의 importVm, GetRemoteVms, "
                    "CopyRemoteVolume 또는 Failed to import 줄을 알려주세요. 비밀번호·토큰은 삭제하고 내부 IP·호스트명·전체 UUID는 "
                    "일관된 별칭으로 마스킹해 주세요."
                ),
            ],
            "confidence": "HIGH",
            "citationsUsed": [],
            "artifactEvidence": [],
            "currentAssessment": "INSUFFICIENT_EVIDENCE",
            "previewAssessment": "NOT_APPLICABLE",
            "previewGuidance": None,
            "abstainReason": None,
        },
        "citations": [],
        "generationProviderCalled": False,
        "providerProfileId": None,
    }


def windows11_diplo43_tpm_result(value: object, prior_turns: Iterable[dict[str, Any]] = ()) -> dict[str, Any] | None:
    """Keep Windows requirements separate from a released Mold capability and an observed failure."""
    current = str(value or '').casefold()
    history = '\n'.join(str(turn.get('content') or '').casefold() for turn in prior_turns
                        if turn.get('role') == 'REQUESTER')
    context = current + '\n' + history
    windows11 = r'(?:windows|윈도우(?:즈)?)\s*11(?!\d)'
    versions = re.findall(r'(?<![\d.])4\.\d+(?:\.\d+)?(?![\d.])', current) or re.findall(
        r'(?<![\d.])4\.\d+(?:\.\d+)?(?![\d.])', history,
    )
    if (not re.search(windows11, context) or not versions or versions[-1] not in {'4.3', '4.3.0', '4.3.1', '4.3.2'}
            or not any(term in context for term in ('diplo', '디플로', 'ablestack', '에이블스택', 'mold', '몰드'))):
        return None
    if any(term in context for term in ('vmware', 'xenserver', 'hyper-v')):
        return None
    if any(term in current for term in ('디스크가 보이지', '디스크가 안 보', '스토리지 드라이버', 'virtio', 'bitlocker', '비트로커')):
        return None
    if not ('tpm' in current or (re.search(windows11, current) and any(term in current for term in (
        '지원', '최소', '요구 사항', '요구사항', '실행할 수 없',
    )))):
        return None
    if not any(term in current for term in ('?', '나요', '까요', '알려', '방법', '문의', '확인')):
        return None

    commit = 'b58a48992685d16b61f07e66c04b8c0bad4219b9'
    return {
        'state': 'ANSWERED', 'answerIntent': 'PROCEDURE', 'generationProviderCalled': False,
        'citations': [
            {'repository': 'ablecloud-team/ablestack-cloud', 'branch': 'ABLESTACK-4.3.0', 'commit': commit,
             'sourceProfileId': 'CLOUD_DIPLO', 'path': 'ui/src/views/compute/DeployVM.vue',
             'startLine': 583, 'endLine': 628},
            {'repository': 'ablecloud-team/ablestack-cloud', 'branch': 'ABLESTACK-4.3.0', 'commit': commit,
             'sourceProfileId': 'CLOUD_DIPLO', 'path': 'ui/src/views/compute/DeployVM.vue',
             'startLine': 1874, 'endLine': 1878},
            {'repository': 'ablecloud-team/ablestack-docs', 'branch': 'master',
             'commit': '50d50ad6c8c548dc58db866ca28b4cbb43cc74d0', 'sourceProfileId': 'SHARED_DOCS',
             'path': 'docs/userGuide/vms/windows-guide-prepare-vm.md', 'startLine': 183, 'endLine': 211},
            {'repository': 'OFFICIAL_EXTERNAL_DOCUMENTATION', 'sourceProfileId': 'CURATED_PLATFORM_REFERENCE',
             'sourceKind': 'OFFICIAL_EXTERNAL_DOCUMENTATION',
             'sourceLocator': 'https://learn.microsoft.com/en-us/windows/whats-new/windows-11-requirements',
             'path': 'Windows 11 requirements'},
        ],
        'report': {
            'summary': 'Windows 11을 공식 요구 사항에 맞춰 설치하려면 VM에 가상 TPM 2.0이 필요합니다. '
                       'Diplo 4.3 계열의 Mold/KVM VM 생성 마법사에는 TPM Version 2.0 옵션이 있습니다. '
                       '다만 설치 프로그램의 일반적인 최소 요구 사항 메시지만으로 TPM이 실제로 꺼져 있었는지, '
                       '또는 TPM만 바꾸면 해결되는지는 알 수 없습니다.',
            'observedFacts': [], 'diagnoses': [], 'artifactEvidence': [],
            'recommendedActions': [
                'Mold의 컴퓨트 → 가상머신 → 가상머신 추가에서 Windows 11 ISO를 선택한 뒤 '
                '확장 모드 → 고급 설정 표시에서 TPM Version 2.0, 부팅 유형 EFI(UEFI), 부팅 모드 SECURE를 선택하세요.',
                '컴퓨트 오퍼링에서 호환되는 CPU와 vCPU 2개 이상, 메모리 4GB 이상을 확인하세요. '
                'Windows 11의 저장 공간 최소 요구 사항은 64GB이고, Mold 설치 가이드의 디스크 오퍼링 기준은 100GB 이상입니다.',
                '설치 화면에서 같은 오류 없이 다음 단계로 진행되는지 확인하세요. '
                '이미 쓰고 있는 VM의 펌웨어를 임의로 바꾸거나 기존 VM·디스크를 삭제하지 마세요.',
            ],
            'unknowns': ['TPM 옵션이 보이지 않거나 설정 후에도 계속 막히면, '
                         '실제 4.3.x 빌드와 TPM·EFI/SECURE·vCPU·메모리·디스크 설정을 확인해 주세요.'],
            'confidence': 'HIGH', 'currentAssessment': 'INSUFFICIENT_EVIDENCE',
            'previewAssessment': 'NOT_APPLICABLE', 'previewGuidance': None, 'citationsUsed': [], 'abstainReason': None,
        },
    }


def snapshot_memory_support_result(value: object, context: str = '') -> dict[str, Any] | None:
    """Explain the reviewed KVM strategy rejection without replacing memory with disk-only goals."""
    current = str(value or '').casefold()
    error = 'kvm does not support the type of snapshot requested'
    related = ('스냅샷' in current and '메모리' in current) or error in current
    if not related or error not in (current + context.casefold()):
        return None
    return {'state':'ANSWERED', 'answerIntent':'EXPLANATION', 'generationProviderCalled':False,
        'providerProfileId':None, 'citations':[], 'report':{
            'summary':'메모리를 포함한 VM 스냅샷이 목적이라면 메모리 옵션을 끄는 것은 같은 목적의 해결책이 아닙니다. '
                      '또 KVM에서 메모리 스냅샷이 무조건 불가능한 것도 아닙니다. 이 오류는 요청한 메모리 포함 여부와 '
                      '연결 볼륨 형식에 맞는 스냅샷 처리 경로를 찾지 못했다는 뜻이므로 기본 스토리지 종류와 각 볼륨 형식을 함께 확인해야 합니다.',
            'recommendedActions':[
                '파일 기반 기본 스토리지(NFS, SharedMountPoint 등)에서 ROOT와 모든 연결 데이터 볼륨이 QCOW2이면 '
                '메모리 포함 VM 스냅샷의 기본 처리 경로가 선택될 수 있습니다. VM이 실행 중이어야 하고, '
                '암호화된 ROOT 볼륨·공유 볼륨 등 별도의 제한도 충족해야 하므로 파일 스토리지라는 이름만으로 성공을 보장하지는 않습니다.',
                'Glue RBD에서 사용하는 RAW 볼륨, RAW 블록 볼륨 또는 QCOW2와 RAW가 섞인 구성은 '
                '확인한 기본 메모리 스냅샷 경로의 “모든 볼륨 QCOW2” 조건을 충족하지 않습니다. '
                'PowerFlex 전용 경로도 메모리 포함 요청은 받지 않습니다. CLVM은 별도의 VM 스냅샷 제한이 있습니다. '
                '디스크 전용 스냅샷이 된다고 메모리 상태 저장까지 지원된다는 뜻은 아닙니다.',
                'kvm.snapshot.enabled는 KVM 볼륨 스냅샷 관련 설정입니다. VM의 디스크 전용 스토리지 스냅샷 경로는 '
                'kvm.vmstoragesnapshot.enabled를 사용하며 메모리 포함 요청은 받지 않습니다. '
                '어느 설정을 켜거나 Guest Agent를 업데이트하는 것으로 RAW 볼륨의 메모리 스냅샷 지원이 추가되지는 않습니다. '
                'Guest Agent 버전만을 원인으로 단정하거나 이미 알려주신 설정·버전을 반복 확인할 필요는 없습니다.',
                'Mold의 대상 VM → 볼륨에서 ROOT와 모든 데이터 볼륨의 기본 스토리지 풀 및 실제 형식(QCOW2/RAW)을 확인해 주세요. '
                '화면에 형식이 없다면 관리자가 listVolumes와 listStoragePools 조회 결과로 대조할 수 있습니다. '
                '첨부된 생성 창만으로는 스토리지 형식을 알 수 없으므로 현재 구성이 RBD인지 파일 기반인지 추정하지 않겠습니다.',
                'RBD/RAW로 확인되면 현재 구성에서 메모리 포함 복원 지점을 만드는 지원 경로가 없습니다. '
                '메모리 상태 보존이 꼭 필요하면 지원되는 파일/QCOW2 구성으로의 이전 또는 별도 검증된 방식이 필요하며, '
                '운영 디스크를 임의 변환하거나 저장소를 즉시 바꾸기보다 호환성과 이전 절차를 먼저 검토해야 합니다. '
                '모든 볼륨이 QCOW2인데도 같은 오류가 나면 그때 실제 볼륨 형식 등록과 해당 버전의 전략 선택을 확인해야 합니다. '
                'VM 정지나 메모리 옵션 해제는 실행 중 메모리 보존이라는 요구의 해결책으로 제시하지 않겠습니다.'
            ], 'unknowns':['아직 필요한 정보는 해당 VM의 ROOT 및 데이터 볼륨별 기본 스토리지 종류와 실제 형식입니다. '
                           '이 정보가 있어야 현재 구성에서 메모리 포함 VM 스냅샷을 지원하는지 판정할 수 있습니다.'],
            'observedFacts':[], 'diagnoses':[], 'artifactEvidence':[], 'confidence':'HIGH',
            'currentAssessment':'INSUFFICIENT_EVIDENCE','previewAssessment':'NOT_APPLICABLE',
            'previewGuidance':None,'citationsUsed':[],'abstainReason':None}}


def ccvm_storage_security_result(value: object, context: str = '') -> dict[str, Any] | None:
    """Reviewed container ownership and CCVM NFS hardening, with no console inference."""
    latest = str(value or '').casefold()
    combined = latest + '\n' + context.casefold()
    if not any(term in combined for term in ('ccvm', 'mold', '몰드')):
        return None
    if not any(term in latest for term in ('overlay', 'containers/storage', 'podman', '소유', 'uid', 'gid', 'nfs', '보안', '예외')):
        return None
    version = re.search(r'(?:diplo\s+v?|ablecube-v)(\d+\.\d+\.\d+)', combined)
    if version and version[1] != '4.7.2':
        return None
    ownership = '/var/lib/containers/storage/overlay' in combined or (
        any(term in combined for term in ('overlay', 'podman'))
        and any(term in combined for term in ('소유', 'uid', 'gid', 'owner'))
    )
    nfs = bool(re.search(r'\bnfs\b|nfsd|nfs-server', combined)) and any(
        term in combined for term in ('보안', '불필요', '비활성', '예외', 'security', 'hardening')
    )
    if not ownership and not nfs:
        return None
    summary: list[str] = []
    if 'consoleaccessmanagerimpl' in context.casefold() or 'ccvm의 console proxy' in context.casefold():
        summary.append('앞선 답변에서 이 경로를 CCVM의 콘솔 중계 기능과 연결한 설명을 정정합니다. '
                       'CCVM은 Mold 관리 서버이며, overlay 경로만으로 특정 컨테이너나 콘솔 구성요소를 정할 수 없습니다.')
    actions: list[str] = []
    if ownership:
        summary.append('`/var/lib/containers/storage/overlay` 아래 파일은 컨테이너 이미지·실행 계층의 일부일 수 있으므로 파일별로 바로 삭제하거나 '
                       '소유권을 바꾸는 방식으로 조치하지 않습니다. “소유자 없음”은 숫자 UID/GID를 호스트의 계정 이름으로 '
                       '변환하지 못했다는 뜻일 수 있어, 실제 이미지의 소유권 문제인지 먼저 구분해야 합니다.')
        actions.extend([
            '파일이 발견된 CCVM 관리 서버에 `ssh -p <SSH_PORT> <ADMIN>@<CCVM_MANAGEMENT_IP>`로 관리자 접속하십시오. '
            '생략하지 않은 경로를 FULL_OVERLAY_PATH 자리에 넣고 '
            "`sudo stat -c '%n uid=%u gid=%g user=%U group=%G mode=%a' -- '<FULL_OVERLAY_PATH>'`를 실행합니다. "
            '숫자 UID/GID와 계정 이름을 구분해서 보십시오. user/group이 UNKNOWN이라고 표시돼도 숫자 소유자가 사라진 것은 아닙니다. '
            '`getent passwd <NUMERIC_UID>`와 `getent group <NUMERIC_GID>`는 해당 CCVM OS에서 이름이 해석되는지 확인하는 명령입니다.',
            '같은 CCVM 관리 서버에서 `sudo podman ps -a --format "{{.Names}} {{.Image}} {{.Status}}"`로 실행·정지 컨테이너를 확인하고, '
            "`sudo podman container inspect --format '{{.Name}} {{.GraphDriver.Data.UpperDir}} {{.GraphDriver.Data.LowerDir}}' <CONTAINER_NAME>`로 "
            '문제 경로가 어느 컨테이너 계층에 속하는지 대조하십시오. LowerDir가 짧은 링크 경로로 표시되면 실제 가리키는 경로로 비교합니다. 실행 중인 컨테이너는 '
            '`sudo podman exec <CONTAINER_NAME> getent passwd <NUMERIC_UID>`와 '
            '`sudo podman exec <CONTAINER_NAME> getent group <NUMERIC_GID>`로 내부 계정도 비교할 수 있습니다. '
            '사용자 네임스페이스를 쓰면 호스트 UID/GID와 내부 ID가 다를 수 있으므로 ID 매핑을 확인한 뒤 비교해야 합니다. '
            'getent가 없는 최소 이미지에서는 이미지의 계정 정의·빌드 자료로 확인하며, 조회 명령이 없다는 것을 소유자 부재로 해석하지 않습니다. '
            '정지 컨테이너를 이 확인만을 위해 임의로 시작할 필요는 없습니다. 정상 기준은 이미지·컨테이너와 숫자 ID의 대응 관계가 '
            '설명되는 것입니다. 실행 목록에 없다는 이유만으로 사용하지 않는 계층이라고 판단하지 마십시오.',
            '호스트에서만 이름이 해석되지 않고 컨테이너 이미지의 정상 소유권으로 확인되면 그 대응 자료를 보안 점검 증빙으로 '
            '제출하고 컨테이너 저장소에 맞는 점검 범위를 협의하십시오. 이미지 내부에서도 잘못된 소유권으로 확인되면 '
            '이미지를 수정·업데이트해 교체하는 방식으로 조치합니다. 중지 컨테이너·이미지·공유 계층의 참조를 모두 확인하기 전에는 '
            '컨테이너 저장소를 직접 삭제하거나 일괄 정리하지 마십시오. overlay 안의 shadow 파일 내용도 공유하지 마십시오.',
        ])
    if nfs:
        summary.append('NFS는 “불필요한 서비스”인지부터 확인해야 합니다. 검토한 Diplo 4.7.2의 CCVM 구성은 /nfs를 내보내고 '
                       'nfs-server.service를 활성화하며 /nfs/secondary에 시스템 VM 템플릿을 준비합니다. '
                       '이 저장소를 사용 중이라면 NFS를 유지해야 합니다. nfsd라는 서비스나 예전 inetd 설정 파일이 없다는 사실만으로 '
                       'NFS 미사용 예외를 결정할 수는 없습니다.')
        actions.extend([
            'CCVM 관리 서버에 `ssh -p <SSH_PORT> <ADMIN>@<CCVM_MANAGEMENT_IP>`로 관리자 접속해 '
            '`sudo systemctl status nfs-server.service --no-pager -l`, `sudo exportfs -v`, '
            '`findmnt -M /nfs`, `sudo ss -lntup`를 확인하십시오. '
            'nfs-server.service는 active (exited)로 보여도 동작 중일 수 있습니다. '
            '컨테이너에서 제공되는 서비스도 있다면 관리자 권한의 `sudo podman ps -a` 결과와 함께 확인하십시오. '
            'Mold의 기본·보조 스토리지에 등록한 NFS 주소가 '
            '이 CCVM의 /nfs/primary 또는 /nfs/secondary를 사용하는지도 대조합니다. 2049의 실제 리스닝과 내보내기 경로를 '
            '함께 확인해야 하며, 111 포트는 RPC 서비스용이므로 그 포트 하나만으로 NFS 사용 여부를 정하지 않습니다.',
            '실제 등록된 스토리지가 CCVM의 NFS를 사용한다면 필요한 서비스로 소명하고, 접근 허용 범위 조정은 필요한 클라이언트를 '
            '확인한 변경 계획으로 진행하십시오. 서비스·내보내기·스토리지 연결과 컨테이너 쪽 사용까지 모두 없는 경우에만 '
            '“미설치·미사용” 증빙으로 해당 점검 항목의 적용 제외를 협의할 수 있습니다. '
            '존재하지 않는 /etc/inetd.conf나 /etc/xinetd.d/를 새로 만들 필요는 없습니다. '
            '정상 기준은 필요한 Mold 스토리지 접근을 유지하면서 실제 사용 상태에 맞는 보안 판정 근거를 확보하는 것입니다.',
        ])
    citations = [{
        'sourceProfileId': 'COCKPIT_DIPLO', 'repository': 'ablecloud-team/ablestack-cockpit-plugin',
        'branch': 'ABLESTACK-4.7.2', 'commit': '9d294e4d591f855b9a33a39e74763a3c5d7d622e',
        'path': 'shell/host/ccvm_bootstrap.sh', 'startLine': 62, 'endLine': 132, 'sourceKind': 'SOURCE_CODE',
    }, {
        'sourceProfileId': 'CURATED_PLATFORM_REFERENCE', 'repository': 'OFFICIAL_EXTERNAL_DOCUMENTATION',
        'path': 'https://docs.podman.io/en/latest/markdown/podman-inspect.1.html', 'startLine': 1, 'endLine': 1,
        'sourceKind': 'OFFICIAL_EXTERNAL_DOCUMENTATION',
    }]
    if not nfs:
        citations = citations[1:]
    needed = []
    if ownership:
        needed.append('파일의 숫자 UID/GID와 필터링한 컨테이너 계층 정보')
    if nfs:
        needed.append('NFS 서비스·내보내기 상태 및 Mold에 등록된 저장소 주소의 대응 관계')
    return {'state': 'ANSWERED', 'answerIntent': 'PROCEDURE', 'generationProviderCalled': False,
            'providerProfileId': None, 'citations': citations, 'report': {
                'summary': '\n\n'.join(summary), 'recommendedActions': actions,
                'unknowns': ['판정이 어려우면 CCVM 관리 서버에서 확인한 ' + ', '.join(needed) + '만 알려주세요. 전체 shadow 내용이나 전체 podman inspect 출력은 '
                    '보내지 마십시오. 암호·토큰은 제거하고 IP·호스트명·컨테이너 ID는 일관된 별칭으로 마스킹하십시오.'],
                'diagnoses': [], 'observedFacts': [], 'artifactEvidence': [], 'confidence': 'HIGH',
                'currentAssessment': 'INSUFFICIENT_EVIDENCE', 'previewAssessment': 'NOT_APPLICABLE',
                'previewGuidance': None, 'citationsUsed': [], 'abstainReason': None,
            }}


def classify_shadow_password_field(field: str) -> str:
    """Classify password markers without exposing a hash or treating one as an algorithm."""
    if not field:
        return 'EMPTY_PASSWORD'
    if re.fullmatch(r'[!*]+', field):
        return 'PASSWORD_AUTH_DISABLED'
    if field.startswith('!') and field.lstrip('!').startswith('$'):
        return 'LOCKED_HASH'
    if field.startswith('$'):
        return 'PASSWORD_HASH'
    return 'OTHER'


def sync_account_hardening_result(value: object, context: str = '') -> dict[str, Any] | None:
    """Reviewed CubeOS system-account guidance; never confuse it with sync/rsync operations."""
    current = str(value or '')
    latest = current.casefold()
    combined = (current + '\n' + context).casefold()
    if not re.search(r'(?<![a-z0-9_])sync(?![a-z0-9_])', combined):
        return None
    account_terms = ('계정', 'shadow', 'nologin', '비밀번호', '패스워드', '로그인', '잠금', '잠그', '암호화', '셸')
    if not any(term in latest for term in account_terms) and 'sync:' not in latest:
        return None
    if any(term in latest for term in ('ldap', 'active directory', '도메인 계정', 'ntp', 'chrony', '시간 동기화')) and 'shadow' not in latest:
        return None
    match = re.search(r'(?i)(?<![a-z0-9_])sync:([!*$./0-9a-z]*)', current)
    field = match[1].rstrip(']),') if match else None
    if field is not None and classify_shadow_password_field(field) != 'PASSWORD_AUTH_DISABLED':
        # Real hashes require separate algorithm assessment, including locked weak hashes.
        return None
    version = re.search(r'(?:ablecube-v|diplo\s+v?)(\d+\.\d+\.\d+)', combined)
    if version and version[1] != '4.7.2':
        return None
    marker_explanation = (
        f'보내주신 `sync:{field}`의 `{field}`는 비밀번호 해시가 아니라 비밀번호 인증을 사용할 수 없게 하는 표시입니다. '
        if field is not None else 'shadow의 sync 비밀번호 칸이 `*` 또는 `!` 같은 잠금 표시라면 비밀번호 인증을 사용할 수 없는 상태입니다. '
    )
    return {
        'state': 'ANSWERED', 'answerIntent': 'PROCEDURE', 'generationProviderCalled': False,
        'providerProfileId': None, 'citations': [], 'report': {
            'summary': '네. 검토한 CubeOS 및 ABLESTACK 4.7.2 코드 범위에서는 기본 sync 계정의 비밀번호 인증을 차단한 채 '
                       '로그인 셸을 /sbin/nologin으로 제한할 수 있습니다. 제품이 이 계정으로 로그인해야 하는 사용 경로는 확인되지 않았습니다. '
                       + marker_explanation + '따라서 이 값만으로 “취약한 비밀번호 암호화 알고리즘 사용”이라고 판단할 수는 없습니다.',
            'recommendedActions': [
                'sync 계정은 CubeOS 기본 패키지에 포함된 전통적인 시스템 계정입니다. 기본 로그인 프로그램은 보통 /bin/sync이며 '
                '일반적인 bash 셸과 다릅니다. 별도의 sync 명령은 메모리에 남은 파일 쓰기를 저장장치에 반영하는 프로그램입니다. '
                '계정의 로그인 셸을 제한해도 다른 사용자나 시스템이 실행하는 sync 명령 자체는 그대로 동작합니다. '
                '제품의 클러스터·백업 동기화 작업 이름에 sync가 들어가는 것과도 구분해야 합니다.',
                '대상 CubeOS 호스트에서 `ssh -p <SSH_PORT> <ADMIN>@<HOST_MANAGEMENT_IP>`로 관리자 계정에 접속한 뒤 '
                '`getent passwd sync`와 `sudo passwd -S sync`로 현재 셸과 잠금 상태를 확인하십시오. '
                '비밀번호 상태가 LK 또는 L이면 잠금 상태입니다. 기관에서 별도로 만든 작업이 sync 계정으로 로그인하거나 '
                'su - sync를 사용하도록 구성돼 있는지만 확인하면 됩니다. 제품 기본 코드에서는 그런 의존성이 확인되지 않았습니다. '
                '전체 shadow 파일을 공유하실 필요는 없습니다.',
                '별도 자동화의 로그인 의존성이 없다면 대상 CubeOS 호스트에서 관리자 권한으로 '
                '`sudo usermod -L -s /sbin/nologin sync`를 실행할 수 있습니다. 이 명령은 비밀번호 잠금과 로그인 셸 제한을 함께 적용합니다. '
                '기존 `*` 앞에 `!`가 붙어 `!*`로 보일 수 있으며, 여전히 비밀번호 인증이 차단된 상태입니다. '
                '계정 항목을 삭제하거나 점검 통과 목적으로 새 비밀번호를 설정할 필요는 없습니다. '
                '변경 뒤 `getent passwd sync`와 `sudo passwd -S sync`로 확인하십시오. 정상 기준은 셸이 /sbin/nologin이고 '
                '비밀번호가 잠금 상태인 것입니다. 이 계정 설정 변경에 호스트나 VM 재시작은 필요하지 않습니다.',
                '보안 재점검에서는 “비밀번호 인증 차단”과 “로그인 셸 제한”을 각각 확인하십시오. '
                '[locked or disabled user]가 도구의 상태 설명인지 실제 취약 판정 조건인지도 구분해야 합니다. '
                '`*`에는 판정할 비밀번호 해시 알고리즘이 없으므로, 이 항목만으로 취약 판정됐다면 비밀번호 비활성 시스템 계정임을 '
                '근거로 점검 규칙의 예외 처리를 확인할 수 있습니다. nologin 변경만으로 암호화 알고리즘이 바뀌는 것은 아니므로 '
                '외부 점검 도구의 통과 여부를 미리 보장하지는 않습니다.',
            ],
            'unknowns': ['재점검 뒤에도 같은 항목이 남으면 점검 항목 번호와 판정 기준, sync 관련 결과 부분만 알려주세요. '
                         '이미 제공하신 버전은 다시 보내지 않으셔도 됩니다. 비밀번호 해시·암호·토큰은 제거해 주세요.'],
            'diagnoses': [], 'observedFacts': [], 'artifactEvidence': [], 'confidence': 'HIGH',
            'currentAssessment': 'INSUFFICIENT_EVIDENCE', 'previewAssessment': 'NOT_APPLICABLE',
            'previewGuidance': None, 'citationsUsed': [], 'abstainReason': None,
        },
    }


def _explicit_reinstall_goal(text: str) -> str | None:
    compact = re.sub(r'\s+', '', text).casefold()
    if re.search(r'보존.{0,14}(?:필요없|불필요)', compact):
        return 'RESET'
    if any(term in compact for term in ('데이터에영향을주지않고', '데이터에영향주지않고', '데이터를보존',
                                        '데이터보존', '보존해야', '보존하고싶', '데이터를유지')):
        return 'PRESERVE'
    if any(term in compact for term in ('공디스크', '바닐라상태', '모든스토리지', '데이터모두삭제', '모든데이터삭제')):
        return 'RESET'
    return None


def infer_reinstall_goal(current: str, prior_turns: Iterable[dict[str, Any]] = ()) -> str | None:
    """Read explicit user goals in order; assistant suggestions cannot redefine the requested outcome."""
    questions = [str(turn.get('content') or '') for turn in prior_turns if turn.get('role') in {'REQUESTER', 'USER'}]
    questions.append(str(current or ''))
    if not any(any(term in text.casefold() for term in ('재설치', '다시 설치', 'reinstall')) for text in questions):
        return None
    goal = None
    for text in questions:
        if explicit := _explicit_reinstall_goal(text):
            goal = explicit
    return goal


def reinstall_reset_result(value: object, prior_turns: Iterable[dict[str, Any]] = (), *, primary_goal: str | None = None) -> dict[str, Any] | None:
    """Reviewed blank-storage reinstall and premature shared-storage detach guidance."""
    current = str(value or '')
    turns = list(prior_turns)
    human_context = '\n'.join(str(turn.get('content') or '') for turn in turns if turn.get('role') in {'REQUESTER', 'USER'})
    if not any(term in (human_context + '\n' + current).casefold() for term in ('공유', 'lun', 'gfs', 'iscsi')):
        return None
    goal = primary_goal or infer_reinstall_goal(current, turns)
    if goal != 'RESET' or not any(term in current.casefold() for term in ('재설치', '초기화', '공 디스크', '공디스크', 'lun', 'gfs', 'iscsi', '스토리지', '마운트')):
        return None
    text = current.casefold()
    detached_without_stop = ('해제' in text and any(term in text for term in ('iscsi', 'gfs', 'lun'))
        and bool(re.search(r'(?:vm|가상머신).{0,30}(?:정지|중지).{0,30}(?:확인하지|확인 안|확인안|미확인)', text)))
    summary = ('VM 정지 여부를 확인하기 전에 공유 iSCSI/GFS를 해제한 순서는 올바른 재설치 준비 순서가 아닙니다. '
               '데이터 손상이 발생했다고 단정할 수는 없지만, 지금은 추가 초기화나 설치를 진행하기 전에 모든 사용 주체가 정지했는지 확인해야 합니다. '
               if detached_without_stop else '')
    summary += ('요청하신 목표는 기존 스토리지를 공 디스크 상태로 초기화한 뒤 새로 설치하는 것입니다. '
                '모든 소비자 정지 확인 → 정확한 대상 LUN 초기화·재생성 → 외부 LUN이 보이지 않는 상태에서 CubeOS 설치 → '
                '새 LUN으로 GFS·CCVM 신규 구성 순서로 안내하겠습니다.')
    actions = [
        '각 대상 CubeOS 호스트에 `ssh -p <SSH_PORT> <ADMIN>@<CUBE_HOST_IP>`로 관리자 접속한 뒤 해당 호스트에서 '
        '`sudo virsh -c qemu:///system list --all`, `sudo pcs status --full`, `sudo iscsiadm -m session`, '
        '`sudo multipath -ll`, `findmnt -t gfs2`를 확인하십시오. Mold 표시와 호스트 실제 상태를 함께 대조합니다. '
        '정상 진행 기준은 대상 LUN을 사용하는 Running/Paused VM과 CCVM, 마운트·클러스터 리소스가 없는 것입니다. '
        '이미 스토리지가 끊겨 장치가 안 보이는 결과만으로 사용 중인 VM이 없다고 판단하지 마십시오.',
        '호스트에서 실행 VM이 남아 있거나 정지 여부가 불명확하면 초기화를 멈추고, 스토리지 경로 복구와 정상 종료를 하나의 점검 작업으로 '
        '먼저 진행해야 합니다. 끊긴 LUN의 VM은 종료 요청도 지연될 수 있습니다. 정확한 IQN·portal·WWID와 클러스터 잠금·HA 상태를 '
        '확인하지 않은 일괄 로그인, 강제 VM 종료 또는 한 노드만의 GFS 재마운트는 피하십시오. '
        '이 단계에서 진행이 막히면 1단계의 호스트별 상태 결과로 복구·정지 순서를 정해야 합니다.',
        '스토리지 경로와 관리 기능이 확인된 상태에서 Mold로 업무 VM과 시스템 VM을 정상 종료하고, Cube에서 CCVM을 정상 정지합니다. '
        '대상 클러스터 전체를 중단할 수 있을 때 관리자 호스트에서 `sudo pcs cluster stop --all`로 GFS/CLVM 리소스를 정상 정지합니다. '
        '각 호스트에서 `sudo lvs -o lv_name,vg_name,lv_attr,devices`와 마운트·VM 상태를 다시 대조하십시오. '
        '다른 클러스터나 재설치 범위 밖 호스트가 같은 LUN을 사용한다면 해당 LUN을 초기화하면 안 됩니다. '
        'busy·정지 실패는 강제 옵션으로 우회하지 마십시오.',
        '모든 소비자의 정지가 확인된 뒤 스토리지 관리 화면에서 기록한 WWID·IQN·용량과 대조한 대상 LUN만 '
        '초기화하거나 삭제 후 빈 LUN으로 재생성합니다. 이 단계는 해당 LUN의 기존 내용을 삭제하는 단계입니다. '
        '여러 호스트·다중 경로에 보이는 같은 LUN은 하나의 자원이므로 경로마다 반복 초기화하지 않습니다. '
        '장비 모델과 LUN 식별 값이 없는 상태에서 임의의 /dev/sdX에 초기화 명령을 적용하지 마십시오. '
        '단순 논리 디스크 재생성은 전 섹터 보안 삭제를 보장하지 않으며, 보안 삭제가 목적이면 별도 장비 절차가 필요합니다.',
        'OS 설치 중에는 해당 호스트에 외부 LUN이 제시되지 않도록 한 뒤 ABLESTACK ISO/USB로 부팅합니다. '
        'VM Cube 설치 가이드에 따라 Installation Destination에서 CubeOS를 설치할 디스크만 선택하고 나머지는 해제하십시오. '
        '이 설치 단계가 별도 공유 LUN의 초기화를 대신하지는 않습니다. OS 디스크 식별을 확인한 후 설치를 완료합니다.',
        '재설치 후 확인한 새 빈 LUN을 연결하고 ABLESTACK VM의 신규 GFS 구성 절차로 파일시스템·클러스터를 다시 만듭니다. '
        '기존 데이터를 재사용·복원하는 절차로 바꾸지 않습니다. GFS 신규 구성은 실제 PV/VG/LV·파일시스템을 생성하므로 '
        '초기화 대상으로 확정한 LUN만 선택해야 합니다. CCVM 배포·구성은 지정한 관리 호스트에서 한 번씩 순서대로 진행합니다. '
        '성공 기준은 새 스토리지·클러스터 상태와 CCVM/Mold 접속이 정상이고 대상 밖 LUN에 변경이 없는 것입니다.',
    ]
    return {'state': 'ANSWERED', 'answerIntent': 'PROCEDURE', 'primaryGoal': 'RESET',
            'generationProviderCalled': False, 'providerProfileId': None,
            'citations': [{
                'sourceProfileId': 'SHARED_DOCS', 'repository': 'ablecloud-team/ablestack-docs',
                'branch': 'master', 'commit': 'f25e3d652cfcc14e5b794781ead65e54d8de8bfb',
                'path': 'docs/getting-started/install-guide-general-virtualization-cube.md', 'startLine': 83, 'endLine': 128,
            }, {
                'sourceProfileId': 'COCKPIT_DIPLO', 'repository': 'ablecloud-team/ablestack-cockpit-plugin',
                'branch': 'ABLESTACK-4.7.2', 'commit': '9d294e4d591f855b9a33a39e74763a3c5d7d622e',
                'path': 'python/gfs/gfs_manage.py', 'startLine': 340, 'endLine': 395,
            }], 'report': {
                'summary': summary, 'recommendedActions': actions,
                'observedFacts': ['공유 LUN을 초기화한 뒤 CubeOS와 GFS·CCVM을 신규 구성하는 재설치 절차 문의입니다.',
                                  *(['GFS의 iSCSI와 마운트를 해제했지만 VM 정지는 확인하지 않은 상태입니다.'] if detached_without_stop else [])],
                'diagnoses': ['공유 스토리지는 VM·CCVM·공유 파일시스템 소비자의 정상 정지를 먼저 확인한 뒤 분리·초기화해야 합니다.',
                              'OS 디스크 재설치와 외부 LUN 초기화는 서로 다른 작업입니다.'],
                'unknowns': ['실제 초기화 작업을 완료했다는 근거는 아직 없습니다. 대상 스토리지 모델과 IQN·WWID·용량 대조 결과가 있어야 '
                             '장비별 초기화 메뉴를 특정할 수 있습니다. 진행이 막히면 각 대상 호스트에서 확인한 VM·PCS·세션 상태만 알려주세요. '
                             'CHAP 암호·API 키·토큰은 제거하고 식별자는 대응 관계를 유지해 마스킹하십시오.'],
                'artifactEvidence': [], 'confidence': 'HIGH', 'currentAssessment': 'INSUFFICIENT_EVIDENCE',
                'previewAssessment': 'NOT_APPLICABLE', 'previewGuidance': None, 'citationsUsed': [], 'abstainReason': None,
            }}


def storage_preserving_reinstall_result(value: object, context: str = '', *, primary_goal: str | None = None) -> dict[str, Any] | None:
    """Keep iSCSI disconnection as the primary goal across reinstall follow-ups."""
    current = str(value or '')
    if primary_goal == 'RESET' or _explicit_reinstall_goal(current) == 'RESET':
        return None
    combined = (current + '\n' + context).casefold()
    reinstall = any(term in combined for term in ('재설치', 'reinstall')) or (
        '설치' in combined and any(term in combined for term in ('다시', '재시도'))
    )
    if 'iscsi' not in combined or not reinstall:
        return None
    latest = current.casefold()
    diagnostic = ('ccvm' in latest or '클라우드센터' in latest) and any(
        term in latest for term in ('상태', '명령', '확인', '구성', '새로고침')
    )
    preservation = 'iscsi' in latest and any(
        term in latest for term in ('재설치', '분리', '해제', '보존', '데이터', 'reinstall')
    )
    if not diagnostic and not preservation:
        return None
    initial_setup = any(term in combined for term in ('초기 설치', '초기설치', 'initial setup'))
    summary = ('초기 설치를 다시 진행하기 전에 연결된 iSCSI를 분리하는 절차를 안내하겠습니다. '
               if initial_setup else '재설치 전에 연결된 iSCSI를 분리하고 기존 LUN 데이터를 보존하는 절차를 안내하겠습니다. ')
    summary += ('대상 IQN·portal 확인 → CCVM과 공유 스토리지 사용 정지 → 대상 기록의 자동 연결 해제 → '
                '대상 세션 로그아웃 → 설치 중 외부 LUN 차단 순서입니다. iSCSI 로그아웃 자체는 LUN을 지우지 않지만 '
                '사용 중인 VM·파일시스템의 연결을 끊으면 손상될 수 있으므로 사용 정지를 먼저 확인해야 합니다.')
    actions = [
        '각 재설치 대상 Cube 호스트에서 `ssh -p <SSH_PORT> <ADMIN>@<CUBE_HOST_IP>`로 접속하고 관리자 권한으로 '
        '`sudo iscsiadm -m session -P 3`, `sudo multipath -ll`, '
        '`lsblk -o NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,WWN`, `findmnt`를 확인하십시오. '
        '여기서 분리할 TARGET_IQN, PORTAL_IP와 LUN의 WWID를 기록합니다. 스토리지 두 대와 세션·LUN 수가 같다고 '
        '가정하지 말고 각 호스트에서 관련 portal을 확인하십시오. OS 부팅 디스크가 iSCSI이면 아래 온라인 로그아웃을 적용하지 마십시오.',
        'CCVM 상태는 분리 전 사용 여부를 확인하는 용도로 점검합니다. 각 Cube 호스트에서 '
        '`sudo pcs status --full`과 `sudo virsh -c qemu:///system list --all`을 확인하고, '
        'CCVM 실행 호스트에서 `sudo virsh -c qemu:///system domblklist ccvm --details`로 해당 LUN 사용 여부를 대조하십시오. '
        '기존 자료를 보존하려면 분리 전에 필요한 CCVM 디스크·관리 DB·설정 백업을 재설치 대상 밖에 확보하십시오. '
        '초기 설치 중이라도 외부 스토리지의 기존 데이터를 새 디스크로 취급하지 마십시오.',
        '업무 VM이 있으면 먼저 정상 종료하고 Cube에서 CCVM을 정상 정지하십시오. 초기 설치 대상 클러스터 전체를 '
        '중단할 수 있고 GFS/CLVM 리소스가 구성된 경우, 클러스터 관리자 호스트에서 '
        '`sudo pcs cluster stop --all`을 한 번 실행해 공유 파일시스템 리소스도 정상 정지합니다. '
        '각 Cube 호스트에서 VM 실행 여부, `findmnt -t gfs2`와 `sudo lvs -o lv_name,vg_name,lv_attr,devices`로 '
        '대상 LUN의 사용이 해제됐는지 확인하십시오. 정상 기준은 대상 LUN에 실행 VM·마운트·활성 사용이 없고 '
        '리소스 정지가 완료된 것입니다. busy 또는 정지 실패가 나오면 강제 옵션을 쓰지 말고 그 결과를 먼저 확인합니다.',
        '위 조건을 충족한 각 Cube 호스트에서, 1단계의 IQN과 portal로 자리표시자를 바꿔 관리자 권한으로 실행하십시오. '
        '기존 startup 값을 기록한 뒤 `sudo iscsiadm -m node -T <TARGET_IQN> -p <PORTAL_IP>:3260 --op update -n node.startup -v manual`, '
        '`sudo iscsiadm -m node -T <TARGET_IQN> -p <PORTAL_IP>:3260 --op update -n node.conn[0].startup -v manual`, '
        '`sudo iscsiadm -m node -T <TARGET_IQN> -p <PORTAL_IP>:3260 --logout`을 순서대로 적용합니다. '
        'iface에 바인딩된 기록에는 해당 `-I <IFACE>`를 추가합니다. 다중 경로는 분리 대상의 모든 portal에 대해 진행하며 '
        '같은 세션이 제공하는 다른 LUN도 사용 중이어서는 안 됩니다. 전체 세션 일괄 로그아웃·node 삭제를 사용하지 마십시오.',
        '각 Cube 호스트에서 `sudo iscsiadm -m session`과 `sudo multipath -ll`, `lsblk -o NAME,TYPE,SIZE,FSTYPE,MOUNTPOINTS,WWN`로 '
        '결과를 확인하십시오. 정상 기준은 대상 IQN·portal 세션이 사라지고 설치 대상에 외부 LUN이 나타나지 않는 것입니다. '
        '재설치 중 재탐색으로 다시 연결되지 않도록 스토리지 관리자와 협의해 해당 호스트의 LUN 매핑 또는 전용 iSCSI 연결을 '
        '일시 차단하고, 로컬 OS 디스크만 설치 대상으로 선택하십시오. LUN 자체와 다른 호스트의 매핑을 삭제하지 마십시오.',
        '재설치 뒤 연결을 복원할 때는 기존 WWID와 파일시스템·VG 메타데이터를 먼저 대조하십시오. '
        '기존 LUN에 신규 GFS 구성·디스크 초기화를 실행하면 강제 PV 생성과 파일시스템 생성 경로가 데이터에 영향을 줄 수 있습니다. '
        '기존 데이터를 보존하는 재사용·복원 절차로 진행해야 합니다.',
    ]
    unknowns = ['대상 값을 특정하기 어렵거나 정지·로그아웃이 실패한 경우에만 세션·WWID·마운트 결과와 실패 메시지를 알려주세요. '
                '이미 제공한 버전·발생 시각은 다시 보내지 않으셔도 됩니다. CHAP 암호·DB 암호·API 키·토큰은 삭제하고 '
                'IP·IQN·WWID는 호스트별 대응 관계를 유지한 별칭으로 마스킹하십시오.']
    if diagnostic:
        summary = '알려주신 버전·발생 시각을 확인했습니다. 재설치 전 iSCSI 연결 분리라는 목표에 맞춰 안내하겠습니다. ' + summary
        actions[1] = (
            '요청하신 CCVM 상태 확인은 각 Cube 호스트의 `sudo pcs status --full`로 cloudcenter_res의 실행 위치를 찾은 뒤 '
            '그 실행 호스트에서 `sudo virsh -c qemu:///system domstate ccvm`과 '
            '`sudo virsh -c qemu:///system domblklist ccvm --details`를 실행하면 됩니다. '
            'Running이면 먼저 Cube에서 CCVM을 정상 정지합니다. 다른 호스트에서 domain not found가 나오는 것은 '
            '그 호스트가 CCVM 실행 노드가 아니라면 정상입니다. 정상 기준은 정지 후 ccvm이 shut off이고 해당 LUN 사용이 해제되는 것입니다. '
            'CCVM 정지가 확인되면 공유 파일시스템 사용을 정지하고 대상 세션 분리 단계로 진행합니다. '
            '보존할 CCVM 디스크·DB·설정이 있다면 정지 전에 재설치 대상 밖에 백업하십시오.'
        )
    if any(term in latest for term in ('iscsi로 부팅', 'iscsi 부팅', 'boot from iscsi')):
        summary = 'OS 부팅 디스크가 iSCSI라면 실행 중인 호스트에서 해당 세션을 로그아웃할 수 없습니다. '
        summary += 'VM·클러스터를 정상 정지한 뒤 호스트를 종료하고, 설치 시 기존 LUN을 제시하지 않도록 스토리지 매핑을 조정하는 절차가 필요합니다.'
        actions = [actions[0], actions[1], actions[2], actions[4], actions[5]]
    return {'state': 'ANSWERED', 'answerIntent': 'PROCEDURE', 'generationProviderCalled': False, 'providerProfileId': None, 'citations': [],
            'report': {'summary': summary, 'recommendedActions': actions, 'unknowns': unknowns,
                       'diagnoses': [], 'observedFacts': [], 'artifactEvidence': [], 'confidence': 'HIGH',
                       'currentAssessment': 'INSUFFICIENT_EVIDENCE', 'previewAssessment': 'NOT_APPLICABLE',
                       'previewGuidance': None, 'citationsUsed': [], 'abstainReason': None}}


def hci_center_redeployment_result(value: object, prior_turns: Iterable[dict[str, Any]] = ()) -> dict[str, Any] | None:
    """Answer an HCI initial deployment retry without assuming the storage is disposable."""
    current = str(value or '').casefold()
    history = '\n'.join(str(turn.get('content') or '').casefold() for turn in prior_turns
                        if turn.get('role') == 'REQUESTER')
    context = current + '\n' + history
    scvm = ('scvm', '스토리지센터', '스토리센터', '스토리지 센터')
    ccvm = ('ccvm', '클라우드센터', '클라우드 센터')
    if not ('hci' in context and any(term in context for term in scvm) and any(term in context for term in ccvm)):
        return None
    if not (any(term in current for term in (*scvm, *ccvm))
            and any(term in current for term in ('초기화', '재배포', '재구성', '다시 배포', '다시 구성'))):
        return None
    # A post-reset incident is a different request, not another reset recommendation.
    if re.search(r'(?:초기화|재배포|재구성)\s*(?:한|완료)?\s*후.{0,32}(?:오류|실패|안 됩|되지 않|접속 불가)', current):
        return None
    if not any(term in current for term in ('방법', '방안', '알려', '하려', '하고자', '싶', '가능', '?')):
        return None
    versions = re.findall(r'(?<!\d)4\.\d+\.\d+(?!\d)', current) or re.findall(r'(?<!\d)4\.\d+\.\d+(?!\d)', history)
    if versions and versions[-1] != '4.7.4':
        return None

    commit = 'bede43598910ec2367986b6cd424245e30f77cc7'
    return {
        'state': 'ANSWERED', 'answerIntent': 'PROCEDURE', 'generationProviderCalled': False,
        'citations': [
            {'repository': 'ablecloud-team/ablestack-cockpit-plugin', 'branch': 'ABLESTACK-4.7.4',
             'commit': commit, 'sourceProfileId': 'COCKPIT_DIPLO', 'path': 'python/vm/reset_cloud_center.py',
             'startLine': 60, 'endLine': 99},
            {'repository': 'ablecloud-team/ablestack-cockpit-plugin', 'branch': 'ABLESTACK-4.7.4',
             'commit': commit, 'sourceProfileId': 'COCKPIT_DIPLO', 'path': 'python/scvm_status/scvm_status_update.py',
             'startLine': 89, 'endLine': 112},
            {'repository': 'ablecloud-team/ablestack-docs', 'branch': 'master',
             'commit': '50d50ad6c8c548dc58db866ca28b4cbb43cc74d0',
             'sourceProfileId': 'SHARED_DOCS', 'path': 'docs/admin-guide/cube/cube-admin-guide-ablestack-hci.md',
             'startLine': 407, 'endLine': 421},
        ],
        'report': {
            'summary': 'ABLESTACK HCI 4.7.4에서는 CCVM 초기화와 SCVM 재배포를 별개로 진행합니다. '
                       'SCVM은 스토리지 클러스터를 아직 구성하지 않았고 대상 SCVM이 정지된 경우에만 '
                       'Cube 화면에서 삭제 후 다시 배포할 수 있습니다. 이미 구성된 Glue 클러스터라면 '
                       '이 방법으로 초기화하지 마세요.',
            'observedFacts': ['HCI 초기 구성 단계에서 클라우드센터와 스토리지센터를 다시 배포하는 절차 문의입니다.'],
            'diagnoses': [],
            'recommendedActions': [
                '먼저 세 CubeOS 호스트의 스토리지 클러스터 구성 상태와 CCVM·SCVM 상태를 Cube 화면에서 확인하세요. '
                '이미 Glue가 구성됐거나 운영 VM·볼륨이 있다면 초기화나 디스크 변경을 중단하고 데이터 보존이 필요한 복구 절차로 분리하세요.',
                '스토리지 클러스터가 구성 전인 경우에만, 정지 상태인 대상 SCVM의 Cube 화면에서 '
                '스토리지센터VM 삭제를 선택한 다음, 삭제가 완료되면 해당 호스트의 스토리지센터VM 배포 마법사를 다시 진행하세요. '
                '삭제 버튼이 비활성화되거나 실패하면 백엔드 명령으로 우회하지 마세요. '
                '삭제는 VM 정의와 호스트의 Glue 설정에 영향을 줄 수 있습니다. 배포 화면에서 기존 데이터 디스크나 OS 디스크를 임의로 선택하지 마세요.',
                'CCVM 초기화 스크립트는 단순 재시작이 아닙니다. 4.7.4 HCI 분기는 장애조치 클러스터를 해체하고 '
                'Glue RBD의 CCVM 이미지가 있으면 삭제합니다. CCVM 설정이나 관리 데이터를 보존해야 하거나 영향 범위가 확실하지 않으면 '
                '실행하지 마세요. 새로 구축 중인 환경이라도 백업·복구 가능 여부와 작업 범위를 확정한 뒤 지원 절차에 따라 초기화와 재배포를 진행하세요.',
                '다시 설치하는 경우 스토리지센터 배포·구성이 정상인지 먼저 확인하고 클라우드센터 배포로 진행하세요. '
                '성공 기준은 대상 SCVM이 Running이고 스토리지 관리 화면이 정상이며, 이후 CCVM이 Running이고 Mold에 접속되는 것입니다.',
            ],
            'unknowns': ['현재 화면에서 스토리지 클러스터가 이미 구성됐는지와 보존할 CCVM 설정·데이터가 있는지만 확인해 주세요. '
                         '두 조건에 따라 초기 구축 재시도와 데이터 보존 복구를 구분할 수 있습니다.'],
            'artifactEvidence': [], 'confidence': 'HIGH', 'currentAssessment': 'INSUFFICIENT_EVIDENCE',
            'previewAssessment': 'NOT_APPLICABLE', 'previewGuidance': None, 'citationsUsed': [], 'abstainReason': None,
        },
    }


def cloud_center_connection_result(value: object, context: str = '') -> dict[str, Any] | None:
    """Explain the reviewed Cube -> CCVM HTTP path for a connection failure."""
    current = str(value or '').casefold()
    history = str(context or '').casefold()
    if not any(term in current + history for term in ('클라우드센터', '클라우드 센터', 'cloud center')):
        return None
    if not any(term in current for term in (
        '클라우드센터에 정상적으로 연결되지',
        '클라우드 센터에 정상적으로 연결되지',
        'create_address.py',
    )):
        return None
    # The displayed error is returned by create_address.py's HTTP request
    # exception handler. Pacemaker and monitoring status are separate checks.
    has_resource_status = bool(re.search(r'"active"\s*:\s*"?true"?', current))
    has_ccvm_status = 'ccvmstatus.ccvm = true' in current or bool(
        re.search(r'"ccvm"\s*:\s*"?true"?', current)
    )
    has_wall_status = 'step8 :: false' in current or 'wallstatus.wall = false' in current
    assessment = (
        '올려주신 statusResource 결과의 active=true는 클라우드센터 리소스가 실행 중임을 보여 줍니다. '
        '이는 CCVM의 Mold 웹 서비스가 8080 포트에서 응답한다는 검사 결과는 아닙니다. '
        if has_resource_status else ''
    )
    if has_ccvm_status:
        assessment += 'ccvm=true는 배포 상태값이며 HTTP 연결 성공을 뜻하지 않습니다. '
    if has_wall_status:
        assessment += 'step8=false는 Wall 모니터링 구성 상태이므로 연결 실패의 직접 원인으로 단정하지 않겠습니다. '
    return {
        'state': 'ANSWERED', 'generationProviderCalled': False, 'providerProfileId': None,
        'citations': [], 'report': {
            'summary': assessment +
                'Cube의 “클라우드센터 연결”은 각 Cube 호스트에서 ccvm-mngt를 주소로 해석하고 '
                'CCVM 관리 주소의 8080 포트에 HTTP GET을 보냅니다. 게시하신 “클라우드센터에 정상적으로 '
                '연결되지 않습니다” 문구는 이 요청에서 예외가 발생할 때 표시됩니다. '
                '따라서 세 호스트의 동시 구성 자체보다 현재 Cube 호스트→CCVM 8080 연결 경로와 '
                'CCVM 안의 Mold 웹 서비스 응답을 먼저 확인해야 합니다.',
            'recommendedActions': [
                '세 Cube 호스트에서 각각 관리자 계정으로 `ssh -p <SSH_PORT> <ADMIN>@<CUBE_HOST_IP>`에 접속하십시오. '
                '`getent hosts ccvm-mngt`를 실행해 해석된 주소를 비교하고, '
                '`curl -sS -o /dev/null -w "%{http_code}\\n" --connect-timeout 5 --max-time 10 '
                'http://ccvm-mngt:8080/`을 실행하십시오. 정상 기준은 세 호스트가 의도한 같은 CCVM '
                '관리 주소를 가리키고 HTTP 응답을 받는 것입니다. 연결 오류·시간 초과·주소 차이를 구분해 주세요. '
                '브라우저의 화면 접속 결과만으로 Cube 호스트의 요청 성공을 판정하지 마십시오.',
                'CCVM 관리 서버에는 `ssh -p <SSH_PORT> <ADMIN>@<CCVM_MANAGEMENT_IP>`로 접속하거나 '
                'Cube의 CCVM 콘솔을 사용하십시오. 관리자 권한에서 '
                '`sudo systemctl status mold.service --no-pager -l`과 '
                '`sudo ss -ltnp`의 8080 LISTEN 여부를 확인하십시오. 정상 기준은 Mold 서비스가 '
                'active (running)이고 CCVM 관리 주소의 8080 포트가 LISTEN인 것입니다. '
                '서비스명이나 포트가 이 설치 버전에서 다르면 실제 설치된 Unit과 LISTEN 출력을 알려주세요.',
                'CCVM 관리 서버에서 같은 관리자 권한으로 실패 시각 전후의 '
                '`sudo journalctl -u mold.service --since "-2 hours" '
                '--until "now" --no-pager`를 확인하십시오. 더 이전에 발생한 장애라면 '
                '두 시각을 실제 실패 시각 전후로 바꿔 조회하십시오. '
                '세 Cube 호스트가 모두 실패하면 CCVM 서비스·관리망 경로를, 특정 호스트만 실패하면 '
                '그 호스트의 주소 해석·라우팅·방화벽 차이를 우선 비교하십시오. '
                '정상 기준은 같은 시간대에 Mold 서비스 오류가 없고 세 호스트의 HTTP 요청이 응답하는 것입니다. '
                '공유할 때 암호·토큰·쿠키와 내부 IP는 일관된 별칭으로 마스킹해 주세요.',
            ],
            'diagnoses': [
                '제품 소스의 create_address.py cloudCenter 분기는 ccvm-mngt 주소에 HTTP GET을 보내며 '
                '연결 예외를 위 안내 문구로 표시합니다. statusResource의 code=200은 리소스 조회 성공이고 '
                'Mold HTTP 응답 코드가 아닙니다.',
            ],
            'unknowns': [
                '이미 제공한 리소스 상태는 다시 보내지 않으셔도 됩니다. 세 Cube 호스트별 주소 해석 결과와 '
                'HTTP 상태 또는 연결 오류, CCVM의 Mold 서비스·8080 LISTEN 상태 및 실패 시각 전후 로그에서 '
                '첫 오류만 알려주시면 실패 지점을 좁힐 수 있습니다.',
            ],
            'observedFacts': [], 'artifactEvidence': [], 'confidence': 'HIGH',
            'currentAssessment': 'INSUFFICIENT_EVIDENCE', 'previewAssessment': 'NOT_APPLICABLE',
            'previewGuidance': None, 'citationsUsed': [], 'abstainReason': None,
        },
    }


def migration_option_explanation(value: object, context: str = '') -> dict[str, Any] | None:
    """Reviewed Diplo UI/API explanation; never replace a concrete failure diagnosis."""
    current = str(value or '').replace(' ', '').casefold()
    text = current
    if any(x in current for x in ('사용설명', '기능설명', '장애가아니', '제품에대한')):
        text += context.replace(' ', '').casefold()
    if not any(x in text for x in ('스토리지마이그레이션필요', '스토리지와함께마이그레이션', 'requiresstoragemotion')):
        return None
    if any(x in current for x in ('실패합니다', '오류가발생', '동작하지않', '실패했')):
        return None
    return {
        'state': 'ANSWERED', 'answerIntent': 'EXPLANATION', 'generationProviderCalled': False,
        'citations': [], 'providerProfileId': None,
        'report': {
            'summary': '두 항목은 역할이 다릅니다. 호스트별 “스토리지 마이그레이션 필요”는 시스템의 판단이고, '
                       '“스토리지와 함께 마이그레이션” 토글은 볼륨의 목적지 스토리지 풀을 직접 지정하기 위한 옵션입니다. '
                       '같은 클러스터에서 공유 스토리지를 그대로 쓰면 보통 “아니오”라는 이해는 맞지만, 클러스터 이름만으로 결정되지는 않습니다.',
            'recommendedActions': [
                '호스트별 “예/아니오”는 VM에 연결된 볼륨들의 현재 스토리지 종류·범위와 대상 호스트를 기준으로 판단합니다. '
                '같은 클러스터의 공유 스토리지를 그대로 사용할 수 있으면 보통 “아니오”입니다. 로컬 스토리지를 사용하거나 '
                '클러스터 범위 스토리지에서 다른 클러스터로 옮겨야 하면 볼륨 이동이 필요할 수 있습니다. '
                '하나라도 이동이 필요한 볼륨이 있으면 “예”가 될 수 있으며, 이것이 모든 디스크를 반드시 복사한다는 뜻은 아닙니다. '
                '존 범위 공유 스토리지는 클러스터가 달라도 그대로 쓸 수 있는 경우가 있고, 관리형 스토리지는 드라이버 조건도 관여합니다.',
                '토글을 켜면 볼륨별 목적지 스토리지 풀 선택 영역이 나타납니다. 실행 호스트를 바꾸면서 볼륨의 저장 위치도 '
                '지정해 옮기려는 경우에 사용합니다. 이 토글은 공유 스토리지 여부나 라이브 마이그레이션 기능 자체를 켜는 스위치가 아닙니다.',
                '대상 호스트가 “아니오”이고 토글을 끄면 보통 디스크는 현재 공유 스토리지에 두고 VM 실행 호스트를 옮깁니다. '
                '“아니오”여도 다른 목적지 풀로 볼륨 이동을 지정하면 볼륨을 포함한 마이그레이션 경로를 사용합니다. '
                '반대로 “예”인 호스트는 토글을 꺼도 볼륨 이동을 생략하지 않습니다. 필요한 볼륨 이동 경로로 처리하며, '
                '직접 지정하지 않은 배치는 서버의 적합성 검사와 할당 조건을 따릅니다. 토글을 끄는 것으로 필수 스토리지 이동을 우회할 수는 없습니다.',
                '화면의 “아니오”는 스토리지 이동이 불필요하다는 뜻이지 마이그레이션 성공을 보장하는 표시는 아닙니다. '
                '호스트 적합성, CPU·네트워크·스토리지 접근 조건은 별도로 확인됩니다. 동일 공유 스토리지를 유지하며 호스트만 옮기려면 '
                '적합한 “아니오” 대상 호스트를 선택하고 토글을 끄는 구성이 일반적입니다. 저장 위치도 바꾸려면 토글을 켜서 볼륨별 목적지를 확인해 주세요.'
            ], 'observedFacts': [], 'diagnoses': [], 'unknowns': [], 'artifactEvidence': [],
            'currentAssessment': 'CURRENT_NORMAL', 'previewAssessment': 'NOT_APPLICABLE',
            'previewGuidance': None, 'confidence': 'HIGH', 'citationsUsed': [], 'abstainReason': None,
        },
    }


def standalone_libvirt_tcp_result(value: object) -> dict[str, Any] | None:
    """Return the reviewed, security-bounded 16509 setup follow-up."""
    normalized = str(value or "").casefold()
    endpoint = "16509" in normalized or "qemu+tcp" in normalized or "원격 libvirt" in normalized
    source = any(marker in normalized for marker in (
        "standalone", "스탠드얼론", "libvirt", "kvm", "16509",
    ))
    procedure = any(marker in normalized for marker in (
        "개방", "열어", "여는", "설정", "구성", "허용", "방법",
    ))
    if not (endpoint and source and procedure):
        return None

    return {
        "state": "ANSWERED",
        "report": {
            "state": "ANSWERED",
            "summary": (
                "16509는 현재 외부 KVM 가져오기 기능이 사용하는 암호화되지 않은 libvirt TCP 포트입니다. "
                "인터넷이나 일반 서비스망에 열지 말고, 이관 시간 동안 승인된 HCI 관리 IP에서만 접근하도록 설정해야 합니다."
            ),
            "observedFacts": [
                "Standalone 호스트에서 libvirt TCP 16509를 여는 구체적인 방법을 요청했습니다.",
            ],
            "diagnoses": [{
                "title": (
                    "현재 제품은 원본 VM 목록 조회에 qemu+tcp 연결을 사용하므로, Standalone의 libvirt TCP socket과 "
                    "관리망 방화벽 허용이 모두 필요합니다."
                ),
                "likelihood": "HIGH",
                "evidenceIds": [],
            }],
            "recommendedActions": [
                (
                    "원본 Standalone KVM 호스트에 `ssh -p <SSH_PORT> <HOST_ADMIN>@<STANDALONE_MGMT_IP>`로 접속한 뒤 "
                    "관리자 권한으로 아래 명령을 실행해 daemon 방식을 확인합니다. libvirtd가 active이면 monolithic, "
                    "virtproxyd가 active이면 modular 방식입니다. 둘 중 실제 설치된 방식 하나만 적용합니다.\n\n"
                    "```bash\n"
                    "sudo systemctl is-active libvirtd.service\n"
                    "sudo systemctl is-active virtproxyd.service\n"
                    "sudo systemctl list-unit-files 'libvirtd-tcp.socket' 'virtproxyd-tcp.socket'\n"
                    "```"
                ),
                (
                    "원본 Standalone KVM 호스트가 monolithic libvirtd 방식일 때만 설정 파일을 백업하고 "
                    "`/etc/libvirt/libvirtd.conf`에 아래 값을 설정합니다. 현재 제품 연결은 SASL 자격 증명을 전달하지 않으므로 "
                    "`auth_tcp = \"none\"`이 필요하지만, 반드시 다음 방화벽 단계에서 HCI 관리 IP로 제한해야 합니다.\n\n"
                    "```bash\n"
                    "sudo cp -a /etc/libvirt/libvirtd.conf /etc/libvirt/libvirtd.conf.techflow-backup\n"
                    "sudoedit /etc/libvirt/libvirtd.conf\n"
                    "```\n\n"
                    "```ini\n"
                    "listen_tls = 0\n"
                    "listen_tcp = 1\n"
                    "tcp_port = \"16509\"\n"
                    "auth_tcp = \"none\"\n"
                    "```\n\n"
                    "```bash\n"
                    "sudo systemctl restart libvirtd.service\n"
                    "sudo systemctl enable --now libvirtd-tcp.socket\n"
                    "```"
                ),
                (
                    "원본 Standalone KVM 호스트가 modular virtproxyd 방식일 때만 `/etc/libvirt/virtproxyd.conf`를 백업하고 "
                    "아래 값을 설정한 뒤 TCP socket을 시작합니다.\n\n"
                    "```bash\n"
                    "sudo cp -a /etc/libvirt/virtproxyd.conf /etc/libvirt/virtproxyd.conf.techflow-backup\n"
                    "sudoedit /etc/libvirt/virtproxyd.conf\n"
                    "```\n\n"
                    "```ini\n"
                    "auth_tcp = \"none\"\n"
                    "```\n\n"
                    "```bash\n"
                    "sudo systemctl restart virtproxyd.service\n"
                    "sudo systemctl enable --now virtproxyd-tcp.socket\n"
                    "```"
                ),
                (
                    "원본 Standalone KVM 호스트에서 firewalld가 running인지 확인하고, `<MGMT_ZONE>`에는 관리 NIC의 Zone, "
                    "`<HCI_MGMT_IP>`에는 가져오기를 실행할 HCI 호스트의 관리 IP를 넣습니다. 전체 대역에 포트를 여는 "
                    "`--add-port=16509/tcp` 대신 아래처럼 한 IP에 4시간만 허용합니다.\n\n"
                    "```bash\n"
                    "sudo firewall-cmd --state\n"
                    "sudo firewall-cmd --get-active-zones\n"
                    "sudo firewall-cmd --zone=<MGMT_ZONE> --add-rich-rule='rule family=\"ipv4\" source address=\"<HCI_MGMT_IP>/32\" port port=\"16509\" protocol=\"tcp\" accept' --timeout=4h\n"
                    "sudo firewall-cmd --zone=<MGMT_ZONE> --list-rich-rules\n"
                    "```"
                ),
                (
                    "원본 Standalone KVM 호스트에서 16509가 LISTEN인지 확인하고, 대상 HCI KVM 호스트에서는 연결과 libvirt "
                    "VM 목록을 확인합니다. `ss`에 16509 LISTEN이 보이고 HCI의 `virsh`가 연결 오류 없이 원본 VM 목록을 반환하면 정상입니다.\n\n"
                    "```bash\n"
                    "sudo ss -lntp | grep ':16509'\n"
                    "```\n\n"
                    "```bash\n"
                    "nc -vz <STANDALONE_MGMT_IP> 16509\n"
                    "virsh -c qemu+tcp://<STANDALONE_MGMT_IP>/system list --all\n"
                    "```"
                ),
                (
                    "가져오기와 대상 VM 검증이 끝나면 원본 Standalone KVM 호스트에서 사용한 TCP socket을 닫습니다. "
                    "`<LIBVIRT_TCP_SOCKET>`에는 실제 사용한 `libvirtd-tcp.socket` 또는 `virtproxyd-tcp.socket` 하나만 넣습니다. "
                    "firewalld 규칙은 4시간 뒤 자동 제거되며, 즉시 제거하려면 추가할 때 사용한 rich rule과 동일한 문자열로 삭제합니다.\n\n"
                    "```bash\n"
                    "sudo systemctl disable --now <LIBVIRT_TCP_SOCKET>\n"
                    "sudo ss -lntp | grep ':16509' || true\n"
                    "```"
                ),
            ],
            "unknowns": [
                "위 첫 번째 명령에서 active로 표시된 daemon과 설치된 TCP socket 이름을 알려주세요.",
                "firewall-cmd가 running이 아니면 임의로 firewalld를 시작하지 말고 사용 중인 방화벽 종류와 관리망 정책을 알려주세요.",
                (
                    "설정 후 연결되지 않으면 원본의 `sudo journalctl -u libvirtd.service -u virtproxyd.service "
                    "--since '<시험 5분 전>' --until '<시험 5분 후>' --no-pager` 결과를 알려주세요. "
                    "비밀번호·토큰은 제거하고 내부 IP와 호스트명은 일관된 별칭으로 마스킹해 주세요."
                ),
            ],
            "confidence": "HIGH",
            "citationsUsed": [],
            "artifactEvidence": [],
            "currentAssessment": "CURRENT_CONFIG_ERROR",
            "previewAssessment": "NOT_APPLICABLE",
            "previewGuidance": None,
            "abstainReason": None,
        },
        "citations": [],
        "generationProviderCalled": False,
        "providerProfileId": None,
    }


def build_conversation_question(
    title: str,
    turns: Iterable[dict[str, Any]],
    incoming: dict[str, Any],
    *,
    limit: int = 4000,
) -> str:
    """Build a bounded prompt that preserves the original question and recent support turns."""
    capability = capability_review_spec(str(incoming.get('question') or ''))
    if capability:
        return capability_question(capability, limit=limit)
    rows = list(turns)
    incoming_id = source_post_id(incoming)
    if not any(str(item.get("sourcePostId")) == incoming_id for item in rows):
        rows.append({
            "sourcePostId": incoming_id,
            "postNumber": incoming.get("postNumber"),
            "authorUserId": incoming.get("postAuthorId") or incoming.get("authorId"),
            "role": incoming.get("turnRole") or "REQUESTER",
            "content": incoming.get("question") or "",
            "artifactIds": list(incoming.get("artifactIds") or []),
        })
    rows.sort(key=lambda item: (int(item.get("postNumber") or 0), str(item.get("sourcePostId") or "")))
    original = next((item for item in rows if item.get("role") == "REQUESTER"), rows[0] if rows else None)
    original_text = _support_excerpt((original or {}).get("content") or incoming.get("question") or "", 1200)
    transcript: list[str] = []
    for item in rows[-12:]:
        label = ROLE_LABELS.get(str(item.get("role") or "STAFF"), "참여자")
        number = item.get("postNumber") or "-"
        excerpt = _excerpt if item.get('role') == 'ASSISTANT' else _support_excerpt
        content = excerpt(item.get("content"), 900)
        suffix = " (첨부자료 포함)" if item.get("artifactIds") else ""
        transcript.append(f"- #{number} {label}{suffix}: {content}")
    human_turns = [item for item in rows if item.get("role") != "ASSISTANT"]
    assistant_turns = [item for item in rows if item.get("role") == "ASSISTANT"]
    latest_human = _support_excerpt(
        (human_turns[-1] if human_turns else {}).get("content") or incoming.get("question") or "",
        1200,
    )
    previous_assistant = _excerpt((assistant_turns[-1] if assistant_turns else {}).get("content"), 1200)
    diagnostic_section = snapshot_followup_digest(rows, limit=min(1000, max(300, limit // 3)))
    if diagnostic_section:
        # Keep human command/results ahead of verbose previous AI text, including
        # the later 4000-byte retrieval boundary, not only this character boundary.
        original_text = _support_excerpt(original_text, 350)
        latest_human = _support_excerpt(latest_human, 180)
        previous_assistant = _excerpt(previous_assistant, 400)
    typo_guidance = _typo_guidance(probable_identifier_typos(rows, latest_human))
    typo_section = f"[오타 처리 안내]\n{typo_guidance}\n\n" if typo_guidance else ""
    prompt = (
        f"[Community 기술지원 제목]\n{title}\n\n"
        f"[최초 질문]\n{original_text}\n\n"
        f"[참여자의 최신 추가 정보 또는 질문]\n{latest_human}\n\n"
        f"{diagnostic_section}"
        f"{typo_section}"
        f"[직전 TechFlow 답변]\n{previous_assistant or '없음'}\n\n"
        "[지금까지의 대화]\n"
        + "\n".join(transcript)
        + "\n\n[응답 지침]\n"
        "최초 질문부터 현재 댓글까지 하나의 기술지원 맥락으로 종합하되, 최신 질문에 먼저 직접 답하십시오. "
        "반드시 질문과 관련된 제품 기능, API 명령, UI 컴포넌트와 Source 근거를 분석한 뒤 답하십시오. "
        "첨부 화면이나 파일이 있으면 보이는 상태 코드, API 명령, 컴포넌트 이름, 오류 문구를 빠짐없이 읽고 Source 동작과 연결하십시오. "
        "사용 방법이나 지원 범위를 묻는 질문은 장애 발생 시각이나 로그를 먼저 요구하지 말고, 현재 제품에서 지원하는 기능 경로와 사전 조건, "
        "안전한 실행 순서, 성공 기준을 먼저 설명하십시오. 사용자가 기능을 시도했지만 동작하지 않는다고 하면 해결된 것으로 해석하지 마십시오. "
        "배경에서 실패한 API 호출과 사용자가 실행한 작업의 실패를 구분하고, 둘이 같다고 단정하지 마십시오. "
        "가장 가능성이 높고 안전한 해결 방법을 맨 먼저 제시하십시오. 근거가 있는 경우 실행 위치, 정확한 CLI 명령, "
        "정상 판정 기준을 함께 적으십시오. 그 방법으로 해결되지 않을 때 적용할 대안과 다음 진단 단계를 이어서 제시하십시오. "
        "정확한 원인을 아직 확정하지 못해도 Source에서 확인한 실패 조건과 현재 자료로 가능한 기초 진단을 먼저 설명하십시오. "
        "추가 자료 요청으로 답변을 시작하지 마십시오. 추가 자료는 기초 답변과 우선 점검을 제공한 뒤에만, "
        "사용자가 아직 제공하지 않은 정확한 API 응답 본문, 명령 결과 또는 로그 이름으로 구체적으로 요청하십시오. "
        "이미 제공된 제품 버전, 첨부 화면, 시각 또는 로그를 다시 요청하지 마십시오. "
        f"{FOLLOWUP_OUTCOME_INSTRUCTION}"
        "문맥상 명백한 오타 후보는 짧게 가정하고 핵심 분석을 계속하십시오. 오타 확인만을 위해 답변을 중단하지 마십시오. "
        "Linux 운영 명령과 로그를 요청할 때는 실행 대상, SSH 또는 콘솔 접속 예시, 필요한 권한, 정확한 서비스명과 로그 경로, 시간 범위, 정상 기준을 포함하십시오. "
        "공개 답변에는 BMC 암호, API Key, Token, Cookie와 내부 인프라 식별자 마스킹 방법을 포함하십시오. "
        "설명 문장과 CLI 명령을 섞지 마십시오. CLI는 설명 다음 줄의 독립된 ```bash 코드 블록에 넣고, 블록 안에는 바로 복사해 실행할 명령만 쓰십시오. "
        "직전 TechFlow 답변의 원인 설명이나 점검 목록을 다시 말하지 마십시오. 후속 답변은 반드시 진단을 한 단계 더 진행해야 합니다. "
        "SELinux 전체 비활성화, chmod 777, 근거 없는 audit2allow처럼 위험하거나 과도한 우회 조치는 제안하지 마십시오."
    )
    if len(prompt) <= limit:
        return prompt
    compact_instruction = (
        "[응답 지침]\n"
        "관련 기능과 Source를 분석하고 첨부의 상태 코드·API·오류를 Source 동작과 연결하십시오. "
        f"{FOLLOWUP_OUTCOME_INSTRUCTION}"
        "방법·지원 범위 질문에는 지원 기능과 사전 조건을 먼저 답하고, 실패를 보고한 부정문은 해결 확인으로 해석하지 마십시오. "
        "최신 질문에 기초 진단, 해결 방법, 근거 있는 CLI 명령, 정상 판정 기준을 먼저 제시하십시오. "
        "명백한 오타는 짧게 알리고 분석을 계속하십시오. Linux 운영 명령·로그에는 실행 대상, SSH/콘솔 접속, 권한, "
        "정확한 .service 이름, 로그 경로, 시간 범위와 마스킹 안내를 포함하십시오. "
        "CLI는 설명과 분리한 ```bash 코드 블록으로 작성하십시오. 해결되지 않을 때만 대안과 구체적인 결과·로그를 요청하고 "
        "이미 받은 자료를 다시 요청하거나 직전 답변을 반복하지 마십시오."
    )
    compact_prefix = (
        f"[Community 기술지원 제목]\n{title[:200]}\n\n"
        f"[최초 질문]\n{_support_excerpt(original_text, 650)}\n\n"
        f"[참여자의 최신 추가 정보 또는 질문]\n{_support_excerpt(latest_human, 900)}\n\n"
        f"{diagnostic_section}"
        f"{_excerpt(typo_section, 500)}"
        f"[직전 TechFlow 답변]\n{_excerpt(previous_assistant, 650) or '없음'}\n\n"
        "[최근 대화]\n"
    )
    compact_suffix = f"\n\n{compact_instruction}"
    if len(compact_prefix) + len(compact_suffix) > limit:
        raise ValueError("conversation essentials exceed the question limit")
    available = limit - len(compact_prefix) - len(compact_suffix)
    compact_transcript: list[str] = []
    used = 0
    for row in reversed(transcript):
        row = _support_excerpt(row, 500)
        separator = 1 if compact_transcript else 0
        remaining = available - used - separator
        if remaining <= 0:
            break
        compact_transcript.append(row[:remaining])
        used += min(len(row), remaining) + separator
    compact_transcript.reverse()
    return compact_prefix + "\n".join(compact_transcript) + compact_suffix


def build_progression_retry_question(
    title: str,
    turns: Iterable[dict[str, Any]],
    incoming: dict[str, Any],
    *,
    limit: int = 4000,
    actionability_issues: Iterable[str] = (),
) -> str:
    """Build a retry prompt while reserving space for the mandatory rewrite instruction."""
    capability = capability_review_spec(str(incoming.get('question') or ''))
    if capability:
        return capability_question(capability, limit=limit)
    issues = tuple(actionability_issues)
    actionability = (
        f"\n\n{ACTIONABILITY_RETRY_INSTRUCTION}\n누락 항목: {', '.join(issues)}" if issues else ""
    )
    suffix = f"\n\n{PROGRESSION_RETRY_INSTRUCTION}{actionability}"
    if len(suffix) >= limit:
        raise ValueError("progression retry instruction must be shorter than the question limit")
    base = build_conversation_question(title, turns, incoming, limit=limit - len(suffix))
    return base + suffix


COMMAND_MARKERS = (
    "sudo ", "ssh ", "systemctl ", "journalctl ", "ausearch ", "findmnt ", "namei ", "getfacl ",
    "matchpathcon ", "restorecon ", "virsh ", "grep ", "ls -", "nc ", "qemu-img ", "df ",
)
_COMMAND_STEP = re.compile(
    r"(?<![\w./-])(?:" + "|".join(re.escape(marker) for marker in COMMAND_MARKERS)
    + r")[^`\r\n가-힣]+", re.IGNORECASE,
)


def _command_steps(value: str) -> set[str]:
    """Compare command text, not Markdown delimiters or surrounding Korean prose."""
    return {re.sub(r"\s+", " ", match.group()).strip(' .,:;').casefold()
            for match in _COMMAND_STEP.finditer(value)}


ACTION_MARKERS = (
    "재시작", "마이그레이션", "복구", "수정", "변경", "적용", "재시도", "해제", "활성화", "비활성화",
    "설치", "업데이트", "교체", "삭제", "추가", "선택", "재연결", "초기화",
)


def _plain_tokens(value: str) -> set[str]:
    return set(re.findall(r"[a-z0-9_./:-]{3,}|[가-힣]{2,}", value.casefold()))


def _similarity(left: str, right: str) -> float:
    left_tokens = _plain_tokens(left)
    right_tokens = _plain_tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    return len(left_tokens & right_tokens) / len(left_tokens | right_tokens)


def _row_text(row: object) -> str:
    if isinstance(row, str):
        return row.strip()
    if isinstance(row, dict):
        return str(row.get("action") or row.get("text") or row.get("title") or row.get("finding") or "").strip()
    return ""


def _has_relative_journal_window(rows: Iterable[str]) -> bool:
    """journalctl --since with a backward relative duration ends at now by default."""
    since_argument = re.compile(r'''--since(?:=|\s+)(?:"([^"\r\n]+)"|'([^'\r\n]+)'|([^\s`]+))''', re.IGNORECASE)
    duration = r'(?:s|sec(?:ond)?s?|m|min(?:ute)?s?|h|hr|hours?|d|days?|w|weeks?)'
    for row in rows:
        if not re.search(r'\bjournalctl\b', row, re.IGNORECASE):
            continue
        if re.search(r'(?<![A-Za-z0-9_-])(?:--follow|-f)(?![A-Za-z0-9_-])', row):
            continue
        for match in since_argument.finditer(row):
            value = next(group for group in match.groups() if group is not None).strip().casefold()
            if re.fullmatch(rf'-\s*[1-9][0-9]*\s*{duration}|[1-9][0-9]*\s*{duration}\s+ago', value):
                return True
    return False


def _has_executable_linux_step(row: str) -> bool:
    """Distinguish instructions from cited failures, cautions and requested stderr."""
    for block in re.findall(r'```(?:bash|sh|shell)?\s*\n(.*?)```', row, re.DOTALL | re.IGNORECASE):
        if _LINUX_OPERATION.search(block):
            return True
    # A request for the stdout/stderr of commands already run is evidence,
    # including rows citing several commands, not a new execution instruction.
    execution_verb = r'(?:실행|조회|확인|사용|삭제|변경|수정|재시작|설정|입력|수행|점검)\s*(?:하|해|합|할)'
    if re.search(r'표준\s*(?:출력|오류)|실행한|조회한', row) and not re.search(execution_verb, row):
        return False
    matches = list(_LINUX_OPERATION.finditer(row))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(row)
        clause = row[match.start():end]
        opening = row.rfind('`', 0, match.start())
        closing = row.find('`', match.end(), end)
        if opening >= 0 and closing >= 0:
            tail = row[closing + 1:end].lstrip()
            if re.match(r'대신|의\s*(?:표준|출력|종료|실패)|(?:를|을|는)?\s*(?:다시\s*)?'
                        r'(?:실행|반복|사용|삭제)하지\s*(?:마|말)', tail):
                continue
        prohibition = r'(?:실행|조회|확인|수행|점검|사용|삭제|반복)하지\s*(?:마|말)\S*|' \
                      r'(?:실행|조회|확인|수행|점검|사용|삭제|반복)할\s*필요(?:가)?\s*없\S*'
        remainder = re.sub(prohibition, '', clause)
        if re.search(r'(?:실행|조회|확인|사용|삭제|변경|수정|재시작|설정|입력|수행|점검)\s*'
                     r'(?:하|해|합|할)|보내|수집(?:하|해)|추출(?:하|해)|\b(?:run|execute)\b',
                     remainder, re.IGNORECASE):
            return True
        if re.search(prohibition, clause) or re.search(r'표준\s*오류|실패(?:하면|한|했|하였|한다면)', clause):
            continue
        # Unclassified mentions and bare commands remain conservative: only an
        # explicit reference/prohibition is exempt, not a new command spelling.
        return True
    return False


def _requests_log_collection(row: str) -> bool:
    if '/var/log/' in row or re.search(r'\bjournalctl\b', row, re.IGNORECASE):
        return True
    # Mentioning the source of existing evidence ("로그와 볼륨 정보로 확인한")
    # is not a request to collect a new file with a new time window.
    return bool(re.search(
        r'로그(?:를|을|가|이|는|은|도|\s+)?\s*(?:확인|수집|조회|추출|보내|제공|전달|첨부|제출|확보|필요|부탁|요청|가져)|'
        r'로그.{0,12}(?:보내\s*주|제공해|첨부해|제출해|수집해)', row,
    ))


def community_actionability_issues(result: dict[str, Any]) -> tuple[str, ...]:
    """Return missing operational context for Linux commands and log collection requests."""
    if capability_result_complete(result):
        return ()  # This mode permits feature verdicts/referrals, not operational commands.
    if str(result.get("state") or "").upper() != "ANSWERED":
        return ()
    report = result.get("report") or {}
    rows = [
        _row_text(item)
        for item in (*list(report.get("recommendedActions") or []), *list(report.get("unknowns") or []))
    ]
    text = "\n".join(item for item in rows if item)
    operation_rows = [item for item in rows if _has_executable_linux_step(item)]
    has_linux_operation = bool(operation_rows)
    has_log_request = any(_requests_log_collection(item) for item in rows)
    # A Windows Event Viewer request is not a Linux host operation.
    if not has_linux_operation and "/var/log/" not in text:
        return ()

    issues: list[str] = []
    lowered = text.casefold()
    if not _SSH_EXAMPLE.search(text) and not any(
        marker in text for marker in ("콘솔로 접속", "콘솔 또는 SSH", "터미널에 접속")
    ):
        issues.append("missing-access-example")
    target_markers = ("관리 서버", "KVM 호스트", "호스트에서", "같은 호스트", "해당 호스트", "가상머신 안", "게스트에서", "원본 호스트", "대상 호스트", "실행 호스트")

    def has_execution_target(row: str) -> bool:
        if any(marker in row for marker in target_markers):
            return True
        folded = row.casefold()
        if "journalctl" in folded and re.search(r"journalctl\s+(?:-k|--dmesg)\b", folded):
            return any(marker in text for marker in target_markers)
        if "mold.service" in folded and "관리 서버" in text:
            return True
        host_commands = ("mold-agent.service", "libvirtd.service", "virtqemud.service", "virsh ")
        return any(command in folded for command in host_commands) and any(
            marker in text for marker in ("KVM 호스트", "대상 호스트", "호스트에서")
        )

    if has_linux_operation and any(not has_execution_target(row) for row in operation_rows):
        issues.append("missing-execution-target")
    if not any(marker in lowered for marker in ("sudo", "root", "관리자 권한")):
        issues.append("missing-required-role")
    needs_service = "systemctl" in lowered or bool(re.search(r"journalctl\s+.*?(?:-u\s|--unit[= ])", lowered))
    if needs_service and not _SERVICE_UNIT.search(text):
        issues.append("missing-service-unit")
    exit_zero_criterion = re.search(
        r'종료\s*코드(?:가|는)?\s*(?:모두\s*)?0\s*(?:이어야|이면|인\s*경우|이고(?!도)|이며(?!도))', text.replace('`', ''),
    )
    if not exit_zero_criterion and not any(marker in text for marker in ("정상 기준", "성공 기준", "이면 정상", "오류 없이", "Active: active")):
        issues.append("missing-success-criteria")
    if has_log_request and "/var/log/" not in text and not re.search(
        r"journalctl\s+(?:-u\s+\S+|-k\b|--dmesg\b)", text, re.IGNORECASE,
    ):
        issues.append("missing-log-source")
    if has_log_request and not (
        ("--since" in lowered and "--until" in lowered)
        or _has_relative_journal_window(operation_rows)
        or any(marker in text for marker in (
            "상태 변경 전후", "발생 시각 전후", "오류 시각 전후", "작업 시각 전후",
        ))
    ):
        issues.append("missing-time-window")
    if has_log_request and not any(
        marker in lowered
        for marker in ("암호", "비밀번호", "api key", "token", "토큰", "cookie", "마스킹", "제거")
    ):
        issues.append("missing-redaction-guidance")
    return tuple(issues)


def community_result_advances(result: dict[str, Any], turns: Iterable[dict[str, Any]]) -> bool:
    """Return whether a follow-up adds a concrete step instead of repeating the last reply."""
    if capability_result_complete(result):
        return True  # Completeness and truthful referral replace incident-step progression.
    previous = [str(item.get("content") or "") for item in turns if item.get("role") == "ASSISTANT"]
    if not previous:
        return True
    if str(result.get("state") or "").upper() == "ABSTAINED":
        return False
    report = result.get("report") or {}
    candidates = [
        _row_text(item)
        for item in (*list(report.get("recommendedActions") or []), *list(report.get("unknowns") or []))
    ]
    candidates = [item for item in candidates if item]
    previous_text = previous[-1]
    previous_commands = set().union(*(_command_steps(text) for text in previous))
    question = str(result.get('userQuestion') or '').replace(' ', '')
    if result.get('answerIntent') == 'EXPLANATION' or any(
        word in question for word in ('사용설명', '기능설명', '어떤기준', '무슨뜻', '옵션의의미')
    ):
        explanation = str(report.get('summary') or '')
        if len(explanation) >= 30 and _similarity(explanation, previous_text) < 0.70:
            return True
    for candidate in candidates:
        commands = _command_steps(candidate)
        if commands:
            if commands - previous_commands:
                return True
            # New surrounding prose is not a new diagnostic command.
            continue
        has_action = any(marker in candidate.casefold() for marker in ACTION_MARKERS)
        if has_action and _similarity(candidate, previous_text) < 0.70:
            return True
    return False


def selected_resolution_is_unverified_recommendation(
    turns: Iterable[dict[str, Any]], resolved_post_id: str,
) -> bool:
    """A short instruction marked as best answer is not evidence that anyone tried it."""
    rows = list(turns)
    selected = next((row for row in rows if str(row.get('sourcePostId')) == resolved_post_id), {})
    text = str(selected.get('content') or '').strip()
    if len(text) > 320 or not re.search(r'하세요|하십시오|해\s*보세요|해\s*주세요|바랍니다', text):
        return False
    for row in rows:
        if row.get('role') not in {'REQUESTER', 'STAFF'}:
            continue
        if is_confirmed_resolution_report(row.get('content')):
            return False
    return True


def build_knowledge_base_question(
    title: str,
    turns: Iterable[dict[str, Any]],
    resolved_post_id: str,
    *,
    limit: int = 16000,
    update_post_id: str | None = None,
) -> str:
    """Build a bounded final synthesis prompt that always preserves the selected solution."""
    rows = sorted(
        list(turns),
        key=lambda item: (int(item.get("postNumber") or 0), str(item.get("sourcePostId") or "")),
    )

    selected_row = next(
        (item for item in rows if str(item.get("sourcePostId")) == resolved_post_id),
        None,
    )
    selected_label = ROLE_LABELS.get(str((selected_row or {}).get("role") or "STAFF"), "참여자")
    selected_number = (selected_row or {}).get("postNumber") or "-"
    selected_content = str((selected_row or {}).get("content") or "선택된 답변 본문을 찾을 수 없음").strip()[:1600]
    selected_section = (
        "[포럼에서 선택한 해결 답변]\n"
        f"- #{selected_number} {selected_label}: {selected_content}"
    )
    update_section = ''
    if update_post_id:
        update = next((item for item in rows if str(item.get('sourcePostId')) == update_post_id
                       and item.get('role') in {'REQUESTER', 'STAFF'}), None)
        if not update or not is_confirmed_resolution_report(update.get('content')):
            raise ValueError('KB update requires a visible human outcome in the supplied history')
        update_section = (
            '[선택 이후 추가된 사람의 해결 보고]\n'
            f"- #{update.get('postNumber') or '-'} {ROLE_LABELS[update['role']]}: {str(update.get('content') or '')[:1800]}\n"
            '이 보고를 기존 KB보다 우선 검토해 폐기된 원인·조치를 바로잡으십시오. 보고한 사람과 질문자를 구분하고, '
            '일부 환경의 해결 결과를 제품 전체의 필수 조건으로 일반화하지 마십시오.\n\n'
        )
    instruction = (
        "[최종 Knowledge Base 작성 지침]\n"
        "포럼에서 해결 답변으로 선택한 내용과 질문자의 후속 확인을 중심으로 전체 대화를 종합하십시오. "
        "해결 답변의 선택은 조치 시행이나 성공을 증명하지 않습니다. 조치 후 결과가 보고되지 않았다면 제안으로만 적으십시오. "
        "질문자가 특정 조치 후 해결됐다고 보고해도 그 사실만으로 추정 근본 원인이나 제품 전체의 필수 조건이 증명된 것은 아닙니다. "
        "사용자 해석과 소스에서 확인한 조건을 구분하고, 첨부에 반례가 있거나 정확한 탈락 조건을 확인하지 못했다면 불확실성과 적용 범위를 명시하십시오. "
        "확인되지 않은 추측이나 대화 중 폐기된 가설은 최종 해결책으로 쓰지 마십시오. "
        "증상에는 사용자가 겪은 현상만, 원인에는 확인된 원인만, 해결 방법에는 실제 해결에 기여한 조치만 배치하십시오. "
        "적용 버전에는 이 해결 방법을 실제 적용해도 되는 ABLESTACK 제품 버전만 적으십시오. "
        "대화에 첨부 처리 실패가 명시적으로 기록되지 않았다면 첨부파일을 내려받지 못했거나 화면을 확인하지 못했다는 문장을 만들지 마십시오. "
        "미출시 코드 비교, 개선 미확인, 제품 보완 검토 같은 내부 판단은 사용자 문서에 쓰지 마십시오. "
        "일반 사용자도 이해할 수 있는 짧고 쉬운 한국어를 사용하십시오. 제목은 만들지 마십시오."
    )
    goal = infer_reinstall_goal('', rows)
    goal_note = ('질문자는 데이터 보존이 필요 없고 스토리지 초기화 후 신규 설치를 원합니다. 보존·복원 절차로 바꾸지 마십시오.'
                 if goal == 'RESET' else '질문자는 기존 데이터를 보존한 재설치를 원합니다.' if goal == 'PRESERVE' else '')
    if goal_note:
        goal_note = '[질문자가 명시한 목표]\n' + goal_note + ' 절차 안내와 실제 작업 완료는 구분하십시오.\n\n'
    prefix = f"[Community 해결 답변 선택 주제]\n{title[:200]}\n\n{goal_note}{selected_section}\n\n{update_section}[전체 대화]\n"
    suffix = f"\n\n{instruction}"
    if len(prefix) + len(suffix) > limit:
        raise ValueError("knowledge base selected solution and instruction exceed the question limit")

    transcript: list[str] = []
    for item in rows:
        if str(item.get("sourcePostId")) == resolved_post_id:
            continue
        label = ROLE_LABELS.get(str(item.get("role") or "STAFF"), "참여자")
        content = str(item.get("content") or "").strip()[:900]
        transcript.append(f"- #{item.get('postNumber') or '-'} {label}: {content}")

    available = limit - len(prefix) - len(suffix)
    selected_transcript: list[str] = []
    used = 0
    for row in reversed(transcript):
        separator = 1 if selected_transcript else 0
        remaining = available - used - separator
        if remaining <= 0:
            break
        selected_transcript.append(row[:remaining])
        used += min(len(row), remaining) + separator
    selected_transcript.reverse()
    return prefix + "\n".join(selected_transcript) + suffix


def conversation_state_for_draft(draft: dict[str, Any]) -> str:
    """A generated reply moves directly to publication or waits for more requester data."""
    return "ANALYZING" if draft.get("draftAnswer") else "WAITING_REQUESTER"
