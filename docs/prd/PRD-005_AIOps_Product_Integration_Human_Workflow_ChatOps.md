# PRD-005 — AIOps Product Integration, Human Workflow & ChatOps

**產品需求文件 v1.0｜Approved — Implementation Pending**  
**核准日期：2026-11-22**  
**PM／Approver：林子豪**  
**PoC 目標交付：2026-12-14 可重現的產品端到端閉環**  
**Requirement Baseline：2026-11-16 v0.3 PM Review Draft，全文需求未修改；2026-11-22 PM 明確核准定案。**  
**治理聲明：Approved 代表需求基準已核准，不代表 SPEC 已核准、實作已完成或全平台 E2E 已驗證。Repository 整合與 PRD-001 向後調和待獨立執行。**

| Version | Date | Status | Change |
|---|---|---|---|
| 0.3 | 2026-11-16 | PM Review Draft | P5-D1～D5 與 P5-G1 納入最後審閱版；排除 PM 待辦及競賽 Part 2 展示編排。 |
| 1.0 | 2026-11-22 | Approved — Implementation Pending | PM 核准 v0.3 正文為正式產品需求基準；僅變更文件狀態／版號／治理資訊，不新增功能或更動 P0／P1／AC。 |

---

## 0. Authority 與產品邊界

- **PRD-001 v3.5（執行中）**：平台總體 Incident-driven 產品方向。P5-D1 已核准的 Dashboard 正式 Workflow 與其 G7/G8.1 原 Jira Engineer/Reviewer 操作方向存在階段性職責調整；正式基準需保留對應變更紀錄，不能靜默覆蓋。
- **PRD-003 v1.1 Final**：Incident identity、lifecycle、resolution、review、closure 的需求權威。
- **SPEC-008 / SPEC-009（Implemented）**：Incident Manager／Store 與受控 Workflow 的已實作工程契約。正式 lifecycle：`OPEN → ASSIGNED → IN_PROGRESS → AWAITING_REVIEW → CLOSED`；正式關閉由同一筆 `REVIEW_ATTEMPT` 的 Review Approval 與 Recovery Verification 驗證完成，沒有獨立的 `CLOSE` workflow command。
- **PRD-004 v1.0 Approved 與 SPEC-012～017**：RCA／Evidence／Knowledge Retrieval、RCA Current／History／Freshness／Provenance 的領域權威；PRD-005 僅作授權 presentation／delivery／human interface，不建立第二套 RCA 或 Evidence→RAG→LLM pipeline。
- **PRD-005 的新增責任**：Dashboard、Jira Adapter、Discord／ChatOps、Knowledge Improvement Candidate human workflow、操作整合及端到端產品驗收。
- **狀態誠實**：上游 SPEC 部分標示 Implemented，並不等於真實 provider、全平台 E2E 或 PRD-005 已驗證完成。任何產品呈現與驗收不能以固定劇本答案、假冒成功的 mock RCA 或硬編資料代替正式權威結果。

## 0.1 P5-G1 — PoC Demo-First & Strict Scope Control（PM Approved）

本階段服務於**專題競賽展示所需的可操作 PoC**，不是 Production／Enterprise 導入專案。工程成功以「現有模組完成真實串接、操作流程可重現、畫面可呈現有據可查的狀態與結果」為準，**不以架構完整度、企業級權限、測試覆蓋率或長期擴充性衡量**。

**規範性實作優先序：**

