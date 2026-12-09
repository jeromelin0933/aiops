"""Product reads over isolated, authoritative Native Incident and Event data."""

from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

from incident_evidence import EvidenceSource, SourceStatus, SqliteEvidenceStore
from knowledge_index import QueryFilter, RawRetrievalCandidate
from llm_generation.validation import evidence_fact_commitment
from product_api.rca_reads import RcaReads
from product_api.service import IncidentReads
from product_contracts import FailureStatus
from rca_integration.publication import RcaPublicationCoordinator
from rca_persistence import (
    AdmitAttemptRequest, AdmittedRetryDisposition, AttemptLineage, CreateAggregateRequest,
    CurrentFreshness, CurrentRca, KnowledgeReference, LogicalTryIdentity, LogicalTryOutcome,
    LogicalTryResultKind, PublicationTargetIdentity, SqliteRcaStore,
)
from runtime_orchestration.contracts import RuntimeWorkKind, RuntimeWorkStatus
from runtime_orchestration.rca_continuation import FollowUpRequirement, rca_root_id
from test_incident_evidence_capture import capture_command, capture_service
from test_incident_rca_publication import _request, _seed
from test_rca_persistence_version_artifact import NOW as RCA_NOW, GENERATION, artifact, typed_artifact
from test_runtime_host_e2e import NOW, _event, _HostRuntime
import test_spec_016_crash_restart as rca_fixtures
import _knowledge_retrieval_testkit as knowledge_fixtures


def test_live_incident_detail_preserves_event_timeline_and_nested_failure(tmp_path):
    event = _event("EVT-PRODUCT-READ", "brute_force_detected", NOW, source_ip="203.0.113.82")
    runtime = _HostRuntime(tmp_path, [event])
    try:
        runtime.run_until_idle()
        reads = IncidentReads(runtime.incidents, runtime.event_store)
        listed, = reads.list_incidents("active").value
        assert listed["status"] == "ASSIGNED"
        assert reads.list_incidents("history").value == []
        incident_id = listed["incident_id"]
        detail = reads.read_incident(incident_id).value
        assert detail["event_ids"] == [event["event_id"]]
        event_summary, = detail["correlated_events"].value
        assert event_summary["event_id"] == event["event_id"]
        assert event_summary["service_name"] == event["service_name"]
        assert detail["latest_resolution"] is None
        assert any(row["source"] == "CORRELATION" and row["event_id"] == event["event_id"]
                   for row in detail["timeline"])
        assert any(row["source"] == "WORKFLOW" and row["action"] == "AUTO_ASSIGN"
                   for row in detail["timeline"])

        runtime.event_store.write(event)
        degraded = reads.read_incident(incident_id).value
        assert degraded["correlated_events"].status is FailureStatus.INTEGRITY_FAILURE
        assert degraded["event_ids"] == detail["event_ids"]
        assert degraded["timeline"] == detail["timeline"]
    finally:
        runtime.close()


