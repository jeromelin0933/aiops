from __future__ import annotations

import asyncio
import threading
from collections import deque

from operational_integration.delivery import DeliveryOutcome
from operational_integration.discord_delivery import SqliteChatOpsReplyDispatcher
from product_contracts import Failure, FailureStatus, Found
from operational_integration.store import AdapterStore, ExternalMapping
from operational_integration.discord_chatops import (
    ClientSettings,
    DiscordChatOpsClient,
    InboundMessage,
)


def failure(status=FailureStatus.UNAVAILABLE):
    return Failure(
        status=status,
        error={
            "source": "TEST",
            "code": "TEST_FAILURE",
            "retry_disposition": None,
            "message": "synthetic failure",
            "field_path": None,
        },
    )


def incident(status="IN_PROGRESS", incident_id="inc-1"):
    # The adapter consumes only the stable identity and authoritative lifecycle.
    return {"incident_id": incident_id, "status": status}


class FakeScope:
    def __init__(self, *outcomes):
        self.outcomes = deque(outcomes or [Found("inc-1")])
        self.calls = []

    def resolve_thread_incident(self, server_id, thread_id):
        self.calls.append((server_id, thread_id))
        if len(self.outcomes) > 1:
            return self.outcomes.popleft()
        return self.outcomes[0]


class FakeReads:
    def __init__(self, *outcomes):
        self.outcomes = deque(outcomes or [Found(incident())])
        self.calls = []

    def read_incident(self, incident_id):
        self.calls.append(incident_id)
        if len(self.outcomes) > 1:
            return self.outcomes.popleft()
        return self.outcomes[0]


class FakeHandler:
    def __init__(self, result=None, entered=None, release=None):
        self.result = result or Found(
            {
                "request_id": "msg-1",
                "incident_id": "inc-1",
                "thread_id": "thread-1",
                "answer": "Synthetic test reply",
                "citations": [],
            }
        )
        self.entered = entered
        self.release = release
        self.requests = []

    def answer(self, request):
        self.requests.append(request)
        if self.entered:
            self.entered.set()
        if self.release:
            assert self.release.wait(2)
        return self.result


class FakeTransport:
    def __init__(self, *contexts):
        self.contexts = deque(contexts or [Found({
            "server_id": "server-1",
            "thread_id": "thread-1",
            "locked": False,
            "archived": False,
        })])
        self.sent = []

    async def read_thread_context(self, server_id, thread_id):
        if len(self.contexts) > 1:
            return self.contexts.popleft()
        return self.contexts[0]

    async def send_thread_message(self, server_id, thread_id, content):
        self.sent.append((server_id, thread_id, content))


def message(**changes):
    values = {
        "message_id": "msg-1",
        "server_id": "server-1",
        "thread_id": "thread-1",
        "author_id": "human-1",
        "author_is_bot": False,
        "content": "<@bot-1> Please explain this incident",
        "mentions": ("bot-1",),
    }
    values.update(changes)
    return InboundMessage(**values)


def client(scope=None, reads=None, handler=None, transport=None, reply_dispatcher=None, **settings):
    return DiscordChatOpsClient(
        settings=ClientSettings("server-1", "bot-1", **settings),
        scope=scope or FakeScope(),
        product_reads=reads or FakeReads(),
        handler=handler or FakeHandler(),
        transport=transport or FakeTransport(),
        reply_dispatcher=reply_dispatcher,
    )


def test_valid_mention_dispatches_frozen_request_and_reply():
    handler, transport = FakeHandler(), FakeTransport()
    subject = client(handler=handler, transport=transport)
    try:
        assert asyncio.run(subject.on_message(message())) is True
        assert handler.requests == [{
            "request_id": "msg-1",
            "incident_id": "inc-1",
            "thread": {
                "server_id": "server-1", "thread_id": "thread-1",
                "locked": False, "archived": False,
            },
            "question": "Please explain this incident",
        }]
        assert transport.sent == [("server-1", "thread-1", "Synthetic test reply")]
    finally:
        subject.close()


def test_ignores_other_server_bots_unmentioned_and_empty_questions():
    handler = FakeHandler()
    subject = client(handler=handler)
    try:
        for item in (
            message(server_id="other"),
            message(author_is_bot=True),
            message(author_id="bot-1"),
            message(mentions=()),
            message(content="<@!bot-1>  "),
        ):
            assert asyncio.run(subject.on_message(item)) is False
        assert handler.requests == []
    finally:
        subject.close()


