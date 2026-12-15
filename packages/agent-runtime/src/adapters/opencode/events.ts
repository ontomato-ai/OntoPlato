import { readFileSync } from "node:fs";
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
  runtimeSequenceSchema,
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
 * Full set of OpenCode's own file and command tool names across models, loaded from the single
 * shared definition also consumed by bridge-plugin/index.mjs.
 * Non-GPT-5 models expose read/write/edit/glob/grep/shell; GPT-5+ models expose patch instead of edit/write.
 */
export const OPENCODE_NATIVE_TOOLS: readonly string[] = Object.freeze(
  z
    .array(z.string().min(1))
    .parse(JSON.parse(readFileSync(new URL("./bridge-plugin/native-tools.json", import.meta.url), "utf8"))),
);

const str = z.string();
const nonNegInt = runtimeSequenceSchema;
const tokenUsageSchema = z.object({
  input: nonNegInt,
  output: nonNegInt,
  reasoning: nonNegInt.default(0),
  cache: z
    .object({
      read: nonNegInt.default(0),
      write: nonNegInt.default(0),
    })
    .default({ read: 0, write: 0 }),
});
const sessionErrorSchema = z
  .object({
    type: str,
    message: str,
  })
  .passthrough();
const toolContentBlock = z.union([
  z.object({ type: z.literal("text"), text: str }),
  z.object({ type: z.literal("file"), mediaType: str.min(1), data: str }),
]);
const usageRecordedSourceSchema = z.enum(["title", "compaction", "generate"]);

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
  const parsed = z.array(toolContentBlock).min(1).parse(raw);
  const blocks: (RuntimeText | RuntimeImage)[] = [];
  for (const part of parsed) {
    if (part.type === "text") {
      blocks.push(textBlock(part.text));
    } else if (part.mediaType.startsWith("image/")) {
      blocks.push({ type: "image", mimeType: part.mediaType, data: part.data });
    } else {
      blocks.push(textBlock(`[file: ${part.mediaType}]`));
    }
  }
  return blocks;
}

function toJsonRecord(value: unknown): RuntimeJsonObject {
  return runtimeJsonObjectSchema.parse(value);
}

function toStepStopReason(finish: string): RuntimeStopReason {
  if (finish === "tool-calls") return "toolUse";
  if (finish === "length") return "length";
  if (finish === "error") return "error";
  return "stop";
}

type DeferredToolFact =
  | { readonly type: "start"; readonly id: string; readonly name: string; readonly args: RuntimeJsonObject }
  | { readonly type: "update"; readonly id: string; readonly partialResult: HarnessToolPartialResult }
  | { readonly type: "end"; readonly id: string; readonly outcome: HarnessToolCallResult };

interface PendingUsageEntry {
  readonly callId: string;
  readonly last: RuntimeUsageCount;
  readonly turn: string | null;
}

/**
 * Translates one OpenCode v2.5.1 turn's SSE events into ordered engine facts.
 * - `session.tool.called` reports `tool_call` (intent) only; `tool_start` is emitted only once the
 *   tool actually passes validation and begins executing (`tool_invoke` for platform tools, or
 *   `session.tool.progress` for native tools).
 * - While a model output stream is still open (`inStep && !stepStreamed`), tool start, progress,
 *   and end facts are queued in arrival order and flushed only on `session.step.streamed` (or step
 *   settlement), so a fast tool completing mid-stream never splits the assistant message batch.
 * - Because OpenCode emits `session.step.ended` after tools finish, `model_call_end` is emitted
 *   only when `tool_start` has not already closed the assistant message for that step.
 * - Per-call usage is keyed by its native step/compaction identifier and paired with asynchronous
 *   `session.usage.updated` totals via order-independent FIFO queues, never cleared on subsequent
 *   steps or compactions.
 */
