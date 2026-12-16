"""Present the approved Target08 artifact through a Taiwanese Chinese reading view."""

from datetime import datetime, timedelta, timezone
from html import escape
import json
from pathlib import Path
import re

SOURCE = Path(__file__).resolve().parents[2]
ASSETS = SOURCE / "src/dashboard/assets"
FIXTURE = SOURCE / "tests/fixtures/prd005/TARGET08_LATEST_PUBLIC_READ_SAMPLE.json"
REPORT_ROUTE = "/plan-b/rca-example"
TAIPEI = timezone(timedelta(hours=8))

STYLE = """
.report{max-width:76rem}
.report p{margin:.55rem 0}
.report section{overflow:visible}
.report .summary-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:.85rem}
.report .status-card,.report .hypothesis{border:1px solid var(--line);border-radius:.6rem;background:#f7f9fc;padding:.9rem 1rem;min-width:0}
.report .status-card strong{display:block;font-size:1.2rem;margin-top:.2rem}
.report .muted{color:var(--muted)}
.report table{width:100%;border-collapse:collapse;table-layout:fixed}
.report th,.report td{text-align:left;padding:.65rem .7rem;border-bottom:1px solid var(--line);overflow-wrap:anywhere;vertical-align:top}
.report th:first-child{width:18%}
.report th:nth-child(2){width:22%}
.report h3{margin:.3rem 0 .55rem}
.report ul{padding-left:1.3rem}
.report details summary{cursor:pointer;font-weight:700}
.report pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--canvas);padding:1rem;border-radius:.4rem}
.report .source-id{overflow-wrap:anywhere}
@media(max-width:650px){.report .summary-grid{grid-template-columns:1fr}.report th,.report td{padding:.45rem .3rem}}
"""


def local_time(value):
    return datetime.fromisoformat(value).astimezone(TAIPEI).strftime("%Y-%m-%d %H:%M:%S")


def report_html():
    report = json.loads(FIXTURE.read_bytes())
    artifact = report["artifact"]
    event, log = map(json.loads, artifact["summary"].split("; ", 1))
    severity_event = json.loads(artifact["severity_assessment"])
    selectors = dict(event["selector_values"])
    duration = re.fullmatch(r"Synthetic observed request duration (\d+) ms; no causal attribution", log["message"])
    if not duration or event != severity_event:
        raise ValueError("Target08 evidence does not match the reading view")
    milliseconds = int(duration[1])
    severity = {"HIGH": "高"}[severity_event["severity"]]
    service = escape({"api-gateway": "API Gateway"}[selectors["service_name"]])
    downstream = escape(selectors["downstream_service"])
    trace = escape(selectors["trace_id"])
    hypothesis, = artifact["hypotheses"]
    action, = artifact["remediation_actions"]
    if (artifact["diagnostic_conclusion"] != "INCONCLUSIVE" or hypothesis["evidential_support"] != "LOW"
            or hypothesis["supporting_evidence_ids"] != ["e1", "e2"]
            or hypothesis["contradicting_evidence_ids"] or action["source"] != "MODEL_SUGGESTED"
            or artifact["prevention_actions"] or not artifact["knowledge_gap"]
            or not report["classification"].endswith("_NO_MATCH")):
        raise ValueError("Target08 analytical facts do not match the reading view")
    original = escape(json.dumps(report, ensure_ascii=False, indent=2))
    provider = report["provenance"]["generation"]
    css = (ASSETS / "dashboard.css").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="zh-Hant-TW"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RCA 根因分析報告</title><style>{css}{STYLE}</style></head>
<body><header><span class="brand">AIOps 事故處理</span><span>根因分析</span></header>
<main class="report">
<h1>RCA 根因分析報告</h1>
<section aria-labelledby="overview"><h2 id="overview">事故概覽</h2>
<p><strong>{service} 跨服務請求異常</strong> <span class="muted">｜事件偵測時間 {local_time(event["detected_at"])}（臺灣時間）</span></p>
<div class="summary-grid">
  <div class="status-card"><span class="muted">嚴重度</span><strong>{severity}</strong></div>
  <div class="status-card"><span class="muted">根因判斷</span><strong>根因尚待確認</strong></div>
  <div class="status-card"><span class="muted">知識匹配</span><strong>未匹配適用 SOP</strong></div>
