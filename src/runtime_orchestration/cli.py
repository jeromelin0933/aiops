"""First-class config-driven SPEC-011 Runtime process boundary."""

from __future__ import annotations

import argparse
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import sha256
import logging
from pathlib import Path
import signal
from typing import Callable

from alert_correlation import AlertCorrelationPolicyEngine, DEFAULT_POLICY_REGISTRY
from alert_correlation.state import PendingStateService, SqliteCorrelationStateStore
from event_detection.store.event_store import EventStore
from incident_management import IncidentManager, SqliteIncidentStore
from shadow_management import ShadowManager, SqliteShadowStore
from incident_evidence import (
    EvidenceCaptureService, EvidenceSource, LokiRangeAdapter,
    PrometheusRangeAdapter, SqliteEvidenceStore,
    effective_capture_config_identity, load_evidence_policy,
    SourceAdmissionPolicy, DEFAULT_SOURCE_REQUEST_POLICIES,
)
from knowledge_index import (
    ChromaIndexAdapter, GoogleEmbeddingAdapter, KnowledgeRetrievalService,
    KnowledgeSnapshotService, SqliteKnowledgeStore, load_knowledge_config,
)
from knowledge_index.google_embedding_adapter import create_google_client
from llm_generation.config import load_generation_config
from llm_generation.facade import CandidateDHandoffFacade
from llm_generation.google_generation_adapter import (
    GoogleGenerationAdapter, create_google_generation_client,
)
from llm_generation.service import GenerationService, ProviderCapability
from llm_generation.sqlite_store import CandidateDStore
from product_api.http import ProductHttpServer
from product_api.runtime import ProductOperations, ProductRuntime, ProductService
from product_api.rca_reads import RcaReads
from product_api.service import IncidentReads
from product_api.workflow import HumanWorkflow
from knowledge_candidate.recovery import CandidateRecovery
from knowledge_candidate.service import CandidateService
from knowledge_candidate.store import CandidateStore
from .operational import OperationalMappings, RuntimeOperational
from product_contracts import CandidateHandoff, DataMode, ExternalMappingReads
from rca_integration.publication import RcaPublicationCoordinator
from rca_persistence import SqliteRcaStore

from .assignment import AutoAssignOrchestrator
from .clock import RuntimeClock
from .config import RuntimeConfig, load_runtime_config
from .intake import DurableEventIntake
from .orchestrator import RuntimeBootstrap
from .pending import PendingOrchestrator, PendingSweepScheduler
from .reconciliation import InitialCorrelationOrchestrator
from .recovery import RuntimeStateRecoveryClassifier
from .retry import DurableRetryController, TerminalFailureRecorder
from .rca_continuation import SqliteRcaContinuationStore
from .rca_execution import RcaAttemptExecutor
from .rca_followup import RcaFollowUpOrchestrator
from .rca_host import RcaRuntimeHost
from .rca_initial import InitialRcaOrchestrator
from .rca_publication import RcaPublicationOrchestrator
from .rca_runtime_actions import RcaRuntimeActions
from .sqlite_work_store import SqliteRuntimeWorkStore
from .telemetry import StdlibRuntimeTelemetry
from .worker import (
    AuthoritativeTerminalRetryExecutor,
    CorrelationRuntimeCore,
    CaptureStopBinding,
    RuntimeStopController,
    RuntimeWorker,
    RuntimeWorkerMode,
)


