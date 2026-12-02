"""Positive knowledge preparation: TEMP Native stores, fake public C, no network."""
from copy import deepcopy
from dataclasses import replace,asdict
from datetime import datetime,timezone
from pathlib import Path
from types import SimpleNamespace
import json,os,socket
import pytest
from test_llm_generation_phase2 import case,_provenance
from _knowledge_snapshot_testkit import environment as knowledge_environment,request,limits
from test_llm_generation_service import environment
from llm_generation.config import load_generation_config,parse_generation_config
from llm_generation.contracts import ValidationFact,InvocationMetadata
from llm_generation.service import canonical_knowledge_projection,ProviderResponse,_grounding_reference_catalog
from llm_generation.schema import parse_structured_output
from llm_generation.validation import validate_generation_result,GenerationValidationError
from llm_generation.projection import project_artifact
from llm_generation.sqlite_store import CandidateDStore
from knowledge_index.contracts import KnowledgeSnapshotKey,KnowledgeReadResult,KnowledgeReadStatus,RetrievalResolution
from rca_persistence.contracts import GenerationProvenance

SOP_CONFIG_FIXTURE = {'version': '3.0', 'provider': 'google', 'model': 'gemini-3.5-flash-lite', 'profile': {'identity': 'demo-google-gemini35-flash-lite-generation-profile-v1', 'version': '7'}, 'prompt': {'identity': 'spec016-rca-prompt-v1', 'version': '6'}, 'result_schema': {'identity': 'spec015-rca-result-v1', 'version': '1'}, 'configuration': {'identity': 'cfg_99ac17436a971d82becd2ed03ecb4cb108e778e442d1bf67f815ec8e0ed2e8a5', 'version': '7'}, 'bounds': {'maximum_request_bytes': 32768, 'maximum_input_bytes': 32768, 'maximum_output_bytes': 32768, 'maximum_input_tokens': 16384, 'maximum_output_tokens': 4096, 'maximum_total_tokens': 20480, 'timeout_seconds': 30, 'maximum_invocations': 1, 'maximum_rate_units': 32768, 'maximum_quota_units': 32768, 'maximum_cost_units': 32768, 'maximum_resource_units': 32768, 'maximum_hypotheses': 8, 'maximum_claims': 32, 'maximum_text_bytes': 32768}, 'hidden_retries_disabled': True, 'prompt_template': 'Analyze admitted evidence using only the versioned Claims-first structured contract. Generate analysis claims and select claim references; Native composition derives observations and presentation losslessly. Preserve uncertainty, knowledge gaps, source authority and reference integrity. Do not invent evidence, causal proof or SOP authority. For knowledge-backed guidance use only the exact admitted knowledge_reference_catalog and its SOP eligibility; applicable runbook guidance is not proof of incident cause.', 'result_schema_commitment': '313b5eaee377a9fce682e214539641439b10f55432ba5bb3fb8b5b211754d3d7', 'configuration_commitment': '99ac17436a971d82becd2ed03ecb4cb108e778e442d1bf67f815ec8e0ed2e8a5', 'provider_wire_schema': {'identity': 'spec015-rca-claims-first-v1', 'version': '1'}, 'provider_wire_schema_commitment': '0a7fb629360f7fa8e0bf6741346df02cde165163fbee370908b76e39a237d425'}

