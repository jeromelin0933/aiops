# SPEC-021 ChatOps Gemini 接線

由 PM 在既有 Runtime 注入正式 `ProductReads`，並將同步 Handler 交給 SPEC-020 Client 的背景工作入口。

```python
from src.incident_chatops.gemini import GeminiProvider, GenerationBudget
from src.incident_chatops.handler import IncidentChatOpsHandler

budget = GenerationBudget(approved_project_id, approved_model, approved_total_attempts)
provider = GeminiProvider(budget)
readiness_code = provider.readiness()
chatops = IncidentChatOpsHandler(product_reads, provider)
```

- 沿用 Host 的 `google-genai==2.25.0`。本機離線測試使用 pytest 與 SDK 替身。
- 由 Key 持有人在本機設定 `CHATOPS_GEMINI_API_KEY`，用 `CHATOPS_GEMINI_MODEL` 指定核准模型。請比對 Key 確實屬於核准的 ChatOps Project。程式以本機設定核對模型、SDK 版本和授權物件，Project 與 Key 歸屬需由持有人確認。
- 整個授權期間共用同一個 `GenerationBudget`。其計數在行程內保存，重啟前先記錄已嘗試次數，重啟後只設定剩餘已授權額度。逾時後 Provider 仍可能完成請求並計費。
- 使用 PM 的既有啟停入口。更換 Key 時先循既有流程停收請求並停止 Runtime，本機換值後再正常啟動。只有 readiness 為 `READY` 且具備外部操作授權時才以非敏感 fixture 驗證連線。Readiness 本身無網路呼叫。
- 日誌可記錄 readiness、typed failure code 與計數。Key、原始 prompt 或模型回應不應寫入日誌或 Git。

在 repo 根目錄執行離線測試：

```powershell
python -m pytest -p no:cacheprovider -q tests/incident_chatops tests/test_product_contracts.py
```
