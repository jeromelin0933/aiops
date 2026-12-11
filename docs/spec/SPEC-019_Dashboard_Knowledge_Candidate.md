# SPEC-019 — Dashboard & Knowledge Improvement Candidate

**v1.0 — Approved / Implementation Pending**  
**Owner：** PM（林子豪）  
**Decision baseline：** D1～D6 與本文件全文及工程細化已由 PM 核准；v1.0 Engineering Contract 正式凍結。Implementation Authorization 由 PM 另行發出工作指示。  
**Implementation baseline：** `integration/prd-005` @ `dc57d767fb83ea81ae2819715726b71dce0b1081`（SPEC-018-B 已整合／Implementation CLOSED）  
**Delivery target：** 2026-12-14 Demo Freeze；2026-12-17 實機展示。  
**Repository destination：** `docs/spec/SPEC-019_Dashboard_Knowledge_Candidate.md`

| Version | Status | Change |
|---|---|---|
| 1.0 | Approved / Implementation Pending | PM 核准全文及工程細化；保留 D1～D6、SPEC-018 frozen contract 與 018-B 交付現況；未宣稱 Implementation 或 E2E PASS。 |

## 1. Authority、目的與 P0 範圍

本 SPEC 落實 [PRD-005 v1.0](../prd/PRD-005_AIOps_Product_Integration_Human_Workflow_ChatOps.md) P5-G1、P5-F01～05、F09～10、F12，支援 F06～07／F11 的外部狀態呈現與 Jira 導覽。Incident／Lifecycle／Resolution／Review 的權威仍為 PRD-003、SPEC-008／009；Runtime 生命週期為 SPEC-011；RCA／Evidence／Knowledge 為 PRD-004、SPEC-012～017；Product JSON／Native ports 為 [SPEC-018](SPEC-018_Product_API_Human_Workflow.md) 與 [`src/product_contracts.py`](../../src/product_contracts.py)；外部 Mapping／Delivery 為 SPEC-020，Discord ChatOps 為 SPEC-021。019 只新增操作呈現、Knowledge Candidate 領域及其受控入口，不建立第二個核心權威。

展示主線：由 Jira deep link 進入正式 Incident → 查看 RCA／Evidence／SOP → Engineer 明確 START_WORK → 提交 Resolution → Supervisor 對最新 Revision 提交同一次 Review／Recovery → 正式 CLOSED → 外部同步；SOP NO Candidate 自動建立，或 Engineer 對已保存 Revision 人工提出差異，Supervisor 可另行審核。

**Non-goals：** 通用監控平台、BI、進階篩選、登入／SSO／RBAC、額外 Runtime／HTTP server／Node build、公開部署、直接 Loki／Prometheus 查詢、再次執行 RCA／RAG、外部 Delivery retry UI、批次知識審核、KB／SOP／ChromaDB 寫回、reopen／reset／cleanup、自動修復及跨域重構。P5-G1 優先完成 P0 可重現閉環；不是 Production UI 或通用可靠性平台。

## 2. PM 核准決策

| ID | Engineering Decision | 契約位置 |
|---|---|---|
| D1 | Vanilla HTML/CSS/JS、stdlib-first、同源 localhost，沿用 018 Runtime／HTTP，允許隔離替身先開發 | §3 |
| D2 | Incident Operations Workspace；三個主要工作區、穩定 Incident deep link；繁中、簡潔展示優先 | §4 |
| D3 | RCA／Evidence／SOP 依 frozen projection 呈現；版本綁定、可用性與狀態誠實 | §5 |
| D4 | 固定 PoC profiles、inline Workflow、append-only Revision、latest review、receipt reconciliation | §6 |
| D5 | 獨立 durable Candidate Store、unique per resolution_submission_id、自動／人工建立、獨立審核及可恢復補掃 | §7～8 |
| D6 | 最小 Candidate JSON API、明確 owner paths、019-A Dashboard／019-B Candidate、PM 控管共用接線 | §9～11 |

## 3. Runtime、HTTP 與 Data Mode（D1）

### 3.1 實際接線基準

以 baseline 原始碼為準，非僅文件中的預定接口：

- `src/runtime_orchestration/cli.py`：`build_runtime_application(..., product_data_mode=None, product_port=None, candidate_handoff=None, external_mappings=None)`；`RuntimeApplication.run/close` 持有 startup／drain／close。正式 CLI `--product-port` 接受 1～65535 並啟用 LIVE_PRODUCT；省略時不開 Product API。程式化隔離測試可傳 0 取得暫時埠。
- `src/product_api/http.py`：`ProductHttpServer(service, port)` 綁定 `127.0.0.1`，以 Host allowlist 驗證、stdlib handler 提供既有 JSON routes。現況尚無靜態資產及 Candidate route 掛載點。
- `src/product_api/runtime.py`：`ProductService` 與 `CandidateHandoff`／`ExternalMappingReads` 注入、獨立 Adapter lane；`enqueue_candidate` 可因容量、故障或 shutdown 延後，並非 durable obligation store。

### 3.2 最小整合