1. **先打通縱向閉環：** 優先完成 Incident／RCA／Evidence → Jira 與 Discord → Dashboard Resolution／Review → 正式 Closed 同步 → Knowledge Candidate 建立／後續審核。所有 P0 介面均以此單一可重現的工作流程整合為主，不要求一開始支援大量情境或完整產品化。
2. **功能恰足以展示：** Dashboard 應清楚呈現必要的 Incident Context、RCA、Evidence、正式操作結果；不要求額外管理後台、複雜篩選、進階 BI、多種樣式、動畫或完備 UX 系統。ChatOps 僅須提供已核准的四類受控查詢，不自行擴增工具與資料來源。
3. **最少工程與重用優先：** 優先調用既有 authoritative Domain Read／Command。新整合以小型明確 Adapter、簡單 mapping／狀態紀錄及必要的安全補送實作即可；不為未來擴充先建通用 Event Bus、Plugin Framework、複雜 Queue、企業級 IAM 或一般化工作流程引擎。
4. **PoC 固定操作身分：** 在受控單機／團隊展示環境中，可採固定 Engineer／Supervisor 操作身分或測試 Profile；**不要求登入／SSO／RBAC／OAuth 使用者整合、權限管理畫面或資安滲透測試**。但受控 Command 仍須遵守 SPEC-009 既有 actor 與最新 Incident 狀態等 Domain Guard；不能直接改 DB、偽造 actor 結果或跳過正式 Review／Recovery。
5. **聚焦最低限度驗證：** 以一條真實可重現 E2E Happy Path，加上足以避免 Demo 誤導或核心資料破壞的少量失敗／重播檢查為本階段驗證重點。下方 AC 是**產品可觀察行為**，不等於要求所有情境各自建立完整自動化測試矩陣；不要求效能壓測、廣泛安全測試或覆蓋率門檻。
6. **嚴禁 Scope Creep：** 新功能若不直接支援已核准 P0 展示閉環，且非修復其阻塞問題，**預設不納入本階段**。不得由工程師或 AI Coding Agent 自行增加技術翻新、跨域重構、擴充功能、文件治理專案或非必要測試工作。任何例外需 PM 明確核准後才排入工作。

**不容簡化的最低底線：** 不以固定劇本資料冒充正式 Incident／RCA、保留既有核心 Lifecycle／RCA Authority、避免重複建立 Jira Ticket／Discord Thread 或重複 Candidate、保護外部 API Credentials（不寫入程式或 Git），不自行執行破壞性 Reset／Cleanup。這些是確保展示真實與既有契約不被破壞的必要約束，**不是授權增加企業級資安或通用可靠性工程**。

> **Scope 裁定方式：** 如「更完整的工程品質」與「可重現的 P0 產品閉環」發生排程衝突，優先交付閉環；只有會造成錯誤結案、資料不一致、無法恢復展示關鍵動作或假冒成功的問題，才列入本階段必須修復。

## 1. 產品目標、使用者與價值

### 1.1 目標

把已生成的 Incident 與其 RCA／Evidence 轉成第一線 SRE 可處理、主管可審核、結果可追溯且可累積知識改善候選的操作閉環。產品價值不是增加告警畫面，而是減少跨系統查找 Context、重複填寫與遺失事後知識的成本。

### 1.2 使用者

- **SRE／Engineer**：從 Jira 取得工作，查看 RCA／Evidence，進入 Dashboard 一次提交正式 Resolution。
- **Supervisor／Reviewer**：從 Jira 直接進入 Dashboard，審核最新 Resolution 並驗證 Recovery；另在可選時間集中審核 Knowledge Candidates。
- **Incident 協作參與者**：在 Discord Incident Thread 收取通知、追蹤 RCA 及進行受控唯讀問答。
- **稽核／驗證人員**：可追溯 backend-produced Event→Incident→RCA→Human Review→Knowledge Candidate 的關聯與權威紀錄，避免跨介面狀態無法核對。

### 1.3 定案的端到端操作（P5-D1）

1. **Jira 接收與追蹤**：每個正式 Incident 最多一張主要 Jira Ticket，含 Incident ID、處理資訊、RCA 摘要／參照、進入 Dashboard 詳情／提交處理結果的連結。SRE 在 Jira 對工作做協作追蹤；「我已處理完成」不是正式 `CLOSED`。**既有 SPEC-009 要求先從 `ASSIGNED` 執行明確的 `START_WORK` 才能 `SUBMIT_RESOLUTION`；P0 由 Dashboard 提供一鍵「開始處理」命令，不能僅靠點開 Jira／Dashboard 頁面即偷偷改變狀態。**
2. **Dashboard 一次性提交 Resolution**：SRE 由 Jira 連結進入同一 Incident；若尚未開始處理，須先明確執行 `START_WORK`；實際處置後提交 `actual_action`、`resolution_note`、`sop_followed`、選用 `additional_note`；`sop_followed=NO` 必填 `deviation_reason`。提交成功才由 Incident Manager 進入 `AWAITING_REVIEW`，Jira 同步 Waiting for Review；符合 P5-D2 時建立候選。
3. **Dashboard 正式 Review**：主管由 Jira 的 Incident 連結進 Dashboard，查看最新 Revision、Evidence、RCA 與 Recovery State；在同一 `REVIEW_ATTEMPT` 同時提供 Review Approval 與 Recovery Verification。全部通過才由 Incident Manager 轉 `CLOSED`；之後 Jira 同步 Done、Discord 發布 Closing Summary 並按政策封存 Thread。
4. **Dashboard 集中 Knowledge Review**：主管可在之後的工作時段查看待審 Candidate Queue，對已保存候選做人工審核。Knowledge Review 不阻塞 Incident Closure，也不自動修改 SOP／KB／ChromaDB。

