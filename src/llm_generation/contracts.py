"""Immutable Candidate-D semantic values. Validation against public authority is a later phase."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re

from knowledge_index.contracts import RetrievalResolution
from rca_shared.claim_types import ClaimCategory
from rca_persistence.contracts import (
    AdmittedRetryDisposition as RetrySafety,
    DiagnosticConclusion,
    EvidenceCompleteness,
    EvidentialSupport,
    GenerationProvenance,
    GuidanceSource,
    LogicalTryIdentity,
)

from .identity import semantic_commitment, validated_result_id


_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,159}$")
_HASH = re.compile(r"^[0-9a-f]{64}$")
_DANGEROUS = re.compile(r"(?i)(api[_-]?key|password|bearer\s|authorization\s*:|secret|ground[_ -]?truth|scenario[_ -]?id|expected[_ -]?(answer|root[_ -]?cause|causal[_ -]?class)|validator[_ -]?answer)")
_OPAQUE_SECRET = re.compile(r"(?i)(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{8,}")

# Diagnostics are emitted at existing native guards, never from model text.
LOCAL_CONTRACT_RULE_FIELDS = {
    "IDENTIFIER_SYNTAX": frozenset({"claim_id", "reference_id", "evidence_snapshot_id", "reference_schema_version",
        "knowledge_snapshot_id", "corpus_id", "build_id", "index_id", "document_id", "document_version", "section_id", "chunk_id",
        "supporting_evidence_ids", "contradicting_evidence_ids", "knowledge_reference_ids", "claim_ids", "summary_claim_ids", "severity_claim_ids"}),
    "DUPLICATE_REFERENCE_IDS": frozenset({"supporting_evidence_ids", "contradicting_evidence_ids", "knowledge_reference_ids", "claim_ids", "summary_claim_ids", "severity_claim_ids"}),
    "REFERENCE_PATH_FORMAT": frozenset({"evidence_references[].canonical_path"}),
    "COMMITMENT_FORMAT": frozenset({"evidence_references[].canonical_fact_commitment", "knowledge_references[].snapshot_commitment", "knowledge_references[].content_commitment", "knowledge_references[].metadata_commitment"}),
    "OBSERVED_FACT_EVIDENCE_CARDINALITY": frozenset({"claims[].supporting_evidence_ids"}),
    "OBSERVED_FACT_KNOWLEDGE_FORBIDDEN": frozenset({"claims[].knowledge_reference_ids"}),
    "OBSERVED_FACT_SUPPORT_GRADE_NOT_NULL": frozenset({"claims[].evidential_support"}),
    "INFERENCE_EVIDENCE_AND_GRADE_REQUIRED": frozenset({"claims[]"}),
    "KNOWLEDGE_GUIDANCE_REFS_REQUIRED": frozenset({"claims[].knowledge_reference_ids", "guidance[].knowledge_reference_ids"}),
    "MODEL_GUIDANCE_KNOWLEDGE_FORBIDDEN": frozenset({"claims[].knowledge_reference_ids", "guidance[].knowledge_reference_ids"}),
    "HYPOTHESIS_RANK_INVALID": frozenset({"hypotheses[].rank"}),
    "HYPOTHESIS_EVIDENCE_REQUIRED": frozenset({"hypotheses[].supporting_evidence_ids"}),
    "PRESENTATION_CLAIMS_REQUIRED": frozenset({"hypotheses[].claim_ids", "guidance[].claim_ids"}),
    "HYPOTHESES_REQUIRED": frozenset({"hypotheses"}),
    "HYPOTHESIS_RANK_SEQUENCE": frozenset({"hypotheses[].rank"}),
    "DUPLICATE_RESULT_IDS": frozenset({"evidence_references", "knowledge_references", "claims"}),
    "REFERENCE_UNRESOLVED": frozenset({"summary_claim_ids", "severity_claim_ids", "claims[]", "hypotheses[]", "guidance[].claim_ids", "hypotheses[].claim_ids"}),
    "SNAPSHOT_LINEAGE_MISMATCH": frozenset({"evidence_references", "knowledge_references"}),
    "KNOWLEDGE_GAP_SOP_FORBIDDEN": frozenset({"guidance[].source"}),
}


def validate_local_rule(rule_code, field_path):
    if (type(rule_code) is not str or type(field_path) is not str
            or field_path not in LOCAL_CONTRACT_RULE_FIELDS.get(rule_code, ())):
        raise ValueError("closed local contract diagnostic required")


class LocalContractViolation(ValueError):
    """Existing guard rejection with closed metadata; never serialized as an exception."""
    def __init__(self, message, rule_code, field_path):
        validate_local_rule(rule_code, field_path)
        super().__init__(message)
        self.rule_code, self.field_path = rule_code, field_path


def safe_text(value: object, name: str, limit: int = 4096, *, identifier: bool = False) -> str:
    if not isinstance(value, str) or not value or value != value.strip() or len(value.encode("utf-8")) > limit or _DANGEROUS.search(value) or _OPAQUE_SECRET.search(value):
        raise ValueError(f"{name} must be bounded, non-secret and Ground-Truth-free")
    if identifier and not _SAFE_ID.fullmatch(value):
        if name in LOCAL_CONTRACT_RULE_FIELDS["IDENTIFIER_SYNTAX"]:
            raise LocalContractViolation(f"{name} must be a stable opaque identifier", "IDENTIFIER_SYNTAX", name)
        raise ValueError(f"{name} must be a stable opaque identifier")
    return value


def _tuple(value: object, kind: type, name: str, *, maximum: int = 64) -> tuple:
    if not isinstance(value, tuple) or len(value) > maximum or any(not isinstance(item, kind) for item in value):
        raise ValueError(f"{name} must be a bounded immutable tuple")
    return value


def _ids(value: object, name: str) -> tuple[str, ...]:
    result = _tuple(value, str, name)
    for item in result:
        safe_text(item, name, 160, identifier=True)
    if len(set(result)) != len(result):
        if name in LOCAL_CONTRACT_RULE_FIELDS["DUPLICATE_REFERENCE_IDS"]:
            raise LocalContractViolation(f"{name} must be unique", "DUPLICATE_REFERENCE_IDS", name)
        raise ValueError(f"{name} must be unique")
    return result


class FailureClass(str, Enum):
    MALFORMED_PROVIDER_OUTPUT = "MALFORMED_PROVIDER_OUTPUT"
    STRUCTURED_PARSE = "STRUCTURED_PARSE"
    RESULT_SCHEMA = "RESULT_SCHEMA"
    EVIDENCE_REFERENCE = "EVIDENCE_REFERENCE"
    KNOWLEDGE_AUTHORITY = "KNOWLEDGE_AUTHORITY"
    GROUNDING = "GROUNDING"
    INVALID_INPUT = "INVALID_INPUT"
    PROVIDER_TIMEOUT = "PROVIDER_TIMEOUT"
    PROVIDER_UNAVAILABLE = "PROVIDER_UNAVAILABLE"
    PROVIDER_QUOTA = "PROVIDER_QUOTA"
    CAPABILITY_MISMATCH = "CAPABILITY_MISMATCH"
    INVOCATION_BOUND = "INVOCATION_BOUND"
    IDENTITY_CONTRADICTION = "IDENTITY_CONTRADICTION"
    LOCAL_INTEGRITY = "LOCAL_INTEGRITY"


class CausalRelation(str, Enum):
    CAUSES = "CAUSES"
    CONTRIBUTES_TO = "CONTRIBUTES_TO"


class LocalReadStatus(str, Enum):
    FOUND = "FOUND"
    NOT_FOUND = "NOT_FOUND"
    UNAVAILABLE = "UNAVAILABLE"
    INVALID = "INVALID"
    REPAIR_REQUIRED = "REPAIR_REQUIRED"


@dataclass(frozen=True, slots=True)
class VersionedIdentity:
    identity: str
    version: str

    def __post_init__(self) -> None:
        safe_text(self.identity, "identity", 160, identifier=True)
        safe_text(self.version, "version", 160, identifier=True)


@dataclass(frozen=True, slots=True)
class GenerationPin:
    provider: str
    model: str
    profile: VersionedIdentity
    prompt: VersionedIdentity
    result_schema: VersionedIdentity
    configuration: VersionedIdentity

    def __post_init__(self) -> None:
        safe_text(self.provider, "provider", 160, identifier=True)
        safe_text(self.model, "model", 160, identifier=True)
        if any(not isinstance(item, VersionedIdentity) for item in (self.profile, self.prompt, self.result_schema, self.configuration)):
            raise TypeError("all generation resources require exact versioned identities")

    def matches_attempt(self, provenance: GenerationProvenance) -> bool:
        if not isinstance(provenance, GenerationProvenance):
            raise TypeError("expected public A-side GenerationProvenance")
        return (self.provider, self.model, self.profile.identity, self.prompt.identity, self.configuration.identity) == (
            provenance.provider_id, provenance.model_id, provenance.credential_profile_id,
            provenance.prompt_id, provenance.configuration_id,
        )


@dataclass(frozen=True, slots=True)
class EvidenceReference:
    reference_id: str
    evidence_snapshot_id: str
    reference_schema_version: str
    canonical_path: str
    canonical_fact_commitment: str

    def __post_init__(self) -> None:
        for name in ("reference_id", "evidence_snapshot_id", "reference_schema_version"):
            safe_text(getattr(self, name), name, 160, identifier=True)
        safe_text(self.canonical_path, "canonical_path", 512)
        if not self.canonical_path.startswith("/") or "//" in self.canonical_path or ".." in self.canonical_path:
            raise LocalContractViolation("evidence path must be canonical", "REFERENCE_PATH_FORMAT", "evidence_references[].canonical_path")
        if not isinstance(self.canonical_fact_commitment, str) or not _HASH.fullmatch(self.canonical_fact_commitment):
            raise LocalContractViolation("invalid fact commitment", "COMMITMENT_FORMAT", "evidence_references[].canonical_fact_commitment")


@dataclass(frozen=True, slots=True)
class KnowledgeReference:
    reference_id: str
    knowledge_snapshot_id: str
    snapshot_commitment: str
    corpus_id: str
    build_id: str
    index_id: str
    document_id: str
    document_version: str
    section_id: str
    chunk_id: str
    content_commitment: str
    metadata_commitment: str

    def __post_init__(self) -> None:
        for name in ("reference_id", "knowledge_snapshot_id", "corpus_id", "build_id", "index_id", "document_id", "document_version", "section_id", "chunk_id"):
            safe_text(getattr(self, name), name, 160, identifier=True)
        for name in ("snapshot_commitment", "content_commitment", "metadata_commitment"):
            if not isinstance(getattr(self, name), str) or not _HASH.fullmatch(getattr(self, name)):
                raise LocalContractViolation(f"{name} must be a SHA-256 commitment", "COMMITMENT_FORMAT", "knowledge_references[]." + name)


@dataclass(frozen=True, slots=True)
class CausalAssertion:
    cause_claim_ids: tuple[str, ...]
    effect_claim_ids: tuple[str, ...]
    relation: CausalRelation

    def __post_init__(self) -> None:
        if not _ids(self.cause_claim_ids, "cause_claim_ids") or not _ids(self.effect_claim_ids, "effect_claim_ids"):
            raise ValueError("causal assertion requires cause and effect Observed Facts")
        if set(self.cause_claim_ids) & set(self.effect_claim_ids):
            raise ValueError("causal cause and effect must be distinct")
        if not isinstance(self.relation, CausalRelation):
            raise TypeError("causal relation must be closed")


@dataclass(frozen=True, slots=True)
class Claim:
    claim_id: str
    category: ClaimCategory
    text: str
    supporting_evidence_ids: tuple[str, ...] = ()
    contradicting_evidence_ids: tuple[str, ...] = ()
    knowledge_reference_ids: tuple[str, ...] = ()
    evidential_support: EvidentialSupport | None = None
    causal_assertion: CausalAssertion | None = None

    def __post_init__(self) -> None:
        safe_text(self.claim_id, "claim_id", 160, identifier=True)
        if not isinstance(self.category, ClaimCategory):
            raise TypeError("claim category must be closed")
        safe_text(self.text, "claim text")
        for name in ("supporting_evidence_ids", "contradicting_evidence_ids", "knowledge_reference_ids"):
            _ids(getattr(self, name), name)
        if self.category is ClaimCategory.OBSERVED_FACT and (len(self.supporting_evidence_ids) != 1 or self.knowledge_reference_ids or self.evidential_support is not None):
            rule, path = (("OBSERVED_FACT_EVIDENCE_CARDINALITY", "supporting_evidence_ids")
                if len(self.supporting_evidence_ids) != 1 else
                ("OBSERVED_FACT_KNOWLEDGE_FORBIDDEN", "knowledge_reference_ids") if self.knowledge_reference_ids else
                ("OBSERVED_FACT_SUPPORT_GRADE_NOT_NULL", "evidential_support"))
            raise LocalContractViolation("observed fact requires exactly one evidence fact", rule, "claims[]." + path)
        if self.category is ClaimCategory.ANALYTICAL_INFERENCE and (not self.supporting_evidence_ids or not isinstance(self.evidential_support, EvidentialSupport)):
            raise LocalContractViolation("analytical inference requires evidence and support grade", "INFERENCE_EVIDENCE_AND_GRADE_REQUIRED", "claims[]")
        if self.category is ClaimCategory.KNOWLEDGE_BACKED_GUIDANCE and not self.knowledge_reference_ids:
            raise LocalContractViolation("knowledge-backed guidance requires provenance", "KNOWLEDGE_GUIDANCE_REFS_REQUIRED", "claims[].knowledge_reference_ids")
        if self.category is ClaimCategory.MODEL_SUGGESTED_GUIDANCE and self.knowledge_reference_ids:
            raise LocalContractViolation("model suggestion cannot fabricate knowledge provenance", "MODEL_GUIDANCE_KNOWLEDGE_FORBIDDEN", "claims[].knowledge_reference_ids")
        if self.causal_assertion is not None and (
            self.category is not ClaimCategory.ANALYTICAL_INFERENCE
            or not isinstance(self.causal_assertion, CausalAssertion)
        ):
            raise ValueError("only an Analytical Inference may carry CausalAssertion")


@dataclass(frozen=True, slots=True)
class CausalSupportProof:
    proof_id: str
    inference_claim_id: str
    causal_rule_id: str
    causal_rule_version: str
    supporting_observed_claim_ids: tuple[str, ...]
    evidence_snapshot_id: str
    proof_commitment: str

    def __post_init__(self) -> None:
        for name in ("proof_id", "inference_claim_id", "causal_rule_id", "causal_rule_version", "evidence_snapshot_id"):
            safe_text(getattr(self, name), name, 160, identifier=True)
        if not _ids(self.supporting_observed_claim_ids, "supporting_observed_claim_ids"):
            raise ValueError("causal proof requires observed support")
        if not isinstance(self.proof_commitment, str) or not _HASH.fullmatch(self.proof_commitment):
            raise ValueError("causal proof commitment is invalid")


@dataclass(frozen=True, slots=True)
class Hypothesis:
    rank: int
    statement: str
    evidential_support: EvidentialSupport
    supporting_evidence_ids: tuple[str, ...]
    contradicting_evidence_ids: tuple[str, ...]
    knowledge_reference_ids: tuple[str, ...]
    reasoning_summary: str
    claim_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.rank) is not int or self.rank < 1 or not isinstance(self.evidential_support, EvidentialSupport):
            if type(self.rank) is not int or self.rank < 1:
                raise LocalContractViolation("hypothesis rank/support invalid", "HYPOTHESIS_RANK_INVALID", "hypotheses[].rank")
            raise ValueError("hypothesis rank/support invalid")
        for name in ("statement", "reasoning_summary"):
            safe_text(getattr(self, name), name)
        for name in ("supporting_evidence_ids", "contradicting_evidence_ids", "knowledge_reference_ids", "claim_ids"):
            _ids(getattr(self, name), name)
        if not self.supporting_evidence_ids or not self.claim_ids:
            rule, path = (("HYPOTHESIS_EVIDENCE_REQUIRED", "supporting_evidence_ids") if not self.supporting_evidence_ids
                          else ("PRESENTATION_CLAIMS_REQUIRED", "claim_ids"))
            raise LocalContractViolation("hypothesis needs evidence and claim coverage", rule, "hypotheses[]." + path)


@dataclass(frozen=True, slots=True)
class Guidance:
    description: str
    source: GuidanceSource
    knowledge_reference_ids: tuple[str, ...]
    claim_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        safe_text(self.description, "guidance")
        if not isinstance(self.source, GuidanceSource):
            raise TypeError("guidance source must be closed")
        _ids(self.knowledge_reference_ids, "knowledge_reference_ids")
        _ids(self.claim_ids, "claim_ids")
        if not self.claim_ids or (self.source is GuidanceSource.SOP_BACKED and not self.knowledge_reference_ids) or (self.source is GuidanceSource.MODEL_SUGGESTED and self.knowledge_reference_ids):
            rule, path = (("PRESENTATION_CLAIMS_REQUIRED", "claim_ids") if not self.claim_ids else
                ("KNOWLEDGE_GUIDANCE_REFS_REQUIRED", "knowledge_reference_ids") if self.source is GuidanceSource.SOP_BACKED else
                ("MODEL_GUIDANCE_KNOWLEDGE_FORBIDDEN", "knowledge_reference_ids"))
            raise LocalContractViolation("guidance authority or claim coverage invalid", rule, "guidance[]." + path)


@dataclass(frozen=True, slots=True)
class GenerationInput:
    try_identity: LogicalTryIdentity
    operation_id: str
    evidence_snapshot_id: str
    evidence_revision_id: str
    knowledge_snapshot_id: str
    knowledge_resolution: RetrievalResolution
    pin: GenerationPin
    evidence_projection: str
    knowledge_projection: str
    degraded_authorization_reference: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.try_identity, LogicalTryIdentity) or not isinstance(self.pin, GenerationPin):
            raise TypeError("input needs canonical A-side Try identity and exact pin")
        if not isinstance(self.knowledge_resolution, RetrievalResolution):
            raise TypeError("input requires canonical Candidate-C typed resolution")
        for name in ("operation_id", "evidence_snapshot_id", "evidence_revision_id", "knowledge_snapshot_id"):
            safe_text(getattr(self, name), name, 160, identifier=True)
        for name in ("evidence_projection", "knowledge_projection"):
            safe_text(getattr(self, name), name, 32768)
        if self.degraded_authorization_reference is not None:
            safe_text(self.degraded_authorization_reference, "degraded_authorization_reference", 160, identifier=True)


@dataclass(frozen=True, slots=True)
class ValidationFact:
    stage: str
    contract_version: str
    commitment: str

    def __post_init__(self) -> None:
        safe_text(self.stage, "validation stage", 160, identifier=True)
        safe_text(self.contract_version, "validation contract version", 160, identifier=True)
        if not isinstance(self.commitment, str) or not _HASH.fullmatch(self.commitment):
            raise ValueError("validation fact requires commitment")


@dataclass(frozen=True, slots=True)
class InvocationMetadata:
    """Bounded, non-secret accounting facts; no provider payload or SDK object."""

    invocation_count: int
    input_tokens: int
    output_tokens: int
    total_tokens: int
    duration_ms: int

    def __post_init__(self) -> None:
        limits = {
            "invocation_count": (1, 1),
            "input_tokens": (0, 1_000_000),
            "output_tokens": (0, 1_000_000),
            "total_tokens": (0, 2_000_000),
            "duration_ms": (0, 600_000),
        }
        for name, (minimum, maximum) in limits.items():
            value = getattr(self, name)
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{name} must be bounded invocation metadata")
        if self.total_tokens < self.input_tokens + self.output_tokens:
            raise ValueError("total token accounting is contradictory")


@dataclass(frozen=True, slots=True)
class ParserFailureEvidence:
    """Sanitized facts only, after provider metadata passed validation."""
    code: str
    response_sha256: str | None
    usage: InvocationMetadata
    rule_code: str | None = None
    field_path: str | None = None

    def __post_init__(self) -> None:
        if self.rule_code is not None or self.field_path is not None:
            validate_local_rule(self.rule_code, self.field_path)
        if self.code not in {"JSON_SYNTAX", "DUPLICATE_FIELDS", "OBJECT_FIELDS",
                             "UNSUPPORTED_SCALAR", "FORBIDDEN_CONTEXT", "SCHEMA_MISMATCH",
                             "BOUNDS", "CONTRACT_VALUE"}:
            raise ValueError("closed parser failure code required")
        if self.response_sha256 is not None and (not isinstance(self.response_sha256, str) or not _HASH.fullmatch(self.response_sha256)):
            raise ValueError("response commitment invalid")
        if not isinstance(self.usage, InvocationMetadata):
            raise TypeError("validated invocation metadata required")


VALIDATION_RULE_FIELDS = {
    "OBSERVED_FACT_CANONICAL_TEXT": frozenset({"claims[].text"}),
    "SUMMARY_COVERAGE": frozenset({"summary"}),
    "SEVERITY_COVERAGE": frozenset({"severity_assessment"}),
    "HYPOTHESIS_STATEMENT_COVERAGE": frozenset({"hypotheses[].statement"}),
    "HYPOTHESIS_REASONING_COVERAGE": frozenset({"hypotheses[].reasoning_summary"}),
    "GUIDANCE_TEXT_COVERAGE": frozenset({"guidance[].description"}),
    "FACTUAL_PRESENTATION_CLAIM_CATEGORY": frozenset({"summary_claim_ids", "severity_claim_ids"}),
    "HYPOTHESIS_CLAIM_CATEGORY": frozenset({"hypotheses[].claim_ids"}),
    "HYPOTHESIS_SUPPORT_COVERAGE": frozenset({"hypotheses[].supporting_evidence_ids"}),
    "HYPOTHESIS_CONTRADICTION_COVERAGE": frozenset({"hypotheses[].contradicting_evidence_ids"}),
    "INFERENCE_EVIDENCE_CONFLICT": frozenset({"claims[].contradicting_evidence_ids"}),
    "UNSUPPORTED_CERTAINTY": frozenset({"claims[].text"}),
    "IDENTIFIED_CONTRACT_VERSION": frozenset({"diagnostic_conclusion"}),
    "MOST_SUPPORTED_INFERENCE_REQUIRED": frozenset({"diagnostic_conclusion"}),
    "MOST_SUPPORTED_TOP_LOW": frozenset({"hypotheses[].evidential_support"}),
    "MOST_SUPPORTED_TIED_TOP": frozenset({"hypotheses[].evidential_support"}),
    "MOST_SUPPORTED_TOP_NOT_STRONGEST": frozenset({"hypotheses[].evidential_support"}),
}


def validate_validation_rule(rule_code, field_path):
    if (type(rule_code) is not str or type(field_path) is not str
            or field_path not in VALIDATION_RULE_FIELDS.get(rule_code, ())):
        raise ValueError("closed validation rule/path required")


@dataclass(frozen=True, slots=True)
class ValidationFailureEvidence:
    """Local guard metadata and validated response scalars, never rejected values."""
    rule_code: str | None
    field_path: str | None
    response_sha256: str | None
    usage: InvocationMetadata | None

    def __post_init__(self):
        if self.rule_code is not None or self.field_path is not None:
            validate_validation_rule(self.rule_code, self.field_path)
        if self.response_sha256 is not None and (type(self.response_sha256) is not str
                or not _HASH.fullmatch(self.response_sha256)):
            raise ValueError("response commitment invalid")
        if self.usage is not None and not isinstance(self.usage, InvocationMetadata):
            raise TypeError("validated invocation metadata required")


SAFE_PROVIDER_FIELD_PATHS = frozenset({
    "generation_config.response_json_schema", "generation_config.response_schema",
    "generation_config.response_mime_type", "generation_config.max_output_tokens",
    "generation_config.thinking_config", "generation_config.thinking_config.thinking_level",
    "tools", "model", "contents",
})
SAFE_PROVIDER_ERROR_REASONS = frozenset({
    "INVALID_ARGUMENT", "INVALID_JSON_SCHEMA", "SCHEMA_TOO_COMPLEX",
    "UNSUPPORTED_SCHEMA", "INVALID_GENERATION_CONFIG", "MODEL_NOT_FOUND", "API_KEY_INVALID",
})
_PROVIDER_SCHEMA_PATH_WORDS = frozenset({
    "properties", "items", "anyOf", "type", "enum", "required", "additionalProperties",
    "minItems", "maxItems", "minimum", "schema_identity", "schema_version", "contract_version",
    "summary", "summary_claim_ids", "severity_assessment", "severity_claim_ids",
    "diagnostic_conclusion", "hypotheses", "remediation", "prevention", "limitations",
    "evidence_completeness", "knowledge_gap", "evidence_references", "knowledge_references", "claims",
}) | frozenset(name for cls in (EvidenceReference, KnowledgeReference, Claim, Hypothesis, Guidance)
              for name in cls.__dataclass_fields__)


def normalized_provider_field_path(value: object) -> str | None:
    """Only bounded paths composed of public config/schema vocabulary survive."""
    if type(value) is not str or len(value) > 256 or not re.fullmatch(r"[A-Za-z0-9_.\[\]]+", value):
        return None
    value = re.sub(r"\[([A-Za-z0-9_]+)\]", r".\1", value)
    aliases = {"generationConfig": "generation_config", "responseJsonSchema": "response_json_schema",
        "responseSchema": "response_schema", "responseMimeType": "response_mime_type",
        "maxOutputTokens": "max_output_tokens", "thinkingConfig": "thinking_config",
        "thinkingLevel": "thinking_level", "max_items": "maxItems", "min_items": "minItems",
        "any_of": "anyOf", "additional_properties": "additionalProperties"}
    parts = [aliases.get(p, p) for p in value.split(".")]
    if not 1 <= len(parts) <= 24 or any(not p for p in parts):
        return None
    value = ".".join(parts)
    if len(value) > 256:
        return None
    if value in SAFE_PROVIDER_FIELD_PATHS:
        return value
    if len(parts) < 3 or ".".join(parts[:2]) not in {
            "generation_config.response_json_schema", "generation_config.response_schema"}:
        return None
    if any(p not in _PROVIDER_SCHEMA_PATH_WORDS and not (p.isascii() and p.isdigit()
            and str(int(p)) == p and int(p) <= 63) for p in parts[2:]):
        return None
    return value


@dataclass(frozen=True, slots=True)
class ProviderBoundaryEvidence:
    """Closed scalar observations, never an exception/message/body container."""
    operation: str
    stage: str
    http_status: int | None
    google_status: str | None
    exception_class: str
    response_model_identity: str
    response_received: str
    http_delivery: str
    field_violations: tuple[str, ...] | None = None
    error_reason: str | None = None

    def __post_init__(self) -> None:
        if self.field_violations is not None and (
                type(self.field_violations) is not tuple or not 1 <= len(self.field_violations) <= 8
                or len(set(self.field_violations)) != len(self.field_violations)
                or any(type(v) is not str or normalized_provider_field_path(v) != v for v in self.field_violations)):
            raise ValueError("closed provider field paths required")
        if self.error_reason is not None and self.error_reason not in SAFE_PROVIDER_ERROR_REASONS:
            raise ValueError("closed provider error reason required")
        if self.operation not in {"COUNT_TOKENS", "GENERATE_CONTENT"}:
            raise ValueError("closed provider operation required")
        if self.stage not in {"REQUEST_VALIDATION", "CLIENT_INITIALIZATION", "SDK_CALL", "RESPONSE_VALIDATION"}:
            raise ValueError("closed boundary stage required")
        if self.http_status is not None and (type(self.http_status) is not int or not 100 <= self.http_status <= 599):
            raise ValueError("observed HTTP status invalid")
        if self.google_status not in {None, "OK", "CANCELLED", "UNKNOWN", "INVALID_ARGUMENT", "DEADLINE_EXCEEDED",
            "NOT_FOUND", "ALREADY_EXISTS", "PERMISSION_DENIED", "RESOURCE_EXHAUSTED", "FAILED_PRECONDITION",
            "ABORTED", "OUT_OF_RANGE", "UNIMPLEMENTED", "INTERNAL", "UNAVAILABLE", "DATA_LOSS", "UNAUTHENTICATED"}:
            raise ValueError("closed Google status required")
        if self.exception_class not in {"NONE", "SDK_CLIENT_ERROR", "SDK_SERVER_ERROR", "SDK_API_ERROR",
            "SDK_VALIDATION_ERROR", "VALUE_ERROR", "TIMEOUT", "TRANSPORT_ERROR", "UNKNOWN_ERROR"}:
            raise ValueError("closed exception classification required")
        if self.response_model_identity not in {"MISSING", "UNKNOWN", "MISMATCH", "MATCHED"}:
            raise ValueError("closed response model observation required")
        if self.response_received not in {"YES", "NO", "UNKNOWN"} or self.http_delivery not in {
            "CONFIRMED_RESPONSE", "NOT_DISPATCHED", "UNKNOWN"}:
            raise ValueError("closed response/delivery observation required")
        if ((self.http_status is not None or self.http_delivery == "CONFIRMED_RESPONSE")
                and (self.response_received != "YES" or self.http_delivery != "CONFIRMED_RESPONSE")):
            raise ValueError("HTTP observation contradicts response evidence")
        if self.http_delivery == "NOT_DISPATCHED" and self.response_received != "NO":
            raise ValueError("pre-dispatch evidence contradicts response")


@dataclass(frozen=True, slots=True)
class GenerationFailure:
    try_identity: LogicalTryIdentity
    operation_id: str
    failure_class: FailureClass
    retry_safety: RetrySafety
    safe_detail: str
    subject_input_commitment: str | None = None
    same_try_eligible: bool = False
    parser_evidence: ParserFailureEvidence | None = None
    boundary_evidence: ProviderBoundaryEvidence | None = None
    validation_evidence: ValidationFailureEvidence | None = None

    def __post_init__(self) -> None:
        if self.validation_evidence is not None:
            if not isinstance(self.validation_evidence, ValidationFailureEvidence):
                raise TypeError("typed validation evidence required")
            if self.validation_evidence.rule_code is not None and self.failure_class is not FailureClass.GROUNDING:
                raise ValueError("grounding rule must describe a grounding failure")
        if self.boundary_evidence is not None and not isinstance(self.boundary_evidence, ProviderBoundaryEvidence):
            raise TypeError("typed sanitized boundary evidence required")
        if self.parser_evidence is not None and not isinstance(self.parser_evidence, ParserFailureEvidence):
            raise TypeError("typed sanitized parser evidence required")
        if not isinstance(self.try_identity, LogicalTryIdentity):
            raise TypeError("canonical Try identity required")
        safe_text(self.operation_id, "operation_id", 160, identifier=True)
        if not isinstance(self.failure_class, FailureClass) or not isinstance(self.retry_safety, RetrySafety):
            raise TypeError("failure class and retry safety are independent closed enums")
        safe_text(self.safe_detail, "failure detail", 256)
        if (self.subject_input_commitment is not None
            and (not isinstance(self.subject_input_commitment, str)
                 or not _HASH.fullmatch(self.subject_input_commitment))):
            raise ValueError("failure subject input commitment is invalid")
        if type(self.same_try_eligible) is not bool:
            raise TypeError("Same-Try eligibility must be an explicit boolean fact")
        if self.same_try_eligible and (
            self.retry_safety is not RetrySafety.RETRYABLE
            or self.subject_input_commitment is None
        ):
            raise ValueError("Same-Try eligibility requires retryable committed input")
        if self.failure_class in {FailureClass.IDENTITY_CONTRADICTION, FailureClass.LOCAL_INTEGRITY} and self.retry_safety is not RetrySafety.REPAIR_REQUIRED:
            raise ValueError("identity or integrity contradiction needs repair")
        if self.retry_safety is RetrySafety.RETRYABLE and self.failure_class not in {FailureClass.PROVIDER_TIMEOUT, FailureClass.PROVIDER_UNAVAILABLE, FailureClass.PROVIDER_QUOTA, FailureClass.MALFORMED_PROVIDER_OUTPUT, FailureClass.STRUCTURED_PARSE}:
            raise ValueError("failure class is not explicitly regeneration-safe")


@dataclass(frozen=True, slots=True)
class RecoveryFact:
    validated_result_id: str
    try_identity: LogicalTryIdentity
    operation_id: str
    semantic_commitment: str
    evidence_snapshot_id: str
    evidence_revision_id: str
    knowledge_snapshot_id: str
    pin: GenerationPin
    complete_and_resolvable: bool

    def __post_init__(self) -> None:
        if self.validated_result_id != validated_result_id(self.semantic_commitment):
            raise ValueError("recovery identity contradicts commitment")
        if not isinstance(self.try_identity, LogicalTryIdentity) or not isinstance(self.pin, GenerationPin) or type(self.complete_and_resolvable) is not bool:
            raise TypeError("recovery fact type invalid")
        for name in ("operation_id", "evidence_snapshot_id", "evidence_revision_id", "knowledge_snapshot_id"):
            safe_text(getattr(self, name), name, 160, identifier=True)


@dataclass(frozen=True, slots=True)
class ResultContent:
    input: GenerationInput
    contract_version: str
    summary: str
    summary_claim_ids: tuple[str, ...]
    severity_assessment: str
    severity_claim_ids: tuple[str, ...]
    diagnostic_conclusion: DiagnosticConclusion
    hypotheses: tuple[Hypothesis, ...]
    remediation: tuple[Guidance, ...]
    prevention: tuple[Guidance, ...]
    limitations: tuple[str, ...]
    evidence_completeness: EvidenceCompleteness
    knowledge_gap: bool
    evidence_references: tuple[EvidenceReference, ...]
    knowledge_references: tuple[KnowledgeReference, ...]
    claims: tuple[Claim, ...]
    validation_facts: tuple[ValidationFact, ...]
    invocation_metadata: InvocationMetadata
    causal_proofs: tuple[CausalSupportProof, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.input, GenerationInput):
            raise TypeError("result input invalid")
        if self.contract_version not in {"1", "2"}:
            raise ValueError("unsupported result contract version")
        if not isinstance(self.invocation_metadata, InvocationMetadata):
            raise TypeError("result needs bounded sanitized invocation metadata")
        safe_text(self.contract_version, "contract_version", 160, identifier=True)
        for name in ("summary", "severity_assessment"):
            safe_text(getattr(self, name), name)
        if not isinstance(self.diagnostic_conclusion, DiagnosticConclusion) or not isinstance(self.evidence_completeness, EvidenceCompleteness) or type(self.knowledge_gap) is not bool:
            raise TypeError("result conclusion/completeness invalid")
        for name, kind in (("hypotheses", Hypothesis), ("remediation", Guidance), ("prevention", Guidance), ("evidence_references", EvidenceReference), ("knowledge_references", KnowledgeReference), ("claims", Claim), ("validation_facts", ValidationFact)):
            _tuple(getattr(self, name), kind, name)
        _tuple(self.causal_proofs, CausalSupportProof, "causal_proofs")
        if self.contract_version == "1" and (
            self.causal_proofs or any(item.causal_assertion is not None for item in self.claims)
        ):
            raise ValueError("legacy result contract cannot carry causal semantics")
        if not self.hypotheses or tuple(h.rank for h in self.hypotheses) != tuple(range(1, len(self.hypotheses) + 1)) or not self.validation_facts:
            if not self.hypotheses or tuple(h.rank for h in self.hypotheses) != tuple(range(1, len(self.hypotheses) + 1)):
                raise LocalContractViolation("ranked hypotheses and validation facts required",
                    "HYPOTHESES_REQUIRED" if not self.hypotheses else "HYPOTHESIS_RANK_SEQUENCE",
                    "hypotheses" if not self.hypotheses else "hypotheses[].rank")
            raise ValueError("ranked hypotheses and validation facts required")
        _tuple(self.limitations, str, "limitations")
        for value in self.limitations:
            safe_text(value, "limitation")
        for name in ("evidence_references", "knowledge_references", "claims"):
            values = getattr(self, name)
            if len({item.reference_id if name != "claims" else item.claim_id for item in values}) != len(values):
                raise LocalContractViolation(f"{name} identities must be unique", "DUPLICATE_RESULT_IDS", name)
        evidence = {item.reference_id for item in self.evidence_references}
        knowledge = {item.reference_id for item in self.knowledge_references}
        claims = {item.claim_id for item in self.claims}
        claim_by_id = {item.claim_id: item for item in self.claims}
        proof_ids: set[str] = set()
        proof_inference_ids: set[str] = set()
        for proof in self.causal_proofs:
            inference = claim_by_id.get(proof.inference_claim_id)
            if proof.proof_id in proof_ids or proof.inference_claim_id in proof_inference_ids:
                raise ValueError("causal proof identity or inference must be unique")
            proof_ids.add(proof.proof_id)
            proof_inference_ids.add(proof.inference_claim_id)
            if (inference is None or inference.category is not ClaimCategory.ANALYTICAL_INFERENCE
                    or inference.causal_assertion is None
                    or proof.evidence_snapshot_id != self.input.evidence_snapshot_id
                    or proof.supporting_observed_claim_ids != (
                        inference.causal_assertion.cause_claim_ids + inference.causal_assertion.effect_claim_ids
                    )):
                raise ValueError("causal proof does not resolve to one local assertion")
        for claim in self.claims:
            assertion = claim.causal_assertion
            if assertion is None:
                continue
            for claim_id in assertion.cause_claim_ids + assertion.effect_claim_ids:
                observed = claim_by_id.get(claim_id)
                if observed is None or observed.category is not ClaimCategory.OBSERVED_FACT:
                    raise ValueError("causal endpoints must resolve to local Observed Facts")
        for name in ("summary_claim_ids", "severity_claim_ids"):
            if not set(_ids(getattr(self, name), name)) <= claims:
                raise LocalContractViolation(f"{name} must reference typed result claims", "REFERENCE_UNRESOLVED", name)
        if any(item.evidence_snapshot_id != self.input.evidence_snapshot_id for item in self.evidence_references) or any(item.knowledge_snapshot_id != self.input.knowledge_snapshot_id for item in self.knowledge_references):
            path = "evidence_references" if any(item.evidence_snapshot_id != self.input.evidence_snapshot_id for item in self.evidence_references) else "knowledge_references"
            raise LocalContractViolation("reference Snapshot lineage mismatch", "SNAPSHOT_LINEAGE_MISMATCH", path)
        for item in (*self.claims, *self.hypotheses):
            if not set(item.supporting_evidence_ids + item.contradicting_evidence_ids) <= evidence or not set(item.knowledge_reference_ids) <= knowledge:
                raise LocalContractViolation("unresolved claim or hypothesis reference", "REFERENCE_UNRESOLVED", "claims[]" if isinstance(item, Claim) else "hypotheses[]")
        for item in (*self.hypotheses, *self.remediation, *self.prevention):
            if not set(item.claim_ids) <= claims:
                raise LocalContractViolation("unresolved presentation claim coverage", "REFERENCE_UNRESOLVED", "hypotheses[].claim_ids" if isinstance(item, Hypothesis) else "guidance[].claim_ids")
        if self.knowledge_gap and any(item.source is GuidanceSource.SOP_BACKED for item in (*self.remediation, *self.prevention)):
            raise LocalContractViolation("knowledge gap cannot have SOP-backed guidance", "KNOWLEDGE_GAP_SOP_FORBIDDEN", "guidance[].source")


@dataclass(frozen=True, slots=True)
class ValidatedGenerationResult:
    validated_result_id: str
    semantic_commitment: str
    content: ResultContent

    def __post_init__(self) -> None:
        if not isinstance(self.content, ResultContent):
            raise TypeError("result content invalid")
        expected = semantic_commitment(self.content)
        if self.semantic_commitment != expected or self.validated_result_id != validated_result_id(expected):
            raise ValueError("result identity contradicts immutable semantic content")

    @classmethod
    def from_content(cls, content: ResultContent) -> "ValidatedGenerationResult":
        commitment = semantic_commitment(content)
        return cls(validated_result_id(commitment), commitment, content)
