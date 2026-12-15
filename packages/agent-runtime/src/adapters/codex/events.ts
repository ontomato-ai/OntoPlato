import path from "node:path";
import { z } from "zod";
import type { RuntimeToolDisplay } from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeJsonObject, RuntimeStopReason } from "@ontomato/contracts/agent-runtime-values";
import type { RuntimeRunDetail } from "@ontomato/contracts/agent-runtime-details";
import type { HarnessFact, HarnessToolCallResult, HarnessToolPartialResult } from "../contract";
import { command, itemSchema, patch, patches, text, toolRequest } from "./items";
import type { CodexNotice } from "./transport";

const str = z.string();
const usageCount = z.object({
  inputTokens: z.number().nonnegative(), outputTokens: z.number().nonnegative(),
  cachedInputTokens: z.number().nonnegative(), totalTokens: z.number().nonnegative(),
  cacheWriteInputTokens: z.number().nonnegative().default(0), reasoningOutputTokens: z.number().nonnegative(),
}).transform(n => ({
  input: n.inputTokens, output: n.outputTokens, cacheRead: n.cachedInputTokens, cacheWrite: n.cacheWriteInputTokens,
  reasoning: n.reasoningOutputTokens, totalTokens: n.totalTokens,
}));
type Item = z.infer<typeof itemSchema>;

/** Codex's own tools, by the names the model sees: a command line, or the files a patch changes. */
export function describeCodexTool(name: string, args: RuntimeJsonObject): RuntimeToolDisplay {
  if (name === "shell_command" && typeof args.command === "string") return { kind: "command", command: args.command };
  if (name === "apply_patch") return { kind: "file_change", paths: patches.parse(args.changes).map(change => change.path) };
  return { kind: "other" };
}

/**
 * One Codex turn's notifications as engine facts. Codex reports items: messages, reasoning and tools, each with its
 * own id, and no boundary between model calls, so the runtime finds the logical steps itself.
 */
export class CodexEvents {
  private readonly started = new Set<string>();
  private readonly results = new Map<string, HarnessToolCallResult>();
  private readonly output = new Map<string, string>();
  private readonly streamed = new Set<string>();
  /** The phase of each message item, known when Codex starts it, so its first delta already carries it. */
  private readonly phases = new Map<string, "process" | "answer">();
  private readonly consumed = new Set<string>();
  private detailNumber = 0;
  private final = false;
  failure: string | null = null;

  constructor(
    private readonly emit: (fact: HarnessFact) => Promise<void>,
    private readonly model: string,
    private readonly workspace: string,
  ) {}

  terminal(status: string): RuntimeStopReason {
    if (status === "interrupted") return "aborted";
    if (status !== "completed" || this.failure) return "error";
    return this.final ? "stop" : "toolUse";
  }

  async startTool(id: string, name: string, args: RuntimeJsonObject) {
    if (this.started.has(id)) return;
    this.started.add(id);
    await this.emit({ type: "tool_start", toolCallId: id, toolName: name, args });
  }

  progress(id: string, partialResult: HarnessToolPartialResult) {
    return this.emit({ type: "tool_update", toolCallId: id, partialResult });
  }

  /** A platform tool's result, held until Codex completes the item it belongs to. */
  reply(id: string, result: HarnessToolCallResult) {
    this.results.set(id, result);
  }

  private end(id: string, outcome: HarnessToolCallResult, durationMs?: number | null) {
    return this.emit({ type: "tool_end", toolCallId: id, ...outcome, ...(durationMs == null ? {} : { durationMs }) });
  }

