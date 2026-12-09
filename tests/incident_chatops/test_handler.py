import json
from copy import deepcopy
from pathlib import Path

import pytest

from src import product_contracts as contract
from src.incident_chatops.handler import Answer, IncidentChatOpsHandler, ToolCall


EXAMPLES = json.loads(
    (Path(__file__).parents[1] / "fixtures/prd005/SPEC018_CONTRACT_EXAMPLES.json")
    .read_text(encoding="utf-8")
)
REQUEST = EXAMPLES["chatops"]["request"]
INCIDENT_ID = REQUEST["incident_id"]
BINDING = {
    "incident_id": INCIDENT_ID, "aggregate_id": "aggregate", "version_id": "version",
    "evidence_snapshot_id": "evidence", "evidence_revision_id": "revision",
    "knowledge_snapshot_id": "knowledge",
}


class Reads:
    def __init__(self):
        self.calls = []
        self.status = "OPEN"
        self.evidence_incident = INCIDENT_ID
        self.rca_failure = None
        self.retrieval = "MATCH"

    def read_incident(self, incident_id):
        self.calls.append(("incident", incident_id, {}))
        return contract.Found({
            "incident_id": incident_id, "status": self.status, "severity": "HIGH",
            "assignee": "engineer-a", "reviewer": None, "timeline": [],
            "correlated_events": contract.Found([{"event_id": "confirmed-event"}]),
        })

    def read_rca(self, incident_id):
        self.calls.append(("rca", incident_id, {}))
        if self.rca_failure:
            return self.rca_failure
        return contract.Found({
            "incident_id": incident_id, "aggregate_id": "aggregate", "freshness": "STALE",
            "current": {"binding": BINDING, "version_id": "version",
                        "diagnostic_conclusion": "INCONCLUSIVE"},
            "history": [],
        })

    def read_bounded_evidence(self, incident_id, **options):
        self.calls.append(("evidence", incident_id, options))
        return contract.Found({
            "incident_id": self.evidence_incident, "version_binding": BINDING,
            "evidence_snapshot_id": "evidence", "evidence_revision_id": "revision",
            "completeness": "DEGRADED", "truncated": False,
            "items": [{"record_id": f"record-{i}", "text": "合成觀測"} for i in range(24)],
        })

    def read_sop_references(self, incident_id, **options):
        self.calls.append(("sop", incident_id, options))
        return contract.Found({
            "binding": BINDING, "retrieval": self.retrieval,
            "references": [{"reference_id": "sop-1"}] if self.retrieval == "MATCH" else [],
        })


class CountingProvider:
    def __init__(self, calls, text="已確認事件目前開啟。", reference=None):
        self.calls = calls
        self.count = 0
        self.text = text
        self.reference = reference
        self.facts = ()

    def select(self, question, tools):
        self.count += 1
        assert tools == ("ReadIncident", "ReadRca", "ReadBoundedEvidence", "ReadSopReferences")
        return self.calls

    def compose(self, question, facts, citations):
        self.count += 1
        self.facts = facts
        selected = citations[-1].copy()
        if self.reference:
            selected["reference_id"] = self.reference
        return Answer(self.text, (selected,))


@pytest.mark.parametrize(
    "question,tool,source,text,reference",
    [
        ("目前誰在處理？", "ReadIncident", "INCIDENT", "目前由工程師 A 處理。", "confirmed-event"),
        ("目前診斷為何？", "ReadRca", "RCA", "現有判斷已過時，原因仍未確定。", None),
        ("觀測到哪些證據？", "ReadBoundedEvidence", "EVIDENCE", "快照證據不完整。", "record-19"),
        ("有什麼 SOP 可參考？", "ReadSopReferences", "SOP", "可參考已定位的 SOP 段落。", "sop-1"),
    ],
)
def test_four_question_types(question, tool, source, text, reference):
    reads = Reads()
    provider = CountingProvider((ToolCall(tool),), text)
    result = IncidentChatOpsHandler(reads, provider).answer(dict(REQUEST, question=question))
    assert isinstance(result, contract.Found)
    assert result.value["answer"] == text
    assert result.value["request_id"] == REQUEST["request_id"]
    assert result.value["incident_id"] == INCIDENT_ID
    assert result.value["thread_id"] == REQUEST["thread"]["thread_id"]
    assert result.value["citations"][0]["source"] == source
    assert result.value["citations"][0]["reference_id"] == reference
    assert provider.count == 2
    assert all(incident_id == INCIDENT_ID for _, incident_id, _ in reads.calls)
    if source == "EVIDENCE":
        assert reads.calls[-1][2]["limit"] == 20
        assert provider.facts[0].truncated
        assert len(provider.facts[0].result.value["items"]) == 20


