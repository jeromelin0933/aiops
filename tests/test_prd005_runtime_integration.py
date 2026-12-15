"""Offline integration through the normal builder and official Gateway boundary."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import sys
from threading import Event
from time import monotonic, sleep
from types import SimpleNamespace as Namespace

import pytest

from event_detection.store.event_store import EventStore
from incident_chatops.handler import Answer, ProviderUnavailable, ToolCall
from operational_integration.discord_gateway import DiscordGateway
from operational_integration.http_transport import UrllibJsonTransport
from operational_integration.store import ExternalMapping
from product_contracts import Failure, Found
from runtime_orchestration import operational
from runtime_orchestration.cli import build_runtime_application
from runtime_orchestration.worker import RuntimeWorkerMode
from test_product_http import _config, _request
from test_runtime_host_e2e import _event


def _wait(check):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        if value := check():
            return value
        sleep(0.01)
    raise AssertionError("Runtime integration did not become ready")


def _local_config(tmp_path):
    path = tmp_path / "operational.toml"
    example = Path("configs/operational_integration/final_host.example.toml").read_text(encoding="utf-8")
    for old, new in {
        "<confirmed-mode>": "DEVELOPMENT_TEST",
        "<durable-local-path>/operational-integration.sqlite3": (tmp_path / "adapter.sqlite3").as_posix(),
        "<site>": "fixture",
        "<project-key>": "OPS",
        "<verified-issue-type-id>": "10001",
        "<verified-status-id>": "10",
        "<verified-transition-id>": "11",
        "<server-id>": "101",
        "<channel-id>": "102",
        "<verified-bot-user-id>": "103",
        "<jira-account-id>": "fixture-account",
    }.items():
        example = example.replace(old, new)
    path.write_text(example, encoding="utf-8")
    return path


@pytest.mark.parametrize("fail_startup", [False, True])
def test_normal_runtime_mapping_and_disabled_gateway(tmp_path, monkeypatch, fail_startup):
    config_path, config = _config()
    config = replace(config, loop=replace(config.loop, mode="continuous"))
    local = _local_config(tmp_path)
    monkeypatch.setenv("JIRA_SERVICE_ID", "fixture@example.test")
    monkeypatch.setenv("JIRA_API_TOKEN", "fixture")
    monkeypatch.setenv("DISCORD_BOT_TOKEN", "fixture")
    monkeypatch.delenv("CHATOPS_GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("CHATOPS_GEMINI_MODEL", raising=False)
    connections, requests, composed, stopped = [], [], [], []
    startup = Event()

    def forbidden(*args, **kwargs):
        requests.append(1)
        raise AssertionError("No external requests permitted")

    monkeypatch.setattr(UrllibJsonTransport, "request", forbidden)
    original_compose = operational.compose_operational_host

    def tracked_compose(**kwargs):
        if fail_startup:
            startup.set()
            raise RuntimeError("controlled Operational failure")
        host = original_compose(**kwargs)
        composed.append((host, kwargs["product"]))
        startup.set()
        return host

    monkeypatch.setattr(operational, "compose_operational_host", tracked_compose)

    class Gateway:
        def __init__(self, settings, authorized):
            assert not authorized()
        async def run(self, *args):
            connections.append(1)
            raise AssertionError("Gateway login requires explicit authorization")
        def ready(self):
            return False
        def stop_accepting(self):
            stopped.append("stop")
        async def drain(self):
            stopped.append("drain")
        async def close(self):
            stopped.append("close")

    event = _event("EVT-FINAL", "brute_force_detected", datetime.now(timezone.utc),
                   source_ip="203.0.113.84")
    EventStore(tmp_path / config.authority_stores.event_store_path).write(event)
    app = build_runtime_application(config, project_root=tmp_path, config_path=config_path,
                                    product_data_mode="DEVELOPMENT_TEST", product_port=0,
                                    operational_config=local)
    app.operational._gateway_factory = Gateway

    def exercise():
        try:
            assert startup.wait(5)
            def incident():
                code, body = _request(app, "/api/incidents?view=active")
                if code == 200 and body["value"]:
                    return body["value"][0]["incident_id"]

            incident_id = _wait(incident)
            code, _ = _request(app, f"/api/incidents/{incident_id}")
            assert code == 200
            if not fail_startup:
                (host, product), = composed
                assert product is app.product_service is host.worker.product
                assert app.candidate_recovery is not None
                assert host.store is host.external_delivery.store is host.reply_dispatcher.store
                host.store.ensure_mapping(ExternalMapping(reference=dict(
                    incident_id=incident_id, target="JIRA", external_id="jira1",
                    display_id="OPS-1", url="https://fixture.example.test/browse/OPS-1",
                )))
                code, body = _request(app, f"/api/incidents/{incident_id}")
                assert code == 200
                assert body["value"]["jira"]["value"]["external_id"] == "jira1"
                assert not host.authorized()
            assert not connections and not requests
        finally:
            app.worker.stop_controller.request_stop()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(exercise)
            app.run(RuntimeWorkerMode.CONTINUOUS)
            future.result(timeout=8)
    finally:
        app.close()
    assert stopped == ["stop", "drain", "close"]
    assert isinstance(app.operational._mappings.read_mapping("any", "JIRA"), Failure)


def test_provider_round_rechecks_authorization():
    calls = []
    permitted = True

    class Provider:
        def select(self, question, tools):
            calls.append("select")
        def compose(self, question, facts, citations):
            calls.append("compose")

    provider = operational._AuthorizedProvider(Provider(), lambda: permitted, Namespace(attempts=1))
    provider.select("fixture", ())
    permitted = False
    with pytest.raises(ProviderUnavailable, match="PROVIDER_AUTHORIZATION"):
        provider.compose("fixture", (), ())
    assert calls == ["select"]


def test_official_gateway_dispatches_dynamic_thread_events(monkeypatch):
    class TextChannel:
        def permissions_for(self, member):
            return Namespace(view_channel=True, read_message_history=True, send_messages=True,
                             send_messages_in_threads=True, create_public_threads=True, manage_threads=True)

    class ThreadChannel:
        def __init__(self, thread_id, parent_id):
            self.id, self.parent_id = thread_id, parent_id
            self.guild = Namespace(id=101)
            self.locked = self.archived = False

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["allowed_mentions"] == "none"
            self.user = Namespace(id=103)
        def event(self, fn):
            setattr(self, fn.__name__, fn)
        def get_guild(self, guild_id):
            return Namespace(me=object(), get_channel=lambda channel_id: TextChannel())
        async def start(self, token, **kwargs):
            await self.on_ready()
            for thread in (ThreadChannel(201, 102), ThreadChannel(202, 102), ThreadChannel(203, 99)):
                await self.on_message(Namespace(id=thread.id, guild=thread.guild, channel=thread,
                                               author=Namespace(id=104, bot=False), content="<@103> status?",
                                               mentions=(Namespace(id=103),)))
        async def close(self):
            pass

    monkeypatch.setitem(sys.modules, "discord", Namespace(
        __version__="2.7.1", Client=Client, Intents=Namespace(none=Namespace),
        AllowedMentions=Namespace(none=lambda: "none"), Thread=ThreadChannel, TextChannel=TextChannel,
    ))
    gateway = DiscordGateway(dict(server_id="101", channel_id="102", bot_user_id="103"), lambda: True)
    forwarded = []

    async def dispatch(message):
        forwarded.append((message.thread_id, message.mentions))

    asyncio.run(gateway.run("fixture", dispatch))
    assert forwarded == [("201", ("103",)), ("202", ("103",))]


def test_make_handler_runs_real_scoped_tools_with_fake_gemini(monkeypatch):
    calls = []

    class Product:
        def read_incident(self, incident_id):
            calls.append(("incident", incident_id))
            return Found({
                "incident_id": incident_id, "status": "OPEN", "severity": "HIGH",
                "assignee": "engineer-a", "reviewer": None, "timeline": [],
                "correlated_events": Found([{"event_id": "fixture-event"}]),
            })

    class FakeGemini:
        def __init__(self, budget):
            assert budget.model == "gemini-3.5-flash-lite"
            self.budget = budget
        def readiness(self):
            return "READY"
        def select(self, question, tools):
            self.budget.reserve()
            calls.append(("generation", "select"))
            return (ToolCall("ReadIncident"),)
        def compose(self, question, facts, citations):
            self.budget.reserve()
            calls.append(("generation", "compose"))
            return Answer("Fixture answer", citations)

    monkeypatch.setenv("CHATOPS_GEMINI_MODEL", "gemini-3.5-flash-lite")
    monkeypatch.setattr(operational, "GeminiProvider", FakeGemini)
    handler, ready = operational._make_handler(
        Product(), {"project": "isolated-fixture", "remaining_generation_attempts": 2},
        lambda: True,
    )
    assert ready
    result = handler.answer(dict(
        request_id="msg-1", incident_id="INC-1", question="Who is assigned?",
        thread=dict(server_id="101", thread_id="201", locked=False, archived=False),
    ))
    assert result.value["answer"] == "Fixture answer"
    assert {citation["reference_id"] for citation in result.value["citations"]} >= {"fixture-event"}
    assert calls == [("incident", "INC-1"), ("generation", "select"), ("generation", "compose")]
