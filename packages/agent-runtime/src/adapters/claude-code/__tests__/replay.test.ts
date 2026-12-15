import { randomUUID } from "node:crypto";
import { once } from "node:events";
import { readFileSync } from "node:fs";
import { Duplex, PassThrough } from "node:stream";
import { codeLimitsSchema } from "@ontomato/contracts/agent-runtime-code";
import { describe, expect, it } from "vitest";
import { input, startTurn } from "../../../__tests__/conformance/session";
import { ClaudeEvents, type ClaudeBridgeFrame } from "../events.mjs";
import claudePlugin from "../index";

const platform = new Map([["mcp__platform__platform_probe", "platform_probe"], ["mcp__platform__probe", "probe"]]);

interface RecordedTurn {
  input: string;
  frames: unknown[];
  emitted: ClaudeBridgeFrame[];
  interrupted?: boolean;
}

function replay(name: string, resultBeforeInterrupt = false) {
  const lines = readFileSync(new URL(`./fixtures/${name}.jsonl`, import.meta.url), "utf8");
  const sessions: { id: string; isResume: boolean }[] = [];
  const turns: RecordedTurn[] = [];
  let events!: ClaudeEvents;
  let turn!: RecordedTurn;
  for (const line of lines.trim().split("\n")) {
    const { wire, data } = JSON.parse(line);
    if (wire === "session") sessions.push(data);
    if (wire === "host" && data.type === "turn") {
      turn = { input: data.inputId, frames: [], emitted: [] };
      turns.push(turn);
    }
    if (wire === "inputUuid") {
      events = new ClaudeEvents(frame => turn.emitted.push(frame), platform, data, turn.input);
    }
    if (wire === "host" && data.type === "tool_result") events.platformResultSent(data.toolCallId);
    if (wire === "host" && data.type === "interrupt") {
      turn.interrupted = true;
      if (resultBeforeInterrupt) {
        const call = facts(turn).find(fact => fact.type === "tool_call")!;
        events.platformResultSent(call.toolCallId);
      }
    }
    if (wire === "sdk") {
      turn.frames.push(data);
      events.receive(data);
    }
  }
  return { sessions, turns, events };
}

const facts = (turn: RecordedTurn) => turn.emitted.filter(frame => frame.type === "fact").map(frame => frame.fact);
const consumed = (turn: RecordedTurn) => facts(turn).filter(fact => fact.type === "input_consumed").map(fact => fact.inputId);

