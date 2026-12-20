import type { Duplex, Readable, Writable } from "node:stream";
import type { RuntimeStopReason } from "@ontomato/contracts/agent-runtime-values";
import type {
  RuntimeAssistantMessage,
  RuntimeMessage,
  RuntimeToolDeclaration,
  RuntimeToolDisplay,
} from "@ontomato/contracts/agent-runtime-messages";
import type { RuntimeAgentEvent, RuntimeToolResult, RuntimeUsageUpdate } from "@ontomato/contracts/agent-runtime-events";
import type { RuntimeRunDetail } from "@ontomato/contracts/agent-runtime-details";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { CodeLimits } from "@ontomato/contracts/agent-runtime-code";
import { EXECUTION_ENGINE_ADAPTER_API_VERSION } from "@ontomato/contracts/execution-engine-plugins";

/**
 * External execution engine plugin SPI version, sourced from `@ontomato/contracts/execution-engine-plugins`.
 * Increment in contracts whenever a breaking change is made to the HarnessPlugin or factory contract surface.
 */
export const HARNESS_PLUGIN_API_VERSION = EXECUTION_ENGINE_ADAPTER_API_VERSION;

/**
 * The one interface between the runtime and an execution engine: the layer that runs the model-and-tool loop and
 * keeps the model's own context. Each engine owns only its own adapter implementation, so adding, upgrading, or
 * fixing an engine stays scoped to that adapter without changing the runtime.
 *
 * The runtime keeps everything a conversation is: sessions, receipts and consumption order, the channel and
 * delegation, artifacts, identity and authorization, cancellation, the host's events and the human-readable record.
 * An adapter translates what it is handed into its engine's native calls, and reports what the engine did as the
 * engine facts below, in the order it happened. The runtime turns those facts into the public events, the same way
 * for every engine.
 */
export interface HarnessPlugin {
  /** Registry key, stored on the session when it first runs and never changed afterwards. */
  readonly id: HarnessEngineId;
  /** The name people choose the engine by. */
  readonly displayName: string;
  /** Whether this deployment has the engine's program where `open` starts it. Probed once when the runtime starts. */
  installed(): Promise<boolean>;
  /**
   * Whether `open` imports `previousContext` into a new native session. When false, the runtime hands that history
   * to the first turn as text instead.
   */
  readonly importsHistory: boolean;
  /** The model-visible names of the engine's own tools; no platform tool may take one of them. */
  readonly nativeTools: readonly string[];
  /** Where this engine's skill catalog presents one mounted skill, when it differs from the mount itself. */
  readonly skillCatalogDirectory?: (directories: HarnessDirectories, name: string) => string;
  /**
   * How a call of one of this engine's own tools is shown: its command line, the paths it changes, or `other`.
   * Pure; the runtime applies it to live calls and, once, to stored history.
   */
  describeTool(name: string, args: RuntimeJsonObject): RuntimeToolDisplay;
  /**
   * Open or resume native state without running a prompt. The runtime commits the returned reference before it
   * calls startTurn. Throws NativeSessionMissing only if the referenced native session is absent, or
   * NativeSessionRebuildRequired if the engine cannot apply the requested tool surface in place.
   */
  open(request: HarnessOpenRequest): Promise<HarnessSession>;
}
export type HarnessEngineId = string;

export class NativeSessionMissing extends Error {
  constructor() {
    super("Referenced native session is missing");
    this.name = "NativeSessionMissing";
  }
}

export type NativeSessionRebuildReason = "tools-changed";

export class NativeSessionRebuildRequired extends Error {
  constructor(readonly reason: NativeSessionRebuildReason) {
    super(`Referenced native session requires rebuild (${reason})`);
    this.name = "NativeSessionRebuildRequired";
  }
}

function canonicalToolJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(canonicalToolJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.entries(value)
      .filter(([, entry]) => entry !== undefined)
      .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
      .map(([k, v]) => `${JSON.stringify(k)}:${canonicalToolJson(v)}`)
      .join(",")}}`;
  }
  return JSON.stringify(value);
}

/** Sort tool declarations stably by name so external MCP listing order never changes the declared surface. */
export function sortToolDeclarations(tools: readonly RuntimeToolDeclaration[]): RuntimeToolDeclaration[] {
  return [...tools].sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
}

/** Deterministic signature of a run's declared tool surface (platform tools sorted by name + engineTools flag). */
export function toolSurfaceSignature(
  tools: readonly RuntimeToolDeclaration[],
  engineTools: boolean,
): string {
  return canonicalToolJson({ engineTools, tools: sortToolDeclarations(tools) });
}

export interface ExternalHarnessPluginErrors {
  readonly NativeSessionMissing: typeof NativeSessionMissing;
  readonly NativeSessionRebuildRequired: typeof NativeSessionRebuildRequired;
}

export interface ExternalHarnessPluginHelpers {
  readonly sortToolDeclarations: typeof sortToolDeclarations;
  readonly toolSurfaceSignature: typeof toolSurfaceSignature;
}

/**
 * Runtime context passed to an external execution engine plugin's default-exported factory in `payload/index.mjs`.
 * Shares the runtime's own error classes so `instanceof` checks in `SessionEngines` always match.
 */
export interface ExternalHarnessPluginContext {
  readonly apiVersion: typeof HARNESS_PLUGIN_API_VERSION;
  /** Host absolute path to the immutable payload directory loaded at this runtime startup. */
  readonly hostDir: string;
  /** Fixed read-only mount path of `hostDir` inside the session sandbox. */
  readonly sandboxDir: string;
  readonly errors: ExternalHarnessPluginErrors;
  readonly helpers: ExternalHarnessPluginHelpers;
}

export type ExternalHarnessPluginFactory = (
  context: ExternalHarnessPluginContext,
) => HarnessPlugin | Promise<HarnessPlugin>;

/** Runs a plugin's session: one open native session, one turn at a time. */
export interface HarnessSession {
  /** The engine's own session identifier; the runtime persists it and hands it back to resume. */
  readonly engineRef: string;
  /**
   * Run one turn to completion and report why it ended. The runtime calls this once per run, never concurrently,
   * and reads the returned stop reason as the run's own. A failure the engine could not recover from is `error` with
   * a readable message, not a thrown exception; the engine process ending is a failure. No fact of this turn is
   * reported after it returns.
   */
  startTurn(turn: HarnessTurnRequest): Promise<HarnessTurnResult>;
  /**
   * Hand an input that arrived during the run to the running turn, when the engine can steer. The runtime pushes
   * every such input here; the engine never pulls. Each input is answered on its own: an accepted one is reported
   * with `input_consumed` where it entered the model context; a refused one is not left in the engine's own queue,
   * and the runtime takes it into the next turn. Absent when the engine cannot steer at all.
   */
  steer?(input: HarnessTurnInput): Promise<HarnessSteerResult>;
  /**
   * Stop the running turn the engine's own way: end its commands and background work, and return once it is no
   * longer working on the turn. The runtime decides when to cancel; absent when the engine has no way of its own,
   * and the runtime then ends the engine's process instead.
   */
  interrupt?(): Promise<void>;
  /** Release the engine's process and communication resources. Persisted files belong to the session. */
  close(): Promise<void>;
}

export interface HarnessOpenRequest {
  readonly sessionId: string;
  readonly domainId: string;
  /** Native session to resume; null for a new one. Only the runtime decides when to rebuild. */
  readonly engineRef: string | null;
  /**
   * Database model context for a new native session, supplied only when `engineRef` is null and the plugin
   * `importsHistory`. The plugin persists it before returning from `open`, without running a model turn or
   * executing past tools.
   */
  readonly previousContext: readonly RuntimeMessage[] | null;
  /** Where the engine program runs. Paths in `directories` and `model.baseUrl` are as seen inside it. */
  readonly sandbox: HarnessSandbox;
  readonly directories: HarnessDirectories;
  readonly model: HarnessModelAccess;
  readonly prompt: HarnessPrompt;
  /**
   * Platform tools declared for this run. Resumed sessions must reflect this list (either by applying it directly
   * on resume, or by throwing `NativeSessionRebuildRequired("tools-changed")` when the engine's native session
   * cannot update tool declarations in place). Every call is still authorized by the runtime at invocation time.
   */
  readonly tools: readonly RuntimeToolDeclaration[];
  /**
   * Whether the engine's own file and command tools are on for this run. False for product sessions, which act
   * only through `tools`. Must match this value on resume (or trigger a rebuild if immutable).
   */
  readonly engineTools: boolean;
  readonly limits: CodeLimits;
  readonly language: string;
  readonly signal: AbortSignal;
}

/**
 * The session's isolated process space, prepared by the sandbox manager: its own mounts, a loopback-only network
 * bridged to the model gateway and the session's callback, and no host credentials.
 */
export interface HarnessSandbox {
  /** Start the engine program inside the sandbox. */
  spawn(command: string, args: readonly string[], env: Readonly<Record<string, string>>): HarnessProcess;
}
export interface HarnessProcess {
  readonly stdin: Writable;
  readonly stdout: Readable;
  readonly stderr: Readable;
  /**
   * A private two-way channel between the plugin and the program it started, file descriptor 3 inside the
   * sandbox. The plugin owns what travels on it. Commands the program runs reach the platform through the sandbox
   * callback, not this channel.
   */
  readonly channel: Duplex;
  /** Settles once the process tree has ended, with its exit code, or null when it was killed by a signal. */
  readonly exited: Promise<number | null>;
  kill(): void;
}

/** What the engine may see on disk. Nothing else of the host is reachable from it. */
export interface HarnessDirectories {
  /** This session's workspace. Files it writes under `outputs/` become artifacts. */
  readonly workspace: string;
  /** This engine's own persistent session files, one directory per session. */
  readonly state: string;
  /** Selected skill versions, read-only, by skill name. */
  readonly skills: readonly { readonly name: string; readonly directory: string }[];
}

/**
 * How the engine reaches models: only through this session's lease on the platform gateway, with a protocol the
 * gateway serves. The engine never sees an upstream provider address or key.
 */
export interface HarnessModelAccess {
  readonly baseUrl: string;
  /** Lease token, valid for as long as this engine process lives. */
  readonly token: string;
  /** Public model name selected for this session. */
  readonly model: string;
  /** Real context length of that model, so the engine can size its own compaction. */
  readonly contextWindow: number;
  /** Upstream maximum output, or null when the model does not declare one. */
  readonly maxOutputTokens: number | null;
}

export interface HarnessPrompt {
  /**
   * The platform's system prompt: agent instructions, skill catalog and language. The engine keeps its own
   * guidance for its own tools and adds this the engine's supported way, never replacing it. Host context is not
   * part of it; it travels with the turn and with steered inputs.
   */
  readonly system: string;
}

export interface HarnessTurnRequest {
  readonly runId: string;
  /** The input the turn starts with. It is reported with `input_consumed` like every other input. */
  readonly input: HarnessTurnInput;
  /** Host context at the start of this turn; the engine puts it ahead of the input. */
  readonly context: string | null;
  readonly host: HarnessTurnHost;
}

/**
 * One platform input, prepared by the runtime: text, images, attachment notes, notifications. The same shape opens
 * a turn, is steered into one, and is imported as history; the plugin only turns it into the engine's input.
 */
export interface HarnessTurnInput {
  readonly id: string;
  readonly message: RuntimeMessage;
  /** Host context that changed with this input; the engine puts it ahead of the message. */
  readonly context: string | null;
}

/**
 * What a running turn may ask of the runtime. Every call is already bound to this session and run; an engine
 * cannot address another session, another run or another execution identity.
 */
export interface HarnessTurnHost {
  /** Report one engine fact of this turn, in the order it happened. Awaited: later facts must not overtake it. */
  emit(fact: HarnessFact): Promise<void>;
  /**
   * Run a platform tool. The runtime checks the current definition and permissions before it runs. It rejects when
   * the call ends without a result (the turn was cancelled); the plugin then reports no `tool_end` for it.
   */
  invokeTool(call: HarnessToolCall): Promise<HarnessToolCallResult>;
}

/** A platform tool call, by the platform's own tool name. */
export interface HarnessToolCall {
  readonly toolCallId: string;
  readonly toolName: string;
  readonly args: RuntimeJsonObject;
  readonly signal: AbortSignal;
  /** Partial output while the tool runs, replacing the previous partial for the same call. */
  readonly onUpdate: (partialResult: HarnessToolPartialResult) => void;
}
export type HarnessToolPartialResult = Extract<RuntimeAgentEvent, { type: "tool_execution_update" }>["partialResult"];
/** A tool result as an engine reports it: the public result without the artifact ids the runtime collects. */
export interface HarnessToolResult {
  readonly content: RuntimeToolResult["content"];
  readonly details: Omit<RuntimeToolResult["details"], "artifactIds">;
}
export interface HarnessToolCallResult {
  readonly result: HarnessToolResult;
  readonly isError: boolean;
}

export interface HarnessTurnResult {
  readonly stopReason: RuntimeStopReason;
  readonly errorMessage: string | null;
}

export type HarnessSteerResult =
  | { readonly accepted: true }
  | { readonly accepted: false; readonly reason: string };

type TextPhase = "process" | "answer";

/** What an engine's own assistant message says about itself (PI): everything but the content, built from the facts. */
export type HarnessModelCallMeta = Partial<
  Omit<RuntimeAssistantMessage, "role" | "content" | "origin" | "timestamp" | "phase">
>;

/**
 * What an engine did, in the order it happened. The runtime builds messages, logical steps and tool records from
 * these, the same way for every engine; a plugin reports no platform ids, step numbers or outcomes of its own.
 *
 * - Model output is items, each with its native id: text and thinking stream with `*_delta` when the engine
 *   streams, and always end with `*_end` and the full value; an engine that only has committed content reports
 *   only the end. Everything from the start of a model call to its end, or to the first tool that starts running,
 *   is one assistant message. Its blocks take their places in the order the engine first reports them: text and
 *   thinking at their first delta or end, a tool call when it is complete. An engine whose stream interleaves a call
 *   with text may so record them in another order than the model wrote them; the protocols in use replay text and
 *   tool calls separately, so the order does not change what the model sees.
 * - `model_call_start` / `model_call_end` mark one model call. An engine that can tell where its model calls are
 *   reports `model_call_start` before each call's output and tools; logical steps follow it from then on.
 *   Otherwise the runtime starts a step at model output after the previous step's tools have all ended, which
 *   cannot always tell two model calls apart. `model_call_end` only ends the call's message and carries what the
 *   engine's own message says about itself; it does not mark steps.
 * - A text item may carry the phase the engine meant it in, already with its first delta; text of another phase
 *   than the message so far starts a new message, so process text never becomes part of an answer.
 * - `tool_call` is a call the model asked for; `tool_start` is a call that began to run, implying `tool_call` when
 *   that was not reported. Only a started call ends, with `tool_end`, when the engine has its result; a call that
 *   never gets one stays open and the runtime records its outcome as unknown. Tool names are the platform's own for
 *   platform tools, restored by the plugin from its own registration when the engine renamed them.
 * - `input_consumed` is the position where a platform input entered the model context, the opening input
 *   included, by the engine's own report and never by matching text.
 * - `usage` is usage the engine reports on its own: the last call's counts and, when it has one, its own total. A
 *   repeat replaces the previous report. Usage that comes with a message goes in `model_call_end`.
 * - `detail` is what the engine can tell about its own work beyond that (file changes, compaction, warnings),
 *   scoped to the run or, by `toolCallId`, to a tool.
 */
export type HarnessFact =
  | { readonly type: "model_call_start" }
  | { readonly type: "model_call_end"; readonly meta: HarnessModelCallMeta }
  | {
      readonly type: "text_delta";
      readonly item: string;
      readonly delta: string;
      /** How the engine meant this text, when it says. Advisory: the runtime alone decides the run's answer. */
      readonly phase?: TextPhase;
    }
  | { readonly type: "thinking_delta"; readonly item: string; readonly delta: string }
  | {
      readonly type: "text_end";
      readonly item: string;
      readonly text: string;
      readonly phase?: TextPhase;
      readonly textSignature?: string;
    }
  | {
      readonly type: "thinking_end";
      readonly item: string;
      readonly text: string;
      readonly thinkingSignature?: string;
      readonly redacted?: boolean;
    }
  | {
      readonly type: "tool_call";
      readonly toolCallId: string;
      readonly toolName: string;
      readonly args: RuntimeJsonObject;
      /** Provider fields of the engine's own tool call block, kept with the record. */
      readonly thoughtSignature?: string;
      readonly namespace?: string;
      readonly argumentsError?: string;
    }
  | { readonly type: "tool_start"; readonly toolCallId: string; readonly toolName: string; readonly args: RuntimeJsonObject }
  | { readonly type: "tool_update"; readonly toolCallId: string; readonly partialResult: HarnessToolPartialResult }
  | {
      readonly type: "tool_end";
      readonly toolCallId: string;
      readonly result: HarnessToolResult;
      readonly isError: boolean;
      readonly durationMs?: number;
    }
  | { readonly type: "input_consumed"; readonly inputId: string }
  | { readonly type: "usage"; readonly usage: Omit<RuntimeUsageUpdate, "messageId"> }
  | { readonly type: "detail"; readonly detail: RuntimeRunDetail & { readonly scope: "run" | "tool" } };
