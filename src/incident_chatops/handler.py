"""Incident-scoped ChatOps handoff against the frozen ProductReads port."""

from concurrent.futures import Future
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass
from threading import BoundedSemaphore, Thread
from time import monotonic
from typing import Literal, Protocol

import product_contracts as contract


ToolName = Literal["ReadIncident", "ReadRca", "ReadBoundedEvidence", "ReadSopReferences"]
TOOLS: tuple[ToolName, ...] = (
    "ReadIncident", "ReadRca", "ReadBoundedEvidence", "ReadSopReferences",
)
ITEM_LIMIT = 20
TOOL_LIMIT = 4
REQUEST_SECONDS = 30
MODEL_SECONDS = 12
CALL_DEADLINE: ContextVar[float] = ContextVar("chatops_call_deadline", default=float("inf"))


class InvalidProviderOutput(ValueError):
    """The provider returned an invalid plan or an ungrounded answer."""


class ProviderUnavailable(RuntimeError):
    """A safe provider code with no upstream message or request content."""


@dataclass(frozen=True)
class ToolCall:
    name: ToolName
    version_id: str | None = None
    snapshot_id: str | None = None
    latest_capture: bool = False


@dataclass(frozen=True)
class ToolResult:
    call: ToolCall
    result: contract.Result[dict]
    truncated: bool = False


@dataclass(frozen=True)
class Answer:
    text: str
    citations: tuple[contract.ChatOpsCitation, ...]


class Provider(Protocol):
    def select(self, question: str, tools: tuple[ToolName, ...]) -> tuple[ToolCall, ...]: ...

    def compose(
        self, question: str, facts: tuple[ToolResult, ...],
        citations: tuple[contract.ChatOpsCitation, ...],
    ) -> Answer: ...


def failure(status: contract.FailureStatus, code: str, message: str) -> contract.Failure:
    disposition: contract.RetryDisposition = "NON_RETRYABLE"
    if code in ("PROVIDER_AUTHORIZATION", "PROVIDER_BUDGET", "PROVIDER_ACCESS"):
        disposition = "EXTERNAL_AUTHORIZATION_REQUIRED"
    elif code in ("PROVIDER_CONFIG", "PROVIDER_SDK", "PROVIDER_CREDENTIAL",
                  "PROVIDER_MODEL", "PROVIDER_BAD_REQUEST", "PROVIDER_REQUEST"):
        disposition = "REPAIR_REQUIRED"
    elif status == contract.FailureStatus.UNAVAILABLE:
        disposition = "RETRYABLE"
    return contract.Failure(status, {
        "source": "CHATOPS",
        "code": code,
        "retry_disposition": disposition,
        "message": message,
        "field_path": None,
    })


