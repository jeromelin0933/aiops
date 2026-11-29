"""Target05 wire-only adjustment, offline SDK and native validation preservation."""
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import socket

import jsonschema
import pytest
from google.genai import models, types, _common
from types import SimpleNamespace

from llm_generation.config import load_generation_config, parse_generation_config, GenerationConfigError
from llm_generation.contracts import VersionedIdentity, InvocationMetadata
from llm_generation.identity import semantic_commitment
from llm_generation.schema import result_json_schema_v1, demo_wire_json_schema_v1, parse_structured_output
from llm_generation.service import render_prompt
from test_llm_generation_phase2 import case, _structured
from test_llm_generation_service import environment

EXTERNAL = Path(r'C:\Users\vincent\AppData\Local\Temp\aiops-s2-cd-integration-20261120-yfgzsinh')


@pytest.fixture(autouse=True)
def sealed(monkeypatch):
    def denied(*a, **k):
        raise AssertionError('no physical network allowed')
    monkeypatch.setattr(socket.socket, 'connect', denied)
    monkeypatch.setattr(socket.socket, 'connect_ex', denied)
    monkeypatch.setattr(socket, 'getaddrinfo', denied)
    monkeypatch.setattr('os.environ', {})


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def v3_raw():
    old = load_generation_config(EXTERNAL/'generation-demo.json')
    raw = json.loads((EXTERNAL/'generation-demo.json').read_text(encoding='utf-8'))
    raw['profile']['version'] = '3'
    raw['configuration']['version'] = '3'
    wire = VersionedIdentity('demo-spec015-rca-wire-schema-v1', '1')
    commit = semantic_commitment((old.version, old.pin.provider, old.pin.model,
        replace(old.pin.profile, version='3'), old.pin.prompt, old.pin.result_schema,
        '3', old.bounds, old.hidden_retries_disabled, old.prompt_template,
        old.result_schema_commitment, wire, digest(demo_wire_json_schema_v1())))
    raw['configuration']['identity'] = 'cfg_' + commit
    raw['configuration_commitment'] = commit
    raw['provider_wire_schema'] = dict(identity=wire.identity, version=wire.version)
    raw['provider_wire_schema_commitment'] = digest(demo_wire_json_schema_v1())
    return raw


def v3_config():
    return parse_generation_config(v3_raw())


def test_exact_only_authorized_wire_delta_and_historical_hash():
    before = result_json_schema_v1(); after = demo_wire_json_schema_v1()
    assert digest(before) == '313b5eaee377a9fce682e214539641439b10f55432ba5bb3fb8b5b211754d3d7'
    assert digest(after) == 'c68aef9b841c7acf9f0b164f4c53ee05716705840299420d1badf7f2d738a3ba'
    def compare(a,b):
        if isinstance(a, dict):
            assert set(a)-set(b) <= {'minItems','maxItems','minimum'}
            assert set(b) <= set(a)
            for k in b: compare(a[k],b[k])
        elif isinstance(a,list):
            assert len(a)==len(b)
            for x,y in zip(a,b):compare(x,y)
        else: assert a==b
    compare(before,after)
    assert result_json_schema_v1()==before
    jsonschema.Draft202012Validator.check_schema(after)


def test_config_separates_local_wire_prompt_and_behavior_commitments():
    old=load_generation_config(EXTERNAL/'generation-demo.json');new=v3_config()
    assert new.pin.result_schema==old.pin.result_schema==VersionedIdentity('spec015-rca-result-v1','1')
    assert new.result_schema_commitment==old.result_schema_commitment
    assert new.provider_wire_schema_commitment != new.result_schema_commitment
    assert new.configuration_commitment != old.configuration_commitment
    assert new.pin.prompt==old.pin.prompt and new.bounds==old.bounds
    assert old.provider_wire_schema is old.provider_wire_schema_commitment is None


@pytest.mark.parametrize('field,value',[
    ('provider_wire_schema_commitment','0'*64),('result_schema_commitment','0'*64),
    ('configuration_commitment','0'*64),('provider_wire_schema',dict(identity='wrong',version='1')),
    ('model','gemini-2.5-flash'),('result_schema',dict(identity='spec015-rca-result-v1',version='2')),
])
def test_wrong_v3_binding_denied(field,value):
    raw=v3_raw();raw[field]=value
    with pytest.raises(GenerationConfigError):parse_generation_config(raw)


