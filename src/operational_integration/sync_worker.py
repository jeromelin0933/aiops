"""Small ProductService poller and offline-safe projection dispatcher."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping

from product_contracts import (
    DeliveryTarget,
    Failure,
    FailureStatus,
    Found,
    ProductService,
    Result,
)

from .delivery import DeliveryCoordinator, ExternalActionAdapter
from .projection import PlannedDelivery, ProjectionConfig, build_plan
from .store import AdapterStore, DeliveryRecord, utc_now


@dataclass(slots=True)
class SyncRunResult:
    data_mode: str | None = None
    incidents_seen: int = 0
    obligations_created_or_found: int = 0
    deliveries_attempted: int = 0
    deliveries_confirmed: int = 0
    skipped: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


def _failure(code: str, message: str, status: FailureStatus = FailureStatus.UNAVAILABLE) -> Failure:
    return Failure(
        status=status,
        error={
            "source": "OPERATIONAL_INTEGRATION",
            "code": code,
            "retry_disposition": None,
            "message": message,
            "field_path": None,
        },
    )


class OperationalSyncWorker:
    """Poll authoritative Product reads and persist projections before dispatch.

    Both external modes default to no dispatch. DEVELOPMENT_TEST dispatch
    requires an explicit isolated-test composition opt-in; LIVE_PRODUCT
    requires a separate live Host opt-in. RECORDED_OFFLINE is never scanned
    or dispatched.
    """

    def __init__(
        self,
        *,
        product: ProductService,
        store: AdapterStore,
        config: ProjectionConfig,
        adapters: Mapping[DeliveryTarget, ExternalActionAdapter] | None = None,
        allow_development_dispatch: bool = False,
        allow_live_dispatch: bool = False,
        expected_data_mode: str | None = None,
        clock=utc_now,
    ) -> None:
        self.product = product
        self.store = store
        self.config = config
        self.adapters = dict(adapters or {})
        self.allow_development_dispatch = allow_development_dispatch
        self.allow_live_dispatch = allow_live_dispatch
        if expected_data_mode not in (None, "DEVELOPMENT_TEST", "LIVE_PRODUCT", "RECORDED_OFFLINE"):
            raise ValueError("expected_data_mode is unsupported")
        self.expected_data_mode = expected_data_mode
        self.clock = clock
        self.coordinator = DeliveryCoordinator(store)
        # Worker construction is the single-worker startup boundary. Convert
        # persisted in-flight writes to OUTCOME_UNKNOWN before polling or
        # dispatch so a restart can only reconcile, never replay blindly.
        self.recovered_inflight_count = self.coordinator.recover_after_restart()

    def run_once(self, *, dispatch: bool = True) -> Result[SyncRunResult]:
        result = SyncRunResult()
        try:
            health = self.product.health()
        except Exception as exc:
            result.errors.append(f"health read raised {type(exc).__name__}")
            return _failure("PRODUCT_HEALTH_UNAVAILABLE", "Product Service health could not be confirmed")
        if isinstance(health, Failure):
            result.errors.append(health.error["code"])
            return Found(result)
        mode = health.value.get("data_mode")
        if mode not in ("DEVELOPMENT_TEST", "LIVE_PRODUCT", "RECORDED_OFFLINE"):
            result.skipped.append("data mode unknown; no scan or dispatch started")
            return Found(result)
        result.data_mode = mode
        if self.expected_data_mode is not None and mode != self.expected_data_mode:
            result.skipped.append(
                "Product data mode does not match the configured Host mode; no scan or dispatch started"
            )
            return Found(result)
        if mode == "RECORDED_OFFLINE":
            result.skipped.append("RECORDED_OFFLINE disables outbound integration")
            return Found(result)

        if dispatch and mode == "LIVE_PRODUCT" and not self.allow_live_dispatch:
            result.skipped.append("LIVE_PRODUCT dispatch is not authorized in this composition")
            dispatch = False
        if dispatch and mode == "DEVELOPMENT_TEST" and not self.allow_development_dispatch:
            result.skipped.append("DEVELOPMENT_TEST dispatch requires an explicit isolated-test composition")
            dispatch = False

        summaries = {}
        for view in ("active", "history"):
            try:
                listed = self.product.list_incidents(view)
            except Exception as exc:
                result.errors.append(f"list_{view} raised {type(exc).__name__}")
                continue
            if isinstance(listed, Failure):
                result.errors.append(f"list_{view}:{listed.error['code']}")
                continue
            for summary in listed.value:
                summaries[summary["incident_id"]] = summary

        result.incidents_seen = len(summaries)
        for incident_id in sorted(summaries):
            try:
                detail_result = self.product.read_incident(incident_id)
            except Exception as exc:
                result.errors.append(f"read_incident raised {type(exc).__name__}")
                continue
            if isinstance(detail_result, Failure):
                result.errors.append(f"incident:{incident_id}:{detail_result.error['code']}")
                continue
            if detail_result.value["incident_id"] != incident_id:
                result.errors.append(f"incident:{incident_id}:identity_mismatch")
                continue
            if not self.store.accept_status_observation(
                incident_id,
                detail_result.value["status"],
                detail_result.value["updated_at"],
            ):
                result.skipped.append(
                    f"incident:{incident_id} Product status observation is older or regressive"
                )
                continue
            try:
                rca_result = self.product.read_rca(incident_id)
            except Exception as exc:
                result.errors.append(f"read_rca raised {type(exc).__name__}")
                rca = None
                rca_available = False
            else:
                rca_available = not isinstance(rca_result, Failure)
                rca = None if isinstance(rca_result, Failure) else rca_result.value
                if not rca_available:
                    result.errors.append(f"rca:{incident_id}:{rca_result.error['code']}")

            plan = build_plan(
                detail_result.value,
                rca,
                self.config,
                rca_available=rca_available,
            )
            records: list[tuple[PlannedDelivery, DeliveryRecord]] = []
            for planned in plan:
                try:
                    record = self.store.ensure_obligation(planned.spec)
                    self.store.supersede_unstarted(
                        record.incident_id,
                        record.target,
                        record.action,
                        record.delivery_id,
                    )
                except (ValueError, OSError) as exc:
                    result.errors.append(f"obligation:{incident_id}:{type(exc).__name__}")
                    continue
                result.obligations_created_or_found += 1
                records.append((planned, record))

            if dispatch:
                current_ids = {record.delivery_id for _, record in records}
                for unknown in self.store.list_unknown(incident_id=incident_id):
                    if unknown.delivery_id in current_ids:
                        continue
                    adapter = self.adapters.get(unknown.target)
                    if adapter is None:
                        continue
                    # Old uncertain side effects still require read-only
                    # reconciliation even when a newer Product projection has
                    # superseded their pending intent. This method never sends.
                    reconciled = self.coordinator.reconcile_delivery(
                        incident_id,
                        unknown.target,
                        unknown.delivery_id,
                        adapter,
                        now=self.clock(),
                    )
                    if isinstance(reconciled, Failure):
                        result.errors.append(f"reconcile:{unknown.delivery_id}:{reconciled.error['code']}")
                self._dispatch_current(
                    incident_id, plan, records, result
                )
        return Found(result)

    def _dispatch_current(
        self,
        incident_id: str,
        plan: list[PlannedDelivery],
        records: list[tuple[PlannedDelivery, DeliveryRecord]],
        result: SyncRunResult,
    ) -> None:
        for planned, record in records:
            target = record.target
            adapter = self.adapters.get(target)
            if adapter is None:
                result.skipped.append(f"{target} adapter unavailable")
                continue
            if target == "DISCORD" and record.action not in ("CREATED_NOTIFICATION", "CREATE_THREAD"):
                mapping = self.store.read_mapping(incident_id, "DISCORD")
                if isinstance(mapping, Failure):
                    result.skipped.append(f"Discord {record.action} waits for confirmed thread mapping")
                    continue
            if target == "DISCORD" and record.action == "CREATE_THREAD":
                notification = self.store.find_delivery(
                    incident_id, "DISCORD", "CREATED_NOTIFICATION", f"incident:{incident_id}"
                )
                if not notification or notification.status != "DELIVERED":
                    result.skipped.append("Discord thread creation waits for confirmed channel notification")
                    continue
            if target == "JIRA" and record.action != "ENSURE_ISSUE":
                mapping = self.store.read_mapping(incident_id, "JIRA")
                if isinstance(mapping, Failure):
                    result.skipped.append(f"Jira {record.action} waits for confirmed issue mapping")
                    continue
            if record.action == "LOCK_THREAD":
                summary_source = planned.spec.source_identity
                summary = self.store.find_delivery(
                    incident_id, "DISCORD", "CLOSING_SUMMARY", summary_source
                )
                if not summary or summary.status != "DELIVERED":
                    result.skipped.append("thread lock waits for delivered closing summary")
                    continue
            if record.action == "ARCHIVE_THREAD":
                lock_record = self.store.find_delivery(
                    incident_id, "DISCORD", "LOCK_THREAD", planned.spec.source_identity
                )
                if not lock_record or lock_record.status != "DELIVERED":
                    result.skipped.append("thread archive waits for confirmed lock")
                    continue
            def still_current(candidate: DeliveryRecord) -> bool:
                # This callback runs after unknown-outcome reconciliation and
                # immediately before claim/external I/O, without a Domain or
                # SQLite transaction held.
                try:
                    current_incident = self.product.read_incident(incident_id)
                    current_rca = self.product.read_rca(incident_id)
                except Exception as exc:
                    result.errors.append(f"pre-dispatch read raised {type(exc).__name__}")
                    return False
                if isinstance(current_incident, Failure):
                    result.errors.append(f"pre-dispatch incident:{current_incident.error['code']}")
                    return False
                if current_incident.value["incident_id"] != incident_id:
                    result.errors.append(f"pre-dispatch incident:{incident_id}:identity_mismatch")
                    return False
                latest_rca = None if isinstance(current_rca, Failure) else current_rca.value
                if latest_rca and latest_rca.get("incident_id") != incident_id:
                    latest_rca = None
                    rca_available = False
                else:
                    rca_available = not isinstance(current_rca, Failure)
                latest_plan = build_plan(
                    current_incident.value,
                    latest_rca,
                    self.config,
                    rca_available=rca_available,
                )
                latest_keys = {
                    (item.spec.target, item.spec.action, item.spec.source_identity)
                    for item in latest_plan
                }
                key = (candidate.target, candidate.action, candidate.source_identity)
                if key not in latest_keys:
                    self.store.deactivate_unstarted(candidate.delivery_id)
                    result.skipped.append(f"stale {candidate.target} {candidate.action} projection superseded")
                    return False
                return True

            result.deliveries_attempted += 1
            delivered = self.coordinator.process(
                record.delivery_id,
                adapter,
                now=self.clock(),
                before_deliver=still_current,
            )
            if isinstance(delivered, Found) and delivered.value["status"] == "DELIVERED":
                result.deliveries_confirmed += 1
