import { randomUUID } from "node:crypto";
import { access } from "node:fs/promises";
import { join } from "node:path";
import { z } from "zod";
import type { RuntimeImage, RuntimeText } from "@ontomato/contracts/agent-runtime-messages";
import {
  NativeSessionMissing, sortToolDeclarations, type HarnessOpenRequest, type HarnessPlugin,
  type HarnessProcess, type HarnessSession, type HarnessToolCallResult, type HarnessTurnRequest,
  type HarnessTurnResult,
} from "../contract";
import { reportEvent, terminal } from "./events";
import { deferred, DshTransport, type DshFrame } from "./transport";

const launcher = "/usr/local/lib/ontomato-dsh/launch.mjs";
const nativeTools = ["bash", "read", "write", "edit"];
const text = (value: string): RuntimeText => ({ type: "text", text: value });
const errorMessage = (error: unknown) => error instanceof Error ? error.message : String(error);

function promptContent({ context, input }: HarnessTurnRequest): (RuntimeText | RuntimeImage)[] {
  const blocks: (RuntimeText | RuntimeImage)[] = [];
  if (context) blocks.push(text(context));
  if (input.context) blocks.push(text(input.context));
  const message = input.message;
  switch (message.role) {
    case "user":
      blocks.push(...(typeof message.content === "string" ? [text(message.content)] : message.content));
      break;
    case "notification": {
      const { kind, source, replyTo, selectedOption, answerId, outcome, defaultAssumption } = message;
      blocks.push(text(`[Agent notification: ${JSON.stringify({ kind, source, replyTo, selectedOption, answerId, outcome })}]\n${message.content}${defaultAssumption ? `\nDefault assumption: ${defaultAssumption}` : ""}`));
      break;
    }
    case "toolResult":
      blocks.push(text(`[Tool result: ${message.toolName}, call ${message.toolCallId}, error: ${message.isError}]`), ...message.content);
      break;
    default: throw new Error(`Invalid DSH input role ${message.role}`);
  }
  return blocks;
}

class DshTurn {
  readonly settled = deferred<HarnessTurnResult>();
  private readonly calls = new Map<string, AbortController>();
  private readonly results = new Map<string, HarnessToolCallResult | null>();
  private readonly started = new Set<string>();
  private order = Promise.resolve();
  private attemptId = "";

  constructor(
    private readonly engineRef: string,
    private readonly request: HarnessTurnRequest,
    private readonly transport: DshTransport,
    private readonly receipt: Promise<string>,
  ) {}

  receive(frame: DshFrame) {
    this.order = this.order.then(() => this.handle(frame));
    void this.order.catch(error => this.transport.fail(error));
  }

  drain() { return this.order; }

  private async handle(frame: DshFrame) {
    const { host, input } = this.request;
    switch (frame.type) {
      case "start": {
        const { toolCallId, toolName, args } = frame;
        this.started.add(toolCallId);
        await host.emit({ type: "tool_start", toolCallId, toolName, args });
        break;
      }
      case "invoke":
        this.invoke(frame);
        break;
      case "cancel":
        this.calls.get(frame.id)?.abort();
        break;
      case "stream": {
        if (frame.sessionId !== this.engineRef) return;
        const { attemptId, chunk, type } = frame.frame;
        if (type === "start") this.attemptId = attemptId;
        if (type !== "chunk") return;
        const { type: kind } = z.object({ type: z.string() }).parse(chunk);
        if (kind !== "text-delta" && kind !== "reasoning-delta") return;
        const { index, text } = z.object({ index: z.number(), text: z.string() }).parse(chunk);
        return host.emit({ type: kind === "text-delta" ? "text_delta" : "thinking_delta", item: `${attemptId}:${index}`, delta: text });
      }
      case "event": {
        if (frame.sessionId !== this.engineRef) return;
        const { event } = frame;
        if (event.type === "user/message") {
          const { id } = z.object({ id: z.string() }).parse(event.data);
          if (id === await this.receipt) await host.emit({ type: "input_consumed", inputId: input.id });
        } else if (event.type === "turn/end") {
          this.settled.resolve(terminal(event.data));
        } else {
          await reportEvent(event, fact => host.emit(fact), this.results, this.started, this.attemptId);
        }
      }
    }
  }

  private invoke({ toolCallId, toolName, args }: Extract<DshFrame, { type: "invoke" }>) {
    const controller = new AbortController();
    this.calls.set(toolCallId, controller);
    this.results.set(toolCallId, null);
    const signal = AbortSignal.any([controller.signal, this.transport.signal]);
    const host = this.request.host;
    void (async () => {
      try {
        signal.throwIfAborted();
        const outcome = await host.invokeTool({
          toolCallId, toolName, args, signal,
          onUpdate: partialResult => {
            if (!signal.aborted) {
              this.order = this.order.then(() => host.emit({ type: "tool_update", toolCallId, partialResult }));
              void this.order.catch(error => this.transport.fail(error));
            }
          },
        });
        signal.throwIfAborted();
        this.results.set(toolCallId, outcome);
        this.transport.send(toolCallId, outcome);
      } catch (error) {
        if (!signal.aborted) this.transport.fail(error);
        else if (!this.transport.signal.aborted) this.transport.send(toolCallId, { error: errorMessage(error) });
      } finally {
        this.calls.delete(toolCallId);
      }
    })();
  }
}

