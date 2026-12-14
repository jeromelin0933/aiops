# SPEC-021 ChatOps Gemini 接線

正式啟動時將 repo 的 src 目錄放入 Python 模組搜尋路徑，使用 incident_chatops 與 product_contracts 作為頂層模組。pytest 由 tests/conftest.py 載入相同路徑。由 PM 在既有 Runtime 注入正式 `ProductReads`，並將同步 Handler 交給 SPEC-020 Client 的背景工作入口。

```python
from incident_chatops.gemini import GeminiProvider, GenerationBudget
from incident_chatops.handler import IncidentChatOpsHandler

budget = GenerationBudget(approved_project_id, approved_model, approved_total_attempts)
provider = GeminiProvider(budget)
readiness_code = provider.readiness()
chatops = IncidentChatOpsHandler(product_reads, provider) if readiness_code == "READY" else None
```

- 沿用 Host 的 `google-genai==2.25.0`。本機離線測試使用 pytest 與 SDK 替身。
- 由 Key 持有人在本機設定 `CHATOPS_GEMINI_API_KEY`，用 `CHATOPS_GEMINI_MODEL` 指定核准模型。請比對 Key 確實屬於核准的 ChatOps Project。程式以本機設定核對模型、SDK 版本和授權物件，Project 與 Key 歸屬需由持有人確認。
- 整個授權期間共用同一個 `GenerationBudget`。其計數在行程內保存，重啟前先記錄已嘗試次數，重啟後只設定剩餘已授權額度。逾時後 Provider 仍可能完成請求並計費。
- 使用 PM 的既有啟停入口。更換 Key 時先循既有流程停收請求並停止 Runtime，本機換值後再正常啟動。只有 readiness 為 `READY` 且具備外部操作授權時才以非敏感 fixture 驗證連線。Readiness 本身無網路呼叫。
- 日誌可記錄 readiness、typed failure code 與計數。Key、原始 prompt 或模型回應不應寫入日誌或 Git。
- 已驗證的配置為 `CHATOPS_GEMINI_MODEL=gemini-3.5-flash-lite`，兩階段明確設定 `MINIMAL`。僅使用已授權模型，不自動切換。每題最多兩次生成、四次工具讀取（含起始 Incident），單次模型等待 12 秒且受整題 30 秒期限約束。SDK 僅嘗試一次。
- `TIMEOUT` 表示 Handler 等待期限。HTTP 503、504 與傳輸讀取逾時分別對應 `PROVIDER_SERVICE_UNAVAILABLE`、`PROVIDER_GATEWAY_TIMEOUT`、`PROVIDER_READ_TIMEOUT`。錯誤分類供人工判讀，不觸發重試。readiness 不驗證遠端權限、餘額或計費方案。

## 富裕 Host 啟停與注入

1. PM 沿用現有 Python Runtime 與 SDK，021 本身只需上述 SDK 及其相依套件。pytest 僅用於測試，020 管理 Discord SDK 和 Bot Token。先完成 Domain readiness，再將正式 Product API 的 `read_incident`、`read_rca`、`read_bounded_evidence`、`read_sop_references` 透過同一個 `product_reads` 物件注入。
2. PM 在單一啟動入口提供核准的 Project、模型與正整數剩餘預算。無授權或已耗盡時不建立 Provider。若 `chatops` 為 None，標示 ChatOps unavailable 並停用問答，不回退至 PRD-004 Key。就緒後將 `handler=chatops`、`scope=thread_scope`、`product_reads=product_reads` 交給 020 唯一 Client。正式 scope 以 `resolve_thread_incident(server_id, thread_id)` 回傳目前綁定的 `Result[str]`。
3. 停止時由 Host 先停收新工作、收束進行中工作、確認已保留的呼叫數及未決請求、保存投遞狀態，再關閉 Client 與 Runtime。重啟沿用 PM 入口，重新核對剩餘預算。021 無獨立 Bot 或常駐程序。

在 repo 根目錄執行離線測試：

```powershell
python -m pytest -p no:cacheprovider -q tests/incident_chatops tests/test_product_contracts.py
```

## 交給 SPEC-020 接線

- 020 在核對 Server、Thread mapping 和 Incident lifecycle 後，以 Discord message ID 作為 `ChatOpsRequest.request_id`，送入 `incident_id`、`thread` 與 `question`。在既有背景工作入口呼叫同步 `chatops.answer(request)`。
- 成功結果保留原 `request_id`、`incident_id`、`thread_id`，並帶回答與 `citations`。020 取得該 Thread 的發送順序後，再核對這三個識別欄位、當下 mapping 和生命週期；生成期間若結案、封存、鎖定或解除映射，就抑制送出。
- 021 回傳 typed Failure，不送上游原文。已驗證的 020 M1 遇 Failure 會抑制發送，成功僅送出 answer。正式錯誤提示與 citations 顯示由 020／PM 決定。
- `tests/incident_chatops/test_chatops_handoff.py` 以替身驗證背景呼叫、正常回覆與生成期間結案、鎖定、封存、改綁時的送前檢查。正式 Host 仍需以合法 Thread、正式資料與核准的 Provider 額度實測。
