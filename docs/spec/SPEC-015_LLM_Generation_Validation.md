# SPEC-015 — LLM Generation & Validation

## Engineering Specification v1.1

---

## 文件資訊

| 欄位 | 內容 |
|---|---|
| Document ID | SPEC-015 |
| Document Name | LLM Generation & Validation |
| Version | 1.1 |
| Status | Implemented |
| Candidate | Candidate D |
| Requirement Authority | PRD-004 v1.0 Approved |
| Upstream Engineering Contracts | SPEC-012, SPEC-013, SPEC-014, SPEC-011, SPEC-008 current approved contracts |
| Date | 2026-09-27 |
| Approval Date | 2026-09-27 |

### Change History

| Version | Date | Status | Changes |
|---|---|---|---|
| 0.1 | 2026-09-27 | Draft | Phase 2 initial Engineering Contract draft；formalized Frozen D1–D8 plus D1-4／G1–G9；Phase 3 semantic review completed；F-001 identified |
| 1.0 | 2026-09-27 | Approved — Implementation Pending | Phase 4 narrow editorial patch completed；F-001 closed；Phase 3 re-review PASS；no blocker／major／minor findings remain；D1–D8 and G1–G9 preserved；approved as Candidate-D implementation baseline；implementation has not started |
| 1.1 | 2026-09-29 | Implemented — Documentation-only Closure | Post-integration reconciliation：記錄Candidate-D approved scope已實作、Same-Try corrective已完成並整合至develop；保留v1.0 Approved normative baseline、Frozen D1～D8、G1～G9及Approved Acceptance Criteria語意。 |

### Status Honesty

SPEC-015 v1.0 Approved Engineering Contract持續作為normative baseline；v1.1只記錄documentation-only implementation closure，Current Status為`Implemented`。Current repository已完成Candidate A～E；Candidate E／SPEC-016在SPEC-011 singular Runtime內消費Candidate-D public result／failure／Same-Try safety facts，不取代Candidate D generation／validation authority。Candidate F evaluation仍Pending。`Implemented`只表示Candidate-D approved scope已實作並驗證，不表示Live Gemini PASS、Candidate F implemented、final RCA／RAG evaluation complete或Production Ready。

---

# 0. Purpose, Authority and Decision Traceability

## 0.1 Purpose

本SPEC定義Candidate D如何消費immutable Evidence Snapshot與Knowledge Snapshot，執行bounded structured generation，驗證schema、reference、grounding及guidance authority，並建立immutable、可恢復、可由SPEC-012 Artifact handoff消費的`ValidatedGenerationResult`。

Candidate D的核心責任句為：

> **Generate from exact frozen inputs, validate every authoritative claim boundary, and publish only a typed immutable result.**

Candidate D不是RCA Runtime、Try ledger、Evidence authority、Knowledge authority、Incident authority或publication coordinator。

## 0.2 Authority Hierarchy

本SPEC依下列順序解讀：

1. PRD-004 v1.0 Approved；
2. SPEC-012、SPEC-013、SPEC-014、SPEC-011、SPEC-008 current approved contracts；
3. Frozen SPEC-015 Engineering Decisions D1／D7／D2／D3／D4／D5／D6／D8；
4. current repository implementation reality；
5. DDS、Runtime documentation及README。

Repository reality不得反向改寫Approved semantics。本SPEC不得修改upstream authority；若實作發現無法在public semantic ports下滿足本契約，必須停止並進行governed reconciliation，不得direct-read private persistence。

## 0.3 Frozen Decision Traceability

| Decision | Frozen allocation | Normative sections |
|---|---|---|
| D1 | Candidate D durable owns immutable validated-result content truth；A仍唯一擁有Try terminal outcome/history | 5, 6, 17, 21, 23 |
| D1-4 | Raw provider request/response不是primary authority；normal path不要求durable保存 | 6, 14, 15, 25 |
| D7 | Logical Try與physical invocation分離；same-Try eligibility不是第四種retry disposition | 18, 19, 22 |
| D2 | Versioned structured result、bounded claims及lossless Artifact projection | 5, 7, 8, 11 |
| D3 | Versioned Evidence reference、deterministic Observed Fact及grounding | 8, 9 |
| D4 | Exact Knowledge provenance、SOP authority及degraded behavior | 10 |
| D5 | Caller-selected exact Profile admission與continuity；no fallback | 12, 13, 14, 15 |
| D6 | One-invocation bounds、typed failure class及three-state retry safety | 16, 17 |
| D8 | Candidate-D-local readiness、integrity及D-owned recovery facts | 20, 21 |

上述決策均為Frozen。本Approved contract只formalize observable semantics，不重新提出alternatives。

---

# 1. Scope and Non-goals

## 1.1 In Scope

- Structured generation input admission。
- Versioned prompt、result schema、generation configuration及Profile continuity。
- Gemini provider adapter boundary，但不耦合RCA domain contract至Gemini response shape。
- One-invocation request、input、output、token、timeout及resource safety bounds。
- Structured parse、schema、reference、grounding、claim及guidance validation。
- Immutable `ValidatedGenerationResult` identity、durability、replay及recovery reads。
- Typed Candidate-D failure class及`RETRYABLE / NON_RETRYABLE / REPAIR_REQUIRED` retry safety。
- Same-Try physical reinvocation safety classification。
- Deterministic lossless projection至SPEC-012 `RcaArtifact` semantic content。
- Candidate-D-local readiness、integrity及recovery enumeration。
- Secret、outbound data及Ground Truth isolation。
- Bounded sanitized observability facts。

## 1.2 Non-goals

本SPEC不定義或實作：

- Aggregate、Attempt或Logical Try terminal outcome persistence；
- Runtime work、retry budget、backoff、wake time、exhaustion或scheduler；
- Candidate E cross-domain orchestration、publication或reconciliation；
- Candidate F evaluation、quality metrics或Ground Truth；
- Evidence collection、Revision或Materiality；
- Knowledge retrieval、applicability、Snapshot或Corpus governance；
- Incident mutation、Current relationship或lifecycle；
- automatic remediation；
- multiple-provider failover；
- raw provider response作primary authority；
- production credential registry、key selection或secret lifecycle。

---

# 2. Candidate-D Ownership Boundary

## 2.1 Candidate D Owns

Candidate D是下列facts的唯一domain authority：

- immutable ValidatedGenerationResult content；
- stable opaque `validated_result_id`及semantic commitment；
- result schema／contract version；
- exact generation input lineage retained by the result；
- validation facts and validation success；
- typed generation/provider/validation failure content；
- retry-safety classification；
- same-Try physical reinvocation safety classification；
- generation-specific Profile/capability admission；
- one-invocation safety bounds；
- deterministic Artifact semantic projection。

## 2.2 Referenced Authorities

| Domain truth | Sole authority | Candidate-D behavior |
|---|---|---|
| Aggregate／Attempt／Try outcome/history／Version／Artifact persistence | SPEC-012 | Read/reference approved lineage；never create competing truth |
| Evidence Snapshot／Revision／completeness／Materiality | SPEC-013 | Consume exact public reads；never mutate or recompute authority |
| Knowledge Snapshot／MATCH／NO_MATCH／applicability／guidance authority | SPEC-014 | Consume exact public reads；never upgrade or reinterpret authority |
| Retry timing／budget／next Try／clock／recovery execution | SPEC-011 | Return typed facts only；never schedule |
| Incident／RCA relationship | SPEC-008 | No direct mutation or private read |
| Cross-domain completion／publication | Candidate E | Expose D-owned facts for fresh-read reconciliation |

## 2.3 Explicit Authority Guardrails

Candidate D不得建立第二套Try outcome authority、Try ledger、Runtime retry database、Attempt allocator、Incident relationship、Evidence store或Knowledge store。D-side result或failure existence不宣告A-side Try已terminal，也不宣告Artifact或publication已完成。

---

# 3. Terminology and Closed Semantic Sets

| Term | Meaning |
|---|---|
| Structured Generation Input | Exact admitted references and bounded renderable content for one Attempt／Try execution |
| Physical Invocation | One bounded external provider call；not a Logical Try identity |
| ValidatedGenerationResult | Immutable Candidate-D-owned successful structured result after all validation gates |
| Validation Fact | Bounded non-secret evidence proving which versioned validations ran and passed |
| Evidence Reference | Versioned path and commitment into one exact Evidence Snapshot |
| Knowledge Reference | Exact typed identity and immutable provenance from one Knowledge Snapshot |
| Artifact Projection | Deterministic lossless mapping from one validated result to SPEC-012 Artifact semantics |
| Same-Try Reinvocation Eligibility | D-owned safety fact about possible physical reinvocation；not execution authorization |

Closed upstream retry disposition remains:

```text
RETRYABLE | NON_RETRYABLE | REPAIR_REQUIRED
```

