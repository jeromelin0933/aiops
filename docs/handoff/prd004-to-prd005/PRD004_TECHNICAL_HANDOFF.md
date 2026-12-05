# PRD-004 → PRD-005 Final Integration Handoff

本交接直接繼承已接受 Target08 與21項 Focused PASS，不新增 Audit／Regression／Provider Execution。
PM Authority：[PRD-005｜Git Integration Baseline／實作前交接]，SHA `3c12a2320279870799b77978557880b4d1b14d394b094ce68a67778025616759`。

## 整合基準

建議完整 Feature HEAD `81d11f4b9085c7d0c28ddd80209a5d2cbcf89d26` 作為 PRD-005 baseline。Local／Tracking／以唯讀 ls-remote 取得的 Actual Remote 一致，Working Tree CLEAN；origin/develop `e9cee50ce7904fb822e8032bbe8b05a4a826cf07` 是 ancestor，0 behind／42 ahead，merge-base 同 develop。完整42筆 SHA／subject 見 FEATURE_SIDE_COMMITS_42.txt；完整 changed paths、12檔最新 Commit 與 Domain 相依 Commit 見 GIT_INTEGRATION_FACTS.json。

若 PM 選擇整合時 develop 仍為此 HEAD 的 ancestor、尚未出現其他分歧，Git 關係可 fast-forward；仍須由 PM 決定整合全部42筆的範圍及 Merge／Branch 方式。這42筆含 SPEC-017 Evaluation、Docker、Knowledge／Provider Controls 與其他歷史工作，不應當作純 UI patch。最新12檔 Commit 依賴前述 Domain 模組及歷史 Claims-first／Protected Execution 工作，不能單獨 Cherry-pick 當作完整 RCA。

現有 refs 未見 PRD-005 integration branch；未列出的遠端 Branch 狀態 NOT_ASSESSED。本輪未 Merge／Rebase／Fetch／建 Branch／Commit／Push。

## Source Lineage

Historical Generation Source：`1b12ec679e765e72f1d73127e2ab9dec78ab2469`；Reader／Integration Source：`81d11f4b9085c7d0c28ddd80209a5d2cbcf89d26`。原 TARGET08_PUBLIC_READ_SAMPLE.json byte-identical 保留，source 欄位仍是歷史生成 Source。最新讀取新增 reader_source／historical_generation_source，絕不將歷史 RCA 改稱由最新 Source 生成。

## Native Public Interfaces 與 DTO

PUBLIC_INTERFACE_CATALOG.json 逐項對最新 Source 檢查原 Catalog 全部 methods/signatures 及 DTO fields；另列 Constructors、Enums、Source Binding、absence/failure semantics。主要 ports：

| Domain | 現有 Public Read |
|---|---|
| D CandidateDStore | result、result_for_try、failure、failures_for_try；StoreRead.status 必須區分 FOUND／NOT_FOUND／UNAVAILABLE／REPAIR_REQUIRED／INVALID。 |
| A SqliteRcaStore | get_aggregate_by_incident、get_current、get_version、get_version_history、get_artifact、get_artifact_provenance、get_publication_result、get_freshness_lineage。 |
| Incident SqliteIncidentStore | get_rca_relationship、get_rca_publication_result；最新 Commit 已包含 read_only=True。 |

CurrentRcaRead 包含 coherent Current／Version／Artifact／Attempt Lineage／Publication Result；History 可能包含 COMMITTED_UNPUBLISHED，必須看 role／publication，不能全部當作已發布。A 缺失為 None／空 tuple，typed RcaDomainError 不能吞成 absence；Incident integrity error 同理。D FOUND 才讀 value，repair/unavailable 不是沒有 RCA。

Native Artifact 的 Claim Semantics、Evidence／Knowledge References、Supporting／Contradicting Evidence、Snapshot Lineage、Guidance Source 均由既有 DTO 提供。Public Read DTO、Native RCA Artifact DTO、未來 PRD-005 Presentation DTO 是不同層次。RCA HTTP API = NOT IMPLEMENTED；Presentation Adapter = NOT IMPLEMENTED。PRD-005 Read Adapter／Workflow Command Wrapper 必須調用上述 Public Interfaces，寫入／發布仍經既有 Domain Command／Coordinator，不直接寫私有 SQLite、不建立第二套 RCA Authority。這份 Reader 不提供 Live 或 Workflow Mutation。

## 唯讀使用限制

