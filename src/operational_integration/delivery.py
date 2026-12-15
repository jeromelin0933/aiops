"""Durable delivery/reconciliation coordinator for Jira and Discord actions."""

from __future__ import annotations

from dataclasses import dataclass
from threading import Lock, RLock
from typing import Callable, Literal, Protocol

from product_contracts import (
    DeliveryState,
    DeliveryTarget,
    Failure,
    FailureStatus,
    Found,
    Result,
    SourceError,
)

from .store import AdapterStore, DeliveryRecord, ExternalMapping


@dataclass(frozen=True, slots=True)
class Reconciliation:
    disposition: Literal["MATCHED", "CONFIRMED_ABSENT", "AMBIGUOUS", "UNKNOWN"]
    external_id: str | None = None
    mapping: ExternalMapping | None = None
    error: SourceError | None = None


@dataclass(frozen=True, slots=True)
class DeliveryOutcome:
    disposition: Literal["DELIVERED", "FAILED", "OUTCOME_UNKNOWN"]
    external_id: str | None = None
    mapping: ExternalMapping | None = None
    error: SourceError | None = None
    retry_after: str | None = None


class ExternalActionAdapter(Protocol):
    """Provider-specific action boundary; no core Domain writes are permitted."""

    def deliver(self, record: DeliveryRecord) -> DeliveryOutcome: ...
    def reconcile(self, record: DeliveryRecord) -> Reconciliation: ...


def _error(code: str, message: str, disposition: str = "REPAIR_REQUIRED") -> SourceError:
    return {
        "source": "EXTERNAL_DELIVERY",
        "code": code,
        "retry_disposition": disposition,  # type: ignore[typeddict-item]
        "message": message[:500],
        "field_path": None,
    }


def _failure(status: FailureStatus, code: str, message: str) -> Failure:
    return Failure(
        status=status,
        error={
            "source": "EXTERNAL_DELIVERY",
            "code": code,
            "retry_disposition": "REPAIR_REQUIRED"
            if status == FailureStatus.INTEGRITY_FAILURE
            else None,
            "message": message,
            "field_path": None,
        },
    )


def _failure_result(target: DeliveryTarget, operation: str, exc: Exception) -> DeliveryOutcome:
    # Persist exception class and operation only. Provider response bodies and
    # headers may contain credentials or personal data.
    return DeliveryOutcome(
        disposition="OUTCOME_UNKNOWN",
        error=_error(
            f"{target}_{operation}_OUTCOME_UNKNOWN",
            f"{type(exc).__name__} during {operation}; external outcome requires reconciliation",
        ),
    )