No fourth upstream retry disposition is legal。

---

# 4. Structured Generation Input Contract

## 4.1 Required Semantic Inputs

One generation input must identify at least:

- `attempt_id` and `try_ordinal`；
- exact Evidence Snapshot and Evidence Revision identities；
- exact Knowledge Snapshot identity and typed resolution；
- provider, model and selected non-secret Profile identity；
- stable prompt identity/version；
- result schema identity/version；
- generation configuration identity/version；
- versioned one-invocation bounds；
- approved bounded Evidence and Knowledge projections；
- caller-provided opaque operation/reference facts required for replay，without scheduling authority。

## 4.2 Input Admission Invariants

Before provider invocation, Candidate D must:

1. resolve the exact SPEC-012 Attempt lineage through a public semantic read or caller-supplied authoritative projection；
2. resolve the exact SPEC-013 Evidence Snapshot and Revision through public reads；
3. resolve the exact SPEC-014 Knowledge Snapshot and required provenance through public reads；
4. prove all snapshot and generation identities match the pinned Attempt；
5. validate Profile/capability, prompt, schema, config and bounds；
6. validate outbound safety and Ground Truth isolation；
7. fail before provider invocation on any deterministic mismatch or authority contradiction。

Input admission must not infer Materiality, change Evidence completeness, reinterpret Knowledge applicability or authorize degraded continuation。

## 4.3 Bounded Rendering

Outbound content may be rendered only from:

- the approved versioned prompt template；
- the exact admitted Evidence Snapshot projection；
- the exact admitted Knowledge Snapshot projection；
- non-secret generation configuration required by the template。

No ambient filesystem discovery、private database content、Scenario metadata、validator answer、Ground Truth or unrelated Runtime state may enter the generation input。

---

# 5. ValidatedGenerationResult Domain Model

## 5.1 Required Result Semantics

A ValidatedGenerationResult must contain or losslessly determine:

- stable opaque `validated_result_id`；
- result schema and contract versions；
- immutable semantic commitment；
- `attempt_id` and `try_ordinal`；
- exact Evidence Snapshot／Revision and Knowledge Snapshot lineage；
- exact provider/model/profile/prompt/schema/config identities；
- bounded structured analysis；
- typed claim collection；
- bounded ranked hypotheses；
- remediation and prevention guidance；
- limitations and uncertainty；
- evidence completeness and knowledge gap projection；
- diagnostic conclusion；
- evidence and knowledge references；
- validation facts；
- bounded sanitized invocation metadata；
- deterministic Artifact semantic projection or all information required to derive it。

## 5.2 Immutability

After successful local commit, none of the result content, lineage, validation facts or commitment may be updated in place. Correction requires a governed new generation flow and must never rewrite the existing result。

## 5.3 Result Is Not a Published RCA Version

`validated_result_id` is not `version_id`、`publication_operation_id` or Current RCA identity. Result durability proves only Candidate-D validation success. It does not prove:

- A-side Try outcome recorded；
- Artifact committed；
- Version allocated；
- Incident relationship updated；
- publication complete。

---

# 6. Result Identity, Durability and Replay

## 6.1 Stable Identity and Commitment

Result identity must be stable, opaque and bound to one immutable semantic result. Its semantic commitment must cover all behaviorally authoritative result content and exact lineage. Exact encoding and hash algorithm are implementation-deferred；observable equivalence and contradiction behavior are not。

## 6.2 Commit Ordering

Validation success must be durably committed within Candidate D before downstream reports a successful result or requests A-side Artifact handoff：

```text
provider response
→ parse and all validation gates
→ atomic Candidate-D result commit
→ exact read-back / result reference
→ downstream A-side Try and Artifact handoff
```

Partial result, validation-in-progress state or raw provider response must not be exposed as a successful validated result。

## 6.3 Replay

- Same semantic operation and same result replay returns the existing result and identity。
- Same `validated_result_id` with contradictory content or lineage fails closed as identity/replay contradiction。
- Response loss after result commit must resolve the existing result；it must not blindly invoke the provider again。
- Repeated restart must not change result identity、content、commitment or lineage。

## 6.4 Raw Provider Response

Normal production behavior does not require durable raw provider request/response. Authoritative D persistence is limited to validated result、typed failure、validation/provenance facts and bounded sanitized metadata。

Any future raw debug capture must be explicit opt-in、redacted、bounded、non-authoritative and governed by separate access and retention policy. It must not affect result identity、validation、retry or recovery decisions。

---

# 7. Result Schema and SPEC-012 Artifact Projection

## 7.1 Versioned Schema

The result schema and validation contract must have explicit stable identity/version. Unknown、unsupported、malformed or incompatible schema fails before result admission. A behavior-affecting schema change must not masquerade as the same pinned Attempt configuration。

## 7.2 Lossless Projection

Each ValidatedGenerationResult must have exactly one deterministic lossless projection to the structured semantic content required by SPEC-012 `RcaArtifact`, including:

- summary and advisory severity assessment；
- diagnostic conclusion；
- ordered hypotheses and evidential support；
- supporting and contradicting evidence；
- remediation and prevention；
- `SOP_BACKED / MODEL_SUGGESTED` distinction；
- limitations；
- evidence completeness and knowledge gap；
- Evidence、Knowledge and generation provenance。

Equivalent projection must be deterministic across restart and replay. Projection must not query private upstream storage or introduce new claims。

## 7.3 A-side Metadata Boundary

SPEC-012 may add A-owned Aggregate、Version、role、publication and freshness facts. Those facts must not rewrite the validated analysis、claim text、ranking、support、guidance or conclusion. If the projection cannot be represented losslessly by the active SPEC-012 contract, handoff must fail closed and be reconciled through governance；D must not silently drop semantics。

## 7.4 Bounds

All collections and text fields must be finite and bounded. Exact hypothesis count、claim count、text length and payload/token limits belong to the versioned Generation Profile/configuration。

---

# 8. Claim Model

## 8.1 Required Claim Categories

The structured result must distinguish at least:

```text
OBSERVED_FACT
ANALYTICAL_INFERENCE
KNOWLEDGE_BACKED_GUIDANCE
```

Model-suggested guidance must remain distinguishable from knowledge-backed guidance. Guidance is not Incident factual evidence。

## 8.2 Claim Coverage

Every factual or causal assertion in the result must be represented by a typed claim and covered by valid references. This includes assertions appearing in summary、severity assessment、hypothesis statements、reasoning summaries and other presentation fields. Presentation prose cannot bypass the claim model。

Uncovered or unsupported factual/causal assertions fail validation. Uncertainty、limitations and clearly marked model suggestions are not factual claims, but must remain within their defined semantics。

## 8.3 Claim Integrity

Claims must use stable internal identities or an equivalent deterministic addressing rule. Claim order、reference set and semantic type must survive persistence and Artifact projection without silent coalescing or omission。

---

# 9. Evidence Reference and Grounding Validation

## 9.1 Evidence Reference Minimum Content

Each Evidence reference includes at minimum:

- `evidence_snapshot_id`；
- `reference_schema_version`；
- `canonical_path`；
- `canonical_fact_commitment`。

The reference identifies a fact inside the exact immutable Snapshot. It does not create a second Evidence Revision or Materiality authority。

## 9.2 Reference Resolution

Candidate D must resolve references through SPEC-013 public semantic content. Validation must reject:

- missing or wrong Snapshot；
- unsupported reference schema；
- invalid/non-canonical path；
- path outside the admitted Snapshot；
- missing fact；
- commitment mismatch；
- Snapshot/Revision contradiction；
- corrupt or unreadable Evidence authority。

`NOT_FOUND` is not a safe substitute for corruption or unreadability。

## 9.3 Observed Fact Determinism

Observed Fact authoritative payload is deterministic and derived from the referenced Snapshot fact. Presentation rendering may improve readability but must not change:

- entity；
- value；
- unit；
- timestamp or window；
- polarity or negation；
- source meaning。

The LLM must not invent facts absent from the Snapshot or treat omitted/truncated evidence as a complete world。

## 9.4 Analytical Inference

Every Analytical Inference requires:

- an explicit support set；
- an explicit contradiction set, which may be empty only when explicitly represented as empty；
- `HIGH / MEDIUM / LOW` evidential support；
- reasoning that does not claim stronger causal granularity than the available evidence。

Evidence references prove the source facts exist；they do not automatically prove the inference. Candidate D must validate claim structure and grounding boundaries without using the LLM as Ground Truth authority。

---

# 10. Knowledge Reference and Guidance Validation

## 10.1 Exact Provenance Binding

A Knowledge reference must bind the exact SPEC-014 typed Snapshot/chunk identity and immutable provenance required to resolve corpus、build/index、document/version、section、chunk、applicability and guidance-authority facts. D must consume public Snapshot/provenance reads and must not inspect private Chroma or SQLite state。

