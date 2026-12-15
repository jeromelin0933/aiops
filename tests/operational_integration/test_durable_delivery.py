from __future__ import annotations

from collections import deque

import pytest

from operational_integration.delivery import (
    DeliveryCoordinator,
    DeliveryOutcome,
    Reconciliation,
)
from operational_integration.inspect_store import inspect_delivery
from operational_integration.store import AdapterStore, DeliverySpec, ExternalMapping
from product_contracts import Failure, FailureStatus, Found


def error(code="TEMPORARY", disposition="RETRYABLE", message="synthetic retry"):
    return {
        "source": "FAKE_PROVIDER",
        "code": code,
        "retry_disposition": disposition,
        "message": message,
        "field_path": None,
    }


def spec(action="UPSERT_ISSUE", target="JIRA", source="projection:v1", payload=None):
    return DeliverySpec(
        incident_id="INC-1",
        target=target,
        action=action,
        source_identity=source,
        payload=payload or {"marker": "INC-1"},
    )


def thread_mapping(incident_id="INC-1", thread_id="thread-1", server_id="server-1"):
    return ExternalMapping(
        reference={
            "incident_id": incident_id,
            "target": "DISCORD",
            "external_id": thread_id,
            "display_id": "Incident INC-1",
            "url": None,
        },
        server_id=server_id,
        thread_id=thread_id,
    )


class FakeAdapter:
    def __init__(self, store, *deliveries, reconciliations=()):
        self.store = store
        self.deliveries = deque(deliveries)
        self.reconciliations = deque(reconciliations)
        self.deliver_calls = []
        self.reconcile_calls = []

    def deliver(self, record):
        persisted = self.store.get_record(record.delivery_id)
        assert persisted.status == "IN_FLIGHT"
        assert persisted.attempt_count == record.attempt_count
        self.deliver_calls.append(record.delivery_id)
        return self.deliveries.popleft()

    def reconcile(self, record):
        self.reconcile_calls.append(record.delivery_id)
        return self.reconciliations.popleft()


@pytest.fixture
def store(tmp_path):
    value = AdapterStore(tmp_path / "adapter.sqlite3")
    try:
        yield value
    finally:
        value.close()


def test_mapping_is_unique_by_incident_external_id_and_discord_reverse_scope(store):
    first = store.ensure_mapping(thread_mapping())
    assert isinstance(first, Found)
    assert store.resolve_thread_incident("server-1", "thread-1") == Found("INC-1")
    assert store.read_mapping("INC-1", "DISCORD") == first
    assert store.resolve_thread_incident("wrong-server", "thread-1").status == FailureStatus.NOT_FOUND

    conflict = store.ensure_mapping(thread_mapping("INC-2"))
    assert isinstance(conflict, Failure)
    assert conflict.status == FailureStatus.INTEGRITY_FAILURE
    assert store.read_mapping("INC-2", "DISCORD").status == FailureStatus.NOT_FOUND


def test_delivery_id_is_stable_and_mapping_absence_is_not_found(store):
    first = store.ensure_obligation(spec())
    again = store.ensure_obligation(spec())
    assert first.delivery_id == again.delivery_id
    assert first.delivery_id.startswith("dly-")
    assert store.read_mapping("INC-1", "JIRA").status == FailureStatus.NOT_FOUND
    state = store.read_delivery("INC-1", "JIRA")
    assert isinstance(state, Found)
    assert state.value["status"] == "PENDING"


def test_inflight_restart_becomes_unknown_without_resetting_attempts(tmp_path):
    path = tmp_path / "restart.sqlite3"
    first = AdapterStore(path)
    pending = first.ensure_obligation(spec(action="CREATE_ISSUE"))
    claimed = first.claim(pending.delivery_id, now="2026-12-13T01:00:00Z")
    assert claimed.status == "IN_FLIGHT" and claimed.attempt_count == 1
    first.close()

    reopened = AdapterStore(path)
    try:
        assert reopened.recover_inflight(now="2026-12-13T01:01:00Z") == 1
        state = reopened.read_delivery("INC-1", "JIRA")
        assert isinstance(state, Found)
        assert state.value["status"] == "OUTCOME_UNKNOWN"
        record = reopened.get_record(pending.delivery_id)
        assert record.attempt_count == 1
        assert record.status == "OUTCOME_UNKNOWN"
    finally:
        reopened.close()


def test_unknown_is_reconciled_before_any_retry_and_unique_match_commits_mapping(store):
    pending = store.ensure_obligation(spec(action="CREATE_THREAD", target="DISCORD"))
    adapter = FakeAdapter(
        store,
        DeliveryOutcome("OUTCOME_UNKNOWN", error=error("TIMEOUT", "REPAIR_REQUIRED")),
        reconciliations=(
            Reconciliation("MATCHED", external_id="thread-1", mapping=thread_mapping()),
        ),
    )
    coordinator = DeliveryCoordinator(store)
    first = coordinator.process(pending.delivery_id, adapter, now="2026-12-13T02:00:00Z")
    assert isinstance(first, Found) and first.value["status"] == "OUTCOME_UNKNOWN"
    assert adapter.reconcile_calls == []

    second = coordinator.process(pending.delivery_id, adapter, now="2026-12-13T02:01:00Z")
    assert isinstance(second, Found) and second.value["status"] == "DELIVERED"
    assert adapter.deliver_calls == [pending.delivery_id]
    assert adapter.reconcile_calls == [pending.delivery_id]
    assert store.resolve_thread_incident("server-1", "thread-1") == Found("INC-1")


