"""Pure projection from authoritative Product reads to adapter obligations."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from product_contracts import IncidentDetail, RcaOverview

from .store import DeliverySpec


JIRA_STATUS = {
    "OPEN": "To Do",
    "ASSIGNED": "To Do",
    "IN_PROGRESS": "In Progress",
    "AWAITING_REVIEW": "Waiting for Review",
    "CLOSED": "Done",
}


@dataclass(frozen=True, slots=True)
class ProjectionConfig:
    jira_project_key: str
    jira_issue_type_id: str
    dashboard_base_url: str
    dashboard_detail_path: str
    discord_server_id: str
    discord_channel_id: str
    jira_account_ids: dict[str, str]


@dataclass(frozen=True, slots=True)
class PlannedDelivery:
    spec: DeliverySpec
    depends_on: str | None = None


def dashboard_url(config: ProjectionConfig, incident_id: str) -> str | None:
    base = config.dashboard_base_url.rstrip("/")
    path = config.dashboard_detail_path
    if not base or not path.startswith("/") or "{incident_id}" not in path:
        return None
    safe_id = quote(incident_id, safe="")
    return base + path.replace("{incident_id}", safe_id)


def _digest(value: Any) -> str:
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _confirmed_rca(incident_id: str, rca: RcaOverview | None) -> dict[str, Any]:
    if not rca or rca.get("incident_id") != incident_id:
        return {
            "current": None,
            "freshness": None,
            "attempt": None,
        }
    current = rca.get("current")
    valid_current = bool(
        current
        and current.get("role") == "CURRENT"
        and current.get("publication_disposition") == "APPLIED"
        and current.get("binding", {}).get("incident_id") == incident_id
    )
    current_projection = None
    if valid_current and current:
        current_projection = {
            "version_id": current.get("version_id"),
            "summary": current.get("summary"),
            "freshness": rca.get("freshness"),
            "publication_operation_id": current.get("publication_operation_id"),
        }

    attempt = None
    if (
        rca.get("attempt_status") == "CONFIRMED"
        and rca.get("attempt_id")
        and rca.get("attempt_kind") in ("INITIAL", "REFRESH")
        and rca.get("attempt_phase") in ("GENERATING", "FAILED")
    ):
        error = rca.get("attempt_error") if rca.get("attempt_phase") == "FAILED" else None
        attempt = {
            "attempt_id": rca["attempt_id"],
            "kind": rca["attempt_kind"],
            "phase": rca["attempt_phase"],
            "error_source": error.get("source") if error else None,
            "error_code": error.get("code") if error else None,
        }
    return {
        "current": current_projection,
        "freshness": rca.get("freshness") if current_projection else None,
        "attempt": attempt,
    }


def _incident_facts(incident: IncidentDetail) -> dict[str, Any]:
    return {
        "incident_id": incident["incident_id"],
        "status": incident["status"],
        "severity": incident["severity"],
        "assignee": incident["assignee"],
        "reviewer": incident["reviewer"],
        "updated_at": incident["updated_at"],
        "closed_at": incident["closed_at"],
    }


def _discord_update_text(rca: dict[str, Any]) -> tuple[str, str] | None:
    attempt = rca["attempt"]
    current = rca["current"]
    if attempt:
        kind = "Initial" if attempt["kind"] == "INITIAL" else "Refresh"
        if attempt["phase"] == "GENERATING":
            return (
                f"RCA {kind.lower()} is generating (attempt {attempt['attempt_id']}).",
                f"attempt:{attempt['attempt_id']}:{attempt['kind']}:GENERATING",
            )
        safe_error = ": ".join(
            part for part in (attempt["error_source"], attempt["error_code"]) if part
        )
        message = f"RCA {kind.lower()} failed (attempt {attempt['attempt_id']})."
        if safe_error:
            message += f" {safe_error}"
        if current:
            message += (
                f" Last confirmed Current remains {current['version_id']}"
                f" ({rca['freshness'] or 'freshness unavailable'})."
            )
        return message, f"attempt:{attempt['attempt_id']}:{attempt['kind']}:FAILED"
    if current and current.get("publication_operation_id"):
        message = (
            f"RCA Current {current['version_id']} was published by "
            f"{current['publication_operation_id']} ({current['freshness'] or 'freshness unavailable'})."
        )
        return message, f"publication:{current['publication_operation_id']}"
    return None


def build_plan(
    incident: IncidentDetail,
    rca_overview: RcaOverview | None,
    config: ProjectionConfig,
    *,
    rca_available: bool = True,
) -> list[PlannedDelivery]:
    """Build idempotent commands using only the current Product Service facts.

    Caller must reread the Product projection immediately before dispatch. The
    planner never infers unobserved RCA phases or mutates Domain lifecycle.
    """
    incident_id = incident["incident_id"]
    facts = _incident_facts(incident)
    rca = _confirmed_rca(incident_id, rca_overview if rca_available else None)
    link = dashboard_url(config, incident_id)
    account_id = config.jira_account_ids.get(incident["assignee"] or "")

    jira_create_payload = {
        "project_key": config.jira_project_key,
        "issue_type_id": config.jira_issue_type_id,
        "incident_id": incident_id,
        "summary": f"[{incident['severity']}] Incident {incident_id}",
        "dedupe_marker": "aiops-incident-" + _digest(incident_id)[:20],
    }
    jira_fields_payload = {
        "incident_id": incident_id,
        "domain_assignee": incident["assignee"],
        "assignee_account_id": account_id,
        "reviewer": incident["reviewer"],
        "dashboard_url": link,
        "rca_observation": "CONFIRMED" if rca_available else "UNAVAILABLE",
        "facts": facts,
    }
    # An unavailable Product read is not evidence that the previous Jira RCA
    # should be cleared. Concrete Jira operations must treat an omitted field
    # as no-op; only confirmed reads may update the RCA projection.
    if rca_available:
        jira_fields_payload["rca"] = rca["current"]
    plan = [
        PlannedDelivery(
            DeliverySpec(
                incident_id=incident_id,
                target="JIRA",
                action="ENSURE_ISSUE",
                source_identity=f"incident:{incident_id}",
                payload=jira_create_payload,
            )
        ),
        PlannedDelivery(
            DeliverySpec(
                incident_id=incident_id,
                target="JIRA",
                action="UPDATE_ISSUE_FIELDS",
                source_identity="fields:" + _digest(jira_fields_payload),
                payload=jira_fields_payload,
            ),
            depends_on=f"issue:{incident_id}",
        ),
        PlannedDelivery(
            DeliverySpec(
                incident_id=incident_id,
                target="JIRA",
                action="TRANSITION_ISSUE",
                source_identity=f"status:{incident['status']}:{incident['updated_at']}",
                payload={
                    "incident_id": incident_id,
                    "domain_status": incident["status"],
                    "target_status": JIRA_STATUS[incident["status"]],
                },
            ),
            depends_on=f"issue:{incident_id}",
        ),
    ]

    notification_source = f"incident:{incident_id}"
    notification = DeliverySpec(
        incident_id=incident_id,
        target="DISCORD",
        action="CREATED_NOTIFICATION",
        source_identity=notification_source,
        payload={
            "server_id": config.discord_server_id,
            "channel_id": config.discord_channel_id,
            "incident_id": incident_id,
            "content": f"Incident {incident_id} created.",
        },
    )
    plan.append(PlannedDelivery(notification))

    thread_payload = {
        "server_id": config.discord_server_id,
        "channel_id": config.discord_channel_id,
        "incident_id": incident_id,
        "name": f"Incident {incident_id}"[:100],
        "auto_archive_duration": 10080,
    }
    create = DeliverySpec(
        incident_id=incident_id,
        target="DISCORD",
        action="CREATE_THREAD",
        source_identity=f"incident:{incident_id}",
        payload=thread_payload,
    )
    plan.append(
        PlannedDelivery(create, depends_on=f"notification:{notification_source}")
    )

    update = None if incident["status"] == "CLOSED" else _discord_update_text(rca)
    if update:
        content, source_identity = update
        plan.append(
            PlannedDelivery(
                DeliverySpec(
                    incident_id=incident_id,
                    target="DISCORD",
                    action="THREAD_UPDATE",
                    source_identity=source_identity,
                    payload={
                        "incident_id": incident_id,
                        "server_id": config.discord_server_id,
                        "content": content,
                        "rca_current": rca["current"],
                        "attempt": rca["attempt"],
                    },
                ),
                depends_on=create.source_identity,
            )
        )

    if incident["status"] == "CLOSED":
        closed_identity = f"closed:{incident['closed_at'] or incident_id}"
        summary = DeliverySpec(
            incident_id=incident_id,
            target="DISCORD",
            action="CLOSING_SUMMARY",
            source_identity=closed_identity,
            payload={
                "incident_id": incident_id,
                "closed_at": incident["closed_at"],
                "severity": incident["severity"],
                "status": "CLOSED",
                "assignee": incident["assignee"],
                "reviewer": incident["reviewer"],
                "latest_resolution": incident["latest_resolution"],
                "rca_current": rca["current"],
                "rca_freshness": rca["freshness"],
                "rca_observation": "CONFIRMED" if rca_available else "UNAVAILABLE",
            },
        )
        plan.append(PlannedDelivery(summary, depends_on=create.source_identity))
        plan.append(
            PlannedDelivery(
                DeliverySpec(
                    incident_id=incident_id,
                    target="DISCORD",
                    action="LOCK_THREAD",
                    source_identity=closed_identity,
                    payload={"incident_id": incident_id, "server_id": config.discord_server_id},
                ),
                depends_on=f"summary:{closed_identity}",
            )
        )
        plan.append(
            PlannedDelivery(
                DeliverySpec(
                    incident_id=incident_id,
                    target="DISCORD",
                    action="ARCHIVE_THREAD",
                    source_identity=closed_identity,
                    payload={"incident_id": incident_id, "server_id": config.discord_server_id},
                ),
                depends_on=f"lock:{closed_identity}",
            )
        )
    return plan
