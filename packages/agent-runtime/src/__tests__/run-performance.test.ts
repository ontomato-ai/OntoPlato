import { expect, it } from "vitest";
import { RunPerformance } from "../run-performance";

it("measures model, overlapping tools and page waits with a monotonic clock", () => {
  let now = 0;
  const timings = new RunPerformance(() => now);
  timings.preparationStarted();
  now = 10;
  timings.preparedForModel();
  timings.fact({ type: "model_call_start" });
  now = 30;
  timings.fact({ type: "thinking_delta", item: "thought", delta: "Thinking" });
  now = 50;
  timings.fact({ type: "model_call_end", meta: {} });
  timings.fact({ type: "tool_start", toolCallId: "one", toolName: "present", args: {} });
  now = 60;
  timings.fact({ type: "tool_start", toolCallId: "two", toolName: "lookup", args: {} });
  timings.presentationWaiting(true);
  now = 80;
  timings.presentationWaiting(false);
  timings.fact({ type: "tool_end", toolCallId: "two", result: { content: [], details: {} }, isError: false });
  now = 100;
  timings.fact({ type: "tool_end", toolCallId: "one", result: { content: [], details: {} }, isError: false });
  expect(timings.snapshot()).toEqual({
    queueWaitMs: 0, elapsedMs: 100, preparationMs: 10, firstOutputMs: 30,
    modelMs: 40, modelCalls: 1, incompleteModelCalls: 0,
    toolMs: 70, toolCalls: 2, incompleteToolCalls: 0, presentationWaitMs: 20,
  });
});

it("preserves missing model boundaries and reports spans still open at cancellation", () => {
  let now = 0;
  const timings = new RunPerformance(() => now);
  now = 15;
  expect(timings.snapshot()).toMatchObject({ preparationMs: null, modelMs: null, firstOutputMs: null });
  timings.fact({ type: "model_call_start" });
  timings.fact({ type: "tool_start", toolCallId: "one", toolName: "lookup", args: {} });
  timings.presentationWaiting(true);
  now = 35;
  expect(timings.snapshot()).toMatchObject({
    modelMs: 20, incompleteModelCalls: 1, toolMs: 20, incompleteToolCalls: 1, presentationWaitMs: 20,
  });
});
