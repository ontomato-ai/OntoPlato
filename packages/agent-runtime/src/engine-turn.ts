import type {
  RuntimeAssistantMessage,
  RuntimeAssistantStreamEvent,
  RuntimeToolCall,
  RuntimeToolDisplay,
  RuntimeToolResultMessage,
} from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeUsageUpdate } from "@ontomato/contracts/agent-runtime-events";
import type { RuntimeRunDetail } from "@ontomato/contracts/agent-runtime-details";
import type { RuntimeJsonObject, RuntimeStopReason } from "@ontomato/contracts/agent-runtime-values";
import type {
  HarnessFact,
  HarnessModelCallMeta,
  HarnessToolPartialResult,
  HarnessToolResult,
} from "./adapters/contract";

type Delta<T extends RuntimeAssistantStreamEvent["type"]> = Extract<RuntimeAssistantStreamEvent, { type: T }>;
/** The public delta of one change to the pending assistant message. */
export type TurnMessageUpdate =
  | Delta<"text_start"> | Delta<"text_delta"> | Delta<"text_end">
  | Delta<"thinking_start"> | Delta<"thinking_delta"> | Delta<"thinking_end">
  | Delta<"toolcall_start"> | Delta<"toolcall_end">;
export type TurnAssistantMessage = Omit<RuntimeAssistantMessage, "origin">;
export type TurnToolResultMessage = Omit<RuntimeToolResultMessage, "details" | "outcome">;

/** The events the runtime records and publishes for one turn, built from the engine's facts. */
export type TurnEvent =
  | { readonly type: "turn_start" }
  | { readonly type: "turn_end" }
  | { readonly type: "message_start"; readonly key: string; readonly message: TurnAssistantMessage | TurnToolResultMessage }
  /** A change to the pending assistant message, with the message as it stands right after it. */
  | { readonly type: "message_update"; readonly key: string; readonly update: TurnMessageUpdate; readonly message: TurnAssistantMessage }
  | { readonly type: "message_end"; readonly key: string; readonly message: TurnAssistantMessage | TurnToolResultMessage }
  | {
      readonly type: "tool_execution_start";
      readonly toolCallId: string;
      readonly toolName: string;
      readonly args: RuntimeJsonObject;
      readonly display: RuntimeToolDisplay;
    }
  | {
      readonly type: "tool_execution_update";
      readonly toolCallId: string;
      readonly toolName: string;
      readonly args: RuntimeJsonObject;
      readonly display: RuntimeToolDisplay;
      readonly partialResult: HarnessToolPartialResult;
    }
  | {
      readonly type: "tool_execution_end";
      readonly toolCallId: string;
      readonly toolName: string;
      readonly display: RuntimeToolDisplay;
      readonly result: HarnessToolResult;
      readonly isError: boolean;
      readonly durationMs?: number;
    }
  | { readonly type: "run_detail"; readonly detail: RuntimeRunDetail }
  | { readonly type: "usage_updated"; readonly usage: Omit<RuntimeUsageUpdate, "messageId"> }
  | { readonly type: "input_consumed"; readonly inputId: string };

/** The engine whose facts a turn assembles: how its own tools are shown, and what its messages are attributed to. */
export interface TurnEngine {
  readonly id: string;
  readonly nativeTools: readonly string[];
  describeTool(name: string, args: RuntimeJsonObject): RuntimeToolDisplay;
}

/** How a call is shown: the engine's description for its own tools, as it is for every other (platform) tool. */
export function toolDisplay(engine: TurnEngine, name: string, args: RuntimeJsonObject): RuntimeToolDisplay {
  return engine.nativeTools.includes(name) ? engine.describeTool(name, args) : { kind: "other" };
}

type Block = TurnAssistantMessage["content"][number];
type Phase = "process" | "answer";
interface OpenMessage {
  readonly key: string;
  readonly content: Block[];
  readonly items: Map<string, number>;
  phase?: Phase;
  hasCall: boolean;
}

/**
 * Turns one run's engine facts into the runtime's events, the same way for every engine: one assistant message per
 * model call, its tool calls with their execution and result messages, and the logical steps around them. Steps
 * follow `model_call_start` once the engine reports it; for an engine that does not, a step starts at model output or
 * a tool that starts after the step's tools have all ended, which cannot always tell two model calls apart. A started
 * tool without `tool_end` is left open; the runtime settles it as unknown when the run stops.
 */
