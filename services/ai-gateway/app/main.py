"""TechFlow AI Gateway Issue #41 FastAPI application."""

from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import hashlib
import json
import logging
from pathlib import Path
import re
from threading import RLock
import time
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from . import __version__
from .config import ConfigurationError, FLARUM_USER_ID_PATTERN, Settings
from .models import (
    ApiMeta,
    CompatibilitySetCreateRequest,
    ComprehensiveQueryRequest,
    ComprehensiveSynthesisRequest,
    CommunityCaseCreateRequest,
    CommunityDecisionRequest,
    CommunityPublishRequest,
    Envelope,
    EvaluationExecuteRequest,
    EvaluationRunCreateRequest,
    GroundedQueryRequest,
    IngestionCreateRequest,
    JobCompletionRequest,
    JobRunRequest,
    OperationFailureRequest,
    OperationRecoveryRequest,
    QueryRequest,
    SourceApprovalRequest,
    SourceCreateRequest,
    SourceDiscoveryRequest,
    SourceScanRequest,
)
from .evaluation import judge_case, load_golden_set
from .postgres_store import PostgresStore
from .embedding import EmbeddingsAdapter, build_embedding_adapter
from .provider import (
    PROVIDER_PROFILES,
    ComprehensiveResponsesRequest,
    ProviderContractError,
    ResponsesRequest,
    profile_payloads,
)
from .responses import (
    ResponsesAdapter,
    ResponsesProviderError,
    build_responses_adapter,
    citation_payload,
    context_from_results,
    decide_generation,
    load_safety_identifier_salt,
    stable_safety_identifier,
    validate_grounded_result,
)
from .source_fetcher import FetchError, GitSnapshotFetcher, SnapshotFetcher
from .source_pipeline import SourcePipeline
from .source_registry import get_profile
from .store import ConflictError, InvalidBoundaryError, InvalidStateError, MemoryStore, NotFoundError, Store, StoreError
from .artifacts import ArtifactStore
from .comprehensive import plan_query
from .community import FlarumClient, conversationalize_answer, format_draft, profiles_for_tags
from .support_intent import capability_review_spec, capability_question, prepare_capability_result
from .conversation import (
    build_conversation_question,
    build_chat_question,
    build_knowledge_base_question,
    selected_resolution_is_unverified_recommendation,
    is_confirmed_resolution_report,
    windows11_diplo43_tpm_result,
    build_progression_retry_question,
    community_actionability_issues,
    community_result_advances,
    resolution_progress_result,
    standalone_libvirt_tcp_result,
    migration_option_explanation,
    snapshot_memory_support_result,
    cloud_center_connection_result,
    storage_preserving_reinstall_result,
    sync_account_hardening_result,
    ccvm_storage_security_result,
    infer_reinstall_goal,
    reinstall_reset_result,
    hci_center_redeployment_result,
    standalone_kvm_import_result,
    source_post_id,
)
from .versioned_assist import (
    CURATED_PLATFORM_PROFILE,
    SOURCE_ROLES,
    VERSIONED_SOURCE_PROFILES,
    coverage_payload,
    expand_retrieval_question,
    evidence_ledger,
    format_knowledge_base,
    format_public_answer,
    select_context_results,
    versioned_plan,
)
from .platform_references import curated_platform_results
from .official_web import guest_os_family, official_web_search_required
from .chat_assist import (
    CASE_REFERENCE,
    CommunityFlowClient,
    SynologyBotClient,
    case_card,
    case_evidence_text,
    case_reference,
    case_text,
    help_text,
    parse_chat_event,
    parse_command,
)


CORRELATION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{7,127}$")
IDEMPOTENCY_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{15,127}$")
logger = logging.getLogger("techflow.ai_gateway")
CHAT_ATTACHMENT_ONLY_QUESTION = "첨부파일을 분석해 주세요."


def _json_log(event: str, **fields: object) -> None:
    safe = {"event": event, **fields}
    print(json.dumps(safe, ensure_ascii=True, separators=(",", ":")), flush=True)


MANUAL_REVIEW_ERROR_CODES = {"CONFLICT", "INVALID_STATE", "SOURCE_HEAD_MOVED"}


def _resolution_administrator_ids(settings: Settings) -> set[str]:
    """Return operator-authorized Flarum identities without trusting the inbound event."""
    identities = set(settings.flarum_resolution_admin_user_ids)
    selector_file = settings.flarum_solution_selector_user_id_file
    if selector_file:
        try:
            selector = Path(selector_file).read_text(encoding="utf-8").strip()
        except OSError:
            selector = ""
        if FLARUM_USER_ID_PATTERN.fullmatch(selector):
            identities.add(selector)
    return identities


def _error(correlation_id: str, status_code: int, code: str) -> JSONResponse:
    if code in MANUAL_REVIEW_ERROR_CODES:
        failure_class = "MANUAL_REVIEW"
    elif status_code >= 500:
        failure_class = "RETRYABLE"
    else:
        failure_class = "TERMINAL"
    return JSONResponse(
        status_code=status_code,
        content={
            "error": {"code": code, "failureClass": failure_class},
            "meta": {"correlationId": correlation_id, "apiVersion": "v1"},
        },
    )


def _envelope(data: Any, correlation_id: str) -> Envelope:
    return Envelope(data=data, meta=ApiMeta(correlationId=correlation_id))


def _model_data(model: Any) -> dict[str, Any]:
    return model.model_dump(by_alias=True, mode="json", exclude_none=False)


def _available_conversation_artifact_ids(
    turns: list[dict[str, Any]], artifact_store: ArtifactStore, *, limit: int = 20,
) -> tuple[list[UUID], int]:
    """Reuse retained artifacts for KB synthesis and skip evidence already removed by policy."""
    available: list[UUID] = []
    unavailable = 0
    for turn in reversed(turns):
        for artifact_id in reversed(turn.get("artifactIds") or []):
            value = UUID(str(artifact_id))
            if value in available:
                continue
            try:
                artifact_store.get(value)
            except NotFoundError:
                unavailable += 1
                continue
            available.append(value)
            if len(available) == limit:
                return available, unavailable
    return available, unavailable


def _idempotency_key(idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None) -> str:
    if not idempotency_key or not IDEMPOTENCY_PATTERN.fullmatch(idempotency_key):
        raise InvalidBoundaryError("valid Idempotency-Key is required")
    return idempotency_key


def _correlation_id(request: Request) -> str:
    return request.state.correlation_id


def _build_store(settings: Settings) -> Store:
    if settings.store_backend == "postgres":
        return PostgresStore(settings)
    return MemoryStore()