正式 Dashboard 與 `/api/*` 由同一 Product HTTP listener 提供。Browser 只用相對 URL `fetch`；不使用額外 web server、proxy、CORS workaround、額外 Runtime 或新的第三方前後端套件。HTML/CSS/JS、字型及圖示皆可本機載入，不依賴 CDN；後端沿用 Python 3.10 相容語法與現有 dependencies。UI 可由簡單測試 harness 消費合成 JSON，但不得將 harness 作為 LIVE_PRODUCT 啟動方式。

019 提供固定 HTML shell、靜態資產、Candidate routes 與 handler/service；PM 另行授權對 `src/product_api/http.py`、`src/runtime_orchestration/cli.py` 的最小掛載／composition patch。既有 API 的 URL、DTO、HTTP status、Host validation、ready/drain 行為不得改變。`/api/*` 先按各自 owner 路由，未知 API 回 JSON NOT_FOUND，不被 HTML fallback 吞掉。頁面 routes 僅限 §4.1，靜態檔僅從指定資產目錄 allowlist 提供；禁止 path traversal、directory listing、讀取 repo/DB/config 或任意磁碟檔。對資料與 error 以純文字安全渲染，不把上游文字當 HTML 執行。

PM 組裝同一 ProductService、Candidate Store／Service、同源 handler 與 020/021；Candidate background reconciliation 在 Product recovery/readiness 完成後才可使用 Native Reads，停止時先停止新掃描／新 Candidate 操作並 drain 已受理工作，再釋放資源。不得使掃描、Candidate failure 或慢 Adapter 持有核心 Workflow transaction、阻塞 Incident closure 或讓 Product 全部讀取不可用。候選領域 unavailable 時維持 Product 可用，Candidate API 如實回 typed failure。各 SQLite connection 由建立／使用 owner 管理；不把 connection 跨執行緒直接共用。

### 3.3 Health、資料模式與啟停

UI 啟動及 refresh 先取得 `GET /api/health`；200 FOUND 才允許正式 Workflow 操作，503 或 500 顯示未就緒／完整性問題，禁止把未讀資料呈現為零筆或成功。資料來源錯誤按各 Result 區塊獨立呈現。模式以可信 Health 或明確離線展示標示為準，不由 URL、localStorage 或劇本猜測。

| Mode | 展示與操作規則 |
|---|---|
| LIVE_PRODUCT | 同一正式 Runtime 的 durable data；使用實際 Domain Command 及 Candidate store；外部同步由 020 持有。 |
| DEVELOPMENT_TEST | 合成契約與獨立 test DB；Mutation 驗證使用合法隔離 Native Commands／明確 test harness；標示測試資料。 |
| RECORDED_OFFLINE | 明確標示資料與錄製／擷取時間；唯讀歷史資料或影片，不向正式 Runtime 提交操作、不外送；不把歷史 Target08 冒稱現場 RCA。 |

目前 018-B CLI 未提供 RECORDED_OFFLINE 啟動模式；離線備案採明示錄影／唯讀展示，不新增第二套正式 Runtime，不偽造 Health。正式 Host 以核准 continuous config 及 `--product-port <port>` 啟動，實際 port 與命令在 Final Host handoff 記錄。

## 4. Dashboard Information Architecture（D2）

### 4.1 Page routes 與 Jira deep link

| Page | URL | P0 responsibility |
|---|---|---|
| Incident Workspace | `/` | Active／History、最小狀態計數與 Incident 導覽 |
| Incident Detail | `/incidents/{incident_id}` | Context、RCA／Evidence／SOP、Timeline、Resolution／Review、外部狀態 |
| Knowledge Candidates | `/knowledge-candidates` | Pending Queue（預設）及已審結果的簡單查閱 |
| Candidate Detail | `/knowledge-candidates/{candidate_id}` | 候選來源、指定 Revision、理由、Supervisor review 與 audit |

三個主要工作區為 Workspace、Incident Detail、Knowledge Candidates（含 detail 子頁）。Jira deep link 契約：`{DASHBOARD_BASE_URL}/incidents/{encoded_incident_id}`。Base URL 由 020／PM 本機配置，須指向 Final Host 同一實際 listener，移除尾端 `/` 後拼接；預設配置建議 `http://localhost:8080`，可改為 018-B 報告示例 `8765` 或其他核准埠，**不是固定 port**。以 UTF-8 percent encoding 編碼單一 opaque path segment，decode 一次後依 Native 完整 ID 定位，不能拆成多個 segment、拼接 raw ID 或將 `+` 當空白。直接開啟及 refresh detail 均可定位；連結不包含 actor、operation、command 或 credentials。localhost 只在該 Host 可達，不聲稱跨電腦可用。

### 4.2 Incident Workspace

Active 只列 OPEN、ASSIGNED、IN_PROGRESS、AWAITING_REVIEW，History 只列 CLOSED；以 `/api/incidents?view=active|history` 的已確認資料為準。列表呈現 Incident ID、severity、status、assignee、reviewer、created/updated/closed time；計數僅由成功讀取的集合衍生，失敗顯示未知／不可用，跨列表短暫不一致可 refresh，不自行改狀態。不可從列表 DTO 虛構 incident title、scenario_id 或服務名稱。讀取順序保留上游 deterministic list order；不另建搜尋索引或複雜 analytics。

### 4.3 Incident Detail