## 10.2 SOP_BACKED Admission

`SOP_BACKED` is legal only when the exact referenced chunk is:

- included in the exact Knowledge Snapshot；
- applicable according to Candidate-C authority；
- governed and production-eligible；
- granted valid guidance authority；
- explicitly `sop_backed_eligible=true`。

Similarity、rank、document name、`MATCH` alone or LLM self-assessment cannot grant `SOP_BACKED` authority。

## 10.3 NO_MATCH

For authoritative `NO_MATCH`:

- `knowledge_gap=true` is legal and required by the upstream projection；
- `MODEL_SUGGESTED` guidance may be present within bounds；
- no `SOP_BACKED` guidance is legal；
- model suggestions must not fabricate Knowledge references；
- model suggestions must not become Incident factual evidence；
- no automatic retry or relaxed applicability is inferred by Candidate D。

## 10.4 RETRIEVAL_UNAVAILABLE and Degraded Generation

`RETRIEVAL_UNAVAILABLE` must never be rewritten as `NO_MATCH`. It does not by itself authorize degraded continuation。

Evidence-only degraded generation may occur only when a governed upstream flow authorizes it and Trusted Evidence remains sufficient. Candidate D validates the supplied authorization/reference and resulting content boundary；it does not decide orchestration eligibility. In this path all guidance is `MODEL_SUGGESTED`; `SOP_BACKED` is forbidden。

Invalid trusted core、authority contradiction、`INVALID` or `REPAIR_REQUIRED` knowledge state fails closed and cannot be degraded。

## 10.5 Knowledge Cannot Establish Incident Fact

Knowledge may guide diagnosis or action but cannot alone establish an Incident factual or causal claim. Any Incident-specific factual/causal claim must have qualifying Evidence support independent of Knowledge references。

---

# 11. Diagnostic Conclusion and Evidential Support

## 11.1 Evidential Support

The closed semantic set is:

```text
HIGH | MEDIUM | LOW
```

It describes support from the referenced evidence, not numeric probability、statistical confidence or model self-assurance. Numeric model confidence must not be persisted or presented as this authority。

## 11.2 Diagnostic Conclusion

The result must use the PRD-004 conclusion semantics:

- `IDENTIFIED`：evidence supports the asserted operational causal granularity and no major contradiction remains；
- `MOST_SUPPORTED`：one hypothesis is best supported but the causal chain is insufficient for identified；
- `INCONCLUSIVE`：evidence is insufficient or competing hypotheses cannot reasonably be excluded。

`COMPLETED + INCONCLUSIVE` is legal. `DEGRADED` does not automatically forbid `IDENTIFIED`, but conclusion must not exceed the available evidence、omission facts or causal granularity。

## 11.3 Ranked Hypotheses

Hypotheses must be bounded、ordered、unique and continuously ranked. Each hypothesis carries statement、evidential support、support set、contradiction set、knowledge references where applicable and bounded reasoning summary。

---

# 12. Prompt, Schema and Generation Profile Identity

## 12.1 Attempt Pinning

One Attempt pins exactly one semantic combination of:

- provider；
- model；
- selected Profile；
- prompt identity/version；
- result schema identity/version；
- generation configuration identity/version。

Candidate D verifies these values against the exact admitted Attempt lineage and D-owned versioned resources. Any behavior-affecting mismatch rejects reuse of the current Attempt。

The pinned generation configuration identity must commit the exact result-schema identity/version and every other behavior-affecting generation setting not represented by a separate Attempt lineage field. If the authoritative Attempt projection cannot prove that commitment, Candidate D must reject invocation rather than create a parallel mutable Attempt binding。

Candidate D must not create a replacement Attempt. A required new Attempt belongs to the Candidate A／Candidate E governed flow。

## 12.2 Prompt Governance

Prompt templates must be versioned、resolvable、non-secret and Ground-Truth-free. Prompt changes that may affect behavior require a new identity/version. Runtime edits、personal files or untracked ambient prompt content cannot silently change an Attempt。

## 12.3 Generation Profile

The Generation Profile is a non-secret versioned capability/configuration identity. It defines or references provider/model capability、schema/prompt compatibility and invocation bounds. It does not contain credentials and is not a secret registry。

---

# 13. Provider Admission

## 13.1 Caller-selected Profile

The caller supplies the exact selected Profile identity. Candidate D validates that exact Profile and must not select another Profile、key、provider or model。

Admission requires at least:

- exact Attempt pin continuity；
- supported provider/model generation capability；
- supported prompt/schema/config compatibility；
- valid bounded invocation policy；
- secret boundary availability without disclosure；
- safe outbound payload；
- no hidden fallback or hidden retry；
- exact input lineage and public-authority reads。

## 13.2 Admission Failure

Missing Profile、capability insufficiency、pin mismatch、unsafe payload or unsupported compatibility must fail before provider invocation with typed failure class and retry safety. Candidate D must not silently switch to another Profile/model/provider or weaken bounds。

## 13.3 Dynamic Availability

Dynamic provider/model availability is an invocation admission fact, not Candidate-D local store readiness. A provider outage does not by itself make D local result authority `NOT READY`。

---

# 14. Credential and Secret Boundary

- Profile identity is non-secret and may appear in lineage and sanitized telemetry。
- Credential values remain in local environment、ADC or provider-adapter boundary。
- Candidate D does not own a credential registry、key selection、rotation or failover authority。
- Secret values must not enter prompt provenance、result、failure、Artifact、Snapshot、log、telemetry or semantic identity。
- Failure detail must be bounded and sanitized before crossing the adapter boundary。
- If payload safety cannot be proven before invocation, Candidate D fails closed without calling the provider。

---

# 15. Gemini Adapter Boundary

The approved PoC generation direction is Gemini 2.5 Flash. The adapter must implement a provider-neutral Candidate-D semantic port；Gemini SDK request/response types must not become the RCA result contract。

The adapter is responsible for one bounded physical invocation and sanitized provider facts. It must not:

- choose or switch Profile/provider/model；
- schedule retries；
- create Logical Try outcomes；
- validate against Ground Truth；
- promote raw response to success；
- hide additional SDK retry；
- return secret-bearing diagnostics。

A provider/model family change requires governance review according to PRD-004 and cannot be a silent configuration substitution。

---

# 16. Invocation Bounds

## 16.1 Required Bound Families

One physical invocation must be governed by versioned finite positive bounds for at least:

- request and rendered input size；
- output size；
- input/output/total tokens as supported by the provider contract；
- timeout；
- maximum provider invocations for the execution；
- rate、quota、cost and resource safety；
- bounded structured collection sizes。

Exact numeric values belong to versioned Generation Profile/configuration and are implementation-deferred。

## 16.2 Preflight and Accounting

Deterministically knowable bound violations must fail before provider invocation. Actual invocation count and bounded usage metadata must be observable without storing raw secret-bearing payloads。

Hidden SDK retry must be disabled or proven to be exactly accounted within the single Runtime-authorized execution contract. It must never create a second retry budget。

---

# 17. Typed Failure and Retry Safety

## 17.1 Separation

Every expected failure exposes:

```text
failure_class + retry_safety + bounded sanitized facts
```

Failure class describes what Candidate D understands. Retry safety remains exactly one of `RETRYABLE / NON_RETRYABLE / REPAIR_REQUIRED`. Runtime must not infer disposition from message text。

## 17.2 Minimum Failure Families

The typed model must distinguish at least:

- malformed provider output；
- structured parse failure；
- result schema failure；
- Evidence reference/schema/commitment failure；
- Knowledge authority/reference/guidance failure；
- grounding or unsupported-claim failure；
- invalid input or Ground Truth contamination；
- provider timeout or unavailability；
- provider quota/rate/resource exhaustion；
- capability/Profile/model mismatch；
- request/token/output/resource bound failure；
- identity or replay contradiction；
- local persistence/integrity/read failure。

Validation failure must not be collapsed into one generic bucket。

## 17.3 Disposition Rules

- Only explicitly regeneration-safe failure classes may be `RETRYABLE`。
- Deterministic rejection defaults to `NON_RETRYABLE`。
- Authority、identity or integrity contradiction is `REPAIR_REQUIRED`。
- Retry exhaustion is not a new Candidate-D failure class or disposition；it remains SPEC-011 operational state。
- A successful validated result is not a retry disposition。

Exact enum spelling may be implementation-deferred where the semantic distinctions above remain preserved。

## 17.4 Failure Persistence Boundary

Candidate D may durably preserve immutable typed failure、validation/provenance facts and bounded sanitized metadata for replay and recovery. A D-side failure record is authoritative only for Candidate-D failure content and retry-safety classification；it is not an Attempt lifecycle transition or Logical Try terminal outcome. Candidate A remains the sole durable authority that records whether a Try has terminally failed。

