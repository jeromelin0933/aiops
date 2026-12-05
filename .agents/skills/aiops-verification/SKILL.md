---
name: aiops-verification
description: 依 SPEC Acceptance Criteria 與 Definition of Done 驗證變更並審查 Diff。
---

# verification

逐項對應驗收條件、實際入口、操作結果與證據。執行必要測試及少量關鍵失敗案例；檢視完整 Diff 與受影響呼叫端。可重用官方 review-agent 或適當唯讀 Subagent，Main Agent 核實發現並負責結論。避免額外全面測試矩陣及非必要 Audit。

記錄成功、失敗、未執行與執行環境。編譯成功僅證明可編譯，fixture/offline 結果依其範圍標示。禁止隱藏失敗或刪除驗收條件。一般失敗自行修正及重驗；同一阻塞連續三次有效修正仍失敗，或達任務資源上限，回報 BLOCKED、修正嘗試、剩餘影響與所需決策。
