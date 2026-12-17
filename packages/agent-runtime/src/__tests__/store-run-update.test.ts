import { expect, it } from "vitest";
import { runtimeStartRunRequestSchema, type RuntimeRun } from "@ontomato/contracts/agent-runtime";
import type { RuntimeAgentEvent } from "@ontomato/contracts/agent-runtime-events";
import { RuntimeStore, type Scope } from "../store";

const scope: Scope = { hostId: "host", domainId: "domain" };
const sessionId = "11111111-1111-4111-8111-111111111111";
const runId = "22222222-2222-4222-8222-222222222222";
const streamId = "33333333-3333-4333-8333-333333333333";

function createHarness() {
  const definition = runtimeStartRunRequestSchema.parse({
    language: "en",
    definition: { systemPrompt: "x".repeat(16_384), modelId: null, skills: [], externalMcp: [], sandbox: { limits: {} } },
    input: { role: "user", content: "Analyze sales", timestamp: 1 },
  }).definition;
  let storedRun: RuntimeRun = {
    id: runId,
    sessionId,
    domainId: scope.domainId,
    correlationId: runId,
    language: "en",
    definition,
    status: "running",
    createdAt: new Date(0).toISOString(),
    finishedAt: null,
    stopReason: null,
    errorMessage: null,
    answerMessageId: null,
    resolvedSkills: [],
    environment: { values: {}, secretNames: [] },
  };
  let seq = 0;
  let messageSeq = 0;
  let contextSeq = 0;
  const runUpdates: Array<{ sql: string; writesRunColumn: boolean; seq: number }> = [];

  const client = {
    async query(sql: string, params: unknown[] = []) {
      if (sql.startsWith('SELECT * FROM "test"."runs"')) {
        return { rows: [{ run: structuredClone(storedRun), seq: String(seq), stream_id: streamId }] };
      }
      if (sql.startsWith('SELECT seq,context_seq,run_id FROM "test"."messages"')) {
        return { rows: [] };
      }
      if (sql.startsWith('UPDATE "test"."sessions" SET message_seq=')) {
        messageSeq += 1;
        contextSeq += 1;
        return { rows: [{ message_seq: String(messageSeq), context_seq: String(contextSeq) }] };
      }
      if (sql.startsWith('UPDATE "test"."runs" SET ')) {
        const writesRunColumn = sql.includes(",run=");
        seq = Number(params[3]);
        if (writesRunColumn) storedRun = structuredClone(params[4] as RuntimeRun);
        runUpdates.push({ sql, writesRunColumn, seq });
        return { rows: [] };
      }
      return { rows: [] };
    },
  };

  const store = Object.assign(Object.create(RuntimeStore.prototype) as RuntimeStore, {
    schema: "test",
    transaction: async <T>(fn: (c: typeof client) => Promise<T>) => fn(client),
  });

  return { store, runUpdates, currentRun: () => storedRun, currentSeq: () => seq };
}