export class OpenCodeEvents {
  private readonly inboxToInput = new Map<string, string>();
  private readonly consumed = new Set<string>();
  private readonly deliveredInbox = new Set<string>();
  private readonly toolNames = new Map<string, string>();
  private readonly calledTools = new Map<string, { readonly name: string; readonly args: RuntimeJsonObject }>();
  private readonly started = new Set<string>();
  private readonly deferredStartIds = new Set<string>();
  private readonly deferredEndIds = new Set<string>();
  private deferredToolFacts: DeferredToolFact[] = [];
  private readonly platformTools = new Set<string>();
  private readonly platformResults = new Map<string, HarnessToolCallResult>();
  private readonly endedTools = new Set<string>();
  private inStep = false;
  private stepStreamed = false;
  private stepHadToolStart = false;
  private readonly pendingUsageQueue: PendingUsageEntry[] = [];
  private readonly unconsumedTotals: RuntimeUsageCount[] = [];
  private readonly recordedUsageCallIds = new Set<string>();
  private activeCompactionKey: string | null = null;
  private lastAssistantId: string | null = null;
  private lastFinish?: string;
  private interrupted = false;
  private detailSeq = 0;
  private usageSeq = 0;
  failure: string | null = null;

  constructor(
    private readonly emit: (fact: HarnessFact) => Promise<void>,
    private readonly sessionId: string,
  ) {}

  registerInput(nativeId: string, inputId: string) {
    this.inboxToInput.set(nativeId, inputId);
  }

  isDelivered(nativeId: string): boolean {
    return this.deliveredInbox.has(nativeId);
  }

  undeliveredInboxIds(): string[] {
    const ids: string[] = [];
    for (const nativeId of this.inboxToInput.keys()) {
      if (!this.deliveredInbox.has(nativeId)) ids.push(nativeId);
    }
    return ids;
  }

  markInterrupted() {
    this.interrupted = true;
  }

  hasPendingUsage(): boolean {
    return this.pendingUsageQueue.length > 0;
  }

  /** Flush any per-call usage whose asynchronous cumulative `session.usage.updated` never arrived. */
  async finish() {
    while (this.pendingUsageQueue.length > 0) {
      const pending = this.pendingUsageQueue.shift()!;
      await this.emit({
        type: "usage",
        usage: {
          last: pending.last,
          total: null,
          turn: pending.turn,
        },
      });
    }
  }

  private isStartedOrDeferred(id: string): boolean {
    return this.started.has(id) || this.deferredStartIds.has(id);
  }

  private isEndedOrDeferred(id: string): boolean {
    return this.endedTools.has(id) || this.deferredEndIds.has(id);
  }

  private async emitToolStart(id: string, name: string, args: RuntimeJsonObject) {
    if (this.started.has(id)) return;
    this.started.add(id);
    this.stepHadToolStart = true;
    await this.emit({ type: "tool_start", toolCallId: id, toolName: name, args });
  }

  private async flushDeferredToolFacts() {
    if (this.deferredToolFacts.length === 0) return;
    const queued = this.deferredToolFacts;
    this.deferredToolFacts = [];
    this.deferredStartIds.clear();
    this.deferredEndIds.clear();
    for (const entry of queued) {
      if (entry.type === "start") {
        await this.emitToolStart(entry.id, entry.name, entry.args);
      } else if (entry.type === "update") {
        if (this.started.has(entry.id) && !this.endedTools.has(entry.id)) {
          await this.emit({ type: "tool_update", toolCallId: entry.id, partialResult: entry.partialResult });
        }
      } else {
        if (this.started.has(entry.id) && !this.endedTools.has(entry.id)) {
          this.endedTools.add(entry.id);
          await this.emit({ type: "tool_end", toolCallId: entry.id, ...entry.outcome });
        }
      }
    }
  }

  private async recordCallUsage(entry: PendingUsageEntry, expectTotalUpdate: boolean) {
    if (this.recordedUsageCallIds.has(entry.callId)) return;
    this.recordedUsageCallIds.add(entry.callId);
    if (!expectTotalUpdate) {
      await this.emit({
        type: "usage",
        usage: { last: entry.last, total: null, turn: entry.turn },
      });
      return;
    }
    const earlyTotal = this.unconsumedTotals.shift();
    if (earlyTotal !== undefined) {
      await this.emit({
        type: "usage",
        usage: { last: entry.last, total: earlyTotal, turn: entry.turn },
      });
      return;
    }
    this.pendingUsageQueue.push(entry);
  }

