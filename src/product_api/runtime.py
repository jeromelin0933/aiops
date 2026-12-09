"""Admission and ownership for short Product operations in the SPEC-011 process."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import AbstractContextManager, ExitStack
from dataclasses import dataclass
import logging
from threading import BoundedSemaphore, Lock
from typing import TYPE_CHECKING, Callable, Generic, TypeVar

from product_contracts import (
    DEFAULT_EVIDENCE_LIMIT, CandidateHandoff, DataMode, ExternalMappingReads, Failure,
    FailureStatus, Found, Health, IncidentView, ResolutionRevision, Result, ReviewAttempt,
    SubmitResolution, WorkflowRequest,
)

from .service import IncidentReads, failure
from .workflow import HumanWorkflow

if TYPE_CHECKING:
    from .rca_reads import RcaReads


Service = TypeVar("Service")
_LOG = logging.getLogger(__name__)


def runtime_failure(status: FailureStatus, code: str, message: str) -> Failure:
    return Failure(status, dict(
        source="RUNTIME", code=code, message=message, field_path=None,
        retry_disposition=("REPAIR_REQUIRED" if status is FailureStatus.INTEGRITY_FAILURE else None),
    ))


class ProductRuntime(Generic[Service]):
    """The short-operation thread creates, uses, and closes its own handles."""

    def __init__(
        self,
        open_service: Callable[[], AbstractContextManager[Service]],
        *,
        data_mode: DataMode,
        stop_requested: Callable[[], bool],
        capacity: int = 16,
    ) -> None:
        self._open_service = open_service
        self._data_mode = data_mode
        self._stop_requested = stop_requested
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="product")
        self._slots = BoundedSemaphore(capacity)
        self._lock = Lock()
        self._resources = ExitStack()
        self._service: Service | None = None
        self._ready = False
        self._failed = False
        self._closed = False

    def start(self) -> None:
        """Called only after the existing Runtime recovery barrier."""
        with self._lock:
            if self._closed or self._stop_requested():
                return
            startup = self._executor.submit(self._open)
        startup.result()
        with self._lock:
            self._ready = not self._closed

    def _open(self) -> None:
        self._service = self._resources.enter_context(self._open_service())

    def fail_startup(self) -> None:
        with self._lock:
            self._failed = True

    def health(self) -> Result[Health]:
        with self._lock:
            failure = self._admission_failure()
            if failure is not None:
                return failure
            return Found(dict(ready=True, data_mode=self._data_mode))

    def _admission_failure(self) -> Failure | None:
        if self._failed:
            return runtime_failure(FailureStatus.INTEGRITY_FAILURE, "STARTUP_FAILED",
                                   "Runtime recovery did not establish service readiness.")
        if not self._ready or self._closed or self._stop_requested():
            return runtime_failure(FailureStatus.UNAVAILABLE, "NOT_READY",
                                   "Product operations are not being accepted.")
        return None

    def call(self, operation: Callable[[Service], Result]) -> Result:
        with self._lock:
            failure = self._admission_failure()
            if failure is not None:
                return failure
            if not self._slots.acquire(blocking=False):
                return runtime_failure(FailureStatus.UNAVAILABLE, "BUSY",
                                       "Product operation capacity is temporarily exhausted.")
            task = self._executor.submit(self._invoke, operation)
            task.add_done_callback(lambda _: self._slots.release())
        return task.result()

    def _invoke(self, operation: Callable[[Service], Result]) -> Result:
        assert self._service is not None
        return operation(self._service)

    def begin_drain(self) -> None:
        with self._lock:
            self._ready = False

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._ready = False
            cleanup = self._executor.submit(self._resources.close)
        try:
            cleanup.result()
        finally:
            self._executor.shutdown()


class _AdapterLane:
    def __init__(self, name: str, capacity: int, *, workers: int = 1) -> None:
        self._executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix=name)
        self._slots = BoundedSemaphore(capacity)

    def submit(self, operation, *args):
        if not self._slots.acquire(blocking=False):
            return None
        try:
            task = self._executor.submit(operation, *args)
        except RuntimeError:
            self._slots.release()
            return None
        task.add_done_callback(lambda _: self._slots.release())
        return task

    def close(self) -> None:
        self._executor.shutdown(wait=True, cancel_futures=True)


@dataclass(frozen=True)
class ProductOperations:
    incidents: IncidentReads
    rca: RcaReads
    workflow: HumanWorkflow


class ProductService:
    """The shared Native entry point used by HTTP and in-process consumers."""

    def __init__(self, runtime: ProductRuntime[ProductOperations], *,
                 candidate: CandidateHandoff | None = None,
                 mappings: ExternalMappingReads | None = None) -> None:
        self.runtime = runtime
        self._candidate = candidate
        self._mappings = mappings
        self._candidate_lane = _AdapterLane("product-candidate", 8) if candidate else None
        self._mapping_lane = _AdapterLane("product-mapping", 8, workers=2) if mappings else None

    def enqueue_candidate(self, revision: ResolutionRevision) -> None:
        if self._candidate_lane is None:
            return
        # Committed Revision is the recovery source if this optional notification cannot run.
        if self._candidate_lane.submit(self._notify_candidate, dict(revision)) is None:
            _LOG.warning("Candidate notification deferred to committed Revision reconciliation")

    def _notify_candidate(self, revision: ResolutionRevision) -> None:
        try:
            result = self._candidate.ensure_automatic_candidate(revision)
        except Exception:
            _LOG.warning("Candidate notification failed")
        else:
            if isinstance(result, Failure):
                _LOG.warning("Candidate notification did not confirm creation")

    def health(self) -> Result[Health]:
        return self.runtime.health()

    def list_incidents(self, view: IncidentView):
        return self.runtime.call(lambda ops: ops.incidents.list_incidents(view))

    def list_resolution_revisions(self, incident_id: str):
        return self.runtime.call(lambda ops: ops.incidents.list_resolution_revisions(incident_id))

    def read_incident(self, incident_id: str):
        result = self.runtime.call(lambda ops: ops.incidents.read_incident(incident_id))
        if isinstance(result, Failure) or self._mapping_lane is None:
            return result
        pending = {}
        for target in ("JIRA", "DISCORD"):
            for key, read, identifying_field in (
                (target.lower(), self._mappings.read_mapping, "external_id"),
                (target.lower() + "_delivery", self._mappings.read_delivery, "delivery_id"),
            ):
                task = self._mapping_lane.submit(self._mapping, read, incident_id, target, identifying_field)
                if task is not None:
                    pending[task] = key
        done, incomplete = wait(pending, timeout=0.25)
        for task in incomplete:
            task.cancel()
        completed = {pending[task]: task.result() for task in done if not task.cancelled()}
        return Found(dict(result.value, **completed))

    @staticmethod
    def _mapping(read, incident_id, target, identifying_field):
        try:
            result = read(incident_id, target)
            if isinstance(result, Found) and (
                result.value["incident_id"] != incident_id or result.value["target"] != target
                or not result.value[identifying_field]
            ):
                return failure(FailureStatus.INTEGRITY_FAILURE, target, "ADAPTER_SCOPE_CONFLICT",
                               "The integration returned a contradictory identity.",
                               disposition="REPAIR_REQUIRED")
            if not isinstance(result, (Found, Failure)):
                raise TypeError("Unexpected adapter result")
            return result
        except (KeyError, TypeError, AttributeError):
            return failure(FailureStatus.INTEGRITY_FAILURE, target, "INVALID_ADAPTER_RESULT",
                           "The integration result could not be verified.")
        except Exception:
            return failure(FailureStatus.UNAVAILABLE, target, "ADAPTER_UNAVAILABLE",
                           "The integration could not be reached.")

    def read_rca(self, incident_id: str):
        return self.runtime.call(lambda ops: ops.rca.read_rca(incident_id))

    def read_rca_version(self, incident_id: str, version_id: str):
        return self.runtime.call(lambda ops: ops.rca.read_rca_version(incident_id, version_id))

    def read_bounded_evidence(
        self, incident_id: str, *, version_id: str | None = None,
        evidence_snapshot_id: str | None = None, latest_capture: bool = False,
        limit: int = DEFAULT_EVIDENCE_LIMIT,
    ):
        return self.runtime.call(lambda ops: ops.rca.read_bounded_evidence(
            incident_id, version_id=version_id, evidence_snapshot_id=evidence_snapshot_id,
            latest_capture=latest_capture, limit=limit,
        ))

    def read_sop_references(self, incident_id: str, *, version_id: str | None = None):
        return self.runtime.call(lambda ops: ops.rca.read_sop_references(incident_id, version_id=version_id))

    def start_work(self, incident_id: str, request: WorkflowRequest):
        return self.runtime.call(lambda ops: ops.workflow.start_work(incident_id, request))

    def submit_resolution(self, incident_id: str, request: SubmitResolution):
        return self.runtime.call(lambda ops: ops.workflow.submit_resolution(incident_id, request))

    def review_attempt(self, incident_id: str, request: ReviewAttempt):
        return self.runtime.call(lambda ops: ops.workflow.review_attempt(incident_id, request))

    def read_operation(self, incident_id: str, workflow_operation_id: str):
        return self.runtime.call(lambda ops: ops.workflow.read_operation(incident_id, workflow_operation_id))

    def close(self) -> None:
        with ExitStack() as cleanup:
            if self._candidate_lane:
                cleanup.callback(self._candidate_lane.close)
            if self._mapping_lane:
                cleanup.callback(self._mapping_lane.close)
            self.runtime.close()
