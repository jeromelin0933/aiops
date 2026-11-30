"""Claims-first contract, no transport, independent temporary stores only."""
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import json
import socket

import pytest

from llm_generation.config import load_generation_config
from llm_generation.contracts import InvocationMetadata, ValidationFact
from llm_generation.claims_first import wire_schema, IDENTITY
from llm_generation.schema import parse_structured_output, StructuredOutputError
from llm_generation.service import ProviderResponse, _grounding_reference_catalog
from llm_generation.validation import validate_generation_result, GenerationValidationError
from llm_generation.sqlite_store import CandidateDStore, encode, decode
from llm_generation.projection import project_artifact
from rca_persistence.contracts import GenerationProvenance
from test_llm_generation_phase2 import case
from test_llm_generation_service import environment

# Candidate path supplied by the test process, never a Native path override.
import os


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def denied(*args, **kwargs):
        raise AssertionError('physical network forbidden')
    monkeypatch.setattr(socket.socket,'connect',denied)
    monkeypatch.setattr(socket,'getaddrinfo',denied)


@pytest.fixture
def actual(case,tmp_path):
    config=load_generation_config(Path(os.environ['CLAIMS_FIRST_TEST_CANDIDATES'])/'generation-demo.json')
    case.config=config
    source=replace(case.content.input,pin=config.pin)
    case.content=replace(case.content,input=source,validation_facts=(ValidationFact('schema','1',config.result_schema_commitment),))
    view=case.attempts.get_attempt_lineage(source.try_identity.attempt_id)
    lineage=replace(view.attempt.lineage,generation_provenance=GenerationProvenance(config.pin.provider,config.pin.model,config.pin.prompt.identity,config.pin.configuration.identity,config.pin.profile.identity))
    case.attempts=SimpleNamespace(get_attempt_lineage=lambda _:replace(view,attempt=replace(view.attempt,lineage=lineage)))
    service,fake,grant,resources=environment(case,tmp_path/'isolated')
    case.source=case.content.input
    case.service,case.fake,case.grant,case.resources=service,fake,grant,resources
    case.data=dict(schema_identity=IDENTITY,schema_version='1',contract_version='1',
        summary_claim_ids=['observation'],severity_claim_ids=['analysis'],
        diagnostic_conclusion='INCONCLUSIVE',hypotheses=[dict(claim_ids=['analysis'])],
        remediation=[dict(claim_ids=['check'])],prevention=[],limitations=['Evidence cannot establish a causal conclusion.'],
        evidence_reference_ids=['e1'],knowledge_references=[],claims=[
        dict(claim_id='observation',category='OBSERVED_FACT',text=None,supporting_evidence_ids=['e1'],contradicting_evidence_ids=[],knowledge_reference_ids=[],evidential_support=None),
        dict(claim_id='analysis',category='ANALYTICAL_INFERENCE',text='A proven root cause has not been established.',supporting_evidence_ids=['e1'],contradicting_evidence_ids=[],knowledge_reference_ids=[],evidential_support='LOW'),
        dict(claim_id='check',category='MODEL_SUGGESTED_GUIDANCE',text='Inspect additional approved evidence.',supporting_evidence_ids=[],contradicting_evidence_ids=[],knowledge_reference_ids=[],evidential_support=None)])
    return case


def validate(actual,data):
    c=parse_structured_output(data,actual.source,actual.config,InvocationMetadata(1,10,5,15,1))
    return validate_generation_result(c,actual.config,actual.attempts,actual.evidence,actual.knowledge)


def test_claims_first_durable_native_projection_and_replay(actual):
    result=validate(actual,actual.data)
    c=result.content
    assert c.summary==_grounding_reference_catalog(actual.source)[0]['observed_fact_text']
    assert c.severity_assessment==c.hypotheses[0].statement==c.hypotheses[0].reasoning_summary==c.claims[1].text
    assert c.remediation[0].description==c.claims[2].text
    assert c.knowledge_gap and not c.knowledge_references
    assert len(project_artifact(result).claim_semantics.claims)==3
    text=json.dumps(actual.data)
    actual.fake.outcome=ProviderResponse(text,InvocationMetadata(1,10,5,15,1))
    receipt=actual.service.execute(actual.source,actual.config,actual.grant,actual.resources)
    assert receipt.result is not None and receipt.failure is None
    reopened=CandidateDStore(actual.service.store.path,resource_config_path=actual.service.store.resource_config_path)
    assert reopened.result(receipt.result.validated_result_id).value==receipt.result
    assert decode(encode(receipt.result.content))==receipt.result.content
    replay=actual.service.execute(actual.source,actual.config,actual.grant,actual.resources)
    assert replay.result==receipt.result and len(actual.fake.calls)==1