@pytest.mark.parametrize("call", [
    ToolCall("WriteWorkflow"),
    ToolCall("ReadBoundedEvidence", version_id="other-version"),
    ToolCall("ReadBoundedEvidence", snapshot_id="other-snapshot"),
    ToolCall("ReadSopReferences", version_id="other-version"),
])
def test_unapproved_tools_and_selectors_do_not_dispatch(call):
    reads = Reads()
    provider = CountingProvider((call,))
    result = IncidentChatOpsHandler(reads, provider).answer(REQUEST)
    assert result.status == contract.FailureStatus.INVALID
    assert [entry[0] for entry in reads.calls] == ["incident"]
    assert provider.count == 1


def test_confirmed_binding_allows_same_scope_selectors():
    reads = Reads()
    provider = CountingProvider((
        ToolCall("ReadRca"),
        ToolCall("ReadBoundedEvidence", version_id="version"),
        ToolCall("ReadSopReferences", "version"),
    ))
    result = IncidentChatOpsHandler(reads, provider).answer(REQUEST)
    assert result.status == "FOUND"
    assert len(reads.calls) == 4
    assert reads.calls[2][2]["version_id"] == "version"
    assert result.value["citations"][0]["snapshot_id"] == "knowledge"


def test_scope_and_truncated_citations_are_rejected():
    reads = Reads()
    provider = CountingProvider((ToolCall("ReadBoundedEvidence"),), reference="record-20")
    handler = IncidentChatOpsHandler(reads, provider)
    assert handler.answer(REQUEST).error["code"] == "ANSWER_GROUNDING"
    reads.evidence_incident = "other-incident"
    assert handler.answer(REQUEST).error["code"] == "SCOPE"


@pytest.mark.parametrize("guard", ["locked", "archived", "CLOSED"])
def test_closed_context_stops_before_model(guard):
    reads = Reads()
    request = deepcopy(REQUEST)
    if guard == "CLOSED":
        reads.status = "CLOSED"
    else:
        request["thread"][guard] = True
    provider = CountingProvider((ToolCall("ReadIncident"),))
    result = IncidentChatOpsHandler(reads, provider).answer(request)
    assert result.status == contract.FailureStatus.FORBIDDEN
    assert provider.count == 0


def test_product_failure_preserves_source_and_disposition():
    reads = Reads()
    reads.rca_failure = contract.Failure(contract.FailureStatus.INTEGRITY_FAILURE, {
        "source": "RCA", "code": "BINDING", "retry_disposition": "REPAIR_REQUIRED",
        "message": "來源不一致", "field_path": None,
    })
    provider = CountingProvider((ToolCall("ReadRca"),))
    assert IncidentChatOpsHandler(reads, provider).answer(REQUEST) is reads.rca_failure


def test_incident_guard_counts_against_tool_limit():
    reads = Reads()
    provider = CountingProvider((
        ToolCall("ReadRca"), ToolCall("ReadBoundedEvidence"),
        ToolCall("ReadSopReferences"), ToolCall("ReadSopReferences", "version"),
    ))
    result = IncidentChatOpsHandler(reads, provider).answer(REQUEST)
    assert result.error["code"] == "TOOL_LIMIT"
    assert len(reads.calls) == 4


def test_no_sop_match_reports_confirmed_limitation_without_citation():
    reads = Reads()
    reads.retrieval = "NO_MATCH"
    provider = CountingProvider((ToolCall("ReadSopReferences"),))
    result = IncidentChatOpsHandler(reads, provider).answer(REQUEST)
    assert result.value["answer"] == "本次查詢沒有符合條件的 SOP 參照。"
    assert result.value["citations"] == []
    assert provider.count == 1


@pytest.mark.parametrize("malformed", [True, False])
def test_initial_product_read_returns_safe_failure(malformed):
    class BrokenReads(Reads):
        def read_incident(self, incident_id):
            if malformed:
                return contract.Found({"incident_id": incident_id, "status": "OPEN"})
            raise RuntimeError("private adapter details")

    provider = CountingProvider((ToolCall("ReadIncident"),))
    result = IncidentChatOpsHandler(BrokenReads(), provider).answer(REQUEST)
    assert result.error["code"] == ("PRODUCT_RESULT" if malformed else "PRODUCT_READ")
    assert "private adapter details" not in result.error["message"]
    assert provider.count == 0