頂部保留 Incident ID、狀態、severity、assignee/reviewer、目前 profile、資料模式、refresh 與返回導覽。主要區塊：事件與處理 Context、Current RCA 摘要／版本、Evidence／SOP、正式 Workflow、Timeline／歷史及 Jira／Discord Mapping／Delivery。版面優先讓 RCA 結論、正式下一步操作及不確定性清楚可見；以 1920×1080 筆電、淺色低飽和 navy/gray、繁中 UI 為基準，保留必要英文字段／enum 方便追溯。較小畫面可捲動，沒有動畫、dark mode 或完整 design system 要求。

Event summary 依 `event_ids` 對應及巢狀 `correlated_events` 結果顯示 event_type、source、severity、時間、service_name 與有值的服務參照；anchor 與 timeline 保留 Native IDs。Timeline 使用回傳順序、source、occurred_at、action、effects、actor/event/reference/operation IDs，不自行重排等時間事件以推論因果。最新 Resolution 顯示正式 revision／submission ID、提交人、時間、欄位及 SOP 差異。沒有 revision 時依 null 顯示「尚未提交」。完整 Review 歷史以既有 Timeline／已取得 receipt 可確認資訊呈現，不虛構 DTO 未提供的 review note 或 audit 明細。

Jira／Discord 的 `jira`、`discord`、`jira_delivery`、`discord_delivery` 四個巢狀 Result 各自呈現。FOUND Mapping 顯示 external/display ID 與合法 URL（只開啟 http/https）；delivery 顯示 PENDING／DELIVERED／FAILED／OUTCOME_UNKNOWN、時間與錯誤。未接線 UNAVAILABLE 與確認尚未建立 NOT_FOUND 不混用；mapping 存在不代表最新同步成功。019 不直接查 Jira／Discord、不提供外部 mutate 或 reconcile button。

## 5. RCA、Evidence 與 SOP 呈現（D3）

### 5.1 狀態與版本

RCA overview 由 `/api/incidents/{id}/rca` 取得。各維度獨立呈現，不把 evidence DEGRADED 當 freshness 或 generation status：

| Facts | UI 表示 |
|---|---|
| current=null、attempt_status=NONE | NO_RCA_YET（確認尚無 RCA） |
| current=null、CONFIRMED INITIAL + PENDING/GENERATING/FAILED | 對應初次待處理／生成／失敗；COMPLETED 不等於已發布 |
| current 存在、freshness=FRESH/STALE | 顯示已確認 Current；STALE 保留 Last-Known-Good，標示可能過時 |
| REFRESH PENDING/GENERATING/FAILED | 另顯刷新狀態與 attempt_error，不隱藏合法舊 Current |
| attempt_status=UNAVAILABLE | 進度無法確認；仍顯示可確認 Current，不推成 NONE |
| pending_publication 存在 | 標示未完成發布 target／classification；不把其升為 Current |
| 外層 failure | 顯示 unavailable／integrity／not found 等實際結果，不臆造 RCA |

顯示 diagnostic_conclusion（IDENTIFIED／MOST_SUPPORTED／INCONCLUSIVE）、summary、severity_assessment、evidence_completeness、knowledge_gap、limitations、hypotheses 及支持／反證 IDs、remediation/prevention、provider/model、VersionBinding、attempt／publication references。Guidance 保留 SOP_BACKED／MODEL_SUGGESTED 與 knowledge refs。正式 RCA 內容原樣呈現，不呼叫第二次 LLM 翻譯、補寫或重述診斷；UI labels 可繁中。

History 使用 `history[]`、指定版本 `/rca/versions/{version_id}`。CURRENT、HISTORICAL、COMMITTED_UNPUBLISHED 分別標示；保留 publication disposition（含已 superseded 等上游事實），未發布不稱已採用。預設選 Current；選歷史／未發布版本只切換唯讀視圖，不變更 Current 或觸發生成。不存在 Current 時可明確選已確認歷史版本，或查看最新 Capture，不冒稱該 Capture 為 RCA 依據。

### 5.2 Evidence／SOP binding

沿用 `/api/incidents/{id}/evidence`，selector 為 `version_id`、`evidence_snapshot_id`、`basis=latest_capture` 三者互斥；預設 Current，`limit` 1～50（default 20）。版本選擇後 Evidence 與 SOP 都用同一 version_id 取得；確認 incident_id、version_id、snapshot/revision/knowledge binding 與所選版本一致才呈現為已採用證據。非版本 Capture `version_binding=null`，即使 ID 相同也不聲稱 RCA 採用；切換 Capture 不把它與 RCA 引用合併。使用者快速切換 Incident／version 時，丟棄過期非同步回應，避免 A 版本證據顯在 B 版本。

顯示 capture time、snapshot/revision/operation ID、source/bounds policy、completeness、Event IDs、每個來源 window／record_count／status／error，以及 bounded items 的 observed_at、source、record_id、text。AVAILABLE、EMPTY、UNAVAILABLE、INVALID 各自區分；truncated 明示本次有界結果未含全部 records。沒有快照的 NOT_FOUND 不等於來源 EMPTY。引用以已驗證 `resolved_target` 對照同 binding 的 EVENT/RECORD identity；不在 bounded result 內只顯示 reference 及「本次清單未包含」，不任意擴查。未解析 ref 保留可確認欄位，不假造 hyperlink target。

