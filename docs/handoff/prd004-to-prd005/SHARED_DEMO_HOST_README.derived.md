# Shared Demo Host 閱讀摘要（衍生版）

原指南針對完整交接包。展示層可讀取經核准的 Recorded JSON，保留 Synthetic Evidence-only、NO_MATCH、INCONCLUSIVE、Freshness、Snapshot IDs 與 Guidance Authority。讀取保存的 JSON 無需 Provider 或 Store。

重現 Native Read 則需要完整 Reader Source、相容 Python 與交接包列出的五個 recorded files。歷史 smoke 使用 Python 3.10.11；requirements 未完整鎖版。執行與資料使用依各輪授權。原指南內的檔案清單、主機名稱、含控制字元的示例路徑及命令均省略。跨主機尚未驗證。
