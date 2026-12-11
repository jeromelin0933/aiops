// Drive an installed Chromium browser against the isolated loopback Runtime.
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {once} from "node:events";
import {mkdtemp, readFile, realpath, rm} from "node:fs/promises";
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
  await cdp("Page.navigate", {url: origin + "/"});
  await textContains(incident);
  await cdp("Page.navigate", {url: origin + "/incidents/" + encodeURIComponent(incident)});
  if (mode === "frozen") {
    await textContains("STALE");
    await textContains("FAILED");
    await textContains("DEGRADED");
    await textContains("NO_MATCH");
    await textContains("UNAVAILABLE");
    await click("重新整理");
    await textContains("COMMITTED_UNPUBLISHED");
    await change("version", "0", 'select[aria-label="RCA／證據版本"]');
    await textContains("證據綁定不符");
    await change("version", "1", 'select[aria-label="RCA／證據版本"]');
    await until(() => evaluate(`Array.from(document.querySelectorAll("h3")).some(node =>
      node.textContent.startsWith("HISTORICAL ·"))`));
    await change("version", "capture", 'select[aria-label="RCA／證據版本"]');
    await textContains('"version_binding": null');
    await textContains('"status": "EMPTY"');
    await until(() => evaluate('!document.querySelector("main").innerText.includes("採用證據")'));
    await change("profile", "engineer-a", "#profile");
    await textContains("提交 Resolution");
    await change("actual_action", "Frozen browser replay");
    await change("resolution_note", "Repeat original intent");
    await click("提交 Resolution");
    await textContains("操作結果未確認");
    await cdp("Page.reload");
    await textContains("操作結果未確認");
    await change("profile", "engineer-a", "#profile");
    await click("使用原操作重送");
    await textContains("已確認回執");
    await textContains("目前事件狀態未確認");
    console.log("Chromium frozen contract smoke passed: stale Current, unpublished binding, capture, and exact replay after reload");
  } else {
  await textContains("ASSIGNED");
  await cdp("Page.reload");
  await textContains("ASSIGNED");
  await change("profile", "engineer-a", "#profile");
  await click("開始處理");
  await textContains("IN_PROGRESS");
  await change("actual_action", "Restarted on isolated browser");
  await change("resolution_note", "Browser verified recovery");
  await change("sop_followed", "NO");
  await change("deviation_reason", "Runbook lacked prerequisites");
  await click("提交 Resolution");
  await textContains("AWAITING_REVIEW");
  await change("profile", "supervisor", "#profile");
  await textContains("審核 Revision 1");
  await change("review_approved", "true");
  await change("recovery_verified", "true");
  await click("提交審核與恢復驗證");
  await textContains("CLOSED");
  await textContains("已確認回執");
  await cdp("Page.navigate", {url: origin + "/knowledge-candidates"});
  await until(() => evaluate(`Array.from(document.querySelectorAll('main a')).some(link => {
    if (!link.pathname.startsWith('/knowledge-candidates/')) return false;
    link.click(); return true;
  })`));
  await textContains("Runbook lacked prerequisites");
  await change("profile", "supervisor", "#profile");
  await textContains("審核結論");
  await change("decision", "APPROVED");
  await change("review_note", "Reviewed from the isolated browser");
  await click("提交候選審核");
  await textContains("APPROVED");
  await textContains("已確認回執");
  await textContains("正式審核回執");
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
