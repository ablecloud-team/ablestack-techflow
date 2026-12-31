"""ABLESTACK Diplo-current and Europa-preview evidence policy."""

from __future__ import annotations

import re
from typing import Any, Iterable
from .support_intent import MODE as CAPABILITY_REVIEW_MODE, capability_review_spec, capability_result_complete
from .snapshot_evidence import is_snapshot_delete_question as _is_snapshot_delete_question


CURRENT_SOURCE_PROFILES: tuple[str, ...] = (
    "SHARED_DOCS",
    "CLOUD_DIPLO",
    "WALL_MAIN",
    "COCKPIT_DIPLO",
    "GENIE_MASTER",
    "KICKSTART_MASTER",
    "QEMU_EXEC_TOOLS_MAIN",
)
PREVIEW_SOURCE_PROFILE = "CLOUD_EUROPA"
INTERNAL_REFERENCE_ONLY_PROFILE = "CLOUD_MAIN"
CURATED_PLATFORM_PROFILE = "CURATED_PLATFORM_REFERENCE"
VERSIONED_SOURCE_PROFILES = CURRENT_SOURCE_PROFILES + (PREVIEW_SOURCE_PROFILE, CURATED_PLATFORM_PROFILE)

SOURCE_ROLES = {
    "SHARED_DOCS": "CURRENT_DOCUMENTATION",
    "CLOUD_DIPLO": "CURRENT_RELEASED_CLOUD",
    "WALL_MAIN": "CURRENT_RELATED_PRODUCT",
    "COCKPIT_DIPLO": "CURRENT_RELATED_PRODUCT",
    "GENIE_MASTER": "CURRENT_RELATED_PRODUCT",
    "KICKSTART_MASTER": "CURRENT_RELATED_PRODUCT",
    "QEMU_EXEC_TOOLS_MAIN": "CURRENT_RELATED_PRODUCT",
    "CURATED_PLATFORM_REFERENCE": "CURRENT_PLATFORM_REFERENCE",
    "CLOUD_EUROPA": "UNRELEASED_PREVIEW_CLOUD",
}

EVIDENCE_PRIORITY_POLICY: tuple[dict[str, object], ...] = (
    {"priority": 1, "tier": "ABLESTACK_DOCUMENTATION", "description": "ABLESTACK 문서와 승인된 내부 운영 지식"},
    {"priority": 2, "tier": "ABLESTACK_SOURCE_CODE", "description": "Diplo와 연관 제품 코드, Europa Preview 코드"},
    {"priority": 3, "tier": "OFFICIAL_PLATFORM_DOCUMENTATION", "description": "공식 게스트 OS, libvirt, QEMU, KVM 자료"},
    {"priority": 4, "tier": "APPROVED_EXTERNAL_REFERENCE", "description": "별도 승인된 기타 외부 자료"},
)


def evidence_priority(source_profile_id: str, source_kind: str = "SOURCE_CODE") -> tuple[int, str]:
    """Return the stable product-first evidence precedence used by the provider and audit ledger."""
    if source_profile_id == "SHARED_DOCS" or source_kind == "OPERATOR_APPROVED_KNOWLEDGE":
        return 1, "ABLESTACK_DOCUMENTATION"
    if source_profile_id != CURATED_PLATFORM_PROFILE or source_kind == 'VERIFIED_PRODUCT_SOURCE':
        return 2, "ABLESTACK_SOURCE_CODE"
    if source_kind in {"OFFICIAL_EXTERNAL_DOCUMENTATION", "OFFICIAL_LIVE_WEB_DOCUMENTATION"}:
        return 3, "OFFICIAL_PLATFORM_DOCUMENTATION"
    return 4, "APPROVED_EXTERNAL_REFERENCE"

SNAPSHOT_DELETE_MARKERS: tuple[str, ...] = (
    'KVMStorageProcessor', 'deleteSnapshot', 'deleteSnapshotFile', 'QemuImg',
    'StorageVMSnapshotStrategy', 'deleteDiskSnapshot', 'DefaultVMSnapshotStrategy',
    'LibvirtDeleteVMSnapshotCommandWrapper', 'VMSnapshotManagerImpl',
    'Script.executePipedCommands', 'qemu_img_snapshot',
    'qemu-img snapshot -d', 'qemu-img snapshot -l', 'QCOW2', 'SharedMountPoint',
)

CONSOLE_CONNECTION_MARKERS: tuple[str, ...] = (
    "console",
    "console proxy",
    "consoleproxy",
    "novnc",
    "websocket",
    "websockify",
    "vnc",
    "query-vnc",
    "display-reload",
    "postcertificaterenewalcommand",
    "vnc_tls_x509_cert_dir",
    "libvirt",
    "qemu",
    "live migration",
    "라이브 마이그레이션",
    "정지 후 시작",
    "createconsoleendpoint",
    "콘솔 프록시",
)

HOST_HA_ELIGIBILITY_MARKERS: tuple[str, ...] = (
    'KVMHAProvider', 'isEligible', 'KVMHostActivityChecker', 'getNeighbors',
    'hasStoragePoolHeartbeatEnabled', 'getVolumeUuidOnHost', 'KvmHACheckOnStorage',
    'OutOfBandManagement', 'Ineligible',
)

CCVM_PREFLIGHT_MARKERS: tuple[str, ...] = (
    'cluster_config.py', 'insertScvmHost', 'ablecube', 'scvmMngt', 'echo ok',
    'create_ccvm_cloudinit.py',
)

FSFREEZE_MARKERS: tuple[str, ...] = (
    "guest-fsfreeze-freeze",
    "guest-fsfreeze-status",
    "guest-fsfreeze-thaw",
    "qemu-ga",
    "qemu guest agent",
    "qemu-guest-agent",
    "fsfreeze",
    "permission denied",
    "selinux",
    "ausearch",
    "findmnt",
    "matchpathcon",
    "restorecon",
    "스냅샷",
    "복제",
    "동결",
)

GUEST_AGENT_MARKERS: tuple[str, ...] = (
    "qemu guest agent", "qemu-guest-agent", "qemu-ga", "guest agent", "게스트 에이전트", "에이전트",
    "ubuntu", "apt", "rhel", "red hat", "rocky", "dnf", "windows", "virtio-win", "msiexec",
    "get-service", "start-service", "org.qemu.guest_agent.0", "could not be found", "service",
)

WINDOWS_TIME_MARKERS: tuple[str, ...] = (
    "Windows Server",
    "W32Time",
    "w32tm",
    "NTP",
    "manualpeerlist",
    "syncfromflags",
    "domhier",
    "resync",
    "rediscover",
    "stripchart",
    "Get-TimeZone",
    "Get-Date",
    "Restart-Service",
    "UDP 123",
)

GLUE_MARKERS: tuple[str, ...] = (
    "glue", "ceph", "rados", "rbd", "cephfs", "osd", "mon", "mgr", "mds", "pool",
    "ceph status", "ceph health detail",
)

CCVM_BOOTSTRAP_MENU_MARKERS = (
    "bootstrap.ccvm", "ablestack.json", "card-cloud-cluster-status.js",
    "클라우드센터 구성하기", "클라우드센터 연결",
)
CCVM_BASE_TEMPLATE_MARKERS = (
    "ablestack-template.qcow2", "ablestack-template-back.qcow2", "_split.",
    "backing file", "ablestack-ks.cfg",
)


def _is_ccvm_bootstrap_menu_question(question: str) -> bool:
    text = question.casefold()
    return (any(term in text for term in ("클라우드센터", "클라우드 센터", "ccvm"))
            and any(term in text for term in ("구성하기", "배포 버튼", "배포버튼", "bootstrap.ccvm"))
            and any(term in text for term in ("버튼", "메뉴", "안뜨", "안 뜨", "연결", "bootstrap.ccvm")))