  private async recordSessionTotalUsage(total: RuntimeUsageCount) {
    const pending = this.pendingUsageQueue.shift();
    if (pending !== undefined) {
      await this.emit({
        type: "usage",
        usage: { last: pending.last, total, turn: pending.turn },
      });
      return;
    }
    this.unconsumedTotals.push(total);
  }

  async startTool(id: string, name: string, args: RuntimeJsonObject, isPlatform: boolean) {
    if (isPlatform) this.platformTools.add(id);
    this.toolNames.set(id, name);
    if (!this.calledTools.has(id)) {
      this.calledTools.set(id, { name, args });
      await this.emit({ type: "tool_call", toolCallId: id, toolName: name, args });
    }
    if (this.isStartedOrDeferred(id)) return;
    if (this.inStep && !this.stepStreamed) {
      this.deferredStartIds.add(id);
      this.deferredToolFacts.push({ type: "start", id, name, args });
      return;
    }
    await this.emitToolStart(id, name, args);
  }

  async progress(id: string, partialResult: HarnessToolPartialResult) {
    if (this.isEndedOrDeferred(id)) return;
    if (this.deferredStartIds.has(id)) {
      this.deferredToolFacts.push({ type: "update", id, partialResult });
      return;
    }
    if (!this.started.has(id)) return;
    await this.emit({ type: "tool_update", toolCallId: id, partialResult });
  }

  /** Record an authoritative host result for a platform tool until OpenCode settles the tool event. */
  reply(id: string, result: HarnessToolCallResult) {
    this.platformResults.set(id, result);
  }

  private async endTool(id: string, outcome: HarnessToolCallResult) {
    if (this.isEndedOrDeferred(id)) return;
    if (this.inStep && !this.stepStreamed) {
      if (!this.deferredStartIds.has(id)) return;
      this.deferredEndIds.add(id);
      this.deferredToolFacts.push({ type: "end", id, outcome });
      return;
    }
    if (!this.started.has(id)) return;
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
        this.deliveredInbox.add(inboxId);
        const inputId = this.inboxToInput.get(inboxId);
        if (inputId && !this.consumed.has(inputId)) {
          this.consumed.add(inputId);
          await this.emit({ type: "input_consumed", inputId });
        }
        return null;
      }

      case "session.step.started": {
        await this.flushDeferredToolFacts();
        if (typeof data.assistantMessageID === "string") {
          this.lastAssistantId = data.assistantMessageID;
        }
        this.inStep = true;
        this.stepStreamed = false;
        this.stepHadToolStart = false;
        await this.emit({ type: "model_call_start" });
        return null;
      }

      case "session.step.streamed": {
        this.stepStreamed = true;
        await this.flushDeferredToolFacts();
        return null;
      }

      case "session.text.delta": {
        const { assistantMessageID, ordinal, delta } = z
          .object({
            assistantMessageID: str,
            ordinal: nonNegInt,
            delta: str,
          })
          .parse(data);
        await this.emit({ type: "text_delta", item: `${assistantMessageID}:text:${ordinal}`, delta });
        return null;
      }

      case "session.text.ended": {
        const { assistantMessageID, ordinal, text } = z
          .object({
            assistantMessageID: str,
            ordinal: nonNegInt,
            text: str,
          })
          .parse(data);
        await this.emit({ type: "text_end", item: `${assistantMessageID}:text:${ordinal}`, text });
        return null;
      }

      case "session.reasoning.delta": {
        const { assistantMessageID, ordinal, delta } = z
          .object({
            assistantMessageID: str,
            ordinal: nonNegInt,
            delta: str,
          })
          .parse(data);
        await this.emit({ type: "thinking_delta", item: `${assistantMessageID}:reasoning:${ordinal}`, delta });
        return null;
      }

