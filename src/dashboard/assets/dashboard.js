"use strict";

const workspace = document.querySelector("#workspace");
const health = document.querySelector("#health");
const profile = document.querySelector("#profile");
const profileKey = "aiops.dashboard.profile";
let generation = 0;
const journal = new Map();
const busy = new Set();

function element(tag, value) {
  const node = document.createElement(tag);
  if (value != null) node.textContent = value;
  return node;
}

function link(path, label) {
  const node = element("a", label);
  node.href = path;
  return node;
}

function section(title) {
  const node = element("section");
  node.append(element("h2", title));
  return node;
}

async function api(path, body) {
  try {
    const options = body === undefined ? {} : {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body),
    };
    const response = await fetch(path, {...options, cache: "no-store"});
    const result = await response.json();
    if (response.ok !== (result.status === "FOUND")) throw new Error("Invalid result");
    return result;
  } catch {
    return {status: "UNAVAILABLE", value: null, error: {message: "無法確認 API 結果"}};
  }
}

function errorText(result) {
  const node = element("p", [result.status, result.error?.code, result.error?.field_path,
    result.error?.message].filter(Boolean).join(" · "));
  node.className = "failure";
  return node;
}

function table(columns, rows) {
  const node = element("table");
  const headings = node.createTHead().insertRow();
  headings.append(...columns.map(title => {
    const cell = element("th", title);
    cell.scope = "col";
    return cell;
  }));
  const body = node.createTBody();
  for (const row of rows) {
    const line = body.insertRow();
    for (const value of row) {
      const cell = line.insertCell();
      cell.append(value instanceof Node ? value : String(value ?? "—"));
    }
  }
  return node;
}

const incidentUrl = id => `/incidents/${encodeURIComponent(id)}`;
const candidateUrl = id => `/knowledge-candidates/${encodeURIComponent(id)}`;

function badge(value) {
  const item = element("span", value);
  item.className = "badge";
  item.dataset.state = value;
  return item;
}

