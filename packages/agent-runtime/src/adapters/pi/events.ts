import { z } from "zod";
import type { RuntimeStopReason } from "@ontomato/contracts/agent-runtime-values";
import { runtimeAssistantMessageSchema, runtimeToolCallSchema } from "@ontomato/contracts/agent-runtime-messages";
import type { HarnessFact, HarnessModelCallMeta } from "../contract";
import type { PiRpcFrame } from "./transport";

const assistantMeta = runtimeAssistantMessageSchema
  .omit({ role: true, content: true, origin: true, timestamp: true, phase: true })
  .strip();
const role = z.object({ role: z.string() }).passthrough();
const streamChange = z.object({ type: z.string(), contentIndex: z.number().optional() }).passthrough();
const nativeCall = runtimeToolCallSchema.omit({ display: true }).strip();

/**
 * PI's lifecycle events, as its controlled extension relays them, as engine facts. A PI turn is exactly one model
 * call and the tools it asked for, so its `turn_start` is the model-call boundary. Tool results and the run's inputs
 * come through the extension's own requests, not from these events.
 */
export class PiEvents {
  private last?: HarnessModelCallMeta;
  private details = 0;
  private compaction = "";
  constructor(private readonly emit: (fact: HarnessFact) => Promise<void>) {}

  async event(frame: PiRpcFrame) {
    if (frame.type === "turn_start") return this.emit({ type: "model_call_start" });
    if (frame.type === "turn_end" || frame.type === "message_start") return;
    const message = role.parse(frame.message ?? { role: "assistant" });
    if (message.role !== "assistant") return;
    if (frame.type === "message_end") {
      this.last = assistantMeta.parse(frame.message);
      return this.emit({ type: "model_call_end", meta: this.last });
    }
    if (frame.type !== "message_update") throw new Error(`Unexpected PI lifecycle event ${frame.type}`);
    const change = streamChange.parse(frame.assistantMessageEvent);
    const item = `${z.string().parse(frame.nativeId)}:${change.contentIndex}`;
    switch (change.type) {
      case "text_delta":
      case "thinking_delta":
        return this.emit({ type: change.type, item, delta: z.string().parse(change.delta) });
      case "text_end":
      case "thinking_end":
        return this.emit({ type: change.type, item, text: z.string().parse(change.content) });
      case "toolcall_end": {
        const call = nativeCall.parse(change.toolCall);
        return this.emit({ type: "tool_call", toolCallId: call.id, toolName: call.name, args: call.arguments });
      }
    }
  }

  /** The run's result: PI's own stop reason on its last model call, unless the turn was cancelled. */
  terminal(aborted: boolean): { stopReason: RuntimeStopReason; errorMessage: string | null } {
    if (aborted) return { stopReason: "aborted", errorMessage: null };
    if (!this.last?.stopReason || this.last.stopReason === "pending")
      return { stopReason: "error", errorMessage: "PI settled without a final model message" };
    return { stopReason: this.last.stopReason, errorMessage: this.last.errorMessage ?? null };
  }

  private key(category: string) {
    return `${category}:${++this.details}`;
  }

  async detail(frame: PiRpcFrame) {
    switch (frame.type) {
      case "compaction_start": {
        const reason = z.enum(["manual", "threshold", "overflow"]).parse(frame.reason);
        this.compaction = this.key("compaction");
        return this.emit({ type: "detail", detail: {
          key: this.compaction, category: "compaction", scope: "run", ref: null,
          status: "started", text: `Compacting context (${reason})`,
        } });
      }
      case "compaction_end": {
        const { aborted, errorMessage } = z.object({ aborted: z.boolean(), errorMessage: z.string().optional() }).parse(frame);
        const status = aborted ? "Context compaction interrupted" : errorMessage ? "Context compaction failed" : "Context compacted";
        return this.emit({ type: "detail", detail: {
          key: this.compaction, category: "compaction", scope: "run", ref: null,
          status: "completed", text: errorMessage ? `${status}. ${errorMessage}` : status,
        } });
      }
      case "extension_error": {
        const { event, error } = z.object({ event: z.string(), error: z.string() }).parse(frame);
        return this.emit({ type: "detail", detail: {
          key: this.key("extension"), category: "diagnostic", scope: "run", ref: null,
          level: "error", action: null, text: `PI extension (${event}) reported an error. ${error}`,
        } });
      }
    }
  }
}
