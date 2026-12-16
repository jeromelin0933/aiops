"""Lifecycle bridge from the synchronous Runtime to one Operational event loop."""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from threading import Event, Lock, Thread

from incident_chatops.gemini import GenerationBudget, GeminiProvider
from incident_chatops.handler import IncidentChatOpsHandler, ProviderUnavailable
from operational_integration.discord_gateway import DiscordGateway
from operational_integration.host import compose_operational_host, dispatch_authorized, load_host_settings
from product_contracts import Failure, FailureStatus

_LOGGER = logging.getLogger(__name__)


def _unavailable(source, code):
    return Failure(FailureStatus.UNAVAILABLE, {
        "source": source, "code": code, "retry_disposition": "REPAIR_REQUIRED",
        "message": "The configured integration is unavailable.", "field_path": None,
    })


class OperationalMappings:
    """One binding to the adapter ledger. Close waits for any active local read."""

    def __init__(self):
        self._lock = Lock()
        self._delivery = None
        self._closed = False

    def bind(self, delivery):
        with self._lock:
            if self._closed or self._delivery is not None:
                raise RuntimeError("Operational mapping binding is unavailable")
            self._delivery = delivery

    def close(self):
        with self._lock:
            self._closed = True
            self._delivery = None

    def read_mapping(self, incident_id, target):
        with self._lock:
            if self._delivery is None:
                return _unavailable("EXTERNAL_DELIVERY", "EXTERNAL_MAPPING_UNAVAILABLE")
            return self._delivery.read_mapping(incident_id, target)

    def read_delivery(self, incident_id, target):
        with self._lock:
            if self._delivery is None:
                return _unavailable("EXTERNAL_DELIVERY", "EXTERNAL_DELIVERY_UNAVAILABLE")
            return self._delivery.read_delivery(incident_id, target)


class _UnavailableHandler:
    def answer(self, request):
        return _unavailable("INCIDENT_CHATOPS", "PROVIDER_UNAVAILABLE")


class _AuthorizedProvider:
    def __init__(self, provider, authorized, budget):
        self._provider = provider
        self._authorized = authorized
        self._budget = budget

    def select(self, question, tools):
        calls = self._call(self._provider.select, question, tools)
        if isinstance(calls, tuple):
            _LOGGER.info("ChatOps selected tools=%s", [getattr(call, "name", None) for call in calls])
        return calls

    def compose(self, question, facts, citations):
        return self._call(self._provider.compose, question, facts, citations)

    def _call(self, operation, *args):
        if not self._authorized():
            raise ProviderUnavailable("PROVIDER_AUTHORIZATION")
        try:
            return operation(*args)
        finally:
            _LOGGER.info("ChatOps generation budget attempts=%d", self._budget.attempts)


def _make_handler(product, settings, authorized):
    model = "gemini-3.5-flash-lite"
    project = settings.get("project")
    maximum = settings.get("remaining_generation_attempts", 0)
    if (not isinstance(project, str) or not project.strip()
            or type(maximum) is not int or maximum <= 0
            or os.environ.get("CHATOPS_GEMINI_MODEL") != model):
        return _UnavailableHandler(), False
    budget = GenerationBudget(project, model, maximum)
    provider = GeminiProvider(budget)
    code = provider.readiness()
    _LOGGER.info("ChatOps provider local readiness code=%s", code)
    if code != "READY":
        return _UnavailableHandler(), False
    return IncidentChatOpsHandler(product, _AuthorizedProvider(provider, authorized, budget)), True


