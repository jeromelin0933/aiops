# SPEC-018 — Product API & Human Workflow

**v1.0 — Approved / Implementation Pending**

**Owner** PM（林子豪）

**Baseline** `integration/prd-005` @ `8ef3667c8e986f848497d96cf1635d144cadc8d9`

Gate 0 已關閉，PM 已核准 D1～D7。依 2026-12-07 PM 授權完成局部核對及驗證後，018-A [Shared Contract](../../src/product_contracts.py) 凍結。018-B Runtime／API Implementation 與 PRD-005 E2E 尚未完成。

## 1. Authority、目的與範圍

[PRD-005 v1.0](../prd/PRD-005_AIOps_Product_Integration_Human_Workflow_ChatOps.md) P5-G1 優先交付五分鐘可實機展示的閉環。工程師從 Jira 到 Dashboard 一次提交處置，主管以同一筆審核驗證 Recovery，Discord 協作者可查有據可溯的 Incident 資訊，SOP 差異可轉為待審 Candidate。

[PRD-003](../prd/PRD-003_Alert_Correlation_Incident_Management.md) 與 SPEC-008／009 擁有 Incident 與 Workflow，SPEC-011 擁有 Runtime 組裝及復原。[PRD-004](../prd/PRD-004_Evidence_Grounded_LLM_RAG_Root_Cause_Analysis.md) 與 SPEC-012～017 擁有 RCA、Evidence、Knowledge、Generation、Publication 及正式評估。SPEC-018 擁有產品投影、受控操作入口與共同契約。參照 [Integration Context](../handoff/prd004-to-prd005/INTEGRATION_CONTEXT.md)、[Native Catalog](../handoff/prd004-to-prd005/PUBLIC_INTERFACE_CATALOG.json) 與 [Technical Handoff](../handoff/prd004-to-prd005/PRD004_TECHNICAL_HANDOFF.md)。

PoC 排除登入、帳號管理、SSO／RBAC、第二套 Runtime、複製核心 Store、通用 Framework／Event Bus／Queue、任意 live query、自動 SOP 寫回及 Demo Reset。Candidate UI、外部投遞及 ChatOps 由各自 SPEC 實作。

## 2. 核准決策與實作責任

| 決策 | 已核准方向 | 契約與驗證位置 |
|---|---|---|
| D1 | 單一 Runtime，內嵌 localhost Product Service | §3 與 AC-018-A |
| D2 | Native Service-first，薄 JSON HTTP Adapter | §4 與 AC-018-B |
| D3 | 拿既有 Public Reads 組合 Current、Evidence、SOP | §5 與 AC-018-C |
| D4 | 固定 PoC Profile，沿用 SPEC-009 Guard、Receipt、Replay | §4、§6 與 AC-018-D/E |
| D5 | Committed Revision 驅動 Candidate，錯過可補建 | §7.1 與 AC-018-F |
| D6 | Adapter 擁有 Mapping 與 Delivery State | §7.2 與 AC-018-F |
| D7 | 單一 Discord Client、Scoped Handler、共享 Demo Host | §8 與 AC-018-G |

## 3. Runtime 與 Transport

重用 SPEC-011 composition、startup recovery barrier、Native Store 與既有執行關閉順序。HTTP 綁 localhost，優先使用 Python stdlib。Dashboard 透過 HTTP，SPEC-020／021 使用同一組 Native Service。若輕型 Framework 有可量化的實作收益，先提具體相依變更給 PM 裁決。

Composition 依各 Store 的連線所有權派送短 Read／Command。HTTP handler 只解析、派送及序列化。保留 thread-affinity 與 Store 鎖定／交易語意，禁止跨 owner 使用 connection、修改 SQLite 全域行為、移用 A／D one-shot override 或以 private SQL 取代 Public Ports。Incident Store 與 Runtime Work／Continuation 的 SQLite 連線須特別核對建立、使用及關閉 owner。長 Provider 或 Adapter 工作不得占用所有短操作的執行能力，也不得持有 Workflow transaction。必要的小型派送接線與背壓可由 018-B 實作。