describe("Claude Code 2.1.347 SDK recordings", () => {
  it("acknowledges the input and streams the answer within one model call", () => {
    const { turns: [turn] } = replay("answer");
    expect(facts(turn).map(fact => fact.type)).toEqual([
      "input_consumed", "model_call_start", "text_delta", "text_end", "model_call_end", "usage", "usage",
    ]);
    expect(facts(turn)).toContainEqual(expect.objectContaining({ type: "text_end", text: "The fixture answer" }));
    expect(facts(turn).filter(fact => fact.type === "usage").at(-1)?.usage).toMatchObject({
      last: { input: 14, output: 5, totalTokens: 19 },
      total: { input: 14, output: 5, totalTokens: 19 },
      turn: expect.any(String),
    });
    expect(turn.emitted.at(-1)).toEqual({ type: "end", result: { stopReason: "stop", errorMessage: null } });
  });

  it("restores the platform name and reports its native result before the next model call", () => {
    const { turns: [turn] } = replay("platform-tool");
    const call = facts(turn).find(fact => fact.type === "tool_call");
    expect(call).toMatchObject({ toolName: "platform_probe", args: { value: "first" } });
    expect(turn.emitted).toContainEqual({ type: "platform_tool_end", toolCallId: call!.toolCallId });
    const ordering = turn.emitted.map(frame => frame.type === "fact" ? frame.fact.type : frame.type);
    expect(ordering.indexOf("platform_tool_end")).toBeLessThan(ordering.lastIndexOf("model_call_start"));
  });

  it("emits committed text and reasoning and releases the non-streaming tool batch", async () => {
    const { turns: [turn], events } = replay("non-streaming");
    const calls = await Promise.all([events.toolCall("toolu_first"), events.toolCall("toolu_second")]);
    expect(calls).toEqual([
      { toolCallId: "toolu_first", toolName: "probe", args: { value: "first" } },
      { toolCallId: "toolu_second", toolName: "probe", args: { value: "second" } },
    ]);
    expect(facts(turn)).toContainEqual(expect.objectContaining({ type: "thinking_end", text: "Fixture thinking" }));
    expect(facts(turn)).toContainEqual(expect.objectContaining({ type: "text_end", text: "Before tools" }));
    expect(facts(turn).map(fact => fact.type)).toEqual([
      "input_consumed", "model_call_start", "thinking_end", "text_end", "tool_call", "tool_call", "model_call_end", "usage",
    ]);
  });

  it("forwards native tool progress and reports explicit context exhaustion as a length stop", () => {
    const emitted: ClaudeBridgeFrame[] = [];
    const events = new ClaudeEvents(frame => emitted.push(frame), platform, "native-turn", "opening");
    events.receive({ type: "tool_progress", tool_use_id: "toolu_fixture", elapsed_time_seconds: 12 });
    events.receive({ type: "result", subtype: "error_during_execution", is_error: true,
      stop_reason: "model_context_window_exceeded", errors: ["Context window exceeded"] });
    expect(emitted).toEqual([
      { type: "fact", fact: { type: "tool_update", toolCallId: "toolu_fixture",
        partialResult: { text: "12 s", data: { elapsedSeconds: 12 } } } },
      { type: "end", result: { stopReason: "length", errorMessage: "Context window exceeded" } },
    ]);
  });

  it("only publishes progress from running tools through the bridge", async () => {
    const fromBridge = new PassThrough();
    const toBridge = new PassThrough().resume();
    const send = (frame: ClaudeBridgeFrame | { type: "ready"; engineRef: string }) =>
      fromBridge.write(JSON.stringify(frame) + "\n");
    const exited = once(fromBridge, "end").then(() => 0);
    const sessionId = randomUUID();
    send({ type: "ready", engineRef: sessionId });
    const handle = await claudePlugin.open({
      sessionId, domainId: "fixture", engineRef: null, previousContext: null,
      sandbox: { spawn: () => ({
        stdin: new PassThrough(), stdout: new PassThrough(), stderr: new PassThrough(),
        channel: Duplex.from({ readable: fromBridge, writable: toBridge }),
        exited, kill() { fromBridge.end(); },
      }) },
      directories: { workspace: "/workspace", state: "/state", skills: [] },
      model: { baseUrl: "http://127.0.0.1/v1", token: "fixture", model: "fixture", contextWindow: 128000, maxOutputTokens: null },
      prompt: { system: "Fixture instructions" }, tools: [], engineTools: true, language: "en",
      limits: codeLimitsSchema.parse({}), signal: new AbortController().signal,
    });

    try {
      const run = startTurn(claudePlugin, handle, input("opening", "Run the fixture command"));
      const bridge = new ClaudeEvents(send, platform, "native-turn", "opening");
      bridge.receive({ type: "command_lifecycle", state: "started", command_uuid: "native-turn" });
      bridge.receive({ type: "assistant", uuid: "fixture-assistant", message: {
        id: "fixture-model-call", stop_reason: "tool_use", usage: { input_tokens: 2, output_tokens: 1 },
        content: [{ type: "tool_use", id: "toolu_fixture", name: "Bash", input: { command: "sleep 12" } }],
      } });
      bridge.receive({ type: "tool_progress", tool_use_id: "hook-fixture", elapsed_time_seconds: 10 });
      bridge.receive({ type: "tool_progress", tool_use_id: "toolu_fixture", elapsed_time_seconds: 1 });
      await bridge.nativeStart("toolu_fixture");
      bridge.receive({ type: "tool_progress", tool_use_id: "toolu_fixture", elapsed_time_seconds: 12 });
      bridge.nativeEnd("toolu_fixture", "", false);
      bridge.receive({ type: "tool_progress", tool_use_id: "toolu_fixture", elapsed_time_seconds: 13 });
      bridge.receive({ type: "result", subtype: "success", stop_reason: "end_turn", is_error: false });

      expect(await run.done).toEqual({ stopReason: "stop", errorMessage: null });
      expect(run.events.filter(event => event.type === "tool_execution_update")).toEqual([{
        type: "tool_execution_update", toolCallId: "toolu_fixture", toolName: "Bash",
        args: { command: "sleep 12" }, display: { kind: "command", command: "sleep 12" },
        partialResult: { text: "12 s", data: { elapsedSeconds: 12 } },
      }]);
    } finally {
      fromBridge.end();
      await handle.close();
    }
  });

  it("acknowledges input received during a held tool when it is sent in the next turn", () => {
    const { turns } = replay("next-turn-input");
    expect(turns.map(consumed)).toEqual([["opening"], ["later"]]);
    expect(facts(turns[0])).toContainEqual(expect.objectContaining({ type: "tool_call", args: { value: "held" } }));
  });

  it.each([
    ["while the runtime tool is pending", false],
    ["after the runtime result was sent but before the CLI confirmed it", true],
  ] as const)("ignores the CLI cancellation placeholder %s", (_scenario, resultSent) => {
    const { turns: [turn] } = replay("cancel-platform-tool", resultSent);
    expect(turn.interrupted).toBe(true);
    expect(consumed(turn)).toEqual(["opening"]);
    expect(turn.frames).toContainEqual(expect.objectContaining({ type: "result", terminal_reason: "aborted_tools" }));
    expect(turn.emitted.some(frame => frame.type === "platform_tool_end")).toBe(false);
  });

  it("continues the same native session after closing without replaying the tool", () => {
    const { sessions: [first, reopened], turns: [initial, resumed] } = replay("reopen");
    expect(reopened).toEqual({ id: first.id, isResume: true });
    expect(facts(initial).filter(fact => fact.type === "tool_call")).toHaveLength(1);
    expect(consumed(resumed)).toEqual(["resume"]);
    expect(facts(resumed).some(fact => fact.type === "tool_call")).toBe(false);
    expect(resumed.emitted.at(-1)).toEqual({ type: "end", result: { stopReason: "stop", errorMessage: null } });
  });
});