SOP `/api/incidents/{id}/sop-references` 預設 Current 或指定 version_id。顯示 retrieval MATCH／NO_MATCH 及 frozen references 的 document_id/version、section_id、chunk_id、corpus/index/build、commitments（可折疊），與 RCA guidance reference IDs 對應。MATCH 空 refs 為「有檢索結果，但無可確認 SOP-backed 引用」；NO_MATCH 才是已確認無匹配；RETRIEVAL_UNAVAILABLE／INTEGRITY_FAILURE 等不得變成 NO_MATCH。既有 DTO 不提供全文，不虛構 SOP 正文或任意外部知識查詢。

## 6. Human Workflow（D4）

### 6.1 Actor 與動作

PoC profiles：`engineer-a`、`engineer-b`、`engineer-c`、`supervisor`，由本機設定對應組員，PM 是 Engineer；Profile 必須在 Runtime assignment policy 所允許的集合內。基準 `HumanWorkflow` 直接使用核准 profile ID 作 domain actor，019 不另建 actor mapping 或自動 impersonation。UI 選擇 profile 不改 Incident；顯示當前 assignee/reviewer，未選或不符時停用不適用操作；正式 authority guard 仍由 SPEC-009／018 執行。無登入／RBAC／SSO；人類帳號與 Domain Profile 不混用。

| Formal state | Engineer | Supervisor |
|---|---|---|
| OPEN | 讀取，等待正式 assignment；不提供自行指派 | 讀取 |
| ASSIGNED | current assignee 明確 START_WORK | 讀取 |
| IN_PROGRESS | current assignee SUBMIT_RESOLUTION | 讀取 |
| AWAITING_REVIEW | current assignee 可提交新 Revision | current reviewer REVIEW_ATTEMPT，必須針對 latest committed revision |
| CLOSED | Workflow 唯讀 | Workflow 唯讀；Candidate 審核仍獨立可行 |

開啟 Jira／Dashboard、切換頁面、切換 Profile 不觸發任何 command。沒有獨立 CLOSE、REOPEN、assign/reassign、直接 DB 寫入。RCA 是否完成及 Candidate 是否建立／審核都不是 Closure gate。

### 6.2 Exact HTTP request

所有請求沿用 §4 SPEC-018 的 Result／DTO，POST 只傳已允許欄位；客戶端不傳 actor、時間、結果 ID、status。

| POST 路徑（均為 `/api/incidents/{id}` 下） | Request 欄位 |
|---|---|
| `/start-work` | `workflow_operation_id`, `actor_profile_id` |
| `/resolutions` | 以上兩欄 + `actual_action`, `resolution_note`, `sop_followed`（YES/NO/NOT_APPLICABLE）, `deviation_reason`（NO 時必填非空）, `additional_note`（nullable） |
| `/review-attempts` | 以上兩欄 + `target_resolution_revision`（正整數）, `review_approved`（bool）, `recovery_verified`（bool）, `review_note`, `recovery_note`（nullable） |

Form 顯示必填、允許值、field error。Reviewer 看到最新 committed Revision、RCA/Evidence/recovery context，明確輸入兩個獨立 boolean，不預設為 true。兩項同一合法 attempt 都 true 才可能正式 CLOSED；合法負面 Review 仍 FOUND/SUCCEEDED、保存 attempt／audit，顯示 AWAITING_REVIEW，允許後續 Engineer resubmit，不能把負面結果當 technical failure。stale revision／wrong actor 依 upstream 409/403，刷新後由人重新確認，不能自動改 target 或 actor。

### 6.3 Receipt、未知 outcome、refresh

每個新的使用者意圖產生一個穩定 opaque `workflow_operation_id`（如 UUID），送出後暫停重複按鈕。暫存該 ID、incident、action、profile、精確 payload 與未確認狀態（可用本機 sessionStorage 以支援同 tab refresh；不是 authority store、不存 secret）。網路錯誤或未確認結果不宣布成功、不另生成 ID；先 GET `/api/incidents/{id}/operations/{operation_id}`，已確認時讀原 receipt。404 只代表當下未讀到，非未提交證明；必要時由操作者以同 ID 同 payload 受控重送。REPAIR_REQUIRED 不盲目 retry，保留原 ID 與錯誤交 PM；修正已明確拒絕的不同意圖才建立新 ID。無自動無界 retry。

FOUND receipt 顯示 operation/action/completed_at/result_reference、該次 resolution 或 review 及歷史 resulting_status。完成後刷新 Incident Detail／列表及外部狀態，以最新權威狀態顯示，而非用歷史 receipt 覆蓋新狀態。若 refresh 失敗，保留已確認 receipt 並標示當前狀態未確認。Browser 不是 durable receipt store；Native receipt 才是權威。

## 7. Knowledge Candidate 領域（D5）

### 7.1 Identity、資料及 persistence

