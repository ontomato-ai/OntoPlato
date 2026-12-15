import { once } from "node:events";
import { randomUUID } from "node:crypto";
import { mkdtemp, rm } from "node:fs/promises";
import { createServer, request } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { PassThrough } from "node:stream";
import { pathToFileURL } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { ModelGatewayClient } from "../../../gateway-client";
import { ModelGatewayProcess } from "../../../gateway-process";
import { input, leaseModel, platformPrompt, providerKey, providerModel, sessionFixture, startTurn, text, tool } from "../../../__tests__/conformance/session";
import { startUpstream } from "../../../__tests__/conformance/upstream";
import { litellmEntry, resolvedModel } from "../../../model";
import claude from "../conformance";
import { claudeModelEnvironment, claudeSdkEntry } from "../index";

const plugin = claude.create();

describe.skipIf(!plugin)("Claude Code SDK integration", () => {
  let gateway: ModelGatewayProcess;

  beforeAll(async () => {
    gateway = await ModelGatewayProcess.start(process.env.ONTO_TEST_PYTHON ?? "python3");
  });

  afterAll(async () => gateway?.stop());

  it("resumes the same transcript after interrupting a platform tool", async () => {
    const upstream = await startUpstream(claude.protocol);
    const { controlUrl, dataUrl } = gateway.addresses;
    const session = await sessionFixture(claude, plugin!, new ModelGatewayClient(controlUrl, dataUrl), upstream.url);
    try {
      const toolName = claude.platformToolName(tool.name);
      upstream.script.push(
        { kind: "tools", calls: [{ name: toolName, args: { value: "hold" } }] },
        { kind: "answer", text: "Continued the interrupted conversation" },
      );
      const first = await session.open();
      let entered!: () => void;
      const running = new Promise<void>(resolve => { entered = resolve; });
      const run = startTurn(plugin!, first.handle, input("initial", "First input before cancellation"), {
        async invokeTool({ signal, onUpdate }) {
          onUpdate({ text: "Waiting for cancellation" });
          entered();
          await once(signal, "abort");
          throw signal.reason;
        },
      });
      await Promise.race([running, run.done.then(result => {
        throw new Error(result.errorMessage ?? `Turn ended with ${result.stopReason} before the tool began`);
      })]);
      await first.handle.interrupt!();
      expect((await run.done).stopReason).toBe("aborted");
      expect(run.events).toContainEqual(expect.objectContaining({
        type: "tool_execution_update", partialResult: { text: "Waiting for cancellation" },
      }));
      expect(run.events.some(event => event.type === "tool_execution_end")).toBe(false);
      await session.release();

      const resumed = await session.open();
      expect(resumed.handle.engineRef).toBe(first.handle.engineRef);
      const next = startTurn(plugin!, resumed.handle, input("resume", "Continue after cancellation"));
      expect((await next.done).stopReason).toBe("stop");
      expect(next.events).toContainEqual(expect.objectContaining({
        type: "message_end",
        message: expect.objectContaining({ content: [text("Continued the interrupted conversation")] }),
      }));
      expect(upstream.requests).toHaveLength(2);
      const context = JSON.stringify(upstream.wire.context(upstream.requests[1]!.body));
      expect(context).toContain("First input before cancellation");
      expect(context).toContain("Continue after cancellation");
    } finally {
      await session.close();
      await upstream.close();
    }
  });

  it("routes native compaction and token counting through the same gateway lease", async () => {
    const program = process.env.ONTO_TEST_CLAUDE_CODE!;
    const { query } = await import(pathToFileURL(claudeSdkEntry(program)).href);
    const root = await mkdtemp(join(tmpdir(), "claude-auxiliary-"));
    const upstream = await startUpstream(claude.protocol);
    const { controlUrl, dataUrl } = gateway.addresses;
    const client = new ModelGatewayClient(controlUrl, dataUrl);
    const model = resolvedModel(leaseModel, "fixture",
      { provider: "openai", apiBase: upstream.url, apiKey: providerKey },
      { type: "chat", model: providerModel, connection: "fixture", maxRetries: 0, maxOutputTokens: 4096 });
    const lease = await client.lease({ [leaseModel]: litellmEntry(model) });
    const observed: { path: string; leased: boolean; model: string; status: number | undefined }[] = [];
    const gatewayProbe = createServer(async (incoming, outgoing) => {
      const chunks: Buffer[] = [];
      for await (const chunk of incoming) chunks.push(chunk);
      const bytes = Buffer.concat(chunks);
      const forwarding = request(dataUrl, {
        path: incoming.url, method: incoming.method, headers: incoming.headers,
      }, response => {
        observed.push({
          path: new URL(incoming.url!, dataUrl).pathname,
          leased: incoming.headers.authorization === `Bearer ${lease.token}`,
          model: JSON.parse(bytes.toString()).model,
          status: response.statusCode,
        });
        outgoing.writeHead(response.statusCode!, response.headers);
        response.pipe(outgoing);
      });
      forwarding.on("error", error => outgoing.destroy(error));
      forwarding.end(bytes);
    });
    gatewayProbe.listen(0, "127.0.0.1");
    await once(gatewayProbe, "listening");
    const nativeInput = new PassThrough({ objectMode: true });
    const sessionId = randomUUID();
    const session = query({ prompt: nativeInput, options: {
      cwd: root, sessionId, pathToClaudeCodeExecutable: program, model: leaseModel,
      systemPrompt: { type: "preset", preset: "claude_code", append: platformPrompt },
      tools: [], skills: [], plugins: [], settingSources: [],
      env: {
        HOME: root, CLAUDE_CONFIG_DIR: root, PATH: process.env.PATH,
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
        CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL: "1",
        CLAUDE_CODE_DISABLE_TERMINAL_TITLE: "1",
        ...claudeModelEnvironment({
          baseUrl: `http://127.0.0.1:${(gatewayProbe.address() as AddressInfo).port}/v1`,
          model: leaseModel, token: lease.token, contextWindow: model.contextWindow, maxOutputTokens: 4096,
        }),
      },
    } });
    const submit = (content: string) => nativeInput.write({
      type: "user", uuid: randomUUID(), session_id: sessionId, parent_tool_use_id: null, message: { role: "user", content },
    });

    try {
      upstream.script.push(
        { kind: "answer", text: "First answer before compaction" },
        { kind: "answer", text: "<summary>Compacted fixture transcript</summary>" },
        { kind: "answer", text: "<summary>Compacted fixture transcript</summary>" },
      );
      await session.initializationResult();
      submit("Start compaction fixture");
      let turns = 0;
      let compacted = false;
      for await (const frame of session) {
        if (frame.type === "system" && frame.subtype === "compact_boundary") compacted = true;
        if (frame.type !== "result") continue;
        expect(frame.is_error, frame.errors?.join("\n")).toBe(false);
        if (++turns === 2) break;
        await session.getContextUsage({ detail: "full" });
        // The SDK exposes no separate compact method. Use the native command in this test.
        submit("/compact");
      }
      expect(compacted).toBe(true);
      expect(observed.filter(call => call.path === "/v1/messages/count_tokens").length).toBeGreaterThan(0);
      expect(observed.filter(call => call.path === "/v1/messages")).toHaveLength(upstream.requests.length);
      expect(upstream.requests.slice(1).map(call => JSON.stringify(upstream.wire.context(call.body))))
        .toContainEqual(expect.stringContaining("First answer before compaction"));
      for (const call of observed) {
        expect(["/v1/messages", "/v1/messages/count_tokens"]).toContain(call.path);
        expect(call).toMatchObject({ leased: true, model: leaseModel, status: 200 });
      }
    } finally {
      nativeInput.end();
      session.close();
      const closed = once(gatewayProbe, "close");
      gatewayProbe.close();
      gatewayProbe.closeAllConnections();
      await closed;
      await client.release(lease);
      await upstream.close();
      await rm(root, { recursive: true });
    }
  });
});
