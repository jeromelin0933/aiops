"""Target06 exact native binding and atomic budget; no real authority or network."""
from copy import copy
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import pytest
from knowledge_index import gemini_diagnostic_controls as c
from test_knowledge_december_debug_budget import (bounded,query_counting,counting,offline_sdk,
    target,scope_for,seed_anchor,reserve)
from test_knowledge_december_fence_policy import rows

@pytest.fixture(autouse=True)
def sealed(offline_sdk):
    yield
    assert offline_sdk.blocked_calls==[]

def candidate_bytes_v4(name):
    from test_llm_generation_target06_contract import v4_raw
    from test_knowledge_december_wire_v3 import candidate_bytes
    if name=='generation-demo.json':return (json.dumps(v4_raw(),ensure_ascii=False,indent=2)+'\n').encode()
    data=candidate_bytes(name)
    if name=='demo.py':return data.replace(b"profile_version='4' if fault=='wrong-profile-version'",b"profile_version='5' if fault=='wrong-profile-version'")
    return data

def scope_v4(f,record):
    scope=scope_for(f,record)
    return replace(scope,generation_profile_version='4',external_files=tuple(
        replace(v,version=c.DECEMBER_TARGET06_EXTERNAL_VERSIONS[Path(v.path).name],
            sha256=sha256(candidate_bytes_v4(Path(v.path).name)).hexdigest()) for v in scope.external_files))

def seeded(f):
    seed_anchor(f,target(f));seed_anchor(f,target(f,1))
    return target(f,2)

def test_exact_target06_native_binding_and_full_allocation(bounded):
    f=bounded;r=seeded(f);before=rows(f)
    scope_v4(f,r).matches_record(r,f['risk_value'])
    assert c.DiagnosticAuthorizationRecord.from_json(json.dumps(asdict(r)).encode())==r
    reserve(f,r)
    f['store'].revalidate_december_review(r,'one',items=1,usage_units=8192,cost_micro_units=1)
    with sqlite3.connect(str(f['path'])) as db:
        state=c._check_december_debug_budget(db,r,pending=False)
    assert state==dict(prior_occupancy=8,reserved_target_allocations=3,conservative_occupancy=17,cumulative_ceiling=20)
    assert all(row in rows(f) for row in before)
    with pytest.raises(c.DiagnosticDenied):reserve(f,r,'again')

def test_target06_cannot_skip_prior_anchor(bounded):
    r=target(bounded,2)
    with pytest.raises(c.DiagnosticDenied,match='requires preserved'):reserve(bounded,r)

@pytest.mark.parametrize('field,value',[
    ('run_id','dec17-rca-demo-20261129-08'),('generation_profile_version','3'),
    ('repository_revision','0'*40),('grant_reference','OTHER'),
    ('expires_at','2000-01-01T00:00:00Z'),('physical_call_allocation',(1,0,1)),
    ('generation_model','gemini-2.5-flash')])
def test_target06_scope_mismatch_denied(bounded,field,value):
    r=target(bounded,2);s=replace(scope_v4(bounded,r),**{field:value})
    with pytest.raises(c.DiagnosticDenied):s.matches_record(r,bounded['risk_value'])

@pytest.mark.parametrize('tamper',['root','version','knowledge_hash'])
def test_fixed_five_tuple_binding_denied(bounded,tamper):
    r=target(bounded,2);s=scope_v4(bounded,r)
    if tamper=='root':items=tuple(replace(v,path=str(c.DECEMBER_TARGET05_EXTERNAL_ROOT/Path(v.path).name)) for v in s.external_files)
    elif tamper=='version':items=tuple(replace(v,version='3') for v in s.external_files)
    else:items=tuple(replace(v,sha256='0'*64) if Path(v.path).suffix=='.yaml' else v for v in s.external_files)
    with pytest.raises(c.DiagnosticDenied):replace(s,external_files=items).matches_record(r,bounded['risk_value'])

def test_no_target08_or_cross_target_grant(bounded):
    r=target(bounded,2)
    assert len(c.DECEMBER_DEBUG_TARGETS)==4
    with pytest.raises(c.DiagnosticDenied):target(bounded,2,grant_reference=target(bounded,1).pm_approval_reference)
    wire=asdict(r);wire['campaign_id']='dec17-rca-demo-20261129-08'
    with pytest.raises(c.DiagnosticDenied):c.DiagnosticAuthorizationRecord.from_json(json.dumps(wire).encode())

def test_final_guard_new_fence_and_overbudget_fail_closed(bounded):
    f=bounded;r=seeded(f);reserve(f,r);before=rows(f)
    # Tampered in-memory ceiling must fail before touching a native reservation.
    budget=copy(r.december_debug_call_budget);object.__setattr__(budget,'cumulative_ceiling',16)
    bad=copy(r);object.__setattr__(bad,'december_debug_call_budget',budget)
    with pytest.raises(c.DiagnosticDenied):f['store'].revalidate_december_review(bad,'one',items=1,usage_units=8192,cost_micro_units=1)
    assert rows(f)==before
    with sqlite3.connect(str(f['path'])) as db:
        db.execute("INSERT INTO attempts(campaign_id,request_id,outcome,items,usage_reserved,cost_reserved,usage_observed) VALUES('new-fence','fixture','UNKNOWN',1,1,1,'UNKNOWN')")
    changed=rows(f)
    with pytest.raises(c.DiagnosticDenied):f['store'].revalidate_december_review(r,'one',items=1,usage_units=8192,cost_micro_units=1)
    assert rows(f)==changed

@pytest.mark.parametrize('name',sorted(c.DECEMBER_EXTERNAL_NAMES))
def test_actual_target06_byte_drift_denied_before_import(bounded,tmp_path,monkeypatch,name):
    from runtime_orchestration import december_demo_entry as entry
    from types import SimpleNamespace
    root=tmp_path/'target06-source-only'
    root.mkdir()
    for filename in c.DECEMBER_EXTERNAL_NAMES:
        (root/filename).write_bytes(candidate_bytes_v4(filename))
    monkeypatch.setattr(c,'DECEMBER_TARGET06_EXTERNAL_ROOT',root)
    record=target(bounded,2);scope=scope_v4(bounded,record)
    scope.matches_record(record,bounded['risk_value'])
    (root/name).write_bytes((root/name).read_bytes()+b'\nSYNTHETIC_DRIFT')
    monkeypatch.setattr(c,'load_live_binding',lambda:SimpleNamespace(record=record))
    monkeypatch.setattr(c,'load_live_safety_artifact',lambda:SimpleNamespace(demo_execution_scope=lambda _:scope))
    monkeypatch.setattr(entry,'_compile_accepted',lambda *_:pytest.fail('drift reached external import'))
    with pytest.raises(c.DiagnosticDenied,match='hash mismatch'):entry.execute_from_host()
    assert not (root/'runs').exists()
