from __future__ import annotations

from collections import deque

from operational_integration.jira_rest import JiraRestConfig, JiraRestOperations
from operational_integration.projection import ProjectionConfig, build_plan
from operational_integration.store import AdapterStore, DeliverySpec, ExternalMapping
from product_contracts import Found


PROJECTION_CONFIG = ProjectionConfig(
    jira_project_key="OPS", jira_issue_type_id="10001",
    dashboard_base_url="http://localhost:8501", dashboard_detail_path="/incidents/{incident_id}",
    discord_server_id="guild-1", discord_channel_id="channel-1",
    jira_account_ids={"engineer-a": "account-a"},
)


class Response:
    def __init__(self, status, value=None, headers=None):
        self.status_code = status
        self._value = value
        self.headers = headers or {}

    def json(self):
        return self._value


class FakeHttp:
    def __init__(self, *responses):
        self.responses = deque(responses)
        self.calls = []

    def request(self, method, url, *, json=None, params=None, timeout):
        self.calls.append((method, url, json, params, timeout))
        next_item = self.responses.popleft()
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


def jira_config():
    return JiraRestConfig(
        base_url="https://jira.example.test",
        project_key="OPS",
        issue_type_id="10001",
        status_ids={"To Do": "1", "In Progress": "2", "Waiting for Review": "3", "Done": "4"},
        transition_ids={"To Do": "11", "In Progress": "12", "Waiting for Review": "13", "Done": "14"},
    )


def jira_mapping():
    return ExternalMapping({
        "incident_id": "INC-1", "target": "JIRA", "external_id": "OPS-1",
        "display_id": "OPS-1", "url": "https://jira.example.test/browse/OPS-1",
    })


def planned_record(store, action="ENSURE_ISSUE", payload=None):
    spec = next(
        item.spec for item in build_plan(
            {
                "incident_id": "INC-1", "status": "IN_PROGRESS", "severity": "HIGH",
                "assignee": "engineer-a", "reviewer": "supervisor", "updated_at": "2026-12-13T09:00:00Z",
                "closed_at": None, "created_at": "2026-12-13T08:00:00Z", "event_ids": [],
                "correlated_events": Found([]), "anchor_event_id": None, "last_correlated_at": None,
                "timeline": [], "latest_resolution": None,
            },
            {
                "incident_id": "INC-1", "current": None, "freshness": None,
                "attempt_kind": None, "attempt_phase": None, "attempt_id": None,
                "attempt_error": None, "attempt_status": "UNAVAILABLE", "pending_publication": None,
                "history": [],
            },
            PROJECTION_CONFIG,
            rca_available=False,
        )
        if item.spec.action == action
    )
    if payload is not None:
        spec = DeliverySpec(spec.incident_id, spec.target, spec.action, spec.source_identity, payload)
    return store.ensure_obligation(spec)


def test_ensure_issue_uses_marker_and_persists_unique_mapping(tmp_path):
    store = AdapterStore(tmp_path / "jira.sqlite3")
    try:
        record = planned_record(store)
        http = FakeHttp(
            Response(200, {"issues": []}),
            Response(201, {"id": "10001", "key": "OPS-1"}),
        )
        operations = JiraRestOperations(config=jira_config(), transport=http, store=store)
        result = operations.deliver_jira_action(record)
        assert result.disposition == "DELIVERED"
        assert result.mapping.reference["external_id"] == "OPS-1"
        assert http.calls[0][0:2] == ("POST", "https://jira.example.test/rest/api/3/search/jql")
        create = http.calls[1][2]["fields"]
        assert create["labels"] == [record.payload["dedupe_marker"]]
        assert create["project"] == {"key": "OPS"}
        assert store.read_mapping("INC-1", "JIRA").status.value == "NOT_FOUND"
    finally:
        store.close()


def test_duplicate_marker_blocks_creation_and_unknown_search_miss_is_not_absence(tmp_path):
    store = AdapterStore(tmp_path / "jira.sqlite3")
    try:
        record = planned_record(store)
        http = FakeHttp(Response(200, {"issues": [{"key": "OPS-1"}, {"key": "OPS-2"}]}))
        operations = JiraRestOperations(config=jira_config(), transport=http, store=store)
        result = operations.deliver_jira_action(record)
        assert result.disposition == "OUTCOME_UNKNOWN"
        assert len(http.calls) == 1

        reconcile_http = FakeHttp(Response(200, {"issues": []}))
        reconciliation = JiraRestOperations(
            config=jira_config(), transport=reconcile_http, store=store
        ).reconcile_jira_action(record)
        assert reconciliation.disposition == "UNKNOWN"
        assert reconciliation.error["code"] == "JIRA_CREATE_ABSENCE_UNPROVEN"
    finally:
        store.close()