PRIOR_CONFIG_FIXTURE = {'version': '3.0', 'provider': 'google', 'model': 'gemini-3.5-flash-lite', 'profile': {'identity': 'demo-google-gemini35-flash-lite-generation-profile-v1', 'version': '6'}, 'prompt': {'identity': 'spec016-rca-prompt-v1', 'version': '5'}, 'result_schema': {'identity': 'spec015-rca-result-v1', 'version': '1'}, 'configuration': {'identity': 'cfg_bc29f6566781e000531ca8f6e240245b15782b03ddad580cef78cabe8069dff3', 'version': '6'}, 'bounds': {'maximum_request_bytes': 32768, 'maximum_input_bytes': 32768, 'maximum_output_bytes': 32768, 'maximum_input_tokens': 16384, 'maximum_output_tokens': 4096, 'maximum_total_tokens': 20480, 'timeout_seconds': 30, 'maximum_invocations': 1, 'maximum_rate_units': 32768, 'maximum_quota_units': 32768, 'maximum_cost_units': 32768, 'maximum_resource_units': 32768, 'maximum_hypotheses': 8, 'maximum_claims': 32, 'maximum_text_bytes': 32768}, 'hidden_retries_disabled': True, 'prompt_template': 'Analyze admitted evidence using only the versioned Claims-first structured contract. Generate analysis claims and select claim references; Native composition derives observations and presentation losslessly. Preserve uncertainty, knowledge gaps, source authority and reference integrity. Do not invent evidence, causal proof or SOP authority.', 'result_schema_commitment': '313b5eaee377a9fce682e214539641439b10f55432ba5bb3fb8b5b211754d3d7', 'configuration_commitment': 'bc29f6566781e000531ca8f6e240245b15782b03ddad580cef78cabe8069dff3', 'provider_wire_schema': {'identity': 'spec015-rca-claims-first-v1', 'version': '1'}, 'provider_wire_schema_commitment': '0a7fb629360f7fa8e0bf6741346df02cde165163fbee370908b76e39a237d425'}

@pytest.fixture(autouse=True)
def sealed(monkeypatch):
    def no(*a,**k):raise AssertionError('network forbidden')
    monkeypatch.setattr(socket.socket,'connect',no);monkeypatch.setattr(socket,'getaddrinfo',no)

@pytest.fixture
def flow(case,tmp_path):
    cfg=(load_generation_config(os.environ['SOP_OFFLINE_CONFIG']) if os.environ.get('SOP_OFFLINE_CONFIG') else parse_generation_config(deepcopy(SOP_CONFIG_FIXTURE)));case.config=cfg
    root=tmp_path/'c';root.mkdir();store,_,_,_,service=knowledge_environment(root)
    snapshot=service.resolve(request('positive-only-fixture'),limits()).snapshot
    assert snapshot.resolution is RetrievalResolution.MATCH
    chunk=replace(snapshot.chunks[0],knowledge_type='SOP',guidance_authority='SOP_BACKED_ELIGIBLE',sop_backed_eligible=True)
    snapshot=replace(snapshot,schema_version='1.1',chunks=(chunk,));provenance=_provenance(snapshot,chunk)
    source=replace(case.content.input,pin=cfg.pin,knowledge_snapshot_id=snapshot.snapshot_key.value,knowledge_resolution=RetrievalResolution.MATCH)
    view=case.attempts.get_attempt_lineage(source.try_identity.attempt_id)
    lineage=replace(view.attempt.lineage,knowledge_snapshot_id=snapshot.snapshot_key.value,
        generation_provenance=GenerationProvenance(cfg.pin.provider,cfg.pin.model,cfg.pin.prompt.identity,cfg.pin.configuration.identity,cfg.pin.profile.identity))
    case.attempts=SimpleNamespace(get_attempt_lineage=lambda _:replace(view,attempt=replace(view.attempt,lineage=lineage)))
    case.knowledge=SimpleNamespace(read_snapshot=lambda _:KnowledgeReadResult(KnowledgeReadStatus.FOUND,snapshot),
        read_provenance=lambda _:KnowledgeReadResult(KnowledgeReadStatus.FOUND,provenance))
    case.content=replace(case.content,input=source,knowledge_gap=False,validation_facts=(ValidationFact('schema','1',cfg.result_schema_commitment),))
    g,fake,grant,resources=environment(case,tmp_path/'d')
    source=replace(case.content.input,knowledge_projection=canonical_knowledge_projection(snapshot,provenance,reference_catalog=True))
    case.source=source;case.content=replace(case.content,input=source)
    case.g,case.fake,case.grant,case.resources=g,fake,grant,resources
    case.snapshot=snapshot;case.provenance=provenance
    catalog=json.loads(source.knowledge_projection)['knowledge_reference_catalog'];ref=catalog[0]['reference']
    case.data=dict(schema_identity='spec015-rca-claims-first-v1',schema_version='1',contract_version='1',
        summary_claim_ids=['obs'],severity_claim_ids=['inference'],diagnostic_conclusion='INCONCLUSIVE',
        hypotheses=[dict(claim_ids=['inference'])],remediation=[dict(claim_ids=['sop'])],prevention=[],
        limitations=['Applicable guidance does not establish incident cause.'],evidence_reference_ids=['e1'],knowledge_references=[ref],claims=[
        dict(claim_id='obs',category='OBSERVED_FACT',text=None,supporting_evidence_ids=['e1'],contradicting_evidence_ids=[],knowledge_reference_ids=[],evidential_support=None),
        dict(claim_id='inference',category='ANALYTICAL_INFERENCE',text='The observed event requires further investigation.',supporting_evidence_ids=['e1'],contradicting_evidence_ids=[],knowledge_reference_ids=[],evidential_support='LOW'),
        dict(claim_id='sop',category='KNOWLEDGE_BACKED_GUIDANCE',text='Review the applicable admitted runbook before applying changes.',supporting_evidence_ids=[],contradicting_evidence_ids=[],knowledge_reference_ids=['k1'],evidential_support=None)])
    try:yield case
    finally:store.close()

