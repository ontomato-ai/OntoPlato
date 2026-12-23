import { Semaphore } from "../../semaphore";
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
import { vi } from "vitest";
import { runtimeStartRunRequestSchema, type RuntimeRun } from "@ontomato/contracts/agent-runtime";
import type { RuntimeAgentEvent, RuntimeEventEnvelope, RuntimeToolResult } from "@ontomato/contracts/agent-runtime-events";
import type { RuntimeMessage, RuntimeToolResultMessage } from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeStopReason } from "@ontomato/contracts/agent-runtime-values";
import type { HarnessDirectories, HarnessProcess } from "../../adapters/contract";
import { piPlugin } from "../../adapters/pi";
import { ArtifactFiles } from "../../files";
import { AgentRuntime } from "../../runtime";
import type { InstalledSkill } from "../../skills";
import type { Scope } from "../../store";

/**
 * Runs real PI turns through `AgentRuntime.execute` against a scripted model gateway, with an in-memory store that
 * records what the runtime persists and how it finishes each run.
 */
const piImportProgram = fileURLToPath(new URL("../../adapters/pi/import.mjs", import.meta.url));
const scope: Scope = { hostId: "host", domainId: "domain" };

export interface ChatRequest {
  model: string;
  messages: Array<{ role: string; content: unknown; tool_call_id?: string }>;
}

export type GatewayReply =
  | { kind: "tool"; id: string; name: string; args: Record<string, unknown> }
  | { kind: "answer"; text: string }
  | { kind: "failure"; status: number; body: unknown };

export interface RunFinish {
  runId: string;
  reason: RuntimeStopReason | undefined;
  errorMessage: string | null | undefined;
}

const cleanupPaths: string[] = [];
const activeServers: Server[] = [];
const activeProcesses: Array<HarnessProcess & { channel: Duplex }> = [];

/** Register with `afterEach`. */
export async function cleanupPiRuns() {
  const procs = activeProcesses.splice(0);
  for (const child of procs) child.kill();
  await Promise.allSettled(procs.map((child) => child.exited));
  await Promise.all(activeServers.splice(0).map((server) => new Promise<void>((resolve) => server.close(() => resolve()))));
  await Promise.all(cleanupPaths.splice(0).map((dir) => rm(dir, { recursive: true, force: true })));
}

async function startFakeGateway(reply: (request: ChatRequest, index: number) => GatewayReply) {
  const requests: ChatRequest[] = [];
  const server = createServer(async (incoming, outgoing) => {
    const chunks: Buffer[] = [];
    for await (const chunk of incoming) chunks.push(chunk as Buffer);
    const body = JSON.parse(Buffer.concat(chunks).toString()) as ChatRequest;
    requests.push(body);
    const next = reply(body, requests.length - 1);
    if (next.kind === "failure") {
      outgoing.writeHead(next.status, { "content-type": "application/json" });
      outgoing.end(JSON.stringify(next.body));
      return;
    }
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

export async function startPresentationCallback(respond: (body: { toolCallId: string; input: Record<string, unknown> }) => unknown) {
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

/** One PI session whose turns run through the runtime in the given process language. */
export async function startPiSession(options: {
  language: string;
  gateway: (request: ChatRequest, index: number) => GatewayReply;
  presentationCallback?: { url: string; credential: string };
}) {
  const root = await mkdtemp(path.join(tmpdir(), "runtime-pi-run-"));
  cleanupPaths.push(root);
  const sessionId = randomUUID();
  const workspace = path.join(root, "workspace");
  const stateDir = path.join(root, "state");
  await Promise.all([mkdir(path.join(workspace, "outputs"), { recursive: true }), mkdir(stateDir, { recursive: true })]);
  const gateway = await startFakeGateway(options.gateway);
  const finishes: RunFinish[] = [];
  let currentSessionHandle: Awaited<ReturnType<typeof piPlugin.open>> | null = null;
  let runCounter = 0;

  async function runTurn(text: string, skills: InstalledSkill[] = []) {
    const runId = randomUUID();
    const streamId = randomUUID();
    const request = runtimeStartRunRequestSchema.parse({
      language: options.language,
      definition: {
        systemPrompt: "", modelId: null, externalMcp: [], sandbox: { limits: {} },
        skills: skills.map(({ skill, digest, preload, explicitlyReferenced }) => ({ skill, digest, preload, explicitlyReferenced })),
      },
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
      resolvedSkills: skills.map(({ directory: _directory, skillDocument: _document, ...version }) => version),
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
      session: async () => ({ workspaceId: null }),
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
        finishes.push({ runId: finishedRunId, reason, errorMessage });
      }),
      events: async () => persisted,
    };

    const runStateDir = path.join(stateDir, `run-${runCounter}`);
    await mkdir(runStateDir, { recursive: true });
    const runtime = Object.assign(Object.create(AgentRuntime.prototype), {
      startups: new Semaphore(), rootExecutions: new Semaphore(),
      options: { hosts: [{ id: scope.hostId, token: "test-host-token" }], eventBufferSize: 32 },
      store,
      locks: new Map(),
      active: new Map(),
      waiters: new Map(),
      sessionRunSubscribers: new Map(),
      files: new ArtifactFiles(path.join(root, "artifacts")),
      mcp: { resolve: async () => [] },
      channel: {
        facts: { findIntent: async () => undefined },
        modelMessage: async (_domainId: string, message: RuntimeMessage) => message,
        nextLocked: async () => undefined,
        stopped: async () => {},
      },
      sessionEngines: {
        open: async (_s: Scope, _sid: string, openReq: Omit<Parameters<typeof piPlugin.open>[0], "prompt"> & { prompt: (dirs: HarnessDirectories) => { system: string } }) => {
          const directories = {
            state: runStateDir, workspace,
            skills: skills.map(({ skill, directory }) => ({ name: skill.name, directory })),
          };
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
      { supportsVision: false },
      randomUUID(),
      request,
      skills,
      options.presentationCallback,
    );
    return { run, persisted };
  }

  return { runTurn, finishes, requests: gateway.requests };
}