export class EngineTurn {
  private step = false;
  private stepRan = false;
  /** Until the engine reports a model call, the runtime finds the steps itself; afterwards it only follows the engine. */
  private inferSteps = true;
  private message?: OpenMessage;
  private messages = 0;
  private readonly called = new Map<string, RuntimeToolDisplay>();
  private readonly running = new Map<
    string,
    { readonly toolName: string; readonly args: RuntimeJsonObject; readonly display: RuntimeToolDisplay }
  >();

  constructor(
    private readonly sink: (event: TurnEvent) => Promise<void>,
    private readonly engine: TurnEngine,
    private readonly model: string,
  ) {}

  async fact(fact: HarnessFact) {
    switch (fact.type) {
      case "model_call_start":
        this.inferSteps = false;
        await this.closeStep();
        await this.openStep();
        return;
      case "text_delta":
      case "thinking_delta": {
        await this.beforeOutput();
        const kind = fact.type === "text_delta" ? "text" : "thinking";
        const index = await this.block(fact.item, kind, fact.type === "text_delta" ? fact.phase : undefined);
        const { content } = this.message!;
        const block = content[index]!;
        // Blocks are replaced, never changed in place: a partial already handed out keeps what was published with it.
        if (block.type === "text") content[index] = { ...block, text: block.text + fact.delta };
        else if (block.type === "thinking") content[index] = { ...block, thinking: block.thinking + fact.delta };
        await this.update({ type: `${kind}_delta`, contentIndex: index, delta: fact.delta });
        return;
      }
      case "text_end": {
        await this.beforeOutput();
        const index = await this.block(fact.item, "text", fact.phase);
        const { textSignature } = fact;
        this.message!.content[index] = { type: "text", text: fact.text, ...(textSignature ? { textSignature } : {}) };
        await this.update({ type: "text_end", contentIndex: index });
        return;
      }
      case "thinking_end": {
        await this.beforeOutput();
        const index = await this.block(fact.item, "thinking");
        const { thinkingSignature, redacted } = fact;
        this.message!.content[index] = {
          type: "thinking", thinking: fact.text,
          ...(thinkingSignature ? { thinkingSignature } : {}), ...(redacted === undefined ? {} : { redacted }),
        };
        await this.update({ type: "thinking_end", contentIndex: index });
        return;
      }
      case "tool_call_start": {
        await this.beforeOutput();
        const message = await this.openMessage();
        const index = message.content.length;
        message.content.push({ type: "toolCall", id: fact.toolCallId, name: fact.toolName, arguments: {}, display: { kind: "other" } });
        message.items.set(`call:${fact.toolCallId}`, index);
        message.hasCall = true;
        await this.update({ type: "toolcall_start", contentIndex: index });
        return;
      }
      case "tool_call": {
        await this.beforeOutput();
        const { thoughtSignature, namespace, argumentsError } = fact;
        await this.call(fact.toolCallId, fact.toolName, fact.args, {
          ...(thoughtSignature ? { thoughtSignature } : {}), ...(namespace ? { namespace } : {}),
          ...(argumentsError ? { argumentsError } : {}),
        });
        return;
      }
      case "model_call_end":
        await this.beforeOutput();
        await this.openMessage();
        await this.closeMessage(fact.meta);
        return;
      case "tool_start": {
        if (!this.called.has(fact.toolCallId)) {
          await this.beforeOutput();
          await this.call(fact.toolCallId, fact.toolName, fact.args, {});
        }
        await this.closeMessage();
        this.stepRan = true;
        const tool = { toolName: fact.toolName, args: fact.args, display: this.called.get(fact.toolCallId)! };
        this.running.set(fact.toolCallId, tool);
        await this.sink({ type: "tool_execution_start", toolCallId: fact.toolCallId, ...tool });
        return;
      }
      case "tool_update": {
        const tool = this.started(fact.toolCallId);
        await this.sink({ type: "tool_execution_update", toolCallId: fact.toolCallId, ...tool, partialResult: fact.partialResult });
        return;
      }
      case "tool_end": {
        const { toolName, display } = this.started(fact.toolCallId);
        const duration = fact.durationMs === undefined ? {} : { durationMs: fact.durationMs };
        await this.sink({
          type: "tool_execution_end", toolCallId: fact.toolCallId, toolName, display,
          result: fact.result, isError: fact.isError, ...duration,
        });
        const message: TurnToolResultMessage = {
          role: "toolResult", toolCallId: fact.toolCallId, toolName,
          content: fact.result.content, isError: fact.isError, timestamp: Date.now(), ...duration,
        };
        const key = `result:${fact.toolCallId}`;
        await this.sink({ type: "message_start", key, message });
        await this.sink({ type: "message_end", key, message });
        this.running.delete(fact.toolCallId);
        return;
      }
      case "input_consumed":
        // An input entering the context between model calls closes the step whose tools have all ended.
        if (this.inferSteps && this.stepRan && this.running.size === 0) await this.closeStep();
        await this.sink({ type: "input_consumed", inputId: fact.inputId });
        return;
      case "usage":
        await this.sink({ type: "usage_updated", usage: fact.usage });
        return;
      case "detail":
        await this.sink({ type: "run_detail", detail: fact.detail });
        return;
    }
  }

