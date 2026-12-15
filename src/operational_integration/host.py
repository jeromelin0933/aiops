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
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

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
    authorized: Callable[[], bool]
    delivery_executor: ThreadPoolExecutor
    _closed: bool = False

    async def serve_worker(self, stop: asyncio.Event) -> None:
        """Poll on a background thread until the owning Host asks it to stop."""
        while not stop.is_set():
            try:
                result = await asyncio.get_running_loop().run_in_executor(
                    self.delivery_executor, partial(self.worker.run_once, dispatch=self.authorized())
                )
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
        try:
            await asyncio.to_thread(self.chatops.close)
        finally:
            try:
                await asyncio.to_thread(self.delivery_executor.shutdown, wait=True)
            finally:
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
    chatops = raw.get("chatops", {})
    if not isinstance(chatops, dict):
        raise ValueError("Host config [chatops] must be a table")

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
        "chatops": chatops,
    }


class _AuthorizedTransport:
    def __init__(self, transport, authorized: Callable[[], bool]) -> None:
        self._transport = transport
        self._authorized = authorized

    def request(self, *args, **kwargs):
        if not self._authorized():
            raise PermissionError("External dispatch is unavailable")
        return self._transport.request(*args, **kwargs)


def dispatch_authorized(product: ProductService, integration: Mapping[str, object]) -> bool:
    mode = integration["data_mode"]
    flag = {"DEVELOPMENT_TEST": "allow_development_dispatch",
            "LIVE_PRODUCT": "allow_live_dispatch"}.get(mode)
    if flag is None or integration.get(flag) is not True:
        return False
    try:
        health = product.health()
        return (not isinstance(health, Failure) and health.value.get("ready") is True
                and health.value.get("data_mode") == mode)
    except Exception:
        return False


def compose_operational_host(
    *,
    config_path: str | Path,
    product: ProductService,
    handler: ChatOpsHandler,
    gateway_transport: DiscordTransport,
    environment: Mapping[str, str] | None = None,
    sequencer: ThreadSendSequencer | None = None,
    destination_ready: Callable[[], bool] = lambda: True,
    chatops_ready: Callable[[], bool] = lambda: True,
    resolved_settings: dict[str, object] | None = None,
) -> OperationalHost:
    """Wire SPEC-020 around existing Host-owned Domain and Gateway objects.

    Call from the running Discord Gateway event loop. Construction opens the
    adapter-owned SQLite file and reads the configured local credentials, but
    sends no HTTP request and starts no worker or Gateway client.
    """
    settings = load_host_settings(config_path) if resolved_settings is None else resolved_settings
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

    def authorized() -> bool:
        return destination_ready() and dispatch_authorized(product, integration)

    def reply_authorized() -> bool:
        return chatops_ready() and authorized()

    loop = asyncio.get_running_loop()
    store = AdapterStore(Path(str(integration["adapter_db_path"])).expanduser().resolve())
    delivery_executor = None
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
        jira_operations.transport = _AuthorizedTransport(jira_operations.transport, authorized)
        discord_operations.transport = _AuthorizedTransport(discord_operations.transport, authorized)
        scope = SqliteDiscordThreadScope(store)
        send_sequencer = sequencer or ThreadSendSequencer()
        jira_adapter = JiraDeliveryAdapter(jira_operations, authorized=authorized)
        discord_adapter = DiscordDeliveryAdapter(
            loop=loop,
            operations=discord_operations,
            store=store,
            scope=scope,
            product_reads=product,
            sequencer=send_sequencer,
            server_id=str(discord_settings["server_id"]),
            authorized=authorized,
            reply_authorized=reply_authorized,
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
                integration.get("allow_development_dispatch", False)
            ),
            allow_live_dispatch=bool(integration.get("allow_live_dispatch", False)),
            expected_data_mode=str(integration["data_mode"]),
        )
        # The synchronous coordinator can wait for async REST and Product reads.
        # Reserve the default executor for that loop-side work.
        delivery_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="prd005-delivery")
        reply_dispatcher = SqliteChatOpsReplyDispatcher(
            store=store,
            adapter=discord_adapter,
            coordinator=worker.coordinator,
            authorized=reply_authorized,
            executor=delivery_executor,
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
            authorized=reply_authorized,
        )
        external_delivery = SqliteExternalDelivery(
            store, adapters, coordinator=worker.coordinator, authorized=authorized
        )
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
            authorized=authorized,
            delivery_executor=delivery_executor,
        )
    except BaseException:
        if delivery_executor is not None:
            delivery_executor.shutdown()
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