@pytest.mark.parametrize('field',['summary','severity_assessment','statement','reasoning_summary','description'])
def test_provider_does_not_own_five_presentations(actual,field):
    props=wire_schema()['properties']
    assert field not in props
    assert field not in props['hypotheses']['items']['properties']
    assert field not in props['remediation']['items']['properties']
    assert validate(actual,actual.data)


@pytest.mark.parametrize('mutation',[
    lambda d:d.update(evidence_reference_ids=['unknown']),
    lambda d:d['claims'][0].update(text='rewritten fact'),
    lambda d:d['claims'][1].update(supporting_evidence_ids=['missing']),
    lambda d:d['claims'][1].update(contradicting_evidence_ids=['e1']),
    lambda d:d['claims'][1].update(knowledge_reference_ids=['fake']),
    lambda d:d['claims'].append(deepcopy(d['claims'][0])),
    lambda d:d['hypotheses'][0].update(claim_ids=['check']),
    lambda d:d.update(summary_claim_ids=[]),
    lambda d:d['claims'][2].update(category='KNOWLEDGE_BACKED_GUIDANCE'),
    lambda d:d['claims'][0].update(evidential_support='HIGH'),
    lambda d:d['claims'][1].update(evidential_support=None),
    lambda d:d.update(extra='forbidden'),
])
def test_invalid_claims_are_rejected_not_repaired(actual,mutation):
    data=deepcopy(actual.data);mutation(data)
    with pytest.raises((StructuredOutputError,GenerationValidationError)):
        validate(actual,data)


@pytest.mark.parametrize('text',[
    'The root cause is certainly established.',
    'This is definitely a proven root cause.',
    'This is not LOW; it is definitely the cause.',
    'This is not definitely a cause but is certainly a proven root cause.',
    'The root cause is "certainly" established.',
    '"This is definitely a proven root cause."',
    '已證實根因。',
])
def test_positive_unsupported_certainty_rejected(actual,text):
    data=deepcopy(actual.data);data['claims'][1]['text']=text
    with pytest.raises(GenerationValidationError) as e:validate(actual,data)
    assert e.value.rule_code=='UNSUPPORTED_CERTAINTY'


@pytest.mark.parametrize('text',[
    'A proven root cause has not been established.',
    'This is not definitely the cause.',
    'The phrase "proven root cause" is a label, not a conclusion.',
    '根因未證實，仍須補充證據。',
])
def test_negation_quotes_and_uncertainty_are_legal(actual,text):
    data=deepcopy(actual.data);data['claims'][1]['text']=text
    assert validate(actual,data)


def test_most_supported_not_forced_to_inconclusive(actual):
    data=deepcopy(actual.data);data['diagnostic_conclusion']='MOST_SUPPORTED'
    data['claims'][1]['evidential_support']='MEDIUM'
    assert validate(actual,data).content.diagnostic_conclusion.value=='MOST_SUPPORTED'
    data['claims'][1]['evidential_support']='LOW'
    with pytest.raises(GenerationValidationError) as caught:validate(actual,data)
    assert caught.value.rule_code=='MOST_SUPPORTED_TOP_LOW'


def competing_hypotheses(actual,grades,conclusion):
    data=deepcopy(actual.data);data['diagnostic_conclusion']=conclusion
    data['claims'][1]['evidential_support']=grades[0]
    for index,grade in enumerate(grades[1:],2):
        claim=deepcopy(data['claims'][1])
        claim.update(claim_id='analysis-'+str(index),evidential_support=grade,
            text='Alternative hypothesis '+str(index)+' remains uncertain.')
        data['claims'].append(claim)
        data['hypotheses'].append(dict(claim_ids=[claim['claim_id']]))
    return data


