"""Candidate operations over immutable Native resolution revisions."""

from datetime import datetime, timezone
from functools import wraps
import sqlite3
from uuid import uuid4

from product_api.service import valid_id
from product_contracts import Failure, FailureStatus, Found, ResolutionRevision, ResolutionRevisionReads

from .store import CandidateStore, InvalidStore


ENGINEERS = ("engineer-a", "engineer-b", "engineer-c")
PROFILES = (*ENGINEERS, "supervisor")


def problem(status, code, message, disposition="NON_RETRYABLE", field=None):
    return Failure(FailureStatus(status), {
        "source": "CANDIDATE", "code": code, "message": message,
        "retry_disposition": disposition, "field_path": field,
    })


def invalid(field):
    return problem("INVALID", "CANDIDATE_INVALID", "Invalid candidate field", field=field)


def integrity():
    return problem("INTEGRITY_FAILURE", "CANDIDATE_INTEGRITY",
                   "Candidate data or source requires repair", "REPAIR_REQUIRED")


def missing():
    return problem("NOT_FOUND", "CANDIDATE_NOT_FOUND", "Candidate or revision not found")


def unavailable():
    return problem("UNAVAILABLE", "CANDIDATE_UNAVAILABLE", "Candidate store unavailable", "RETRYABLE")


