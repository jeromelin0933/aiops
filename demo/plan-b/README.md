# Plan B 五分鐘展示手冊

雙擊 [Start-Plan-B.cmd](../../Start-Plan-B.cmd)。

- **1** 開啟本機備用案例。
- **2** 開啟 Jira／Discord。等 PM 核准 Bot 交接後再輸入 `PLAN B`，憑證由本機隱藏輸入。正式 Adapter 會處理新案例，原工單與 Thread 沿用既有 ledger。
- **3** 直接開啟 RCA 報告。
- **4** 離線開啟模式 2 的資料。這會保留同一組事故的處置進度。如需先練習且保留線上案例，請選模式 1。

Dashboard 位於 [http://127.0.0.1:8765/](http://127.0.0.1:8765/)。按 Enter 正常停止。

## Windows 安裝

在此工作樹使用 Python 3.12。啟動器從工作樹的上一層使用 Plan B 專用 venv。

```powershell
py -3.12 -m venv ..\venv
& ..\venv\Scripts\python.exe -m pip install -r .\requirements.txt
& ..\venv\Scripts\python.exe -m pip check
.\Start-Plan-B.cmd
```

## 展示事故

從 Dashboard 事故詳情的關聯事件核對合成 Event ID。模式 2／4 使用以下案例。已移轉的事故狀態與實際連結請查對應部署包的手冊。

| 用途 | 合成 Event ID |
|---|---|
| PM 教學 | `EVT-PLAN-B-GATEWAY-PM-TRAINING` |
| 操作練習 | `EVT-PLAN-B-GATEWAY-OPERATOR-PRACTICE` |
| 第一輪 | `EVT-PLAN-B-GATEWAY-FINAL-1` |
| 第二輪 | `EVT-PLAN-B-GATEWAY-FINAL-2` |
| 緊急備用 | `EVT-PLAN-B-GATEWAY-EMERGENCY` |

## 五分鐘操作稿

| 時間 | 操作 |
|---|---|
| 0:00–0:50 | 由本輪 Jira 工單的 deep link 開 Dashboard。離線時直接開上表連結，確認事故、嚴重度與指派。 |
| 0:50–1:30 | 選「查看 RCA 分析報告」，說明 4,500 毫秒觀測、根因尚待確認、未匹配適用 SOP 與 AI 分析建議。 |
| 1:30–2:50 | 保持原指派工程師身分，開始處理並提交處置報告。描寫 core-db 連線池、查詢耗時與資源使用檢查，SOP 遵循情況選 NOT_APPLICABLE。 |
| 2:50–3:35 | 保持工程師身分，往下捲至「提出知識候選」，選已保存的 Resolution，填寫 SOP 缺口與提案理由，再按「提出候選」。 |
| 3:35–4:20 | 回該事故並切換 supervisor，審核最新處置、確認復原與結案。 |
| 4:20–5:00 | 進入 Knowledge Candidate 工作區，由主管選該候選、填寫審核說明並核准。線上模式可核對 Jira Done 和 Discord 結案摘要。 |

Jira 與 Discord 實機開啟須經 PM 授權交接 Gateway。模式 2 會自動使用 PM 新增的 200 次 ChatOps 展示額度，每次啟動預留最多 4 次。等 Gateway 與 Provider 顯示 READY 後，在該事故 Thread 使用真人 @mention。Google API 依實際服務額度執行。