獨立 stdlib SQLite（建議可配置的 durable `knowledge_candidate_store.db`，正式 path 由 PM/Host 指定），不修改 Incident、RCA、Knowledge 或 Adapter physical tables。`resolution_submission_id` 為不可變全域 UNIQUE key；同 Incident 不同 Revision 可各有一筆。Candidate ID 由 server 產生並持久化，opaque。Candidate 只保存自己的治理 facts 與來源 identity，不另存權威 Resolution 正文／Incident status／RCA Artifact。原 Revision 資料經同一 Native read 查閱。建立與審核紀錄／audit 交易性保存，無自動 TTL、刪除、reopen、reset 或 KB writeback。

| CandidateRecord 欄位 | 型別／語意 |
|---|---|
| `candidate_id`, `incident_id`, `resolution_submission_id` | 非空 opaque str；submission unique |
| `resolution_revision` | positive int，對應 immutable Native revision |
| `creation_source` | AUTOMATIC / MANUAL，首次建立後不可改 |
| `submitted_by` | 原 Revision 的 Engineer actor |
| `created_by` | MANUAL 時為通過驗證的 Engineer actor；AUTOMATIC 為 null（系統自動，不假冒 Engineer） |
| `reason` | non-empty str；自動取 committed deviation_reason，人工取明確提案理由 |
| `status` | PENDING / APPROVED / REJECTED |
| `created_at` | server UTC RFC3339 |
| `reviewed_by`, `reviewed_at`, `review_note` | 初始 null；terminal review 保存 supervisor、server UTC time、非空理由 |

Candidate audit 至少保存 candidate_id、audit_id、action（CREATED/REVIEWED）、actor（automatic 為 null）、timestamp、結果狀態、來源 identity 或 review_operation_id；以 durable order 呈現，不與 Incident Timeline 合成另一套 authority。每筆首次建立及首次審核各一筆 audit，重播不增生。schema 初始化／重開保留資料；發現壞資料或未知 schema fail closed，不自動重建 DB。

### 7.2 Automatic creation

實作 frozen `CandidateHandoff.ensure_automatic_candidate(revision: ResolutionRevision) -> Result[CandidateReference]`，回 `{candidate_id, resolution_submission_id}`。僅接受由 018 於 committed SOP NO 後交接的完整 Revision 或 §8 從權威讀取的 Revision。驗證欄位、SOP NO、非空 deviation_reason；錯誤輸入不得建候選。此 Native callback 不接受 browser 自報的 Revision、不得重新呼叫 Product Workflow／等待同一 Runtime execution lane。自動建立不是 LLM 提案，不需要外部 API。寫入 candidate + audit 一個 local transaction；交接失敗回 typed failure，018 正式 receipt 不 rollback。

### 7.3 Manual creation

Engineer 可在 Incident Detail 選擇一筆已保存 Revision（包含歷史 Revision，亦可於 Incident CLOSED 後操作），明確填寫其他 RCA／SOP 差異。Server 用 `list_resolution_revisions(incident_id)` 確認該 Revision、來源 ID、提交人與內容；只允許原 Revision submitter 的 allowlisted Engineer profile 提出，Supervisor 不代提，不接受任意 actor 字串、未提交表單、browser 自報 source facts 或不屬於該 Incident 的 Revision。理由必須非空，不能以模型猜測補填。Native read failure 依上游 typed failure 回傳，不把未確認當不存在。

自動／人工建立共用 UNIQUE key。已確認來源相同的競爭、重播、補掃一律回既有 candidate_id，保存原 creation_source、reason、status、review／audit，不覆寫、重置或追加第二筆。如果相同 submission ID 對應矛盾 Incident／Revision／submitter，回 INTEGRITY_FAILURE/REPAIR_REQUIRED。人工提案不得利用 duplicate lookup 繞過來源與 actor 驗證。多次手動不同 reason 不構成另一個 Candidate；已有候選時 UI 導向原候選。

### 7.4 Review

Candidate Queue 預設 PENDING；已核准／拒絕紀錄可查閱。Supervisor 可在 Incident CLOSED 前或後獨立審核，不改 Incident 狀態。審核允許 APPROVED 或 REJECTED，兩者均須非空理由。只接受核准的 supervisor profile，Engineer 即使為 assignee 亦不得審核。讀取候選與來源 Revision，明示 provenance；來源完整性矛盾不得假冒有效候選。不能確認來源時保留可讀的 CandidateRecord，UI 顯示來源 unavailable，不宣稱來源已驗；審核應待來源確認。首次審核以單一 Candidate local transaction fresh-read PENDING、保存 terminal state、review receipt 及 audit；同一 review_operation_id、相同語意重播回原 receipt；同 ID 異意圖回 CONFLICT/REPAIR_REQUIRED；已 terminal 的新 review intent 回 CONFLICT。無第二次審核、撤銷或自動更新知識庫。

APPROVED 只代表主管接受改善候選，**不代表 SOP／KB／RAG Corpus／ChromaDB 已更新**。REJECTED 亦保留永久可追溯紀錄，不因此重新開啟 Incident。

## 8. Candidate Recovery 與 Runtime Owner

唯一 durable obligation 為上游 committed SOP NO Resolution，不建立分散式交易、通用 outbox 或第二個排程服務。018-B 即時通知可能延後、失敗、或停機前未執行；啟動及既有 Runtime 控管的 reconciliation 必須補掃：