it("rewrites runs.run only when an event actually mutates run fields", async () => {
  const { store, runUpdates, currentRun, currentSeq } = createHarness();
  const tokenUsage = {
    input: 100,
    output: 50,
    cacheRead: 0,
    cacheWrite: 0,
    totalTokens: 150,
    cost: { input: 0, output: 0, total: 0, cacheRead: 0, cacheWrite: 0 },
  };
  const usageEvent = (messageId: string, turn: string) => ({
    total: { input: 100, output: 50, cacheRead: 0, cacheWrite: 0, totalTokens: 150 },
    last: { input: 100, output: 50, cacheRead: 0, cacheWrite: 0, totalTokens: 150 },
    messageId,
    turn,
  });
  const assistantMessage = (stopReason: "toolUse" | "stop", text: string) => ({
    role: "assistant" as const,
    content: [{ type: "text" as const, text }],
    api: "openai-completions",
    provider: "openai",
    model: "gpt-test",
    usage: tokenUsage,
    stopReason,
    timestamp: 10,
  });

  const events: RuntimeAgentEvent[] = [
    { type: "agent_start" },
    { type: "turn_start", turnIndex: 1 },
    { type: "message_start", messageId: "m-user", message: { role: "user", content: "Analyze sales", timestamp: 1 } },
    { type: "message_end", messageId: "m-user", messageSeq: 0, contextSeq: null, message: { role: "user", content: "Analyze sales", timestamp: 1 } },
    // Tool round 1: assistant transitions stopReason null -> "toolUse" (writes run).
    { type: "message_start", messageId: "m-a1", message: assistantMessage("toolUse", "Running first tool") },
    { type: "message_end", messageId: "m-a1", messageSeq: 0, contextSeq: null, message: assistantMessage("toolUse", "Running first tool") },
    { type: "tool_execution_start", toolCallId: "tc-1", toolName: "bash", args: { cmd: "step1" }, display: { kind: "command", command: "step1" } },
    { type: "tool_execution_end", toolCallId: "tc-1", toolName: "bash", display: { kind: "command", command: "step1" }, result: { content: [{ type: "text", text: "ok" }], details: { artifactIds: [] } }, isError: false },
    { type: "message_end", messageId: "m-tr1", messageSeq: 0, contextSeq: null, message: { role: "toolResult", toolCallId: "tc-1", toolName: "bash", content: [{ type: "text", text: "ok" }], isError: false, timestamp: 11 } },
    { type: "usage_updated", usage: usageEvent("m-a1", "1") },
    { type: "turn_end", turnIndex: 1, message: assistantMessage("toolUse", "Running first tool"), toolResults: [] },
    // Tool round 2: assistant keeps stopReason "toolUse" (no change to run -> seq-only update).
    { type: "turn_start", turnIndex: 2 },
    { type: "message_start", messageId: "m-a2", message: assistantMessage("toolUse", "Running second tool") },
    { type: "message_end", messageId: "m-a2", messageSeq: 0, contextSeq: null, message: assistantMessage("toolUse", "Running second tool") },
    { type: "tool_execution_start", toolCallId: "tc-2", toolName: "bash", args: { cmd: "step2" }, display: { kind: "command", command: "step2" } },
    { type: "tool_execution_end", toolCallId: "tc-2", toolName: "bash", display: { kind: "command", command: "step2" }, result: { content: [{ type: "text", text: "ok" }], details: { artifactIds: [] } }, isError: false },
    { type: "message_end", messageId: "m-tr2", messageSeq: 0, contextSeq: null, message: { role: "toolResult", toolCallId: "tc-2", toolName: "bash", content: [{ type: "text", text: "ok" }], isError: false, timestamp: 12 } },
    { type: "usage_updated", usage: usageEvent("m-a2", "2") },
    { type: "turn_end", turnIndex: 2, message: assistantMessage("toolUse", "Running second tool"), toolResults: [] },
    // Final round: assistant transitions stopReason "toolUse" -> "stop" (writes run), followed by agent_end (writes run).
    { type: "turn_start", turnIndex: 3 },
    { type: "message_start", messageId: "m-a3", message: assistantMessage("stop", "Done") },
    { type: "message_end", messageId: "m-a3", messageSeq: 0, contextSeq: null, message: assistantMessage("stop", "Done") },
    { type: "usage_updated", usage: usageEvent("m-a3", "3") },
    { type: "turn_end", turnIndex: 3, message: assistantMessage("stop", "Done"), toolResults: [] },
    { type: "agent_end", messages: [], status: "stopped", stopReason: "stop", errorMessage: null, answerMessageId: "m-a3" },
  ];

  for (const event of events) {
    await store.append(scope, runId, event);
  }

  expect(runUpdates).toHaveLength(events.length);
  const fullRowRewrites = runUpdates.filter((u) => u.writesRunColumn);
  const seqOnlyUpdates = runUpdates.filter((u) => !u.writesRunColumn);

  // Only message_end(toolUse), message_end(stop), and agent_end mutate the run JSONB column.
  expect(fullRowRewrites.map((u) => u.seq)).toEqual([6, 22, 25]);
  expect(seqOnlyUpdates).toHaveLength(events.length - 3);
  for (const update of seqOnlyUpdates) {
    expect(update.sql).toBe('UPDATE "test"."runs" SET seq=$4 WHERE host_id=$1 AND domain_id=$2 AND id=$3');
  }

  expect(currentSeq()).toBe(events.length);
  expect(currentRun()).toMatchObject({
    status: "stopped",
    stopReason: "stop",
    errorMessage: null,
    answerMessageId: "m-a3",
  });
  expect(currentRun().finishedAt).not.toBeNull();
});
