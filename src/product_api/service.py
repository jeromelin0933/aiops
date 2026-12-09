"""Product projections over public Incident, Workflow, and Event reads."""

from __future__ import annotations

from datetime import datetime, timezone
import re

from event_detection.store.event_store import EventStore, EventStoreReadIntegrityError
from incident_management import SqliteIncidentStore
from incident_management.contracts import (
    IncidentDomainError, IncidentRecord, IncidentStatus, IncidentTimelineEntry,
    ResolutionSubmission, WorkflowDomainError,
)
from product_contracts import (
    ACTIVE_STATUSES, HISTORY_STATUSES, EventSummary, Failure, FailureStatus, Found,
    IncidentDetail, IncidentSummary, IncidentView, ResolutionRevision, Result,
    RetryDisposition, TimelineEntry,
)


_EVENT_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})")
_SEVERITIES = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}


def failure(status: FailureStatus, source: str, code: str, message: str, *,
            disposition: RetryDisposition | None = None, field: str | None = None) -> Failure:
    return Failure(status, dict(source=source, code=code, retry_disposition=disposition,
                                message=message, field_path=field))


def valid_id(value: object) -> bool:
    return isinstance(value, str) and bool(value) and value == value.strip()


def invalid(field: str) -> Failure:
    return failure(FailureStatus.INVALID, "PRODUCT", "INVALID_REQUEST",
                   "The request field is invalid.", field=field)


def not_found() -> Failure:
    return failure(FailureStatus.NOT_FOUND, "PRODUCT", "RESOURCE_NOT_FOUND",
                   "The selected resource was not found.")