</div></section>
<section aria-labelledby="summary"><h2 id="summary">事故摘要</h2>
<p>事件偵測記錄將 {service} 的跨服務故障標為高嚴重度，事件指向下游依賴 {downstream}。同份證據中有一筆合成日誌，記錄請求耗時 <strong>{milliseconds:,} 毫秒</strong>。</p>
<p>現有資料支持進一步調查效能下降或資源競爭，仍缺少可判定原因的指標與深入的分散式追蹤。</p></section>
<section aria-labelledby="evidence"><h2 id="evidence">關鍵觀測證據</h2>
<table><thead><tr><th scope="col">證據</th><th scope="col">臺灣時間</th><th scope="col">觀測內容</th></tr></thead><tbody>
<tr id="e1"><td>e1 · 異常事件</td><td>{local_time(event["detected_at"])}</td><td>日誌事件偵測記錄跨服務故障。服務為 {service}，下游為 {downstream}，追蹤識別碼為 <code>{trace}</code>。</td></tr>
<tr id="e2"><td>e2 · Loki 日誌</td><td>{local_time(log["observed_at"])}</td><td>單筆合成日誌記錄請求耗時 {milliseconds:,} 毫秒。日誌未提供因果歸屬。</td></tr>
</tbody></table></section>
<section aria-labelledby="hypotheses"><h2 id="hypotheses">可能根因</h2>
<article class="hypothesis"><h3>假設 1 · 效能下降或資源競爭</h3>
<p><strong>證據支持程度低</strong></p>
<p>{service} 請求耗時 {milliseconds:,} 毫秒，且依賴下游 {downstream}。這些線索顯示可能存在效能下降或資源競爭。缺少指標，因此根因尚待確認。</p>
<p>支持證據 <a href="#e1">e1 異常事件</a>、<a href="#e2">e2 Loki 日誌</a>。原報告未列出反證。</p></article></section>
<section aria-labelledby="actions"><h2 id="actions">建議處置與預防措施</h2>
<h3>AI 分析建議</h3><ul><li>調查下游 {downstream} 的連線池、查詢執行時間與資源使用情形，以釐清高延遲原因。</li></ul>
<h3>預防措施</h3><p>原報告未提供預防措施。</p></section>
<section aria-labelledby="knowledge"><h2 id="knowledge">SOP 與知識缺口</h2>
<p><strong>未匹配適用 SOP</strong>。處置清單來自 AI 分析建議，本案例沒有適用的正式 SOP 引用。</p>
<h3>分析限制</h3><p>證據僅有一筆日誌與一筆跨服務故障事件，缺少完整指標及深入的分散式追蹤細節。</p></section>
<section aria-label="技術資訊與追溯"><details><summary>技術資訊與追溯</summary>
<dl class="source-id">
<dt>來源事故識別碼</dt><dd>{escape(report["aggregate"]["incident_id"])}</dd>
<dt>事件識別碼</dt><dd>{escape(event["event_id"])}</dd>
<dt>原始分類</dt><dd>{escape(report["classification"])} · INCONCLUSIVE · NO_MATCH</dd>
<dt>證據性質</dt><dd>來源案例採用合成證據。下列識別碼與來源記錄屬於該案例。</dd>
<dt>來源紀錄時間（UTC）</dt><dd>{escape(report["publication"]["recorded_at"])}</dd>
<dt>來源讀取時間（UTC）</dt><dd>{escape(report["read_at"])}</dd>
<dt>證據快照識別碼</dt><dd>{escape(report["provenance"]["evidence_snapshot_id"])}</dd>
<dt>RCA 版本識別碼</dt><dd>{escape(report["version"]["version_id"])}</dd>
</dl><h3>生成來源（Provider／Model）</h3><pre>{escape(json.dumps(provider, ensure_ascii=False, indent=2))}</pre>
<h3>發布紀錄</h3><pre>{escape(json.dumps(report["publication"], ensure_ascii=False, indent=2))}</pre>
<h3>原始 JSON 與完整英文分析</h3><pre>{original}</pre>
</details></section></main></body></html>"""


def render(output: Path):
    output.write_text(report_html(), encoding="utf-8")


def attach_dashboard_example():
    """Install a presentation-only asset adapter inside the Plan B process."""
    import product_api.http as http

    original = http.dashboard_content
    marker = '  const result = await api(base + "/rca");\n  if (current !== generation) return;\n  if (result.status !== "FOUND") {\n    panel.append(errorText(result));\n  }'
    replacement = '''  const reportLink = link("/plan-b/rca-example", "查看 RCA 分析報告");
  reportLink.className = "plan-b-report-action";
  panel.append(reportLink);
  const result = await api(base + "/rca");
  if (current !== generation) return;
  if (result.error?.code === "RCA_SOURCE_UNAVAILABLE") {
    panel.append(technicalDetails("技術資訊", result, [
        ["目前事故的 RCA 狀態", result.status],
        ["來源", result.error.source],
        ["來源代碼", result.error.code],
        ["說明", result.error.message],
      ]));
    return;
  } else if (result.status !== "FOUND") {
    panel.append(errorText(result));
  }'''
    script = (ASSETS / "dashboard.js").read_text(encoding="utf-8")
    mode_badge = '  health.className = ready ? "muted" : "failure";'
    if script.count(marker) != 1 or script.count(mode_badge) != 1:
        raise ValueError("Plan B RCA panel requires the fixed Dashboard asset")
    adapted = script.replace(marker, replacement).replace(
        mode_badge, mode_badge + '\n  health.hidden = ready && mode === "DEVELOPMENT_TEST";'
    ).encode()
    stylesheet = (ASSETS / "dashboard.css").read_bytes() + b"""
.plan-b-report-action{display:inline-block;padding:.45rem .7rem;border:1px solid var(--action);
border-radius:.35rem;background:var(--action);color:#fff;text-decoration:none}
.plan-b-report-action:hover{box-shadow:0 0 0 1px var(--action)}
"""
    report = report_html().encode()

    def content(path, query):
        if not query and path == ["plan-b", "rca-example"]:
            return "text/html; charset=utf-8", report
        if not query and path == ["dashboard-assets", "dashboard.js"]:
            return "text/javascript; charset=utf-8", adapted
        if not query and path == ["dashboard-assets", "dashboard.css"]:
            return "text/css; charset=utf-8", stylesheet
        return original(path, query)

    http.dashboard_content = content