Health 在 recovery／readiness barrier 完成且服務可接收可信操作後回 200。SPEC-011 允許隔離的 RCA／Knowledge capability degradation 時，受影響讀取各自帶 typed 狀態。啟動中、暫停接單或正常停止中的可達 listener 回 503，阻斷服務 readiness 的 integrity／repair failure 回 500。Shutdown 先停止接收新業務操作，受控完成已接收操作或保留 receipt 查詢／重播能力，最後由原 owner 釋放 Store。選擇派送方案前，018-B 須用受控慢 Provider／Adapter 驗證讀取、命令、啟動及停止。018-A 的契約檢查未涵蓋 Runtime concurrency。

## 4. Service、JSON 與錯誤

`src/product_contracts.py` 定義欄位型別、nullability、enum 值及完整 Native signatures。Protocol 由各 Owner 實作，無預設服務。Native 端以 `Found[T] | Failure` 回傳，DTO 採 TypedDict，HTTP 以相同欄位名稱與結構序列化，包括巢狀 Result。HTTP 統一 JSON envelope `{"status":"FOUND","value":...,"error":null}` 或 `{"status":...,"value":null,"error":{...}}`。成功集合可以是空陣列。Response 每個定義欄位均存在，未知或不適用只在允許 null 的欄位傳 null。時間以 UTC RFC 3339 字串呈現。IDs 是非空、無前後空白的 opaque 字串，URL path segment 依傳輸編碼，Authority 判定使用解碼後的完整 ID。版本與 Revision 序號為正整數，JSON bool 不當作整數。

POST 僅接受表列 request DTO，拒絕額外欄位。可空的 `additional_note`、`deviation_reason`、`review_note`、`recovery_note` 可省略，邊界統一補 null，再建立 Native request。其他欄位必填，非 null 字串依 Native validation。Path ID 由路由提供。POST 客戶端不得傳 actor、authoritative time、Incident 狀態或結果 ID。GET query 只允許表列參數，每項至多出現一次，未知或重複項目回 400。

| Method & path | Native method | 最小輸入與輸出型別 |
|---|---|---|
| GET `/api/health` | `health()` | 無 → Health |
| GET `/api/incidents?view=active` | `list_incidents("active")` | view 必填 → list[IncidentSummary] |
| GET `/api/incidents?view=history` | `list_incidents("history")` | view 必填 → list[IncidentSummary] |
| GET `/api/incidents/{id}` | `read_incident(id)` | Incident ID → IncidentDetail |
| GET `/api/incidents/{id}/evidence` | `read_bounded_evidence(id, *, version_id=None, evidence_snapshot_id=None, latest_capture=False, limit=20)` | Incident ID，選項見 §5.2 → BoundedEvidence |
| GET `/api/incidents/{id}/rca` | `read_rca(id)` | Incident ID → RcaOverview |
| GET `/api/incidents/{id}/rca/versions/{version_id}` | `read_rca_version(id, version_id)` | Incident、Version ID → RcaVersion |
| GET `/api/incidents/{id}/sop-references` | `read_sop_references(id, *, version_id=None)` | Incident ID，選填 version_id → SopReferences |
| POST `/api/incidents/{id}/start-work` | `start_work(id, request)` | WorkflowRequest → WorkflowReceipt |
| POST `/api/incidents/{id}/resolutions` | `submit_resolution(id, request)` | SubmitResolution → WorkflowReceipt |
| POST `/api/incidents/{id}/review-attempts` | `review_attempt(id, request)` | ReviewAttempt → WorkflowReceipt |
| GET `/api/incidents/{id}/operations/{operation_id}` | `read_operation(id, workflow_operation_id)` | Incident、Workflow Operation ID → WorkflowReceipt |

Native-only `list_resolution_revisions(incident_id) -> Result[list[ResolutionRevision]]` 是 SPEC-019 的恢復來源。Candidate routes 由 SPEC-019 負責，Mapping／Delivery API 由 SPEC-020 負責。每條表列路由的合法輸入及輸出見 [合成契約範例](../../tests/fixtures/prd005/SPEC018_CONTRACT_EXAMPLES.json) 的 `http`，同檔另含 Native 交接範例。