class DshSession implements HarnessSession {
  private active?: DshTurn;
  private readonly transport: DshTransport;

  constructor(
    readonly engineRef: string,
    private readonly process: HarnessProcess,
    private readonly request: HarnessOpenRequest,
  ) {
    this.transport = new DshTransport(process, frame => this.active?.receive(frame));
  }

  private initialized = false;

  async prepare(engineRef: string | null) {
    const { directories, model } = this.request;
    await this.transport.request("initialize", {
      cwd: directories.workspace,
      provider: "ontoplato",
      model: model.model,
      maxTokens: model.maxOutputTokens ?? undefined,
    });
    this.initialized = true;
    if (engineRef === null) {
      await this.transport.request("session/working-directory/get", { sessionId: this.engineRef });
      return;
    }
    try {
      await this.transport.request("session/resume", { sessionId: engineRef });
    } catch (error) {
      if (errorMessage(error) === `session "${engineRef}" not found`) throw new NativeSessionMissing();
      throw error;
    }
  }

  async startTurn(request: HarnessTurnRequest): Promise<HarnessTurnResult> {
    try {
      try {
        if (!this.initialized) await this.prepare(this.engineRef);
        return await this.runTurn(request);
      } finally {
        await this.stopInstance();
      }
    } catch (error) {
      return { stopReason: "error", errorMessage: errorMessage(error) };
    }
  }

  private async runTurn(request: HarnessTurnRequest): Promise<HarnessTurnResult> {
    const sessionId = this.engineRef;
    const contentBlocks = promptContent(request);
    const receipt = this.transport.request("session/prompt", { sessionId, contentBlocks })
      .then(reply => z.object({ messageId: z.string() }).parse(reply).messageId);
    const turn = new DshTurn(sessionId, request, this.transport, receipt);
    this.active = turn;
    const exit = () => {
      void turn.drain().then(() => turn.settled.reject(this.transport.signal.reason), turn.settled.reject);
    };
    this.transport.signal.addEventListener("abort", exit, { once: true });
    try {
      const [, result] = await Promise.all([
        receipt.then(() => this.transport.request("session/wait", { sessionId })),
        turn.settled.promise,
      ]);
      await turn.drain();
      return result;
    } catch (error) {
      this.active = undefined;
      const [drained] = await Promise.allSettled([turn.drain()]);
      throw drained.status === "rejected" ? drained.reason : error;
    } finally {
      this.active = undefined;
      this.transport.signal.removeEventListener("abort", exit);
    }
  }

  private async stopInstance() {
    if (this.transport.signal.aborted) {
      await this.process.exited;
    } else if (this.initialized) {
      this.initialized = false;
      await this.transport.request("shutdown");
    }
  }

  async close() {
    try {
      await this.stopInstance();
    } finally {
      this.process.stdin.end();
      await this.process.exited;
    }
  }
}

async function open(request: HarnessOpenRequest, program: string): Promise<HarnessSession> {
  const { signal, directories, model: { token, ...model }, prompt, tools, engineTools } = request;
  signal.throwIfAborted();
  const home = join(directories.state, "dsh");
  const process = request.sandbox.spawn("/usr/local/bin/node", [program], {
    HOME: home,
    ONTO_DSH_LEASE: token,
    ONTO_DSH_CONFIG: JSON.stringify({
      state: home, workspace: directories.workspace, model, prompt, tools: sortToolDeclarations(tools), engineTools,
    }),
  });
  const abort = () => process.kill();
  signal.addEventListener("abort", abort, { once: true });
  try {
    const session = new DshSession(request.engineRef ?? randomUUID(), process, request);
    await session.prepare(request.engineRef);
    return session;
  } catch (error) {
    process.kill();
    await process.exited;
    throw error;
  } finally {
    signal.removeEventListener("abort", abort);
  }
}

export function createDshPlugin(program: string): HarnessPlugin {
  return {
    id: "dsh",
    displayName: "DeepSeek Harness",
    installed: () => access(program).then(() => true, (error: NodeJS.ErrnoException) => {
      if (error.code === "ENOENT") return false;
      throw error;
    }),
    nativeTools,
    importsHistory: false,
    describeTool(name, args) {
      if (name === "bash" && typeof args.command === "string") return { kind: "command", command: args.command };
      if ((name === "write" || name === "edit") && typeof args.file_path === "string") {
        return { kind: "file_change", paths: [args.file_path] };
      }
      return { kind: "other" };
    },
    open: request => open(request, program),
  };
}

export default createDshPlugin(launcher);
