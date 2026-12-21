import { randomUUID } from "node:crypto";
import { access, mkdir, mkdtemp, rm } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { codeLimitsSchema } from "@ontomato/contracts/agent-runtime-code";
import type { RuntimeMessage } from "@ontomato/contracts/agent-runtime-messages";
import {
  NativeSessionMissing,
  NativeSessionRebuildRequired,
  type HarnessOpenRequest,
  type HarnessPlugin,
  type HarnessProcess,
  type HarnessSession,
  type NativeSessionRebuildReason,
} from "../adapters/contract";
import { HarnessRegistry } from "../adapters/registry";
import { runtimeLogger } from "../logging";
import { ModelGatewayClient } from "../gateway-client";
import { resolvedModel, type LitellmEntry, type ModelLease } from "../model";
import { sessionSandboxDirectory, type OpenSessionSandbox } from "../sandbox";
import { SessionEngines } from "../session-engines";
import { preloadedSkillDocument } from "../skills";
import type { RuntimeStore } from "../store";
import { writeUserAttachment } from "../user-attachments";

const gatewayBaseUrl = "http://127.0.0.1:4100";

function createStubHarness() {
  let nextRef = 0;
  const openRequests: HarnessOpenRequest[] = [];
  const closedRefs: string[] = [];
  const missingRefs = new Set<string>();
  const rebuildRefs = new Map<string, NativeSessionRebuildReason>();

  const plugin: HarnessPlugin = {
    id: "stub",
    displayName: "Stub",
    installed: async () => true,
    importsHistory: true,
    nativeTools: [],
    describeTool: () => ({ kind: "other" }),
    async open(request: HarnessOpenRequest): Promise<HarnessSession> {
      openRequests.push(request);
      if (request.engineRef !== null && missingRefs.has(request.engineRef)) {
        throw new NativeSessionMissing();
      }
      if (request.engineRef !== null && rebuildRefs.has(request.engineRef)) {
        throw new NativeSessionRebuildRequired(rebuildRefs.get(request.engineRef)!);
      }
      const engineRef = request.engineRef ?? `stub-ref-${++nextRef}`;
      const handle: HarnessSession = {
        engineRef,
        async startTurn() {
          return { stopReason: "stop", errorMessage: null };
        },
        async steer() {
          return { accepted: false, reason: "No active turn" };
        },
        async interrupt() {},
        async close() {
          closedRefs.push(engineRef);
        },
      };
      return handle;
    },
  };

  return { plugin, openRequests, closedRefs, missingRefs, rebuildRefs };
}

class StubGatewayClient extends ModelGatewayClient {
  private leasesIssued = 0;
  readonly replace = vi.fn(async (_lease: ModelLease, _models: Record<string, LitellmEntry>) => {});
  private onRelease?: () => void;

  constructor() {
    super(gatewayBaseUrl, gatewayBaseUrl);
  }

  override async lease(): Promise<ModelLease> {
    return { id: `lease-${++this.leasesIssued}`, token: "test-lease", url: gatewayBaseUrl };
  }

  override async release(): Promise<void> {
    this.onRelease?.();
    this.onRelease = undefined;
  }

  waitForNextRelease() {
    return new Promise<void>(resolve => { this.onRelease = resolve; });
  }
}

