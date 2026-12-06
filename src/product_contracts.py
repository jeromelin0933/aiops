"""SPEC-018 v1.0 shared wire DTOs and native service ports."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Generic, Literal, Protocol, TypedDict, TypeVar


IncidentStatus = Literal["OPEN", "ASSIGNED", "IN_PROGRESS", "AWAITING_REVIEW", "CLOSED"]
IncidentView = Literal["active", "history"]
ACTIVE_STATUSES = ("OPEN", "ASSIGNED", "IN_PROGRESS", "AWAITING_REVIEW")
HISTORY_STATUSES = ("CLOSED",)
ActorProfile = Literal["engineer-a", "engineer-b", "engineer-c", "supervisor"]
SopFollowed = Literal["YES", "NO", "NOT_APPLICABLE"]
DataMode = Literal["DEVELOPMENT_TEST", "LIVE_PRODUCT", "RECORDED_OFFLINE"]
RetryDisposition = Literal[
    "NON_RETRYABLE", "RETRYABLE", "REPAIR_REQUIRED", "SAME_OPERATION_ONLY",
    "DO_NOT_RETRY", "EXTERNAL_AUTHORIZATION_REQUIRED",
]
EvidenceCompleteness = Literal["FULL", "DEGRADED"]
VersionRole = Literal["CURRENT", "HISTORICAL", "COMMITTED_UNPUBLISHED"]
PublicationDisposition = Literal[
    "A_SIDE_COMMITTED", "APPLIED", "PRECONDITION_SUPERSEDED",
    "TARGET_ALREADY_CURRENT_CONFLICT", "REPAIR_REQUIRED",
]
EvidenceSource = Literal["LOKI", "PROMETHEUS"]
DeliveryTarget = Literal["JIRA", "DISCORD"]

DEFAULT_EVIDENCE_LIMIT = 20
MAX_EVIDENCE_LIMIT = 50


class FailureStatus(str, Enum):
    NOT_FOUND = "NOT_FOUND"
    UNAVAILABLE = "UNAVAILABLE"
    INTEGRITY_FAILURE = "INTEGRITY_FAILURE"
    INVALID = "INVALID"
    FORBIDDEN = "FORBIDDEN"
    CONFLICT = "CONFLICT"


HTTP_STATUS = {
    "FOUND": 200,
    FailureStatus.INVALID: 400,
    FailureStatus.FORBIDDEN: 403,
    FailureStatus.NOT_FOUND: 404,
    FailureStatus.CONFLICT: 409,
    FailureStatus.INTEGRITY_FAILURE: 500,
    FailureStatus.UNAVAILABLE: 503,
}


class SourceError(TypedDict):
    source: str
    code: str
    retry_disposition: RetryDisposition | None
    message: str
    field_path: str | None


T = TypeVar("T")


@dataclass(frozen=True, slots=True)
class Found(Generic[T]):
    value: T
    status: Literal["FOUND"] = field(default="FOUND", init=False)
    error: None = field(default=None, init=False)


@dataclass(frozen=True, slots=True)
class Failure:
    status: FailureStatus
    error: SourceError
    value: None = field(default=None, init=False)


Result = Found[T] | Failure


class Health(TypedDict):
    ready: Literal[True]
    data_mode: DataMode


class IncidentSummary(TypedDict):
    incident_id: str
    status: IncidentStatus
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    assignee: str | None
    reviewer: str | None
    created_at: str
    updated_at: str
    closed_at: str | None


class EventSummary(TypedDict):
    event_id: str
    event_type: str
    event_source: str
    severity: Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
    detected_at: str
    service_name: str
    target_service: str | None
    downstream_service: str | None
    external_service: str | None


class TimelineEntry(TypedDict):
    source: Literal["CORRELATION", "WORKFLOW"]
    source_local_order: str
    occurred_at: str
    operation_id: str
    action: str
    effects: list[str]
    event_id: str | None
    actor: str | None
    reference_id: str | None


class ResolutionFields(TypedDict):
    actual_action: str
    resolution_note: str
    sop_followed: SopFollowed
    deviation_reason: str | None
    additional_note: str | None


class ResolutionRevision(ResolutionFields):
    incident_id: str
    resolution_submission_id: str
    revision: int
    submitted_by: str
    submitted_at: str


class MappingReference(TypedDict):
    incident_id: str
    target: DeliveryTarget
    external_id: str
    display_id: str
    url: str | None


class DeliveryState(TypedDict):
    incident_id: str
    target: DeliveryTarget
    delivery_id: str
    status: Literal["PENDING", "DELIVERED", "FAILED", "OUTCOME_UNKNOWN"]
    updated_at: str
    error: SourceError | None


class IncidentDetail(IncidentSummary):
    event_ids: list[str]
    correlated_events: Result[list[EventSummary]]
    anchor_event_id: str | None
    last_correlated_at: str
    timeline: list[TimelineEntry]
    latest_resolution: ResolutionRevision | None
    jira: Result[MappingReference]
    discord: Result[MappingReference]
    jira_delivery: Result[DeliveryState]
    discord_delivery: Result[DeliveryState]


class VersionSummary(TypedDict):
    version_id: str
    version_number: int
    attempt_id: str
    role: VersionRole
    publication_operation_id: str
    publication_disposition: PublicationDisposition | None


class VersionBinding(TypedDict):
    incident_id: str
    aggregate_id: str
    version_id: str
    evidence_snapshot_id: str
    evidence_revision_id: str
    knowledge_snapshot_id: str


class Guidance(TypedDict):
    description: str
    source: Literal["SOP_BACKED", "MODEL_SUGGESTED"]
    knowledge_reference_ids: list[str]


class RcaHypothesis(TypedDict):
    statement: str
    evidential_support: Literal["HIGH", "MEDIUM", "LOW"]
    supporting_evidence_ids: list[str]
    contradicting_evidence_ids: list[str]


class EvidenceTarget(TypedDict):
    kind: Literal["EVENT", "RECORD"]
    identity: str


class EvidenceReference(TypedDict):
    reference_id: str
    canonical_path: str | None
    fact_commitment: str | None
    reference_schema_version: str | None
    description: str | None
    resolved_target: EvidenceTarget | None


class RcaVersion(VersionSummary):
    binding: VersionBinding
    provider_id: str
    model_id: str
    validated_result_id: str
    try_ordinal: int
    diagnostic_conclusion: Literal["IDENTIFIED", "MOST_SUPPORTED", "INCONCLUSIVE"]
    summary: str
    severity_assessment: str
    evidence_completeness: EvidenceCompleteness
    knowledge_gap: bool
    limitations: list[str]
    hypotheses: list[RcaHypothesis]
    evidence_references: list[EvidenceReference]
    remediation: list[Guidance]
    prevention: list[Guidance]


class PublicationHandoff(TypedDict):
    version_id: str
    publication_operation_id: str
    classification: Literal["A_COMMITTED_008_INCOMPLETE", "SPEC_008_APPLIED_A_INCOMPLETE"]


class RcaOverview(TypedDict):
    incident_id: str
    aggregate_id: str | None
    current: RcaVersion | None
    freshness: Literal["FRESH", "STALE"] | None
    material_evidence_revision_basis: str | None
    attempt_kind: Literal["INITIAL", "REFRESH"] | None
    attempt_phase: Literal["PENDING", "GENERATING", "COMPLETED", "FAILED"] | None
    attempt_id: str | None
    attempt_error: SourceError | None
    attempt_status: Literal["CONFIRMED", "NONE", "UNAVAILABLE"]
    pending_publication: PublicationHandoff | None
    history: list[VersionSummary]


class EvidenceItem(TypedDict):
    source: EvidenceSource
    observed_at: str
    record_id: str
    text: str


class EvidenceSourceSummary(TypedDict):
    source: EvidenceSource
    status: Literal["AVAILABLE", "EMPTY", "UNAVAILABLE", "INVALID"]
    window_start: str
    window_end: str
    record_count: int
    error: SourceError | None


class BoundedEvidence(TypedDict):
    incident_id: str
    version_binding: VersionBinding | None
    evidence_snapshot_id: str
    evidence_revision_id: str
    capture_operation_id: str
    captured_at: str
    completeness: EvidenceCompleteness
    source_policy_version: str
    bounds_policy_version: str
    event_ids: list[str]
    sources: list[EvidenceSourceSummary]
    items: list[EvidenceItem]
    truncated: bool


class SopReference(TypedDict):
    reference_id: str
    corpus_id: str
    index_id: str
    document_id: str
    document_version: str
    section_id: str
    chunk_id: str
    build_id: str | None
    content_commitment: str | None
    metadata_commitment: str | None


class SopReferences(TypedDict):
    binding: VersionBinding
    retrieval: Literal["MATCH", "NO_MATCH"]
    snapshot_commitment: str | None
    references: list[SopReference]


class WorkflowRequest(TypedDict):
    workflow_operation_id: str
    actor_profile_id: ActorProfile


class SubmitResolution(WorkflowRequest, ResolutionFields):
    pass


class ReviewAttempt(WorkflowRequest):
    target_resolution_revision: int
    review_approved: bool
    review_note: str | None
    recovery_verified: bool
    recovery_note: str | None


class RecordedReview(TypedDict):
    review_attempt_id: str
    incident_id: str
    resolution_revision: int
    reviewer: str
    review_approved: bool
    review_note: str | None
    recovery_verified: bool
    recovery_note: str | None
    reviewed_at: str


class WorkflowReceipt(TypedDict):
    workflow_operation_id: str
    incident_id: str
    action: Literal["START_WORK", "SUBMIT_RESOLUTION", "REVIEW_ATTEMPT"]
    completion_result: Literal["SUCCEEDED"]
    resulting_status: IncidentStatus
    result_reference: str | None
    completed_at: str
    resolution: ResolutionRevision | None
    review: RecordedReview | None


class ProductReads(Protocol):
    """Shared authority for Dashboard, Delivery and the four ChatOps reads."""

    def read_incident(self, incident_id: str) -> Result[IncidentDetail]: ...
    def read_rca(self, incident_id: str) -> Result[RcaOverview]: ...
    def read_bounded_evidence(
        self, incident_id: str, *, version_id: str | None = None,
        evidence_snapshot_id: str | None = None, latest_capture: bool = False,
        limit: int = DEFAULT_EVIDENCE_LIMIT,
    ) -> Result[BoundedEvidence]: ...
    def read_sop_references(
        self, incident_id: str, *, version_id: str | None = None,
    ) -> Result[SopReferences]: ...


class ResolutionRevisionReads(Protocol):
    def list_resolution_revisions(self, incident_id: str) -> Result[list[ResolutionRevision]]: ...


class ProductService(ProductReads, ResolutionRevisionReads, Protocol):
    def health(self) -> Result[Health]: ...
    def list_incidents(self, view: IncidentView) -> Result[list[IncidentSummary]]: ...
    def read_rca_version(self, incident_id: str, version_id: str) -> Result[RcaVersion]: ...
    def start_work(self, incident_id: str, request: WorkflowRequest) -> Result[WorkflowReceipt]: ...
    def submit_resolution(self, incident_id: str, request: SubmitResolution) -> Result[WorkflowReceipt]: ...
    def review_attempt(self, incident_id: str, request: ReviewAttempt) -> Result[WorkflowReceipt]: ...
    def read_operation(self, incident_id: str, workflow_operation_id: str) -> Result[WorkflowReceipt]: ...


class CandidateReference(TypedDict):
    candidate_id: str
    resolution_submission_id: str


class CandidateHandoff(Protocol):
    def ensure_automatic_candidate(self, revision: ResolutionRevision) -> Result[CandidateReference]: ...


class ExternalMappingReads(Protocol):
    def read_mapping(self, incident_id: str, target: DeliveryTarget) -> Result[MappingReference]: ...
    def read_delivery(self, incident_id: str, target: DeliveryTarget) -> Result[DeliveryState]: ...


class ExternalDelivery(ExternalMappingReads, Protocol):
    def reconcile_delivery(self, incident_id: str, target: DeliveryTarget, delivery_id: str) -> Result[DeliveryState]: ...


class ThreadContext(TypedDict):
    server_id: str
    thread_id: str
    locked: bool
    archived: bool


class ChatOpsRequest(TypedDict):
    request_id: str
    incident_id: str
    thread: ThreadContext
    question: str


class ChatOpsCitation(TypedDict):
    incident_id: str
    version_id: str | None
    snapshot_id: str | None
    reference_id: str | None
    source: Literal["INCIDENT", "RCA", "EVIDENCE", "SOP"]


class ChatOpsReply(TypedDict):
    request_id: str
    incident_id: str
    thread_id: str
    answer: str
    citations: list[ChatOpsCitation]


class DiscordThreadScope(Protocol):
    def resolve_thread_incident(self, server_id: str, thread_id: str) -> Result[str]: ...


class ChatOpsHandler(Protocol):
    def answer(self, request: ChatOpsRequest) -> Result[ChatOpsReply]: ...
