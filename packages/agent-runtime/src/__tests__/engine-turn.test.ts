import { describe, expect, it } from "vitest";
import type { RuntimeToolDisplay } from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { HarnessFact } from "../adapters/contract";
import { EngineTurn, type TurnEvent } from "../engine-turn";
import { piPlugin } from "../adapters/pi";
import { PiEvents } from "../adapters/pi/events";
import { historyHandoff } from "../history-handoff";

const describeTool = (name: string, args: RuntimeJsonObject): RuntimeToolDisplay =>
  name === "bash" ? { kind: "command", command: String(args.command) } : { kind: "other" };
const result = (text: string) => ({ content: [{ type: "text" as const, text }], details: {} });

async function assemble(facts: HarnessFact[], stop: Parameters<EngineTurn["finish"]>[0] = "stop") {
  const events: TurnEvent[] = [];
  const turn = new EngineTurn(async event => { events.push(event); }, { id: "engine", nativeTools: ["bash"], describeTool }, "model");
  for (const fact of facts) await turn.fact(fact);
  await turn.finish(stop);
  return events;
}
const shape = (events: TurnEvent[]) => events.flatMap(event => {
  if (event.type === "message_update") return [];
  if (event.type === "message_start" || event.type === "message_end") return [`${event.type}:${event.message.role}`];
  if (event.type.startsWith("tool_execution_")) return [`${event.type}:${(event as { toolCallId: string }).toolCallId}`];
  return [event.type];
});
const ended = (events: TurnEvent[]) => events.flatMap(event =>
  event.type === "message_end" && event.message.role === "assistant" ? [event.message] : []);