**不重複提交原則：** Jira 是工作追蹤與導覽入口；SRE 不需要在 Jira、Dashboard 各自填寫一份 Resolution；主管也不需要在 Jira 先做一筆正式 Closure Review 再到 Dashboard 重複審同一件事。Jira `Done` 是 Incident 正式 `CLOSED` 後的同步投影，不是自行關閉 Incident 的權威命令。

## 2. 本階段需求範圍與優先序

### 2.1 P0（本階段產品閉環）

**P5-G1 實作深度約束：** P0 表示應展示的最小產品能力，不代表每項功能需具備完整企業級 UI、部署、安全或測試機制。優先完成單一可操作、可重現的正式資料路徑；額外情境／優化一律後排。

| ID | 功能 | 產品需求／驗收重點 |
|---|---|---|
| P5-F01 | Dashboard Active／History | Active 顯示 `OPEN`、`ASSIGNED`、`IN_PROGRESS`、`AWAITING_REVIEW`；History 顯示 `CLOSED`；不得把 Active 與 correlation eligibility 混為一談。 |
| P5-F02 | Incident Detail／Evidence | 顯示 Incident identity、severity、assignee／reviewer、correlated Events／Timeline，以及合法來源的 Logs／Metrics Evidence／Provenance；查無資料與來源不可用應明確呈現。 |
| P5-F03 | RCA Current／History | 顯示 Current RCA、Version History、Lineage／Evidence 與 Knowledge 引用；區分 NO_RCA_YET、initial pending／generating／failed、Current fresh、stale refresh pending／generating／failed、degraded evidence。不得單靠 `rca_ref != null` 猜狀態。 |
| P5-F04 | SRE Resolution | 透過受控 Command 執行 `START_WORK`、`SUBMIT_RESOLUTION`；表單及驗證沿用 SPEC-009，保存 append-only Revision、receipt、audit，成功後才更新 UI。 |
| P5-F05 | Supervisor Review | 透過受控 `REVIEW_ATTEMPT` 審核 **latest** Resolution revision，要求 current reviewer 於同一 attempt 完成 approval + recovery verification；失敗保留 AWAITING_REVIEW，不偽裝 CLOSED。 |
| P5-F06 | Jira Work Tracking | `1 Incident → 1 Jira Ticket`；建立、受控狀態／負責人／RCA 投影同步，提供在核准 PoC 使用環境下可開啟的 Dashboard 直達連結；正式 CLOSED 才同步 Done；失敗可見且可安全補送。 |
| P5-F07 | Discord Notification／Thread | Incident Created 自動通知並建立每 Incident 唯一主要 Thread；RCA generating／published 更新同一 Thread；CLOSED 發送 Closing Summary，採 Lock／Archive 而非刪除。 |
| P5-F08 | Discord ChatOps | Incident-scoped 繁體中文自然語言問答，涵蓋 Incident、RCA、Evidence、SOP 四類；透過受控唯讀工具取正式資料，提供可追溯來源，不開放任意 SQL／PromQL／LogQL 或 mutating tools。 |
| P5-F09 | Knowledge Candidate 建立 | `sop_followed=NO` 的正式 Resolution Revision 自動建立候選；Engineer 可對已保存 Revision 明確提出其他 RCA／SOP 差異；每個 Revision 最多一筆 Candidate，去重、持久、可追溯。若跨模組建立失敗，必須可恢復且不得因此阻擋合法 Incident Closure。 |
| P5-F10 | Knowledge Candidate Review | Dashboard 提供 Pending Queue、候選詳情與 Human／Supervisor Review（核准／拒絕及必要理由）；保留 audit。可在 Incident CLOSED 後執行，不阻塞 Closure；核准只代表接受改善候選，不代表 SOP／KB／向量庫內容已更新，也不造成自動寫回。 |
| P5-F11 | External delivery safety | 每個 Jira／Discord delivery 有可查的 mapping、結果／失敗紀錄與安全補送；未知結果先對帳避免重建 Ticket／Thread；外部失敗不 rollback Incident／RCA。 |
| P5-F12 | 端到端資料一致性與可追溯性 | Incident、RCA、Evidence、Resolution／Review／Candidate、Jira／Discord 參照需可對應同一權威 Incident；正式流程可重現，能核對持久紀錄與跨介面狀態，不以預填靜態資料冒充成功結果。 |