`SqliteIncidentStore(str(path), read_only=True)` 已包含於最新 Commit；僅接受既有完整 current schema，mode=ro／query_only，不 initialization／migration。預設 False 仍可能初始化或處理 schema，不可用預設建構器讀歷史 Incident。

CandidateDStore 建構本身只保存路徑；initialize() 會建檔／schema，不能呼叫。它的 Public Reads 仍使用預設 SQLite read-write connection，並非通用 readonly adapter。SqliteRcaStore 建構器會開啟 writable connection；空 Store 可初始化 schema，因此不得直接在任意歷史檔案使用預設建構器。

Portable Reader 在獨立 one-shot process 對 A／D 使用 exact-file whitelist 的 mode=ro／query_only connection override；允許 Native schema 比對用 ephemeral :memory:，不執行私有 SQL、不呼叫 initialize／migration。Incident 以原生 read_only=True 在 override 之外讀取。缺檔、錯誤 Reader Source、Reparse Path 或原 schema 需寫入時停止。這個全域 SQLite override **不得用於 concurrent HTTP server**。若 PRD-005 需要常駐服務內的唯讀 A／D adapters，屬後續產品接線，由 PM 決定最小修改；本輪不改 Repository。

## Target08 已接受成果與限制

真實 Provider Validated RCA 為 INCONCLUSIVE／NO_MATCH，Synthetic Evidence-only，非正式 S2 Capture／SOP-backed／Production E2E。隔離 Demo Publication APPLIED 不等於正式 Current RCA Publication。Sample 含完整 Current／Version／History／Artifact／Provenance／Publication／Incident Relationship，以及 D result ID／lineage／validation facts／usage，排除 raw Prompt／Provider Response。

Report SHA `f73ba676d8b6b7a8c0f6ee17a340dde06d8ea88e2eabe2612ff0e6eec5793fc4`；Validated Result `dvr_cc86b7b40fb6747b73382efd27177895f64c0032a432542fccc4b662033ba6dc`。原歷史 HTML 的 Mock 舊標籤、Canonical JSON 可讀性、MODEL_SUGGESTED 未獨立展示交由 PRD-005 新 Presentation 處理，不改歷史 HTML。

## 使用方式與驗證

SHARED_DEMO_HOST_README.md 提供 A：直接讀保存 JSON；B：Portable Native Public Read Reproduction 的完整相對路徑操作。最新 Source Compatibility Smoke 僅執行一次 Native Read，結果見 LATEST_SOURCE_READ_COMPATIBILITY.json。完整比對允許 read_at／reader_source 不同；歷史 Sample 與 Workspace bytes 保持不變。跨主機實機驗證 NOT_EXECUTED。

Native Budget 23/26 為接受的歷史狀態，本輪不查改正式 Ledger、不使用剩餘三次、不開啟 Target09。SOP-backed Live／Positive Scope／Formal Evaluation 不屬本次交接。


## 主要相依 Commit（均已是最新 HEAD 的 ancestor）

| Domain | 相依 Commit |
|---|---|
| Incident Management | `31ab643f0d94455b70f91ae62e3e987d9617c3a9` |
| Runtime Orchestration | `cd481e8a1ed6b390d51bd81a519da43914b0b786` |
| A Persistence | `082033b2003c067521c2e87aa8f2e8c232f0f4ed` |
| Evidence | `51aaad786d72980aeb77448c13aac9edcc81f6e3` |
| Knowledge | `6a18a49fe8b22b77991e385d2a3c577103d586f2` |
| D Generation | `d5a7f3e06c5475b475f954391246372cf4a678ff` |
| E Integration / Publication / Recovery | `ef303f7110e47dc5195024ebba756c5c5fd9dbac` |

Feature-side 的直接整合里程碑：`bfe0a36a93c6e78419061f5a02b19985c14ba6c5`（Knowledge／Evidence query mapping）、
`bb99ae92c6805b7322de19089ae05e967b026cc7`（Protected composition）、
`aef4bcb210dd23b7b8b80b561cde9aa1aae602b5`（版本化 Wire／External Isolation）、
`bad753c6e14117f2ddb92eae342f3e1fdd82db97`（Grounding Diagnostics）、
`1b12ec679e765e72f1d73127e2ab9dec78ab2469`（Claims-first／Target08）、
`81d11f4b9085c7d0c28ddd80209a5d2cbcf89d26`（SOP offline／Incident readonly）。
此表是閱讀與整合定位，不是可獨立 Cherry-pick 清單；中間相依及安全接線仍須完整保留。
