# SPEC-019-R1 — Dashboard UI/UX & Demo Readiness Refinement

**v1.0｜PM Review / Execution Workpack**  
**日期：** 2026-12-12（Asia/Taipei）  
**Owner／Approver：** 林子豪  
**基準：** `integration/prd-005` @ `9a06712084c44356776e490e9ec5586ca51a722a`  
**治理：** 兩份外部設計指引已獲 PM 限定採用核准；本 Workpack 的實作授權以 PM 發出 Initial Implementation Prompt 為準。SPEC-019 原有 Implementation Closure 保留；R1 為獨立修正與驗收紀錄，不代表 PRD-005 Product Acceptance 完成。

## 1. 背景、目標與 Authority

PM 使用已交付 Dashboard 的 Frozen Fixture 與 Isolated Native Runtime 預覽後，發現操作身分跨頁面遺失，以及 Context、Candidate、Audit、RCA／Evidence／SOP 大量以原始 JSON 呈現。GitHub 基準原始碼確認正式 assets 亦採此呈現，不是隔離預覽特例。另發現 `src/product_api/service.py::_summary` 對 `IncidentSeverity(IntEnum)` 使用 `.value`，與 frozen `IncidentSummary.severity` 的 LOW/MEDIUM/HIGH/CRITICAL 字串契約不一致。

本輪目標為可於五分鐘競賽展示中清楚操作的 Incident Operations Workspace。P0 指本輪修正優先度，不變更 PRD-005 P0/P1 或新增產品需求。以 PRD-005 P5-G1、SPEC-019 §3–9 與 AC-019-A–I、SPEC-018 frozen DTO/ports、SPEC-009 Workflow Guards 為權威。外部設計指引僅輔助呈現與審查；不能更動既有產品契約。SPEC-020/021 與正式 Host 外部整合仍待獨立授權。

## 2. 基準與所有權

- Worktree：`C:\Projects\aiops-prd005-spec019-uiux`
- Branch：`feature/spec-019-uiux-refinement`
- Base SHA：`9a06712084c44356776e490e9ec5586ca51a722a`（若遠端前進，停止並交 PM 確認，不自行更換基準）。
- 主要修改：`src/dashboard/`、`tests/dashboard/`。
- 限定修正：`src/product_api/service.py` 的 IncidentSummary severity 投影及 `tests/test_product_http.py`、`tests/test_product_reads.py` 內必要的對應回歸測試。不得改其他 Product API 語意。其他共用檔案如確有阻塞交 PM。
- 本文件預定位置：`docs/spec/SPEC-019-R1_Refinement_Workpack.md`（人類放置；不是新 PRD 或獨立架構 SPEC）。
- 交付報告：`tests/dashboard/R1_IMPLEMENTATION_DELIVERY_REPORT.md`，保留測試及畫面檢視證據索引，不含秘密或本機正式資料。
- 禁止修改 `src/product_contracts.py`、frozen fixtures、SPEC-019 正文、requirements、HTTP／Runtime composition、Candidate backend、其他 Owner paths、AGENTS.md、既有工程 Skills。除指定 workpack 外不另行文件治理。

## 3. R1 修正與驗收契約