  private async item(item: Item, done: boolean) {
    const { id } = item;
    switch (item.type) {
      case "userMessage": {
        const clientId = str.nullish().parse(item.clientId);
        if (done && clientId && !this.consumed.has(clientId)) {
          this.consumed.add(clientId);
          await this.emit({ type: "input_consumed", inputId: clientId });
        }
        break;
      }
      case "agentMessage": {
        const phase = item.phase === "commentary" ? "process" : "answer";
        if (!done) {
          this.phases.set(id, phase);
          break;
        }
        const value = str.parse(item.text);
        this.final ||= phase === "answer" && Boolean(value.trim());
        await this.emit({ type: "text_end", item: id, text: value, phase });
        break;
      }
      case "reasoning": {
        if (!done) break;
        const { summary, content } = z.object({
          summary: z.array(str).default([]), content: z.array(str).default([]),
        }).parse(item);
        const value = (summary.length ? summary : content).join("\n\n");
        if (value || this.streamed.has(id)) await this.emit({ type: "thinking_end", item: id, text: value });
        break;
      }
      case "dynamicToolCall": {
        if (!done) {
          const tool = toolRequest.omit({ turnId: true, callId: true }).parse(item);
          await this.startTool(id, tool.tool, tool.arguments);
          break;
        }
        // A completed item without the platform's result (the call was cancelled) stays open.
        const result = this.results.get(id);
        if (result) {
          await this.end(id, result, z.number().nullish().parse(item.durationMs));
          this.results.delete(id);
        }
        break;
      }
      case "commandExecution": {
        const n = command.parse(item);
        await this.startTool(id, "shell_command", { command: n.command, cwd: n.cwd });
        if (done) await this.end(id, {
          isError: n.status !== "completed",
          result: { content: [text(n.aggregatedOutput ?? "")], details: { data: {
            command: n.command, cwd: n.cwd, status: n.status, exitCode: n.exitCode ?? null,
          } } },
        }, n.durationMs);
        break;
      }
      case "fileChange": {
        const n = patch.parse(item);
        await this.startTool(id, "apply_patch", { changes: n.changes });
        if (done) {
          await this.end(id, { isError: n.status !== "completed", result: {
            content: n.changes.map(change => text(change.diff)), details: { data: { status: n.status, changes: n.changes } },
          } });
          await this.fileChanges(n.changes);
        }
        break;
      }
      case "contextCompaction":
        await this.detail({ category: "compaction", key: `compaction:${id}`, scope: "run", ref: null,
          status: done ? "completed" : "started", text: done ? "Context compacted" : "Compacting context" });
        break;
      case "functionCallOutput": {
        if (!done) break;
        const name = str.parse(item.name);
        const body = z.union([str, z.array(z.object({ type: str, text: str.optional() }))]).parse(item.output);
        const shown = typeof body === "string" ? body : body.filter(part => part.type === "input_text").map(part => part.text).join("\n");
        if (shown) await this.diagnostic("info", `${name}: ${shown}`);
        break;
      }
      case "enteredReviewMode":
      case "exitedReviewMode": {
        const status = item.type === "enteredReviewMode" ? "started" : "completed";
        if (done) await this.detail({ category: "review", key: "review", scope: "run", ref: null,
          name: "Review", status, text: str.parse(item.review) || `Review ${status}` });
        break;
      }
      case "hookPrompt":
        if (done) await this.diagnostic("info", "Codex added a hook prompt");
        break;
    }
  }

  private async fileChanges(changes: z.infer<typeof patches>) {
    const operations = { add: "added", delete: "deleted", update: "modified" } as const;
    for (const change of changes) {
      const relative = path.posix.relative(this.workspace, path.posix.resolve(this.workspace, change.path));
      if (!relative || relative === ".." || relative.startsWith("../")) continue;
      const operation = operations[change.kind.type];
      await this.detail({ category: "file_change", key: `patch:${relative}`, scope: "run", ref: null,
        path: relative, operation, patch: change.diff, text: `${operation}: ${relative}` });
    }
  }

  diagnostic(level: "info" | "warning" | "error", message: string) {
    return this.detail({ category: "diagnostic", key: `diagnostic:${++this.detailNumber}`, scope: "run", ref: null,
      level, text: message, action: null });
  }

  private detail(detail: RuntimeRunDetail & { scope: "run" }) {
    return this.emit({ type: "detail", detail });
  }

