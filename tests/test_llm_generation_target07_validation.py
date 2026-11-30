"""Target07 closed validation metadata; deterministic fixture input and TEMP stores only."""
from copy import deepcopy
from dataclasses import asdict,replace
from types import SimpleNamespace
from hashlib import sha256
import json,socket
import pytest
from llm_generation.config import parse_generation_config
from llm_generation.identity import semantic_commitment
from llm_generation.contracts import (InvocationMetadata,ValidationFact,ValidationFailureEvidence,
    ProviderBoundaryEvidence,ParserFailureEvidence,GenerationFailure,FailureClass,LocalReadStatus)
from llm_generation.service import ProviderResponse,prompt_contract_commitment,_grounding_reference_catalog
from llm_generation.schema import parse_structured_output,prompt_contract_rules_v1,prompt_contract_rules_v2
from llm_generation.validation import validate_generation_result,GenerationValidationError
from llm_generation.sqlite_store import encode,decode,CandidateDStore
from rca_persistence.contracts import GenerationProvenance
from test_llm_generation_phase2 import case,_structured
from test_llm_generation_service import environment
from test_llm_generation_target06_contract import v4_raw,v4_config

def v5_raw():
 raw=v4_raw();old=parse_generation_config(raw)
 raw['profile']['version']='5';raw['prompt']['version']='4';raw['configuration']['version']='5'
 commitment=semantic_commitment((old.version,old.pin.provider,old.pin.model,replace(old.pin.profile,version='5'),replace(old.pin.prompt,version='4'),old.pin.result_schema,'5',old.bounds,True,old.prompt_template,old.result_schema_commitment,old.provider_wire_schema,old.provider_wire_schema_commitment))
 raw['configuration_commitment']=commitment;raw['configuration']['identity']='cfg_'+commitment
 return raw

def v5_config():return parse_generation_config(v5_raw())

@pytest.fixture(autouse=True)
def sealed(monkeypatch):
 def denied(*a,**k):raise AssertionError('physical network forbidden')
 monkeypatch.setattr(socket.socket,'connect',denied);monkeypatch.setattr(socket,'getaddrinfo',denied)

@pytest.fixture
def base(case,tmp_path):
 cfg=v5_config();case.config=cfg
 source=replace(case.content.input,pin=cfg.pin)
 case.content=replace(case.content,input=source,validation_facts=(ValidationFact('schema','1',cfg.result_schema_commitment),))
 view=case.attempts.get_attempt_lineage(source.try_identity.attempt_id)
 lineage=replace(view.attempt.lineage,generation_provenance=GenerationProvenance(cfg.pin.provider,cfg.pin.model,cfg.pin.prompt.identity,cfg.pin.configuration.identity,cfg.pin.profile.identity))
 view=replace(view,attempt=replace(view.attempt,lineage=lineage))
 case.attempts=SimpleNamespace(get_attempt_lineage=lambda _:view)
 service,fake,grant,resources=environment(case,tmp_path/'synthetic')
 case.source=case.content.input;case.catalog=_grounding_reference_catalog(case.source)
 # Same typed structure used by the accepted actual-input diagnosis, with independent fixture IDs.
 data=_structured(case.content,cfg)
 data['claims'][0]['claim_id']='obs1';data['summary_claim_ids']=['obs1'];data['severity_claim_ids']=['obs1']
 data['hypotheses'][0]['claim_ids']=['obs1']
 data['claims'].append(dict(claim_id='inf1',category='ANALYTICAL_INFERENCE',text='Available synthetic evidence is insufficient to establish a cause.',supporting_evidence_ids=['e1'],contradicting_evidence_ids=[],knowledge_reference_ids=[],evidential_support='LOW'))
 data['claims'].append(dict(claim_id='guide1',category='MODEL_SUGGESTED_GUIDANCE',text='Inspect additional approved evidence.',supporting_evidence_ids=[],contradicting_evidence_ids=[],knowledge_reference_ids=[],evidential_support=None))
 # Existing fixture reference is the normalized record. Use the actual admitted catalog reference and text.
 ref=case.catalog[0];data['evidence_references']=[{k:v for k,v in ref.items() if k!='observed_fact_text'}]
 data['claims'][0]['text']=ref['observed_fact_text'];data['claims'][0]['supporting_evidence_ids']=['e1']
 data['summary']=ref['observed_fact_text'];data['severity_assessment']=data['claims'][1]['text'];data['severity_claim_ids']=['inf1']
 h=data['hypotheses'][0];h.update(statement=data['claims'][1]['text'],reasoning_summary=data['claims'][1]['text'],claim_ids=['inf1'],supporting_evidence_ids=['e1'])
 data['remediation']=[dict(description=data['claims'][2]['text'],source='MODEL_SUGGESTED',knowledge_reference_ids=[],claim_ids=['guide1'])]
 case.data=data;case.service=service;case.fake=fake;case.grant=grant;case.resources=resources
 return case

