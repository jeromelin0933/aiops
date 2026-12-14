import json
import os
import sys
from threading import Event
from types import ModuleType, SimpleNamespace

import pytest

import product_contracts as contract
from incident_chatops import gemini, handler
from incident_chatops.gemini import GeminiProvider, GenerationBudget
from incident_chatops.handler import IncidentChatOpsHandler, ToolCall

from test_handler import BINDING, REQUEST, CountingProvider, Reads


@pytest.fixture
def fake_api(monkeypatch):
    monkeypatch.setenv("CHATOPS_GEMINI_API_KEY", "synthetic-test")
    monkeypatch.setenv("CHATOPS_GEMINI_MODEL", "fixture-model")
    monkeypatch.setattr(gemini, "version", lambda name: "2.25.0")
    options_seen = []
    outputs = []
    google = ModuleType("google")
    sdk = ModuleType("google.genai")
    google.genai = sdk
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.genai", sdk)
    sdk.types = SimpleNamespace(**dict.fromkeys((
        "HttpOptions", "HttpRetryOptions", "GenerateContentConfig",
        "AutomaticFunctionCallingConfig", "ThinkingConfig",
    ), SimpleNamespace))
    sdk.client = SimpleNamespace(DebugConfig=SimpleNamespace)

    class Client:
        def __init__(self, **options):
            self.options = options
            self.models = self

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def generate_content(self, **kwargs):
            http = self.options["http_options"]
            assert self.options["api_key"] == "synthetic-test"
            assert self.options["vertexai"] is False
            assert http.timeout == 12_000
            assert http.retry_options.attempts == 1
            assert http.client_args["follow_redirects"] is False
            assert kwargs["config"].max_output_tokens == 800
            assert kwargs["config"].automatic_function_calling.disable is True
            assert kwargs["model"] == os.environ["CHATOPS_GEMINI_MODEL"]
            for hook in http.client_args["event_hooks"]["request"]:
                hook(SimpleNamespace(
                    method="POST", url=SimpleNamespace(
                        scheme="https", host="generativelanguage.googleapis.com",
                        path=f"/v1beta/models/{kwargs['model']}:generateContent",
                    ),
                ))
            options_seen.append(kwargs)
            output = outputs.pop(0)
            if isinstance(output, Exception):
                raise output
            return SimpleNamespace(text=json.dumps(output), candidates=[SimpleNamespace(finish_reason="STOP")])

    sdk.Client = Client
    return outputs, options_seen


def test_gemini_only_selects_grounded_facts_and_preserves_limits(fake_api):
    outputs, options = fake_api
    outputs.extend([{"tools": ["ReadRca", "ReadBoundedEvidence", "ReadSopReferences"]}, {"facts": [0, 1]}])
    budget = GenerationBudget("fixture-project", "fixture-model", 2)
    reads = Reads()
    reads.retrieval = "NO_MATCH"
    result = IncidentChatOpsHandler(reads, GeminiProvider(budget)).answer(REQUEST)
    assert isinstance(result, contract.Found)
    answer = result.value["answer"]
    assert all(term in answer for term in ("INCONCLUSIVE", "STALE", "DEGRADED", "沒有符合條件"))
    assert [citation["source"] for citation in result.value["citations"]] == ["RCA", "EVIDENCE"]
    assert len(options) == budget.attempts == 2
    assert len(reads.calls) == 4
    assert len(options[1]["contents"]) <= 12_000


@pytest.mark.parametrize("output", [
    {"facts": [20]}, {"facts": [True]}, {"facts": [0, 0]},
    {"facts": [0], "answer": "虛構確定診斷"},
])
def test_unverified_model_output_is_rejected_without_a_retry(fake_api, output):
    outputs, options = fake_api
    outputs.extend([{"tools": ["ReadRca"]}, output])
    result = IncidentChatOpsHandler(
        Reads(), GeminiProvider(GenerationBudget("fixture", "fixture-model", 8)),
    ).answer(REQUEST)
    assert result.error["code"] == "PROVIDER_OUTPUT"
    assert len(options) == 2