class DeliveryCoordinator:
    """Persists intent before each external action and reconciles unknowns first."""

    def __init__(self, store: AdapterStore) -> None:
        self.store = store
        self._key_lock_guard = Lock()
        self._key_locks: dict[tuple[str, DeliveryTarget], RLock] = {}

    def _key_lock(self, incident_id: str, target: DeliveryTarget) -> RLock:
        key = (incident_id, target)
        with self._key_lock_guard:
            return self._key_locks.setdefault(key, RLock())

    def recover_after_restart(self, *, now: str | None = None) -> int:
        """Run once before starting a single delivery worker."""
        return self.store.recover_inflight(now=now)

    def process(
        self,
        delivery_id: str,
        adapter: ExternalActionAdapter,
        *,
        now: str | None = None,
        before_deliver: Callable[[DeliveryRecord], bool] | None = None,
    ) -> Result[DeliveryState]:
        record = self.store.get_record(delivery_id)
        if not record:
            return _failure(FailureStatus.NOT_FOUND, "DELIVERY_NOT_FOUND", "No such delivery obligation")
        with self._key_lock(record.incident_id, record.target):
            record = self.store.get_record(delivery_id)
            if not record:
                return _failure(FailureStatus.NOT_FOUND, "DELIVERY_NOT_FOUND", "No such delivery obligation")
            return self._process_locked(
                record, adapter, now=now, before_deliver=before_deliver
            )

    def _process_locked(
        self,
        record: DeliveryRecord,
        adapter: ExternalActionAdapter,
        *,
        now: str | None,
        before_deliver: Callable[[DeliveryRecord], bool] | None,
    ) -> Result[DeliveryState]:
        delivery_id = record.delivery_id

        if record.status == "OUTCOME_UNKNOWN":
            reconciliation = self._provider_reconcile(record, adapter)
            if reconciliation.disposition == "MATCHED":
                if self._mapping_required(record) and reconciliation.mapping is None:
                    existing_mapping = self.store.read_mapping(record.incident_id, record.target)
                    if not isinstance(existing_mapping, Found):
                        repaired = self.store.record_repair(
                            delivery_id,
                            _error("RECONCILIATION_MATCH_MISSING_MAPPING", "Unique external match did not provide a primary mapping"),
                            now=now,
                        )
                        return Found(repaired.wire_state())
                try:
                    record = self.store.complete(
                        delivery_id,
                        external_id=reconciliation.external_id,
                        mapping=reconciliation.mapping,
                        now=now,
                    )
                except (ValueError, KeyError):
                    return Found(record.wire_state())
                return Found(record.wire_state())
            if reconciliation.disposition != "CONFIRMED_ABSENT":
                return Found(record.wire_state())
            if not self.store.retry_confirmed_absence(delivery_id, now=now):
                return Found(record.wire_state())
            record = self.store.get_record(delivery_id)
            if record is None:
                return _failure(FailureStatus.INTEGRITY_FAILURE, "DELIVERY_DISAPPEARED", "Delivery disappeared after reconciliation")

        if record.status == "FAILED":
            if not self.store.retry_known_failure(delivery_id, now=now):
                return Found(record.wire_state())
            record = self.store.get_record(delivery_id)
            if record is None:
                return _failure(FailureStatus.INTEGRITY_FAILURE, "DELIVERY_DISAPPEARED", "Delivery disappeared before retry")

        if before_deliver is not None:
            try:
                allowed = before_deliver(record)
            except Exception:
                allowed = False
            if not allowed:
                current = self.store.get_record(delivery_id)
                return Found(current.wire_state()) if current else _failure(
                    FailureStatus.NOT_FOUND, "DELIVERY_NOT_FOUND", "No such delivery obligation"
                )

        claimed = self.store.claim(delivery_id, now=now)
        if claimed is None:
            latest = self.store.get_record(delivery_id)
            return Found(latest.wire_state()) if latest else _failure(
                FailureStatus.NOT_FOUND, "DELIVERY_NOT_FOUND", "No such delivery obligation"
            )

        try:
            outcome = adapter.deliver(claimed)
        except Exception as exc:
            outcome = _failure_result(claimed.target, claimed.action, exc)
        return self._persist_outcome(claimed, outcome, now=now)

    def reconcile_delivery(
        self,
        incident_id: str,
        target: DeliveryTarget,
        delivery_id: str,
        adapter: ExternalActionAdapter,
        *,
        now: str | None = None,
    ) -> Result[DeliveryState]:
        """Reconcile exactly one delivery. `read_delivery` remains side-effect free."""
        record = self.store.get_record(delivery_id)
        if not record:
            return _failure(FailureStatus.NOT_FOUND, "DELIVERY_NOT_FOUND", "No such delivery obligation")
        if record.incident_id != incident_id or record.target != target:
            return _failure(FailureStatus.NOT_FOUND, "DELIVERY_SCOPE_MISMATCH", "No matching scoped delivery")
        with self._key_lock(record.incident_id, record.target):
            record = self.store.get_record(delivery_id)
            if not record:
                return _failure(FailureStatus.NOT_FOUND, "DELIVERY_NOT_FOUND", "No such delivery obligation")
            result = self._reconcile_record(record, adapter, now=now)
        if isinstance(result, Failure):
            return result
        current = self.store.get_record(delivery_id)
        return Found(current.wire_state()) if current else _failure(
            FailureStatus.INTEGRITY_FAILURE, "DELIVERY_DISAPPEARED", "Delivery disappeared during reconciliation"
        )

    def _provider_reconcile(
        self, record: DeliveryRecord, adapter: ExternalActionAdapter
    ) -> Reconciliation:
        try:
            outcome = adapter.reconcile(record)
            if outcome.disposition == "MATCHED" and not (outcome.external_id or outcome.mapping):
                return Reconciliation(
                    "AMBIGUOUS",
                    error=_error("RECONCILIATION_MATCH_INCOMPLETE", "Provider match omitted external identity"),
                )
            if outcome.mapping:
                reference = outcome.mapping.reference
                if reference["incident_id"] != record.incident_id or reference["target"] != record.target:
                    return Reconciliation(
                        "AMBIGUOUS",
                        error=_error("RECONCILIATION_SCOPE_MISMATCH", "Provider match returned a different mapping scope"),
                    )
                if outcome.external_id and reference["external_id"] != outcome.external_id:
                    return Reconciliation(
                        "AMBIGUOUS",
                        error=_error("RECONCILIATION_ID_MISMATCH", "Provider match returned conflicting external identities"),
                    )
            return outcome
        except Exception as exc:
            return Reconciliation(
                "UNKNOWN",
                error=_error(
                    f"{record.target}_{record.action}_RECONCILIATION_UNKNOWN",
                    f"{type(exc).__name__} during reconciliation; delivery remains unknown",
                ),
            )

    @staticmethod
    def _mapping_required(record: DeliveryRecord) -> bool:
        # Every delivered action must resolve to the Incident's primary target
        # mapping; actions without a new mapping must reference an existing one.
        if record.target == "DISCORD" and record.action == "CREATED_NOTIFICATION":
            # The channel starter message is a separately durable side effect
            # which precedes creation of the primary thread mapping.
            return False
        return record.target in ("JIRA", "DISCORD")

    def _reconcile_record(
        self, record: DeliveryRecord, adapter: ExternalActionAdapter, *, now: str | None
    ) -> Result[DeliveryState]:
        if record.status not in ("OUTCOME_UNKNOWN", "IN_FLIGHT"):
            return Found(record.wire_state())
        result = self._provider_reconcile(record, adapter)
        if result.disposition == "MATCHED":
            if self._mapping_required(record) and result.mapping is None:
                existing_mapping = self.store.read_mapping(record.incident_id, record.target)
                if not isinstance(existing_mapping, Found):
                    self.store.record_repair(
                        record.delivery_id,
                        _error("RECONCILIATION_MATCH_MISSING_MAPPING", "Unique external match did not provide a primary mapping"),
                        now=now,
                    )
                    current = self.store.get_record(record.delivery_id)
                    return Found(current.wire_state()) if current else _failure(
                        FailureStatus.INTEGRITY_FAILURE, "DELIVERY_DISAPPEARED", "Delivery disappeared during reconciliation"
                    )
            try:
                self.store.complete(
                    record.delivery_id,
                    external_id=result.external_id,
                    mapping=result.mapping,
                    now=now,
                )
            except (ValueError, KeyError):
                self.store.record_repair(
                    record.delivery_id,
                    _error("RECONCILIATION_MAPPING_CONFLICT", "Unique external match conflicts with stored mapping"),
                    now=now,
                )
        elif result.disposition in ("AMBIGUOUS", "UNKNOWN"):
            if record.status == "IN_FLIGHT":
                self.store.record_unknown(record.delivery_id, result.error, now=now)
        return Found(self.store.get_record(record.delivery_id).wire_state())  # type: ignore[union-attr]

    def _persist_outcome(
        self, record: DeliveryRecord, outcome: DeliveryOutcome, *, now: str | None
    ) -> Result[DeliveryState]:
        if outcome.disposition == "DELIVERED":
            if self._mapping_required(record) and outcome.mapping is None:
                existing_mapping = self.store.read_mapping(record.incident_id, record.target)
                if not isinstance(existing_mapping, Found):
                    updated = self.store.record_repair(
                        record.delivery_id,
                        _error("DELIVERY_SUCCESS_MISSING_MAPPING", "External success has no confirmed primary mapping"),
                        now=now,
                    )
                    return Found(updated.wire_state())
            if outcome.mapping and (
                outcome.mapping.reference["incident_id"] != record.incident_id
                or outcome.mapping.reference["target"] != record.target
                or (outcome.external_id and outcome.mapping.reference["external_id"] != outcome.external_id)
            ):
                updated = self.store.record_repair(
                    record.delivery_id,
                    _error("DELIVERY_MAPPING_SCOPE_CONFLICT", "External success returned a conflicting primary mapping"),
                    now=now,
                )
                return Found(updated.wire_state())
            try:
                updated = self.store.complete(
                    record.delivery_id,
                    external_id=outcome.external_id,
                    mapping=outcome.mapping,
                    now=now,
                )
            except (ValueError, KeyError):
                updated = self.store.record_repair(
                    record.delivery_id,
                    _error("MAPPING_CONFIRMATION_CONFLICT", "External success could not be committed with a unique mapping"),
                    now=now,
                )
            return Found(updated.wire_state())
        if outcome.disposition == "FAILED":
            if outcome.error is None:
                outcome = DeliveryOutcome(
                    "OUTCOME_UNKNOWN",
                    error=_error("FAILURE_RESULT_INCOMPLETE", "Provider failure omitted a safe error classification"),
                )
            else:
                return Found(
                    self.store.record_failure(
                        record.delivery_id,
                        outcome.error,
                        retry_after=outcome.retry_after,
                        now=now,
                    ).wire_state()
                )
        return Found(
            self.store.record_unknown(record.delivery_id, outcome.error, now=now).wire_state()
        )