  /** Close what the turn left open. Output cut off by truncation, cancellation or failure keeps that stop reason. */
  async finish(stopReason: RuntimeStopReason) {
    const cut = stopReason === "length" || stopReason === "aborted" || stopReason === "error";
    await this.closeMessage(cut ? { stopReason } : {});
    await this.closeStep();
  }

  private started(toolCallId: string) {
    const tool = this.running.get(toolCallId);
    if (!tool) throw new Error(`Engine reported tool ${toolCallId} that is not running`);
    return tool;
  }

  private async beforeOutput() {
    if (this.inferSteps && this.step && this.stepRan && this.running.size === 0 && !this.message) await this.closeStep();
    await this.openStep();
  }

  private async openStep() {
    if (this.step) return;
    this.step = true;
    this.stepRan = false;
    this.called.clear();
    await this.sink({ type: "turn_start" });
  }

  private async closeStep() {
    if (!this.step) return;
    await this.closeMessage();
    this.step = false;
    await this.sink({ type: "turn_end" });
  }

  private async openMessage() {
    if (this.message) return this.message;
    this.message = { key: `message:${++this.messages}`, content: [], items: new Map(), hasCall: false };
    await this.sink({ type: "message_start", key: this.message.key, message: this.assistant([], "pending") });
    return this.message;
  }

  private async block(item: string, kind: "text" | "thinking", phase?: Phase) {
    const known = this.message?.items.get(item);
    if (known !== undefined) return known;
    // Text the engine meant differently from the message so far is a message of its own.
    if (phase && this.message?.phase && this.message.phase !== phase) await this.closeMessage();
    const message = await this.openMessage();
    if (phase) message.phase = phase;
    const index = message.content.length;
    message.content.push(kind === "text" ? { type: "text", text: "" } : { type: "thinking", thinking: "" });
    message.items.set(item, index);
    await this.update({ type: `${kind}_start`, contentIndex: index });
    return index;
  }

  private async call(id: string, name: string, args: RuntimeJsonObject, native: Partial<RuntimeToolCall>) {
    const message = await this.openMessage();
    const display = toolDisplay(this.engine, name, args);
    const block: RuntimeToolCall = { ...native, type: "toolCall", id, name, arguments: args, display };
    // A call whose start was reported keeps the place it began at.
    const reserved = message.items.get(`call:${id}`);
    const index = reserved ?? message.content.length;
    message.content[index] = block;
    message.hasCall = true;
    this.called.set(id, display);
    if (reserved === undefined) await this.update({ type: "toolcall_start", contentIndex: index });
    await this.update({ type: "toolcall_end", contentIndex: index });
  }

  private update(update: TurnMessageUpdate) {
    const message = this.message!;
    return this.sink({ type: "message_update", key: message.key, update, message: this.assistant([...message.content], "pending") });
  }

  private async closeMessage(meta: HarnessModelCallMeta = {}) {
    const message = this.message;
    if (!message) return;
    this.message = undefined;
    const phase = message.hasCall ? "process" : message.phase;
    await this.sink({
      type: "message_end", key: message.key,
      message: {
        ...this.assistant(message.content, meta.stopReason ?? (message.hasCall ? "toolUse" : "stop")),
        ...meta,
        ...(phase ? { phase } : {}),
      },
    });
  }

  private assistant(content: Block[], stopReason: TurnAssistantMessage["stopReason"]): TurnAssistantMessage {
    return {
      role: "assistant", content, api: null, provider: this.engine.id, model: this.model,
      usage: null, stopReason, timestamp: Date.now(),
    };
  }
}
