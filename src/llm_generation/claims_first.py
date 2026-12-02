"""Versioned Provider contract and pure composition into the existing Native v1.

This is input decoding, never repair of a legacy Result response. Every supplied
claim/reference is retained or the entire response is rejected. Final public
Evidence/Knowledge validation remains mandatory before commit.
"""
from copy import deepcopy
import json

from rca_shared.claim_types import ClaimCategory
from rca_persistence.contracts import EvidentialSupport

IDENTITY = "spec015-rca-claims-first-v1"
VERSION = "1"
PROFILE_VERSION = "6"


def wire_schema():
    from .schema import demo_wire_json_schema_v1
    schema = deepcopy(demo_wire_json_schema_v1())
    props = schema['properties']
    props['schema_identity']['enum'] = [IDENTITY]
    props['schema_version']['enum'] = [VERSION]
    # Native v1 has no causal proof authority: don't ask the Provider to choose
    # an IDENTIFIED value that final validation can never admit for this profile.
    props['diagnostic_conclusion']['enum'] = ['MOST_SUPPORTED', 'INCONCLUSIVE']
    for key in ('summary', 'severity_assessment', 'evidence_completeness', 'knowledge_gap', 'evidence_references'):
        del props[key]
    props['evidence_reference_ids'] = {'type': 'array', 'items': {'type': 'string'}}
    claim = props['claims']['items']['properties']
    claim['text'] = {'anyOf': [{'type': 'string'}, {'type': 'null'}]}
    hypothesis = props['hypotheses']['items']
    hypothesis['properties'] = {'claim_ids': hypothesis['properties']['claim_ids']}
    hypothesis['required'] = ['claim_ids']
    for name in ('remediation', 'prevention'):
        item = props[name]['items']
        item['properties'] = {'claim_ids': item['properties']['claim_ids']}
        item['required'] = ['claim_ids']
    schema['required'] = list(props)
    return schema


def prompt_rules(config):
    rules = dict(provider_contract=IDENTITY + '@' + VERSION, native_result='spec015-rca-result-v1@1',
        bounds=dict(hypotheses=config.bounds.maximum_hypotheses, claims=config.bounds.maximum_claims,
                    arrays=64, native_text_bytes=4096), rules=[
        'Return exactly the supplied Claims-first schema. Never emit presentation text fields or duplicate keys.',
        'Choose actual evidence_reference_ids from the admitted catalog. References, hashes, paths, snapshots are resolved by the host, never guessed.',
        'OBSERVED_FACT: text MUST be null; exactly one supporting evidence ID, no contradiction, no knowledge IDs, evidential_support null. Native text is derived losslessly from that admitted fact.',
        'ANALYTICAL_INFERENCE: write your analysis text with explicit uncertainty, nonempty support and a non-null LOW/MEDIUM/HIGH grade. Support and contradiction sets must be disjoint; never invent counter-evidence or causal certainty.',
        'Summary/severity claim_ids and hypothesis claim_ids must be nonempty and reference factual/inference claims only. Hypotheses are ordered by you; rank, support unions and conservative support grade are derived from covered claims.',
        'Each guidance selects nonempty homogeneous guidance claim_ids. KNOWLEDGE_BACKED_GUIDANCE requires actual knowledge references; MODEL_SUGGESTED_GUIDANCE has none. Host derives source and reference union, never evidence.',
        'Every claim ID and reference ID is unique. All references must resolve in the exact input catalogs and snapshot lineage. Do not omit required evidence or fabricate facts, causes, knowledge, or SOP authority.',
        'Knowledge Gap/NO_MATCH: no knowledge references or SOP-backed guidance. INCONCLUSIVE is valid when evidence cannot distinguish hypotheses. MOST_SUPPORTED requires a supported non-LOW inference in the top hypothesis, whose derived grade must be strictly stronger than EVERY other hypothesis (LOW < MEDIUM < HIGH). Equal grades provide no machine-verifiable advantage: use INCONCLUSIVE without inflating grades or reordering output to obtain a pass. IDENTIFIED is unavailable without causal proof.',
        'Limitations must disclose uncertainty; do not inflate support grades to obtain a conclusion. No ground truth/evaluation context, secrets, or unapproved SOP content.',
    ])
    if config.pin.profile.version == '7':
        rules['rules'].append('Knowledge references must copy the exact reference fields from knowledge_reference_catalog. Only entries marked sop_backed_eligible may support SOP_BACKED guidance. Applicability and source authority do not prove a cause. Do not invent missing provenance or expand the authorized outbound scope.')
    return rules