class IncidentChatOpsHandler:
    def __init__(self, reads: contract.ProductReads, provider: Provider):
        self._reads = reads
        self._provider = provider
        self._worker_slots = BoundedSemaphore(4)

    def answer(self, request: contract.ChatOpsRequest) -> contract.Result[contract.ChatOpsReply]:
        deadline = monotonic() + REQUEST_SECONDS
        try:
            return self._answer(request, deadline)
        except TimeoutError:
            return failure(contract.FailureStatus.UNAVAILABLE, "TIMEOUT", "問答逾時。")
        except ProviderUnavailable as error:
            return failure(contract.FailureStatus.UNAVAILABLE, str(error), "問答服務暫不可用。")
        except InvalidProviderOutput:
            return failure(contract.FailureStatus.INVALID, "PROVIDER_OUTPUT", "模型輸出無法驗證。")

    def _wait(self, deadline, call, *args, limit=REQUEST_SECONDS):
        end = min(deadline, monotonic() + limit)
        if monotonic() >= end:
            raise TimeoutError
        if not self._worker_slots.acquire(blocking=False):
            raise ProviderUnavailable("WORKER_CAPACITY")
        result = Future()

        def run():
            deadline_token = CALL_DEADLINE.set(end)
            try:
                if monotonic() >= end:
                    raise TimeoutError
                value = call(*args)
            except BaseException as error:
                self._worker_slots.release()
                result.set_exception(error)
            else:
                self._worker_slots.release()
                result.set_result(value)
            finally:
                CALL_DEADLINE.reset(deadline_token)

        try:
            Thread(target=run, daemon=True).start()
        except RuntimeError:
            self._worker_slots.release()
            raise ProviderUnavailable("WORKER_CAPACITY") from None
        remaining = end - monotonic()
        if remaining <= 0:
            raise TimeoutError
        value = result.result(timeout=remaining)
        if monotonic() >= end:
            raise TimeoutError
        return value

    def _answer(self, request, deadline):
        if not isinstance(request, dict) or not isinstance(request.get("thread"), dict):
            return failure(contract.FailureStatus.INVALID, "REQUEST", "請求格式錯誤。")
        thread = request["thread"]
        question = request.get("question")
        ids = (request.get("request_id"), request.get("incident_id"),
               thread.get("thread_id"), thread.get("server_id"))
        if (not all(isinstance(value, str) and value.strip() for value in ids)
                or not isinstance(question, str) or not question.strip() or len(question) > 1000
                or type(thread.get("locked")) is not bool
                or type(thread.get("archived")) is not bool):
            return failure(contract.FailureStatus.INVALID, "REQUEST", "請求格式錯誤。")
        if thread["locked"] or thread["archived"]:
            return failure(contract.FailureStatus.FORBIDDEN, "THREAD_CLOSED", "討論串已停用。")

        scope = _Scope(self._reads, request["incident_id"])
        incident_call = ToolCall("ReadIncident")
        incident = self._wait(deadline, scope.read, incident_call)
        if isinstance(incident.result, contract.Failure):
            return incident.result
        if incident.result.value["status"] == "CLOSED":
            return failure(contract.FailureStatus.FORBIDDEN, "INCIDENT_CLOSED", "事件已結案。")
        if incident.result.value["status"] not in contract.ACTIVE_STATUSES:
            return failure(contract.FailureStatus.INTEGRITY_FAILURE, "LIFECYCLE", "無法確認事件狀態。")

        try:
            calls = self._wait(deadline, self._provider.select, question, TOOLS, limit=MODEL_SECONDS)
        except (TimeoutError, ProviderUnavailable, InvalidProviderOutput):
            raise
        except Exception:
            return failure(contract.FailureStatus.UNAVAILABLE, "PROVIDER_SELECT", "問答服務暫不可用。")
        if (not isinstance(calls, tuple) or len(calls) > TOOL_LIMIT
                or not all(_valid_call(call) for call in calls)):
            return failure(contract.FailureStatus.INVALID, "TOOL_PLAN", "工具選擇無效。")
        if not calls:
            return failure(contract.FailureStatus.FORBIDDEN, "READ_SCOPE", "僅支援此事件的已確認唯讀資料。")

        results = {}
        for call in calls:
            if call in results:
                continue
            if call != incident_call and len(results.keys() | {incident_call}) >= TOOL_LIMIT:
                return failure(contract.FailureStatus.INVALID, "TOOL_LIMIT", "超過可用工具次數。")
            result = incident if call == incident_call else self._wait(deadline, scope.read, call)
            if isinstance(result.result, contract.Failure) and result.result.error["source"] == "CHATOPS":
                return result.result
            results[call] = result
        facts = tuple(results.values())
        citations = scope.citations(facts)
        if not citations:
            source_failure = next(
                (item.result for item in facts if isinstance(item.result, contract.Failure)), None,
            )
            if source_failure is not None:
                return source_failure
            limitations = []
            for item in facts:
                if item.call.name == "ReadSopReferences" and item.result.value["retrieval"] == "NO_MATCH":
                    limitations.append("本次查詢沒有符合條件的 SOP 參照。")
                elif item.call.name == "ReadSopReferences" and not item.result.value["references"]:
                    limitations.append("已讀取知識快照，暫無可供引用的 SOP 段落。")
                elif item.call.name == "ReadRca":
                    attempt_error = item.result.value.get("attempt_error")
                    if attempt_error is not None:
                        return contract.Failure(contract.FailureStatus.UNAVAILABLE, attempt_error)
                    limitations.append("本次查詢沒有可確認的 RCA 版本。")
            if not limitations:
                return failure(contract.FailureStatus.INVALID, "ANSWER_GROUNDING", "無法驗證回答來源。")
            return _reply(request, "".join(limitations), [])

        try:
            # Keep the authority set independent of mutable data passed to the provider.
            answer = self._wait(
                deadline, self._provider.compose, question, facts,
                tuple(c.copy() for c in citations), limit=MODEL_SECONDS,
            )
        except (TimeoutError, ProviderUnavailable, InvalidProviderOutput):
            raise
        except Exception:
            return failure(contract.FailureStatus.UNAVAILABLE, "PROVIDER_ANSWER", "問答服務暫不可用。")
        if (not isinstance(answer, Answer) or not isinstance(answer.text, str)
                or not answer.text.strip() or len(answer.text) > 1200
                or not isinstance(answer.citations, tuple) or not answer.citations
                or any(citation not in citations for citation in answer.citations)):
            return failure(contract.FailureStatus.INVALID, "ANSWER_GROUNDING", "無法驗證回答來源。")
        return _reply(request, answer.text, [
            next(verified.copy() for verified in citations if verified == citation)
            for citation in answer.citations
        ])


