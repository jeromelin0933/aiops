from __future__ import annotations

import tomllib
from pathlib import Path

from operational_integration.discord_rest import DiscordRestOperations
from operational_integration.jira_rest import JiraRestOperations
from operational_integration.provider_factory import build_projection_config, build_provider_operations
from operational_integration.store import AdapterStore


def settings():
    jira = {
        "base_url": "https://jira.example.test",
        "project_key": "OPS",
        "issue_type_id": "10001",
        "service_id_env": "JIRA_SERVICE_ID",
        "api_token_env": "JIRA_API_TOKEN",
        "status_to_do": "1",
        "status_in_progress": "2",
        "status_waiting_for_review": "3",
        "status_done": "4",
        "transition_to_do": "11",
        "transition_in_progress": "12",
        "transition_waiting_for_review": "13",
        "transition_done": "14",
    }
    discord = {
        "server_id": "server-1", "channel_id": "channel-1", "bot_user_id": "bot-1",
        "bot_token_env": "DISCORD_BOT_TOKEN",
    }
    return jira, discord


def test_provider_factory_builds_concrete_adapters_without_sending_requests(tmp_path):
    store = AdapterStore(tmp_path / "factory.sqlite3")
    try:
        jira_config, discord_config = settings()
        projection = build_projection_config(
            jira_settings=jira_config,
            discord_settings=discord_config,
            dashboard_settings={
                "base_url": "http://localhost:8501",
                "detail_path": "/incidents/{incident_id}",
            },
            profiles={"engineer-a": "account-a", "supervisor": "account-s"},
        )
        providers = build_provider_operations(
            jira_settings=jira_config,
            discord_settings=discord_config,
            store=store,
            environment={
                "JIRA_SERVICE_ID": "fake-service@example.test",
                "JIRA_API_TOKEN": "fake-jira-token",
                "DISCORD_BOT_TOKEN": "fake-discord-token",
            },
        )
        assert isinstance(providers[0], JiraRestOperations)
        assert isinstance(providers[1], DiscordRestOperations)
        assert projection.jira_account_ids["engineer-a"] == "account-a"
        assert store.count("delivery_obligations") == 0
        assert store.count("external_mappings") == 0
    finally:
        store.close()


def test_provider_factory_fails_closed_for_missing_local_credentials(tmp_path):
    store = AdapterStore(tmp_path / "missing-env.sqlite3")
    try:
        jira_config, discord_config = settings()
        try:
            build_provider_operations(
                jira_settings=jira_config,
                discord_settings=discord_config,
                store=store,
                environment={},
            )
        except ValueError as exc:
            assert "JIRA_SERVICE_ID" in str(exc)
            assert "fake" not in str(exc)
        else:
            raise AssertionError("missing local environment values must fail closed")
    finally:
        store.close()


def test_factory_rejects_placeholder_secrets_and_final_host_keys_match(tmp_path):
    store = AdapterStore(tmp_path / "placeholder.sqlite3")
    try:
        jira_config, discord_config = settings()
        try:
            build_provider_operations(
                jira_settings=jira_config,
                discord_settings=discord_config,
                store=store,
                environment={
                    "JIRA_SERVICE_ID": "<Atlassian-Cloud-service-account-email>",
                    "JIRA_API_TOKEN": "<set-locally-not-here>",
                    "DISCORD_BOT_TOKEN": "<set-locally-not-here>",
                },
            )
        except ValueError as exc:
            assert "JIRA_SERVICE_ID" in str(exc)
            assert "set-locally-not-here" not in str(exc)
        else:
            raise AssertionError("placeholder credentials must not construct providers")

        host_path = Path(__file__).parents[2] / "configs" / "operational_integration" / "final_host.example.toml"
        with host_path.open("rb") as stream:
            host = tomllib.load(stream)
        assert "transition_to_do" in host["jira"]
        assert "transition_open_to_do" not in host["jira"]
        assert set(host["profiles"]) == {"engineer-a", "engineer-b", "engineer-c", "supervisor"}
    finally:
        store.close()
