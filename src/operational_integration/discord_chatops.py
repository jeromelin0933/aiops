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
from contextlib import asynccontextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Protocol

from product_contracts import (
    ChatOpsHandler,
    ChatOpsReply,
    ChatOpsRequest,
    DiscordThreadScope,
    Failure,
    IncidentDetail,
    Result,
    ThreadContext,
)

_LOGGER = logging.getLogger(__name__)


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


class DurableReplyDispatcher(Protocol):
    async def dispatch(
        self,
        request: ChatOpsRequest,
        reply: ChatOpsReply,
        *,
        before_deliver: Callable[[], bool],
    ) -> Result[object]: ...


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
        self._executor = ThreadPoolExecutor(
            max_workers=settings.max_workers, thread_name_prefix="spec020-chatops"
        )
        self._capacity = threading.BoundedSemaphore(settings.max_workers + settings.max_pending)
        self._seen_ids: set[str] = set()
        self._seen_lock = threading.Lock()

    async def on_message(self, message: InboundMessage) -> bool:
        """Handle one event; return True only when a guarded reply was sent."""
        if (
            message.server_id != self._settings.server_id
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
            stage = "run_chatops_handler"
            result = await loop.run_in_executor(self._executor, self._handler.answer, request)
            # Handler latency does not occupy the serialized send sequence.
            async with self.sequencer.sequence(message.thread_id):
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
                if isinstance(result, Failure):
                    return False
                reply = result.value
                if not self._reply_matches(reply, message, incident_id):
                    return False
                if self._reply_dispatcher is not None:
                    stage = "dispatch_durable_reply"
                    def final_guard() -> bool:
                        context_future = asyncio.run_coroutine_threadsafe(
                            self._transport.read_thread_context(
                                message.server_id, message.thread_id
                            ),
                            loop,
                        )
                        context_result = context_future.result()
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
                        latest = identity_future.result()
                        return bool(
                            latest
                            and latest[0] == incident_id
                            and latest[1]["status"] != "CLOSED"
                        )

                    durable = await self._reply_dispatcher.dispatch(
                        request, reply, before_deliver=final_guard
                    )
                    if isinstance(durable, Failure):
                        return False
                    return durable.value["status"] == "DELIVERED"
                # Once the external send starts, a raised exception has an
                # unknown outcome. Keep the ID reserved for this process so a
                # gateway redelivery cannot create a duplicate reply. Durable
                # reconciliation across restarts belongs to the M2 store.
                send_started = True
                stage = "send_discord_reply"
                await self._transport.send_thread_message(
                    message.server_id, message.thread_id, reply["answer"]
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
            # Failures before the external side effect are safe to retry when
            # Discord redelivers the same message. An ambiguous send remains
            # reserved until this client stops; M2 will reconcile it durably.
            if not sent and not send_started:
                with self._seen_lock:
                    self._seen_ids.discard(message.message_id)
            self._capacity.release()

    def _resolve_and_read(
        self, server_id: str, thread_id: str
    ) -> tuple[str, IncidentDetail] | None:
        scope = self._scope.resolve_thread_incident(server_id, thread_id)
        if isinstance(scope, Failure):
            return None
        incident_id = scope.value
        incident = self._reads.read_incident(incident_id)
        if isinstance(incident, Failure) or incident.value["incident_id"] != incident_id:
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
