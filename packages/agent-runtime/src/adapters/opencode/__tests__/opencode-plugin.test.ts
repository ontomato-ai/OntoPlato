import { readFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { Duplex, PassThrough } from "node:stream";
import { describe, expect, it } from "vitest";
import { codeLimitsSchema } from "@ontomato/contracts/agent-runtime-code";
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

  const proc: HarnessProcess = {
    stdin: new PassThrough(),
    stdout: new PassThrough(),
    stderr: new PassThrough(),
    channel: pair.hostSide,
    exited: done.promise,
    kill() {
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

  return { open, httpCalls, initFrames, sendToHost: pair.sendToHost, proc };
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

describe("OpenCode adapter replay unit tests", () => {
  it("replays recorded plain-answer fixture with reasoning, text, model call boundaries, usage, and input consumption", async () => {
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
      const ended = turnEvents.find((e) => e.type === "message_end");
      expect(ended && ended.type === "message_end" && ended.message.role === "assistant" && ended.message.content).toEqual([
        { type: "thinking", thinking: "Thinking first." },
        { type: "text", text: "The fixture answer" },
      ]);
    } finally {
      await session.close();
    }
  });

  it("replays recorded platform-tool fixture keeping two tools in one logical step with platform names", async () => {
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
      const started = turnEvents.filter((e) => e.type === "tool_execution_start");
      expect(started.map((e) => ({ id: e.toolCallId, name: e.toolName, value: e.args.value, display: e.display }))).toEqual([
        { id: "call_1", name: "platform_probe", value: "first", display: { kind: "other" } },
        { id: "call_2", name: "platform_probe", value: "second", display: { kind: "other" } },
      ]);
      expect(turnEvents.filter((e) => e.type === "tool_execution_end")).toHaveLength(2);
    } finally {
      await session.close();
    }
  });

  it("replays recorded steer-during-tool fixture with progress updates and ordered input consumption", async () => {
    const fixtureEvents = loadFixture("steer-during-tool.jsonl");
    const splitIndex = fixtureEvents.findIndex((e) => e.type === "session.tool.progress");
    const beforeSteer = fixtureEvents.slice(0, splitIndex);
    const afterSteer = fixtureEvents.slice(splitIndex);

    let openId = "";
    let steerId = "";
    let toolStarted!: () => void;
    let releaseTool!: () => void;
    const onToolStarted = new Promise<void>((r) => { toolStarted = r; });
    const toolGate = new Promise<void>((r) => { releaseTool = r; });

    const mock = createMockHarness(
      (call, reply, send) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_fixture" } });
        } else if (call.method === "GET" && call.path === "/api/session/active") {
          reply(200, { data: { ses_fixture: { type: "running" } } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
          const body = call.body as { id: string; delivery?: string; resume?: boolean };
          if (body.delivery === "steer") {
            expect(body.resume).toBe(false);
            steerId = body.id;
            reply(200, { data: { id: steerId } });
          } else {
            openId = body.id;
            reply(200, { data: { id: openId } });
            replayThroughTurn(beforeSteer, send, { msg_onto_3_open: openId });
            send({ type: "tool_invoke", id: 1, callId: "call_hold", toolName: "platform_probe", args: { value: "hold" } });
          }
        } else {
          reply(200, { data: [] });
        }
      },
      (frame) => {
        if (frame.type === "tool_result") {
          replayThroughTurn(afterSteer, mock.sendToHost, { msg_onto_3_open: openId, msg_onto_4_steer: steerId });
        }
      },
    );

    const session = await mock.open();
    try {
      const turnEvents: TurnEvent[] = [];
      const engineTurn = new EngineTurn(async (event) => { turnEvents.push(event); }, openCodePlugin, "conformance-lease");
      const turnPromise = session.startTurn({
        runId: "run-3",
        input: makeInput("opening", "Start held tool"),
        context: null,
        host: {
          emit: (fact) => engineTurn.fact(fact),
          invokeTool: async ({ onUpdate }) => {
            toolStarted();
            onUpdate({ text: "working..." });
            await toolGate;
            return { isError: false, result: { content: [{ type: "text", text: "Returned hold" }], details: {} } };
          },
        },
      });
      await onToolStarted;
      const steerReceipt = await session.steer!(makeInput("steered", "Steered input during tool", "New host context"));
      expect(steerReceipt).toEqual({ accepted: true });
      releaseTool();
      const result = await turnPromise;
      await engineTurn.finish(result.stopReason);

      expect(result).toEqual({ stopReason: "stop", errorMessage: null });
      expect(turnEvents.filter((e) => e.type === "input_consumed").map((e) => e.inputId)).toEqual(["opening", "steered"]);
      expect(turnEvents.filter((e) => e.type === "tool_execution_update")).toHaveLength(1);
    } finally {
      await session.close();
    }
  });

  it("replays recorded cancel-during-tool fixture without reporting tool_end and interrupts OpenCode first", async () => {
    const fixtureEvents = loadFixture("cancel-during-tool.jsonl");
    const splitIndex = fixtureEvents.findIndex((e) => e.type === "session.tool.failed");
    const beforeInterrupt = fixtureEvents.slice(0, splitIndex);
    const afterInterrupt = fixtureEvents.slice(splitIndex);

    let openId = "";
    let entered!: () => void;
    const toolEntered = new Promise<void>((r) => { entered = r; });
    const eventOrder: string[] = [];

    const mock = createMockHarness(
      (call, reply, send) => {
        if (call.method === "POST" && call.path === "/api/session") {
          reply(200, { data: { id: "ses_fixture" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
          openId = (call.body as { id: string }).id;
          reply(200, { data: { id: openId } });
          replayThroughTurn(beforeInterrupt, send, { msg_onto_5_cancel: openId });
          send({ type: "tool_invoke", id: 1, callId: "call_cancel", toolName: "platform_probe", args: { value: "cancel" } });
        } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/interrupt") {
          eventOrder.push("http_interrupt");
          reply(204, null);
          replayThroughTurn(afterInterrupt, send, { msg_onto_5_cancel: openId });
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
      const invokeTool: HarnessTurnHost["invokeTool"] = async ({ signal }) => {
        entered();
        await new Promise<void>((_resolve, reject) => {
          signal.addEventListener("abort", () => reject(signal.reason ?? new Error("aborted")), { once: true });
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
      await session.interrupt!();
      const result = await turnPromise;
      await engineTurn.finish(result.stopReason);

      expect(result).toEqual({ stopReason: "aborted", errorMessage: null });
      expect(eventOrder[0]).toBe("http_interrupt");
      expect(turnEvents.filter((e) => e.type === "tool_execution_start")).toHaveLength(1);
      expect(turnEvents.filter((e) => e.type === "tool_execution_end")).toEqual([]);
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

describe("OpenCode adapter contracts and edge cases", () => {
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

  it("refuses late steer without leaving queued items when turn goes idle before delivery", async () => {
    let deleteCount = 0;
    const mock = createMockHarness((call, reply, send) => {
      if (call.method === "POST" && call.path === "/api/session") {
        reply(200, { data: { id: "ses_fixture" } });
      } else if (call.method === "POST" && call.path === "/api/session/ses_fixture/prompt") {
        const body = call.body as { id: string; delivery?: string };
        reply(200, { data: { id: body.id } });
        if (body.delivery !== "steer") {
          send({ type: "sse", event: { type: "session.inbox.delivered", data: { sessionID: "ses_fixture", inboxID: body.id } } });
        }
      } else if (call.method === "GET" && call.path === "/api/session/active") {
        reply(200, { data: {} });
      } else if (call.method === "DELETE" && call.path.startsWith("/api/session/ses_fixture/inbox/")) {
        deleteCount += 1;
        reply(204, null);
      } else {
        reply(200, { data: [] });
      }
    });

    const session = await mock.open();
    try {
      const turn = session.startTurn({
        runId: "run-idle-steer",
        input: makeInput("open", "Hello"),
        context: null,
        host: { emit: async () => {}, invokeTool: async () => { throw new Error("unexpected"); } },
      });
      await new Promise((r) => setTimeout(r, 20));
      const receipt = await session.steer!(makeInput("late", "Too late"));
      expect(receipt).toEqual({ accepted: false, reason: "OpenCode turn has ended" });
      expect(deleteCount).toBe(1);
      mock.sendToHost({ type: "sse", event: { type: "session.execution.succeeded", data: { sessionID: "ses_fixture" } } });
      await turn;
    } finally {
      await session.close();
    }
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

  it("omits tool_end when a native shell command is interrupted and emits compaction details", async () => {
    const facts: HarnessFact[] = [];
    const events = new OpenCodeEvents(async (fact) => { facts.push(fact); }, "ses_fixture");
    await events.event({ type: "session.compaction.started", data: { sessionID: "ses_fixture", reason: "auto" } });
    await events.event({ type: "session.compaction.ended", data: { sessionID: "ses_fixture" } });
    await events.event({ type: "session.step.started", data: { sessionID: "ses_fixture", assistantMessageID: "msg_1" } });
    await events.event({ type: "session.tool.input.started", data: { sessionID: "ses_fixture", id: "sh1", name: "shell" } });
    await events.event({ type: "session.tool.called", data: { sessionID: "ses_fixture", id: "sh1", input: { command: "sleep 60" } } });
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
    expect(facts.filter((f) => f.type === "detail")).toHaveLength(2);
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
