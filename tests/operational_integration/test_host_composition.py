from __future__ import annotations

import asyncio

import pytest

from product_contracts import Found
from operational_integration.discord_chatops import ThreadSendSequencer
from operational_integration.discord_delivery import SqliteChatOpsReplyDispatcher
from operational_integration.external_ports import SqliteDiscordThreadScope, SqliteExternalDelivery
from operational_integration.host import compose_operational_host, load_host_settings
from operational_integration.provider_adapters import DiscordDeliveryAdapter, JiraDeliveryAdapter
from operational_integration.discord_rest import DiscordRestOperations
from operational_integration.jira_rest import JiraRestOperations


HOST_TOML = '''
[integration]
data_mode = "DEVELOPMENT_TEST"
allow_development_dispatch = false
allow_live_dispatch = false
adapter_db_path = "{db_path}"
poll_interval_seconds = 15

[jira]
base_url = "https://jira.example.test"
project_key = "OPS"
issue_type_id = "10001"
service_id_env = "JIRA_SERVICE_ID"
api_token_env = "JIRA_API_TOKEN"
status_to_do = "1"
status_in_progress = "2"
status_waiting_for_review = "3"
status_done = "4"
transition_to_do = "11"
transition_in_progress = "12"
transition_waiting_for_review = "13"
transition_done = "14"

[discord]
server_id = "server-1"
channel_id = "channel-1"
bot_user_id = "bot-1"
bot_token_env = "DISCORD_BOT_TOKEN"

[dashboard]
base_url = "http://localhost:8501"
detail_path = "/incidents/{{incident_id}}"

[profiles]
"engineer-a" = "account-a"
"engineer-b" = "account-b"
"engineer-c" = "account-c"
supervisor = "account-s"
'''


class FakeProduct:
    def health(self):
        return Found({"ready": True, "data_mode": "DEVELOPMENT_TEST"})


class FakeHandler:
    def answer(self, request):
        raise AssertionError("composition must not invoke the Handler")


class FakeGatewayTransport:
    async def read_thread_context(self, server_id, thread_id):
        raise AssertionError("composition must not call Discord")

    async def send_thread_message(self, server_id, thread_id, content):
        raise AssertionError("composition must not send Discord messages")


def _environment():
    return {
        "JIRA_SERVICE_ID": "fake-service@example.test",
        "JIRA_API_TOKEN": "fake-jira-token",
        "DISCORD_BOT_TOKEN": "fake-discord-token",
    }


def test_host_composition_wires_existing_domain_gateway_and_durable_delivery(tmp_path):
    config = tmp_path / "host.toml"
    config.write_text(
        HOST_TOML.format(db_path=(tmp_path / "adapter.sqlite3").as_posix()),
        encoding="utf-8",
    )
    sequencer = ThreadSendSequencer()

    async def compose():
        host = compose_operational_host(
            config_path=config,
            product=FakeProduct(),
            handler=FakeHandler(),
            gateway_transport=FakeGatewayTransport(),
            environment=_environment(),
            sequencer=sequencer,
        )
        try:
            assert host.sequencer is sequencer
            assert isinstance(host.jira_operations, JiraRestOperations)
            assert isinstance(host.discord_operations, DiscordRestOperations)
            assert isinstance(host.adapters["JIRA"], JiraDeliveryAdapter)
            assert isinstance(host.adapters["DISCORD"], DiscordDeliveryAdapter)
            assert isinstance(host.external_delivery, SqliteExternalDelivery)
            assert isinstance(host.scope, SqliteDiscordThreadScope)
            assert isinstance(host.reply_dispatcher, SqliteChatOpsReplyDispatcher)
            assert host.reply_dispatcher.store is host.store
            assert host.reply_dispatcher.adapter is host.adapters["DISCORD"]
            assert host.worker.adapters == host.adapters
            assert host.worker.allow_development_dispatch is False
            assert host.worker.allow_live_dispatch is False
            assert host.worker.expected_data_mode == "DEVELOPMENT_TEST"
            assert host.worker.recovered_inflight_count == 0
            assert host.store.count("delivery_obligations") == 0
        finally:
            await host.aclose()

    asyncio.run(compose())


