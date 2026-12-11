"use strict";

const workspace = document.querySelector("#workspace");
const health = document.querySelector("#health");
const profile = document.querySelector("#profile");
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
  headings.append(...columns.map(title => element("th", title)));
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
    panel.append(table(["事件 ID", "嚴重度", "狀態", "處理人", "審核人", "建立", "更新", "結案"],
      result.value.map(row => [
        link(incidentUrl(row.incident_id), row.incident_id), row.severity, row.status,
        row.assignee, row.reviewer, row.created_at, row.updated_at, row.closed_at,
      ])));
  }));
}

function facts(panel, value) {
  panel.append(element("pre", JSON.stringify(value, null, 2)));
}

function resultDetails(panel, result) {
  if (result.status === "FOUND") facts(panel, result.value);
  else panel.append(errorText(result));
}

function disclosure(title, value) {
  const details = element("details");
  details.append(element("summary", title));
  facts(details, value);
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
  if (state.receipt) panel.append(disclosure("已確認回執 · 保存當時的操作結果", state.receipt));
  if (state.error) panel.append(errorText(state.error));
  if (!state.pending) return;
  panel.append(element("p", "操作結果未確認 · " + state.pending.body[operation.idField]));
  if (state.repair) panel.append(element("p", "REPAIR_REQUIRED · 保留操作 ID 供 PM 查證"));
  const disabled = !writable || busy.has(operation.key);
  const lookup = button("查詢原回執", () => operate(operation, state.pending, true), disabled);
  const resend = button("使用原操作重送", () => operate(operation, state.pending),
    disabled || !state.checked || state.repair || profile.value !== state.pending.body.actor_profile_id);
  lookup.dataset.operation = resend.dataset.operation = "";
  panel.append(lookup, resend);
}