| ID | 修正項目 | 必須可觀察的結果 |
|---|---|---|
| R1-01 | Profile Persistence | 明確選擇的 allowlisted Profile 在同 origin、同 tab 的頁面導覽、reload、返回及 Candidate 跳轉後維持；顯式清空即清除，非法／不可讀 storage 安全回空白；未選／不符資格仍不得提交；Profile 不是登入，不能從 URL 或 Incident assignee 自動選身分。切換身分不提交命令、不改既存 pending intent 的 actor／payload；須由原 profile 對帳／同 ID 重送。 |
| R1-02 | Severity Projection | Native IncidentSeverity 以正確 enum name 投影為 LOW/MEDIUM/HIGH/CRITICAL，Active、History、Detail 皆遵守 frozen DTO；既有 Event severity 不改。以實際 Native/HTTP 測試確認四值及至少一條真實隔離流程，非僅前端映射數字；不改 domain enum 或 frozen fixture。未知值不得猜測。 |
| R1-03 | Incident Workspace | 清楚的工作區導覽、資料模式與 readiness、固定操作身分、Active/History 區隔、可讀列表、severity/status 標籤；計數僅由成功讀取推得，失敗不顯示零筆；穩定完整 ID 與 deep link 保留。 |
| R1-04 | Incident Detail / Workflow | Incident metadata、Event 關聯、Timeline、Jira/Discord mapping/delivery、最新 Resolution 與表單以欄位、表格或時間軸呈現。RCA 與下一步操作在 1920×1080 筆電畫面中優先可見。完整長 ID 可收合／複製／查閱，不以全長 UUID 當唯一主標題；可使用已確認 Event Type 作人類可讀標題，無資料回 Incident 詳情，不虛構 title。保留現有命令、負面 Review、重播、狀態與 actor guards。 |
| R1-05 | RCA Report | 診斷結論、摘要、Severity assessment、Hypotheses（支持／反證）、Remediation、Prevention、Knowledge gap、Limitations、provider/model、version/publication refs 結構化。顯示 CURRENT／HISTORICAL／COMMITTED_UNPUBLISHED，FRESH／STALE、attempt kind/phase/status、publication 與 FULL／DEGRADED 為獨立維度。SOP_BACKED/MODEL_SUGGESTED 及引用不可混淆；原文不改、不二次 LLM。 |
| R1-06 | Evidence & SOP | 對版本綁定的 evidence source、window、count、record、provenance 與 SOP references 提供表格及可閱讀明細；分辨 AVAILABLE/EMPTY/UNAVAILABLE/INVALID、NOT_FOUND、MATCH（可無合格引用）、NO_MATCH、truncated 及未解析 reference。Latest Capture 明確不是 RCA 採用證據；版本切換不串資料，保留現有 binding／generation／selection guard。SOP DTO 沒有全文，不生成或聲稱全文。 |
| R1-07 | Candidate UI | Queue 預設 PENDING、可查 terminal；候選原因、建立來源、原 Revision、提交者、時間、狀態、Supervisor 決策、審核理由、Receipt、Audit 皆以易讀欄位／時間軸呈現；AUTOMATIC created_by=null 不偽造人類 actor。來源 failure 保留候選並禁止新 review；既有 guards/replay 保留。明示核准不等於 KB/SOP 更新。 |
| R1-08 | Visual QA & Safety | 所有上述主區塊不能以展開原始 JSON 作唯一閱讀路徑；原始 DTO／完整技術資訊可保留在預設收合 disclosure。整體使用低飽和 navy/gray、淺色、繁中、清楚字級/間距/狀態；不依賴 CDN、外部字型、動畫、新框架或新套件。鍵盤 focus、原生語意 controls、表單錯誤、長字串、空／失敗狀態可讀；不得隱藏資料不足或用假成功美化。實際 Chrome 畫面及 PM 手動驗收必須另有證據。 |

## 4. Presentation rules

- 只使用正式 API 已提供的資料。使用者/Provider 文字使用 `textContent` 或等效安全 DOM API；不把資料注入 innerHTML、外部連線或任意 URL。連結依既有 allowlist／encoded path；不新增 raw query 或任意下載。
- UTC authoritative timestamps 不更動；畫面可用 `Intl.DateTimeFormat` 呈現 Asia/Taipei 並標示 UTC+8，原始 UTC 可查。不得改寫持久時間。
- 可用簡單 CSS tokens、原生 SVG 裝飾或 CSS，不引入資產下載或大型 design system。標題、狀態與文字應避免只有顏色才能分辨。避免複雜 dashboard KPI、假趨勢、無資料圖表、動畫或 marketing hero。
- 未確認結果仍先查 receipt；不能因重新排版改寫 `workflow_operation_id`、review operation ID、精確 payload、原 actor 或歷史 resulting_status。保持 sessionStorage journal 與新 profile key 隔離。
- 不額外要求完整行動裝置矩陣；筆電與較窄畫面不得出現阻礙必要操作的 overflow。保留直接刷新與既有 Jira deep link 格式。

## 5. 已核准外部設計指引（本機限定）

只採用下列固定版本及檔案，使用原始內容作為參考；不得安裝整個 repo、執行安裝/更新腳本、啟用外部 MCP、下載字型／素材、送出專案資料或自行更新。設計建議與 PRD/SPEC 衝突時不採納。現有依賴優先。

| 用途 | 來源（固定 SHA） | 檔案 | Git blob SHA |
|---|---|---|---|
| Main Agent 設計參考 | anthropics/skills @ c82f95bc9d46711013adb11f692bcd915f559ce0 | skills/frontend-design/SKILL.md | a5333457c414d20d625f307df945842c0952ecc3 |
| Apache-2.0 授權 | 同上 | skills/frontend-design/LICENSE.txt | f433b1a53f5b830a205fd2df78e2b34974656c7b |
| Independent Reviewer 規則 | vercel-labs/web-interface-guidelines @ 434b7f91364665f2f733b310ec54809bf8f37937 | command.md | 3eb3a212b7b89493922ea418489d4c6f67ae8bd5 |
| MIT 授權 | 同上 | LICENSE | b3575a3c1358eac4b9ee36a4c851872d81417760 |

Vercel 採 upstream MIT 規則，不複製授權尚未確認的 agent-skills wrapper。其 `references/command.md` 已核對與上述 upstream command.md 同 blob。僅在本輪明確讀取，不需 Codex 自動 discovery，不加入全域 Skills。靜態審查不是絕對安全保證；如實際內容/hash 不符，停止採用並交 PM。