def test_update_uses_account_id_and_preserves_prior_rca_when_product_read_unavailable(tmp_path):
    store = AdapterStore(tmp_path / "jira.sqlite3")
    try:
        assert isinstance(store.ensure_mapping(jira_mapping()), Found)
        record = planned_record(store, "UPDATE_ISSUE_FIELDS")
        previous = {
            "type": "doc", "version": 1, "content": [
                {"type": "paragraph", "content": [{"type": "text", "text": "RCA Current: RCA-v3 — confirmed (STALE)"}]},
            ],
        }
        http = FakeHttp(Response(200, {"fields": {"description": previous}}), Response(204))
        operations = JiraRestOperations(config=jira_config(), transport=http, store=store)
        result = operations.deliver_jira_action(record)
        assert result.disposition == "DELIVERED"
        body = http.calls[1][2]["fields"]
        assert body["assignee"] == {"accountId": "account-a"}
        dashboard = next(
            block for block in body["description"]["content"]
            if block["content"][0].get("text") == "Dashboard: "
        )
        link = dashboard["content"][1]
        assert link["marks"] == [{"type": "link", "attrs": {"href": link["text"]}}]
        text = " ".join(
            child.get("text", "")
            for block in body["description"]["content"]
            for child in block.get("content", [])
        )
        assert "RCA Current: RCA-v3 — confirmed (STALE)" in text
    finally:
        store.close()


def test_unmapped_domain_assignee_blocks_jira_update_but_unassigned_is_explicit(tmp_path):
    store = AdapterStore(tmp_path / "jira-assignee.sqlite3")
    try:
        assert isinstance(store.ensure_mapping(jira_mapping()), Found)
        record = planned_record(store, "UPDATE_ISSUE_FIELDS")
        missing_map = dict(record.payload, assignee_account_id=None)
        missing_record = store.ensure_obligation(DeliverySpec(
            record.incident_id, record.target, record.action,
            record.source_identity + ":unmapped", missing_map,
        ))
        http = FakeHttp()
        blocked = JiraRestOperations(config=jira_config(), transport=http, store=store).deliver_jira_action(missing_record)
        assert blocked.disposition == "FAILED"
        assert blocked.error["code"] == "JIRA_ASSIGNEE_ACCOUNT_ID_UNMAPPED"
        assert http.calls == []

        unassigned = dict(record.payload, domain_assignee=None, assignee_account_id=None)
        unassigned_record = store.ensure_obligation(DeliverySpec(
            record.incident_id, record.target, record.action,
            record.source_identity + ":unassigned", unassigned,
        ))
        unassigned_http = FakeHttp(Response(200, {"fields": {"description": {"content": []}}}), Response(204))
        result = JiraRestOperations(
            config=jira_config(), transport=unassigned_http, store=store
        ).deliver_jira_action(unassigned_record)
        assert result.disposition == "DELIVERED"
        assert unassigned_http.calls[1][2]["fields"]["assignee"] is None
    finally:
        store.close()


def test_transition_checks_current_status_and_actual_available_transition(tmp_path):
    store = AdapterStore(tmp_path / "jira.sqlite3")
    try:
        assert isinstance(store.ensure_mapping(jira_mapping()), Found)
        record = planned_record(store, "TRANSITION_ISSUE")
        http = FakeHttp(
            Response(200, {"fields": {"status": {"id": "1"}}}),
            Response(200, {"transitions": [{"id": "12", "to": {"id": "2"}}]}),
            Response(204),
        )
        result = JiraRestOperations(config=jira_config(), transport=http, store=store).deliver_jira_action(record)
        assert result.disposition == "DELIVERED"
        assert [call[0] for call in http.calls] == ["GET", "GET", "POST"]
        assert http.calls[2][2] == {"transition": {"id": "12"}}
    finally:
        store.close()


def test_rate_limit_is_known_failure_and_server_error_is_unknown(tmp_path):
    store = AdapterStore(tmp_path / "jira.sqlite3")
    try:
        record = planned_record(store)
        rate_limited = JiraRestOperations(
            config=jira_config(),
            transport=FakeHttp(Response(429, {}, {"Retry-After": "2"})),
            store=store,
        ).deliver_jira_action(record)
        assert rate_limited.disposition == "FAILED"
        assert rate_limited.retry_after

        server_error = JiraRestOperations(
            config=jira_config(),
            transport=FakeHttp(Response(503, {})),
            store=store,
        )._http_failure("JIRA_CREATE", Response(503, {}))
        assert server_error.disposition == "OUTCOME_UNKNOWN"
    finally:
        store.close()