1. Product readiness 後由 019 reconciliation service 讀 `list_incidents("active")` 與 `list_incidents("history")`，取成功結果之 Incident ID 去重。
2. 逐 Incident 呼叫 `list_resolution_revisions(id)`，含 CLOSED／全部歷史 Revision，不只 latest。對每個合法 SOP NO 走同一 `ensure_automatic_candidate`。
3. 一次掃描不能證明全域一致快照；跨列表移動、暫時 read failure 或候選失敗需記錄未完成，於既有 Runtime 後續受控 rescan 再讀，不把 failure 當空集合或「已掃清」。正常成功／已存在均可計為已確認；不得以 in-memory cursor 取代完整 durable source。
4. 掃描 bounded、非重疊，不能佔用 Product owner lane 長時間、不能在 Candidate transaction 內同步等待 Native Product read；可利用 018 已交付的 Native calls 與 PM 組裝的受控 background work。具體小型排程間隔屬 implementation choice，由 Agent 記錄，需確保 demo 時可觀察且不引入第二 Runtime／scheduler。啟動補掃及後續受控補掃均應可由隔離測試確定性觸發。
5. 記錄每輪開始／結束、已確認／已存在、失敗或未完成及安全原因，不必建立操作後台或通用 job store。停止時不接新 scan；未完成由下次啟動／rescan 補回。既有 Product Lane 取消 pending notification 亦不遺失 obligation。

Candidate Store 可用性、recovery 結果或 review 不作 Closure gate；Incident closure 即使先完成，補掃仍能建立該 Revision 的 Candidate。Recovery 不寫 SOP／KB、Incident 或任何外部服務。

## 9. Candidate API 與 019-owned contract（D6）

Candidate DTO／protocol 定義於 `src/knowledge_candidate/`；重用 frozen Result／Failure／SourceError／CandidateReference／ResolutionRevision／ActorProfile，**不修改 `src/product_contracts.py` 或既有 fixtures**。JSON envelope、ID encoding、UTC、必填、nullability、HTTP status、safe error 與 SPEC-018 §4 一致。Candidate errors `source=CANDIDATE`；上游失敗保留原 source/code/disposition。只接受下表欄位；拒絕 extra body keys、未知／重複 query、非正整數 revision、非 allowlisted profile、raw actor/time/status/ID。GET 無副作用。

| Method & Path | Request | FOUND value |
|---|---|---|
| GET `/api/knowledge-candidates` | 無 | `list[CandidateRecord]`；包含 terminal，UI 預設只顯示 PENDING；穩定排序 |
| GET `/api/knowledge-candidates/{candidate_id}` | path ID | `CandidateDetail` |
| POST `/api/knowledge-candidates` | `incident_id`, `resolution_revision`, `actor_profile_id`, `reason` | `CandidateReference`（首次與 duplicate 均回同一 reference） |
| POST `/api/knowledge-candidates/{candidate_id}/review` | `review_operation_id`, `actor_profile_id`, `decision`（APPROVED/REJECTED）, `review_note` | `CandidateReviewReceipt` |
| GET `/api/incidents/{incident_id}/resolution-revisions` | path ID；無 query | `list[ResolutionRevision]`，019-owned 薄 HTTP adapter，直接委派已存在的 Native `list_resolution_revisions`；不是新增 authority |

`CandidateDetail` = CandidateRecord + `resolution: Result[ResolutionRevision]` + `audit: list[CandidateAuditEntry]` + `review_receipt: CandidateReviewReceipt|null`。原 Revision 的 public read failure 保留巢狀 typed result，仍可查已確認 candidate/audit；無有效來源不得假稱可審。`CandidateReviewReceipt` 欄位：`review_operation_id`, `candidate_id`, `decision`, `reviewed_by`, `reviewed_at`, `review_note`。`CandidateAuditEntry` 欄位依 §7.1，包含 `audit_id`, `candidate_id`, `action`, `actor`, `occurred_at`, `resulting_status`, `resolution_submission_id`, `review_operation_id`（CREATED 時 null）。欄位均存在，只允許上述 nullable 值。Candidate list 穩定排序可採 created_at、candidate_id；不得依賴 SQLite 未指定順序。

Candidate review 未確認結果：保留相同 review_operation_id 和 payload，先 GET detail 對照其 durable `review_receipt`；若未確認，必要時同 ID 同 payload 受控重送；不同 ID 不可用於未知 outcome。明確 rejection 後新意圖才用新 ID。Manual create 以來源 UNIQUE key 自然去重；未知結果可用相同 validated intent 再提交取得既有 reference，不建立第二筆。沒有通用 operation lookup 或第二套 workflow engine。

| HTTP | status | Candidate 範例 |
|---|---|---|
| 200 | FOUND | 讀取、成功建立／重播、已持久化 review |
| 400 | INVALID | malformed body、未知 profile、空 reason、非法 decision |
| 403 | FORBIDDEN | 合法 profile 但非原提交 Engineer／非 supervisor |
| 404 | NOT_FOUND | 已確認不存在的 candidate／incident／指定 revision |
| 409 | CONFLICT | terminal review 新意圖、review identity conflict |
| 503 | UNAVAILABLE | readiness／暫時 store 或來源失效／outcome unknown |
| 500 | INTEGRITY_FAILURE | 矛盾 identity／壞資料／需修復的 schema 或來源 |

