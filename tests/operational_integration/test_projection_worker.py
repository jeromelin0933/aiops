from __future__ import annotations

from collections import deque

import pytest

from operational_integration.delivery import DeliveryOutcome, Reconciliation
from operational_integration.projection import JIRA_STATUS, ProjectionConfig, build_plan
from operational_integration.store import AdapterStore, ExternalMapping
from operational_integration.sync_worker import OperationalSyncWorker
from product_contracts import Failure, FailureStatus, Found


CONFIG = ProjectionConfig(
    jira_project_key="OPS",
    jira_issue_type_id="10001",
    dashboard_base_url="http://localhost:8501",
    dashboard_detail_path="/incidents/{incident_id}",
    discord_server_id="guild-1",
    discord_channel_id="channel-1",
    jira_account_ids={"engineer-a": "account-a", "supervisor": "account-s"},
)


def incident(
    status="IN_PROGRESS", incident_id="INC-1", closed_at=None,
    updated_at="2026-12-13T09:00:00+00:00",
):
    return {
        "incident_id": incident_id,
        "status": status,
        "severity": "HIGH",
        "assignee": "engineer-a",
        "reviewer": "supervisor",
        "created_at": "t0",
        "updated_at": updated_at,
        "closed_at": closed_at,
        "event_ids": ["event-1"],
        "correlated_events": Found([]),
        "anchor_event_id": "event-1",
        "last_correlated_at": "t0",
        "timeline": [],
        "latest_resolution": None,
        "jira": Failure(FailureStatus.NOT_FOUND, {
            "source": "PRODUCT", "code": "NOT_FOUND", "retry_disposition": None,
            "message": "synthetic", "field_path": None,
        }),
        "discord": Failure(FailureStatus.NOT_FOUND, {
            "source": "PRODUCT", "code": "NOT_FOUND", "retry_disposition": None,
            "message": "synthetic", "field_path": None,
        }),
        "jira_delivery": Failure(FailureStatus.NOT_FOUND, {
            "source": "PRODUCT", "code": "NOT_FOUND", "retry_disposition": None,
            "message": "synthetic", "field_path": None,
        }),
        "discord_delivery": Failure(FailureStatus.NOT_FOUND, {
            "source": "PRODUCT", "code": "NOT_FOUND", "retry_disposition": None,
            "message": "synthetic", "field_path": None,
        }),
    }


def current_rca(incident_id="INC-1", freshness="FRESH"):
    return {
        "incident_id": incident_id,
        "aggregate_id": "RCA-1",
        "current": {
            "version_id": "RCA-v1",
            "version_number": 1,
            "attempt_id": "attempt-1",
            "role": "CURRENT",
            "publication_operation_id": "publication-1",
            "publication_disposition": "APPLIED",
            "binding": {"incident_id": incident_id},
            "summary": "Confirmed synthetic summary",
        },
        "freshness": freshness,
        "material_evidence_revision_basis": "evidence-2",
        "attempt_kind": "INITIAL",
        "attempt_phase": "COMPLETED",
        "attempt_id": "attempt-1",
        "attempt_error": None,
        "attempt_status": "CONFIRMED",
        "pending_publication": None,
        "history": [],
    }


def failed_rca(kind="REFRESH"):
    result = current_rca(freshness="STALE")
    result.update({
        "attempt_kind": kind,
        "attempt_phase": "FAILED",
        "attempt_id": "attempt-failed",
        "attempt_error": {
            "source": "RCA", "code": "PROVIDER_UNAVAILABLE",
            "retry_disposition": "REPAIR_REQUIRED", "message": "synthetic unavailable",
            "field_path": None,
        },
        "attempt_status": "CONFIRMED",
    })
    return result