      case "session.reasoning.ended": {
        const { assistantMessageID, ordinal, text } = z
          .object({
            assistantMessageID: str,
            ordinal: nonNegInt,
            text: str,
          })
          .parse(data);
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
        this.toolNames.set(id, name);
        if (!this.calledTools.has(id)) {
          this.calledTools.set(id, { name, args });
          await this.emit({ type: "tool_call", toolCallId: id, toolName: name, args });
        }
        return null;
      }

      case "session.tool.progress": {
        const id = str.parse(data.id);
        if (this.platformTools.has(id)) return null;
        const metadata = data.metadata;
        if (!metadata || typeof metadata !== "object" || Array.isArray(metadata)) return null;
        const record = metadata as Record<string, unknown>;
        if ("ontomatoPartial" in record) return null;

        const call = this.calledTools.get(id);
        if (call && !this.isStartedOrDeferred(id)) {
          await this.startTool(id, call.name, call.args, false);
        }
        if ("ontomatoStarted" in record) return null;

        const output =
          typeof record.output === "string"
            ? record.output
            : typeof record.notice === "string"
              ? record.notice
              : null;
        if (output !== null) {
          await this.progress(id, { text: output });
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
        const metadataRecord =
          data.metadata && typeof data.metadata === "object" && !Array.isArray(data.metadata)
            ? (data.metadata as Record<string, unknown>)
            : null;
        // A foreground shell command that timed out and moved to the background returns
        // metadata.status === "running". Never record it as a completed command; leave it
        // open (unknown) and let turn-end job cancellation stop the background job.
        if (this.toolNames.get(id) === "shell" && metadataRecord?.status === "running") {
          return null;
        }
        const metadata =
          data.metadata === undefined ? undefined : runtimeJsonValueSchema.parse(data.metadata);
        await this.endTool(id, {
          isError: false,
          result: {
            content: toRuntimeToolContent(data.content),
            details: metadata !== undefined ? { data: metadata } : {},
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
        if (!this.isStartedOrDeferred(id)) {
          // Schema validation failure or cancellation before execution started: never emit tool_start/tool_end.
          return null;
        }
        const metadata =
          data.metadata === undefined ? undefined : runtimeJsonValueSchema.parse(data.metadata);
        const content =
          data.content !== undefined && Array.isArray(data.content) && data.content.length > 0
            ? toRuntimeToolContent(data.content)
            : [textBlock(error.message)];
        await this.endTool(id, {
          isError: true,
          result: {
            content,
            details: metadata !== undefined ? { data: metadata } : {},
          },
        });
        return null;
      }

      case "session.step.ended": {
        await this.flushDeferredToolFacts();
        const finish = str.parse(data.finish);
        this.lastFinish = finish;
        const stepId = typeof data.assistantMessageID === "string" ? data.assistantMessageID : this.lastAssistantId;
        if (data.tokens !== undefined) {
          await this.recordCallUsage(
            {
              callId: stepId ? `step:${stepId}` : `step:${++this.usageSeq}`,
              last: toUsageCount(tokenUsageSchema.parse(data.tokens)),
              turn: stepId,
            },
            true,
          );
        }
        // Only emit model_call_end when tool_start has not already closed this step's assistant
        // message; otherwise EngineTurn would open an empty extra assistant message.
        if (!this.stepHadToolStart) {
          await this.emit({
            type: "model_call_end",
            meta: {
              stopReason: toStepStopReason(finish),
              ...(typeof data.rawFinish === "string" ? { rawStopReason: data.rawFinish } : {}),
            },
          });
        }
        this.inStep = false;
        this.stepStreamed = false;
        return null;
      }

      case "session.step.failed": {
        await this.flushDeferredToolFacts();
        const error = sessionErrorSchema.parse(data.error);
        const isAborted = this.interrupted || error.type === "aborted";
        if (!isAborted) this.failure = error.message;
        const stepId = typeof data.assistantMessageID === "string" ? data.assistantMessageID : this.lastAssistantId;
        if (data.tokens !== undefined) {
          // SessionProjector (packages/core/src/session/projector.ts:970-975) emits
          // session.usage.updated for Step.Failed only when both cost and tokens are defined.
          await this.recordCallUsage(
            {
              callId: stepId ? `step:${stepId}` : `step:${++this.usageSeq}`,
              last: toUsageCount(tokenUsageSchema.parse(data.tokens)),
              turn: stepId,
            },
            data.cost !== undefined,
          );
        }
        if (!this.stepHadToolStart) {
          await this.emit({
            type: "model_call_end",
            meta: {
              stopReason: isAborted ? "aborted" : "error",
              errorMessage: error.message,
            },
          });
        }
        this.inStep = false;
        this.stepStreamed = false;
        return null;
      }

      case "session.usage.recorded": {
        const source = usageRecordedSourceSchema.parse(data.source);
        const last = toUsageCount(tokenUsageSchema.parse(data.tokens));
        const callId =
          source === "compaction" && this.activeCompactionKey
            ? this.activeCompactionKey
            : `recorded:${source}:${++this.usageSeq}`;
        const turn =
          source === "compaction"
            ? null
            : typeof data.assistantMessageID === "string"
              ? data.assistantMessageID
              : this.lastAssistantId;
        await this.recordCallUsage({ callId, last, turn }, true);
        return null;
      }

      case "session.usage.updated": {
        const total = toUsageCount(tokenUsageSchema.parse(data.tokens));
        await this.recordSessionTotalUsage(total);
        return null;
      }

      case "session.compaction.started": {
        const reason = typeof data.reason === "string" ? data.reason : "auto";
        this.activeCompactionKey = `compaction:${++this.detailSeq}`;
        await this.detail({
          category: "compaction",
          key: this.activeCompactionKey,
          scope: "run",
          ref: null,
          status: "started",
          text: `Compacting context (${reason})`,
        });
        return null;
      }

      case "session.compaction.ended": {
        const key = this.activeCompactionKey ?? `compaction:${++this.detailSeq}`;
        this.activeCompactionKey = null;
        await this.detail({
          category: "compaction",
          key,
          scope: "run",
          ref: null,
          status: "completed",
          text: "Context compacted",
        });
        if (data.tokens !== undefined) {
          // OpenCode v2.5.1 publishes UsageRecorded internally (driving session.usage.updated)
          // and repeats compaction's token counts on session.compaction.ended. Keyed by `key`
          // so explicit UsageRecorded (if present) and compaction.ended never double-report.
          await this.recordCallUsage(
            {
              callId: key,
              last: toUsageCount(tokenUsageSchema.parse(data.tokens)),
              turn: null,
            },
            true,
          );
        }
        return null;
      }

      case "session.compaction.failed": {
        const key = this.activeCompactionKey ?? `compaction:${++this.detailSeq}`;
        this.activeCompactionKey = null;
        const error = sessionErrorSchema.safeParse(data.error);
        await this.detail({
          category: "compaction",
          key,
          scope: "run",
          ref: null,
          status: "completed",
          text: error.success ? `Context compaction failed: ${error.data.message}` : "Context compaction failed",
        });
        if (data.tokens !== undefined) {
          await this.recordCallUsage(
            {
              callId: key,
              last: toUsageCount(tokenUsageSchema.parse(data.tokens)),
              turn: null,
            },
            true,
          );
        }
        return null;
      }

      case "session.execution.succeeded":
        await this.flushDeferredToolFacts();
        return {
          stopReason: this.lastFinish === "tool-calls" ? "toolUse" : "stop",
          errorMessage: null,
        };

      case "session.execution.interrupted":
        await this.flushDeferredToolFacts();
        return {
          stopReason: "aborted",
          errorMessage: null,
        };

      case "session.execution.failed": {
        await this.flushDeferredToolFacts();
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