class RuntimeApplication:
    def __init__(self, worker: RuntimeWorker, stores: tuple[object, ...], *,
                 capture_handles=None, product_service: ProductService | None = None,
                 product_http: ProductHttpServer | None = None,
                 candidate_recovery: CandidateRecovery | None = None,
                 operational: RuntimeOperational | None = None) -> None:
        self.worker = worker
        self._stores = stores
        self.capture_handles = capture_handles
        self.product_service = product_service
        self.product_http = product_http
        self.candidate_recovery = candidate_recovery
        self.operational = operational

    def run(self, mode: RuntimeWorkerMode):
        if self.product_service is None:
            return self.worker.run(mode)
        product = self.product_service.runtime
        startup_complete = False

        def ready() -> None:
            nonlocal startup_complete
            product.start()
            startup_complete = True
            if self.candidate_recovery:
                self.candidate_recovery.start()
            if self.operational:
                self.operational.start(self.product_service)

        if self.product_http:
            self.product_http.start()
        try:
            return self.worker.run(mode, on_ready=ready)
        except Exception:
            if not startup_complete:
                product.fail_startup()
            raise
        finally:
            if self.operational:
                self.operational.close()
            if self.candidate_recovery:
                self.candidate_recovery.stop()
            product.begin_drain()
            if self.candidate_recovery:
                self.candidate_recovery.close()

    def close(self) -> None:
        if self.operational:
            self.operational.close()
        resources = self._stores
        if self.candidate_recovery:
            self.candidate_recovery.stop()
        if self.product_service:
            self.product_service.runtime.begin_drain()
            resources += (self.product_service,)
        if self.candidate_recovery:
            self.candidate_recovery.close()
        if self.product_http:
            resources += (self.product_http,)
        _close_resources(resources)


def _close_resources(resources: tuple[object, ...] | list[object]) -> None:
    first_error: BaseException | None = None
    for resource in reversed(resources):
        close = getattr(resource, "close", None)
        if callable(close):
            try:
                close()
            except BaseException as exc:
                if first_error is None:
                    first_error = exc
    if first_error is not None:
        raise first_error


class _ConfiguredKnowledgeReadiness:
    """Expose C's public readiness for this exact configured capability."""

    def __init__(self, store: SqliteKnowledgeStore, config: object) -> None:
        self._store, self._config = store, config

    def local_readiness(self):
        return self._store.local_readiness(
            required_profile_reference=self._config.capability.profile_reference,
            required_capability_identity=self._config.capability.capability_identity,
        )


class _LazyProviderClient:
    """Defer external credentials until invocation and close any opened client."""

    def __init__(self, factory: Callable[[], object]) -> None:
        self._factory = factory
        self._client: object | None = None

    @property
    def models(self) -> object:
        if self._client is None:
            self._client = self._factory()
        return self._client.models

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None


class _ClosableGenerationProvider:
    """Acquire D's client at invocation and retain its original safety facts."""

    def __init__(self, capability: ProviderCapability, timeout_seconds: int) -> None:
        self.capability = capability
        self._timeout_seconds = timeout_seconds
        self._client: object | None = None
        self._delegate: GoogleGenerationAdapter | None = None

    def _provider(self) -> GoogleGenerationAdapter:
        if self._delegate is None:
            # D's typed no-credential/unavailable result is raised before
            # token preflight, preserving request_sent=False.
            client = create_google_generation_client(self._timeout_seconds)
            self._client = client
            self._delegate = GoogleGenerationAdapter(self.capability, client=client)
        return self._delegate

    def input_token_upper_bound(self, prompt: str, timeout_seconds: int) -> int | None:
        return self._provider().input_token_upper_bound(prompt, timeout_seconds)

    def invoke_once(self, request: object) -> object:
        return self._provider().invoke_once(request)

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None
            self._delegate = None


@dataclass(frozen=True)
class _NativeRcaReads:
    artifacts: SqliteRcaStore
    evidence: SqliteEvidenceStore
    knowledge_path: Path
    publication: RcaPublicationCoordinator
    chroma_path: Path