def test_v2_cannot_claim_v3_wire_metadata():
    raw=v3_raw();raw['profile']['version']='2'
    with pytest.raises(GenerationConfigError):parse_generation_config(raw)


def test_actual_sdk_request_conversion_keeps_wire_and_other_parameters():
    from llm_generation.google_generation_adapter import GoogleGenerationAdapter
    from test_llm_generation_google_adapter import capability35, request35, Mock35Models
    fake=Mock35Models();adapter=GoogleGenerationAdapter(capability35(),profile_version='3',client=SimpleNamespace(models=fake))
    adapter.invoke_once(request35(maximum_output_tokens=4096))
    call=fake.generate_calls[-1]
    config=call['config']
    p=types._GenerateContentParameters(model=call['model'],contents=call['contents'],config=config)
    wire=models._GenerateContentParameters_to_mldev(SimpleNamespace(vertexai=False),p,None,p)
    wire=_common.encode_unserializable_types(_common.convert_to_dict(wire))
    assert wire['_url']['model']=='models/gemini-3.5-flash-lite'
    assert wire['generationConfig']['responseJsonSchema']==demo_wire_json_schema_v1()
    assert 'responseSchema' not in wire['generationConfig']
    assert wire['generationConfig']['maxOutputTokens']==4096
    assert wire['generationConfig']['responseMimeType']=='application/json'
    assert config['thinking_config']=={'thinking_level':'MINIMAL'} and wire['tools']==[]


@pytest.mark.parametrize('change', ['hypotheses','claims','hypotheses_config','claims_config',
    'references','rank','scalar','evidence_commitment','missing','extra','duplicate','grounding','sop'])
def test_wire_simplification_does_not_relax_local_validation(case,tmp_path,change):
    config=v3_config();source=replace(case.content.input,pin=config.pin)
    data=_structured(case.content,case.config)
    if change=='hypotheses':data['hypotheses']*=65
    elif change=='claims':data['claims']*=65
    elif change=='hypotheses_config':
        data['hypotheses']=[{**data['hypotheses'][0],'rank':i+1} for i in range(9)]
    elif change=='claims_config':
        data['claims']=[{**data['claims'][0],'claim_id':'c'+str(i+1)} for i in range(33)]
    elif change=='references':data['evidence_references']*=65
    elif change=='rank':data['hypotheses'][0]['rank']=0
    elif change=='scalar':data['summary']=1.25
    elif change=='evidence_commitment':data['evidence_references'][0]['canonical_fact_commitment']='0'*64
    elif change=='missing':data.pop('summary')
    elif change=='extra':data['unknown']='unaccepted'
    elif change=='grounding':data['hypotheses'][0]['supporting_evidence_ids']=['unresolved']
    elif change=='sop':
        data['knowledge_gap']=True
        data['knowledge_references']=[]
        data['remediation']=[dict(description='Requires SOP authority',source='SOP_BACKED',
            knowledge_reference_ids=[],claim_ids=['c1'])]
    text=json.dumps(data) if change!='duplicate' else '{"summary":"a","summary":"b"}'
    usage=InvocationMetadata(1,100,100,200,1)
    try:
        content=parse_structured_output(text,source,config,usage)
    except (ValueError,TypeError):
        return
    # The parser owns structure; full semantic/grounding validation remains D's.
    from llm_generation.validation import validate_generation_result
    from rca_persistence.contracts import GenerationProvenance
    original=case.attempts.get_attempt_lineage(source.try_identity.attempt_id)
    lineage=replace(original.attempt.lineage,generation_provenance=GenerationProvenance(
        config.pin.provider,config.pin.model,config.pin.prompt.identity,
        config.pin.configuration.identity,config.pin.profile.identity))
    attempts=SimpleNamespace(get_attempt_lineage=lambda _:replace(original,
        attempt=replace(original.attempt,lineage=lineage)))
    with pytest.raises((ValueError,TypeError)):
        validate_generation_result(content,config,attempts,case.evidence,case.knowledge)


def test_v3_preserves_bounded_grounding_catalog(case,tmp_path):
    environment(case,tmp_path)
    old=load_generation_config(EXTERNAL/'generation-demo.json');new=v3_config()
    a=json.loads(render_prompt(replace(case.content.input,pin=old.pin),old))
    b=json.loads(render_prompt(replace(case.content.input,pin=new.pin),new))
    assert a==b and len(b['grounding_reference_catalog'])<=8
