import { readFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { Duplex, PassThrough } from "node:stream";
import { describe, expect, it } from "vitest";
import { codeLimitsSchema } from "@ontomato/contracts/agent-runtime-code";
import { runtimeRunDetailSchema } from "@ontomato/contracts/agent-runtime-details";
import { runtimeUsageUpdateSchema } from "@ontomato/contracts/agent-runtime-events";
import { EngineTurn, type TurnEvent } from "../../../engine-turn";
import {
  NativeSessionMissing,
  type HarnessFact,
  type HarnessOpenRequest,
  type HarnessProcess,
  type HarnessTurnHost,
  type HarnessTurnInput,
} from "../../contract";
import { describeOpenCodeTool, OPENCODE_NATIVE_TOOLS, OpenCodeEvents } from "../events";
import { createOpenCodePlugin, openCodePlugin } from "../index";
import { promptPayload } from "../items";
import { deferred, OpenCodeHttpError, type OpenCodeSseEvent } from "../transport";

function loadFixture(name: string): OpenCodeSseEvent[] {
  return readFileSync(new URL(`./fixtures/${name}`, import.meta.url), "utf8")
    .trim()
    .split("\n")
    .map((line) => JSON.parse(line) as OpenCodeSseEvent);
}

const makeInput = (id: string, content: string, context: string | null = null): HarnessTurnInput => ({
  id,
  context,
  message: { role: "user", content, timestamp: 1 },
});

interface MockChannelPair {
  readonly hostSide: Duplex;
  readonly sendToHost: (frame: object) => void;
  readonly onHostFrame: (handler: (frame: Record<string, unknown>) => void) => void;
  readonly close: () => void;
}

function createChannelPair(): MockChannelPair {
  const toHost = new PassThrough();
  const fromHost = new PassThrough();
  const hostSide = Duplex.from({ writable: fromHost, readable: toHost });
  return {
    hostSide,
    sendToHost: (frame) => {
      toHost.write(JSON.stringify(frame) + "\n");
    },
    onHostFrame: (handler) => {
      createInterface({ input: fromHost }).on("line", (line) => {
        if (!line.trim()) return;
        handler(JSON.parse(line) as Record<string, unknown>);
      });
    },
    close: () => {
      toHost.end();
      fromHost.end();
    },
  };
}

interface HttpCall {
  readonly id: number;
  readonly method: string;
  readonly path: string;
  readonly body: unknown;
}

function createMockHarness(
  onHttp: (call: HttpCall, reply: (status: number, body?: unknown) => void, send: (frame: object) => void) => void,
  onToolReply?: (frame: Record<string, unknown>) => void,
) {
  const pair = createChannelPair();
  const done = deferred<number | null>();
  const httpCalls: HttpCall[] = [];
  const initFrames: unknown[] = [];
  let killCount = 0;

  const proc: HarnessProcess = {
    stdin: new PassThrough(),
    stdout: new PassThrough(),
    stderr: new PassThrough(),
    channel: pair.hostSide,
    exited: done.promise,
    kill() {
      killCount += 1;
      pair.close();
      done.resolve(null);
    },
  };

  pair.onHostFrame((frame) => {
    if (frame.type === "init") {
      initFrames.push(frame.data);
      pair.sendToHost({ type: "ready", version: "2.5.1", workspace: "/workspace" });
      return;
    }
    if (frame.type === "http") {
      const call: HttpCall = {
        id: frame.id as number,
        method: frame.method as string,
        path: frame.path as string,
        body: frame.body,
      };
      httpCalls.push(call);
      onHttp(
        call,
        (status, body = null) => pair.sendToHost({ type: "http_result", id: call.id, status, body }),
        pair.sendToHost,
      );
      return;
    }
    onToolReply?.(frame);
  });

  function open(engineRef: string | null = null, overrides: Partial<HarnessOpenRequest> = {}) {
    return openCodePlugin.open({
      sessionId: "session",
      domainId: "domain",
      engineRef,
      previousContext: null,
      sandbox: { spawn: () => proc },
      model: {
        model: "conformance-lease",
        baseUrl: "http://127.0.0.1:9999/v1",
        contextWindow: 128000,
        maxOutputTokens: 4096,
        token: "lease-token",
      },
      directories: { workspace: "/workspace", state: "/native", skills: [] },
      prompt: { system: "Platform fixture instructions." },
      engineTools: false,
      language: "en",
      tools: [
        {
          name: "platform_probe",
          description: "Read a fixture value.",
          parameters: {
            type: "object",
            properties: { value: { type: "string" } },
            required: ["value"],
            additionalProperties: false,
          },
        },
      ],
      limits: codeLimitsSchema.parse({}),
      signal: new AbortController().signal,
      ...overrides,
    });
  }

  return { open, httpCalls, initFrames, sendToHost: pair.sendToHost, proc, getKillCount: () => killCount };
}

function replayThroughTurn(
  events: OpenCodeSseEvent[],
  sendToHost: (frame: object) => void,
  idRewrites: Record<string, string> = {},
) {
  for (const raw of events) {
    const cloned = structuredClone(raw);
    if (cloned.data && typeof cloned.data.inboxID === "string" && cloned.data.inboxID in idRewrites) {
      cloned.data.inboxID = idRewrites[cloned.data.inboxID];
    }
    sendToHost({ type: "sse", event: cloned });
  }
}

function assertUsageSchemaValid(events: TurnEvent[]) {
  const usageEvents = events.filter((e): e is Extract<TurnEvent, { type: "usage_updated" }> => e.type === "usage_updated");
  for (const event of usageEvents) {
    expect(() => runtimeUsageUpdateSchema.parse({ ...event.usage, messageId: null })).not.toThrow();
  }
  return usageEvents;
}

function assertDetailSchemaValid(events: TurnEvent[]) {
  const detailEvents = events.filter((e): e is Extract<TurnEvent, { type: "run_detail" }> => e.type === "run_detail");
  for (const event of detailEvents) {
    expect(() => runtimeRunDetailSchema.parse(event.detail)).not.toThrow();
  }
  return detailEvents;
}

describe("OpenCode adapter replay unit tests", () => {
  it("replays recorded plain-answer fixture with reasoning, text, model call boundaries, and validated usage values", async () => {
    const fixtureEvents = loadFixture("plain-answer.jsonl");
    let capturedPromptId = "";
    const mock = createMockHarness((call, reply, send) => {
      if (call.method === "POST" && call.path === "/api/session") {
        reply(200, { data: { id: "ses_fixture", model: { providerID: "ontomato", id: "conformance-lease" } } });
      } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
        capturedPromptId = (call.body as { id: string }).id;
        reply(200, { data: { id: capturedPromptId } });
        replayThroughTurn(fixtureEvents, send, { msg_onto_1_opening: capturedPromptId });
      } else {
        reply(200, { data: [] });
      }
    });

    const session = await mock.open();
    try {
      const facts: HarnessFact[] = [];
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      const result = await session.startTurn({
        runId: "run-1",
        input: makeInput("opening", "Hello"),
        context: null,
        host: {
          emit: async (fact) => {
            facts.push(fact);
            await engineTurn.fact(fact);
          },
          invokeTool: async () => { throw new Error("Unexpected tool call"); },
        },
      });
      await engineTurn.finish(result.stopReason);

      expect(result).toEqual({ stopReason: "stop", errorMessage: null });
      expect(facts.map((f) => f.type)).toEqual([
        "input_consumed",
        "model_call_start",
        "thinking_delta",
        "thinking_end",
        "text_delta",
        "text_end",
        "model_call_end",
        "usage",
      ]);
      expect(turnEvents.filter((e) => e.type === "input_consumed")).toEqual([
        { type: "input_consumed", inputId: "opening" },
      ]);
      expect(turnEvents.filter((e) => e.type === "turn_start" || e.type === "turn_end").map((e) => e.type)).toEqual([
        "turn_start",
        "turn_end",
      ]);
      const usageEvents = assertUsageSchemaValid(turnEvents);
      expect(usageEvents).toEqual([
        {
          type: "usage_updated",
          usage: {
            last: { input: 14, output: 5, cacheRead: 0, cacheWrite: 0, reasoning: 0, totalTokens: 19 },
            total: null,
            turn: "msg_asst_1",
          },
        },
      ]);
      const ended = turnEvents.filter((e) => e.type === "message_end");
      expect(ended).toHaveLength(1);
      expect(ended[0]?.type === "message_end" && ended[0].message.role === "assistant" && ended[0].message.content).toEqual([
        { type: "thinking", thinking: "Thinking first." },
        { type: "text", text: "The fixture answer" },
      ]);
    } finally {
      await session.close();
    }
  });

  it("replays recorded platform-tool fixture with two tools in one message and no empty extra assistant message", async () => {
    const fixtureEvents = loadFixture("platform-tool.jsonl");
    const toolReplies: Record<string, unknown>[] = [];
    let promptId = "";
    const preToolEvents = fixtureEvents.slice(0, fixtureEvents.findIndex((e) => e.type === "session.tool.success"));
    const postToolEvents = fixtureEvents.slice(fixtureEvents.findIndex((e) => e.type === "session.tool.success"));

    const mock = createMockHarness(
      (call, reply, send) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_fixture" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
          promptId = (call.body as { id: string }).id;
          reply(200, { data: { id: promptId } });
          replayThroughTurn(preToolEvents, send, { msg_onto_2_tools: promptId });
          send({ type: "tool_invoke", id: 1, callId: "call_1", toolName: "platform_probe", args: { value: "first" } });
          send({ type: "tool_invoke", id: 2, callId: "call_2", toolName: "platform_probe", args: { value: "second" } });
        } else {
          reply(200, { data: [] });
        }
      },
      (frame) => {
        if (frame.type === "tool_result") {
          toolReplies.push(frame);
          if (toolReplies.length === 2) {
            replayThroughTurn(postToolEvents, mock.sendToHost, { msg_onto_2_tools: promptId });
          }
        }
      },
    );

    const session = await mock.open();
    try {
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      const result = await session.startTurn({
        runId: "run-2",
        input: makeInput("opening", "Run two tools"),
        context: null,
        host: {
          emit: (fact) => engineTurn.fact(fact),
          invokeTool: async ({ toolName, args }) => ({
            isError: false,
            result: { content: [{ type: "text", text: `Returned ${String(args.value)}` }], details: { data: { toolName } } },
          }),
        },
      });
      await engineTurn.finish(result.stopReason);

      expect(result).toEqual({ stopReason: "stop", errorMessage: null });
      expect(turnEvents.filter((e) => e.type === "turn_start" || e.type === "turn_end").map((e) => e.type)).toEqual([
        "turn_start",
        "turn_end",
        "turn_start",
        "turn_end",
      ]);
      // Exactly 2 assistant messages (1 tool-call message + 1 final answer message), never an empty message on late step.ended.
      const assistantMessages = turnEvents
        .filter((e): e is Extract<TurnEvent, { type: "message_end" }> => e.type === "message_end")
        .map((e) => e.message)
        .filter((m) => m.role === "assistant");
      expect(assistantMessages).toHaveLength(2);
      expect(assistantMessages[0]!.stopReason).toBe("toolUse");
      expect(assistantMessages[0]!.content).toHaveLength(2);
      expect(assistantMessages[1]!.stopReason).toBe("stop");
      expect(assistantMessages[1]!.content).toEqual([{ type: "text", text: "Both tools done" }]);

      const started = turnEvents.filter((e) => e.type === "tool_execution_start");
      expect(started.map((e) => ({ id: e.toolCallId, name: e.toolName, value: e.args.value, display: e.display }))).toEqual([
        { id: "call_1", name: "platform_probe", value: "first", display: { kind: "other" } },
        { id: "call_2", name: "platform_probe", value: "second", display: { kind: "other" } },
      ]);
      expect(turnEvents.filter((e) => e.type === "tool_execution_end")).toHaveLength(2);
      const usageEvents = assertUsageSchemaValid(turnEvents);
      expect(usageEvents).toHaveLength(2);
      expect(usageEvents[0]!.usage).toEqual({
        last: { input: 14, output: 5, cacheRead: 0, cacheWrite: 0, reasoning: 0, totalTokens: 19 },
        total: null,
        turn: "msg_asst_1",
      });
      expect(usageEvents[1]!.usage).toEqual({
        last: { input: 14, output: 5, cacheRead: 0, cacheWrite: 0, reasoning: 0, totalTokens: 19 },
        total: null,
        turn: "msg_asst_2",
      });
    } finally {
      await session.close();
    }
  });

  it("omits steer and delivers late inputs cleanly on the next turn without residual inbox items or duplicates", async () => {
    const fixtureEvents = loadFixture("steer-during-tool.jsonl");
    const deliveredPrompts: string[] = [];
    let toolStarted!: () => void;
    let releaseTool!: () => void;
    const onToolStarted = new Promise<void>((r) => { toolStarted = r; });
    const toolGate = new Promise<void>((r) => { releaseTool = r; });

    const mock = createMockHarness(
      (call, reply, send) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_fixture" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
          const body = call.body as { id: string; text: string; delivery?: string };
          expect(body.delivery).toBeUndefined();
          deliveredPrompts.push(body.text);
          reply(200, { data: { id: body.id } });
          if (deliveredPrompts.length === 1) {
            send({ type: "sse", event: { type: "session.inbox.delivered", data: { sessionID: "ses_fixture", inboxID: body.id } } });
            send({ type: "sse", event: { type: "session.step.started", data: { sessionID: "ses_fixture", assistantMessageID: "msg_1" } } });
            send({ type: "sse", event: { type: "session.tool.input.started", data: { sessionID: "ses_fixture", id: "call_hold", name: "platform_probe" } } });
            send({ type: "sse", event: { type: "session.tool.called", data: { sessionID: "ses_fixture", id: "call_hold", input: { value: "hold" } } } });
            send({ type: "sse", event: { type: "session.step.streamed", data: { sessionID: "ses_fixture", assistantMessageID: "msg_1" } } });
            send({ type: "tool_invoke", id: 1, callId: "call_hold", toolName: "platform_probe", args: { value: "hold" } });
          } else {
            send({ type: "sse", event: { type: "session.inbox.delivered", data: { sessionID: "ses_fixture", inboxID: body.id } } });
            send({ type: "sse", event: { type: "session.step.started", data: { sessionID: "ses_fixture", assistantMessageID: "msg_3" } } });
            send({ type: "sse", event: { type: "session.text.delta", data: { sessionID: "ses_fixture", assistantMessageID: "msg_3", ordinal: 0, delta: "Next turn answer" } } });
            send({ type: "sse", event: { type: "session.text.ended", data: { sessionID: "ses_fixture", assistantMessageID: "msg_3", ordinal: 0, text: "Next turn answer" } } });
            send({ type: "sse", event: { type: "session.step.ended", data: { sessionID: "ses_fixture", assistantMessageID: "msg_3", finish: "stop" } } });
            send({ type: "sse", event: { type: "session.execution.succeeded", data: { sessionID: "ses_fixture" } } });
          }
        } else {
          reply(200, { data: [] });
        }
      },
      (frame) => {
        if (frame.type === "tool_result") {
          mock.sendToHost({
            type: "sse",
            event: {
              type: "session.tool.success",
              data: { sessionID: "ses_fixture", id: "call_hold", content: [{ type: "text", text: "Returned hold" }] },
            },
          });
          mock.sendToHost({
            type: "sse",
            event: { type: "session.step.ended", data: { sessionID: "ses_fixture", assistantMessageID: "msg_1", finish: "tool-calls" } },
          });
          mock.sendToHost({
            type: "sse",
            event: { type: "session.step.started", data: { sessionID: "ses_fixture", assistantMessageID: "msg_2" } },
          });
          mock.sendToHost({
            type: "sse",
            event: { type: "session.text.ended", data: { sessionID: "ses_fixture", assistantMessageID: "msg_2", ordinal: 0, text: "First turn done" } },
          });
          mock.sendToHost({
            type: "sse",
            event: { type: "session.step.ended", data: { sessionID: "ses_fixture", assistantMessageID: "msg_2", finish: "stop" } },
          });
          mock.sendToHost({
            type: "sse",
            event: { type: "session.execution.succeeded", data: { sessionID: "ses_fixture" } },
          });
        }
      },
    );

    const session = await mock.open();
    try {
      expect(session.steer).toBeUndefined();
      const firstEvents: TurnEvent[] = [];
      const firstTurn = new EngineTurn(async (event) => { firstEvents.push(event); }, openCodePlugin, "conformance-lease");
      const firstPromise = session.startTurn({
        runId: "run-3a",
        input: makeInput("opening", "Start held tool"),
        context: null,
        host: {
          emit: (fact) => firstTurn.fact(fact),
          invokeTool: async ({ onUpdate }) => {
            toolStarted();
            onUpdate({ text: "working..." });
            await toolGate;
            return { isError: false, result: { content: [{ type: "text", text: "Returned hold" }], details: {} } };
          },
        },
      });
      await onToolStarted;
      releaseTool();
      const firstResult = await firstPromise;
      await firstTurn.finish(firstResult.stopReason);
      expect(firstResult).toEqual({ stopReason: "stop", errorMessage: null });
      expect(firstEvents.filter((e) => e.type === "input_consumed").map((e) => e.inputId)).toEqual(["opening"]);
      expect(firstEvents.filter((e) => e.type === "tool_execution_update")).toHaveLength(1);

      const secondEvents: TurnEvent[] = [];
      const secondTurn = new EngineTurn(async (event) => { secondEvents.push(event); }, openCodePlugin, "conformance-lease");
      const secondResult = await session.startTurn({
        runId: "run-3b",
        input: makeInput("later", "Later input during tool", "New host context"),
        context: null,
        host: {
          emit: (fact) => secondTurn.fact(fact),
          invokeTool: async () => { throw new Error("unexpected"); },
        },
      });
      await secondTurn.finish(secondResult.stopReason);
      expect(secondResult).toEqual({ stopReason: "stop", errorMessage: null });
      expect(secondEvents.filter((e) => e.type === "input_consumed").map((e) => e.inputId)).toEqual(["later"]);
      expect(deliveredPrompts).toEqual(["Start held tool", "New host context\n\nLater input during tool"]);
      expect(mock.httpCalls.some((c) => c.method === "DELETE" && c.path.includes("/inbox/"))).toBe(false);
    } finally {
      await session.close();
    }

    // Also replay the recorded native inbox delivery sequence directly through OpenCodeEvents to verify
    // delivered receipts stay authoritative and are never reversed by a 204 DELETE response.
    const replayFacts: HarnessFact[] = [];
    const events = new OpenCodeEvents(async (fact) => { replayFacts.push(fact); }, "ses_fixture");
    events.registerInput("msg_onto_3_open", "opening");
    events.registerInput("msg_onto_4_steer", "steered");
    for (const frame of fixtureEvents) {
      await events.event(frame);
    }
    expect(events.isDelivered("msg_onto_3_open")).toBe(true);
    expect(events.isDelivered("msg_onto_4_steer")).toBe(true);
    expect(events.undeliveredInboxIds()).toEqual([]);
    expect(replayFacts.filter((f) => f.type === "input_consumed").map((f) => f.inputId)).toEqual(["opening", "steered"]);
  });

  it("handles whole-turn AbortSignal racing into platform tool and interrupt without killing engine or skipping query resume=false", async () => {
    const fixtureEvents = loadFixture("cancel-during-tool.jsonl");
    const splitIndex = fixtureEvents.findIndex((e) => e.type === "session.tool.failed");
    const beforeInterrupt = fixtureEvents.slice(0, splitIndex);
    const afterInterrupt = fixtureEvents.slice(splitIndex);

    let openId = "";
    let entered!: () => void;
    const toolEntered = new Promise<void>((r) => { entered = r; });
    const eventOrder: string[] = [];
    let interruptCall: HttpCall | undefined;

    const mock = createMockHarness(
      (call, reply, send) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_fixture" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
          openId = (call.body as { id: string }).id;
          reply(200, { data: { id: openId } });
          replayThroughTurn(beforeInterrupt, send, { msg_onto_5_cancel: openId });
          send({ type: "tool_invoke", id: 1, callId: "call_cancel", toolName: "platform_probe", args: { value: "cancel" } });
        } else if (call.method === "POST" && call.path.startsWith("/api/session/ses_fixture/interrupt")) {
          interruptCall = call;
          eventOrder.push("http_interrupt");
          // Delay HTTP interrupt reply slightly so the platform tool's abort rejection arrives first.
          setTimeout(() => {
            reply(200, { interrupted: true });
            replayThroughTurn(afterInterrupt, send, { msg_onto_5_cancel: openId });
          }, 15);
        } else if (call.method === "DELETE" && call.path.startsWith("/api/session/ses_fixture/inbox/")) {
          // Even if OpenCode returns 204 for any inbox cancel, already-delivered opening input must not be cancelled.
          throw new Error(`Must not cancel already-delivered inbox item: ${call.path}`);
        } else {
          reply(200, { data: [] });
        }
      },
      (frame) => {
        if (frame.type === "tool_cancel") eventOrder.push("tool_cancel");
      },
    );

    const session = await mock.open();
    try {
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      // Mirror runtime.ts:965-976: one AbortController aborts both the platform tool signal and handle.interrupt().
      const turnAbort = new AbortController();
      let cancelling: Promise<void> | undefined;
      turnAbort.signal.addEventListener(
        "abort",
        () => {
          cancelling = session.interrupt!();
        },
        { once: true },
      );

      const invokeTool: HarnessTurnHost["invokeTool"] = async ({ signal }) => {
        const combined = AbortSignal.any([turnAbort.signal, signal]);
        entered();
        await new Promise<void>((_resolve, reject) => {
          combined.addEventListener(
            "abort",
            () => {
              eventOrder.push("tool_rejected");
              reject(combined.reason ?? new Error("aborted"));
            },
            { once: true },
          );
        });
        throw new Error("unreachable");
      };
      const turnPromise = session.startTurn({
        runId: "run-4",
        input: makeInput("opening", "Start cancellable tool"),
        context: null,
        host: { emit: (fact) => engineTurn.fact(fact), invokeTool },
      });
      await toolEntered;
      turnAbort.abort(new Error("user cancelled"));
      await cancelling;
      const result = await turnPromise;
      await engineTurn.finish(result.stopReason);

      expect(result).toEqual({ stopReason: "aborted", errorMessage: null });
      expect(interruptCall?.path).toBe("/api/session/ses_fixture/interrupt?resume=false");
      expect(interruptCall?.body).toBeUndefined();
      // Engine process must NOT be killed during native interruption.
      expect(mock.getKillCount()).toBe(0);
      // Even though the tool rejected immediately from turnAbort, HTTP interrupt ran before any tool_cancel.
      expect(eventOrder[0]).toBe("http_interrupt");
      expect(eventOrder.indexOf("http_interrupt")).toBeLessThan(
        eventOrder.includes("tool_cancel") ? eventOrder.indexOf("tool_cancel") : Number.POSITIVE_INFINITY,
      );
      expect(turnEvents.filter((e) => e.type === "tool_execution_start")).toHaveLength(1);
      expect(turnEvents.filter((e) => e.type === "tool_execution_end")).toEqual([]);
      // Late session.step.failed after tool_start must NOT open an extra empty assistant message.
      const assistantMessages = turnEvents
        .filter((e): e is Extract<TurnEvent, { type: "message_end" }> => e.type === "message_end")
        .map((e) => e.message)
        .filter((m) => m.role === "assistant");
      expect(assistantMessages).toHaveLength(1);
      // Cleanup (job list) must run exactly once even when interrupt() and startTurn() both settle.
      expect(
        mock.httpCalls.filter((c) => c.method === "GET" && c.path.startsWith("/api/experimental/job")).length,
      ).toBe(1);
    } finally {
      await session.close();
    }
  });

  it("handles early cancel cleanly across prompt-in-flight success, prompt rejection without hanging, and already-settled execution", async () => {
    // Case 1: interrupt() called while POST /prompt is in flight and succeeds -> waits for POST /prompt,
    // sends exactly ONE POST /interrupt?resume=false, cancels undelivered inbox once, cleans jobs once.
    {
      let releasePrompt!: () => void;
      const promptReleased = new Promise<void>((r) => { releasePrompt = r; });
      let promptSeen!: () => void;
      const promptStarted = new Promise<void>((r) => { promptSeen = r; });
      let openingId = "";
      let interruptCount = 0;

      const mock = createMockHarness((call, reply, send) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_early_ok" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_early_ok/prompt") {
          openingId = (call.body as { id: string }).id;
          promptSeen();
          void promptReleased.then(() => reply(200, { data: { id: openingId } }));
        } else if (call.method === "POST" && call.path === "/api/session/ses_early_ok/interrupt?resume=false") {
          interruptCount += 1;
          reply(200, { interrupted: true });
          send({ type: "sse", event: { type: "session.execution.interrupted", data: { sessionID: "ses_early_ok", reason: "user" } } });
        } else if (call.method === "DELETE" && call.path === `/api/session/ses_early_ok/inbox/${openingId}`) {
          reply(204, null);
        } else if (call.method === "GET" && call.path === "/api/experimental/job?sessionID=ses_early_ok&descendants=true") {
          reply(200, { data: [] });
        } else {
          reply(404, { message: `unexpected ${call.method} ${call.path}` });
        }
      });

      const session = await mock.open();
      try {
        const turnEvents: TurnEvent[] = [];
        const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
        const turnPromise = session.startTurn({
          runId: "run-early-ok",
          input: makeInput("early-ok", "Cancel while prompt submits"),
          context: null,
          host: {
            emit: (fact) => engineTurn.fact(fact),
            invokeTool: async () => { throw new Error("unexpected tool call"); },
          },
        });

        await promptStarted;
        const interrupting = session.interrupt!();
        // interrupt() must wait for POST /prompt before sending POST /interrupt?resume=false.
        await Promise.resolve();
        expect(interruptCount).toBe(0);
        releasePrompt();
        await interrupting;
        const result = await turnPromise;
        await engineTurn.finish(result.stopReason);

        expect(result).toEqual({ stopReason: "aborted", errorMessage: null });
        expect(interruptCount).toBe(1);
        expect(
          mock.httpCalls.filter((c) => c.method === "DELETE" && c.path === `/api/session/ses_early_ok/inbox/${openingId}`),
        ).toHaveLength(1);
        expect(
          mock.httpCalls.filter((c) => c.method === "GET" && c.path === "/api/experimental/job?sessionID=ses_early_ok&descendants=true"),
        ).toHaveLength(1);
        expect(turnEvents.filter((e) => e.type === "input_consumed")).toEqual([]);
      } finally {
        await session.close();
      }
    }

    // Case 2: interrupt() called while POST /prompt is in flight and FAILS (e.g. rejected attachment) ->
    // interrupt() returns immediately without hanging or waiting for a terminal SSE, and startTurn
    // returns stopReason "error" with the readable rejection message.
    {
      let rejectPrompt!: () => void;
      const promptGate = new Promise<void>((r) => { rejectPrompt = r; });
      let promptSeen!: () => void;
      const promptStarted = new Promise<void>((r) => { promptSeen = r; });

      const mock = createMockHarness((call, reply) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_early_fail" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_early_fail/prompt") {
          promptSeen();
          void promptGate.then(() => reply(400, { message: "Attachment rejected: unsupported media type" }));
        } else {
          reply(404, { message: `unexpected ${call.method} ${call.path}` });
        }
      });

      const session = await mock.open();
      try {
        const turnPromise = session.startTurn({
          runId: "run-early-fail",
          input: makeInput("early-fail", "Bad attachment"),
          context: null,
          host: {
            emit: async () => {},
            invokeTool: async () => { throw new Error("unexpected tool call"); },
          },
        });

        await promptStarted;
        const interrupting = session.interrupt!();
        rejectPrompt();
        const [result] = await Promise.all([turnPromise, interrupting]);

        expect(result.stopReason).toBe("error");
        expect(result.errorMessage).toContain("Attachment rejected");
        expect(mock.httpCalls.filter((c) => c.path.includes("/interrupt"))).toEqual([]);
        expect(mock.httpCalls.filter((c) => c.path.includes("/inbox/"))).toEqual([]);
        expect(mock.httpCalls.filter((c) => c.path.includes("/job"))).toEqual([]);
      } finally {
        await session.close();
      }
    }

    // Case 3: POST /prompt succeeds and execution finishes before POST /interrupt?resume=false runs
    // (interrupted: false) -> single interrupt call, settles cleanly without hanging, delivered input
    // stays consumed and is not deleted from inbox.
    {
      let openingId = "";
      let interruptCount = 0;
      const mock = createMockHarness((call, reply, send) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_early_done" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_early_done/prompt") {
          openingId = (call.body as { id: string }).id;
          reply(200, { data: { id: openingId } });
          send({ type: "sse", event: { type: "session.inbox.delivered", data: { sessionID: "ses_early_done", inboxID: openingId } } });
          send({ type: "sse", event: { type: "session.step.started", data: { sessionID: "ses_early_done", assistantMessageID: "m_done" } } });
          send({ type: "sse", event: { type: "session.text.ended", data: { sessionID: "ses_early_done", assistantMessageID: "m_done", ordinal: 0, text: "Fast reply" } } });
          send({ type: "sse", event: { type: "session.step.ended", data: { sessionID: "ses_early_done", assistantMessageID: "m_done", finish: "stop" } } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_early_done/interrupt?resume=false") {
          interruptCount += 1;
          reply(200, { interrupted: false });
          send({ type: "sse", event: { type: "session.execution.succeeded", data: { sessionID: "ses_early_done" } } });
        } else if (call.method === "GET" && call.path === "/api/experimental/job?sessionID=ses_early_done&descendants=true") {
          reply(200, { data: [] });
        } else {
          reply(404, { message: `unexpected ${call.method} ${call.path}` });
        }
      });

      const session = await mock.open();
      try {
        const turnEvents: TurnEvent[] = [];
        const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
        let stepSeen!: () => void;
        const stepReady = new Promise<void>((r) => { stepSeen = r; });
        const turnPromise = session.startTurn({
          runId: "run-early-done",
          input: makeInput("early-done", "Fast prompt"),
          context: null,
          host: {
            emit: async (fact) => {
              await engineTurn.fact(fact);
              if (fact.type === "model_call_end") stepSeen();
            },
            invokeTool: async () => { throw new Error("unexpected tool call"); },
          },
        });
        await stepReady;
        await session.interrupt!();
        const result = await turnPromise;
        await engineTurn.finish(result.stopReason);

        expect(result).toEqual({ stopReason: "stop", errorMessage: null });
        expect(interruptCount).toBe(1);
        expect(turnEvents.filter((e) => e.type === "input_consumed").map((e) => e.inputId)).toEqual(["early-done"]);
        expect(mock.httpCalls.filter((c) => c.method === "DELETE" && c.path.includes("/inbox/"))).toEqual([]);
      } finally {
        await session.close();
      }
    }
  });

  it("never emits tool_start or tool_end or invokes host for platform tools arriving during cancellation", async () => {
    let releaseInterrupt!: () => void;
    const interruptGate = new Promise<void>((r) => { releaseInterrupt = r; });
    let interruptEntered!: () => void;
    const interruptStarted = new Promise<void>((r) => { interruptEntered = r; });
    let stepStarted!: () => void;
    const stepReady = new Promise<void>((r) => { stepStarted = r; });
    let invokeCount = 0;
    const toolCancels: number[] = [];

    const mock = createMockHarness(
      (call, reply, send) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_cancel_tool" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_cancel_tool/prompt") {
          const id = (call.body as { id: string }).id;
          reply(200, { data: { id } });
          send({ type: "sse", event: { type: "session.inbox.delivered", data: { sessionID: "ses_cancel_tool", inboxID: id } } });
          send({ type: "sse", event: { type: "session.step.started", data: { sessionID: "ses_cancel_tool", assistantMessageID: "asst_c" } } });
          send({ type: "sse", event: { type: "session.tool.called", data: { sessionID: "ses_cancel_tool", id: "call_late", name: "platform_probe", input: { value: "late" } } } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_cancel_tool/interrupt?resume=false") {
          interruptEntered();
          void interruptGate.then(() => {
            reply(200, { interrupted: true });
            send({
              type: "sse",
              event: {
                type: "session.tool.failed",
                data: { sessionID: "ses_cancel_tool", id: "call_late", error: { type: "aborted", message: "Aborted" } },
              },
            });
            send({
              type: "sse",
              event: {
                type: "session.step.failed",
                data: { sessionID: "ses_cancel_tool", assistantMessageID: "asst_c", error: { type: "aborted", message: "Aborted" } },
              },
            });
            send({ type: "sse", event: { type: "session.execution.interrupted", data: { sessionID: "ses_cancel_tool", reason: "user" } } });
          });
        } else {
          reply(200, { data: [] });
        }
      },
      (frame) => {
        if (frame.type === "tool_cancel" && typeof frame.id === "number") toolCancels.push(frame.id);
      },
    );

    const session = await mock.open();
    try {
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      const turnPromise = session.startTurn({
        runId: "run-cancel-late-tool",
        input: makeInput("in-c", "Cancel before tool starts"),
        context: null,
        host: {
          emit: async (fact) => {
            await engineTurn.fact(fact);
            if (fact.type === "tool_call") stepStarted();
          },
          invokeTool: async () => {
            invokeCount += 1;
            throw new Error("Must never invoke platform tool during cancellation");
          },
        },
      });

      await stepReady;
      const interrupting = session.interrupt!();
      await interruptStarted;
      // Platform tool arrives AFTER interrupt() began (while native HTTP interrupt is still in flight).
      mock.sendToHost({
        type: "tool_invoke",
        id: 7,
        callId: "call_late",
        toolName: "platform_probe",
        args: { value: "late" },
      });
      // Release native interrupt so execution settles.
      releaseInterrupt();
      await interrupting;
      const result = await turnPromise;
      await engineTurn.finish(result.stopReason);

      expect(result).toEqual({ stopReason: "aborted", errorMessage: null });
      expect(invokeCount).toBe(0);
      expect(turnEvents.filter((e) => e.type === "tool_execution_start")).toEqual([]);
      expect(turnEvents.filter((e) => e.type === "tool_execution_end")).toEqual([]);
      expect(toolCancels.length).toBeLessThanOrEqual(1);
    } finally {
      await session.close();
    }
  });

  it("defers fast tool start/update/end until session.step.streamed so one batch stays in a single assistant message", async () => {
    const turnEvents: TurnEvent[] = [];
    const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
    const events = new OpenCodeEvents((fact) => engineTurn.fact(fact), "ses_batch");

    await events.event({ type: "session.step.started", data: { sessionID: "ses_batch", assistantMessageID: "asst_batch" } });
    // Tool 1 is called, runs, streams progress, AND succeeds BEFORE tool 2 or trailing text or step.streamed arrive.
    await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_batch", id: "call_fast", name: "platform_probe" } });
    await events.event({ type: "session.tool.called", data: { sessionID: "ses_batch", id: "call_fast", input: { value: "fast" } } });
    await events.startTool("call_fast", "platform_probe", { value: "fast" }, true);
    await events.progress("call_fast", { text: "fast progress" });
    events.reply("call_fast", { isError: false, result: { content: [{ type: "text", text: "fast result" }], details: {} } });
    await events.event({
      type: "session.tool.success",
      data: { sessionID: "ses_batch", id: "call_fast", content: [{ type: "text", text: "fast result" }] },
    });

    // Tool 2 and trailing text arrive in the SAME model output stream before step.streamed.
    await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_batch", id: "call_slow", name: "platform_probe" } });
    await events.event({ type: "session.tool.called", data: { sessionID: "ses_batch", id: "call_slow", input: { value: "slow" } } });
    await events.event({ type: "session.text.delta", data: { sessionID: "ses_batch", assistantMessageID: "asst_batch", ordinal: 0, delta: "Trailing batch note" } });
    await events.event({ type: "session.text.ended", data: { sessionID: "ses_batch", assistantMessageID: "asst_batch", ordinal: 0, text: "Trailing batch note" } });
    await events.event({ type: "session.step.streamed", data: { sessionID: "ses_batch", assistantMessageID: "asst_batch" } });

    // Tool 2 runs after step.streamed.
    await events.startTool("call_slow", "platform_probe", { value: "slow" }, true);
    events.reply("call_slow", { isError: false, result: { content: [{ type: "text", text: "slow result" }], details: {} } });
    await events.event({
      type: "session.tool.success",
      data: { sessionID: "ses_batch", id: "call_slow", content: [{ type: "text", text: "slow result" }] },
    });
    await events.event({ type: "session.step.ended", data: { sessionID: "ses_batch", assistantMessageID: "asst_batch", finish: "tool-calls" } });

    // Step 2: final answer.
    await events.event({ type: "session.step.started", data: { sessionID: "ses_batch", assistantMessageID: "asst_final" } });
    await events.event({ type: "session.text.ended", data: { sessionID: "ses_batch", assistantMessageID: "asst_final", ordinal: 0, text: "All done" } });
    await events.event({ type: "session.step.ended", data: { sessionID: "ses_batch", assistantMessageID: "asst_final", finish: "stop" } });
    await events.event({ type: "session.execution.succeeded", data: { sessionID: "ses_batch" } });
    await engineTurn.finish("stop");

    const assistantMessages = turnEvents
      .filter((e): e is Extract<TurnEvent, { type: "message_end" }> => e.type === "message_end")
      .map((e) => e.message)
      .filter((m) => m.role === "assistant");
    expect(assistantMessages).toHaveLength(2);
    expect(assistantMessages[0]!.content).toEqual([
      { type: "toolCall", id: "call_fast", name: "platform_probe", arguments: { value: "fast" }, display: { kind: "other" } },
      { type: "toolCall", id: "call_slow", name: "platform_probe", arguments: { value: "slow" }, display: { kind: "other" } },
      { type: "text", text: "Trailing batch note" },
    ]);
    expect(assistantMessages[1]!.content).toEqual([{ type: "text", text: "All done" }]);

    // Verify tool execution order: batch message closes first, then fast start/update/end, then slow start/end.
    const batchCloseIdx = turnEvents.findIndex(
      (e) => e.type === "message_end" && e.message.role === "assistant",
    );
    const toolSequence = turnEvents
      .map((e, idx) => ({ e, idx }))
      .filter(
        ({ e }) =>
          e.type === "tool_execution_start" ||
          e.type === "tool_execution_update" ||
          e.type === "tool_execution_end",
      );
    expect(toolSequence.every(({ idx }) => idx > batchCloseIdx)).toBe(true);
    expect(toolSequence.map(({ e }) => `${e.type}:${"toolCallId" in e ? e.toolCallId : ""}`)).toEqual([
      "tool_execution_start:call_fast",
      "tool_execution_update:call_fast",
      "tool_execution_end:call_fast",
      "tool_execution_start:call_slow",
      "tool_execution_end:call_slow",
    ]);
  });

  it("propagates HTTP failure from POST /interrupt?resume=false", async () => {
    let entered!: () => void;
    const toolEntered = new Promise<void>((r) => { entered = r; });

    const mock = createMockHarness((call, reply, send) => {
      if (call.method === "POST" && call.path === "/api/session") {
        reply(200, { data: { id: "ses_fixture" } });
      } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
        const id = (call.body as { id: string }).id;
        reply(200, { data: { id } });
        send({ type: "sse", event: { type: "session.inbox.delivered", data: { sessionID: "ses_fixture", inboxID: id } } });
        send({ type: "sse", event: { type: "session.step.started", data: { sessionID: "ses_fixture", assistantMessageID: "msg_1" } } });
        send({ type: "sse", event: { type: "session.tool.called", data: { sessionID: "ses_fixture", id: "c1", name: "platform_probe", input: { value: "x" } } } });
        send({ type: "sse", event: { type: "session.step.streamed", data: { sessionID: "ses_fixture", assistantMessageID: "msg_1" } } });
        send({ type: "tool_invoke", id: 1, callId: "c1", toolName: "platform_probe", args: { value: "x" } });
      } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/interrupt?resume=false") {
        reply(500, { message: "interrupt failed" });
      } else {
        reply(200, { data: [] });
      }
    });

    const session = await mock.open();
    try {
      const turn = session.startTurn({
        runId: "run-int-err",
        input: makeInput("open", "Hello"),
        context: null,
        host: {
          emit: async () => {},
          invokeTool: async ({ signal }) => {
            entered();
            await new Promise<void>((_r, reject) => {
              signal.addEventListener("abort", () => reject(signal.reason), { once: true });
            });
            throw new Error("unreachable");
          },
        },
      });
      await toolEntered;
      await expect(session.interrupt!()).rejects.toBeInstanceOf(OpenCodeHttpError);
      mock.proc.kill();
      await turn;
    } finally {
      await session.close();
    }
  });

  it("replays recorded resume-after-close fixture without replaying past tools", async () => {
    const fixtureEvents = loadFixture("resume-after-close.jsonl");
    let resumePromptId = "";
    const mock = createMockHarness((call, reply, send) => {
      if (call.method === "GET" && call.path === "/api/session/ses_fixture") {
        reply(200, { data: { id: "ses_fixture", model: { providerID: "ontomato", id: "conformance-lease" } } });
      } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
        resumePromptId = (call.body as { id: string }).id;
        reply(200, { data: { id: resumePromptId } });
        replayThroughTurn(fixtureEvents, send, { msg_onto_6_resume: resumePromptId });
      } else {
        reply(200, { data: [] });
      }
    });

    const session = await mock.open("ses_fixture");
    try {
      expect(session.engineRef).toBe("ses_fixture");
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      const result = await session.startTurn({
        runId: "run-5",
        input: makeInput("resume", "Continue after close"),
        context: null,
        host: {
          emit: (fact) => engineTurn.fact(fact),
          invokeTool: async () => { throw new Error("Must not replay tools"); },
        },
      });
      await engineTurn.finish(result.stopReason);

      expect(result).toEqual({ stopReason: "stop", errorMessage: null });
      expect(turnEvents.filter((e) => e.type === "input_consumed").map((e) => e.inputId)).toEqual(["resume"]);
      expect(turnEvents.some((e) => e.type === "tool_execution_start")).toBe(false);
    } finally {
      await session.close();
    }
  });
});