### 2.2 P1（時間允許再納入，不阻塞 P0）

- 可調整列表／查詢條件、進階 timeline 篩選與跨 Incident 資訊視覺化。
- 更豐富的 Jira 協作欄位、精緻的 Error/Delivery 操作頁、手動受控重送 UI。
- Discord 全域 `#aiops-query`；新增 live Loki／Prometheus 查詢能力須另有安全的 query contract。
- Supervisor Knowledge Review 的批次選取／提醒門檻／定期通知（現階段僅要求可檢視待審隊列及逐筆核准／拒絕）。
- 完整登入、授權整合、多機存取與企業級 RBAC 均非本次實作目標；只有展示環境實際需要時，才評估最小連線配置。

### 2.3 明確 Non-goals

- 自動修復、自動關閉 Incident、自動核准 Knowledge Candidate。
- 自動更新 SOP／RAG Corpus／Vector DB／Detector／Correlation Policy；定期 AI 知識策展。
- 讓 Jira／Dashboard／Discord 自行維護第二套 authoritative Incident、RCA 或 Resolution Store。
- 自行重新進行未受控的 Evidence→RAG→LLM RCA、無界讀取任意 Loki／Prometheus 資料。
- Enterprise ITSM、Production HA、企業 RBAC／SSO、完整 IAM／OAuth 使用者整合、資安滲透測試與公開網際網路部署 Dashboard。
- 非展示閉環必需的通用平台／Framework、全功能同步管理後台、全套自動化測試矩陣、效能壓測及跨域重構。
- 以時間／CLOSED 自動清除正式事件、版本或 audit 資料；禁止未授權 reset／cleanup。

## 3. 已核准的 P5-D1～D5 決策紀錄

| Decision | PM Approved Product Decision | Implementation implication |
|---|---|---|
| P5-D1 | Jira 工單協作；Dashboard 執行正式 Resolution／Review；主管另做 Knowledge 批次審核。 | Jira 主要是外部工作介面與同步投影，不提供獨立的 Incident CLOSE command。 |
| P5-D2 | `SOP NO` 自動 Candidate；其他 RCA／SOP 差異可由 Engineer 主動提出。 | 自動建立發生於 Resolution **正式持久化後**；不以 LLM 自主寫回 Knowledge。 |
| P5-D3 | 每筆 Resolution Revision 最多一筆 Candidate，不同 Revision 可各有一筆。 | 需要 unique identity、idempotent create、獨立 durable review/audit。 |
| P5-D4 | Incident／RCA／Evidence／SOP 四種受控唯讀 ChatOps 問答。 | LLM 不得自由執行 raw query 或 authority mutation；需要 public bounded tool allowlist。 |
| P5-D5 | 核心 Jira／Discord 自動同步及受控、安全補送。 | 需要 durable mapping／delivery outcome、未知結果 reconciliation、無重複副作用。 |

## 4. 最小 Public Interface Contract Backlog（產品能力，非 HTTP 路由定案）

> 下表僅凍結「PRD-005 需要哪些語意能力」。Exact Python methods、HTTP routes、DTO、transport、status code、pagination、PoC actor mapping、timeout、idempotency 實作方式，由後續最小 SPEC／介面契約決定。遵守 P5-G1，**不新增企業級 auth 架構、通用中介平台或非必要抽象層**；不得直接讀寫 Domain physical SQLite tables 來取代受控 API。

