import { z } from "zod";
import type {
  RuntimeImage,
  RuntimeText,
  RuntimeToolDisplay,
  RuntimeUsageCount,
} from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeRunDetail } from "@ontomato/contracts/agent-runtime-details";
import {
  runtimeJsonObjectSchema,
  runtimeJsonValueSchema,
  type RuntimeJsonObject,
  type RuntimeStopReason,
} from "@ontomato/contracts/agent-runtime-values";
import type {
  HarnessFact,
  HarnessToolCallResult,
  HarnessToolPartialResult,
  HarnessTurnResult,
} from "../contract";
import { textBlock } from "./items";
import type { OpenCodeSseEvent } from "./transport";

/**
 * Full set of OpenCode's own file and command tool names across models.
 * Non-GPT-5 models expose read/write/edit/glob/grep/shell; GPT-5+ models expose patch instead of edit/write.
 */
export const OPENCODE_NATIVE_TOOLS = ["read", "write", "edit", "patch", "glob", "grep", "shell"] as const;

const str = z.string();
const nonNeg = z.number().nonnegative();
const tokenUsageSchema = z.object({
  input: nonNeg,
  output: nonNeg,
  reasoning: nonNeg.default(0),
  cache: z.object({
    read: nonNeg.default(0),
    write: nonNeg.default(0),
  }).default({ read: 0, write: 0 }),
});
const sessionErrorSchema = z.object({
  type: str,
  message: str,
}).passthrough();
const toolContentBlock = z.union([
  z.object({ type: z.literal("text"), text: str }),
  z.object({ type: z.literal("file"), mediaType: str, data: str }),
]);

function toUsageCount(raw: z.infer<typeof tokenUsageSchema>): RuntimeUsageCount {
  const cacheRead = raw.cache.read;
  const cacheWrite = raw.cache.write;
  const reasoning = raw.reasoning;
  return {
    input: raw.input,
    output: raw.output,
    cacheRead,
    cacheWrite,
    reasoning,
    totalTokens: raw.input + raw.output + cacheRead + cacheWrite + reasoning,
  };
}

function parsePatchPaths(patchText: string): string[] {
  const paths: string[] = [];
  const seen = new Set<string>();
  for (const line of patchText.split(/\r?\n/)) {
    const match = /^\*\*\* (?:Add File|Delete File|Update File|Move to): (.+)$/.exec(line.trim());
    if (!match) continue;
    const target = match[1]!.trim();
    if (target && !seen.has(target)) {
      seen.add(target);
      paths.push(target);
    }
  }
  return paths;
}

/** OpenCode's own tools: shell commands and file-changing edits/writes/patches; everything else shows as-is. */
export function describeOpenCodeTool(name: string, args: RuntimeJsonObject): RuntimeToolDisplay {
  if (name === "shell" && typeof args.command === "string") {
    return { kind: "command", command: args.command };
  }
  if (name === "write" || name === "edit") {
    const filePath = typeof args.path === "string" ? args.path : typeof args.filePath === "string" ? args.filePath : null;
    if (filePath) return { kind: "file_change", paths: [filePath] };
  }
  if (name === "patch" && typeof args.patchText === "string") {
    const paths = parsePatchPaths(args.patchText);
    if (paths.length > 0) return { kind: "file_change", paths };
  }
  return { kind: "other" };
}

function toRuntimeToolContent(raw: unknown): (RuntimeText | RuntimeImage)[] {
  const parsed = z.array(toolContentBlock).safeParse(raw);
  if (!parsed.success || parsed.data.length === 0) return [textBlock("")];
  const blocks: (RuntimeText | RuntimeImage)[] = [];
  for (const part of parsed.data) {
    if (part.type === "text") {
      blocks.push(textBlock(part.text));
    } else if (part.mediaType.startsWith("image/")) {
      blocks.push({ type: "image", mimeType: part.mediaType, data: part.data });
    }
  }
  return blocks.length > 0 ? blocks : [textBlock("")];
}

function toJsonRecord(value: unknown): RuntimeJsonObject {
  const parsed = runtimeJsonObjectSchema.safeParse(value);
  return parsed.success ? parsed.data : {};
}

function toStepStopReason(finish: string): RuntimeStopReason {
  if (finish === "tool-calls") return "toolUse";
  if (finish === "length") return "length";
  if (finish === "error") return "error";
  return "stop";
}

/**
 * Translates one OpenCode v2.5.1 turn's SSE events into ordered engine facts.
 * OpenCode reports explicit `session.step.started` / `session.step.ended` model-call boundaries,
 * streaming text/reasoning deltas with durable `*.ended` values, and explicit `session.inbox.delivered`
 * consumption signals keyed by caller-provided message IDs.
 */
export class OpenCodeEvents {
  private readonly inboxToInput = new Map<string, string>();
  private readonly consumed = new Set<string>();
  private readonly toolNames = new Map<string, string>();
  private readonly called = new Set<string>();
  private readonly started = new Set<string>();
  private readonly platformTools = new Set<string>();
  private readonly platformResults = new Map<string, HarnessToolCallResult>();
  private readonly endedTools = new Set<string>();
  private lastUsage?: RuntimeUsageCount;
  private lastAssistantId: string | null = null;
  private lastFinish?: string;
  private interrupted = false;
  private detailSeq = 0;
  failure: string | null = null;