def validated(f,data):
    c=parse_structured_output(data,f.source,f.config,InvocationMetadata(1,100,30,130,2))
    return validate_generation_result(c,f.config,f.attempts,f.evidence,f.knowledge)


def test_new_catalog_is_opt_in_and_admission_bound(flow):
    historical=canonical_knowledge_projection(flow.snapshot,flow.provenance)
    assert 'knowledge_reference_catalog' not in json.loads(historical)
    assert 'knowledge_reference_catalog' in json.loads(flow.source.knowledge_projection)
    stale=replace(flow.source,knowledge_projection=historical)
    receipt=flow.g.execute(stale,flow.config,flow.grant,flow.resources)
    assert receipt.result is None and receipt.failure is not None
    assert not flow.fake.calls

def test_positive_sop_native_generation_durable_a_e_publication(flow,tmp_path):
    from rca_persistence import SqliteRcaStore
    from rca_persistence.contracts import (CreateAggregateRequest,AdmitAttemptRequest,LogicalTryOutcome,LogicalTryResultKind,
        AdmittedRetryDisposition,PublicationTargetIdentity)
    from rca_integration import RcaPublicationCoordinator
    from test_incident_rca_publication import _seed
    now=datetime.now(timezone.utc)
    flow.fake.outcome=ProviderResponse(json.dumps(flow.data),InvocationMetadata(1,100,30,130,2))
    receipt=flow.g.execute(flow.source,flow.config,flow.grant,flow.resources)
    assert receipt.result is not None and receipt.failure is None
    result=receipt.result;artifact=project_artifact(result)
    assert artifact.remediation_actions[0].source.value=='SOP_BACKED' and not artifact.knowledge_gap
    assert CandidateDStore(flow.g.store.path,resource_config_path=flow.g.store.resource_config_path).result(result.validated_result_id).value==result
    lineage=flow.attempts.get_attempt_lineage(flow.source.try_identity.attempt_id).attempt.lineage
    incident_root=tmp_path/'incident';incident_root.mkdir();_,incidents,manager=_seed(incident_root)
    a=SqliteRcaStore(tmp_path/'a.sqlite')
    try:
        a.create_or_discover_aggregate(CreateAggregateRequest('create',lineage.aggregate_id,'INC-1',now))
        a.admit_attempt(AdmitAttemptRequest('admit',lineage,now));a.mark_attempt_generating('generating',lineage.attempt_id,now)
        a.record_try_outcome('outcome',LogicalTryOutcome(flow.source.try_identity,LogicalTryResultKind.VALIDATED_RESULT,AdmittedRetryDisposition.NON_RETRYABLE,now,result.validated_result_id))
        target=PublicationTargetIdentity('pub-sop',lineage.aggregate_id,'INC-1','version-sop',None)
        a.commit_validated_artifact('commit',lineage.attempt_id,artifact,target,now)
        assert RcaPublicationCoordinator(a,manager,incidents).publish('pub-sop',now).disposition.value=='APPLIED'
        assert a.get_current(lineage.aggregate_id).artifact==artifact
        assert incidents.get_rca_relationship('INC-1').current_version_id=='version-sop'
    finally:a.close();incidents.close()
    with SqliteRcaStore(tmp_path/'a.sqlite') as reopened:assert reopened.get_artifact('version-sop')==artifact
    replay=flow.g.execute(flow.source,flow.config,flow.grant,flow.resources)
    assert replay.result==result and len(flow.fake.calls)==1