| HTTP | status | 決定原則 |
|---|---|---|
| 200 | FOUND | 讀到合法 projection 或已確認的 durable Workflow 結果，包括合法未通過的 Review。 |
| 400 | INVALID | 請求格式、欄位、Profile、證據 selector 或輸入範圍不合法。包括 Native `INVALID_WORKFLOW_MUTATION`、`INVALID_RESOLUTION_EVIDENCE`、`INVALID_REVIEW_ATTEMPT`。 |
| 403 | FORBIDDEN | allowlisted Profile 對應的 Actor 未通過 `WORKFLOW_ACTOR_MISMATCH`。 |
| 404 | NOT_FOUND | 權威讀取確認沒有 resource，或 ID 不屬於已定位 Incident。不得暴露別筆資源。 |
| 409 | CONFLICT | Lifecycle、CLOSED mutation、stale Revision、receipt identity 或 Revision conflict。 |
| 503 | UNAVAILABLE | Readiness、來源暫時不可用、暫時性 Store failure 或結果未確認。 |
| 500 | INTEGRITY_FAILURE | 壞資料、schema／repair、Authority 矛盾、伺服器傳給 Native Port 的非法 key，或 server-generated time 觸發的 `WORKFLOW_TIME_REGRESSION`。 |

`SourceError.source` 為 `PRODUCT`、`INCIDENT`、`EVENT`、`RCA`、`EVIDENCE`、`KNOWLEDGE`、`GENERATION`、`RUNTIME`、`JIRA`、`DISCORD`、`CANDIDATE` 或 `CHATOPS`。保留 Native error code、status 或 failure kind 原值及 retry disposition。上游 `REPAIR_REQUIRED` 要保留在 disposition，且有原始 code 時照錄。例：`WORKFLOW_RECEIPT_CONFLICT` 屬 409，仍保存原本 `REPAIR_REQUIRED`。上游未提供 disposition 時傳 null。Product 自定代碼使用語意名稱，如 `INVALID_REQUEST`、`RESOURCE_NOT_FOUND`、`NOT_READY`、`OUTCOME_UNKNOWN`。訊息是對操作者安全的簡短說明，field_path 無法定位時用 null。異常內容、原始 SQL／prompt／credential 不進 DTO。巢狀 Event／Mapping／Delivery 結果依各來源保留相同狀態語意，已驗證的 Incident Detail 仍可回 200。

## 5. Incident、RCA、Evidence 與 SOP 投影

### 5.1 Incident、Current 與 History

Active 以 SPEC-009 workflow status 選 OPEN、ASSIGNED、IN_PROGRESS、AWAITING_REVIEW。History 選 CLOSED。Native correlation eligibility 仍由 SPEC-008／009 管理。列表採各狀態 public read、按 Incident ID 去重與升冪排序，容許跨讀取短暫 eventual consistency，沒有全域跨 Store Snapshot。Detail 保留 Incident ID、severity、assignee／reviewer、Event IDs 與 anchor、最新 committed Revision 及 Native unified timeline 排序。Timeline 依 Native source、時間與 source-local order 投影，Correlation 帶 Event ID，Workflow 帶 Actor 與行為 reference。已確認無 Revision 時 latest_resolution 為 null。

`IncidentDetail.correlated_events` 以既有 `EventStore.read_all_authoritative()` 對照該 Incident 的 event_ids。FOUND 回傳按 event_ids 同序且一對一的 EventSummary。摘要取 Event 自己的 event_id、event_type、event_source、severity、detected_at、service_name 及可確認的 downstream_service／external_service。target_service 只採既有 Trusted Event selector 所承認的來源欄位，例如 rate-limit Event 的 `triggered_features.target_service`。未提供的服務欄位回 null。Native Event contract 沒有 scenario_id，展示情境標籤不進 EventSummary 或診斷依據。確認讀取完整後，已關聯 ID 缺失、來源有重複 identity、必要欄位無效或讀取完整性失敗，回巢狀 INTEGRITY_FAILURE（如來源例外 `EventStoreReadIntegrityError`）。暫時無可用權威來源回巢狀 UNAVAILABLE。保留 Incident 的事件關聯與 Timeline，避免把故障顯示成空清單。此投影沿用 Detail 路由。