新 error code 可使用語意名稱（如 `CANDIDATE_REVIEW_CONFLICT`, `CANDIDATE_REVIEW_RECEIPT_CONFLICT`, `CANDIDATE_SOURCE_CONFLICT`），屬 019-owned implementation choice；語意及 retry disposition 不可與 SPEC-018 相抵觸。不得暴露 SQL、stack trace、secret、原始 prompt。

## 10. Ownership、Worktree 與 Implementation Phases

| Owner | Scope / path |
|---|---|
| 019-A · PM | `src/dashboard/`, `tests/dashboard/`；Workspace／Detail／Workflow／Candidate UI、固定靜態 assets、隔離 HTTP fixtures/harness |
| 019-B · PM | `src/knowledge_candidate/`, `tests/knowledge_candidate/`；store、service、DTO、CandidateHandoff、reconciliation、API handlers、必要本機設定說明（在 owner path） |
| PM · Integration | `src/product_api/http.py`, `src/runtime_orchestration/cli.py` 的最小同源路由／Candidate 組裝與生命週期 patch；另行明確授權；共用配置與文件狀態調和由 PM 控管 |
| 020 · Tako | 既有 `src/operational_integration/`, `tests/operational_integration/`, `configs/operational_integration/`；Mapping/Delivery、Jira deep link、唯一 Discord Client |
| 021 · 夜羽 | 既有 `src/incident_chatops/`, `tests/incident_chatops/`, `configs/incident_chatops/`；Handler/grounding/provider；不得由 019 改動 |

建議獨立 worktree `C:\Projects\aiops-prd005-spec019`，branch `feature/spec-019-dashboard-knowledge-candidate`，由已核准文件所在的最新 integration baseline 建立，若文件 commit 或其他整合使 SHA 前進，PM 記錄實際 SHA 並核對差異，不回退。019-A/B 可在同一 Main Agent 自主工作內按不重疊 paths 委派；不要求另開兩個 Git branches，不同 Agent 不並行寫同一檔。018-A shared module/fixtures、018-B core reads/workflow/runtime、其他 Owners、requirements 不在一般 019 寫入範圍。若遇最小接線以外的必要變更，交 PM 裁決，不靜默重開 018-B。

| Milestone | Implementation checkpoint |
|---|---|
| M1 | UI shell、穩定 routes、health/data mode、Active/History；以 frozen examples 驗證 |
| M2 | Incident Detail、RCA/Evidence/SOP version selection、Workflow forms、receipt/replay UI |
| M3 | durable Candidate store、automatic/manual idempotent creation、review/receipt/audit、restart |
| M4 | Candidate API、Queue/Detail、Native revision recovery、最小接線準備；PM 核准後實接同源與 Runtime |
| M5 | 聚焦 AC 驗證、Independent Reviewer、有效 findings 修復、regression、Delivery Report；等待 Git Delivery authorization |

遵循 [PRD005 Agent Governance](../governance/PRD005_AGENT_GOVERNANCE.md) 及 repository AGENTS.md、aiops-implementation／verification／git-delivery Skills。流程：PM 凍結文件 → Initial Prompt → Preflight READY/BLOCKED → Native `/goal` → Main Agent 自主 implementation/test/fix + independent read-only reviewer → Delivery Report → PM 明確 Git Delivery 授權 → feature branch delivery → PM Integration Review。Level 1 契約內實作、測試及修正自主；Level 2 非阻塞差異、deferred P1、實作取捨紀錄；Level 3 scope/AC/authority/shared paths/相依/外部副作用或阻塞須 PM 裁決。不得擅自 Git mutate、force push、reset、rebase、推他人分支、merge 或 destructive cleanup。

## 11. Acceptance Criteria 與 Final Host

P5-G1 採少量針對核心錯誤的測試及一條可重現縱向閉環，不要求全面瀏覽器矩陣、coverage gate、效能壓測、另建 test framework 或全面重跑上游 Audit。合成 fixtures 只證明對應契約；Native real isolated DB 證據、同源整合、真實外部及 Final Host E2E 分別記錄。

