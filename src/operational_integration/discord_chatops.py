"""Minimal, injectable Discord-to-ChatOps dispatch (SPEC-020 M1).

The module deliberately has no Discord SDK dependency.  A single gateway client
can adapt Discord events to :class:`InboundMessage` and implement
``DiscordTransport``.  Product reads and the synchronous handler run in a
bounded worker pool so neither can block the gateway event loop.
"""

from __future__ import annotations

import asyncio
import logging
import re
import threading
from contextlib import asynccontextmanager, nullcontext
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Protocol

from product_contracts import (
    ACTIVE_STATUSES,
    FailureStatus,
    ChatOpsHandler,
    ChatOpsReply,
    ChatOpsRequest,
    DiscordThreadScope,
    Failure,
    IncidentDetail,
    Result,
    ThreadContext,
)

from .discord_delivery import DurableReplyDispatcher
from .discord_rest import format_chatops_reply

_LOGGER = logging.getLogger(__name__)

# Never relay upstream messages, exception details or unrecognized codes to Discord.
_UNAVAILABLE = {
    **dict.fromkeys((
        "TIMEOUT", "PROVIDER_HTTP_TIMEOUT", "PROVIDER_GATEWAY_TIMEOUT",
        "PROVIDER_CONNECT_TIMEOUT", "PROVIDER_READ_TIMEOUT", "PROVIDER_WRITE_TIMEOUT",
        "PROVIDER_POOL_TIMEOUT", "PROVIDER_TRANSPORT_TIMEOUT",
    ), "本次問答等待逾時，暫時無法取得結果。"),
    **dict.fromkeys((
        "PROVIDER_SERVICE_UNAVAILABLE", "PROVIDER_SERVER_ERROR", "PROVIDER_BAD_GATEWAY",
        "PROVIDER_CONNECT_ERROR", "PROVIDER_PROXY_ERROR", "PROVIDER_PROTOCOL_ERROR",
        "PROVIDER_HTTP_ERROR", "PROVIDER_CALL", "PROVIDER_SELECT", "PROVIDER_ANSWER",
        "WORKER_CAPACITY",
    ), "問答服務暫時無法使用。"),
    **dict.fromkeys((
        "PROVIDER_CONFIG", "PROVIDER_SDK", "PROVIDER_ACCESS", "PROVIDER_CREDENTIAL",
        "PROVIDER_MODEL", "PROVIDER_AUTHORIZATION", "PROVIDER_BAD_REQUEST", "PROVIDER_REQUEST",
    ), "問答服務目前無法使用，請聯絡管理人員。"),
    "PROVIDER_RATE_LIMIT": "問答服務目前受到使用額度限制。",
    "PROVIDER_BUDGET": "本次問答可用額度已用完，請聯絡管理人員。",
    "PRODUCT_READ": "目前無法取得相關資料，暫時無法回答。",
}


def _failure_notice(result: Failure) -> str | None:
    source, code = result.error["source"], result.error["code"]
    if source == "PRODUCT" and result.status == FailureStatus.NOT_FOUND and code == "RESOURCE_NOT_FOUND":
        return "目前找不到可供回答的相關資料。"
    if source == "RCA" and result.status == FailureStatus.UNAVAILABLE and code == "RCA_SOURCE_UNAVAILABLE":
        return "此事故目前沒有可讀的 RCA 來源。可改問事故的嚴重程度、狀態、負責人或相關異常事件。"
    if source != "CHATOPS":
        return None
    if result.status == FailureStatus.UNAVAILABLE:
        return _UNAVAILABLE.get(code)
    if result.status == FailureStatus.FORBIDDEN and code == "READ_SCOPE":
        return "僅支援目前事件的唯讀查詢，請調整問題。"
    if result.status == FailureStatus.INVALID:
        if code == "REQUEST":
            return "請縮短或調整問題後再提出。"
        if code in ("ANSWER_GROUNDING", "PROVIDER_OUTPUT", "TOOL_PLAN", "TOOL_LIMIT"):
            return "本次無法驗證回答內容，因此未提供答案。"
    return None


@dataclass(frozen=True, slots=True)
class InboundMessage:
    message_id: str
    server_id: str
    thread_id: str
    author_id: str
    author_is_bot: bool
    content: str
    mentions: tuple[str, ...]
    thread_locked: bool = False
    thread_archived: bool = False


class IncidentReads(Protocol):
    def read_incident(self, incident_id: str) -> Result[IncidentDetail]: ...


class DiscordTransport(Protocol):
    async def read_thread_context(self, server_id: str, thread_id: str) -> Result[ThreadContext]: ...
    async def send_thread_message(self, server_id: str, thread_id: str, content: str) -> None: ...


class ThreadSendSequencer:
    """One event-loop-local send order for replies and lifecycle messages.

    Host composition should inject this same sequencer into ChatOps dispatch
    and any 020 Closing Summary / lock/archive dispatcher.
    """

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}

    @asynccontextmanager
    async def sequence(self, thread_id: str):
        lock = self._locks.setdefault(thread_id, asyncio.Lock())
        async with lock:
            yield


