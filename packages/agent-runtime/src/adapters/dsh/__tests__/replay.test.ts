import { readFileSync } from "node:fs";
import { Duplex, PassThrough, Writable } from "node:stream";
import { describe, expect, it } from "vitest";
import { codeLimitsSchema } from "@ontomato/contracts/agent-runtime-code";
import type { HarnessFact, HarnessOpenRequest, HarnessToolCallResult, HarnessTurnHost } from "../../contract";
import { reportEvent } from "../events";
import { createDshPlugin } from "../index";
import { deferred } from "../transport";

type Line = {
  direction: "request" | "sdk" | "bridge" | "toolReply" | "kill" | "exit";
  frame: Record<string, unknown>;
};

const plugin = createDshPlugin("replay");
const answer = "The fixture answer";
const opening = "Start the fixture turn";
const declaration = {
  name: "platform_probe",
  description: "Read a fixture value.",
  parameters: { type: "object", properties: { value: { type: "string" } }, required: ["value"], additionalProperties: false },
};

function playback(name: string, engineRef: string | null = null) {
  const records = readFileSync(new URL(`./fixtures/${name}.jsonl`, import.meta.url), "utf8").trim().split("\n")
    .map(line => JSON.parse(line) as Line);
  const output = new PassThrough();
  const bridge = new PassThrough();
  const exit = deferred<number | null>();
  const methods: string[] = [];
  let sessionId: string;
  let index = 0;
  let killed = false;
  let stdinEnded = false;

  function pump() {
    while (index < records.length) {
      const { direction, frame } = records[index]!;
      if (direction === "request" || direction === "toolReply") break;
      if (direction === "kill" && !killed) break;
      if (direction === "exit" && !killed && !stdinEnded) break;
      index++;
      if (direction === "kill") continue;
      if (direction === "exit") {
        output.end();
        bridge.end();
        exit.resolve(frame.code as number | null);
      } else {
        const stream = direction === "sdk" ? output : bridge;
        const normalized = "sessionId" in frame ? { ...frame, sessionId } : frame;
        stream.write(JSON.stringify(normalized) + "\n");
      }
    }
  }

  function writer(direction: "request" | "toolReply") {
    return new Writable({
      write(bytes: Buffer, _encoding, callback) {
        const actual = JSON.parse(bytes.toString());
        const record = records[index++]!;
        expect(record.direction).toBe(direction);
        if (direction === "request") {
          methods.push(actual.method);
          if (actual.params?.sessionId) sessionId = actual.params.sessionId;
          expect(actual).toEqual(record.frame.params && "sessionId" in (record.frame.params as object)
            ? { ...record.frame, params: { ...record.frame.params as object, sessionId } }
            : record.frame);
        } else expect(actual).toEqual(record.frame);
        callback();
        queueMicrotask(pump);
      },
      final(callback) {
        if (direction === "request") stdinEnded = true;
        callback();
        queueMicrotask(pump);
      },
    });
  }

  const request: HarnessOpenRequest = {
    sessionId: "replay", domainId: "fixture", engineRef, previousContext: null,
    directories: { workspace: "/workspace", state: "/state", skills: [] },
    sandbox: { spawn: () => ({
      stdin: writer("request"), stdout: output, stderr: new PassThrough(),
      channel: Duplex.from({ readable: bridge, writable: writer("toolReply") }),
      exited: exit.promise,
      kill() { killed = true; pump(); },
    }) },
    model: { baseUrl: "https://fixture.example.com/v1", token: "fixture", model: "conformance-lease",
      contextWindow: 262144, maxOutputTokens: 4096 },
    prompt: { system: "Platform fixture instructions." },
    tools: [declaration], engineTools: false, limits: codeLimitsSchema.parse({}), language: "en",
    signal: new AbortController().signal,
  };
  return {
    open: () => plugin.open(request), methods,
    kill: () => { killed = true; pump(); },
    remaining: () => records.length - index,
  };
}

const result = (value: string): HarnessToolCallResult => ({
  isError: false, result: { content: [{ type: "text", text: `Returned ${value}` }], details: {} },
});

function turn(content = opening, id = "opening", context: string | null = null, inputContext: string | null = null) {
  return { runId: id, input: { id, message: { role: "user" as const, content, timestamp: 0 }, context: inputContext }, context };
}

function host(invokeTool: HarnessTurnHost["invokeTool"] = async ({ args }) => result(String(args.value))) {
  const facts: HarnessFact[] = [];
  return {
    facts,
    consumed: () => facts.flatMap(fact => fact.type === "input_consumed" ? [fact.inputId] : []),
    port: { emit: async (fact: HarnessFact) => { facts.push(fact); }, invokeTool },
  };
}

