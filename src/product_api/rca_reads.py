"""Read RCA facts through the Native publication and Snapshot authorities."""

from __future__ import annotations

from datetime import datetime
import json

from incident_evidence.errors import DEFAULT_RETRY_DISPOSITIONS, EvidenceDomainError, EvidenceFailureKind
from incident_management.contracts import IncidentDomainError, WorkflowDomainError
from knowledge_index.contracts import KnowledgeSnapshotKey, KnowledgeValidationError
from llm_generation.validation import evidence_fact_commitment
from product_contracts import (
    DEFAULT_EVIDENCE_LIMIT, MAX_EVIDENCE_LIMIT, BoundedEvidence, EvidenceReference, Failure,
    FailureStatus, Found, PublicationHandoff, RcaOverview, RcaVersion, Result, SopReferences,
    VersionBinding, VersionSummary,
)
from rca_integration.publication import E4Classification, RcaPublicationObservationUnstable
from rca_persistence.contracts import PublicationDisposition, RcaDomainError, VersionRole
from runtime_orchestration.contracts import RuntimeWorkKind
from runtime_orchestration.identity import runtime_work_id
from runtime_orchestration.rca_continuation import RcaContinuationStoreError, rca_root_id
from runtime_orchestration.sqlite_work_store import RuntimeWorkStoreError

from .service import failure, incident_read_error, invalid, not_found, utc, valid_id


_PARTIAL_PUBLICATION = {
    E4Classification.A_COMMITTED_008_INCOMPLETE,
    E4Classification.SPEC_008_APPLIED_A_INCOMPLETE,
}
_CONFLICTING_PUBLICATION = {
    E4Classification.TARGET_CONFLICT,
    E4Classification.INCOHERENT_AUTHORITY,
}


class ProjectionFailure(Exception):
    def __init__(self, result: Failure) -> None:
        self.result = result


def _integrity(source: str, code: str) -> ProjectionFailure:
    return ProjectionFailure(failure(
        FailureStatus.INTEGRITY_FAILURE, source, code,
        "Authoritative source facts do not agree.", disposition="REPAIR_REQUIRED",
    ))


def _unavailable(source: str, code: str) -> Failure:
    return failure(FailureStatus.UNAVAILABLE, source, code,
                   "The requested authority is temporarily unavailable.")


def _source_failure(exc: Exception) -> Failure:
    if isinstance(exc, ProjectionFailure):
        return exc.result
    if isinstance(exc, (IncidentDomainError, WorkflowDomainError)):
        return incident_read_error(exc)
    if isinstance(exc, RcaPublicationObservationUnstable):
        return _unavailable("RCA", type(exc).__name__)
    source = "EVIDENCE" if isinstance(exc, EvidenceDomainError) else "RCA"
    disposition = exc.retry_disposition.value
    code = exc.kind.value if isinstance(exc, EvidenceDomainError) else exc.code.value
    status = (FailureStatus.UNAVAILABLE if disposition in ("RETRYABLE", "SAME_OPERATION_ONLY")
              else FailureStatus.INTEGRITY_FAILURE)
    return failure(status, source, code, "The requested source facts could not be verified.",
                   disposition=disposition, field=exc.field_path)


_READ_FAILURES = (
    ProjectionFailure, IncidentDomainError, WorkflowDomainError, RcaDomainError,
    RcaPublicationObservationUnstable, EvidenceDomainError,
)


def _binding(incident_id, version) -> VersionBinding:
    facts = version.artifact.provenance
    return dict(
        incident_id=incident_id, aggregate_id=version.aggregate_id, version_id=version.version_id,
        evidence_snapshot_id=facts.evidence_snapshot_id, evidence_revision_id=facts.evidence_revision_id,
        knowledge_snapshot_id=facts.knowledge_snapshot_id,
    )


def _version_summary(version, publication) -> VersionSummary:
    return dict(
        version_id=version.version_id, version_number=version.version_number,
        attempt_id=version.attempt_id, role=version.role.value,
        publication_operation_id=version.publication_operation_id,
        publication_disposition=publication.disposition.value,
    )


def _resolve_fact(content: dict, path: str):
    parts = path.split("/")
    if (parts[0] or len(parts) < 2 or parts[1] not in ("event_projections", "semantic_evidence")
            or not all(parts[1:])):
        raise _integrity("EVIDENCE", "EVIDENCE_REFERENCE_PATH_CONFLICT")
    fact = content
    for part in parts[1:]:
        if "~" in part.replace("~0", "").replace("~1", ""):
            raise _integrity("EVIDENCE", "EVIDENCE_REFERENCE_PATH_CONFLICT")
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(fact, dict) and part in fact:
            fact = fact[part]
        elif (isinstance(fact, list) and part.isascii() and part.isdecimal()
              and (part == "0" or not part.startswith("0")) and len(part) <= len(str(len(fact)))
              and int(part) < len(fact)):
            fact = fact[int(part)]
        else:
            raise _integrity("EVIDENCE", "EVIDENCE_REFERENCE_PATH_CONFLICT")
    if isinstance(fact, (dict, list)) and not fact:
        raise _integrity("EVIDENCE", "EVIDENCE_REFERENCE_EMPTY_FACT")
    return fact