function fields(form, label, name, options = {}) {
  const wrapper = element("label", label);
  const input = element(options.values ? "select" : "textarea");
  input.name = name;
  input.required = Boolean(options.required);
  if (options.values) {
    for (const value of options.values) input.append(element("option", value));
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
  root.append(element("h1", id ?? "知識改善候選"));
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
      records.replaceChildren(rows.length ? table(["候選 ID", "事件", "Revision", "來源", "狀態", "建立時間"],
        rows.map(row => [link(candidateUrl(row.candidate_id), row.candidate_id), row.incident_id,
          row.resolution_revision, row.creation_source, row.status, row.created_at])) : element("p", "沒有候選"));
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
  source.append(link(incidentUrl(record.incident_id), record.incident_id));
  facts(source, record);
  resultDetails(source, resolution);
  if (review_receipt) history.append(disclosure("正式審核回執", review_receipt));
  facts(history, audit);
  history.append(element("p", "核准代表接受改善候選，SOP／KB／RAG Corpus／ChromaDB 不會自動更新。"));
  if (writable && profile.value === "supervisor" && record.status === "PENDING" && resolution.status === "FOUND" &&
      !busy.has(operation.key) && !readJournal(operation.key).pending) {
    const form = element("form");
    fields(form, "審核結論", "decision", {values: ["", "APPROVED", "REJECTED"], required: true});
    fields(form, "審核理由", "review_note", {required: true});
    addSubmit(form, "提交候選審核", data => operate(operation, {path: base + "/review", body: {
      review_operation_id: crypto.randomUUID(), actor_profile_id: profile.value, ...data,
    }}));
    history.append(form);
  }
  root.append(source, history);
}

function externalStatus(panel, detail) {
  for (const key of ["jira", "jira_delivery", "discord", "discord_delivery"]) {
    const result = detail[key];
    panel.append(element("h3", key));
    if (result.status !== "FOUND") {
      panel.append(errorText(result));
      continue;
    }
    const {url, ...data} = result.value;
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
    facts(panel, data);
  }
}

const bindingKeys = ["incident_id", "aggregate_id", "version_id", "evidence_snapshot_id",
  "evidence_revision_id", "knowledge_snapshot_id"];

function sameBinding(left, right) {
  return Boolean(left && right && bindingKeys.every(key => typeof left[key] === "string" &&
    left[key] && left[key] === right[key]));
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
    panel.append(element("p", [overview.attempt_status, overview.attempt_kind, overview.attempt_phase,
      overview.attempt_id].filter(Boolean).join(" · ")));
    if (overview.attempt_error) panel.append(errorText({status: "Attempt", error: overview.attempt_error}));
    if (overview.pending_publication) panel.append(disclosure("發布未完成", overview.pending_publication));
  }

  const choice = element("select");
  choice.setAttribute("aria-label", "RCA／證據版本");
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
        if (evidence.value?.truncated) content.append(element("p", "本次清單未包含全部 records"));
        resultDetails(content, evidence);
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
    content.append(element("h3", `${version.role} · ${version.diagnostic_conclusion} · ${version.evidence_completeness}`),
      element("p", version.summary), disclosure("診斷、指引與版本來源", version));
    const query = "?version_id=" + encodeURIComponent(versionId);
    const [evidence, sop] = await Promise.all([api(base + "/evidence" + query), api(base + "/sop-references" + query)]);
    if (!stillSelected()) return;
    content.append(element("h3", "採用證據"));
    if (evidence.status === "FOUND" && (!sameBinding(version.binding, evidence.value.version_binding) ||
        evidence.value.incident_id !== id || evidence.value.evidence_snapshot_id !== version.binding.evidence_snapshot_id ||
        evidence.value.evidence_revision_id !== version.binding.evidence_revision_id)) {
      content.append(errorText({status: "INTEGRITY_FAILURE", error: {message: "證據綁定不符"}}));
    } else {
      if (evidence.value?.truncated) content.append(element("p", "本次清單未包含全部 records"));
      resultDetails(content, evidence);
      if (evidence.status === "FOUND") {
        const items = evidence.value.items;
        const events = new Set(evidence.value.event_ids);
        content.append(table(["RCA 引用", "類型", "已驗證目標", "本次清單"], version.evidence_references.map(ref => {
          const target = ref.resolved_target;
          const included = target?.kind === "EVENT" ? events.has(target.identity)
            : target?.kind === "RECORD" && items.some(item => item.record_id === target.identity);
          return [ref.reference_id, target?.kind, target?.identity,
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
      resultDetails(content, sop);
    }
  }
  choice.addEventListener("change", render);
  await render();
}

async function incidentDetail(root, id, current, writable) {
  root.append(link("/", "返回事件工作區"), element("h1", id));
  const base = "/api" + incidentUrl(id);
  const context = section("事件與處理資訊");
  const rca = section("RCA／Evidence／SOP");
  const workflow = section("正式處理");
  const proposal = section("提出知識改善候選");
  const timeline = section("事件時間軸");
  const external = section("Jira／Discord");
  root.append(context, rca, workflow, proposal, timeline, external);
  const rcaTask = rcaPanel(rca, id, base, current);
  operationPanel(workflow, workflowOperation(id, base), writable);
  const result = await api(base);
  if (current !== generation) return;
  if (result.status !== "FOUND") {
    context.append(errorText(result), element("p", "目前事件狀態未確認"));
    return rcaTask;
  }
  const detail = result.value;
  context.append(element("p", [detail.status, detail.severity, detail.assignee, detail.reviewer].filter(Boolean).join(" · ")));
  facts(context, {created_at: detail.created_at, updated_at: detail.updated_at, closed_at: detail.closed_at,
    event_ids: detail.event_ids, anchor_event_id: detail.anchor_event_id, last_correlated_at: detail.last_correlated_at});
  resultDetails(context, detail.correlated_events);
  if (detail.latest_resolution) workflow.append(disclosure("最新已提交 Revision", detail.latest_resolution));
  else workflow.append(element("p", "尚未提交 Resolution"));
  workflowForm(workflow, id, base, detail, writable);
  if (writable) manualProposal(proposal, id, base, current);
  else proposal.append(element("p", "唯讀"));
  timeline.append(table(["時間", "來源", "動作", "效果", "操作資訊"],
    detail.timeline.map(row => [row.occurred_at, row.source, row.action, row.effects.join(" · "),
      [row.actor, row.event_id, row.reference_id, row.operation_id].filter(Boolean).join(" · ")])));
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
profile.addEventListener("change", refresh);
refresh();