def test_missing_config_and_budget_exhaustion(fake_api, monkeypatch):
    outputs, options = fake_api
    budget = GenerationBudget("fixture", "fixture-model", 1)
    service = IncidentChatOpsHandler(Reads(), GeminiProvider(budget))
    monkeypatch.delenv("CHATOPS_GEMINI_API_KEY")
    monkeypatch.setenv("GEMINI_API_KEY", "must-not-be-used")
    assert service.answer(REQUEST).error["code"] == "PROVIDER_CONFIG"
    assert budget.attempts == 0
    monkeypatch.setenv("CHATOPS_GEMINI_API_KEY", "synthetic-test")
    outputs.append({"tools": ["ReadIncident"]})
    assert service.answer(REQUEST).error["code"] == "PROVIDER_BUDGET"
    assert len(options) == budget.attempts == 1


def test_partial_answer_identifies_preserved_source_failure(fake_api):
    outputs, _ = fake_api
    outputs.extend([{"tools": ["ReadIncident", "ReadRca"]}, {"facts": [0]}])
    reads = Reads()
    reads.rca_failure = contract.Failure(contract.FailureStatus.INTEGRITY_FAILURE, {
        "source": "RCA", "code": "BINDING", "retry_disposition": "REPAIR_REQUIRED",
        "message": "private failure details", "field_path": None,
    })
    result = IncidentChatOpsHandler(
        reads, GeminiProvider(GenerationBudget("fixture", "fixture-model", 2)),
    ).answer(REQUEST)
    answer = result.value["answer"]
    assert "BINDING" in answer and "REPAIR_REQUIRED" in answer
    assert "private failure details" not in answer


@pytest.mark.parametrize("provider_timeout", [True, False])
def test_late_provider_or_read_result_is_discarded(monkeypatch, provider_timeout):
    release = Event()
    entered = Event()

    class SlowProvider(CountingProvider):
        def select(self, *args):
            entered.set()
            assert release.wait(2)
            return super().select(*args)

    class SlowReads(Reads):
        def read_incident(self, *args):
            entered.set()
            assert release.wait(2)
            return super().read_incident(*args)

    reads = Reads() if provider_timeout else SlowReads()
    provider = (SlowProvider if provider_timeout else CountingProvider)((ToolCall("ReadIncident"),))
    monkeypatch.setattr(handler, "MODEL_SECONDS" if provider_timeout else "REQUEST_SECONDS", 0.10)
    try:
        result = IncidentChatOpsHandler(reads, provider).answer(REQUEST)
        assert result.error["code"] == "TIMEOUT"
        assert entered.is_set()
        assert not provider.facts
    finally:
        release.set()


def test_sop_location_and_guidance_authority(fake_api):
    outputs, _ = fake_api
    outputs.extend([{"tools": ["ReadRca", "ReadSopReferences"]}, {"facts": [1, 2]}])

    class GuidanceReads(Reads):
        def read_rca(self, incident_id):
            result = super().read_rca(incident_id)
            result.value["current"]["remediation"] = [
                {"source": "MODEL_SUGGESTED", "description": "查核既有觀測"},
            ]
            return result

        def read_sop_references(self, incident_id, **options):
            return contract.Found({"binding": BINDING, "retrieval": "MATCH", "references": [{
                "reference_id": "sop-1", "document_id": "worker", "document_version": "1",
                "section_id": "驗證",
            }]})

    result = IncidentChatOpsHandler(
        GuidanceReads(), GeminiProvider(GenerationBudget("fixture", "fixture-model", 2)),
    ).answer(REQUEST)
    assert result.status == "FOUND"
    assert "MODEL_SUGGESTED" in result.value["answer"]
    assert "INCONCLUSIVE" in result.value["answer"] and "STALE" in result.value["answer"]
    assert "僅確認參照位置" in result.value["answer"]
    assert result.value["citations"][0]["reference_id"] == "sop-1"