class FakeProduct:
    def __init__(self, mode="DEVELOPMENT_TEST", detail=None, rca=None, later_detail=None):
        self.mode = mode
        self.detail = detail or incident()
        self.rca = current_rca() if rca is None else rca
        self.later_detail = later_detail
        self.list_calls = []
        self.detail_calls = 0
        self.rca_calls = 0

    def health(self):
        if self.mode is None:
            return Failure(FailureStatus.UNAVAILABLE, {
                "source": "PRODUCT", "code": "HEALTH_UNAVAILABLE", "retry_disposition": None,
                "message": "synthetic", "field_path": None,
            })
        return Found({"ready": True, "data_mode": self.mode})

    def list_incidents(self, view):
        self.list_calls.append(view)
        return Found([self.detail, self.detail]) if view == "active" else Found([])

    def read_incident(self, incident_id):
        self.detail_calls += 1
        if self.later_detail is not None and self.detail_calls >= 3:
            return Found(self.later_detail)
        return Found(self.detail)

    def read_rca(self, incident_id):
        self.rca_calls += 1
        return self.rca if isinstance(self.rca, Failure) else Found(self.rca)


class FakeExternal:
    def __init__(self, store, target):
        self.store = store
        self.target = target
        self.calls = []

    def deliver(self, record):
        assert self.store.get_record(record.delivery_id).status == "IN_FLIGHT"
        self.calls.append(record.action)
        if record.action == "ENSURE_ISSUE":
            mapping = ExternalMapping({
                "incident_id": record.incident_id, "target": "JIRA", "external_id": "OPS-1",
                "display_id": "OPS-1", "url": "https://jira.invalid/browse/OPS-1",
            })
            return DeliveryOutcome("DELIVERED", external_id="OPS-1", mapping=mapping)
        if record.action == "CREATE_THREAD":
            mapping = ExternalMapping({
                "incident_id": record.incident_id, "target": "DISCORD", "external_id": "thread-1",
                "display_id": "Incident INC-1", "url": None,
            }, server_id="guild-1", thread_id="thread-1")
            return DeliveryOutcome("DELIVERED", external_id="thread-1", mapping=mapping)
        return DeliveryOutcome("DELIVERED", external_id=f"message-{len(self.calls)}")

    def reconcile(self, record):
        raise AssertionError("test did not expect reconciliation")


@pytest.fixture
def store(tmp_path):
    value = AdapterStore(tmp_path / "projection.sqlite3")
    try:
        yield value
    finally:
        value.close()


def test_status_map_and_assignee_dashboard_encoding():
    assert JIRA_STATUS == {
        "OPEN": "To Do", "ASSIGNED": "To Do", "IN_PROGRESS": "In Progress",
        "AWAITING_REVIEW": "Waiting for Review", "CLOSED": "Done",
    }
    planned = build_plan(incident(incident_id="INC/1"), current_rca("INC/1"), CONFIG)
    create = next(item.spec.payload for item in planned if item.spec.action == "ENSURE_ISSUE")
    fields = next(item.spec.payload for item in planned if item.spec.action == "UPDATE_ISSUE_FIELDS")
    transition = next(item.spec.payload for item in planned if item.spec.action == "TRANSITION_ISSUE")
    assert create["dedupe_marker"].startswith("aiops-incident-")
    assert transition["target_status"] == "In Progress"
    assert fields["assignee_account_id"] == "account-a"
    assert fields["reviewer"] == "supervisor"
    assert fields["dashboard_url"] == "http://localhost:8501/incidents/INC%2F1"
    assert fields["rca"]["version_id"] == "RCA-v1"


def test_unavailable_rca_does_not_issue_a_clear_or_replace_instruction():
    plan = build_plan(incident(), None, CONFIG, rca_available=False)
    fields = next(item.spec.payload for item in plan if item.spec.action == "UPDATE_ISSUE_FIELDS")
    assert fields["rca_observation"] == "UNAVAILABLE"
    assert "rca" not in fields


def test_unconfirmed_rca_phase_is_not_projected_and_refresh_failure_keeps_lkg():
    unobserved = current_rca()
    unobserved.update({"attempt_status": "UNAVAILABLE", "attempt_phase": "GENERATING"})
    plan = build_plan(incident(), unobserved, CONFIG)
    updates = [p.spec for p in plan if p.spec.action == "THREAD_UPDATE"]
    assert len(updates) == 1
    assert updates[0].source_identity == "publication:publication-1"
    assert "GENERATING" not in updates[0].source_identity

    failed = build_plan(incident(), failed_rca(), CONFIG)
    update = next(p.spec for p in failed if p.spec.action == "THREAD_UPDATE")
    assert update.source_identity == "attempt:attempt-failed:REFRESH:FAILED"
    assert "RCA refresh failed" in update.payload["content"]
    assert "RCA-v1" in update.payload["content"]
    assert "STALE" in update.payload["content"]


