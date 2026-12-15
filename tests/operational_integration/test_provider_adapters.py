from __future__ import annotations

import asyncio

from operational_integration.delivery import (
    DeliveryCoordinator,
    DeliveryOutcome,
    Reconciliation,
)
from operational_integration.discord_chatops import ThreadSendSequencer
from operational_integration.provider_adapters import DiscordDeliveryAdapter
from operational_integration.store import AdapterStore, DeliverySpec, ExternalMapping
from product_contracts import Failure, FailureStatus, Found


def thread_mapping(incident_id="INC-1"):
    return ExternalMapping(
        {
            "incident_id": incident_id,
            "target": "DISCORD",
            "external_id": "thread-1",
            "display_id": "Incident INC-1",
            "url": None,
        },
        server_id="server-1",
        thread_id="thread-1",
    )


class FakeScope:
    def resolve_thread_incident(self, server_id, thread_id):
        if (server_id, thread_id) == ("server-1", "thread-1"):
            return Found("INC-1")
        return Failure(FailureStatus.NOT_FOUND, {
            "source": "TEST", "code": "SCOPE_MISS", "retry_disposition": None,
            "message": "synthetic", "field_path": None,
        })


class FakeProductReads:
    def __init__(self, status="IN_PROGRESS"):
        self.status = status

    def read_incident(self, incident_id):
        return Found({"incident_id": incident_id, "status": self.status})


class FakeOperations:
    def __init__(self, context=None, create_outcome=None):
        self.context = context or Found({
            "server_id": "server-1", "thread_id": "thread-1",
            "locked": False, "archived": False,
        })
        self.create_outcome = create_outcome
        self.deliveries = []
        self.reconciliations = []

    async def read_thread_context(self, server_id, thread_id):
        return self.context

    async def deliver_discord_action(self, record):
        self.deliveries.append(record.action)
        if record.action == "CREATE_THREAD":
            return self.create_outcome
        return DeliveryOutcome("DELIVERED", external_id="message-1")

    async def reconcile_discord_action(self, record):
        self.reconciliations.append(record.delivery_id)
        return Reconciliation("UNKNOWN")


def adapter(store, loop, operations, *, status="IN_PROGRESS", sequencer=None):
    return DiscordDeliveryAdapter(
        loop=loop,
        operations=operations,
        store=store,
        scope=FakeScope(),
        product_reads=FakeProductReads(status),
        sequencer=sequencer or ThreadSendSequencer(),
        server_id="server-1",
    )


def obligation(store, action, *, source="source-1"):
    return store.ensure_obligation(DeliverySpec(
        incident_id="INC-1",
        target="DISCORD",
        action=action,
        source_identity=source,
        payload={"server_id": "server-1", "channel_id": "channel-1", "incident_id": "INC-1"},
    ))


def test_create_thread_adopts_existing_mapping_without_duplicate_external_create(tmp_path):
    store = AdapterStore(tmp_path / "discord-adapter.sqlite3")
    try:
        assert isinstance(store.ensure_mapping(thread_mapping()), Found)
        notification = obligation(store, "CREATED_NOTIFICATION", source="incident:INC-1")
        store.claim(notification.delivery_id)
        store.complete(notification.delivery_id, external_id="starter-message-1")
        record = obligation(store, "CREATE_THREAD")
        operations = FakeOperations()
        coordinator = DeliveryCoordinator(store)

        async def run():
            return await asyncio.to_thread(
                coordinator.process,
                record.delivery_id,
                adapter(store, asyncio.get_running_loop(), operations),
            )

        result = asyncio.run(run())
        assert result.value["status"] == "DELIVERED"
        assert operations.deliveries == []
    finally:
        store.close()


def test_closed_incident_cannot_receive_thread_update(tmp_path):
    store = AdapterStore(tmp_path / "closed.sqlite3")
    try:
        store.ensure_mapping(thread_mapping())
        record = obligation(store, "THREAD_UPDATE")
        operations = FakeOperations()
        coordinator = DeliveryCoordinator(store)

        async def run():
            return await asyncio.to_thread(
                coordinator.process,
                record.delivery_id,
                adapter(store, asyncio.get_running_loop(), operations, status="CLOSED"),
            )

        result = asyncio.run(run())
        assert result.value["status"] == "FAILED"
        assert operations.deliveries == []
    finally:
        store.close()


def test_closing_summary_requires_closed_incident_and_runs_with_thread_sequence(tmp_path):
    store = AdapterStore(tmp_path / "closing.sqlite3")
    try:
        store.ensure_mapping(thread_mapping())
        record = obligation(store, "CLOSING_SUMMARY")
        operations = FakeOperations()
        coordinator = DeliveryCoordinator(store)
        shared = ThreadSendSequencer()

        async def run():
            return await asyncio.to_thread(
                coordinator.process,
                record.delivery_id,
                adapter(store, asyncio.get_running_loop(), operations, status="CLOSED", sequencer=shared),
            )

        result = asyncio.run(run())
        assert result.value["status"] == "DELIVERED"
        assert operations.deliveries == ["CLOSING_SUMMARY"]
    finally:
        store.close()


def test_already_locked_thread_satisfies_lock_step_without_replaying_action(tmp_path):
    store = AdapterStore(tmp_path / "locked.sqlite3")
    try:
        store.ensure_mapping(thread_mapping())
        record = obligation(store, "LOCK_THREAD")
        operations = FakeOperations(Found({
            "server_id": "server-1", "thread_id": "thread-1",
            "locked": True, "archived": False,
        }))
        coordinator = DeliveryCoordinator(store)

        async def run():
            return await asyncio.to_thread(
                coordinator.process,
                record.delivery_id,
                adapter(store, asyncio.get_running_loop(), operations, status="CLOSED"),
            )

        result = asyncio.run(run())
        assert result.value["status"] == "DELIVERED"
        assert operations.deliveries == []
    finally:
        store.close()
