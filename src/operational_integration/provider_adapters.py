"""Provider operations and guarded Host adapters.

`jira_rest.JiraRestOperations` and `discord_rest.DiscordRestOperations` provide
the service semantics. Host composition injects their authorized HTTP
transports; no client is started here. The Discord wrapper preserves the one
Host-owned Bot identity and validates scope/lifecycle before each Thread send.
"""

from __future__ import annotations

import asyncio
from concurrent.futures import Future, TimeoutError
from threading import Event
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

    def __init__(self, operations: JiraOperations, *, authorized=lambda: True) -> None:
        self.operations = operations
        self.authorized = authorized

    def deliver(self, record: DeliveryRecord) -> DeliveryOutcome:
        if not self.authorized():
            return _known_failure("DISPATCH_NOT_AUTHORIZED", "External dispatch is unavailable", "REPAIR_REQUIRED")
        if record.target != "JIRA":
            return _known_failure("JIRA_TARGET_MISMATCH", "Jira adapter received a non-Jira obligation")
        return self.operations.deliver_jira_action(record)

    def reconcile(self, record: DeliveryRecord) -> Reconciliation:
        if not self.authorized():
            return Reconciliation("UNKNOWN", error=_error("DISPATCH_NOT_AUTHORIZED", "External dispatch is unavailable"))
        if record.target != "JIRA":
            return Reconciliation("AMBIGUOUS", error=_error("JIRA_TARGET_MISMATCH", "Jira adapter received a non-Jira obligation"))
        return self.operations.reconcile_jira_action(record)


class DiscordDeliveryAdapter:
    """Bridges an async Discord operation client into the durable coordinator.

    `deliver` is called by the background delivery worker, never the event
    loop. Every mapped-thread action is serialized with the same
    ThreadSendSequencer used by DiscordChatOpsClient. Durable replies take
    the same coordinator-then-sequencer path as lifecycle messages.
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
        authorized=lambda: True,
        reply_authorized=None,
        wait_seconds: float = 45,
    ) -> None:
        self.loop = loop
        self.operations = operations
        self.store = store
        self.scope = scope
        self.product_reads = product_reads
        self.sequencer = sequencer
        self.server_id = server_id
        self.authorized = authorized
        self.reply_authorized = reply_authorized or authorized
        self.wait_seconds = wait_seconds
        self._timed_out = Event()
        self._pending = set()

    def deliver(self, record: DeliveryRecord) -> DeliveryOutcome:
        if not self._can_dispatch(record):
            return _known_failure("DISPATCH_NOT_AUTHORIZED", "External dispatch is unavailable", "REPAIR_REQUIRED")
        if record.target != "DISCORD":
            return _known_failure("DISCORD_TARGET_MISMATCH", "Discord adapter received a non-Discord obligation")
        try:
            future: Future[DeliveryOutcome] = asyncio.run_coroutine_threadsafe(
                self._track(self._deliver_on_loop, record), self.loop
            )
            return self._wait(future)
        except Exception as exc:
            return DeliveryOutcome(
                "OUTCOME_UNKNOWN",
                error=_error(
                    "DISCORD_ADAPTER_OUTCOME_UNKNOWN",
                    f"{type(exc).__name__} during Discord dispatch; reconcile before retry",
                ),
            )

    async def _track(self, operation, record):
        task = asyncio.current_task()
        self._pending.add(task)
        try:
            return await operation(record)
        finally:
            self._pending.discard(task)

    async def drain(self):
        if not self._pending:
            return
        _, pending = await asyncio.wait(tuple(self._pending), timeout=self.wait_seconds)
        for task in pending:
            task.cancel()
        if pending:
            # REST executor calls use their own socket timeout. Cancelling the
            # coroutine prevents further work, but does not undo HTTP already sent.
            await asyncio.gather(*pending, return_exceptions=True)

    async def _reconcile_on_loop(self, record):
        if not self._can_dispatch(record):
            return Reconciliation("UNKNOWN", error=_error("DISPATCH_NOT_AUTHORIZED", "External dispatch is unavailable"))
        return await self.operations.reconcile_discord_action(record)

    def _can_dispatch(self, record: DeliveryRecord) -> bool:
        authorize = self.reply_authorized if record.action == "CHATOPS_REPLY" else self.authorized
        return not self._timed_out.is_set() and authorize()

    def _wait(self, future):
        try:
            return future.result(timeout=self.wait_seconds)
        except TimeoutError:
            # A late request may still complete. Fail closed until restart rather
            # than race reconciliation or a successor with that known uncertainty.
            self._timed_out.set()
            raise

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
            if not self._can_dispatch(record):
                return _known_failure("DISPATCH_NOT_AUTHORIZED", "External dispatch is unavailable", "REPAIR_REQUIRED")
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
            if not self._can_dispatch(record):
                return _known_failure("DISPATCH_NOT_AUTHORIZED", "External dispatch is unavailable", "REPAIR_REQUIRED")
            if record.action == "CHATOPS_REPLY" and (
                record.payload.get("thread_id") != thread_id
                or record.payload.get("server_id") != server_id
            ):
                return _known_failure("DISCORD_SCOPE_MISMATCH", "Reply destination changed", "REPAIR_REQUIRED")
            context = await self.operations.read_thread_context(server_id, thread_id)
            if isinstance(context, Failure):
                return _known_failure("DISCORD_THREAD_CONTEXT_UNAVAILABLE", "Thread state could not be confirmed", "REPAIR_REQUIRED")
            if context.value["server_id"] != server_id or context.value["thread_id"] != thread_id:
                return _known_failure("DISCORD_THREAD_IDENTITY_MISMATCH", "Thread context identity changed", "REPAIR_REQUIRED")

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
            if record.action == "LOCK_THREAD" and context.value["locked"]:
                return DeliveryOutcome("DELIVERED", external_id=thread_id)
            if record.action == "ARCHIVE_THREAD" and context.value["archived"]:
                return DeliveryOutcome("DELIVERED", external_id=thread_id)
            if record.action not in ("LOCK_THREAD", "ARCHIVE_THREAD") and (
                context.value["locked"] or context.value["archived"]
            ):
                return _known_failure("DISCORD_THREAD_CLOSED", "Thread is locked or archived", "NON_RETRYABLE")
            if not self._can_dispatch(record):
                return _known_failure("DISPATCH_NOT_AUTHORIZED", "External dispatch is unavailable", "REPAIR_REQUIRED")
            return await self.operations.deliver_discord_action(record)

        async with self.sequencer.sequence(thread_id):
            return await guarded_delivery()

    def reconcile(self, record: DeliveryRecord) -> Reconciliation:
        if not self._can_dispatch(record):
            return Reconciliation("UNKNOWN", error=_error("DISPATCH_NOT_AUTHORIZED", "External dispatch is unavailable"))
        if record.target != "DISCORD":
            return Reconciliation("AMBIGUOUS", error=_error("DISCORD_TARGET_MISMATCH", "Discord adapter received a non-Discord obligation"))
        try:
            future = asyncio.run_coroutine_threadsafe(
                self._track(self._reconcile_on_loop, record), self.loop
            )
            return self._wait(future)
        except Exception as exc:
            return Reconciliation(
                "UNKNOWN",
                error=_error(
                    "DISCORD_RECONCILIATION_UNKNOWN",
                    f"{type(exc).__name__} while reconciling Discord outcome",
                ),
            )
