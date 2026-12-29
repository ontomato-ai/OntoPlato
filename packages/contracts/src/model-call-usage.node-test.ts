import assert from "node:assert/strict";
import test from "node:test";
import { modelCallStatsQuerySchema, modelCallStatsSchema } from "./model-call-usage";

test("model call query accepts an ISO range and rejects an invalid instant", () => {
  const range = {
    from: "2026-12-01T00:00:00.000Z",
    to: "2026-12-31T23:59:59.999Z",
  };
  assert.deepEqual(modelCallStatsQuerySchema.parse(range), range);
  assert.equal(modelCallStatsQuerySchema.safeParse({ from: "yesterday" }).success, false);
});

test("model call stats shape requires non-negative totals and rows", () => {
  const stats = modelCallStatsSchema.parse({
    domainId: "domain-a",
    from: null,
    to: null,
    totalCalls: 2,
    totalFailures: 1,
    totalAborted: 0,
    totalDurationMs: 1200,
    totalTokens: 300,
    byModel: [
      {
        model: "chat-default",
        provider: "openai",
        engine: "pi",
        calls: 2,
        failures: 1,
        aborted: 0,
        durationMs: 1200,
        inputTokens: 200,
        outputTokens: 100,
        totalTokens: 300,
      },
    ],
    byDay: [{ date: "2026-12-26", calls: 2, failures: 1, durationMs: 1200, totalTokens: 300 }],
  });
  assert.equal(stats.totalCalls, 2);
  assert.equal(
    modelCallStatsSchema.safeParse({ ...stats, totalCalls: -1 }).success,
    false,
  );
});