def test_ambiguous_reconciliation_stays_unknown_and_does_not_blind_retry(store):
    pending = store.ensure_obligation(spec(action="CREATE_ISSUE"))
    adapter = FakeAdapter(
        store,
        DeliveryOutcome("OUTCOME_UNKNOWN", error=error("TIMEOUT", "REPAIR_REQUIRED")),
        reconciliations=(Reconciliation("AMBIGUOUS"),),
    )
    coordinator = DeliveryCoordinator(store)
    assert coordinator.process(pending.delivery_id, adapter).value["status"] == "OUTCOME_UNKNOWN"
    assert coordinator.process(pending.delivery_id, adapter).value["status"] == "OUTCOME_UNKNOWN"
    assert len(adapter.deliver_calls) == 1
    assert len(adapter.reconcile_calls) == 1


def test_confirmed_absence_allows_retry_only_after_reconciliation(store):
    pending = store.ensure_obligation(spec(action="CREATE_ISSUE"))
    adapter = FakeAdapter(
        store,
        DeliveryOutcome("OUTCOME_UNKNOWN", error=error("TIMEOUT", "REPAIR_REQUIRED")),
        DeliveryOutcome(
            "DELIVERED",
            external_id="PROJ-7",
            mapping=ExternalMapping({
                "incident_id": "INC-1", "target": "JIRA", "external_id": "PROJ-7",
                "display_id": "PROJ-7", "url": "https://jira.invalid/browse/PROJ-7",
            }),
        ),
        reconciliations=(Reconciliation("CONFIRMED_ABSENT"),),
    )
    coordinator = DeliveryCoordinator(store)
    first = coordinator.process(pending.delivery_id, adapter)
    second = coordinator.process(pending.delivery_id, adapter)
    assert first.value["status"] == "OUTCOME_UNKNOWN"
    assert second.value["status"] == "DELIVERED"
    assert len(adapter.reconcile_calls) == 1
    assert len(adapter.deliver_calls) == 2
    assert store.get_record(pending.delivery_id).attempt_count == 2


def test_retry_after_and_three_attempt_limit_survive_repeated_processing(store):
    pending = store.ensure_obligation(spec())
    adapter = FakeAdapter(
        store,
        DeliveryOutcome("FAILED", error=error(), retry_after="2026-12-13T03:00:10Z"),
        DeliveryOutcome("FAILED", error=error()),
        DeliveryOutcome("FAILED", error=error()),
        DeliveryOutcome("DELIVERED", external_id="PROJ-7"),
    )
    coordinator = DeliveryCoordinator(store)
    assert coordinator.process(pending.delivery_id, adapter, now="2026-12-13T03:00:00Z").value["status"] == "FAILED"
    assert coordinator.process(pending.delivery_id, adapter, now="2026-12-13T03:00:09Z").value["status"] == "FAILED"
    assert len(adapter.deliver_calls) == 1
    assert coordinator.process(pending.delivery_id, adapter, now="2026-12-13T03:00:10Z").value["status"] == "FAILED"
    assert coordinator.process(pending.delivery_id, adapter, now="2026-12-13T03:00:11Z").value["status"] == "FAILED"
    assert len(adapter.deliver_calls) == 3
    assert store.get_record(pending.delivery_id).attempt_count == 3
    assert store.start_retry_round(pending.delivery_id, "Jira owner confirmed safe manual retry").round_number == 2


def test_read_delivery_is_side_effect_free_and_scoped_reconcile_is_checked(store):
    pending = store.ensure_obligation(spec(action="CREATE_ISSUE"))
    adapter = FakeAdapter(store, reconciliations=(Reconciliation("CONFIRMED_ABSENT"),))
    coordinator = DeliveryCoordinator(store)
    assert isinstance(store.read_delivery("INC-1", "JIRA"), Found)
    assert adapter.reconcile_calls == []
    mismatch = coordinator.reconcile_delivery("INC-OTHER", "JIRA", pending.delivery_id, adapter)
    assert isinstance(mismatch, Failure) and mismatch.status == FailureStatus.NOT_FOUND
    assert adapter.reconcile_calls == []


def test_known_failure_error_text_is_bounded_and_redacts_common_secrets(store):
    pending = store.ensure_obligation(spec())
    store.claim(pending.delivery_id)
    record = store.record_failure(
        pending.delivery_id,
        error(message="Bearer abcdefghijklmnop token=supersecret " + ("x" * 900)),
    )
    assert "abcdefghijklmnop" not in record.error["message"]
    assert "supersecret" not in record.error["message"]
    assert len(record.error["message"]) <= 500


def test_known_failure_error_text_redacts_auth_headers_and_url_userinfo(store):
    pending = store.ensure_obligation(spec())
    store.claim(pending.delivery_id)
    record = store.record_failure(
        pending.delivery_id,
        error(message="Authorization: Basic dXNlcjpwYXNz https://user:password@example.invalid/path"),
    )
    assert "dXNlcjpwYXNz" not in record.error["message"]
    assert "user:password" not in record.error["message"]


def test_read_only_inspection_does_not_reconcile_or_modify_store(tmp_path):
    path = tmp_path / "inspect.sqlite3"
    writable = AdapterStore(path)
    pending = writable.ensure_obligation(spec())
    writable.close()
    before = path.read_bytes()

    readonly = AdapterStore(path, read_only=True)
    try:
        observed = inspect_delivery(readonly, "INC-1", "JIRA", pending.delivery_id)
        assert isinstance(observed, Found)
        assert observed.value["delivery"]["delivery_id"] == pending.delivery_id
        assert "payload" not in observed.value["delivery"]
        with pytest.raises(PermissionError):
            readonly.ensure_obligation(spec(source="new"))
    finally:
        readonly.close()
    assert path.read_bytes() == before


def test_read_only_inspection_does_not_create_missing_database(tmp_path):
    path = tmp_path / "absent.sqlite3"
    with pytest.raises(Exception):
        AdapterStore(path, read_only=True)
    assert not path.exists()
