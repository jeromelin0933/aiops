"""Minimal SPEC-020 Host composition over existing Domain and Discord owners.

The Host supplies its authoritative ProductService, approved ChatOpsHandler,
and the transport owned by its single Discord Gateway client. This module
composes adapter-owned persistence and outbound operations; it does not create
or start a Bot, mutate Product Domain state, or authorize provider dispatch.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from product_contracts import (
    ChatOpsHandler,
    DeliveryTarget,
    ExternalDelivery,
    Failure,
    ProductService,
)

from .delivery import ExternalActionAdapter
from .discord_chatops import (
    ClientSettings,
    DiscordChatOpsClient,
    DiscordTransport,
    ThreadSendSequencer,
)
from .discord_delivery import SqliteChatOpsReplyDispatcher
from .external_ports import SqliteDiscordThreadScope, SqliteExternalDelivery
from .provider_adapters import DiscordDeliveryAdapter, JiraDeliveryAdapter
from .discord_rest import DiscordRestOperations
from .jira_rest import JiraRestOperations
from .provider_factory import build_projection_config, build_provider_operations
from .store import AdapterStore
from .sync_worker import OperationalSyncWorker

_LOGGER = logging.getLogger(__name__)
_DATA_MODES = {"DEVELOPMENT_TEST", "LIVE_PRODUCT", "RECORDED_OFFLINE"}


@dataclass(slots=True)
class OperationalHost:
    """Composed M2 services; the outer Host still owns its Gateway lifecycle."""

    store: AdapterStore
    worker: OperationalSyncWorker
    external_delivery: ExternalDelivery
    chatops: DiscordChatOpsClient
    scope: SqliteDiscordThreadScope
    reply_dispatcher: SqliteChatOpsReplyDispatcher
    sequencer: ThreadSendSequencer
    poll_interval_seconds: int
    jira_operations: JiraRestOperations
    discord_operations: DiscordRestOperations
    adapters: Mapping[DeliveryTarget, ExternalActionAdapter]
    _closed: bool = False

    async def serve_worker(self, stop: asyncio.Event) -> None:
        """Poll on a background thread until the owning Host asks it to stop."""
        while not stop.is_set():
            try:
                result = await asyncio.to_thread(self.worker.run_once)
                if isinstance(result, Failure):
                    _LOGGER.warning(
                        "SPEC-020 sync pass unavailable code=%s",
                        result.error["code"],
                    )
                elif result.value.errors:
                    _LOGGER.warning(
                        "SPEC-020 sync pass completed with errors=%s",
                        result.value.errors,
                    )
            except Exception as exc:
                # Keep the Host alive; the next bounded poll can recover.
                _LOGGER.error(
                    "SPEC-020 sync pass raised %s", type(exc).__name__
                )
            try:
                await asyncio.wait_for(
                    stop.wait(), timeout=self.poll_interval_seconds
                )
            except TimeoutError:
                pass

    async def aclose(self) -> None:
        """Close adapter resources after serve_worker has stopped."""
        if self._closed:
            return
        self._closed = True
        await asyncio.to_thread(self.chatops.close)
        self.store.close()


def load_host_settings(path: str | Path) -> dict[str, object]:
    """Read and validate the local TOML structure without reading secrets."""
    config_path = Path(path).expanduser()
    with config_path.open("rb") as stream:
        raw = tomllib.load(stream)
    integration = _section(raw, "integration")
    jira = _section(raw, "jira")
    discord = _section(raw, "discord")
    dashboard = _section(raw, "dashboard")
    profiles = _section(raw, "profiles")

    mode = integration.get("data_mode")
    if not isinstance(mode, str) or mode not in _DATA_MODES:
        raise ValueError("integration.data_mode is missing or unsupported")
    allow_development = integration.get("allow_development_dispatch", False)
    allow_live = integration.get("allow_live_dispatch", False)
    if not isinstance(allow_development, bool) or not isinstance(allow_live, bool):
        raise ValueError("dispatch authorization settings must be booleans")
    if allow_development and allow_live:
        raise ValueError("development and live dispatch cannot both be enabled")
    if allow_development and mode != "DEVELOPMENT_TEST":
        raise ValueError("development dispatch requires DEVELOPMENT_TEST Host mode")
    if allow_live and mode != "LIVE_PRODUCT":
        raise ValueError("live dispatch requires LIVE_PRODUCT Host mode")

    db_path = integration.get("adapter_db_path")
    if not isinstance(db_path, str) or not db_path.strip() or _is_placeholder(db_path):
        raise ValueError("integration.adapter_db_path must be a durable local path")
    if db_path.strip() == ":memory:":
        raise ValueError("integration.adapter_db_path must survive process restart")

    poll_interval = integration.get("poll_interval_seconds", 15)
    if isinstance(poll_interval, bool) or not isinstance(poll_interval, int) or poll_interval < 1:
        raise ValueError("integration.poll_interval_seconds must be a positive integer")

    # Validate non-secret fields early, before opening the local database.
    for section, key in (
        (jira, "base_url"),
        (jira, "project_key"),
        (jira, "issue_type_id"),
        (discord, "server_id"),
        (discord, "channel_id"),
        (discord, "bot_user_id"),
        (dashboard, "base_url"),
        (dashboard, "detail_path"),
    ):
        _required_string(section, key)
    if any(
        not isinstance(actor, str) or not isinstance(account, str)
        for actor, account in profiles.items()
    ):
        raise ValueError("profiles must map Domain actor IDs to Jira account IDs")

    return {
        "integration": integration,
        "jira": jira,
        "discord": discord,
        "dashboard": dashboard,
        "profiles": profiles,
    }


def compose_operational_host(
    *,
    config_path: str | Path,
    product: ProductService,
    handler: ChatOpsHandler,
    gateway_transport: DiscordTransport,
    environment: Mapping[str, str] | None = None,
    sequencer: ThreadSendSequencer | None = None,
) -> OperationalHost:
    """Wire SPEC-020 around existing Host-owned Domain and Gateway objects.

    Call from the running Discord Gateway event loop. Construction opens the
    adapter-owned SQLite file and reads the configured local credentials, but
    sends no HTTP request and starts no worker or Gateway client.
    """
    settings = load_host_settings(config_path)
    integration = settings["integration"]
    jira_settings = settings["jira"]
    discord_settings = settings["discord"]
    dashboard_settings = settings["dashboard"]
    profiles = settings["profiles"]
    assert isinstance(integration, dict)
    assert isinstance(jira_settings, dict)
    assert isinstance(discord_settings, dict)
    assert isinstance(dashboard_settings, dict)
    assert isinstance(profiles, dict)

    env = os.environ if environment is None else environment
    _require_env(env, str(jira_settings.get("service_id_env", "JIRA_SERVICE_ID")))
    _require_env(env, str(jira_settings.get("api_token_env", "JIRA_API_TOKEN")))
    _require_env(env, str(discord_settings.get("bot_token_env", "DISCORD_BOT_TOKEN")))

    loop = asyncio.get_running_loop()
    store = AdapterStore(str(integration["adapter_db_path"]))
    try:
        projection_config = build_projection_config(
            jira_settings=jira_settings,
            discord_settings=discord_settings,
            dashboard_settings=dashboard_settings,
            profiles=profiles,
        )
        jira_operations, discord_operations = build_provider_operations(
            jira_settings=jira_settings,
            discord_settings=discord_settings,
            store=store,
            environment=environment,
        )
        scope = SqliteDiscordThreadScope(store)
        send_sequencer = sequencer or ThreadSendSequencer()
        jira_adapter = JiraDeliveryAdapter(jira_operations)
        discord_adapter = DiscordDeliveryAdapter(
            loop=loop,
            operations=discord_operations,
            store=store,
            scope=scope,
            product_reads=product,
            sequencer=send_sequencer,
            server_id=str(discord_settings["server_id"]),
        )
        adapters: dict[DeliveryTarget, ExternalActionAdapter] = {
            "JIRA": jira_adapter,
            "DISCORD": discord_adapter,
        }
        worker = OperationalSyncWorker(
            product=product,
            store=store,
            config=projection_config,
            adapters=adapters,
            allow_development_dispatch=bool(
                integration["allow_development_dispatch"]
            ),
            allow_live_dispatch=bool(integration["allow_live_dispatch"]),
            expected_data_mode=str(integration["data_mode"]),
        )
        reply_dispatcher = SqliteChatOpsReplyDispatcher(
            store=store,
            adapter=discord_adapter,
            coordinator=worker.coordinator,
        )
        chatops = DiscordChatOpsClient(
            settings=ClientSettings(
                server_id=str(discord_settings["server_id"]),
                bot_user_id=str(discord_settings["bot_user_id"]),
            ),
            scope=scope,
            product_reads=product,
            handler=handler,
            transport=gateway_transport,
            sequencer=send_sequencer,
            reply_dispatcher=reply_dispatcher,
        )
        external_delivery = SqliteExternalDelivery(store, adapters)
        return OperationalHost(
            store=store,
            worker=worker,
            external_delivery=external_delivery,
            chatops=chatops,
            scope=scope,
            reply_dispatcher=reply_dispatcher,
            sequencer=send_sequencer,
            poll_interval_seconds=int(integration["poll_interval_seconds"]),
            jira_operations=jira_operations,
            discord_operations=discord_operations,
            adapters=adapters,
        )
    except Exception:
        store.close()
        raise


def _section(raw: dict[str, object], name: str) -> dict[str, object]:
    value = raw.get(name)
    if not isinstance(value, dict):
        raise ValueError(f"Host config section [{name}] is required")
    return value


def _is_placeholder(value: str) -> bool:
    return "<" in value or ">" in value


def _required_string(values: dict[str, object], name: str) -> str:
    value = values.get(name)
    if not isinstance(value, str) or not value.strip() or _is_placeholder(value):
        raise ValueError(f"Host setting {name} is missing or still a placeholder")
    return value.strip()


def _require_env(environment: Mapping[str, str], name: str) -> None:
    value = environment.get(name, "")
    if not value or _is_placeholder(value):
        raise ValueError(f"local environment variable {name} is not configured")