def _is_ccvm_base_template_question(question: str) -> bool:
    text = question.casefold()
    return ("ablestack-template" in text
            and any(term in text for term in ("누락", "안보", "안 보", "삭제", "복구", "_split", "-back.qcow2")))


KORAL_MARKERS: tuple[str, ...] = (
    "koral", "kubernetes", "k8s", "kubectl", "pod", "deployment", "statefulset", "daemonset",
    "kubeconfig", "control plane", "cluster", "namespace", "event",
)

WALL_MARKERS: tuple[str, ...] = (
    "wall", "grafana", "dashboard", "panel", "data source", "datasource", "alert", "prometheus", "loki",
    "grafana-server", "grafana.log",
)

MOLD_MARKERS: tuple[str, ...] = (
    "mold", "cloudstack", "management server", "system vm", "console proxy", "secondary storage vm",
    "virtual router", "cloudstack api", "api command", "async job", "libvirt", "qemu", "kvm", "virsh",
)

MOLD_TEMPLATE_UPLOAD_MARKERS: tuple[str, ...] = (
    "max.template.iso.size", "MaxTemplateAndIsoSize", "setMaxUploadSize",
    "Maximum file upload size exceeded", "createUploadEntity",
    "HypervisorTemplateAdapter", "NfsSecondaryStorageResource",
    "RegisterTemplateCmd", "getMaxTemplateSizeInBytes",
)

def _is_mold_template_upload_question(question: str) -> bool:
    text = question.casefold()
    if "max.template.iso.size" in text:
        return True
    return bool(
        any(term in text for term in ("템플릿", "template", "registertemplate"))
        and any(term in text for term in ("업로드", "upload", "url로 등록", "url registration"))
    )

MOLD_STORAGE_SECURITY_MARKERS: tuple[str, ...] = (
    'podman', 'containers/storage', 'overlay', 'GraphDriver', 'UpperDir', 'LowerDir',
    'UID', 'GID', 'getent', 'stat', 'ccvm_bootstrap.sh', 'nfs-server.service',
    'exportfs', '/nfs/secondary', '/etc/exports',
)

NETWORK_REQUEST_FAILURE_MARKERS: tuple[str, ...] = (
    "createNetwork",
    "CreateNetworkCmd",
    "NetworkServiceImpl",
    "ApiErrorCode",
    "UNSUPPORTED_ACTION_ERROR",
    "PARAM_ERROR",
    "physicalNetworkId",
    "networkOfferingId",
    "guestType",
    "specifyVlan",
    "specifyIpRanges",
    "listAndSwitchSamlAccount",
    "SamlDomainSwitcher",
    "request.js",
    "plugins.js",
    "x-description",
    "errortext",
    "HTTP 432",
)

KVM_EXTERNAL_IMPORT_MARKERS: tuple[str, ...] = (
    "importVm",
    "ImportVmCmd",
    "ImportSource.EXTERNAL",
    "importKvmInstance",
    "getRemoteVmsOnKVMHost",
    "GetRemoteVmsCommand",
    "importExternalKvmVirtualMachine",
    "CopyRemoteVolumeCommand",
    "LibvirtGetRemoteVmsCommandWrapper",
    "LibvirtCopyRemoteVolumeCommandWrapper",
    "ManageInstances.vue",
    "ImportUnmanagedInstance.vue",
    "qemu+tcp",
    "qemu-img convert",
    "ablestack_v2k",
    "vCenter",
)

LIBVIRT_REMOTE_TCP_MARKERS: tuple[str, ...] = (
    "16509",
    "qemu+tcp",
    "libvirtd-tcp.socket",
    "virtproxyd-tcp.socket",
    "libvirtd.conf",
    "virtproxyd.conf",
    "auth_tcp",
    "listen_tcp",
    "firewall-cmd",
)


def versioned_plan(question: str) -> dict[str, object]:
    return {
        "state": "READY",
        "domains": ["ABLESTACK_PRODUCT"],
        "sourceProfileIds": list(VERSIONED_SOURCE_PROFILES),
        "subquestions": [
            "질문의 제품 기능, API 명령, UI 컴포넌트와 Source Symbol을 먼저 식별한다.",
            "1순위: ABLESTACK 문서와 승인된 내부 운영 지식을 확인한다.",
            "2순위: Diplo와 연관 제품 Source Code를 확인하고 Europa는 개선 예정 정보로만 비교한다.",
            "3순위: 공식 게스트 OS, libvirt, QEMU, KVM 자료에서 설치·동작·안전한 확인 방법을 보완한다.",
            "로컬 공식 자료가 없거나 갱신 기한을 넘긴 경우에만 승인된 공식 도메인을 온라인 조회한다.",
            "4순위: 앞선 근거가 부족할 때만 별도 승인된 외부 자료를 보조로 사용한다.",
        ],
        "evidencePriority": list(EVIDENCE_PRIORITY_POLICY),
        "questionsNeeded": [],
        "featureSourceTerms": list(feature_source_terms(question)),
        "question": question,
    }


STOP_WORDS = {
    "ablestack", "diplo", "europa", "관련", "변경", "진행", "주요", "필드", "무엇", "알려줘", "알려주세요",
    "현재", "제품", "기준", "코드", "검토", "원인", "조치",
}


def _query_terms(question: str) -> set[str]:
    envelope_words = {'ablestack', 'diplo', 'europa', 'community', 'knowledge', 'base', 'techflow',
                      'assistant', 'requester', 'staff'}
    identifiers = {
        item.casefold() for item in re.findall(r"[A-Za-z][A-Za-z0-9_]{5,}", question)
        if item.casefold() not in envelope_words
    }
    if identifiers:
        return identifiers
    terms = set(re.findall(r"[A-Za-z][A-Za-z0-9_]{3,}|[가-힣]{2,}", question.casefold()))
    return {item for item in terms if item not in STOP_WORDS and item not in envelope_words}


def _is_console_connection_question(question: str) -> bool:
    normalized = question.casefold()
    return "콘솔" in normalized and any(marker in normalized for marker in ("연결", "화면", "보이지", "표시"))


def _is_fsfreeze_question(question: str) -> bool:
    normalized = question.casefold()
    return any(marker in normalized for marker in (
        "guest-fsfreeze", "fsfreeze", "qemu agent", "qemu-ga", "permission denied",
    )) or (
        any(marker in normalized for marker in ("스냅샷", "복제", "freeze", "동결"))
        and any(marker in normalized for marker in ("/mnt", "새 디스크", "볼륨", "qemu"))
    )


def _is_guest_agent_question(question: str) -> bool:
    normalized = question.casefold()
    agent = any(marker in normalized for marker in (
        "qemu guest agent", "qemu-guest-agent", "qemu-ga", "guest agent", "게스트 에이전트", "에이전트",
    ))
    procedure = any(marker in normalized for marker in (
        "설치", "install", "could not be found", "not found", "서비스", "service", "실행", "시작",
    ))
    return agent and procedure


def _is_windows_time_question(question: str) -> bool:
    normalized = question.casefold()
    windows = any(marker in normalized for marker in ("windows", "윈도우"))
    time_sync = any(marker in normalized for marker in (
        "ntp", "시간", "시각", "time sync", "time synchronization", "w32time", "w32tm", "동기화",
        "clock", "timezone", "time zone", "표준 시간대",
    ))
    return windows and time_sync


def _is_glue_question(question: str) -> bool:
    normalized = question.casefold()
    return any(marker in normalized for marker in ("glue", "ceph", "rados", "rbd", "cephfs"))


def _is_koral_question(question: str) -> bool:
    normalized = question.casefold()
    return any(marker in normalized for marker in ("koral", "kubernetes", "k8s", "kubectl"))


def _is_wall_question(question: str) -> bool:
    normalized = question.casefold()
    return any(marker in normalized for marker in ("wall", "grafana"))