def test_rejects_unknown_scope_closed_incident_and_bad_reply_identity():
    cases = [
        (FakeScope(failure()), FakeReads(), FakeHandler(), FakeTransport()),
        (FakeScope(), FakeReads(Found(incident("CLOSED"))), FakeHandler(), FakeTransport()),
        (FakeScope(), FakeReads(), FakeHandler(Found({
            "request_id": "wrong", "incident_id": "inc-1", "thread_id": "thread-1",
            "answer": "answer", "citations": [],
        })), FakeTransport()),
    ]
    for scope, reads, handler, transport in cases:
        subject = client(scope, reads, handler, transport)
        try:
            assert asyncio.run(subject.on_message(message())) is False
            assert transport.sent == []
        finally:
            subject.close()


def test_duplicate_message_id_is_dispatched_at_most_once():
    handler, transport = FakeHandler(), FakeTransport()
    subject = client(handler=handler, transport=transport)
    try:
        assert asyncio.run(subject.on_message(message())) is True
        assert asyncio.run(subject.on_message(message())) is False
        assert len(handler.requests) == 1
        assert len(transport.sent) == 1
    finally:
        subject.close()


def test_same_message_can_retry_after_failure_before_external_send():
    scope = FakeScope(failure(), Found("inc-1"))
    handler, transport = FakeHandler(), FakeTransport()
    subject = client(scope=scope, handler=handler, transport=transport)
    try:
        assert asyncio.run(subject.on_message(message())) is False
        assert asyncio.run(subject.on_message(message())) is True
        assert len(handler.requests) == 1
        assert len(transport.sent) == 1
    finally:
        subject.close()


def test_ambiguous_send_failure_suppresses_same_message_redelivery():
    class AmbiguousTransport(FakeTransport):
        def __init__(self):
            super().__init__()
            self.send_attempts = 0

        async def send_thread_message(self, server_id, thread_id, content):
            self.send_attempts += 1
            raise RuntimeError("synthetic ambiguous send outcome")

    handler, transport = FakeHandler(), AmbiguousTransport()
    subject = client(handler=handler, transport=transport)
    try:
        assert asyncio.run(subject.on_message(message())) is False
        assert asyncio.run(subject.on_message(message())) is False
        assert len(handler.requests) == 1
        assert transport.send_attempts == 1
    finally:
        subject.close()


def test_rechecks_lifecycle_after_handler_and_suppresses_if_closed():
    entered, release = threading.Event(), threading.Event()
    handler = FakeHandler(entered=entered, release=release)
    reads = FakeReads(Found(incident("IN_PROGRESS")), Found(incident("CLOSED")))
    transport = FakeTransport()
    subject = client(reads=reads, handler=handler, transport=transport)
    result = []

    async def run():
        task = asyncio.create_task(subject.on_message(message()))
        assert await asyncio.to_thread(entered.wait, 1)
        # The event loop can process work while the synchronous Handler blocks.
        await asyncio.sleep(0)
        # Handler wait does not reserve the per-thread send order.
        async with subject.sequencer.sequence("thread-1"):
            pass
        release.set()
        result.append(await task)

    try:
        asyncio.run(run())
        assert result == [False]
        assert len(reads.calls) == 2
        assert transport.sent == []
    finally:
        release.set()
        subject.close()


def test_rechecks_thread_lock_and_mapping_before_reply():
    for state in (
        {"server_id": "server-1", "thread_id": "thread-1", "locked": True, "archived": False},
        {"server_id": "server-1", "thread_id": "thread-1", "locked": False, "archived": True},
        {"server_id": "server-else", "thread_id": "thread-1", "locked": False, "archived": False},
    ):
        handler, transport = FakeHandler(), FakeTransport(Found(state))
        subject = client(handler=handler, transport=transport)
        try:
            assert asyncio.run(subject.on_message(message())) is False
            assert handler.requests == []
            assert transport.sent == []
        finally:
            subject.close()

    handler, transport = FakeHandler(), FakeTransport(failure())
    subject = client(handler=handler, transport=transport)
    try:
        assert asyncio.run(subject.on_message(message())) is False
        assert handler.requests == []
        assert transport.sent == []
    finally:
        subject.close()

    live = {"server_id": "server-1", "thread_id": "thread-1", "locked": False, "archived": False}
    archived = {"server_id": "server-1", "thread_id": "thread-1", "locked": False, "archived": True}
    handler, transport = FakeHandler(), FakeTransport(Found(live), Found(archived))
    subject = client(handler=handler, transport=transport)
    try:
        assert asyncio.run(subject.on_message(message())) is False
        assert len(handler.requests) == 1
        assert transport.sent == []
    finally:
        subject.close()

    scope = FakeScope(Found("inc-1"), Found("different-incident"))
    transport = FakeTransport()
    subject = client(scope=scope, transport=transport)
    try:
        assert asyncio.run(subject.on_message(message())) is False
        assert transport.sent == []
    finally:
        subject.close()


