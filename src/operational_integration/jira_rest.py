"""Jira Cloud REST v3 operations for the durable delivery coordinator.

This module is transport-injected: tests use an in-memory HTTP fake, while the
Host supplies its configured HTTP session. Importing it or constructing the
operations object does not read credentials or make network requests.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Protocol
from urllib.parse import quote

from .delivery import DeliveryOutcome, Reconciliation, _error
from .store import AdapterStore, DeliveryRecord


class JiraHttpResponse(Protocol):
    status_code: int
    headers: Any

    def json(self) -> Any: ...


class JiraHttpTransport(Protocol):
    def request(
        self, method: str, url: str, *, json: Any = None, params: Any = None, timeout: float
    ) -> JiraHttpResponse: ...


class JiraHttpError(RuntimeError):
    def __init__(self, response: JiraHttpResponse):
        self.response = response
        super().__init__(f"Jira returned HTTP {response.status_code}")


@dataclass(frozen=True, slots=True)
class JiraRestConfig:
    base_url: str
    project_key: str
    issue_type_id: str
    status_ids: dict[str, str]
    transition_ids: dict[str, str]
    request_timeout_seconds: float = 10.0

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,9}", self.project_key):
            raise ValueError("invalid Jira project key")
        if not self.base_url.startswith("https://"):
            raise ValueError("Jira Cloud base URL must use HTTPS")
        if not self.issue_type_id or self.request_timeout_seconds <= 0:
            raise ValueError("issue type and positive HTTP timeout are required")
        required = {"To Do", "In Progress", "Waiting for Review", "Done"}
        if not required.issubset(self.status_ids) or not required.issubset(self.transition_ids):
            raise ValueError("verified status and transition IDs are required for every Jira status")
        if any(not self.status_ids[name] or not self.transition_ids[name] for name in required):
            raise ValueError("status and transition IDs cannot be blank")


class JiraRestOperations:
    """Concrete v3 issue operations; no network is used until deliver/reconcile."""

    def __init__(self, *, config: JiraRestConfig, transport: JiraHttpTransport, store: AdapterStore):
        self.config = config
        self.transport = transport
        self.store = store
        self.base_url = config.base_url.rstrip("/")

    def deliver_jira_action(self, record: DeliveryRecord) -> DeliveryOutcome:
        if record.target != "JIRA":
            return self._failed("JIRA_TARGET_MISMATCH", "Jira received a non-Jira delivery", "NON_RETRYABLE")
        if record.action == "ENSURE_ISSUE":
            return self._ensure_issue(record)
        mapping = self.store.read_mapping(record.incident_id, "JIRA")
        if not hasattr(mapping, "value"):
            return self._failed("JIRA_MAPPING_UNAVAILABLE", "No confirmed Jira issue mapping is available")
        issue_key = mapping.value["external_id"]
        if record.action == "UPDATE_ISSUE_FIELDS":
            return self._update_fields(record, issue_key)
        if record.action == "TRANSITION_ISSUE":
            return self._transition(record, issue_key)
        return self._failed("JIRA_ACTION_UNSUPPORTED", "Jira action is not supported", "NON_RETRYABLE")

    def reconcile_jira_action(self, record: DeliveryRecord) -> Reconciliation:
        if record.target != "JIRA":
            return Reconciliation("AMBIGUOUS", error=_error("JIRA_TARGET_MISMATCH", "Jira received a non-Jira delivery"))
        if record.action == "ENSURE_ISSUE":
            try:
                matches = self._find_marked_issues(record)
            except Exception as exc:
                return Reconciliation(
                    "UNKNOWN",
                    error=_error("JIRA_CREATE_RECONCILIATION_UNAVAILABLE", f"{type(exc).__name__} while searching Jira"),
                )
            if len(matches) == 1:
                return self._matched_issue(record.incident_id, matches[0])
            if len(matches) > 1:
                return Reconciliation(
                    "AMBIGUOUS",
                    error=_error("JIRA_CREATE_MARKER_NOT_UNIQUE", "Multiple Jira issues match the stable Incident marker"),
                )
            # Jira search can lag recent writes. A single miss is not evidence
            # of absence, so keep the operation unknown and require repair.
            return Reconciliation(
                "UNKNOWN",
                error=_error("JIRA_CREATE_ABSENCE_UNPROVEN", "Jira marker search returned no issue; absence is not confirmed"),
            )

        mapping = self.store.read_mapping(record.incident_id, "JIRA")
        if not hasattr(mapping, "value"):
            return Reconciliation("UNKNOWN", error=_error("JIRA_MAPPING_UNAVAILABLE", "Jira primary mapping is unavailable"))
        issue_key = mapping.value["external_id"]
        try:
            issue = self._get_issue(issue_key, fields=["status", "assignee", "description"])
        except Exception as exc:
            return Reconciliation(
                "UNKNOWN",
                error=_error("JIRA_RECONCILIATION_UNAVAILABLE", f"{type(exc).__name__} while reading Jira issue"),
            )
        fields = issue.get("fields") or {}
        if record.action == "TRANSITION_ISSUE":
            target_id = self.config.status_ids.get(record.payload.get("target_status"))
            actual_id = str((fields.get("status") or {}).get("id", ""))
            if target_id and actual_id == target_id:
                return Reconciliation("MATCHED", external_id=issue_key)
            return Reconciliation(
                "UNKNOWN",
                error=_error("JIRA_TRANSITION_OUTCOME_UNCLEAR", "Current Jira status does not prove whether this transition occurred"),
            )
        if record.action == "UPDATE_ISSUE_FIELDS":
            actual_description = fields.get("description")
            retained_rca = self._retained_rca(actual_description) if record.payload.get("rca_observation") == "UNAVAILABLE" else None
            expected_description = self._description(record.payload, retained_rca=retained_rca)
            expected_assignee = record.payload.get("assignee_account_id")
            actual_assignee = (fields.get("assignee") or {}).get("accountId")
            if actual_description == expected_description and actual_assignee == expected_assignee:
                return Reconciliation("MATCHED", external_id=issue_key)
            return Reconciliation(
                "UNKNOWN",
                error=_error("JIRA_UPDATE_OUTCOME_UNCLEAR", "Current Jira fields do not prove whether this update occurred"),
            )
        return Reconciliation("UNKNOWN", error=_error("JIRA_ACTION_UNSUPPORTED", "Jira action is not supported"))

    def _ensure_issue(self, record: DeliveryRecord) -> DeliveryOutcome:
        try:
            matches = self._find_marked_issues(record)
        except Exception as exc:
            if isinstance(exc, JiraHttpError):
                if exc.response.status_code == 429:
                    return self._http_failure("JIRA_MARKER_SEARCH", exc.response)
                return self._failed(
                    f"JIRA_MARKER_SEARCH_HTTP_{exc.response.status_code}",
                    "Jira marker search failed before issue creation",
                    "RETRYABLE" if exc.response.status_code >= 500 else "NON_RETRYABLE",
                )
            return self._failed("JIRA_MARKER_SEARCH_UNAVAILABLE", f"{type(exc).__name__} while searching Jira", "RETRYABLE")
        if len(matches) == 1:
            match = self._matched_issue(record.incident_id, matches[0])
            return DeliveryOutcome("DELIVERED", external_id=match.external_id, mapping=match.mapping)
        if len(matches) > 1:
            return DeliveryOutcome(
                "OUTCOME_UNKNOWN",
                error=_error(
                    "JIRA_MARKER_NOT_UNIQUE",
                    "Multiple Jira issues match the stable Incident marker; manual mapping repair is required",
                ),
            )

        fields = record.payload
        body = {
            "fields": {
                "project": {"key": self.config.project_key},
                "issuetype": {"id": self.config.issue_type_id},
                "summary": str(fields["summary"])[:255],
                "labels": [str(fields["dedupe_marker"])],
                "description": self._description({
                    "incident_id": record.incident_id,
                    "domain_assignee": None,
                    "reviewer": None,
                    "dashboard_url": None,
                    "rca": None,
                }),
            }
        }
        try:
            response = self._request("POST", "/rest/api/3/issue", body=body)
        except Exception as exc:
            return DeliveryOutcome(
                "OUTCOME_UNKNOWN",
                error=_error("JIRA_CREATE_OUTCOME_UNKNOWN", f"{type(exc).__name__} during Jira issue creation"),
            )
        if response.status_code not in (200, 201):
            return self._http_failure("JIRA_CREATE", response)
        try:
            issue = response.json()
            if not issue.get("key"):
                raise ValueError("create response omitted issue key")
            matched = self._matched_issue(record.incident_id, issue)
        except Exception as exc:
            return DeliveryOutcome(
                "OUTCOME_UNKNOWN",
                error=_error("JIRA_CREATE_RESPONSE_INCOMPLETE", f"{type(exc).__name__} in Jira create response"),
            )
        return DeliveryOutcome("DELIVERED", external_id=matched.external_id, mapping=matched.mapping)

    def _update_fields(self, record: DeliveryRecord, issue_key: str) -> DeliveryOutcome:
        payload = record.payload
        if payload.get("domain_assignee") and not payload.get("assignee_account_id"):
            return self._failed(
                "JIRA_ASSIGNEE_ACCOUNT_ID_UNMAPPED",
                "Domain assignee has no verified Jira accountId mapping; issue was not updated",
                "REPAIR_REQUIRED",
            )
        retained_rca = None
        if payload.get("rca_observation") == "UNAVAILABLE":
            try:
                current = self._get_issue(issue_key, fields=["description"])
                retained_rca = self._retained_rca(current.get("fields", {}).get("description"))
            except Exception as exc:
                return self._failed(
                    "JIRA_CURRENT_DESCRIPTION_UNAVAILABLE",
                    f"{type(exc).__name__} while preserving the last confirmed RCA description",
                    "RETRYABLE",
                )
        body = {
            "fields": {
                "assignee": {"accountId": payload["assignee_account_id"]}
                if payload.get("assignee_account_id") else None,
                "description": self._description(payload, retained_rca=retained_rca),
            }
        }
        try:
            response = self._request("PUT", f"/rest/api/3/issue/{quote(issue_key, safe='')}", body=body)
        except Exception as exc:
            return DeliveryOutcome(
                "OUTCOME_UNKNOWN",
                error=_error("JIRA_UPDATE_OUTCOME_UNKNOWN", f"{type(exc).__name__} during Jira issue update"),
            )
        if response.status_code not in (200, 204):
            return self._http_failure("JIRA_UPDATE", response)
        return DeliveryOutcome("DELIVERED", external_id=issue_key)

    def _transition(self, record: DeliveryRecord, issue_key: str) -> DeliveryOutcome:
        status_name = record.payload.get("target_status")
        status_id = self.config.status_ids.get(status_name)
        transition_id = self.config.transition_ids.get(status_name)
        if not status_id or not transition_id:
            return self._failed("JIRA_TRANSITION_NOT_CONFIGURED", "Target Jira status or transition ID is not configured")
        try:
            issue = self._get_issue(issue_key, fields=["status"])
            current = str((issue.get("fields", {}).get("status") or {}).get("id", ""))
            if current == status_id:
                return DeliveryOutcome("DELIVERED", external_id=issue_key)
            transitions_response = self._request(
                "GET", f"/rest/api/3/issue/{quote(issue_key, safe='')}/transitions"
            )
        except Exception as exc:
            return self._failed(
                "JIRA_TRANSITION_PREFLIGHT_UNAVAILABLE",
                f"{type(exc).__name__} while checking Jira transition; no transition request was sent",
                "RETRYABLE",
            )
        if transitions_response.status_code != 200:
            return self._http_failure("JIRA_TRANSITIONS_READ", transitions_response)
        transitions = transitions_response.json().get("transitions", [])
        matching = [item for item in transitions if str(item.get("id")) == transition_id]
        if len(matching) != 1 or str((matching[0].get("to") or {}).get("id", "")) != status_id:
            return self._failed(
                "JIRA_TRANSITION_NOT_AVAILABLE",
                "Configured transition is not uniquely available to the Jira service account for the target status",
            )
        try:
            response = self._request(
                "POST",
                f"/rest/api/3/issue/{quote(issue_key, safe='')}/transitions",
                body={"transition": {"id": transition_id}},
            )
        except Exception as exc:
            return DeliveryOutcome(
                "OUTCOME_UNKNOWN",
                error=_error("JIRA_TRANSITION_OUTCOME_UNKNOWN", f"{type(exc).__name__} during Jira transition"),
            )
        if response.status_code not in (200, 204):
            return self._http_failure("JIRA_TRANSITION", response)
        return DeliveryOutcome("DELIVERED", external_id=issue_key)

    def _find_marked_issues(self, record: DeliveryRecord) -> list[dict[str, Any]]:
        marker = str(record.payload.get("dedupe_marker", ""))
        if not re.fullmatch(r"aiops-incident-[a-f0-9]{20}", marker):
            raise ValueError("invalid stable Jira dedupe marker")
        jql = f'project = "{self.config.project_key}" AND labels = "{marker}"'
        response = self._request(
            "POST",
            "/rest/api/3/search/jql",
            body={"jql": jql, "maxResults": 100, "fields": ["key", "id", "self"]},
        )
        if response.status_code != 200:
            raise JiraHttpError(response)
        result = response.json()
        issues = list(result.get("issues", []))
        token = result.get("nextPageToken")
        while token and len(issues) < 101:
            response = self._request(
                "POST",
                "/rest/api/3/search/jql",
                body={"jql": jql, "maxResults": 100, "nextPageToken": token, "fields": ["key", "id", "self"]},
            )
            if response.status_code != 200:
                raise JiraHttpError(response)
            result = response.json()
            issues.extend(result.get("issues", []))
            token = result.get("nextPageToken")
        return issues

    def _get_issue(self, issue_key: str, *, fields: list[str]) -> dict[str, Any]:
        response = self._request(
            "GET",
            f"/rest/api/3/issue/{quote(issue_key, safe='')}",
            params={"fields": ",".join(fields)},
        )
        if response.status_code != 200:
            raise RuntimeError(f"Jira issue read returned HTTP {response.status_code}")
        return response.json()

    def _request(self, method: str, path: str, *, body: Any = None, params: Any = None) -> JiraHttpResponse:
        url = self.base_url + path
        kwargs: dict[str, Any] = {"timeout": self.config.request_timeout_seconds}
        if body is not None:
            kwargs["json"] = body
        if params is not None:
            kwargs["params"] = params
        return self.transport.request(method, url, **kwargs)

    @staticmethod
    def _description(payload: dict[str, Any], *, retained_rca: list[str] | None = None) -> dict[str, Any]:
        incident_id = payload.get("incident_id", "unknown")
        rows = [
            f"Incident: {incident_id}",
            f"Domain assignee: {payload.get('domain_assignee') or 'Unassigned'}",
            f"Reviewer: {payload.get('reviewer') or 'Unassigned'}",
        ]
        if payload.get("dashboard_url"):
            rows.append(("Dashboard", str(payload["dashboard_url"])))
        observation = payload.get("rca_observation")
        if observation == "UNAVAILABLE":
            rows.extend(retained_rca or [])
        elif "rca" in payload:
            rca = payload.get("rca")
            rows.append(
                f"RCA Current: {rca.get('version_id')} — {rca.get('summary')} ({rca.get('freshness')})"
                if rca else "RCA Current: none confirmed"
            )
        content = []
        for row in rows:
            if isinstance(row, tuple) and row[0] == "Dashboard":
                content.append({
                    "type": "paragraph",
                    "content": [
                        {"type": "text", "text": "Dashboard: "},
                        {
                            "type": "text",
                            "text": row[1],
                            "marks": [{"type": "link", "attrs": {"href": row[1]}}],
                        },
                    ],
                })
            else:
                content.append({"type": "paragraph", "content": [{"type": "text", "text": str(row)}]})
        return {
            "type": "doc",
            "version": 1,
            "content": content,
        }

    @staticmethod
    def _retained_rca(description: Any) -> list[str]:
        if not isinstance(description, dict):
            return []
        retained: list[str] = []
        for block in description.get("content", []):
            if block.get("type") != "paragraph":
                continue
            text = "".join(
                child.get("text", "")
                for child in block.get("content", [])
                if child.get("type") == "text"
            )
            if text.startswith(("RCA Current:", "RCA:")):
                retained.append(text)
        return retained

    def _matched_issue(self, incident_id: str, issue: dict[str, Any]) -> Reconciliation:
        key = str(issue.get("key", ""))
        if not key:
            return Reconciliation("AMBIGUOUS", error=_error("JIRA_MATCH_MISSING_KEY", "Unique Jira result omitted issue key"))
        mapping = self._mapping(incident_id, issue)
        return Reconciliation("MATCHED", external_id=key, mapping=mapping)

    def _mapping(self, incident_id: str, issue: dict[str, Any]):
        from .store import ExternalMapping

        key = str(issue["key"])
        return ExternalMapping({
            "incident_id": incident_id,
            "target": "JIRA",
            "external_id": key,
            "display_id": key,
            "url": f"{self.base_url}/browse/{quote(key, safe='')}",
        })

    def _http_failure(self, operation: str, response: JiraHttpResponse) -> DeliveryOutcome:
        status = int(response.status_code)
        if status == 429:
            return DeliveryOutcome(
                "FAILED",
                error=_error(f"{operation}_RATE_LIMITED", "Jira rate limited the operation", "RETRYABLE"),
                retry_after=self._retry_after(response.headers),
            )
        if 400 <= status < 500:
            return self._failed(f"{operation}_HTTP_{status}", f"Jira rejected the operation (HTTP {status})", "NON_RETRYABLE")
        return DeliveryOutcome(
            "OUTCOME_UNKNOWN",
            error=_error(f"{operation}_HTTP_{status}_OUTCOME_UNKNOWN", "Jira server response does not prove whether the operation completed"),
        )

    @staticmethod
    def _retry_after(headers: Any) -> str | None:
        raw = headers.get("Retry-After") if headers else None
        if not raw:
            return None
        try:
            return (datetime.now(timezone.utc) + timedelta(seconds=max(0, float(raw)))).isoformat()
        except (TypeError, ValueError):
            try:
                value = parsedate_to_datetime(raw)
                if value.tzinfo is None:
                    value = value.replace(tzinfo=timezone.utc)
                return value.astimezone(timezone.utc).isoformat()
            except (TypeError, ValueError, OverflowError):
                return None

    @staticmethod
    def _failed(code: str, message: str, disposition: str = "REPAIR_REQUIRED") -> DeliveryOutcome:
        return DeliveryOutcome("FAILED", error=_error(code, message, disposition))
