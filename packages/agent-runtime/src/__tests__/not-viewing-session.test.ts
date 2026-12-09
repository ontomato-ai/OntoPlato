import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { mkdir, mkdtemp, rm } from "node:fs/promises";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import path from "node:path";
import type { Duplex } from "node:stream";
import { fileURLToPath } from "node:url";
import { afterEach, describe, expect, it, vi } from "vitest";
import { runtimeStartRunRequestSchema, type RuntimeRun } from "@ontomato/contracts/agent-runtime";
import type { RuntimeAgentEvent, RuntimeEventEnvelope, RuntimeToolResult } from "@ontomato/contracts/agent-runtime-events";
import type { RuntimeMessage, RuntimeToolResultMessage } from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeStopReason } from "@ontomato/contracts/agent-runtime-values";
import type { HarnessProcess } from "../adapters/contract";
import { piPlugin } from "../adapters/pi";
import { ArtifactFiles } from "../files";
import { AgentRuntime } from "../runtime";
import type { Scope } from "../store";

const piImportProgram = fileURLToPath(new URL("../adapters/pi/import.mjs", import.meta.url));
const scope: Scope = { hostId: "host", domainId: "domain" };

interface ChatRequest {
  model: string;
  messages: Array<{ role: string; content: unknown; tool_call_id?: string }>;
}

const cleanupPaths: string[] = [];
const activeServers: Server[] = [];
const activeProcesses: Array<HarnessProcess & { channel: Duplex }> = [];

afterEach(async () => {
  const procs = activeProcesses.splice(0);
  for (const child of procs) child.kill();
  await Promise.allSettled(procs.map((child) => child.exited));
  await Promise.all(activeServers.splice(0).map((server) => new Promise<void>((resolve) => server.close(() => resolve()))));
  await Promise.all(cleanupPaths.splice(0).map((dir) => rm(dir, { recursive: true, force: true })));
});

