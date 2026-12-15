import { z } from "zod";
import { runtimeRunDetailSchema } from "@ontomato/contracts/agent-runtime-details";
import {
  runtimeToolResultDetailsSchema, runtimeToolResultSchema, runtimeUsageUpdateSchema,
} from "@ontomato/contracts/agent-runtime-events";
import { runtimeAssistantMessageSchema } from "@ontomato/contracts/agent-runtime-messages";
import { runtimeJsonObjectSchema, runtimeJsonValueSchema, runtimeKeySchema } from "@ontomato/contracts/agent-runtime-values";
import type { HarnessFact } from "../contract";

const key = runtimeKeySchema;
const text = z.string();
const phase = z.enum(["process", "answer"]).optional();
const call = z.object({ toolCallId: key, toolName: key, args: runtimeJsonObjectSchema });
const meta = runtimeAssistantMessageSchema.omit({
  role: true, content: true, origin: true, timestamp: true, phase: true,
}).partial();

export const claudeFactSchema: z.ZodType<HarnessFact, z.ZodTypeDef, unknown> = z.discriminatedUnion("type", [
  z.object({ type: z.literal("model_call_start") }).strict(),
  z.object({ type: z.literal("model_call_end"), meta }).strict(),
  z.object({ type: z.literal("text_delta"), item: key, delta: text, phase }).strict(),
  z.object({ type: z.literal("thinking_delta"), item: key, delta: text }).strict(),
  z.object({ type: z.literal("text_end"), item: key, text, phase, textSignature: text.optional() }).strict(),
  z.object({
    type: z.literal("thinking_end"), item: key, text, thinkingSignature: text.optional(), redacted: z.boolean().optional(),
  }).strict(),
  call.extend({
    type: z.literal("tool_call"), thoughtSignature: text.optional(), namespace: text.optional(), argumentsError: text.optional(),
  }).strict(),
  call.extend({ type: z.literal("tool_start") }).strict(),
  z.object({
    type: z.literal("tool_update"), toolCallId: key,
    partialResult: z.object({ text, data: runtimeJsonValueSchema.optional() }).strict(),
  }).strict(),
  z.object({
    type: z.literal("tool_end"), toolCallId: key, isError: z.boolean(), durationMs: z.number().finite().nonnegative().optional(),
    result: runtimeToolResultSchema.extend({ details: runtimeToolResultDetailsSchema.omit({ artifactIds: true }) }),
  }).strict(),
  z.object({ type: z.literal("input_consumed"), inputId: key }).strict(),
  z.object({ type: z.literal("usage"), usage: runtimeUsageUpdateSchema.omit({ messageId: true }) }).strict(),
  z.object({
    type: z.literal("detail"),
    detail: runtimeRunDetailSchema.refine(
      (detail): detail is Extract<HarnessFact, { type: "detail" }>["detail"] =>
        detail.scope === "run" || detail.scope === "tool",
    ),
  }).strict(),
]);