def create_app(
    settings: Settings | None = None,
    store: Store | None = None,
    source_fetcher: SnapshotFetcher | None = None,
    embeddings_adapter: EmbeddingsAdapter | None = None,
    responses_adapter: ResponsesAdapter | None = None,
    chat_bot_client: SynologyBotClient | None = None,
    community_flow_client: CommunityFlowClient | None = None,
    flarum_client_instance: FlarumClient | None = None,
) -> FastAPI:
    runtime_settings = settings or Settings.from_env()
    runtime_settings.validate()
    logger.setLevel(getattr(logging, runtime_settings.log_level, logging.INFO))
    runtime_store = store or _build_store(runtime_settings)
    runtime_embeddings = embeddings_adapter or build_embedding_adapter(runtime_settings)
    runtime_responses = responses_adapter or build_responses_adapter(runtime_settings)
    safety_identifier_salt = load_safety_identifier_salt(runtime_settings)
    source_pipeline = SourcePipeline(source_fetcher or GitSnapshotFetcher())
    artifact_store = ArtifactStore(
        runtime_settings.artifact_root,
        retention_hours=runtime_settings.artifact_retention_hours,
        max_bytes=runtime_settings.artifact_max_bytes,
        max_archive_bytes=runtime_settings.artifact_max_archive_bytes,
        max_extracted_bytes=runtime_settings.artifact_max_extracted_bytes,
        max_archive_entries=runtime_settings.artifact_max_archive_entries,
        max_compression_ratio=runtime_settings.artifact_max_compression_ratio,
        max_log_evidence_chars=runtime_settings.artifact_max_log_evidence_chars,
    )
    flarum_client = flarum_client_instance or FlarumClient(
        runtime_settings.flarum_base_url,
        runtime_settings.flarum_public_url,
        runtime_settings.flarum_api_key_file,
        runtime_settings.community_publish_enabled,
        runtime_settings.flarum_assistant_user_id_file,
        runtime_settings.community_review_post_enabled,
        runtime_settings.flarum_solution_selector_user_id_file,
    )
    runtime_chat_bot = chat_bot_client or SynologyBotClient(
        runtime_settings.chat_base_url, runtime_settings.chat_bot_token_file, runtime_settings.chat_bot_enabled,
    )
    runtime_community_flows = community_flow_client or CommunityFlowClient(
        runtime_settings.community_approve_webhook_file,
        runtime_settings.community_reject_webhook_file,
        runtime_settings.chat_bot_enabled,
    )
    chat_startup_tasks: set[asyncio.Task] = set()
    chat_user_locks: dict[str, asyncio.Lock] = {}

    def _chat_artifact_warning(error: InvalidBoundaryError) -> str:
        detail = str(error).casefold()
        if "size" in detail or "boundary" in detail:
            return "첨부파일의 크기 또는 안전 경계가 허용 범위를 벗어나 분석하지 못했습니다."
        if "bytes do not match" in detail:
            return "첨부파일의 확장자·형식과 실제 내용이 일치하지 않아 분석하지 못했습니다. 원본 파일을 다시 보내 주세요."
        if "media type" in detail or "unsupported" in detail:
            return "현재 지원하지 않는 첨부파일 형식입니다. PNG·JPEG·WebP 이미지 또는 텍스트·ZIP·GZIP·TAR.GZ 로그를 보내 주세요."
        if "archive" in detail or "zip" in detail or "gzip" in detail:
            return "압축파일이 손상됐거나 암호화·중첩 압축·경로 또는 압축률 안전 기준을 통과하지 못했습니다."
        if "image" in detail or "dimensions" in detail:
            return "이미지 형식이나 해상도를 확인할 수 없어 분석하지 못했습니다. PNG·JPEG·WebP 원본을 다시 보내 주세요."
        if "incomplete" in detail:
            return "Chat에서 첨부파일을 끝까지 내려받지 못했습니다. 잠시 후 파일을 다시 보내 주세요."
        return "첨부파일의 형식과 내용을 안전하게 확인할 수 없어 분석에서 제외했습니다."

    def _ingest_chat_post_artifact(post_id: str) -> tuple[list[str], list[str], bool]:
        temporary = artifact_store.root / f".chat-{uuid4().hex}.part"
        try:
            downloaded = runtime_chat_bot.download_post_file(
                post_id, temporary,
                max_bytes=runtime_settings.artifact_max_bytes,
                max_archive_bytes=runtime_settings.artifact_max_archive_bytes,
            )
            if downloaded is None:
                return [], [], False
            record = artifact_store.put_path(downloaded.filename, downloaded.media_type, temporary)
            return [str(record.artifact_id)], [], True
        except InvalidBoundaryError as exc:
            return [], [_chat_artifact_warning(exc)], True
        finally:
            temporary.unlink(missing_ok=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        for job in runtime_store.recover_chat_jobs():
            task = asyncio.create_task(_run_chat_job(UUID(str(job["jobId"]))))
            chat_startup_tasks.add(task)
            task.add_done_callback(chat_startup_tasks.discard)
        try:
            yield
        finally:
            for task in tuple(chat_startup_tasks):
                task.cancel()
            if chat_startup_tasks:
                await asyncio.gather(*chat_startup_tasks, return_exceptions=True)
            runtime_store.close()

    application = FastAPI(
        title="TechFlow AI Gateway",
        version=__version__,
        description="TechFlow AI Gateway with grounded Responses generation and deterministic retrieval.",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    application.state.store = runtime_store
    application.state.settings = runtime_settings
    application.state.artifacts = artifact_store

    @application.middleware("http")
    async def boundary_middleware(request: Request, call_next):
        started = time.perf_counter()
        correlation_id = request.headers.get("X-Correlation-Id", "")
        if request.url.path == "/v1/chat/synology/events" and not correlation_id:
            correlation_id = f"chat-{uuid4().hex}"
        if request.url.path.startswith("/v1") and not CORRELATION_PATTERN.fullmatch(correlation_id):
            return _error("missing", 400, "INVALID_CORRELATION_ID")
        request.state.correlation_id = correlation_id or "healthcheck"
        try:
            response = await call_next(request)
        except Exception as exc:
            _json_log(
                "request_failed",
                correlationId=request.state.correlation_id,
                method=request.method,
                path=request.url.path,
                status=500,
                errorType=type(exc).__name__,
            )
            return _error(request.state.correlation_id, 500, "INTERNAL_ERROR")
        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        response.headers["X-Correlation-Id"] = request.state.correlation_id
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        _json_log(
            "request_completed",
            correlationId=request.state.correlation_id,
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            durationMs=duration_ms,
        )
        return response

    @application.exception_handler(StoreError)
    async def store_error_handler(request: Request, exc: StoreError):
        status_code = getattr(exc, "http_status", 500)
        code = getattr(exc, "code", "STORE_ERROR")
        return _error(getattr(request.state, "correlation_id", "missing"), status_code, code)

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(request: Request, exc: RequestValidationError):
        safe_fields = [".".join(str(item) for item in error["loc"] if item not in {"body"}) for error in exc.errors()]
        response = _error(getattr(request.state, "correlation_id", "missing"), 422, "VALIDATION_ERROR")
        payload = json.loads(response.body)
        payload["error"]["fields"] = safe_fields[:20]
        safe_headers = {
            key: value
            for key, value in response.headers.items()
            if key.lower() not in {"content-length", "content-type"}
        }
        return JSONResponse(status_code=422, content=payload, headers=safe_headers)

    @application.get("/healthz", response_model=Envelope, operation_id="getHealth")
    def health() -> Envelope | JSONResponse:
        health_data = runtime_store.health()
        health_data["version"] = __version__
        health_data["officialWebSearch"] = "enabled" if runtime_settings.official_web_search_enabled else "disabled"
        health_data["providerProfiles"] = profile_payloads()
        if health_data.get("database") != "ready" or health_data.get("vector") not in {"ready", "not-applicable"}:
            return JSONResponse(status_code=503, content=_envelope(health_data, "healthcheck").model_dump(by_alias=True, mode="json"))
        return _envelope(health_data, "healthcheck")

    @application.post("/v1/sources", response_model=Envelope, status_code=status.HTTP_201_CREATED, operation_id="createSource")
    def create_source(
        request: SourceCreateRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(runtime_store.create_source(_model_data(request), idempotency_key), correlation_id)

    @application.get("/v1/source-profiles", response_model=Envelope, operation_id="listSourceProfiles")
    def list_source_profiles(correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(runtime_store.list_source_profiles(), correlation_id)

    @application.get("/v1/source-mirrors", response_model=Envelope, operation_id="listSourceMirrors")
    def list_source_mirrors(correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(runtime_store.list_source_mirrors(), correlation_id)

    @application.post(
        "/v1/source-profiles/{sourceProfileId}/discoveries",
        response_model=Envelope,
        status_code=status.HTTP_201_CREATED,
        operation_id="discoverSourceCandidate",
    )
    def discover_source_candidate(
        sourceProfileId: str,
        request: SourceDiscoveryRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        profile = get_profile(sourceProfileId)
        started = time.perf_counter()
        try:
            commit = source_pipeline.discover(profile)
        except FetchError as exc:
            runtime_store.record_mirror_sync(
                profile.repository, None, False, exc.code, round((time.perf_counter() - started) * 1000)
            )
            raise
        runtime_store.record_mirror_sync(
            profile.repository, commit, True, None, round((time.perf_counter() - started) * 1000)
        )
        data = runtime_store.register_candidate(profile.profile_id, commit, request.detected_by, idempotency_key)
        return _envelope(data, correlation_id)

    @application.get("/v1/source-versions/{sourceVersionId}", response_model=Envelope, operation_id="getSourceVersion")
    def get_source_version(
        sourceVersionId: UUID, correlation_id: Annotated[str, Depends(_correlation_id)]
    ) -> Envelope:
        return _envelope(runtime_store.get_source_version(sourceVersionId), correlation_id)

    @application.post(
        "/v1/source-versions/{sourceVersionId}/scan",
        response_model=Envelope,
        operation_id="scanSourceVersion",
    )
    def scan_source_version(
        sourceVersionId: UUID,
        request: SourceScanRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        version = runtime_store.get_source_version(sourceVersionId)
        profile = get_profile(version["sourceProfileId"])
        report = source_pipeline.scan(profile, version["commit"])
        return _envelope(
            runtime_store.record_scan(sourceVersionId, report, request.scanned_by, idempotency_key), correlation_id
        )

    @application.get(
        "/v1/source-versions/{sourceVersionId}/files", response_model=Envelope, operation_id="listSourceVersionFiles"
    )
    def list_source_version_files(
        sourceVersionId: UUID, correlation_id: Annotated[str, Depends(_correlation_id)]
    ) -> Envelope:
        return _envelope(runtime_store.list_source_files(sourceVersionId), correlation_id)

    @application.post(
        "/v1/source-versions/{sourceVersionId}/approve", response_model=Envelope, operation_id="approveSourceVersion"
    )
    def approve_source_version(
        sourceVersionId: UUID,
        request: SourceApprovalRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(
            runtime_store.approve_version(sourceVersionId, _model_data(request), idempotency_key), correlation_id
        )

    @application.get("/v1/sources/{sourceId}", response_model=Envelope, operation_id="getSource")
    def get_source(sourceId: UUID, correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(runtime_store.get_source(sourceId), correlation_id)

    @application.post("/v1/compatibility-sets", response_model=Envelope, status_code=status.HTTP_201_CREATED, operation_id="createCompatibilitySet")
    def create_compatibility_set(
        request: CompatibilitySetCreateRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(runtime_store.create_compatibility_set(_model_data(request), idempotency_key), correlation_id)

    @application.post("/v1/sources/{sourceId}/approve", response_model=Envelope, operation_id="approveSource")
    def approve_source(
        sourceId: UUID,
        request: SourceApprovalRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(runtime_store.approve_source(sourceId, _model_data(request), idempotency_key), correlation_id)

    @application.post("/v1/sources/{sourceId}/ingestions", response_model=Envelope, status_code=status.HTTP_202_ACCEPTED, operation_id="createIngestion")
    def create_ingestion(
        sourceId: UUID,
        request: IngestionCreateRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(
            runtime_store.create_ingestion(sourceId, _model_data(request), idempotency_key, correlation_id),
            correlation_id,
        )

    @application.delete("/v1/sources/{sourceId}", response_model=Envelope, status_code=status.HTTP_202_ACCEPTED, operation_id="withdrawSource")
    def withdraw_source(
        sourceId: UUID,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(runtime_store.withdraw_source(sourceId, idempotency_key, correlation_id), correlation_id)

    @application.get("/v1/jobs/{jobId}", response_model=Envelope, operation_id="getJob")
    def get_job(jobId: UUID, correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(runtime_store.get_job(jobId), correlation_id)

    @application.post("/v1/jobs/{jobId}/run", response_model=Envelope, operation_id="runIndexingJob")
    def run_job(
        jobId: UUID,
        request: JobRunRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(
            runtime_store.run_job(jobId, _model_data(request), idempotency_key, correlation_id,
                                  runtime_embeddings, runtime_settings.embedding_batch_size),
            correlation_id,
        )

    @application.post("/v1/jobs/{jobId}/complete", response_model=Envelope, operation_id="completeIngestionJob")
    def complete_ingestion_job(
        jobId: UUID,
        request: JobCompletionRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(runtime_store.complete_job(jobId, _model_data(request), idempotency_key), correlation_id)

    def _retrieve(request: QueryRequest, correlation_id: str) -> dict[str, Any]:
        result = runtime_embeddings.embed([request.question])
        return runtime_store.retrieve(_model_data(request), result, correlation_id)

    @application.post("/v1/rag/retrieve", response_model=Envelope, operation_id="retrieveRagContext")
    def retrieve_rag(request: QueryRequest, correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(_retrieve(request, correlation_id), correlation_id)

    def _query_grounded(request: GroundedQueryRequest, correlation_id: str) -> dict[str, Any]:
        scope = {
            "sourceProfileIds": request.source_profile_ids,
            "compatibilitySetId": request.compatibility_set_id,
        }
        retrieval = _retrieve(request, correlation_id)
        decision = decide_generation(
            retrieval["results"],
            compatibility_set_id=str(request.compatibility_set_id) if request.compatibility_set_id else None,
            source_profile_ids=request.source_profile_ids,
        )
        common = {
            "queryId": request.query_id,
            "scope": scope,
            "retrieval": {
                "resultCount": retrieval["resultCount"],
                "provider": retrieval["provider"],
                "providerCalled": retrieval["providerCalled"],
            },
            "retrievalProviderCalled": retrieval["providerCalled"],
        }
        if decision.state == "ABSTAINED":
            return {**common, "state": "ABSTAINED", "abstainReason": decision.abstain_reason,
                    "answer": None, "citations": [], "providerProfileId": None,
                    "generationProviderCalled": False}
        context = context_from_results(retrieval["results"], request.classification)
        provider_request = ResponsesRequest(
            query_id=str(request.query_id),
            question=request.question,
            profile_id=decision.profile_id or "",
            context=context,
            locale=request.locale,
            safety_identifier=stable_safety_identifier(request.actor_id, safety_identifier_salt),
        )
        try:
            generated = runtime_responses.generate(provider_request)
            runtime_store.record_response_call(request.query_id, generated, correlation_id)
            state, answer, abstain_reason, cited = validate_grounded_result(generated, context)
            return {**common, "state": state, "abstainReason": abstain_reason, "answer": answer,
                    "citations": [citation_payload(item) for item in cited],
                    "providerProfileId": generated.profile_id,
                    "generationProviderCalled": generated.provider == "openai"}
        except ResponsesProviderError as exc:
            runtime_store.record_response_failure(request.query_id, exc, correlation_id)
            return {**common, "state": "FAILED", "abstainReason": None, "answer": None,
                    "citations": [], "providerProfileId": exc.profile_id,
                    "generationProviderCalled": exc.provider_called,
                    "errorCode": exc.code, "failureClass": exc.failure_class}

    @application.post("/v1/rag/query", response_model=Envelope, operation_id="queryRag")
    def query_rag(request: GroundedQueryRequest, correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(_query_grounded(request, correlation_id), correlation_id)

    @application.post("/v1/artifacts", response_model=Envelope, status_code=status.HTTP_201_CREATED, operation_id="createArtifact")
    async def create_artifact(
        request: Request,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        filename: Annotated[str, Header(alias="X-Artifact-Filename")],
        classification: Annotated[str, Header(alias="X-Artifact-Classification")] = "D0",
    ) -> Envelope:
        if classification != "D0":
            raise InvalidBoundaryError("only D0 artifacts are permitted")
        media_type = request.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        length_header = request.headers.get("Content-Length")
        try:
            content_length = int(length_header) if length_header is not None else None
        except ValueError as exc:
            raise InvalidBoundaryError("Content-Length must be an integer") from exc
        record = await artifact_store.put_stream(
            filename, media_type, request.stream(), content_length=content_length,
        )
        return _envelope(record.payload(), correlation_id)

    @application.get("/v1/artifacts/{artifactId}", response_model=Envelope, operation_id="getArtifact")
    def get_artifact(artifactId: UUID, correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(artifact_store.get(artifactId).payload(), correlation_id)

    @application.delete("/v1/artifacts/{artifactId}", response_model=Envelope, operation_id="deleteArtifact")
    def delete_artifact(
        artifactId: UUID,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope({"artifactId": artifactId, "deleted": artifact_store.delete(artifactId)}, correlation_id)

    def _visible_community_turns(discussion_id: str, correlation_id: str) -> list[dict[str, Any]]:
        turns = runtime_store.list_community_turns(discussion_id)
        if not turns or not getattr(flarum_client, 'enabled', False):
            return turns
        try:
            visible = flarum_client.visible_post_ids(discussion_id)
        except (RuntimeError, InvalidBoundaryError) as exc:
            raise HTTPException(status_code=503, detail={'code': 'COMMUNITY_VISIBILITY_CHECK_FAILED'}) from exc
        filtered = [turn for turn in turns if str(turn.get('sourcePostId')) in visible]
        _json_log('community_history_visibility_checked', correlationId=correlation_id,
                  discussionId=discussion_id, excludedPostIds=[str(t.get('sourcePostId')) for t in turns
                                                               if str(t.get('sourcePostId')) not in visible])
        return filtered

    def _query_comprehensive_base(request: ComprehensiveQueryRequest, correlation_id: str) -> dict[str, Any]:
        compatibility = runtime_store.resolve_compatibility_set(request.compatibility_set_id, request.product_version)
        explicit_profiles = request.source_profile_ids or (compatibility or {}).get("sourceProfileIds")
        versioned_review = not explicit_profiles and not compatibility
        plan = plan_query(request.question, explicit_profiles)
        plan_payload = versioned_plan(request.question) if versioned_review else plan.payload()
        if versioned_review:
            profiles = list(VERSIONED_SOURCE_PROFILES)
        else:
            profiles = list(plan.profile_ids)
        if plan.state != "READY":
            if versioned_review:
                pass
            else:
                return {"queryId": request.query_id, "state": "NEEDS_INFORMATION", "plan": plan_payload,
                    "report": None, "citations": [], "generationProviderCalled": False}
        if compatibility and not set(profiles).issubset(set(compatibility["sourceProfileIds"])):
            return {"queryId": request.query_id, "state": "NEEDS_INFORMATION", "plan": plan_payload,
                    "questionsNeeded": ["선택한 영역을 모두 포함하는 승인된 Compatibility Set이 필요합니다."],
                    "report": None, "citations": [], "generationProviderCalled": False}
        if len(profiles) > 1 and not compatibility and not versioned_review:
            return {"queryId": request.query_id, "state": "NEEDS_INFORMATION", "plan": plan_payload,
                    "questionsNeeded": ["제품 버전 또는 승인된 compatibilitySetId를 지정하십시오."],
                    "report": None, "citations": [], "generationProviderCalled": False}
        scope = {
            "policy": "DIPLO_CURRENT_EUROPA_PREVIEW_V1" if versioned_review else "EXPLICIT_V1",
            "compatibilitySetId": compatibility["compatibilitySetId"] if compatibility else None,
            "sourceProfileIds": None if compatibility else profiles,
        }
        coverage: list[dict[str, object]] = []
        if versioned_review:
            retrieval_question = expand_retrieval_question(request.question)
            embedding_result = runtime_embeddings.embed([retrieval_question])
            results_by_profile: dict[str, list[dict[str, Any]]] = {}
            provider_called = embedding_result.provider == "openai"
            for profile_id in VERSIONED_SOURCE_PROFILES:
                if profile_id == CURATED_PLATFORM_PROFILE:
                    curated = curated_platform_results(request.question)
                    web_required = official_web_search_required(request.question, curated)
                    guest_os_question = guest_os_family(request.question) is not None
                    if web_required and not runtime_settings.official_web_search_enabled and guest_os_question:
                        _json_log(
                            "official_web_search_required_but_disabled",
                            correlationId=correlation_id,
                            guestOsFamily=guest_os_family(request.question),
                        )
                        return {
                            "queryId": request.query_id, "state": "FAILED", "plan": plan_payload,
                            "scope": scope, "coverage": coverage, "report": None, "citations": [],
                            "generationProviderCalled": False, "errorCode": "OFFICIAL_WEB_SEARCH_DISABLED",
                            "failureClass": "RETRYABLE",
                        }
                    if runtime_settings.official_web_search_enabled and web_required:
                        try:
                            # KB synthesis accepts a longer conversation than the
                            # official-search provider. Reuse the already bounded
                            # UTF-8 retrieval question instead of the raw transcript.
                            live_results = runtime_responses.search_official_references(retrieval_question)
                            if guest_os_question and not live_results:
                                official_profile = PROVIDER_PROFILES["OPENAI_RAG_DEFAULT_V1"]
                                raise ResponsesProviderError(
                                    "OFFICIAL_WEB_NO_VERIFIED_RESULTS", "RETRYABLE",
                                    profile_id=official_profile.profile_id,
                                    requested_model_id=official_profile.model,
                                    latency_ms=0, provider_called=True,
                                )
                            curated.extend(live_results)
                            _json_log(
                                "official_web_search_completed", correlationId=correlation_id,
                                resultCount=len(live_results),
                            )
                            provider_called = True
                        except ResponsesProviderError as exc:
                            _json_log(
                                "official_web_search_failed", correlationId=correlation_id,
                                errorCode=exc.code,
                            )
                            if guest_os_question:
                                return {
                                    "queryId": request.query_id, "state": "FAILED", "plan": plan_payload,
                                    "scope": scope, "coverage": coverage, "report": None, "citations": [],
                                    "generationProviderCalled": exc.provider_called, "errorCode": exc.code,
                                    "failureClass": exc.failure_class,
                                }
                        except ProviderContractError as exc:
                            _json_log(
                                "provider_contract_rejected",
                                correlationId=correlation_id,
                                errorCode="PROVIDER_CONTRACT_REJECTED",
                                boundary=str(exc),
                            )
                            return {
                                "queryId": request.query_id,
                                "state": "FAILED",
                                "plan": plan_payload,
                                "scope": scope,
                                "coverage": coverage,
                                "report": None,
                                "citations": [],
                                "generationProviderCalled": False,
                                "errorCode": "PROVIDER_CONTRACT_REJECTED",
                                "failureClass": "TERMINAL",
                            }
                    results_by_profile[profile_id] = curated
                    continue
                retrieval_request = QueryRequest(
                    queryId=request.query_id, question=retrieval_question, sourceProfileIds=[profile_id],
                    locale=request.locale, classification=request.classification,
                )
                item = runtime_store.retrieve(_model_data(retrieval_request), embedding_result, correlation_id)
                results_by_profile[profile_id] = item["results"]
            coverage = coverage_payload(request.question, results_by_profile)
            retrieval = {
                "results": select_context_results(request.question, results_by_profile),
                "providerCalled": provider_called,
            }
        else:
            retrieval_request = QueryRequest(
                queryId=request.query_id, question=request.question,
                compatibilitySetId=scope["compatibilitySetId"], sourceProfileIds=scope["sourceProfileIds"],
                locale=request.locale, classification=request.classification,
            )
            retrieval = _retrieve(retrieval_request, correlation_id)
        context = context_from_results(retrieval["results"], request.classification)
        if not context:
            return {"queryId": request.query_id, "state": "ABSTAINED", "plan": plan_payload,
                    "scope": scope, "coverage": coverage,
                    "report": None, "citations": [], "abstainReason": "no-grounding", "generationProviderCalled": False}
        artifacts = tuple(artifact_store.evidence(artifact_id) for artifact_id in request.artifact_ids)
        provider_request = ComprehensiveResponsesRequest(
            query_id=str(request.query_id), question=request.question, context=context, artifacts=artifacts,
            required_artifact_ids=(
                None if request.required_artifact_ids is None
                else tuple(str(item) for item in request.required_artifact_ids)
            ),
            locale=request.locale, safety_identifier=stable_safety_identifier(request.actor_id, safety_identifier_salt),
            source_roles=tuple(SOURCE_ROLES.items()) if versioned_review else (),
        )
        try:
            generated = runtime_responses.generate_comprehensive(provider_request)
            runtime_store.record_response_call(request.query_id, generated, correlation_id)
            cited = {item.chunk_id: item for item in context}
            citations = [citation_payload(cited[item]) for item in generated.citations_used if item in cited]
            return {"queryId": request.query_id, "state": generated.report["state"], "plan": plan_payload,
                    "scope": scope, "coverage": coverage, "report": generated.report, "citations": citations,
                    "generationProviderCalled": generated.provider == "openai", "providerProfileId": generated.profile_id}
        except ResponsesProviderError as exc:
            runtime_store.record_response_failure(request.query_id, exc, correlation_id)
            return {"queryId": request.query_id, "state": "FAILED", "plan": plan_payload, "report": None,
                    "scope": scope, "coverage": coverage,
                    "citations": [], "generationProviderCalled": exc.provider_called, "errorCode": exc.code,
                    "failureClass": exc.failure_class}
        except ProviderContractError as exc:
            _json_log(
                "provider_contract_rejected",
                correlationId=correlation_id,
                errorCode="PROVIDER_CONTRACT_REJECTED",
                boundary=str(exc),
            )
            return {
                "queryId": request.query_id,
                "state": "FAILED",
                "plan": plan_payload,
                "report": None,
                "scope": scope,
                "coverage": coverage,
                "citations": [],
                "generationProviderCalled": False,
                "errorCode": "PROVIDER_CONTRACT_REJECTED",
                "failureClass": "TERMINAL",
            }

    def _query_comprehensive(request: ComprehensiveQueryRequest, correlation_id: str) -> dict[str, Any]:
        capability = capability_review_spec(request.question)
        if capability and '[기능·지원 검토]' not in request.question:
            request = request.model_copy(update={'question': capability_question(capability)})
        return prepare_capability_result(_query_comprehensive_base(request, correlation_id), capability)

    @application.post("/v1/assist/query", response_model=Envelope, operation_id="queryAssist")
    def query_assist(request: ComprehensiveQueryRequest, correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(_query_comprehensive(request, correlation_id), correlation_id)

    # The deployed Gateway runs one worker. Serialize KB refreshes in that worker
    # without holding a database connection during generation or Flarum requests.
    knowledge_refresh_lock = RLock()

    def _refresh_late_knowledge(request: CommunityCaseCreateRequest, correlation_id: str) -> dict[str, Any] | None:
        if (not runtime_settings.community_auto_publish_enabled or not getattr(flarum_client, 'enabled', False)
                or not request.post_id or request.turn_role == 'ASSISTANT'):
            return None
        with knowledge_refresh_lock:
            try:
                case = runtime_store.get_community_case_by_discussion(request.discussion_id)
            except NotFoundError:
                return None
            kb_id = str(case.get('knowledgeBasePostId') or '')
            if (case.get('conversationState') != 'RESOLVED' or not case.get('resolvedPostId')
                    or not kb_id.isdigit() or int(request.post_id) <= int(kb_id)):
                return None
            try:
                source = flarum_client.visible_post_details(request.discussion_id, request.post_id)
                if not source['authorUserId'] or source['authorUserId'] == flarum_client._assistant_user_id():
                    runtime_store.cancel_community_knowledge_refresh(case['caseId'], request.post_id, correlation_id)
                    return None
                if not is_confirmed_resolution_report(source['content']):
                    runtime_store.cancel_community_knowledge_refresh(case['caseId'], request.post_id, correlation_id)
                    return None
                if not flarum_client.knowledge_base_is_selected(request.discussion_id, kb_id):
                    runtime_store.cancel_community_knowledge_refresh(case['caseId'], request.post_id, correlation_id)
                    return None
                # Validate the target's ownership and discussion before any write.
                target = flarum_client.visible_post_details(request.discussion_id, kb_id)
                if target['authorUserId'] != flarum_client._assistant_user_id():
                    raise InvalidBoundaryError('KB target is not assistant-owned')
                digest = hashlib.sha256((request.post_id + '\n' + source['content']).encode()).hexdigest()
                revision = {'postId': request.post_id, 'fingerprint': digest,
                            'authorUserId': source['authorUserId'], 'postNumber': source['postNumber']}
                committed = case.get('knowledgeBaseRevision') or {}
                pending = case.get('knowledgeBaseRefresh') or {}
                if committed == revision and not pending:
                    return case
                if any(str(item.get('postId') or '').isdigit() and int(item['postId']) > int(request.post_id)
                       for item in (committed, pending)):
                    return case
                if pending != revision:
                    actual_event = {**_model_data(request), 'question': source['content'],
                                    'postAuthorId': source['authorUserId'], 'postNumber': source['postNumber'],
                                    'turnRole': 'REQUESTER' if source['authorUserId'] == case.get('requesterUserId') else 'STAFF',
                                    'preserveResolution': True, 'knowledgeBaseRefresh': revision}
                    for artifact_id in request.artifact_ids:
                        artifact_store.get(artifact_id)
                    case = runtime_store.record_community_turn(actual_event, 'kb-refresh-turn-' + digest, correlation_id)
                if committed != revision:
                    turns = [turn for turn in _visible_community_turns(request.discussion_id, correlation_id)
                             if str(turn.get('sourcePostId')) != kb_id]
                    question = build_knowledge_base_question(request.title, turns, str(case['resolvedPostId']),
                                                            update_post_id=request.post_id, limit=15000)
                    artifact_ids, expired = _available_conversation_artifact_ids(turns, artifact_store)
                    if expired:
                        question += '\n[자료 범위] 이전 첨부 일부는 보존 기간 만료로 이번에 원문을 재확인하지 못했습니다. 최신 사람의 보고와 남은 근거를 구분하십시오.'
                    generated = _query_comprehensive(ComprehensiveSynthesisRequest(
                        queryId=uuid4(), question=question, actorId=f"community-kb:{request.author_id}",
                        productVersion=request.product_version or 'diplo', artifactIds=artifact_ids,
                        locale='ko-KR', classification='D0'), correlation_id)
                    generated['attachmentFailureRecorded'] = any('[첨부 처리 안내]' in str(t.get('content')) for t in turns)
                    answer = format_knowledge_base(generated, reported_version=request.product_version)
                    if generated.get('state') != 'ANSWERED' or not answer:
                        raise RuntimeError('late KB synthesis is not ready')
                    current_source = flarum_client.visible_post_details(request.discussion_id, request.post_id)
                    current_case = runtime_store.get_community_case_by_discussion(request.discussion_id)
                    if (current_source != source or not flarum_client.knowledge_base_is_selected(request.discussion_id, kb_id)
                            or current_case.get('conversationState') != 'RESOLVED'
                            or str(current_case.get('knowledgeBasePostId')) != kb_id
                            or current_case.get('knowledgeBaseRefresh') != revision):
                        raise RuntimeError('KB source or selection changed during generation')
                    publication = flarum_client.update_assistant_reply(request.discussion_id, kb_id, answer,
                        f"<!-- techflow-kb:{case['caseId']}:resolved:{case['resolvedPostId']} -->")
                    case = runtime_store.mark_community_knowledge_published(case['caseId'], answer, publication,
                        'kb-refresh-publish-' + digest, revision_source=revision)
                selection = flarum_client.select_solution(request.discussion_id, kb_id)
                case = runtime_store.mark_community_knowledge_solution_selected(case['caseId'], selection,
                    'kb-refresh-select-' + digest)
                _json_log('community_late_knowledge_refreshed', correlationId=correlation_id,
                          caseId=str(case['caseId']), sourcePostId=request.post_id, postId=kb_id)
                return case
            except (RuntimeError, InvalidBoundaryError) as exc:
                raise HTTPException(status_code=503, detail={'code': 'COMMUNITY_KNOWLEDGE_REFRESH_RETRY'}) from exc

    @application.post(
        "/v1/community/cases", response_model=Envelope, status_code=status.HTTP_201_CREATED,
        operation_id="createCommunityCase",
    )
    def create_community_case(
        request: CommunityCaseCreateRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        event = _model_data(request)
        analysis_event = dict(event)
        if request.artifact_warnings:
            analysis_event["question"] = request.question + "\n\n[첨부 처리 안내]\n" + "\n".join(
                f"- {warning}" for warning in request.artifact_warnings
            )
        post_id = source_post_id(event)
        if not request.resolution_only and request.post_id and getattr(flarum_client, 'enabled', False):
            try:
                visible = flarum_client.post_is_visible(request.discussion_id, request.post_id)
            except (RuntimeError, InvalidBoundaryError) as exc:
                raise HTTPException(status_code=503, detail={'code': 'COMMUNITY_VISIBILITY_CHECK_FAILED'}) from exc
            if not visible:
                try:
                    unavailable_case = runtime_store.get_community_case_by_discussion(request.discussion_id)
                    runtime_store.cancel_community_knowledge_refresh(unavailable_case['caseId'], request.post_id, correlation_id)
                except NotFoundError:
                    pass
                _json_log('community_source_post_unavailable', correlationId=correlation_id,
                          discussionId=request.discussion_id, sourcePostId=request.post_id)
                return _envelope({'discussionId': request.discussion_id, 'sourcePostId': request.post_id,
                                  'cancelled': True, 'reason': 'UPSTREAM_NOT_VISIBLE'}, correlation_id)
        if request.resolution_only:
            event["bestAnswerSelectedByAdministrator"] = bool(
                request.best_answer_user_id
                and request.best_answer_user_id in _resolution_administrator_ids(runtime_settings)
            )
            resolution_key = idempotency_key
            if (not event['bestAnswerSelectedByAdministrator'] and request.best_answer_post_id
                    and request.best_answer_user_id and request.best_answer_user_id != request.author_id
                    and getattr(flarum_client, 'enabled', False)):
                try:
                    verified_admin = flarum_client.resolution_selected_by_administrator(
                        request.discussion_id, request.best_answer_post_id, request.best_answer_user_id,
                    )
                except (RuntimeError, InvalidBoundaryError) as exc:
                    raise HTTPException(status_code=503, detail={'code': 'COMMUNITY_RESOLUTION_AUTHORITY_CHECK_FAILED'}) from exc
                if verified_admin:
                    event['bestAnswerSelectedByAdministrator'] = True
                    # Preserve the old REVIEW_REQUIRED audit record but do not let its
                    # cached idempotency result prevent a newly verified resolution.
                    resolution_key = 'flarum-admin-verified-' + hashlib.sha256(idempotency_key.encode()).hexdigest()
            result = runtime_store.sync_community_resolution(event, resolution_key, correlation_id)
            if (
                runtime_settings.community_auto_publish_enabled
                and result.get("conversationState") == "RESOLVED"
                and result.get("resolvedPostId")
            ):
                knowledge_completed_now = False
                current = runtime_store.get_community_case(result['caseId'])
                if (current.get('conversationState') != 'RESOLVED'
                        or current.get('resolvedPostId') != result.get('resolvedPostId')):
                    return _envelope(current, correlation_id)
                result = {**result, **current}
                if result.get("knowledgeBaseSourcePostId") != result.get("resolvedPostId"):
                    resolved_source_post_id = str(result['resolvedPostId'])
                    context_version = int(result['contextVersion'])
                    if result.get('knowledgeBaseDeferred') == {
                        'sourcePostId': resolved_source_post_id, 'contextVersion': context_version,
                    }:
                        return _envelope(result, correlation_id)
                    turns = _visible_community_turns(request.discussion_id, correlation_id)
                    turns = [turn for turn in turns
                             if str(turn.get('sourcePostId')) != str(result.get('knowledgeBasePostId'))]
                    if getattr(flarum_client, 'enabled', False):
                        try:
                            selected_content = flarum_client.visible_post_content(
                                request.discussion_id, str(result['resolvedPostId']),
                            )
                        except (RuntimeError, InvalidBoundaryError) as exc:
                            raise HTTPException(status_code=503, detail={'code': 'COMMUNITY_SELECTED_ANSWER_UNAVAILABLE'}) from exc
                        turns = [{**turn, 'content': selected_content}
                                 if str(turn.get('sourcePostId')) == str(result['resolvedPostId']) else turn
                                 for turn in turns]
                    knowledge_question = build_knowledge_base_question(
                        request.title, turns, str(result["resolvedPostId"]),
                    )
                    artifact_ids, unavailable_artifacts = _available_conversation_artifact_ids(
                        turns, artifact_store,
                    )
                    if unavailable_artifacts:
                        _json_log(
                            "community_knowledge_expired_artifacts_skipped",
                            correlationId=correlation_id,
                            caseId=str(result["caseId"]),
                            unavailableArtifactCount=unavailable_artifacts,
                        )
                    requester_turns = [turn for turn in turns if turn.get('role') == 'REQUESTER']
                    knowledge_result = reinstall_reset_result(requester_turns[-1]['content'], requester_turns[:-1]) if requester_turns else None
                    if knowledge_result is None:
                        knowledge_result = _query_comprehensive(
                            ComprehensiveSynthesisRequest(
                                queryId=uuid4(), question=knowledge_question,
                                actorId=f"community-kb:{request.author_id}",
                                productVersion=request.product_version or "diplo",
                                artifactIds=artifact_ids, locale="ko-KR", classification="D0",
                            ),
                            correlation_id,
                        )
                    knowledge_result["attachmentFailureRecorded"] = any(
                        "[첨부 처리 안내]" in str(turn.get("content") or "") for turn in turns
                    )
                    knowledge_result['recommendationOnly'] = selected_resolution_is_unverified_recommendation(
                        turns, str(result['resolvedPostId']),
                    )
                    if knowledge_result.get('state') in {'ABSTAINED', 'NEEDS_INFORMATION'}:
                        # Preserve the selected source; no placeholder KB or automatic re-generation.
                        try:
                            if (getattr(flarum_client, 'enabled', False)
                                    and not flarum_client.knowledge_base_is_selected(request.discussion_id, resolved_source_post_id)):
                                raise ConflictError('selected solution changed during generation')
                            result = runtime_store.defer_community_knowledge_base(
                                result["caseId"], resolved_source_post_id, context_version,
                            )
                        except (RuntimeError, InvalidBoundaryError, ConflictError) as exc:
                            raise HTTPException(status_code=503, detail={'code': 'KNOWLEDGE_BASE_DEFER_RETRY'}) from exc
                        _json_log('community_knowledge_base_deferred', correlationId=correlation_id,
                                  caseId=str(result['caseId']), sourcePostId=resolved_source_post_id)
                        return _envelope(result, correlation_id)
                    knowledge_answer = format_knowledge_base(knowledge_result, reported_version=request.product_version)
                    if knowledge_result.get("state") == "FAILED" or not knowledge_answer:
                        raise HTTPException(
                            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"code": "KNOWLEDGE_BASE_GENERATION_FAILED", "message": "resolved conversation synthesis will retry"},
                        )
                    marker = f"<!-- techflow-kb:{result['caseId']}:resolved:{result['resolvedPostId']} -->"
                    try:
                        publication_key = f"knowledge-base-{result['caseId']}-{result['resolvedPostId']}"
                        if result.get('knowledgeBasePostId'):
                            kb_id = str(result['knowledgeBasePostId'])
                            target = flarum_client.visible_post_details(result['discussionId'], kb_id)
                            if target['authorUserId'] != flarum_client._assistant_user_id():
                                raise InvalidBoundaryError('KB target is not assistant-owned')
                            if not flarum_client.knowledge_base_is_selected(result['discussionId'], str(result['resolvedPostId'])):
                                raise RuntimeError('selected resolution changed during generation')
                            publication = flarum_client.update_assistant_reply(
                                result['discussionId'], kb_id, knowledge_answer, marker)
                            publication_key += '-' + hashlib.sha256(knowledge_answer.encode()).hexdigest()
                        else:
                            publication = flarum_client.publish_assistant_reply(
                                result["discussionId"], knowledge_answer, marker,
                            )
                        result = runtime_store.mark_community_knowledge_published(
                            result["caseId"], knowledge_answer, publication,
                            publication_key,
                        )
                        _json_log(
                            "community_knowledge_base_published", correlationId=correlation_id,
                            caseId=str(result["caseId"]), postId=result["knowledgeBasePostId"],
                        )
                    except Exception as exc:
                        _json_log(
                            "community_knowledge_base_publish_failed", correlationId=correlation_id,
                            caseId=str(result["caseId"]), errorType=type(exc).__name__,
                        )
                        raise HTTPException(
                            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"code": "KNOWLEDGE_BASE_PUBLICATION_FAILED", "message": "Knowledge Base publication will retry"},
                        ) from exc
                if result.get("knowledgeBasePostId") and not result.get("knowledgeBaseSolutionSelectedAt"):
                    try:
                        selection = flarum_client.select_solution(
                            result["discussionId"], result["knowledgeBasePostId"],
                        )
                        result = runtime_store.mark_community_knowledge_solution_selected(
                            result["caseId"], selection,
                            f"knowledge-solution-{result['caseId']}-{result['knowledgeBasePostId']}",
                        )
                        _json_log(
                            "community_knowledge_base_solution_selected", correlationId=correlation_id,
                            caseId=str(result["caseId"]), postId=result["knowledgeBasePostId"],
                        )
                        knowledge_completed_now = True
                    except Exception as exc:
                        _json_log(
                            "community_knowledge_base_solution_selection_failed", correlationId=correlation_id,
                            caseId=str(result["caseId"]), errorType=type(exc).__name__,
                        )
                        raise HTTPException(
                            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={
                                "code": "KNOWLEDGE_BASE_SOLUTION_SELECTION_FAILED",
                                "message": "Knowledge Base final solution selection will retry",
                            },
                        ) from exc
                if runtime_settings.chat_bot_enabled and knowledge_completed_now:
                    reviewer_ids = [item["userId"] for item in runtime_store.list_chat_reviewers()]
                    if reviewer_ids:
                        try:
                            runtime_chat_bot.send(reviewer_ids, case_card(result, notification_type="knowledge"))
                            _json_log(
                                "community_knowledge_chat_notification_sent",
                                correlationId=correlation_id,
                                caseId=str(result["caseId"]),
                                reviewerCount=len(reviewer_ids),
                            )
                        except Exception as exc:
                            _json_log(
                                "community_knowledge_chat_notification_failed", correlationId=correlation_id,
                                caseId=str(result["caseId"]), errorType=type(exc).__name__,
                            )
            return _envelope(result, correlation_id)
        refreshed = _refresh_late_knowledge(request, correlation_id)
        if refreshed is not None:
            return _envelope(refreshed, correlation_id)
        retry_failed = False
        if runtime_store.community_turn_exists(request.discussion_id, post_id):
            current = runtime_store.get_community_case_by_discussion(request.discussion_id)
            retry_failed = bool(
                request.response_requested
                and current.get("state") == "DRAFT_PENDING"
                and current.get("answerState") == "FAILED"
                and not current.get("draftAnswer")
                and current.get("lastSeenPostId") == post_id
            )
            if not retry_failed:
                if (
                    runtime_settings.community_auto_publish_enabled
                    and current.get("state") in {"DRAFT_PENDING", "PUBLISHED"}
                    and (current.get("draftAnswer") or current.get("answerState") == "ABSTAINED")
                    and current.get("reviewer") != "techflow:auto"
                ):
                    try:
                        marker = f"<!-- techflow-answer:{current['caseId']}:v{current['draftVersion']} -->"
                        answer = conversationalize_answer(
                            current.get("draftAnswer") or format_draft({"state": "ABSTAINED"}) or ""
                        )
                        publication = flarum_client.publish_assistant_reply(current["discussionId"], answer, marker)
                        current = runtime_store.mark_community_auto_published(
                            current["caseId"], answer, publication,
                            f"auto-publish-{current['caseId']}-v{current['draftVersion']}",
                        )
                        if runtime_settings.chat_bot_enabled:
                            reviewer_ids = [item["userId"] for item in runtime_store.list_chat_reviewers()]
                            if reviewer_ids:
                                try:
                                    runtime_chat_bot.send(
                                        reviewer_ids, case_card(current, notification_type="published")
                                    )
                                    _json_log(
                                        "community_auto_publish_retry_chat_notification_sent",
                                        correlationId=correlation_id,
                                        caseId=str(current["caseId"]),
                                        reviewerCount=len(reviewer_ids),
                                    )
                                except Exception as exc:
                                    _json_log(
                                        "community_auto_publish_retry_chat_notification_failed",
                                        correlationId=correlation_id,
                                        caseId=str(current["caseId"]),
                                        errorType=type(exc).__name__,
                                    )
                    except Exception as exc:
                        _json_log(
                            "community_auto_publish_retry_failed", correlationId=correlation_id,
                            caseId=str(current["caseId"]), errorType=type(exc).__name__,
                        )
                        raise HTTPException(
                            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail={"code": "COMMUNITY_PUBLICATION_FAILED", "message": "Community publication will retry"},
                        ) from exc
                current.update(created=False, turnCreated=False)
                return _envelope(current, correlation_id)
        if not request.response_requested:
            result = runtime_store.record_community_turn(event, idempotency_key, correlation_id)
            return _envelope(result, correlation_id)
        turns = _visible_community_turns(request.discussion_id, correlation_id)
        if retry_failed:
            turns = [item for item in turns if item.get("sourcePostId") != post_id]
        # Current uploads must exist; expired historical evidence must not abort a new turn.
        for artifact_id in request.artifact_ids:
            artifact_store.get(artifact_id)
        conversation_artifacts, expired_count = _available_conversation_artifact_ids(
            [*turns, analysis_event], artifact_store,
        )
        if expired_count:
            analysis_event = dict(analysis_event)
            analysis_event["artifactWarnings"] = [*list(analysis_event.get("artifactWarnings") or []),
                "이전 첨부 일부는 보관 기간이 지나 재열람할 수 없습니다. 이전 답변의 분석 요약과 이번 첨부를 사용하고, 이전 원문을 다시 확인했다고 표현하지 마십시오."]
            _json_log("community_historical_artifacts_expired", correlationId=correlation_id,
                      discussionId=request.discussion_id, unavailable=expired_count)
        conversation_question = build_conversation_question(request.title, turns, analysis_event)
        capability = capability_review_spec(request.question)
        result = None if capability else resolution_progress_result(request.question)
        if result is not None:
            _json_log(
                "community_resolution_progress_acknowledged", correlationId=correlation_id,
                discussionId=request.discussion_id, sourcePostId=post_id,
            )
        elif not capability:
            reinstall_goal = infer_reinstall_goal(request.question, turns)
            result = reinstall_reset_result(request.question, turns, primary_goal=reinstall_goal)
            if result is None:
                result = hci_center_redeployment_result(request.question, turns)
            if result is None:
                result = ccvm_storage_security_result(request.question, conversation_question)
            if result is None:
                result = sync_account_hardening_result(request.question, conversation_question)
            if result is None:
                result = storage_preserving_reinstall_result(request.question, conversation_question, primary_goal=reinstall_goal)
            if result is None:
                result = windows11_diplo43_tpm_result(request.question, turns)
            if result is None:
                result = snapshot_memory_support_result(request.question, conversation_question)
            if result is None:
                result = cloud_center_connection_result(request.question, conversation_question)
            if result is None:
                result = migration_option_explanation(request.question, conversation_question)
            if result is None:
                result = standalone_libvirt_tcp_result(request.question)
            if result is not None:
                _json_log(
                    "community_reviewed_followup_used", correlationId=correlation_id,
                    discussionId=request.discussion_id, sourcePostId=post_id,
                )
            elif not any(item.get("role") == "ASSISTANT" for item in turns):
                result = standalone_kvm_import_result(conversation_question)
                if result is not None:
                    _json_log(
                        "community_reviewed_baseline_used", correlationId=correlation_id,
                        discussionId=request.discussion_id, sourcePostId=post_id,
                    )
        if result is None:
            assist_request = ComprehensiveQueryRequest(
                queryId=uuid4(), question=conversation_question, actorId=f"community:{request.author_id}",
                productVersion=request.product_version or "diplo", artifactIds=conversation_artifacts,
                requiredArtifactIds=request.artifact_ids,
                locale="ko-KR", classification="D0",
            )
            result = _query_comprehensive(assist_request, correlation_id)
        if result.get("state") == "FAILED":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail={"code": "AI_PROVIDER_TEMPORARY_FAILURE", "message": "community draft generation will retry"},
            )
        result['userQuestion'] = request.question
        progresses = community_result_advances(result, turns)
        actionability_issues = community_actionability_issues(result)
        if not progresses or actionability_issues:
            _json_log(
                "community_answer_progression_retry", correlationId=correlation_id,
                discussionId=request.discussion_id, sourcePostId=post_id,
                actionabilityIssues=list(actionability_issues),
            )
            rewrite_question = build_progression_retry_question(
                request.title, turns, analysis_event,
                actionability_issues=actionability_issues,
            )
            retry_request = ComprehensiveQueryRequest(
                queryId=uuid4(), question=rewrite_question, actorId=f"community:{request.author_id}",
                productVersion=request.product_version or "diplo", artifactIds=conversation_artifacts,
                requiredArtifactIds=request.artifact_ids,
                locale="ko-KR", classification="D0",
            )
            result = _query_comprehensive(retry_request, correlation_id)
            if result.get("state") == "FAILED":
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={"code": "AI_PROVIDER_TEMPORARY_FAILURE", "message": "community draft generation will retry"},
                )
            result['userQuestion'] = request.question
            retry_progresses = community_result_advances(result, turns)
            retry_actionability_issues = community_actionability_issues(result)
            if not retry_progresses or retry_actionability_issues:
                _json_log(
                    "community_answer_progression_rejected", correlationId=correlation_id,
                    discussionId=request.discussion_id, sourcePostId=post_id,
                    actionabilityIssues=list(retry_actionability_issues),
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "code": (
                            "COMMUNITY_RESPONSE_NOT_ACTIONABLE"
                            if retry_actionability_issues else "COMMUNITY_RESPONSE_NOT_PROGRESSING"
                        ),
                        "message": "community answer did not meet progression or actionability requirements",
                    },
                )
        result["userQuestion"] = request.question
        draft = {"draftAnswer": format_draft(result), "answerState": result.get("state"),
                 "citations": result.get("citations") or [], "evidenceLedger": evidence_ledger(result)}
        if retry_failed:
            result = runtime_store.retry_failed_community_case(event, draft, idempotency_key, correlation_id)
        else:
            result = runtime_store.create_community_case(event, draft, idempotency_key, correlation_id)
        created = result.pop("created", False)
        turn_created = result.pop("turnCreated", created)
        if runtime_settings.community_auto_publish_enabled and result.get("draftAnswer"):
            try:
                marker = f"<!-- techflow-answer:{result['caseId']}:v{result['draftVersion']} -->"
                answer = conversationalize_answer(result["draftAnswer"])
                publication = flarum_client.publish_assistant_reply(result["discussionId"], answer, marker)
                result = runtime_store.mark_community_auto_published(
                    result["caseId"], answer, publication,
                    f"auto-publish-{result['caseId']}-v{result['draftVersion']}",
                )
                _json_log(
                    "community_answer_auto_published", correlationId=correlation_id,
                    caseId=str(result["caseId"]), postId=result["publishedPostId"],
                )
            except Exception as exc:
                _json_log(
                    "community_answer_auto_publish_failed", correlationId=correlation_id,
                    caseId=str(result["caseId"]), errorType=type(exc).__name__,
                )
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={"code": "COMMUNITY_PUBLICATION_FAILED", "message": "Community publication will retry"},
                ) from exc
        review_ready = not runtime_settings.community_review_post_enabled
        if turn_created and runtime_settings.community_review_post_enabled and result.get("draftAnswer"):
            try:
                marker = f"<!-- techflow-review:{result['caseId']}:v{result['draftVersion']} -->"
                review = flarum_client.publish_review_reply(
                    result["discussionId"], result["draftAnswer"], marker,
                )
                result = runtime_store.attach_community_review(
                    result["caseId"], review, f"review-post-{result['caseId']}-v{result['draftVersion']}",
                )
                review_ready = True
                _json_log(
                    "community_review_post_created", correlationId=correlation_id,
                    caseId=str(result["caseId"]), postId=result["reviewPostId"], isApproved=False,
                )
            except Exception as exc:
                _json_log(
                    "community_review_post_failed", correlationId=correlation_id,
                    caseId=str(result["caseId"]), errorType=type(exc).__name__,
                )
        if runtime_settings.chat_bot_enabled and turn_created and review_ready:
            reviewer_ids = [item["userId"] for item in runtime_store.list_chat_reviewers()]
            if not reviewer_ids:
                _json_log(
                    "community_chat_notification_skipped", correlationId=correlation_id,
                    caseId=str(result["caseId"]), reason="no_connected_reviewer",
                )
            else:
                for attempt in range(1, 4):
                    try:
                        runtime_chat_bot.send(reviewer_ids, case_card(
                            result, notification_type="published" if runtime_settings.community_auto_publish_enabled else "review"
                        ))
                        _json_log(
                            "community_chat_notification_sent", correlationId=correlation_id,
                            caseId=str(result["caseId"]), reviewerCount=len(reviewer_ids), attempt=attempt,
                        )
                        break
                    except Exception as exc:
                        if attempt == 3:
                            _json_log(
                                "community_chat_notification_failed", correlationId=correlation_id,
                                caseId=str(result["caseId"]), errorType=type(exc).__name__, attempts=attempt,
                            )
                        else:
                            time.sleep(0.2 * attempt)
        return _envelope(result, correlation_id)

    @application.get("/v1/community/cases/{caseId}", response_model=Envelope, operation_id="getCommunityCase")
    def get_community_case(caseId: UUID, correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(runtime_store.get_community_case(caseId), correlation_id)

    @application.get(
        "/v1/community/discussions/{discussionId}/case",
        response_model=Envelope,
        operation_id="getCommunityCaseByDiscussion",
    )
    def get_community_case_by_discussion(
        discussionId: str, correlation_id: Annotated[str, Depends(_correlation_id)]
    ) -> Envelope:
        return _envelope(runtime_store.get_community_case_by_discussion(discussionId), correlation_id)

    @application.post(
        "/v1/community/reviews/reconcile", response_model=Envelope,
        operation_id="reconcileCommunityReviews",
    )
    def reconcile_community_reviews(
        correlation_id: Annotated[str, Depends(_correlation_id)],
        _: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        checked = approved = missing = retried = retry_failed = 0
        for item in runtime_store.list_community_cases(("DRAFT_PENDING",), 100):
            post_id = str(item.get("reviewPostId") or "")
            if not post_id:
                if not runtime_settings.community_review_post_enabled or not item.get("draftAnswer"):
                    continue
                try:
                    marker = f"<!-- techflow-review:{item['caseId']}:v{item['draftVersion']} -->"
                    review = flarum_client.publish_review_reply(item["discussionId"], item["draftAnswer"], marker)
                    item = runtime_store.attach_community_review(
                        item["caseId"], review, f"review-post-{item['caseId']}-v{item['draftVersion']}",
                    )
                    post_id = str(item["reviewPostId"])
                    retried += 1
                    if runtime_settings.chat_bot_enabled:
                        reviewer_ids = [row["userId"] for row in runtime_store.list_chat_reviewers()]
                        if reviewer_ids:
                            runtime_chat_bot.send(reviewer_ids, case_card(item, notification_type="review"))
                    _json_log(
                        "community_review_post_recovered", correlationId=correlation_id,
                        caseId=str(item["caseId"]), postId=post_id,
                    )
                except Exception as exc:
                    retry_failed += 1
                    _json_log(
                        "community_review_post_retry_failed", correlationId=correlation_id,
                        caseId=str(item["caseId"]), errorType=type(exc).__name__,
                    )
                    continue
            checked += 1
            review_approved = flarum_client.review_post_is_approved(post_id)
            if review_approved is True:
                runtime_store.mark_community_review_approved(
                    item["caseId"], f"flarum-review-approved-{post_id}",
                )
                approved += 1
            elif review_approved is None:
                runtime_store.mark_community_review_missing(
                    item["caseId"], f"flarum-review-missing-{post_id}",
                )
                missing += 1
        return _envelope(
            {"checked": checked, "approved": approved, "missing": missing,
             "retried": retried, "retryFailed": retry_failed},
            correlation_id,
        )

    @application.post("/v1/community/cases/{caseId}/decision", response_model=Envelope, operation_id="decideCommunityCase")
    def decide_community_case(
        caseId: UUID, request: CommunityDecisionRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(runtime_store.decide_community_case(caseId, _model_data(request), idempotency_key), correlation_id)

    @application.post("/v1/community/cases/{caseId}/publish", response_model=Envelope, operation_id="publishCommunityCase")
    def publish_community_case(
        caseId: UUID, request: CommunityPublishRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        current = runtime_store.get_community_case(caseId)
        if current["state"] == "PUBLISHED":
            current["requestedBy"] = request.requested_by
            return _envelope(current, correlation_id)
        if current["state"] != "APPROVED":
            raise InvalidStateError("only approved drafts can be published")
        marker = f"<!-- techflow-case:{caseId}:approval:{current['approvalVersion']} -->"
        publication = flarum_client.publish_reply(current["discussionId"], current["draftAnswer"], marker)
        result = runtime_store.mark_community_published(caseId, publication, idempotency_key)
        result["requestedBy"] = request.requested_by
        return _envelope(result, correlation_id)

    def _resolve_chat_case(reference: str) -> dict[str, Any]:
        if not CASE_REFERENCE.fullmatch(reference):
            raise InvalidBoundaryError("invalid Community case reference")
        return runtime_store.resolve_community_case(reference)

    def _pending_chat_response() -> dict[str, Any]:
        cases = [
            item for item in runtime_store.list_community_cases(None, 50)
            if item.get("state") != "PUBLISHED" or item.get("answerState") == "FAILED"
        ][:10]
        if not cases:
            return {"text": "현재 처리 중이거나 실패한 Community 답변이 없습니다."}
        lines = ["Community 확인 필요 목록"]
        for item in cases:
            lines.append(
                f"• {case_reference(item)} · Discussion #{item['discussionId']} · V{item['draftVersion']} · "
                f"{item.get('answerState') or '-'} · {item['title']}"
            )
        lines.append("상세 <Case 앞 8자> 명령으로 상태를 확인하세요. 내부 근거는 근거 <Case 앞 8자> 명령에서만 표시됩니다.")
        return {"text": "\n".join(lines)[:7000]}

    async def _wait_for_case(case_id: UUID, desired: set[str], timeout_seconds: float = 15.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout_seconds
        current = runtime_store.get_community_case(case_id)
        while current["state"] not in desired and time.monotonic() < deadline:
            await asyncio.sleep(0.2)
            current = runtime_store.get_community_case(case_id)
        return current

    async def _run_chat_job(job_id: UUID) -> None:
        initial = runtime_store.get_chat_job(job_id)
        user_id = str(initial["userId"])
        lock = chat_user_locks.setdefault(user_id, asyncio.Lock())
        fingerprint = hashlib.sha256(f"chat-async:{job_id}".encode("utf-8")).hexdigest()
        async with lock:
            while True:
                job = runtime_store.get_chat_job(job_id)
                if job["state"] in {"COMPLETED", "DEAD_LETTER", "CANCELLED"}:
                    return
                claimed = runtime_store.claim_chat_job(job_id)
                if claimed["state"] != "RUNNING":
                    await asyncio.sleep(0.5)
                    continue
                try:
                    turns = runtime_store.list_chat_turns(user_id, 50)
                    target_index = next(
                        index for index, item in enumerate(turns)
                        if item["role"] == "USER" and item["postId"] == claimed["postId"]
                    )
                    target = turns[target_index]
                    if not target.get("artifactChecked", False):
                        artifact_ids, artifact_warnings, file_found = await asyncio.to_thread(
                            _ingest_chat_post_artifact, str(claimed["postId"])
                        )
                        if not file_found and target["content"] == CHAT_ATTACHMENT_ONLY_QUESTION:
                            artifact_warnings = [
                                "Chat 게시물에서 다운로드할 첨부파일을 찾지 못했습니다. 파일을 다시 올린 뒤 질문을 보내 주세요."
                            ]
                        runtime_store.update_chat_turn_artifacts(
                            user_id, str(claimed["postId"]), artifact_ids, artifact_warnings,
                        )
                        turns = runtime_store.list_chat_turns(user_id, 50)
                        target_index = next(
                            index for index, item in enumerate(turns)
                            if item["role"] == "USER" and item["postId"] == claimed["postId"]
                        )
                        target = turns[target_index]
                    cached = next(
                        (item for item in turns if item["role"] == "ASSISTANT" and item["postId"] == claimed["postId"]),
                        None,
                    )
                    if cached:
                        answer = cached["content"]
                    else:
                        prior_turns = turns[:target_index]
                        current_warnings = list(target.get("artifactWarnings") or [])
                        current_artifacts = list(target.get("artifactIds") or [])
                        if not current_artifacts and current_warnings:
                            answer = "\n".join(f"• {item}" for item in current_warnings)
                        else:
                            conversation_artifacts, unavailable = _available_conversation_artifact_ids(
                                turns[:target_index + 1], artifact_store,
                            )
                            attachment_context = []
                            if current_artifacts:
                                attachment_context.append(
                                    f"현재 질문에 검증된 첨부자료 {len(current_artifacts)}개가 있습니다. 모두 실제로 분석해 답하세요."
                                )
                            attachment_context.extend(current_warnings)
                            if unavailable:
                                attachment_context.append(
                                    f"이전 대화의 첨부자료 {unavailable}개는 보존 기간이 지나 재사용할 수 없습니다."
                                )
                            question = target["content"]
                            if attachment_context:
                                question += "\n\n[첨부 처리 정보]\n" + "\n".join(
                                    f"• {item}" for item in attachment_context
                                )
                            contextual_question = build_chat_question(prior_turns, question)
                            assist_request = ComprehensiveSynthesisRequest(
                                queryId=uuid4(), question=contextual_question, actorId=f"chat:{user_id}",
                                productVersion="diplo", artifactIds=conversation_artifacts,
                                requiredArtifactIds=[UUID(value) for value in current_artifacts],
                                locale="ko-KR", classification="D0",
                            )
                            result = await asyncio.to_thread(
                                _query_comprehensive, assist_request, claimed["correlationId"]
                            )
                            answer = format_public_answer(result)
                            if not answer and result.get("state") == "NEEDS_INFORMATION":
                                needed = result.get("questionsNeeded") or (result.get("plan") or {}).get("questionsNeeded") or []
                                answer = "추가 정보가 필요합니다.\n" + "\n".join(f"• {item}" for item in needed)
                            if not answer:
                                if result.get("state") == "FAILED":
                                    raise RuntimeError("AI provider did not complete the Chat answer")
                                answer = "검토 근거가 충분하지 않아 답변을 보류했습니다. 관련 로그나 화면 정보를 함께 보내 주세요."
                            if current_warnings:
                                answer = "첨부자료 처리 안내\n" + "\n".join(
                                    f"• {item}" for item in current_warnings
                                ) + "\n\n" + answer
                        answer = (answer + "\n\n추가 질문을 이어서 보내 주세요. 해결되면 `해결`이라고 입력해 주세요.")[:7000]
                    if runtime_store.get_chat_job(job_id)["state"] == "CANCELLED":
                        return
                    if not cached:
                        runtime_store.record_chat_turn(user_id, claimed["postId"], "ASSISTANT", answer)
                    await asyncio.to_thread(runtime_chat_bot.send, [user_id], {"text": answer})
                    runtime_store.complete_chat_job(job_id)
                    runtime_store.recover_operation_failure(fingerprint, claimed["correlationId"])
                    _json_log(
                        "chat_async_answer_sent", correlationId=claimed["correlationId"],
                        jobId=str(job_id), userIdHash=hashlib.sha256(user_id.encode()).hexdigest()[:12],
                        attempt=claimed["attemptCount"],
                    )
                    return
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    failed = runtime_store.fail_chat_job(job_id, type(exc).__name__)
                    runtime_store.record_operation_failure(
                        "chat", "async-answer", fingerprint, type(exc).__name__,
                        claimed["correlationId"], failed["maxAttempts"],
                    )
                    if failed["state"] == "RETRYING":
                        _json_log(
                            "chat_async_answer_retry", correlationId=claimed["correlationId"],
                            jobId=str(job_id), attempt=failed["attemptCount"], errorType=type(exc).__name__,
                        )
                        continue
                    try:
                        await asyncio.to_thread(runtime_chat_bot.send, [user_id], {
                            "text": "AI 분석을 완료하지 못했습니다. 잠시 후 질문을 다시 보내 주세요."
                        })
                    except Exception:
                        pass
                    _json_log(
                        "chat_async_answer_dead_letter", correlationId=claimed["correlationId"],
                        jobId=str(job_id), attempts=failed["attemptCount"], errorType=type(exc).__name__,
                    )
                    return

    @application.post(
        "/v1/chat/synology/events", response_class=JSONResponse,
        operation_id="handleSynologyChatEvent",
    )
    async def handle_synology_chat_event(request: Request, background_tasks: BackgroundTasks) -> JSONResponse:
        try:
            event = parse_chat_event(request.headers.get("content-type", ""), await request.body())
            runtime_chat_bot.validate(event.token)
            allowed = {item.casefold() for item in runtime_settings.chat_reviewer_usernames}
            command, args = parse_command(event)
            if not event.text and not event.action_value and not event.callback_id:
                command, args = "attachment", []
            reviewer_commands = {"connect", "pending", "detail", "evidence", "history"}
            if command in reviewer_commands and event.username.casefold() not in allowed:
                return JSONResponse(status_code=403, content={"text": "승인 권한이 없는 Chat 사용자입니다."})
            if command in reviewer_commands:
                runtime_store.upsert_chat_reviewer(event.user_id, event.username)
            if command in {"help", "connect"}:
                response = _pending_chat_response() if command == "connect" else {"text": help_text()}
                if command == "connect":
                    response["text"] = f"{event.username} 계정을 TechFlow 게시 알림 수신자로 연결했습니다.\n\n{response['text']}"
                return JSONResponse(content=response)
            if command == "pending":
                return JSONResponse(content=_pending_chat_response())
            if command == "detail":
                if len(args) != 1:
                    return JSONResponse(content={"text": "사용법: 상세 <Discussion ID 또는 Case 앞 8자>"})
                return JSONResponse(content=case_card(_resolve_chat_case(args[0])))
            if command == "evidence":
                if len(args) != 1:
                    return JSONResponse(content={"text": "사용법: 근거 <Discussion ID 또는 Case 앞 8자>"})
                return JSONResponse(content={"text": case_evidence_text(_resolve_chat_case(args[0]))})
            if command == "history":
                if not args:
                    cases = runtime_store.list_community_cases(None, 10)
                    text = "최근 Community 처리 이력\n" + "\n".join(
                        f"• {case_reference(item)} · {item['state']} · {item.get('reviewer') or '-'} · {item['title']}"
                        for item in cases
                    )
                    return JSONResponse(content={"text": text[:7000]})
                case = _resolve_chat_case(args[0])
                events = runtime_store.list_community_case_events(case["caseId"], 10)
                text = f"Case {case_reference(case)} 처리 이력\n" + "\n".join(
                    f"• {item['createdAt'].isoformat()} · {item['eventType']} · {item['actor']}"
                    for item in events
                )
                return JSONResponse(content={"text": text[:7000]})
            if command in {"approve", "reject", "edit"}:
                return JSONResponse(content={
                    "text": "Community 답변은 이제 승인 없이 자동 게시됩니다. 상세 또는 이력 명령으로 게시 상태를 확인해 주세요."
                })
            if command == "resolve":
                cancelled = runtime_store.cancel_chat_jobs(event.user_id)
                runtime_store.resolve_chat_conversation(event.user_id)
                return JSONResponse(content={
                    "text": "이 기술지원 대화를 해결된 상태로 마쳤습니다. 다음 질문은 새로운 맥락으로 시작합니다."
                            + (f" 진행 중이던 분석 {cancelled}건도 취소했습니다." if cancelled else "")
                })
            if command in {"unknown", "attachment"}:
                runtime_store.open_chat_conversation(event.user_id, event.username)
                runtime_store.record_chat_turn(
                    event.user_id, event.post_id, "USER", event.text or CHAT_ATTACHMENT_ONLY_QUESTION,
                )
                job = runtime_store.enqueue_chat_job(
                    event.user_id, event.post_id, request.state.correlation_id,
                )
                if job.pop("created", False):
                    background_tasks.add_task(_run_chat_job, UUID(str(job["jobId"])))
                    text = "질문을 접수했습니다. AI 분석이 완료되면 이 대화에 답변을 보내드리겠습니다."
                elif job["state"] == "COMPLETED":
                    text = "이미 처리한 질문입니다. 이전 AI 답변을 확인해 주세요."
                else:
                    text = "이미 접수된 질문입니다. AI 분석이 완료되면 이 대화에 답변을 보내드리겠습니다."
                return JSONResponse(content={"text": text})
            return JSONResponse(content={"text": "알 수 없는 명령입니다.\n\n" + help_text()})
        except InvalidBoundaryError:
            return JSONResponse(status_code=403, content={"text": "요청 인증 또는 입력 검증에 실패했습니다."})
        except StoreError as exc:
            return JSONResponse(status_code=exc.http_status, content={"text": "Case 상태가 변경됐거나 찾을 수 없습니다."})
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JSONResponse(status_code=400, content={"text": "Chat 요청 형식을 해석할 수 없습니다."})

    def _notify_operation_state(result: dict[str, Any], *, recovered: bool = False) -> None:
        failure = result.get("failure")
        notify = result.get("notifyRecovery" if recovered else "notifyFailure")
        if not failure or not notify or not runtime_settings.chat_bot_enabled:
            return
        reviewers = [item["userId"] for item in runtime_store.list_chat_reviewers()]
        if not reviewers:
            return
        state_text = "복구" if recovered else "장애"
        runtime_chat_bot.send(reviewers, {"text": (
            f"[TechFlow {state_text}] {failure['subsystem']} · {failure['operation']}\n"
            f"상태 {failure['state']} · 시도 {failure['attemptCount']}/{failure['maxAttempts']}\n"
            f"Correlation {failure['correlationId']}"
        )})

    @application.post("/v1/operations/failures", response_model=Envelope, operation_id="recordOperationFailure")
    def record_operation_failure(
        payload: OperationFailureRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        del idempotency_key
        result = runtime_store.record_operation_failure(
            payload.subsystem, payload.operation, payload.fingerprint, payload.error_type,
            correlation_id, payload.max_attempts,
        )
        try:
            _notify_operation_state(result)
        except Exception as exc:
            _json_log("operation_failure_notification_failed", errorType=type(exc).__name__)
        return _envelope(result, correlation_id)

    @application.post("/v1/operations/recoveries", response_model=Envelope, operation_id="recoverOperationFailure")
    def recover_operation_failure(
        payload: OperationRecoveryRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        del idempotency_key
        result = runtime_store.recover_operation_failure(payload.fingerprint, correlation_id)
        try:
            _notify_operation_state(result, recovered=True)
        except Exception as exc:
            _json_log("operation_recovery_notification_failed", errorType=type(exc).__name__)
        return _envelope(result, correlation_id)

    @application.post(
        "/v1/operations/failures/{failureId}/retry", response_model=Envelope, operation_id="retryOperationFailure",
    )
    def retry_operation_failure(
        failureId: UUID,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        del idempotency_key
        return _envelope(runtime_store.retry_operation_failure(failureId, correlation_id), correlation_id)

    @application.get("/v1/operations/failures", response_model=Envelope, operation_id="listOperationFailures")
    def list_operation_failures(
        correlation_id: Annotated[str, Depends(_correlation_id)], state: str | None = None, limit: int = 50,
    ) -> Envelope:
        states = tuple(item for item in (state or "").split(",") if item) or None
        return _envelope(runtime_store.list_operation_failures(states, limit), correlation_id)

    @application.get("/v1/operations/kpis", response_model=Envelope, operation_id="getOperationsKpis")
    def get_operations_kpis(
        correlation_id: Annotated[str, Depends(_correlation_id)], windowHours: int = 24,
    ) -> Envelope:
        return _envelope(runtime_store.operations_kpis(windowHours), correlation_id)

    @application.post("/v1/evaluations/runs", response_model=Envelope, status_code=status.HTTP_202_ACCEPTED, operation_id="createEvaluationRun")
    def create_evaluation_run(
        request: EvaluationRunCreateRequest,
        correlation_id: Annotated[str, Depends(_correlation_id)],
        idempotency_key: Annotated[str, Depends(_idempotency_key)],
    ) -> Envelope:
        return _envelope(
            runtime_store.create_evaluation_run(_model_data(request), idempotency_key, correlation_id),
            correlation_id,
        )

    @application.get("/v1/evaluations/runs/{runId}", response_model=Envelope, operation_id="getEvaluationRun")
    def get_evaluation_run(runId: UUID, correlation_id: Annotated[str, Depends(_correlation_id)]) -> Envelope:
        return _envelope(runtime_store.get_evaluation_run(runId), correlation_id)

    def _execute_golden_cases(run_id: UUID, cases: list[dict[str, Any]], actor_id: str) -> None:
        try:
            for index, case in enumerate(cases, 1):
                case_correlation_id = f"eval-{str(run_id)[:12]}-{index:03d}"
                started = time.perf_counter()
                result = _query_grounded(
                    GroundedQueryRequest(
                        queryId=uuid4(),
                        question=case["question"],
                        actorId=actor_id,
                        sourceProfileIds=case["sourceProfileIds"],
                        classification="D0",
                        locale=case["locale"],
                    ),
                    case_correlation_id,
                )
                latency_ms = round((time.perf_counter() - started) * 1000)
                runtime_store.record_evaluation_result(
                    run_id, case, result, judge_case(case, result).payload(), latency_ms
                )
            runtime_store.finish_evaluation_run(run_id)
        except Exception as exc:
            _json_log("evaluation_failed", runId=str(run_id), errorType=type(exc).__name__)
            try:
                runtime_store.finish_evaluation_run(run_id, failed=True)
            except Exception:
                _json_log("evaluation_failure_record_failed", runId=str(run_id))

    @application.post(
        "/v1/evaluations/runs/{runId}/execute",
        response_model=Envelope,
        status_code=status.HTTP_202_ACCEPTED,
        operation_id="executeEvaluationRun",
    )
    def execute_evaluation_run(
        runId: UUID,
        request: EvaluationExecuteRequest,
        background_tasks: BackgroundTasks,
        correlation_id: Annotated[str, Depends(_correlation_id)],
    ) -> Envelope:
        run = runtime_store.get_evaluation_run(runId)
        profiles = set(run.get("sourceProfileIds") or [])
        if not profiles:
            raise InvalidBoundaryError("Golden Set execution requires sourceProfileIds scope")
        golden = load_golden_set()
        cases = [case for case in golden["cases"] if set(case["sourceProfileIds"]).issubset(profiles)]
        if not cases:
            raise InvalidBoundaryError("evaluation scope selects no Golden Set cases")
        runtime_store.start_evaluation_run(runId, len(cases))
        background_tasks.add_task(_execute_golden_cases, runId, cases, request.requested_by)
        return _envelope(
            {"runId": runId, "caseSetId": request.case_set_id, "state": "RUNNING", "totalCases": len(cases)},
            correlation_id,
        )

    @application.get(
        "/v1/evaluations/runs/{runId}/results",
        response_model=Envelope,
        operation_id="listEvaluationResults",
    )
    def list_evaluation_results(
        runId: UUID, correlation_id: Annotated[str, Depends(_correlation_id)]
    ) -> Envelope:
        return _envelope(runtime_store.list_evaluation_results(runId), correlation_id)

    return application


try:
    app = create_app()
except ConfigurationError:
    raise
