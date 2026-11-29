"""Typed synthetic SDK details only; no provider, host authority or raw error retention."""
from dataclasses import asdict, replace
from hashlib import sha256
import json

import httpx
import pytest
from google.genai import errors

from llm_generation.contracts import ProviderBoundaryEvidence
from llm_generation.google_generation_adapter import _boundary
from llm_generation.identity import semantic_commitment
from llm_generation.sqlite_store import encode, decode, CandidateDStore
from llm_generation.service import ProviderInvocationError, ProviderFailureKind
from rca_persistence.contracts import AdmittedRetryDisposition
from test_llm_generation_boundary_evidence import sealed, SENTINEL
from test_llm_generation_phase2 import case
from test_llm_generation_service import environment


def sdk_error(details):
    return errors.ClientError(400,dict(error=dict(status='INVALID_ARGUMENT',message=SENTINEL,
        details=details)),httpx.Response(400,request=httpx.Request('POST','https://example.invalid/fixed')))


def structured_details():
    return [dict(**{'@type':'type.googleapis.com/google.rpc.BadRequest'},fieldViolations=[
        dict(field='generationConfig.responseJsonSchema.properties[hypotheses].items.properties[rank].minimum',description=SENTINEL),
        dict(field='generation_config.thinking_config.thinking_level',description=SENTINEL)]),
        dict(**{'@type':'type.googleapis.com/google.rpc.ErrorInfo'},reason='SCHEMA_TOO_COMPLEX',
             metadata=dict(secret=SENTINEL))]


def test_typed_field_paths_reason_without_messages_or_metadata():
    e=_boundary('GENERATE_CONTENT','SDK_CALL',exc=sdk_error(structured_details()))
    assert e.field_violations==('generation_config.response_json_schema.properties.hypotheses.items.properties.rank.minimum',
        'generation_config.thinking_config.thinking_level')
    assert e.error_reason=='SCHEMA_TOO_COMPLEX' and e.http_status==400
    assert SENTINEL not in json.dumps(asdict(e))
    assert decode(encode(e))==e


@pytest.mark.parametrize('details', [None,{},'raw',[],[None],
    [{'@type':'untrusted','fieldViolations':[{'field':'model'}]}],
    [{'@type':'type.googleapis.com/google.rpc.BadRequest','fieldViolations':[{'field':SENTINEL}]}],
    [{'@type':'type.googleapis.com/google.rpc.BadRequest','fieldViolations':[{'field':'generation_config.response_json_schema.properties.'+SENTINEL}]}],
    [{'@type':'type.googleapis.com/google.rpc.BadRequest','fieldViolations':[{'field':'contents[123456789]'}]}],
    [{'@type':'type.googleapis.com/google.rpc.ErrorInfo','reason':SENTINEL}],
    [{}]*17,
])
def test_unknown_malformed_or_sensitive_details_safe_unavailable(details):
    e=_boundary('GENERATE_CONTENT','SDK_CALL',exc=sdk_error(details))
    assert e.field_violations is e.error_reason is None
    assert e.http_status==400 and e.google_status=='INVALID_ARGUMENT'
    assert SENTINEL not in json.dumps(asdict(e))


@pytest.mark.parametrize('value',[(None,),('contents.secret',),('model','model'),('generationConfig.responseJsonSchema',),()])
def test_durable_path_tamper_rejected(value):
    e=_boundary('GENERATE_CONTENT','SDK_CALL')
    with pytest.raises((TypeError,ValueError)):replace(e,field_violations=value)


def test_v1_boundary_bytes_and_digest_stay_exact_when_fields_absent():
    e=ProviderBoundaryEvidence('GENERATE_CONTENT','SDK_CALL',400,'INVALID_ARGUMENT',
        'SDK_CLIENT_ERROR','UNKNOWN','YES','CONFIRMED_RESPONSE')
    old={k:v for k,v in asdict(e).items() if k not in ('field_violations','error_reason')}
    wire={'type':'ProviderBoundaryEvidence','fields':old}
    assert encode(e)==wire and decode(wire)==e
    expected=sha256(('spec015-result-v1\n'+json.dumps(old,ensure_ascii=False,sort_keys=True,separators=(',',':'))).encode()).hexdigest()
    assert semantic_commitment(e)==expected


def test_failure_persistence_and_replay_preserve_diagnostics_and_no_retry(case,tmp_path):
    e=_boundary('GENERATE_CONTENT','SDK_CALL',exc=sdk_error(structured_details()))
    service,p,grant,resources=environment(case,tmp_path)
    def fail(request):
        p.calls.append(request)
        raise ProviderInvocationError(ProviderFailureKind.CAPABILITY,request_sent=True,boundary_evidence=e)
    p.invoke_once=fail
    receipt=service.execute(case.content.input,case.config,grant,resources)
    assert receipt.failure.boundary_evidence==e
    assert receipt.failure.retry_safety is AdmittedRetryDisposition.NON_RETRYABLE
    assert not receipt.failure.same_try_eligible
    reopened=CandidateDStore(service.store.path,resource_config_path=service.store.resource_config_path)
    assert reopened.failures_for_try(case.content.input.try_identity).value[-1]==receipt.failure
    before=service.store.path.read_bytes()
    replay=service.execute(case.content.input,case.config,grant,resources)
    assert replay.physical_invocations==0 and len(p.calls)==1
    assert before==service.store.path.read_bytes() and SENTINEL.encode() not in before


def test_audit_256_to_259_path_cannot_mask_original_sdk_http_400(case,tmp_path):
    from llm_generation.contracts import normalized_provider_field_path,FailureClass
    from llm_generation.google_generation_adapter import GoogleGenerationAdapter
    from test_llm_generation_google_adapter import capability35,Mock35Models
    from types import SimpleNamespace
    path='generationConfig.responseJsonSchema.'+'additionalProperties.'*10+'properties'
    assert len(path)==256
    assert len(path.replace('generationConfig','generation_config').replace('responseJsonSchema','response_json_schema'))==259
    assert normalized_provider_field_path(path) is None
    error=sdk_error([dict(**{'@type':'type.googleapis.com/google.rpc.BadRequest'},
        fieldViolations=[dict(field=path,description=SENTINEL)])])
    service,_,grant,resources=environment(case,tmp_path)
    # Use the native service's admitted legacy profile to test classification,
    # while the synthetic SDK raises the real pinned SDK ClientError type.
    models=Mock35Models(error=error)
    adapter=GoogleGenerationAdapter(capability35(),profile_version='3',client=SimpleNamespace(models=models))
    from test_llm_generation_google_adapter import request35
    with pytest.raises(ProviderInvocationError) as caught:
        adapter.invoke_once(request35())
    original=caught.value
    assert original.kind is ProviderFailureKind.CAPABILITY
    e=original.boundary_evidence
    assert (e.http_status,e.google_status)==(400,'INVALID_ARGUMENT') and e.field_violations is None
    def fail(request):
        raise ProviderInvocationError(original.kind,request_sent=True,boundary_evidence=e)
    service.provider.invoke_once=fail
    receipt=service.execute(case.content.input,case.config,grant,resources)
    assert receipt.failure.failure_class is FailureClass.CAPABILITY_MISMATCH
    assert receipt.failure.retry_safety is AdmittedRetryDisposition.NON_RETRYABLE
    assert not receipt.failure.same_try_eligible
    assert receipt.failure.boundary_evidence==e
    assert SENTINEL.encode() not in service.store.path.read_bytes()