def utc(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def incident_read_error(exc: IncidentDomainError | WorkflowDomainError) -> Failure:
    status = (FailureStatus.UNAVAILABLE if exc.code.value == "TRANSIENT_INCIDENT_STORE_FAILURE"
              else FailureStatus.INTEGRITY_FAILURE)
    return failure(status, "INCIDENT", exc.code.value, "Incident authority could not be read.",
                   disposition=exc.retry_disposition.value, field=exc.field_path)


def resolution_revision(row: ResolutionSubmission) -> ResolutionRevision:
    return dict(
        incident_id=row.incident_id, resolution_submission_id=row.resolution_submission_id,
        revision=row.revision, submitted_by=row.submitted_by, submitted_at=utc(row.submitted_at),
        actual_action=row.actual_action, resolution_note=row.resolution_note,
        sop_followed=row.sop_followed.value, deviation_reason=row.deviation_reason,
        additional_note=row.additional_note,
    )


def _summary(row: IncidentRecord) -> IncidentSummary:
    return dict(
        incident_id=row.incident_id, status=row.status.value, severity=row.severity.value,
        assignee=row.assignee, reviewer=row.reviewer, created_at=utc(row.created_at),
        updated_at=utc(row.updated_at), closed_at=utc(row.closed_at) if row.closed_at else None,
    )


def _timeline(entry: IncidentTimelineEntry) -> TimelineEntry:
    correlation = entry.correlation_audit
    workflow = entry.workflow_audit
    if correlation is not None:
        operation_id, action, effects = correlation.operation_id, correlation.action, correlation.effects
        event_id, actor, reference_id = correlation.event_id, None, None
    else:
        assert workflow is not None
        operation_id, action, effects = workflow.workflow_operation_id, workflow.action, workflow.effects
        event_id, actor, reference_id = None, workflow.actor, workflow.reference_id
    return dict(
        source=entry.source.value, source_local_order=entry.source_local_order,
        occurred_at=utc(entry.occurred_at), operation_id=operation_id, action=action.value,
        effects=[effect.value for effect in effects], event_id=event_id, actor=actor,
        reference_id=reference_id,
    )


def _event_summary(event: dict) -> EventSummary:
    required = ("event_id", "event_type", "event_source", "severity", "detected_at", "service_name")
    if any(not valid_id(event.get(field)) for field in required):
        raise ValueError("missing or invalid event field")
    if event["severity"] not in _SEVERITIES or not _EVENT_TIME.fullmatch(event["detected_at"]):
        raise ValueError("invalid event severity or timestamp")
    features = event.get("triggered_features", {})
    if not isinstance(features, dict):
        raise ValueError("invalid Event selector source")
    target = features.get("target_service")
    downstream, external = event.get("downstream_service"), event.get("external_service")
    if any(value is not None and not valid_id(value) for value in (target, downstream, external)):
        raise ValueError("invalid event service selector")
    return dict(
        event_id=event["event_id"], event_type=event["event_type"], event_source=event["event_source"],
        severity=event["severity"], service_name=event["service_name"],
        detected_at=utc(datetime.fromisoformat(event["detected_at"].replace("Z", "+00:00"))),
        target_service=target, downstream_service=downstream, external_service=external,
    )


class IncidentReads:
    def __init__(self, incidents: SqliteIncidentStore, events: EventStore | None) -> None:
        self.incidents = incidents
        self.events = events

    def list_incidents(self, view: IncidentView) -> Result[list[IncidentSummary]]:
        if view not in ("active", "history"):
            return invalid("view")
        statuses = ACTIVE_STATUSES if view == "active" else HISTORY_STATUSES
        rows = {}
        try:
            for status in statuses:
                rows.update((row.incident_id, row) for row in
                            self.incidents.list_incidents_by_workflow_status(IncidentStatus(status)))
        except (IncidentDomainError, WorkflowDomainError) as exc:
            return incident_read_error(exc)
        return Found([_summary(rows[key]) for key in sorted(rows)])

    def read_incident(self, incident_id: str) -> Result[IncidentDetail]:
        if not valid_id(incident_id):
            return invalid("incident_id")
        try:
            row = self.incidents.get_incident(incident_id)
            if row is None:
                return not_found()
            latest = self.incidents.get_latest_resolution_submission(incident_id)
            timeline = self.incidents.list_unified_incident_timeline(incident_id)
        except (IncidentDomainError, WorkflowDomainError) as exc:
            return incident_read_error(exc)
        jira, discord = (failure(FailureStatus.UNAVAILABLE, target, "ADAPTER_UNAVAILABLE",
                                 "The integration is not connected.") for target in ("JIRA", "DISCORD"))
        return Found(dict(
            **_summary(row), event_ids=list(row.event_ids), correlated_events=self._events(row.event_ids),
            anchor_event_id=row.anchor_event_id, last_correlated_at=utc(row.last_correlated_at),
            timeline=[_timeline(entry) for entry in timeline],
            latest_resolution=resolution_revision(latest) if latest else None,
            jira=jira, discord=discord, jira_delivery=jira, discord_delivery=discord,
        ))

    def list_resolution_revisions(self, incident_id: str) -> Result[list[ResolutionRevision]]:
        if not valid_id(incident_id):
            return invalid("incident_id")
        try:
            if self.incidents.get_incident(incident_id) is None:
                return not_found()
            rows = self.incidents.list_resolution_submissions(incident_id)
        except (IncidentDomainError, WorkflowDomainError) as exc:
            return incident_read_error(exc)
        return Found([resolution_revision(row) for row in rows])

    def _events(self, event_ids: tuple[str, ...]) -> Result[list[EventSummary]]:
        if self.events is None:
            return failure(FailureStatus.UNAVAILABLE, "EVENT", "EVENT_SOURCE_UNAVAILABLE",
                           "Event authority is temporarily unavailable.")
        try:
            events = {}
            for event in self.events.read_all_authoritative():
                event_id = event.get("event_id")
                if not valid_id(event_id) or event_id in events:
                    raise ValueError("invalid or duplicate Event identity")
                events[event_id] = event
            return Found([_event_summary(events[event_id]) for event_id in event_ids])
        except EventStoreReadIntegrityError:
            code = "EventStoreReadIntegrityError"
        except (KeyError, ValueError, OverflowError):
            code = "EVENT_AUTHORITY_INCONSISTENT"
        return failure(FailureStatus.INTEGRITY_FAILURE, "EVENT", code,
                       "Associated Events could not be verified.")