def _is_mold_question(question: str) -> bool:
    normalized = question.casefold()
    return any(marker in normalized for marker in ("mold", "cloudstack"))


def _is_mold_storage_security_question(question: str) -> bool:
    text = question.casefold()
    if '/var/lib/containers/storage/overlay' in text:
        return True
    if any(term in text for term in ('overlay', 'podman')) and any(term in text for term in ('소유', 'uid', 'gid', 'owner')):
        return True
    return ('nfs' in text and any(term in text for term in ('ccvm', 'mold', '몰드'))
            and any(term in text for term in ('보안', '불필요', '비활성', '예외', 'security')))


def _is_host_reinstall_question(question: str) -> bool:
    text = question.casefold()
    return (any(term in text for term in ('재설치', 'reinstall'))
            and any(term in text for term in ('cubeos', 'cube', 'ccvm', '서버', '스토리지', 'gfs', 'lun'))
            and not any(term in text for term in ('windows', '윈도우', 'ubuntu', '게스트 os')))


def _is_network_request_failure_question(question: str) -> bool:
    normalized = question.casefold()
    network = any(marker in normalized for marker in ("네트워크", "network", "createnetwork"))
    failure = any(marker in normalized for marker in (
        "요청 실패", "요청실패", "request failed", "실패", "오류", "error", "http 432", " 432",
    ))
    return network and failure


def _is_kvm_external_import_question(question: str) -> bool:
    normalized = question.casefold()
    source = any(marker in normalized for marker in (
        "standalone", "스탠드얼론", "외부 kvm", "원격 ablestack", "독립 kvm", "kvm 호스트",
    ))
    destination = any(marker in normalized for marker in (
        "hci", "mold", "클러스터", "cluster", "ablestack으로", "ablestack 환경",
    ))
    migration = any(marker in normalized for marker in (
        "v2v", "가져오기", "이관", "마이그레이션", "migration", "import",
    ))
    return source and destination and migration


def _is_libvirt_remote_tcp_question(question: str) -> bool:
    normalized = question.casefold()
    endpoint = any(marker in normalized for marker in ("16509", "qemu+tcp", "원격 libvirt"))
    procedure = any(marker in normalized for marker in (
        "개방", "열어", "여는", "설정", "구성", "허용", "방법",
    ))
    return endpoint and procedure


def _is_host_ha_eligibility_question(question: str) -> bool:
    normalized = question.casefold()
    if any(symbol in normalized for symbol in ('kvmhaprovider', 'hasstoragepoolheartbeatenabled')):
        return True
    if re.search(r'(?<![a-z0-9_])(?:list)?hostha(?:providers|resources)?(?![a-z0-9_])', normalized):
        return True
    if not re.search(r'(?<![a-z0-9_])ha(?![a-z0-9_])', normalized):
        return False
    state = any(value in normalized for value in ('ineligible','lneligible','suspect','degraded','available'))
    compact = re.sub(r'\s+', '', normalized)
    if not state and any(value in compact for value in ('가상머신ha','vmha','vm-levelha')):
        return False
    return state or '호스트' in normalized or bool(re.search(r'(?<![a-z])host(?:[0-9]+)?(?![a-z])', normalized))


def _ccvm_failure_stage(question: str) -> str:
    latest = question
    marker = '[참여자의 최신 추가 정보 또는 질문]\n'
    if marker in latest:
        latest = latest.split(marker, 1)[1].split('\n\n[', 1)[0]
    latest = latest.casefold()
    folder = max(latest.rfind('폴더생성 명령 실패'), latest.rfind('폴더 생성 명령 실패'))
    preflight = latest.rfind('command execution test failed')
    if folder >= 0 and '/vmconfig/ccvm' in latest and folder > preflight:
        return 'DIRECTORY'
    return 'PREFLIGHT' if preflight >= 0 else 'UNKNOWN'


def _is_ccvm_preflight_question(question: str) -> bool:
    text = question.casefold()
    product = any(term in text for term in ('ccvm', '클라우드센터', 'ablecube hosts and scvms'))
    return product and (
        'command execution test failed' in text
        or _ccvm_failure_stage(question) == 'DIRECTORY'
        or ('배포' in text and any(term in text for term in ('오류', '실패', 'ssh', '사전 점검')))
    )


def feature_source_terms(question: str) -> tuple[str, ...]:
    """Map a user symptom to implementation terms before source retrieval."""
    if _is_snapshot_delete_question(question):
        return SNAPSHOT_DELETE_MARKERS
    anchors: list[str] = []
    if _is_mold_template_upload_question(question):
        anchors.extend(MOLD_TEMPLATE_UPLOAD_MARKERS)
    if _is_ccvm_preflight_question(question):
        if _ccvm_failure_stage(question) == 'DIRECTORY':
            anchors.extend(('create_ccvm_cloudinit.py', 'mkdir -p', 'tools/vmconfig/ccvm'))
        anchors.extend(CCVM_PREFLIGHT_MARKERS)
    if _is_ccvm_bootstrap_menu_question(question):
        anchors.extend(CCVM_BOOTSTRAP_MENU_MARKERS)
    if _is_ccvm_base_template_question(question):
        anchors.extend(CCVM_BASE_TEMPLATE_MARKERS)
    if _is_host_ha_eligibility_question(question):
        # Retrieval expansion only: do not rewrite a user's enum or infer the live state.
        anchors.extend(HOST_HA_ELIGIBILITY_MARKERS)
    if _is_console_connection_question(question):
        anchors.extend(CONSOLE_CONNECTION_MARKERS)
    if _is_fsfreeze_question(question):
        anchors.extend(FSFREEZE_MARKERS)
    if _is_guest_agent_question(question):
        anchors.extend(GUEST_AGENT_MARKERS)
    if _is_windows_time_question(question):
        anchors.extend(WINDOWS_TIME_MARKERS)
    if _is_glue_question(question):
        anchors.extend(GLUE_MARKERS)
    if _is_koral_question(question):
        anchors.extend(KORAL_MARKERS)
    if _is_wall_question(question):
        anchors.extend(WALL_MARKERS)
    if _is_mold_question(question) and not _is_mold_storage_security_question(question) and not _is_host_reinstall_question(question) and not _is_security_capability(question):
        anchors.extend(MOLD_MARKERS)
    if _is_host_reinstall_question(question):
        anchors.extend(('install-guide-general-virtualization-cube.md', 'system-restart-vm.md',
                        'gfs_manage.py', 'create_gfs', 'cloud-vm-wizard', 'Installation Destination', 'WWID', 'LUN'))
    if _is_mold_storage_security_question(question):
        anchors.extend(MOLD_STORAGE_SECURITY_MARKERS)
    if _is_network_request_failure_question(question):
        anchors.extend(NETWORK_REQUEST_FAILURE_MARKERS)
    if _is_kvm_external_import_question(question):
        anchors.extend(KVM_EXTERNAL_IMPORT_MARKERS)
    if _is_libvirt_remote_tcp_question(question):
        anchors.extend(LIBVIRT_REMOTE_TCP_MARKERS)
    if 'iscsi' in question.casefold() and any(term in question.casefold() for term in ('재설치', '분리', '해제', 'logout', 'reinstall')):
        anchors.extend(('iscsiadm', 'node.startup', 'node.conn[0].startup', 'multipath', 'WWID',
                        'gfs_manage.py', 'create_gfs', 'cloudcenter_res', 'pcs cluster stop', 'LUN 데이터 보존'))
    if re.search(r'(?<![a-z0-9_])sync(?![a-z0-9_])', question.casefold()) and any(
        term in question.casefold() for term in ('계정', 'shadow', 'nologin', '비밀번호', '잠금', '암호화')
    ):
        anchors.extend(('CubeOS', 'setup passwd sync', 'shadow password marker', 'usermod nologin',
                        'coreutils sync.c', 'User=sync', 'sync account dependency'))
    if _is_security_capability(question):
        anchors.extend(('security_patch.py','security_patch.sh','PermitRootLogin','wheel','pam_wheel',
                        'UpdateUserCmd','ChangeUserPassword','ChangePasswordForm','--new-port','--port-change'))
    return tuple(dict.fromkeys(anchors))