RCA 先定位 Incident，再由 `get_aggregate_by_incident` 定位 Aggregate，以 `get_current` 回傳的 coherent Current／Version／Artifact／Attempt Lineage／APPLIED Publication 為 Current 權威。必要時用 Native `RcaPublicationCoordinator.inspect(publication_operation_id, *, target=None)` 做 receipt-first 唯讀對照。對已驗證的 `A_COMMITTED_008_INCOMPLETE`／`SPEC_008_APPLIED_A_INCOMPLETE`，以 `pending_publication` 報告較新的 target，保留可證明的先前 A Current，未完成 target 只列為 COMMITTED_UNPUBLISHED。初始發布在此期間 current 仍為 null。多筆未完成時僅投影同一 Incident 已確認的活動 publication target，無法確認則保留可確認的各 Version 摘要。GET 不觸發發布或復原寫入。競爭更新無法取得一致事實時可短重讀，`RcaPublicationObservationUnstable` 回 503。已確認的 `TARGET_CONFLICT`、`INCOHERENT_AUTHORITY` 或 Native integrity failure 回 500。

版本明細先比對 Aggregate 與 Incident scope，publication target 須一致。History 依 Native version number 升冪，保留 role、publication operation 及確認的 disposition，已發布歷史、COMMITTED_UNPUBLISHED 及 CURRENT 各自呈現。Version 的 try_ordinal 與 validated_result_id 取 Candidate A 版本所繫的 admitted successful Try，由 Current 的 attempt_lineage 或指定版本的 `get_attempt_lineage` 讀取。D result 或版本尾端不得替代 Current。

| 可確認事實 | RcaOverview 的表示 |
|---|---|
| 無 Current，且 Native facts 確認無初始義務／嘗試 | current／freshness 為 null，attempt_status=NONE。Dashboard 可呈現 NO_RCA_YET。 |
| 無 Current，初始義務／嘗試可確認 | current 為 null，attempt_kind=INITIAL，phase 依事實為 PENDING／GENERATING／FAILED，COMPLETED 也只表示 attempt 完成。 |
| 有合法 Current | current 帶 APPLIED 發布、Artifact completeness 與 binding，freshness 取 Native FRESH／STALE。 |
| 有合法 Current 且刷新 pending／generating／failed | 保留該 Current，另以 REFRESH kind 和 phase 表示；生成／發布進度不得改寫 Native freshness。 |
| 無法確認 attempt facts | attempt_status=UNAVAILABLE，未確認的 kind／phase／ID 為 null，有錯誤則帶 attempt_error。Current 若可確認仍可回傳。 |
| 無法確認 Current authority | 外層 typed UNAVAILABLE 或 INTEGRITY_FAILURE。 |

已確認 attempt 的 attempt_status=CONFIRMED，未入列的 PENDING 可無 attempt_id。顯示合成狀態由獨立 facts 組合；DEGRADED 不覆蓋 freshness、publication 或 phase。Runtime Work／Continuation 提供未完成階段及 failure 線索，A attempt lineage 提供 generation lifecycle。粗粒度 Incident `rca_status` 初值 PENDING，單靠它不能確認已開始或失敗。沒有可用 Native 事實時，保留已確認部分並顯示 availability，禁止猜測。

### 5.2 Evidence 與 SOP 的 Incident scope

- Evidence 預設取 authoritative Current Artifact 的 Snapshot。可改以 `version_id` 取特定版本、以 `evidence_snapshot_id` 取指定 capture，或以 `basis=latest_capture`（Native `latest_capture=True`）取該 Incident 最新已確認成功且完整綁定的 Capture Snapshot。三個 selector 互斥。Latest Capture 用 Native 已提交 capture facts，依 `snapshot_at`、`snapshot_id` 定序，未提交的採集只呈現在經確認的進度。Scope 比對包含 Incident、Aggregate／Version、Snapshot 與 Revision，不接受不相符的繫結。已發布版本指向的 Snapshot 缺失適用 integrity／availability，而無匹配的明確請求則為 NOT_FOUND。
- `version_binding` 在 Current／Version 查詢帶完整 Incident、Aggregate、Version、B Snapshot／Revision 與 C Snapshot。Capture 查詢為 null，即使其 Snapshot 恰與某版本相同也不聲稱 RCA 採用它。快照 metadata 提供 capture operation、source/bounds policy、capture time、source window、source status，以及 Event refs。EvidenceItem 的 record_id 取 persisted `record_semantic_identity`，text 取 Loki 的已脫敏 message，或由 Prometheus 保存的 labels 與 value 組成簡短單點摘要。依 observed_at、source、record_id 升冪排序。limit 為 1～50，預設 20。truncated 表示 Product 省略了已持久化的 records。上游採集範圍、完整度與 source 狀態仍以 Snapshot facts 為準。沒有快照不可推成空來源。
- SOP references 預設取 Current，選填 `version_id` 可綁已定位版本。從同一 Artifact 的 legacy refs 或 typed claim facts，配合 C 的 frozen `read_snapshot`／`read_provenance(KnowledgeSnapshotKey(...))` 驗證各 binding。只回傳 Artifact 已引用且 C 依 `sop_backed_eligible`／`guidance_authority` 確認可作 SOP-backed 的 refs，並保留來源版本、段落、chunk 和可確認的 commitment。MATCH 可有空引用，表示沒有符合這個條件的引用；contextual-only 或 eligibility 未能證實的 Knowledge 不視為 SOP。NO_MATCH 必須由 C 已凍結結果確認，回 FOUND 及空 references，不能以 knowledge_gap、空清單或缺檔推定 NO_MATCH。
- RCA action 保留 SOP_BACKED／MODEL_SUGGESTED 與 refs。Knowledge read 暫時失效仍可顯示已驗證 RCA 的原始 guidance 標記及 Snapshot 參照，SOP 獨立端點保留 failure。各下游共用 `ProductReads` 的 ReadIncident、ReadRca、ReadBoundedEvidence、ReadSopReferences，避免再觸發 RCA、RAG 或直接查 ChromaDB。

