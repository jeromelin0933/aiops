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