def _is_security_capability(question: str) -> bool:
    spec = capability_review_spec(question)
    if not spec:
        return False
    raw = spec.original.casefold()
    return (bool(re.search(r'cube\s*os|\bmold\b|\bwall\b',raw))
            and bool(re.search(r'계정|비밀번호|패스워드|암호|ssh|포트',raw))
            and not any(word in raw for word in ('vnc','콘솔 연결','웹콘솔','웹 콘솔')))


def implementation_identifiers(question: str, *, limit: int = 40) -> tuple[str, ...]:
    """Extract explicit API, component, file, and symbol terms for a deterministic retrieval channel."""
    identifiers = re.findall(r"[A-Za-z][A-Za-z0-9_.-]{4,}", question)
    return tuple(dict.fromkeys(identifiers))[:limit]


def _is_specialized_question(question: str) -> bool:
    return bool(feature_source_terms(question))


def _utf8_prefix(value: str, limit: int) -> str:
    """Return the longest safe prefix within an exact UTF-8 byte budget."""
    return value.encode("utf-8")[:limit].decode("utf-8", errors="ignore")


def expand_retrieval_question(question: str, *, limit: int = 4000) -> str:
    """Add implementation vocabulary within the embedding UTF-8 byte boundary."""
    anchors = list(feature_source_terms(question))
    if not anchors:
        return _utf8_prefix(question, limit)
    suffix = f"\n진단 검색어: {' '.join(dict.fromkeys(anchors))}"
    suffix_bytes = len(suffix.encode("utf-8"))
    if suffix_bytes >= limit:
        raise ValueError("retrieval anchors must be shorter than the question limit")
    prefix = _utf8_prefix(question, limit - suffix_bytes).rstrip()
    return f"{prefix}{suffix}"


def _relevance_score(question: str, item: dict[str, Any]) -> int:
    searchable = f"{item.get('symbol') or ''}\n{item.get('path') or ''}\n{item.get('content') or ''}".casefold()
    score = sum(1 for term in _query_terms(question) if term in searchable)
    if _is_snapshot_delete_question(question):
        path = str(item.get('path') or '').casefold()
        if any(part in path for part in ('consoleproxy', 'consoleaccessmanager', 'novnc', 'qemu-ga')):
            return 0
        if 'guest-fsfreeze' in searchable and not any(term in searchable for term in ('deletesnapshot', 'deletesnapshotfile')):
            return 0
        return score + sum(16 for term in SNAPSHOT_DELETE_MARKERS if term.casefold() in searchable)
    if _is_mold_template_upload_question(question):
        # Match content, not just a broad class name: Config and the SSVM
        # resource contain many unrelated settings and operations.
        score += sum(14 for term in MOLD_TEMPLATE_UPLOAD_MARKERS
                     if term.casefold() in str(item.get("content") or "").casefold())
    if _is_ccvm_preflight_question(question):
        path = str(item.get('path') or '').casefold()
        directory = _ccvm_failure_stage(question) == 'DIRECTORY'
        if path.endswith('python/cluster/cluster_config.py'):
            score += 40 if 'insertscvmhost' in searchable and not directory else 8
        if path.endswith('python/vm/create_ccvm_cloudinit.py'):
            score += 48 if directory else 24
    if _is_ccvm_bootstrap_menu_question(question):
        score += sum(12 for term in CCVM_BOOTSTRAP_MENU_MARKERS if term.casefold() in searchable)
    if _is_ccvm_base_template_question(question):
        score += sum(12 for term in CCVM_BASE_TEMPLATE_MARKERS if term.casefold() in searchable)
    if _is_host_ha_eligibility_question(question):
        # Generic method/enum names alone also occur in unrelated eligibility engines.
        score += sum(8 for marker in HOST_HA_ELIGIBILITY_MARKERS
                     if marker not in {'isEligible','getNeighbors','Ineligible'} and marker.casefold() in searchable)
        score += sum(8 for marker in ('host ha','host high availability','호스트 ha','호스트ha') if marker in searchable)
        if any(marker in str(item.get('path') or '').casefold() for marker in ('kvmhaprovider','kvmhostactivitychecker')):
            score += 32
    if _is_console_connection_question(question):
        score += sum(6 for marker in CONSOLE_CONNECTION_MARKERS if marker in searchable)
        path = str(item.get("path") or "").casefold()
        if any(marker in path for marker in ("consoleproxy", "novnc", "console.vue", "systemvm")):
            score += 12
    if _is_fsfreeze_question(question):
        score += sum(6 for marker in FSFREEZE_MARKERS if marker in searchable)
        path = str(item.get("path") or "").casefold()
        if any(marker in path for marker in ("snapshot", "qemu", "agent", "freeze", "storage")):
            score += 8
    if _is_guest_agent_question(question):
        score += sum(6 for marker in GUEST_AGENT_MARKERS if marker in searchable)
        if str(item.get("sourceKind") or "") in {
            "OFFICIAL_EXTERNAL_DOCUMENTATION", "OFFICIAL_LIVE_WEB_DOCUMENTATION",
        }:
            score += 12
    if _is_windows_time_question(question):
        score += sum(7 for marker in WINDOWS_TIME_MARKERS if marker.casefold() in searchable)
        if str(item.get("sourceKind") or "") in {
            "OFFICIAL_EXTERNAL_DOCUMENTATION", "OFFICIAL_LIVE_WEB_DOCUMENTATION",
        }:
            score += 18
    if _is_glue_question(question):
        score += sum(6 for marker in GLUE_MARKERS if marker in searchable)
    if _is_koral_question(question):
        score += sum(6 for marker in KORAL_MARKERS if marker in searchable)
    if _is_wall_question(question):
        score += sum(6 for marker in WALL_MARKERS if marker in searchable)
    if _is_mold_question(question) and not _is_mold_storage_security_question(question) and not _is_host_reinstall_question(question):
        score += sum(6 for marker in MOLD_MARKERS if marker in searchable)
    if _is_host_reinstall_question(question):
        path = str(item.get('path') or '').casefold()
        if not _is_console_connection_question(question) and any(term in path for term in ('consoleaccessmanagerimpl', 'consoleproxyload')):
            return 0
        if any(term in path for term in ('install-guide-general-virtualization', 'system-restart-vm', 'gfs_manage.py')):
            score += 40
    if _is_mold_storage_security_question(question):
        path = str(item.get('path') or '').casefold()
        if not _is_console_connection_question(question) and any(term in path for term in (
            'consoleaccessmanagerimpl', 'libvirtconsoleproxyload', 'checkconsoleproxyload',
        )):
            return 0
        score += sum(8 for marker in MOLD_STORAGE_SECURITY_MARKERS if marker.casefold() in searchable)
        if any(term in path for term in ('ccvm_bootstrap.sh', 'podman-inspect', 'containers-storage')):
            score += 30
    if _is_security_capability(question):
        path = str(item.get('path') or '').casefold()
        if any(part in path for part in ('consoleproxy','consoleaccessmanager','console.vue')):
            return 0
        if any(part in path for part in ('security_patch','updateusercmd','pkg/api/user.go','changepasswordform')):
            score += 48
    if _is_network_request_failure_question(question):
        score += sum(7 for marker in NETWORK_REQUEST_FAILURE_MARKERS if marker.casefold() in searchable)
        path = str(item.get("path") or "").casefold()
        if any(marker in path for marker in (
            "createnetworkcmd.java", "networkserviceimpl.java", "apierrorcode.java", "apiserver.java",
            "samldomainswitcher.vue", "request.js", "plugins.js",
        )):
            score += 30
    if _is_kvm_external_import_question(question):
        score += sum(8 for marker in KVM_EXTERNAL_IMPORT_MARKERS if marker.casefold() in searchable)
        path = str(item.get("path") or "").casefold()
        if any(marker in path for marker in (
            "importvmcmd.java", "unmanagedvmsmanagerimpl.java",
            "libvirtgetremotevmscommandwrapper.java", "libvirtcopyremotevolumecommandwrapper.java",
            "manageinstances.vue", "importunmanagedinstance.vue", "ablestack_v2k.sh",
        )):
            score += 36
    if _is_libvirt_remote_tcp_question(question):
        score += sum(9 for marker in LIBVIRT_REMOTE_TCP_MARKERS if marker.casefold() in searchable)
        path = str(item.get("path") or "").casefold()
        if any(marker in path for marker in (
            "libvirtgetremotevmscommandwrapper.java", "libvirtd", "virtproxyd", "remote",
        )):
            score += 32
    return score


