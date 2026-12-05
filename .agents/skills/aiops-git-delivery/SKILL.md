---
name: aiops-git-delivery
description: 驗證後依明確人類授權交付指定 Git Diff、分支及目的地。
---

# git-delivery

核對核准 Branch／Worktree／Baseline 及當前 HEAD，保存核准 Diff（包括新增檔案內容）與驗證證據。變更內容或 HEAD 偏離核准範圍時停止交付並重新核對。

僅依明確人類授權逐項 Stage 指定路徑、核對 staged diff、Commit、Push 至指定 remote/ref、建立 PR。對照遠端 SHA 與本機 commit，回報 SHA、PR 與未完成步驟。Merge 須獨立 PM 授權。

禁止 Force Push、破壞性 Reset、無差別 Clean、覆寫他人成果、未授權刪除 Branch／Worktree。回滾依授權使用已知良好 Checkpoint、修復 Commit 或受控 Revert。Provider Budget、外部 API 副作用及 Runtime 資料庫狀態須分別處理。
