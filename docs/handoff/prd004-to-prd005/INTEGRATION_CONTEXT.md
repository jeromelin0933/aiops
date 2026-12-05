# PRD-005 Integration Context

## PM 決策與本輪基準

PM 核准 PRD-005 v1.0，G0-A PASS。2026-12-03 唯讀預檢確認 integration/prd-005 的完整 Source 為 `81d11f4b9085c7d0c28ddd80209a5d2cbcf89d26`，寫入前工作樹乾淨。技術交接中的 feature branch、remote、ahead/behind 及「未見 integration branch」均為交接當時的觀測。當輪僅授權文件與治理準備。

## 已驗證的交接證據與使用邊界

- SOURCE_LINEAGE 記錄 Target08 Historical Generation Source 為 `1b12ec679e765e72f1d73127e2ab9dec78ab2469`。Reader Source 為上述整合基準。最新讀取沒有重新生成 RCA。
- Target08 是 Real Provider Validated Evidence-only RCA，使用 Synthetic Evidence，結果 INCONCLUSIVE、NO_MATCH。隔離 Demo 的 APPLIED 僅適用於該次展示。正式 S2 Capture、SOP-backed RCA 與 Production E2E 均未驗證。
- Knowledge Index／Active ChromaDB 僅保留於指定的 PRD-004 Knowledge Host 本機環境，不得自行重建。Recorded Evidence Copy 僅供歷史讀取，Live Workflow Authority 仍由既有 Domain 持有。
- PUBLIC_INTERFACE_CATALOG 列的是 Native Python API；HTTP RCA API 與 Presentation Adapter 在基準尚未實作。Incident Store 已支援 read_only=True；A／D 全域 SQLite override 僅限獨立 one-shot reader，禁止用於 concurrent HTTP Server。
- 讀取保留 absence、integrity failure、repair-required 的差別。命令經 Domain Command／Coordinator 與 SPEC-009 Workflow Guard，維持 RCA Publication、Freshness、Provenance 的權威與關聯。
- 交接記錄最新來源在原主機一次 Public Read Smoke PASS，零 Provider calls；跨主機 NOT_EXECUTED。Target09 未啟動，歷史 Budget 23/26 不授權其餘三次。
- PRD-004 後期有 Documentation Gap。舊 SPEC 與 Source 的差異須記錄可定位之介面、版本及影響，保留既有契約，繼續不受影響的工作。涉及契約裁決交 PM。

## 來源與待決事項

交接包 aiops-handoff/prd005-integration-final-20261202，SHA256_MANIFEST.json SHA256 為 `48c042b0adfa249642d85df8af7291b0c1a66acd871c8a7a1dd0b79709bd34e0`。本輪逐檔比對全部 23 項；上述 smoke 與 Target08 結果取自交接記錄。正式 PRD 來源為同層 PRD-005_AIOps_Product_Integration_Human_Workflow_ChatOps_v1.0_Approved.md，SHA256 為 `023bd5088ac821f1622752fda60e2c258792b1890eb69955c7b883f379f4d6f7`。

| 來源檔 | 原始 SHA256 | Repo 版本 |
|---|---|---|
| PRD004_TECHNICAL_HANDOFF.md | ca7d42a47ec2edb83657f3aee473c9223cdb7cf9081ad1a21d45cd3150191abe | 原文；相對引用指原包 |
| PUBLIC_INTERFACE_CATALOG.json | 61f60cc86b23afd6c81b0786ab4733378992b671bac3cd579273d7a82b5f9aca | 原文 |
| SOURCE_LINEAGE.json | 6a4ee2141e7874485b045617c14131f5c607c01725d43a2015d8a85a00b21018 | 原文 |
| SHARED_DEMO_HOST_README.md | 433255753d3cf0ad73fe77e81aa306e23e9448e3934932f4028d039c68754bc2 | .derived.md 摘要，省略操作細節 |
| LATEST_SOURCE_READ_COMPATIBILITY.json | 8cc40f480e24d8da1b21d8f5ecd70306baa506bdc74dc37729a42969ca89637f | .derived.json 移除 actual_cli 個人路徑並重新序列化，其餘欄位保留 |

## G0-B Closure 與 Recorded Fixture

PM 接受上述兩份衍生文件及來源追溯方式，並核准共用交接包內的 `TARGET08_LATEST_PUBLIC_READ_SAMPLE.json`。Repo 副本位於 [tests/fixtures/prd005](../../../tests/fixtures/prd005/TARGET08_LATEST_PUBLIC_READ_SAMPLE.json)，與原檔位元組一致，兩者 SHA256 均為 `d87abe3d79ff8c335dd62c4be085f988488d3a6f6ca94bda9c32790cae341f95`。

- 分類為 Recorded Presentation／Adapter Fixture，供離線展示與 Adapter 驗證讀取歷史 Native Public Read 資料。展示須保留 Synthetic Evidence-only、`INCONCLUSIVE`、`NO_MATCH`、歷史 Freshness、Snapshot Lineage 與 Guidance Authority。Domain Authority 與未來 HTTP DTO 契約依既有權威及核准規格。
- 已審查 Demo IDs、Provider Profile 識別名稱、Snapshot Lineage、Token Usage、公開 Artifact 與其敘述欄位。未發現實際 Credentials、Raw Prompt、Raw Provider Response 或其他未核准敏感資料。Prompt 相關欄位僅記錄識別名稱與版本。歷史讀取記錄的 Provider calls 為 0，Token Usage 來自先前生成。
- Fixture 僅為歷史展示與離線驗證證據。`APPLIED`、`FRESH` 與 `PUBLIC_READ_PASS` 僅描述該次隔離 Demo 的紀錄。Live Workflow、正式 Publication、S2 Capture、SOP-backed RCA、Production E2E 與跨主機讀取仍須各自取得實測證據。

Agent Governance 與三份 Skills 為 G0-C 候選版本。G0-C Harness Preflight 待 PM 核准。