def relevant_results(question: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    terms = _query_terms(question)
    if not terms:
        return []
    if not _is_specialized_question(question):
        relevant = []
        for item in rows:
            searchable = f"{item.get('symbol') or ''}\n{item.get('path') or ''}\n{item.get('content') or ''}".casefold()
            if any(term in searchable for term in terms):
                relevant.append(item)
        return relevant
    ranked = [(_relevance_score(question, item), index, item) for index, item in enumerate(rows)]
    return [item for score, _, item in sorted(ranked, key=lambda value: (-value[0], value[1])) if score > 0]


def coverage_payload(question: str, results_by_profile: dict[str, list[dict[str, Any]]]) -> list[dict[str, object]]:
    relevant_by_profile = {key: relevant_results(question, value) for key, value in results_by_profile.items()}
    return [
        {
            "sourceProfileId": profile_id,
            "role": SOURCE_ROLES[profile_id],
            "state": "EVIDENCE_FOUND" if relevant_by_profile.get(profile_id) else "NO_RELEVANT_EVIDENCE",
            "evidenceCount": len(relevant_by_profile.get(profile_id) or ()),
        }
        for profile_id in VERSIONED_SOURCE_PROFILES
    ]


def select_context_results(question: str, results_by_profile: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """Keep every source reviewed while bounding a provider request to twenty chunks."""
    selected: list[dict[str, Any]] = []
    for profile_id in VERSIONED_SOURCE_PROFILES:
        if _is_specialized_question(question):
            if _is_mold_template_upload_question(question):
                limit = {
                    "SHARED_DOCS": 3, "CLOUD_DIPLO": 6,
                    CURATED_PLATFORM_PROFILE: 3, "CLOUD_EUROPA": 1,
                }.get(profile_id, 1)
            elif _is_network_request_failure_question(question):
                limit = {
                    "SHARED_DOCS": 3,
                    "CLOUD_DIPLO": 6,
                    CURATED_PLATFORM_PROFILE: 2,
                    "CLOUD_EUROPA": 2,
                }.get(profile_id, 1)
            else:
                limit = {
                    "SHARED_DOCS": 3,
                    "CLOUD_DIPLO": 3,
                    CURATED_PLATFORM_PROFILE: 4,
                    "CLOUD_EUROPA": 3,
                }.get(profile_id, 1)
        else:
            limit = 4 if profile_id in {"SHARED_DOCS", "CLOUD_DIPLO", "CLOUD_EUROPA"} else 1
        for item in relevant_results(question, results_by_profile.get(profile_id) or [])[:limit]:
            value = dict(item)
            value.setdefault("sourceProfileId", profile_id)
            priority, tier = evidence_priority(profile_id, str(item.get("sourceKind") or "SOURCE_CODE"))
            value.update(evidencePriority=priority, evidenceTier=tier)
            selected.append(value)
    return sorted(
        selected,
        key=lambda item: (int(item["evidencePriority"]), VERSIONED_SOURCE_PROFILES.index(str(item["sourceProfileId"]))),
    )[:20]


def evidence_ledger(result: dict[str, Any]) -> dict[str, object]:
    report = result.get("report") or {}
    return {
        "policy": "PRODUCT_FIRST_EVIDENCE_V2",
        "evidencePriority": list(EVIDENCE_PRIORITY_POLICY),
        "coverage": result.get("coverage") or [],
        "currentAssessment": report.get("currentAssessment"),
        "previewAssessment": report.get("previewAssessment"),
        "previewGuidance": report.get("previewGuidance"),
        "citations": result.get("citations") or [],
    }


def _projection_replacements(citations: Iterable[dict[str, Any]]) -> set[str]:
    values: set[str] = set()
    for item in citations:
        for key in ("repository", "branch", "commit", "path", "citationId", "chunkId", "sourceProfileId"):
            value = str(item.get(key) or "").strip()
            if value:
                values.add(value)
    values.update(VERSIONED_SOURCE_PROFILES)
    values.update({"CLOUD_MAIN", "ablecloud-team"})
    return values


def sanitize_public_text(value: object, citations: Iterable[dict[str, Any]] = ()) -> str:
    text = str(value or "").strip()
    container_paths: dict[str, str] = {}

    def protect_container_path(match: re.Match[str]) -> str:
        token = f'TECHFLOW_SAFE_CONTAINER_PATH_{len(container_paths)}'
        container_paths[token] = match[0]
        return token

    text = re.sub(r'''/var/lib/containers/storage/overlay(?![\w.-])(?:/[^\s`"'(),]+)*''', protect_container_path, text)
    # This exact installed executable is operational syntax, not a source path.
    # Do not whitelist a directory, a suffix, or a repository path containing it.
    qemu_executable = 'TECHFLOW_SAFE_QEMU_IMG_EXECUTABLE'
    text = re.sub(r'(?<![\w./-])/usr/bin/qemu-img(?![\w./-])', qemu_executable, text)
    # This fixed product service name is needed for a copyable read-only check.
    # Keep all other internal URLs under the existing public projection policy.
    safe_operational_urls = {
        "http://ccvm-mngt:8080/": "TECHFLOW_SAFE_CCVM_HTTP_URL",
    }
    # Fixed, published CCVM diagnostics. Preserve an exact file or bare API
    # path, not arbitrary suffixes, host URLs, or request query strings.
    safe_ccvm_references = {
        "/usr/share/cockpit/ablestack/tools/properties/ablestack.json": "TECHFLOW_SAFE_CCVM_STATUS_FILE",
        "/api/v1/license": "TECHFLOW_SAFE_CCVM_LICENSE_ROUTE",
    }
    for ref, token in safe_ccvm_references.items():
        text = re.sub(rf"(?<![\w./:@-]){re.escape(ref)}(?![\w./?&#=@:-])", token, text)
    safe_system_paths = {
        "/dev/virtio-ports/org.qemu.guest_agent.0": "TECHFLOW_SAFE_QGA_CHANNEL_PATH",
        "/etc/libvirt/libvirtd.conf": "TECHFLOW_SAFE_LIBVIRTD_CONFIG_PATH",
        "/etc/libvirt/virtproxyd.conf": "TECHFLOW_SAFE_VIRTPROXYD_CONFIG_PATH",
        "/var/log/cloudstack/management/management-server.log": "TECHFLOW_SAFE_MANAGEMENT_LOG_PATH",
        "/var/log/cloudstack/agent/agent.log": "TECHFLOW_SAFE_AGENT_LOG_PATH",
        "/var/log/libvirt/qemu/scvm.log": "TECHFLOW_SAFE_SCVM_LOG_PATH",
        "/sbin/nologin": "TECHFLOW_SAFE_NOLOGIN_PATH",
        "/bin/sync": "TECHFLOW_SAFE_SYNC_PATH",
        "/etc/shadow": "TECHFLOW_SAFE_SHADOW_PATH",
        "/etc/exports": "TECHFLOW_SAFE_EXPORTS_PATH",
        "/nfs/primary": "TECHFLOW_SAFE_NFS_PRIMARY_PATH",
        "/nfs/secondary": "TECHFLOW_SAFE_NFS_SECONDARY_PATH",
        "/etc/inetd.conf": "TECHFLOW_SAFE_INETD_PATH",
        "/etc/xinetd.d/": "TECHFLOW_SAFE_XINETD_PATH",
    }
    for path, placeholder in safe_system_paths.items():
        text = text.replace(path, placeholder)
    for url, placeholder in safe_operational_urls.items():
        text = text.replace(url, placeholder)
    citation_tokens: set[str] = set()
    for item in citations:
        for key in ("citationId", "chunkId", "sourceVersionId"):
            token = str(item.get(key) or "").strip()
            if token:
                citation_tokens.add(token)
    for token in sorted(citation_tokens, key=len, reverse=True):
        text = re.sub(rf"\s*\[{re.escape(token)}\]", "", text)
        text = text.replace(token, "")
    for secret in sorted(_projection_replacements(citations), key=len, reverse=True):
        if re.fullmatch(r"[A-Za-z0-9_.-]+", secret):
            text = re.sub(
                rf"(?<![A-Za-z0-9_.-]){re.escape(secret)}(?![A-Za-z0-9_.-])",
                "제품 내부 구현",
                text,
            )
        else:
            text = text.replace(secret, "제품 내부 구현")
    text = re.sub(r"(?:https?://)?(?:www\.)?github\.com/\S+", "제품 내부 근거", text, flags=re.IGNORECASE)
    text = re.sub(r"https?://\S+", "내부 검토 자료", text, flags=re.IGNORECASE)
    text = re.sub(r"\b[0-9a-f]{40}\b", "제품 버전", text, flags=re.IGNORECASE)
    text = re.sub(r"(?:[\w.-]+/){2,}[\w.@-]+(?::\d+(?:-\d+)?)?", "제품 내부 경로", text)
    text = re.sub(r"\b(?:citation|chunk|evidence)[-_]?[A-Za-z0-9-]+\b", "내부 근거", text, flags=re.IGNORECASE)
    for path, placeholder in safe_system_paths.items():
        text = text.replace(placeholder, path)
    for url, placeholder in safe_operational_urls.items():
        text = text.replace(placeholder, url)
    for ref, token in safe_ccvm_references.items():
        text = text.replace(token, ref)
    for token, path in container_paths.items():
        text = text.replace(token, path)
    text = text.replace(qemu_executable, '/usr/bin/qemu-img')
    return re.sub(r"[ \t]+", " ", text).strip()


_OPERATIONAL_PREFIX = re.compile(r"^\s*((?:\[[^\]\r\n]+\]\s*)+)(.*)$", re.DOTALL)
_PUBLIC_ROLE_LABELS = (
    ("호스트 관리자", "서버 관리자는"),
    ("서버 관리자", "서버 관리자는"),
    ("네트워크 관리자", "네트워크 관리자는"),
    ("관리자", "관리자는"),
)
_INTERNAL_OPERATIONAL_LABELS = {
    "읽기 전용", "읽기전용", "변경 없음", "변경없음", "변경", "호스트 관리자", "서버 관리자",
    "네트워크 관리자", "관리자", "read-only", "readonly", "no change", "non-mutating",
}


def naturalize_operational_prefix(value: str) -> str:
    """Convert internal action metadata into a sentence a product user can understand."""
    match = _OPERATIONAL_PREFIX.match(value)
    if not match:
        return value
    labels = [part.strip() for part in re.findall(r"\[([^\]]+)\]", match.group(1))]
    tokens = {
        token.strip().casefold()
        for label in labels
        for token in re.split(r"[·,/|+]", label)
        if token.strip()
    }
    allowed = {item.casefold() for item in _INTERNAL_OPERATIONAL_LABELS}
    if not tokens or not tokens.issubset(allowed):
        return value
    body = match.group(2).strip()
    for label, subject in _PUBLIC_ROLE_LABELS:
        if label.casefold() in tokens:
            if body.startswith(subject):
                return body
            return f"{subject} {body}"
    return body


def normalize_public_brand_names(text: str) -> str:
    """Project product prose to Glue without rewriting executable/source literals."""
    literals = r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`|https?://\S+|(?m:^[ \t]{4,}[^\n]+))"
    parts = re.split(literals, text)
    for index in range(0, len(parts), 2):
        # Paths, package names and unquoted ceph CLI invocations are identifiers.
        parts[index] = re.sub(
            r"(?<![\w/.-])ceph(?![\w/.-])"
            r"(?!\s+(?:-\S*|status\b|health\b|osd\b|mon\b|mgr\b|mds\b|"
            r"fs\b|df\b|auth\b|config\b|quorum_status\b|versions\b|version\b|"
            r"crash\b|tell\b|orch\b|dashboard\b|pg\b))",
            "Glue", parts[index], flags=re.IGNORECASE,
        )
    return "".join(parts)


def simplify_public_text(value: object, citations: Iterable[dict[str, Any]] = ()) -> str:
    """Prefer short user-facing Korean while preserving commands and essential product names."""
    text = normalize_public_brand_names(naturalize_operational_prefix(sanitize_public_text(value, citations)))
    replacements = (
        ("QEMU 프로세스 내부의 VNC 통신 소켓", "가상머신 실행 프로그램(QEMU)의 콘솔 연결(VNC)"),
        ("QEMU 프로세스", "가상머신 실행 프로그램(QEMU)"),
        ("VNC 통신 소켓", "콘솔 연결 통로(VNC)"),
        ("VNC 세션", "콘솔 연결(VNC)"),
        ("게스트 운영체제", "가상머신 안의 운영체제"),
        ("Console Proxy VM", "콘솔 연결을 중계하는 시스템 가상머신"),
        ("noVNC WebSocket", "브라우저 콘솔 연결"),
        ("WebSocket", "브라우저 실시간 연결"),
        ("엔드포인트", "연결 정보"),
        ("런타임", "실행 환경"),
    )
    for old, new in replacements:
        text = text.replace(old, new)
    text = re.sub(r"(?<=\d)\s*~\s*(?=\d)", "–", text)
    return text


_SYMPTOM_ANALYSIS_MARKERS = (
    "가능성", "확정할", "확인해야", "점검해야", "근거", "로그는 제공", "자료는 제공",
    "현재 릴리스", "중계합니다", "처리하며", "세션을 끊", "브라우저→", "console proxy",
    "websocket", "novnc", "vnc 포트", "네트워크 경로", "구현",
)
_SYMPTOM_OBSERVATION_MARKERS = (
    "표시", "멈", "열리", "보이지", "진행되지", "연결중", "접근", "실패", "오류", "응답하지", "동작하지",
    "셧다운", "꺼지", "꺼짐", "종료되", "부팅되지", "실행되지",
)


def _is_user_observed_symptom(text: str) -> bool:
    normalized = text.casefold()
    return (
        any(marker in normalized for marker in _SYMPTOM_OBSERVATION_MARKERS)
        and not any(marker in normalized for marker in _SYMPTOM_ANALYSIS_MARKERS)
    )


def _section_values(rows: Iterable[object], citations: Iterable[dict[str, Any]]) -> list[str]:
    values: list[str] = []
    for row in rows:
        raw = row if isinstance(row, str) else (
            row.get("text") or row.get("title") or row.get("action") or row.get("finding") or ""
        )
        clean = simplify_public_text(raw, citations)
        if clean and clean not in values:
            values.append(clean)
    return values


def _is_causal_artifact_finding(value: str) -> bool:
    """Keep causal attachment observations in Cause without leaking evidence identifiers."""
    folded = value.casefold()
    subject = any(term in folded for term in ("vnc", "qemu", "libvirt", "세션", "소켓", "연결"))
    state = any(term in folded for term in (
        "still_open", "waiting", "interrupted", "남아", "해제되지", "대기", "중단", "실패", "error", "오류",
    ))
    return subject and state


_INLINE_CODE = re.compile(r"`([^`\r\n]+)`")
_FENCED_CODE = re.compile(r"```[^`\r\n]*\r?\n(.*?)```", re.S)
_MASKED_CLI_TARGET = re.compile(r"제품 내부 경로|내부 검토 자료|제품 내부 근거")
_CLI_PREFIXES = (
    "sudo ", "systemctl ", "journalctl ", "ausearch ", "findmnt ", "namei ",
    "getfacl ", "matchpathcon ", "restorecon ", "virsh ", "qemu-ga ", "ls ",
    "grep ", "curl ", "getent ", "ip ", "ss ", "getenforce", "sestatus", "mount ", "cat ",
    "nc ", "qemu-img ", "df ", "iscsiadm ", "multipath ", "lsblk ", "pvs ", "lvs ", "pcs ", "cloud-init ",
    "usermod ", "passwd ",
    "podman ", "stat ", "exportfs ", "rpcinfo ",
    "apt ", "apt-get ", "dnf ", "rpm ", "dpkg ", "msiexec.exe ", "get-service ", "start-service ",
    "restart-service ", "get-timezone", "get-date", "w32tm ", "tzutil.exe ",
)

_POWERSHELL_PREFIXES = (
    "msiexec.exe ", "get-service ", "start-service ", "restart-service ", "stop-service ",
    "get-timezone", "get-date", "w32tm ", "tzutil.exe ",
)


def _looks_like_cli(value: str) -> bool:
    candidate = value.strip().removeprefix("$ ").casefold()
    return any(candidate == prefix.strip() or candidate.startswith(prefix) for prefix in _CLI_PREFIXES)


def _format_copyable_cli(value: str) -> str:
    """Move inline shell commands below their explanation as copy-ready blocks."""
    if _MASKED_CLI_TARGET.search(value):
        note = "경로가 가려진 명령 대신, 설치본에 맞는 진단 경로를 기술지원센터에서 확인해 주세요."
        value = _FENCED_CODE.sub(
            lambda m: note if _MASKED_CLI_TARGET.search(m.group(1)) else m.group(0), value,
        )
        lines = []
        for line in value.splitlines():
            if any(_looks_like_cli(c) and _MASKED_CLI_TARGET.search(c)
                   for c in [line, *_INLINE_CODE.findall(line)]):
                if note not in lines:
                    lines.append(note)
            else:
                lines.append(line)
        value = "\n".join(lines)
    # Reuse the prohibition guard already proposed in PR #163, without bringing
    # its unrelated operational-topic/retrieval changes into this repair.
    if "```" in value or re.search(
        r'실행하지|사용하지|반복하지|삭제하지|금지|권하지|실행.{0,8}마십시오|표준\s*오류|실패한|대신', value,
    ):
        return value
    commands: list[str] = []

    def replace(match: re.Match[str]) -> str:
        candidate = match.group(1).strip()
        if not _looks_like_cli(candidate):
            return match.group(0)
        if candidate.casefold() == "w32tm /stripchart":
            candidate = "w32tm /stripchart /computer:<NTP_SERVER> /dataonly /samples:5"
        commands.append(candidate.removeprefix("$ "))
        return "다음 명령"

    explanation = _INLINE_CODE.sub(replace, value).strip().replace("다음 명령를", "다음 명령을").replace("다음 명령로", "다음 명령으로").replace("다음 명령는", "다음 명령은")
    explanation = re.sub(
        r"다음 명령(?:\s*(?:,|과|와)\s*다음 명령)+",
        "아래 명령",
        explanation,
    ).replace("아래 명령를", "아래 명령을").replace("아래 명령는", "아래 명령은")
    if not commands:
        return value
    unique_commands = list(dict.fromkeys(commands))
    language = "powershell" if all(
        command.casefold().startswith(_POWERSHELL_PREFIXES) for command in unique_commands
    ) else "bash"
    return f"{explanation}\n\n```{language}\n" + "\n".join(unique_commands) + "\n```"


def format_public_answer(result: dict[str, Any]) -> str | None:
    """Render an ongoing Community reply in a friendly engineer-to-user voice.

    Ongoing support replies intentionally avoid the fixed Knowledge Base section
    template. They explain the current assessment, offer the safest next steps,
    and ask only for information that is still needed.
    """
    citations = result.get("citations") or []
    if result.get('answerMode') == CAPABILITY_REVIEW_MODE:
        if not capability_result_complete(result):
            return None
        lines = ['문의하신 항목별로 가능 여부와 적용 조건을 나누어 답변드립니다.']
        for index,row in enumerate(result['capabilityAnswers'],1):
            question = simplify_public_text(row['question'],citations).replace('\n',' ')
            body = simplify_public_text(row['answer'],citations)
            lines.extend(['',f'### {index}. {question}',f'**{row["verdict"]}** — {body}'])
        notes = result.get('capabilityUnknowns') or []
        if notes:
            lines.extend(['','### 기술지원센터 확인사항'])
            lines.extend('- '+simplify_public_text(note,citations) for note in notes)
            lines.append('위 범위는 ABLECLOUD 기술지원센터에 공식 적용 여부를 문의해 주세요.')
        return '\n'.join(lines).strip()
    if result.get("state") == "NEEDS_INFORMATION":
        needed = result.get("questionsNeeded") or (result.get("plan") or {}).get("questionsNeeded") or []
        lines = [
            "확인을 도와드리겠습니다. 다만 지금 알려주신 내용만으로는 원인을 단정하기 어렵습니다.",
            "아래 정보를 알려주시면 앞서 주신 내용과 함께 확인해서 다음 조치를 안내하겠습니다.",
            "",
        ]
        lines.extend(f"- {simplify_public_text(item, citations)}" for item in needed)
        return "\n".join(line for line in lines if line is not None).strip()
    if result.get("state") == "ABSTAINED":
        needed = result.get("questionsNeeded") or (result.get("plan") or {}).get("questionsNeeded") or []
        lines = [
            "확인을 도와드리겠습니다. 현재 자료만으로는 원인을 안전하게 하나로 좁히기 어려워 몇 가지 확인이 더 필요합니다.",
            "우선 사용 중인 ABLESTACK Diplo 버전과 문제가 발생한 시각을 알려주세요. 가능하면 같은 시각의 관리 서버·호스트 로그나 화면 캡처도 함께 올려주세요.",
        ]
        if needed:
            lines.extend(["", "특히 아래 내용을 확인해 주시면 좋습니다."])
            lines.extend(f"- {simplify_public_text(item, citations)}" for item in needed[:6])
        lines.extend(["", "자료를 댓글로 남겨주시면 지금 질문의 맥락을 유지해서 다음 확인 순서를 이어서 안내하겠습니다."])
        return "\n".join(lines).strip()
    if result.get("state") != "ANSWERED" or not result.get("report"):
        return None

    report = result["report"]
    summary = simplify_public_text(report.get("summary"), citations)
    diagnoses = _section_values(report.get("diagnoses") or [], citations)
    actions = _section_values(report.get("recommendedActions") or [], citations)
    unknowns = _section_values(report.get("unknowns") or [], citations)
    artifact_findings = _section_values(report.get("artifactEvidence") or [], citations)
    lines: list[str] = []

    if summary:
        lines.append(summary)
    elif diagnoses:
        lines.append(f"확인해 보니 {diagnoses[0]}")
        diagnoses = diagnoses[1:]
    else:
        lines.append("말씀해 주신 현상을 기준으로 확인해 보겠습니다.")

    if actions:
        lead = {"EXPLANATION": "각 항목은 다음과 같이 이해하시면 됩니다.",
                "PROCEDURE": "다음 순서로 진행하십시오."}.get(result.get('answerIntent'), "먼저 다음 해결 방법을 적용해 보세요.")
        lines.extend(["", lead])
        lines.extend(f"{index}. {_format_copyable_cli(value)}" for index, value in enumerate(actions[:6], 1))
    if artifact_findings:
        lines.extend(["", "첨부해 주신 자료에서는 다음 내용을 확인했습니다."])
        lines.extend(f"- {value}" for value in artifact_findings[:20])
    runtime_context = " ".join([summary, *diagnoses]).casefold()
    if report.get("currentAssessment") == "CURRENT_RUNTIME_ISSUE" and any(
        marker in runtime_context for marker in ("qemu", "vnc", "콘솔 연결")
    ):
        lines.extend([
            "",
            "현재 자료로는 ABLESTACK 제품 코드의 오류라기보다 가상화 프로그램이 일시적으로 정상 상태를 잃은 문제에 가깝습니다.",
        ])
    if diagnoses:
        lines.extend(["", "이 방법을 먼저 권장하는 이유는 다음과 같습니다."])
        lines.extend(f"- {value}" for value in diagnoses[:3])
    if unknowns:
        lines.extend([
            "",
            "정확한 지원 여부를 확인하려면 다음 정보가 필요합니다." if result.get('answerIntent') == 'EXPLANATION'
            else "위 조치로 해결되지 않으면 아래 결과를 알려주세요. 이미 제공한 내용은 다시 보내지 않으셔도 됩니다.",
        ])
        lines.extend(f"- {_format_copyable_cli(value)}" for value in unknowns[:6])
    if not actions and not unknowns:
        lines.extend(["", "진행 결과를 알려주시면 같은 맥락에서 다음 확인을 이어가겠습니다."])
    return "\n".join(lines).strip()


def format_knowledge_base(result: dict[str, Any]) -> str | None:
    """Render the resolved conversation as a stable Knowledge Base article body."""
    if result.get("state") in {"NEEDS_INFORMATION", "ABSTAINED"}:
        needed = result.get("questionsNeeded") or (result.get("plan") or {}).get("questionsNeeded") or []
        question = simplify_public_text(result.get("userQuestion"), [])
        lines = [
            "### 증상",
            f"- {question}" if question else "- 질문에 대한 추가 확인이 필요합니다.",
            "",
            "### 원인",
            "- 현재 정보만으로는 원인을 확정할 수 없습니다.",
        ]
        if needed:
            lines.extend(["", "### 추가로 필요한 정보", *(f"- {item}" for item in needed)])
        lines.extend([
            "",
            "### 해결 방법",
            "- 요청한 정보를 확인한 뒤 안전한 확인 순서와 해결 방법을 안내하겠습니다.",
            "",
            "### 추가 고려사항",
            "- 현재까지 확인한 내용과 이후 제공되는 자료를 같은 기술지원 맥락으로 계속 검토합니다.",
            "",
            "### 적용 버전",
            "- ABLESTACK Diplo",
        ])
        return "\n".join(lines).strip()
    if result.get("state") != "ANSWERED" or not result.get("report"):
        return None
    report = result["report"]
    citations = result.get("citations") or []
    lines: list[str] = []
    procedure = result.get('answerIntent') == 'PROCEDURE'
    recommendation_only = bool(result.get('recommendationOnly')) and not procedure
    action_heading = '확인 및 조치 제안' if recommendation_only else '해결 방법'

    symptom_candidates = _section_values(report.get("observedFacts") or [], citations)
    symptom_values = symptom_candidates if procedure else [value for value in symptom_candidates if _is_user_observed_symptom(value)]
    if not symptom_values:
        summary = simplify_public_text(report.get("summary"), citations)
        if summary and _is_user_observed_symptom(summary):
            symptom_values.append(summary)
    cause_values = _section_values(report.get("diagnoses") or [], citations)
    artifact_findings = _section_values(report.get("artifactEvidence") or [], citations)
    causal_artifact_findings = [value for value in artifact_findings if _is_causal_artifact_finding(value)]
    contextual_artifact_findings = [value for value in artifact_findings if value not in causal_artifact_findings]
    action_values = _section_values(report.get("recommendedActions") or [], citations)
    if report.get("currentAssessment") == "CURRENT_RUNTIME_ISSUE" and any(
        term in " ".join(cause_values).casefold() for term in ("qemu", "vnc", "콘솔 연결")
    ):
        cause_values = [
            *causal_artifact_findings,
            "가상머신 실행 프로그램(QEMU)에서 이전 콘솔 연결(VNC)이 정상적으로 끝나지 않아 새 연결을 받지 못하는 상태일 수 있습니다.",
        ]
    else:
        cause_values = [*causal_artifact_findings, *cause_values]
    if recommendation_only:
        cause_values = ['선택된 답변은 조치 제안입니다. 답변 선택 자체는 실제 원인이나 조치 후 결과를 확인한 근거가 아닙니다.']
        contextual_artifact_findings = artifact_findings
    for heading, values, empty_message in (
        ("요청 및 현재 상태" if procedure else "증상", symptom_values, "요청 범위 확인이 필요합니다." if procedure else "확인된 증상 정보가 없습니다."),
        ("절차 판단" if procedure else "원인", cause_values, "현재 근거에서 확인된 원인은 없습니다."),
        (action_heading, action_values, "추가 정보를 확인한 뒤 해결 방법을 결정해야 합니다."),
    ):
        lines.extend(["", f"### {heading}"])
        lines.extend(f"- {_format_copyable_cli(value) if heading == action_heading else value}" for value in values or [empty_message])
    information_requests: list[str] = []
    considerations: list[str] = list(contextual_artifact_findings)
    attachment_failure_recorded = bool(result.get("attachmentFailureRecorded"))
    for row in report.get("unknowns") or []:
        clean = simplify_public_text(row, citations)
        if not clean:
            continue
        if not attachment_failure_recorded and _is_unverified_attachment_failure(clean):
            continue
        if procedure:
            considerations.append(clean)
            continue
        if any(marker in clean for marker in ("필요", "확인", "제공", "알려", "첨부", "로그", "화면")):
            if clean not in information_requests:
                information_requests.append(clean)
        elif clean not in considerations:
            considerations.append(clean)
    if information_requests:
        insertion = lines.index(f"### {action_heading}")
        lines[insertion:insertion] = [
            "### 추가로 필요한 정보",
            *(f"- {value}" for value in information_requests),
            "",
        ]
    lines.extend(["", "### 실행 전 확인 사항" if procedure else "### 추가 고려사항"])
    lines.extend(f"- {value}" for value in considerations or ["별도의 추가 고려사항은 확인되지 않았습니다."])

    lines.extend(["", "### 적용 버전"])
    lines.append("- ABLESTACK Diplo")
    lines.extend(["", "> 이 문서는 포럼에서 선택된 해결 답변을 중심으로 TechFlow가 대화를 정리한 Knowledge Base입니다."])
    return "\n".join(line for line in lines if line is not None).strip()


def _is_unverified_attachment_failure(value: str) -> bool:
    normalized = re.sub(r"\s+", " ", value).casefold()
    attachment = any(marker in normalized for marker in ("첨부파일", "첨부 파일", "첨부자료", "첨부 자료"))
    unavailable = any(
        marker in normalized
        for marker in ("내려받지 못", "다운로드하지 못", "확인할 수 없", "읽지 못", "분석하지 못")
    )
    return attachment and unavailable


def projection_is_safe(text: str) -> bool:
    forbidden = (
        r"https?://", r"github\.com/", r"\b[0-9a-f]{40}\b", r"CLOUD_(?:DIPLO|EUROPA|MAIN)",
        r"ablecloud-team/", r"#L\d+", r"(?:\.java|\.py|\.ts|\.md):\d+",
    )
    return not any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in forbidden)
