"""Durable ChatOps reply handoff to the M2 delivery ledger."""

from __future__ import annotations

import asyncio
from typing import Callable, Protocol

from product_contracts import ChatOpsReply, ChatOpsRequest, DeliveryState, Failure, FailureStatus, Result

from .delivery import DeliveryCoordinator, ExternalActionAdapter
from .store import AdapterStore, DeliverySpec


class DurableReplyDispatcher(Protocol):
    async def dispatch(
        self,
        request: ChatOpsRequest,
        reply: ChatOpsReply,
        *,
        before_deliver: Callable[[], bool],
    ) -> Result[DeliveryState]: ...


class SqliteChatOpsReplyDispatcher:
    """Persist a reply obligation before handing it to the Discord adapter.

    The caller (DiscordChatOpsClient) owns the shared ThreadSendSequencer slot
    while this awaits the bounded/background delivery coordinator.
    """

    def __init__(
        self,
        *,
        store: AdapterStore,
        adapter: ExternalActionAdapter,
        coordinator: DeliveryCoordinator | None = None,
    ) -> None:
        self.store = store
        self.adapter = adapter
        self.coordinator = coordinator or DeliveryCoordinator(store)

    async def dispatch(
        self,
        request: ChatOpsRequest,
        reply: ChatOpsReply,
        *,
        before_deliver: Callable[[], bool],
    ) -> Result[DeliveryState]:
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
        try:
            record = self.store.ensure_obligation(
                DeliverySpec(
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
            )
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
            return await asyncio.to_thread(
                self.coordinator.process,
                record.delivery_id,
                self.adapter,
                before_deliver=lambda _record: before_deliver(),
            )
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