Equivalent failure replay must converge to the same D-owned facts. Same failure identity with contradictory class、disposition or lineage fails closed. Failure persistence must not allocate the next Try、consume Runtime budget or authorize execution。

---

# 18. Logical Try versus Physical Invocation

Logical Try identity is `(attempt_id, try_ordinal)` and remains SPEC-012 authority. A physical provider invocation is an external execution event and is not a new Try identity。

Candidate D may record bounded sanitized invocation metadata within its result/failure authority, but must not maintain Attempt lifecycle、ordered Try history or terminal Try status. Candidate A alone records authoritative Try outcome and history。

External exactly-once invocation is not guaranteed. Correctness requires no contradictory D result identity and no duplicate published RCA semantic effect。

---

# 19. Same-Try Physical Reinvocation Boundary

## 19.1 Eligibility Preconditions

The same `try_ordinal` may be considered for physical reinvocation only when all are true：

1. no Candidate-D durable ValidatedGenerationResult exists for the exact identity/lineage；
2. no Candidate-A authoritative Try outcome exists；
3. Candidate D explicitly classifies same-Try physical reinvocation as safe。

This eligibility is not a fourth retry disposition and is not execution authorization。

## 19.2 Expected-state Guard

Before any reinvocation, the governing flow must present fresh expected-state evidence. Candidate D must reject stale or contradictory expected state. Equivalent replay resolves existing D authority；contradiction fails closed。

## 19.3 Terminal Failure Boundary

Once Candidate A has durably recorded a Try failure, Candidate D must not silently reuse that Try. A next logical Try requires Candidate E／SPEC-011 authorization and the next valid ordinal under SPEC-012。

Whether or when any physical invocation occurs remains Candidate E／SPEC-011 authority。

---

# 20. Local Readiness and Integrity

## 20.1 Candidate-D-local Readiness

Local readiness covers only whether:

- D-owned result authority can be reliably opened and read；
- prompt/schema/config resources can be resolved and parsed；
- local schema and persistence integrity are valid；
- result identity/commitment/lineage invariants hold；
- recovery facts can be completely and reliably enumerated。

It is not whole-platform READY and does not include dynamic provider/model reachability。

## 20.2 Typed Read Semantics

Public reads distinguish conceptually:

```text
FOUND
NOT_FOUND
UNAVAILABLE
INVALID
REPAIR_REQUIRED
```

`NOT_FOUND` means reliable authoritative absence only. Corrupt、unreadable、partial、schema-incompatible or contradictory authority must never collapse into `NOT_FOUND` or empty enumeration。

## 20.3 Integrity

Integrity validation covers at least schema recognition、identity uniqueness、semantic commitments、exact lineage、immutable result content、failure records、replay evidence and complete recovery enumeration. Store-wide uncertainty fails closed. Normal runtime must not automatically choose a winner、rewrite、truncate or destructively repair authority。

---

# 21. Recovery and Public Semantic Reads

## 21.1 Required Public Capabilities

Candidate D must provide semantic capabilities equivalent to:

- resolve ValidatedGenerationResult by `validated_result_id`；
- resolve result by exact operation/Attempt/Try replay identity where applicable；
- read typed D-owned failure facts；
- validate deterministic Artifact projection；
- read local readiness and integrity；
- enumerate complete D-owned recovery facts。

Exact class/method/DTO names are not frozen。

## 21.2 Recovery Facts

D recovery facts may expose only D-owned facts such as:

- `validated_result_id`；
- `attempt_id`；
- `try_ordinal`；
- semantic commitment；
- exact Snapshot/Prompt/Profile/schema/config lineage；
- whether the local result is complete and resolvable；
- typed local failure/integrity facts where required。

They must not store or declare whether:

- A-side Try outcome is recorded；
- Artifact is committed；
- Version is allocated；
- publication is complete。

Candidate E fresh-reads each domain and determines cross-domain completion/reconciliation state。

## 21.3 Crash Cases

| Crash point | Candidate-D authority | Required behavior |
|---|---|---|
| Before provider invocation | No result | Safe admission may be retried only under governing flow |
| During/after provider call before D commit | No authoritative result | Same-Try eligibility requires all D7 guards；no claim of exactly-once call |
| After validation, during local commit | All-or-nothing local result | Partial success must not be visible |
| After D commit, before response/A handoff | Durable validated result | Resolve/replay same result；no blind regeneration |
| After A Try outcome, before Artifact commit | D result plus A authority | Candidate E reconciles through public reads；D does not declare completion |

---

# 22. Candidate-E and SPEC-011 Boundary

Candidate E owns cross-domain protocol composition and reconciliation. SPEC-011 owns when/order、retry budget/count、next logical Try authorization、backoff、absolute eligibility、exhaustion、scheduling、clock and restart continuation。

Candidate D only returns D-owned result、failure、retry safety、same-Try eligibility and readiness/recovery facts. It must not:

- create Runtime work；
- consume or reset retry budget；
- choose next Try ordinal；
- schedule wake-up；
- decide retry exhaustion；
- authorize degraded orchestration by itself；
- decide supersession、promotion or publication；
- reconcile A/B/C/E state into a new authority record。

Each retry or recovery execution must use fresh authoritative public reads. Candidate E determines whether a D result needs A-side Try/Artifact handoff or whether work is already complete、obsolete or repair-required。

---

# 23. SPEC-012 Handoff Boundary

## 23.1 Successful Handoff

Candidate D returns a stable `validated_result_id` and immutable validated result. Candidate A records the authoritative Logical Try outcome by reference and, under the governed flow, persists the lossless Artifact projection and Version semantics。

Candidate D does not call A private persistence and does not claim that returning a result completes the Try。

## 23.2 Failure Handoff

Candidate D returns typed failure class、retry safety and bounded safe facts. Candidate A remains sole authority for whether/how a terminal Logical Try outcome is durably recorded. Candidate D failure persistence must not masquerade as A-side Attempt lifecycle or Try history。

## 23.3 Lineage

The D result and Artifact projection must match the exact Attempt Evidence Snapshot／Revision、Knowledge Snapshot and non-secret generation provenance. Mismatch fails closed；D must not repair A lineage or create a replacement Attempt。

---

# 24. Security and Ground Truth Isolation

## 24.1 Forbidden Production Inputs

Production generation、prompt rendering、reference validation and grounding must reject:

- `scenario_id` or S1～S6 mapping；
- Generator state；
- validator expected answer/output；
- expected root cause or accepted answer；
- evaluation Ground Truth/labels/run identity；
- fixture-only causal metadata；
- unapproved files or ambient local content；
- credential values or authorization headers。

Removing a field name while retaining encoded answer content remains a violation。

## 24.2 Model Is Not Validation Authority

Gemini may generate candidate structured content. It must not determine Ground Truth、Evidence existence、Knowledge applicability、SOP authority、Materiality or whether its own unsupported claim is valid. Validation uses deterministic contract rules and upstream public authority。

## 24.3 Outbound Safety

Only approved Snapshot content and prompt/config facts may leave the process boundary. Allowlist、redaction and bounds run before invocation. Unsafe or uncertain content fails closed without sending the request。

---

# 25. Observability and Sanitized Metadata Boundary

Observability may include bounded non-secret facts such as:

- Attempt/Try/result opaque identities；
- provider/model/Profile/prompt/schema/config identities；
- validation stage and typed failure class；
- retry-safety disposition；
- same-Try eligibility；
- invocation count and bounded usage units；
- duration and timeout category；
- result commitment and local readiness status。

Observability must not become result、Try、Runtime or publication authority. It must not contain raw prompt/payload/response、credentials、authorization headers、Ground Truth or unbounded provider exceptions. Exact event/metric names are implementation-deferred。

---

# 26. Acceptance Criteria

## AC-015-A — Result Durability and Identity

After successful validation, exactly one immutable result is durably committed before success is returned. The same semantic operation resolves the same `validated_result_id` and content across response loss and restart。

## AC-015-B — Replay and Contradiction

Equivalent same-identity replay returns the existing result without duplicate authority. Same identity with different result、commitment or lineage fails closed as repair-required identity/replay contradiction。

## AC-015-C — Crash Before A Handoff

A crash after D validation commit but before A-side Try/Artifact handoff is recoverable by resolving the existing D result. Recovery does not blindly regenerate or claim A-side completion。

## AC-015-D — Raw Provider Non-authority

Normal production success、replay and recovery require no durable raw provider response. Raw request/response cannot become primary result、grounding or retry authority。

## AC-015-E — Structured Schema

Malformed provider output、parse failure、unknown/invalid schema and contract incompatibility cannot produce a validated result or successful Artifact handoff。

## AC-015-F — Lossless Artifact Projection

Every admitted result produces one deterministic lossless SPEC-012 Artifact semantic projection. Repeated projection is identical；A-side metadata cannot change validated analysis content。

