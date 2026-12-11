# SPEC-019 Implementation Delivery Report

## 基準與交付範圍

- 工作樹 `C:\Projects\aiops-prd005-spec019`
- 分支 `feature/spec-019-dashboard-knowledge-candidate`
- PM 核准基準 `1778d23d42123b827e6da8fef7ec4c70fd1533c5`。SPEC §1 的較舊文件基準是 018-B 完成整合時的紀錄。
- Dashboard 位於 `src/dashboard/`，Candidate DTO、SQLite、reconciliation 與 service 位於 `src/knowledge_candidate/`。兩個核准的共用檔案提供同源路由、Native Revision 薄轉接、CandidateHandoff、資料庫配置及啟停。
- Incident commands、RCA、Evidence、SOP 仍使用既有 public ports。Candidate 僅在獨立 SQLite 保存候選、回執和稽核。

## 本機驗收證據

| AC | 本機方法及觀察 | 未列入本機結論 |
|---|---|---|
| A | 隔離 Runtime 使用同一 loopback listener 提供頁面、JS 及 API。HTTP 驗證 encoded segment、固定 assets 與未知路由。Chrome 驗證 Active、直接開啟及重新載入事件深連結。Fixture 的 Health 503 顯示狀態未確認。 | 真實 Jira URL 與 Final Host 可達性。 |
| B | 真實隔離事件與 workflow 的 detail、timeline、revision、列表已經 Product authority 讀出。凍結 Incident 範例及既有 Product HTTP regression 驗證 Mapping／Delivery 分開解讀，來源 unavailable 時保留其餘資料。 | 真實 Jira／Discord delivery。 |
| C | Chrome 依凍結例驗證 STALE Current、FAILED refresh、DEGRADED、NO_MATCH 及 UNAVAILABLE。另以受控回應確認歷史及未發布版本、綁定衝突拒絕採用、Capture 的 null binding 與 EMPTY 來源。共用 fixture 檔維持原文。 | Final Host 實際 RCA／Evidence／SOP lineage、真實 provider。 |
| D | 隔離 Native SQLite 與 HTTP 驗證錯誤 actor、START_WORK、SOP NO、負面 Review、第二次 Resolution、stale Review，及同次合法 Review／Recovery 結案。Chrome 實際提交 START_WORK、Resolution 及 Review。 | 正式 Incident／外部同步。 |
| E | Chrome fixture 模擬首次 POST outcome unknown、receipt 暫不可讀、重新載入後同 ID 同 payload 重送，以及確認回執後 Health 失效；UI 保留回執並標示現況未確認。Native HTTP 確認 receipt 及重播，無重複 Resolution 或 Review。 | 真實網路故障與 Final Host。 |
| F | SQLite 並行自動建立得到相同 reference；拒絕非原提交人，人工重播保留原候選，另一已提交 Revision 能有獨立候選。Native HTTP 驗證人工欄位限制及 replay。 | 正式 Demo 資料。 |
| G | 故意丟失通知後 Native Closure 仍成功，重啟補掃從 History 找回 CLOSED 的早期 SOP NO Revision。隔離 read failure 記為未完成，後續 rescan 補建且不覆寫。 | Final Host 路徑、容量及操作週期。 |
| H | CLOSED 後 Native HTTP 分別 APPROVED／REJECTED，Engineer 被拒、回執及 audit 可重讀、重播仍是原回執。Candidate SQLite 重開測試、來源 unavailable 阻止新審核、壞 audit 或 schema fail closed。Chrome 提交 Supervisor Candidate Review，並在模擬回應遺失後查得原回執。 | 正式候選及 SOP／KB 知識策展。 |
| I | 隔離 Runtime 以同一 Product listener 提供 Dashboard 與候選 API，Native 通知、啟停、重啟補掃及既有 Product 讀取與 Workflow 回歸有本機證據。 | 020／021 owner modules 尚未在此基準出現，真實適配器接線與 Final Demo Host E2E 待整合驗證。 |

## 獨立審查

唯讀 reviewer 檢查 Candidate store/service、同源路由、Runtime 接線及前端操作狀態。修正包含 Product readiness/drain gating、唯讀 SQLite 開啟、已保存 schema／audit／receipt 核對、完整 DTO 與 Revision 校驗、重複跨 view 偵測與補掃紀錄、候選 DB 配置、欄位錯誤及對帳矛盾提示，以及未確認人工提案的原 payload 重送。

## 本機執行

沿用已驗證的 WindowsApps Python 3.12.10 及限定 Sandbox 執行權限。以工作樹根目錄、`src`、`C:\Projects\aiops-prd005\.venv\Lib\site-packages` 為 `PYTHONPATH` 執行 pytest。實際瀏覽器測試以 `SPEC019_CHROMIUM` 指向本機 Chrome，使用現有 Node 驅動 Chrome headless，來源只用本機 loopback。未設定此變數時，瀏覽器測試會標示 skip。

聚焦回歸包含 `tests/dashboard`、`tests/knowledge_candidate`、`test_product_contracts`、`test_product_http`、`test_product_runtime`、`test_product_reads`、`test_product_workflow` 與 `test_runtime_retry_worker_cli`，共 **42 項測試及 24 項子測試通過**。另外針對瀏覽器的歷史版本及 Candidate 回執遺失情境重跑 Dashboard 測試。

以 PM 核准的 continuous config 啟動既有 Runtime，指定 `--product-port` 掛載同源 Product HTTP 和 Dashboard。可用 `--candidate-db <path>` 指定獨立檔案，預設是 Runtime work store 同層的 `knowledge_candidate_store.db`。補掃在 Product ready 後立即開始，每輪結束後等待五秒，停止時先關閉新掃描與 Product admission。掃描失敗透過 Runtime log 呈現，之後會再讀完整來源。實際 Host port、DB path、角色對應與 Jira Dashboard Base URL 由 PM 整合時核對。

Final Demo Host、Gemini、Jira 和 Discord 均待另行授權驗證。Git Delivery 等待 PM 明確授權。