本機路徑建議：`%LOCALAPPDATA%\AIOps-R1-Guidance\9a067120\`，含 `frontend-design/SKILL.md`、`frontend-design/LICENSE.txt`、`web-interface-guidelines/command.md`、`web-interface-guidelines/LICENSE`。依 PM 提供的 hash-check 安裝指令取固定檔案；Agent 只讀不修改。Vercel 的 `$ARGUMENTS` 只適用 `src/dashboard/assets/`；與 R1 不適用的 React/CDN/動畫/URL state 等規則不引入。

## 6. 執行階段（單一 Native Goal）

| Milestone | 工作 |
|---|---|
| R1-M1 | 聚焦確認基準問題，修正 Profile 與 Severity，新增回歸證據；先擬短設計計畫（palette、type scale、layout、priority、state）。 |
| R1-M2 | 重整 Workspace、Incident Detail、RCA、Evidence/SOP、Workflow、Candidate/Audit 主視圖。以現有 vanilla assets 完成，保留所有 API 語意。 |
| R1-M3 | 隔離 Native Runtime、frozen fixture、現有 Chrome 測試驗證；實際擷取畫面並檢視，不只確認 DOM 存在。 |
| R1-M4 | Independent read-only Reviewer 檢查 R1-01–08、SPEC-019 既有 AC 及適用 Web Interface Guidelines；Main Agent 修正有效 findings、重驗、交報告。 |

內部 milestones 不需逐次 PM 核准。Level 1 為上述範圍實作／測試／修正；Level 2 記錄非阻塞差異與延後事項；Level 3 契約、權威、跨 Owner、新依賴、外部副作用、未核准檔案、驗收降級或真正阻塞交 PM。不得在 Goal 中 commit、push、merge、reset、rebase 或刪除 Worktree。不得操作真實 Gemini、Jira、Discord、Host、正式 DB/ChromaDB 或進行知識寫回。

## 7. 最小驗證與證據

1. 使用原有 test harness、既有 Python 3.12.10 及 site-packages；確認 import 指向 R1 worktree。Python 如需 Sandbox 執行核准，只限已驗證直譯器及必要本機測試。既有 Node 僅作 Chrome 測試驅動，不新增產品依賴。
2. 聚焦 pytest：`tests/dashboard`、`tests/knowledge_candidate`、`tests/test_product_contracts.py`、`tests/test_product_http.py`、`tests/test_product_reads.py`、`tests/test_product_workflow.py`；視 affected paths 補跑 `tests/test_product_runtime.py`。既有 frozen fixtures 不改；實際 browser 測試需設定 `SPEC019_CHROMIUM`，不得用 skip 假冒 PASS。允許調整瀏覽器 selectors 以符合新 UI，但不刪除原有語意斷言。
3. Chrome Native：同 tab 選 engineer-a → 首頁／detail／reload → START_WORK → SOP NO Resolution → supervisor 主動切換 → Review + Recovery → CLOSED History → Candidate queue/detail/review。驗證 Profile 持續與 explicit clear；原 actor unknown-outcome replay 不受新 profile 影響。資料隔離，RCA/外部服務關閉。
4. Chrome Frozen：RCA Current/STALE/FAILED/DEGRADED、Historical、Committed Unpublished、Latest Capture、Evidence/SOP binding/failure、空狀態、未確認回執／同 ID 重送。驗證主要區塊不用展開 raw JSON 就可閱讀，原始資料仍可追溯。
5. 實際擷取並檢視至少 Workspace、Incident Detail/RCA、Workflow、Candidate Queue、Candidate Detail/Audit 五種畫面（1920×1080，必要時多張）。本機獨立暫存目錄保存 screenshots；不提交。記錄檔案位置、資料模式、畫面檢視方式、發現及修正。如果工具只能擷取不能檢視，明確標記等待 PM 視覺驗收，不能聲稱已目視。
6. Delivery Report：Base SHA、改動檔案、R1-01–08 evidence、保留的 AC-019 行為、實際測試結果（含 skip）、Reviewer findings/fix/retest、Skill source/讀取方式、畫面索引、剩餘限制、可重現本機 preview 操作與停止指令。區分 synthetic/frozen、isolated native 與 live（未執行）。

## 8. PM Gates / Git Delivery

Preflight 先核對 branch、base、可寫 workspace、環境、Skill hashes/paths、唯一預期未追蹤文件（本 Workpack）、Chrome 與隔離資源；READY 後由 PM 啟動 Native Goal。Agent 完成後停止等待 PM 手動瀏覽器驗收與 Delivery Review，不得把截圖或測試 PASS 當 PM 視覺接受。只在獨立授權後將 Workpack、程式／測試、R1 Delivery Report 一起提交與正常 push 至 `feature/spec-019-uiux-refinement`。PM 核對遠端 diff、shared/frozen contracts，另行批准整合。第三方指引、license 副本、暫存腳本、screenshots、DB、cache、credentials 不入 Git。

R1 完成後依實際結果記錄 019-R1 Closure；既有 019 Implementation Closure 不抹除。PRD-005 正式產品驗收、020/021 接線、Final Host E2E、展示凍結與文件狀態調和仍分別處理。若 timebox 衝突優先修正 Profile、Severity 與主要內容欄位化，任何實質驗收降級由 PM 明確裁決，不自行縮減。