def structured(base):return deepcopy(base.data)

def validate(base,data):
 content=parse_structured_output(data,base.source,base.config,InvocationMetadata(1,10,5,15,1))
 return validate_generation_result(content,base.config,base.attempts,base.evidence,base.knowledge)

def inference_not_presented(d):
    text=d['claims'][0]['text']
    d['summary']=d['severity_assessment']=text
    d['summary_claim_ids']=d['severity_claim_ids']=['obs1']
    h=d['hypotheses'][0];h['statement']=h['reasoning_summary']=text;h['claim_ids']=['obs1']

def prepare(actual,kind):
    d=structured(actual)
    if kind=='observed_text':
        d['summary']=d['severity_assessment'];d['summary_claim_ids']=['inf1']
    if kind in ('hypothesis_support','hypothesis_contradiction'):
        ref=actual.catalog[1];d['evidence_references'].append({k:v for k,v in ref.items() if k!='observed_fact_text'})
    if kind in ('certainty','negated_certainty'):inference_not_presented(d)
    if kind in ('factual_category','hypothesis_category'):
        text=d['claims'][0 if kind=='factual_category' else 1]['text']
        d['claims'][2]['text']=d['remediation'][0]['description']=text
        d['claims'][2]['supporting_evidence_ids']=['e1']
    validate(actual,d) # every counterexample starts from a fully valid result
    return d

CASES=[
 ('observed_text','Observed Fact rendering differs'),
 ('summary','summary is not exactly covered'),('severity','severity is not exactly covered'),
 ('hypothesis_statement','hypothesis is not exactly covered'),('hypothesis_reasoning','reasoning is not exactly covered'),
 ('guidance_text','guidance is not exactly covered'),('factual_category','factual presentation uses a guidance claim'),
 ('hypothesis_category','hypothesis uses a guidance claim'),('hypothesis_support','hypothesis support exceeds'),
 ('hypothesis_contradiction','hypothesis contradiction exceeds'),('inference_overlap','inference support and contradiction structure'),
 ('certainty','analytical inference asserts unsupported certainty'),('negated_certainty','analytical inference asserts unsupported certainty'),
 ('identified_v1','identified causality lacks'),('most_supported_low','most-supported conclusion lacks')]

def change(d,kind):
    if kind=='observed_text':d['claims'][0]['text']=json.dumps(json.loads(d['claims'][0]['text']),indent=2)
    elif kind=='summary':d['summary']+=' Additional wording.'
    elif kind=='severity':d['severity_assessment']+=' Additional wording.'
    elif kind=='hypothesis_statement':d['hypotheses'][0]['statement']+=' Additional wording.'
    elif kind=='hypothesis_reasoning':d['hypotheses'][0]['reasoning_summary']+=' Additional wording.'
    elif kind=='guidance_text':d['remediation'][0]['description']+=' Additional wording.'
    elif kind=='factual_category':d['summary_claim_ids']=['guide1']
    elif kind=='hypothesis_category':d['hypotheses'][0]['claim_ids']=['guide1']
    elif kind=='hypothesis_support':d['hypotheses'][0]['supporting_evidence_ids']=['e2']
    elif kind=='hypothesis_contradiction':d['hypotheses'][0]['contradicting_evidence_ids']=['e2']
    elif kind=='inference_overlap':d['claims'][1]['contradicting_evidence_ids']=['e1']
    elif kind=='certainty':d['claims'][1]['text']='This is definitely an established cause.'
    elif kind=='negated_certainty':d['claims'][1]['text']='A proven root cause has not been established.'
    elif kind=='identified_v1':d['diagnostic_conclusion']='IDENTIFIED'
    elif kind=='most_supported_low':d['diagnostic_conclusion']='MOST_SUPPORTED'


