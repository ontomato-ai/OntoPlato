import { access } from "node:fs/promises";
import { dirname, join } from "node:path";
import { createInterface } from "node:readline";
import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import type { RuntimeMessage } from "@ontomato/contracts/agent-runtime-messages";
import type {
  HarnessFact, HarnessModelAccess, HarnessOpenRequest, HarnessPlugin, HarnessProcess, HarnessSession,
  HarnessToolCallResult, HarnessTurnRequest, HarnessTurnResult,
} from "../contract";
import { NativeSessionMissing } from "../contract";
import { claudeFactSchema } from "./facts";

const PREFIX = "/usr/local/lib/ontoplato-engines/claude-code";
const PROGRAM = `${PREFIX}/node_modules/.bin/claude`;
const BRIDGE = "/usr/local/lib/ontomato-claude-code/bridge.mjs";
const NATIVE_TOOLS = ["Bash", "Read", "Write", "Edit", "Glob", "Grep", "NotebookEdit"];
const errorMessage = (error: unknown) => error instanceof Error ? error.message : String(error);
const wireMessage = z.object({ type: z.string() });
const invokeMessage = z.object({ toolCallId: z.string(), toolName: z.string(), args: runtimeJsonObjectSchema });

function text(value: string) {
  return { type: "text" as const, text: value };
}

function notification(message: Extract<RuntimeMessage, { role: "notification" }>) {
  const { kind, source, replyTo, selectedOption, answerId, outcome } = message;
  return `[Agent notification: ${JSON.stringify({ kind, source, replyTo, selectedOption, answerId, outcome })}]\n` +
    message.content + (message.defaultAssumption ? `\nDefault assumption: ${message.defaultAssumption}` : "");
}

function inputContent({ input, context }: HarnessTurnRequest) {
  const message = input.message;
  const contexts = [context, input.context].filter((value): value is string => Boolean(value)).map(text);
  if (message.role === "notification") return [...contexts, text(notification(message))];
  if (message.role !== "user") throw new Error(`Invalid Claude Code input role ${message.role}`);
  const content = typeof message.content === "string" ? [text(message.content)] : message.content;
  return [...contexts, ...content.map(block => block.type === "text" ? text(block.text) : {
    type: "image", source: { type: "base64", media_type: block.mimeType, data: block.data },
  })];
}

class ClaudeSession implements HarnessSession {
  private active?: { abort: AbortController; done: Promise<HarnessTurnResult> };

  constructor(
    readonly engineRef: string,
    private readonly process: HarnessProcess,
    private readonly lines: AsyncIterator<string>,
  ) {}

  private send(data: object) {
    this.process.channel.write(`${JSON.stringify(data)}\n`);
  }

  async startTurn(turn: HarnessTurnRequest): Promise<HarnessTurnResult> {
    const abort = new AbortController();
    const done = this.run(turn, abort);
    this.active = { abort, done };
    try {
      return await done;
    } finally {
      this.active = undefined;
    }
  }

  private async run(turn: HarnessTurnRequest, abort: AbortController): Promise<HarnessTurnResult> {
    const tools = new Map<string, Promise<void>>();
    const results = new Map<string, HarnessToolCallResult>();
    const runningTools = new Set<string>();
    let order = Promise.resolve();
    let toolFailure: unknown;
    const emit = (fact: HarnessFact) => {
      order = order.then(() => {
        // The SDK also sends progress heartbeats for hooks that never start a tool.
        if (fact.type === "tool_update" && !runningTools.has(fact.toolCallId)) return;
        if (fact.type === "tool_start") runningTools.add(fact.toolCallId);
        if (fact.type === "tool_end") runningTools.delete(fact.toolCallId);
        return turn.host.emit(fact);
      });
      void order.catch(() => this.process.kill());
      return order;
    };
    try {
      this.send({ type: "turn", inputId: turn.input.id, content: inputContent(turn) });
      while (true) {
        const frame = await this.lines.next();
        if (frame.done) throw new Error(`Claude Code bridge exited (${await this.process.exited ?? "killed"})`);
        const data = JSON.parse(frame.value);
        switch (wireMessage.parse(data).type) {
          case "fact":
            await emit(claudeFactSchema.parse(data.fact));
            break;
          case "invoke": {
            const call = invokeMessage.parse(data);
            await emit({ type: "tool_start", ...call });
            const invocation = (async () => {
              try {
                const result = await turn.host.invokeTool({
                  ...call, signal: abort.signal,
                  onUpdate: partialResult => {
                    if (abort.signal.aborted) return;
                    void emit({ type: "tool_update", toolCallId: call.toolCallId, partialResult });
                    this.send({ type: "tool_progress", toolCallId: call.toolCallId, message: partialResult.text });
                  },
                });
                if (abort.signal.aborted) return;
                results.set(call.toolCallId, result);
                this.send({ type: "tool_result", toolCallId: call.toolCallId, ...result });
              } catch (error) {
                if (abort.signal.aborted) return;
                toolFailure = error;
                this.send({ type: "tool_error", toolCallId: call.toolCallId, error: errorMessage(error) });
              }
            })();
            tools.set(call.toolCallId, invocation);
            break;
          }
          case "platform_tool_end": {
            const { toolCallId } = data;
            const result = results.get(toolCallId);
            if (result) await emit({ type: "tool_end", toolCallId, ...result });
            break;
          }
          case "end":
            await order;
            if (toolFailure !== undefined) throw toolFailure;
            return abort.signal.aborted
              ? { stopReason: "aborted", errorMessage: null }
              : data.result as HarnessTurnResult;
          case "error":
            throw new Error(data.message);
          default:
            throw new Error(`Unknown Claude Code bridge message ${data.type}`);
        }
      }
    } catch (error) {
      const failure = await order.then(() => error, reportingError => reportingError);
      return { stopReason: abort.signal.aborted ? "aborted" : "error", errorMessage: errorMessage(failure) };
    } finally {
      abort.abort();
      await Promise.all(tools.values());
    }
  }

