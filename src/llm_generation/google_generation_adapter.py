"""Versioned Gemini boundaries; SDK and credentials never enter D contracts."""

from __future__ import annotations

import os
from dataclasses import replace
from importlib.metadata import PackageNotFoundError, version
from time import monotonic
from typing import Any

from .contracts import (InvocationMetadata, ProviderBoundaryEvidence,
                        SAFE_PROVIDER_ERROR_REASONS, normalized_provider_field_path)
from .service import (
    ProviderCapability, ProviderFailureKind, ProviderInvocationError,
    ProviderRequest, ProviderResponse,
)


APPROVED_PROVIDER = "google"
APPROVED_MODEL = "gemini-2.5-flash"
GEMINI35_MODEL = "gemini-3.5-flash-lite"
GEMINI35_PROFILE = "demo-google-gemini35-flash-lite-generation-profile-v1"
GEMINI35_PROFILE_VERSION = "1"
GEMINI35_STRUCTURED_PROFILE_VERSION = "2"
GEMINI35_WIRE_PROFILE_VERSION = "3"
GEMINI35_CONTRACT_PROFILE_VERSION = "4"
GEMINI35_GROUNDING_PROFILE_VERSION = "5"
GEMINI35_CLAIMS_PROFILE_VERSION = "6"
GEMINI35_KNOWLEDGE_CATALOG_PROFILE_VERSION = "7"
GEMINI35_SDK = "2.25.0"


def _attribute(value: Any, name: str) -> Any:
    try:
        return getattr(value, name, None)
    except Exception:
        return None


def _model_observation(response: Any, expected: str) -> str:
    if response is None:
        return "UNKNOWN"
    try:
        value = getattr(response, "model_version", None)
    except Exception:
        return "UNKNOWN"
    if value is None:
        return "MISSING"
    if type(value) is not str or not value.strip():
        return "UNKNOWN"
    return "MATCHED" if value == expected else "MISMATCH"


def _field_diagnostics(exc):
    """Read typed SDK error details only; never parse messages/descriptions."""
    from google.genai import errors
    if not isinstance(exc, errors.APIError):
        return None, None
    raw = _attribute(exc, "details")
    if type(raw) is not dict:
        return None, None
    error = raw.get("error", raw)
    if type(error) is not dict:
        return None, None
    details = error.get("details")
    if type(details) is not list or len(details) > 16:
        return None, None
    paths, reasons = set(), set()
    for item in details:
        if type(item) is not dict:
            continue
        if item.get("@type") == "type.googleapis.com/google.rpc.BadRequest":
            violations = item.get("fieldViolations")
            if type(violations) is not list or len(violations) > 16:
                continue
            for violation in violations:
                if type(violation) is dict:
                    path = normalized_provider_field_path(violation.get("field"))
                    if path is not None:
                        paths.add(path)
        elif item.get("@type") == "type.googleapis.com/google.rpc.ErrorInfo":
            reason = item.get("reason")
            if type(reason) is str and reason in SAFE_PROVIDER_ERROR_REASONS:
                reasons.add(reason)
    return (tuple(sorted(paths)) if 1 <= len(paths) <= 8 else None,
            next(iter(reasons)) if len(reasons) == 1 else None)


