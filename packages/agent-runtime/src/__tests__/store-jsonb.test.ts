import { expect, it } from "vitest";
import { runtimeStartRunRequestSchema, type RuntimeRun } from "@ontomato/contracts/agent-runtime";
import type { RuntimeAgentEvent } from "@ontomato/contracts/agent-runtime-events";
import { RuntimeStore, type Scope } from "../store";

const scope: Scope = { hostId: "host", domainId: "domain" };
const sessionId = "11111111-1111-4111-8111-111111111111";
const runId = "22222222-2222-4222-8222-222222222222";
const streamId = "33333333-3333-4333-8333-333333333333";

function hasUnstorable(value: unknown): boolean {
  if (typeof value === "string") {
    for (let index = 0; index < value.length; index += 1) {
      const code = value.charCodeAt(index);
      if (code === 0) return true;
      if (code >= 0xd800 && code <= 0xdbff) {
        const low = value.charCodeAt(index + 1);
        if (!(low >= 0xdc00 && low <= 0xdfff)) return true;
        index += 1;
      } else if (code >= 0xdc00 && code <= 0xdfff) return true;
    }
    return false;
  }
  if (value === null || typeof value !== "object") return false;
  if (Array.isArray(value)) return value.some(hasUnstorable);
  if (value instanceof Date || Buffer.isBuffer(value)) return false;
  return Object.entries(value).some(([key, item]) => hasUnstorable(key) || hasUnstorable(item));
}

/** Mirrors PostgreSQL's jsonb rejection of U+0000 and unpaired surrogate escapes (SQLSTATE 22P05). */
function assertPostgresJsonb(value: unknown) {
  if (typeof value !== "object" || value === null) return;
  if (hasUnstorable(value)) throw Object.assign(new Error("unsupported Unicode escape sequence"), { code: "22P05" });
}

