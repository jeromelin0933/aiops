"""Loopback Product API and consumer boundary tests using isolated Runtime data."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import pytest
from pathlib import Path
from threading import Event
from time import monotonic, sleep

from event_detection.store.event_store import EventStore
from product_contracts import Failure, FailureStatus, Found
from runtime_orchestration.cli import build_runtime_application, load_runtime_config
from runtime_orchestration.orchestrator import StartupBarrierError
from runtime_orchestration.worker import CorrelationRuntimeCore, RuntimeWorkerExit, RuntimeWorkerMode
from test_runtime_host_e2e import _event


def _request(app, path, body=None, *, raw=None, host=None):
    connection = HTTPConnection("127.0.0.1", app.product_http.server_address[1], timeout=4)
    headers = {"Host": host} if host else {}
    if body is not None or raw is not None:
        headers["Content-Type"] = "application/json"
    try:
        connection.request("GET" if body is None and raw is None else "POST", path,
                           body=json.dumps(body) if body is not None else raw, headers=headers)
        response = connection.getresponse()
        assert response.headers.get_content_type() == "application/json"
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def _config():
    path = Path("configs/runtime_orchestration.yaml").resolve()
    config = replace(load_runtime_config(path), rca=None)
    return path, config


class _MappingPort:
    def __init__(self):
        self.slow_jira = Event()
        self.release_jira = Event()

    def read_mapping(self, incident_id, target):
        if target == "JIRA" and self.slow_jira.is_set():
            assert self.release_jira.wait(8)
        return Found(dict(incident_id=incident_id, target=target, external_id=f"{target}-1",
                          display_id=f"{target}-1", url=None))

    def read_delivery(self, incident_id, target):
        return Found(dict(incident_id=incident_id, target=target, delivery_id=f"delivery-{target}",
                          status="DELIVERED", updated_at="2026-12-06T02:00:00Z", error=None))

    def reconcile_delivery(self, *_args):
        raise AssertionError("Product reads must not initiate delivery")


@pytest.mark.parametrize("severity", ["LOW", "MEDIUM", "HIGH", "CRITICAL"])
def test_product_http_and_native_clients_share_authority(tmp_path, monkeypatch, severity):
    path, config = _config()
    event = _event("EVT-PRODUCT-HTTP", "brute_force_detected", datetime.now(timezone.utc),
                   source_ip="203.0.113.84")
    event["severity"] = severity
    EventStore(tmp_path / config.authority_stores.event_store_path).write(event)
    startup_pending, release_startup = Event(), Event()
    candidate_entered, release_candidate = Event(), Event()
    original_startup = CorrelationRuntimeCore.startup

    def slow_startup(self):
        startup_pending.set()
        assert release_startup.wait(8)
        original_startup(self)

    class SlowCandidate:
        def ensure_automatic_candidate(self, revision):
            assert revision["sop_followed"] == "NO"
            candidate_entered.set()
            assert release_candidate.wait(10)
            return Failure(FailureStatus.UNAVAILABLE, dict(
                source="CANDIDATE", code="TEST_FAILURE", retry_disposition=None,
                message="Controlled failure", field_path=None,
            ))

    monkeypatch.setattr(CorrelationRuntimeCore, "startup", slow_startup)
    mappings = _MappingPort()
    app = build_runtime_application(
        config, project_root=tmp_path, config_path=path, product_port=0,
        product_data_mode="DEVELOPMENT_TEST", external_mappings=mappings,
        candidate_handoff=SlowCandidate(),
    )
    service = app.product_service

    def client():
        try:
            assert startup_pending.wait(8)
            assert _request(app, "/api/health")[0] == 503
            assert _request(app, "/api/incidents?view=active")[0] == 503
            release_startup.set()
            deadline = monotonic() + 8
            while monotonic() < deadline:
                code, body = _request(app, "/api/incidents?view=active")
                if code == 200 and body["value"] and body["value"][0]["status"] == "ASSIGNED":
                    break
                sleep(0.02)
            else:
                raise AssertionError("Runtime never published the assigned Incident")
            assert _request(app, "/api/health") == (200, dict(
                status="FOUND", value=dict(ready=True, data_mode="DEVELOPMENT_TEST"), error=None))
            incident_id = body["value"][0]["incident_id"]
            assert body["value"][0]["severity"] == severity
            assert service.list_incidents("active").value[0]["severity"] == severity
            route = f"/api/incidents/{incident_id}"
            code, detail = _request(app, route)
            assert code == 200
            assert detail["value"]["severity"] == severity
            assert service.read_incident(incident_id).value["severity"] == severity
            assert detail["value"]["correlated_events"]["value"][0]["event_id"] == "EVT-PRODUCT-HTTP"
            assert detail["value"]["jira"]["value"]["external_id"] == "JIRA-1"
            assert detail["value"]["discord_delivery"]["value"]["status"] == "DELIVERED"
            assert service.read_incident(incident_id).value["jira"].value["target"] == "JIRA"
            mappings.slow_jira.set()
            code, detail = _request(app, route)
            assert code == 200
            assert detail["value"]["jira"]["status"] == "UNAVAILABLE"
            assert detail["value"]["jira_delivery"]["status"] == "FOUND"
            assert detail["value"]["discord"]["status"] == "FOUND"
            mappings.release_jira.set()
            assert _request(app, route + "/rca")[0] == 503
            assert _request(app, route + "/rca/versions/unknown")[0] == 503
            assert _request(app, route + "/evidence")[0] == 503
            assert _request(app, route + "/sop-references")[0] == 503
            assert _request(app, route + "/evidence?basis=latest_capture&version_id=other")[0] == 400
            assert _request(app, "/api/incidents?view=active&view=history")[0] == 400
            assert _request(app, "/api/incidents?view=active&other=x")[0] == 400
            assert _request(app, route + "/start-work", raw='{"actor_profile_id":1,"actor_profile_id":2}')[0] == 400
            assert _request(app, route + "/start-work", host="other.example", body={})[0] == 400
            start = dict(workflow_operation_id="op/start", actor_profile_id="engineer-a")
            assert _request(app, route + "/start-work", dict(start, actor="engineer-a"))[0] == 400
            assert _request(app, route + "/start-work", dict(start, actor_profile_id="engineer-b"))[0] == 403
            code, started = _request(app, route + "/start-work", start)
            assert code == 200
            assert _request(app, route + "/operations/op%2Fstart") == (200, started)
            assert _request(app, route + "/resolutions", dict(
                workflow_operation_id="op-resolution", actor_profile_id="engineer-a",
                actual_action="Restarted", resolution_note="Service recovered", sop_followed="NO",
                deviation_reason="SOP endpoint unavailable",
            ))[0] == 200
            assert candidate_entered.wait(4)
            assert service.list_resolution_revisions(incident_id).value[0]["revision"] == 1
            review = dict(workflow_operation_id="op-review", actor_profile_id="supervisor",
                          target_resolution_revision=True, review_approved=True, recovery_verified=True)
            assert _request(app, route + "/review-attempts", review)[0] == 400
            code, closed = _request(app, route + "/review-attempts", dict(review, target_resolution_revision=1))
            assert code == 200 and closed["value"]["resulting_status"] == "CLOSED"
            history = _request(app, "/api/incidents?view=history")[1]["value"]
            assert history[0]["incident_id"] == incident_id
            assert history[0]["severity"] == severity
            assert service.list_incidents("history").value[0]["severity"] == severity
            assert _request(app, route + "/operations/op%2Fstart") == (200, started)
            release_candidate.set()
            app.worker.stop_controller.request_stop()
            assert _request(app, "/api/health")[0] == 503
        finally:
            release_startup.set()
            release_candidate.set()
            mappings.release_jira.set()
            app.worker.stop_controller.request_stop()

    try:
        with ThreadPoolExecutor(max_workers=1) as clients:
            result = clients.submit(client)
            assert app.run(RuntimeWorkerMode.CONTINUOUS) is RuntimeWorkerExit.DRAINED
            result.result(timeout=10)
    finally:
        app.close()


def test_listener_reports_runtime_startup_integrity_failure(tmp_path):
    path, config = _config()
    store_path = tmp_path / config.authority_stores.event_store_path
    store_path.parent.mkdir()
    store_path.write_text("{broken", encoding="utf-8")
    app = build_runtime_application(config, project_root=tmp_path, config_path=path,
                                    product_data_mode="DEVELOPMENT_TEST", product_port=0)
    try:
        try:
            app.run(RuntimeWorkerMode.RUN_UNTIL_IDLE)
        except StartupBarrierError:
            assert _request(app, "/api/health")[0] == 500
            assert _request(app, "/api/incidents?view=active")[0] == 500
        else:
            raise AssertionError("malformed event authority passed recovery")
    finally:
        app.close()