  async notification({ method, params }: CodexNotice) {
    switch (method) {
      case "item/started":
      case "item/completed":
        await this.item(itemSchema.parse(params.item), method === "item/completed");
        break;
      case "item/agentMessage/delta":
      case "item/reasoning/summaryTextDelta":
      case "item/reasoning/textDelta": {
        const { itemId, delta } = z.object({ itemId: str, delta: str }).parse(params);
        this.streamed.add(itemId);
        if (method === "item/agentMessage/delta") {
          const phase = this.phases.get(itemId);
          await this.emit({ type: "text_delta", item: itemId, delta, ...(phase ? { phase } : {}) });
        } else {
          await this.emit({ type: "thinking_delta", item: itemId, delta });
        }
        break;
      }
      case "item/commandExecution/outputDelta":
      case "item/fileChange/outputDelta": {
        const { itemId, delta } = z.object({ itemId: str, delta: str }).parse(params);
        if (!this.started.has(itemId)) break;
        const output = (this.output.get(itemId) ?? "") + delta;
        this.output.set(itemId, output);
        await this.progress(itemId, { text: output });
        break;
      }
      case "item/fileChange/patchUpdated":
        await this.fileChanges(patches.parse(params.changes));
        break;
      case "item/commandExecution/terminalInteraction": {
        const { itemId, processId } = z.object({ itemId: str, processId: str }).parse(params);
        await this.diagnostic("info", `Terminal interaction for ${itemId} (process ${processId})`);
        break;
      }
      case "thread/attachment/updated": {
        const { attachmentId, attachmentType, operation } = z.object({
          attachmentId: str, attachmentType: str, operation: str,
        }).parse(params);
        await this.detail({ category: "attachment", key: `attachment:${attachmentId}`, scope: "run", ref: null,
          object: attachmentId, operation, text: `${attachmentType} attachment ${operation}` });
        break;
      }
      case "thread/settings/updated":
        await this.detail({ category: "attachment", key: "thread-settings", scope: "run", ref: null,
          object: "thread-settings", operation: "updated", text: "Thread settings updated" });
        break;
      case "hook/started":
      case "hook/completed": {
        const { id, eventName, statusMessage } = z.object({ id: str, eventName: str, statusMessage: str.nullish() }).parse(params.run);
        const status = method === "hook/started" ? "started" : "completed";
        await this.detail({ category: "hook", key: `hook:${id}`, scope: "run", ref: null,
          name: eventName, status, text: statusMessage || `${eventName} hook ${status}` });
        break;
      }
      case "model/verification": {
        const verifications = z.array(str).parse(params.verifications);
        if (verifications.length) await this.detail({ category: "model", key: "model-verification", scope: "run", ref: null,
          model: this.model, text: `Model verification: ${verifications.join(", ")}` });
        break;
      }
      case "turn/moderationMetadata":
        await this.detail({ category: "moderation", key: "moderation", scope: "run", ref: null,
          stage: "reported", reason: null, text: "Model moderation reported" });
        break;
      case "model/safetyBuffering/updated": {
        const { showBufferingUi, reasons } = z.object({ showBufferingUi: z.boolean(), reasons: z.array(str) }).parse(params);
        await this.detail({ category: "moderation", key: "safety-buffer", scope: "run", ref: null,
          stage: showBufferingUi ? "waiting" : "completed", reason: reasons.join(", ") || null,
          text: showBufferingUi ? "Model response is waiting for review" : "Model response review wait ended" });
        break;
      }
      case "thread/tokenUsage/updated": {
        const { turnId, tokenUsage } = z.object({
          turnId: str, tokenUsage: z.object({ last: usageCount, total: usageCount }),
        }).parse(params);
        await this.emit({ type: "usage", usage: { ...tokenUsage, turn: turnId } });
        break;
      }
      case "turn/diff/updated":
        await this.detail({ category: "diagnostic", key: "turn-diff", scope: "run", ref: null,
          level: "info", action: null, text: str.parse(params.diff) || "No outstanding file changes" });
        break;
      case "thread/compacted":
        await this.detail({ category: "compaction", key: "compaction", scope: "run", ref: null,
          status: "completed", text: "Context compacted" });
        break;
      case "model/rerouted": {
        const model = str.parse(params.toModel);
        await this.detail({ category: "model", key: "model-rerouted", scope: "run", ref: null, model,
          text: `Model changed to ${model}` });
        break;
      }
      case "error": {
        const error = z.object({ message: str }).parse(params.error);
        if (!params.willRetry) this.failure = error.message;
        await this.diagnostic(params.willRetry ? "warning" : "error", error.message);
        break;
      }
      case "warning":
      case "guardianWarning":
      case "configWarning":
      case "deprecationNotice":
        await this.diagnostic("warning", str.parse(params.message ?? params.summary));
        break;
    }
  }
}
