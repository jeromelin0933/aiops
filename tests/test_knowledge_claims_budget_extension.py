"""Versioned ceiling extension on the SAME isolated native ledger."""
from dataclasses import replace
import sqlite3
import pytest
from knowledge_index import gemini_diagnostic_controls as c
from test_knowledge_december_debug_budget import target,seed_anchor,reserve
from test_knowledge_december_bounded_query import bounded,query_counting,counting,offline_sdk
from test_knowledge_december_fence_policy import rows


def extended(f,index=4):
    base=target(f,0);name=c.DECEMBER_DEBUG_TARGETS[index]
    grant=c.DECEMBER_DEBUG_GRANT_PREFIX+name+'/OFFLINE-FIXTURE-ONLY'
    budget=replace(base.december_debug_call_budget,policy_identity=c.DECEMBER_CLAIMS_BUDGET,
        pm_decision_reference=c.DECEMBER_CLAIMS_PM_REFERENCE,pm_decision_sha256=c.DECEMBER_CLAIMS_PM_SHA256,cumulative_ceiling=26)
    return replace(base,campaign_id=name,pm_approval_reference=grant,december_debug_call_budget=budget,
        december_demo_fence_review=replace(base.december_demo_fence_review,target_campaign_id=name,target_pm_approval_reference=grant))


def seed_history(f):
    for i in range(4):seed_anchor(f,target(f,i))


def test_same_ledger_preserves20_extends23_then26(bounded):
    f=bounded;seed_history(f);before=rows(f);first=extended(f)
    with sqlite3.connect(f['path']) as db:
        state=c._check_december_debug_budget(db,first,pending=True)
    assert state['conservative_occupancy']==23 and state['cumulative_ceiling']==26
    reserve(f,first)
    second=extended(f,5)
    with sqlite3.connect(f['path']) as db:
        assert c._check_december_debug_budget(db,second,pending=True)['conservative_occupancy']==26
    # Budget simulation only: second Target has NO accepted root/scope/live path.
    with pytest.raises(c.DiagnosticDenied):c.december_external_root(second.campaign_id)
    assert all(r in rows(f) for r in before)
    with pytest.raises(c.DiagnosticDenied):reserve(f,first,'duplicate')


@pytest.mark.parametrize('field,value',[
 ('policy_identity',c.DECEMBER_DEBUG_BUDGET),('pm_decision_sha256',c.DECEMBER_DEBUG_PM_SHA256),
 ('pm_decision_reference','UNRELATED'),('cumulative_ceiling',27),('cumulative_ceiling',25),('prior_occupancy',20),('target_allocation',2)])
def test_extension_cannot_use_old_or_unrelated_grant(bounded,field,value):
    r=extended(bounded)
    with pytest.raises(c.DiagnosticDenied):replace(r,december_debug_call_budget=replace(r.december_debug_call_budget,**{field:value}))


def test_legacy20_remains20_and_missing_history_denied(bounded):
    r=target(bounded);assert r.december_debug_call_budget.cumulative_ceiling==20
    with pytest.raises(c.DiagnosticDenied):replace(r,december_debug_call_budget=replace(r.december_debug_call_budget,cumulative_ceiling=26))
    new=extended(bounded)
    with pytest.raises(c.DiagnosticDenied,match='historical'):reserve(bounded,new)
    with pytest.raises(c.DiagnosticDenied):replace(new,pm_approval_reference=r.pm_approval_reference)
    with pytest.raises(c.DiagnosticDenied):replace(new,december_debug_call_budget=None)


def test_new_fence_preserved_blocks_extension(bounded):
    f=bounded;seed_history(f);r=extended(f)
    with sqlite3.connect(f['path']) as db:
        db.execute("INSERT INTO attempts(campaign_id,request_id,outcome,items,usage_reserved,cost_reserved,usage_observed) VALUES('new-fence','unknown','UNKNOWN',1,1,1,'UNKNOWN')")
    before=rows(f)
    with pytest.raises(c.DiagnosticDenied):reserve(f,r)
    assert rows(f)==before


def test_unapproved_target_and_legacy_root_fallback_rejected(bounded):
    r=extended(bounded)
    with pytest.raises(c.DiagnosticDenied):replace(r,campaign_id='dec17-rca-demo-20261130-10')
    assert str(c.december_external_root(r.campaign_id)).endswith('-target08')


def test_exact_target08_scope_and_actual_five_file_binding(bounded):
    import os,json,hashlib
    from pathlib import Path
    from datetime import datetime,timezone
    r=extended(bounded);now=datetime.now(timezone.utc).isoformat()
    root=Path(os.environ['CLAIMS_FIRST_TEST_CANDIDATES'])
    scope=c.DecemberDemoExecutionScope(c.DECEMBER_EXECUTION_SCOPE,
        'APPROVE_DECEMBER_DEMO_EXECUTION','OFFLINE_FIXTURE',r.pm_approval_reference,
        r.spec_lead_identity,r.valid_from,r.expires_at,c.authorization_record_digest(r),r.source_revision,
        bounded['risk_value']['pricing_evidence']['account_reference'],'OFFLINE-ACCEPTANCE',r.spec_lead_identity,now,r.expires_at,
        r.campaign_id,'gemini-3.5-flash-lite','demo-google-gemini35-flash-lite-generation-profile-v1','6','v1beta',
        (1,1,1),c.DECEMBER_OPERATION_SCOPES,tuple(c.ExternalDemoCommitment(str(c.december_external_root(r.campaign_id)/name),
        c.DECEMBER_TARGET08_EXTERNAL_VERSIONS[name],hashlib.sha256((root/name).read_bytes()).hexdigest()) for name in sorted(c.DECEMBER_EXTERNAL_NAMES)))
    scope.matches_record(r,bounded['risk_value'])
    for bad in (replace(scope,generation_profile_version='5'),replace(scope,run_id=c.DECEMBER_DEBUG_TARGETS[3]),replace(scope,grant_reference='unrelated')):
        with pytest.raises(c.DiagnosticDenied):bad.matches_record(r,bounded['risk_value'])
    files=list(scope.external_files);files[0]=replace(files[0],path=str(c.DECEMBER_TARGET07_EXTERNAL_ROOT/Path(files[0].path).name))
    with pytest.raises(c.DiagnosticDenied):replace(scope,external_files=tuple(files)).matches_record(r,bounded['risk_value'])


def test_extension_atomic_duplicate_concurrency_and_final_guard(bounded):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    f=bounded;seed_history(f);r=extended(f);barrier=Barrier(2)
    def attempt(n):
        barrier.wait()
        try:
            reserve(f,r,'parallel-'+str(n));return 'RESERVED'
        except c.DiagnosticDenied:return 'DENIED'
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(attempt,range(2)))==['DENIED','RESERVED']
    with sqlite3.connect(f['path']) as db:
        row=db.execute('SELECT request_id FROM attempts WHERE campaign_id=?',(r.campaign_id,)).fetchone()
    f['store'].revalidate_december_review(r,row[0],items=1,usage_units=8192,cost_micro_units=1)
    with sqlite3.connect(f['path']) as db:
        assert c._check_december_debug_budget(db,r,pending=False)['conservative_occupancy']==23
