"""Offline checks for the SPEC-018-A contract examples."""

import json
import unittest
from dataclasses import asdict
from pathlib import Path
from typing import get_type_hints

from src import product_contracts as contract


class ProductContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).parent / "fixtures" / "prd005" / "SPEC018_CONTRACT_EXAMPLES.json"
        cls.examples = json.loads(path.read_text(encoding="utf-8"))
        cls.http = cls.examples["http"]

    def value(self, name):
        return self.http[name]["response"]["body"]["value"]

    def assert_dto_fields(self, dto, value):
        self.assertEqual(set(get_type_hints(dto)), set(value))

    def test_http_envelopes_and_statuses(self):
        for name, example in self.http.items():
            with self.subTest(name=name):
                response = example["response"]
                body = response["body"]
                status = body["status"]
                self.assertEqual(response["http_status"], contract.HTTP_STATUS[status])
                if status == "FOUND":
                    self.assertEqual(json.loads(json.dumps(asdict(contract.Found(body["value"])))), body)
                else:
                    self.assertIsNone(body["value"])
                    self.assert_dto_fields(contract.SourceError, body["error"])
                    failure = contract.Failure(contract.FailureStatus(status), body["error"])
                    self.assertEqual(json.loads(json.dumps(asdict(failure))), body)
        conflict = self.http["operation_conflict"]["response"]["body"]
        self.assertEqual(conflict["error"]["retry_disposition"], "REPAIR_REQUIRED")
        self.assertEqual(self.value("history"), [])

    def test_shared_read_shapes_and_scope(self):
        detail = self.value("incident_detail")
        current = self.value("rca_current")
        stale = self.value("rca_stale")
        evidence = self.value("evidence")
        sop = self.value("sop_references")
        self.assert_dto_fields(contract.IncidentDetail, detail)
        self.assert_dto_fields(contract.RcaOverview, current)
        self.assert_dto_fields(contract.RcaVersion, current["current"])
        self.assert_dto_fields(contract.BoundedEvidence, evidence)
        self.assert_dto_fields(contract.SopReferences, sop)
        self.assertIn(detail["status"], contract.ACTIVE_STATUSES)
        self.assertEqual(stale["attempt_phase"], "FAILED")
        self.assertEqual(stale["freshness"], "STALE")
        self.assertEqual(stale["current"], current["current"])
        self.assertEqual(current["current"], self.value("rca_version"))
        handoff = self.value("rca_publication_handoff")
        self.assertEqual(handoff["current"], current["current"])
        target = handoff["history"][-1]
        self.assertEqual(handoff["pending_publication"]["version_id"], target["version_id"])
        self.assertEqual(target["role"], "COMMITTED_UNPUBLISHED")
        binding = current["current"]["binding"]
        self.assertEqual(binding, sop["binding"])
        self.assertEqual(binding, evidence["version_binding"])
        self.assertEqual(binding["incident_id"], detail["incident_id"])
        self.assertEqual(binding["evidence_snapshot_id"], evidence["evidence_snapshot_id"])
        self.assertEqual((sop["retrieval"], sop["references"]), ("NO_MATCH", []))
        match = self.value("sop_match")
        backed = self.value("rca_sop_backed_version")
        self.assertEqual(backed["binding"], match["binding"])
        self.assertEqual(backed["remediation"][0]["source"], "SOP_BACKED")
        self.assertEqual(backed["remediation"][0]["knowledge_reference_ids"], [match["references"][0]["reference_id"]])
        self.assertEqual(self.http["sop_unavailable"]["response"]["http_status"], 503)

    def test_workflow_and_candidate_use_durable_identities(self):
        submission = self.value("submit_resolution")
        review = self.value("review_attempt")
        handoff = self.examples["candidate_handoff"]
        for name, request_type in (
            ("start_work", contract.WorkflowRequest),
            ("submit_resolution", contract.SubmitResolution),
            ("review_attempt", contract.ReviewAttempt),
        ):
            with self.subTest(name=name):
                self.assert_dto_fields(request_type, self.http[name]["request"]["body"])
                self.assert_dto_fields(contract.WorkflowReceipt, self.value(name))
        self.assertEqual(submission, self.value("operation_receipt"))
        self.assertEqual(submission["resolution"], handoff["request"])
        self.assertEqual(submission["result_reference"], handoff["response"]["value"]["resolution_submission_id"])
        self.assertEqual(review["resulting_status"], "AWAITING_REVIEW")
        self.assertFalse(review["review"]["recovery_verified"])
        detail = self.value("incident_detail")
        self.assertEqual(
            [entry["action"] for entry in detail["timeline"]],
            ["INCIDENT_CREATED", "AUTO_ASSIGN", "START_WORK", "SUBMIT_RESOLUTION", "REVIEW_ATTEMPT"],
        )
        self.assertEqual(detail["updated_at"], review["completed_at"])

    def test_correlated_events_follow_incident_event_order(self):
        detail = self.value("incident_detail")
        events = detail["correlated_events"]
        self.assertEqual(events["status"], "FOUND")
        self.assertIsNone(events["error"])
        self.assertEqual([event["event_id"] for event in events["value"]], detail["event_ids"])
        event = events["value"][0]
        self.assert_dto_fields(contract.EventSummary, event)
        self.assertEqual(event["event_id"], detail["anchor_event_id"])
        self.assertEqual(event["event_id"], detail["timeline"][0]["event_id"])
        self.assertEqual(event["event_source"], "log_event_detection")
        self.assertEqual(event["event_type"], "rate_limit_storm")
        self.assertEqual(event["service_name"], "worker")
        self.assertEqual(event["target_service"], "worker-api")

    def test_version_references_resolve_to_scoped_public_ids(self):
        version = self.value("rca_version")
        evidence = self.value("evidence")
        self.assertEqual(version["binding"], evidence["version_binding"])
        log, event = version["evidence_references"]
        for reference in (log, event):
            self.assert_dto_fields(contract.EvidenceReference, reference)
            self.assert_dto_fields(contract.EvidenceTarget, reference["resolved_target"])
            self.assertNotEqual(reference["reference_id"], reference["resolved_target"]["identity"])
        self.assertEqual(log["canonical_path"], "/semantic_evidence/normalized_evidence/LOKI/0")
        self.assertEqual(log["resolved_target"], {"kind": "RECORD", "identity": evidence["items"][0]["record_id"]})
        self.assertEqual(event["resolved_target"], {"kind": "EVENT", "identity": evidence["event_ids"][0]})
        citation = self.examples["chatops"]["response"]["value"]["citations"][0]
        self.assertEqual(citation["source"], "EVIDENCE")
        self.assertEqual(citation["snapshot_id"], evidence["evidence_snapshot_id"])
        self.assertEqual(citation["version_id"], version["version_id"])
        self.assertEqual(citation["reference_id"], log["resolved_target"]["identity"])

        sop = self.value("sop_match")
        citation = self.examples["chatops_sop"]["response"]["value"]["citations"][0]
        reference = sop["references"][0]
        self.assert_dto_fields(contract.SopReference, reference)
        self.assertEqual(citation["source"], "SOP")
        self.assertEqual(citation["incident_id"], sop["binding"]["incident_id"])
        self.assertEqual(citation["version_id"], sop["binding"]["version_id"])
        self.assertEqual(citation["snapshot_id"], sop["binding"]["knowledge_snapshot_id"])
        self.assertEqual(citation["reference_id"], reference["reference_id"])
        self.assertNotEqual(citation["reference_id"], reference["chunk_id"])

    def test_downstream_scope_and_annotations(self):
        chat = self.examples["chatops"]
        reply = chat["response"]["value"]
        self.assert_dto_fields(contract.ChatOpsRequest, chat["request"])
        self.assert_dto_fields(contract.ChatOpsReply, reply)
        self.assertEqual(reply["request_id"], chat["request"]["request_id"])
        self.assertEqual(reply["thread_id"], chat["request"]["thread"]["thread_id"])
        self.assertEqual(reply["incident_id"], chat["request"]["incident_id"])
        self.assertTrue(all(item["incident_id"] == reply["incident_id"] for item in reply["citations"]))
        mapping = self.examples["external_mapping"]
        detail = self.value("incident_detail")
        self.assertEqual(mapping["mapping"], detail["jira"])
        self.assertEqual(mapping["latest_delivery"], detail["jira_delivery"])
        for method in (
            contract.ProductService.read_incident,
            contract.ProductService.read_bounded_evidence,
            contract.ProductService.review_attempt,
            contract.CandidateHandoff.ensure_automatic_candidate,
            contract.ExternalDelivery.reconcile_delivery,
            contract.ChatOpsHandler.answer,
        ):
            self.assertIn("return", get_type_hints(method))