def _boundary(operation: str, stage: str, *, exc: Exception | None = None,
              response: Any = None, model: str = "UNKNOWN") -> ProviderBoundaryEvidence:
    """Observe fixed scalar facts only. A sent-counter is not delivery proof."""
    import httpx
    from google.genai import errors, types
    from pydantic import ValidationError
    classification = "NONE"
    if exc is not None:
        classification = next((label for kind, label in (
            (errors.ClientError, "SDK_CLIENT_ERROR"), (errors.ServerError, "SDK_SERVER_ERROR"),
            (errors.APIError, "SDK_API_ERROR"), (ValidationError, "SDK_VALIDATION_ERROR"),
            ((httpx.TimeoutException, TimeoutError), "TIMEOUT"),
            (httpx.TransportError, "TRANSPORT_ERROR"), (ValueError, "VALUE_ERROR"),
        ) if isinstance(exc, kind)), "UNKNOWN_ERROR")
    transport_response = response if isinstance(response, httpx.Response) else _attribute(exc, "response")
    status = transport_response.status_code if isinstance(transport_response, httpx.Response) else None
    if type(status) is not int or not 100 <= status <= 599:
        status = None
    google_status = _attribute(exc, "status") if isinstance(exc, errors.APIError) else None
    if type(google_status) is not str or google_status not in {"OK", "CANCELLED", "UNKNOWN", "INVALID_ARGUMENT", "DEADLINE_EXCEEDED",
        "NOT_FOUND", "ALREADY_EXISTS", "PERMISSION_DENIED", "RESOURCE_EXHAUSTED", "FAILED_PRECONDITION",
        "ABORTED", "OUT_OF_RANGE", "UNIMPLEMENTED", "INTERNAL", "UNAVAILABLE", "DATA_LOSS", "UNAUTHENTICATED"}:
        google_status = None
    sdk_http = _attribute(response, "sdk_http_response")
    confirmed = status is not None or isinstance(sdk_http, types.HttpResponse)
    local = stage in ("REQUEST_VALIDATION", "CLIENT_INITIALIZATION")
    received = "YES" if confirmed or response is not None else ("NO" if local else "UNKNOWN")
    delivery = "CONFIRMED_RESPONSE" if confirmed else ("NOT_DISPATCHED" if local else "UNKNOWN")
    paths, reason = _field_diagnostics(exc)
    return ProviderBoundaryEvidence(operation, stage, status, google_status, classification,
                                    model, received, delivery, paths, reason)


def create_google_generation_client(
    timeout_seconds: int, *, api_version: str | None = None,
) -> Any:
    """Use one named environment credential; never select or rotate keys."""
    if (type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 600
            or api_version not in (None, "v1beta")):
        raise ProviderInvocationError(ProviderFailureKind.CAPABILITY)
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise ProviderInvocationError(ProviderFailureKind.UNAVAILABLE)
    try:
        from google import genai
        from google.genai import client as genai_client, types
        options = {
            "timeout": timeout_seconds * 1000,
            "retry_options": types.HttpRetryOptions(attempts=1),
        }
        if api_version is not None:
            options["api_version"] = api_version
            # Pinned SDK CountTokensResponse discards modelVersion. Observe it
            # through the supported HTTPX response hook BEFORE SDK conversion.
            # No body/prompt/credential is retained, logged, or attached to D.
            def observe_count_identity(response):
                if (response.request.method != "POST"
                        or response.request.url.path !=
                            "/v1beta/models/" + GEMINI35_MODEL + ":countTokens"
                        or not response.is_success):
                    return
                try:
                    import json
                    def unique_fields(pairs):
                        value = {}
                        for key, item in pairs:
                            if key in value:
                                raise ValueError("ambiguous Counting response")
                            value[key] = item
                        return value
                    value = json.loads(response.read(), object_pairs_hook=unique_fields)
                    if type(value) is not dict:
                        raise ValueError("invalid Counting response")
                except (ValueError, TypeError):
                    raise ProviderInvocationError(ProviderFailureKind.MALFORMED,
                        request_sent=True, boundary_evidence=_boundary("COUNT_TOKENS", "RESPONSE_VALIDATION",
                            response=response)) from None
                for key in ("modelVersion", "model_version"):
                    identity = value.get(key)
                    if identity is not None and (type(identity) is not str
                                                  or identity != GEMINI35_MODEL):
                        raise ProviderInvocationError(ProviderFailureKind.CAPABILITY,
                            request_sent=True, boundary_evidence=_boundary("COUNT_TOKENS", "RESPONSE_VALIDATION",
                                response=response, model="MISMATCH" if type(identity) is str and identity.strip()
                                else "UNKNOWN")) from None
            options["client_args"] = {"event_hooks": {"response": [observe_count_identity]}}
        return genai.Client(
            api_key=api_key,
            debug_config=genai_client.DebugConfig(
                client_mode=None,
                replays_directory=None,
                replay_id=None,
            ),
            http_options=types.HttpOptions(**options),
        )
    except Exception as exc:
        raise ProviderInvocationError(ProviderFailureKind.UNAVAILABLE,
            boundary_evidence=_boundary("GENERATE_CONTENT", "CLIENT_INITIALIZATION", exc=exc)) from None


