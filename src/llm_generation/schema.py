"""Strict, bounded structured-output decoding without provider authority."""

from __future__ import annotations

from dataclasses import fields
from copy import deepcopy
import json
import re
from typing import Any

from rca_persistence.contracts import DiagnosticConclusion, EvidenceCompleteness, EvidentialSupport, GuidanceSource
from rca_shared.claim_types import ClaimCategory

from .config import GenerationConfig
from .contracts import (
    CausalAssertion, CausalRelation, Claim, EvidenceReference, GenerationInput, Guidance, Hypothesis,
    InvocationMetadata, KnowledgeReference, ResultContent, ValidationFact, safe_text,
    LocalContractViolation, validate_local_rule,
)


class StructuredOutputError(ValueError):
    """Malformed, unknown, unsafe or incompatible result structure."""

    def __init__(self, message, *, rule_code=None, field_path=None):
        if rule_code is not None or field_path is not None:
            validate_local_rule(rule_code, field_path)
        super().__init__(message)
        self.rule_code, self.field_path = rule_code, field_path


DEMO_WIRE_SCHEMA_IDENTITY = "demo-spec015-rca-wire-schema-v1"
DEMO_WIRE_SCHEMA_VERSION = "1"


def demo_wire_json_schema_v1() -> dict[str, Any]:
    """Profiles @3/@4/@5: local v1 remains complete; remove three wire bounds."""
    schema = deepcopy(result_json_schema_v1())

    def visit(value):
        if isinstance(value, dict):
            for key in tuple(value):
                if key in {"minItems", "maxItems", "minimum"}:
                    del value[key]
                else:
                    visit(value[key])
        elif isinstance(value, list):
            for item in value:
                visit(item)

    visit(schema)
    return schema


def result_json_schema_v1() -> dict[str, Any]:
    """Complete v1 wire shape; semantic/byte/grounding checks remain native.

    Use only JSON Schema keywords supported by the pinned SDK's
    response_json_schema. Do not replace the Strict Parser with this schema.
    """
    def text():
        return {"type": "string"}

    def enum(kind):
        return {"type": "string", "enum": [item.value for item in kind]}

    def array(item, maximum=64, minimum=0):
        return {"type": "array", "items": item, "minItems": minimum, "maxItems": maximum}

    def obj(properties):
        return {"type": "object", "properties": properties,
                "required": list(properties), "additionalProperties": False}

    def ids():
        return array(text())

    evidence = obj({field.name: text() for field in fields(EvidenceReference)})
    knowledge = obj({field.name: text() for field in fields(KnowledgeReference)})
    claim = obj(dict(claim_id=text(), category=enum(ClaimCategory), text=text(),
        supporting_evidence_ids=ids(), contradicting_evidence_ids=ids(),
        knowledge_reference_ids=ids(), evidential_support={
            "anyOf": [enum(EvidentialSupport), {"type": "null"}]}))
    hypothesis = obj(dict(rank={"type": "integer", "minimum": 1}, statement=text(),
        evidential_support=enum(EvidentialSupport), supporting_evidence_ids=array(text(), minimum=1),
        contradicting_evidence_ids=ids(), knowledge_reference_ids=ids(),
        reasoning_summary=text(), claim_ids=array(text(), minimum=1)))
    guidance = obj(dict(description=text(), source=enum(GuidanceSource),
        knowledge_reference_ids=ids(), claim_ids=array(text(), minimum=1)))
    return obj(dict(
        schema_identity={"type": "string", "enum": ["spec015-rca-result-v1"]},
        schema_version={"type": "string", "enum": ["1"]},
        contract_version={"type": "string", "enum": ["1"]},
        summary=text(), summary_claim_ids=ids(), severity_assessment=text(), severity_claim_ids=ids(),
        diagnostic_conclusion=enum(DiagnosticConclusion), hypotheses=array(hypothesis, minimum=1),
        remediation=array(guidance), prevention=array(guidance), limitations=array(text()),
        evidence_completeness=enum(EvidenceCompleteness), knowledge_gap={"type": "boolean"},
        evidence_references=array(evidence), knowledge_references=array(knowledge), claims=array(claim)))


