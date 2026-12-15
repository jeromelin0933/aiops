"""Durable, domain-independent mappings and external-delivery obligations.

This store is intentionally separate from Incident/RCA persistence. It stores
only adapter-owned references and the minimum facts needed to resume delivery.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from product_contracts import (
    DeliveryState,
    DeliveryTarget,
    Failure,
    FailureStatus,
    Found,
    MappingReference,
    Result,
    SourceError,
)


InternalStatus = Literal[
    "PENDING", "IN_FLIGHT", "DELIVERED", "FAILED", "OUTCOME_UNKNOWN"
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _as_utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _delivery_id(
    incident_id: str, target: DeliveryTarget, action: str, source_identity: str, round_number: int
) -> str:
    seed = _canonical([incident_id, target, action, source_identity, round_number])
    return "dly-" + hashlib.sha256(seed.encode("utf-8")).hexdigest()


def _safe_message(message: str | None) -> str | None:
    if message is None:
        return None
    # Error text is for local repair diagnostics; never persist common secret
    # forms or unbounded provider response bodies.
    value = re.sub(r"(?i)bearer\s+[A-Za-z0-9._~+/-]+=*", "Bearer [REDACTED]", message)
    value = re.sub(r"(?i)basic\s+[A-Za-z0-9+/]+=*", "Basic [REDACTED]", value)
    value = re.sub(r"(?i)(authorization\s*[:=]\s*)([^\s,;]+(?:\s+[^\s,;]+)?)", r"\1[REDACTED]", value)
    value = re.sub(r"(?i)(token|password|secret)=([^\s&]+)", r"\1=[REDACTED]", value)
    value = re.sub(r"(?i)(https?://)[^/@\s:]+:[^/@\s]+@", r"\1[REDACTED]@", value)
    return value[:500]


def _failure(
    status: FailureStatus, code: str, message: str, *, source: str = "ADAPTER_STORE"
) -> Failure:
    return Failure(
        status=status,
        error={
            "source": source,
            "code": code,
            "retry_disposition": "REPAIR_REQUIRED"
            if status == FailureStatus.INTEGRITY_FAILURE
            else None,
            "message": _safe_message(message) or code,
            "field_path": None,
        },
    )


@dataclass(frozen=True, slots=True)
class DeliveryRecord:
    delivery_id: str
    incident_id: str
    target: DeliveryTarget
    action: str
    source_identity: str
    round_number: int
    payload: dict[str, Any]
    status: InternalStatus
    attempt_count: int
    retry_after: str | None
    retry_disposition: str | None
    error: SourceError | None
    external_id: str | None
    operator_reason: str | None
    active: bool
    created_at: str
    updated_at: str

    def wire_state(self) -> DeliveryState:
        state: Literal["PENDING", "DELIVERED", "FAILED", "OUTCOME_UNKNOWN"]
        state = "PENDING" if self.status == "IN_FLIGHT" else self.status
        return {
            "incident_id": self.incident_id,
            "target": self.target,
            "delivery_id": self.delivery_id,
            "status": state,
            "updated_at": self.updated_at,
            "error": self.error,
        }


@dataclass(frozen=True, slots=True)
class DeliverySpec:
    incident_id: str
    target: DeliveryTarget
    action: str
    source_identity: str
    payload: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ExternalMapping:
    reference: MappingReference
    server_id: str | None = None
    thread_id: str | None = None


class AdapterStore:
    """SQLite implementation of ExternalMappingReads and the store half of
    ExternalDelivery.

    Construct this with an adapter-owned path. Formal Host composition must
    choose and preserve its own path; this class never discovers Domain DBs.
    """

    MAX_AUTOMATIC_ATTEMPTS = 3

    def __init__(self, path: str | Path, *, read_only: bool = False) -> None:
        value = str(path)
        if not value:
            raise ValueError("adapter database path is required")
        self.path = value
        self.read_only = read_only
        if read_only and value == ":memory:":
            raise ValueError("read-only adapter store requires a persistent database path")
        if value != ":memory:" and not read_only:
            Path(value).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        if read_only:
            uri = Path(value).expanduser().resolve().as_uri() + "?mode=ro"
            self._conn = sqlite3.connect(
                uri, uri=True, timeout=10, isolation_level=None, check_same_thread=False
            )
        else:
            self._conn = sqlite3.connect(value, timeout=10, isolation_level=None, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.execute("PRAGMA busy_timeout = 10000")
        if value != ":memory:" and not read_only:
            self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.execute("PRAGMA synchronous = FULL")
        if not read_only:
            self._create_schema()

    def _create_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS external_mappings (
                    incident_id TEXT NOT NULL,
                    target TEXT NOT NULL CHECK (target IN ('JIRA', 'DISCORD')),
                    external_id TEXT NOT NULL,
                    display_id TEXT NOT NULL,
                    url TEXT,
                    server_id TEXT,
                    thread_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (incident_id, target),
                    UNIQUE (target, external_id),
                    UNIQUE (server_id, thread_id),
                    CHECK ((target = 'DISCORD' AND server_id IS NOT NULL AND thread_id IS NOT NULL)
                        OR (target = 'JIRA' AND server_id IS NULL AND thread_id IS NULL))
                );

                CREATE TABLE IF NOT EXISTS delivery_obligations (
                    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    delivery_id TEXT NOT NULL UNIQUE,
                    incident_id TEXT NOT NULL,
                    target TEXT NOT NULL CHECK (target IN ('JIRA', 'DISCORD')),
                    action TEXT NOT NULL,
                    source_identity TEXT NOT NULL,
                    round_number INTEGER NOT NULL CHECK (round_number >= 1),
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL CHECK (status IN
                        ('PENDING', 'IN_FLIGHT', 'DELIVERED', 'FAILED', 'OUTCOME_UNKNOWN')),
                    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count BETWEEN 0 AND 3),
                    retry_after TEXT,
                    retry_disposition TEXT,
                    error_source TEXT,
                    error_code TEXT,
                    error_message TEXT,
                    error_field_path TEXT,
                    external_id TEXT,
                    operator_reason TEXT,
                    active INTEGER NOT NULL DEFAULT 1 CHECK (active IN (0, 1)),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (incident_id, target, action, source_identity, round_number)
                );
                CREATE INDEX IF NOT EXISTS delivery_latest_idx
                    ON delivery_obligations (incident_id, target, row_id DESC);
                CREATE INDEX IF NOT EXISTS delivery_pending_idx
                    ON delivery_obligations (status, active, retry_after, row_id);
                CREATE TABLE IF NOT EXISTS projection_checkpoints (
                    incident_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    updated_at_utc TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _transaction(self):
        """Internal context manager supplied as a generator context."""
        from contextlib import contextmanager

        @contextmanager
        def manager():
            if self.read_only:
                raise PermissionError("adapter store was opened read-only")
            with self._lock:
                self._conn.execute("BEGIN IMMEDIATE")
                try:
                    yield self._conn
                except Exception:
                    self._conn.rollback()
                    raise
                else:
                    self._conn.commit()

        return manager()

    @staticmethod
    def _record(row: sqlite3.Row) -> DeliveryRecord:
        error = None
        if row["error_code"]:
            error = {
                "source": row["error_source"] or "ADAPTER",
                "code": row["error_code"],
                "retry_disposition": row["retry_disposition"],
                "message": row["error_message"] or row["error_code"],
                "field_path": row["error_field_path"],
            }
        return DeliveryRecord(
            delivery_id=row["delivery_id"],
            incident_id=row["incident_id"],
            target=row["target"],
            action=row["action"],
            source_identity=row["source_identity"],
            round_number=row["round_number"],
            payload=json.loads(row["payload_json"]),
            status=row["status"],
            attempt_count=row["attempt_count"],
            retry_after=row["retry_after"],
            retry_disposition=row["retry_disposition"],
            error=error,
            external_id=row["external_id"],
            operator_reason=row["operator_reason"],
            active=bool(row["active"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def ensure_obligation(self, spec: DeliverySpec, *, operator_reason: str | None = None) -> DeliveryRecord:
        if not spec.incident_id or not spec.action or not spec.source_identity:
            raise ValueError("incident_id, action and source_identity are required")
        now = utc_now()
        payload_json = _canonical(spec.payload)
        with self._transaction() as conn:
            existing = conn.execute(
                "SELECT * FROM delivery_obligations WHERE incident_id=? AND target=? AND action=? "
                "AND source_identity=? ORDER BY round_number DESC LIMIT 1",
                (spec.incident_id, spec.target, spec.action, spec.source_identity),
            ).fetchone()
            if existing:
                if existing["payload_json"] != payload_json:
                    if existing["status"] == "PENDING" and existing["attempt_count"] == 0:
                        conn.execute(
                            "UPDATE delivery_obligations SET payload_json=?, updated_at=? WHERE delivery_id=?",
                            (payload_json, now, existing["delivery_id"]),
                        )
                        existing = conn.execute(
                            "SELECT * FROM delivery_obligations WHERE delivery_id=?",
                            (existing["delivery_id"],),
                        ).fetchone()
                    else:
                        raise ValueError("delivery identity reused with a different committed payload")
                return self._record(existing)
            round_number = 1
            delivery_id = _delivery_id(
                spec.incident_id, spec.target, spec.action, spec.source_identity, round_number
            )
            conn.execute(
                "INSERT INTO delivery_obligations (delivery_id,incident_id,target,action,source_identity,"
                "round_number,payload_json,status,operator_reason,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,'PENDING',?,?,?)",
                (
                    delivery_id,
                    spec.incident_id,
                    spec.target,
                    spec.action,
                    spec.source_identity,
                    round_number,
                    payload_json,
                    _safe_message(operator_reason),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            return self._record(row)

    def get_record(self, delivery_id: str) -> DeliveryRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
        return self._record(row) if row else None

    def latest_record(self, incident_id: str, target: DeliveryTarget) -> DeliveryRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM delivery_obligations WHERE incident_id=? AND target=? AND active=1 "
                "ORDER BY row_id DESC LIMIT 1",
                (incident_id, target),
            ).fetchone()
        return self._record(row) if row else None

    def find_delivery(
        self,
        incident_id: str,
        target: DeliveryTarget,
        action: str,
        source_identity: str,
    ) -> DeliveryRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM delivery_obligations WHERE incident_id=? AND target=? AND action=? "
                "AND source_identity=? ORDER BY round_number DESC LIMIT 1",
                (incident_id, target, action, source_identity),
            ).fetchone()
        return self._record(row) if row else None

    def list_pending(self, *, limit: int = 100) -> list[DeliveryRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM delivery_obligations WHERE active=1 AND status='PENDING' "
                "ORDER BY row_id LIMIT ?",
                (max(1, min(limit, 1000)),),
            ).fetchall()
        return [self._record(row) for row in rows]

    def list_unknown(self, *, incident_id: str | None = None, limit: int = 100) -> list[DeliveryRecord]:
        query = "SELECT * FROM delivery_obligations WHERE active=1 AND status='OUTCOME_UNKNOWN'"
        parameters: tuple[Any, ...] = ()
        if incident_id is not None:
            query += " AND incident_id=?"
            parameters = (incident_id,)
        query += " ORDER BY row_id LIMIT ?"
        parameters += (max(1, min(limit, 1000)),)
        with self._lock:
            rows = self._conn.execute(query, parameters).fetchall()
        return [self._record(row) for row in rows]

    def claim(self, delivery_id: str, *, now: str | None = None) -> DeliveryRecord | None:
        moment = now or utc_now()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            if not row or not row["active"] or row["status"] != "PENDING":
                return None
            if row["attempt_count"] >= self.MAX_AUTOMATIC_ATTEMPTS:
                return None
            if row["retry_after"] and _as_utc(row["retry_after"]) > _as_utc(moment):
                return None
            count = row["attempt_count"] + 1
            conn.execute(
                "UPDATE delivery_obligations SET status='IN_FLIGHT',attempt_count=?,updated_at=? "
                "WHERE delivery_id=? AND status='PENDING'",
                (count, moment, delivery_id),
            )
            updated = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            return self._record(updated)

    def retry_known_failure(self, delivery_id: str, *, now: str | None = None) -> bool:
        moment = now or utc_now()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            if not row or row["status"] != "FAILED" or not row["active"]:
                return False
            if row["retry_disposition"] not in ("RETRYABLE", "SAME_OPERATION_ONLY"):
                return False
            if row["attempt_count"] >= self.MAX_AUTOMATIC_ATTEMPTS:
                return False
            if row["retry_after"] and _as_utc(row["retry_after"]) > _as_utc(moment):
                return False
            conn.execute(
                "UPDATE delivery_obligations SET status='PENDING',updated_at=? WHERE delivery_id=?",
                (moment, delivery_id),
            )
            return True

    def retry_confirmed_absence(self, delivery_id: str, *, now: str | None = None) -> bool:
        """Permit retry only after a provider proves the external effect absent."""
        moment = now or utc_now()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            if not row or row["status"] != "OUTCOME_UNKNOWN" or not row["active"]:
                return False
            if row["attempt_count"] >= self.MAX_AUTOMATIC_ATTEMPTS:
                return False
            conn.execute(
                "UPDATE delivery_obligations SET status='PENDING',retry_after=NULL,updated_at=? "
                "WHERE delivery_id=?",
                (moment, delivery_id),
            )
            return True

    def record_failure(
        self,
        delivery_id: str,
        error: SourceError,
        *,
        retry_after: str | None = None,
        now: str | None = None,
    ) -> DeliveryRecord:
        return self._record_outcome(
            delivery_id,
            "FAILED",
            error=error,
            retry_after=retry_after,
            now=now,
        )

    def record_unknown(
        self,
        delivery_id: str,
        error: SourceError | None = None,
        *,
        now: str | None = None,
    ) -> DeliveryRecord:
        return self._record_outcome(delivery_id, "OUTCOME_UNKNOWN", error=error, now=now)

    def record_repair(
        self, delivery_id: str, error: SourceError, *, now: str | None = None
    ) -> DeliveryRecord:
        """Keep a contradictory or conflicting result unknown and diagnosable."""
        moment = now or utc_now()
        with self._transaction() as conn:
            conn.execute(
                "UPDATE delivery_obligations SET status='OUTCOME_UNKNOWN',error_source=?,error_code=?,"
                "error_message=?,error_field_path=?,retry_disposition='REPAIR_REQUIRED',updated_at=? "
                "WHERE delivery_id=? AND status IN ('IN_FLIGHT','OUTCOME_UNKNOWN')",
                (
                    error["source"],
                    error["code"],
                    _safe_message(error["message"]),
                    error["field_path"],
                    moment,
                    delivery_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            if not row:
                raise KeyError(delivery_id)
            return self._record(row)

    def _record_outcome(
        self,
        delivery_id: str,
        status: Literal["FAILED", "OUTCOME_UNKNOWN"],
        *,
        error: SourceError | None,
        retry_after: str | None = None,
        now: str | None = None,
    ) -> DeliveryRecord:
        moment = now or utc_now()
        source = error["source"] if error else None
        code = error["code"] if error else None
        disposition = error["retry_disposition"] if error else None
        message = _safe_message(error["message"]) if error else None
        field_path = error["field_path"] if error else None
        with self._transaction() as conn:
            conn.execute(
                "UPDATE delivery_obligations SET status=?,retry_after=?,retry_disposition=?,error_source=?,"
                "error_code=?,error_message=?,error_field_path=?,updated_at=? WHERE delivery_id=? "
                "AND status='IN_FLIGHT'",
                (
                    status,
                    retry_after,
                    disposition,
                    source,
                    code,
                    message,
                    field_path,
                    moment,
                    delivery_id,
                ),
            )
            row = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            if not row:
                raise KeyError(delivery_id)
            return self._record(row)

    def complete(
        self,
        delivery_id: str,
        *,
        external_id: str | None = None,
        mapping: ExternalMapping | None = None,
        now: str | None = None,
    ) -> DeliveryRecord:
        moment = now or utc_now()
        with self._transaction() as conn:
            row = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            if not row:
                raise KeyError(delivery_id)
            if mapping:
                self._put_mapping(conn, mapping, moment)
                external_id = mapping.reference["external_id"]
            conn.execute(
                "UPDATE delivery_obligations SET status='DELIVERED',external_id=?,retry_after=NULL,"
                "retry_disposition=NULL,error_source=NULL,error_code=NULL,error_message=NULL,"
                "error_field_path=NULL,updated_at=? WHERE delivery_id=?",
                (external_id, moment, delivery_id),
            )
            updated = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            return self._record(updated)

    def recover_inflight(self, *, now: str | None = None) -> int:
        """Call once before a single worker starts; never replay in-flight work."""
        moment = now or utc_now()
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE delivery_obligations SET status='OUTCOME_UNKNOWN',updated_at=?,"
                "error_source='ADAPTER',error_code='PROCESS_RESTART_DURING_DELIVERY',"
                "retry_disposition='REPAIR_REQUIRED',"
                "error_message='Delivery was in flight at process restart' "
                "WHERE status='IN_FLIGHT'",
                (moment,),
            )
            return cursor.rowcount

    def start_retry_round(
        self, delivery_id: str, reason: str, *, now: str | None = None
    ) -> DeliveryRecord:
        explanation = _safe_message(reason)
        if not explanation or len(explanation.strip()) < 4:
            raise ValueError("a specific operator retry reason is required")
        moment = now or utc_now()
        with self._transaction() as conn:
            old = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (delivery_id,)
            ).fetchone()
            if not old:
                raise KeyError(delivery_id)
            if old["status"] != "FAILED" or old["attempt_count"] < self.MAX_AUTOMATIC_ATTEMPTS:
                raise ValueError("a new round requires an exhausted, known FAILED delivery")
            round_number = old["round_number"] + 1
            new_id = _delivery_id(
                old["incident_id"], old["target"], old["action"], old["source_identity"], round_number
            )
            existing = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (new_id,)
            ).fetchone()
            if existing:
                if existing["operator_reason"] != explanation:
                    raise ValueError("retry round already exists with a different operator reason")
                return self._record(existing)
            conn.execute(
                "INSERT INTO delivery_obligations (delivery_id,incident_id,target,action,source_identity,"
                "round_number,payload_json,status,operator_reason,created_at,updated_at) "
                "VALUES (?,?,?,?,?,?,?,'PENDING',?,?,?)",
                (
                    new_id,
                    old["incident_id"],
                    old["target"],
                    old["action"],
                    old["source_identity"],
                    round_number,
                    old["payload_json"],
                    explanation,
                    moment,
                    moment,
                ),
            )
            row = conn.execute(
                "SELECT * FROM delivery_obligations WHERE delivery_id=?", (new_id,)
            ).fetchone()
            return self._record(row)

    def supersede_unstarted(self, incident_id: str, target: DeliveryTarget, action: str, keep: str) -> int:
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE delivery_obligations SET active=0,updated_at=? WHERE incident_id=? AND target=? "
                "AND action=? AND delivery_id<>? AND status='PENDING' AND active=1",
                (utc_now(), incident_id, target, action, keep),
            )
            return cursor.rowcount

    def deactivate_unstarted(self, delivery_id: str) -> bool:
        with self._transaction() as conn:
            cursor = conn.execute(
                "UPDATE delivery_obligations SET active=0,updated_at=? WHERE delivery_id=? "
                "AND status='PENDING' AND active=1",
                (utc_now(), delivery_id),
            )
            return cursor.rowcount == 1

    def read_mapping(self, incident_id: str, target: DeliveryTarget) -> Result[MappingReference]:
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM external_mappings WHERE incident_id=? AND target=?",
                    (incident_id, target),
                ).fetchone()
        except sqlite3.Error:
            return _failure(FailureStatus.UNAVAILABLE, "ADAPTER_STORE_UNAVAILABLE", "Adapter store could not be read")
        if not row:
            return _failure(FailureStatus.NOT_FOUND, "MAPPING_NOT_FOUND", "No confirmed mapping exists")
        if not row["external_id"] or not row["display_id"]:
            return _failure(FailureStatus.INTEGRITY_FAILURE, "MAPPING_INCOMPLETE", "Stored mapping is incomplete")
        if target == "DISCORD" and (not row["server_id"] or not row["thread_id"]):
            return _failure(FailureStatus.INTEGRITY_FAILURE, "THREAD_MAPPING_INCOMPLETE", "Stored thread mapping is incomplete")
        return Found(
            {
                "incident_id": row["incident_id"],
                "target": row["target"],
                "external_id": row["external_id"],
                "display_id": row["display_id"],
                "url": row["url"],
            }
        )

    def read_thread_mapping(self, incident_id: str) -> Result[ExternalMapping]:
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM external_mappings WHERE incident_id=? AND target='DISCORD'",
                    (incident_id,),
                ).fetchone()
        except sqlite3.Error:
            return _failure(FailureStatus.UNAVAILABLE, "ADAPTER_STORE_UNAVAILABLE", "Adapter thread mapping could not be read")
        if not row:
            return _failure(FailureStatus.NOT_FOUND, "THREAD_MAPPING_NOT_FOUND", "No confirmed thread mapping exists")
        if not row["server_id"] or not row["thread_id"] or row["external_id"] != row["thread_id"]:
            return _failure(FailureStatus.INTEGRITY_FAILURE, "THREAD_MAPPING_INCOMPLETE", "Stored thread mapping is inconsistent")
        return Found(
            ExternalMapping(
                reference={
                    "incident_id": row["incident_id"],
                    "target": "DISCORD",
                    "external_id": row["external_id"],
                    "display_id": row["display_id"],
                    "url": row["url"],
                },
                server_id=row["server_id"],
                thread_id=row["thread_id"],
            )
        )

    def read_delivery(self, incident_id: str, target: DeliveryTarget) -> Result[DeliveryState]:
        try:
            with self._lock:
                row = self._conn.execute(
                    "SELECT * FROM delivery_obligations WHERE incident_id=? AND target=? AND active=1 "
                    "ORDER BY row_id DESC LIMIT 1",
                    (incident_id, target),
                ).fetchone()
        except sqlite3.Error:
            return _failure(FailureStatus.UNAVAILABLE, "ADAPTER_STORE_UNAVAILABLE", "Adapter store could not be read")
        if not row:
            return _failure(FailureStatus.NOT_FOUND, "DELIVERY_NOT_FOUND", "No delivery obligation exists")
        return Found(self._record(row).wire_state())

    def resolve_thread_incident(self, server_id: str, thread_id: str) -> Result[str]:
        try:
            with self._lock:
                rows = self._conn.execute(
                    "SELECT incident_id FROM external_mappings WHERE target='DISCORD' AND server_id=? AND thread_id=?",
                    (server_id, thread_id),
                ).fetchall()
        except sqlite3.Error:
            return _failure(FailureStatus.UNAVAILABLE, "THREAD_SCOPE_UNAVAILABLE", "Adapter thread mapping could not be read")
        if len(rows) == 0:
            return _failure(FailureStatus.NOT_FOUND, "THREAD_SCOPE_NOT_FOUND", "No confirmed thread mapping exists")
        if len(rows) != 1:
            return _failure(FailureStatus.INTEGRITY_FAILURE, "THREAD_SCOPE_AMBIGUOUS", "Thread maps to multiple incidents")
        return Found(rows[0]["incident_id"])

    def _put_mapping(self, conn: sqlite3.Connection, mapping: ExternalMapping, moment: str) -> None:
        reference = mapping.reference
        if reference["target"] == "DISCORD":
            if not mapping.server_id or not mapping.thread_id:
                raise ValueError("Discord mapping requires server_id and thread_id")
            if reference["external_id"] != mapping.thread_id:
                raise ValueError("Discord external_id must be its primary thread_id")
        elif mapping.server_id is not None or mapping.thread_id is not None:
            raise ValueError("Jira mapping cannot contain Discord thread identity")
        old = conn.execute(
            "SELECT * FROM external_mappings WHERE incident_id=? AND target=?",
            (reference["incident_id"], reference["target"]),
        ).fetchone()
        values = (
            reference["external_id"],
            reference["display_id"],
            reference["url"],
            mapping.server_id,
            mapping.thread_id,
        )
        if old:
            old_values = (old["external_id"], old["display_id"], old["url"], old["server_id"], old["thread_id"])
            if old_values != values:
                raise ValueError("primary mapping is immutable and conflicts with existing mapping")
            conn.execute(
                "UPDATE external_mappings SET updated_at=? WHERE incident_id=? AND target=?",
                (moment, reference["incident_id"], reference["target"]),
            )
            return
        conn.execute(
            "INSERT INTO external_mappings (incident_id,target,external_id,display_id,url,server_id,thread_id,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                reference["incident_id"],
                reference["target"],
                reference["external_id"],
                reference["display_id"],
                reference["url"],
                mapping.server_id,
                mapping.thread_id,
                moment,
                moment,
            ),
        )

    def ensure_mapping(self, mapping: ExternalMapping, *, now: str | None = None) -> Result[MappingReference]:
        try:
            with self._transaction() as conn:
                self._put_mapping(conn, mapping, now or utc_now())
        except ValueError as exc:
            return _failure(FailureStatus.INTEGRITY_FAILURE, "MAPPING_CONFLICT", str(exc))
        except sqlite3.IntegrityError:
            return _failure(FailureStatus.INTEGRITY_FAILURE, "MAPPING_UNIQUENESS_CONFLICT", "External identity is already mapped")
        except sqlite3.Error:
            return _failure(FailureStatus.UNAVAILABLE, "ADAPTER_STORE_UNAVAILABLE", "Adapter mapping could not be persisted")
        return self.read_mapping(mapping.reference["incident_id"], mapping.reference["target"])

    def count(self, table: Literal["external_mappings", "delivery_obligations"]) -> int:
        if table not in ("external_mappings", "delivery_obligations"):
            raise ValueError(table)
        with self._lock:
            row = self._conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
        return int(row["n"])

    def accept_status_observation(self, incident_id: str, status: str, updated_at: str) -> bool:
        """Persist only monotonic lifecycle observations from Product reads.

        A stale Product replica must not move a Jira projection backwards,
        including after the adapter process restarts.
        """
        order = {"OPEN": 0, "ASSIGNED": 1, "IN_PROGRESS": 2, "AWAITING_REVIEW": 3, "CLOSED": 4}
        if not incident_id or status not in order:
            return False
        try:
            observed_time = _as_utc(updated_at)
        except (TypeError, ValueError):
            return False
        with self._transaction() as conn:
            current = conn.execute(
                "SELECT status, updated_at_utc FROM projection_checkpoints WHERE incident_id=?",
                (incident_id,),
            ).fetchone()
            if current:
                current_time = _as_utc(current["updated_at_utc"])
                if observed_time < current_time or order[status] < order[current["status"]]:
                    return False
            conn.execute(
                "INSERT INTO projection_checkpoints (incident_id,status,updated_at,updated_at_utc) "
                "VALUES (?,?,?,?) ON CONFLICT(incident_id) DO UPDATE SET "
                "status=excluded.status,updated_at=excluded.updated_at,updated_at_utc=excluded.updated_at_utc",
                (incident_id, status, updated_at, observed_time.isoformat()),
            )
            return True
