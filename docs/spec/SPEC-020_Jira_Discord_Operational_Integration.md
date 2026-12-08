# SPEC-020 — Jira & Discord Operational Integration

**v1.0 — Approved / Implementation Pending**　Owner：Tako

PM 核准日期 2026-12-08。共同契約 Base 為 75ec4175d306e4786172eac2397dd71ba9967bf9。本次精確化涵蓋模型呼叫上限、自動投遞額度及 Discord 提前交接與發送邊界。

工程目的為讓工程師由 Jira 一次進入 Dashboard 處理 Incident，協作者在同一 Discord Thread 取得進度與結案摘要。依 PRD-005 P5-F06／07／11／12、SPEC-008／009／011 及 SPEC-018。正式狀態一律由 Product Service 讀取。

## D1 · Runtime 與觀測

PM 在既有 Runtime 注入 ProductService、小型 Adapter Worker 與唯一 Discord Client。Worker 受控輪詢 list_incidents(active/history)，按 Incident 去重，啟動時亦掃 CLOSED，再讀 read_incident／read_rca。列表僅供發現，依正式 Timeline、當前狀態、attempt_id／phase、publication operation／APPLIED Current 決定投遞。錯過 GENERATING 而無可確認事實時，只發可確認的進度。刷新失敗保留 Last-Known-Good、freshness 與版本。每個 Incident／target 序列化投遞，派送前重讀最新 projection，舊 pending 狀態更新由最新投影取代，已完成的 closing 不回退。外部網路與 LLM 等待均離開 Domain transaction、資料庫鎖及主事件迴圈。Mapping 讀 Port 只查 Adapter Store，避免 Product Detail 回讀自身。

## D2 · Jira 工作追蹤

Worker 接單前依 health 的 data_mode 驗證目的地。LIVE_PRODUCT 使用獲授權正式配置；DEVELOPMENT_TEST 使用替身或獨立獲授權測試目的地；RECORDED_OFFLINE 停用外送。無法確認模式時保留義務，避免啟動補掃將歷史資料送入正式 Project／Server。

每 Incident 建立一張主要 Ticket，附穩定 Incident ID、Domain assignee／reviewer、正式狀態、已確認 RCA 摘要／Version、可點擊的 Dashboard 詳情連結。以配置的 localhost Base URL 加 019 已確認的詳情路徑及編碼後 ID，於富裕電腦點開同一 Incident。OPEN／ASSIGNED → To Do，IN_PROGRESS → In Progress，AWAITING_REVIEW → Waiting for Review，CLOSED → Done。以實際 Project workflow 查證 status／transition IDs 及可執行 transition。未指派狀態如實呈現，後續依當前 Domain assignee 映射 Jira account ID，reviewer 保留於描述；Jira 操作不回寫正式 Workflow。

四個 Domain Profiles 由本機表對應四位成員，PM 對應一般 Engineer，其餘由團隊配置。採單一 Jira Assignee 只能保留描述中的 Domain 身分，不能證明真正 Assignee 同步。如因權限／時間需要降級，請 PM 裁定 P5-F06／AC 適用範圍並標明未驗項目。

## D3 · Discord Client 與 021 接線

在專題 Server 指定頻道發 Created notification，建立每 Incident 唯一主 Thread，於原 Thread 發送可證實的 generating、published 及 initial／refresh FAILED 更新；以已確認的 attempt ID、kind、phase 去重失敗通知，帶來源、維持合法舊 Current 並標示 freshness。正式 CLOSED 才依序發 Closing Summary、Lock／Archive，保留 Thread。分步保存結果，部分完成從已確認步驟續行。Jira Done 同樣依正式 CLOSED。

僅接受指定 Server 已映射 Thread 內人類標記 Bot 的非空問題，忽略 Bot 自己／其他 Bot 與無關訊息。以 DiscordThreadScope.resolve_thread_incident(server_id, thread_id) 解析 Incident，查正式 lifecycle，拒絕 CLOSED、Locked、Archived 或無法確認。以 message ID 作 request_id，傳 ChatOpsRequest 給注入的同步 ChatOpsHandler.answer(request)。由有界背景工作執行同步呼叫，事件迴圈持續收件。回覆前重新查 scope、Thread 旗標及 Incident，核對 request_id、incident_id、thread_id，僅在全數一致且允許發送時由 020 投遞。Failure 只可送安全且真實的失敗提示，仍須通過相同 guard。重複訊息以 request_id 對帳。同 Thread 的 Reply Dispatch、Closing Summary、Lock／Archive 由 020 在本機序列化，等候 Handler 時不占用發送序列。取得發送順序後才做最後的 scope、identity 與 authoritative lifecycle 核對。這項責任不引入跨系統交易或 Domain Authority。

## D4／D5 · 持久義務、對帳及恢復