預設 Evidence／SOP 若確認尚無可選取的 Current，回 404。底層讀取或繫結無法驗證時依 503／500 規則。C 即使回 FOUND envelope，frozen resolution 為 `RETRIEVAL_UNAVAILABLE` 時 SOP read 仍回 503，保留該原始代碼。Legacy Artifact 可用已驗證的 Snapshot facts 與 legacy refs 表達可確認的 provenance，僅在上游未提供對應欄位時留 null。Native `REPAIR_REQUIRED` 或矛盾繫結依 500 規則保留原始 failure。

#### 版本引用解析

1. `EvidenceReference.reference_id` 是 Artifact 內的識別碼。以 RCA Version 的 Incident、Evidence Snapshot／Revision binding 與 Native reference 的 Snapshot ID 確認 scope。依 `reference_schema_version` 解讀 `canonical_path`，v1 使用 SPEC-015 對 Snapshot admitted facts 的路徑及 `evidence_fact_commitment`。必須先比對整個被指向的 fact commitment，才可從已驗證的完整 Event／Record fact 取 `resolved_target`。
2. `resolved_target.kind=RECORD` 的 identity 取該 fact 的 persisted `record_semantic_identity`，以相同 Incident、Version、Snapshot／Revision 的 `BoundedEvidence.items[].record_id` 對照。EVENT 的 identity 取 Native event_id，對照同一 Snapshot 的 event_ids，並可用同 Incident 的已驗證 EventSummary 顯示。截斷造成的缺列只表示當次有界輸出未包含該項。Legacy、非完整 Event／Record fact 或暫時無法驗證連結時 `resolved_target=null`，保留可確認的 Artifact 欄位。已確認矛盾的 Snapshot、路徑或 commitment 屬 INTEGRITY_FAILURE。
3. `Guidance.knowledge_reference_ids` 與 `SopReference.reference_id` 同屬所選 Artifact；`chunk_id` 屬 frozen Knowledge Snapshot。先用同 Incident 與 Version 的 `knowledge_snapshot_id` 確認 Snapshot 與 provenance，再依 chunk ID 核對 corpus、build、index、document／version、section 與上游提供的 commitments，最後套用既有 SOP eligibility。只有 scope 一致且通過驗證的 Artifact 引用可供使用。

`ChatOpsCitation` 的 incident_id 固定為已解析 scope。INCIDENT 可用 event_id 作 reference_id，version_id／snapshot_id 為 null。RCA 使用已讀取的 version_id，snapshot_id／reference_id 為 null。EVIDENCE 使用 B snapshot ID，同一結果帶有 version_binding 才填 version_id。reference_id 可為該有界結果所含的 record_id，或在引用整份 Snapshot 時為 null。SOP 使用已驗證的 version_id、C snapshot ID 與 `SopReference.reference_id`。工具只引用當次可確認的內容。