  constructor(
    private readonly emit: (fact: HarnessFact) => Promise<void>,
    private readonly sessionId: string,
  ) {}

  registerInput(nativeId: string, inputId: string) {
    this.inboxToInput.set(nativeId, inputId);
  }

  unregisterInput(nativeId: string) {
    this.inboxToInput.delete(nativeId);
  }

  undeliveredInboxIds(): string[] {
    const ids: string[] = [];
    for (const [nativeId, inputId] of this.inboxToInput) {
      if (!this.consumed.has(inputId)) ids.push(nativeId);
    }
    return ids;
  }

  markInterrupted() {
    this.interrupted = true;
  }

  async startTool(id: string, name: string, args: RuntimeJsonObject, isPlatform: boolean) {
    if (isPlatform) this.platformTools.add(id);
    this.toolNames.set(id, name);
    if (!this.called.has(id)) {
      this.called.add(id);
      await this.emit({ type: "tool_call", toolCallId: id, toolName: name, args });
    }
    if (!this.started.has(id)) {
      this.started.add(id);
      await this.emit({ type: "tool_start", toolCallId: id, toolName: name, args });
    }
  }

  progress(id: string, partialResult: HarnessToolPartialResult) {
    if (!this.started.has(id) || this.endedTools.has(id)) return Promise.resolve();
    return this.emit({ type: "tool_update", toolCallId: id, partialResult });
  }

  /** Record an authoritative host result for a platform tool until OpenCode settles the tool event. */
  reply(id: string, result: HarnessToolCallResult) {
    this.platformResults.set(id, result);
  }

  private async endTool(id: string, outcome: HarnessToolCallResult) {
    if (!this.started.has(id) || this.endedTools.has(id)) return;
    this.endedTools.add(id);
    await this.emit({ type: "tool_end", toolCallId: id, ...outcome });
  }

  private detail(detail: RuntimeRunDetail & { scope: "run" | "tool" }) {
    return this.emit({ type: "detail", detail });
  }