describe("SessionEngines lifecycle orchestration", () => {
  let root: string;
  let directories: OpenSessionSandbox["directories"];

  beforeEach(async () => {
    root = await mkdtemp(join(tmpdir(), "session-engines-test-"));
    directories = { state: join(root, "state"), workspace: join(root, "work"), skills: [] };
    await Promise.all([mkdir(directories.state), mkdir(directories.workspace)]);
  });

  afterEach(async () => {
    vi.useRealTimers();
    await rm(root, { recursive: true });
  });

  function createHarnessFixture() {
    const id = randomUUID();
    const scope = { hostId: "host", domainId: "domain" };
    const agent = { providerId: "fixture", agentId: "assistant" };
    const actor = { domainId: scope.domainId, id: "user" };
    const session = { providerId: agent.providerId, sessionId: id };
    const parent = { session: { ...session, sessionId: "parent" }, runId: "parent-run" };
    const channel = {
      agent, actor, authority: { classNames: [], executionKind: "live" as const },
      requestedBy: null, root: { session, runId: "run" }, userRecipient: { session, actor },
    };
    const human = { sessionId: id, channel };
    const background = {
      sessionId: id, channel: { ...channel, root: parent, userRecipient: { session: parent.session, actor } },
    };
    const delegated = { ...background, channel: { ...background.channel, requestedBy: parent } };

    let activeRunId: string | null = null;
    const refs: Array<string | null> = [];
    let contextDigest: string | null = null;
    const store = {
      session: async () => ({ workspaceId: null, latestRunId: "run", activeRunId }),
      sessionEngine: async () => ({ engineRef: refs.at(-1) ?? null, contextDigest }),
      saveEngineRef: async (_scope: unknown, _id: string, ref: string | null, digest: string | null) => {
        refs.push(ref);
        contextDigest = digest;
      },
      deleteSession: async (_scope: unknown, _id: string, release: () => Promise<void>) => { await release(); },
    } as unknown as RuntimeStore;

    const harness = createStubHarness();
    const gateway = new StubGatewayClient();
    let sandboxStops = 0;

    const owner = new SessionEngines(
      store,
      root,
      gateway,
      new HarnessRegistry([harness.plugin]),
      async ({ callback }): Promise<OpenSessionSandbox> => ({
        directories,
        hostWorkspace: directories.workspace,
        hostState: directories.state,
        gatewayBaseUrl: gatewayBaseUrl + "/v1",
        callbackBaseUrl: `http://${callback.host}:${callback.port}`,
        spawn(): HarnessProcess {
          throw new Error("In-memory stub plugin does not spawn processes");
        },
        async stop() {
          sandboxStops += 1;
        },
      }),
      async (_scope, _id, operation) => operation(),
      {
        async sessionChannelCommand() {},
        async withBusinessCallback() {},
      },
      error => { throw error; },
    );

    const options = {
      config: resolvedModel(
        "public-model",
        "fixture",
        { apiBase: gatewayBaseUrl, apiKey: "host-only-key", provider: "custom_openai" },
        { type: "chat", connection: "fixture", model: "native-model" },
      ),
      plugin: owner.plugin("stub"),
      skills: [],
      tools: [],
      prompt: () => ({ system: "Use the test model." }),
      previousContext: async () => null,
      limits: codeLimitsSchema.parse({}),
      language: "en",
      engineTools: false,
      signal: new AbortController().signal,
    };

    return {
      id, scope, human, background, delegated, refs, store, harness, gateway, owner, options,
      setActiveRunId(next: string | null) { activeRunId = next; },
      sandboxStops: () => sandboxStops,
    };
  }

  it("refreshes the model lease in place and respawns only when launch model limits change", async () => {
    const { id, scope, harness, gateway, owner, options } = createHarnessFixture();
    try {
      const opened = await owner.open(scope, id, options);
      const refreshed = await owner.open(scope, id, {
        ...options,
        config: {
          ...options.config,
          extraHeaders: { "X-Model": "next" },
          reasoningPlan: { "openai-chat-completions": { kind: "standard", selected: "low", actual: "low", levels: ["low"] } },
          additionalRequestParameters: { stop: ["next"], reasoning_effort: null },
        },
      });
      expect(refreshed.handle).toBe(opened.handle);
      expect(refreshed.lease).toEqual(opened.lease);
      expect(gateway.replace).toHaveBeenCalledWith(opened.lease, {
        "public-model": expect.objectContaining({
          litellm_params: expect.objectContaining({ extra_headers: { "X-Model": "next" } }),
          model_info: expect.objectContaining({
            reasoning_plan: refreshed.leaseEntry.model_info.reasoning_plan,
            additional_request_parameters: { stop: ["next"], reasoning_effort: null },
          }),
        }),
      });

      const resized = await owner.open(scope, id, { ...options, config: { ...options.config, contextWindow: 4096 } });
      expect(resized.handle).not.toBe(opened.handle);
      expect(resized.handle.engineRef).not.toBe(opened.handle.engineRef);
      expect(resized.lease.id).not.toBe(opened.lease.id);
      expect(harness.closedRefs).toEqual([opened.handle.engineRef]);
    } finally {
      await owner.close();
    }
  });

  it("retains direct user sessions until idle expires and cancels the timer on admission", async () => {
    const { id, scope, human, gateway, owner, options } = createHarnessFixture();
    try {
      await owner.open(scope, id, options);
      const released = gateway.waitForNextRelease();
      vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
      await owner.settled(scope, human, false);
      owner.admitted(scope, id);
      await vi.advanceTimersByTimeAsync(10 * 60 * 1000);
      expect(owner.needsOpen(scope, id)).toBe(false);

      await owner.settled(scope, human, false);
      await vi.advanceTimersByTimeAsync(10 * 60 * 1000 - 1);
      expect(owner.needsOpen(scope, id)).toBe(false);

      await vi.advanceTimersByTimeAsync(1);
      vi.useRealTimers();
      await released;
      expect(owner.needsOpen(scope, id)).toBe(true);
    } finally {
      vi.useRealTimers();
      await owner.close();
    }
  });

  it("releases background runs immediately when idle and delegated runs only after matching delivery", async () => {
    const { id, scope, background, delegated, owner, options, setActiveRunId } = createHarnessFixture();
    try {
      await owner.open(scope, id, options);
      await owner.settled(scope, background, true);
      expect(owner.needsOpen(scope, id)).toBe(false);
      await owner.settled(scope, background, false);
      expect(owner.needsOpen(scope, id)).toBe(true);

      await owner.open(scope, id, options);
      await owner.settled(scope, delegated, false);
      expect(owner.needsOpen(scope, id)).toBe(false);
      await owner.delivered(scope, id, "older-run", async () => false);
      await owner.delivered(scope, id, "run", async () => true);
      setActiveRunId("follow-up");
      await owner.delivered(scope, id, "run", async () => false);
      expect(owner.needsOpen(scope, id)).toBe(false);
      setActiveRunId(null);
      await owner.delivered(scope, id, "run", async () => false);
      expect(owner.needsOpen(scope, id)).toBe(true);
    } finally {
      await owner.close();
    }
  });

  it("hands history to an engine that cannot import it as text, until a turn has taken it in", async () => {
    const { id, scope, harness, owner, options } = createHarnessFixture();
    const plain = { ...options.plugin, importsHistory: false };
    const history: RuntimeMessage[] = [{ role: "user", content: "Earlier question", timestamp: 1 }];
    try {
      const opened = await owner.open(scope, id, { ...options, plugin: plain, previousContext: async () => history });
      expect(harness.openRequests[0]).toMatchObject({ engineRef: null, previousContext: null });
      expect(opened.handoff).toContain("User: Earlier question");

      // Released before any turn took the handover in: the next open starts the native session again from the database.
      await owner.release(scope, id);
      const again = await owner.open(scope, id, { ...options, plugin: plain, previousContext: async () => history });
      expect(harness.openRequests[1]).toMatchObject({ engineRef: null });
      expect(again.handoff).toContain("User: Earlier question");

      // Taken in: later opens resume the native session without handing anything over again.
      owner.handoffTaken(scope, id);
      await owner.release(scope, id);
      const resumed = await owner.open(scope, id, { ...options, plugin: plain, previousContext: async () => history });
      expect(harness.openRequests[2]).toMatchObject({ engineRef: again.handle.engineRef });
      expect(resumed.handoff).toBeUndefined();
    } finally {
      await owner.close();
    }
  });

  it("rebuilds a session with previousContext when the plugin reports NativeSessionMissing", async () => {
    const { id, scope, refs, harness, owner, options, sandboxStops } = createHarnessFixture();
    const warn = vi.spyOn(runtimeLogger, "warn");
    const info = vi.spyOn(runtimeLogger, "info");
    try {
      const opened = await owner.open(scope, id, options);
      await owner.release(scope, id);
      harness.missingRefs.add(opened.handle.engineRef);
      const recovered: RuntimeMessage[] = [{ role: "user", content: "Recovered database context", timestamp: Date.now() }];

      const rebuilt = await owner.open(scope, id, {
        ...options,
        previousContext: async () => recovered,
      });
      expect(refs).toEqual([opened.handle.engineRef, null, rebuilt.handle.engineRef]);
      expect(rebuilt.handle.engineRef).not.toBe(opened.handle.engineRef);
      expect(owner.needsOpen(scope, id)).toBe(false);
      expect(harness.openRequests.map(request => ({
        engineRef: request.engineRef,
        previousContext: request.previousContext,
      }))).toEqual([
        { engineRef: null, previousContext: null },
        { engineRef: opened.handle.engineRef, previousContext: null },
        { engineRef: null, previousContext: recovered },
      ]);
      expect(sandboxStops()).toBe(2);
      expect(warn).toHaveBeenCalledWith(`NATIVE_SESSION_REBUILT stub ${opened.handle.engineRef} -> ${rebuilt.handle.engineRef}`);
      expect(info).not.toHaveBeenCalledWith(expect.stringContaining("NATIVE_SESSION_REBUILT"));
    } finally {
      warn.mockRestore();
      info.mockRestore();
      await owner.close();
    }
  });

  it("reuses warm sessions across reordered identical tools and invalidates the native reference when tools change", async () => {
    const { id, scope, refs, harness, owner, options } = createHarnessFixture();
    const toolA = { name: "alpha", description: "A", parameters: { type: "object" as const } };
    const toolB = { name: "beta", description: "B", parameters: { type: "object" as const } };
    const warn = vi.spyOn(runtimeLogger, "warn");
    const info = vi.spyOn(runtimeLogger, "info");
    try {
      const opened = await owner.open(scope, id, { ...options, tools: [toolA, toolB] });
      const reordered = await owner.open(scope, id, { ...options, tools: [toolB, toolA] });
      expect(reordered.handle).toBe(opened.handle);
      expect(harness.openRequests).toHaveLength(1);

      // Removing a tool breaks warm reuse so the engine reopens with the updated tool surface.
      const shrunk = await owner.open(scope, id, { ...options, tools: [toolA] });
      expect(shrunk.handle).not.toBe(opened.handle);
      expect(shrunk.handle.engineRef).not.toBe(opened.handle.engineRef);
      expect(harness.closedRefs).toEqual([opened.handle.engineRef]);

      // A plugin can also reject a resume whose runtime fingerprint still matches.
      await owner.release(scope, id);
      harness.rebuildRefs.set(shrunk.handle.engineRef, "tools-changed");
      const recovered: RuntimeMessage[] = [{ role: "user", content: "Prior conversation", timestamp: Date.now() }];
      const rebuilt = await owner.open(scope, id, {
        ...options,
        tools: [toolA],
        previousContext: async () => recovered,
      });
      expect(rebuilt.handle.engineRef).not.toBe(shrunk.handle.engineRef);
      expect(refs).toEqual([opened.handle.engineRef, null, shrunk.handle.engineRef, null, rebuilt.handle.engineRef]);
      expect(harness.openRequests.at(-1)?.previousContext).toEqual(recovered);
      expect(info).toHaveBeenCalledWith(
        `NATIVE_SESSION_REBUILT reason=tools-changed stub ${shrunk.handle.engineRef} -> ${rebuilt.handle.engineRef}`,
      );
      expect(warn).not.toHaveBeenCalledWith(expect.stringContaining("NATIVE_SESSION_REBUILT"));
    } finally {
      warn.mockRestore();
      info.mockRestore();
      await owner.close();
    }
  });

  it("rebuilds with previousContext on next open after markContextOutdated is called (idle or during an active run)", async () => {
    const { id, scope, harness, owner, options } = createHarnessFixture();
    try {
      const opened = await owner.open(scope, id, options);
      const updatedContext: RuntimeMessage[] = [{ role: "user", content: "[Agent notification: session-notice]\nDone in drawer", timestamp: Date.now() }];

      // Idle engine is released immediately so the next open rebuilds from previousContext.
      await owner.markContextOutdated(scope, id);
      expect(harness.closedRefs).toEqual([opened.handle.engineRef]);

      const rebuilt = await owner.open(scope, id, {
        ...options,
        previousContext: async () => updatedContext,
      });
      expect(rebuilt.handle).not.toBe(opened.handle);
      expect(harness.openRequests.at(-1)?.previousContext).toEqual(updatedContext);

      // Active run is NOT interrupted while running, then released on settle so the next run rebuilds.
      owner.beginRun(scope, id, "run-1");
      await owner.markContextOutdated(scope, id);
      expect(harness.closedRefs).toHaveLength(1);
      owner.endRun(scope, id);
      await owner.settled(scope, { sessionId: id, channel: undefined }, true);
      expect(harness.closedRefs).toEqual([opened.handle.engineRef, rebuilt.handle.engineRef]);

      // A notice arriving between open(runId) and beginRun() must not release the engine before the turn starts.
      const bound = await owner.open(scope, id, { ...options, runId: "run-2" });
      await owner.markContextOutdated(scope, id);
      expect(harness.closedRefs).toHaveLength(2);
      owner.beginRun(scope, id, "run-2");
      owner.endRun(scope, id);
      await owner.settled(scope, { sessionId: id, channel: undefined }, true);
      expect(harness.closedRefs).toEqual([opened.handle.engineRef, rebuilt.handle.engineRef, bound.handle.engineRef]);
    } finally {
      await owner.close();
    }
  });

  it.each([false, true])("keeps a notice's persisted invalidation during native open (rebuilding=%s)", async (rebuilding) => {
    const { id, scope, refs, store, harness, owner, options } = createHarnessFixture();
    const prior: RuntimeMessage = { role: "user", content: "Earlier question", timestamp: 1 };
    const notice: RuntimeMessage = {
      role: "user", content: "[Agent notification: session-notice]\nDone in drawer", timestamp: 2,
    };
    let history = [prior];
    const previousContext = async () => history;
    const request = { ...options, previousContext, prompt: () => ({ system: "Updated prompt" }) };
    try {
      if (rebuilding) await owner.open(scope, id, options);
      const nativeOpen = harness.plugin.open.bind(harness.plugin);
      vi.spyOn(harness.plugin, "open").mockImplementationOnce(async (openRequest) => {
        // A recorded notice clears the stored native reference and invalidates the engine.
        history = [prior, notice];
        await store.saveEngineRef(scope, id, null, null);
        await owner.markContextOutdated(scope, id);
        return nativeOpen(openRequest);
      });

      const opened = await owner.open(scope, id, request);
      expect(harness.openRequests.at(-1)?.previousContext).toEqual([prior]);
      expect(await store.sessionEngine(scope, id)).toEqual({ engineRef: null, contextDigest: null });
      expect(refs).not.toContain(opened.handle.engineRef);

      owner.beginRun(scope, id, "run-1");
      owner.endRun(scope, id);
      await owner.settled(scope, { sessionId: id, channel: undefined }, true);
      const rebuilt = await owner.open(scope, id, request);
      expect(harness.closedRefs).toContain(opened.handle.engineRef);
      expect(harness.openRequests.at(-1)).toMatchObject({ engineRef: null, previousContext: [prior, notice] });
      expect(refs.at(-1)).toBe(rebuilt.handle.engineRef);
    } finally {
      await owner.close();
    }
  });

  it.each([false, true])("rebuilds across unselected, selected and unselected turns (cold=%s)", async (cold) => {
    const { id, scope, refs, harness, owner, options } = createHarnessFixture();
    const history: RuntimeMessage[] = [{ role: "user", content: "Prior question", timestamp: 1 }];
    const mounted = {
      ...options,
      skills: [{ name: "fixture-skill", directory: "/skills/fixture-skill", digest: "a".repeat(64) }],
      previousContext: async () => history,
    };
    const document = "---\nname: fixture-skill\ndescription: Fixture\n---\nTurn-only method.";
    try {
      const first = await owner.open(scope, id, mounted);
      expect((await owner.open(scope, id, mounted)).handle).toBe(first.handle);
      if (cold) await owner.release(scope, id);
      const second = await owner.open(scope, id, {
        ...mounted,
        prompt: () => ({ system: preloadedSkillDocument("fixture-skill", "/skills/fixture-skill", document, true)
          + "\n\n" + options.prompt().system }),
      });
      if (cold) await owner.release(scope, id);
      const third = await owner.open(scope, id, mounted);
      expect(harness.openRequests.map(({ prompt }) => prompt.system)).toEqual([
        "Use the test model.",
        expect.stringMatching(/explicitly selected this skill for this turn[\s\S]*Turn-only method/),
        "Use the test model.",
      ]);
      expect(harness.openRequests.map(({ engineRef, previousContext }) => [engineRef, previousContext]))
        .toEqual([[null, history], [null, history], [null, history]]);
      expect(refs).toEqual([first.handle.engineRef, null, second.handle.engineRef, null, third.handle.engineRef]);
      expect(new Set(refs.filter(Boolean)).size).toBe(3);
      if (cold) {
        await owner.release(scope, id);
        expect((await owner.open(scope, id, mounted)).handle.engineRef).toBe(third.handle.engineRef);
      }
    } finally {
      await owner.close();
    }
  });

  it("removes the whole session sandbox, read-only uploaded inputs included, when the session is deleted", async () => {
    const { id, scope, owner } = createHarnessFixture();
    const sandbox = sessionSandboxDirectory(root, scope, id);
    await writeUserAttachment(join(sandbox, "workspace"), "report.xlsx", Buffer.from("data"));
    await owner.remove(scope, id);
    await expect(access(sandbox)).rejects.toMatchObject({ code: "ENOENT" });
  });
});