async function startFakeGateway(
  reply: (request: ChatRequest, index: number) =>
    | { kind: "tool"; id: string; name: string; args: Record<string, unknown> }
    | { kind: "answer"; text: string },
) {
  const requests: ChatRequest[] = [];
  const server = createServer(async (incoming, outgoing) => {
    const chunks: Buffer[] = [];
    for await (const chunk of incoming) chunks.push(chunk as Buffer);
    const body = JSON.parse(Buffer.concat(chunks).toString()) as ChatRequest;
    requests.push(body);
    const next = reply(body, requests.length - 1);
    outgoing.writeHead(200, { "content-type": "text/event-stream" });
    const emit = (choices: object[], usage?: object) => outgoing.write(`data: ${JSON.stringify({
      id: `resp-${requests.length}`,
      object: "chat.completion.chunk",
      created: 1,
      model: body.model,
      choices,
      usage,
    })}\n\n`);
    emit([{ index: 0, delta: { role: "assistant" }, finish_reason: null }]);
    if (next.kind === "tool") {
      emit([{
        index: 0,
        delta: {
          tool_calls: [{
            index: 0,
            id: next.id,
            type: "function",
            function: { name: next.name, arguments: JSON.stringify(next.args) },
          }],
        },
        finish_reason: null,
      }]);
      emit([{ index: 0, delta: {}, finish_reason: "tool_calls" }]);
    } else {
      emit([{ index: 0, delta: { content: next.text }, finish_reason: null }]);
      emit([{ index: 0, delta: {}, finish_reason: "stop" }]);
    }
    emit([], { prompt_tokens: 10, completion_tokens: 5, total_tokens: 15 });
    outgoing.end("data: [DONE]\n\n");
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  activeServers.push(server);
  return { baseUrl: `http://127.0.0.1:${(server.address() as AddressInfo).port}/v1`, requests };
}

async function startPresentationCallback(respond: (body: { toolCallId: string; input: Record<string, unknown> }) => unknown) {
  const calls: Array<{ toolCallId: string; input: Record<string, unknown> }> = [];
  const server = createServer(async (incoming, outgoing) => {
    const chunks: Buffer[] = [];
    for await (const chunk of incoming) chunks.push(chunk as Buffer);
    const body = JSON.parse(Buffer.concat(chunks).toString()) as { toolCallId: string; input: Record<string, unknown> };
    calls.push(body);
    const payload = respond(body);
    outgoing.writeHead(200, { "content-type": "application/json" });
    outgoing.end(JSON.stringify(payload));
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  activeServers.push(server);
  return {
    callback: { url: `http://127.0.0.1:${(server.address() as AddressInfo).port}/presentation-call`, credential: "cred" },
    calls,
  };
}

describe("runtime stops immediately on not_viewing_session or view_unavailable without another model call", () => {
  it.each([
    ...(
      [
        {
          tool: "present" as const,
          args: { target: "/app-builder?app=example-app" },
          unavailable: (reason: "not_viewing_session" | "view_unavailable") => ({
            status: "not_opened",
            reason,
            current: { known: false, reason },
          }),
          recoveredResponse: { status: "opened", reason: "target_selected", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
          language: "zh-CN",
          expectedError: "请回到页面再试",
        },
        {
          tool: "observe_display" as const,
          args: {},
          unavailable: (reason: "not_viewing_session" | "view_unavailable") => ({
            status: "observed",
            reason,
            current: { known: false, reason },
          }),
          recoveredResponse: { status: "observed", reason: "current_display", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
          language: "en",
          expectedError: "Please return to the page and try again.",
        },
        {
          tool: "page_action" as const,
          args: { operation: "publishForm.save" },
          unavailable: (reason: "not_viewing_session" | "view_unavailable") => ({
            status: "not_executed",
            reason,
            operation: "publishForm.save",
            current: { known: false, reason },
          }),
          recoveredResponse: { status: "executed", reason: "action_completed", operation: "publishForm.save", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
          language: "zh-CN",
          expectedError: "请回到页面再试",
        },
        {
          tool: "fill_form" as const,
          args: { member: "publishForm", values: { "/notes": "v1" } },
          unavailable: (reason: "not_viewing_session" | "view_unavailable") => ({
            status: "not_filled",
            reason,
            member: "publishForm",
            current: { known: false, reason },
          }),
          recoveredResponse: { status: "filled", reason: "form_updated", member: "publishForm", filledFields: ["/notes"], current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
          language: "en",
          expectedError: "Please return to the page and try again.",
        },
      ] as const
    ).flatMap((spec) =>
      (["not_viewing_session", "view_unavailable"] as const).map((reason) => ({
        tool: spec.tool,
        reason,
        args: spec.args,
        unavailableResponse: spec.unavailable(reason),
        recoveredResponse: spec.recoveredResponse,
        language: spec.language,
        expectedError: spec.expectedError,
      })),
    ),
  ])(
    "stops $tool on $reason ($language) with localized run error, makes no further model call, and allows the next turn once back on page",
    async ({ tool, reason, args, unavailableResponse, recoveredResponse, language, expectedError }) => {
      const root = await mkdtemp(path.join(tmpdir(), "runtime-not-viewing-"));
      cleanupPaths.push(root);
      const sessionId = randomUUID();
      const workspace = path.join(root, "workspace");
      const stateDir = path.join(root, "state");
      await Promise.all([mkdir(path.join(workspace, "outputs"), { recursive: true }), mkdir(stateDir, { recursive: true })]);

      let viewingPage = false;
      const presentation = await startPresentationCallback(() => (viewingPage ? recoveredResponse : unavailableResponse));

      let runPhase: "first" | "second" = "first";
      const gateway = await startFakeGateway((_request, index) => {
        if (runPhase === "first") {
          if (index === 0) return { kind: "tool", id: "call-1", name: tool, args };
          return { kind: "answer", text: `Should never be called after ${reason}` };
        }
        if (index === 1) return { kind: "tool", id: "call-2", name: tool, args };
        return { kind: "answer", text: "Recovered after returning to the page." };
      });

      const recordedFinishes: Array<{ runId: string; reason: RuntimeStopReason | undefined; errorMessage: string | null | undefined }> = [];
      let currentSessionHandle: Awaited<ReturnType<typeof piPlugin.open>> | null = null;
      let runCounter = 0;

      async function runTurn(text: string) {
        const runId = randomUUID();
        const streamId = randomUUID();
        const request = runtimeStartRunRequestSchema.parse({
          language,
          definition: { systemPrompt: "", modelId: null, skills: [], externalMcp: [], sandbox: { limits: {} } },
          input: { role: "user", content: text, timestamp: ++runCounter },
        });
        const run: RuntimeRun = {
          id: runId,
          sessionId,
          domainId: scope.domainId,
          correlationId: runId,
          language: request.language,
          definition: request.definition,
          status: "running",
          createdAt: new Date(0).toISOString(),
          finishedAt: null,
          stopReason: null,
          errorMessage: null,
          answerMessageId: null,
          workspaceCommit: null,
          resolvedSkills: [],
          environment: { values: {}, secretNames: [] },
        };
        const active = {
          scope,
          run,
          controller: new AbortController(),
          done: Promise.resolve(),
          frames: [] as RuntimeEventEnvelope[],
          lostThrough: 0,
          streamId,
          nextSeq: 1,
          pending: new Map<string, RuntimeMessage>(),
          messageIds: new Map<string, string>(),
          turnToolResults: [] as RuntimeToolResultMessage[],
          toolResults: new Map<string, RuntimeToolResult>(),
          sentInputs: new Map<string, { message: RuntimeMessage; context: string | null }>(),
          inputPending: false,
          steering: new AbortController(),
          skillCommands: new Set<Promise<unknown>>(),
          businessCallbacks: undefined,
          turnIndex: -1,
          subscribers: new Set(),
          outputBaseline: new Map<string, string>(),
          toolCalls: 0,
          toolShapes: new Map<string, number>(),
          toolArgs: new Map<string, unknown>(),
          sealed: false,
        };
        const persisted: RuntimeEventEnvelope[] = [];
        const store = {
          append: vi.fn(async (_s: Scope, targetRunId: string, event: RuntimeAgentEvent, _internal: boolean, seq: number) => {
            const envelope: RuntimeEventEnvelope = {
              sessionId,
              cursor: { runId: targetRunId, seq, streamId },
              timestamp: new Date(0).toISOString(),
              event,
            };
            persisted.push(envelope);
            return envelope;
          }),
          run: async () => ({ run, seq: persisted.at(-1)?.cursor.seq ?? 0, streamId }),
          finish: vi.fn(async (_s: Scope, finishedRunId: string, reason?: RuntimeStopReason, errorMessage?: string | null) => {
            run.status = "stopped";
            run.stopReason = reason ?? null;
            run.errorMessage = errorMessage ?? null;
            recordedFinishes.push({ runId: finishedRunId, reason, errorMessage });
          }),
          events: async () => persisted,
        };

        const runStateDir = path.join(stateDir, `run-${runCounter}`);
        await mkdir(runStateDir, { recursive: true });
        const runtime = Object.assign(Object.create(AgentRuntime.prototype), {
          options: { hosts: [{ id: scope.hostId, token: "test-host-token" }], eventBufferSize: 32 },
          store,
          locks: new Map(),
          active: new Map(),
          waiters: new Map(),
          sessionRunSubscribers: new Map(),
          files: new ArtifactFiles(path.join(root, "artifacts")),
          mcp: { resolve: async () => [] },
          workspaces: { saveSession: async () => null },
          channel: {
            facts: { findIntent: async () => undefined },
            modelMessage: async (_domainId: string, message: RuntimeMessage) => message,
            nextLocked: async () => undefined,
            stopped: async () => {},
          },
          sessionEngines: {
            open: async (_s: Scope, _sid: string, openReq: Parameters<typeof piPlugin.open>[0] & { prompt: (dirs: { state: string; workspace: string; skills: [] }) => { system: string } }) => {
              const directories = { state: runStateDir, workspace, skills: [] as [] };
              const handle = await piPlugin.open({
                sessionId,
                domainId: scope.domainId,
                engineRef: null,
                previousContext: null,
                directories,
                model: {
                  baseUrl: gateway.baseUrl,
                  token: "test-lease",
                  model: "test-model",
                  contextWindow: 128000,
                  maxOutputTokens: 4096,
                },
                prompt: openReq.prompt(directories),
                tools: openReq.tools,
                engineTools: openReq.engineTools,
                limits: openReq.limits,
                language: openReq.language,
                signal: openReq.signal,
                sandbox: {
                  spawn(_command, _args, env) {
                    const child = spawn(process.execPath, [piImportProgram], {
                      cwd: workspace,
                      env: { PATH: process.env.PATH, HOME: root, TMPDIR: root, ...env },
                      stdio: ["pipe", "pipe", "pipe", "pipe"],
                    });
                    const proc: HarnessProcess & { channel: Duplex } = {
                      stdin: child.stdin,
                      stdout: child.stdout,
                      stderr: child.stderr,
                      channel: child.stdio[3] as Duplex,
                      exited: new Promise<number | null>((resolve, reject) => {
                        child.once("error", reject);
                        child.once("close", resolve);
                      }),
                      kill() { child.kill(); },
                    };
                    activeProcesses.push(proc);
                    return proc;
                  },
                },
              });
              currentSessionHandle = handle;
              return { sandbox: { hostWorkspace: workspace }, handle };
            },
            beginRun: () => {},
            endRun: () => {},
            release: async () => {
              await currentSessionHandle?.close();
              currentSessionHandle = null;
            },
            settled: async () => {},
          },
        });

        await (runtime as unknown as {
          execute: (...args: unknown[]) => Promise<void>;
        }).execute(
          active,
          piPlugin,
          undefined,
          randomUUID(),
          request,
          [],
          presentation.callback,
        );
        return { run, persisted };
      }

      // 1. First turn while user is not viewing the session: stops with localized error and makes ZERO extra model calls.
      await runTurn("Check the page");
      expect(presentation.calls).toHaveLength(1);
      expect(gateway.requests).toHaveLength(1);
      expect(recordedFinishes[0]).toMatchObject({
        reason: "error",
        errorMessage: expectedError,
      });

      // 2. User returns to the page and starts a next turn on the same session: completes cleanly.
      viewingPage = true;
      runPhase = "second";
      await runTurn("Now check the page again");
      expect(presentation.calls).toHaveLength(2);
      expect(gateway.requests).toHaveLength(3);
      expect(recordedFinishes[1]).toMatchObject({
        reason: "stop",
        errorMessage: null,
      });
    },
    20_000,
  );
});
