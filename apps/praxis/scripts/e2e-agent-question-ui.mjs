// Exercises a Workflow Agent question from the ordinary Agent conversation.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { DOMAIN, login } from "./e2e-client.mjs";

const BASE = process.env.WEB_BASE ?? "http://127.0.0.1:8080";
const PRAXIS = process.env.PRAXIS_E2E_BASE_URL ?? "http://127.0.0.1:18600";
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const PORT = Number(process.env.CDP_PORT ?? 9445);
const PASSWORD = process.env.WEB_PASSWORD;
if (!PASSWORD) throw new Error("WEB_PASSWORD is required for the Agent question UI E2E");
const profile = mkdtempSync(join(tmpdir(), "agent-question-ui-"));
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const run = await praxis("POST", "/runs", "staff01", {
  workflowId: "praxis_scenario_agent_proxy",
  requester: "staff01",
  variables: {
    purpose: "agent-question-ui-e2e",
    e2eId: crypto.randomUUID(),
  },
});
const waiting = await waitForRun(run.id, (value) =>
  value.workItems.some((item) => item.status === "waiting_input" && item.interaction));
const item = waiting.workItems.find((candidate) => candidate.status === "waiting_input");
if (!item?.interaction) throw new Error("Agent question was not projected on the WorkItem");

const chrome = spawn(CHROME, [
  "--headless=new",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`,
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-gpu",
  "about:blank",
], { stdio: "ignore" });

async function endpoint() {
  for (let attempt = 0; attempt < 120; attempt += 1) {
    try {
      const body = await (await fetch(`http://127.0.0.1:${PORT}/json/version`)).json();
      if (body.webSocketDebuggerUrl) return body.webSocketDebuggerUrl;
    } catch {
      // Chrome is still starting.
    }
    await sleep(250);
  }
  throw new Error("Chrome debugging endpoint did not start");
}

class Session {
  #socket;
  #next = 0;
  #pending = new Map();

  constructor(socket) {
    this.#socket = socket;
    socket.addEventListener("message", (event) => {
      const message = JSON.parse(event.data);
      const pending = message.id ? this.#pending.get(message.id) : null;
      if (!pending) return;
      this.#pending.delete(message.id);
      message.error ? pending.reject(new Error(JSON.stringify(message.error))) : pending.resolve(message.result);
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

let browser;
try {
  browser = await connect(await endpoint());
  const target = await browser.send("Target.createTarget", { url: "about:blank" });
  await browser.send("Target.attachToTarget", { targetId: target.targetId, flatten: true });
  const page = await connect(
    `ws://127.0.0.1:${PORT}/devtools/page/${target.targetId}`,
  );
  await page.send("Runtime.enable");
  await page.send("Page.enable");
  await page.send("Emulation.setDeviceMetricsOverride", {
    width: 1280,
    height: 900,
    deviceScaleFactor: 1,
    mobile: false,
  });

  const read = async (expression) => {
    const result = await page.send("Runtime.evaluate", {
      expression,
      returnByValue: true,
      awaitPromise: true,
    });
    if (result.exceptionDetails) throw new Error(result.exceptionDetails.text);
    return result.result?.value;
  };
  const waitFor = async (expression, timeout = 30_000) => {
    const started = Date.now();
    while (Date.now() - started < timeout) {
      if (await read(expression)) return;
      await sleep(250);
    }
    const state = await read(`JSON.stringify({
      url: location.href,
      title: document.title,
      text: document.body?.textContent?.replace(/\\s+/g, " ").trim().slice(0, 1000) ?? "",
    })`);
    throw new Error(`Timed out waiting for: ${expression}; page=${state}`);
  };

  await page.send("Page.navigate", { url: `${BASE}/` });
  await waitFor("Boolean(document.querySelector('#login-username'))");
  await read(`(() => {
    const setValue = (selector, value) => {
      const input = document.querySelector(selector);
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      setter.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };
    setValue("#login-username", "staff01");
    setValue("#login-password", ${JSON.stringify(PASSWORD)});
    document.querySelector(".login-form")?.requestSubmit();
  })()`);
  await waitFor("!document.querySelector('#login-username')", 30_000);
  await page.send("Page.navigate", {
    url: `${BASE}/#/agents/chat?sessionId=${encodeURIComponent(item.interaction.sessionId)}`,
  });
  await waitFor("Boolean(document.querySelector('.questions-toggle'))", 30_000);
  if (!await read("Boolean(document.querySelector('.questions-body'))")) {
    await read("document.querySelector('.questions-toggle').click()");
  }
  await waitFor("Boolean(document.querySelector('.questions-body'))");
  await waitFor(`document.querySelector('.questions')?.textContent?.includes(${JSON.stringify(item.interaction.question.message)})`);
  const questionScreenshotPath = "/tmp/ontomato-agent-question.png";
  const questionScreenshot = await page.send("Page.captureScreenshot", { format: "png" });
  await import("node:fs/promises").then((fs) =>
    fs.writeFile(questionScreenshotPath, Buffer.from(questionScreenshot.data, "base64")));

  await read(`(() => {
    const input = document.querySelector(".question-option input");
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
    setter.call(input, "上海市浦东新区 Agent 追问界面测试地址");
    input.dispatchEvent(new Event("input", { bubbles: true }));
  })()`);
  await sleep(300);
  await read("document.querySelector('.questions-submit').click()");
  await waitFor("!document.querySelector('.questions')", 30_000);
  const completed = await waitForRun(run.id, (value) => value.status === "completed");

  console.log(JSON.stringify({
    ok: true,
    runId: run.id,
    workItemId: item.id,
    question: item.interaction.question.message,
    originalSessionId: item.interaction.sessionId,
    workflowStatus: completed.status,
    screenshot: questionScreenshotPath,
  }, null, 2));
} finally {
  if (browser) await browser.send("Browser.close").catch(() => undefined);
  chrome.kill("SIGTERM");
  await new Promise((resolve) => {
    const timer = setTimeout(resolve, 2_000);
    chrome.once("exit", () => {
      clearTimeout(timer);
      resolve();
    });
  });
  try {
    rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  } catch {
    // Chrome can release a profile file one tick after exit; the temp directory is disposable.
  }
}

async function praxis(method, path, principal, body) {
  const response = await fetch(`${PRAXIS}${path}`, {
    method,
    headers: {
      authorization: `Bearer ${await login(principal)}`,
      "x-ontomato-domain-id": DOMAIN,
      ...(body === undefined ? {} : { "content-type": "application/json" }),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const text = await response.text();
  if (!response.ok) throw new Error(`Praxis ${method} ${path}: ${response.status} ${text.slice(0, 500)}`);
  return text ? JSON.parse(text) : null;
}

async function waitForRun(runId, predicate, timeout = 240_000) {
  const deadline = Date.now() + timeout;
  let last = null;
  while (Date.now() < deadline) {
    last = await praxis("GET", `/runs/${runId}`, "univadmin");
    if (predicate(last)) return last;
    if (["failed", "cancelled"].includes(last.status)) {
      throw new Error(`Run ${runId} ended ${last.status}: ${last.error ?? "unknown error"}`);
    }
    await sleep(1_000);
  }
  throw new Error(`Run ${runId} did not reach expected state: ${JSON.stringify(last)}`);
}