def test_handler_failure_never_bypasses_final_guard():
    handler = FakeHandler(failure())
    reads = FakeReads(Found(incident("IN_PROGRESS")), Found(incident("CLOSED")))
    transport = FakeTransport()
    subject = client(reads=reads, handler=handler, transport=transport)
    try:
        assert asyncio.run(subject.on_message(message())) is False
        assert len(reads.calls) == 2
        assert transport.sent == []
    finally:
        subject.close()


def test_missing_rca_sends_only_a_guarded_availability_notice():
    unavailable = Failure(FailureStatus.UNAVAILABLE, {
        **failure().error, "source": "RCA", "code": "RCA_SOURCE_UNAVAILABLE",
    })
    for latest, expected in (("IN_PROGRESS", True), ("CLOSED", False)):
        reads = FakeReads(Found(incident()), Found(incident(latest)))
        transport = FakeTransport()
        subject = client(reads=reads, handler=FakeHandler(unavailable), transport=transport)
        try:
            assert asyncio.run(subject.on_message(message())) is expected
            if expected:
                assert len(transport.sent) == 1
                assert "RCA" in transport.sent[0][2] and "沒有可讀" in transport.sent[0][2]
            else:
                assert transport.sent == []
        finally:
            subject.close()


def test_worker_capacity_is_bounded_and_loop_remains_responsive():
    entered, release = threading.Event(), threading.Event()
    handler = FakeHandler(entered=entered, release=release)
    subject = client(handler=handler, max_workers=1, max_pending=0)

    async def run():
        first = asyncio.create_task(subject.on_message(message()))
        assert await asyncio.to_thread(entered.wait, 1)
        second = await subject.on_message(message(message_id="msg-2"))
        release.set()
        return second, await first

    try:
        second, first = asyncio.run(run())
        assert second is False and first is True
        assert len(handler.requests) == 1
    finally:
        release.set()
        subject.close()


def ensure_test_mapping(store):
    mapping = ExternalMapping(
        {
            "incident_id": "inc-1", "target": "DISCORD", "external_id": "thread-1",
            "display_id": "Incident inc-1", "url": None,
        },
        server_id="server-1",
        thread_id="thread-1",
    )
    assert isinstance(store.ensure_mapping(mapping), Found)


def test_m2_reply_dispatch_is_durable_and_duplicate_request_is_not_resent(tmp_path):
    store = AdapterStore(tmp_path / "reply.sqlite3")
    ensure_test_mapping(store)

    class DurableFake:
        def __init__(self):
            self.sent = []

        def deliver(self, record):
            self.sent.append(record.payload["request_id"])
            return DeliveryOutcome("DELIVERED", external_id="thread-1")

        def reconcile(self, record):
            raise AssertionError("successful reply did not require reconciliation")

    adapter = DurableFake()
    dispatcher = SqliteChatOpsReplyDispatcher(store=store, adapter=adapter)
    subjects = [
        client(reply_dispatcher=dispatcher),
        client(reply_dispatcher=dispatcher),
    ]
    try:
        assert asyncio.run(subjects[0].on_message(message())) is True
        assert asyncio.run(subjects[1].on_message(message())) is True
        assert adapter.sent == ["msg-1"]
        state = store.read_delivery("inc-1", "DISCORD")
        assert isinstance(state, Found) and state.value["status"] == "DELIVERED"
    finally:
        for subject in subjects:
            subject.close()
        store.close()


def typed_failure(status, code, source="CHATOPS"):
    result = failure(status)
    result.error.update(source=source, code=code, message="private upstream detail")
    return result