def _build_rca_host(
    *, config: RuntimeConfig, project_root: Path, incident_store: SqliteIncidentStore,
    incident_manager: IncidentManager, event_store: EventStore,
    work_store: SqliteRuntimeWorkStore, retry: DurableRetryController,
    clock: RuntimeClock, telemetry: StdlibRuntimeTelemetry,
    owned_resources: list[object], knowledge_live_opt_in: bool = False,
) -> tuple[RcaRuntimeHost, _NativeRcaReads]:
    """Compose public A/B/C/D/008 ports in the existing Runtime process."""
    rca = config.rca
    if rca is None:
        raise ValueError("RCA configuration is absent")
    knowledge_config = load_knowledge_config(project_root / rca.knowledge_config_path)
    evidence_policy = load_evidence_policy(project_root / rca.evidence_config_path)
    generation_config = load_generation_config(project_root / rca.generation_config_path)
    a_path = project_root / rca.a_store_path
    b_path = project_root / rca.b_store_path
    c_path = project_root / knowledge_config.authority_store_path
    d_path = project_root / rca.d_store_path
    for path in (a_path, b_path, c_path, d_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    candidate_a = SqliteRcaStore(a_path)
    owned_resources.append(candidate_a)
    candidate_b_store = SqliteEvidenceStore(b_path)
    owned_resources.append(candidate_b_store)
    candidate_c_store = SqliteKnowledgeStore(c_path)
    owned_resources.append(candidate_c_store)
    candidate_d_store = CandidateDStore(
        d_path, resource_config_path=project_root / rca.generation_config_path)
    if candidate_d_store.initialize().value != "FOUND":
        raise ValueError("Candidate-D local authority is unreadable")
    continuations = SqliteRcaContinuationStore(work_store.database_path)
    owned_resources.append(continuations)
    admission_policy = SourceAdmissionPolicy()
    capture_identity = effective_capture_config_identity(
        evidence_policy, admission_policy, DEFAULT_SOURCE_REQUEST_POLICIES)
    candidate_b = EvidenceCaptureService(
        store=candidate_b_store, incident_reader=incident_store,
        event_reader=event_store, policy=evidence_policy,
        adapters={
            EvidenceSource.LOKI: LokiRangeAdapter(
                rca.loki_endpoint, selector_allowlist=evidence_policy.selector_allowlist),
            EvidenceSource.PROMETHEUS: PrometheusRangeAdapter(
                rca.prometheus_endpoint, selector_allowlist=evidence_policy.selector_allowlist),
        },
        admission_policy=admission_policy,
    )
    import chromadb
    from chromadb.config import Settings
    chroma_path = project_root / knowledge_config.chroma_path
    chroma_client = chromadb.PersistentClient(
        path=str(chroma_path),
        settings=Settings(anonymized_telemetry=False, allow_reset=False),
    )
    owned_resources.append(chroma_client)
    index = ChromaIndexAdapter(
        chroma_path, index_schema_identity=knowledge_config.index_schema_identity,
        distance_metric=knowledge_config.distance_metric,
        client=chroma_client,
    )
    if knowledge_config.capability.model == "gemini-embedding-2":
        provider = GoogleEmbeddingAdapter(None, knowledge_config.capability,
                                          controlled_live_opt_in=knowledge_live_opt_in)
    else:
        embedding_client = _LazyProviderClient(lambda: create_google_client(
            timeout_seconds=knowledge_config.limits.timeout_seconds))
        owned_resources.append(embedding_client)
        provider = GoogleEmbeddingAdapter(embedding_client, knowledge_config.capability)
    candidate_c = KnowledgeSnapshotService(
        candidate_c_store,
        KnowledgeRetrievalService(candidate_c_store, provider, index),
    )
    pin = generation_config.pin
    generation_provider = _ClosableGenerationProvider(
        ProviderCapability(pin.provider, pin.model, pin.profile.identity,
                           pin.result_schema.identity, pin.result_schema.version, True),
        generation_config.bounds.timeout_seconds)
    owned_resources.append(generation_provider)
    candidate_d = GenerationService(
        candidate_d_store, generation_provider,
        candidate_a, candidate_b_store, candidate_c)
    handoff = CandidateDHandoffFacade(
        candidate_d_store, candidate_a, candidate_b_store, candidate_c)
    follow_up = RcaFollowUpOrchestrator(
        incidents=incident_store, candidate_a=candidate_a,
        candidate_b=candidate_b, candidate_c=candidate_c,
        continuations=continuations, clock=clock,
        materiality_rule_version=evidence_policy.materiality_rule_versions[0])
    coordinator = RcaPublicationCoordinator(candidate_a, incident_manager, incident_store)
    publication = RcaPublicationOrchestrator(
        coordinator,
        continuations, work_store, follow_up, incident_store, candidate_a=candidate_a)
    actions = RcaRuntimeActions(
        incidents=incident_store, candidate_a=candidate_a,
        candidate_b=candidate_b_store, candidate_c=candidate_c,
        capture_service=candidate_b,
        continuations=continuations,
        initial=InitialRcaOrchestrator(
            incidents=incident_store, candidate_a=candidate_a,
            candidate_b=candidate_b, candidate_c=candidate_c,
            continuations=continuations, derive_knowledge_query=True),
        execution=RcaAttemptExecutor(
            candidate_a=candidate_a, candidate_d=candidate_d,
            d_store=candidate_d_store, handoff=handoff,
            work_store=work_store, retry=retry, clock=clock,
            continuations=continuations),
        follow_up=follow_up, publication=publication,
        evidence_policy=evidence_policy,
        evidence_config_identity=capture_identity,
        knowledge_config=knowledge_config,
        generation_config=generation_config,
        retry_limit=config.retry_limit,
    )
    host = RcaRuntimeHost(
        incidents=incident_store, candidate_a=candidate_a,
        candidate_b=candidate_b_store,
        candidate_c=_ConfiguredKnowledgeReadiness(candidate_c_store, knowledge_config),
        candidate_d=candidate_d_store, continuations=continuations,
        actions=actions, clock=clock, telemetry=telemetry,
        runtime_work_store=work_store,
    )
    return host, _NativeRcaReads(candidate_a, candidate_b_store, c_path, coordinator, chroma_path)


def build_runtime_application(
    config: RuntimeConfig, *, project_root: Path, config_path: Path,
    knowledge_live_opt_in: bool = False,
    capture_stop_binding: CaptureStopBinding | None = None,
    product_data_mode: DataMode | None = None,
    product_port: int | None = None,
    candidate_handoff: CandidateHandoff | None = None,
    candidate_db: Path | None = None,
    external_mappings: ExternalMappingReads | None = None,
    operational_config: Path | None = None,
) -> RuntimeApplication:
    if type(knowledge_live_opt_in) is not bool:
        raise ValueError("knowledge live opt-in must be explicit boolean")
    if product_data_mode not in (None, "DEVELOPMENT_TEST", "LIVE_PRODUCT"):
        raise ValueError("Native Product Runtime requires a live or development data mode")
    if product_port is not None and (
        type(product_port) is not int or not 0 <= product_port <= 65535 or product_data_mode is None
    ):
        raise ValueError("Product HTTP requires an explicit data mode and a valid loopback port")
    if operational_config is not None and (product_port is None or external_mappings is not None
                                           or config.loop.mode != "continuous"):
        raise ValueError("Operational config requires continuous Product HTTP and owns its mapping port")
    if capture_stop_binding is not None:
        if not isinstance(capture_stop_binding, CaptureStopBinding):
            raise ValueError("capture requires resolved typed execution binding")
        if config.rca is not None or knowledge_live_opt_in or product_data_mode is not None:
            raise ValueError("capture forbids RCA, Product API, and knowledge live opt-in")
        if (sha256(config_path.read_bytes()).hexdigest() != capture_stop_binding.config_sha256
                or config != load_runtime_config(config_path)):
            raise ValueError("capture config commitment mismatch")
    def local(path: str) -> Path:
        return project_root / path

    clock = RuntimeClock.system()
    logger = logging.getLogger(config.telemetry.logger_name)
    telemetry = StdlibRuntimeTelemetry(logger, level=config.telemetry.level)
    event_path = local(config.authority_stores.event_store_path)
    state_path = local(config.authority_stores.correlation_state_path)
    incident_path = local(config.authority_stores.incident_store_path)
    shadow_path = local(config.authority_stores.shadow_store_path)
    work_path = local(config.work_store.path)
    for path in (event_path, state_path, incident_path, shadow_path, work_path):
        path.parent.mkdir(parents=True, exist_ok=True)
    stores_list: list[object] = []
    try:
        event_store = EventStore(event_path)
        state_store = SqliteCorrelationStateStore(state_path)
        stores_list.append(state_store)
        incident_store = SqliteIncidentStore(str(incident_path))
        stores_list.append(incident_store)
        shadow_store = SqliteShadowStore(shadow_path)
        stores_list.append(shadow_store)
        work_store = SqliteRuntimeWorkStore(work_path)
        stores_list.append(work_store)
        intake = DurableEventIntake(event_store)
        bootstrap = RuntimeBootstrap(
            config_path=config_path,
            event_intake=intake,
            state_recovery=RuntimeStateRecoveryClassifier(state_store),
            runtime_work_store=work_store,
            clock=clock,
        )
        incident_manager = IncidentManager(incident_store)
        shadow_manager = ShadowManager(
            shadow_store, DEFAULT_POLICY_REGISTRY, incident_store
        )
        retry = DurableRetryController(
            work_store=work_store,
            retry_delays_seconds=config.retry_delays_seconds,
            clock=clock,
            telemetry=telemetry,
        )
        terminal_failure_recorder = TerminalFailureRecorder(
            work_store=work_store, retry=retry, clock=clock
        )
        assignment = AutoAssignOrchestrator(
            state_store=state_store,
            incident_store=incident_store,
            incident_manager=incident_manager,
            work_store=work_store,
            assignment_policy=config.assignment_policy,
            automation_actor=config.automation_actor,
            retry_delays_seconds=config.retry_delays_seconds,
            clock=clock,
            telemetry=telemetry,
        )
        terminal = InitialCorrelationOrchestrator(
            event_intake=intake,
            state_store=state_store,
            policy_engine=AlertCorrelationPolicyEngine(),
            incident_store=incident_store,
            incident_manager=incident_manager,
            shadow_store=shadow_store,
            shadow_manager=shadow_manager,
            clock=clock,
            readiness=bootstrap,
            post_create_obligation=assignment,
            terminal_failure_recorder=terminal_failure_recorder,
            telemetry=telemetry,
        )
        pending = PendingOrchestrator(
            event_intake=intake,
            state_store=state_store,
            pending_service=PendingStateService(
                state_store, DEFAULT_POLICY_REGISTRY.resolve_exact
            ),
            policy_engine=AlertCorrelationPolicyEngine(),
            incident_store=incident_store,
            terminal_executor=terminal,
            clock=clock,
            readiness=bootstrap,
            telemetry=telemetry,
        )
        retry_executor = AuthoritativeTerminalRetryExecutor(
            state_store=state_store,
            terminal_executor=terminal,
            work_store=work_store,
            clock=clock,
        )
        stop = RuntimeStopController()
        rca_host, rca_sources = (_build_rca_host(
            config=config, project_root=project_root,
            incident_store=incident_store, incident_manager=incident_manager,
            event_store=event_store, work_store=work_store, retry=retry,
            clock=clock, telemetry=telemetry, owned_resources=stores_list,
            knowledge_live_opt_in=knowledge_live_opt_in,
        ) if config.rca is not None else (None, None))
        core = CorrelationRuntimeCore(
            bootstrap=bootstrap,
            initial_dispatcher=pending,
            pending_scheduler=PendingSweepScheduler(
                pending,
                cadence_seconds=config.pending_scan_seconds,
                monotonic=clock.monotonic,
            ),
            auto_assign=assignment,
            retry=retry,
            retry_executor=retry_executor,
            clock=clock,
            stop=stop,
            telemetry=telemetry,
            rca=rca_host,
            capture_stop_binding=capture_stop_binding,
        )
        native_resources = tuple(stores_list)
        product_service = product_http = None
        candidate_recovery = operational = None
        if product_data_mode is not None:
            @contextmanager
            def open_product():
                with ExitStack() as handles:
                    # Work, continuation, and C keep thread-affine connections.
                    # These handles refer to the same authoritative files as SPEC-011.
                    if rca_sources is None:
                        rca_reads = RcaReads(incident_store, None, None, None, None)
                    else:
                        product_work = handles.enter_context(SqliteRuntimeWorkStore(work_path))
                        continuations = handles.enter_context(SqliteRcaContinuationStore(work_path))
                        knowledge = handles.enter_context(SqliteKnowledgeStore(rca_sources.knowledge_path))
                        rca_reads = RcaReads(
                            incident_store, rca_sources.artifacts, rca_sources.evidence,
                            KnowledgeSnapshotService(knowledge, retrieval=None),
                            rca_sources.publication, continuations=continuations, work=product_work,
                            subjects=lambda: rca_host.subjects,
                        )
                    profiles = set(config.assignment_policy.engineers) | {config.assignment_policy.default_reviewer}
                    yield ProductOperations(
                        IncidentReads(incident_store, event_store), rca_reads,
                        HumanWorkflow(incident_store, incident_manager, clock, profiles,
                                      product_service.enqueue_candidate),
                    )

            product_runtime = ProductRuntime(open_product, data_mode=product_data_mode,
                                             stop_requested=lambda: stop.requested)
            candidates = None
            if product_port is not None:
                candidate_path = candidate_db or work_path.with_name("knowledge_candidate_store.db")
                protected = [event_path, state_path, incident_path, shadow_path, work_path, config_path]
                if config.rca is not None and rca_sources is not None:
                    protected.extend((local(config.rca.a_store_path), local(config.rca.b_store_path),
                                      local(config.rca.d_store_path), rca_sources.knowledge_path))
                if candidate_path.resolve() in {path.resolve() for path in protected}:
                    logger.error("Candidate DB path conflicts with a protected Runtime file")
                else:
                    candidates = CandidateService(CandidateStore(candidate_path))
            if operational_config is not None:
                external_mappings = OperationalMappings()
                operational = RuntimeOperational(
                    operational_config, external_mappings, (*protected, candidate_path),
                    protected_tree=rca_sources.chroma_path if rca_sources is not None else None,
                )
            product_service = ProductService(product_runtime, candidate=candidate_handoff or candidates,
                                             mappings=external_mappings)
            stores_list.append(product_service)
            if candidates is not None:
                candidates.reads = product_service
                candidate_recovery = CandidateRecovery(product_service, candidates)
            if product_port is not None:
                product_http = ProductHttpServer(product_service, product_port, candidate_service=candidates)
                stores_list.append(product_http)
        return RuntimeApplication(
            RuntimeWorker(
                core,
                clock=clock,
                idle_poll_seconds=config.loop.idle_poll_seconds,
                stop=stop,
                telemetry=telemetry,
            ),
            native_resources,
            capture_handles=(core, incident_store, event_store) if capture_stop_binding is not None else None,
            product_service=product_service, product_http=product_http,
            candidate_recovery=candidate_recovery, operational=operational,
        )
    except BaseException:
        try:
            _close_resources(stores_list)
        except BaseException:
            pass
        raise


def _build_december_capture_components(verified, repository, demo_policy, clock, *, owned_resources):
    """Owned-thread composition; invoked only after controller grant/intent guard.

    No RCA host, Knowledge Store, activation or generation provider is created.
    Existing scenario and detector implementations retain their own semantics.
    """
    from incident_evidence import CaptureCommand
    from incident_evidence.demo_v2 import (CANONICAL_VERSION, SOURCE_VERSION,
        LokiDemoV2Adapter, PrometheusDemoV2Adapter)
    from incident_evidence.identity import semantic_identity
    from .capture_controller import CaptureComponents, _require_verified, CaptureDenied
    from .capture_preparation import DECEMBER_PROFILE
    from scenario_runtime.config import ScenarioConfigLoader
    from scenario_runtime.integration import GeneratorAdapter
    from scenario_runtime.runtime import MockDataRuntime
    from event_detection.runner import EventDetectionRunner
    _require_verified(verified)
    if verified.facts.get("capture_profile") != DECEMBER_PROFILE:
        raise CaptureDenied("December composition requires a verified December grant")
    root = Path(verified.facts["child"]["root"])
    config_path = root / "configuration/runtime.yaml"
    config = load_runtime_config(config_path)
    if config.rca is not None:
        raise ValueError("capture forbids RCA")
    resources = owned_resources
    try:
        app = build_runtime_application(config, project_root=root, config_path=config_path,
                                        capture_stop_binding=verified.stop)
        resources.append(app)
        core, incident, events = app.capture_handles
        scenario_config = ScenarioConfigLoader.load(root / "configuration/scenarios.yaml",
            thresholds_path=root / "configuration/thresholds.yaml",
            metrics_iforest_path=root / "configuration/metrics_iforest.yaml",
            event_detection_path=root / "configuration/event_detection.yml")
        generator = GeneratorAdapter(scenario_config)
        # Register cleanup before acquiring the exporter socket.
        class ExporterOwner:
            def close(self):
                generator.metrics_generator.stop_exporter(timeout_seconds=verified.limits["io_timeout_seconds"])
        resources.append(ExporterOwner())
        detection = EventDetectionRunner(root / "configuration/event_runner.yaml", clock=clock.monotonic)
        class DetectionOwner:
            def close(self): detection.stop()
        resources.append(DetectionOwner())
        scenario = MockDataRuntime(scenario_config, clock=clock.monotonic, tick_sink=generator.tick)
        policy = load_evidence_policy(repository / "configs/incident_evidence.yaml")
        evidence_path = root / "stores/evidence.sqlite3"
        evidence = SqliteEvidenceStore(evidence_path)
        resources.append(evidence)
        endpoints = verified.facts["endpoints"]
        service = EvidenceCaptureService(store=evidence, incident_reader=incident, event_reader=events,
            policy=policy, demo_v2=demo_policy, adapters={
                EvidenceSource.LOKI: LokiDemoV2Adapter(endpoints["loki"], selector_allowlist=policy.selector_allowlist),
                EvidenceSource.PROMETHEUS: PrometheusDemoV2Adapter(endpoints["prometheus"], selector_allowlist=policy.selector_allowlist)})
        identity = semantic_identity("spec013-effective-demo-v2-config", {
            "base_identity":effective_capture_config_identity(policy, SourceAdmissionPolicy(), DEFAULT_SOURCE_REQUEST_POLICIES),
            "policy":demo_policy.record_json,"publication_sha256":demo_policy.record_sha256})
        def command_for(incident_id, now):
            return CaptureCommand("capture-" + verified.stop.run_id, incident_id, now,
                policy.capture_contract_version, CANONICAL_VERSION, SOURCE_VERSION,
                policy.bounds_policy_version, identity)
        generator.start()
        return CaptureComponents(scenario, detection, core, service, incident, command_for,
                                 lambda: _close_resources(resources))
    except BaseException:
        _close_resources(resources)
        raise


def main(
    argv: list[str] | None = None,
    *,
    application_factory: Callable[..., RuntimeApplication] = build_runtime_application,
) -> int:
    parser = argparse.ArgumentParser(description="Run the SPEC-011 correlation Runtime")
    parser.add_argument(
        "--config", default="configs/runtime_orchestration.yaml", help="Runtime YAML"
    )
    parser.add_argument("--knowledge-live-opt-in", action="store_true",
                        help="Opt into separately authorized guarded Gemini2 queries; never grants LLM authority")
    parser.add_argument("--product-port", type=int,
                        help="Serve the Product API on loopback. Use loop.mode=continuous for a persistent listener.")
    parser.add_argument("--candidate-db", type=Path,
                        help="Candidate SQLite path, defaulting to knowledge_candidate_store.db beside the Runtime work store.")
    parser.add_argument("--operational-config", type=Path,
                        help="Local Operational Host TOML for a continuous Product listener.")
    args = parser.parse_args(argv)
    if args.operational_config is not None and args.product_port is None:
        args.product_port = 8765
    if args.product_port is not None and not 1 <= args.product_port <= 65535:
        parser.error("--product-port must be between 1 and 65535")
    if args.candidate_db is not None and args.product_port is None:
        parser.error("--candidate-db requires --product-port")
    project_root = Path(__file__).resolve().parents[2]
    config_path = Path(args.config)
    if not config_path.is_absolute():
        config_path = project_root / config_path
    config = load_runtime_config(config_path)
    logging.basicConfig(
        level=config.telemetry.level,
        format="%(levelname)s %(name)s: %(message)s",
    )
    kwargs = dict(project_root=project_root, config_path=config_path)
    if args.knowledge_live_opt_in:
        kwargs["knowledge_live_opt_in"] = True
    if args.product_port is not None:
        kwargs.update(product_port=args.product_port, product_data_mode="LIVE_PRODUCT")
        if args.candidate_db is not None:
            kwargs["candidate_db"] = project_root / args.candidate_db
    if args.operational_config is not None:
        kwargs["operational_config"] = project_root / args.operational_config
    application = application_factory(config, **kwargs)
    previous: dict[int, object] = {}

    def request_drain(_signum, _frame) -> None:
        application.worker.stop_controller.request_stop()

    for name in ("SIGINT", "SIGTERM"):
        signum = getattr(signal, name, None)
        if signum is not None:
            previous[signum] = signal.getsignal(signum)
            signal.signal(signum, request_drain)
    try:
        application.run(RuntimeWorkerMode(config.loop.mode))
        return 0
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        application.close()