| Boundary | 最小語意能力 | Authority／要求 | 現況判定 |
|---|---|---|---|
| Incident Read | `ListActiveIncidents`、`ListHistoryIncidents`、`GetIncidentDetail`、`GetUnifiedIncidentTimeline` | Incident Manager／Store；提供正確 lifecycle、assignee、reviewer、Event refs | 部分 domain read 已有，Dashboard-facing surface 待確認 |
| Evidence Read | `GetIncidentEvidence`（Event／Logs／Metrics、source/provenance、availability） | 既有 Evidence Domain，不能繞過 source integrity | PRD-004 有語意基礎，接口調查待確認 |
| RCA Read | `GetRcaCurrentProjection`、`GetRcaVersionHistory`、`GetRcaArtifactAndLineage` | RCA Authority；揭露 fresh/stale、degraded、refresh、failure、history，不只讀 coarse rca_ref | SPEC-012 等有 domain capability，transport/presentation 尚待確認 |
| Lifecycle Command | `StartWork`、`SubmitResolution`、`ReviewAttempt` | SPEC-009 的 actor、operation ID、latest revision、same-attempt recovery gate；回傳 receipt | 核心 workflow 已實作，外部受控 Command Boundary 待確認 |
| Knowledge Candidate | `CreateCandidateFromRevision`、`ListCandidates`、`GetCandidate`、`ReviewCandidate` | 新獨立候選 authority；unique per revision、durable、review audit，不得自動 KB writeback | 新建需求，待設計 |
| Jira Adapter | `EnsureIssueForIncident`、`SyncIncidentProjection`、`GetIssueMapping/Status`、`ReconcileDelivery` | 唯一 Issue、對應連結、狀態投影；不容許 Jira 外部 Done 強迫 Incident CLOSED | 新 Adapter 與安全同步契約待設計 |
| Discord Adapter | `EnsureThreadForIncident`、`PostRcaUpdate`、`PostClosingSummary`、`ReconcileDelivery` | 唯一主要 Thread；只發出已授權投影；fail/replay safe | 新 Adapter 與安全同步契約待設計 |
| ChatOps Tool Set | `ReadIncident`、`ReadRca`、`ReadBoundedEvidence`、`ReadSopReferences` | Incident-scoped readonly，受控資料範圍／來源參照／failure semantics | 新 Tool Adapter；可重用上游語意讀取 |
| External Ref／Delivery | `GetExternalReferences`、`GetDeliveryState`、`RetryOrReconcile` | 不得未授權直接 mutate Incident Store；先決定 external_refs write owner vs adapter mapping store | 權威分界待調查 |

### 4.1 關鍵一致性要求

1. `SUBMIT_RESOLUTION` 成功回正式 receipt 才呈現已提交，不得在 Jira 先標 Done。若外部同步失敗，Incident 仍維持 authoritative AWAITING_REVIEW，UI 顯示同步待修復。
2. `REVIEW_ATTEMPT` 必須針對最新 committed Resolution；`review_approved=true` 與 `recovery_verified=true` 須同一 attempt、同一 current reviewer。失敗時仍為 AWAITING_REVIEW，`closed_at=null`。
3. `SOP NO` 的 Candidate obligation 不得因建立 Candidate Store 失敗而永久遺失；採同交易或 durable intent／reconciliation 的實作擇一，需在 SPEC 核准；不得以 crash 後重新掃描不可靠的畫面代替恢復契約。Candidate 建立／Review 不得成為 Incident Closure 的新增 hard gate。
4. Jira／Discord 操作副作用必須以 stable Incident identity 與 durable delivery state 去重；API timeout／unknown outcome 先查證，再決定補送，不得 blind retry 導致多張 Ticket／Thread。
5. Current RCA freshness／refresh/degraded 的顯示由 RCA public projection 決定。Failed refresh 不得讓 Last-Known-Good Current 在 UI 消失或誤標新 Current。
6. Jira／Discord 訊息包含可驗證 Incident／RCA 參照；不得把 `scenario_id` 或固定劇本答案作正式診斷依據。
7. ChatOps 缺乏足夠 Evidence／SOP 時須說明限制；不得產生不具憑據的確定說法。即時「最近 10 分鐘」查詢若無授權 live read，就僅能說明可用 Snapshot 範圍。
8. Jira deep link 只傳遞 Incident 定位資訊；PoC 可使用固定操作身分／受控測試 Profile，不額外實作登入與角色權限系統。正式 Workflow Command 仍須透過既有 SPEC-009 actor／最新狀態檢查，不以隱藏 UI 按鈕代替 Domain Guard。