## AC-015-G — Claim Coverage

Every factual/causal assertion in summary、severity、hypotheses and reasoning is represented by a typed claim with valid reference coverage. An uncovered assertion fails validation。

## AC-015-H — Observed Fact Grounding

Observed Fact resolution uses exact Snapshot/path/commitment. Rendering preserves entity、value、unit、time/window、polarity and source meaning. A fact absent from the Snapshot cannot pass。

## AC-015-I — Evidence Reference Versioning

Unsupported reference schema、non-canonical path、wrong Snapshot、missing fact or commitment mismatch is a typed validation failure and never resolves as a valid reference。

## AC-015-J — Analytical Inference

Each inference has explicit support and contradiction sets plus `HIGH / MEDIUM / LOW` evidential support. Numeric confidence or model self-assurance is not accepted as evidential support。

## AC-015-K — Knowledge Provenance

Every Knowledge reference resolves exact Candidate-C Snapshot/chunk and immutable governance provenance through public semantic reads. Dangling、wrong-build/version or contradictory references fail closed。

## AC-015-L — SOP_BACKED Eligibility

`SOP_BACKED` passes only for an exact included、applicable、governed、guidance-authorized and `sop_backed_eligible=true` chunk. Similarity/rank/model assertion alone fails。

## AC-015-M — NO_MATCH

`NO_MATCH` produces legal `knowledge_gap=true`; bounded `MODEL_SUGGESTED` guidance may pass without fabricated Knowledge references. `SOP_BACKED` and Knowledge-created Incident facts fail validation。

## AC-015-N — RETRIEVAL_UNAVAILABLE

`RETRIEVAL_UNAVAILABLE` remains distinct from `NO_MATCH` and does not automatically authorize generation or degradation。

## AC-015-O — Evidence-only Degraded Gate

Evidence-only degraded generation succeeds only with governed-flow authorization and sufficient Trusted Evidence. Guidance is only `MODEL_SUGGESTED`. Invalid trusted core or authority contradiction fails closed。

## AC-015-P — Knowledge Cannot Create Incident Fact

A factual or causal Incident claim supported only by Knowledge fails validation regardless of applicability or SOP authority。

## AC-015-Q — Profile Continuity

The exact caller-selected Profile/provider/model/prompt/schema/config matches the pinned Attempt. Any behavior-affecting mismatch rejects reuse；D does not create another Attempt。

## AC-015-R — No Silent Fallback

Unavailable or insufficient Profile/model/provider produces typed admission failure. No alternate Profile、key、model or provider is selected silently。

## AC-015-S — Secret Isolation

Credentials and secret-bearing provider errors do not enter result、failure、prompt provenance、Artifact projection、logs、telemetry or identities. Unsafe outbound content fails before provider invocation。

## AC-015-T — Provider Unavailable

Provider timeout/unavailability produces a distinct typed failure and retry-safety classification without a validated result. It does not by itself make the D local authority unreadable/not-ready。

## AC-015-U — Failure Taxonomy

Malformed output、parse/schema、Evidence reference、Knowledge authority、grounding、Ground Truth contamination、provider、Profile、bounds、replay and integrity failures remain semantically distinguishable。

## AC-015-V — Retry Safety

Only explicitly regeneration-safe failure classes are `RETRYABLE`; deterministic rejection defaults `NON_RETRYABLE`; authority/integrity contradiction is `REPAIR_REQUIRED`. No fourth disposition exists。

## AC-015-W — Hidden Retry Prevention

One authorized execution cannot cause an unaccounted SDK retry or second retry budget. Invocation count/bounds are testable and observable。

## AC-015-X — Same-Try Reinvocation

Same ordinal eligibility requires no D result、no A Try outcome and explicit D safety. Missing any condition rejects same-Try reuse. Eligibility itself does not execute or schedule work。

## AC-015-Y — Next Logical Try Authority

After durable A-side Try failure, Candidate D cannot reuse the same Try. Candidate E/SPEC-011 must authorize the next logical Try, preserving A-owned history and Runtime budget。

## AC-015-Z — Local Readiness

Local readiness validates D result authority、resources、schema/config、integrity and complete enumeration only. Dynamic provider outage remains invocation admission state。

## AC-015-AA — Typed Reads

Reliable absence returns `NOT_FOUND`; unreadable、corrupt、invalid or contradictory authority returns the corresponding non-absence semantic and never empty/Not Found。

## AC-015-AB — Recovery Enumeration

Recovery enumeration is complete and stable across restart and exposes only D-owned result/failure/lineage facts. It does not declare Try、Artifact or publication completion。

## AC-015-AC — Ground Truth Isolation

Scenario、Generator、validator expected answer and Ground Truth are rejected from production input、prompt、reference、identity and validation authority. Gemini cannot act as validator authority。

## AC-015-AD — Authority Preservation

Candidate D neither direct-reads private upstream stores nor mutates Incident、Evidence Snapshot、Knowledge Snapshot、Attempt、Try history or Runtime work. Candidate E and all upstream authorities remain intact。

---

# 27. Required Test Strategy

This Approved contract defines required verification only；approval does not implement or execute tests。

## 27.1 Pure Deterministic Unit Tests

- identity/commitment equivalence and contradiction；
- schema and contract version validation；
- claim coverage and conclusion rules；
- Evidence path/commitment resolution；
- Knowledge guidance-authority rules；
- deterministic Artifact projection；
- bounds preflight and sanitized metadata。

## 27.2 Fake-provider Contract Tests

- valid structured response；
- malformed/empty/incompatible response；
- timeout、unavailable、quota/rate/resource failures；
- one invocation only and hidden-retry prevention；
- secret-bearing exception sanitization；
- no silent model/Profile/provider fallback。

## 27.3 Persistence, Replay and Restart Tests

- atomic result commit；
- response loss after commit；
- equivalent replay；
- contradictory identity/content；
- restart result resolution；
- crash before A handoff；
- complete recovery enumeration；
- store-wide integrity uncertainty。

## 27.4 Validator Tests

- structured parse/schema；
- factual claim coverage；
- Observed Fact immutable semantics；
- inference support/contradiction sets；
- conclusion/evidential-support calibration boundaries；
- NO_MATCH、RETRIEVAL_UNAVAILABLE and degraded gate；
- Knowledge-only factual claim rejection。

## 27.5 Security and Ground Truth Tests

- Scenario/fixture/validator/Ground Truth rejection；
- prompt and outbound allowlist；
- credential and authorization-header exclusion；
- bounded failure/telemetry；
- raw provider response non-authority。

## 27.6 Public Port and Cross-SPEC Contract Tests

- only SPEC-013 public Snapshot/Revision reads；
- only SPEC-014 public Snapshot/provenance reads；
- no private SQLite/Chroma dependency；
- exact SPEC-012 Attempt lineage and Artifact projection handoff；
- D result/failure does not become A Try outcome；
- Candidate E/SPEC-011 remains next-Try and scheduling authority。

## 27.7 Failure Taxonomy and Recovery Tests

- every minimum failure family has deterministic classification；
- regeneration-safe versus deterministic rejection；
- repair-required contradiction；
- same-Try eligibility guards；
- typed absence versus corruption/unavailable；
- provider outage does not invalidate local-store readiness。

## 27.8 Live Gemini Validation

Live Gemini generation validation is explicit opt-in and credential-dependent. It must use the approved configured model/Profile and exercise the same adapter contract as fake tests. Default regression must not require live credentials or network access。

Fake-provider PASS、adapter existence、skipped live test or default regression PASS must not be reported as real Gemini、final RCA E2E or Production Ready evidence。

---

# 28. Implementation-deferred Choices

The following remain implementation/configuration choices unless later repository compatibility proves a normative need：

- exact module、class、method、port and DTO names；
- exact database/table/index/column schema；
- exact enum spelling where semantic sets are preserved；
- exact identity encoding and hash algorithm；
- exact numeric request/token/timeout/size/rate/quota/cost/resource bounds；
- exact Gemini SDK call/config shape；
- exact prompt/schema/config file paths and serialization；
- exact telemetry metric/event names；
- exact CLI name；
- exact migration mechanism；
- exact lock/CAS/SQLite library details；
- future governed raw debug capture implementation。

Implementation choices must not weaken authority、identity、immutability、grounding、secret isolation、retry boundaries、recovery or Fail-Closed requirements。

---

# 29. Repository Reality and Implementation Gate

Current repository reality at baseline `34338ab37f3aefcdeb77c6975250d99aafa82853`：

- SPEC-012 Candidate A is implemented；
- SPEC-013 Candidate B is implemented；
- SPEC-014 Candidate C is implemented, with AC-014-X explicitly not executed under its recorded closure；
- `google-genai==2.25.0` and a Candidate-C Google embedding adapter exist；
- no production Gemini generation adapter exists；
- no Candidate-D prompt/schema/result store/validator/failure/recovery module exists；
- Candidate E RCA Runtime orchestration and Candidate F evaluation remain pending。