def test_only_known_handler_failures_get_safe_notices():
    for status, code, expected in (
        (FailureStatus.UNAVAILABLE, "TIMEOUT", "逾時"),
        (FailureStatus.UNAVAILABLE, "PROVIDER_SERVICE_UNAVAILABLE", "暫時"),
        (FailureStatus.UNAVAILABLE, "PROVIDER_RATE_LIMIT", "額度"),
        (FailureStatus.UNAVAILABLE, "PROVIDER_CREDENTIAL", "管理人員"),
        (FailureStatus.INVALID, "ANSWER_GROUNDING", "驗證"),
        (FailureStatus.FORBIDDEN, "READ_SCOPE", "唯讀"),
        (FailureStatus.FORBIDDEN, "INCIDENT_CLOSED", None),
        (FailureStatus.INTEGRITY_FAILURE, "TIMEOUT", None),
        (FailureStatus.UNAVAILABLE, "PROVIDER_UNKNOWN", None),
    ):
        transport = FakeTransport()
        subject = client(handler=FakeHandler(typed_failure(status, code)), transport=transport)
        try:
            assert asyncio.run(subject.on_message(message())) is bool(expected)
            if expected:
                (server, thread, text), = transport.sent
                assert (server, thread) == ("server-1", "thread-1")
                assert expected in text and "private" not in text and code not in text
            else:
                assert not transport.sent
        finally:
            subject.close()


def test_notice_cannot_bypass_final_scope_or_lifecycle():
    for changes in (
        dict(scope=FakeScope(Found("inc-1"), Found("other")),
             reads=FakeReads(Found(incident()), Found(incident(incident_id="other")))),
        dict(reads=FakeReads(Found(incident()), Found(incident("CLOSED")))),
        dict(reads=FakeReads(Found(incident()), Found(incident("UNKNOWN")))),
    ):
        transport = FakeTransport()
        subject = client(handler=FakeHandler(typed_failure(FailureStatus.UNAVAILABLE, "TIMEOUT")),
                         transport=transport, **changes)
        try:
            assert not asyncio.run(subject.on_message(message()))
            assert not transport.sent
        finally:
            subject.close()


def test_durable_failure_reuses_frozen_notice_after_restart(tmp_path):
    class Adapter:
        def __init__(self):
            self.payloads = []

        def deliver(self, record):
            self.payloads.append(record.payload)
            return DeliveryOutcome("DELIVERED", external_id="reply-1")

    adapter = Adapter()
    handler = FakeHandler(typed_failure(FailureStatus.UNAVAILABLE, "PROVIDER_GATEWAY_TIMEOUT"))
    for _ in range(2):
        store = AdapterStore(tmp_path / "reply.sqlite3")
        ensure_test_mapping(store)
        dispatcher = SqliteChatOpsReplyDispatcher(store=store, adapter=adapter)
        subject = client(handler=handler, reply_dispatcher=dispatcher)
        try:
            assert asyncio.run(subject.on_message(message()))
            assert not asyncio.run(subject.on_message(message()))
            assert store.count("delivery_obligations") == 1
        finally:
            subject.close()
            store.close()
    assert len(handler.requests) == 1
    payload, = adapter.payloads
    assert payload["request_id"] == "msg-1" and payload["citations"] == []
    assert "逾時" in payload["answer"] and "private" not in str(payload)


def test_pending_reply_skips_generation_and_checks_guard_again(tmp_path):
    from operational_integration.store import DeliverySpec

    class Adapter:
        def __init__(self):
            self.sent = []

        def deliver(self, record):
            self.sent.append(record.payload["answer"])
            return DeliveryOutcome("DELIVERED", external_id="reply-1")

    store = AdapterStore(tmp_path / "resume.sqlite3")
    ensure_test_mapping(store)
    adapter = Adapter()
    handler = FakeHandler()
    dispatcher = SqliteChatOpsReplyDispatcher(store=store, adapter=adapter)
    store.ensure_obligation(DeliverySpec(
        incident_id="inc-1", target="DISCORD", action="CHATOPS_REPLY", source_identity="request:msg-1",
        payload=dict(server_id="server-1", thread_id="thread-1", request_id="msg-1",
                     incident_id="inc-1", answer="frozen", citations=[]),
    ))
    reads = FakeReads(Found(incident()), Found(incident()), Found(incident("CLOSED")))
    subject = client(handler=handler, reply_dispatcher=dispatcher, reads=reads)
    resumed = client(handler=handler, reply_dispatcher=dispatcher)
    try:
        assert not asyncio.run(subject.on_message(message()))
        assert not adapter.sent
        assert asyncio.run(resumed.on_message(message()))
        assert adapter.sent == ["frozen"] and not handler.requests
    finally:
        subject.close()
        resumed.close()
        store.close()


def test_suppressed_result_does_not_regenerate_on_duplicate_event():
    handler = FakeHandler(typed_failure(FailureStatus.UNAVAILABLE, "UNRECOGNIZED"))
    subject = client(handler=handler)
    try:
        assert not asyncio.run(subject.on_message(message()))
        assert not asyncio.run(subject.on_message(message()))
        assert len(handler.requests) == 1
    finally:
        subject.close()