function createHarness() {
  const definition = runtimeStartRunRequestSchema.parse({
    language: "zh-CN",
    definition: { systemPrompt: "x".repeat(16_384), modelId: null, skills: [], externalMcp: [], sandbox: { limits: {} } },
    input: { role: "user", content: "检查附件", timestamp: 1 },
  }).definition;
  let storedRun: RuntimeRun = {
    id: runId,
    sessionId,
    domainId: scope.domainId,
    correlationId: runId,
    language: "zh-CN",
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
  const events: unknown[] = [];
  const messages: unknown[] = [];
  const client = {
    async query(sql: string, params: unknown[] = []) {
      for (const param of params) assertPostgresJsonb(param);
      if (sql.startsWith('SELECT * FROM "test"."runs"')) {
        return { rows: [{ run: structuredClone(storedRun), seq: String(seq), stream_id: streamId }] };
      }
      if (sql.startsWith('SELECT seq,context_seq,run_id FROM "test"."messages"')) return { rows: [] };
      if (sql.startsWith('UPDATE "test"."sessions" SET message_seq=')) {
        messageSeq += 1;
        return { rows: [{ message_seq: String(messageSeq), context_seq: String(messageSeq) }] };
      }
      if (sql.startsWith('INSERT INTO "test"."messages"')) {
        messages.push(structuredClone(params[6]));
        return { rows: [] };
      }
      if (sql.startsWith('INSERT INTO "test"."events"')) {
        events.push(structuredClone(params[4]));
        return { rows: [] };
      }
      if (sql.startsWith('UPDATE "test"."runs" SET ')) {
        seq = Number(params[3]);
        if (sql.includes(",run=")) storedRun = structuredClone(params[4] as RuntimeRun);
        return { rows: [] };
      }
      return { rows: [] };
    },
  };
  const store = Object.assign(Object.create(RuntimeStore.prototype) as RuntimeStore, {
    schema: "test",
    transaction: async <T>(fn: (c: typeof client) => Promise<T>) => fn(client),
  });
  return { store, events, messages, currentRun: () => storedRun };
}

it("persists a tool result with actual NUL and lone surrogates once across event, message and run", async () => {
  const { store, events, messages, currentRun } = createHarness();
  const text = "前\u0000后 😀 \\u0000 C:\\data\\客户\\表.json {\"ok\":true} \uD800";
  const toolEvent = {
    type: "tool_execution_end",
    toolCallId: "tool-12",
    toolName: "bash",
    display: { kind: "command", command: "inspect" },
    result: { content: [{ type: "text", text }], details: { artifactIds: [] } },
    isError: false,
    outcome: "success",
  } as RuntimeAgentEvent;
  expect(() => assertPostgresJsonb(toolEvent)).toThrow(/unsupported Unicode escape sequence/);

  const envelope = await store.append(scope, runId, toolEvent);
  expect(envelope.event).toMatchObject({ type: "tool_execution_end", toolCallId: "tool-12", outcome: "success" });
  expect(events).toHaveLength(1);
  const stored = (events[0] as { event: Extract<RuntimeAgentEvent, { type: "tool_execution_end" }> }).event;
  expect(stored.result.content[0]).toMatchObject({
    type: "text",
    text: "前\\u0000后 😀 \\u0000 C:\\data\\客户\\表.json {\"ok\":true} \\ud800",
  });
  expect(hasUnstorable(events[0])).toBe(false);
  // The engine's fact retains its original value; only the database copy is escaped.
  expect((toolEvent as Extract<RuntimeAgentEvent, { type: "tool_execution_end" }>).result.content[0]).toMatchObject({ text });
  expect(text).toContain("\u0000");

  const toolResultMessage = {
    type: "message_end",
    messageId: "tool-result-12",
    messageSeq: 0,
    contextSeq: null,
    message: {
      role: "toolResult",
      toolCallId: "tool-12",
      toolName: "bash",
      isError: false,
      outcome: "success",
      content: [{ type: "text", text }],
      details: { artifactIds: [], note: "路径 C:\\数据\\结果.json" },
      timestamp: Date.now(),
    },
  } as RuntimeAgentEvent;
  await store.append(scope, runId, toolResultMessage);
  expect(messages).toHaveLength(1);
  expect((messages[0] as { content: { text: string }[] }).content[0]?.text).toContain("\\u0000");
  expect(hasUnstorable(messages[0])).toBe(false);
  const storedToolResult = events[1] as { event: { message: { content: { text: string }[] } } };
  expect(storedToolResult.event.message.content[0]?.text).toBe("前\\u0000后 😀 \\u0000 C:\\data\\客户\\表.json {\"ok\":true} \\ud800");

  const failedAssistant = {
    type: "message_end",
    messageId: "assistant-last",
    messageSeq: 0,
    contextSeq: null,
    message: {
      role: "assistant",
      content: [],
      api: null,
      provider: null,
      model: null,
      usage: null,
      origin: "runtime",
      timestamp: Date.now(),
      stopReason: "error",
      errorMessage: "无法保存\u0000\uD800",
    },
  } as RuntimeAgentEvent;
  await store.append(scope, runId, failedAssistant);
  expect(messages).toHaveLength(2);
  expect(currentRun().errorMessage).toBe("无法保存\\u0000\\ud800");
  expect(hasUnstorable(messages)).toBe(false);
  expect(hasUnstorable(currentRun())).toBe(false);
  expect(events.filter(event => (event as { event?: { type?: string } }).event?.type === "tool_execution_end")).toHaveLength(1);
  expect(failedAssistant.type === "message_end" && failedAssistant.message.role === "assistant" && failedAssistant.message.errorMessage).toBe("无法保存\u0000\uD800");

  await store.append(scope, runId, {
    type: "agent_end",
    messages: [{
      role: "assistant", content: [{ type: "text", text: "结束\u0000" }], api: null, provider: null, model: null,
      usage: null, origin: "runtime", timestamp: Date.now(), stopReason: "error", errorMessage: "终态\u0000\uD800",
    }],
    status: "stopped",
    stopReason: "error",
    errorMessage: "终态\u0000\uD800",
    answerMessageId: null,
  } as RuntimeAgentEvent);
  expect(currentRun().status).toBe("stopped");
  expect(currentRun().errorMessage).toBe("终态\\u0000\\ud800");
  expect(hasUnstorable(events)).toBe(false);
  expect(events.filter(event => (event as { event?: { type?: string } }).event?.type === "tool_execution_end")).toHaveLength(1);
});