describe("recorded DSH SDK and Cordis lines", () => {
  it("reports the acknowledged input, streamed answer and settled text", async () => {
    const tape = playback("answer");
    const handle = await tape.open();
    const output = host();
    expect(await handle.startTurn({ ...turn(), host: output.port })).toEqual({ stopReason: "stop", errorMessage: null });
    expect(output.consumed()).toEqual(["opening"]);
    const delta = output.facts.find(fact => fact.type === "text_delta");
    expect(delta).toMatchObject({ type: "text_delta", delta: answer });
    expect(output.facts).toContainEqual({ type: "text_end", item: delta!.item, text: answer });
    await handle.close();
    expect(tape.remaining()).toBe(0);
  });

  it("dispatches a platform tool after the model boundary and preserves its name and result", async () => {
    const tape = playback("platform-tool");
    const handle = await tape.open();
    const output = host();
    await handle.startTurn({ ...turn(), host: output.port });
    const call = { toolCallId: "fixture-call-1-0", toolName: "platform_probe", args: { value: "first" } };
    expect(output.facts.map(fact => fact.type)).toEqual([
      "model_call_start", "input_consumed", "tool_call", "model_call_end", "usage", "tool_start", "tool_end",
      "model_call_start", "text_delta", "text_end", "model_call_end", "usage",
    ]);
    expect(output.facts).toContainEqual({ type: "tool_start", ...call });
    expect(output.facts).toContainEqual({ type: "tool_end", toolCallId: call.toolCallId, ...result("first") });
    await handle.close();
  });

  it("only sends input received during a tool in the next turn", async () => {
    const tape = playback("queued-input");
    const handle = await tape.open();
    expect(handle.steer).toBeUndefined();
    const entered = deferred<void>();
    const release = deferred<HarnessToolCallResult>();
    const first = host(() => { entered.resolve(); return release.promise; });
    const done = handle.startTurn({ ...turn(), host: first.port });
    await entered.promise;
    expect(tape.methods.filter(method => method === "session/prompt")).toHaveLength(1);
    release.resolve(result("held"));
    expect((await done).stopReason).toBe("stop");
    const later = host();
    const next = turn("Later input during the tool", "later", null, "New host context");
    expect((await handle.startTurn({ ...next, host: later.port })).stopReason).toBe("stop");
    expect(first.consumed()).toEqual(["opening"]);
    expect(later.consumed()).toEqual(["later"]);
    await handle.close();
    expect(tape.remaining()).toBe(0);
  });

  it("reports unexpected process death during a platform tool without reporting a result", async () => {
    const tape = playback("cancel-platform-tool");
    const handle = await tape.open();
    const entered = deferred<AbortSignal>();
    const output = host(({ signal }) => {
      entered.resolve(signal);
      return new Promise((_resolve, reject) => {
        signal.addEventListener("abort", () => reject(signal.reason), { once: true });
      });
    });
    const done = handle.startTurn({ ...turn(), host: output.port });
    const signal = await entered.promise;
    expect(handle.interrupt).toBeUndefined();
    tape.kill();
    expect(await done).toEqual({ stopReason: "error", errorMessage: "DSH exited (signal)" });
    expect(signal.aborted).toBe(true);
    expect(output.facts.some(fact => fact.type === "tool_end")).toBe(false);
    await handle.close();
  });

  it("closes and sends a native resume for the same reference", async () => {
    const tape = playback("before-resume");
    const initial = await tape.open();
    const first = host();
    await initial.startTurn({ ...turn(), host: first.port });
    expect(first.facts.some(fact => fact.type === "tool_end")).toBe(true);
    await initial.close();
    const next = playback("after-resume", initial.engineRef);
    const resumed = await next.open();
    expect(resumed.engineRef).toBe(initial.engineRef);
    const output = host();
    await resumed.startTurn({ ...turn("Continue after reopening", "resume"), host: output.port });
    expect(output.consumed()).toEqual(["resume"]);
    expect(output.facts.some(fact => fact.type === "tool_start")).toBe(false);
    await resumed.close();
    expect(next.methods).toEqual(["initialize", "session/resume", "session/prompt", "session/wait", "shutdown"]);
  });

  it("settles an upstream rejection with no reported usage", async () => {
    const tape = playback("upstream-error");
    const handle = await tape.open();
    const output = host();
    const result = await handle.startTurn({ ...turn(), host: output.port });
    expect(result).toMatchObject({ stopReason: "error", errorMessage: expect.stringContaining("The fixture upstream refused this request") });
    expect(output.facts).toContainEqual({ type: "model_call_end", meta: { stopReason: "error" } });
    expect(output.facts.some(fact => fact.type === "usage")).toBe(false);
    await handle.close();
  });

  it("forwards native stream usage on an assistant attempt that fails", async () => {
    const output = host();
    await reportEvent({
      type: "assistant/attempt", seq: 1, data: {
        stream: [
          { type: "chunk", chunk: { type: "usage", usage: { inputTokens: 12, outputTokens: 3, totalTokens: 15 } } },
          { type: "chunk", chunk: { type: "finish", reason: { kind: "error" } } },
        ],
      },
    }, output.port.emit, new Map(), new Set(), "fixture-attempt");
    expect(output.facts).toMatchObject([
      { type: "model_call_end", meta: { stopReason: "error" } },
      { type: "usage", usage: { last: { input: 12, output: 3, totalTokens: 15 } } },
    ]);
  });

  it("replaces a compaction start with a diagnostic on native failure", async () => {
    const output = host();
    const compactionId = "fixture-compaction";
    const results = new Map();
    const started = new Set<string>();
    await reportEvent({ type: "compaction/start", seq: 1, data: { compactionId } }, output.port.emit, results, started, "");
    await reportEvent({ type: "compaction/end", seq: 2, data: { compactionId, error: "Summary failed" } }, output.port.emit, results, started, "");
    expect(output.facts).toMatchObject([
      { type: "detail", detail: { key: `dsh-compaction:${compactionId}`, category: "compaction", status: "started" } },
      { type: "detail", detail: { key: `dsh-compaction:${compactionId}`, category: "diagnostic", level: "error",
        text: "DSH context compaction failed: Summary failed" } },
    ]);
  });
});