def _reply(request: contract.ChatOpsRequest, text: str, citations: list[contract.ChatOpsCitation]):
    return contract.Found({
        "request_id": request["request_id"], "incident_id": request["incident_id"],
        "thread_id": request["thread"]["thread_id"], "answer": text, "citations": citations,
    })


def _valid_call(call: ToolCall) -> bool:
    if not isinstance(call, ToolCall) or call.name not in TOOLS:
        return False
    if type(call.latest_capture) is not bool:
        return False
    if any(value is not None and (not isinstance(value, str) or not value.strip())
           for value in (call.version_id, call.snapshot_id)):
        return False
    if call.name == "ReadBoundedEvidence":
        return sum((call.version_id is not None, call.snapshot_id is not None, call.latest_capture)) <= 1
    return (not call.latest_capture and call.snapshot_id is None
            and (call.version_id is None or call.name == "ReadSopReferences"))


class _Scope:
    def __init__(self, reads: contract.ProductReads, incident_id: str):
        self.reads = reads
        self.incident_id = incident_id
        self.versions: set[str] = set()
        self.bindings: dict[str, contract.VersionBinding] = {}
        self.evidence_snapshots: set[str] = set()
        self.aggregate_id: str | None = None
        self.current_version_id: str | None = None

    def read(self, call: ToolCall) -> ToolResult:
        if (call.version_id is not None and call.version_id not in self.versions
                or call.snapshot_id is not None and call.snapshot_id not in self.evidence_snapshots):
            return ToolResult(call, failure(
                contract.FailureStatus.INVALID, "SELECTOR", "選擇器未在本次事件中確認。",
            ))

        try:
            result = self._dispatch(call)
        except Exception:
            return ToolResult(call, failure(
                contract.FailureStatus.UNAVAILABLE, "PRODUCT_READ", "資料來源暫不可用。",
            ))
        if isinstance(result, contract.Failure):
            return ToolResult(call, result)
        try:
            if not isinstance(result, contract.Found) or not isinstance(result.value, dict):
                raise TypeError("invalid ProductReads result")
            projection = self._project_result(call, result.value)
            if isinstance(projection.result, contract.Found):
                list(_references(call.name, projection.result.value))
            return projection
        except (KeyError, TypeError, ValueError):
            return ToolResult(call, failure(
                contract.FailureStatus.INTEGRITY_FAILURE, "PRODUCT_RESULT", "資料格式無法驗證。",
            ))

    def _dispatch(self, call: ToolCall):
        if call.name == "ReadIncident":
            return self.reads.read_incident(self.incident_id)
        if call.name == "ReadRca":
            return self.reads.read_rca(self.incident_id)
        if call.name == "ReadBoundedEvidence":
            return self.reads.read_bounded_evidence(
                self.incident_id, version_id=call.version_id,
                evidence_snapshot_id=call.snapshot_id, latest_capture=call.latest_capture,
                limit=ITEM_LIMIT,
            )
        return self.reads.read_sop_references(self.incident_id, version_id=call.version_id)

    def _project_result(self, call: ToolCall, data: dict) -> ToolResult:
        binding = data.get("binding") if call.name == "ReadSopReferences" else data.get("version_binding")
        current = data.get("current") if call.name == "ReadRca" else None
        known_binding = self.bindings.get(binding["version_id"]) if binding is not None else None
        current_binding = current["binding"] if current is not None else None
        known_current = self.bindings.get(current["version_id"]) if current is not None else None
        if (call.name != "ReadSopReferences" and data.get("incident_id") != self.incident_id
                or call.name == "ReadSopReferences" and binding is None
                or binding is not None and (
                    binding["incident_id"] != self.incident_id
                    or self.aggregate_id is not None and binding["aggregate_id"] != self.aggregate_id
                    or self.current_version_id is not None and call.version_id is None
                    and binding["version_id"] != self.current_version_id
                    or call.version_id is not None and binding["version_id"] != call.version_id)
                or call.version_id is not None and binding is None
                or known_binding is not None and binding != known_binding
                or current is not None and (
                    current_binding["incident_id"] != self.incident_id
                    or current_binding["version_id"] != current["version_id"]
                    or current_binding["aggregate_id"] != data["aggregate_id"]
                    or self.aggregate_id is not None and current_binding["aggregate_id"] != self.aggregate_id
                    or known_current is not None and current_binding != known_current)
                or call.name == "ReadBoundedEvidence" and (
                    call.snapshot_id is not None and data["evidence_snapshot_id"] != call.snapshot_id
                    or (call.snapshot_id is not None or call.latest_capture) != (binding is None)
                    or binding is not None and (
                        binding["evidence_snapshot_id"] != data["evidence_snapshot_id"]
                        or binding["evidence_revision_id"] != data["evidence_revision_id"]))):
            return ToolResult(call, failure(
                contract.FailureStatus.INTEGRITY_FAILURE, "SCOPE", "來源與事件範圍不符。",
            ))

        projected, truncated = _project(call.name, data)
        if call.name == "ReadRca":
            self.versions.update(
                row["version_id"] for row in projected["history"] if row["role"] == "HISTORICAL"
            )
            if current is not None:
                self._remember_binding(current["binding"])
                self.current_version_id = current["version_id"]
        if binding is not None:
            self._remember_binding(binding)
        if call.name == "ReadBoundedEvidence":
            self.evidence_snapshots.add(data["evidence_snapshot_id"])
        return ToolResult(call, contract.Found(deepcopy(projected)), truncated)

    def _remember_binding(self, binding: contract.VersionBinding) -> None:
        version = binding["version_id"]
        self.aggregate_id = binding["aggregate_id"]
        self.versions.add(version)
        self.bindings[version] = deepcopy(binding)
        self.evidence_snapshots.add(binding["evidence_snapshot_id"])

    def citations(self, facts: tuple[ToolResult, ...]) -> tuple[contract.ChatOpsCitation, ...]:
        result = []
        for fact in facts:
            if isinstance(fact.result, contract.Failure):
                continue
            for source, version, snapshot, reference in _references(fact.call.name, fact.result.value):
                result.append({
                    "source": source, "incident_id": self.incident_id, "version_id": version,
                    "snapshot_id": snapshot, "reference_id": reference,
                })
        return tuple(result)