class RcaReads:
    def __init__(self, incidents, artifacts, evidence, knowledge, publication, *,
                 continuations=None, work=None, subjects=None) -> None:
        self.incidents = incidents
        self.artifacts = artifacts
        self.evidence = evidence
        self.knowledge = knowledge
        self.publication = publication
        self.continuations = continuations
        self.work = work
        self.subjects = subjects

    def _aggregate(self, incident_id):
        if self.incidents.get_incident(incident_id) is None:
            raise ProjectionFailure(not_found())
        if self.artifacts is None:
            raise ProjectionFailure(_unavailable("RCA", "RCA_SOURCE_UNAVAILABLE"))
        aggregate = self.artifacts.get_aggregate_by_incident(incident_id)
        if aggregate is not None and aggregate.incident_id != incident_id:
            raise _integrity("RCA", "AGGREGATE_SCOPE_CONFLICT")
        return aggregate

    def _publication_for(self, incident_id, version):
        result = self.artifacts.get_publication_result(version.publication_operation_id)
        if result is None:
            raise _integrity("RCA", "PUBLICATION_RECEIPT_MISSING")
        target = result.target
        if (target.incident_id, target.aggregate_id, target.target_version_id,
                target.publication_operation_id) != (
            incident_id, version.aggregate_id, version.version_id, version.publication_operation_id
        ):
            raise _integrity("RCA", "PUBLICATION_SCOPE_CONFLICT")
        return result

    def _observe_publication(self, publication):
        if self.publication is None:
            raise ProjectionFailure(_unavailable("RCA", "PUBLICATION_READ_UNAVAILABLE"))
        return self.publication.inspect(publication.target.publication_operation_id,
                                        target=publication.target)

    @staticmethod
    def _verified_publication(observed):
        if observed.classification in _CONFLICTING_PUBLICATION:
            raise _integrity("RCA", observed.classification.value)
        if observed.local_result is not None and observed.local_result.disposition is PublicationDisposition.REPAIR_REQUIRED:
            raise _integrity("RCA", PublicationDisposition.REPAIR_REQUIRED.value)
        return observed

    def _verify_terminal_receipt(self, publication):
        target = publication.target
        receipt = self.incidents.get_rca_publication_result(target.publication_operation_id)
        if (receipt is None or receipt.replay_identity != (
            target.publication_operation_id, target.incident_id,
            target.target_version_id, target.expected_current_version_id,
        ) or receipt.disposition.value != publication.disposition.value
                or receipt.resulting_current_version_id != publication.resulting_current_version_id
                or receipt.completed_at != publication.recorded_at):
            raise _integrity("RCA", "PUBLICATION_RECEIPT_CONFLICT")

    def _current(self, incident_id, aggregate):
        """Keep an earlier confirmed A Current during a newer incomplete handoff."""
        for _ in range(2):
            current = self.artifacts.get_current(aggregate.aggregate_id) if aggregate else None
            history = self.artifacts.get_version_history(aggregate.aggregate_id) if aggregate else ()
            relationship = self.incidents.get_rca_relationship(incident_id)
            if relationship is None or relationship.incident_id != incident_id:
                raise _integrity("INCIDENT", "RCA_RELATIONSHIP_MISSING")
            current_id = current.version.version_id if current else None
            observed_handoff = None
            if relationship.current_version_id != current_id:
                for row in history:
                    if row.version_id != relationship.current_version_id:
                        continue
                    result = self._publication_for(incident_id, row)
                    if result.disposition is PublicationDisposition.A_SIDE_COMMITTED:
                        observed = self._observe_publication(result)
                        if observed.current != current or observed.history != history or observed.relationship != relationship:
                            break
                        self._verified_publication(observed)
                        if observed.classification is E4Classification.SPEC_008_APPLIED_A_INCOMPLETE:
                            observed_handoff = observed
                    break
            pending = []
            summaries = []
            observation_changed = False
            for version in history:
                if version.aggregate_id != aggregate.aggregate_id:
                    raise _integrity("RCA", "VERSION_SCOPE_CONFLICT")
                result = self._publication_for(incident_id, version)
                if result.disposition in (
                    PublicationDisposition.A_SIDE_COMMITTED,
                    PublicationDisposition.TARGET_ALREADY_CURRENT_CONFLICT,
                    PublicationDisposition.REPAIR_REQUIRED,
                ):
                    if (observed_handoff is not None and result.disposition is PublicationDisposition.A_SIDE_COMMITTED
                            and result != observed_handoff.local_result
                            and self.incidents.get_rca_publication_result(version.publication_operation_id) is None):
                        # The separately verified target explains the temporary A/008 divergence.
                        summaries.append(_version_summary(version, result))
                        continue
                    observed = (observed_handoff if observed_handoff is not None
                                and result == observed_handoff.local_result else self._observe_publication(result))
                    if (observed.current != current or observed.history != history
                            or observed.local_result != result or observed.relationship != relationship):
                        observation_changed = True
                        break
                    self._verified_publication(observed)
                    if observed.classification in _PARTIAL_PUBLICATION:
                        pending.append((version, observed.classification))
                summaries.append(_version_summary(version, result))
            if observation_changed:
                continue
            if relationship.current_version_id != current_id:
                handoff = any(
                    version.version_id == relationship.current_version_id
                    and classification is E4Classification.SPEC_008_APPLIED_A_INCOMPLETE
                    for version, classification in pending
                )
                if aggregate and self.artifacts.get_current(aggregate.aggregate_id) != current:
                    continue
                if self.incidents.get_rca_relationship(incident_id) != relationship:
                    continue
                if not handoff:
                    raise _integrity("RCA", "INCOHERENT_AUTHORITY")
                if current is not None:
                    self._verify_terminal_receipt(current.publication_result)
            elif current is not None:
                observed = self._observe_publication(current.publication_result)
                if observed.current != current or observed.history != history or observed.relationship != relationship:
                    continue
                self._verified_publication(observed)
            if current is not None and not any(version == current.version for version in history):
                continue
            return current, summaries, pending
        raise RcaPublicationObservationUnstable("RCA authority changed during Product read")

    def _bound_snapshot(self, binding, *, optional: bool = False):
        if self.evidence is None:
            if optional:
                return None
            raise ProjectionFailure(_unavailable("EVIDENCE", "EVIDENCE_SOURCE_UNAVAILABLE"))
        try:
            snapshot = self.evidence.resolve_snapshot(binding["evidence_snapshot_id"])
            revision = self.evidence.resolve_revision(binding["evidence_revision_id"])
        except EvidenceDomainError as exc:
            if optional and _source_failure(exc).status is FailureStatus.UNAVAILABLE:
                return None
            raise
        if snapshot is None or revision is None:
            raise _integrity("EVIDENCE", "BOUND_EVIDENCE_MISSING")
        self._verify_snapshot(snapshot, revision, binding["incident_id"],
                              binding["evidence_snapshot_id"], binding["evidence_revision_id"])
        return snapshot

    @staticmethod
    def _verify_snapshot(snapshot, revision, incident_id, snapshot_id, revision_id):
        if (snapshot.snapshot_id != snapshot_id or snapshot.revision_id != revision_id
                or revision.revision_id != revision_id or snapshot.incident_id != incident_id
                or revision.incident_id != incident_id
                or snapshot.snapshot_content["semantic_evidence"] != revision.semantic_content):
            raise _integrity("EVIDENCE", "EVIDENCE_SCOPE_CONFLICT")

    def _selected_version(self, incident_id, aggregate, version_id):
        if version_id is not None:
            return self._read_version(incident_id, aggregate, version_id)[0]
        current, _, _ = self._current(incident_id, aggregate)
        if current is None:
            raise ProjectionFailure(not_found())
        return current.version

    def _capture_snapshot(self, incident_id, snapshot_id):
        if self.evidence is None:
            raise ProjectionFailure(_unavailable("EVIDENCE", "EVIDENCE_SOURCE_UNAVAILABLE"))
        if snapshot_id is None:
            facts = self.evidence.enumerate_recovery_facts()
            if facts.integrity_status.value != "VALID":
                raise _integrity("EVIDENCE", facts.integrity_status.value)
            if facts.local_readiness.value != "READY":
                raise ProjectionFailure(_unavailable("EVIDENCE", facts.local_readiness.value))
            scoped = [row for row in facts.snapshots if row.incident_id == incident_id]
            if not scoped:
                raise ProjectionFailure(not_found())
            snapshot = max(scoped, key=lambda row: (row.snapshot_at, row.snapshot_id))
        else:
            snapshot = self.evidence.resolve_snapshot(snapshot_id)
            if snapshot is None or snapshot.incident_id != incident_id:
                raise ProjectionFailure(not_found())
        outcome = self.evidence.read_capture_outcome(snapshot.capture_operation_id)
        revision = self.evidence.resolve_revision(snapshot.revision_id)
        if (outcome is None or outcome.terminal_kind.value != "SUCCESS"
                or outcome.snapshot_id != snapshot.snapshot_id or outcome.revision_id != snapshot.revision_id
                or outcome.capture_operation_id != snapshot.capture_operation_id or revision is None):
            raise _integrity("EVIDENCE", "CAPTURE_BINDING_CONFLICT")
        self._verify_snapshot(snapshot, revision, incident_id, snapshot_id or snapshot.snapshot_id,
                              snapshot.revision_id)
        return snapshot

    @staticmethod
    def _bounded(snapshot, binding, limit) -> BoundedEvidence:
        content = snapshot.snapshot_content
        normalized = content["semantic_evidence"]["normalized_evidence"]
        items = []
        sources = []
        for source, status in snapshot.source_statuses:
            name = source.value
            records = normalized[name]
            window = content["windows"][name]
            failure_kind = content["provenance"][name]["safe_failure_kind"]
            error = None
            if failure_kind is not None:
                disposition = DEFAULT_RETRY_DISPOSITIONS[EvidenceFailureKind(failure_kind)].value
                error = failure(FailureStatus.UNAVAILABLE, "EVIDENCE", failure_kind,
                                "The captured source was degraded.", disposition=disposition).error
            sources.append(dict(
                source=name, status=status.value, window_start=window["start"], window_end=window["end"],
                record_count=len(records), error=error,
            ))
            for record in records:
                identity = record["record_semantic_identity"]
                observed_at = datetime.fromisoformat(record["observed_at"].replace("Z", "+00:00"))
                if not valid_id(identity) or observed_at.tzinfo is None or record["source"] != name:
                    raise _integrity("EVIDENCE", "NORMALIZED_RECORD_CONFLICT")
                text = (record["message"] if name == "LOKI" else (
                    json.dumps(record["labels"], ensure_ascii=False, sort_keys=True) + " = " + record["value"]
                ))
                items.append((observed_at, dict(source=name, observed_at=utc(observed_at),
                                                record_id=identity, text=text)))
        items.sort(key=lambda row: (row[0], row[1]["source"], row[1]["record_id"]))
        return dict(
            incident_id=snapshot.incident_id, version_binding=binding,
            evidence_snapshot_id=snapshot.snapshot_id, evidence_revision_id=snapshot.revision_id,
            capture_operation_id=snapshot.capture_operation_id, captured_at=utc(snapshot.snapshot_at),
            completeness=snapshot.completeness.value, source_policy_version=snapshot.source_policy_version,
            bounds_policy_version=snapshot.bounds_policy_version, sources=sources,
            event_ids=[event["event_id"] for event in content["event_projections"]],
            items=[row for _, row in items[:limit]], truncated=len(items) > limit,
        )

    def read_bounded_evidence(
        self, incident_id: str, *, version_id: str | None = None,
        evidence_snapshot_id: str | None = None, latest_capture: bool = False,
        limit: int = DEFAULT_EVIDENCE_LIMIT,
    ) -> Result[BoundedEvidence]:
        if not valid_id(incident_id):
            return invalid("incident_id")
        if type(limit) is not int or not 1 <= limit <= MAX_EVIDENCE_LIMIT:
            return invalid("limit")
        if type(latest_capture) is not bool or sum((
            version_id is not None, evidence_snapshot_id is not None, latest_capture,
        )) > 1:
            return invalid("selector")
        for field, value in (("version_id", version_id), ("evidence_snapshot_id", evidence_snapshot_id)):
            if value is not None and not valid_id(value):
                return invalid(field)
        try:
            if latest_capture or evidence_snapshot_id is not None:
                if self.incidents.get_incident(incident_id) is None:
                    return not_found()
                snapshot = self._capture_snapshot(incident_id, evidence_snapshot_id)
                binding = None
            else:
                aggregate = self._aggregate(incident_id)
                version = self._selected_version(incident_id, aggregate, version_id)
                binding = _binding(incident_id, version)
                snapshot = self._bound_snapshot(binding)
                if snapshot.completeness.value != version.artifact.evidence_completeness.value:
                    raise _integrity("EVIDENCE", "EVIDENCE_COMPLETENESS_CONFLICT")
            try:
                return Found(self._bounded(snapshot, binding, limit))
            except (KeyError, TypeError, ValueError, OverflowError):
                return _integrity("EVIDENCE", "INVALID_SNAPSHOT_PROJECTION").result
        except _READ_FAILURES as exc:
            return _source_failure(exc)

    @staticmethod
    def _knowledge_value(result):
        if result.status.value == "FOUND":
            return result.value
        code = result.findings[0].code if result.findings else result.status.value
        if result.status.value == "UNAVAILABLE":
            raise ProjectionFailure(_unavailable("KNOWLEDGE", code))
        raise _integrity("KNOWLEDGE", code)

    def _sop(self, binding, artifact) -> SopReferences:
        if self.knowledge is None:
            raise ProjectionFailure(_unavailable("KNOWLEDGE", "KNOWLEDGE_SOURCE_UNAVAILABLE"))
        try:
            key = KnowledgeSnapshotKey(binding["knowledge_snapshot_id"])
        except KnowledgeValidationError as exc:
            raise _integrity("KNOWLEDGE", "INVALID_KNOWLEDGE_SNAPSHOT_KEY") from exc
        snapshot = self._knowledge_value(self.knowledge.read_snapshot(key))
        if snapshot.snapshot_key != key:
            raise _integrity("KNOWLEDGE", "KNOWLEDGE_SNAPSHOT_BINDING_CONFLICT")
        resolution = snapshot.resolution.value
        if resolution == "RETRIEVAL_UNAVAILABLE":
            raise ProjectionFailure(_unavailable("KNOWLEDGE", resolution))
        provenance = self._knowledge_value(self.knowledge.read_provenance(key))
        if (snapshot.snapshot_key != key or provenance.snapshot_identity != key
                or snapshot.resolution != provenance.resolution
                or snapshot.snapshot_commitment != provenance.snapshot_commitment
                or snapshot.frozen_build_identity != provenance.frozen_build_identity
                or snapshot.operation_key != provenance.retrieval_operation_identity
                or snapshot.lineage_commitment != provenance.lineage_commitment):
            raise _integrity("KNOWLEDGE", "KNOWLEDGE_SNAPSHOT_BINDING_CONFLICT")
        if resolution not in ("MATCH", "NO_MATCH"):
            raise _integrity("KNOWLEDGE", resolution)
        chunks = {row.chunk_identity: row for row in provenance.chunks if row.included}
        snapshot_chunks = {row.chunk_identity: row for row in snapshot.chunks}
        if (len(snapshot_chunks) != len(snapshot.chunks) or set(chunks) != set(snapshot_chunks)):
            raise _integrity("KNOWLEDGE", "KNOWLEDGE_CHUNK_MEMBERSHIP_CONFLICT")
        semantics = artifact.claim_semantics
        refs = (semantics.knowledge_references if semantics is not None
                else artifact.provenance.knowledge_references)
        references = []
        if resolution == "NO_MATCH" and refs:
            raise _integrity("KNOWLEDGE", "NO_MATCH_WITH_ARTIFACT_REFERENCES")
        for ref in refs:
            chunk = chunks.get(ref.chunk_id)
            snapshot_chunk = snapshot_chunks.get(ref.chunk_id)
            if (chunk is None or snapshot_chunk is None
                    or ref.corpus_id != provenance.corpus_identity or ref.index_id != provenance.index_schema_identity
                    or ref.document_id != chunk.document_identity
                    or ref.document_version != chunk.document_version_identity
                    or ref.section_id != chunk.section_identity):
                raise _integrity("KNOWLEDGE", "KNOWLEDGE_REFERENCE_SCOPE_CONFLICT")
            fields = (
                "document_identity", "document_version_identity", "section_identity",
                "content_commitment", "metadata_commitment", "guidance_authority", "sop_backed_eligible",
            )
            if any(getattr(chunk, field) != getattr(snapshot_chunk, field) for field in fields):
                raise _integrity("KNOWLEDGE", "KNOWLEDGE_CHUNK_BINDING_CONFLICT")
            if semantics is not None and (
                ref.knowledge_snapshot_id != key.value or ref.snapshot_commitment != snapshot.snapshot_commitment
                or ref.build_id != provenance.frozen_build_identity
                or ref.content_commitment != chunk.content_commitment
                or ref.metadata_commitment != chunk.metadata_commitment
            ):
                raise _integrity("KNOWLEDGE", "KNOWLEDGE_REFERENCE_COMMITMENT_CONFLICT")
            if (chunk.sop_backed_eligible is True and chunk.guidance_authority == "SOP_BACKED_ELIGIBLE"
                    and chunk.knowledge_type in ("SOP", "RUNBOOK")
                    and not snapshot_chunk.content_truncated):
                references.append(dict(
                    reference_id=ref.reference_id, corpus_id=ref.corpus_id, index_id=ref.index_id,
                    document_id=ref.document_id, document_version=ref.document_version,
                    section_id=ref.section_id, chunk_id=ref.chunk_id, build_id=provenance.frozen_build_identity,
                    content_commitment=chunk.content_commitment, metadata_commitment=chunk.metadata_commitment,
                ))
        return dict(binding=binding, retrieval=resolution, snapshot_commitment=snapshot.snapshot_commitment,
                    references=references)

    def read_sop_references(self, incident_id: str, *, version_id: str | None = None) -> Result[SopReferences]:
        if not valid_id(incident_id):
            return invalid("incident_id")
        if version_id is not None and not valid_id(version_id):
            return invalid("version_id")
        try:
            aggregate = self._aggregate(incident_id)
            version = self._selected_version(incident_id, aggregate, version_id)
            return Found(self._sop(_binding(incident_id, version), version.artifact))
        except _READ_FAILURES as exc:
            return _source_failure(exc)

    def _references(self, binding, artifact) -> list[EvidenceReference]:
        if artifact.claim_semantics is None:
            return [dict(reference_id=ref.reference_id, canonical_path=None, fact_commitment=None,
                         reference_schema_version=None, description=ref.description,
                         resolved_target=None) for ref in artifact.provenance.evidence_references]
        snapshot = self._bound_snapshot(binding, optional=True)
        if snapshot is not None and snapshot.completeness.value != artifact.evidence_completeness.value:
            raise _integrity("EVIDENCE", "EVIDENCE_COMPLETENESS_CONFLICT")
        content = snapshot.snapshot_content if snapshot is not None else None
        references = []
        for ref in artifact.claim_semantics.evidence_references:
            if ref.evidence_snapshot_id != binding["evidence_snapshot_id"]:
                raise _integrity("EVIDENCE", "EVIDENCE_REFERENCE_SCOPE_CONFLICT")
            target = None
            if content is not None and ref.reference_schema_version == "1":
                fact = _resolve_fact(content, ref.canonical_path)
                if evidence_fact_commitment(fact) != ref.canonical_fact_commitment:
                    raise _integrity("EVIDENCE", "EVIDENCE_FACT_COMMITMENT_CONFLICT")
                parts = ref.canonical_path.split("/")
                full_event = (len(parts) == 3 and parts[1] == "event_projections"
                              or len(parts) == 4 and parts[1:3] == ["semantic_evidence", "events"])
                if isinstance(fact, dict) and full_event and set(fact) == {
                    "event_id", "detected_at", "event_source", "event_type", "severity", "selector_values",
                }:
                    if fact not in content["event_projections"]:
                        raise _integrity("EVIDENCE", "EVIDENCE_EVENT_PROJECTION_CONFLICT")
                    if valid_id(fact.get("event_id")):
                        target = dict(kind="EVENT", identity=fact["event_id"])
                if (isinstance(fact, dict) and len(parts) == 5
                        and parts[1:3] == ["semantic_evidence", "normalized_evidence"]
                        and valid_id(fact.get("record_semantic_identity"))):
                    target = dict(kind="RECORD", identity=fact["record_semantic_identity"])
            references.append(dict(
                reference_id=ref.reference_id, canonical_path=ref.canonical_path,
                fact_commitment=ref.canonical_fact_commitment,
                reference_schema_version=ref.reference_schema_version, description=None,
                resolved_target=target,
            ))
        return references

    def _version(self, incident_id, version, publication, lineage=None) -> RcaVersion:
        if lineage is None:
            lineage = self.artifacts.get_attempt_lineage(version.attempt_id)
        artifact = version.artifact
        binding = _binding(incident_id, version)
        if lineage is None or not lineage.try_outcomes:
            raise _integrity("RCA", "VERSION_ATTEMPT_MISSING")
        attempt = lineage.attempt.lineage
        last = lineage.try_outcomes[-1]
        if (attempt.attempt_id != version.attempt_id or attempt.aggregate_id != version.aggregate_id
                or attempt.evidence_snapshot_id != binding["evidence_snapshot_id"]
                or attempt.evidence_revision_id != binding["evidence_revision_id"]
                or attempt.knowledge_snapshot_id != binding["knowledge_snapshot_id"]
                or attempt.generation_provenance != artifact.provenance.generation
                or last.validated_result_id is None):
            raise _integrity("RCA", "VERSION_ATTEMPT_CONFLICT")
        generation = artifact.provenance.generation
        return dict(
            **_version_summary(version, publication), binding=binding,
            provider_id=generation.provider_id, model_id=generation.model_id,
            validated_result_id=last.validated_result_id, try_ordinal=last.identity.try_ordinal,
            diagnostic_conclusion=artifact.diagnostic_conclusion.value, summary=artifact.summary,
            severity_assessment=artifact.severity_assessment,
            evidence_completeness=artifact.evidence_completeness.value, knowledge_gap=artifact.knowledge_gap,
            limitations=list(artifact.limitations),
            hypotheses=[dict(
                statement=hypothesis.statement, evidential_support=hypothesis.evidential_support.value,
                supporting_evidence_ids=list(hypothesis.supporting_evidence_ids),
                contradicting_evidence_ids=list(hypothesis.contradicting_evidence_ids),
            ) for hypothesis in artifact.hypotheses],
            evidence_references=self._references(binding, artifact),
            remediation=[self._guidance(action) for action in artifact.remediation_actions],
            prevention=[self._guidance(action) for action in artifact.prevention_actions],
        )

    @staticmethod
    def _guidance(action):
        return dict(description=action.description, source=action.source.value,
                    knowledge_reference_ids=list(action.knowledge_reference_ids))

    def _read_version(self, incident_id, aggregate, version_id):
        if aggregate is None:
            raise ProjectionFailure(not_found())
        version = self.artifacts.get_version(version_id)
        if version is None or version.aggregate_id != aggregate.aggregate_id:
            raise ProjectionFailure(not_found())
        publication = self._publication_for(incident_id, version)
        if version.role is VersionRole.CURRENT:
            current, _, _ = self._current(incident_id, aggregate)
            if current is not None and current.version.version_id == version_id:
                return current.version, current.publication_result
            raise RcaPublicationObservationUnstable("RCA Current changed during Product read")
        if publication.disposition is PublicationDisposition.A_SIDE_COMMITTED:
            _, history, _ = self._current(incident_id, aggregate)
            selected = next((summary for summary in history if summary["version_id"] == version_id), None)
            if selected != _version_summary(version, publication):
                raise RcaPublicationObservationUnstable("RCA version changed during Product read")
        elif publication.disposition in (PublicationDisposition.APPLIED,
                                         PublicationDisposition.PRECONDITION_SUPERSEDED):
            self._verify_terminal_receipt(publication)
        else:
            observed = self._verified_publication(self._observe_publication(publication))
            version = next((row for row in observed.history if row.version_id == version_id), None)
            if version is None or observed.local_result is None:
                raise RcaPublicationObservationUnstable("RCA version changed during Product read")
            publication = observed.local_result
        return version, publication

    def read_rca_version(self, incident_id: str, version_id: str) -> Result[RcaVersion]:
        if not valid_id(incident_id):
            return invalid("incident_id")
        if not valid_id(version_id):
            return invalid("version_id")
        try:
            aggregate = self._aggregate(incident_id)
            version, publication = self._read_version(incident_id, aggregate, version_id)
            return Found(self._version(incident_id, version, publication))
        except _READ_FAILURES as exc:
            return _source_failure(exc)

    def _attempt(self, incident_id, aggregate, current):
        facts = dict(attempt_status="UNAVAILABLE", attempt_kind=None, attempt_phase=None,
                     attempt_id=None, attempt_error=None)
        if self.continuations is None or self.work is None:
            return facts
        try:
            continuation = self.continuations.get(rca_root_id(incident_id))
            work = (self.continuations.get_follow_up_work(continuation.root_id)
                    if continuation is not None else None)
        except (RcaContinuationStoreError, RuntimeWorkStoreError, ValueError) as exc:
            return dict(facts, attempt_error=failure(
                FailureStatus.INTEGRITY_FAILURE, "RUNTIME", type(exc).__name__,
                "RCA attempt authority could not be read.", disposition="REPAIR_REQUIRED",
            ).error)
        if continuation is None:
            if self.subjects is not None and current is None and any(
                row.incident_id == incident_id and row.kind.value in ("INITIAL_INCIDENT", "KNOWLEDGE_NOT_READY")
                for row in self.subjects()
            ):
                return dict(facts, attempt_status="CONFIRMED", attempt_kind="INITIAL", attempt_phase="PENDING")
            return facts
        if (continuation.incident_id != incident_id or
                (continuation.aggregate_id is not None and (
                    aggregate is None or aggregate.aggregate_id != continuation.aggregate_id))):
            return dict(facts, attempt_error=_integrity("RUNTIME", "RCA_ATTEMPT_SCOPE_CONFLICT").result.error)
        refresh = continuation.refresh_basis
        attempt_id = refresh.attempt_id if refresh else continuation.attempt_id
        kind = "REFRESH" if refresh else "INITIAL"
        if current is not None and work is not None:
            if (work.status.value == "OUTSTANDING" and current.current.freshness.value == "STALE"
                    and (refresh is None or refresh.attempt_id == current.version.attempt_id)
                    and any(member.requirement_type in ("MATERIAL_EVIDENCE", "STALE_REFRESH")
                            and (refresh is None or member != refresh.requirement)
                            for member in continuation.unresolved_frontier)):
                return dict(facts, attempt_status="CONFIRMED", attempt_kind="REFRESH", attempt_phase="PENDING")
        if attempt_id:
            try:
                lineage = self.artifacts.get_attempt_lineage(attempt_id)
                attempt_work = self.work.get(runtime_work_id(
                    RuntimeWorkKind.RCA_ATTEMPT, continuation.root_id, attempt_id,
                ))
            except RcaDomainError as exc:
                return dict(facts, attempt_error=_source_failure(exc).error)
            except (RuntimeWorkStoreError, ValueError) as exc:
                return dict(facts, attempt_error=_integrity("RUNTIME", type(exc).__name__).result.error)
            if lineage is None and work is not None and work.status.value == "OUTSTANDING" and attempt_work is None:
                admitting_initial = refresh is None and continuation.stage in ("RETRIEVAL", "ATTEMPT")
                admitting_refresh = (refresh is not None and refresh.requirement in continuation.unresolved_frontier
                                     and work.work_kind is RuntimeWorkKind.RCA_FOLLOW_UP)
                if admitting_initial or admitting_refresh:
                    return dict(facts, attempt_status="CONFIRMED", attempt_kind=kind, attempt_phase="PENDING")
            if (lineage is None or aggregate is None
                    or lineage.attempt.lineage.aggregate_id != aggregate.aggregate_id):
                return dict(facts, attempt_error=_integrity("RCA", "ATTEMPT_LINEAGE_CONFLICT").result.error)
            if refresh is not None and (
                lineage.attempt.lineage.evidence_snapshot_id != refresh.evidence_snapshot_id
                or lineage.attempt.lineage.evidence_revision_id != refresh.evidence_revision_id
                or lineage.attempt.lineage.knowledge_snapshot_id != refresh.knowledge_snapshot_id
            ):
                return dict(facts, attempt_error=_integrity("RCA", "REFRESH_LINEAGE_CONFLICT").result.error)
            phase = lineage.attempt.lifecycle.value
            error = None
            if attempt_work is not None and attempt_work.incident_id != incident_id:
                return dict(facts, attempt_error=_integrity("RUNTIME", "ATTEMPT_WORK_SCOPE_CONFLICT").result.error)
            if phase != "COMPLETED" and attempt_work is not None:
                stage, status = attempt_work.stage, attempt_work.status.value
                if status == "OUTSTANDING" and stage in ("INITIAL_INVOKING", "RETRY_INVOKING"):
                    classified_repair = self.subjects is not None and any(
                        row.incident_id == incident_id and row.kind.value.startswith("REPAIR_REQUIRED")
                        and row.attempt_id in (None, attempt_id) for row in self.subjects()
                    )
                    if classified_repair:
                        return dict(facts, attempt_error=_integrity("RUNTIME", "ATTEMPT_REPAIR_REQUIRED").result.error)
                    phase = "GENERATING"
                elif status == "OUTSTANDING" and stage == "RETRY_PENDING":
                    phase = "PENDING"
                elif status in ("EXHAUSTED", "FAILED_CLOSED"):
                    phase = "FAILED"
                if attempt_work.source_error_code:
                    error = failure(
                        FailureStatus.UNAVAILABLE, "GENERATION", attempt_work.source_error_code,
                        "The confirmed RCA execution recorded a failure.",
                        disposition=attempt_work.source_retry_disposition,
                    ).error
            if phase == "FAILED" and lineage.try_outcomes and lineage.try_outcomes[-1].failure_code:
                last = lineage.try_outcomes[-1]
                error = failure(
                    FailureStatus.UNAVAILABLE, "GENERATION", last.failure_code,
                    "The confirmed RCA attempt failed.", disposition=last.retry_disposition.value,
                ).error
            return dict(attempt_status="CONFIRMED", attempt_kind=kind, attempt_phase=phase,
                        attempt_id=attempt_id, attempt_error=error)
        if work is not None and work.incident_id == incident_id:
            if work.status.value == "OUTSTANDING":
                return dict(facts, attempt_status="CONFIRMED", attempt_kind=kind, attempt_phase="PENDING")
            if work.status.value in ("EXHAUSTED", "FAILED_CLOSED") and work.source_error_code:
                error = failure(FailureStatus.UNAVAILABLE, "RUNTIME", work.source_error_code,
                                "The confirmed RCA obligation failed.",
                                disposition=work.source_retry_disposition).error
                return dict(facts, attempt_status="CONFIRMED", attempt_kind=kind, attempt_phase="FAILED",
                            attempt_error=error)
        return facts

    def read_rca(self, incident_id: str) -> Result[RcaOverview]:
        if not valid_id(incident_id):
            return invalid("incident_id")
        try:
            aggregate = self._aggregate(incident_id)
            current, history, pending = self._current(incident_id, aggregate)
            handoff: PublicationHandoff | None = None
            newer = [(version, classification) for version, classification in pending
                     if current is None or version.version_number > current.version.version_number]
            if len(newer) > 1 and self.continuations is not None:
                try:
                    continuation = self.continuations.get(rca_root_id(incident_id))
                except (RcaContinuationStoreError, ValueError):
                    continuation = None
                if continuation and continuation.incident_id == incident_id:
                    newer = [(version, classification) for version, classification in newer
                             if version.publication_operation_id == continuation.publication_operation_id]
            if len(newer) == 1:
                version, classification = newer[0]
                handoff = dict(version_id=version.version_id,
                               publication_operation_id=version.publication_operation_id,
                               classification=classification.value)
            return Found(dict(
                incident_id=incident_id, aggregate_id=aggregate.aggregate_id if aggregate else None,
                current=self._version(incident_id, current.version, current.publication_result,
                                      current.attempt_lineage) if current else None,
                freshness=current.current.freshness.value if current else None,
                material_evidence_revision_basis=current.current.material_evidence_revision_basis if current else None,
                pending_publication=handoff, history=history, **self._attempt(incident_id, aggregate, current),
            ))
        except _READ_FAILURES as exc:
            return _source_failure(exc)