| 基準接線點 | 已核對的 Native 讀取 |
|---|---|
| Correlated Event | `EventStore.read_all_authoritative() -> list[dict]`，依 Incident event_ids 解析所需欄位。[Event Store](../../src/event_detection/store/event_store.py#L39) · [Trusted Event contract](../../src/incident_evidence/trusted_core.py#L222) |
| Incident、Timeline、Revision 及 Receipt | `get_incident(incident_id)`、`list_incidents_by_workflow_status(status)`、`list_unified_incident_timeline(incident_id)`、`get_latest_resolution_submission(incident_id)`、`list_resolution_submissions(incident_id)`、`list_review_attempts(incident_id)`、`get_workflow_operation_result(workflow_operation_id)`。[Incident Store](../../src/incident_management/sqlite_store.py#L960) |
| A／Incident Publication | `get_current(aggregate_id)`、`get_version_history(aggregate_id)`、`get_version(version_id)`、`get_publication_result(publication_operation_id)`；Incident `get_rca_relationship(incident_id)`／`get_rca_publication_result(publication_operation_id)`。[RCA Read Port](../../src/rca_persistence/contracts.py#L978) · [Publication Inspection](../../src/rca_integration/publication.py#L119) |
| B Evidence | `resolve_snapshot(snapshot_id, *, accepted_demo_version=None)`／`resolve_revision(revision_id, *, accepted_demo_version=None)`；Latest Capture 可依 `enumerate_recovery_facts()` 的已確認 Snapshot 與 outcome，驗證 integrity/readiness 後以 Incident scope 使用。Live 使用 Native 預設可接受版本。[Evidence Store](../../src/incident_evidence/sqlite_store.py#L291) |
| C Knowledge | `read_snapshot(key)`／`read_provenance(key)` 回 KnowledgeReadResult，以 A Artifact 的 knowledge_snapshot_id 建立 KnowledgeSnapshotKey。[Snapshot Service](../../src/knowledge_index/snapshot.py#L595) |

## 6. Human Workflow 與操作回復

正式流程維持 OPEN → ASSIGNED → IN_PROGRESS → AWAITING_REVIEW → CLOSED。AUTO_ASSIGN 由既有 Runtime 執行。Product 入口只接受 START_WORK、SUBMIT_RESOLUTION、REVIEW_ATTEMPT，無獨立 CLOSE。

Server 把 `engineer-a`、`engineer-b`、`engineer-c`、`supervisor` 映射至現有配置中的同名 Domain Actor，由 Native current assignee／reviewer Guard 裁定。START_WORK 要求 ASSIGNED。SUBMIT_RESOLUTION 允許 IN_PROGRESS 及 AWAITING_REVIEW 的 append-only resubmission，SOP NO 必填 deviation_reason。Review 指定最新 committed Revision 的正整數序號，同一 attempt 的 approval 與 recovery verification 同為 true 才 CLOSE。合法未通過仍保存 Review、Audit 與 Receipt，維持 AWAITING_REVIEW。RCA、Candidate 或外部投遞不成為 Closure Gate。

Server 在 dispatch 產生權威 UTC time。客戶端為每個新意圖產生一次 `workflow_operation_id`，未知結果先讀 Receipt 或以同 ID 重送完全相同的語意 payload。Domain 在可變的狀態檢查前比 immutable identity（Incident、action、mapped Actor、有效表單欄位），authoritative time 排除在 identity 外。重播回傳原結果。事件、Revision、Attempt、Version 與 Operation ID 均直接沿用 durable Native ID。

Product 以 Native `get_workflow_operation_result` 讀已提交 receipt，再以 action-specific `result_reference` 在同 Incident Durable Reads 找回原 Revision 或 Review。START_WORK 的 reference／resolution／review 全為 null。SUBMIT_RESOLUTION 帶當次 Revision，REVIEW_ATTEMPT 帶當次 RecordedReview；兩者分別保留 native result_reference。Receipt 回傳當時的 resulting_status，查詢或重播時不重讀當前狀態替換結果。非 Product 動作或異 Incident receipt 不作 Product 結果。可確認的 missing receipt 回 404，不能推定當時請求絕不會提交。重新投入時保留同 ID；已收到非法語意的明確拒絕後，修正後的新意圖另用新 ID。Receipt 指向已提交紀錄且讀取失敗時須保留 typed failure。

## 7. Candidate 與 External Delivery

### 7.1 Durable Resolution Revision → Candidate

018 在 SOP NO Resolution 成功持久化後立即以 `CandidateHandoff.ensure_automatic_candidate(revision)` 嘗試建立。建立失敗或耗時要與正式 Workflow 隔離，不 rollback、不把合法 Resolution receipt 改成 Command 拒絕。經受控派送仍以 committed Revision 的事實為唯一恢復來源。

019 以不可變 `resolution_submission_id` 作唯一鍵。啟動與受控 reconciliation 用 Product 的 active/history Incident list 加 `list_resolution_revisions`（含 CLOSED 及非最新 Revision），補掃全部 SOP NO。跨列表短暫遺漏由後續 reconciliation 重掃。Native 確認 Incident 存在而無 Revision 時回 FOUND 空集合，讀取出錯不可當成已掃清。人工提案由 019 以指定 Incident／Revision 向同一 read 確認，操作者依 PRD 與 Domain Actor 資訊驗證。兩種建立共用 unique key，撞到既有 Candidate 回既有 ID，保留原 Review 結果。019 的 Candidate Store、隊列、Review 與 Audit 自持。無分散式交易、通用 Outbox 或自動知識寫回。

### 7.2 Mapping／Delivery

SPEC-020 實作 `ExternalMappingReads` 與 `ExternalDelivery`。每個 Incident 可有一張主要 Jira Ticket、一個主要 Discord Thread。`read_mapping` 以 Incident、target 回穩定外部 ID、可顯示 ID、可選 URL；未接線為 UNAVAILABLE，確認未建立為 NOT_FOUND。`read_delivery` 回該 Incident／target 最近一次 durable DeliveryState（以 Adapter 提交順序決定），可在 mapping 建立前提供故障或未知結果。歷史 durable delivery ID 保留於 Adapter，`reconcile_delivery` 受同 Incident／target 限制，對單筆記錄執行對帳及有界補送並回再次確認的 state。可記錄合法 FAILED 或 OUTCOME_UNKNOWN 結果，後者先對帳才可安全重試 create。

018 Detail 透過上述讀 Port 顯示 Jira／Discord 資訊，以 durable Product 讀取為基礎供 020 產生投遞投影。外部映射不寫 IncidentRecord.external_refs，Jira Done 或 Discord Closing Summary／Lock／Archive 只在 authoritative CLOSED 後投遞。外部故障不 rollback Incident／RCA。

## 8. 下游交接與 Final Demo Host

| Owner | 使用／實作介面 | 可獨立開始 | 等待 018-B |
|---|---|---|---|
| 019 · PM | Dashboard 消費 §4 HTTP 與 DTO；Candidate 實作 CandidateHandoff，使用 ResolutionRevisionReads、Incident lists | Active／History、Detail、表單與 Candidate Store／Queue／Review，可用合成 HTTP／Native 替身 | localhost 路由、原生 Workflow receipt、即時通知式交接與實際復原掃描 |
| 020 · Tako | 消費 ProductReads、ProductService.list_incidents；實作 ExternalDelivery、DiscordThreadScope，呼叫 ChatOpsHandler | Mapping／durable delivery、未知結果對帳及 Bot lifecycle，以同契約替身開發 | Runtime 接線、正式 lifecycle／RCA 投影、Detail mapping 回讀 |
| 021 · 夜羽 | 消費 ProductReads 的四項讀；實作 ChatOpsHandler，接收 020 已解析 scope | 工具 allowlist、繁中問答、引用與 availability 表達，使用 scoped 替身 | 正式 Product Read／Snapshot 投影與 020 Client 實機串接 |

018 Owner 修改本 SPEC、共用 module 及契約 fixtures。019～021 各自擁有實作、各自 SPEC 與替身，介面變更集中由 018 Owner 提 PM 審閱，避免多人修改同檔。後續 020／021 prompt 依既有治理包括 Level 1 Autonomous、Level 2 Report Only、Level 3 PM Decision Required、Native Goal 自主工程、Independent Reviewer、AC 驗證、Implementation Delivery Report、Final Demo Host Human Setup 及 PM Integration／Merge Approval。

020 擁有唯一 Discord Bot Application／Client Runtime。用 `resolve_thread_incident(server_id, thread_id)` 確認 scope，再傳 `ChatOpsRequest`，以 Discord 訊息／互動的穩定 ID 作 request_id。021 用該 Incident ID 建立四項唯讀工具閉包，工具參數不接 Incident ID，Version／Snapshot selectors 只能使用已從相同 scope 確認的 refs。四項工具僅傳足以回答問題的安全片段，最多各 20 筆 timeline／history／evidence／SOP items，超出標示截斷，不自行擴充查詢範圍。輸出繁中答案、可追溯 citations 及回傳 request／Incident／Thread identity。來源欠缺時說明限制。020 送出前重查 thread mapping、Thread lock／archive 及 authoritative Incident Lifecycle。CLOSED／Locked／Archived 不送出 ChatOps 回覆且不重新開啟。020 與 021 均可使用替身驗證此邊界。

指定 PRD-004 Knowledge Host 為 Final Demo Host，由富裕協助，沿用既有 Runtime 與 Active ChromaDB。其他成員無須複製索引或重新 Embedding。Human Account 以本人已授權帳號進入專題共用 Jira Project／Discord Server。Backend Service Credential 由各 SPEC Owner 附必要 Human Setup、欄位與最小相依，真實值不進 Git、Source、fixture 或回報。PoC Domain Actor 是 Dashboard 操作 Profile。ChatOps Provider 及使用上限獨立提出，不挪用 PRD-004 budget。維持 Host 既有 Python／相依相容性。

| Data mode | 權威與展示 |
|---|---|
| DEVELOPMENT_TEST | 合成 contract examples；Workflow 實測則使用合法 Native Commands 建立隔離資料。 |
| LIVE_PRODUCT | Host 官方 Runtime 的正式 Incident／RCA 資料，兩輪競賽用兩筆合法獨立 Incident。 |
| RECORDED_OFFLINE | Target08 是歷史 Presentation／Adapter fixture，保留 Synthetic Evidence-only、INCONCLUSIVE、NO_MATCH、Guidance Authority 與實際 lineage。曾有的隔離 APPLIED 僅適用歷史紀錄，正式 Live RCA、S2 Capture 與 SOP-backed RCA 需各自實證。 |

## 9. 驗收與交付界線

| AC | 保留的可觀察驗收 | 018-A 契約證據 |
|---|---|---|
| AC-018-A | Runtime／Product API 安全共存，startup、readiness、shutdown、thread ownership；慢 Provider／Adapter 不阻塞正常操作 | §3 責任與限制、Health 簽章 |
| AC-018-B | Active／History／Detail／Timeline 正確，保留 Incident 與 Event 關聯 | §4／5 列表語意、DTO、routes 與範例 |
| AC-018-C | RCA／Evidence／SOP 正確，保留 Current、freshness、lineage、可用性與 failure semantics | §5 與 Current／Stale／Unavailable 範例 |
| AC-018-D | 三項 Workflow Command 走 Native Domain 並回正式 Receipt | §6、三項簽章與範例 |
| AC-018-E | Actor、Revision、Review Failure、Replay Guard 正確 | §4／6，合法失敗與 rejection／replay 對應 |
| AC-018-F | Candidate Handoff 與 External Mapping 可真正接入 | §7，Ports 與替身範例 |
| AC-018-G | 019／020／021 可使用同一共同契約獨立開發 | §8，Ownership、四項 Reads 及 scoped handler |

018-A 交付文件、可匯入的契約、合成範例與聚焦測試，驗收定義、一致性和可消費性。離線測試的證據範圍僅涵蓋契約。完整 AC-018 的 Runtime、Workflow、HTTP API 執行驗收屬 018-B。PRD-005 E2E 另依整合與 Final Host 授權執行。

018-B 最小順序：

1. 在隔離 Store 上探測 SPEC-011 composition、成功／不就緒啟停、owner 與慢工作隔離。
2. 由 Public Ports 接出 Incident list/detail/timeline，再完成 coherent Current／History、Evidence／SOP，逐一覆核 scoped ID 與 typed failures。
3. 組裝三個 Workflow Command 與 Receipt read，驗證 wrong Actor、stale Revision、同次 Review gate、未知 outcome 與重播。
4. 接上 stdlib 優先的 localhost JSON，先以 Candidate／Mapping／Handler 替身驗證閉環邊界，再接各 Owner，依 PM 核准完成共享 Host 操作驗收。
