# SPEC-021 — Incident-scoped Discord ChatOps

**v1.0 — Approved / Implementation Pending**　Owner：夜羽

PM 核准日期 2026-12-08。共同契約 Base 為 75ec4175d306e4786172eac2397dd71ba9967bf9。本次精確化涵蓋模型呼叫上限、自動投遞額度及 Discord 提前交接與發送邊界。

依 PRD-005 P5-F08／12、AC-005-09／11，在 Incident Thread 以繁體中文回答目前狀態、診斷、證據與可追溯處置建議。採 SPEC-018 受控讀取；SPEC-012～016 持有 RCA／Evidence／Knowledge 權威。

## D1／D2 · Handler 與 Scope

實作同步 ChatOpsHandler.answer(request: ChatOpsRequest) → Result[ChatOpsReply]，注入 ProductReads 與獨立授權的 ChatOps Provider。020 擁有唯一 Discord Bot Client、Thread mapping、lifecycle 及最終 reply dispatch。只接受 020 已驗證的 request_id、incident_id、thread context、question。遇無效輸入回 INVALID，locked／archived 或已確認 CLOSED 停止處理。回覆複製原 request_id、incident_id、thread_id。020 在背景執行同步 handler，送出前再次查證 scope 與 lifecycle。

每一請求建立封閉的工具上下文，incident_id 只取 request，不暴露給模型作參數。Version／Snapshot 只能從本次相同 scope 的 Product Result 選取，模型與訊息所提任意 ID 均無定位權。資料與使用者文字只供回答，不得變更工具清單、憑證或預算。跨域請求據實說明限制。

## D3 · 四項唯讀工具

| 工具 | ProductReads method | 允許提供的資料 |
|---|---|---|
| ReadIncident | read_incident(固定 ID) | 當前狀態、指派、已確認事件與 Timeline，保留巢狀來源 failure。 |
| ReadRca | read_rca(固定 ID) | 可證的 Current／History、Role、Freshness、Attempt、Publication、Completeness、結論與限制。 |
| ReadBoundedEvidence | read_bounded_evidence(固定 ID, **受控選項) | 預設 Current binding；依已確認 selector 取特定版本／Snapshot，標示最新 Capture 與 Current 使用資料的差別、時間窗與 truncated。 |
| ReadSopReferences | read_sop_references(固定 ID, version_id=已確認版本或 None) | frozen Knowledge Snapshot 與合格 SOP refs、MATCH／NO_MATCH，搭配合法 Guidance。 |

每類 timeline／history／evidence／SOP 最多 20 項，投影過長則縮小資料並標明截斷。模型只見經選取的 Product facts；沒有查詢語言、Shell、任意 URL、Workflow command、RCA 生成、RAG retrieval、Embedding 或直接 ChromaDB access。

## D4 · 有界 LLM 操作

每個 request 最多 2 次實際模型 generation call。第一回合選擇必要工具，第二回合產生最終答案。最多 4 次工具呼叫，包含 Handler 在相同 scope 和既有工具內進行的確定性依賴解析。整體 deadline 30 秒，單次模型等待最多 12 秒並受剩餘時間限制。問題最多 1,000 字元，超出回 INVALID。問題與工具 facts 合計最多 12,000 字元。每次模型最多 800 output tokens，最終答案最多 1,200 字元。先驗證 schema、allowlist 與 selector。禁止無界 SDK automatic function calling、hidden retry、自動 fallback 與第三次生成。Timeout 後捨棄遲到結果，不假設 Provider 已取消或免計額度。技術上限不授權實際 Provider 呼叫。有界同步工作由 020 與核心 Runtime 解耦。

缺少專用配置、Provider 拒絕／timeout、超限且無可驗證答案，回 Failure，帶 source=CHATOPS、安全 code、合適 retry disposition；暫不可服務回 UNAVAILABLE。工具回 NOT_FOUND、UNAVAILABLE、INVALID 或 INTEGRITY_FAILURE 時，保留 SourceError.source、code 與 retry_disposition（含 REPAIR_REQUIRED）。有其他已確認資料可回部分答案並說明欠缺；無可靠事實則傳 typed failure 或只解釋經確認的限制。不得由模型補出 BUSY、成功投遞或確定診斷。