def test_confirmed_version_cannot_be_rebound_to_another_knowledge_snapshot():
    class MisboundReads(Reads):
        def read_sop_references(self, incident_id, **options):
            result = super().read_sop_references(incident_id, **options)
            result.value["binding"] = dict(BINDING, knowledge_snapshot_id="unexpected")
            return result

    reads = MisboundReads()
    provider = CountingProvider((ToolCall("ReadRca"), ToolCall("ReadSopReferences", "version")))
    assert IncidentChatOpsHandler(reads, provider).answer(REQUEST).error["code"] == "SCOPE"


def test_same_scope_selectors_remain_mutually_exclusive():
    reads = Reads()
    provider = CountingProvider((
        ToolCall("ReadRca"), ToolCall("ReadBoundedEvidence", "version", "evidence"),
    ))
    result = IncidentChatOpsHandler(reads, provider).answer(REQUEST)
    assert result.error["code"] == "TOOL_PLAN"
    assert [call[0] for call in reads.calls] == ["incident"]


def test_latest_capture_does_not_claim_rca_binding(fake_api):
    outputs, _ = fake_api
    outputs.extend([
        {"tools": ["ReadBoundedEvidence"], "latest_capture": True}, {"facts": [1]},
    ])

    class LatestReads(Reads):
        def read_bounded_evidence(self, incident_id, **options):
            assert options == {
                "version_id": None, "evidence_snapshot_id": None, "latest_capture": True, "limit": 20,
            }
            result = super().read_bounded_evidence(incident_id, **options)
            result.value["version_binding"] = None
            return result

    service = IncidentChatOpsHandler(
        LatestReads(), GeminiProvider(GenerationBudget("fixture", "fixture-model", 2)),
    )
    result = service.answer(dict(REQUEST, question="這個事件最新採集的證據是什麼？"))
    assert "最新的已完成採集快照" in result.value["answer"]
    assert result.value["citations"][0]["version_id"] is None
    assert result.value["citations"][0]["reference_id"] == "record-0"


def test_rca_without_version_preserves_attempt_failure():
    attempt_error = {
        "source": "RCA", "code": "ATTEMPT_FAILED", "retry_disposition": "REPAIR_REQUIRED",
        "message": "已確認失敗", "field_path": None,
    }

    class FailedReads(Reads):
        def read_rca(self, incident_id):
            return contract.Found({
                "incident_id": incident_id, "current": None, "history": [],
                "attempt_error": attempt_error,
            })

    result = IncidentChatOpsHandler(
        FailedReads(), CountingProvider((ToolCall("ReadRca"),)),
    ).answer(REQUEST)
    assert result.error == attempt_error


def test_rca_overview_rejects_conflicting_aggregate():
    class MisboundReads(Reads):
        def read_rca(self, incident_id):
            result = super().read_rca(incident_id)
            result.value["aggregate_id"] = "wrong"
            return result

    result = IncidentChatOpsHandler(
        MisboundReads(), CountingProvider((ToolCall("ReadRca"),)),
    ).answer(REQUEST)
    assert result.error["code"] == "SCOPE"


def test_large_fact_prompt_retains_only_citable_cards(fake_api):
    outputs, options = fake_api
    outputs.extend([{"tools": ["ReadIncident", "ReadRca", "ReadBoundedEvidence"]}, {"facts": [0, 1, 2, 3]}])

    class LargeReads(Reads):
        def read_incident(self, incident_id):
            result = super().read_incident(incident_id)
            result.value["timeline"] = [
                {"event_id": f"event-{index}", "action": "紀" * 150, "occurred_at": "時" * 45}
                for index in range(20)
            ]
            return result

        def read_rca(self, incident_id):
            result = super().read_rca(incident_id)
            result.value["current"]["remediation"] = [
                {"source": "MODEL_SUGGESTED", "description": "建" * 300} for _ in range(20)
            ]
            return result

        def read_bounded_evidence(self, incident_id, **options):
            result = super().read_bounded_evidence(incident_id, **options)
            for item in result.value["items"]:
                item["text"] = "證" * 500
            return result

    service = IncidentChatOpsHandler(
        LargeReads(), GeminiProvider(GenerationBudget("fixture", "fixture-model", 2)),
    )
    result = service.answer(dict(REQUEST, question="問" * 1000))
    assert result.status == "FOUND"
    prompt = options[1]["contents"]
    assert 11_500 < len(prompt) <= 12_000
    assert "部分來源已截斷。" in result.value["answer"]
    assert len(result.value["answer"]) <= 1200