def test_published_current_survives_authoritative_mid_publication_handoff(tmp_path):
    _, incidents, manager = _seed(tmp_path)
    with (
        incidents,
        SqliteRcaStore(tmp_path / "artifacts.sqlite") as artifacts,
        SqliteEvidenceStore(tmp_path / "capture.sqlite") as evidence,
    ):
        capture, *_ = capture_service(tmp_path / "capture", store=evidence, statuses={
            EvidenceSource.LOKI: SourceStatus.AVAILABLE,
            EvidenceSource.PROMETHEUS: SourceStatus.AVAILABLE,
        })
        first_capture = capture.capture_evidence(capture_command("CAP-A"))
        snapshot = evidence.resolve_snapshot(first_capture.snapshot_id)
        assert snapshot is not None
        snapshot_path = "/semantic_evidence/normalized_evidence/LOKI/0"
        record = snapshot.snapshot_content["semantic_evidence"]["normalized_evidence"]["LOKI"][0]
        key = "ksnp_" + "a" * 64
        sample = typed_artifact()
        claims = replace(sample.claim_semantics, evidence_references=(replace(
            sample.claim_semantics.evidence_references[0], evidence_snapshot_id=snapshot.snapshot_id,
            reference_schema_version="1", canonical_path=snapshot_path,
            canonical_fact_commitment=evidence_fact_commitment(record),
        ),))
        sample = replace(sample, provenance=replace(
            sample.provenance, evidence_snapshot_id=snapshot.snapshot_id,
            evidence_revision_id=snapshot.revision_id, knowledge_snapshot_id=key,
        ), claim_semantics=replace(claims, knowledge_references=(replace(
            claims.knowledge_references[0], knowledge_snapshot_id=key,
        ),)))
        artifacts.create_or_discover_aggregate(CreateAggregateRequest("OP-AGG", "AGG-1", "INC-1", RCA_NOW))
        coordinator = RcaPublicationCoordinator(artifacts, manager, incidents)

        def commit(number, expected):
            attempt = f"ATT-{number}"
            artifacts.admit_attempt(AdmitAttemptRequest(
                f"ADMIT-{number}", AttemptLineage(attempt, "AGG-1",
                snapshot.snapshot_id, snapshot.revision_id, key, GENERATION), RCA_NOW,
            ))
            artifacts.record_try_outcome(f"TRY-{number}", LogicalTryOutcome(
                LogicalTryIdentity(attempt, 1), LogicalTryResultKind.VALIDATED_RESULT,
                AdmittedRetryDisposition.NON_RETRYABLE, RCA_NOW, validated_result_id=f"RESULT-{number}",
            ))
            target = PublicationTargetIdentity(f"PUB-{number}", "AGG-1", "INC-1", f"VER-{number}", expected)
            artifacts.commit_validated_artifact(f"COMMIT-{number}", attempt, sample, target, RCA_NOW)

        commit(1, None)
        coordinator.publish("PUB-1", RCA_NOW)
        artifacts.apply_authorized_freshness(CurrentRca(
            "AGG-1", "VER-1", CurrentFreshness.STALE, "new-material-revision",
        ))
        commit(2, "VER-1")
        reads = RcaReads(incidents, artifacts, evidence, None, coordinator)
        before = reads.read_rca("INC-1").value
        assert before["pending_publication"]["classification"] == "A_COMMITTED_008_INCOMPLETE"
        assert before["current"]["version_id"] == "VER-1"
        commit(3, "VER-1")
        manager.publish_rca_current(replace(
            _request("PUB-2", "VER-2", "VER-1"), authoritative_now=RCA_NOW + timedelta(minutes=1),
        ))
        partial = reads.read_rca("INC-1").value
        assert partial["pending_publication"]["classification"] == "SPEC_008_APPLIED_A_INCOMPLETE"
        assert partial["freshness"] == "STALE"
        assert partial["current"]["version_id"] == "VER-1"
        assert partial["current"]["validated_result_id"] == "RESULT-1"
        assert partial["history"][1]["role"] == "COMMITTED_UNPUBLISHED"
        assert partial["history"][2]["role"] == "COMMITTED_UNPUBLISHED"
        assert reads.read_rca_version("INC-1", "VER-1").value == partial["current"]
        assert reads.read_rca_version("INC-1", "VER-3").value["role"] == "COMMITTED_UNPUBLISHED"
        assert reads.read_rca_version("INC-other", "VER-1").status is FailureStatus.NOT_FOUND

        bounded = reads.read_bounded_evidence("INC-1", limit=1).value
        assert bounded["version_binding"]["version_id"] == "VER-1"
        assert bounded["truncated"] and len(bounded["items"]) == 1
        linked, = partial["current"]["evidence_references"]
        assert linked["resolved_target"] == dict(kind="RECORD", identity=record["record_semantic_identity"])
        latest = reads.read_bounded_evidence("INC-1", latest_capture=True).value
        assert latest["version_binding"] is None
        assert latest["evidence_snapshot_id"] == snapshot.snapshot_id
        assert reads.read_sop_references("INC-1").status is FailureStatus.UNAVAILABLE
        # GET never completes publication. Reconciliation requires its Native writer.
        assert artifacts.get_current("AGG-1").version.version_id == "VER-1"
        coordinator.reconcile("PUB-2", RCA_NOW + timedelta(minutes=1))
        coordinator.reconcile("PUB-3", RCA_NOW + timedelta(minutes=2))
        completed = reads.read_rca("INC-1").value
        assert completed["current"]["version_id"] == "VER-2"
        assert completed["pending_publication"] is None
        commit(4, "VER-2")
        coordinator.publish("PUB-4", RCA_NOW + timedelta(minutes=3))
        superseded = reads.read_rca_version("INC-1", "VER-3").value
        assert superseded["role"] == "COMMITTED_UNPUBLISHED"
        assert superseded["publication_disposition"] == "PRECONDITION_SUPERSEDED"

        artifacts.apply_authorized_freshness(CurrentRca(
            "AGG-1", "VER-4", CurrentFreshness.STALE, "another-material-revision",
        ))
        artifacts.admit_attempt(AdmitAttemptRequest(
            "ADMIT-FAILED-REFRESH", AttemptLineage("ATT-REFRESH", "AGG-1",
            snapshot.snapshot_id, snapshot.revision_id, key, GENERATION), RCA_NOW + timedelta(minutes=4),
        ))
        artifacts.record_try_outcome("TRY-FAILED-REFRESH", LogicalTryOutcome(
            LogicalTryIdentity("ATT-REFRESH", 1), LogicalTryResultKind.FAILURE,
            AdmittedRetryDisposition.NON_RETRYABLE, RCA_NOW + timedelta(minutes=4),
            failure_code="PROVIDER_REJECTED",
        ))
        old = FollowUpRequirement("MATERIAL_EVIDENCE", "revision:older-material")
        newer = FollowUpRequirement("MATERIAL_EVIDENCE", "revision:newer-material")
        basis = SimpleNamespace(attempt_id="ATT-REFRESH", requirement=newer,
                                evidence_snapshot_id=snapshot.snapshot_id,
                                evidence_revision_id=snapshot.revision_id, knowledge_snapshot_id=key)
        continuation = SimpleNamespace(
            incident_id="INC-1", root_id=rca_root_id("INC-1"), aggregate_id="AGG-1",
            attempt_id="ATT-1", refresh_basis=basis, unresolved_frontier=(newer,),
        )
        continuation_reads = SimpleNamespace(
            get=lambda _root: continuation, get_follow_up_work=lambda _root: SimpleNamespace(
                work_kind=RuntimeWorkKind.RCA_FOLLOW_UP, status=RuntimeWorkStatus.OUTSTANDING,
            ),
        )
        scoped = RcaReads(incidents, artifacts, evidence, None, coordinator,
                          continuations=continuation_reads, work=SimpleNamespace(get=lambda _id: None))
        failed = scoped.read_rca("INC-1").value
        assert failed["current"]["version_id"] == "VER-4"
        assert failed["freshness"] == "STALE"
        assert failed["attempt_kind"] == "REFRESH" and failed["attempt_phase"] == "FAILED"
        assert failed["attempt_error"]["code"] == "PROVIDER_REJECTED"
        basis.attempt_id, basis.requirement = "ATT-4", old
        pending_refresh = scoped.read_rca("INC-1").value
        assert pending_refresh["attempt_kind"] == "REFRESH" and pending_refresh["attempt_phase"] == "PENDING"
        assert pending_refresh["attempt_id"] is None