## D5 · Answer 與 Citation

Handler 保留本次 reads 實際交給模型的引用集合，回覆前驗證每個 citation 的 source、identity 與 scope。模型產生的未知引用或缺乏 grounding 的結論不得送出。依 SPEC-018：INCIDENT 可帶已確認 event_id，version/snapshot 為 null；RCA 指向實際讀到的 version_id；EVIDENCE 指向 B snapshot，精確項用 bounded 結果的 record_id，只有 version_binding 成立才帶 version；SOP 指向同版本、C snapshot 與 SopReference.reference_id。Artifact reference_id 經 verified resolved_target 才能連至 record_id。RCA citation 的 snapshot_id／reference_id 為 null。NO_MATCH 可說明本次已確認無合格命中，不能虛構 SOP 引用。

回答「誰在處理」引用 Incident；「目前判斷為何」保留 INCONCLUSIVE、stale Last-Known-Good 與刷新失敗；「看到哪些證據」說明快照時間、DEGRADED、缺少來源或截斷；「建議怎麼處理」區分 SOP_BACKED 與 MODEL_SUGGESTED。SOP 工具只提供來源定位，無法逐字引述未讀到的全文。避免對未收集的即時窗口作結論。

## D6 · Provider 與移植設定

優先沿用 Host 相容 Gemini SDK，Owner 提交最小相依與已驗證版本供 PM 整合。專用設定 CHATOPS_GEMINI_API_KEY=<local-secret>、CHATOPS_GEMINI_MODEL=<approved-model>，使用獨立授權 ChatOps Project／Budget。啟動檢查欄位存在、SDK／模型相容及預算授權，僅輸出 readiness 或安全錯誤；有明確呼叫授權後才以有界請求驗證服務。不同 Key 若共用 Google Project 可能共用 quota；每 request 技術上限不授權總額度。

夜羽在自己的電腦使用獲授權 Key，並本人協助於富裕 Host 本機配置。備援由富裕用獨立獲授權 Key 替換同一變數，必要時透過 PM 的正常服務重啟入口重載。缺少 Key 時明示 ChatOps unavailable，禁止回退至 PRD-004 Key。Bot Token 由 020 處理，不必因換 ChatOps Key 更換 Bot、改 Source 或重建索引。秘密及個人設定不進 Git、fixture、prompt 或回報。無 Key 管理 UI、自動輪替或多供應商切換。

## 實作順序與 Acceptance Criteria

| AC | 驗證動作與觀察 |
|---|---|
| 021-A · P5-F08 | isolated harness 直接呼叫 Handler，四類繁中問題各以同 scope fixture 對照答案與實際工具紀錄。 |
| 021-B · AC-005-09 | 誘導改 Incident、注入他案 Version／Snapshot、嘗試寫入，確認無未授權讀寫；錯誤引用不得交給 Discord。 |
| 021-C · AC-005-03/09 | fixture 分別覆蓋 STALE、DEGRADED、NO_MATCH、不可用來源與 Provider timeout，保留 INCONCLUSIVE、guidance authority 與可驗證 citation。 |
| 021-D · AC-005-09 | 計數替身查模型／工具上限與 timeout；專用 Key 缺失可見，於授權 Project 以 live Gemini 驗證獨立配置，不揭露值。 |
| 021-E · AC-005-11 | PM 核准的 020 Client 實際於合法 Thread 問答，驗 scope、引用、送前結案抑制；Final Host 以 live Product reads、真實 Discord／Provider、合法 Incident 留可追溯結果。 |