Candidate-C embedding code may inform SDK、timeout、ADC、hidden-retry and sanitization patterns, but it is not Candidate-D generation authority and its fixed embedding model/failure semantics must not be reused as LLM generation truth。

This Approved contract is the Candidate-D implementation baseline. Approval does not establish that implementation or validation has started or completed；Candidate-D production implementation remains pending. Approval and implementation execution remain separate gates。

---

# 30. Approval Checklist

- [x] Frozen D1／D7／D2／D3／D4／D5／D6／D8 decisions are complete and preserved。
- [x] D1-4 raw provider response boundary is preserved。
- [x] G1～G9 final consistency guardrails remain satisfied；Final Frozen Decision Consistency Audit passed。
- [x] Phase 3 semantic review is complete；F-001 is closed；Phase 3 re-review passed。
- [x] No open BLOCKER、MAJOR or MINOR finding remains。
- [x] No upstream PRD/SPEC change is required。
- [x] D1 result authority and A-side Try authority remain separated。
- [x] Candidate E orchestration/reconciliation scope and SPEC-011 Runtime authority remain intact。
- [x] Candidate F evaluation and Ground Truth remain out of production scope。
- [x] Acceptance criteria remain testable semantic behavior。
- [x] Required test strategy keeps default regression independent of live provider；live Gemini remains explicit opt-in。
- [x] Approval status does not claim implementation or test completion；Candidate-D implementation remains pending。

---

# 31. Approval Status

```text
Version: 1.0
Status: Approved — Implementation Pending
Implementation: Not Started
Approval Date: 2026-09-27
Final Consistency Audit: PASS
Phase 3 Re-review: PASS
Open Findings: NONE
```

---

# 32. Post-Integration Implementation Closure

SPEC-015 v1.0 Approved normative baseline、historical approval／implementation rows、Frozen Engineering Decisions及Approved Acceptance Criteria語意均維持不變。Same-Try corrective是approved semantics enforcement correction，不是新的SPEC semantic amendment。

Current implementation closure evidence：

```text
Initial implementation: 7ccf85c33c68352da0f108aa23c22825d34d5902
Same-Try corrective: d5a7f3e06c5475b475f954391246372cf4a678ff
Develop integration: bb71e124a53f7e73e4ecdb1adc5bb69ada0908cb
Integrated full regression: 1829 passed, 4 skipped
Live Gemini: NOT EXECUTED
```

Implemented capability涵蓋Gemini provider boundary、Generation Profile／provenance、structured generation、schema／typed claim／Evidence reference／Knowledge reference／guidance／grounding／machine-verifiable causal validation、typed provider／validation failure、retry-safety facts、Same-Try local execution safety、durable Candidate-D validated result、result replay／recovery、subject-level `(attempt_id, try_ordinal)` durable result authority，以及Candidate-A lossless Artifact projection support。

Candidate D不擁有Candidate-A Try history、Artifact／Version authority、publication、Incident mutation、Runtime scheduling、retry timing／budget、next `try_ordinal`、startup recovery orchestration或cross-domain reconciliation。

Status honesty：`SPEC-015 Implemented`只表示Candidate-D approved scope已實作並驗證。Candidate E／SPEC-016現已Implemented，並在SPEC-011 singular Runtime內實作RCA Runtime／Publication／Recovery orchestration；Candidate F／SPEC-017與final real-LLM／RAG quality evaluation仍為Pending。Live Gemini與Docker Candidate-E execution為`NOT EXECUTED`；Production Ready為`NO`。4個skipped tests不構成Live Gemini或final RCA／RAG evaluation PASS evidence。


## December Demo Minimum Contract — Approved Demo-only Model/Profile Exception (2026-11-26)

**SPEC LEAD APPROVED — DECEMBER DEMO ONLY, CONDITIONAL ON PRD-004 / PM LIVE MODEL ALIGNMENT.** This amendment does not change the PRD-004 §13.1 Gemini 2.5 Flash baseline, legacy profiles, DTO, structured schema or production semantics. SPEC Lead has accepted the versioned December Demo-only exception; PM must explicitly confirm its PRD-004 alignment and exact model in each applicable Live/Campaign Grant. Offline adapter support is not Live model approval.

For that exception only: provider `google`, model `gemini-3.5-flash-lite`, profile `demo-google-gemini35-flash-lite-generation-profile-v1@1`, SDK `google-genai==2.25.0`, API `v1beta`, Thinking `MINIMAL`. Use the existing GoogleGenerationAdapter with explicit profile_version=`1` and its existing pinned-client factory. The existing general Runtime wrapper is not implicitly migrated.

Generation `countTokens`: verify the request model, route (`POST /v1beta/models/gemini-3.5-flash-lite:countTokens`), SDK/API and versioned profile against the effective protected authorization. A Counting Response is not required to contain model identity; absence alone is not a failure. If the response exposes a verifiable model identity, apply the applicable identity check and reject an explicit conflict. Do not infer identity from an SDK default, an unknown field discarded by the SDK, or the absence of a conflict. Counting success establishes neither a Generation response identity nor permission to call `generateContent`.

Generation `generateContent`: verify the request pin and route (`POST /v1beta/models/gemini-3.5-flash-lite:generateContent`) and require a verifiable response model identity exactly matching the approved model. Missing, unknown or mismatching response identity fails closed; no prefix, alias or automatic-routing inference substitutes for the approved identity. Grounding, structured schema, usage, output and one-attempt validation remain unchanged.

Keep SPEC-015 schema/grounding, Evidence and Knowledge reference validation, causal/uncertainty rules, usage/attempt recording, durable validated result and lossless Candidate-A projection. Initial evidence-only generation includes only approved synthetic public facts and truthful NO_MATCH/Knowledge Gap; no expected answer, Scenario Ground Truth or SOP chunk body is permitted. Derive the prompt/payload commitment from the actual immutable Evidence/Knowledge snapshots and explicit profile/schema, never from a fabricated future snapshot.

Per fresh Try: at most one generation countTokens and one generateContent physical request, each with one attempt/30 seconds, no hidden retry/fallback/model substitution. Input <=16,384 tokens; output INCLUDING thinking <=4,096; total <=20,480; proposed payload byte ceiling 65,536 bytes is a separate resource bound, not a token estimate. Existing GenerationService input counting/admission remains; reducing this to one physical request would require a separate source/contract change. Save trusted provider usage metadata and unknown fields truthfully; a post-run cost estimate is labelled ESTIMATED with its basis, not actual billing or authority to release an UNKNOWN hold. Unknown/over-bound usage keeps existing failure/fence semantics; this draft does not weaken them.

The accepted Free Tier/no linked paid Billing evidence may be referenced once per bounded campaign instead of recreating enterprise financial provenance for each Try. No exact fee assertion or internal ledger hold is called an external guarantee. Changed billing/project/model/profile, exhausted quota, timeout, unknown sent outcome, model identity mismatch, schema/grounding rejection or persistence uncertainty stops the real execution. A genuine Live Grant and protected source/credential/outbound binding remain necessary.

## Target03 ? December Structured Generation Profile v2 (2026-11-27)

PM-authorized minimal offline repair for `dec17-rca-demo-20261128-03`,
`PM-PRD004-20261127-STAGE2-03`. Revised not-before is
`2026-11-27T22:30:00+08:00`; expiry remains `2026-12-17T23:59:00+08:00`.
The model remains `gemini-3.5-flash-lite`, SDK `google-genai==2.25.0`, API
`v1beta`, Thinking `MINIMAL`. No call is authorized by an offline test result.

`demo-google-gemini35-flash-lite-generation-profile-v1@2` explicitly adds the
complete `spec015-rca-result-v1@1` wire structure through the installed SDK's
`GenerateContentConfig.response_json_schema` with JSON MIME type. Required
root/nested fields, closed objects, scalar types and native enum vocabularies
come from the v1 Parser/DTO contract. Contract version remains `1`; no causal
v2 fields or provider-supplied usage/validation authority enter this result.
The existing `@1` profile retains its prior behavior and is not silently upgraded.

The SDK-supported structural schema does not replace native UTF-8 byte bounds,
secret/evaluation-context exclusion, reference uniqueness, cross-field claims,
Snapshot lineage, SOP authority, or Grounding validation. All remain mandatory
and fail closed. Schema-supported shape does not imply a valid or grounded RCA.

Profile `@2` renders a bounded deterministic catalog from at most eight already
admitted public Event/normalized-evidence facts: exact EvidenceReference fields, the native
fact commitment and native Observed Fact text. This is a derivation of the same
approved Evidence, not new observations, oracle facts or SOP outbound permission.
The config/prompt versions and schema/config commitments must change explicitly.