def compose(value, source):
    from .schema import _object, _items, _strings, StructuredOutputError
    from .contracts import Claim, EvidenceReference, KnowledgeReference
    from .service import _grounding_reference_catalog
    schema = wire_schema()
    data = deepcopy(_object(value, set(schema['properties']), 'claims-first result'))
    if (data['schema_identity'], data['schema_version'], data['contract_version']) != (IDENTITY, VERSION, '1'):
        raise StructuredOutputError('claims-first schema mismatch')
    if data['diagnostic_conclusion'] == 'INCONCLUSIVE' and not _items(data['limitations'],64,'limitations'):
        raise StructuredOutputError('claims-first inconclusive requires uncertainty disclosure')
    catalog = {f['reference_id']: f for f in _grounding_reference_catalog(source)}
    ids = _strings(data.pop('evidence_reference_ids'), 'evidence_reference_ids')
    if len(set(ids)) != len(ids) or any(i not in catalog for i in ids):
        raise StructuredOutputError('claims-first evidence reference unresolved')
    data['evidence_references'] = [{k: v for k,v in catalog[i].items() if k != 'observed_fact_text'} for i in ids]
    for item in data['evidence_references']:
        EvidenceReference(**item)
    knowledge = _items(data['knowledge_references'],64,'knowledge references')
    knowledge_ids = set()
    for item in knowledge:
        ref = KnowledgeReference(**_object(item,set(KnowledgeReference.__dataclass_fields__),'knowledge reference'))
        if ref.reference_id in knowledge_ids or ref.knowledge_snapshot_id != source.knowledge_snapshot_id:
            raise StructuredOutputError('claims-first knowledge lineage mismatch')
        knowledge_ids.add(ref.reference_id)
    claims = {}
    for item in _items(data['claims'],64,'claims'):
        _object(item,set(Claim.__dataclass_fields__) - {'causal_assertion'},'claim')
        category = ClaimCategory(item['category'])
        support = _strings(item['supporting_evidence_ids'],'support')
        contradiction = _strings(item['contradicting_evidence_ids'],'contradiction')
        knowledge_refs = _strings(item['knowledge_reference_ids'],'knowledge')
        if not set(support + contradiction) <= set(ids) or not set(knowledge_refs) <= knowledge_ids or set(support) & set(contradiction):
            raise StructuredOutputError('claims-first unresolved or contradictory references')
        if category is ClaimCategory.OBSERVED_FACT:
            if item['text'] is not None or len(support) != 1 or contradiction:
                raise StructuredOutputError('claims-first observed fact contract')
            item['text'] = catalog[support[0]]['observed_fact_text']
        claim = Claim(item['claim_id'],category,item['text'],support,contradiction,knowledge_refs,
                      None if item['evidential_support'] is None else EvidentialSupport(item['evidential_support']))
        if claim.claim_id in claims:
            raise StructuredOutputError('claims-first duplicate claim identity')
        claims[claim.claim_id] = claim

    def covered(raw_ids, *, guidance=False):
        chosen = _strings(raw_ids,'claim_ids')
        if not chosen or any(i not in claims for i in chosen):
            raise StructuredOutputError('claims-first claim coverage unresolved')
        items = [claims[i] for i in chosen]
        allowed = {ClaimCategory.MODEL_SUGGESTED_GUIDANCE,ClaimCategory.KNOWLEDGE_BACKED_GUIDANCE} if guidance else {ClaimCategory.OBSERVED_FACT,ClaimCategory.ANALYTICAL_INFERENCE}
        if any(c.category not in allowed for c in items):
            raise StructuredOutputError('claims-first presentation category mismatch')
        return items

    def union(items,key):
        return list(dict.fromkeys(i for c in items for i in getattr(c,key)))
    def text(items):
        return '; '.join(c.text for c in items)
    for field, ids_field in [('summary','summary_claim_ids'),('severity_assessment','severity_claim_ids')]:
        data[field] = text(covered(data[ids_field]))
    for index,item in enumerate(_items(data['hypotheses'],64,'hypotheses'),1):
        _object(item,{'claim_ids'},'hypothesis')
        items = covered(item['claim_ids'])
        inference = [c for c in items if c.category is ClaimCategory.ANALYTICAL_INFERENCE]
        # No inference => LOW, not a promoted factual observation.
        grade = min((c.evidential_support for c in inference),key=lambda x: ['LOW','MEDIUM','HIGH'].index(x.value)) if inference else EvidentialSupport.LOW
        support, contradiction = union(items,'supporting_evidence_ids'),union(items,'contradicting_evidence_ids')
        if set(support) & set(contradiction):
            raise StructuredOutputError('claims-first hypothesis support contradiction conflict')
        item.update(rank=index,statement=text(items),reasoning_summary=text(items),evidential_support=grade.value,
                    supporting_evidence_ids=support,contradicting_evidence_ids=contradiction,knowledge_reference_ids=union(items,'knowledge_reference_ids'))
    for name in ('remediation','prevention'):
        for item in _items(data[name],64,name):
            _object(item,{'claim_ids'},'guidance')
            items = covered(item['claim_ids'],guidance=True)
            if len({c.category for c in items}) != 1:
                raise StructuredOutputError('claims-first mixed guidance authority')
            item.update(description=text(items),source='SOP_BACKED' if items[0].category is ClaimCategory.KNOWLEDGE_BACKED_GUIDANCE else 'MODEL_SUGGESTED',knowledge_reference_ids=union(items,'knowledge_reference_ids'))
    data['evidence_completeness'] = json.loads(source.evidence_projection)['completeness']
    data['knowledge_gap'] = json.loads(source.knowledge_projection)['knowledge_gap']
    data['schema_identity'],data['schema_version'] = source.pin.result_schema.identity,source.pin.result_schema.version
    return data