@pytest.mark.parametrize("error_code, expected", [
    (400, "PROVIDER_BAD_REQUEST"),
    (401, "PROVIDER_CREDENTIAL"),
    (403, "PROVIDER_ACCESS"),
    (404, "PROVIDER_MODEL"),
    (429, "PROVIDER_RATE_LIMIT"),
    (503, "PROVIDER_SERVICE_UNAVAILABLE"),
    (504, "PROVIDER_GATEWAY_TIMEOUT"),
])
def test_http_failure_keeps_only_safe_status_category(fake_api, error_code, expected):
    class Rejected(RuntimeError):
        code = error_code

    outputs, options = fake_api
    outputs.append(Rejected("private upstream payload"))
    budget = GenerationBudget("fixture-project", "fixture-model", 8)
    result = IncidentChatOpsHandler(Reads(), GeminiProvider(budget)).answer(REQUEST)
    assert result.error["code"] == expected
    assert result.error["source"] == "CHATOPS"
    assert result.error["retry_disposition"] == {
        400: "REPAIR_REQUIRED", 401: "REPAIR_REQUIRED",
        403: "EXTERNAL_AUTHORIZATION_REQUIRED", 404: "REPAIR_REQUIRED",
    }.get(error_code, "RETRYABLE")
    assert "private upstream payload" not in str(result.error)
    assert len(options) == budget.attempts == 1


def test_provider_read_timeout_is_distinguished_from_handler_deadline(fake_api):
    class ReadTimeout(RuntimeError):
        pass

    outputs, options = fake_api
    outputs.append(ReadTimeout("private connection details"))
    budget = GenerationBudget("fixture-project", "fixture-model", 8)
    result = IncidentChatOpsHandler(Reads(), GeminiProvider(budget)).answer(REQUEST)
    assert result.error["code"] == "PROVIDER_READ_TIMEOUT"
    assert len(options) == budget.attempts == 1


@pytest.mark.parametrize("model, level", [
    ("gemini-3.5-flash-lite", "MINIMAL"),
    ("fixture-model", None),
])
def test_thinking_on_both_generations_without_model_switch(fake_api, monkeypatch, model, level):
    monkeypatch.setenv("CHATOPS_GEMINI_MODEL", model)
    outputs, options = fake_api
    outputs.extend([{"tools": ["ReadRca"]}, {"facts": [0]}])
    budget = GenerationBudget("fixture-project", model, 2)
    result = IncidentChatOpsHandler(Reads(), GeminiProvider(budget)).answer(REQUEST)
    assert isinstance(result, contract.Found)
    assert "STALE" in result.value["answer"] and "INCONCLUSIVE" in result.value["answer"]
    assert len(options) == budget.attempts == 2
    for call in options:
        assert call["model"] == model
        thinking = getattr(call["config"], "thinking_config", None)
        assert getattr(thinking, "thinking_level", None) == level


def test_expired_local_deadline_stops_before_reservation(fake_api, monkeypatch):
    _, options = fake_api
    monkeypatch.setattr(gemini, "monotonic", lambda: float("inf"))
    budget = GenerationBudget("fixture-project", "fixture-model", 2)
    result = IncidentChatOpsHandler(Reads(), GeminiProvider(budget)).answer(REQUEST)
    assert result.error["code"] == "TIMEOUT"
    assert budget.attempts == 0
    assert not options