@pytest.mark.parametrize('field',['content_commitment','metadata_commitment','document_id','knowledge_snapshot_id'])
def test_forged_knowledge_reference_rejected(flow,field):
    d=deepcopy(flow.data);d['knowledge_references'][0][field]='0'*64 if 'commitment' in field else 'wrong'
    with pytest.raises((ValueError,GenerationValidationError)):validated(flow,d)

def test_ineligible_or_not_included_knowledge_rejected(flow):
    provenance=replace(flow.provenance,chunks=(replace(flow.provenance.chunks[0],sop_backed_eligible=False),))
    flow.knowledge.read_provenance=lambda _:KnowledgeReadResult(KnowledgeReadStatus.FOUND,provenance)
    with pytest.raises(GenerationValidationError):validated(flow,flow.data)
    provenance=replace(provenance,chunks=(replace(provenance.chunks[0],included=False),))
    with pytest.raises(GenerationValidationError):validated(flow,flow.data)

def test_nomatch_model_suggestion_remains_valid(flow,tmp_path):
    root=tmp_path/'nomatch';root.mkdir();store,_,_,_,service=knowledge_environment(root,candidate_score=0.1)
    try:
        snapshot=service.resolve(request('nomatch-independent-fixture'),limits()).snapshot
        assert snapshot.resolution is RetrievalResolution.NO_MATCH
        provenance=_provenance(snapshot)
        flow.knowledge.read_snapshot=lambda _:KnowledgeReadResult(KnowledgeReadStatus.FOUND,snapshot)
        flow.knowledge.read_provenance=lambda _:KnowledgeReadResult(KnowledgeReadStatus.FOUND,provenance)
        view=flow.attempts.get_attempt_lineage(flow.source.try_identity.attempt_id)
        lineage=replace(view.attempt.lineage,knowledge_snapshot_id=snapshot.snapshot_key.value)
        flow.attempts.get_attempt_lineage=lambda _:replace(view,attempt=replace(view.attempt,lineage=lineage))
        source=replace(flow.source,knowledge_snapshot_id=snapshot.snapshot_key.value,knowledge_resolution=snapshot.resolution,
            knowledge_projection=canonical_knowledge_projection(snapshot,provenance,reference_catalog=True))
        d=deepcopy(flow.data);d['knowledge_references']=[]
        d['claims'][-1].update(category='MODEL_SUGGESTED_GUIDANCE',knowledge_reference_ids=[],text='Collect additional approved evidence before proposing actions.')
        flow.fake.outcome=ProviderResponse(json.dumps(d),InvocationMetadata(1,100,30,130,2))
        result=flow.g.execute(source,flow.config,flow.grant,flow.resources).result
        assert result is not None and result.content.knowledge_gap
        assert project_artifact(result).remediation_actions[0].source.value=='MODEL_SUGGESTED'
    finally:store.close()

