// Clicks the Trigger page's "new" button and checks the dialog opens with the fields the API needs.
//
// Reuses the same CDP plumbing as e2e-page-check.mjs; kept separate because it drives the page rather than reading it.
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { login } from "./e2e-client.mjs";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = process.env.WEB_BASE ?? "http://127.0.0.1:8080";
const PORT = Number(process.env.CDP_PORT ?? 9444);
const profile = mkdtempSync(join(tmpdir(), "trigger-ui-"));

const chrome = spawn(CHROME, [
  "--headless=new",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`,
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-gpu",
  "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function endpoint() {
  for (let i = 0; i < 120; i += 1) {
    try {
      const body = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();
      if (body.webSocketDebuggerUrl) return body.webSocketDebuggerUrl;
    } catch {
      /* not up */
    }
    await sleep(250);
  }
  throw new Error("no debugging endpoint");
}

class Session {
  #socket; #next = 0; #pending = new Map();
  constructor(socket) {
    this.#socket = socket;
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id && this.#pending.has(message.id)) {
        const { resolve, reject } = this.#pending.get(message.id);
        this.#pending.delete(message.id);
        message.error ? reject(new Error(JSON.stringify(message.error))) : resolve(message.result);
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

// Log in from Node and hand the token to the page's own storage keys.
const token = await login(process.env.WEB_USER ?? "test");
await page.send("Page.navigate", { url: `${BASE}/` });
await sleep(3000);
await page.send("Runtime.evaluate", {
  expression: `(() => {
    localStorage.setItem("data_agent_token", ${JSON.stringify(token)});
    localStorage.setItem("data_agent_user", JSON.stringify({ loginCode: "test" }));
    return true;
  })()`,
  returnByValue: true,
});

await page.send("Page.navigate", { url: `${BASE}/#/ontology/assets/triggers` });
await sleep(9000);

const read = async (expression) => {
  const result = await page.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
  return result.result?.value;
};

const before = JSON.parse(await read(`(() => {
  const buttons = [...document.querySelectorAll("button")].map(b => b.textContent.replace(/\\s+/g," ").trim());
  return JSON.stringify({ buttons: buttons.filter(Boolean), dialogs: document.querySelectorAll(".el-dialog").length });
})()`));

// Open the dialog through the page's own button, not by calling the API.
const clicked = await read(`(() => {
  const button = [...document.querySelectorAll("button")].find(b => b.textContent.includes("新建触发"));
  if (!button) return "no-button";
  button.click();
  return "clicked";
})()`);
await sleep(1500);

const after = JSON.parse(await read(`(() => {
  const dialog = document.querySelector(".el-dialog");
  const labels = dialog ? [...dialog.querySelectorAll(".el-form-item__label")].map(l => l.textContent.trim()) : [];
  const inputs = dialog ? dialog.querySelectorAll("input, textarea").length : 0;
  return JSON.stringify({ open: Boolean(dialog), labels, inputs });
})()`));

console.log(JSON.stringify({ page: { triggersVisible: before.buttons.some(b => b.includes("新建触发")), dialogsBefore: before.dialogs }, click: clicked, dialog: after }, null, 1));

await browser.send("Target.closeTarget", { targetId: target.targetId });
chrome.kill();
process.exit(after.open && after.inputs > 0 ? 0 : 1);