def storage_result(method):
    @wraps(method)
    def invoke(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except sqlite3.Error as exc:
            primary = (getattr(exc, "sqlite_errorcode", 0) or 0) & 255
            if primary in (5, 6, 8, 10, 13, 14):
                return unavailable()
            return integrity()
        except InvalidStore:
            return integrity()
    return invoke


def nonblank(value):
    return isinstance(value, str) and bool(value.strip()) and not any(
        "\ud800" <= character <= "\udfff" for character in value)


def opaque(value):
    return valid_id(value) and nonblank(value)


def positive(value):
    return type(value) is int and value > 0


def utc_now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def utc_timestamp(value):
    if not isinstance(value, str) or "T" not in value or not value.endswith("Z"):
        return False
    try:
        datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError:
        return False
    return True


def source_key(revision):
    return (revision["incident_id"], revision["revision"], revision["submitted_by"])


def candidate_key(candidate):
    return (candidate["incident_id"], candidate["resolution_revision"], candidate["submitted_by"])


class CandidateService:
    def __init__(self, store: CandidateStore, reads: ResolutionRevisionReads | None = None):
        self.store = store
        self.reads = reads

    @storage_result
    def initialize(self):
        self.store.initialize()
        return Found(True)

    def _revision(self, incident_id, revision_number):
        if self.reads is None:
            return unavailable()
        result = self.reads.list_resolution_revisions(incident_id)
        if isinstance(result, Failure):
            return result
        matching = [row for row in result.value if row["revision"] == revision_number]
        if not matching:
            return missing()
        if len(matching) != 1:
            return integrity()
        revision = matching[0]
        if (revision["incident_id"] != incident_id or not positive(revision["revision"])
                or not opaque(revision["resolution_submission_id"]) or not opaque(revision["submitted_by"])):
            return integrity()
        return Found(revision)

    @storage_result
    def ensure_automatic_candidate(self, revision):
        if not isinstance(revision, dict) or not ResolutionRevision.__annotations__.keys() <= revision.keys():
            return invalid("revision")
        for field in ("incident_id", "resolution_submission_id", "submitted_by"):
            if not opaque(revision.get(field)):
                return invalid(field)
        for field in ("actual_action", "resolution_note"):
            if not nonblank(revision.get(field)):
                return invalid(field)
        if not utc_timestamp(revision["submitted_at"]):
            return invalid("submitted_at")
        if revision.get("additional_note") is not None and not isinstance(revision["additional_note"], str):
            return invalid("additional_note")
        if not positive(revision.get("revision")):
            return invalid("revision")
        if revision.get("sop_followed") != "NO":
            return invalid("sop_followed")
        if not nonblank(revision.get("deviation_reason")):
            return invalid("deviation_reason")
        return self._create(revision, "AUTOMATIC", None, revision["deviation_reason"])

    @storage_result
    def create_manual(self, incident_id, resolution_revision, actor_profile_id, reason):
        for field, valid in (
            ("incident_id", opaque(incident_id)),
            ("resolution_revision", positive(resolution_revision)),
            ("actor_profile_id", actor_profile_id in PROFILES),
            ("reason", nonblank(reason)),
        ):
            if not valid:
                return invalid(field)
        source = self._revision(incident_id, resolution_revision)
        if isinstance(source, Failure):
            return source
        if actor_profile_id not in ENGINEERS or actor_profile_id != source.value["submitted_by"]:
            return problem("FORBIDDEN", "CANDIDATE_AUTHOR_REQUIRED", "Original submitter required")
        return self._create(source.value, "MANUAL", actor_profile_id, reason)

    def _create(self, revision, source, actor, reason):
        submission_id = revision["resolution_submission_id"]
        with self.store.connection(write=True) as db:
            existing = db.execute("SELECT * FROM candidate WHERE resolution_submission_id = ?",
                                  (submission_id,)).fetchone()
            if existing is not None:
                if candidate_key(existing) != source_key(revision):
                    return integrity()
                self._history(db, existing)
                candidate_id = existing["candidate_id"]
            else:
                candidate_id, now = str(uuid4()), utc_now()
                db.execute("""
                    INSERT INTO candidate (
                        candidate_id, resolution_submission_id, incident_id, resolution_revision,
                        submitted_by, creation_source, created_by, reason, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'PENDING', ?)
                    """, (candidate_id, submission_id, *source_key(revision), source, actor, reason, now))
                self._audit(db, candidate_id, "CREATED", actor, now, "PENDING", submission_id, None)
            return Found(dict(candidate_id=candidate_id, resolution_submission_id=submission_id))

    @staticmethod
    def _audit(db, candidate_id, action, actor, now, status, submission_id, operation_id):
        db.execute("""
            INSERT INTO audit (candidate_id, action, actor, occurred_at, resulting_status,
                               resolution_submission_id, review_operation_id)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (candidate_id, action, actor, now, status, submission_id, operation_id))

    @storage_result
    def list_candidates(self):
        with self.store.connection() as db:
            rows = [dict(row) for row in db.execute("SELECT * FROM candidate ORDER BY created_at, candidate_id")]
            for row in rows:
                self._history(db, row)
            return Found(rows)

    def _source(self, candidate):
        result = self._revision(candidate["incident_id"], candidate["resolution_revision"])
        if isinstance(result, Found):
            revision = result.value
            if (source_key(revision) != candidate_key(candidate)
                    or revision["resolution_submission_id"] != candidate["resolution_submission_id"]):
                return integrity()
        return result

    @storage_result
    def detail(self, candidate_id):
        with self.store.connection() as db:
            row = db.execute("SELECT * FROM candidate WHERE candidate_id = ?", (candidate_id,)).fetchone()
            if row is None:
                return missing()
            candidate = dict(row)
            audit, receipt = self._history(db, candidate)
        return Found({**candidate, "resolution": self._source(candidate), "audit": audit,
                      "review_receipt": receipt})

    @staticmethod
    def _history(db, candidate):
        candidate_id = candidate["candidate_id"]
        audit = [dict(entry) for entry in db.execute(
            "SELECT * FROM audit WHERE candidate_id = ? ORDER BY audit_id", (candidate_id,))]
        row = db.execute("SELECT * FROM receipt WHERE candidate_id = ?", (candidate_id,)).fetchone()
        receipt = dict(row) if row else None
        pending = candidate["status"] == "PENDING"
        if (len(audit) != (1 if pending else 2) or pending != (receipt is None)
                or not all(valid_id(candidate[key]) for key in
                           ("candidate_id", "incident_id", "resolution_submission_id", "submitted_by"))
                or not positive(candidate["resolution_revision"]) or not nonblank(candidate["reason"])
                or not utc_timestamp(candidate["created_at"])):
            raise InvalidStore
        for entry in audit:
            if entry["resolution_submission_id"] != candidate["resolution_submission_id"]:
                raise InvalidStore
        created = audit[0]
        if (created["action"], created["actor"], created["occurred_at"], created["resulting_status"],
                created["review_operation_id"]) != (
                "CREATED", candidate["created_by"], candidate["created_at"], "PENDING", None):
            raise InvalidStore
        if receipt:
            reviewed = audit[1]
            if ((receipt["decision"], receipt["reviewed_by"], receipt["reviewed_at"], receipt["review_note"])
                    != (candidate["status"], candidate["reviewed_by"], candidate["reviewed_at"], candidate["review_note"])
                    or not utc_timestamp(receipt["reviewed_at"])
                    or (reviewed["action"], reviewed["actor"], reviewed["occurred_at"],
                        reviewed["resulting_status"], reviewed["review_operation_id"])
                    != ("REVIEWED", receipt["reviewed_by"], receipt["reviewed_at"],
                        receipt["decision"], receipt["review_operation_id"])):
                raise InvalidStore
        return audit, receipt

    @storage_result
    def review(self, candidate_id, review_operation_id, actor_profile_id, decision, review_note):
        if not opaque(review_operation_id):
            return invalid("review_operation_id")
        if actor_profile_id not in PROFILES:
            return invalid("actor_profile_id")
        if actor_profile_id != "supervisor":
            return problem("FORBIDDEN", "CANDIDATE_SUPERVISOR_REQUIRED", "Supervisor required")
        if decision not in ("APPROVED", "REJECTED"):
            return invalid("decision")
        if not nonblank(review_note):
            return invalid("review_note")
        intent = (candidate_id, decision, actor_profile_id, review_note)
        with self.store.connection() as db:
            replay = self._replay(db, review_operation_id, intent)
            if replay is not None:
                return replay
            row = db.execute("SELECT * FROM candidate WHERE candidate_id = ?", (candidate_id,)).fetchone()
            if row is None:
                return missing()
            candidate = dict(row)
            self._history(db, candidate)
        terminal = problem("CONFLICT", "CANDIDATE_REVIEW_CONFLICT", "Candidate already reviewed")
        if candidate["status"] != "PENDING":
            return terminal
        source = self._source(candidate)
        if isinstance(source, Failure):
            return source
        with self.store.connection(write=True) as db:
            replay = self._replay(db, review_operation_id, intent)
            if replay is not None:
                return replay
            now = utc_now()
            changed = db.execute("""
                UPDATE candidate SET status = ?, reviewed_by = ?, reviewed_at = ?, review_note = ?
                WHERE candidate_id = ? AND status = 'PENDING'
                """, (decision, actor_profile_id, now, review_note, candidate_id)).rowcount
            if not changed:
                return terminal
            receipt = dict(review_operation_id=review_operation_id, candidate_id=candidate_id,
                           decision=decision, reviewed_by=actor_profile_id, reviewed_at=now,
                           review_note=review_note)
            db.execute("""
                INSERT INTO receipt VALUES (:review_operation_id, :candidate_id, :decision,
                                            :reviewed_by, :reviewed_at, :review_note)
                """, receipt)
            self._audit(db, candidate_id, "REVIEWED", actor_profile_id, now, decision,
                        candidate["resolution_submission_id"], review_operation_id)
            return Found(receipt)

    def _replay(self, db, operation_id, intent):
        row = db.execute("SELECT * FROM receipt WHERE review_operation_id = ?", (operation_id,)).fetchone()
        if row is not None:
            candidate = db.execute("SELECT * FROM candidate WHERE candidate_id = ?",
                                   (row["candidate_id"],)).fetchone()
            if candidate is None:
                raise InvalidStore
            self._history(db, candidate)
            previous = (row["candidate_id"], row["decision"], row["reviewed_by"], row["review_note"])
            if previous == intent:
                return Found(dict(row))
            return problem("CONFLICT", "CANDIDATE_REVIEW_RECEIPT_CONFLICT",
                           "Review operation identifies a different intent", "REPAIR_REQUIRED")
        return None
