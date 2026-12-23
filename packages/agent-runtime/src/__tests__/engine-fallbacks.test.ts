import { Semaphore } from "../semaphore";
import { mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { runtimeStartRunRequestSchema } from "@ontomato/contracts/agent-runtime";
import type { RuntimeMessage } from "@ontomato/contracts/agent-runtime-messages";
import type { HarnessPlugin, HarnessSession } from "../adapters/contract";
import { deferred } from "../adapters/pi/transport";
import { ArtifactFiles } from "../files";
import { AgentRuntime } from "../runtime";

const scope = { hostId: "host", domainId: "domain" };
const sessionId = "22222222-2222-4222-8222-222222222222";
const request = runtimeStartRunRequestSchema.parse({
  language: "en",
  definition: { systemPrompt: "", modelId: null, skills: [], externalMcp: [], sandbox: { limits: {} } },
  input: { role: "user", content: "Start", timestamp: 1 },
});
const plugin = { id: "fixture", nativeTools: [], describeTool: () => ({ kind: "other" }) } as unknown as HarnessPlugin;
let workspace: string;

beforeEach(async () => { workspace = await mkdtemp(path.join(tmpdir(), "engine-fallbacks-")); });
afterEach(async () => { await rm(workspace, { recursive: true, force: true }); });

function fixture(handle: HarnessSession, release: () => Promise<void>, stop: () => Promise<void> = async () => {}) {
  const finish = vi.fn(async () => {});
  const active = {
    scope, run: { id: sessionId, sessionId, language: "en", definition: request.definition }, controller: new AbortController(),
    frames: [], pending: new Map(), messageIds: new Map(), sentInputs: new Map(), steering: new AbortController(),
    skillCommands: new Set(), subscribers: new Set(), outputBaseline: new Map(), toolShapes: new Map(), toolArgs: new Map(),
    nextSeq: 1, inputPending: false, sealed: false,
  };
  const runtime = Object.assign(Object.create(AgentRuntime.prototype), {
    startups: new Semaphore(), rootExecutions: new Semaphore(),
    emit: async () => {},
    options: { root: workspace, hosts: [] }, locks: new Map(), active: new Map(), waiters: new Map(), sessionRunSubscribers: new Map(),
    files: new ArtifactFiles(path.join(workspace, "artifacts")),
    mcp: { resolve: async () => [] },
    store: { session: async () => ({ workspaceId: null }), run: async () => ({ run: active.run, seq: 0 }), finish, events: async () => [] },
    channel: { facts: { findIntent: async () => undefined }, modelMessage: async (_domainId: string, message: RuntimeMessage) => message,
      nextLocked: async () => undefined, stopped: async () => {} },
    sessionEngines: {
      open: async () => ({ sandbox: { hostWorkspace: workspace, stop }, handle }),
      beginRun: () => {}, endRun: () => {}, settled: async () => {}, release,
    },
  });
  type Execute = (active: unknown, plugin: unknown, config: unknown, inputId: string, request: unknown, skills: unknown[]) => Promise<void>;
  const execute = () => (AgentRuntime.prototype as unknown as { execute: Execute }).execute
    .call(runtime, active, plugin, { supportsVision: false, name: "model" }, "input-1", request, []);
  return { runtime, active, finish, execute };
}

it("ends the engine's process to cancel a turn when the engine has no interrupt of its own", async () => {
  let exit!: () => void;
  const exited = new Promise<void>(resolve => { exit = resolve; });
  const started = deferred<void>();
  const handle: HarnessSession = {
    engineRef: "native",
    async startTurn() {
      started.resolve();
      await exited;
      return { stopReason: "error", errorMessage: "Engine process ended" };
    },
    async close() {},
  };
  const stop = vi.fn(async () => exit());
  const { active, finish, execute } = fixture(handle, async () => {}, stop);
  const running = execute();
  await started.promise;
  active.controller.abort();
  await running;
  expect(stop).toHaveBeenCalledTimes(1);
  expect(finish).toHaveBeenCalledWith(scope, sessionId, "aborted", expect.anything(), expect.any(Function));
});

it("uses the engine's own interrupt when it has one", async () => {
  const stopped = deferred<void>();
  const started = deferred<void>();
  const handle: HarnessSession = {
    engineRef: "native",
    async startTurn() {
      started.resolve();
      await stopped.promise;
      return { stopReason: "aborted", errorMessage: null };
    },
    interrupt: vi.fn(async () => stopped.resolve()),
    async close() {},
  };
  const stop = vi.fn(async () => {});
  const { active, execute } = fixture(handle, async () => {}, stop);
  const running = execute();
  await started.promise;
  active.controller.abort();
  await running;
  expect(handle.interrupt).toHaveBeenCalledTimes(1);
  expect(stop).not.toHaveBeenCalled();
});

it("leaves later inputs queued for the next turn when the engine cannot steer, and keeps the run open", async () => {
  const handle: HarnessSession = { engineRef: "native", startTurn: vi.fn(), close: async () => {} };
  const prepareSteer = vi.fn();
  const { runtime, active } = fixture(handle, async () => {});
  Object.assign(runtime, {
    locked: async (_scope: unknown, _id: string, operation: () => Promise<unknown>) => operation(),
    channel: { prepareSteer, facts: {
      intent: async () => ({ cancelled: false }),
      pending: async () => [{ id: "later", message: { role: "user", content: "Also this", timestamp: 2 } }],
    } },
  });
  Object.assign(active, { engine: handle, inputPending: true });
  await (AgentRuntime.prototype as unknown as { sendInputs(this: unknown, active: unknown): Promise<void> }).sendInputs.call(runtime, active);
  // The run still accepts skill commands and inputs; only the handoff to the engine waits for the next turn.
  expect(active.sealed).toBe(false);
  expect(prepareSteer).not.toHaveBeenCalled();
  expect(active.sentInputs.size).toBe(0);
});