獨立 SQLite 保存唯一 (incident_id,target) 主 mapping、Discord (server_id,thread_id) 反查唯一性及 delivery 義務。delivery_id 跨重啟穩定，以 Incident、target、動作與已確認來源 identity 去重，例如建立用 Incident、發布用 publication operation、回覆用 request_id。先持久記錄義務及投遞中標記，再呼叫服務，之後記錄外部 ID、版本依據、狀態、安全錯誤、次數與下次可試時間。建立成功時同一 Adapter 本地交易確認 mapping 與 delivery，不碰核心 private tables／external_refs。

實作 ExternalDelivery（含 ExternalMappingReads）：read_mapping(incident_id,target)、read_delivery(incident_id,target) 回最新提交的 DeliveryState、reconcile_delivery(incident_id,target,delivery_id) 核對指定義務。均用凍結 Result／MappingReference／DeliveryState；confirmed absence 才 NOT_FOUND。已知失敗為 FAILED，保留來源與 retry disposition。timeout、回應遺失或 crash 留下未確認的投遞中標記，重啟視為 OUTCOME_UNKNOWN。以固定 Project／Server、持久 Incident 標記、已知 message／issue／thread identity 與操作紀錄對帳。唯一且可驗證的匹配才採認；多重匹配或無法證明 absence 保留 unknown 並報 repair，一次搜尋落空不足以再次建立。適用每個外部副作用，含初始通知、建 Thread 與回覆。單一 delivery obligation 每輪自動投遞最多三次，包含初次操作。僅可重送已確認可安全重試的失敗，退避遵從服務 retry-after。Unknown outcome 須先 reconciliation，剩餘額度不授權重送。跨重啟持久保存次數與結果，重掃或重新排程不得重置耗盡額度。耗盡後保留可查失敗與受控補送，只能明確啟動新一輪並記錄依據。外部故障不影響正式 Incident、RCA、Resolution 與 Closure。

對外 DeliveryState.status 僅有 PENDING、DELIVERED、FAILED、OUTCOME_UNKNOWN；內部投遞中標記及 repair 原因不新增 wire enum。read_delivery 回最近提交的狀態，即使 mapping 尚未建立也可回 FOUND 的 FAILED／OUTCOME_UNKNOWN。read_mapping 對已確認缺席回 NOT_FOUND，Store 不可讀與矛盾資料分別回 UNAVAILABLE、INTEGRITY_FAILURE。Thread scope 的反向查詢必須匹配 server_id 與 thread_id，失敗時不派送。

## D6 · Human Setup

Tako 提供本機唯讀查核方式，依 incident_id、target、delivery_id 查看 Adapter Store 個別投遞結果與安全錯誤；查核歷史結果不呼叫具有補送副作用的 reconcile_delivery。

Tako 建立共用 Jira Project、Discord Server、Bot Application，邀請四位成員。只收必要邀請資訊／account ID。Backend 使用一組獲授權的 Jira 憑證；Bot Token 隨 Application，由獲授權者在 Host 本機配置。其餘成員只用自己的 Human Account。富裕預先登入，展示時切換 Dashboard Domain Profile 即可。

設定模板（均為占位）：JIRA_BASE_URL=<site>、JIRA_PROJECT_KEY=<project>、JIRA_SERVICE_ID=<service-account>、JIRA_API_TOKEN=<local-secret>、DISCORD_BOT_TOKEN=<local-secret>、DISCORD_SERVER_ID=<server>、DISCORD_CHANNEL_ID=<channel>、DASHBOARD_BASE_URL=<localhost-url>、ADAPTER_DB_PATH=<durable-local-path>。本機配置另列 Profile/account ID、issue type、status/transition IDs 與 Dashboard 路徑。Jira 後端需可瀏覽、建立、編輯、指派及轉換工單；Bot 需可讀指定頻道及合法 mention、讀歷史、發訊、建立／管理 Thread 與於 Thread 發訊。僅授必要 intents／權限。Owner 驗證 Project、可指派帳號及 transitions、Server/channel 與 Bot 身分；記錄成功或具名缺項，不輸出秘密。移植先停止原正式 Client／Worker，移交一致的 Adapter DB 與本機授權設定，再於 Host 對帳啟動，避免雙重投遞。

## 實作順序與 Acceptance Criteria

