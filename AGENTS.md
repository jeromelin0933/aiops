# PRD-005 開發入口

依當輪 PM 授權，先讀 [核准 PRD](docs/prd/PRD-005_AIOps_Product_Integration_Human_Workflow_ChatOps.md)、對應的[核准 SPEC](docs/spec) 與 Goal，再查 [Integration Context](docs/handoff/prd004-to-prd005/INTEGRATION_CONTEXT.md)、基準 Source 及[治理分工](docs/governance/PRD005_AGENT_GOVERNANCE.md)。治理文件與 Skills 不得改寫產品契約。

P5-G1 採 PoC Demo-First。以通過核准驗收所需的最小實作為限，嚴禁 Scope Creep。保護 Domain Authority、SPEC-009 Workflow Guard、RCA Publication／Freshness／Provenance。舊 SPEC 與 Source 不符時記錄差異，繼續不受影響的工作；禁止自行裁決契約或重構核心。

Existing Environment First。先盤點既有工具與相依。Main Agent 在授權內自主規劃、實作、測試、修正及驗證；需要時依任務權限委派少量 Subagents，分開寫入範圍。基準或完整性不符、權限不足、契約衝突真正阻塞時停止受影響操作並回報。Git Delivery 須人類明確授權，Merge 另需 PM 核准。據實標示 fixture、offline、未執行及實測範圍，禁止冒稱正式 PASS。

## Skill Routing

| 階段 | 使用的專案 Skill |
|---|---|
| Implementation | [aiops-implementation](.agents/skills/aiops-implementation/SKILL.md) |
| Verification／Review | [aiops-verification](.agents/skills/aiops-verification/SKILL.md) |
| Git Delivery | [aiops-git-delivery](.agents/skills/aiops-git-delivery/SKILL.md) |

依當輪 PM 授權使用對應 Skill。從 Session 的 Skills 清單確認 Discovery；若清單未列出，可依上表手動讀取並標明讀取方式。此路由與治理文件適用於 PRD-005 工作，PRD-004 及 SPEC-012～017 仍持有既有 RCA／Evidence／Knowledge 領域權威。