def test_host_configuration_rejects_placeholder_before_opening_adapter_db(tmp_path):
    config = tmp_path / "host.toml"
    config.write_text(
        HOST_TOML.format(db_path="<durable-local-path>/adapter.sqlite3"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="adapter_db_path"):
        load_host_settings(config)
    assert not (tmp_path / "adapter.sqlite3").exists()


def test_host_composition_rejects_missing_secret_before_creating_adapter_db(tmp_path):
    config = tmp_path / "host.toml"
    db_path = tmp_path / "adapter.sqlite3"
    config.write_text(HOST_TOML.format(db_path=db_path.as_posix()), encoding="utf-8")
    with pytest.raises(ValueError, match="JIRA_SERVICE_ID"):
        compose_operational_host(
            config_path=config,
            product=FakeProduct(),
            handler=FakeHandler(),
            gateway_transport=FakeGatewayTransport(),
            environment={},
        )
    assert not db_path.exists()


def test_host_mode_authorization_flags_cannot_both_be_enabled(tmp_path):
    config = tmp_path / "host.toml"
    config.write_text(
        HOST_TOML.format(db_path=(tmp_path / "adapter.sqlite3").as_posix()).replace(
            "allow_development_dispatch = false", "allow_development_dispatch = true"
        ).replace("allow_live_dispatch = false", "allow_live_dispatch = true"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cannot both be enabled"):
        load_host_settings(config)


@pytest.mark.parametrize(
    "configured,actual,ready,mode_enabled,destination_ready",
    [
        ("DEVELOPMENT_TEST", "DEVELOPMENT_TEST", True, False, True),
        ("LIVE_PRODUCT", "LIVE_PRODUCT", True, False, True),
        ("RECORDED_OFFLINE", "RECORDED_OFFLINE", True, False, True),
        ("DEVELOPMENT_TEST", "LIVE_PRODUCT", True, True, True),
        ("DEVELOPMENT_TEST", "UNKNOWN", True, True, True),
        ("DEVELOPMENT_TEST", "DEVELOPMENT_TEST", False, True, True),
        ("DEVELOPMENT_TEST", "DEVELOPMENT_TEST", True, True, False),
    ],
)
def test_denied_host_never_reaches_handler_provider_or_external_port(
    tmp_path, monkeypatch, configured, actual, ready, mode_enabled, destination_ready,
):
    from operational_integration.discord_chatops import InboundMessage
    from operational_integration.http_transport import UrllibJsonTransport
    from operational_integration.store import DeliverySpec
    from test_durable_delivery import thread_mapping

    calls = dict(handler=0, provider=0, http=0, transport=0)

    def external(*args, **kwargs):
        calls["http"] += 1
        raise AssertionError("network forbidden")

    monkeypatch.setattr(UrllibJsonTransport, "request", external)
    config = tmp_path / "host.toml"
    content = HOST_TOML.format(db_path=(tmp_path / "adapter.sqlite3").as_posix())
    content = content.replace('data_mode = "DEVELOPMENT_TEST"', f'data_mode = "{configured}"')
    if mode_enabled:
        content = content.replace("allow_development_dispatch = false", "allow_development_dispatch = true")
    config.write_text(content, encoding="utf-8")

    class Product(FakeProduct):
        def health(self):
            return Found({"ready": ready, "data_mode": actual})

    class Handler:
        def answer(self, request):
            calls["handler"] += 1
            calls["provider"] += 1
            raise AssertionError("generation forbidden")

    class Gateway:
        async def read_thread_context(self, *args):
            calls["transport"] += 1
            raise AssertionError("transport forbidden")

        send_thread_message = read_thread_context

    async def exercise():
        host = compose_operational_host(
            config_path=config, product=Product(), handler=Handler(),
            gateway_transport=Gateway(), environment=_environment(),
            destination_ready=lambda: destination_ready,
        )
        try:
            host.store.ensure_mapping(thread_mapping())
            assert host.external_delivery.read_mapping("INC-1", "DISCORD").status == "FOUND"
            record = host.store.ensure_obligation(DeliverySpec(
                incident_id="INC-1", target="DISCORD", action="THREAD_UPDATE",
                source_identity="v1", payload={"content": "fixture"},
            ))
            host.store.claim(record.delivery_id)
            host.store.record_unknown(record.delivery_id)
            message = InboundMessage("m1", "server-1", "thread-1", "human", False,
                                     "<@bot-1> status?", ("bot-1",))
            assert not await host.chatops.on_message(message)
            result = await asyncio.to_thread(
                host.external_delivery.reconcile_delivery, "INC-1", "DISCORD", record.delivery_id,
            )
            assert result.error["code"] == "DISPATCH_NOT_AUTHORIZED"
            reconciled = await asyncio.to_thread(
                host.adapters["DISCORD"].reconcile, host.store.get_record(record.delivery_id),
            )
            assert reconciled.disposition == "UNKNOWN"
            context = await host.discord_operations.read_thread_context("server-1", "thread-1")
            assert context.status == "UNAVAILABLE"
            with pytest.raises(PermissionError):
                host.jira_operations.transport.request("GET", "https://jira.example.test/mock", timeout=1)
            assert calls == dict(handler=0, provider=0, http=0, transport=0)
        finally:
            await host.aclose()

    asyncio.run(exercise())


def test_worker_and_durable_reply_share_coordinator_then_thread_order(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from operational_integration.delivery import DeliveryOutcome
    from operational_integration.discord_chatops import InboundMessage
    from operational_integration.store import DeliverySpec
    from test_durable_delivery import thread_mapping

    config = tmp_path / "host.toml"
    config.write_text(
        HOST_TOML.format(db_path=(tmp_path / "adapter.sqlite3").as_posix())
        .replace("allow_development_dispatch = false", "allow_development_dispatch = true"),
        encoding="utf-8",
    )
    deliveries = []
    generated = []

    class Product(FakeProduct):
        status = "IN_PROGRESS"

        def read_incident(self, incident_id):
            return Found({"incident_id": incident_id, "status": self.status})

    class Handler:
        def answer(self, request):
            generated.append(request["request_id"])
            return Found(dict(request_id=request["request_id"], incident_id=request["incident_id"],
                              thread_id=request["thread"]["thread_id"], answer="fixture", citations=[]))

    class Gateway:
        context = dict(server_id="server-1", thread_id="thread-1", locked=False, archived=False)

        async def read_thread_context(self, server_id, thread_id):
            return Found(self.context.copy())

        async def send_thread_message(self, *args):
            raise AssertionError("the durable adapter owns outbound delivery")

    async def deliver(self, record):
        deliveries.append(record.action)
        if record.action == "LOCK_THREAD":
            gateway.context["locked"] = True
        if record.action == "ARCHIVE_THREAD":
            gateway.context["archived"] = True
        return DeliveryOutcome("DELIVERED", external_id="message-1")

    async def context(self, server_id, thread_id):
        return await gateway.read_thread_context(server_id, thread_id)

    monkeypatch.setattr(DiscordRestOperations, "deliver_discord_action", deliver)
    monkeypatch.setattr(DiscordRestOperations, "read_thread_context", context)
    product, gateway = Product(), Gateway()

    async def exercise():
        host = compose_operational_host(config_path=config, product=product, handler=Handler(),
                                        gateway_transport=gateway, environment=_environment())
        release_worker = Event()
        waiting_worker = Event()
        reply_reached_coordinator = asyncio.Event()
        loop = asyncio.get_running_loop()
        loop.set_default_executor(ThreadPoolExecutor(max_workers=2))
        coordinator = host.worker.coordinator
        original = coordinator.process

        def instrumented(delivery_id, adapter, **kwargs):
            if host.store.get_record(delivery_id).action == "CHATOPS_REPLY":
                loop.call_soon_threadsafe(reply_reached_coordinator.set)
            return original(delivery_id, adapter, **kwargs)

        def pause_worker(record):
            waiting_worker.set()
            return release_worker.wait(timeout=4)

        def obligation(action):
            return host.store.ensure_obligation(DeliverySpec(
                incident_id="INC-1", target="DISCORD", action=action,
                source_identity="v1", payload={"content": "fixture"},
            ))

        monkeypatch.setattr(coordinator, "process", instrumented)
        try:
            assert host.external_delivery.coordinator is coordinator is host.reply_dispatcher.coordinator
            host.store.ensure_mapping(thread_mapping())
            adapter = host.adapters["DISCORD"]
            update = asyncio.create_task(asyncio.to_thread(
                coordinator.process, obligation("THREAD_UPDATE").delivery_id, adapter,
                before_deliver=pause_worker,
            ))
            assert await asyncio.to_thread(waiting_worker.wait, 2)
            message = InboundMessage("m1", "server-1", "thread-1", "human", False,
                                     "<@bot-1> status?", ("bot-1",))
            reply = asyncio.create_task(host.chatops.on_message(message))
            await asyncio.wait_for(reply_reached_coordinator.wait(), timeout=2)
            release_worker.set()
            update_result, replied = await asyncio.wait_for(asyncio.gather(update, reply), timeout=3)
            assert update_result.value["status"] == "DELIVERED"
            assert replied
            assert not await host.chatops.on_message(message)
            assert generated == ["m1"]
            product.status = "CLOSED"
            for action in ("CLOSING_SUMMARY", "LOCK_THREAD", "ARCHIVE_THREAD"):
                result = await asyncio.to_thread(coordinator.process, obligation(action).delivery_id, adapter)
                assert result.value["status"] == "DELIVERED"
            assert deliveries == ["THREAD_UPDATE", "CHATOPS_REPLY", "CLOSING_SUMMARY", "LOCK_THREAD", "ARCHIVE_THREAD"]
        finally:
            release_worker.set()
            await host.aclose()

    asyncio.run(exercise())


def test_timed_out_discord_io_stays_unknown_and_cancellable_work_drains(tmp_path, monkeypatch):
    from operational_integration.store import DeliverySpec

    config = tmp_path / "host.toml"
    config.write_text(
        HOST_TOML.format(db_path=(tmp_path / "adapter.sqlite3").as_posix())
        .replace("allow_development_dispatch = false", "allow_development_dispatch = true"),
        encoding="utf-8",
    )

    class Product(FakeProduct):
        def read_incident(self, incident_id):
            return Found({"incident_id": incident_id, "status": "IN_PROGRESS"})

    async def exercise():
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def stall(self, record):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        monkeypatch.setattr(DiscordRestOperations, "deliver_discord_action", stall)
        host = compose_operational_host(
            config_path=config, product=Product(), handler=FakeHandler(),
            gateway_transport=FakeGatewayTransport(), environment=_environment(),
        )
        try:
            adapter = host.adapters["DISCORD"]
            adapter.wait_seconds = 0.10
            record = host.store.ensure_obligation(DeliverySpec(
                incident_id="INC-1", target="DISCORD", action="CREATED_NOTIFICATION",
                source_identity="v1", payload={"server_id": "server-1"},
            ))
            outcome = await asyncio.wait_for(asyncio.to_thread(
                host.worker.coordinator.process, record.delivery_id, adapter), timeout=2)
            assert started.is_set()
            assert outcome.value["status"] == "OUTCOME_UNKNOWN"
            await asyncio.wait_for(adapter.drain(), timeout=2)
            assert cancelled.is_set()
            assert host.store.get_record(record.delivery_id).status == "OUTCOME_UNKNOWN"
        finally:
            await host.aclose()

    asyncio.run(exercise())
