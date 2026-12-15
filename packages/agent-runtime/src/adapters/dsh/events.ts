import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import type { HarnessFact, HarnessToolCallResult, HarnessTurnResult } from "../contract";
import type { DshSessionEvent } from "./transport";

const textBlock = z.object({ type: z.literal("text"), text: z.string() });
const assistantBlock = z.discriminatedUnion("type", [
  textBlock,
  z.object({ type: z.literal("reasoning"), text: z.string() }),
  z.object({ type: z.literal("tool-call"), id: z.string(), name: z.string(), arguments: z.string() }),
]);
const usage = z.object({
  inputTokens: z.number(),
  outputTokens: z.number(),
  cacheReadTokens: z.number().optional(),
  cacheWriteTokens: z.number().optional(),
  reasoningTokens: z.number().optional(),
  totalTokens: z.number().optional(),
});

const modelStream = z.array(z.object({ chunk: z.object({
  type: z.string(),
  reason: z.object({ kind: z.string() }).optional(),
  usage: usage.optional(),
}).optional() }));

async function reportUsage(tokens: z.infer<typeof usage> | undefined, emit: (fact: HarnessFact) => Promise<void>) {
  if (!tokens) return;
  const cacheRead = tokens.cacheReadTokens ?? 0;
  const cacheWrite = tokens.cacheWriteTokens ?? 0;
  await emit({ type: "usage", usage: { turn: null, total: null, last: {
    input: tokens.inputTokens,
    output: tokens.outputTokens,
    cacheRead,
    cacheWrite,
    reasoning: tokens.reasoningTokens,
    totalTokens: tokens.totalTokens ?? tokens.inputTokens + tokens.outputTokens + cacheRead + cacheWrite,
  } } });
}

function lastUsage(stream: z.infer<typeof modelStream>) {
  return stream.slice().reverse().find(({ chunk }) => chunk?.type === "usage")?.chunk?.usage;
}

const turnEnd = z.object({ reason: z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("completed") }),
  z.object({ kind: z.literal("max-tokens") }),
  z.object({ kind: z.literal("aborted") }),
  z.object({ kind: z.literal("blocked") }),
  z.object({ kind: z.literal("error"), error: z.object({ message: z.string() }) }),
]) });

export function terminal(data: unknown): HarnessTurnResult {
  const { reason } = turnEnd.parse(data);
  switch (reason.kind) {
    case "completed": return { stopReason: "stop", errorMessage: null };
    case "max-tokens": return { stopReason: "length", errorMessage: null };
    case "aborted": return { stopReason: "aborted", errorMessage: null };
    case "blocked": return { stopReason: "error", errorMessage: "DSH blocked the turn" };
    case "error": return { stopReason: "error", errorMessage: reason.error.message };
  }
}

function parseArgs(raw: string) {
  try {
    return { args: runtimeJsonObjectSchema.parse(JSON.parse(raw)) };
  } catch (error) {
    if (!(error instanceof SyntaxError || error instanceof z.ZodError)) throw error;
    return { args: {}, argumentsError: error.message };
  }
}

export async function reportEvent(
  event: DshSessionEvent,
  emit: (fact: HarnessFact) => Promise<void>,
  platformResults: ReadonlyMap<string, HarnessToolCallResult | null>,
  started: Set<string>,
  attemptId: string,
) {
  switch (event.type) {
    case "step/start":
      return emit({ type: "model_call_start" });
    case "assistant/message": {
      const { message, usage: tokens, stream } = z.object({
        message: z.object({ content: z.array(assistantBlock) }),
        usage: usage.optional(),
        stream: modelStream,
      }).parse(event.data);
      for (const [index, block] of message.content.entries()) {
        const item = `${attemptId}:${index}`;
        switch (block.type) {
          case "text": await emit({ type: "text_end", item, text: block.text }); break;
          case "reasoning": await emit({ type: "thinking_end", item, text: block.text }); break;
          case "tool-call": {
            const call = { type: "tool_call", toolCallId: block.id, toolName: block.name } as const;
            const parsed = parseArgs(block.arguments);
            await emit({ ...call, ...parsed });
            break;
          }
        }
      }
      const length = stream.some(({ chunk }) => chunk?.type === "finish" && chunk.reason?.kind === "max-tokens");
      await emit({ type: "model_call_end", meta: length ? { stopReason: "length" } : {} });
      await reportUsage(tokens ?? lastUsage(stream), emit);
      break;
    }
    case "assistant/attempt": {
      const { stream } = z.object({ stream: modelStream }).parse(event.data);
      const aborted = stream.some(({ chunk }) => chunk?.type === "finish" && chunk.reason?.kind === "aborted");
      await emit({ type: "model_call_end", meta: { stopReason: aborted ? "aborted" : "error" } });
      return reportUsage(lastUsage(stream), emit);
    }
    case "compaction/start":
    case "compaction/end": {
      const { compactionId, error } = z.object({
        compactionId: z.string(), error: z.string().optional(),
      }).parse(event.data);
      const key = `dsh-compaction:${compactionId}`;
      if (error !== undefined) return emit({ type: "detail", detail: {
        scope: "run", category: "diagnostic", level: "error", key,
        text: `DSH context compaction failed: ${error}`, ref: null, action: null,
      } });
      const status = event.type === "compaction/start" ? "started" : "completed";
      return emit({ type: "detail", detail: {
        scope: "run", category: "compaction", status, key,
        text: `DSH context compaction ${status}`, ref: null,
      } });
    }
    case "tool/result": {
      const { message, error } = z.object({
        message: z.object({ toolCallId: z.string(), isError: z.boolean(), content: z.unknown() }),
        error: z.object({ code: z.string().optional() }).optional(),
      }).parse(event.data);
      if (!started.delete(message.toolCallId) || error?.code === "TOOL_OUTCOME_UNKNOWN" || error?.code === "ABORTED") return;
      const platform = platformResults.get(message.toolCallId);
      if (platform === null) return;
      const result = platform ?? {
        isError: message.isError, result: { content: z.array(textBlock).parse(message.content), details: {} },
      };
      return emit({ type: "tool_end", toolCallId: message.toolCallId, ...result });
    }
  }
}