@pytest.mark.parametrize('grades',[
    ['MEDIUM','HIGH'],['MEDIUM','MEDIUM'],['HIGH','HIGH'],
    ['MEDIUM','LOW','HIGH'],['MEDIUM','LOW','MEDIUM'],
])
def test_most_supported_requires_unique_strongest_across_all_competitors(actual,grades):
    data=competing_hypotheses(actual,grades,'MOST_SUPPORTED')
    # Complete parser/DTO/public Evidence/Knowledge/Native validation, not a
    # direct private calibration call. No order or grade is silently repaired.
    with pytest.raises(GenerationValidationError) as caught:validate(actual,data)
    strength={'LOW':0,'MEDIUM':1,'HIGH':2}
    expected='MOST_SUPPORTED_TOP_NOT_STRONGEST' if any(strength[g]>strength[grades[0]] for g in grades[1:]) else 'MOST_SUPPORTED_TIED_TOP'
    assert caught.value.rule_code==expected
    assert caught.value.field_path=='hypotheses[].evidential_support'


@pytest.mark.parametrize('grades',[
    ['MEDIUM','HIGH'],['MEDIUM','MEDIUM'],['HIGH','HIGH'],
    ['MEDIUM','LOW','HIGH'],['MEDIUM','LOW','MEDIUM'],
])
def test_unresolved_competition_allows_inconclusive_without_grade_promotion(actual,grades):
    data=competing_hypotheses(actual,grades,'INCONCLUSIVE')
    result=validate(actual,data)
    assert [h.evidential_support.value for h in result.content.hypotheses]==grades
    assert result.content.diagnostic_conclusion.value=='INCONCLUSIVE'


@pytest.mark.parametrize('grades',[
    ['MEDIUM'],['HIGH'],['MEDIUM','LOW'],['HIGH','MEDIUM','MEDIUM'],
])
def test_uniquely_strongest_most_supported_stays_legal(actual,grades):
    result=validate(actual,competing_hypotheses(actual,grades,'MOST_SUPPORTED'))
    assert [h.evidential_support.value for h in result.content.hypotheses]==grades
    assert result.content.diagnostic_conclusion.value=='MOST_SUPPORTED'


def test_competitor_calibration_failure_preserves_safe_receipt_and_replay(actual):
    from hashlib import sha256
    raw=json.dumps(competing_hypotheses(actual,['MEDIUM','HIGH'],'MOST_SUPPORTED'))
    actual.fake.outcome=ProviderResponse(raw,InvocationMetadata(1,10,5,15,1))
    receipt=actual.service.execute(actual.source,actual.config,actual.grant,actual.resources)
    failure=receipt.failure
    assert failure.failure_class.value=='GROUNDING'
    assert failure.validation_evidence.rule_code=='MOST_SUPPORTED_TOP_NOT_STRONGEST'
    assert failure.validation_evidence.field_path=='hypotheses[].evidential_support'
    assert failure.validation_evidence.response_sha256==sha256(raw.encode()).hexdigest()
    assert failure.validation_evidence.usage.total_tokens==15
    assert decode(encode(failure))==failure
    reopened=CandidateDStore(actual.service.store.path,resource_config_path=actual.service.store.resource_config_path)
    assert reopened.failure(actual.source.operation_id,actual.source.try_identity).value==failure
    assert raw.encode() not in actual.service.store.path.read_bytes()
    actual.service.execute(actual.source,actual.config,actual.grant,actual.resources)
    assert len(actual.fake.calls)==1 and not failure.same_try_eligible


def test_inconclusive_requires_uncertainty_disclosure(actual):
    data=deepcopy(actual.data);data['limitations']=[]
    with pytest.raises(StructuredOutputError):validate(actual,data)


def test_native_result_cannot_promote_derived_grade(actual):
    from rca_persistence.contracts import EvidentialSupport
    result=validate(actual,actual.data)
    bad=replace(result.content,hypotheses=(replace(result.content.hypotheses[0],evidential_support=EvidentialSupport.HIGH),))
    with pytest.raises(GenerationValidationError):
        validate_generation_result(bad,actual.config,actual.attempts,actual.evidence,actual.knowledge)


def test_bad_response_still_saves_safe_diagnostics_usage(actual):
    data=deepcopy(actual.data);data['claims'][1]['text']='This is certainly the cause.'
    raw=json.dumps(data);actual.fake.outcome=ProviderResponse(raw,InvocationMetadata(1,10,5,15,1))
    receipt=actual.service.execute(actual.source,actual.config,actual.grant,actual.resources)
    f=receipt.failure
    assert f.validation_evidence.rule_code=='UNSUPPORTED_CERTAINTY'
    assert f.validation_evidence.usage.total_tokens==15
    assert not f.same_try_eligible and f.retry_safety.value=='NON_RETRYABLE'
    assert decode(encode(f))==f
    assert raw.encode() not in actual.service.store.path.read_bytes()


