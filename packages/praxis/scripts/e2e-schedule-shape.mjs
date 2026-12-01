// Dumps the scheduled-task dialog's form items: their labels, and whether each holds a select.
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { login } from "./e2e-client.mjs";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = process.env.WEB_BASE ?? "http://127.0.0.1:8080";
const PORT = Number(process.env.CDP_PORT ?? 9777);
const profile = mkdtempSync(join(tmpdir(), "sched-debug-"));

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

async function credential(user) {
  return login(user);
}

const browser = await connect(await endpoint());
const target = await browser.send("Target.createTarget", { url: "about:blank" });
await browser.send("Target.attachToTarget", { targetId: target.targetId, flatten: true });
const page = await connect(`ws://127.0.0.1:${PORT}/devtools/page/${target.targetId}`);
await page.send("Runtime.enable");
await page.send("Page.enable");
await page.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

const sessionValue = await credential(process.env.WEB_USER ?? "test");
await page.send("Page.navigate", { url: `${BASE}/` });
await sleep(3000);
await page.send("Runtime.evaluate", {
  expression: `(() => { localStorage.setItem("data_agent_token", ${JSON.stringify(sessionValue)});
    localStorage.setItem("data_agent_user", JSON.stringify({ loginCode: "test" })); return true; })()`,
  returnByValue: true,
});

await page.send("Page.navigate", { url: `${BASE}/#/schedules` });
await sleep(9000);

const read = async (expression) => {
  const r = await page.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  return r.result?.value;
};

await read(`(() => {
  const button = [...document.querySelectorAll("button")].find(b => /新建任务|New task/.test(b.textContent));
  if (button) button.click();
  return true;
})()`);
await sleep(1500);

const shape = await read(`(() => {
  const dialog = document.querySelector(".el-dialog");
  if (!dialog) return JSON.stringify({ open: false });
  const items = [...dialog.querySelectorAll(".el-form-item")].map(item => ({
    label: (item.querySelector(".el-form-item__label")?.textContent ?? "").trim(),
    selects: item.querySelectorAll(".el-select").length,
    inputs: item.querySelectorAll("input").length,
  }));
  const allSelects = [...dialog.querySelectorAll(".el-select")].length;
  return JSON.stringify({ open: true, items, allSelects });
})()`);

console.log(JSON.stringify(JSON.parse(shape), null, 1));
await browser.send("Target.closeTarget", { targetId: target.targetId });
chrome.kill();
process.exit(0);
