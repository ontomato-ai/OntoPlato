// Opens the edit dialog for an existing trigger and checks the form is filled from the row.
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { login } from "./e2e-client.mjs";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = process.env.WEB_BASE ?? "http://127.0.0.1:8080";
const PORT = Number(process.env.CDP_PORT ?? 9555);
const ROW = process.env.ROW_NAME ?? "UI 回填验证";
const profile = mkdtempSync(join(tmpdir(), "trigger-edit-"));

const chrome = spawn(CHROME, [
  "--headless=new", `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`,
  "--no-first-run", "--no-default-browser-check", "--disable-gpu", "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function endpoint() {
  for (let i = 0; i < 120; i += 1) {
    try {
      const body = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();
      if (body.webSocketDebuggerUrl) return body.webSocketDebuggerUrl;
    } catch { /* not up */ }
    await sleep(250);
  }
  throw new Error("no debugging endpoint");
}

class Session {
  #socket; #next = 0; #pending = new Map();
  constructor(socket) {
    this.#socket = socket;
    socket.addEventListener("message", (event) => {
      const m = JSON.parse(event.data);
      if (m.id && this.#pending.has(m.id)) {
        const { resolve, reject } = this.#pending.get(m.id);
        this.#pending.delete(m.id);
        m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result);
      }
    });
  }
  send(method, params = {}) {
    const id = ++this.#next;
    this.#socket.send(JSON.stringify({ id, method, params }));
    return new Promise((resolve, reject) => this.#pending.set(id, { resolve, reject }));
  }
}

async function connect(url) {
  const socket = new WebSocket(url);
  await new Promise((resolve, reject) => {
    socket.addEventListener("open", resolve, { once: true });
    socket.addEventListener("error", reject, { once: true });
  });
  return new Session(socket);
}

const browser = await connect(await endpoint());
const target = await browser.send("Target.createTarget", { url: "about:blank" });
await browser.send("Target.attachToTarget", { targetId: target.targetId, flatten: true });
const page = await connect(`ws://127.0.0.1:${PORT}/devtools/page/${target.targetId}`);
await page.send("Runtime.enable");
await page.send("Page.enable");
await page.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

const token = await login(process.env.WEB_USER ?? "test");
await page.send("Page.navigate", { url: `${BASE}/` });
await sleep(3000);
await page.send("Runtime.evaluate", {
  expression: `(() => { localStorage.setItem("data_agent_token", ${JSON.stringify(token)});
    localStorage.setItem("data_agent_user", JSON.stringify({ loginCode: "test" })); return true; })()`,
  returnByValue: true,
});
await page.send("Page.navigate", { url: `${BASE}/#/ontology/assets/triggers` });
await sleep(9000);

const read = async (expression) => {
  const r = await page.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  return r.result?.value;
};

const rowFound = await read(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const row = rows.find(r => r.textContent.includes(${JSON.stringify(ROW)}));
  return row ? "found" : "missing";
})()`);

const clicked = await read(`(() => {
  const rows = [...document.querySelectorAll(".el-table__row")];
  const row = rows.find(r => r.textContent.includes(${JSON.stringify(ROW)}));
  if (!row) return "no-row";
  const edit = row.querySelector('button[title="编辑触发"], button[title="Edit trigger"]');
  if (!edit) return "no-edit-button";
  edit.click();
  return "clicked";
})()`);
await sleep(1500);

const filled = JSON.parse(await read(`(() => {
  const dialog = document.querySelector(".el-dialog");
  if (!dialog) return JSON.stringify({ open: false });
  const inputs = [...dialog.querySelectorAll("input, textarea")].map(i => i.value).filter(Boolean);
  const labels = [...dialog.querySelectorAll(".el-form-item__label")].map(l => l.textContent.trim());
  return JSON.stringify({ open: true, title: dialog.querySelector(".el-dialog__title")?.textContent?.trim() ?? "", values: inputs.slice(0, 6), labels });
})()`));

console.log(JSON.stringify({ rowFound, clicked, dialog: filled }, null, 1));
await browser.send("Target.closeTarget", { targetId: target.targetId });
chrome.kill();
process.exit(filled.open && (filled.values ?? []).includes(ROW) ? 0 : 1);
