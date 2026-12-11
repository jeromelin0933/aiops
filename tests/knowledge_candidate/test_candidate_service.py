from concurrent.futures import ThreadPoolExecutor
import sqlite3

from knowledge_candidate.recovery import CandidateRecovery
from knowledge_candidate.service import CandidateService, unavailable
from knowledge_candidate.store import CandidateStore
from product_contracts import Found


FIRST = {
    "incident_id": "closed", "revision": 1, "resolution_submission_id": "submission-1",
    "submitted_by": "engineer-a", "submitted_at": "2026-12-11T05:00:00Z",
    "actual_action": "Restarted", "resolution_note": "Checked recovery",
    "sop_followed": "NO", "deviation_reason": "Missing prerequisite",
    "additional_note": None,
}
SECOND = {
    **FIRST, "revision": 2, "resolution_submission_id": "submission-2",
    "sop_followed": "YES", "deviation_reason": None,
}


class Reads:
    failing = False

    def list_incidents(self, view):
        return Found([] if view == "active" else [{"incident_id": "closed"}])

    def list_resolution_revisions(self, incident_id):
        assert incident_id == "closed"
        return unavailable() if self.failing else Found([FIRST, SECOND])


def test_concurrent_creation_and_durable_review(tmp_path):
    reads = Reads()
    store = CandidateStore(tmp_path / "candidate.db")
    service = CandidateService(store, reads)
    assert service.initialize().status == "FOUND"
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(service.ensure_automatic_candidate, [FIRST] * 8))
    assert all(result == results[0] for result in results)
    candidate_id = results[0].value["candidate_id"]
    assert service.create_manual("closed", 1, "engineer-b", "Other reason").status == "FORBIDDEN"
    assert service.create_manual("closed", 1, "engineer-a", "Other reason") == results[0]
    separate = service.create_manual("closed", 2, "engineer-a", "Different rationale")
    assert separate.value["candidate_id"] != candidate_id
    assert service.review(candidate_id, "review", "engineer-a", "APPROVED", "Verified").status == "FORBIDDEN"
    reads.failing = True
    assert service.detail(candidate_id).value["resolution"].status == "UNAVAILABLE"
    assert service.review(candidate_id, "review", "supervisor", "APPROVED", "Verified").status == "UNAVAILABLE"
    reads.failing = False
    receipt = service.review(candidate_id, "review", "supervisor", "APPROVED", "Verified")
    restarted = CandidateService(CandidateStore(store.path), reads)
    assert restarted.initialize().status == "FOUND"
    assert restarted.review(candidate_id, "review", "supervisor", "APPROVED", "Verified") == receipt
    assert restarted.review(candidate_id, "review", "supervisor", "REJECTED", "Verified").status == "CONFLICT"
    assert restarted.review(candidate_id, "new", "supervisor", "APPROVED", "Verified").status == "CONFLICT"
    detail = restarted.detail(candidate_id).value
    assert detail["creation_source"] == "AUTOMATIC"
    assert detail["created_by"] is None
    assert detail["reason"] == FIRST["deviation_reason"]
    assert detail["review_receipt"] == receipt.value
    assert [entry["action"] for entry in detail["audit"]] == ["CREATED", "REVIEWED"]


def test_rescan_recovers_older_closed_revision_after_read_failure(tmp_path, caplog):
    reads = Reads()
    reads.failing = True
    service = CandidateService(CandidateStore(tmp_path / "candidate.db"), reads)
    recovery = CandidateRecovery(reads, service)
    recovery.scan()
    assert "reconciliation incomplete" in caplog.text
    assert service.list_candidates().value == []
    reads.failing = False
    recovery.scan()
    [candidate] = service.list_candidates().value
    assert candidate["resolution_revision"] == 1
    recovery.scan()
    assert service.list_candidates().value == [candidate]


def test_missing_store_read_has_no_side_effect_and_corrupt_audit_fails_closed(tmp_path):
    path = tmp_path / "candidate.db"
    service = CandidateService(CandidateStore(path), Reads())
    assert service.list_candidates().status == "UNAVAILABLE"
    assert not path.exists()
    service.initialize()
    candidate = service.ensure_automatic_candidate(FIRST).value["candidate_id"]
    receipt = service.review(candidate, "op", "supervisor", "APPROVED", "Reviewed")
    assert receipt.status == "FOUND"
    with sqlite3.connect(path) as db:
        db.execute("UPDATE audit SET resulting_status = 'REJECTED' WHERE action = 'REVIEWED'")
    assert service.detail(candidate).status == "INTEGRITY_FAILURE"
    assert service.list_candidates().status == "INTEGRITY_FAILURE"
    assert service.review(candidate, "op", "supervisor", "APPROVED", "Reviewed").status == "INTEGRITY_FAILURE"


def test_version_with_replaced_table_fails_closed(tmp_path):
    path = tmp_path / "candidate.db"
    service = CandidateService(CandidateStore(path), Reads())
    assert service.initialize().status == "FOUND"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE altered AS SELECT * FROM candidate")
        db.execute("DROP TABLE candidate")
        db.execute("ALTER TABLE altered RENAME TO candidate")
    assert service.initialize().status == "INTEGRITY_FAILURE"
    assert service.list_candidates().status == "INTEGRITY_FAILURE"
