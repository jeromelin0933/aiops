// Drive an installed Chromium browser against the isolated loopback Runtime.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {mkdir, mkdtemp, readFile, realpath, rm, writeFile} from "node:fs/promises";
import {tmpdir} from "node:os";
import {basename, dirname, join} from "node:path";
import {setTimeout as delay} from "node:timers/promises";

const [browser, origin, incident, mode] = process.argv.slice(2);
const tempRoot = await realpath(tmpdir());
const profile = await realpath(await mkdtemp(join(tempRoot, "spec019-browser-")));
const processHandle = spawn(browser, [
  "--headless=new", "--remote-debugging-port=0", "--no-first-run", "--no-default-browser-check",
  "--disable-background-networking", "--disable-component-update", "--disable-sync",
  "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
  "--window-size=1920,1080", `--user-data-dir=${profile}`, "about:blank",
], {stdio: "ignore", windowsHide: true});
const exited = once(processHandle, "exit").catch(() => {});
let websocket;

async function until(check) {
  const deadline = Date.now() + 15000;
  while (Date.now() < deadline) {
    const result = await check();
    if (result) return result;
    await delay(100);
  }
  throw new Error("Browser did not reach expected state: " + check);
}

try {
  const port = await until(async () => {
    try {
      return (await readFile(join(profile, "DevToolsActivePort"), "utf8")).split("\n")[0].trim();
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
      return null;
    }
  });
  const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  websocket = new WebSocket(targets.find(target => target.type === "page").webSocketDebuggerUrl);
  await once(websocket, "open");
  let sequence = 0;
  const pending = new Map();
  websocket.addEventListener("message", event => {
    const message = JSON.parse(event.data);
    if (!pending.has(message.id)) return;
    const {resolve, reject} = pending.get(message.id);
    pending.delete(message.id);
    if (message.error) reject(new Error(message.error.message));
    else resolve(message.result);
  });
  function cdp(method, params = {}) {
    const id = ++sequence;
    websocket.send(JSON.stringify({id, method, params}));
    return new Promise((resolve, reject) => pending.set(id, {resolve, reject}));
  }
  async function evaluate(expression) {
    const response = await cdp("Runtime.evaluate", {expression, returnByValue: true});
    if (response.exceptionDetails) throw new Error(response.exceptionDetails.exception?.description);
    return response.result.value;
  }
  async function textContains(value) {
    await until(() => evaluate(`document.body?.innerText.includes(${JSON.stringify(value)})`));
  }
  async function click(label) {
    await until(() => evaluate(`Array.from(document.querySelectorAll('button')).some(node => {
      if (node.textContent !== ${JSON.stringify(label)} || node.disabled) return false;
      node.click(); return true;
    })`));
  }
  async function change(name, value, selector = "[name=" + name + "]") {
    const changed = await evaluate(`(() => {
      const node = document.querySelector(${JSON.stringify(selector)});
      if (!node) return false;
      node.value = ${JSON.stringify(value)};
      node.dispatchEvent(new Event("change", {bubbles: true}));
      return true;
    })()`);
    assert.equal(changed, true, selector);
  }
  async function selectedProfile(value) {
    await until(() => evaluate(`document.querySelector("#profile")?.value === ${JSON.stringify(value)}`));
  }
  async function screenshot(name) {
    const output = process.env.SPEC019_SCREENSHOTS;
    if (!output) return;
    await mkdir(output, {recursive: true});
    const {data} = await cdp("Page.captureScreenshot", {format: "png"});
    await writeFile(join(output, name + ".png"), Buffer.from(data, "base64"));
  }
  async function inspectDetails(label, field, rawKey, imageName) {
    await until(() => evaluate(`(() => {
      const summary = Array.from(document.querySelectorAll(".technical-details > summary"))
        .find(node => node.textContent === ${JSON.stringify(label)});
      if (!summary) return false;
      summary.click();
      summary.scrollIntoView();
      return true;
    })()`));
    const selector = `Array.from(document.querySelectorAll(".technical-details > summary"))
      .find(node => node.textContent === ${JSON.stringify(label)}).parentElement`;
    const state = await evaluate(`(() => {
      const panel = ${selector};
      const raw = panel.querySelector(".raw-json");
      const value = JSON.parse(raw.querySelector("pre").textContent);
      return {
        expanded: panel.open,
        structured: panel.innerText.includes(${JSON.stringify(field)}),
        rawCollapsed: !raw.open,
        rawLabel: raw.querySelector("summary").textContent,
        payloadPresent: Object.hasOwn(Array.isArray(value) ? value[0] : value, ${JSON.stringify(rawKey)}),
        rawVisible: raw.querySelector("pre").checkVisibility(),
      };
    })()`);
    assert.deepEqual(state, {expanded: true, structured: true, rawCollapsed: true,
      rawLabel: "查看原始 JSON", payloadPresent: true, rawVisible: false}, label);
    if (imageName) await screenshot(imageName);
    await evaluate(`(${selector}).querySelector(".raw-json > summary").click()`);
    assert.equal(await evaluate(`(${selector}).querySelector(".raw-json pre").checkVisibility()`), true);
    await evaluate(`(${selector}).querySelector(".raw-json > summary").click(); (${selector}).querySelector("summary").click()`);
  }
  await cdp("Emulation.setDeviceMetricsOverride", {width: 1920, height: 1080, deviceScaleFactor: 1, mobile: false});
  await cdp("Page.navigate", {url: origin + "/"});
  await textContains(incident);
  await selectedProfile("");
  if (mode !== "frozen") {
    await change("profile", "engineer-a", "#profile");
    await textContains(incident);
    await screenshot("01-workspace-native");
  }
  await cdp("Page.navigate", {url: origin + "/incidents/" + encodeURIComponent(incident)});
  if (mode === "frozen") {
    await textContains("STALE");
    await textContains("FAILED");
    await textContains("DEGRADED");
    await textContains("NO_MATCH");
    await textContains("UNAVAILABLE");
    await textContains("Worker saturation may have contributed");
    await textContains("Inspect worker queues");
    await inspectDetails("版本、發布與綁定技術資料", "證據快照 ID", "binding", "polish-rca");
    await inspectDetails("證據來源與擷取技術資料", "擷取操作 ID", "version_binding", "polish-evidence");
    await inspectDetails("SOP 綁定與引用技術資料", "快照 Commitment", "references", "polish-sop");
    await evaluate("window.scrollTo(0, 0)");
    await screenshot("02-rca-frozen");
    await evaluate(`Array.from(document.querySelectorAll("h3")).find(
      node => node.textContent === "採用證據").scrollIntoView()`);
    await screenshot("07-evidence-sop-frozen");
    await evaluate("window.scrollTo(0, 0)");
    await click("重新整理");
    await textContains("COMMITTED_UNPUBLISHED");
    await change("version", "0", 'select[aria-label="RCA／證據版本"]');
    await textContains("證據綁定不符");
    await change("version", "1", 'select[aria-label="RCA／證據版本"]');
    await until(() => evaluate(`Array.from(document.querySelectorAll("h3")).some(node =>
      node.textContent.startsWith("HISTORICAL ·"))`));
    await change("version", "capture", 'select[aria-label="RCA／證據版本"]');
    await textContains("最新擷取資料，與 RCA 採用版本分開呈現。");
    await textContains("EMPTY");
    assert.equal(await evaluate(`Array.from(document.querySelectorAll("details")).some(node =>
      !node.open && node.querySelector("pre")?.textContent.includes('"version_binding": null'))`), true);
    await until(() => evaluate('!document.querySelector("main").innerText.includes("採用證據")'));
    await change("profile", "engineer-a", "#profile");
    await textContains("提交 Resolution");
    await change("actual_action", "Frozen browser replay");
    await change("resolution_note", "Repeat original intent");
    await click("提交 Resolution");
    await textContains("操作結果未確認");
    await cdp("Page.reload");
    await textContains("操作結果未確認");
    await selectedProfile("engineer-a");
    await change("profile", "supervisor", "#profile");
    await textContains("操作結果未確認");
    assert.equal(await evaluate(`Array.from(document.querySelectorAll("button")).filter(
      node => ["查詢原回執", "使用原操作重送"].includes(node.textContent) && node.disabled).length`), 2);
    await change("profile", "engineer-a", "#profile");
    await click("使用原操作重送");
    await textContains("已確認回執");
    await textContains("目前事件狀態未確認");
    console.log("Chromium frozen contract smoke passed: stale Current, unpublished binding, capture, and exact replay after reload");
  } else {
  await textContains("ASSIGNED");
  await selectedProfile("engineer-a");
  const {entries, currentIndex} = await cdp("Page.getNavigationHistory");
  await cdp("Page.navigateToHistoryEntry", {entryId: entries[currentIndex - 1].id});
  await textContains("事件工作區");
  await selectedProfile("engineer-a");
  await cdp("Page.navigateToHistoryEntry", {entryId: entries[currentIndex].id});
  await textContains("ASSIGNED");
  await selectedProfile("engineer-a");
  await cdp("Page.reload");
  await textContains("ASSIGNED");
  await selectedProfile("engineer-a");
  await change("profile", "", "#profile");
  await textContains("ASSIGNED");
  await cdp("Page.reload");
  await textContains("ASSIGNED");
  await selectedProfile("");
  await evaluate('sessionStorage.setItem("aiops.dashboard.profile", "invalid-profile")');
  await cdp("Page.reload");
  await textContains("ASSIGNED");
  await selectedProfile("");
  await change("profile", "engineer-a", "#profile");
  await click("開始處理");
  await textContains("IN_PROGRESS");
  await change("actual_action", "Restarted on isolated browser");
  await change("resolution_note", "Browser verified recovery");
  await change("sop_followed", "NO");
  await change("deviation_reason", "Runbook lacked prerequisites");
  await screenshot("03-workflow-native");
  await click("提交 Resolution");
  await textContains("AWAITING_REVIEW");
  await change("profile", "supervisor", "#profile");
  await textContains("審核 Revision 1");
  await change("review_approved", "true");
  await change("recovery_verified", "true");
  await click("提交審核與恢復驗證");
  await textContains("CLOSED");
  await textContains("已確認回執");
  await inspectDetails("回執技術資料", "Workflow 操作 ID", "workflow_operation_id", "polish-workflow-receipt");
  await inspectDetails("Resolution 技術資料", "提交紀錄 ID", "resolution_submission_id", "polish-resolution");
  await inspectDetails("事件關聯技術資料", "錨點事件 ID", "correlated_events", "polish-correlated-events");
  await inspectDetails("查看操作詳情 · SUBMIT_RESOLUTION", "原始發生時間（UTC）", "source_local_order", "polish-timeline");
  await cdp("Page.navigate", {url: origin + "/"});
  await until(() => evaluate(`Array.from(document.querySelectorAll("section")).some(section =>
    section.querySelector("h2")?.textContent.startsWith("歷史事件") &&
    section.innerText.includes("CLOSED") && section.innerText.includes(${JSON.stringify(incident)}))`));
  await selectedProfile("supervisor");
  await cdp("Page.navigate", {url: origin + "/knowledge-candidates"});
  await textContains("PENDING");
  await selectedProfile("supervisor");
  await until(() => evaluate('Boolean(document.querySelector("main a[href^=\'/knowledge-candidates/\']"))'));
  await screenshot("04-candidate-queue-native");
  await until(() => evaluate(`Array.from(document.querySelectorAll('main a')).some(link => {
    if (!link.pathname.startsWith('/knowledge-candidates/')) return false;
    link.click(); return true;
  })`));
  await textContains("Runbook lacked prerequisites");
  await selectedProfile("supervisor");
  await textContains("審核結論");
  await screenshot("08-candidate-review-native");
  await change("decision", "APPROVED");
  await change("review_note", "Reviewed from the isolated browser");
  await click("提交候選審核");
  await textContains("APPROVED");
  await textContains("已確認回執");
  await textContains("正式審核回執");
  await inspectDetails("候選技術資料", "來源事件 ID", "candidate_id", "polish-candidate");
  await inspectDetails("正式審核回執技術資料", "審核操作 ID", "review_operation_id", "polish-review-receipt");
  await inspectDetails("稽核技術資料", "來源參照", "audit_id", "polish-audit");
  await evaluate("window.scrollTo(0, 0)");
  await screenshot("05-candidate-audit-native");
  await cdp("Emulation.setDeviceMetricsOverride", {width: 820, height: 950, deviceScaleFactor: 1, mobile: false});
  await until(() => evaluate("innerWidth === 820"));
  const {clientWidth, scrollWidth} = await evaluate("({clientWidth: document.documentElement.clientWidth, scrollWidth: document.documentElement.scrollWidth})");
  assert.ok(scrollWidth <= clientWidth, `Page overflows horizontally: ${scrollWidth} > ${clientWidth}`);
  await screenshot("06-candidate-audit-narrow");
  console.log("Chromium smoke passed: workspace, deep link/reload, workflow, receipt, candidate review");
  }
} finally {
  websocket?.close();
  processHandle.kill();
  await Promise.race([exited, delay(3000)]);
  // Chromium may hold profile files briefly while its renderer processes exit.
  if (dirname(profile) === tempRoot && basename(profile).startsWith("spec019-browser-")) {
    await rm(profile, {recursive: true, force: true, maxRetries: 8, retryDelay: 150});
  }
}