On structured parsing rejection, the existing GenerationFailure may additionally
carry typed `ParserFailureEvidence`: a closed local parser code, SHA-256 of the
returned structured text/bytes (or deterministic JSON for an in-memory object),
and the already validated InvocationMetadata. No raw response, prompt, arbitrary
exception text, credential or SOP content is persisted. A non-serializable
non-wire fake object has no response commitment; no hash is fabricated.
Optional evidence absent on historical failures preserves their original payload
and semantic digest. Existing SQLite DDL, failure classification, retry authority
and provider-attempt limits are unchanged. A retryable failure never grants a call.

A failed Demo report may expose these validated usage scalars without claiming a
Validated Result. Effective model alignment is obtained from the genuine protected
execution scope, not a fixed report placeholder. All previous failure records,
UNKNOWN outcomes, holds, budgets, and prior Run directories remain immutable.

After the final Human Source checkpoint, Source/profile/config/external bytes
must be accepted and rebound in the applicable protected Target03 authority.
No old Source grant, old External Acceptance, or old Try allocation transfers by
changing a JSON string. Target03 permits at most three physical attempts, while
the overall ten-call ceiling and the five previously consumed calls remain.

## Bounded December Debugging: Optional Provider Boundary Evidence (2026-11-28)

The PM-approved offline diagnostic amendment permits an optional, closed
`ProviderBoundaryEvidence` on the existing GenerationFailure. It records only
COUNT_TOKENS/GENERATE_CONTENT, request validation/client initialization/SDK call/
response validation stage, reliably observed numeric HTTP status, allowlisted
standard Google status and exception classification, model observation
(MISSING/UNKNOWN/MISMATCH/MATCHED), response receipt and delivery classification.
An SDK-call counter or an exception type alone is not proof of HTTP delivery.
Absent transport evidence remains UNKNOWN; a typed SDK HTTP response may prove
receipt without supplying a numeric HTTP status. Never infer status from an
exception message or fabricate success status 200.

Do not persist arbitrary exception text, raw request/response, headers, prompt,
credential or SOP content. Historical failures without this optional field keep
their original encoding and semantic digest. Existing failure class, retry
disposition, same-Try eligibility, ledger DDL, reservation, final guards, schema,
grounding and provider allocation remain unchanged. No historical failure is
rewritten, and new diagnostics do not retroactively establish Target03's cause.
This amendment authorizes neither a Live call nor a new Target's protected grant.

## Target05: Provider Wire Compatibility Profile @3 (2026-11-29)

Authority: [PRD-004] PM Decision — Target05 Wire Schema Compatibility, APPROVED;
SPEC Lead Target05 implementation authorization. Target04 HTTP 400 INVALID_ARGUMENT
is confirmed; its exact root cause remains UNDETERMINED. Schema complexity is an
evidence-supported hypothesis. This adjustment is not proof of Provider acceptance
or proof that Target04's failure has been fixed.

`demo-google-gemini35-flash-lite-generation-profile-v1@3` is Target05-only under
the existing delegated debugging scope. Model `gemini-3.5-flash-lite`, SDK 2.25.0,
API v1beta, Thinking MINIMAL, JSON MIME, 4096 maximum output tokens, 30 seconds,
one attempt per allocated operation and no retry/fallback remain unchanged.
Historical profiles @1/@2 and their wire behavior remain available unchanged.

The local Result Contract remains `spec015-rca-result-v1@1`. The existing
`result_schema_commitment` continues to identify the COMPLETE local v1 structural
schema (4929 canonical UTF-8 bytes; SHA-256
`313b5eaee377a9fce682e214539641439b10f55432ba5bb3fb8b5b211754d3d7`).
The distinct Provider Wire Schema `demo-spec015-rca-wire-schema-v1@1` removes ONLY
minItems, maxItems and minimum from a deep copy of that schema. All required
fields, types, enums, closed objects, anyOf, references and RCA structure remain.
It has 4377 canonical UTF-8 bytes and SHA-256
`c68aef9b841c7acf9f0b164f4c53ee05716705840299420d1badf7f2d738a3ba`.
Only this wire schema is supplied through response_json_schema for @3; it is not
also supplied through response_schema.

An @3 configuration MUST contain `provider_wire_schema` (identity/version) and
`provider_wire_schema_commitment`. Both participate in the native configuration
commitment in addition to the unchanged local Result Schema commitment. Their
values must match the native @3 schema, provider, model and local contract.
Legacy configurations omit these fields and retain their original digest rules.
Prompt identity/version and its bounded grounding reference catalog are retained
from @2. New profile/config and external bytes require genuine Human Acceptance,
new Source binding and Target05 grant/publication; no prior acceptance transfers.
An SDK request-body commitment, if recorded offline, must label synthetic input
and cannot stand in for the exact future admitted Target05 request commitment.

Full local array/numeric/text/token bounds, Strict Parser, duplicate/extra/missing
field rejection, Evidence/Knowledge authority and Grounding validation remain
mandatory. Wire schema acceptance never establishes a Validated RCA or publication
eligibility. Existing Diagnostic Ledger, historical UNKNOWN/holds, 20-call ceiling,
prior occupancy 8, per-target [1,1,1] allocation and no same-Try retry are unchanged.

Optional `field_violations` and `error_reason` extend ProviderBoundaryEvidence.
Only typed SDK APIError structured google.rpc.BadRequest field paths and
google.rpc.ErrorInfo reasons are considered. Paths are bounded and normalized
against closed public parameter/schema vocabulary; reasons use a closed allowlist.
Descriptions, messages, metadata, raw bodies, requests, prompts, headers and secrets
are never persisted or parsed for diagnostics. Unknown, excessive, malformed or
untrusted details are omitted, never fabricated. Missing optional fields retain
the original boundary/failure encoding and semantic digest on historical readback.
HTTP 400 classification, retry safety and same-Try eligibility do not change.

### Target05 F1–F3 corrective clarification (2026-11-29)

The @3 protected binding uses SPEC-014's exact Target05 fixed external root and
five-file versions 3/3/2/2/1 (demo/config/ports/test/Knowledge config). Historical
Target04 @2 remains in its original directory. Local Result Schema, Provider
Wire Schema, Profile @3 and configuration commitments above are unchanged.
Safe field-path normalization MUST recheck the 256-character limit after alias
expansion. A path that becomes too long is omitted, rather than raising a new
diagnostic error that masks the original Provider failure. HTTP status, Google
status, failure classification, non-retryability and historical codec/digest
semantics remain unchanged. No raw error text is parsed to recover a path.


### December Target06：Prompt Clarification 與封閉 Local Parser Diagnostics（2026-11-29）

新增 `demo-google-gemini35-flash-lite-generation-profile-v1@4`，精確使用 `spec016-rca-prompt-v1@3` 與 Configuration Version 4。既有 @3／Prompt @2／Config 3 與歷史 Commitments 保留。理由為 @3 Native Scope 限定 Target05，不能將新 Prompt 行為冒充已接受 Revision。Model gemini-3.5-flash-lite、v1beta、SDK 2.25.0、Thinking MINIMAL、Timeout／Output／Retry Bounds 均不變。

Local Result Contract 仍為 spec015-rca-result-v1@1，SHA-256 `313b5eaee377a9fce682e214539641439b10f55432ba5bb3fb8b5b211754d3d7`；Provider Wire 仍為 demo-spec015-rca-wire-schema-v1@1，SHA-256 `c68aef9b841c7acf9f0b164f4c53ee05716705840299420d1badf7f2d738a3ba`。@4 沿用 @3 Wire，不重新加入 Bounds、不放寬任何本地驗證。

Prompt @3 由既有 DTO／Strict Parser 規則產生精簡 local_contract_rules，包含非空 Hypotheses 與連續正整數 Rank、必要 Supporting／Claim IDs、Observed Fact 的唯一 Evidence／無 Knowledge／null Support Grade、Inference Support、Guidance Authority、唯一性／跨集合引用／Snapshot Lineage、Knowledge Gap 與既有陣列／數值／UTF-8 Bounds。使用既有 admitted grounding_reference_catalog，不加入假 Evidence、SOP 或 Root Cause 示例。模型輸出不得由 Host 補值、刪欄或修復；完整 Schema、Strict Parser、Grounding 與 Publication Eligibility 仍須通過。

ParserFailureEvidence 可選新增 rule_code／field_path；必須兩者同時存在且符合 contracts.LOCAL_CONTRACT_RULE_FIELDS 的封閉配對。僅由可信本地 Guard 產生，不解析任意 Exception Message、不保存違規值／Raw Response／Prompt／Secret。未知例外保留既有 Generic Code。原 Failure Class、Parser Code、Retry Safety／Same-Try Eligibility 不變。缺省欄位在 Encoding／Semantic Digest 中省略；歷史反序列化補 None，原 Artifact／Digest／Replay 不變，不回寫歷史 Failure。