def prompt_contract_rules_v1(config: GenerationConfig) -> dict[str, Any]:
    """Compact explanation of existing DTO guards; no invented example facts/IDs."""
    schema = result_json_schema_v1()
    return dict(
        local_result="spec015-rca-result-v1@1",
        bounds=dict(hypotheses=min(config.bounds.maximum_hypotheses, schema["properties"]["hypotheses"]["maxItems"]),
            claims=min(config.bounds.maximum_claims, schema["properties"]["claims"]["maxItems"]),
            other_arrays=64, id_utf8_bytes=160, native_text_utf8_bytes=min(4096, config.bounds.maximum_text_bytes),
            output_utf8_bytes=config.bounds.maximum_output_bytes),
        rules=[
            "Return every required field with its exact type/enum, no extra/duplicate keys. Text is nonempty, trimmed, non-secret and evaluation-context-free.",
            "Hypotheses are nonempty, ordered with integer ranks 1..N. Every hypothesis needs nonempty supporting_evidence_ids and claim_ids; every guidance needs nonempty claim_ids.",
            "OBSERVED_FACT: exactly one supporting evidence ID, no knowledge IDs, evidential_support MUST be null. Copy its admitted observed fact text verbatim.",
            "ANALYTICAL_INFERENCE: nonempty supporting evidence IDs and a non-null allowed evidential_support grade. KNOWLEDGE_BACKED_GUIDANCE claims require knowledge IDs; MODEL_SUGGESTED_GUIDANCE claims must have none.",
            "Guidance SOP_BACKED requires knowledge IDs; MODEL_SUGGESTED requires none. With Knowledge Gap, use no knowledge references or SOP-backed guidance and do not invent a cause.",
            "Claim IDs are unique; Evidence/Knowledge reference IDs are unique in each namespace. Every ID list has no duplicates. Use stable opaque IDs matching [A-Za-z0-9][A-Za-z0-9_.:/-]{0,159} and the UTF-8 bound.",
            "Summary/severity and all presentation claim_ids resolve to claims. Supporting/contradicting IDs resolve to evidence_references; knowledge IDs resolve to knowledge_references, not claims.",
            "Every presentation ID list is nonempty. Summary, severity_assessment, hypothesis statement/reasoning_summary and guidance description MUST equal the covered claim texts joined in ID order by exactly '; '. Summary/severity/hypotheses use only OBSERVED_FACT or ANALYTICAL_INFERENCE claims. Hypothesis evidence sets are subsets of the covered claims' sets. Guidance claims match its SOP_BACKED or MODEL_SUGGESTED authority and their knowledge ID union equals the guidance knowledge IDs.",
            "Use exact admitted catalog EvidenceReference fields and the input Evidence snapshot ID; Knowledge references use the input Knowledge snapshot and actual admitted provenance. No invented reference, path or commitment. SHA-256 fields are exactly 64 lowercase hex characters.",
            "Canonical evidence paths start with / and contain neither // nor a double dot (..). All cross-field, grounding and local bounds remain mandatory even when absent from the Provider Wire Schema.",
        ])


def prompt_contract_rules_v2(config: GenerationConfig) -> dict[str, Any]:
    """Prompt @4: clarify existing predicates, not new result admission rules."""
    rules = prompt_contract_rules_v1(config)
    rules["rules"] = list(rules["rules"]) + [
        "Copy each OBSERVED_FACT claim text verbatim from the catalog observed_fact_text, not from a paraphrase: no pretty-printing, JSON field reordering, translation or summary. Outer JSON escaping must decode to exactly that canonical text; do not change reference fields.",
        "ANALYTICAL_INFERENCE supporting_evidence_ids and contradicting_evidence_ids must be disjoint. Empty contradiction lists are legal; never invent counter-evidence. Retain the required nonempty support and support grade.",
        "For this v1 Result Contract, IDENTIFIED is not admissible despite appearing in the schema enum. MOST_SUPPORTED requires an inference claim, a top hypothesis grade other than LOW, and no equal support grade for the first two hypotheses. Do not inflate grades to pass: insufficient/LOW or indistinguishable evidence may use INCONCLUSIVE, which is a valid result.",
        "Inference text must avoid these literal substrings (English comparison is case-insensitive): definitely; proven root cause; certainly; 必然; 已證實. Even negating or quoting these substrings is rejected by the current validator. State uncertainty without them.",
    ]
    return rules