@dataclass(frozen=True, slots=True)
class ClientSettings:
    server_id: str
    bot_user_id: str
    max_workers: int = 4
    max_pending: int = 8


def _failure(result: Result[object]) -> bool:
    return isinstance(result, Failure)


def _question(content: str, bot_user_id: str) -> str:
    mention = re.compile(rf"<@!?{re.escape(bot_user_id)}>")
    return mention.sub(" ", content).strip()


class DiscordChatOpsClient:
    """Dispatch human bot mentions from mapped incident threads to one handler."""

    def __init__(
        self,
        *,
        settings: ClientSettings,
        scope: DiscordThreadScope,
        product_reads: IncidentReads,
        handler: ChatOpsHandler,
        transport: DiscordTransport,
        sequencer: ThreadSendSequencer | None = None,
        reply_dispatcher: DurableReplyDispatcher | None = None,
        authorized=lambda: True,
    ) -> None:
        if not settings.server_id or not settings.bot_user_id:
            raise ValueError("server_id and bot_user_id are required")
        if settings.max_workers < 1 or settings.max_pending < 0:
            raise ValueError("worker limits must be positive (pending may be zero)")
        self._settings = settings
        self._scope = scope
        self._reads = product_reads
        self._handler = handler
        self._transport = transport
        self.sequencer = sequencer or ThreadSendSequencer()
        self._reply_dispatcher = reply_dispatcher
        self._authorized = authorized
        self._executor = ThreadPoolExecutor(
            max_workers=settings.max_workers, thread_name_prefix="spec020-chatops"
        )
        self._capacity = threading.BoundedSemaphore(settings.max_workers + settings.max_pending)
        self._seen_ids: set[str] = set()
        self._seen_lock = threading.Lock()

    async def on_message(self, message: InboundMessage) -> bool:
        """Handle one event; return True only when a guarded reply was sent."""
        if (
            not self._authorized()
            or message.server_id != self._settings.server_id
            or message.author_is_bot
            or message.author_id == self._settings.bot_user_id
            or self._settings.bot_user_id not in message.mentions
            or not message.message_id.strip()
            or not message.thread_id.strip()
        ):
            return False
        question = _question(message.content, self._settings.bot_user_id)
        if not question:
            return False

        # A message ID is reserved before scheduling, so concurrent duplicate
        # gateway events cannot create two Handler calls.
        with self._seen_lock:
            if message.message_id in self._seen_ids:
                return False
            self._seen_ids.add(message.message_id)
        if not self._capacity.acquire(blocking=False):
            with self._seen_lock:
                self._seen_ids.discard(message.message_id)
            return False

        loop = asyncio.get_running_loop()
        stage = "resolve_thread_incident"
        generation_reserved = False
        send_started = False
        sent = False
        try:
            initial = await loop.run_in_executor(
                self._executor, self._resolve_and_read, message.server_id, message.thread_id
            )
            if initial is None:
                return False
            incident_id, incident = initial
            if incident["status"] == "CLOSED":
                return False
            stage = "read_initial_thread_context"
            if not self._authorized():
                return False
            initial_context = await self._transport.read_thread_context(
                message.server_id, message.thread_id
            )
            if isinstance(initial_context, Failure) or not self._context_matches(
                initial_context.value, message
            ):
                return False

            request: ChatOpsRequest = {
                "request_id": message.message_id,
                "incident_id": incident_id,
                "thread": {
                    "server_id": message.server_id,
                    "thread_id": message.thread_id,
                    "locked": initial_context.value["locked"],
                    "archived": initial_context.value["archived"],
                },
                "question": question,
            }
            reply = None
            if self._reply_dispatcher is not None:
                stage = "lookup_durable_reply"
                reply = await loop.run_in_executor(
                    self._executor, self._reply_dispatcher.existing_reply, request
                )
            if reply is None:
                stage = "run_chatops_handler"
                def answer_if_authorized():
                    if not self._authorized():
                        return None
                    return self._handler.answer(request)

                generation_reserved = True
                result = await loop.run_in_executor(self._executor, answer_if_authorized)
                if result is None:
                    generation_reserved = False
                    return False
                if isinstance(result, Failure):
                    _LOGGER.info("Discord ChatOps handler message_id=%s status=%s source=%s code=%s",
                                 message.message_id, result.status, result.error["source"], result.error["code"])
                else:
                    _LOGGER.info("Discord ChatOps handler message_id=%s status=FOUND", message.message_id)
            # Handler latency does not occupy the serialized send sequence.
            # Durable sends acquire the coordinator first, then sequence at the adapter.
            sequence = (self.sequencer.sequence(message.thread_id)
                        if self._reply_dispatcher is None else nullcontext())
            async with sequence:
                if not self._authorized():
                    return False
                stage = "recheck_thread_context"
                current_context = await self._transport.read_thread_context(
                    message.server_id, message.thread_id
                )
                if _failure(current_context):
                    return False
                context = current_context.value
                if not self._context_matches(context, message):
                    return False
                latest = await loop.run_in_executor(
                    self._executor,
                    self._resolve_and_read,
                    message.server_id,
                    message.thread_id,
                )
                if latest is None or latest[1]["status"] == "CLOSED":
                    return False
                if latest[0] != incident_id:
                    return False
                if reply is None:
                    if isinstance(result, Failure):
                        notice = _failure_notice(result)
                        if notice is None:
                            return False
                        reply = ChatOpsReply(
                            request_id=message.message_id, incident_id=incident_id,
                            thread_id=message.thread_id, answer=notice, citations=[],
                        )
                    else:
                        reply = result.value
                if not self._reply_matches(reply, message, incident_id):
                    return False
                content = format_chatops_reply(incident_id, reply["answer"], reply["citations"])
                if content is None:
                    return False
                if self._reply_dispatcher is not None:
                    stage = "dispatch_durable_reply"
                    def final_guard() -> bool:
                        if not self._authorized():
                            return False
                        context_future = asyncio.run_coroutine_threadsafe(
                            self._transport.read_thread_context(
                                message.server_id, message.thread_id
                            ),
                            loop,
                        )
                        context_result = context_future.result(timeout=30)
                        if isinstance(context_result, Failure) or not self._context_matches(
                            context_result.value, message
                        ):
                            return False
                        async def resolve_latest():
                            return await loop.run_in_executor(
                                self._executor,
                                self._resolve_and_read,
                                message.server_id,
                                message.thread_id,
                            )

                        identity_future = asyncio.run_coroutine_threadsafe(resolve_latest(), loop)
                        latest = identity_future.result(timeout=30)
                        return bool(
                            latest
                            and latest[0] == incident_id
                            and latest[1]["status"] != "CLOSED"
                        )

                    durable = await self._reply_dispatcher.dispatch(
                        request, reply, before_deliver=final_guard
                    )
                    if isinstance(durable, Failure):
                        _LOGGER.info("Discord ChatOps delivery message_id=%s source=%s code=%s",
                                     message.message_id, durable.error["source"], durable.error["code"])
                        return False
                    # A persisted obligation can resume without another generation.
                    generation_reserved = False
                    sent = durable.value["status"] == "DELIVERED"
                    _LOGGER.info("Discord ChatOps delivery message_id=%s status=%s",
                                 message.message_id, durable.value["status"])
                    return sent
                # Once the external send starts, a raised exception has an
                # unknown outcome. Keep the ID reserved for this process so a
                # gateway redelivery cannot create a duplicate reply. Durable
                # reconciliation across restarts belongs to the M2 store.
                if not self._authorized():
                    return False
                send_started = True
                stage = "send_discord_reply"
                await self._transport.send_thread_message(
                    message.server_id, message.thread_id, content
                )
                sent = True
                return True
        except Exception:
            # Adapter/network/Handler exceptions fail closed; no unguarded
            # fallback reply is emitted.
            _LOGGER.exception(
                "Discord ChatOps message failed at stage=%s message_id=%s",
                stage,
                message.message_id,
            )
            return False
        finally:
            if not sent:
                _LOGGER.info("Discord ChatOps no reply message_id=%s stage=%s", message.message_id, stage)
            # Before generation a new event can retry. After generation, only
            # release the ID when a stored obligation can resume without the model.
            if not generation_reserved and not sent and not send_started:
                with self._seen_lock:
                    self._seen_ids.discard(message.message_id)
            self._capacity.release()

    def _resolve_and_read(
        self, server_id: str, thread_id: str
    ) -> tuple[str, IncidentDetail] | None:
        scope = self._scope.resolve_thread_incident(server_id, thread_id)
        if isinstance(scope, Failure):
            _LOGGER.info("Discord ChatOps scope thread_id=%s source=%s code=%s",
                         thread_id, scope.error["source"], scope.error["code"])
            return None
        incident_id = scope.value
        incident = self._reads.read_incident(incident_id)
        if (isinstance(incident, Failure) or incident.value["incident_id"] != incident_id
                or incident.value["status"] not in ACTIVE_STATUSES):
            return None
        return incident_id, incident.value

    @staticmethod
    def _context_matches(context: ThreadContext, message: InboundMessage) -> bool:
        return (
            context["server_id"] == message.server_id
            and context["thread_id"] == message.thread_id
            and not context["locked"]
            and not context["archived"]
        )

    @staticmethod
    def _reply_matches(reply: ChatOpsReply, message: InboundMessage, incident_id: str) -> bool:
        return (
            reply["request_id"] == message.message_id
            and reply["incident_id"] == incident_id
            and reply["thread_id"] == message.thread_id
            and bool(reply["answer"].strip())
        )

    def close(self) -> None:
        """Shut down the injected client worker pool during host shutdown."""
        self._executor.shutdown(wait=True, cancel_futures=False)
