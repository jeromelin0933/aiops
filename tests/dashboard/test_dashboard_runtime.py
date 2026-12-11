"""SPEC-019 loopback integration with isolated authoritative workflow and Candidate stores."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPConnection
import os
from pathlib import Path
import subprocess
from time import monotonic, sleep
from urllib.parse import quote

import pytest

from event_detection.store.event_store import EventStore
from knowledge_candidate.service import unavailable
from runtime_orchestration.cli import build_runtime_application
from runtime_orchestration.worker import RuntimeWorkerMode
from test_product_http import _config, _request
from test_runtime_host_e2e import _event


def eventually(check):
    deadline = monotonic() + 10
    while monotonic() < deadline:
        result = check()
        if result:
            return result
        sleep(0.05)
    raise AssertionError("Expected Runtime state did not become visible")


def page(app, target):
    conn = HTTPConnection("127.0.0.1", app.product_http.server_address[1], timeout=4)
    try:
        conn.request("GET", target)
        response = conn.getresponse()
        return response.status, response.headers.get_content_type(), response.read()
    finally:
        conn.close()


def test_same_origin_workflow_and_candidate_recovery(tmp_path):
    config_path, config = _config()
    event = _event("EVT-DASHBOARD", "brute_force_detected", datetime.now(timezone.utc),
                   source_ip="203.0.113.84")
    EventStore(tmp_path / config.authority_stores.event_store_path).write(event)

    class DroppedNotification:
        def ensure_automatic_candidate(self, revision):
            raise RuntimeError("Controlled notification failure")

    app = build_runtime_application(config, project_root=tmp_path, config_path=config_path,
                                    product_data_mode="DEVELOPMENT_TEST", product_port=0,
                                    candidate_handoff=DroppedNotification())

    def exercise():
        try:
            def assigned():
                if app.product_service.health().status != "FOUND":
                    return None
                status, result = _request(app, "/api/incidents?view=active")
                if status == 200:
                    return next((row for row in result["value"] if row["status"] == "ASSIGNED"), None)
                return None

            incident = eventually(assigned)
            identifier = incident["incident_id"]
            deep_link = "/incidents/" + quote(identifier, safe="")
            incident_route = "/api" + deep_link
            for target in ("/", deep_link, "/incidents/id%2Fwith%2Bplus", "/knowledge-candidates"):
                status, mime, body = page(app, target)
                assert (status, mime) == (200, "text/html")
                assert b"/dashboard-assets/dashboard.js" in body
            assert page(app, "/dashboard-assets/dashboard.js")[:2] == (200, "text/javascript")
            assert page(app, "/dashboard-assets/%2e%2e%2fAGENTS.md")[:2] == (404, "application/json")
            assert page(app, "/api/unknown")[:2] == (404, "application/json")
            start = dict(workflow_operation_id="start", actor_profile_id="engineer-a")
            assert _request(app, incident_route + "/start-work", dict(start, actor_profile_id="engineer-b"))[0] == 403
            started = _request(app, incident_route + "/start-work", start)
            assert started[1]["value"]["resulting_status"] == "IN_PROGRESS"
            assert _request(app, incident_route + "/operations/start") == started
            resolution = dict(workflow_operation_id="resolution-1", actor_profile_id="engineer-a",
                              actual_action="Restarted", resolution_note="Checked services", sop_followed="NO",
                              additional_note=None, deviation_reason="Runbook step unavailable")
            first = _request(app, incident_route + "/resolutions", resolution)
            assert first[1]["value"]["resulting_status"] == "AWAITING_REVIEW"
            assert _request(app, incident_route + "/resolutions", resolution) == first
            review = dict(workflow_operation_id="review-1", actor_profile_id="supervisor",
                          target_resolution_revision=1, review_approved=True, recovery_verified=False)
            assert _request(app, incident_route + "/review-attempts", review)[1]["value"]["resulting_status"] == "AWAITING_REVIEW"
            second = dict(resolution, workflow_operation_id="resolution-2", sop_followed="YES", deviation_reason=None)
            assert _request(app, incident_route + "/resolutions", second)[0] == 200
            stale = dict(review, workflow_operation_id="stale-review", recovery_verified=True)
            assert _request(app, incident_route + "/review-attempts", stale)[0] == 409
            latest = dict(stale, workflow_operation_id="close", target_resolution_revision=2)
            closure = _request(app, incident_route + "/review-attempts", latest)
            assert closure[1]["value"]["resulting_status"] == "CLOSED"
            assert _request(app, incident_route + "/review-attempts", latest) == closure
            assert [row["revision"] for row in _request(app, incident_route + "/resolution-revisions")[1]["value"]] == [1, 2]
            assert _request(app, incident_route + "/resolution-revisions?unexpected=yes")[0] == 400
            assert _request(app, "/api/incidents?view=history")[1]["value"][0]["incident_id"] == identifier
            return identifier
        finally:
            app.worker.stop_controller.request_stop()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(exercise)
            app.run(RuntimeWorkerMode.CONTINUOUS)
            identifier = future.result()
    finally:
        app.close()

    restarted = build_runtime_application(config, project_root=tmp_path, config_path=config_path,
                                          product_data_mode="DEVELOPMENT_TEST", product_port=0)
    candidates = "/api/knowledge-candidates"

    def verify_recovery():
        try:
            def automatic():
                if restarted.product_service.health().status != "FOUND":
                    return None
                code, result = _request(restarted, candidates)
                return result["value"] if code == 200 else None

            auto, = eventually(automatic)
            assert (auto["incident_id"], auto["creation_source"], auto["resolution_revision"]) == (identifier, "AUTOMATIC", 1)
            intent = dict(incident_id=identifier, resolution_revision=2, actor_profile_id="engineer-a", reason="Clarify SOP")
            assert _request(restarted, candidates, dict(intent, status="PENDING"))[0] == 400
            manual = _request(restarted, candidates, intent)
            assert manual[0] == 200 and _request(restarted, candidates, intent) == manual
            manual_id = manual[1]["value"]["candidate_id"]
            for item, decision in ((auto["candidate_id"], "APPROVED"), (manual_id, "REJECTED")):
                detail = candidates + "/" + item
                review = dict(review_operation_id=decision, actor_profile_id="supervisor",
                              decision=decision, review_note="Verified source")
                assert _request(restarted, detail + "/review", dict(review, actor_profile_id="engineer-a"))[0] == 403
                receipt = _request(restarted, detail + "/review", review)
                assert receipt[0] == 200
                assert _request(restarted, detail + "/review", review) == receipt
                projection = _request(restarted, detail)[1]["value"]
                assert projection["status"] == decision
                assert projection["review_receipt"] == receipt[1]["value"]
                assert projection["resolution"]["status"] == "FOUND"
                assert [row["action"] for row in projection["audit"]] == ["CREATED", "REVIEWED"]
            assert restarted.product_service.read_incident(identifier).value["status"] == "CLOSED"
        finally:
            restarted.worker.stop_controller.request_stop()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(verify_recovery)
            restarted.run(RuntimeWorkerMode.CONTINUOUS)
            future.result()
    finally:
        restarted.close()


def test_chromium_native_workflow(tmp_path, monkeypatch):
    browser = os.environ.get("SPEC019_CHROMIUM")
    if not browser:
        pytest.skip("Set SPEC019_CHROMIUM to an installed Chromium browser")
    config_path, config = _config()
    event = _event("EVT-BROWSER", "brute_force_detected", datetime.now(timezone.utc), source_ip="203.0.113.84")
    EventStore(tmp_path / config.authority_stores.event_store_path).write(event)
    app = build_runtime_application(config, project_root=tmp_path, config_path=config_path,
                                    product_data_mode="DEVELOPMENT_TEST", product_port=0)
    candidates = app.product_http.candidate_service
    original_review = candidates.review

    def drop_review_response(*args, **kwargs):
        result = original_review(*args, **kwargs)
        assert result.status == "FOUND"
        return unavailable()

    monkeypatch.setattr(candidates, "review", drop_review_response)

    def drive():
        try:
            def assigned():
                result = app.product_service.list_incidents("active")
                if result.status == "FOUND":
                    return next((row for row in result.value if row["status"] == "ASSIGNED"), None)
                return None

            incident = eventually(assigned)
            port = app.product_http.server_address[1]
            subprocess.run(["node", str(Path(__file__).with_name("browser_smoke.mjs")), browser,
                            f"http://127.0.0.1:{port}", incident["incident_id"]], check=True, timeout=100)
            assert app.product_service.read_incident(incident["incident_id"]).value["status"] == "CLOSED"
        finally:
            app.worker.stop_controller.request_stop()

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(drive)
            app.run(RuntimeWorkerMode.CONTINUOUS)
            result.result()
    finally:
        app.close()
