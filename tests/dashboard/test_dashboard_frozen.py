"""Browser verification using the unchanged SPEC-018 contract examples."""

import json
import os
from pathlib import Path
import subprocess

import pytest

from product_api.http import ProductHttpServer
from product_contracts import Failure, FailureStatus, Found


def test_chromium_frozen_contract():
    browser = os.environ.get("SPEC019_CHROMIUM")
    if not browser:
        pytest.skip("Set SPEC019_CHROMIUM to an installed Chromium browser")
    examples_path = Path(__file__).parents[1] / "fixtures/prd005/SPEC018_CONTRACT_EXAMPLES.json"
    examples = json.loads(examples_path.read_text(encoding="utf-8"))["http"]

    def result(name):
        body = examples[name]["response"]["body"]
        return Found(body["value"]) if body["status"] == "FOUND" else Failure(FailureStatus(body["status"]), body["error"])

    class FrozenReads:
        rca_reads = 0
        intent = None
        replayed = False
        health_failure = False

        def health(self):
            if self.health_failure:
                self.health_failure = False
                return result("rca_unavailable")
            return result("health")

        def list_incidents(self, view):
            return result(view)

        def read_incident(self, incident_id):
            return result("incident_detail")

        def read_rca(self, incident_id):
            self.rca_reads += 1
            if self.rca_reads == 1:
                return result("rca_stale")
            overview = result("rca_publication_handoff").value
            older = {**overview["history"][0], "version_id": "fixture-historical", "role": "HISTORICAL"}
            return Found({**overview, "history": [*overview["history"], older]})

        def read_rca_version(self, incident_id, version_id):
            overview = result("rca_publication_handoff").value
            unpublished = overview["history"][1]
            assert version_id in (unpublished["version_id"], "fixture-historical")
            historical = unpublished if version_id == unpublished["version_id"] else {
                **overview["history"][0], "version_id": version_id, "role": "HISTORICAL",
            }
            current = overview["current"]
            return Found({**current, **historical, "binding": {**current["binding"], "version_id": version_id}})

        def read_bounded_evidence(self, incident_id, *, latest_capture, **_selectors):
            evidence = result("evidence")
            if not latest_capture:
                return evidence
            sources = [row if row["status"] != "UNAVAILABLE" else {
                **row, "status": "EMPTY", "record_count": 0, "error": None,
            } for row in evidence.value["sources"]]
            return Found({**evidence.value, "version_binding": None, "sources": sources})

        def read_sop_references(self, incident_id, *, version_id):
            return result("sop_references")

        def list_resolution_revisions(self, incident_id):
            return Found([result("incident_detail").value["latest_resolution"]])

        def submit_resolution(self, incident_id, body):
            if self.intent is None:
                self.intent = body
                return result("rca_unavailable")
            assert body == self.intent
            self.replayed = True
            self.health_failure = True
            receipt = result("operation_receipt").value
            return Found({**receipt, "workflow_operation_id": body["workflow_operation_id"]})

        def read_operation(self, incident_id, operation_id):
            assert operation_id == self.intent["workflow_operation_id"]
            return result("wrong_scope")

    reads = FrozenReads()
    server = ProductHttpServer(reads, 0)
    server.start()
    try:
        subprocess.run(["node", str(Path(__file__).with_name("browser_smoke.mjs")), browser,
                        f"http://127.0.0.1:{server.server_address[1]}", "INC-contract-01", "frozen"],
                       check=True, timeout=100)
        assert reads.replayed
    finally:
        server.close()