def structured_failure_code(exc: StructuredOutputError) -> str:
    """Closed local reason codes; never persist exception/provider text."""
    if isinstance(exc.__cause__, json.JSONDecodeError):
        return "JSON_SYNTAX"
    message = str(exc)
    if message == "structured output has duplicate fields":
        return "DUPLICATE_FIELDS"
    if message.endswith("has missing or unsupported fields"):
        return "OBJECT_FIELDS"
    if message in ("non-finite scalar", "structured output contains an unsupported scalar"):
        return "UNSUPPORTED_SCALAR"
    if "forbidden evaluation context" in message:
        return "FORBIDDEN_CONTEXT"
    if "schema" in message:
        return "SCHEMA_MISMATCH"
    if "bound" in message or "exceeds" in message:
        return "BOUNDS"
    return "CONTRACT_VALUE"


_FORBIDDEN_CONTEXT = re.compile(
    r"(?i)(scenario[_ -]?id|\bS[1-6]\b|generator[_ -]?expected|validator[_ -]?expected|base64\s*:)"
)


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise StructuredOutputError("structured output has duplicate fields")
        value[key] = item
    return value


def _object(value: object, keys: set[str], label: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != keys:
        raise StructuredOutputError(f"{label} has missing or unsupported fields")
    return value


def _items(value: object, maximum: int, label: str) -> list[Any]:
    if not isinstance(value, list) or len(value) > maximum:
        raise StructuredOutputError(f"{label} must be a bounded array")
    return value


def _strings(value: object, label: str) -> tuple[str, ...]:
    return tuple(safe_text(item, label, 160, identifier=True) for item in _items(value, 64, label))


def _secret_tree(value: object, maximum_text_bytes: int) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            safe_text(key, "structured field", 160)
            _secret_tree(item, maximum_text_bytes)
    elif isinstance(value, list):
        for item in value:
            _secret_tree(item, maximum_text_bytes)
    elif isinstance(value, str):
        safe_text(value, "structured value", maximum_text_bytes)
        if _FORBIDDEN_CONTEXT.search(value):
            raise StructuredOutputError("structured output contains forbidden evaluation context")
    elif value is not None and type(value) not in (bool, int):
        raise StructuredOutputError("structured output contains an unsupported scalar")


def parse_structured_output(
    raw: str | bytes | dict[str, object],
    source: GenerationInput,
    config: GenerationConfig,
    invocation: InvocationMetadata,
) -> ResultContent:
    """Decode an exact schema. The caller supplies input and accounting authority."""

    if not isinstance(source, GenerationInput) or not isinstance(config, GenerationConfig) or not isinstance(invocation, InvocationMetadata):
        raise TypeError("pinned input, configuration and sanitized invocation facts are required")
    try:
        if isinstance(raw, bytes):
            if len(raw) > config.bounds.maximum_output_bytes:
                raise StructuredOutputError("structured output exceeds its bound")
            raw = raw.decode("utf-8", errors="strict")
        if isinstance(raw, str):
            if len(raw.encode("utf-8")) > config.bounds.maximum_output_bytes:
                raise StructuredOutputError("structured output exceeds its bound")
            value = json.loads(raw, object_pairs_hook=_unique_pairs, parse_constant=lambda _: (_ for _ in ()).throw(StructuredOutputError("non-finite scalar")))
        elif isinstance(raw, dict):
            value = raw
            if len(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8")) > config.bounds.maximum_output_bytes:
                raise StructuredOutputError("structured output exceeds its bound")
        else:
            raise StructuredOutputError("structured output must be JSON or an object")
        _secret_tree(value, config.bounds.maximum_text_bytes)
        if config.version == "3.0":
            from .claims_first import compose
            value = compose(value, source)
        data = _object(value, {
            "schema_identity", "schema_version", "contract_version", "summary", "summary_claim_ids",
            "severity_assessment", "severity_claim_ids", "diagnostic_conclusion", "hypotheses",
            "remediation", "prevention", "limitations", "evidence_completeness", "knowledge_gap",
            "evidence_references", "knowledge_references", "claims",
        }, "result")
        expected_contract = "2" if config.version == "2.0" else "1"
        if (data["schema_identity"], data["schema_version"], data["contract_version"]) != (
            source.pin.result_schema.identity, source.pin.result_schema.version, expected_contract
        ) or source.pin != config.pin:
            raise StructuredOutputError("result schema or pinned configuration is incompatible")

        def decoded(kind: type, item: object, label: str) -> dict[str, Any]:
            return _object(item, {field.name for field in fields(kind)}, label)

        evidence = tuple(EvidenceReference(**decoded(EvidenceReference, item, "Evidence reference")) for item in _items(data["evidence_references"], 64, "Evidence references"))
        knowledge = tuple(KnowledgeReference(**decoded(KnowledgeReference, item, "Knowledge reference")) for item in _items(data["knowledge_references"], 64, "Knowledge references"))
        claims: list[Claim] = []
        for raw_claim in _items(data["claims"], config.bounds.maximum_claims, "claims"):
            claim_keys = {field.name for field in fields(Claim)}
            if expected_contract == "1":
                claim_keys.remove("causal_assertion")
            item = _object(raw_claim, claim_keys, "claim")
            assertion = None
            if expected_contract == "2" and item["causal_assertion"] is not None:
                structured = decoded(CausalAssertion, item["causal_assertion"], "causal assertion")
                assertion = CausalAssertion(
                    _strings(structured["cause_claim_ids"], "cause_claim_ids"),
                    _strings(structured["effect_claim_ids"], "effect_claim_ids"),
                    CausalRelation(structured["relation"]),
                )
            claims.append(Claim(
                item["claim_id"], ClaimCategory(item["category"]), item["text"],
                _strings(item["supporting_evidence_ids"], "supporting_evidence_ids"),
                _strings(item["contradicting_evidence_ids"], "contradicting_evidence_ids"),
                _strings(item["knowledge_reference_ids"], "knowledge_reference_ids"),
                None if item["evidential_support"] is None else EvidentialSupport(item["evidential_support"]),
                assertion,
            ))
        hypotheses: list[Hypothesis] = []
        for raw_hypothesis in _items(data["hypotheses"], config.bounds.maximum_hypotheses, "hypotheses"):
            item = decoded(Hypothesis, raw_hypothesis, "hypothesis")
            hypotheses.append(Hypothesis(
                item["rank"], item["statement"], EvidentialSupport(item["evidential_support"]),
                _strings(item["supporting_evidence_ids"], "supporting_evidence_ids"),
                _strings(item["contradicting_evidence_ids"], "contradicting_evidence_ids"),
                _strings(item["knowledge_reference_ids"], "knowledge_reference_ids"),
                item["reasoning_summary"], _strings(item["claim_ids"], "claim_ids"),
            ))

        def guidance(name: str) -> tuple[Guidance, ...]:
            values: list[Guidance] = []
            for raw_guidance in _items(data[name], 64, name):
                item = decoded(Guidance, raw_guidance, name)
                values.append(Guidance(
                    item["description"], GuidanceSource(item["source"]),
                    _strings(item["knowledge_reference_ids"], "knowledge_reference_ids"),
                    _strings(item["claim_ids"], "claim_ids"),
                ))
            return tuple(values)

        return ResultContent(
            source, expected_contract, data["summary"], _strings(data["summary_claim_ids"], "summary_claim_ids"),
            data["severity_assessment"], _strings(data["severity_claim_ids"], "severity_claim_ids"),
            DiagnosticConclusion(data["diagnostic_conclusion"]), tuple(hypotheses),
            guidance("remediation"), guidance("prevention"),
            tuple(safe_text(item, "limitation") for item in _items(data["limitations"], 64, "limitations")),
            EvidenceCompleteness(data["evidence_completeness"]), data["knowledge_gap"],
            evidence, knowledge, tuple(claims),
            (ValidationFact("schema", source.pin.result_schema.version, config.result_schema_commitment),),
            invocation,
        )
    except (UnicodeError, TypeError, ValueError, KeyError, OverflowError) as exc:
        if isinstance(exc, StructuredOutputError):
            raise
        raise StructuredOutputError("structured output is malformed, unsafe or incompatible",
            rule_code=exc.rule_code if isinstance(exc, LocalContractViolation) else None,
            field_path=exc.field_path if isinstance(exc, LocalContractViolation) else None) from exc