def test_closed_plan_orders_summary_before_lock_archive_and_never_reopens():
    plan = build_plan(incident("CLOSED", closed_at="t-close"), current_rca(), CONFIG)
    actions = [item.spec.action for item in plan]
    assert actions.index("CLOSING_SUMMARY") < actions.index("LOCK_THREAD")
    assert actions.index("LOCK_THREAD") < actions.index("ARCHIVE_THREAD")
    closing = next(item.spec for item in plan if item.spec.action == "CLOSING_SUMMARY")
    assert closing.payload["status"] == "CLOSED"
    assert not any(item.spec.action == "REOPEN_THREAD" for item in plan)


def test_worker_deduplicates_list_discovery_and_dispatches_only_in_development_test(store):
    product = FakeProduct()
    jira, discord = FakeExternal(store, "JIRA"), FakeExternal(store, "DISCORD")
    worker = OperationalSyncWorker(
        product=product,
        store=store,
        config=CONFIG,
        adapters={"JIRA": jira, "DISCORD": discord},
        allow_development_dispatch=True,
    )
    result = worker.run_once()
    assert isinstance(result, Found)
    assert result.value.incidents_seen == 1
    assert result.value.deliveries_confirmed == 6
    assert jira.calls == ["ENSURE_ISSUE", "UPDATE_ISSUE_FIELDS", "TRANSITION_ISSUE"]
    assert discord.calls == ["CREATED_NOTIFICATION", "CREATE_THREAD", "THREAD_UPDATE"]
    assert store.read_mapping("INC-1", "JIRA").value["external_id"] == "OPS-1"
    assert store.resolve_thread_incident("guild-1", "thread-1") == Found("INC-1")


def test_status_refresh_does_not_recreate_initial_discord_notification(store):
    product = FakeProduct()
    jira, discord = FakeExternal(store, "JIRA"), FakeExternal(store, "DISCORD")
    worker = OperationalSyncWorker(
        product=product,
        store=store,
        config=CONFIG,
        adapters={"JIRA": jira, "DISCORD": discord},
        allow_development_dispatch=True,
    )
    first = worker.run_once()
    assert isinstance(first, Found)
    product.detail = incident("AWAITING_REVIEW", updated_at="2026-12-13T10:00:00+00:00")
    second = worker.run_once()
    assert isinstance(second, Found)
    assert second.value.errors == []
    assert discord.calls == ["CREATED_NOTIFICATION", "CREATE_THREAD", "THREAD_UPDATE"]
    notification = store.find_delivery("INC-1", "DISCORD", "CREATED_NOTIFICATION", "incident:INC-1")
    assert notification.status == "DELIVERED"


def test_recorded_offline_and_unknown_health_do_not_scan_or_dispatch(store):
    for mode in ("RECORDED_OFFLINE", None):
        product = FakeProduct(mode=mode)
        jira, discord = FakeExternal(store, "JIRA"), FakeExternal(store, "DISCORD")
        result = OperationalSyncWorker(
            product=product,
            store=store,
            config=CONFIG,
            adapters={"JIRA": jira, "DISCORD": discord},
        ).run_once()
        assert isinstance(result, Found)
        assert product.list_calls == []
        assert jira.calls == discord.calls == []
        assert store.count("delivery_obligations") == 0


def test_live_product_is_planned_but_not_dispatched_without_explicit_composition(store):
    product = FakeProduct(mode="LIVE_PRODUCT")
    jira, discord = FakeExternal(store, "JIRA"), FakeExternal(store, "DISCORD")
    result = OperationalSyncWorker(
        product=product,
        store=store,
        config=CONFIG,
        adapters={"JIRA": jira, "DISCORD": discord},
    ).run_once()
    assert isinstance(result, Found)
    assert result.value.obligations_created_or_found >= 2
    assert result.value.deliveries_attempted == 0
    assert jira.calls == discord.calls == []