class RuntimeOperational:
    def __init__(self, config_path, mappings, protected_paths, *,
                 protected_tree=None, gateway_factory=DiscordGateway, handler_factory=_make_handler):
        self._path = config_path
        self._protected = {path.resolve() for path in protected_paths}
        self._protected_tree = protected_tree.resolve() if protected_tree is not None else None
        self._mappings = mappings
        self._gateway_factory = gateway_factory
        self._handler_factory = handler_factory
        self._stop = Event()
        self._signal_lock = Lock()
        self._service = None
        self._thread = None

    def start(self, product):
        if self._thread is not None or self._stop.is_set():
            return
        self._thread = Thread(target=self._run, args=(product,), name="prd005-operational")
        self._thread.start()

    def close(self):
        self._stop.set()
        with self._signal_lock:
            if self._service is not None:
                loop, stop = self._service
                loop.call_soon_threadsafe(stop.set)
        if self._thread is not None:
            self._thread.join()
        self._mappings.close()

    def _run(self, product):
        try:
            asyncio.run(self._serve(product))
        except Exception as exc:
            _LOGGER.error("Operational runtime unavailable reason=%s", type(exc).__name__)
        finally:
            self._mappings.close()

    async def _serve(self, product):
        settings = load_host_settings(self._path)
        integration = settings["integration"]
        health = product.health()
        if (isinstance(health, Failure) or not health.value.get("ready")
                or integration["data_mode"] == "RECORDED_OFFLINE"
                or integration["data_mode"] != health.value.get("data_mode")
                or self._stop.is_set()):
            return
        adapter_path = Path(integration["adapter_db_path"]).expanduser().resolve()
        if self._protected_tree is not None and adapter_path.is_relative_to(self._protected_tree):
            raise ValueError("Adapter SQLite cannot be placed in the existing Knowledge index")
        if adapter_path in self._protected or (adapter_path.exists() and any(
            path.exists() and adapter_path.samefile(path) for path in self._protected
        )):
            raise ValueError("Adapter SQLite path conflicts with a Runtime authority")

        integration["adapter_db_path"] = str(adapter_path)
        stop = asyncio.Event()
        with self._signal_lock:
            self._service = asyncio.get_running_loop(), stop
            if self._stop.is_set():
                stop.set()

        def can_connect():
            return not self._stop.is_set() and dispatch_authorized(product, integration)

        gateway = host = gateway_task = worker_task = None
        try:
            gateway = self._gateway_factory(settings["discord"], can_connect)

            def destination_ready():
                return not self._stop.is_set() and gateway.ready()

            handler, chatops_ready = self._handler_factory(
                product, settings["chatops"], lambda: destination_ready() and can_connect(),
            )
            host = compose_operational_host(
                config_path=self._path, product=product, handler=handler,
                gateway_transport=gateway, destination_ready=destination_ready,
                resolved_settings=settings,
                chatops_ready=lambda: chatops_ready and not self._stop.is_set(),
            )
            self._mappings.bind(host.external_delivery)
            _LOGGER.info("Operational adapter ready; ChatOps configured=%s", chatops_ready)
            if can_connect():
                token = os.environ[settings["discord"].get("bot_token_env", "DISCORD_BOT_TOKEN")]
                gateway_task = asyncio.create_task(gateway.run(token, host.chatops.on_message))
                gateway_task.add_done_callback(self._gateway_stopped)
            worker_task = asyncio.create_task(host.serve_worker(stop))
            await stop.wait()
        finally:
            self._stop.set()
            stop.set()
            with self._signal_lock:
                self._service = None
            try:
                if gateway is not None:
                    gateway.stop_accepting()
                    await gateway.drain()
                if worker_task is not None:
                    await worker_task
                if host is not None:
                    await host.adapters["DISCORD"].drain()
            finally:
                try:
                    if gateway is not None:
                        await gateway.close()
                    if gateway_task is not None:
                        gateway_task.cancel()
                        await asyncio.gather(gateway_task, return_exceptions=True)
                finally:
                    self._mappings.close()
                    if host is not None:
                        await host.aclose()

    @staticmethod
    def _gateway_stopped(task):
        if not task.cancelled() and task.exception() is not None:
            _LOGGER.error("Discord Gateway unavailable reason=%s", type(task.exception()).__name__)