RULES={'observed_text':'OBSERVED_FACT_CANONICAL_TEXT','summary':'SUMMARY_COVERAGE','severity':'SEVERITY_COVERAGE','hypothesis_statement':'HYPOTHESIS_STATEMENT_COVERAGE','hypothesis_reasoning':'HYPOTHESIS_REASONING_COVERAGE','guidance_text':'GUIDANCE_TEXT_COVERAGE','factual_category':'FACTUAL_PRESENTATION_CLAIM_CATEGORY','hypothesis_category':'HYPOTHESIS_CLAIM_CATEGORY','hypothesis_support':'HYPOTHESIS_SUPPORT_COVERAGE','hypothesis_contradiction':'HYPOTHESIS_CONTRADICTION_COVERAGE','inference_overlap':'INFERENCE_EVIDENCE_CONFLICT','certainty':'UNSUPPORTED_CERTAINTY','negated_certainty':'UNSUPPORTED_CERTAINTY','identified_v1':'IDENTIFIED_CONTRACT_VERSION','most_supported_low':'MOST_SUPPORTED_TOP_LOW'}

@pytest.mark.parametrize('kind,detail',CASES)
def test_original_fifteen_grounding_predicates_and_persisted_diagnostics(base,kind,detail):
 data=prepare(base,kind);change(data,kind)
 with pytest.raises(GenerationValidationError) as caught:validate(base,data)
 assert caught.value.failure_class is FailureClass.GROUNDING and detail in str(caught.value)
 assert caught.value.rule_code==RULES[kind] and caught.value.field_path
 text=json.dumps(data,ensure_ascii=False)
 boundary=ProviderBoundaryEvidence('GENERATE_CONTENT','RESPONSE_VALIDATION',None,None,'NONE','MATCHED','YES','CONFIRMED_RESPONSE')
 base.fake.outcome=ProviderResponse(text,InvocationMetadata(1,10,5,15,1),boundary)
 result=base.service.execute(base.source,base.config,base.grant,base.resources)
 f=result.failure;assert f.failure_class is FailureClass.GROUNDING and f.retry_safety.value=='NON_RETRYABLE' and not f.same_try_eligible
 e=f.validation_evidence
 assert e.rule_code==RULES[kind] and e.field_path==caught.value.field_path
 assert e.response_sha256==sha256(text.encode()).hexdigest() and e.usage.total_tokens==15
 assert f.boundary_evidence==boundary and f.parser_evidence is None
 assert decode(encode(f))==f
 assert CandidateDStore(base.service.store.path,resource_config_path=base.service.store.resource_config_path).failure(base.source.operation_id,base.source.try_identity).value==f
 assert text.encode() not in base.service.store.path.read_bytes()
 assert len(base.fake.calls)==1
 before=base.service.store.path.read_bytes()
 base.service.execute(base.source,base.config,base.grant,base.resources)
 assert len(base.fake.calls)==1 and base.service.store.path.read_bytes()==before

@pytest.mark.parametrize('kind,expected',[('hash',FailureClass.EVIDENCE_REFERENCE),('gap',FailureClass.KNOWLEDGE_AUTHORITY)])
def test_other_failure_class_not_mislabelled(base,kind,expected):
 d=structured(base)
 if kind=='hash':d['evidence_references'][0]['canonical_fact_commitment']='0'*64
 else:d['knowledge_gap']=False
 base.fake.outcome=ProviderResponse(d,InvocationMetadata(1,10,5,15,1))
 f=base.service.execute(base.source,base.config,base.grant,base.resources).failure
 assert f.failure_class is expected and f.validation_evidence.rule_code is None
 assert f.validation_evidence.usage.total_tokens==15

@pytest.mark.parametrize('code,path', [('raw private message','claims[].text'),('UNSUPPORTED_CERTAINTY','secret/raw'),(None,'claims[].text')])
def test_untrusted_diagnostic_values_rejected(code,path):
 with pytest.raises(ValueError):ValidationFailureEvidence(code,path,None,None)

def test_missing_evidence_not_fabricated():
 e=ValidationFailureEvidence(None,None,None,None)
 assert e.response_sha256 is e.usage is None

