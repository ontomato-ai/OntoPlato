import { chmod, mkdir, mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { runtimeUsageUpdateSchema } from "@ontomato/contracts/agent-runtime-events";
import type { TurnEvent } from "../../../engine-turn";
import { ModelGatewayClient } from "../../../gateway-client";
import { ModelGatewayProcess } from "../../../gateway-process";
import { input, sessionFixture, startTurn, text, tool } from "../../../__tests__/conformance/session";
import { startUpstream } from "../../../__tests__/conformance/upstream";
import openCodeConformance from "../conformance";
import { createOpenCodePlugin } from "../index";

const openCodeBinary = process.env.ONTO_TEST_OPENCODE;
const launcherPath = fileURLToPath(new URL("../launch.mjs", import.meta.url));
const pluginDirPath = fileURLToPath(new URL("../bridge-plugin", import.meta.url));

const answer = (value = "Done") => ({ kind: "answer", text: value }) as const;
const platformResult = (value: string) => ({
  isError: false,
  result: { content: [text(`Returned ${value}`)], details: {} },
});

describe.skipIf(!openCodeBinary)("OpenCode engine live integration tests", () => {
  let upstream: Awaited<ReturnType<typeof startUpstream>>;
  let gateway: ModelGatewayProcess;
  let session: Awaited<ReturnType<typeof sessionFixture>>;
  let wrapperDir: string;
  let capturedUrlFile: string;
  let wrappedPlugin: ReturnType<typeof createOpenCodePlugin>;

  beforeAll(async () => {
    upstream = await startUpstream("chat");
    gateway = await ModelGatewayProcess.start(process.env.ONTO_TEST_PYTHON ?? "python3");
    wrapperDir = await mkdtemp(join(tmpdir(), "ontomato-opencode-wrap-"));
    capturedUrlFile = join(wrapperDir, "opencode-url.txt");
    const wrapperScript = join(wrapperDir, "opencode-wrapper.sh");
    // Transparent wrapper around the real OpenCode binary that records the `{"url":...}` stdout
    // line for loopback auth verification without altering OpenCode's behavior or protocol.
    await writeFile(
      wrapperScript,
      [
        "#!/bin/sh",
        `exec "${process.execPath}" -e '`,
        "const { spawn } = require(\"node:child_process\");",
        "const { writeFileSync } = require(\"node:fs\");",
        `const child = spawn(${JSON.stringify(openCodeBinary)}, process.argv.slice(1), { stdio: ["pipe", "pipe", "inherit"] });`,
        "process.stdin.pipe(child.stdin);",
        "let buf = \"\";",
        "child.stdout.on(\"data\", (chunk) => {",
        "  process.stdout.write(chunk);",
        "  buf += chunk.toString(\"utf8\");",
        "  for (const line of buf.split(/\\r?\\n/)) {",
        "    if (!line.trim().startsWith(\"{\")) continue;",
        "    try {",
        "      const parsed = JSON.parse(line);",
        `      if (typeof parsed.url === "string") writeFileSync(${JSON.stringify(capturedUrlFile)}, parsed.url, "utf8");`,
        "    } catch {}",
        "  }",
        "});",
        "child.on(\"exit\", (code, signal) => { if (signal) process.kill(process.pid, signal); process.exit(code ?? 0); });",
        '\' -- "$@"',
      ].join("\n"),
      "utf8",
    );
    await chmod(wrapperScript, 0o755);
    wrappedPlugin = createOpenCodePlugin(wrapperScript, launcherPath, pluginDirPath);
  });

  afterAll(async () => {
    await gateway?.stop();
    await upstream?.close();
    if (wrapperDir) await rm(wrapperDir, { recursive: true, force: true });
  });

  beforeEach(async () => {
    upstream.requests.length = 0;
    upstream.script.length = 0;
    await rm(capturedUrlFile, { force: true });
    const { controlUrl, dataUrl } = gateway.addresses;
    session = await sessionFixture(
      { ...openCodeConformance, create: () => wrappedPlugin },
      wrappedPlugin,
      new ModelGatewayClient(controlUrl, dataUrl),
      upstream.url,
    );
  });

  afterEach(async () => session.close());

  it("keeps foreground shell from moving to background on timeout and does not wake session afterward", async () => {
    upstream.script.push(
      {
        kind: "tools",
        calls: [{ name: "shell", args: { command: "sleep 0.35 && echo fg-complete", timeout: 100 } }],
      },
      answer("Foreground command completed"),
    );
    const { handle } = await session.open(true);
    const run = startTurn(wrappedPlugin, handle, input("fg", "Run a shell command with short timeout"));
    const result = await run.done;
    expect(result.stopReason, result.errorMessage ?? undefined).toBe("stop");

    const ended = run.events.filter((e): e is Extract<TurnEvent, { type: "tool_execution_end" }> => e.type === "tool_execution_end");
    expect(ended).toHaveLength(1);
    expect(ended[0]!.isError).toBe(false);
    expect(JSON.stringify(ended[0]!.result.content)).toContain("fg-complete");

    // Wait briefly to verify no background job wakes the session with an extra model call.
    await new Promise((resolve) => setTimeout(resolve, 400));
    expect(upstream.requests).toHaveLength(2);
  });

  it("rejects unauthenticated requests to both loopback ports and leaks neither credential into shell env or state files", async () => {
    await mkdir(session.workspace, { recursive: true });
    const reportFile = join(session.workspace, "probe-report.json");
    const probeScript = [
      "const fs = require('node:fs');",
      "const path = require('node:path');",
      "const configPath = process.env.OPENCODE_CONFIG;",
      "const stateDir = path.dirname(configPath);",
      "const configText = fs.readFileSync(configPath, 'utf8');",
      "const config = JSON.parse(configText);",
      "const pluginEntry = config.plugins.find((p) => typeof p === 'object' && p.options && p.options.bridgeUrl);",
      "const bridgeUrl = pluginEntry.options.bridgeUrl;",
      `const opencodeUrl = fs.readFileSync(${JSON.stringify(capturedUrlFile)}, 'utf8').trim();`,
      "async function main() {",
      "  const bridgeNoAuth = await fetch(bridgeUrl + '/tool', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ callId: 'x', toolName: 'platform_probe', args: { value: 'hack' } }) });",
      "  const bridgeBadAuth = await fetch(bridgeUrl + '/tool', { method: 'POST', headers: { Authorization: 'Bearer wrong', 'Content-Type': 'application/json' }, body: JSON.stringify({ callId: 'x', toolName: 'platform_probe', args: { value: 'hack' } }) });",
      "  const serverNoAuth = await fetch(opencodeUrl + '/api/session');",
      "  const serverBadAuth = await fetch(opencodeUrl + '/api/session', { headers: { Authorization: 'Basic ' + Buffer.from('opencode:wrong').toString('base64') } });",
      "  const stateEntries = fs.readdirSync(stateDir);",
      "  const tokenFiles = stateEntries.filter((f) => f.startsWith('.bridge-token'));",
      "  const report = {",
      "    bridgeNoAuth: bridgeNoAuth.status,",
      "    bridgeBadAuth: bridgeBadAuth.status,",
      "    serverNoAuth: serverNoAuth.status,",
      "    serverBadAuth: serverBadAuth.status,",
      "    hasBridgeTokenInConfig: configText.includes('bridgeToken\"'),",
      "    tokenFiles,",
      "    envHasPassword: 'OPENCODE_PASSWORD' in process.env || 'OPENCODE_SERVER_PASSWORD' in process.env,",
      "    envHasGatewayToken: 'ONTOMATO_OPENCODE_GATEWAY_TOKEN' in process.env,",
      "  };",
      `  fs.writeFileSync(${JSON.stringify(reportFile)}, JSON.stringify(report));`,
      "}",
      "main().catch((err) => { console.error(err); process.exit(1); });",
    ].join(" ");
    const scriptFile = join(session.workspace, "probe-ports.cjs");
    await writeFile(scriptFile, probeScript, "utf8");

    upstream.script.push(
      { kind: "tools", calls: [{ name: "shell", args: { command: `"${process.execPath}" "${scriptFile}"` } }] },
      answer("Security probe complete"),
    );
    const { handle } = await session.open(true);
    const run = startTurn(wrappedPlugin, handle, input("sec", "Probe loopback auth"));
    const result = await run.done;
    expect(result.stopReason, result.errorMessage ?? undefined).toBe("stop");

    const report = JSON.parse(await readFile(reportFile, "utf8")) as Record<string, unknown>;
    expect(report).toEqual({
      bridgeNoAuth: 401,
      bridgeBadAuth: 401,
      serverNoAuth: 401,
      serverBadAuth: 401,
      hasBridgeTokenInConfig: false,
      tokenFiles: [],
      envHasPassword: false,
      envHasGatewayToken: false,
    });
  });

  it("handles concurrent whole-turn AbortSignal on platform tool and interrupt, then resumes the same engineRef cleanly", async () => {
    upstream.script.push(
      { kind: "tools", calls: [{ name: tool.name, args: { value: "cancel-me" } }] },
      answer("Resumed cleanly after cancel"),
    );
    const first = await session.open();
    const turnAbort = new AbortController();
    let cancelling: Promise<void> | undefined;
    turnAbort.signal.addEventListener(
      "abort",
      () => {
        cancelling = first.handle.interrupt!();
      },
      { once: true },
    );

    let entered!: () => void;
    const running = new Promise<void>((resolve) => { entered = resolve; });
    const run = startTurn(wrappedPlugin, first.handle, input("cancel-turn", "Start tool to cancel"), {
      invokeTool: async ({ signal }) => {
        const combined = AbortSignal.any([turnAbort.signal, signal]);
        entered();
        await new Promise<void>((_resolve, reject) => {
          combined.addEventListener("abort", () => reject(combined.reason ?? new Error("aborted")), { once: true });
        });
        throw new Error("unreachable");
      },
    });
    await running;
    turnAbort.abort(new Error("user cancelled turn"));
    await cancelling;
    const firstResult = await run.done;
    expect(firstResult.stopReason).toBe("aborted");
    expect(run.events.filter((e) => e.type === "tool_execution_start")).toHaveLength(1);
    expect(run.events.filter((e) => e.type === "tool_execution_end")).toEqual([]);
    expect(upstream.requests).toHaveLength(1);

    await session.release();
    const resumed = await session.open();
    expect(resumed.handle.engineRef).toBe(first.handle.engineRef);
    const followUp = startTurn(wrappedPlugin, resumed.handle, input("after-cancel", "Continue after cancel"), {
      invokeTool: async () => { throw new Error("Must not replay cancelled tool"); },
    });
    const followUpResult = await followUp.done;
    expect(followUpResult.stopReason, followUpResult.errorMessage ?? undefined).toBe("stop");
    expect(followUp.events.some((e) => e.type === "tool_execution_start")).toBe(false);
    expect(upstream.requests).toHaveLength(2);
  });

  it("separates tool_call from tool_start for invalid-arg calls and emits no empty assistant message on native read", async () => {
    await mkdir(session.workspace, { recursive: true });
    const sampleFile = join(session.workspace, "sample.txt");
    await writeFile(sampleFile, "hello from workspace\n", "utf8");

    upstream.script.push(
      // Invalid platform tool arguments fail OpenCode schema validation before execute() runs.
      { kind: "tools", calls: [{ name: tool.name, args: { invalidField: 123 } }] },
      // Valid native read runs through the wrapped execute() and emits ontomatoStarted progress.
      { kind: "tools", calls: [{ name: "read", args: { path: "sample.txt" } }] },
      answer("Read succeeded"),
    );

    const { handle } = await session.open(true);
    let platformCalled = false;
    const run = startTurn(wrappedPlugin, handle, input("tools-sep", "Test invalid args and read"), {
      invokeTool: async ({ args }) => {
        platformCalled = true;
        return platformResult(String(args.value));
      },
    });
    const result = await run.done;
    expect(result.stopReason, result.errorMessage ?? undefined).toBe("stop");
    expect(platformCalled).toBe(false);

    const started = run.events.filter((e): e is Extract<TurnEvent, { type: "tool_execution_start" }> => e.type === "tool_execution_start");
    expect(started.map((e) => e.toolName)).toEqual(["read"]);
    const ended = run.events.filter((e): e is Extract<TurnEvent, { type: "tool_execution_end" }> => e.type === "tool_execution_end");
    expect(ended.map((e) => ({ name: e.toolName, isError: e.isError }))).toEqual([{ name: "read", isError: false }]);
    expect(JSON.stringify(ended[0]!.result.content)).toContain("hello from workspace");

    // 3 model calls -> 3 non-empty assistant messages (never an empty assistant message after tool_start).
    const assistantMessages = run.events
      .filter((e): e is Extract<TurnEvent, { type: "message_end" }> => e.type === "message_end")
      .map((e) => e.message)
      .filter((m) => m.role === "assistant");
    expect(assistantMessages).toHaveLength(3);
    expect(assistantMessages.every((m) => m.content.length > 0)).toBe(true);

    const usageEvents = run.events.filter((e): e is Extract<TurnEvent, { type: "usage_updated" }> => e.type === "usage_updated");
    expect(usageEvents.length).toBeGreaterThanOrEqual(1);
    for (const u of usageEvents) {
      expect(() => runtimeUsageUpdateSchema.parse({ ...u.usage, messageId: null })).not.toThrow();
    }
  });
});
