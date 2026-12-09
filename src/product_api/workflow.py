"""SPEC-018 handling of SPEC-009 commands and durable results."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Callable, get_args

from incident_management import IncidentManager, SqliteIncidentStore
from incident_management.contracts import (
    IncidentDomainError, ResolutionSubmissionPayload, ReviewAttemptPayload, SopFollowed,
    WorkflowAction, WorkflowDomainError, WorkflowMutationRequest, WorkflowOperationResult,
)
from product_contracts import (
    ActorProfile, Failure, FailureStatus, Found, RecordedReview, ResolutionRevision, Result,
    ReviewAttempt, SubmitResolution, WorkflowReceipt, WorkflowRequest,
)

from .service import failure, incident_read_error, invalid, not_found, resolution_revision, utc, valid_id


_PROFILES = frozenset(get_args(ActorProfile))
_LOG = logging.getLogger(__name__)
_BASE_FIELDS = {"workflow_operation_id", "actor_profile_id"}
_REQUIRED = {
    WorkflowAction.START_WORK: _BASE_FIELDS,
    WorkflowAction.SUBMIT_RESOLUTION: _BASE_FIELDS | {"actual_action", "resolution_note", "sop_followed"},
    WorkflowAction.REVIEW_ATTEMPT: _BASE_FIELDS | {
        "target_resolution_revision", "review_approved", "recovery_verified",
    },
}
_OPTIONAL = {
    WorkflowAction.START_WORK: set(),
    WorkflowAction.SUBMIT_RESOLUTION: {"additional_note", "deviation_reason"},
    WorkflowAction.REVIEW_ATTEMPT: {"review_note", "recovery_note"},
}
_COMMAND_STATUS = {
    "INVALID_WORKFLOW_MUTATION": FailureStatus.INVALID,
    "INVALID_RESOLUTION_EVIDENCE": FailureStatus.INVALID,
    "INVALID_REVIEW_ATTEMPT": FailureStatus.INVALID,
    "WORKFLOW_ACTOR_MISMATCH": FailureStatus.FORBIDDEN,
    "INCIDENT_NOT_FOUND": FailureStatus.NOT_FOUND,
    "INVALID_LIFECYCLE_TRANSITION": FailureStatus.CONFLICT,
    "STALE_RESOLUTION_REVISION": FailureStatus.CONFLICT,
    "CLOSED_INCIDENT_MUTATION_FORBIDDEN": FailureStatus.CONFLICT,
    "RESOLUTION_REVISION_CONFLICT": FailureStatus.CONFLICT,
    "WORKFLOW_RECEIPT_CONFLICT": FailureStatus.CONFLICT,
    "TRANSIENT_INCIDENT_STORE_FAILURE": FailureStatus.UNAVAILABLE,
}


def _command_error(exc: IncidentDomainError | WorkflowDomainError) -> Failure:
    status = _COMMAND_STATUS.get(exc.code.value, FailureStatus.INTEGRITY_FAILURE)
    return failure(status, "INCIDENT", exc.code.value, "The Workflow operation could not be confirmed.",
                   disposition=exc.retry_disposition.value, field=exc.field_path)


def _recorded_review(row) -> RecordedReview:
    return dict(
        review_attempt_id=row.review_attempt_id, incident_id=row.incident_id,
        resolution_revision=row.resolution_revision, reviewer=row.reviewer,
        review_approved=row.review_approved, review_note=row.review_note,
        recovery_verified=row.recovery_verified, recovery_note=row.recovery_note,
        reviewed_at=utc(row.reviewed_at),
    )


class HumanWorkflow:
    def __init__(
        self, incidents: SqliteIncidentStore, manager: IncidentManager,
        clock, profiles: set[str], enqueue_candidate: Callable[[ResolutionRevision], None] | None = None,
    ) -> None:
        self.incidents = incidents
        self.manager = manager
        self.clock = clock
        self.profiles = _PROFILES.intersection(profiles)
        self.enqueue_candidate = enqueue_candidate

    def start_work(self, incident_id: str, request: WorkflowRequest) -> Result[WorkflowReceipt]:
        return self._command(incident_id, WorkflowAction.START_WORK, request)

    def submit_resolution(self, incident_id: str, request: SubmitResolution) -> Result[WorkflowReceipt]:
        return self._command(incident_id, WorkflowAction.SUBMIT_RESOLUTION, request)

    def review_attempt(self, incident_id: str, request: ReviewAttempt) -> Result[WorkflowReceipt]:
        return self._command(incident_id, WorkflowAction.REVIEW_ATTEMPT, request)

    def _command(self, incident_id: str, action: WorkflowAction, request: Mapping) -> Result[WorkflowReceipt]:
        if not valid_id(incident_id):
            return invalid("incident_id")
        if not isinstance(request, Mapping):
            return invalid("body")
        required = _REQUIRED[action]
        missing = required - request.keys()
        if missing:
            return invalid(min(missing))
        if request.keys() - required - _OPTIONAL[action]:
            return invalid("body")
        actor = request["actor_profile_id"]
        if not valid_id(actor) or actor not in self.profiles:
            return invalid("actor_profile_id")
        if not valid_id(request["workflow_operation_id"]):
            return invalid("workflow_operation_id")
        try:
            resolution = review = None
            if action is WorkflowAction.SUBMIT_RESOLUTION:
                try:
                    sop = SopFollowed(request["sop_followed"])
                except (TypeError, ValueError):
                    return invalid("sop_followed")
                resolution = ResolutionSubmissionPayload(
                    actual_action=request["actual_action"], resolution_note=request["resolution_note"],
                    sop_followed=sop, additional_note=request.get("additional_note"),
                    deviation_reason=request.get("deviation_reason"),
                )
            elif action is WorkflowAction.REVIEW_ATTEMPT:
                review = ReviewAttemptPayload(
                    target_resolution_revision=request["target_resolution_revision"],
                    review_approved=request["review_approved"], review_note=request.get("review_note"),
                    recovery_verified=request["recovery_verified"], recovery_note=request.get("recovery_note"),
                )
            command = WorkflowMutationRequest(request["workflow_operation_id"], incident_id,
                                              actor, self.clock.now(), action,
                                              resolution=resolution, review=review)
            execute = {
                WorkflowAction.START_WORK: self.manager.start_work,
                WorkflowAction.SUBMIT_RESOLUTION: self.manager.submit_resolution,
                WorkflowAction.REVIEW_ATTEMPT: self.manager.review_incident,
            }[action]
            result = execute(command)
        except (IncidentDomainError, WorkflowDomainError) as exc:
            return _command_error(exc)
        confirmed = self.read_operation(incident_id, result.workflow_operation_id)
        if isinstance(confirmed, Failure):
            if confirmed.status is FailureStatus.NOT_FOUND:
                return failure(FailureStatus.UNAVAILABLE, "PRODUCT", "OUTCOME_UNKNOWN",
                               "The committed Workflow outcome could not be confirmed.",
                               disposition="SAME_OPERATION_ONLY")
            return confirmed
        revision = confirmed.value["resolution"]
        if revision is not None and revision["sop_followed"] == "NO" and self.enqueue_candidate:
            try:
                self.enqueue_candidate(revision)
            except Exception:
                _LOG.warning("Candidate notification deferred to committed Revision reconciliation")
        return confirmed

    def read_operation(self, incident_id: str, workflow_operation_id: str) -> Result[WorkflowReceipt]:
        if not valid_id(incident_id):
            return invalid("incident_id")
        if not valid_id(workflow_operation_id):
            return invalid("workflow_operation_id")
        try:
            result = self.incidents.get_workflow_operation_result(workflow_operation_id)
            if result is None or result.incident_id != incident_id or result.action not in _REQUIRED:
                return not_found()
            return self._receipt(result)
        except (IncidentDomainError, WorkflowDomainError) as exc:
            return incident_read_error(exc)

    def _receipt(self, result: WorkflowOperationResult) -> Result[WorkflowReceipt]:
        resolution = review = None
        reference = result.result_reference
        if result.action is WorkflowAction.SUBMIT_RESOLUTION:
            matches = [row for row in self.incidents.list_resolution_submissions(result.incident_id)
                       if row.resolution_submission_id == reference and row.incident_id == result.incident_id]
            if len(matches) == 1:
                resolution = resolution_revision(matches[0])
        elif result.action is WorkflowAction.REVIEW_ATTEMPT:
            matches = [row for row in self.incidents.list_review_attempts(result.incident_id)
                       if row.review_attempt_id == reference and row.incident_id == result.incident_id]
            if len(matches) == 1:
                review = _recorded_review(matches[0])
        if (result.action is WorkflowAction.SUBMIT_RESOLUTION and resolution is None
                or result.action is WorkflowAction.REVIEW_ATTEMPT and review is None
                or result.action is WorkflowAction.START_WORK and reference is not None):
            return failure(FailureStatus.INTEGRITY_FAILURE, "INCIDENT", "WORKFLOW_RECEIPT_REFERENCE_CONFLICT",
                           "The Workflow receipt does not identify the expected record.",
                           disposition="REPAIR_REQUIRED")
        return Found(dict(
            workflow_operation_id=result.workflow_operation_id, incident_id=result.incident_id,
            action=result.action.value, completion_result=result.completion_result.value,
            resulting_status=result.resulting_status.value, result_reference=reference,
            completed_at=utc(result.completed_at), resolution=resolution, review=review,
        ))