const taipeiTime = new Intl.DateTimeFormat("zh-TW", {timeZone: "Asia/Taipei", year: "numeric",
  month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23"});

function timeLabel(value) {
  if (!value) return null;
  const date = new Date(value);
  if (!Number.isFinite(date.getTime())) return value;
  const time = element("time", taipeiTime.format(date));
  time.dateTime = value;
  time.title = value;
  return time;
}

async function incidentWorkspace(root, current) {
  root.append(element("h1", "事件工作區"));
  await Promise.all([["active", "處理中"], ["history", "歷史事件"]].map(async ([view, title]) => {
    const panel = section(title);
    root.append(panel);
    const result = await api(`/api/incidents?view=${view}`);
    if (current !== generation) return;
    if (result.status !== "FOUND") {
      panel.append(errorText(result));
      return;
    }
    panel.querySelector("h2").textContent = `${title} · ${result.value.length} 筆`;
    if (result.value.length === 0) {
      panel.append(element("p", "沒有事件"));
      return;
    }
    panel.append(table(["事件 ID", "嚴重度", "狀態", "處理人", "審核人", "建立（UTC+8）", "更新（UTC+8）", "結案（UTC+8）"],
      result.value.map(row => [
        link(incidentUrl(row.incident_id), row.incident_id), badge(row.severity), badge(row.status),
        row.assignee, row.reviewer, timeLabel(row.created_at), timeLabel(row.updated_at), timeLabel(row.closed_at),
      ])));
  }));
}

function facts(panel, entries) {
  const list = element("dl");
  list.className = "facts";
  for (const [label, value] of entries) {
    const field = element("div");
    const text = element("dd");
    text.append(value instanceof Node ? value : String(value ?? "—"));
    field.append(element("dt", label), text);
    list.append(field);
  }
  panel.append(list);
}

function resolutionFacts(panel, revision) {
  facts(panel, [["Revision", revision.revision], ["提交人", revision.submitted_by],
    ["提交時間（UTC+8）", timeLabel(revision.submitted_at)], ["實際處置", revision.actual_action],
    ["處理說明", revision.resolution_note], ["SOP", badge(revision.sop_followed)],
    ["偏離原因", revision.deviation_reason], ["補充說明", revision.additional_note]]);
  panel.append(technicalDetails("Resolution 技術資料", revision, [
    ["事件 ID", revision.incident_id], ["提交紀錄 ID", revision.resolution_submission_id],
    ["Revision", revision.revision], ["原始提交時間（UTC）", revision.submitted_at],
  ]));
}

function technicalDetails(title, value, entries) {
  const details = element("details");
  details.className = "technical-details";
  details.append(element("summary", title));
  facts(details, entries);
  const raw = element("details");
  raw.className = "raw-json";
  raw.append(element("summary", "查看原始 JSON"), element("pre", JSON.stringify(value, null, 2)));
  details.append(raw);
  return details;
}

function bindingFacts(binding) {
  return [["事件 ID", binding.incident_id], ["RCA Aggregate ID", binding.aggregate_id],
    ["RCA 版本 ID", binding.version_id], ["證據快照 ID", binding.evidence_snapshot_id],
    ["證據 Revision ID", binding.evidence_revision_id], ["知識快照 ID", binding.knowledge_snapshot_id]];
}

function reviewReceiptDetails(title, receipt) {
  return technicalDetails(title, receipt, [["候選 ID", receipt.candidate_id],
    ["審核操作 ID", receipt.review_operation_id], ["決策", badge(receipt.decision)],
    ["審核人", receipt.reviewed_by], ["審核理由", receipt.review_note],
    ["原始審核時間（UTC）", receipt.reviewed_at]]);
}

function referenceDetails(title, value) {
  const details = element("details");
  details.append(element("summary", title), element("div", value));
  return details;
}

function readJournal(key) {
  if (journal.has(key)) return journal.get(key);
  try {
    return JSON.parse(sessionStorage.getItem(key)) ?? {};
  } catch {
    return {};
  }
}

function saveJournal(key, state) {
  journal.set(key, state);
  try {
    sessionStorage.setItem(key, JSON.stringify(state));
  } catch { /* Keep the operation available in this document. */ }
}

function workflowOperation(id, base) {
  return {
    key: "spec019:workflow:" + id,
    idField: "workflow_operation_id",
    lookup: async intent => {
      const operationId = intent.body.workflow_operation_id;
      const result = await api(base + "/operations/" + encodeURIComponent(operationId));
      const actions = {"start-work": "START_WORK", resolutions: "SUBMIT_RESOLUTION", "review-attempts": "REVIEW_ATTEMPT"};
      const action = actions[intent.path.split("/").pop()];
      if (result.status === "FOUND" && (result.value.incident_id !== id ||
          result.value.workflow_operation_id !== operationId || result.value.action !== action)) {
        return receiptConflict();
      }
      return result;
    },
  };
}

function receiptConflict() {
  return {status: "CONFLICT", error: {retry_disposition: "REPAIR_REQUIRED",
    message: "原回執與送出的操作不一致"}};
}

function reviewOperation(id, base) {
  return {
    key: "spec019:candidate-review:" + id,
    idField: "review_operation_id",
    lookup: async intent => {
      const result = await api(base);
      if (result.status !== "FOUND") return result;
      const receipt = result.value.review_receipt;
      if (receipt?.review_operation_id === intent.body.review_operation_id &&
          receipt.reviewed_by === intent.body.actor_profile_id && receipt.decision === intent.body.decision &&
          receipt.review_note === intent.body.review_note) {
        return {status: "FOUND", value: receipt};
      }
      if (receipt?.review_operation_id === intent.body.review_operation_id) return receiptConflict();
      return {status: "NOT_FOUND", error: {message: "尚未確認此操作的回執"}};
    },
  };
}

function requiresReconciliation(result) {
  return ["UNAVAILABLE", "INTEGRITY_FAILURE"].includes(result.status) ||
    ["SAME_OPERATION_ONLY", "REPAIR_REQUIRED"].includes(result.error?.retry_disposition);
}

async function operate(operation, intent, reconcile = false) {
  const {key} = operation;
  if (busy.has(key)) return;
  busy.add(key);
  const state = readJournal(key);
  saveJournal(key, {...state, pending: intent, error: null});
  for (const button of workspace.querySelectorAll("[data-operation]")) button.disabled = true;
  try {
    if (reconcile) {
      const result = await operation.lookup(intent);
      if (result.status === "FOUND") {
        saveJournal(key, {receipt: result.value});
      } else {
        saveJournal(key, {...state, pending: intent, checked: true, error: result,
          repair: state.repair || result.error?.retry_disposition === "REPAIR_REQUIRED"});
      }
    } else {
      const result = await api(intent.path, intent.body);
      if (result.status === "FOUND") {
        saveJournal(key, {receipt: result.value});
      } else if (requiresReconciliation(result)) {
        const found = await operation.lookup(intent);
        if (found.status === "FOUND") saveJournal(key, {receipt: found.value});
        else saveJournal(key, {...state, pending: intent, checked: true, error: result,
          repair: result.error?.retry_disposition === "REPAIR_REQUIRED" ||
            found.error?.retry_disposition === "REPAIR_REQUIRED"});
      } else {
        saveJournal(key, {receipt: state.receipt, error: result});
      }
    }
  } finally {
    busy.delete(key);
    await refresh();
  }
}

function button(label, run, disabled = false) {
  const item = element("button", label);
  item.type = "button";
  item.disabled = disabled;
  item.addEventListener("click", run);
  return item;
}

function operationPanel(panel, operation, writable) {
  const state = readJournal(operation.key);
  if (state.receipt) {
    const receipt = state.receipt;
    const outcome = receipt.resulting_status ?? receipt.decision;
    panel.append(element("h3", "已確認回執"));
    facts(panel, [["操作", receipt.action ?? "候選審核"], ["當時結果", badge(outcome)],
      ["完成時間（UTC+8）", timeLabel(receipt.completed_at ?? receipt.reviewed_at)]]);
    if (receipt.result_reference || receipt.resolution || receipt.review) {
      const result = element("details");
      result.append(element("summary", "查閱該次操作結果"));
      if (receipt.result_reference) facts(result, [["結果參照", receipt.result_reference]]);
      if (receipt.resolution) resolutionFacts(result, receipt.resolution);
      if (receipt.review) facts(result, [["審核人", receipt.review.reviewer],
        ["目標 Revision", receipt.review.resolution_revision],
        ["審核", receipt.review.review_approved ? "通過" : "未通過"],
        ["恢復驗證", receipt.review.recovery_verified ? "通過" : "未通過"],
        ["審核說明", receipt.review.review_note], ["恢復驗證說明", receipt.review.recovery_note]]);
      panel.append(result);
    }
    if (receipt.workflow_operation_id) {
      panel.append(technicalDetails("回執技術資料", receipt, [
        ["Workflow 操作 ID", receipt.workflow_operation_id], ["事件 ID", receipt.incident_id],
        ["操作", receipt.action], ["執行結果", badge(receipt.completion_result)],
        ["當時事件狀態", badge(receipt.resulting_status)], ["結果參照", receipt.result_reference],
        ["審核紀錄 ID", receipt.review?.review_attempt_id], ["原始完成時間（UTC）", receipt.completed_at],
      ]));
    } else {
      panel.append(reviewReceiptDetails("回執技術資料", receipt));
    }
  }
  if (state.error) {
    const error = errorText(state.error);
    error.setAttribute("role", "alert");
    panel.append(error);
  }
  if (!state.pending) return;
  panel.append(element("p", "操作結果未確認 · " + state.pending.body[operation.idField]));
  if (state.repair) panel.append(element("p", "REPAIR_REQUIRED · 保留操作 ID 供 PM 查證"));
  const disabled = !writable || busy.has(operation.key) || profile.value !== state.pending.body.actor_profile_id;
  if (profile.value !== state.pending.body.actor_profile_id) {
    panel.append(element("p", "切換至原操作身分 " + state.pending.body.actor_profile_id + " 以查詢回執或重送。"));
  }
  const lookup = button("查詢原回執", () => operate(operation, state.pending, true), disabled);
  const resend = button("使用原操作重送", () => operate(operation, state.pending),
    disabled || !state.checked || state.repair);
  lookup.dataset.operation = resend.dataset.operation = "";
  panel.append(lookup, resend);
}

function fields(form, label, name, options = {}) {
  const wrapper = element("label", options.required ? label + "（必填）" : label);
  const input = element(options.values ? "select" : "textarea");
  input.name = name;
  input.required = Boolean(options.required);
  if (options.values) {
    for (const value of options.values) {
      const option = element("option", {"": "請選擇", true: "通過", false: "未通過"}[value] ?? value);
      option.value = value;
      input.append(option);
    }
  }
  wrapper.append(input);
  form.append(wrapper);
  return input;
}

function addSubmit(form, label, run) {
  const submit = element("button", label);
  submit.type = "submit";
  submit.dataset.operation = "";
  form.append(submit);
  form.addEventListener("submit", event => {
    event.preventDefault();
    if (!submit.disabled) run(Object.fromEntries(new FormData(form)));
  });
}

function workflowForm(panel, id, base, detail, writable) {
  const operation = workflowOperation(id, base);
  if (!writable || busy.has(operation.key) || readJournal(operation.key).pending) return;
  const actor = profile.value;
  const engineer = actor.startsWith("engineer-") && actor === detail.assignee;
  const supervisor = actor === "supervisor" && actor === detail.reviewer;
  function send(action, payload) {
    operate(operation, {path: base + "/" + action, body: {
      workflow_operation_id: crypto.randomUUID(), actor_profile_id: actor, ...payload,
    }});
  }
  if (engineer && detail.status === "ASSIGNED") {
    const start = button("開始處理", () => send("start-work", {}));
    start.dataset.operation = "";
    panel.append(start);
  }
  if (engineer && ["IN_PROGRESS", "AWAITING_REVIEW"].includes(detail.status)) {
    const form = element("form");
    fields(form, "實際處置", "actual_action", {required: true});
    fields(form, "處理說明", "resolution_note", {required: true});
    const followed = fields(form, "是否遵循 SOP", "sop_followed", {values: ["YES", "NO", "NOT_APPLICABLE"]});
    const reason = fields(form, "偏離原因（NO 必填）", "deviation_reason");
    fields(form, "補充說明", "additional_note");
    followed.addEventListener("change", () => { reason.required = followed.value === "NO"; });
    addSubmit(form, "提交 Resolution", data => send("resolutions", {...data,
      deviation_reason: data.deviation_reason || null, additional_note: data.additional_note || null}));
    panel.append(form);
  }
  if (supervisor && detail.status === "AWAITING_REVIEW" && detail.latest_resolution) {
    const form = element("form");
    form.append(element("p", "審核 Revision " + detail.latest_resolution.revision));
    fields(form, "審核通過", "review_approved", {values: ["", "true", "false"], required: true});
    fields(form, "恢復驗證通過", "recovery_verified", {values: ["", "true", "false"], required: true});
    fields(form, "審核說明", "review_note");
    fields(form, "恢復驗證說明", "recovery_note");
    addSubmit(form, "提交審核與恢復驗證", data => send("review-attempts", {
      target_resolution_revision: detail.latest_resolution.revision,
      review_approved: data.review_approved === "true", recovery_verified: data.recovery_verified === "true",
      review_note: data.review_note || null, recovery_note: data.recovery_note || null,
    }));
    panel.append(form);
  }
  if (!panel.querySelector("form") && !(engineer && detail.status === "ASSIGNED")) {
    panel.append(element("p", "目前狀態與操作身分沒有可執行的正式處理動作"));
  }
}

async function manualProposal(panel, id, base, current) {
  const result = await api(base + "/resolution-revisions");
  if (current !== generation) return;
  if (result.status !== "FOUND") {
    panel.append(errorText(result));
    return;
  }
  const actor = profile.value;
  const revisions = result.value.filter(row => actor.startsWith("engineer-") && row.submitted_by === actor);
  if (!revisions.length) {
    panel.append(element("p", "目前身分沒有可提案的已保存 Revision"));
    return;
  }
  const key = "spec019:manual:" + id;
  const form = element("form");
  const selector = fields(form, "已保存 Revision", "resolution_revision", {
    values: revisions.map(row => String(row.revision)),
  });
  const reason = fields(form, "RCA／SOP 差異與提案理由", "reason", {required: true});
  const outcome = element("div");
  const previous = readJournal(key).pending;
  const repair = readJournal(key).repair;
  if (previous && previous.actor_profile_id !== actor) {
    panel.append(element("p", "請切換至原操作身分才能查處未確認的提案"));
    return;
  }
  if (previous) {
    selector.value = String(previous.resolution_revision);
    reason.value = previous.reason;
    selector.disabled = true;
    reason.readOnly = true;
    outcome.append(element("p", "上次提案結果未確認，可使用相同內容重送"));
  }
  addSubmit(form, previous ? "使用原提案重送" : "提出候選", async data => {
    if (busy.has(key)) return;
    busy.add(key);
    const submit = form.querySelector("button");
    submit.disabled = true;
    const intent = previous ?? {incident_id: id, resolution_revision: Number(data.resolution_revision),
      actor_profile_id: actor, reason: data.reason};
    saveJournal(key, {pending: intent});
    try {
      const response = await api("/api/knowledge-candidates", intent);
      outcome.replaceChildren();
      if (response.status === "FOUND") {
        saveJournal(key, {});
        location.assign(candidateUrl(response.value.candidate_id));
      } else {
        if (!requiresReconciliation(response)) {
          saveJournal(key, {});
          outcome.append(errorText(response));
        } else {
          saveJournal(key, {pending: intent, repair: response.error?.retry_disposition === "REPAIR_REQUIRED"});
          await refresh();
        }
      }
    } finally {
      busy.delete(key);
      submit.disabled = false;
    }
  });
  if (repair) {
    form.querySelector("button").disabled = true;
    outcome.append(element("p", "REPAIR_REQUIRED · 保留原提案供 PM 查證"));
  }
  panel.append(form, outcome);
}

async function candidatePage(root, id, current, writable, ready) {
  const base = "/api" + (id ? candidateUrl(id) : "/knowledge-candidates");
  const operation = id ? reviewOperation(id, base) : null;
  if (id) root.append(link("/knowledge-candidates", "返回候選佇列"));
  root.append(element("h1", id ? "知識改善候選詳情" : "知識改善候選"));
  if (operation) operationPanel(root, operation, writable);
  if (!ready) return;
  const result = await api(base);
  if (current !== generation) return;
  if (result.status !== "FOUND") {
    root.append(errorText(result));
    return;
  }
  if (!id) {
    const panel = section("候選佇列");
    const filter = element("select");
    filter.setAttribute("aria-label", "候選狀態");
    for (const status of ["PENDING", "APPROVED", "REJECTED"]) filter.append(element("option", status));
    const records = element("div");
    function render() {
      const rows = result.value.filter(row => row.status === filter.value);
      records.replaceChildren(rows.length ? table(["候選原因", "原提交人", "Revision", "來源", "狀態", "建立（UTC+8）"],
        rows.map(row => [link(candidateUrl(row.candidate_id), row.reason), row.submitted_by,
          row.resolution_revision, row.creation_source, badge(row.status), timeLabel(row.created_at)])) : element("p", "沒有候選"));
    }
    filter.addEventListener("change", render);
    render();
    panel.append(filter, records);
    root.append(panel);
    return;
  }
  const {resolution, audit, review_receipt, ...record} = result.value;
  const source = section("候選與來源");
  const history = section("審核與稽核");
  source.append(link(incidentUrl(record.incident_id), "查看來源事件"));
  facts(source, [["狀態", badge(record.status)], ["候選原因", record.reason],
    ["原 Revision", record.resolution_revision], ["原提交人", record.submitted_by],
    ["建立來源", record.creation_source], ["建立者", record.created_by ??
      (record.creation_source === "AUTOMATIC" ? "系統自動建立" : null)],
    ["建立時間（UTC+8）", timeLabel(record.created_at)]]);
  source.append(element("h3", "原處置紀錄"));
  if (resolution.status === "FOUND") resolutionFacts(source, resolution.value);
  else source.append(errorText(resolution), element("p", "確認原處置來源後才能提交新審核。"));
  source.append(technicalDetails("候選技術資料", record, [["候選 ID", record.candidate_id],
    ["來源事件 ID", record.incident_id], ["原提交紀錄 ID", record.resolution_submission_id],
    ["建立來源", record.creation_source], ["原始建立時間（UTC）", record.created_at],
    ["原始審核時間（UTC）", record.reviewed_at]]));
  if (!review_receipt) facts(history, [["審核人", record.reviewed_by],
    ["審核時間（UTC+8）", timeLabel(record.reviewed_at)], ["審核理由", record.review_note]]);
  history.append(element("p", "核准代表接受改善候選，SOP／KB／RAG Corpus／ChromaDB 不會自動更新。"));
  if (review_receipt) {
    history.append(element("h3", "正式審核回執"));
    facts(history, [["決策", badge(review_receipt.decision)], ["審核人", review_receipt.reviewed_by],
      ["完成時間（UTC+8）", timeLabel(review_receipt.reviewed_at)], ["審核理由", review_receipt.review_note]]);
    history.append(reviewReceiptDetails("正式審核回執技術資料", review_receipt));
  }
  const canReview = writable && record.status === "PENDING" && resolution.status === "FOUND" &&
    !busy.has(operation.key) && !readJournal(operation.key).pending;
  if (canReview && profile.value === "supervisor") {
    const form = element("form");
    fields(form, "審核結論", "decision", {values: ["", "APPROVED", "REJECTED"], required: true});
    fields(form, "審核理由", "review_note", {required: true});
    addSubmit(form, "提交候選審核", data => operate(operation, {path: base + "/review", body: {
      review_operation_id: crypto.randomUUID(), actor_profile_id: profile.value, ...data,
    }}));
    history.append(form);
  } else if (canReview) {
    history.append(element("p", "選擇 supervisor 身分以審核候選。"));
  }
  const auditDetails = technicalDetails("稽核技術資料", audit, [["紀錄筆數", audit.length]]);
  auditDetails.querySelector(".raw-json").before(table(["紀錄 ID", "動作", "原始時間（UTC）", "來源參照"],
    audit.map(row => [row.audit_id, badge(row.action), row.occurred_at, row.review_operation_id ?? row.resolution_submission_id])));
  history.append(element("h3", "Audit Timeline"), table(["時間（UTC+8）", "動作", "操作者", "結果"],
    audit.map(row => [timeLabel(row.occurred_at), row.action, row.actor ?? "系統", badge(row.resulting_status)])),
    auditDetails);
  const primary = element("div");
  primary.className = "candidate-primary";
  primary.append(source, history);
  root.append(primary);
}

function externalStatus(panel, detail) {
  for (const [key, title] of [["jira", "Jira 對應"], ["jira_delivery", "Jira 傳送"],
    ["discord", "Discord 對應"], ["discord_delivery", "Discord 傳送"]]) {
    const result = detail[key];
    panel.append(element("h3", title));
    if (result.status !== "FOUND") {
      panel.append(errorText(result));
      continue;
    }
    const data = result.value;
    const {url} = data;
    if (url) {
      try {
        const target = new URL(url);
        if (["http:", "https:"].includes(target.protocol)) {
          const anchor = link(target.href, result.value.display_id);
          anchor.rel = "noopener noreferrer";
          panel.append(anchor);
        }
      } catch { /* Invalid upstream URL remains non-actionable. */ }
    }
    if (data.status) {
      facts(panel, [["傳送狀態", badge(data.status)], ["更新時間（UTC）", data.updated_at]]);
      if (data.error) panel.append(errorText({status: data.status, error: data.error}));
    } else {
      facts(panel, [["外部識別", data.display_id]]);
    }
    panel.append(technicalDetails(title + "技術資料", data, [
      ["事件 ID", data.incident_id], ["目標系統", data.target],
      ...(data.status ? [["傳送 ID", data.delivery_id], ["狀態", badge(data.status)],
        ["原始更新時間（UTC）", data.updated_at]] : [["外部 ID", data.external_id], ["原始 URL", url]]),
    ]));
  }
}

const bindingKeys = ["incident_id", "aggregate_id", "version_id", "evidence_snapshot_id",
  "evidence_revision_id", "knowledge_snapshot_id"];

function sameBinding(left, right) {
  return Boolean(left && right && bindingKeys.every(key => typeof left[key] === "string" &&
    left[key] && left[key] === right[key]));
}

function rcaReport(panel, version) {
  panel.append(element("h3", `${version.role} · ${version.diagnostic_conclusion}`),
    element("p", version.summary));
  facts(panel, [["證據完整性", badge(version.evidence_completeness)],
    ["嚴重度評估", version.severity_assessment], ["知識缺口", version.knowledge_gap ? "有" : "無"],
    ["限制", version.limitations.join("\n") || "—"], ["Provider", version.provider_id],
    ["Model", version.model_id], ["版本", version.version_number],
    ["發布狀態", version.publication_disposition]]);
  panel.append(element("h4", "診斷假設"));
  if (version.hypotheses.length) panel.append(table(["假設", "支持程度", "支持證據", "反證"],
    version.hypotheses.map(row => [row.statement, badge(row.evidential_support),
      row.supporting_evidence_ids.join(", "), row.contradicting_evidence_ids.join(", ")])));
  else panel.append(element("p", "未提供診斷假設"));
  for (const [title, rows] of [["處置建議", version.remediation], ["預防建議", version.prevention]]) {
    panel.append(element("h4", title));
    if (rows.length) panel.append(table(["建議", "來源", "知識引用"], rows.map(row => [
      row.description, badge(row.source), row.knowledge_reference_ids.join(", "),
    ])));
    else panel.append(element("p", "未提供建議"));
  }
  const details = technicalDetails("版本、發布與綁定技術資料", version, [
    ["版本角色", version.role], ["版本序號", version.version_number], ["嘗試 ID", version.attempt_id],
    ["驗證結果 ID", version.validated_result_id], ["嘗試序號", version.try_ordinal],
    ["發布操作 ID", version.publication_operation_id], ["發布狀態", version.publication_disposition],
    ...bindingFacts(version.binding),
  ]);
  if (version.evidence_references.length) {
    details.querySelector(".raw-json").before(element("h4", "證據引用驗證資訊"),
      table(["引用 ID", "Schema 版本", "Canonical Path", "Fact Commitment"], version.evidence_references.map(ref =>
        [ref.reference_id, ref.reference_schema_version, ref.canonical_path, ref.fact_commitment])));
  }
  panel.append(details);
}

function evidenceReport(panel, result) {
  if (result.status !== "FOUND") {
    panel.append(errorText(result));
    return;
  }
  const evidence = result.value;
  facts(panel, [["擷取時間（UTC）", evidence.captured_at], ["完整性", badge(evidence.completeness)],
    ["來源政策版本", evidence.source_policy_version], ["範圍政策版本", evidence.bounds_policy_version]]);
  panel.append(table(["來源", "狀態", "觀測範圍（UTC+8）", "筆數", "來源訊息"],
    evidence.sources.map(row => {
      const bounds = element("div");
      bounds.append(timeLabel(row.window_start) ?? "—", element("br"), timeLabel(row.window_end) ?? "—");
      return [row.source, badge(row.status), bounds, row.record_count,
        row.error ? errorText({status: row.status, error: row.error}) : null];
    })));
  if (evidence.truncated) panel.append(element("p", "本次清單未包含全部 records"));
  if (evidence.items.length) panel.append(table(["觀測時間（UTC+8）", "來源", "內容", "Record"],
    evidence.items.map(row => [timeLabel(row.observed_at), row.source, row.text,
      referenceDetails("查看 ID", row.record_id)])));
  else panel.append(element("p", "本次回應未提供 Record"));
  panel.append(technicalDetails("證據來源與擷取技術資料", evidence, [
    ["事件 ID", evidence.incident_id], ["擷取操作 ID", evidence.capture_operation_id],
    ["證據快照 ID", evidence.evidence_snapshot_id], ["證據 Revision ID", evidence.evidence_revision_id],
    ["原始擷取時間（UTC）", evidence.captured_at], ["關聯事件 ID", evidence.event_ids.join("\n")],
    ["RCA 綁定", evidence.version_binding?.version_id ?? "未綁定 RCA 版本"],
    ...(evidence.version_binding ? [["RCA Aggregate ID", evidence.version_binding.aggregate_id],
      ["知識快照 ID", evidence.version_binding.knowledge_snapshot_id]] : []),
  ]));
}

function sopReport(panel, result) {
  if (result.status !== "FOUND") {
    panel.append(errorText(result));
    return;
  }
  const sop = result.value;
  panel.append(badge(sop.retrieval));
  if (sop.references.length) panel.append(table(["引用", "文件", "版本", "段落", "Chunk", "Corpus／Index／Build"],
    sop.references.map(row => [row.reference_id, row.document_id, row.document_version, row.section_id,
      row.chunk_id, [row.corpus_id, row.index_id, row.build_id].filter(Boolean).join(" · ")])));
  const details = technicalDetails("SOP 綁定與引用技術資料", sop, [
    ["檢索狀態", badge(sop.retrieval)], ["快照 Commitment", sop.snapshot_commitment],
    ...bindingFacts(sop.binding),
  ]);
  if (sop.references.length) details.querySelector(".raw-json").before(
    table(["引用 ID", "內容 Commitment", "Metadata Commitment"], sop.references.map(row =>
      [row.reference_id, row.content_commitment, row.metadata_commitment])));
  panel.append(details);
}

async function rcaPanel(panel, id, base, current) {
  const result = await api(base + "/rca");
  if (current !== generation) return;
  if (result.status !== "FOUND") {
    panel.append(errorText(result));
  }
  const overview = result.value;
  if (overview) {
    if (!overview.current && overview.attempt_status === "NONE") panel.append(element("p", "NO_RCA_YET · 尚無 RCA"));
    if (overview.current) panel.append(element("p", overview.freshness === "STALE"
      ? "STALE · 保留已確認 Current，內容可能過時" : `Current · ${overview.freshness ?? "未知"}`));
    facts(panel, [["嘗試狀態", badge(overview.attempt_status)], ["嘗試類型", overview.attempt_kind],
      ["執行階段", overview.attempt_phase]]);
    if (overview.attempt_error) panel.append(errorText({status: "Attempt", error: overview.attempt_error}));
    if (overview.pending_publication) {
      panel.append(element("p", "發布未完成 · " + overview.pending_publication.classification),
        technicalDetails("待發布版本與操作參照", overview.pending_publication, [
          ["版本 ID", overview.pending_publication.version_id],
          ["發布操作 ID", overview.pending_publication.publication_operation_id],
          ["交接狀態", badge(overview.pending_publication.classification)],
        ]));
    }
  }

  const choice = element("select");
  choice.setAttribute("aria-label", "RCA／證據版本");
  choice.className = "version-picker";
  function option(value, label) {
    const item = element("option", label);
    item.value = value;
    choice.append(item);
  }
  if (overview?.current) option("current", `Current · ${overview.current.version_id}`);
  else option("none", "選擇已確認版本");
  const versions = new Map();
  for (const version of overview?.history ?? []) {
    if (version.version_id === overview.current?.version_id) continue;
    const key = String(versions.size);
    versions.set(key, version);
    option(key, `${version.role} · ${version.version_id}`);
  }
  option("capture", "最新 Capture · 未確認為 RCA 依據");
  const content = element("div");
  panel.append(choice, content);
  let selection = 0;
  async function render() {
    const request = ++selection;
    const value = choice.value;
    const stillSelected = () => generation === current && selection === request;
    content.replaceChildren();
    if (value === "none") return;
    if (value === "capture") {
      const evidence = await api(base + "/evidence?basis=latest_capture");
      if (!stillSelected()) return;
      if (evidence.status === "FOUND" && (evidence.value.version_binding !== null || evidence.value.incident_id !== id)) {
        content.append(errorText({status: "INTEGRITY_FAILURE", error: {message: "Capture 綁定不符"}}));
      } else {
        content.append(element("h3", "最新 Capture"));
        content.append(element("p", "最新擷取資料，與 RCA 採用版本分開呈現。"));
        evidenceReport(content, evidence);
      }
      return;
    }
    const versionId = value === "current" ? overview.current.version_id : versions.get(value).version_id;
    const selected = value === "current" ? {status: "FOUND", value: overview.current}
      : await api(base + "/rca/versions/" + encodeURIComponent(versionId));
    if (!stillSelected()) return;
    if (selected.status !== "FOUND") {
      content.append(errorText(selected));
      return;
    }
    const version = selected.value;
    if (version.binding?.incident_id !== id || version.binding.version_id !== versionId || version.version_id !== versionId) {
      content.append(errorText({status: "INTEGRITY_FAILURE", error: {message: "RCA 版本綁定不符"}}));
      return;
    }
    rcaReport(content, version);
    const query = "?version_id=" + encodeURIComponent(versionId);
    const [evidence, sop] = await Promise.all([api(base + "/evidence" + query), api(base + "/sop-references" + query)]);
    if (!stillSelected()) return;
    content.append(element("h3", "採用證據"));
    if (evidence.status === "FOUND" && (!sameBinding(version.binding, evidence.value.version_binding) ||
        evidence.value.incident_id !== id || evidence.value.evidence_snapshot_id !== version.binding.evidence_snapshot_id ||
        evidence.value.evidence_revision_id !== version.binding.evidence_revision_id)) {
      content.append(errorText({status: "INTEGRITY_FAILURE", error: {message: "證據綁定不符"}}));
    } else {
      evidenceReport(content, evidence);
      if (evidence.status === "FOUND") {
        const items = evidence.value.items;
        const events = new Set(evidence.value.event_ids);
        content.append(element("h4", "RCA 證據引用"),
          table(["RCA 引用", "說明", "類型", "已驗證目標", "本次清單"], version.evidence_references.map(ref => {
          const target = ref.resolved_target;
          const included = target?.kind === "EVENT" ? events.has(target.identity)
            : target?.kind === "RECORD" && items.some(item => item.record_id === target.identity);
          return [ref.reference_id, ref.description, target?.kind, target && referenceDetails("查看 ID", target.identity),
            target ? (included ? "本次清單包含" : "本次清單未包含") : "尚未解析"];
        })));
      }
    }
    content.append(element("h3", "SOP 參照"));
    if (sop.status === "FOUND" && !sameBinding(version.binding, sop.value.binding)) {
      content.append(errorText({status: "INTEGRITY_FAILURE", error: {message: "SOP 綁定不符"}}));
    } else {
      if (sop.value?.retrieval === "NO_MATCH") content.append(element("p", "NO_MATCH · 確認無匹配"));
      if (sop.value?.retrieval === "MATCH" && sop.value.references.length === 0) {
        content.append(element("p", "MATCH · 有檢索結果，但無可確認 SOP-backed 引用"));
      }
      sopReport(content, sop);
    }
  }
  choice.addEventListener("change", render);
  await render();
}

async function incidentDetail(root, id, current, writable) {
  const title = element("h1", "事件詳情");
  const identity = element("div");
  identity.className = "incident-identity";
  root.append(link("/", "返回事件工作區"), title, identity);
  const base = "/api" + incidentUrl(id);
  const context = section("事件與處理資訊");
  const rca = section("RCA／Evidence／SOP");
  const workflow = section("正式處理");
  const actionsPanel = element("div");
  workflow.append(actionsPanel);
  const proposal = section("提出知識改善候選");
  const timeline = section("事件時間軸");
  const external = section("Jira／Discord");
  const primary = element("div");
  primary.className = "incident-primary";
  primary.append(rca, workflow);
  root.append(primary, context, timeline, external, proposal);
  const rcaTask = rcaPanel(rca, id, base, current);
  operationPanel(workflow, workflowOperation(id, base), writable);
  const result = await api(base);
  if (current !== generation) return;
  if (result.status !== "FOUND") {
    identity.append(referenceDetails("事件識別", id));
    context.append(errorText(result), element("p", "目前事件狀態未確認"));
    return rcaTask;
  }
  const detail = result.value;
  const events = detail.correlated_events;
  const anchor = events.status === "FOUND" && events.value.find(row => row.event_id === detail.anchor_event_id);
  if (anchor?.event_type) title.textContent = anchor.event_type;
  identity.append(badge(detail.status), badge(detail.severity),
    element("span", "負責人 " + (detail.assignee ?? "—")),
    element("span", "審核人 " + (detail.reviewer ?? "—")),
    referenceDetails("完整事件 ID", id));
  facts(context, [["建立時間（UTC）", detail.created_at], ["更新時間（UTC）", detail.updated_at],
    ["結案時間（UTC）", detail.closed_at], ["最近關聯（UTC）", detail.last_correlated_at]]);
  context.append(element("h3", "關聯事件"));
  if (events.status !== "FOUND") context.append(errorText(events));
  else if (!events.value.length) context.append(element("p", "沒有關聯事件"));
  else context.append(table(["事件類型", "來源", "嚴重度", "偵測時間（UTC）", "服務", "服務參照", "事件 ID"],
    events.value.map(row => [row.event_type, row.event_source, badge(row.severity), row.detected_at,
      row.service_name, [row.target_service, row.downstream_service, row.external_service].filter(Boolean).join(" · "),
      row.event_id])));
  context.append(technicalDetails("事件關聯技術資料", {event_ids: detail.event_ids,
    anchor_event_id: detail.anchor_event_id, correlated_events: events}, [
    ["錨點事件 ID", detail.anchor_event_id], ["關聯事件 ID", detail.event_ids.join("\n")],
    ["來源讀取狀態", badge(events.status)], ["最近關聯時間（UTC）", detail.last_correlated_at],
  ]));
  workflowForm(actionsPanel, id, base, detail, writable);
  if (detail.latest_resolution) {
    workflow.append(element("h3", "最新已提交 Revision"));
    resolutionFacts(workflow, detail.latest_resolution);
  } else workflow.append(element("p", "尚未提交 Resolution"));
  if (writable) manualProposal(proposal, id, base, current);
  else proposal.append(element("p", "唯讀"));
  const actions = {AUTO_ASSIGN: "自動指派", START_WORK: "開始處理", SUBMIT_RESOLUTION: "提交處置",
    REVIEW_ATTEMPT: "審核與恢復驗證"};
  if (detail.timeline.length) {
    const entries = table(["時間（UTC+8）", "來源", "動作", "效果", "操作者"],
      detail.timeline.map(row => [timeLabel(row.occurred_at), badge(row.source),
        actions[row.action] ?? row.action, row.effects.join(" · "), row.actor]));
    entries.className = "incident-timeline";
    const rows = Array.from(entries.tBodies[0].rows);
    detail.timeline.forEach((row, index) => {
      const expanded = entries.tBodies[0].insertRow(rows[index].sectionRowIndex + 1);
      const cell = expanded.insertCell();
      cell.colSpan = rows[index].cells.length;
      cell.append(technicalDetails("查看操作詳情 · " + row.action, row, [
        ["操作 ID", row.operation_id], ["來源", badge(row.source)], ["操作類型", row.action],
        ["來源序號", row.source_local_order], ["操作者", row.actor],
        ["原始發生時間（UTC）", row.occurred_at], ["事件 ID", row.event_id], ["結果參照", row.reference_id],
        ["效果", row.effects.join("\n")],
      ]));
    });
    timeline.append(entries);
  } else timeline.append(element("p", "沒有時間軸紀錄"));
  externalStatus(external, detail);
  return rcaTask;
}

async function refresh() {
  const current = ++generation;
  workspace.replaceChildren();
  health.textContent = "正在確認資料來源…";
  const result = await api("/api/health");
  if (current !== generation) return;
  const ready = result.status === "FOUND" && result.value.ready === true;
  const mode = ready ? result.value.data_mode : null;
  health.textContent = ready
    ? ({DEVELOPMENT_TEST: "DEVELOPMENT_TEST · 測試資料", RECORDED_OFFLINE: "RECORDED_OFFLINE · 唯讀錄製資料",
        LIVE_PRODUCT: "LIVE_PRODUCT · 正式 Runtime 資料"}[mode] ?? mode)
    : ["資料來源未就緒", result.status, result.error?.code].filter(Boolean).join(" · ");
  health.className = ready ? "muted" : "failure";
  const [page, encoded] = location.pathname.slice(1).split("/");
  for (const item of document.querySelectorAll("nav a")) {
    const active = item.pathname === (page === "knowledge-candidates" ? "/knowledge-candidates" : "/");
    if (active) item.setAttribute("aria-current", "page");
    else item.removeAttribute("aria-current");
  }
  const id = encoded ? decodeURIComponent(encoded) : null;
  const writable = ready && ["LIVE_PRODUCT", "DEVELOPMENT_TEST"].includes(mode);
  if (!page) {
    if (ready) await incidentWorkspace(workspace, current);
    else workspace.append(element("h1", "事件工作區"));
  } else if (page === "incidents") {
    if (ready) await incidentDetail(workspace, id, current, writable);
    else {
      workspace.append(element("h1", id), element("p", "目前事件狀態未確認"));
      operationPanel(workspace, workflowOperation(id, "/api" + incidentUrl(id)), false);
    }
  } else if (page === "knowledge-candidates") {
    await candidatePage(workspace, id, current, writable, ready);
  }
}

document.querySelector("#refresh").addEventListener("click", refresh);
function restoreProfile() {
  profile.value = "";
  try {
    const saved = sessionStorage.getItem(profileKey);
    if (saved && Array.from(profile.options).some(option => option.value === saved)) {
      profile.value = saved;
    }
  } catch { /* A blocked storage origin starts with no selected profile. */ }
}

profile.addEventListener("change", () => {
  try {
    if (profile.value) sessionStorage.setItem(profileKey, profile.value);
    else sessionStorage.removeItem(profileKey);
  } catch { /* The current document still has the explicit selection. */ }
  refresh();
});
window.addEventListener("pageshow", event => {
  if (event.persisted) {
    restoreProfile();
    refresh();
  }
});
restoreProfile();
refresh();
