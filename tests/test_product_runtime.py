"""Verify short Product operations while Native Runtime waits on Provider I/O."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import sys
from threading import Event
from types import SimpleNamespace

from incident_evidence import LokiRangeAdapter, PrometheusRangeAdapter, SourceStatus
from incident_management.contracts import IncidentStatus
from product_contracts import FailureStatus
from runtime_orchestration.cli import build_runtime_application, load_runtime_config
from runtime_orchestration.clock import RuntimeClock
from runtime_orchestration.worker import RuntimeWorkerExit, RuntimeWorkerMode
from test_incident_evidence_capture import FakeAdapter
from test_product_http import _request
from test_runtime_host_e2e import _event, _HostRuntime
from test_spec_016_runtime_host import NOW, _cli_config, _seed_active_knowledge


class _MemoryCollection:
    def __init__(self, metadata, configuration):
        self.metadata = metadata
        self.configuration = {
            "hnsw": {"space": configuration["hnsw"]["space"], "ef_construction": 100,
                     "ef_search": 100, "max_neighbors": 16, "resize_factor": 1.2,
                     "sync_threshold": 1000},
            "spann": None, "embedding_function": None,
        }
        self.items = {}

    def add(self, **items):
        self.items = items

    def get(self, **_kwargs):
        return self.items

    def query(self, *, n_results, **_kwargs):
        ids = self.items["ids"][:n_results]
        return dict(ids=[ids], distances=[[0.1] * len(ids)],
                    metadatas=[self.items["metadatas"][:n_results]])


class _MemoryChroma:
    def __init__(self):
        self.collections = {}
        self.closed = Event()

    def create_collection(self, name, *, metadata, configuration, embedding_function):
        collection = _MemoryCollection(metadata, configuration)
        self.collections[name] = collection
        return collection

    def get_collection(self, name, *, embedding_function):
        return self.collections[name]

    def close(self):
        self.closed.set()


def test_real_composition_remains_ready_during_slow_generation_provider(tmp_path, monkeypatch):
    event = _event("EVT-PRODUCT-SLOW-D", "brute_force_detected",
                   datetime(2026, 9, 15, tzinfo=timezone.utc), source_ip="203.0.113.85")
    event["detection_method"] = "isolation_forest"
    seed = _HostRuntime(tmp_path / "runtime", [event])
    try:
        seed.run_until_idle()
        incident, = seed.incidents.list_incidents_by_workflow_status(IncidentStatus.ASSIGNED)
    finally:
        seed.close()
    config_path = _cli_config(tmp_path)
    chroma = _MemoryChroma()
    entered, release, provider_closed = Event(), Event(), Event()
    slow_query, query_entered, release_query = Event(), Event(), Event()

    def generate(**_kwargs):
        entered.set()
        assert release.wait(12)
        raise TimeoutError("controlled Provider timeout")

    def embed(**kwargs):
        if slow_query.is_set():
            query_entered.set()
            assert release_query.wait(12)
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[0.1] * 768)
                                           for _ in kwargs["contents"]])

    embedding = SimpleNamespace(models=SimpleNamespace(embed_content=embed), close=lambda: None)
    generation = SimpleNamespace(
        models=SimpleNamespace(count_tokens=lambda **_: SimpleNamespace(total_tokens=10),
                               generate_content=generate), close=provider_closed.set,
    )
    _seed_active_knowledge(tmp_path, embedding, chroma)
    slow_query.set()
    monkeypatch.setitem(sys.modules, "chromadb", SimpleNamespace(PersistentClient=lambda **_: chroma))
    monkeypatch.setitem(sys.modules, "chromadb.config", SimpleNamespace(Settings=lambda **_: object()))
    monkeypatch.setattr("runtime_orchestration.cli.create_google_client", lambda **_: embedding)
    monkeypatch.setattr("runtime_orchestration.cli.create_google_generation_client", lambda *_: generation)
    monkeypatch.setattr(LokiRangeAdapter, "collect",
                        lambda self, request: FakeAdapter(SourceStatus.EMPTY).collect(request))
    monkeypatch.setattr(PrometheusRangeAdapter, "collect",
                        lambda self, request: FakeAdapter(SourceStatus.EMPTY).collect(request))
    monkeypatch.setattr("runtime_orchestration.cli.RuntimeClock.system",
                        lambda: RuntimeClock(lambda: NOW, lambda: 0.0, lambda _: None))
    app = build_runtime_application(load_runtime_config(config_path), project_root=tmp_path,
                                    config_path=config_path, product_data_mode="DEVELOPMENT_TEST",
                                    product_port=0)
    service = app.product_service

    def client():
        try:
            assert query_entered.wait(8), "The Native Knowledge Provider seam was never entered"
            preparing = service.read_rca(incident.incident_id).value
            assert preparing["attempt_kind"] == "INITIAL" and preparing["attempt_phase"] == "PENDING"
            assert preparing["attempt_id"] is None and preparing["attempt_error"] is None
            release_query.set()
            assert entered.wait(8), "The Native Provider seam was never entered"
            assert service.health().status == "FOUND"
            incident_route = f"/api/incidents/{incident.incident_id}"
            code, response = _request(app, incident_route + "/rca")
            assert code == 200
            rca = response["value"]
            assert rca == service.read_rca(incident.incident_id).value
            assert rca["attempt_kind"] == "INITIAL"
            assert rca["attempt_phase"] == "GENERATING"
            assert rca["current"] is None
            code, bounded = _request(app, incident_route + "/evidence?basis=latest_capture")
            assert code == 200 and bounded["value"]["version_binding"] is None
            assert bounded["value"] == service.read_bounded_evidence(
                incident.incident_id, latest_capture=True).value
            started = service.start_work(incident.incident_id, dict(
                actor_profile_id="engineer-a", workflow_operation_id="start-during-generation",
            ))
            assert started.value["resulting_status"] == "IN_PROGRESS"
            assert service.read_operation(incident.incident_id, "start-during-generation") == started
            assert not provider_closed.is_set()
            app.worker.stop_controller.request_stop()
            assert service.health().status is FailureStatus.UNAVAILABLE
        finally:
            release_query.set()
            release.set()
            app.worker.stop_controller.request_stop()

    try:
        with ThreadPoolExecutor(max_workers=1) as callers:
            result = callers.submit(client)
            assert app.run(RuntimeWorkerMode.RUN_UNTIL_IDLE) is RuntimeWorkerExit.DRAINED
            result.result(timeout=10)
    finally:
        app.close()
    assert chroma.closed.is_set() and provider_closed.is_set()