def test_development_test_is_also_held_without_explicit_isolated_composition(store):
    product = FakeProduct(mode="DEVELOPMENT_TEST")
    jira, discord = FakeExternal(store, "JIRA"), FakeExternal(store, "DISCORD")
    result = OperationalSyncWorker(
        product=product,
        store=store,
        config=CONFIG,
        adapters={"JIRA": jira, "DISCORD": discord},
    ).run_once()
    assert isinstance(result, Found)
    assert result.value.obligations_created_or_found > 0
    assert result.value.deliveries_attempted == 0
    assert jira.calls == discord.calls == []


def test_host_mode_mismatch_does_not_scan_or_create_delivery_obligations(store):
    product = FakeProduct(mode="LIVE_PRODUCT")
    jira, discord = FakeExternal(store, "JIRA"), FakeExternal(store, "DISCORD")
    result = OperationalSyncWorker(
        product=product,
        store=store,
        config=CONFIG,
        adapters={"JIRA": jira, "DISCORD": discord},
        allow_live_dispatch=True,
        expected_data_mode="DEVELOPMENT_TEST",
    ).run_once()
    assert isinstance(result, Found)
    assert product.list_calls == []
    assert result.value.deliveries_attempted == 0
    assert store.count("delivery_obligations") == 0
    assert jira.calls == discord.calls == []


def test_stale_or_regressive_product_status_cannot_move_projection_backwards(store):
    assert store.accept_status_observation("INC-1", "CLOSED", "2026-12-13T10:00:00+00:00")
    product = FakeProduct(detail=incident("IN_PROGRESS", updated_at="2026-12-13T09:00:00+00:00"))
    jira, discord = FakeExternal(store, "JIRA"), FakeExternal(store, "DISCORD")
    result = OperationalSyncWorker(
        product=product,
        store=store,
        config=CONFIG,
        adapters={"JIRA": jira, "DISCORD": discord},
    ).run_once()
    assert isinstance(result, Found)
    assert result.value.deliveries_attempted == 0
    assert jira.calls == discord.calls == []
    assert any("older or regressive" in reason for reason in result.value.skipped)


def test_status_monotonicity_checkpoint_survives_store_restart(tmp_path):
    path = tmp_path / "projection-checkpoint.sqlite3"
    first = AdapterStore(path)
    assert first.accept_status_observation("INC-1", "CLOSED", "2026-12-13T10:00:00+00:00")
    first.close()

    reopened = AdapterStore(path)
    try:
        assert not reopened.accept_status_observation(
            "INC-1", "IN_PROGRESS", "2026-12-13T09:00:00+00:00"
        )
    finally:
        reopened.close()


def test_worker_startup_recovers_inflight_and_reconciles_before_replay(tmp_path):
    path = tmp_path / "worker-restart.sqlite3"
    first_store = AdapterStore(path)
    jira_ensure = next(
        item.spec for item in build_plan(incident(), current_rca(), CONFIG)
        if item.spec.target == "JIRA" and item.spec.action == "ENSURE_ISSUE"
    )
    interrupted = first_store.ensure_obligation(jira_ensure)
    first_store.claim(interrupted.delivery_id)
    first_store.close()

    store = AdapterStore(path)
    product = FakeProduct()

    class ReconcileUniqueJira(FakeExternal):
        def __init__(self, adapter_store):
            super().__init__(adapter_store, "JIRA")
            self.reconcile_calls = []

        def reconcile(self, record):
            self.reconcile_calls.append(record.delivery_id)
            mapping = ExternalMapping({
                "incident_id": record.incident_id, "target": "JIRA", "external_id": "OPS-1",
                "display_id": "OPS-1", "url": "https://jira.invalid/browse/OPS-1",
            })
            return Reconciliation("MATCHED", external_id="OPS-1", mapping=mapping)

    jira, discord = ReconcileUniqueJira(store), FakeExternal(store, "DISCORD")
    try:
        worker = OperationalSyncWorker(
            product=product,
            store=store,
            config=CONFIG,
            adapters={"JIRA": jira, "DISCORD": discord},
            allow_development_dispatch=True,
        )
        assert worker.recovered_inflight_count == 1
        assert store.get_record(interrupted.delivery_id).status == "OUTCOME_UNKNOWN"
        result = worker.run_once()
        assert isinstance(result, Found)
        assert store.get_record(interrupted.delivery_id).status == "DELIVERED"
        assert jira.reconcile_calls == [interrupted.delivery_id]
        assert interrupted.delivery_id not in jira.calls
    finally:
        store.close()