Target05 已確認 Local Parser 拒絕，但 Exact Failing Field 不可由既有 Evidence 還原；新診斷不代表已確認 Target05 單一根因或 Target06 Provider Acceptance。


### Target07 Prompt @4 與 Safe Validation Failure Evidence（2026-11-30）

新增 demo-google-gemini35-flash-lite-generation-profile-v1@5，精確綁定 spec016-rca-prompt-v1@4／Configuration Version 5。歷史Profile／Prompt／Config不覆寫。Model gemini-3.5-flash-lite、SDK2.25.0、v1beta、Thinking MINIMAL、application/json、4096 Output Tokens、30秒／一次Attempt、No Retry／Fallback不變。

Local Result spec015-rca-result-v1@1 SHA仍為 `313b5eaee377a9fce682e214539641439b10f55432ba5bb3fb8b5b211754d3d7`；Provider Wire demo-spec015-rca-wire-schema-v1@1 SHA仍為 `c68aef9b841c7acf9f0b164f4c53ee05716705840299420d1badf7f2d738a3ba`。新增Prompt不改變任何Schema、DTO、Bounds、Grounding／Calibration／Classification predicate。

Prompt @4在原Catalog／Projection上精簡明示既有規則：Observed Fact逐字複製canonical text，不重新排版／重排／翻譯，正確區別外層JSON escaping；指定Claim ID順序與精確「; 」串接，factual與Guidance類別不可混用；Hypothesis支持／反證各自不得超出Claims聯集；Inference支持／反證互斥且不得虛構反證；v1禁止IDENTIFIED，MOST_SUPPORTED需Inference、Top非LOW且前兩名不得同Grade，不能為通過而提高Grade，證據不足可合法INCONCLUSIVE。現有certainty子字串definitely／proven root cause／certainly／必然／已證實在否定或引用時仍會拒絕；本輪只明示，不改lexical guard。NO_MATCH保持Knowledge Gap／無虛構Knowledge／無SOP_BACKED。

GenerationFailure新增可選ValidationFailureEvidence，含closed rule_code／field_path、觀測structured-response SHA、已驗證InvocationMetadata。Rule／Path只由可信本地Guard產生；未知Guard保留generic fallback，其他Failure Class不得誤標Grounding。Validation Evidence與Parser Evidence語意分離。deterministic failure保留原response.boundary_evidence，不推論HTTP Status、Model Identity或缺少Usage；不保存Raw Prompt／Response、Claim值或任意Exception Message。

沿用既有Failure Store／SQLite payload，不變更DDL。validation_evidence=None時Encoding／Semantic Digest省略該欄；歷史Decode補None，不回寫舊Row。原Failure Class、Retry Safety及Same-Try Eligibility不變。新Prompt static commitment由Native canonical helper計算，與實際動態Request SHA區分；新Config Commitment與External SHA依實際位元計算，待Human新Source Acceptance後才可正式綁定。
# Claims-first 生成契約（2026-11-30，新增版本；歷史契約不變）

授權：PM Decision — Claims-first RCA Simplification，SHA-256
`dac222e6c87170657e0ce415dc439adc5aab7eccb213f55ddafbdbe46bd89f6c`。

Provider Result Contract 新增 `spec015-rca-claims-first-v1@1`；Generation
Config format `3.0`、Profile `demo-google-gemini35-flash-lite-generation-profile-v1@6`、
Prompt `spec016-rca-prompt-v1@5`、Configuration revision `6` 精確綁定此行為。
它與持久化 Native Result `spec015-rca-result-v1@1` 分離，後者的欄位、Schema、
Encoding、Digest 與 Candidate A／D／E Public Interfaces 不變。這不是舊 Response 修補。

Provider 提交 Claims、必要引用、結論、排序的 hypothesis claim IDs、guidance claim IDs
與 limitations。不得生成 summary、severity_assessment、hypothesis statement／reasoning_summary
或 guidance description。Native 在檢查 ID、類別、支持／反證與 lineage 後，按明確選定的
Claim ID 順序，以 `; ` 串接文字。Observed Fact 的 Provider text 必須為 null，Native 僅從
已准入 Evidence catalog 的選定 reference 取得 canonical fact text；不得新增、刪除或改寫事實。
Hypothesis rank 依陣列順序產生；Evidence／Knowledge sets 為所覆蓋 Claims 的穩定聯集。
Hypothesis grade 為其 inference grades 最低值；只有 observation 時為 LOW。Guidance source
依同質 guidance claims 推導，混合 authority 拒絕。Completeness／Knowledge Gap 來自准入 projection。

| Guard 類別 | 決策 | 替代保障 |
|---|---|---|
| 五種展示文字逐字相等 | DERIVE | 模型不提交展示文字；Native 確定性組成後仍檢查完整 coverage |
| Observed Fact 重複文字 | DERIVE | 單一合法 Evidence Reference；canonical text／commitment 由既有權威產生並核驗 |
| Hypothesis rank／重複 Reference sets／guidance source | DERIVE | Claim IDs、類別及引用先驗證；不補造 Claim 或 Evidence |
| Reference／Snapshot／SOP Authority／Ground Truth isolation | KEEP | 原有 public authority／完整最終驗證與 fail-closed persistence |
| certainty substring | SIMPLIFY | 僅新版移除明確否定與雙引號引用中的詞彙提及；其餘既有 certainty／confirmed root cause 主張拒絕；不是一般自然語言真偽證明器 |
| MOST_SUPPORTED 結論強度 | KEEP／SIMPLIFY（新版） | Rank 1 必須包含非 LOW inference，推導 grade 嚴格高於所有其他假說；同 grade 無可驗證優勢時須用 INCONCLUSIVE；不要求較低名次彼此 grade 不同，不自動重排或提升 grade；不產生 IDENTIFIED 因果權威 |
| INCONCLUSIVE | SIMPLIFY | 合法結論；新版要求非空 limitations 揭露不確定性，不強制所有結論為 INCONCLUSIVE |
| Array／Numeric／Text Bounds、secret isolation | KEEP | Wire subset 之外完整 Local DTO、Parser 與資源限制仍適用 |

任何非法 Claim／Reference、缺失必要 coverage、支持與反證重疊、虛構 Knowledge 或 SOP
authority 均整份拒絕，不丟棄、不自動補齊。NO_MATCH 保持 Knowledge Gap，禁止 SOP-backed
guidance。MATCH 仍須通過既有 chunk applicability／provenance／SOP eligibility 驗證。
Provider schema、Prompt 與 Config commitment 各自依 canonical serialization 計算。
歷史 Profile @1～@5、Prompt @1～@4、Failure diagnostics／retry safety 與 replay 不變。

最終 Calibration 修正：僅新版 MOST_SUPPORTED 比較全部競爭假說，而非只比較 Rank 2。
較強競爭者使用封閉診斷 `MOST_SUPPORTED_TOP_NOT_STRONGEST`；同級競爭者沿用
`MOST_SUPPORTED_TIED_TOP`，Field Path 均為 `hypotheses[].evidential_support`。
新增 allowlist code 不改變歷史 Failure DTO／Encoding／Digest 或 Store Schema。
MEDIUM/HIGH 或 MEDIUM/MEDIUM 等無唯一優勢組合可合法 INCONCLUSIVE；單一非 LOW
假說或 HIGH/MEDIUM/MEDIUM 等 Rank 1 唯一較強組合可合法 MOST_SUPPORTED。
# PRD-004 SOP-backed 離線輸入契約補充（2026-12-02）

Profile `demo-google-gemini35-flash-lite-generation-profile-v1@7`、Prompt
`spec016-rca-prompt-v1@6`、Configuration Revision 7（Format 3.0）為尚未授予 Live Scope
的獨立候選版本。Claims-first Provider Contract `spec015-rca-claims-first-v1@1`、Native
Result `spec015-rca-result-v1@1`、Schema、Grounding、Bounds、Retry Safety 均不變。
歷史 Profile @6／Prompt @5／Config 6 的投影與 Prompt bytes 維持不變。

僅新版 Profile 的 canonical Knowledge Projection 增加 `knowledge_reference_catalog`，
由既有 Public Snapshot／Provenance 產生完整 `KnowledgeReference` 欄位及
`sop_backed_eligible`，避免要求模型猜測 metadata／corpus／build／index commitments。
Catalog 不是新增知識授權；模型引用仍須逐欄符合實際 included chunk、Snapshot Lineage
及原 SOP eligibility 驗證。截斷或不具合法 Authority 的 chunk 不得因 catalog 而取得資格。
Prompt 明示 applicable guidance 不是 incident cause 的證明。NO_MATCH／MODEL_SUGGESTED
與既有 Claims-first deterministic composition 保留，禁止 Host 修補非法模型輸出。