@pytest.mark.parametrize('fault',['none','ungrounded'])
def test_actual_external_candidate_native_e2e(case,tmp_path,monkeypatch,fault):
    """Actual five-file bytes; Native B/D/A/E, C public fixture, SDK MockTransport.

    C's snapshot was created by the existing native retrieval fixture, not read
    from Host Active Knowledge. The external Mock Generation uses real SDK
    serialization and both countTokens/generateContent MockTransport responses.
    """
    import importlib.util
    import shutil
    import sys
    root=tmp_path/'external';root.mkdir()
    for f in Path(os.environ['CLAIMS_FIRST_TEST_CANDIDATES']).iterdir():
        if f.is_file():shutil.copyfile(f,root/f.name)
    monkeypatch.syspath_prepend(str(root))
    spec=importlib.util.spec_from_file_location('isolated_claims_demo',root/'demo.py')
    demo=importlib.util.module_from_spec(spec);spec.loader.exec_module(demo)
    import offline_ports
    def denied(*a,**k):raise AssertionError('formal Host/Active Knowledge forbidden')
    monkeypatch.setattr(offline_ports,'load_target_facts',denied)
    # Explicit public C fixture substitution; no hidden SQLite or Host reads.
    monkeypatch.setattr(demo,'compose_knowledge',lambda *a:(case.knowledge,case.snapshot,{'classification':'ISOLATED_NATIVE_C_FIXTURE_NO_HOST_READ'}))
    original_environment=os.environ
    original_connection=socket.create_connection
    original_cwd=Path.cwd()
    try:
        result=demo.run(fault)
        assert result['generation_calls']==result['generation_count_calls']==1
        work=next((root/'runs').iterdir())
        wire=json.loads((work/'generation-wire-mock.json').read_text('utf-8'))
        assert len(wire)==2
        assert wire[-1]['body']['generationConfig']['responseJsonSchema']==wire_schema()
        assert wire[-1]['body']['generationConfig']['responseMimeType']=='application/json'
        if fault=='none':
            assert result['status']=='OFFLINE_SMOKE_PASS'
            assert result['native_reopen_readback']=='PASS'
            assert result['demo_publication']=='APPLIED_OFFLINE_MOCK_RESULT'
            assert (work/'result.html').is_file()
            assert demo.readback(work)['provider_calls_this_read']==0
        else:
            assert result['status']=='GENERATION_FAILED'
            assert result['failure']['failure_class']=='GROUNDING'
            assert result['failure']['validation_evidence']['rule_code']=='IDENTIFIED_CONTRACT_VERSION'
            assert not (work/'validated-result.json').exists()
    finally:
        os.environ=original_environment
        socket.create_connection=original_connection
        os.chdir(original_cwd)


def test_new_native_contract_keeps_match_sop_authority_checks(actual,tmp_path):
    from test_llm_generation_phase2 import test_match_sop_requires_exact_governed_public_chunk
    root=tmp_path/'match-boundaries';root.mkdir()
    test_match_sop_requires_exact_governed_public_chunk(actual,root)


@pytest.mark.parametrize('key,value',[
 ('provider_wire_schema_commitment','0'*64),
 ('configuration_commitment','0'*64),
 ('profile',{'identity':'demo-google-gemini35-flash-lite-generation-profile-v1','version':'5'}),
 ('prompt',{'identity':'spec016-rca-prompt-v1','version':'4'}),
 ('model','gemini-2.5-flash'),
])
def test_exact_new_behavior_binding_rejects_mismatch(key,value):
    from llm_generation.config import parse_generation_config,GenerationConfigError
    raw=json.loads((Path(os.environ['CLAIMS_FIRST_TEST_CANDIDATES'])/'generation-demo.json').read_text('utf-8'))
    raw[key]=value
    with pytest.raises(GenerationConfigError):parse_generation_config(raw)


def test_existing_native_entry_accepts_exact_new_configuration():
    from runtime_orchestration.december_demo_entry import AdmittedDecemberExecution
    scope=SimpleNamespace(generation_model='gemini-3.5-flash-lite',
        generation_profile='demo-google-gemini35-flash-lite-generation-profile-v1',generation_profile_version='6')
    # Pure config gate only, NOT an admitted context or a Live invocation.
    context=SimpleNamespace(external_root=Path(os.environ['CLAIMS_FIRST_TEST_CANDIDATES']),scope=scope)
    assert AdmittedDecemberExecution.generation_config(context).version=='3.0'