@pytest.mark.parametrize('field,value',[
 ('document_status','INACTIVE'),('approval_state','PENDING'),('production_eligible',False),
 ('outbound_eligible',False),('guidance_authority','CONTEXTUAL_ONLY')])
def test_governance_never_granted_by_similarity(field,value):
    from knowledge_index.contracts import DocumentStatus,SourceClassification,RetrievalApplicability
    from knowledge_index.retrieval_resolution import derive_sop_backed_eligibility
    fields=dict(document_status=DocumentStatus.ACTIVE,approval_state='APPROVED',production_eligible=True,
        source_classification=SourceClassification.APPROVED_OPERATIONAL_KNOWLEDGE,outbound_eligible=True,
        knowledge_type='SOP',guidance_authority='SOP_BACKED_ELIGIBLE')
    assert derive_sop_backed_eligibility(SimpleNamespace(**fields),RetrievalApplicability.DIRECT)
    fields[field]=value
    assert not derive_sop_backed_eligibility(SimpleNamespace(**fields),RetrievalApplicability.DIRECT)

def test_versioned_query_scope_is_context_not_cause_or_grant(flow):
    from runtime_orchestration.knowledge_query import query_from_scoped_evidence,query_from_evidence
    from knowledge_index.contracts import QueryFilter
    snapshot=flow.evidence.resolve_snapshot(flow.source.evidence_snapshot_id)
    values=dict(component_service_scope='api_database_request_chain',dependency_role_scope='database_downstream_dependency',
        operational_domain='database.application_reliability',problem_failure_class='database_slow_query_api_timeout')
    filters=tuple(QueryFilter(k,v) for k,v in sorted(values.items()))
    q=query_from_scoped_evidence(snapshot.incident_id,snapshot,context_reference='PM-OPERATIONAL-CONTEXT-CANDIDATE',scope_filters=filters)
    assert q.filters==filters and query_from_evidence(snapshot.incident_id,snapshot).filters==()
    with pytest.raises(ValueError):query_from_scoped_evidence(snapshot.incident_id,snapshot,context_reference='expected-root-cause',scope_filters=filters)
    with pytest.raises(ValueError):query_from_scoped_evidence(snapshot.incident_id,snapshot,context_reference='context',scope_filters=filters[:-1])

def test_old_profile_and_positive_live_scope_remain_unchanged():
    from llm_generation.service import prompt_contract_commitment
    from knowledge_index import gemini_diagnostic_controls as c
    old=(load_generation_config(os.environ['SOP_PRIOR_CONFIG']) if os.environ.get('SOP_PRIOR_CONFIG') else parse_generation_config(deepcopy(PRIOR_CONFIG_FIXTURE)))
    assert prompt_contract_commitment(old)=='468aabcfd7c607dd22005e8a3b41406945f39c97c46467b843d7864d738a47a9'
    assert c.DECEMBER_DEBUG_TARGETS[-1]=='dec17-rca-demo-20261130-09'
    with pytest.raises(c.DiagnosticDenied):c.december_external_root(c.DECEMBER_DEBUG_TARGETS[-1])


@pytest.mark.parametrize('wrong', [False,True])
def test_perfect_similarity_never_overrides_missing_or_wrong_applicability(wrong):
    from knowledge_index.contracts import ApplicabilityPolicy,MetadataItem,QueryFilter,RetrievalScoreDirection,RetrievalApplicability
    from knowledge_index.retrieval_resolution import derive_applicability_provenance
    policy=ApplicabilityPolicy('isolated-applicability','1',('component_service_scope',),0.8,0.5,0.2)
    metadata=(MetadataItem('component_service_scope','api_database_request_chain'),)
    filters=(QueryFilter('component_service_scope','unrelated_service'),) if wrong else ()
    applicability,_,_,rules=derive_applicability_provenance(1.0,metadata,filters,policy,RetrievalScoreDirection.HIGHER_IS_BETTER)
    assert applicability is RetrievalApplicability.NONE
    assert not rules[0].matched