## 5. Acceptance / End-to-End 驗收劇本

**驗收策略（P5-G1）：** 以下 AC 定義「應能由真實操作、畫面及正式持久資料證明的結果」，不是要求每個 AC 都實作完整獨立自動化測試；以一條可重現的整合操作主線與必要核心失敗案例作接受檢查。外部 provider 故障或負面案例可採可控制的測試注入，不要求建立大規模測試平台。

| AC | 情境 | 可觀察結果 |
|---|---|---|
| AC-005-01 | 真實 Event 經 Correlation 成為 durable Incident | Dashboard 可以從 public read 找到，非預先手填靜態展示資料 |
| AC-005-02 | Incident Created | Jira 恰有 1 個主要 Ticket、Discord 恰有 1 個主要 Thread，含正確 Incident reference |
| AC-005-03 | RCA 真正完成／失敗／刷新 | UI、Discord 依上游權威顯示相符狀態與 source reference；不把 mock/fallback 當 published RCA |
| AC-005-04 | SRE 從 Jira 直達 Dashboard，明確 START_WORK 後提交 Resolution | 在預定 PoC 使用環境下連結可達；只填一次，必填與 `NO→deviation_reason` 受控驗證，receipt/durable Revision 存在，Incident 轉 AWAITING_REVIEW，Jira 同步 Waiting for Review |
| AC-005-05 | 主管 Review Recovery 皆成立 | 正式 `REVIEW_ATTEMPT` 對 latest Revision 產生 CLOSED；Jira 同步 Done，Discord 同 Thread 發 closing summary |
| AC-005-06 | Review 失敗、stale revision 或 actor 不符 | Incident 不 CLOSED，Jira 不能假稱已結案；不符資格的 Workflow Command 被拒絕，合法審核 audit 保留 |
| AC-005-07 | SOP NO 自動建立與人工提出 | 同 Revision 最多一筆 Candidate；對應來源／actor／reason 可追溯，重播不增生；建立中斷後可恢復，不遺失應建立候選且不阻塞合法結案 |
| AC-005-08 | Incident CLOSED 後知識審核 | Candidate 仍可讀、可 Review；不變更 Incident terminal state，也不自動寫回 SOP／KB |
| AC-005-09 | Discord 四類問答 | Incident-scoped、Traditional Chinese、有資料來源；拒絕未授權寫入與無界查詢 |
| AC-005-10 | Jira／Discord 失敗、timeout、重試／restart | Incident authority 安全，mapping 與 receipt 可對帳，無第二張 Ticket／Thread；可觀察 failure 且受控補送 |
| AC-005-11 | 產品端到端整合 | 從有效 Event 到 Incident／RCA／Resolution／Review／Candidate／外部同步的資料與操作可經正式接口追溯與重現；未驗證能力明確區分，fixture 不得冒充權威 runtime data |

## 6. 非功能與操作安全

- **Runtime**：可在個人筆電／PoC 環境執行；Dashboard 原則 localhost，不為 Jira 方便而直接公開 Dashboard 到 Internet。
- **可達性**：Jira → Dashboard 的連結須在本階段核准的實際 PoC 操作環境可用；單機 `localhost` 不可被誤當成跨電腦連結，具體存取拓樸留介面 SPEC 選定與驗證。
- **資安**：Jira／Discord／Gemini tokens、webhook URL、credentials 不可 hardcode／commit；.env/environment 配置；不使用真實企業敏感資料。
- **Durability**：外部 delivery mapping、Candidate、human action receipts 不得只存在前端 memory；restart 後可安全讀取／對帳。
- **角色（PoC 簡化）**：採固定 Engineer／Supervisor 操作身分或受控測試 Profile；**不實作登入、SSO、RBAC、角色管理後台或專門資安／權限測試**。Jira 連結只定位 Incident；正式 Command 沿用 SPEC-009 actor／state guard，不另建權限體系。
- **API／成本**：只做可重現展示所需的限量呼叫與最小失敗處理；不得為通過驗收而繞過 Domain guard、無界呼叫 LLM、無聲 reattempt／fallback 或刪除資料。
- **工程完備度**：不要求通用架構、全面測試覆蓋、完整多機／多租戶部署、Production SLO 或對外上線；修復和優化必須直接支援 P0 閉環，其他視為 Scope Creep。