describe("OpenCode adapter contracts, background jobs, tool lifecycle, compaction, and strict parsing", () => {
  it("does not mark backgrounded shell (status=running) as completed, cancels via POST /job/:id/cancel, and fails turn on cancel error", async () => {
    const cancelledJobs: string[] = [];
    let failCancel = false;
    const mock = createMockHarness((call, reply, send) => {
      if (call.method === "POST" && call.path === "/api/session") {
        reply(200, { data: { id: "ses_bg" } });
      } else if (call.method === "POST" && call.path === "/api/session/ses_bg/prompt") {
        const id = (call.body as { id: string }).id;
        reply(200, { data: { id } });
        send({ type: "sse", event: { type: "session.inbox.delivered", data: { sessionID: "ses_bg", inboxID: id } } });
        send({ type: "sse", event: { type: "session.step.started", data: { sessionID: "ses_bg", assistantMessageID: "m1" } } });
        send({ type: "sse", event: { type: "session.tool.input.started", data: { sessionID: "ses_bg", id: "sh1", name: "shell" } } });
        send({ type: "sse", event: { type: "session.tool.called", data: { sessionID: "ses_bg", id: "sh1", input: { command: "sleep 60" } } } });
        send({ type: "sse", event: { type: "session.step.streamed", data: { sessionID: "ses_bg", assistantMessageID: "m1" } } });
        send({ type: "sse", event: { type: "session.tool.progress", data: { sessionID: "ses_bg", id: "sh1", metadata: { shellID: "shell_1" } } } });
        send({
          type: "sse",
          event: {
            type: "session.tool.success",
            data: {
              sessionID: "ses_bg",
              id: "sh1",
              content: [{ type: "text", text: "Command moved to the background" }],
              metadata: { status: "running", shellID: "shell_1", pid: 4242 },
            },
          },
        });
        send({ type: "sse", event: { type: "session.step.ended", data: { sessionID: "ses_bg", assistantMessageID: "m1", finish: "tool-calls" } } });
        send({ type: "sse", event: { type: "session.execution.succeeded", data: { sessionID: "ses_bg" } } });
      } else if (call.method === "GET" && call.path === "/api/experimental/job?sessionID=ses_bg&descendants=true") {
        reply(200, {
          data: [
            { id: "job_running_1", status: "running" },
            { id: "job_done_2", status: "completed" },
          ],
        });
      } else if (call.method === "POST" && call.path === "/api/experimental/job/job_running_1/cancel") {
        cancelledJobs.push(call.path);
        reply(failCancel ? 500 : 204, failCancel ? { message: "cannot cancel job" } : null);
      } else {
        reply(404, { message: `unexpected ${call.method} ${call.path}` });
      }
    });

    const session = await mock.open();
    try {
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      const result = await session.startTurn({
        runId: "run-bg-ok",
        input: makeInput("open1", "Run slow shell"),
        context: null,
        host: { emit: (fact) => engineTurn.fact(fact), invokeTool: async () => { throw new Error("unexpected"); } },
      });
      await engineTurn.finish(result.stopReason);

      expect(result).toEqual({ stopReason: "toolUse", errorMessage: null });
      expect(turnEvents.filter((e) => e.type === "tool_execution_start")).toHaveLength(1);
      // Backgrounded shell returned status=running -> must NOT emit tool_execution_end as completed.
      expect(turnEvents.filter((e) => e.type === "tool_execution_end")).toEqual([]);
      expect(cancelledJobs).toEqual(["/api/experimental/job/job_running_1/cancel"]);

      // If POST /api/experimental/job/:id/cancel fails, startTurn must report an error instead of swallowing it.
      failCancel = true;
      const failed = await session.startTurn({
        runId: "run-bg-fail",
        input: makeInput("open2", "Run slow shell again"),
        context: null,
        host: { emit: async () => {}, invokeTool: async () => { throw new Error("unexpected"); } },
      });
      expect(failed.stopReason).toBe("error");
      expect(failed.errorMessage).toContain("/api/experimental/job/job_running_1/cancel");
    } finally {
      await session.close();
    }
  });

  it("separates tool_call from tool_start so validation failures and pre-start cancellations never emit tool_start", async () => {
    const facts: HarnessFact[] = [];
    const turnEvents: TurnEvent[] = [];
    const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
    const events = new OpenCodeEvents(async (fact) => {
      facts.push(fact);
      await engineTurn.fact(fact);
    }, "ses_fixture");

    // Step 1: invalid arguments fail before execution starts -> tool_call only, NO tool_start / tool_end, clean model_call_end.
    await events.event({ type: "session.step.started", data: { sessionID: "ses_fixture", assistantMessageID: "m1" } });
    await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_fixture", id: "bad_1", name: "read" } });
    await events.event({ type: "session.tool.called", data: { sessionID: "ses_fixture", id: "bad_1", input: { wrong: 1 } } });
    await events.event({ type: "session.step.streamed", data: { sessionID: "ses_fixture", assistantMessageID: "m1" } });
    await events.event({
      type: "session.tool.failed",
      data: {
        sessionID: "ses_fixture",
        id: "bad_1",
        error: { type: "tool.execution", message: "Invalid input for read: missing path" },
      },
    });
    await events.event({ type: "session.step.ended", data: { sessionID: "ses_fixture", assistantMessageID: "m1", finish: "tool-calls" } });

    // Step 2: valid native `read` starts via ontomatoStarted progress marker, completes, and late step.ended adds NO empty message.
    await events.event({ type: "session.step.started", data: { sessionID: "ses_fixture", assistantMessageID: "m2" } });
    await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_fixture", id: "ok_2", name: "read" } });
    await events.event({ type: "session.tool.called", data: { sessionID: "ses_fixture", id: "ok_2", input: { path: "a.txt" } } });
    await events.event({ type: "session.step.streamed", data: { sessionID: "ses_fixture", assistantMessageID: "m2" } });
    await events.event({ type: "session.tool.progress", data: { sessionID: "ses_fixture", id: "ok_2", metadata: { ontomatoStarted: true } } });
    await events.event({
      type: "session.tool.success",
      data: { sessionID: "ses_fixture", id: "ok_2", content: [{ type: "text", text: "file body" }] },
    });
    await events.event({ type: "session.step.ended", data: { sessionID: "ses_fixture", assistantMessageID: "m2", finish: "tool-calls" } });
    await engineTurn.finish("stop");

    expect(facts.filter((f) => f.type === "tool_call").map((f) => f.toolCallId)).toEqual(["bad_1", "ok_2"]);
    expect(facts.filter((f) => f.type === "tool_start").map((f) => f.toolCallId)).toEqual(["ok_2"]);
    expect(facts.filter((f) => f.type === "tool_update")).toEqual([]);
    expect(facts.filter((f) => f.type === "tool_end").map((f) => f.toolCallId)).toEqual(["ok_2"]);
    const assistantMessages = turnEvents
      .filter((e): e is Extract<TurnEvent, { type: "message_end" }> => e.type === "message_end")
      .map((e) => e.message)
      .filter((m) => m.role === "assistant");
    expect(assistantMessages).toHaveLength(2);
    expect(assistantMessages.every((m) => m.content.length > 0)).toBe(true);
  });

  it("reports per-call usage directly with total: null across multi-request compaction, steps, and subsequent turns without leaking cumulative totals", async () => {
    const turnEvents: TurnEvent[] = [];
    const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
    const events = new OpenCodeEvents((fact) => engineTurn.fact(fact), "ses_compact");

    // Compaction makes TWO model requests (e.g. template retry in compaction.ts:530-546), emitting two
    // session.usage.updated events before one session.compaction.ended with its own tokens.
    await events.event({ type: "session.compaction.started", data: { sessionID: "ses_compact", reason: "auto" } });
    await events.event({
      type: "session.usage.updated",
      data: { sessionID: "ses_compact", cost: 0.05, tokens: { input: 700, output: 100, reasoning: 0, cache: { read: 0, write: 0 } } },
    });
    await events.event({
      type: "session.usage.updated",
      data: { sessionID: "ses_compact", cost: 0.1, tokens: { input: 800, output: 200, reasoning: 0, cache: { read: 0, write: 0 } } },
    });
    await events.event({
      type: "session.compaction.ended",
      data: {
        sessionID: "ses_compact",
        reason: "auto",
        text: "Summary",
        tokens: { input: 100, output: 20, reasoning: 0, cache: { read: 0, write: 0 } },
      },
    });

    // Next normal step: extra cumulative updates from compaction must NOT leak onto this step.
    await events.event({ type: "session.step.started", data: { sessionID: "ses_compact", assistantMessageID: "asst_1" } });
    await events.event({ type: "session.text.ended", data: { sessionID: "ses_compact", assistantMessageID: "asst_1", ordinal: 0, text: "Hi" } });
    await events.event({
      type: "session.step.ended",
      data: {
        sessionID: "ses_compact",
        assistantMessageID: "asst_1",
        finish: "stop",
        tokens: { input: 40, output: 10, reasoning: 0, cache: { read: 0, write: 0 } },
      },
    });
    await events.event({
      type: "session.usage.updated",
      data: { sessionID: "ses_compact", cost: 0.11, tokens: { input: 840, output: 210, reasoning: 0, cache: { read: 0, write: 0 } } },
    });

    // Second compaction (failed with tokens) correlates its own start/end key and reports its own last.
    await events.event({ type: "session.compaction.started", data: { sessionID: "ses_compact", reason: "manual" } });
    await events.event({
      type: "session.usage.updated",
      data: { sessionID: "ses_compact", cost: 0.12, tokens: { input: 900, output: 220, reasoning: 0, cache: { read: 0, write: 0 } } },
    });
    await events.event({
      type: "session.compaction.failed",
      data: {
        sessionID: "ses_compact",
        reason: "manual",
        error: { type: "compaction.failed", message: "Template mismatch" },
        tokens: { input: 60, output: 10, reasoning: 0, cache: { read: 0, write: 0 } },
      },
    });
    await engineTurn.finish("stop");

    const usageEvents = assertUsageSchemaValid(turnEvents);
    expect(usageEvents.map((e) => e.usage)).toEqual([
      {
        last: { input: 100, output: 20, cacheRead: 0, cacheWrite: 0, reasoning: 0, totalTokens: 120 },
        total: null,
        turn: null,
      },
      {
        last: { input: 40, output: 10, cacheRead: 0, cacheWrite: 0, reasoning: 0, totalTokens: 50 },
        total: null,
        turn: "asst_1",
      },
      {
        last: { input: 60, output: 10, cacheRead: 0, cacheWrite: 0, reasoning: 0, totalTokens: 70 },
        total: null,
        turn: null,
      },
    ]);

    const details = assertDetailSchemaValid(turnEvents);
    expect(details).toHaveLength(4);
    expect(details[0]!.detail).toMatchObject({ category: "compaction", key: "compaction:1", status: "started" });
    expect(details[1]!.detail).toMatchObject({ category: "compaction", key: "compaction:1", status: "completed" });
    expect(details[2]!.detail).toMatchObject({ category: "compaction", key: "compaction:2", status: "started" });
    expect(details[3]!.detail).toMatchObject({ category: "compaction", key: "compaction:2", status: "completed" });

    // Late session.usage.updated from a previous turn arriving on a reused session must NOT leak into the next turn.
    const turn2Events: TurnEvent[] = [];
    const turn2Engine = new EngineTurn(async (event) => { turn2Events.push(event); }, openCodePlugin, "conformance-lease");
    const turn2 = new OpenCodeEvents((fact) => turn2Engine.fact(fact), "ses_compact");
    await turn2.event({
      type: "session.usage.updated",
      data: { sessionID: "ses_compact", cost: 0.13, tokens: { input: 950, output: 240, reasoning: 0, cache: { read: 0, write: 0 } } },
    });
    await turn2.event({ type: "session.step.started", data: { sessionID: "ses_compact", assistantMessageID: "asst_2" } });
    await turn2.event({
      type: "session.step.ended",
      data: {
        sessionID: "ses_compact",
        assistantMessageID: "asst_2",
        finish: "stop",
        tokens: { input: 25, output: 5, reasoning: 0, cache: { read: 0, write: 0 } },
      },
    });
    await turn2Engine.finish("stop");
    expect(assertUsageSchemaValid(turn2Events).map((e) => e.usage)).toEqual([
      {
        last: { input: 25, output: 5, cacheRead: 0, cacheWrite: 0, reasoning: 0, totalTokens: 30 },
        total: null,
        turn: "asst_2",
      },
    ]);
  });

  it("rejects malformed tool inputs and content without silent empty fallbacks, and shares one native tool list", async () => {
    const sharedList = JSON.parse(
      readFileSync(new URL("../bridge-plugin/native-tools.json", import.meta.url), "utf8"),
    ) as string[];
    expect(OPENCODE_NATIVE_TOOLS).toEqual(sharedList);

    const events = new OpenCodeEvents(async () => {}, "ses_strict");
    await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_strict", id: "t1", name: "read" } });
    await expect(
      events.event({ type: "session.tool.called", data: { sessionID: "ses_strict", id: "t1", input: ["not-an-object"] } }),
    ).rejects.toThrow();

    await events.event({ type: "session.tool.called", data: { sessionID: "ses_strict", id: "t2", name: "read", input: { path: "a" } } });
    await events.event({ type: "session.tool.progress", data: { sessionID: "ses_strict", id: "t2", metadata: { ontomatoStarted: true } } });
    await expect(
      events.event({ type: "session.tool.success", data: { sessionID: "ses_strict", id: "t2", content: "malformed-string" } }),
    ).rejects.toThrow();
  });

  it("maps 404 on resume to NativeSessionMissing and propagates other HTTP errors", async () => {
    const missing = createMockHarness((call, reply) => {
      if (call.method === "GET" && call.path === "/api/session/ses_absent") {
        reply(404, { _tag: "SessionNotFoundError", message: "Session not found" });
      }
    });
    await expect(missing.open("ses_absent")).rejects.toBeInstanceOf(NativeSessionMissing);

    const broken = createMockHarness((call, reply) => {
      if (call.method === "GET" && call.path === "/api/session/ses_broken") {
        reply(500, { message: "Database corrupted" });
      }
    });
    await expect(broken.open("ses_broken")).rejects.toBeInstanceOf(OpenCodeHttpError);
  });

  it("describes OpenCode native tools accurately and reserves all 7 native tool names", () => {
    expect([...OPENCODE_NATIVE_TOOLS].sort()).toEqual(["edit", "glob", "grep", "patch", "read", "shell", "write"]);
    expect(describeOpenCodeTool("shell", { command: "ls -la" })).toEqual({ kind: "command", command: "ls -la" });
    expect(describeOpenCodeTool("write", { path: "src/a.ts", content: "hi" })).toEqual({
      kind: "file_change",
      paths: ["src/a.ts"],
    });
    expect(describeOpenCodeTool("edit", { path: "src/b.ts", oldString: "a", newString: "b" })).toEqual({
      kind: "file_change",
      paths: ["src/b.ts"],
    });
    expect(
      describeOpenCodeTool("patch", {
        patchText: [
          "*** Begin Patch",
          "*** Add File: src/new.ts",
          "+export const x = 1;",
          "*** Update File: src/old.ts",
          "*** Move to: src/renamed.ts",
          "*** Delete File: src/gone.ts",
          "*** End Patch",
        ].join("\n"),
      }),
    ).toEqual({
      kind: "file_change",
      paths: ["src/new.ts", "src/old.ts", "src/renamed.ts", "src/gone.ts"],
    });
    expect(describeOpenCodeTool("read", { path: "src/a.ts" })).toEqual({ kind: "other" });
    expect(describeOpenCodeTool("glob", { pattern: "*.ts" })).toEqual({ kind: "other" });
    expect(describeOpenCodeTool("grep", { pattern: "foo" })).toEqual({ kind: "other" });
    expect(describeOpenCodeTool("platform_probe", { value: "x" })).toEqual({ kind: "other" });
  });

  it("omits tool_end when a native shell command is interrupted after starting", async () => {
    const facts: HarnessFact[] = [];
    const events = new OpenCodeEvents(async (fact) => { facts.push(fact); }, "ses_fixture");
    await events.event({ type: "session.step.started", data: { sessionID: "ses_fixture", assistantMessageID: "msg_1" } });
    await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_fixture", id: "sh1", name: "shell" } });
    await events.event({ type: "session.tool.called", data: { sessionID: "ses_fixture", id: "sh1", input: { command: "sleep 60" } } });
    await events.event({ type: "session.step.streamed", data: { sessionID: "ses_fixture", assistantMessageID: "msg_1" } });
    await events.event({ type: "session.tool.progress", data: { sessionID: "ses_fixture", id: "sh1", metadata: { shellID: "shell_1" } } });
    await events.event({
      type: "session.tool.failed",
      data: {
        sessionID: "ses_fixture",
        id: "sh1",
        error: { type: "tool.execution", message: "Command interrupted by the user" },
        metadata: { interrupted: true },
      },
    });
    const terminal = await events.event({ type: "session.execution.interrupted", data: { sessionID: "ses_fixture", reason: "user" } });
    expect(terminal).toEqual({ stopReason: "aborted", errorMessage: null });
    expect(facts.some((f) => f.type === "tool_start" && f.toolCallId === "sh1")).toBe(true);
    expect(facts.some((f) => f.type === "tool_end")).toBe(false);
  });

  it("still reports native shell tool_start, progress, and outcome when first progress arrives after markInterrupted", async () => {
    // Case A: native shell already started, first progress frame arrives right after markInterrupted,
    // then shell fails as interrupted -> tool_start + tool_update appear and tool_end stays open (unknown).
    {
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      const events = new OpenCodeEvents((fact) => engineTurn.fact(fact), "ses_native_int");

      await events.event({ type: "session.step.started", data: { sessionID: "ses_native_int", assistantMessageID: "msg_1" } });
      await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_native_int", id: "sh_int", name: "shell" } });
      await events.event({ type: "session.tool.called", data: { sessionID: "ses_native_int", id: "sh_int", input: { command: "sleep 60" } } });
      await events.event({ type: "session.step.streamed", data: { sessionID: "ses_native_int", assistantMessageID: "msg_1" } });
      // Cancellation begins before the first native progress frame arrives on SSE.
      events.markInterrupted();
      await events.event({
        type: "session.tool.progress",
        data: { sessionID: "ses_native_int", id: "sh_int", metadata: { shellID: "shell_1", output: "started\n" } },
      });
      await events.event({
        type: "session.tool.failed",
        data: {
          sessionID: "ses_native_int",
          id: "sh_int",
          error: { type: "tool.execution", message: "Command interrupted" },
          metadata: { interrupted: true },
        },
      });
      const terminal = await events.event({ type: "session.execution.interrupted", data: { sessionID: "ses_native_int", reason: "user" } });
      await engineTurn.finish(terminal!.stopReason);

      expect(terminal).toEqual({ stopReason: "aborted", errorMessage: null });
      expect(turnEvents.filter((e) => e.type === "tool_execution_start").map((e) => e.toolCallId)).toEqual(["sh_int"]);
      expect(turnEvents.filter((e) => e.type === "tool_execution_update").map((e) => e.partialResult)).toEqual([{ text: "started\n" }]);
      expect(turnEvents.filter((e) => e.type === "tool_execution_end")).toEqual([]);
    }

    // Case B: native shell already started, first progress frame and success arrive right after markInterrupted ->
    // tool_start, tool_update, and tool_end all appear faithfully as observed.
    {
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      const events = new OpenCodeEvents((fact) => engineTurn.fact(fact), "ses_native_ok");

      await events.event({ type: "session.step.started", data: { sessionID: "ses_native_ok", assistantMessageID: "msg_2" } });
      await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_native_ok", id: "sh_ok", name: "shell" } });
      await events.event({ type: "session.tool.called", data: { sessionID: "ses_native_ok", id: "sh_ok", input: { command: "echo hi" } } });
      await events.event({ type: "session.step.streamed", data: { sessionID: "ses_native_ok", assistantMessageID: "msg_2" } });
      events.markInterrupted();
      await events.event({
        type: "session.tool.progress",
        data: { sessionID: "ses_native_ok", id: "sh_ok", metadata: { shellID: "shell_2", output: "hi\n" } },
      });
      await events.event({
        type: "session.tool.success",
        data: { sessionID: "ses_native_ok", id: "sh_ok", content: [{ type: "text", text: "hi\n" }] },
      });
      const terminal = await events.event({ type: "session.execution.interrupted", data: { sessionID: "ses_native_ok", reason: "user" } });
      await engineTurn.finish(terminal!.stopReason);

      expect(terminal).toEqual({ stopReason: "aborted", errorMessage: null });
      expect(turnEvents.filter((e) => e.type === "tool_execution_start").map((e) => e.toolCallId)).toEqual(["sh_ok"]);
      expect(turnEvents.filter((e) => e.type === "tool_execution_update").map((e) => e.partialResult)).toEqual([{ text: "hi\n" }]);
      const ended = turnEvents.filter((e): e is Extract<TurnEvent, { type: "tool_execution_end" }> => e.type === "tool_execution_end");
      expect(ended).toHaveLength(1);
      expect(ended[0]!.toolCallId).toBe("sh_ok");
      expect(ended[0]!.isError).toBe(false);
      expect(ended[0]!.result.content).toEqual([{ type: "text", text: "hi\n" }]);
    }
  });

  it("converts text, host context, notifications, and images into OpenCode prompt payloads", () => {
    const payload = promptPayload(
      {
        id: "in-1",
        context: "Input context",
        message: {
          role: "user",
          timestamp: 1,
          content: [
            { type: "text", text: "See attached" },
            { type: "image", mimeType: "image/png", data: "AAAA" },
          ],
        },
      },
      "Turn context",
    );
    expect(payload).toEqual({
      text: "Turn context\n\nInput context\n\nSee attached",
      files: [{ uri: "data:image/png;base64,AAAA", name: "image-1.png" }],
    });
  });

  it("reports installed=false only for ENOENT and importsHistory=false", async () => {
    const missing = createOpenCodePlugin("/nonexistent/ontoplato/opencode");
    expect(missing.importsHistory).toBe(false);
    expect(await missing.installed()).toBe(false);
    const present = createOpenCodePlugin(process.execPath);
    expect(await present.installed()).toBe(true);
  });
});
