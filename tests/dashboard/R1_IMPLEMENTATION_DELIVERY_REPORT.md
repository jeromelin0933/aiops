# SPEC-019-R1 實作交付報告

基準為 `9a06712084c44356776e490e9ec5586ca51a722a`，分支為 `feature/spec-019-uiux-refinement`。本報告記錄本機實作及驗證，PM 手動 Product Acceptance 另行進行。

## 驗收矩陣

| ID | 實作與本機證據 |
|---|---|
| R1-01 | 以獨立的同 tab `sessionStorage` key 保存 allowlisted Profile。Chrome 驗證導覽、返回、reload、清空、非法儲存值與 Candidate 跳轉。Frozen Chrome 模擬未確認回執，切換身分時查詢和重送停用，切回原身分可用相同 ID 與完整原 payload 重送。儲存不可讀時由例外分支回到空白。 |
| R1-02 | 正式 `_summary` 取 `IncidentSeverity.name`。既有隔離 workflow 的參數化回歸用 LOW／MEDIUM／HIGH／CRITICAL 四值逐一對照 Native 與 HTTP 的 Active／Detail／History。 |
| R1-03 | Workspace 顯示 Health／Data Mode、Active／History 與資料成功後取得的筆數。Chrome 驗證 Native CLOSED 出現在 History，frozen Health 失效保留未確認狀態。完整 Incident ID 與同源 deep link 可查。 |
| R1-04 | 詳情使用 anchor Event Type、事件欄位、狀態、待辦操作、時間軸與外部 mapping／delivery 各自的結果。Native Chrome 跑 START_WORK、SOP NO、Revision 審核與恢復驗證。既有隔離 HTTP 測試涵蓋合法負面 Review、stale Revision、receipt、拒絕錯誤 actor 與結案。 |
| R1-05 | RCA 結論、來源及報告內容以欄位與表格呈現，版本角色、freshness、attempt、發布與完整性獨立可讀。Frozen Chrome 覆蓋 Current／STALE／FAILED／DEGRADED、History、Committed Unpublished 與綁定衝突。 |
| R1-06 | Evidence 顯示來源、觀測範圍、筆數、Record 及引用對照。SOP 顯示文件版本、段落、Chunk、Corpus／Index／Build 及檢索狀態。Frozen Chrome 驗證 NO_MATCH、UNAVAILABLE、EMPTY、綁定不符及 Latest Capture 的 null binding；版本切換沿用 request generation 與 binding guards。 |
| R1-07 | 預設 PENDING，可選 APPROVED／REJECTED。詳情提供來源 Revision、系統建立或人工提交、Supervisor 審核、正式回執及 Audit Timeline。Native Chrome 驗證 Review 回應遺失後查得回執。隔離 Candidate 測試覆蓋唯一性、補掃、來源不可用及不合資格的拒絕行為。 |
| R1-08 | 主資料以語意表格、欄位、狀態與原生表單呈現，完整技術參照可展開。保留文字狀態、skip link、鍵盤 focus、原生必填提示與 typed errors。Chrome 截圖及目視範圍見下方。 |

SPEC-019 AC-A～I 的同源路由、深連結、資料模式、RCA／Evidence／SOP 版本綁定、正式 Workflow、原操作對帳、候選唯一性、補掃、審核與整合行為由上述隔離回歸及原有 Runtime 測試覆蓋。Jira／Discord mapping 與 delivery 分別使用既有投影。

## 變更檔案

- `src/dashboard/assets/index.html` 提供跳至主要內容的導覽。
- `src/dashboard/assets/dashboard.css` 新增資訊層級、表格、表單、狀態與較窄畫面的版面。
- `src/dashboard/assets/dashboard.js` 保存明確選擇的 Profile，重整頁面內容及操作回執。
- `src/product_api/service.py` 修正 Incident Severity 投影。
- `tests/test_product_http.py` 驗證四種 Severity 值的 Native 與 HTTP 投影。
- `tests/dashboard/browser_smoke.mjs` 擴充 Profile、History、Capture、畫面及較窄版面驗證。
- `tests/dashboard/preview_native.py` 提供 loopback 隔離預覽入口。
- `tests/dashboard/R1_IMPLEMENTATION_DELIVERY_REPORT.md` 保存驗收證據。
- `docs/spec/SPEC-019-R1_Refinement_Workpack.md` 為 PM 提供的執行依據，原文保留。

