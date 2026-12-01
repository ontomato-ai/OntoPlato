// Page-level check over the DevTools protocol: open the manager's two new surfaces, read the DOM, collect exceptions.
//
// No Playwright: Chrome's own CDP is enough to navigate, evaluate and capture, and it needs no install.
import { spawn } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { login, BASE as API_BASE } from "./e2e-client.mjs";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = process.env.WEB_BASE ?? "http://127.0.0.1:5173";
const PAGES = (process.env.PAGES ?? "/ontology/assets/triggers,/ontology/assets/capability-map").split(",");
const profile = mkdtempSync(join(tmpdir(), "capmap-cdp-"));

const PORT = Number(process.env.CDP_PORT ?? 9333);
const chrome = spawn(
  CHROME,
  [
    "--headless=new",
    `--remote-debugging-port=${PORT}`,
    `--user-data-dir=${profile}`,
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-gpu",
    "about:blank",
  ],
  { stdio: "ignore", detached: false },
);

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function endpoint() {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    try {
      const response = await fetch(`http://127.0.0.1:${PORT}/json/version`);
      const body = await response.json();
      if (body.webSocketDebuggerUrl) return body.webSocketDebuggerUrl;
    } catch {
      /* not up yet */
    }
    await sleep(250);
  }
  throw new Error("Chrome did not expose a debugging endpoint");
}

class Session {
  #socket;
  #next = 0;
  #pending = new Map();
  events = [];

  constructor(socket) {
    this.#socket = socket;
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      if (message.id && this.#pending.has(message.id)) {
        const { resolve, reject } = this.#pending.get(message.id);
        this.#pending.delete(message.id);
        message.error ? reject(new Error(JSON.stringify(message.error))) : resolve(message.result);
      } else if (message.method) {
        this.events.push(message);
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

const version = await endpoint();
const debuggerHost = `http://127.0.0.1:${PORT}`;
const browser = await connect(version);

const target = await browser.send("Target.createTarget", { url: "about:blank" });
const attached = await browser.send("Target.attachToTarget", { targetId: target.targetId, flatten: true });
const page = await connect(`ws://127.0.0.1:${PORT}/devtools/page/${target.targetId}`);

await page.send("Runtime.enable");
await page.send("Log.enable");
await page.send("Page.enable");
await page.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });

const failures = [];

// Log in from Node, where the RSA encryption already works (the same helper the API tests use), then hand the issued
// token to the page through the browser's own storage keys. The page reads `data_agent_token`; `data_agent_user` is
// display and landing only, and the shell treats the session as absent if the token is the only key present.
const user = process.env.WEB_USER ?? "test";
const token = await login(user);
await page.send("Page.navigate", { url: `${BASE}/` });
await sleep(3000);

const seeded = await page.send("Runtime.evaluate", {
  expression: `(() => {
    localStorage.setItem("data_agent_token", ${JSON.stringify(token)});
    localStorage.setItem("data_agent_user", JSON.stringify({ loginCode: ${JSON.stringify(user)} }));
    return JSON.stringify({ token: Boolean(localStorage.getItem("data_agent_token")), user: Boolean(localStorage.getItem("data_agent_user")) });
  })()`,
  returnByValue: true,
});
const seededJson = typeof seeded.result?.value === "string" ? JSON.parse(seeded.result.value) : seeded.result?.value;
console.log(JSON.stringify({ api: API_BASE, seeded: seededJson }, null, 1));
if (!seededJson?.token) {
  console.log("could not seed the session; page checks cannot run");
  chrome.kill();
  process.exit(2);
}

for (const path of PAGES) {
  await page.send("Page.navigate", { url: `${BASE}/#${path}` });
  await sleep(9000);

  const probe = await page.send("Runtime.evaluate", {
    expression: `(() => {
      const text = document.body.innerText || "";
      const canvases = [...document.querySelectorAll("canvas")];
      const legend = [...document.querySelectorAll(".legend-item")].map(el => el.textContent.replace(/\\s+/g, " ").trim());
      const relations = [...document.querySelectorAll(".map-relations li")].map(el => el.textContent.trim());
      const rows = [...document.querySelectorAll(".trigger-table .el-table__row")].map(el => el.textContent.replace(/\\s+/g, " ").trim());
      const nav = [...document.querySelectorAll("nav a, .navigation a, aside a")].map(a => a.textContent.replace(/\\s+/g, " ").trim()).filter(Boolean);
      const title = (document.querySelector("h1")?.textContent || "").trim();
      return JSON.stringify({
        title,
        hasCanvas: canvases.length > 0,
        canvasSizes: canvases.map(c => [c.width, c.height]),
        legend, relations, rows,
        navHasTrigger: nav.some(t => t.includes("触发") || t.includes("Trigger")),
        bodyHasNaN: text.includes("NaN"),
        bodyHasUndefined: text.includes("undefined"),
        textSample: text.slice(0, 400),
      });
    })()`,
    returnByValue: true,
    awaitPromise: true,
  });

  const data = JSON.parse(probe.result.value);
  const errors = page.events
    .filter((event) => event.method === "Runtime.exceptionThrown" || (event.method === "Log.entryAdded" && event.params.entry.level === "error"))
    .map((event) =>
      event.method === "Runtime.exceptionThrown"
        ? event.params.exceptionDetails?.exception?.description ?? event.params.exceptionDetails?.text
        : event.params.entry.text,
    );
  page.events.length = 0;

  const report = { path, ...data, errors: errors.slice(0, 5) };
  console.log(JSON.stringify(report, null, 1));
  // A table page has no canvas; what must hold for every page is that it reached its own title and threw nothing.
  const rendered = Boolean(data.title) && !data.bodyHasNaN && !data.bodyHasUndefined;
  if (!rendered || errors.length > 0) failures.push(path);
}

await browser.send("Target.closeTarget", { targetId: target.targetId });
chrome.kill();
console.log(failures.length ? `\nFAILED: ${failures.join(", ")}` : "\nall pages rendered without page errors");
writeFileSync(join(tmpdir(), "capmap-cdp.done"), "ok");
process.exit(failures.length ? 1 : 0);
