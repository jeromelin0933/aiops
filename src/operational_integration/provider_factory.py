"""Build provider operation adapters from an already-loaded Host config.

This is not a Runtime/Worker entry point. It performs no service calls and does
not start a Bot client or worker. Secret environment values are read only when
the Host explicitly calls this factory, are held in memory by the transport,
and are never included in returned objects' repr or diagnostics.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

from .discord_rest import DiscordRestConfig, DiscordRestOperations
from .http_transport import UrllibJsonTransport
from .jira_rest import JiraRestConfig, JiraRestOperations
from .projection import ProjectionConfig
from .store import AdapterStore


def build_provider_operations(
    *,
    jira_settings: Mapping[str, str],
    discord_settings: Mapping[str, str],
    store: AdapterStore,
    environment: Mapping[str, str] | None = None,
) -> tuple[JiraRestOperations, DiscordRestOperations]:
    """Create operations/HTTP adapters only; calling this sends no HTTP request."""
    source = os.environ if environment is None else environment
    jira_base = _required_setting(jira_settings, "base_url")
    jira_project = _required_setting(jira_settings, "project_key")
    issue_type = _required_setting(jira_settings, "issue_type_id")
    service_id = _required_env(source, jira_settings.get("service_id_env", "JIRA_SERVICE_ID"))
    api_token = _required_env(source, jira_settings.get("api_token_env", "JIRA_API_TOKEN"))
    jira_config = JiraRestConfig(
        base_url=jira_base,
        project_key=jira_project,
        issue_type_id=issue_type,
        status_ids={
            "To Do": _required_setting(jira_settings, "status_to_do"),
            "In Progress": _required_setting(jira_settings, "status_in_progress"),
            "Waiting for Review": _required_setting(jira_settings, "status_waiting_for_review"),
            "Done": _required_setting(jira_settings, "status_done"),
        },
        transition_ids={
            "To Do": _required_setting(jira_settings, "transition_to_do"),
            "In Progress": _required_setting(jira_settings, "transition_in_progress"),
            "Waiting for Review": _required_setting(jira_settings, "transition_waiting_for_review"),
            "Done": _required_setting(jira_settings, "transition_done"),
        },
    )
    discord_server = _required_setting(discord_settings, "server_id")
    discord_channel = _required_setting(discord_settings, "channel_id")
    bot_user = _required_setting(discord_settings, "bot_user_id")
    bot_token = _required_env(source, discord_settings.get("bot_token_env", "DISCORD_BOT_TOKEN"))
    discord_config = DiscordRestConfig(
        server_id=discord_server,
        channel_id=discord_channel,
        bot_user_id=bot_user,
        api_base_url=discord_settings.get("api_base_url", "https://discord.com/api/v10"),
    )
    jira_transport = UrllibJsonTransport.jira_cloud(
        base_url=jira_base,
        service_id=service_id,
        api_token=api_token,
    )
    discord_transport = UrllibJsonTransport.discord_bot(
        api_base_url=discord_config.api_base_url,
        bot_token=bot_token,
    )
    return (
        JiraRestOperations(config=jira_config, transport=jira_transport, store=store),
        DiscordRestOperations(config=discord_config, transport=discord_transport, store=store),
    )


def build_projection_config(
    *,
    jira_settings: Mapping[str, str],
    discord_settings: Mapping[str, str],
    dashboard_settings: Mapping[str, str],
    profiles: Mapping[str, str],
) -> ProjectionConfig:
    """Build only the pure projection settings; no credentials or I/O are used."""
    return ProjectionConfig(
        jira_project_key=_required_setting(jira_settings, "project_key"),
        jira_issue_type_id=_required_setting(jira_settings, "issue_type_id"),
        dashboard_base_url=_required_setting(dashboard_settings, "base_url"),
        dashboard_detail_path=_required_setting(dashboard_settings, "detail_path"),
        discord_server_id=_required_setting(discord_settings, "server_id"),
        discord_channel_id=_required_setting(discord_settings, "channel_id"),
        jira_account_ids={actor_id: value for actor_id, value in profiles.items() if value and "<" not in value and ">" not in value},
    )


def _required_setting(values: Mapping[str, str], name: str) -> str:
    value = values.get(name, "").strip()
    if not value or "<" in value or ">" in value:
        raise ValueError(f"Host setting {name} is missing or still a placeholder")
    return value


def _required_env(values: Mapping[str, str], name: str) -> str:
    value = values.get(name, "")
    if not value or "<" in value or ">" in value:
        raise ValueError(f"local environment variable {name} is not configured")
    return value