先交可注入的 Handler 與 scoped tools，再完成有界 Gemini 與引用驗證，最後接線及 Host 驗收。Owner 路徑為 src/incident_chatops/、tests/incident_chatops/、configs/incident_chatops/，建議分支 feature/spec-021-discord-chatops。夜羽直接用測試程式與 ProductReads 替身工作，無需 Active ChromaDB；Tako 同期用 Fake Handler 驗證其唯一 Client。12/9 目標由 Tako 提供可識別 SHA、設定與接線說明及受控測試 Thread 的收送／基本 guard 證據；夜羽提供可接 Handler 初版。12/9～10 使用 PM 指定組合首接，無需等待 Jira／投遞恢復全部完成。上述為目標日期。Fixture、live Provider、live Discord 接線、正式 E2E 各自記錄，早期測試替身不能充作 Host 驗收。

Live Discord Transport Validation 使用真實 Bot、受控測試 Thread、合法 mention、注入 Handler 與實際收送。可注入 Fake Handler 及 ProductReads 替身，並另記其契約驗證；此階段可先於完整 Jira、正式 Mapping Recovery 與 018-B。正式 ChatOps Integration 驗證 020 Client 與 021 Handler 的實際接線。Final Demo Host E2E 另於指定主機驗證正式產品流程。12/9 與 12/9～10 分別是提前交接和首次接線目標，實際日期依組員開工與服務權限確認。

## Implementation Handoff 與 Final Host

PM 工作包附兩份 Approved SPEC、含兩份文件的共同 integration SHA、Human Startup Guide、個別 Initial Implementation Prompt、分支及下述檔案權責。契約來源為 [SPEC-018 v1.0](SPEC-018_Product_API_Human_Workflow.md)、[Python DTO／Protocols](../../src/product_contracts.py) 與[合成範例](../../tests/fixtures/prd005/SPEC018_CONTRACT_EXAMPLES.json)。本輪文件依據的 75ec4175d306e4786172eac2397dd71ba9967bf9 僅含已凍結共同契約。

組員取得核准 SHA、建立個人分支、開啟 Codex 並貼 PM Prompt。Agent 核對乾淨工作樹、SHA、SPEC、配置欄位、現有 Python／相依、三份專案 Skills 及本輪外部操作授權。Preflight READY 後產出具體 /goal，由組員在同 Session 下一回合啟動 Native Goal。Agent 依 aiops-implementation 自主實作與修正，以 aiops-verification 逐項記錄 AC，委派獨立唯讀 Reviewer，處理有效 findings。

Level 1 Autonomous 涵蓋契約內實作、測試及 bug fix。Level 2 Report Only 記錄非阻塞差異、局部取捨、已解問題與 deferred P1。Level 3 PM Decision Required 遇 P0／AC、跨 SPEC、權威、重大相依、服務授權或實質阻塞時停止受影響工作，提出問題、Source／契約證據、影響、方案取捨、建議、仍可繼續項目與 Freeze 影響。

Delivery Report 記錄 Base／Delivery SHA、範圍、AC 證據、fixture／offline／live／E2E 實測與未驗證項目、Reviewer 修正、PM 決策、Host Human Setup 與時程風險。完成後等待人類授權，再依 aiops-git-delivery 交付自己的 feature branch。共用 requirements、配置、Runtime composition、product_contracts.py 與 integration/prd-005 由 PM 持有。跨分支整合與 Merge 須 PM 核准，禁止推送他人分支、force push 或破壞性 reset。

兩位 Owner 各附最小相依清單、遮蔽秘密的 readiness、停止／重啟方式及經驗證的最短啟動指令。富裕於 PRD-004 Knowledge Host 預先登入 Jira／Discord、完成本機設定，保留既有 Runtime、Python 與 Active ChromaDB。PM 整合單一啟動入口，先完成 Domain readiness，再接通 Handler、Client 與 Worker；停機先停收新工作、保存投遞狀態再關閉 Runtime。驗收前記錄實際命令與配置位置，展示中沿用同一 Session。12/14 為展示凍結目標，12/17 兩組評審各約五分鐘，使用兩筆獨立合法 Incident。校園網路中斷可切手機熱點；離線正式資料與備援影片標示讀取／錄製時間及模式。實機外部操作、fixture 及錄影分別記錄。
