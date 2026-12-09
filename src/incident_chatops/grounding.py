"""Render answer facts from the scoped Product DTOs without model-authored claims."""

import re
from dataclasses import dataclass

from src import product_contracts as contract


STATUS_LABELS = {
    "OPEN": "待指派", "ASSIGNED": "已指派", "IN_PROGRESS": "處理中",
    "AWAITING_REVIEW": "待審核", "CLOSED": "已結案",
}
CONCLUSIONS = {
    "IDENTIFIED": "已辨識", "MOST_SUPPORTED": "目前最有證據支持",
    "INCONCLUSIVE": "原因尚未確定（INCONCLUSIVE）",
}
SECRET = re.compile(
    r"(?i)(?:bearer\s+[^\s,;]+|AIza[\w-]{35}|gh[pousr]_[\w]{25,}"
    r"|(?:api[_-]?key|password|token|secret)\s*[:=]\s*(?:\"[^\"]*\"|'[^']*'|[^\s,;]+))"
)


@dataclass(frozen=True)
class FactCard:
    text: str
    citation: contract.ChatOpsCitation


def build_cards(results, citations):
    grouped = []
    limits = []
    for tool in results:
        if isinstance(tool.result, contract.Failure):
            limits.append(_source_limitation(tool.result.error))
            continue
        data = tool.result.value
        tool_cards = []

        def add(text, source, version=None, snapshot=None, reference=None):
            citation = next((c for c in citations if (
                c["source"], c["version_id"], c["snapshot_id"], c["reference_id"],
            ) == (source, version, snapshot, reference)), None)
            if citation is not None:
                tool_cards.append(FactCard(text, citation))

        if tool.truncated:
            limits.append("部分來源已截斷。")
        if tool.call.name == "ReadIncident":
            status = STATUS_LABELS.get(data["status"], "狀態未確認")
            assignee = _scoped_text(data.get("assignee"), 64) or "尚未指派"
            add(f"事件狀態為{status}，目前處理人員為 {assignee}。", "INCIDENT")
            events = data["correlated_events"]
            if isinstance(events, contract.Failure):
                limits.append(_source_limitation(events.error))
            for row in data["timeline"]:
                if row["event_id"]:
                    action = _scoped_text(row["action"], 100)
                    occurred = _scoped_text(row["occurred_at"], 40)
                    add(f"事件時間軸於 {occurred} 記錄「{action}」。", "INCIDENT", reference=row["event_id"])
        elif tool.call.name == "ReadRca":
            current = data["current"]
            if data.get("attempt_error"):
                limits.append(_source_limitation(data["attempt_error"]))
            if current is None:
                limits.append("目前沒有可確認的現行 RCA 版本。")
                for entry in data["history"]:
                    if entry["role"] == "HISTORICAL":
                        number = entry["version_number"]
                        add(f"曾記錄 RCA 歷史版本 {number}。", "RCA", entry["version_id"])
            else:
                version = current["version_id"]
                freshness = "（STALE，沿用最近成功版本）" if data.get("freshness") == "STALE" else ""
                conclusion = CONCLUSIONS.get(current["diagnostic_conclusion"], "原因尚未確定")
                if freshness:
                    limits.append("RCA 為舊版資料（STALE，沿用最近成功版本）。")
                if current["diagnostic_conclusion"] == "INCONCLUSIVE":
                    limits.append("RCA 尚未確認原因（INCONCLUSIVE）。")
                summary = _scoped_text(current.get("summary"), 230)
                detail = f"來源摘要「{summary}」。" if summary else ""
                add(f"目前 RCA{freshness}：{conclusion}。{detail}", "RCA", version)
                if data.get("attempt_phase") == "FAILED":
                    limits.append("RCA 最近一次生成或刷新失敗。")
                for limitation in current.get("limitations", [])[:2]:
                    add(f"RCA 限制「{_scoped_text(limitation, 160)}」。", "RCA", version)
                for guidance in (current.get("remediation", []) + current.get("prevention", []))[:20]:
                    authority = guidance["source"]
                    if authority in ("SOP_BACKED", "MODEL_SUGGESTED"):
                        label = "RCA 記載的 SOP 支持建議" if authority == "SOP_BACKED" else "RCA 模型建議"
                        add(f"{label}（{authority}）「{_scoped_text(guidance['description'], 180)}」。",
                            "RCA", version)
        elif tool.call.name == "ReadBoundedEvidence":
            binding = data["version_binding"]
            version = binding["version_id"] if binding else None
            snapshot = data["evidence_snapshot_id"]
            capture = _scoped_text(data.get("captured_at"), 50) or "未提供時間"
            completeness = "資料缺漏（DEGRADED）" if data["completeness"] == "DEGRADED" else "資料完整"
            usage = "目前 RCA 使用的快照"
            if tool.call.latest_capture:
                usage = "這個事件最新的已完成採集快照，未確認為目前 RCA 採用的資料"
            elif tool.call.snapshot_id is not None:
                usage = "指定的採集快照，未確認為目前 RCA 採用的資料"
            elif tool.call.version_id is not None:
                usage = "指定 RCA 版本使用的快照"
            basis = f"{usage}（擷取時間 {capture}）"
            add(f"{basis}，{completeness}。", "EVIDENCE", version, snapshot)
            if data["completeness"] == "DEGRADED":
                limits.append("證據快照資料缺漏（DEGRADED）。")
            for source in data.get("sources", [])[:2]:
                if source["error"] is not None:
                    limits.append(_source_limitation(source["error"]))
                start = _scoped_text(source.get("window_start"), 40)
                end = _scoped_text(source.get("window_end"), 40)
                name = _scoped_text(source["source"], 20)
                add(f"{basis}中，{name} 的資料窗為 {start} 至 {end}。", "EVIDENCE", version, snapshot)
            for item in data["items"]:
                observed = _scoped_text(item.get("observed_at"), 45)
                content = _scoped_text(item.get("text"), 220)
                if content:
                    when = f"於 {observed} " if observed else ""
                    add(f"{basis}{when}記錄「{content}」。", "EVIDENCE", version, snapshot, item["record_id"])
        elif data["retrieval"] == "NO_MATCH":
            limits.append("本次查詢沒有符合條件的 SOP 參照。")
        elif not data["references"]:
            limits.append("已讀取知識快照，暫無可供引用的 SOP 段落。")
        else:
            binding = data["binding"]
            for entry in data["references"]:
                document = _scoped_text(entry.get("document_id"), 90)
                revision = _scoped_text(entry.get("document_version"), 50)
                section = _scoped_text(entry.get("section_id"), 80)
                if document and revision and section:
                    add(f"可查閱 SOP「{document}」版本 {revision} 的「{section}」段落。"
                        "本次僅確認參照位置。", "SOP", binding["version_id"],
                        binding["knowledge_snapshot_id"], entry["reference_id"])
        grouped.append(tool_cards)
    # Give each requested source an initial slot before adding more detail.
    cards = [group[index] for index in range(max(map(len, grouped), default=0))
             for group in grouped if index < len(group)]
    return cards, list(dict.fromkeys(limits))


def _source_limitation(error):
    source, code, retry = (_scoped_text(error.get(key), 48)
                           for key in ("source", "code", "retry_disposition"))
    return f"來源 {source} 無法完整提供資料（{code}，{retry or '無重試指示'}）。"


def _scoped_text(value, maximum):
    if not isinstance(value, str):
        return ""
    clean = " ".join(SECRET.sub("[已遮蔽]", value).replace("@", "＠").split())
    return clean if len(clean) <= maximum else clean[:maximum - 1] + "…"
