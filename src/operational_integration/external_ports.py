"""Frozen ExternalDelivery and Discord scope adapters over the local store."""

from __future__ import annotations

from typing import Mapping

from product_contracts import (
    DeliveryTarget,
    Failure,
    FailureStatus,
    MappingReference,
    Result,
    DeliveryState,
)

from .delivery import DeliveryCoordinator, ExternalActionAdapter, _failure
from .store import AdapterStore


class SqliteExternalDelivery:
    """Implements SPEC-018 ExternalDelivery without Product Detail recursion."""

    def __init__(
        self,
        store: AdapterStore,
        adapters: Mapping[DeliveryTarget, ExternalActionAdapter],
        *, coordinator: DeliveryCoordinator | None = None,
        authorized=lambda: True,
    ) -> None:
        self.store = store
        self.adapters = dict(adapters)
        self.coordinator = coordinator or DeliveryCoordinator(store)
        self.authorized = authorized

    def read_mapping(self, incident_id: str, target: DeliveryTarget) -> Result[MappingReference]:
        return self.store.read_mapping(incident_id, target)

    def read_delivery(self, incident_id: str, target: DeliveryTarget) -> Result[DeliveryState]:
        return self.store.read_delivery(incident_id, target)

    def reconcile_delivery(
        self, incident_id: str, target: DeliveryTarget, delivery_id: str
    ) -> Result[DeliveryState]:
        if not self.authorized():
            return _failure(FailureStatus.UNAVAILABLE, "DISPATCH_NOT_AUTHORIZED", "External reconciliation is unavailable")
        adapter = self.adapters.get(target)
        if adapter is None:
            return Failure(
                status=FailureStatus.UNAVAILABLE,
                error={
                    "source": "EXTERNAL_DELIVERY",
                    "code": "TARGET_ADAPTER_UNAVAILABLE",
                    "retry_disposition": "REPAIR_REQUIRED",
                    "message": f"No {target} reconciliation adapter is configured",
                    "field_path": None,
                },
            )
        return self.coordinator.reconcile_delivery(
            incident_id, target, delivery_id, adapter
        )


class SqliteDiscordThreadScope:
    """Frozen scope lookup backed only by the Adapter Store."""

    def __init__(self, store: AdapterStore) -> None:
        self.store = store

    def resolve_thread_incident(self, server_id: str, thread_id: str) -> Result[str]:
        return self.store.resolve_thread_incident(server_id, thread_id)