def _project(name: ToolName, data: dict) -> tuple[dict, bool]:
    if name == "ReadIncident":
        projected = {key: data[key] for key in (
            "status", "severity", "assignee", "reviewer", "timeline", "correlated_events",
        )}
        events = projected["correlated_events"]
        truncated = isinstance(events, contract.Found) and len(events.value) > ITEM_LIMIT
        if isinstance(events, contract.Found):
            projected["correlated_events"] = contract.Found(events.value[:ITEM_LIMIT])
        item_key = "timeline"
    elif name == "ReadRca":
        projected = dict(data)
        truncated = False
        item_key = "history"
    elif name == "ReadBoundedEvidence":
        projected = dict(data)
        truncated = data["truncated"]
        item_key = "items"
    else:
        projected = dict(data)
        truncated = False
        item_key = "references"
    entries = projected[item_key]
    projected[item_key] = entries[:ITEM_LIMIT]
    return projected, truncated or len(entries) > ITEM_LIMIT


def _references(name: ToolName, data: dict):
    if name == "ReadIncident":
        yield "INCIDENT", None, None, None
        event_ids = {entry["event_id"] for entry in data["timeline"] if entry["event_id"]}
        events = data["correlated_events"]
        if isinstance(events, contract.Found):
            event_ids.update(event["event_id"] for event in events.value)
        for event_id in sorted(event_ids):
            yield "INCIDENT", None, None, event_id
    elif name == "ReadRca":
        versions = {entry["version_id"] for entry in data["history"] if entry["role"] == "HISTORICAL"}
        if data["current"] is not None:
            versions.add(data["current"]["version_id"])
        for version in sorted(versions):
            yield "RCA", version, None, None
    elif name == "ReadBoundedEvidence":
        binding = data["version_binding"]
        version = binding["version_id"] if binding is not None else None
        snapshot = data["evidence_snapshot_id"]
        yield "EVIDENCE", version, snapshot, None
        for item in data["items"]:
            yield "EVIDENCE", version, snapshot, item["record_id"]
    elif data["retrieval"] == "MATCH":
        binding = data["binding"]
        for item in data["references"]:
            yield "SOP", binding["version_id"], binding["knowledge_snapshot_id"], item["reference_id"]
