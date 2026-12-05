# Human-governed Autonomous Agent Development

本文件適用於 PRD-005 的工程協作與交付。產品權威依核准 PRD／SPEC 分工，PRD-004 與 SPEC-012～017 仍持有既有 RCA／Evidence／Knowledge 領域權威，Incident Workflow 仍依 SPEC-008／009 的既有契約。

人類核准產品與工程契約、環境與外部操作，負責功能接受及 Git 整合決策。每位組員建議使用一個 Main Agent，負責選擇工具、規劃、實作、測試、Review、修正、整理驗證證據及核准後交付。一般測試失敗由 Agent 在範圍內自行追查、修正與重驗。

| 模式 | 可執行工作 | 權限邊界 |
|---|---|---|
| Research | 唯讀盤點 Source、文件與既有工具，記錄差異 | 寫入交付物依當輪明示範圍；不啟動 Runtime |
| Implementation | 依核准 SPEC、Goal 與驗收條件，在指定 Worktree 寫碼及執行授權測試 | 新相依、環境變動及外部副作用須有對應授權 |
| Delivery | 核對 HEAD、Diff 與證據，按人類授權執行指定 Git 操作 | Push 與 PR 依授權目的地；Merge 獨立核准 |

Main Agent 可依任務權限委派唯讀研究、審查或獨立檔案工作，先指定輸入、檔案所有權及回報目標，避免並行編輯同檔。Main Agent 整合並驗證成果。AGENTS.md、Skills 與 Prompt 提供作業指引；強制隔離依靠 Sandbox、實際憑證及存取控制。

基準不符或發現非預期變更，先保存觀測並停止受影響操作。契約差異記錄 SPEC 條文、Source 位置、影響與待裁決問題。回報時附已完成項目、失敗證據及最小解阻需求。只有 PM 能變更驗收條件。
