"""Durable ChatOps reply handoff to the M2 delivery ledger."""

from __future__ import annotations

import asyncio
from concurrent.futures import Executor
from functools import partial
from typing import Callable, Protocol

from product_contracts import ChatOpsReply, ChatOpsRequest, DeliveryState, Failure, FailureStatus, Result

from .delivery import DeliveryCoordinator, ExternalActionAdapter
from .store import AdapterStore, DeliverySpec


class DurableReplyDispatcher(Protocol):
    def existing_reply(self, request: ChatOpsRequest) -> ChatOpsReply | None: ...

    async def dispatch(
        self,
        request: ChatOpsRequest,
        reply: ChatOpsReply,
        *,
        before_deliver: Callable[[], bool],
    ) -> Result[DeliveryState]: ...


class SqliteChatOpsReplyDispatcher:
    """Persist a reply obligation before handing it to the Discord adapter.

    The coordinator owns the durable attempt before the Discord adapter takes
    the shared ThreadSendSequencer slot.
    """

    def __init__(
        self,
        *,
        store: AdapterStore,
        adapter: ExternalActionAdapter,
        coordinator: DeliveryCoordinator | None = None,
        authorized=lambda: True,
        executor: Executor | None = None,
    ) -> None:
        self.store = store
        self.adapter = adapter
        self._authorized = authorized
        self._executor = executor
        self.coordinator = coordinator or DeliveryCoordinator(store)

    def existing_reply(self, request: ChatOpsRequest) -> ChatOpsReply | None:
        """Only confirmed absence permits generation. Resume all other states via process()."""
        record = self.store.find_delivery(
            request["incident_id"], "DISCORD", "CHATOPS_REPLY", f"request:{request['request_id']}"
        )
        if record is None:
            return None
        payload = record.payload
        if (payload["server_id"] != request["thread"]["server_id"]
                or payload["thread_id"] != request["thread"]["thread_id"]
                or payload["request_id"] != request["request_id"]
                or payload["incident_id"] != request["incident_id"]):
            raise ValueError("Stored reply identity mismatch")
        return ChatOpsReply(
            request_id=payload["request_id"], incident_id=payload["incident_id"],
            thread_id=payload["thread_id"], answer=payload["answer"], citations=payload["citations"],
        )

    async def dispatch(
        self,
        request: ChatOpsRequest,
        reply: ChatOpsReply,
        *,
        before_deliver: Callable[[], bool],
    ) -> Result[DeliveryState]:
        if not self._authorized():
            return Failure(
                FailureStatus.UNAVAILABLE,
                {
                    "source": "DISCORD_DELIVERY",
                    "code": "DISPATCH_NOT_AUTHORIZED",
                    "retry_disposition": "REPAIR_REQUIRED",
                    "message": "External dispatch is unavailable.",
                    "field_path": None,
                },
            )
        if (
            request["request_id"] != reply["request_id"]
            or request["incident_id"] != reply["incident_id"]
            or request["thread"]["thread_id"] != reply["thread_id"]
        ):
            return Failure(
                FailureStatus.INTEGRITY_FAILURE,
                {
                    "source": "DISCORD_DELIVERY",
                    "code": "CHATOPS_REPLY_IDENTITY_MISMATCH",
                    "retry_disposition": "REPAIR_REQUIRED",
                    "message": "Reply does not match its frozen request identity",
                    "field_path": None,
                },
            )
        obligation = DeliverySpec(
            incident_id=request["incident_id"],
            target="DISCORD",
            action="CHATOPS_REPLY",
            source_identity=f"request:{request['request_id']}",
            payload={
                "server_id": request["thread"]["server_id"],
                "thread_id": request["thread"]["thread_id"],
                "request_id": request["request_id"],
                "incident_id": request["incident_id"],
                "answer": reply["answer"],
                "citations": reply["citations"],
            },
        )
        loop = asyncio.get_running_loop()
        try:
            record = await loop.run_in_executor(self._executor, self.store.ensure_obligation, obligation)
        except (OSError, ValueError):
            return Failure(
                FailureStatus.UNAVAILABLE,
                {
                    "source": "DISCORD_DELIVERY",
                    "code": "CHATOPS_REPLY_OBLIGATION_UNAVAILABLE",
                    "retry_disposition": "REPAIR_REQUIRED",
                    "message": "Reply obligation could not be persisted",
                    "field_path": None,
                },
            )
        try:
            process = partial(self.coordinator.process, record.delivery_id, self.adapter,
                              before_deliver=lambda _record: before_deliver())
            return await loop.run_in_executor(self._executor, process)
        except Exception as exc:
            return Failure(
                FailureStatus.UNAVAILABLE,
                {
                    "source": "DISCORD_DELIVERY",
                    "code": "CHATOPS_REPLY_DISPATCH_UNAVAILABLE",
                    "retry_disposition": "REPAIR_REQUIRED",
                    "message": f"{type(exc).__name__} while processing durable reply",
                    "field_path": None,
                },
            )
