import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { ClaudeEvents, type ClaudeBridgeFrame } from "../events.mjs";

const platform = new Map([["mcp__platform__platform_probe", "platform_probe"]]);

interface RecordedTurn {
  input: string;
  frames: unknown[];
  emitted: ClaudeBridgeFrame[];
  interrupted?: boolean;
}

function replay(name: string) {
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
    if (wire === "host" && data.type === "interrupt") turn.interrupted = true;
    if (wire === "sdk") {
      turn.frames.push(data);
      events.receive(data);
    }
  }
  return { sessions, turns };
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

  it("acknowledges input received during a held tool when it is sent in the next turn", () => {
    const { turns } = replay("next-turn-input");
    expect(turns.map(consumed)).toEqual([["opening"], ["later"]]);
    expect(facts(turns[0])).toContainEqual(expect.objectContaining({ type: "tool_call", args: { value: "held" } }));
  });

  it("leaves the interrupted platform call without a runtime result", () => {
    const { turns: [turn] } = replay("cancel-platform-tool");
    expect(turn.interrupted).toBe(true);
    expect(consumed(turn)).toEqual(["opening"]);
    expect(turn.frames).toContainEqual(expect.objectContaining({ type: "result", terminal_reason: "aborted_tools" }));
    expect(facts(turn).some(fact => fact.type === "tool_end")).toBe(false);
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