| AC | PRD trace | 最小可觀察驗收 |
|---|---|---|
| AC-019-A · Shell／Deep Link | F01/F06；005-01/04 | localhost 同 listener HTML/JS 與 `/api`；直接開啟／刷新 encoded Incident link、Active/History 正確、health failure 不假零／不 mutation；實際 Jira Host link 留 E2E 核對。 |
| AC-019-B · Incident Context | F02/F12 | 正式 ID、Event／Timeline／latest Resolution、Mapping/Delivery；巢狀失敗仍保留合法資訊、不假造成功或靜態情境。 |
| AC-019-C · RCA/Evidence/SOP | F02/F03；005-03 | 至少 Current、STALE refresh failed、unpublished/history、DEGRADED、unavailable vs empty/NO_MATCH；version switch 與 capture binding、bounded refs 正確，無二次生成。 |
| AC-019-D · Workflow | F04/F05；005-04/05/06 | ASSIGNED START_WORK → Resolution NO → AWAITING_REVIEW → 同次合法 review/recovery → CLOSED；測 wrong actor/stale revision/合法負面 review/resubmit；無獨立 CLOSE，Candidate 不是 gate。 |
| AC-019-E · Receipt UI | F04/F05/F12 | 已提交、未知 outcome 查詢／同 ID 同意圖重播、refresh failure 與歷史 resulting_status 不覆寫最新狀態；無 duplicate revision/review。 |
| AC-019-F · Candidate Create | F09；005-07 | 自動 SOP NO + 人工提案（另一 committed revision）；原 submitter 驗證、重複/競爭只一筆、保留來源與 reason；同 Incident 不同 Revision 各自可建。 |
| AC-019-G · Candidate Recovery | F09；005-07 | 隔離故障／通知遺漏、restart、active/history 含 CLOSED/older revision、read failure 未掃清、後續 rescan 補建；結案仍合法完成，無 duplicate／覆寫審核。 |
| AC-019-H · Candidate Review | F10；005-08 | CLOSED 後 supervisor 可逐筆 approve/reject，理由、receipt、audit durable，重播不重審，Engineer 拒絕；不改 Incident／KB／SOP/Chroma。 |
| AC-019-I · Integrated Product | F06/F07/F11/F12；005-11 | 既有 Product Runtime 同源頁面、Native Handoff、reconciliation、020 mapping/021 接線；正式 Host 對齊 Jira、Discord、receipt、RCA/Candidate provenance；本機替身不得宣稱 Final E2E。 |

最小本機證據：以 frozen `tests/fixtures/prd005/SPEC018_CONTRACT_EXAMPLES.json` 驗證 UI；以隔離 SQLite 與真實 ProductService／合法 Workflow 驗 Candidate、receipt、closure、restart；以受控 HTTP 驗 routes 與 JSON；以實際瀏覽器人工 smoke 檢查主線，若環境無瀏覽器則列未驗，不聲稱 PASS。PM 授權最小 composition patch 後驗證同源、啟停、Candidate notification／rescan，並核對 relevant 018 tests／shared contract tests 未破壞。真實 Jira／Discord、Gemini、Host 必須依另行核准資源測試。

Final Host 富裕沿用現有 PRD-004 Python、Runtime、Active ChromaDB，不複製／重建 index。參考啟動命令（實際環境變數與 config/port 待 Host 核對）：

```powershell
& $RuntimePython scripts/run_correlation_runtime.py --config $ApprovedContinuousConfig --product-port 8765
```

上式為 018-B 現有 CLI 示例，**單獨執行 baseline 尚不會掛載 019 Candidate／Dashboard 或 020/021**；PM 整合後記錄真正單一入口及本機 Candidate DB path、Dashboard Base URL、profile mapping、啟停／recovery 操作、readiness、測試證據。Human credentials 各由持有人本機配置，不進 Git／報告／fixtures；ChatOps 與 RCA Provider 分開，019 不耗用額度。12/14 Freeze 前使用兩筆正式、獨立且 durable Incident 準備 12/17 兩輪展示；禁止重開、reset 或清除既有資料以重演。

五分鐘 Demo 建議（非產品時間 SLA）：Jira/Discord 入口與 Incident Context → RCA/Evidence/SOP → START_WORK／Resolution NO → Supervisor Review/Recovery → 正式外部結案同步 → Candidate Queue/Review。外部 Provider 不可用如實呈現；明示 Live、Fixture 或 Recorded Offline，不將離線錄影／歷史 Target08 當現場生成。具體節奏、錄影及備援由 PM 排定，不構成新產品需求。

## 12. Delivery、Closure 與文件治理

Delivery Report 記錄 baseline/branch、diff/owner paths、各 AC 與實際 test evidence、已驗／未驗範圍、reviewer findings/fixes、Python/browser/Host 使用說明、最小 PM composition patch 及 remaining integration。Git stage/commit/push 另行核准；Implementation Closure 與 PRD-005 Final E2E 分離。019 本機完成不等於 020/021 已接通、正式 Jira/Discord 同步或 Gemini live 已驗。

**基準不一致紀錄：** SPEC-018 repository 正文仍標示 Implementation Pending，而 018-B 已於 `dc57d76` 完成整合／Closure；這是 status wording 待後續治理，不重開 frozen contract。PRD-001 Jira 正式 workflow 舊方向與 PRD-005 P5-D1 的調和仍依 PRD-005 §0 管控。完成實際 wiring 後，PM 應另行核對 PRD/SPEC 狀態、README/啟動說明、DDS／架構圖與必要 handoff；不在本次 019 implementation 中自行修改。若需求語意衝突，先保存條文、source 及影響，提交 PM，不能先改 code 再讓 SPEC 配合。

**PM 已核准的工程細化：** Candidate-owned wire 欄位、review receipt identity、AUTOMATIC created_by=null、無 query 的 list 返回所有候選、歷史 revision 薄 GET endpoint、source unavailable 時暫停 review，以及頁面安全／sessionStorage 行為是將 D1～D6 具體化的實作契約，不是新增 PRD 功能。預設 URL port 僅建議，實際 Host port、配置 key/path、reconciliation 週期屬待核對的 implementation choices。全文已由 PM 核准凍結；Native Goal 仍須完成 Implementation Authorization 與 Preflight READY，實作 Git Delivery 須取得獨立 PM 授權。