def test_sop_projects_only_verified_frozen_knowledge(tmp_path, monkeypatch):
    _, incidents, manager = _seed(tmp_path)
    request = rca_fixtures.request
    (tmp_path / "no-match").mkdir()
    (tmp_path / "match").mkdir()
    store_a, knowledge_a, no_match = rca_fixtures._execution_knowledge(tmp_path / "no-match")
    filters = []
    filter_keys = ("component_service_scope", "dependency_role_scope", "operational_domain", "problem_failure_class")

    def candidates_for(staged, _score):
        document = next(doc for doc in staged.document_provenance
                        if doc.guidance_authority == "SOP_BACKED_ELIGIBLE")
        chunk = next(chunk for chunk in staged.chunks
                     if chunk.document_version_identity == document.document_version_identity)
        metadata = {item.key: item.value for item in document.metadata}
        filters.extend(QueryFilter(key, metadata[key]) for key in filter_keys)
        return (RawRetrievalCandidate(chunk.chunk_identity, 0.95, chunk.metadata_commitment),)

    def matched_request():
        base = request("product-sop-match")
        return replace(
            base, query=replace(base.query, filters=tuple(filters)),
            retrieval_profile=replace(base.retrieval_profile, allowed_filter_keys=filter_keys),
            applicability_policy=replace(base.applicability_policy, required_filter_keys=filter_keys),
        )

    monkeypatch.setattr(rca_fixtures, "candidates_for", candidates_for)
    monkeypatch.setattr(knowledge_fixtures, "request", matched_request)
    store_b, knowledge_b, match = rca_fixtures._execution_knowledge(tmp_path / "match")
    with incidents, store_a, store_b, SqliteRcaStore(tmp_path / "sop-rca.sqlite") as artifacts:
        assert no_match.resolution.value == "NO_MATCH"
        assert match.resolution.value == "MATCH"
        artifacts.create_or_discover_aggregate(CreateAggregateRequest("OP-SOP-AGG", "AGG-1", "INC-1", RCA_NOW))
        coordinator = RcaPublicationCoordinator(artifacts, manager, incidents)
        sample = artifact()

        def publish(number, expected, snapshot, references):
            now = RCA_NOW + timedelta(minutes=number)
            key = snapshot.snapshot_key.value
            attempt = f"SOP-ATT-{number}"
            artifacts.admit_attempt(AdmitAttemptRequest(
                f"SOP-ADMIT-{number}", AttemptLineage(attempt, "AGG-1", "ES-1", "ER-1", key, GENERATION), now,
            ))
            artifacts.record_try_outcome(f"SOP-TRY-{number}", LogicalTryOutcome(
                LogicalTryIdentity(attempt, 1), LogicalTryResultKind.VALIDATED_RESULT,
                AdmittedRetryDisposition.NON_RETRYABLE, now, validated_result_id=f"RESULT-{number}",
            ))
            target = PublicationTargetIdentity(f"PUB-{number}", "AGG-1", "INC-1", f"VER-{number}", expected)
            bound = replace(sample, hypotheses=(replace(sample.hypotheses[0], knowledge_reference_ids=()),),
                            remediation_actions=(), knowledge_gap=snapshot.knowledge_gap, provenance=replace(
                                sample.provenance, knowledge_snapshot_id=key, knowledge_references=references,
                            ))
            artifacts.commit_validated_artifact(f"SOP-COMMIT-{number}", attempt, bound, target, now)
            coordinator.publish(f"PUB-{number}", now)

        publish(1, None, no_match, ())
        reads_a = RcaReads(incidents, artifacts, None, knowledge_a, coordinator)
        no_hits = reads_a.read_sop_references("INC-1").value
        assert no_hits["retrieval"] == "NO_MATCH" and no_hits["references"] == []
        provenance = knowledge_b.read_provenance(match.snapshot_key).value
        chunk = next(row for row in provenance.chunks if row.included)
        ref = KnowledgeReference("K-verified", provenance.corpus_identity, provenance.index_schema_identity,
                                 chunk.document_identity, chunk.document_version_identity,
                                 chunk.section_identity, chunk.chunk_identity)
        publish(2, "VER-1", match, (ref,))
        reads_b = RcaReads(incidents, artifacts, None, knowledge_b, coordinator)
        hit = reads_b.read_sop_references("INC-1").value
        assert hit["retrieval"] == "MATCH"
        assert hit["binding"]["knowledge_snapshot_id"] == match.snapshot_key.value
        result, = hit["references"]
        assert result["reference_id"] == ref.reference_id
        assert result["content_commitment"] == chunk.content_commitment
        assert reads_b.read_sop_references("INC-unknown", version_id="VER-2").status is FailureStatus.NOT_FOUND