| AC | 可觀察結果及證據 |
|---|---|
| 020-A · AC-005-02/10 | isolated SQLite 驗證 duplicate、timeout、restart；實機用同一正式 Incident 查到唯一 Jira／Thread mapping 與外部 IDs。 |
| 020-B · AC-005-03/04/06 | fixture 驗投影順序、忽略舊工作及未觀測 phase；live 核對 Jira assignee/status、RCA 版本、Discord 同 Thread 的發布、initial／refresh 失敗通知與來源、Host 可達 deep link。合法未過 Review 維持 Waiting for Review。 |
| 020-C · AC-005-05/10 | CLOSED 後 Jira Done、同 Thread 摘要與 lock/archive 各可追溯；可控中斷後先對帳再補送，Domain receipt 與 Current 仍可讀。 |
| 020-D · AC-005-09/11 | 測試替身驗錯 thread、重複 message 與生成期間結案；實機核對合法回覆在原 Thread，關閉／鎖定後抑制發送。 |
| 020-E · AC-005-11 | Final Host 單次登入／設定，PM 以合法 Native Workflow 實走操作並對照 Jira／Discord、Product 與持久紀錄。 |

先做 Discord Minimal Client Handoff（目標 12/9）：測試 Thread 真實收送、可注入 Fake ChatOpsHandler、合法 mention、正確回覆與基本 guard，交 Commit SHA、啟停設定及接線說明。12/9～10 與夜羽 Handler 首接，只使用 PM 核准版本／整合方式。可與 Jira 工作並行，Fake 通過只記 fixture 證據。接續 SQLite 義務／recovery、Jira 同步與 Host 驗證。Owner 路徑為 src/operational_integration/、tests/operational_integration/、configs/operational_integration/，建議分支 feature/spec-020-jira-discord-integration。

Live Discord Transport Validation 使用真實 Bot、受控測試 Thread、合法 mention、注入 Handler 與實際收送。可注入 Fake Handler 及 ProductReads 替身，並另記其契約驗證；此階段可先於完整 Jira、正式 Mapping Recovery 與 018-B。正式 ChatOps Integration 驗證 020 Client 與 021 Handler 的實際接線。Final Demo Host E2E 另於指定主機驗證正式產品流程。12/9 與 12/9～10 分別是提前交接和首次接線目標，實際日期依組員開工與服務權限確認。

## Implementation Handoff 與 Final Host

PM 工作包附兩份 Approved SPEC、含兩份文件的共同 integration SHA、Human Startup Guide、個別 Initial Implementation Prompt、分支及下述檔案權責。契約來源為 [SPEC-018 v1.0](SPEC-018_Product_API_Human_Workflow.md)、[Python DTO／Protocols](../../src/product_contracts.py) 與[合成範例](../../tests/fixtures/prd005/SPEC018_CONTRACT_EXAMPLES.json)。本輪文件依據的 75ec4175d306e4786172eac2397dd71ba9967bf9 僅含已凍結共同契約。

組員取得核准 SHA、建立個人分支、開啟 Codex 並貼 PM Prompt。Agent 核對乾淨工作樹、SHA、SPEC、配置欄位、現有 Python／相依、三份專案 Skills 及本輪外部操作授權。Preflight READY 後產出具體 /goal，由組員在同 Session 下一回合啟動 Native Goal。Agent 依 aiops-implementation 自主實作與修正，以 aiops-verification 逐項記錄 AC，委派獨立唯讀 Reviewer，處理有效 findings。

Level 1 Autonomous 涵蓋契約內實作、測試及 bug fix。Level 2 Report Only 記錄非阻塞差異、局部取捨、已解問題與 deferred P1。Level 3 PM Decision Required 遇 P0／AC、跨 SPEC、權威、重大相依、服務授權或實質阻塞時停止受影響工作，提出問題、Source／契約證據、影響、方案取捨、建議、仍可繼續項目與 Freeze 影響。

Delivery Report 記錄 Base／Delivery SHA、範圍、AC 證據、fixture／offline／live／E2E 實測與未驗證項目、Reviewer 修正、PM 決策、Host Human Setup 與時程風險。完成後等待人類授權，再依 aiops-git-delivery 交付自己的 feature branch。共用 requirements、配置、Runtime composition、product_contracts.py 與 integration/prd-005 由 PM 持有。跨分支整合與 Merge 須 PM 核准，禁止推送他人分支、force push 或破壞性 reset。

兩位 Owner 各附最小相依清單、遮蔽秘密的 readiness、停止／重啟方式及經驗證的最短啟動指令。富裕於 PRD-004 Knowledge Host 預先登入 Jira／Discord、完成本機設定，保留既有 Runtime、Python 與 Active ChromaDB。PM 整合單一啟動入口，先完成 Domain readiness，再接通 Handler、Client 與 Worker；停機先停收新工作、保存投遞狀態再關閉 Runtime。驗收前記錄實際命令與配置位置，展示中沿用同一 Session。12/14 為展示凍結目標，12/17 兩組評審各約五分鐘，使用兩筆獨立合法 Incident。校園網路中斷可切手機熱點；離線正式資料與備援影片標示讀取／錄製時間及模式。實機外部操作、fixture 及錄影分別記錄。
