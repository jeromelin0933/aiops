"""Closed local diagnostics and versioned prompt; synthetic TEMP stores only."""
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
import socket
import pytest

from llm_generation.config import parse_generation_config
from llm_generation.contracts import InvocationMetadata, ParserFailureEvidence
from llm_generation.identity import semantic_commitment
from llm_generation.schema import (parse_structured_output, StructuredOutputError,
    structured_failure_code, prompt_contract_rules_v1)
from llm_generation.sqlite_store import encode, decode, CandidateDStore
from llm_generation.service import ProviderResponse
from test_llm_generation_phase2 import case, _structured
from test_llm_generation_service import environment
from test_llm_generation_wire_v3 import v3_raw, v3_config

def v4_raw():
    raw=v3_raw();old=parse_generation_config(raw)
    raw['profile']['version']='4';raw['prompt']['version']='3'
    raw['configuration']['version']='4'
    raw['prompt_template'] += ' Follow local_contract_rules and the admitted grounding_reference_catalog exactly; never repair or invent evidence.'
    commitment=semantic_commitment((old.version,old.pin.provider,old.pin.model,
        replace(old.pin.profile,version='4'),replace(old.pin.prompt,version='3'),
        old.pin.result_schema,'4',old.bounds,True,raw['prompt_template'],
        old.result_schema_commitment,old.provider_wire_schema,old.provider_wire_schema_commitment))
    raw['configuration_commitment']=commitment
    raw['configuration']['identity']='cfg_'+commitment
    return raw

def v4_config(): return parse_generation_config(v4_raw())

@pytest.fixture(autouse=True)
def sealed(monkeypatch):
    def denied(*a,**k): raise AssertionError('network forbidden')
    monkeypatch.setattr(socket.socket,'connect',denied)
    monkeypatch.setattr(socket.socket,'connect_ex',denied)
    monkeypatch.setattr(socket,'getaddrinfo',denied)

CASES=[
    ('rank','HYPOTHESIS_RANK_INVALID'),('empty','HYPOTHESES_REQUIRED'),
    ('support','HYPOTHESIS_EVIDENCE_REQUIRED'),('claims','PRESENTATION_CLAIMS_REQUIRED'),
    ('observed','OBSERVED_FACT_SUPPORT_GRADE_NOT_NULL'),('duplicate','DUPLICATE_RESULT_IDS'),
    ('unresolved','REFERENCE_UNRESOLVED'),('identifier','IDENTIFIER_SYNTAX'),
    ('snapshot','SNAPSHOT_LINEAGE_MISMATCH'),('guidance','PRESENTATION_CLAIMS_REQUIRED')]

def mutate(data,kind):
    if kind=='rank':data['hypotheses'][0]['rank']=0
    elif kind=='empty':data['hypotheses']=[]
    elif kind=='support':data['hypotheses'][0]['supporting_evidence_ids']=[]
    elif kind=='claims':data['hypotheses'][0]['claim_ids']=[]
    elif kind=='observed':data['claims'][0]['evidential_support']='LOW'
    elif kind=='duplicate':data['claims'].append(deepcopy(data['claims'][0]))
    elif kind=='unresolved':data['summary_claim_ids']=['unresolved-private-marker']
    elif kind=='identifier':data['claims'][0]['claim_id']='invalid private marker'
    elif kind=='snapshot':data['evidence_references'][0]['evidence_snapshot_id']='other-private-marker'
    elif kind=='guidance':data['remediation']=[dict(description='inspect',source='MODEL_SUGGESTED',knowledge_reference_ids=[],claim_ids=[])]

@pytest.mark.parametrize('kind,rule',CASES)
def test_ten_contract_rejections_durable_closed_diagnostics(case,tmp_path,kind,rule):
    service,provider,grant,resources=environment(case,tmp_path)
    data=_structured(case.content,case.config);mutate(data,kind)
    usage=InvocationMetadata(1,12,8,20,10)
    with pytest.raises(StructuredOutputError) as caught:
        parse_structured_output(data,case.content.input,case.config,usage)
    assert structured_failure_code(caught.value)=='CONTRACT_VALUE'
    assert caught.value.rule_code==rule and caught.value.field_path
    provider.outcome=ProviderResponse(json.dumps(data),usage)
    receipt=service.execute(case.content.input,case.config,grant,resources)
    assert receipt.result is None and receipt.failure.failure_class.value=='RESULT_SCHEMA'
    assert receipt.failure.retry_safety.value=='NON_RETRYABLE'
    e=receipt.failure.parser_evidence
    assert e.code=='CONTRACT_VALUE' and e.rule_code==rule and e.usage==usage
    assert e.response_sha256==sha256(json.dumps(data).encode()).hexdigest()
    assert decode(encode(receipt.failure))==receipt.failure
    assert semantic_commitment(decode(encode(receipt.failure)))==semantic_commitment(receipt.failure)
    persisted=service.store.path.read_bytes()
    assert b'private-marker' not in persisted and b'private marker' not in persisted
    assert CandidateDStore(service.store.path,resource_config_path=service.store.resource_config_path).failures_for_try(case.content.input.try_identity).value[-1]==receipt.failure
    replay=service.execute(case.content.input,case.config,grant,resources)
    assert replay.result is None and len(provider.calls)==1

def test_historical_parser_evidence_bytes_and_digest_unchanged():
    e=ParserFailureEvidence('CONTRACT_VALUE','a'*64,InvocationMetadata(1,1,1,2,0))
    plain={k:v for k,v in asdict(e).items() if k not in ('rule_code','field_path')}
    expected=sha256(('spec015-result-v1\n'+json.dumps(plain,sort_keys=True,ensure_ascii=False,separators=(',',':'))).encode()).hexdigest()
    assert semantic_commitment(e)==expected
    assert 'rule_code' not in encode(e)['fields'] and 'field_path' not in encode(e)['fields']
    assert decode(encode(e))==e

@pytest.mark.parametrize('rule,path', [('PRIVATE','claims[]'),('HYPOTHESES_REQUIRED','secret/raw'),(None,'claims[]'),('HYPOTHESES_REQUIRED',None)])
def test_untrusted_diagnostic_metadata_rejected(rule,path):
    with pytest.raises(ValueError):ParserFailureEvidence('CONTRACT_VALUE','a'*64,InvocationMetadata(1,1,1,2,0),rule,path)

def test_versioned_prompt_config_and_unchanged_schema():
    old=v3_config();new=v4_config()
    assert old.pin.prompt.version=='2' and new.pin.prompt.version=='3'
    assert old.pin.configuration.version=='3' and new.pin.configuration.version=='4'
    assert old.result_schema_commitment==new.result_schema_commitment=='313b5eaee377a9fce682e214539641439b10f55432ba5bb3fb8b5b211754d3d7'
    assert old.provider_wire_schema_commitment==new.provider_wire_schema_commitment=='c68aef9b841c7acf9f0b164f4c53ee05716705840299420d1badf7f2d738a3ba'
    rules=prompt_contract_rules_v1(new)
    assert rules['bounds']['hypotheses']==new.bounds.maximum_hypotheses
    assert all(word in json.dumps(rules) for word in ['OBSERVED_FACT','ANALYTICAL_INFERENCE','SOP_BACKED','1..N','null','snapshot','no duplicates',"exactly '; '",'nonempty','knowledge ID union'])
    for field in ('prompt','configuration','profile'):
        raw=v4_raw();raw[field]['version']='3' if field!='prompt' else '2'
        with pytest.raises(ValueError):parse_generation_config(raw)