## 設計與獨立審查

透過 Session Skills 清單定位並讀取專案 `aiops-implementation`、`aiops-verification`、`aiops-git-delivery`。Main Agent 讀取 Workpack 固定的 Anthropic frontend-design（`c82f95bc9d46711013adb11f692bcd915f559ce0`），Reviewer 完整讀取本機 Vercel `command.md`（`434b7f91364665f2f733b310ec54809bf8f37937`）。兩份指引及授權檔的四個 blob 均在 Preflight 對照 Workpack §5。

實作前採用淺灰 `#f1f4f8`、白色表面、深 navy `#182943` 與操作藍 `#164c78`，以系統字型、15px 正文、20px 區塊標題及約 32px 頁面標題區分層級。Workspace 優先呈現 Health 與清單。Incident Detail 將 RCA 結論與下一步操作並排。Candidate 將來源與決策放在同一視野，理由作為佇列入口。用文字搭配狀態色，並保留錯誤、原始 UTC、完整 ID 與技術資料。

獨立 Reviewer 依 R1-01～08、SPEC-019 AC-A～I 及適用的 Vercel 可及性指引唯讀審查。Main Agent 加入可讀的正式回執與該次結果、原 Profile 的恢復提示、skip link、hover 回饋及操作錯誤提示，並補上返回、History、Capture null binding 和窄版驗證。第一次窄版檢查把垂直捲軸計入比較，已改用 `clientWidth` 檢查水平溢出。

## 測試與畫面檢視

Python 3.12.10 使用既有 site-packages，Node 24.14.0 驅動本機 Chrome 159.0.8154.58。已設定 `SPEC019_CHROMIUM` 與 `SPEC019_SCREENSHOTS`，最終回歸為 **23 項測試及 24 項子測試通過，0 skipped**。

```powershell
& $pythonR1 -m pytest -q -rs -p no:cacheprovider tests/dashboard tests/knowledge_candidate tests/test_product_contracts.py tests/test_product_http.py tests/test_product_reads.py tests/test_product_workflow.py tests/test_product_runtime.py
```

兩份 JS 通過 `node --check`，tracked diff 通過 `git diff --check`。另外啟動 Preview，從 loopback 讀取 Dashboard HTML 並等到 Native Active 回傳 ASSIGNED／HIGH，透過 Enter 正常停止，退出碼為 0。Ctrl+C 的 signal handler 已接線，未單獨執行停止測試。

Chrome DevTools Protocol 擷取的 PNG 位於 `%TEMP%\aiops-r1-final-a815af5091d94cf2888b30f239b9b495`，已逐張開啟檢視。

| PNG | 資料模式與畫面觀察 |
|---|---|
| `01-workspace-native.png` | 隔離 Native，Active／History、資料模式、計數與 Profile 清楚可見。 |
| `02-rca-frozen.png` | Frozen，首屏可讀 RCA 結論、STALE、FAILED、DEGRADED 及 Revision。 |
| `03-workflow-native.png` | 隔離 Native，處置欄位、SOP NO 必填原因、提交按鈕與 START_WORK 回執可見。 |
| `04-candidate-queue-native.png` | 隔離 Native，PENDING 佇列以原因連結進入詳情。 |
| `05-candidate-audit-native.png` | 隔離 Native，來源 Revision、正式 APPROVED 回執及兩筆 audit 同屏。 |
| `06-candidate-audit-narrow.png` | 隔離 Native，820×950 補充畫面，雙欄堆疊且文件無水平溢出。 |
| `07-evidence-sop-frozen.png` | Frozen，表格狀態完整可讀，較長 Record ID 可展開，SOP NO_MATCH 與來源失敗均可見。 |
| `08-candidate-review-native.png` | 隔離 Native，待審表單與原處置資料可同屏對照。 |