  async interrupt() {
    const active = this.active;
    if (!active) return;
    this.send({ type: "interrupt" });
    active.abort.abort();
    await active.done;
    // Claude's abort result can precede shell cleanup. Release the CLI before returning.
    await this.close();
  }

  async close() {
    this.process.channel.end();
    await this.process.exited;
  }
}

export function claudeModelEnvironment(model: HarnessModelAccess): Record<string, string> {
  const name = model.model;
  return {
    ANTHROPIC_BASE_URL: model.baseUrl.replace(/\/v1\/?$/, ""),
    ANTHROPIC_AUTH_TOKEN: model.token,
    ANTHROPIC_MODEL: name,
    ANTHROPIC_DEFAULT_FABLE_MODEL: name,
    ANTHROPIC_DEFAULT_HAIKU_MODEL: name,
    ANTHROPIC_DEFAULT_SONNET_MODEL: name,
    ANTHROPIC_DEFAULT_OPUS_MODEL: name,
    ANTHROPIC_SMALL_FAST_MODEL: name,
    ...(model.maxOutputTokens === null ? {} : { CLAUDE_CODE_MAX_OUTPUT_TOKENS: String(model.maxOutputTokens) }),
    CLAUDE_CODE_MAX_CONTEXT_TOKENS: String(model.contextWindow),
  };
}

export function claudeSdkEntry(program: string) {
  return join(dirname(dirname(program)), "@anthropic-ai/claude-agent-sdk/sdk.mjs");
}

export function createClaudePlugin(program = PROGRAM, bridge = BRIDGE): HarnessPlugin {
  const sdk = claudeSdkEntry(program);
  return {
    id: "claude-code",
    displayName: "Claude Code",
    async installed() {
      const available = await Promise.all([program, sdk].map(file => access(file).then(
        () => true,
        (error: NodeJS.ErrnoException) => {
          if (error.code === "ENOENT") return false;
          throw error;
        },
      )));
      return available.every(Boolean);
    },
    importsHistory: false,
    nativeTools: NATIVE_TOOLS,
    describeTool(name, args) {
      if (name === "Bash" && typeof args.command === "string") return { kind: "command", command: args.command };
      if (name === "NotebookEdit" && typeof args.notebook_path === "string") {
        return { kind: "file_change", paths: [args.notebook_path] };
      }
      if ((name === "Write" || name === "Edit") && typeof args.file_path === "string") {
        return { kind: "file_change", paths: [args.file_path] };
      }
      return { kind: "other" };
    },
    async open(request: HarnessOpenRequest) {
      request.signal.throwIfAborted();
      const process = request.sandbox.spawn("/usr/local/bin/node", [bridge, program, sdk], {
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC: "1",
      });
      process.stdout.resume();
      process.stderr.setEncoding("utf8");
      let stderr = "";
      const collect = (chunk: string) => { stderr += chunk; };
      process.stderr.on("data", collect);
      const abort = () => process.kill();
      request.signal.addEventListener("abort", abort, { once: true });
      const lines = createInterface({ input: process.channel, crlfDelay: Infinity })[Symbol.asyncIterator]();
      try {
        const { engineRef, directories, model, prompt, tools, engineTools } = request;
        process.channel.write(JSON.stringify({
          type: "open", engineRef, directories, model: model.model, modelEnv: claudeModelEnvironment(model),
          prompt, tools, nativeTools: engineTools ? NATIVE_TOOLS : [],
        }) + "\n");
        const frame = await lines.next();
        if (frame.done) throw new Error(`Claude Code bridge exited (${await process.exited}): ${stderr.trim()}`);
        const data = JSON.parse(frame.value);
        if (data.type === "missing") throw new NativeSessionMissing();
        if (data.type === "error") throw new Error(data.message);
        const ready = z.object({ type: z.literal("ready"), engineRef: z.string().uuid() }).parse(data);
        return new ClaudeSession(ready.engineRef, process, lines);
      } catch (error) {
        process.kill();
        await process.exited;
        throw error;
      } finally {
        process.stderr.off("data", collect);
        request.signal.removeEventListener("abort", abort);
      }
    },
  };
}

export default createClaudePlugin();