  /** Process one SSE frame; returns a terminal HarnessTurnResult when execution settles. */
  async event(frame: OpenCodeSseEvent): Promise<HarnessTurnResult | null> {
    const data = frame.data;
    if (!data || data.sessionID !== this.sessionId) return null;

    switch (frame.type) {
      case "session.inbox.delivered": {
        const inboxId = str.parse(data.inboxID);
        const inputId = this.inboxToInput.get(inboxId);
        if (inputId && !this.consumed.has(inputId)) {
          this.consumed.add(inputId);
          await this.emit({ type: "input_consumed", inputId });
        }
        return null;
      }

      case "session.step.started": {
        if (typeof data.assistantMessageID === "string") {
          this.lastAssistantId = data.assistantMessageID;
        }
        await this.emit({ type: "model_call_start" });
        return null;
      }

      case "session.text.delta": {
        const { assistantMessageID, ordinal, delta } = z.object({
          assistantMessageID: str,
          ordinal: nonNeg,
          delta: str,
        }).parse(data);
        await this.emit({ type: "text_delta", item: `${assistantMessageID}:text:${ordinal}`, delta });
        return null;
      }

      case "session.text.ended": {
        const { assistantMessageID, ordinal, text } = z.object({
          assistantMessageID: str,
          ordinal: nonNeg,
          text: str,
        }).parse(data);
        await this.emit({ type: "text_end", item: `${assistantMessageID}:text:${ordinal}`, text });
        return null;
      }

      case "session.reasoning.delta": {
        const { assistantMessageID, ordinal, delta } = z.object({
          assistantMessageID: str,
          ordinal: nonNeg,
          delta: str,
        }).parse(data);
        await this.emit({ type: "thinking_delta", item: `${assistantMessageID}:reasoning:${ordinal}`, delta });
        return null;
      }

      case "session.reasoning.ended": {
        const { assistantMessageID, ordinal, text } = z.object({
          assistantMessageID: str,
          ordinal: nonNeg,
          text: str,
        }).parse(data);
        await this.emit({ type: "thinking_end", item: `${assistantMessageID}:reasoning:${ordinal}`, text });
        return null;
      }

      case "session.tool.input.started": {
        const { id, name } = z.object({ id: str, name: str }).parse(data);
        this.toolNames.set(id, name);
        return null;
      }

      case "session.tool.called": {
        const id = str.parse(data.id);
        const name = typeof data.name === "string" ? data.name : this.toolNames.get(id);
        if (!name) throw new Error(`OpenCode reported session.tool.called for ${id} without a tool name`);
        const args = toJsonRecord(data.input);
        await this.startTool(id, name, args, this.platformTools.has(id));
        return null;
      }

      case "session.tool.progress": {
        const id = str.parse(data.id);
        if (this.platformTools.has(id)) return null;
        const metadata = data.metadata;
        if (metadata && typeof metadata === "object" && !Array.isArray(metadata)) {
          const record = metadata as Record<string, unknown>;
          if ("ontomatoPartial" in record) return null;
          const output = typeof record.output === "string"
            ? record.output
            : typeof record.notice === "string"
              ? record.notice
              : null;
          if (output !== null) {
            await this.progress(id, { text: output });
          }
        }
        return null;
      }

      case "session.tool.success": {
        const id = str.parse(data.id);
        if (this.platformTools.has(id)) {
          const result = this.platformResults.get(id);
          if (result) {
            this.platformResults.delete(id);
            await this.endTool(id, result);
          }
          return null;
        }
        const metadata = runtimeJsonValueSchema.safeParse(data.metadata);
        await this.endTool(id, {
          isError: false,
          result: {
            content: toRuntimeToolContent(data.content),
            details: metadata.success ? { data: metadata.data } : {},
          },
        });
        return null;
      }

      case "session.tool.failed": {
        const id = str.parse(data.id);
        const error = sessionErrorSchema.parse(data.error);
        const metadataRecord =
          data.metadata && typeof data.metadata === "object" && !Array.isArray(data.metadata)
            ? (data.metadata as Record<string, unknown>)
            : null;
        const toolInterrupted = this.interrupted || error.type === "aborted" || metadataRecord?.interrupted === true;
        if (this.platformTools.has(id)) {
          const result = this.platformResults.get(id);
          // Only a platform tool that actually received an authoritative host result ends; cancelled calls stay open.
          if (result && !toolInterrupted) {
            this.platformResults.delete(id);
            await this.endTool(id, result);
          }
          return null;
        }
        if (toolInterrupted) return null;
        const metadata = runtimeJsonValueSchema.safeParse(data.metadata);
        const content = Array.isArray(data.content) && data.content.length > 0
          ? toRuntimeToolContent(data.content)
          : [textBlock(error.message)];
        await this.endTool(id, {
          isError: true,
          result: {
            content,
            details: metadata.success ? { data: metadata.data } : {},
          },
        });
        return null;
      }

      case "session.step.ended": {
        const finish = str.parse(data.finish);
        this.lastFinish = finish;
        const tokens = tokenUsageSchema.safeParse(data.tokens);
        if (tokens.success) {
          this.lastUsage = toUsageCount(tokens.data);
        }
        await this.emit({
          type: "model_call_end",
          meta: {
            stopReason: toStepStopReason(finish),
            ...(typeof data.rawFinish === "string" ? { rawStopReason: data.rawFinish } : {}),
          },
        });
        return null;
      }

      case "session.step.failed": {
        const error = sessionErrorSchema.parse(data.error);
        const isAborted = this.interrupted || error.type === "aborted";
        if (!isAborted) this.failure = error.message;
        const tokens = tokenUsageSchema.safeParse(data.tokens);
        if (tokens.success) {
          this.lastUsage = toUsageCount(tokens.data);
        }
        await this.emit({
          type: "model_call_end",
          meta: {
            stopReason: isAborted ? "aborted" : "error",
            errorMessage: error.message,
          },
        });
        return null;
      }

      case "session.usage.updated": {
        const tokens = tokenUsageSchema.safeParse(data.tokens);
        if (tokens.success) {
          const total = toUsageCount(tokens.data);
          await this.emit({
            type: "usage",
            usage: {
              last: this.lastUsage ?? total,
              total,
              turn: this.lastAssistantId,
            },
          });
        }
        return null;
      }

      case "session.compaction.started": {
        const reason = typeof data.reason === "string" ? data.reason : "auto";
        await this.detail({
          category: "compaction",
          key: `compaction:${++this.detailSeq}`,
          scope: "run",
          ref: null,
          status: "started",
          text: `Compacting context (${reason})`,
        });
        return null;
      }

      case "session.compaction.ended": {
        await this.detail({
          category: "compaction",
          key: `compaction:${++this.detailSeq}`,
          scope: "run",
          ref: null,
          status: "completed",
          text: "Context compacted",
        });
        return null;
      }

      case "session.compaction.failed": {
        const error = sessionErrorSchema.safeParse(data.error);
        await this.detail({
          category: "compaction",
          key: `compaction:${++this.detailSeq}`,
          scope: "run",
          ref: null,
          status: "completed",
          text: error.success ? `Context compaction failed: ${error.data.message}` : "Context compaction failed",
        });
        return null;
      }

      case "session.execution.succeeded":
        return {
          stopReason: this.lastFinish === "tool-calls" ? "toolUse" : "stop",
          errorMessage: null,
        };

      case "session.execution.interrupted":
        return {
          stopReason: "aborted",
          errorMessage: null,
        };

      case "session.execution.failed": {
        const error = sessionErrorSchema.safeParse(data.error);
        const message = error.success ? error.data.message : this.failure ?? "OpenCode execution failed";
        return {
          stopReason: "error",
          errorMessage: message,
        };
      }

      default:
        return null;
    }
  }
}