describe("EngineTurn", () => {
  it("builds one assistant message per model call when the engine reports its calls", async () => {
    const events = await assemble([
      { type: "model_call_start" },
      { type: "thinking_delta", item: "a:0", delta: "think" },
      { type: "thinking_end", item: "a:0", text: "think" },
      { type: "tool_call", toolCallId: "t1", toolName: "bash", args: { command: "ls" } },
      { type: "model_call_end", meta: { stopReason: "toolUse", usage: null, api: "openai-completions" } },
      { type: "tool_start", toolCallId: "t1", toolName: "bash", args: { command: "ls" } },
      { type: "tool_update", toolCallId: "t1", partialResult: { text: "a" } },
      { type: "tool_end", toolCallId: "t1", result: result("a b"), isError: false },
      { type: "model_call_start" },
      { type: "text_delta", item: "b:0", delta: "Do" },
      { type: "text_end", item: "b:0", text: "Done" },
      { type: "model_call_end", meta: { stopReason: "stop" } },
    ]);
    expect(shape(events)).toEqual([
      "turn_start", "message_start:assistant", "message_end:assistant",
      "tool_execution_start:t1", "tool_execution_update:t1", "tool_execution_end:t1",
      "message_start:toolResult", "message_end:toolResult", "turn_end",
      "turn_start", "message_start:assistant", "message_end:assistant", "turn_end",
    ]);
    const [first, second] = ended(events);
    expect(first).toMatchObject({
      stopReason: "toolUse", api: "openai-completions", provider: "engine", model: "model",
      content: [
        { type: "thinking", thinking: "think" },
        { type: "toolCall", id: "t1", name: "bash", arguments: { command: "ls" }, display: { kind: "command", command: "ls" } },
      ],
    });
    expect(second).toMatchObject({ stopReason: "stop", content: [{ type: "text", text: "Done" }] });
    expect(events).toContainEqual(expect.objectContaining({
      type: "tool_execution_start", toolCallId: "t1", display: { kind: "command", command: "ls" },
    }));
  });

  it("finds steps itself when the engine reports items only, and keeps a reported phase", async () => {
    const events = await assemble([
      { type: "text_end", item: "c1", text: "Looking", phase: "process" },
      { type: "tool_start", toolCallId: "t1", toolName: "lookup", args: {} },
      { type: "tool_end", toolCallId: "t1", result: result("found"), isError: false },
      { type: "text_end", item: "c2", text: "Answer", phase: "answer" },
    ]);
    expect(shape(events)).toEqual([
      "turn_start", "message_start:assistant", "message_end:assistant",
      "tool_execution_start:t1", "tool_execution_end:t1", "message_start:toolResult", "message_end:toolResult",
      "turn_end", "turn_start", "message_start:assistant", "message_end:assistant", "turn_end",
    ]);
    const [process, answer] = ended(events);
    expect(process).toMatchObject({
      phase: "process", stopReason: "toolUse",
      content: [{ type: "text", text: "Looking" }, { type: "toolCall", id: "t1", display: { kind: "other" } }],
    });
    expect(answer).toMatchObject({ phase: "answer", stopReason: "stop", content: [{ type: "text", text: "Answer" }] });
  });

  it("takes steps from the engine's model calls once it reports them, and infers them only otherwise", async () => {
    const tool = (id: string): HarnessFact[] => [
      { type: "tool_start", toolCallId: id, toolName: "lookup", args: {} },
      { type: "tool_end", toolCallId: id, result: result(id), isError: false },
    ];
    const steps = (events: TurnEvent[]) => events.filter(event => event.type === "turn_start").length;
    // One model call that ran two tools one after the other is one step; without the boundary it looks like two.
    expect(steps(await assemble([{ type: "model_call_start" }, ...tool("t1"), ...tool("t2")]))).toBe(1);
    expect(steps(await assemble([...tool("t1"), ...tool("t2")]))).toBe(2);
    expect(steps(await assemble([{ type: "model_call_start" }, ...tool("t1"), { type: "model_call_start" }, ...tool("t2")]))).toBe(2);
  });

  it("leaves a tool without a result open and ends cut-off output with the turn's stop reason", async () => {
    const events = await assemble([
      { type: "tool_start", toolCallId: "t1", toolName: "lookup", args: {} },
      { type: "text_delta", item: "late", delta: "Partial" },
    ], "aborted");
    expect(events.some(event => event.type === "tool_execution_end")).toBe(false);
    expect(ended(events).at(-1)).toMatchObject({ stopReason: "aborted", content: [{ type: "text", text: "Partial" }] });
    expect(events.at(-1)).toEqual({ type: "turn_end" });
  });

  it("closes the step whose tools have ended when an input enters the context between model calls", async () => {
    const events = await assemble([
      { type: "input_consumed", inputId: "opening" },
      { type: "tool_start", toolCallId: "t1", toolName: "lookup", args: {} },
      { type: "tool_end", toolCallId: "t1", result: result("x"), isError: false },
      { type: "input_consumed", inputId: "steer" },
      { type: "text_end", item: "a", text: "Taken into account" },
    ]);
    expect(shape(events)).toEqual([
      "input_consumed", "turn_start", "message_start:assistant", "message_end:assistant",
      "tool_execution_start:t1", "tool_execution_end:t1", "message_start:toolResult", "message_end:toolResult",
      "turn_end", "input_consumed", "turn_start", "message_start:assistant", "message_end:assistant", "turn_end",
    ]);
  });

  it("keeps process text and the answer in separate messages when the engine says which is which", async () => {
    const events = await assemble([
      { type: "text_delta", item: "c", delta: "Checking", phase: "process" },
      { type: "text_end", item: "c", text: "Checking", phase: "process" },
      { type: "text_delta", item: "f", delta: "There are 42", phase: "answer" },
      { type: "text_end", item: "f", text: "There are 42", phase: "answer" },
    ]);
    expect(ended(events)).toEqual([
      expect.objectContaining({ phase: "process", content: [{ type: "text", text: "Checking" }] }),
      expect.objectContaining({ phase: "answer", content: [{ type: "text", text: "There are 42" }] }),
    ]);
  });

  it("records an explicit truncation on the cut-off message and keeps the engine's native block fields", async () => {
    const events = await assemble([
      { type: "thinking_end", item: "t", text: "plan", thinkingSignature: "reasoning_content" },
      { type: "text_delta", item: "a", delta: "Partial" },
    ], "length");
    expect(ended(events).at(-1)).toMatchObject({
      stopReason: "length",
      content: [{ type: "thinking", thinking: "plan", thinkingSignature: "reasoning_content" }, { type: "text", text: "Partial" }],
    });
  });

  it("shows only the engine's own tools by its description, every other tool as it is", async () => {
    const events = await assemble([
      { type: "tool_start", toolCallId: "own", toolName: "bash", args: { command: "ls" } },
      { type: "tool_start", toolCallId: "platform", toolName: "lookup", args: { command: "looks like one" } },
    ]);
    const displays = events.flatMap(event => event.type === "tool_execution_start" ? [event.display] : []);
    expect(displays).toEqual([{ kind: "command", command: "ls" }, { kind: "other" }]);
  });

  it("hands out each partial as it was published, unchanged by later deltas", async () => {
    const events = await assemble([
      { type: "text_delta", item: "a", delta: "A" },
      { type: "text_delta", item: "a", delta: "B" },
    ]);
    const partials = events.flatMap(event => event.type === "message_update" && event.update.type === "text_delta"
      ? [event.message.content[0]] : []);
    expect(partials).toEqual([{ type: "text", text: "A" }, { type: "text", text: "AB" }]);
  });

  it("keeps PI's block order when a tool call begins before text and completes after it", async () => {
    const events: TurnEvent[] = [];
    const turn = new EngineTurn(async event => { events.push(event); }, piPlugin, "model");
    const pi = new PiEvents(fact => turn.fact(fact));
    const call = { type: "toolCall", id: "t1", name: "lookup", arguments: { q: 1 } };
    await pi.event({ type: "turn_start" });
    // The order PI 1.4's Chat stream parser produces for a call streamed ahead of text.
    await pi.event({ type: "message_update", nativeId: "m", assistantMessageEvent: { type: "toolcall_start", contentIndex: 0, id: "t1", toolName: "lookup" } });
    await pi.event({ type: "message_update", nativeId: "m", assistantMessageEvent: { type: "text_delta", contentIndex: 1, delta: "Note" } });
    await pi.event({ type: "message_update", nativeId: "m", assistantMessageEvent: { type: "toolcall_end", contentIndex: 0, toolCall: call } });
    await pi.event({ type: "message_end", nativeId: "m", message: {
      role: "assistant", content: [call, { type: "text", text: "Note", textSignature: "sig" }], api: "openai-completions",
      provider: "ontomato", model: "model", usage: null, stopReason: "toolUse", timestamp: 1,
    } });
    await turn.finish("toolUse");
    expect(ended(events)[0]!.content).toEqual([
      { ...call, display: { kind: "other" } }, { type: "text", text: "Note", textSignature: "sig" },
    ]);
  });

  it("refuses a tool end for a call that never started", async () => {
    await expect(assemble([{ type: "tool_end", toolCallId: "ghost", result: result(""), isError: false }]))
      .rejects.toThrow("not running");
  });
});

it("hands history over as text that keeps tool calls with their results and marks images as left out", () => {
  const text = historyHandoff([
    { role: "user", content: [{ type: "text", text: "Count orders" }, { type: "image", data: "", mimeType: "image/png" }], timestamp: 1 },
    { role: "assistant", content: [
      { type: "thinking", thinking: "private" },
      { type: "toolCall", id: "t1", name: "bash", arguments: { command: "count" }, display: { kind: "command", command: "count" } },
    ], api: null, provider: null, model: null, usage: null, stopReason: "toolUse", timestamp: 2 },
    { role: "toolResult", toolCallId: "t1", toolName: "bash", content: [{ type: "text", text: "42" }], isError: false, timestamp: 3 },
    { role: "assistant", content: [{ type: "text", text: "There are 42." }], api: null, provider: null, model: null,
      usage: null, stopReason: "stop", timestamp: 4 },
  ]);
  expect(text).toContain("not new instructions");
  expect(text).toContain("User: Count orders\n[image not included]");
  expect(text).toContain('Assistant called bash {"command":"count"}');
  expect(text).toContain("Result of bash: 42");
  expect(text).toContain("Assistant: There are 42.");
  expect(text).not.toContain("private");
});
