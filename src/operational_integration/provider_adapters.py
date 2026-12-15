"""Provider operations and guarded Host adapters.

`jira_rest.JiraRestOperations` and `discord_rest.DiscordRestOperations` provide
the service semantics. Host composition injects their authorized HTTP
transports; no client is started here. The Discord wrapper preserves the one
Host-owned Bot identity and validates scope/lifecycle before each Thread send.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from typing import Protocol

from product_contracts import (
    Failure,
    FailureStatus,
    Found,
    ProductReads,
    Result,
    SourceError,
    ThreadContext,
)

from .delivery import DeliveryOutcome, ExternalActionAdapter, Reconciliation, _error
from .store import AdapterStore, DeliveryRecord, ExternalMapping


class JiraOperations(Protocol):
    def deliver_jira_action(self, record: DeliveryRecord) -> DeliveryOutcome: ...
    def reconcile_jira_action(self, record: DeliveryRecord) -> Reconciliation: ...


class DiscordOperations(Protocol):
    async def read_thread_context(self, server_id: str, thread_id: str) -> Result[ThreadContext]: ...
    async def deliver_discord_action(self, record: DeliveryRecord) -> DeliveryOutcome: ...
    async def reconcile_discord_action(self, record: DeliveryRecord) -> Reconciliation: ...


def _known_failure(code: str, message: str, disposition="NON_RETRYABLE") -> DeliveryOutcome:
    return DeliveryOutcome(
        "FAILED",
        error={
            "source": "DISCORD_GUARD",
            "code": code,
            "retry_disposition": disposition,
            "message": message,
            "field_path": None,
        },
    )


class JiraDeliveryAdapter:
    """Action boundary for a verified Jira API client; it never changes Domain."""

    def __init__(self, operations: JiraOperations) -> None:
        self.operations = operations

    def deliver(self, record: DeliveryRecord) -> DeliveryOutcome:
        if record.target != "JIRA":
            return _known_failure("JIRA_TARGET_MISMATCH", "Jira adapter received a non-Jira obligation")
        return self.operations.deliver_jira_action(record)

    def reconcile(self, record: DeliveryRecord) -> Reconciliation:
        if record.target != "JIRA":
            return Reconciliation("AMBIGUOUS", error=_error("JIRA_TARGET_MISMATCH", "Jira adapter received a non-Jira obligation"))
        return self.operations.reconcile_jira_action(record)


class DiscordDeliveryAdapter:
    """Bridges an async Discord operation client into the durable coordinator.

    `deliver` is called by the background delivery worker, never the event
    loop. Every mapped-thread action is serialized with the same
    ThreadSendSequencer used by DiscordChatOpsClient. CHATOPS_REPLY is already
    inside that sequence when dispatched by DurableReplyDispatcher.
    """

    _CLOSING_ACTIONS = {"CLOSING_SUMMARY", "LOCK_THREAD", "ARCHIVE_THREAD"}

    def __init__(
        self,
        *,
        loop: asyncio.AbstractEventLoop,
        operations: DiscordOperations,
        store: AdapterStore,
        scope,
        product_reads: ProductReads,
        sequencer,
        server_id: str,
    ) -> None:
        self.loop = loop
        self.operations = operations
        self.store = store
        self.scope = scope
        self.product_reads = product_reads
        self.sequencer = sequencer
        self.server_id = server_id

    def deliver(self, record: DeliveryRecord) -> DeliveryOutcome:
        if record.target != "DISCORD":
            return _known_failure("DISCORD_TARGET_MISMATCH", "Discord adapter received a non-Discord obligation")
        try:
            future: Future[DeliveryOutcome] = asyncio.run_coroutine_threadsafe(
                self._deliver_on_loop(record), self.loop
            )
            return future.result()
        except Exception as exc:
            return DeliveryOutcome(
                "OUTCOME_UNKNOWN",
                error=_error(
                    "DISCORD_ADAPTER_OUTCOME_UNKNOWN",
                    f"{type(exc).__name__} during Discord dispatch; reconcile before retry",
                ),
            )

    async def _deliver_on_loop(self, record: DeliveryRecord) -> DeliveryOutcome:
        if record.action in ("CREATED_NOTIFICATION", "CREATE_THREAD"):
            if record.payload.get("server_id") != self.server_id:
                return _known_failure("DISCORD_SERVER_MISMATCH", "Bootstrap action does not target the configured Server", "REPAIR_REQUIRED")
            if record.action == "CREATE_THREAD":
                notification = self.store.find_delivery(
                    record.incident_id,
                    "DISCORD",
                    "CREATED_NOTIFICATION",
                    f"incident:{record.incident_id}",
                )
                if not notification or notification.status != "DELIVERED":
                    return _known_failure("DISCORD_THREAD_WITHOUT_NOTIFICATION", "Thread creation waits for a confirmed channel notification")
            existing = self.store.read_thread_mapping(record.incident_id)
            if record.action == "CREATE_THREAD" and isinstance(existing, Found):
                if existing.value.server_id != self.server_id:
                    return _known_failure("DISCORD_EXISTING_THREAD_SERVER_MISMATCH", "Existing Incident Thread belongs to a different Server", "REPAIR_REQUIRED")
                return DeliveryOutcome(
                    "DELIVERED",
                    external_id=existing.value.thread_id,
                    mapping=existing.value,
                )
            if record.action == "CREATE_THREAD" and existing.status != FailureStatus.NOT_FOUND:
                return _known_failure("DISCORD_THREAD_MAPPING_UNAVAILABLE", "Cannot confirm whether a primary Thread mapping already exists", "REPAIR_REQUIRED")
            incident = await asyncio.to_thread(
                self.product_reads.read_incident, record.incident_id
            )
            if isinstance(incident, Failure) or incident.value["incident_id"] != record.incident_id:
                return _known_failure("DISCORD_BOOTSTRAP_INCIDENT_UNAVAILABLE", "Authoritative Incident could not be confirmed", "REPAIR_REQUIRED")
            return await self.operations.deliver_discord_action(record)

        mapping_result = self.store.read_thread_mapping(record.incident_id)
        if isinstance(mapping_result, Failure):
            return _known_failure("DISCORD_THREAD_MAPPING_UNAVAILABLE", "No confirmed Discord thread mapping is available", "REPAIR_REQUIRED")
        thread_mapping = mapping_result.value
        server_id = thread_mapping.server_id
        thread_id = thread_mapping.thread_id
        if server_id is None or thread_id is None:
            return _known_failure("DISCORD_THREAD_MAPPING_INCOMPLETE", "Thread identity is incomplete", "REPAIR_REQUIRED")
        if server_id != self.server_id:
            return _known_failure("DISCORD_SERVER_MISMATCH", "Thread mapping does not belong to configured Server", "REPAIR_REQUIRED")

        async def guarded_delivery() -> DeliveryOutcome:
            scope = await asyncio.to_thread(
                self.scope.resolve_thread_incident, server_id, thread_id
            )
            if isinstance(scope, Failure) or scope.value != record.incident_id:
                return _known_failure("DISCORD_SCOPE_MISMATCH", "Thread no longer resolves to the delivery Incident", "REPAIR_REQUIRED")
            incident = await asyncio.to_thread(
                self.product_reads.read_incident, record.incident_id
            )
            if isinstance(incident, Failure) or incident.value["incident_id"] != record.incident_id:
                return _known_failure("DISCORD_INCIDENT_UNAVAILABLE", "Authoritative Incident could not be confirmed", "REPAIR_REQUIRED")
            is_closing = record.action in self._CLOSING_ACTIONS
            if is_closing and incident.value["status"] != "CLOSED":
                return _known_failure("DISCORD_CLOSE_NOT_AUTHORIZED", "Only a formally CLOSED Incident can close its Thread", "REPAIR_REQUIRED")
            if not is_closing and incident.value["status"] == "CLOSED":
                return _known_failure("DISCORD_INCIDENT_CLOSED", "No non-closing delivery is allowed after Incident closure", "NON_RETRYABLE")

            context = await self.operations.read_thread_context(server_id, thread_id)
            if isinstance(context, Failure):
                return _known_failure("DISCORD_THREAD_CONTEXT_UNAVAILABLE", "Thread state could not be confirmed", "REPAIR_REQUIRED")
            if context.value["server_id"] != server_id or context.value["thread_id"] != thread_id:
                return _known_failure("DISCORD_THREAD_IDENTITY_MISMATCH", "Thread context identity changed", "REPAIR_REQUIRED")
            if record.action == "LOCK_THREAD" and context.value["locked"]:
                return DeliveryOutcome("DELIVERED", external_id=thread_id)
            if record.action == "ARCHIVE_THREAD" and context.value["archived"]:
                return DeliveryOutcome("DELIVERED", external_id=thread_id)
            if record.action not in ("LOCK_THREAD", "ARCHIVE_THREAD") and (
                context.value["locked"] or context.value["archived"]
            ):
                return _known_failure("DISCORD_THREAD_CLOSED", "Thread is locked or archived", "NON_RETRYABLE")
            return await self.operations.deliver_discord_action(record)

        if record.action == "CHATOPS_REPLY":
            # The M1 client calls the durable dispatcher while it already owns
            # this exact sequencer slot; acquiring it again would deadlock.
            return await guarded_delivery()
        async with self.sequencer.sequence(thread_id):
            return await guarded_delivery()

    def reconcile(self, record: DeliveryRecord) -> Reconciliation:
        if record.target != "DISCORD":
            return Reconciliation("AMBIGUOUS", error=_error("DISCORD_TARGET_MISMATCH", "Discord adapter received a non-Discord obligation"))
        try:
            future = asyncio.run_coroutine_threadsafe(
                self.operations.reconcile_discord_action(record), self.loop
            )
            return future.result()
        except Exception as exc:
            return Reconciliation(
                "UNKNOWN",
                error=_error(
                    "DISCORD_RECONCILIATION_UNKNOWN",
                    f"{type(exc).__name__} while reconciling Discord outcome",
                ),
            )
