"""Candidate-owned SQLite records, receipts and audit."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3

_TABLES = (
    """CREATE TABLE candidate (
        candidate_id TEXT PRIMARY KEY NOT NULL,
        incident_id TEXT NOT NULL,
        resolution_submission_id TEXT UNIQUE NOT NULL,
        resolution_revision INTEGER NOT NULL CHECK (resolution_revision > 0),
        creation_source TEXT NOT NULL CHECK (creation_source IN ('AUTOMATIC', 'MANUAL')),
        submitted_by TEXT NOT NULL,
        created_by TEXT,
        reason TEXT NOT NULL CHECK (length(trim(reason)) > 0),
        status TEXT NOT NULL CHECK (status IN ('PENDING', 'APPROVED', 'REJECTED')),
        created_at TEXT NOT NULL,
        reviewed_by TEXT,
        reviewed_at TEXT,
        review_note TEXT,
        CHECK ((creation_source = 'AUTOMATIC' AND created_by IS NULL)
            OR (creation_source = 'MANUAL' AND created_by IS NOT NULL AND created_by = submitted_by)),
        CHECK ((status = 'PENDING' AND reviewed_by IS NULL AND reviewed_at IS NULL AND review_note IS NULL)
            OR (status != 'PENDING' AND reviewed_by IS NOT NULL AND reviewed_by = 'supervisor' AND reviewed_at IS NOT NULL
                AND review_note IS NOT NULL AND length(trim(review_note)) > 0))
    )""",
    """CREATE TABLE receipt (
        review_operation_id TEXT PRIMARY KEY NOT NULL,
        candidate_id TEXT UNIQUE NOT NULL REFERENCES candidate(candidate_id),
        decision TEXT NOT NULL CHECK (decision IN ('APPROVED', 'REJECTED')),
        reviewed_by TEXT NOT NULL,
        reviewed_at TEXT NOT NULL,
        review_note TEXT NOT NULL
    )""",
    """CREATE TABLE audit (
        audit_id INTEGER PRIMARY KEY,
        candidate_id TEXT NOT NULL REFERENCES candidate(candidate_id),
        action TEXT NOT NULL CHECK (action IN ('CREATED', 'REVIEWED')),
        actor TEXT,
        occurred_at TEXT NOT NULL,
        resulting_status TEXT NOT NULL,
        resolution_submission_id TEXT NOT NULL,
        review_operation_id TEXT REFERENCES receipt(review_operation_id),
        UNIQUE(candidate_id, action)
    )""",
)


class InvalidStore(Exception):
    pass


class CandidateStore:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self, *, write=False):
        mode = "rw" if write else "ro"
        db = sqlite3.connect(self.path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=1)
        db.row_factory = sqlite3.Row
        try:
            with db:
                db.execute("PRAGMA foreign_keys = ON")
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version != 1:
                    raise InvalidStore
                self._check_schema(db)
                yield db
        finally:
            db.close()

    def initialize(self):
        db = sqlite3.connect(self.path, timeout=1)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 1:
                    self._check_schema(db)
                    return
                if version != 0 or db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                    raise InvalidStore
                for declaration in _TABLES:
                    db.execute(declaration)
                db.execute("PRAGMA user_version = 1")
        finally:
            db.close()

    @staticmethod
    def _check_schema(db):
        def normalize(sql):
            return " ".join(sql.split())

        expected = {normalize(declaration) for declaration in _TABLES}
        actual = set()
        for kind, sql in db.execute("SELECT type, sql FROM sqlite_master WHERE name NOT GLOB 'sqlite_*'"):
            if kind != "table" or not sql:
                raise InvalidStore
            actual.add(normalize(sql))
        if actual != expected:
            raise InvalidStore