其餘畫面均為 1920×1080。目視後將 Workflow 表單移至回執前方，並把擠壓證據表格的長 Record ID 改為可展開欄位。最終截圖包含修正結果。

## 本機隔離預覽

從 R1 worktree 根目錄執行。預覽使用同一 Product HTTP listener、暫存 Native stores、合成事件與 `DEVELOPMENT_TEST`，RCA 及外部服務不啟用。

```powershell
$env:PYTHONPATH = "$pwd;$pwd\src;$pwd\tests;C:\Projects\aiops-prd005\.venv\Lib\site-packages"
$env:PYTHONDONTWRITEBYTECODE = '1'
$pythonR1 = 'C:\Program Files\WindowsApps\PythonSoftwareFoundation.Python.3.12_3.12.2800.0_x64__qbz5n2kfra8p0\python3.12.exe'
& $pythonR1 tests/dashboard/preview_native.py
```

在 Chrome 開啟終端印出的 `http://127.0.0.1:<port>/`。事件指派後可用 `engineer-a` 開始處理，以 SOP NO 提交，切換 `supervisor` 審核與驗證恢復，再從候選佇列做 Review。回到預覽終端按 Enter 或 Ctrl+C 停止，隔離資料會隨暫存目錄清除。

## 待 PM 驗證

PM 手動 Product Acceptance、正式 Final Demo Host E2E 與真實 SPEC-020／021 接線待驗。RCA 與 Evidence 的 Chrome 畫面來自 frozen examples 及受控回應。Native 畫面使用隔離測試資料，沒有呼叫 Gemini、Jira 或 Discord，也沒有操作正式 DB／ChromaDB。現階段未進行 Git Delivery。

## PM Product Acceptance 最終 UI Polish

依 PM 操作回饋保留主要畫面及操作流程。Workflow Receipt、Resolution、事件關聯與 Timeline 的一般詳情改為按 DTO 定義呈現欄位與狀態。RCA／Evidence／SOP、待發布參照、外部對應與傳送、Candidate、正式審核回執及 Audit 套用相同的三層呈現。完整 JSON 仍可由各詳情內預設收合的「查看原始 JSON」開啟。

Timeline 主表使用 UTC+8、清楚的來源標籤及可讀動作，操作詳情使用整列寬度，保留原始 UTC、enum、來源序號與完整參照。長識別碼可依欄寬折行。

本輪僅編輯 `src/dashboard/assets/dashboard.js`、`src/dashboard/assets/dashboard.css`、`tests/dashboard/browser_smoke.mjs` 及本報告。沿用已核對的本機 Anthropic 與 Vercel 指引。

使用既有 Python、Chrome 與隔離資料執行 `pytest -q -rs --tb=short -p no:cacheprovider tests/dashboard`，最終 **3 項通過、0 跳過**。Chrome 在詳情展開後檢查結構化欄位可見、原始 JSON 仍收合、原始資料可解析且能單獨開啟。既有 Profile、Workflow、回執對帳、RCA Binding 與候選審核斷言保留。兩份 JS 語法檢查與 `git diff --check` 通過。

最終 1920×1080 展開截圖位於 `%TEMP%\aiops-r1-polish-58a05325ec3c451889868015057f710c-final`。

| 資料模式 | 展開畫面 |
|---|---|
| 隔離 Native | `polish-workflow-receipt.png`、`polish-resolution.png`、`polish-correlated-events.png`、`polish-timeline.png` |
| Frozen | `polish-rca.png`、`polish-evidence.png`、`polish-sop.png` |
| 隔離 Native | `polish-candidate.png`、`polish-review-receipt.png`、`polish-audit.png` |

已目視檢查十種展開畫面。證據綁定去除重複欄位，Audit 動作標籤可完整顯示，Timeline 的 WORKFLOW、SUBMIT_RESOLUTION 與 UTC+8 主表時間在 1920×1080 下維持單行。正式外部服務仍待另行驗證。

完成後等待 PM 最終 Product Acceptance 與 Git Delivery 授權。
