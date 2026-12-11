"""SPEC-019 Candidate wire records and service port."""

from typing import Literal, Protocol, TypedDict

from product_contracts import ActorProfile, CandidateHandoff, CandidateReference, ResolutionRevision, Result


CandidateDecision = Literal["APPROVED", "REJECTED"]
CandidateStatus = Literal["PENDING", "APPROVED", "REJECTED"]


class CandidateRecord(TypedDict):
    candidate_id: str
    incident_id: str
    resolution_submission_id: str
    resolution_revision: int
    creation_source: Literal["AUTOMATIC", "MANUAL"]
    submitted_by: str
    created_by: str | None
    reason: str
    status: CandidateStatus
    created_at: str
    reviewed_by: str | None
    reviewed_at: str | None
    review_note: str | None


class CandidateAuditEntry(TypedDict):
    audit_id: int
    candidate_id: str
    action: Literal["CREATED", "REVIEWED"]
    actor: str | None
    occurred_at: str
    resulting_status: CandidateStatus
    resolution_submission_id: str
    review_operation_id: str | None


class CandidateReviewReceipt(TypedDict):
    review_operation_id: str
    candidate_id: str
    decision: CandidateDecision
    reviewed_by: str
    reviewed_at: str
    review_note: str


class CandidateDetail(CandidateRecord):
    resolution: Result[ResolutionRevision]
    audit: list[CandidateAuditEntry]
    review_receipt: CandidateReviewReceipt | None


class CandidateOperations(CandidateHandoff, Protocol):
    def list_candidates(self) -> Result[list[CandidateRecord]]: ...
    def detail(self, candidate_id: str) -> Result[CandidateDetail]: ...
    def create_manual(self, incident_id: str, resolution_revision: int,
                      actor_profile_id: ActorProfile, reason: str) -> Result[CandidateReference]: ...
    def review(self, candidate_id: str, review_operation_id: str, actor_profile_id: ActorProfile,
               decision: CandidateDecision, review_note: str) -> Result[CandidateReviewReceipt]: ...
