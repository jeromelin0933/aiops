"""Target05 @3 binding, isolated synthetic grants and TEMP native ledger only."""
from dataclasses import replace
from pathlib import Path
from hashlib import sha256
import json
import pytest

from knowledge_index import gemini_diagnostic_controls as c
from test_knowledge_december_debug_budget import (
    bounded, query_counting, counting, offline_sdk, target, scope_for, seed_anchor, reserve,
)


@pytest.fixture(autouse=True)
def sealed(offline_sdk):
    yield
    assert offline_sdk.blocked_calls==[]


def scope_v3(f,record):
    scope=scope_for(f,record)
    return replace(scope,generation_profile_version='3',external_files=tuple(
        replace(v,version=c.DECEMBER_TARGET05_EXTERNAL_VERSIONS[Path(v.path).name],
            sha256=sha256(candidate_bytes(Path(v.path).name)).hexdigest())
        for v in scope.external_files))


def candidate_bytes(name):
    from test_llm_generation_wire_v3 import EXTERNAL,v3_raw
    if name=='generation-demo.json':
        return (json.dumps(v3_raw(),ensure_ascii=False,indent=2)+'\n').encode('utf-8')
    data=(EXTERNAL/name).read_bytes()
    if name=='demo.py':
        return data.replace(b"profile_version='3' if fault=='wrong-profile-version'",
                            b"profile_version='4' if fault=='wrong-profile-version'")
    return data


def test_target05_v3_accepted_target04_v2_still_valid(bounded):
    f=bounded;first=target(f);second=target(f,1)
    scope_for(f,first).matches_record(first,f['risk_value'])
    scope_v3(f,second).matches_record(second,f['risk_value'])
    seed_anchor(f,first)
    reserve(f,second)
    f['store'].revalidate_december_review(second,'one',items=1,usage_units=8192,cost_micro_units=1)
    with __import__('sqlite3').connect(str(f['path'])) as db:
        assert c._check_december_debug_budget(db,second,pending=False)['conservative_occupancy']==14
    with pytest.raises(c.DiagnosticDenied):reserve(f,second,'again')


def test_target04_cannot_silently_upgrade(bounded):
    r=target(bounded)
    with pytest.raises(c.DiagnosticDenied):scope_v3(bounded,r).matches_record(r,bounded['risk_value'])


@pytest.mark.parametrize('field,value',[
    ('generation_model','wrong'),('generation_profile_version','4'),('repository_revision','f'*40),
    ('grant_reference','OTHER'),('run_id',c.DECEMBER_DEBUG_TARGETS[0]),
    ('expires_at','2000-01-01T00:00:00+00:00'),('physical_call_allocation',(1,1,2)),
])
def test_target05_wrong_binding_denied(bounded,field,value):
    r=target(bounded,1);scope=replace(scope_v3(bounded,r),**{field:value})
    with pytest.raises(c.DiagnosticDenied):scope.matches_record(r,bounded['risk_value'])


@pytest.mark.parametrize('name',sorted(c.DECEMBER_EXTERNAL_NAMES))
def test_exact_external_version_required(bounded,name):
    r=target(bounded,1);scope=scope_v3(bounded,r)
    changed=replace(scope,external_files=tuple(replace(v,version='2' if name in ('demo.py','generation-demo.json','knowledge-demo.CANDIDATE.NOT_APPROVED.yaml') else '3')
        if Path(v.path).name==name else v for v in scope.external_files))
    with pytest.raises(c.DiagnosticDenied):changed.matches_record(r,bounded['risk_value'])


def test_real_five_tuples_and_knowledge_commitment(bounded):
    r=target(bounded,1);scope=scope_v3(bounded,r)
    scope.matches_record(r,bounded['risk_value'])
    assert {Path(v.path).name:v.version for v in scope.external_files}==dict(
        **{'demo.py':'3','generation-demo.json':'3','offline_ports.py':'2',
           'test_offline_integration.py':'2','knowledge-demo.CANDIDATE.NOT_APPROVED.yaml':'1'})
    for v in scope.external_files:
        assert Path(v.path).parent==c.DECEMBER_TARGET05_EXTERNAL_ROOT
        assert v.sha256==sha256(candidate_bytes(Path(v.path).name)).hexdigest()
    altered=replace(scope,external_files=tuple(replace(v,sha256='0'*64)
        if Path(v.path).name=='knowledge-demo.CANDIDATE.NOT_APPROVED.yaml' else v for v in scope.external_files))
    with pytest.raises(c.DiagnosticDenied):altered.matches_record(r,bounded['risk_value'])


@pytest.mark.parametrize('target_index',[0,1])
def test_cross_target_external_root_denied(bounded,target_index):
    r=target(bounded,target_index)
    scope=scope_v3(bounded,r) if target_index else scope_for(bounded,r)
    wrong=c.DECEMBER_EXTERNAL_ROOT if target_index else c.DECEMBER_TARGET05_EXTERNAL_ROOT
    scope=replace(scope,external_files=tuple(replace(v,path=str(wrong/Path(v.path).name)) for v in scope.external_files))
    with pytest.raises(c.DiagnosticDenied):scope.matches_record(r,bounded['risk_value'])
