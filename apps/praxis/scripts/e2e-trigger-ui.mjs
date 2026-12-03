// Drives the local Trigger maintenance page: definitions are read-only, the enable switch is the only write, and
// selecting a card explains its canonical source and activation.
import { spawn } from "node:child_process";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const BASE = process.env.WEB_BASE ?? "http://127.0.0.1:8080";
const PORT = Number(process.env.CDP_PORT ?? 9444);
const USER = process.env.WEB_USER ?? "univadmin";
const PASSWORD = process.env.WEB_PASSWORD ?? "admin";
const profile = mkdtempSync(join(tmpdir(), "trigger-ui-"));
const screenshot = "/tmp/ontomato-trigger-maintenance.png";

const chrome = spawn(CHROME, [
  "--headless=new",
  `--remote-debugging-port=${PORT}`,
  `--user-data-dir=${profile}`,
  "--no-first-run",
  "--no-default-browser-check",
  "--disable-gpu",
  "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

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
let targetId;
try {
  browser = await connect(await endpoint());
  const target = await browser.send("Target.createTarget", { url: "about:blank" });
  targetId = target.targetId;
  await browser.send("Target.attachToTarget", { targetId, flatten: true });
  const page = await connect(`ws://127.0.0.1:${PORT}/devtools/page/${targetId}`);
  await page.send("Runtime.enable");
  await page.send("Page.enable");
  await page.send("Emulation.setDeviceMetricsOverride", {
    width: 1440,
    height: 1000,
    deviceScaleFactor: 1,
    mobile: false,
  });

  const read = async (expression) => {
    const result = await page.send("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: true });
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
      text: document.body?.textContent?.replace(/\\s+/g, " ").trim().slice(0, 500) ?? "",
    })`);
    throw new Error(`Timed out waiting for: ${expression}; page=${state}`);
  };

  await page.send("Page.navigate", { url: `${BASE}/` });
  await waitFor("Boolean(document.querySelector('#login-username'))", 30_000);
  await read(`(() => {
    const setValue = (selector, value) => {
      const input = document.querySelector(selector);
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
      setter.call(input, value);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    };
    setValue("#login-username", ${JSON.stringify(USER)});
    setValue("#login-password", ${JSON.stringify(PASSWORD)});
    document.querySelector(".login-form")?.requestSubmit();
    return true;
  })()`);
  await waitFor("!location.hash.includes('/login') && Boolean(localStorage.getItem('data_agent_token'))", 30_000);
  await page.send("Page.navigate", { url: `${BASE}/#/ontology/assets/triggers` });
  await waitFor("document.querySelectorAll('.schedules-shell .sdk-sts-card').length > 0", 45_000);

  const initial = JSON.parse(await read(`(() => {
    const shell = document.querySelector(".schedules-shell");
    const buttons = shell ? [...shell.querySelectorAll("button")].map(button => button.textContent.trim()).filter(Boolean) : [];
    return JSON.stringify({
      cardCount: shell ? shell.querySelectorAll(".sdk-sts-card").length : 0,
      hasCreate: buttons.some(text => text.includes("新建")),
      hasEdit: buttons.some(text => text === "编辑"),
      hasDelete: buttons.some(text => text === "删除"),
      switchCount: shell ? shell.querySelectorAll(".el-switch").length : 0,
      title: shell?.querySelector(".sdk-sts-card-title")?.textContent?.trim() ?? "",
    });
  })()`));
  if (initial.hasCreate || initial.hasEdit || initial.hasDelete) {
    throw new Error(`Definition writes are visible: ${JSON.stringify(initial)}`);
  }
  if (!initial.switchCount) throw new Error("No enable switch is visible for the published trigger");
  const cardTitles = JSON.parse(await read(`JSON.stringify([...document.querySelectorAll(
    ".schedules-shell .sdk-sts-card-title",
  )].map(item => item.textContent.trim()))`));
  const targetFixtures = {
    action: cardTitles.includes("Praxis Trigger 示例 · 07 手动启动：执行 Action"),
    agentMailbox: cardTitles.includes("Praxis Trigger 示例 · 08 手动启动：投递 AgentMailbox"),
  };
  if (!targetFixtures.action || !targetFixtures.agentMailbox) {
    throw new Error(`Activation target fixtures are missing: ${JSON.stringify(targetFixtures)}`);
  }

  await read(`(() => {
    document.querySelector(".schedules-shell .sdk-sts-card")?.click();
    return true;
  })()`);
  await waitFor(`document.body.textContent.includes("触发来源")
    && document.body.textContent.includes("启动目标")`);
  const details = JSON.parse(await read(`(() => {
    const text = document.body.textContent;
    return JSON.stringify({
      hasSource: text.includes("触发来源"),
      hasActivation: text.includes("启动目标"),
      hasParameters: text.includes("启动参数") || text.includes("Parameters:"),
    });
  })()`));
  if (!details.hasSource || !details.hasActivation) {
    throw new Error(`Trigger logic details are incomplete: ${JSON.stringify(details)}`);
  }

  const image = await page.send("Page.captureScreenshot", { format: "png", fromSurface: true });
  writeFileSync(screenshot, Buffer.from(image.data, "base64"));

  const title = JSON.stringify(initial.title);
  const switchExpression = `(() => {
    const card = [...document.querySelectorAll(".schedules-shell .sdk-sts-card")]
      .find(item => item.querySelector(".sdk-sts-card-title")?.textContent?.trim() === ${title});
    return card?.querySelector('.el-switch input[role="switch"]') ?? null;
  })()`;
  const before = await read(`${switchExpression}?.checked`);
  if (typeof before !== "boolean") throw new Error(`Could not read switch state for ${initial.title}`);
  await read(`(() => {
    const control = ${switchExpression};
    if (!control || control.disabled) return false;
    control.click();
    return true;
  })()`);
  await waitFor(`${switchExpression}?.checked === ${!before}`, 30_000);
  await read(`(() => {
    const control = ${switchExpression};
    if (!control || control.disabled || control.checked === ${before}) return false;
    control.click();
    return true;
  })()`);
  await waitFor(`${switchExpression}?.checked === ${before}`, 30_000);

  console.log(JSON.stringify({
    page: initial,
    targetFixtures,
    details,
    switchRoundTrip: { title: initial.title, initial: before, restored: before },
    screenshot,
  }, null, 2));
} finally {
  if (browser && targetId) await browser.send("Target.closeTarget", { targetId }).catch(() => {});
  chrome.kill();
  await sleep(250);
  rmSync(profile, { recursive: true, force: true });
}