def test_historical_prompt_and_new_config_pins():
 old=v4_config();new=v5_config()
 assert prompt_contract_commitment(old)=='76d990e42fa50d5fdae0eb83e2133e63fdd646af672dc5ea8842d5ad32af9b19'
 assert prompt_contract_commitment(new)=='915c2e62cb43757ca8f2b50d313c5726f22d56583182aef73ade2a27f0875e41'
 assert new.configuration_commitment=='075a6cf33382e61ffd9d6d82d13e4afd24bcf6adc081170268eee9704e03ebf9'
 before=prompt_contract_rules_v1(old);rules=prompt_contract_rules_v2(new)
 assert prompt_contract_rules_v1(old)==before
 assert all(x in json.dumps(rules,ensure_ascii=False) for x in ['pretty-printing','disjoint','IDENTIFIED','MOST_SUPPORTED','INCONCLUSIVE','definitely','proven root cause','certainly','必然','已證實'])
 assert new.result_schema_commitment==old.result_schema_commitment=='313b5eaee377a9fce682e214539641439b10f55432ba5bb3fb8b5b211754d3d7'
 assert new.provider_wire_schema_commitment==old.provider_wire_schema_commitment=='c68aef9b841c7acf9f0b164f4c53ee05716705840299420d1badf7f2d738a3ba'

@pytest.mark.parametrize('kind,expected', [('no_inference','MOST_SUPPORTED_INFERENCE_REQUIRED'),('tied','MOST_SUPPORTED_TIED_TOP')])
def test_remaining_most_supported_branches(base,kind,expected):
 d=structured(base)
 if kind=='no_inference':
  inference_not_presented(d);d['claims'].pop(1)
 else:
  h=d['hypotheses'][0];h['evidential_support']='MEDIUM'
  second=deepcopy(h);second['rank']=2;d['hypotheses'].append(second)
 r=validate(base,d)
 d['diagnostic_conclusion']='MOST_SUPPORTED'
 with pytest.raises(GenerationValidationError) as e:validate(base,d)
 assert e.value.rule_code==expected

def test_legal_inconclusive_and_most_supported_existing_conditions(base):
 from llm_generation.projection import project_artifact
 d=structured(base);assert project_artifact(validate(base,d)).knowledge_gap
 d['hypotheses'][0]['evidential_support']='MEDIUM';d['claims'][1]['evidential_support']='MEDIUM'
 d['diagnostic_conclusion']='MOST_SUPPORTED'
 assert validate(base,d).content.diagnostic_conclusion.value=='MOST_SUPPORTED'

def test_missing_provider_usage_is_not_invented(base):
 base.fake.outcome=ProviderResponse(structured(base),None)
 f=base.service.execute(base.source,base.config,base.grant,base.resources).failure
 assert f.failure_class is FailureClass.INVOCATION_BOUND
 assert f.validation_evidence is None

def test_historical_failure_encoding_digest_replay_without_new_fields(base):
 from rca_persistence.contracts import AdmittedRetryDisposition
 f=GenerationFailure(base.source.try_identity,base.source.operation_id,FailureClass.GROUNDING,
     AdmittedRetryDisposition.NON_RETRYABLE,'deterministic validation rejected')
 old={k:v for k,v in asdict(f).items() if k not in ('parser_evidence','boundary_evidence','validation_evidence')}
 old['failure_class']=f.failure_class.value;old['retry_safety']=f.retry_safety.value
 expected=sha256(('spec015-result-v1\n'+json.dumps(old,sort_keys=True,ensure_ascii=False,separators=(',',':'))).encode()).hexdigest()
 assert semantic_commitment(f)==expected
 encoded=encode(f);assert 'validation_evidence' not in encoded['fields']
 assert decode(encoded)==f and semantic_commitment(decode(encoded))==expected

def test_unknown_guard_preserves_generic_classification_and_sanitized_metadata(base,monkeypatch):
 from llm_generation import service as module
 def reject(*a,**k):raise GenerationValidationError(FailureClass.GROUNDING,'private arbitrary detail')
 monkeypatch.setattr(module,'validate_generation_result',reject)
 base.fake.outcome=ProviderResponse(structured(base),InvocationMetadata(1,10,5,15,1))
 f=base.service.execute(base.source,base.config,base.grant,base.resources).failure
 assert f.failure_class is FailureClass.GROUNDING and f.validation_evidence.rule_code is None
 assert f.validation_evidence.usage.total_tokens==15 and f.boundary_evidence is None
 assert b'private arbitrary detail' not in base.service.store.path.read_bytes()