def _provider_kind(exc: Exception) -> ProviderFailureKind:
    """Classify only SDK status and exception type, never message/details."""
    code = getattr(exc, "code", None)
    status = getattr(exc, "status", None)
    if type(code) is int:
        if code in (408, 504):
            return ProviderFailureKind.TIMEOUT
        if code == 429:
            return (ProviderFailureKind.QUOTA if status == "RESOURCE_EXHAUSTED"
                    else ProviderFailureKind.RATE)
        if code == 507:
            return ProviderFailureKind.RESOURCE
        if code in (400, 401, 403, 404, 422):
            return ProviderFailureKind.CAPABILITY
        if code in (500, 502, 503):
            return ProviderFailureKind.UNAVAILABLE
    if isinstance(exc, TimeoutError) or type(exc).__name__ in {
        "TimeoutException", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout",
    }:
        return ProviderFailureKind.TIMEOUT
    return ProviderFailureKind.UNAVAILABLE


class GoogleGenerationAdapter:
    """One count request and at most one generation request per execution."""

    def __init__(
        self, capability: ProviderCapability, *, client: Any = None,
        profile_version: str | None = None,
    ) -> None:
        if (not isinstance(capability, ProviderCapability)
            or capability.provider != APPROVED_PROVIDER
            or capability.model not in (APPROVED_MODEL, GEMINI35_MODEL)
            or capability.hidden_retries_disabled is not True):
            raise ValueError("approved Google generation capability required")
        self._gemini35 = capability.model == GEMINI35_MODEL
        if self._gemini35:
            if (capability.profile_id != GEMINI35_PROFILE
                    or profile_version not in (GEMINI35_PROFILE_VERSION, GEMINI35_STRUCTURED_PROFILE_VERSION, GEMINI35_WIRE_PROFILE_VERSION, GEMINI35_CONTRACT_PROFILE_VERSION, GEMINI35_GROUNDING_PROFILE_VERSION, GEMINI35_CLAIMS_PROFILE_VERSION, GEMINI35_KNOWLEDGE_CATALOG_PROFILE_VERSION)
                    or capability.schema_id != "spec015-rca-result-v1"
                    or capability.schema_version != "1"):
                raise ValueError("exact Gemini 3.5 profile/version/schema required")
            try:
                sdk = version("google-genai")
            except PackageNotFoundError:
                sdk = None
            if sdk != GEMINI35_SDK:
                raise ValueError("pinned Gemini 3.5 SDK required")
        elif capability.profile_id == GEMINI35_PROFILE:
            raise ValueError("Gemini 3.5 profile cannot select a legacy model")
        self.capability = capability
        self._claims_first = self._gemini35 and profile_version in (GEMINI35_CLAIMS_PROFILE_VERSION,GEMINI35_KNOWLEDGE_CATALOG_PROFILE_VERSION)
        self._structured_v1 = self._gemini35 and profile_version == GEMINI35_STRUCTURED_PROFILE_VERSION
        self._wire_v1 = self._gemini35 and profile_version in (GEMINI35_WIRE_PROFILE_VERSION, GEMINI35_CONTRACT_PROFILE_VERSION, GEMINI35_GROUNDING_PROFILE_VERSION)
        self._client = client
        self._timeout_seconds: int | None = None
        self.token_preflight_calls = 0
        self.generation_calls = 0

    def _client_for(self, timeout_seconds: int) -> Any:
        if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 600:
            raise ProviderInvocationError(ProviderFailureKind.CAPABILITY)
        if self._gemini35 and timeout_seconds != 30:
            raise ProviderInvocationError(ProviderFailureKind.CAPABILITY)
        if self._timeout_seconds is not None and timeout_seconds != self._timeout_seconds:
            raise ProviderInvocationError(ProviderFailureKind.CAPABILITY)
        if self._client is None:
            if self._gemini35:
                self._client = create_google_generation_client(
                    timeout_seconds, api_version="v1beta",
                )
            else:
                self._client = create_google_generation_client(timeout_seconds)
        self._timeout_seconds = timeout_seconds
        return self._client

    def input_token_upper_bound(self, prompt: str, timeout_seconds: int) -> int | None:
        try:
            client = self._client_for(timeout_seconds)
        except ProviderInvocationError as exc:
            # Relabel the operation without discarding already sanitized facts.
            evidence = (replace(exc.boundary_evidence, operation="COUNT_TOKENS")
                        if exc.boundary_evidence is not None else
                        ProviderBoundaryEvidence("COUNT_TOKENS", "CLIENT_INITIALIZATION",
                            None, None, "UNKNOWN_ERROR", "UNKNOWN", "UNKNOWN", "UNKNOWN"))
            raise ProviderInvocationError(exc.kind, request_sent=exc.request_sent,
                boundary_evidence=evidence) from None
        self.token_preflight_calls += 1
        try:
            response = client.models.count_tokens(model=self.capability.model, contents=prompt)
        except ProviderInvocationError:
            # Preserve the hook's sanitized, sent-attempt model-conflict result.
            raise
        except Exception as exc:
            raise ProviderInvocationError(_provider_kind(exc), request_sent=True,
                boundary_evidence=_boundary("COUNT_TOKENS", "SDK_CALL", exc=exc)) from None
        # Counting need not expose identity. When it does, never accept an
        # explicit conflict (and never infer a match from a missing field).
        if self._gemini35:
            try:
                model = getattr(response, "model_version", None)
            except Exception:
                raise ProviderInvocationError(ProviderFailureKind.CAPABILITY,
                    request_sent=True, boundary_evidence=_boundary("COUNT_TOKENS", "RESPONSE_VALIDATION",
                        response=response)) from None
            if model is not None and (type(model) is not str or model != self.capability.model):
                raise ProviderInvocationError(ProviderFailureKind.CAPABILITY,
                    request_sent=True, boundary_evidence=_boundary("COUNT_TOKENS", "RESPONSE_VALIDATION",
                        response=response, model=_model_observation(response, self.capability.model)))
        count = getattr(response, "total_tokens", None)
        if type(count) is not int or count < 1:
            raise ProviderInvocationError(ProviderFailureKind.MALFORMED,
                request_sent=True, boundary_evidence=_boundary("COUNT_TOKENS", "RESPONSE_VALIDATION",
                    response=response, model=_model_observation(response, self.capability.model)))
        return count

    def invoke_once(self, request: ProviderRequest) -> ProviderResponse:
        if (not isinstance(request, ProviderRequest)
            or request.provider != self.capability.provider
            or request.model != self.capability.model
            or request.profile_id != self.capability.profile_id
            or request.schema_id != self.capability.schema_id
            or request.schema_version != self.capability.schema_version
            or type(request.maximum_output_tokens) is not int
            or request.maximum_output_tokens < 1
            or type(request.maximum_output_bytes) is not int
            or request.maximum_output_bytes < 1):
            raise ProviderInvocationError(ProviderFailureKind.CAPABILITY,
                boundary_evidence=_boundary("GENERATE_CONTENT", "REQUEST_VALIDATION"))
        try:
            client = self._client_for(request.timeout_seconds)
        except ProviderInvocationError as exc:
            raise ProviderInvocationError(exc.kind, request_sent=exc.request_sent,
                boundary_evidence=exc.boundary_evidence or _boundary("GENERATE_CONTENT", "CLIENT_INITIALIZATION")) from None
        config = {
            "max_output_tokens": request.maximum_output_tokens,
            "response_mime_type": "application/json",
        }
        if self._gemini35:
            config.update({
                "thinking_config": {"thinking_level": "MINIMAL"},
                "automatic_function_calling": {"disable": True},
                "tools": [],
            })
            if self._claims_first:
                from .claims_first import wire_schema
                config["response_json_schema"] = wire_schema()
            elif self._structured_v1:
                from .schema import result_json_schema_v1
                config["response_json_schema"] = result_json_schema_v1()
            elif self._wire_v1:
                from .schema import demo_wire_json_schema_v1
                config["response_json_schema"] = demo_wire_json_schema_v1()
        else:
            config["candidate_count"] = 1
        self.generation_calls += 1
        started = monotonic()
        try:
            response = client.models.generate_content(
                model=self.capability.model,
                contents=request.prompt,
                config=config,
            )
        except Exception as exc:
            raise ProviderInvocationError(_provider_kind(exc), request_sent=True,
                boundary_evidence=_boundary("GENERATE_CONTENT", "SDK_CALL", exc=exc)) from None
        duration_ms = min(600_000, max(0, int((monotonic() - started) * 1000)))
        if self._gemini35:
            try:
                model = getattr(response, "model_version", None)
                candidates = getattr(response, "candidates", None)
                complete = (isinstance(candidates, (list, tuple))
                            and len(candidates) == 1
                            and getattr(candidates[0], "finish_reason", None) == "STOP")
            except Exception:
                model, complete = None, False
            # No prefix/alias inference: an unknown revision requires review.
            if type(model) is not str or model != GEMINI35_MODEL:
                raise ProviderInvocationError(ProviderFailureKind.CAPABILITY,
                    request_sent=True, boundary_evidence=_boundary("GENERATE_CONTENT", "RESPONSE_VALIDATION",
                        response=response, model=_model_observation(response, GEMINI35_MODEL)))
            if not complete:
                raise ProviderInvocationError(ProviderFailureKind.MALFORMED,
                    request_sent=True, boundary_evidence=_boundary("GENERATE_CONTENT", "RESPONSE_VALIDATION",
                        response=response, model="MATCHED"))
        observed = _boundary("GENERATE_CONTENT", "RESPONSE_VALIDATION", response=response,
            model=_model_observation(response, self.capability.model))
        usage = getattr(response, "usage_metadata", None)
        input_count = getattr(usage, "prompt_token_count", None)
        output_count = getattr(usage, "candidates_token_count", None)
        total_count = getattr(usage, "total_token_count", None)
        if (any(type(value) is not int or value < 0 for value in (
                input_count, output_count, total_count))
            or total_count < input_count + output_count):
            raise ProviderInvocationError(ProviderFailureKind.MALFORMED,
                                          request_sent=True, boundary_evidence=observed)
        if self._gemini35:
            thoughts = getattr(usage, "thoughts_token_count", None)
            tools = getattr(usage, "tool_use_prompt_token_count", None)
            if ((thoughts is not None and (type(thoughts) is not int or thoughts < 0
                    or total_count < input_count + output_count + thoughts))
                    or (tools is not None and (type(tools) is not int or tools != 0))):
                raise ProviderInvocationError(ProviderFailureKind.MALFORMED,
                                              request_sent=True, boundary_evidence=observed)
            # Account for ALL post-input tokens, including thinking, without
            # inventing a zero for an absent optional thoughts breakdown.
            output_count = total_count - input_count
            if output_count > request.maximum_output_tokens:
                raise ProviderInvocationError(ProviderFailureKind.BOUNDS,
                                              request_sent=True, boundary_evidence=observed)
        try:
            metadata = InvocationMetadata(1, input_count, output_count,
                                          total_count, duration_ms)
            output = response.text
        except Exception:
            raise ProviderInvocationError(ProviderFailureKind.MALFORMED,
                                          request_sent=True, boundary_evidence=observed) from None
        if not isinstance(output, str):
            raise ProviderInvocationError(ProviderFailureKind.MALFORMED,
                                          request_sent=True, boundary_evidence=observed)
        if len(output.encode("utf-8")) > request.maximum_output_bytes:
            raise ProviderInvocationError(ProviderFailureKind.BOUNDS,
                                          request_sent=True, boundary_evidence=observed)
        return ProviderResponse(output, metadata, observed)
