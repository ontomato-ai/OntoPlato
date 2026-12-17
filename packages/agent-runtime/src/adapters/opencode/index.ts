import { access } from "node:fs/promises";
import { z } from "zod";
import type {
  HarnessOpenRequest,
  HarnessPlugin,
  HarnessProcess,
  HarnessSession,
  HarnessTurnRequest,
  HarnessTurnResult,
} from "../contract";
import { NativeSessionMissing, sortToolDeclarations } from "../contract";
import { describeOpenCodeTool, OPENCODE_NATIVE_TOOLS, OpenCodeEvents } from "./events";
import { nativeMessageId, promptPayload } from "./items";
import {
  deferred,
  OpenCodeHttpError,
  OpenCodeTransport,
  type OpenCodeSseEvent,
  type OpenCodeToolInvoke,
} from "./transport";

const defaultBinary = "/usr/local/lib/ontomato-opencode/bin/opencode";
const defaultLauncher = "/usr/local/lib/ontomato-opencode/launch.mjs";
const defaultPluginDirectory = "/usr/local/lib/ontomato-opencode/bridge-plugin";

const sessionDataSchema = z.object({
  data: z.object({
    id: z.string(),
    model: z.object({ providerID: z.string(), id: z.string() }).nullish(),
  }),
});
const jobsSchema = z.object({
  data: z.array(
    z
      .object({
        id: z.string().min(1),
        status: z.string(),
      })
      .passthrough(),
  ),
});
const interruptReplySchema = z.object({
  interrupted: z.boolean(),
});

const errorMessage = (error: unknown) => (error instanceof Error ? error.message : String(error));

interface ActiveToolCall {
  readonly abort: AbortController;
  readonly promise: Promise<void>;
}

interface ActiveTurn {
  readonly host: HarnessTurnRequest["host"];
  readonly events: OpenCodeEvents;
  readonly terminal: ReturnType<typeof deferred<HarnessTurnResult>>;
  readonly promptSubmitted: ReturnType<typeof deferred<boolean>>;
  readonly calls: Map<number, ActiveToolCall>;
  readonly abort: AbortController;
  order: Promise<void>;
  interruptHttp?: Promise<boolean>;
  interrupt?: Promise<void>;
  cleanup?: Promise<void>;
  promptState: "pending" | "admitted" | "failed";
  ended: boolean;
}

class OpenCodeSession implements HarnessSession {
  private active?: ActiveTurn;
  private inputSequence = 0;

  constructor(
    readonly engineRef: string,
    private readonly process: HarnessProcess,
    private readonly transport: OpenCodeTransport,
  ) {}

  async startTurn(turn: HarnessTurnRequest): Promise<HarnessTurnResult> {
    if (this.active) throw new Error("OpenCode already has an active turn");
    const active: ActiveTurn = {
      host: turn.host,
      events: new OpenCodeEvents((fact) => turn.host.emit(fact), this.engineRef),
      terminal: deferred<HarnessTurnResult>(),
      promptSubmitted: deferred<boolean>(),
      calls: new Map(),
      abort: new AbortController(),
      order: Promise.resolve(),
      promptState: "pending",
      ended: false,
    };
    // Prevent unhandled rejections if transport aborts while POST /prompt is still in flight.
    void active.terminal.promise.catch(() => undefined);
    this.active = active;
    const openingNativeId = nativeMessageId(turn.input.id, ++this.inputSequence);
    active.events.registerInput(openingNativeId, turn.input.id);

    const onTransportAbort = () => active.terminal.reject(this.transport.signal.reason);
    this.transport.signal.addEventListener("abort", onTransportAbort, { once: true });

    let promptError: unknown = null;
    try {
      try {
        await this.transport.json("POST", `/api/session/${encodeURIComponent(this.engineRef)}/prompt`, {
          id: openingNativeId,
          ...promptPayload(turn.input, turn.context),
        });
        active.promptState = "admitted";
        active.promptSubmitted.resolve(true);
      } catch (error) {
        promptError = error;
        active.promptState = "failed";
        active.ended = true;
        active.abort.abort(error);
        active.promptSubmitted.resolve(false);
        throw error;
      }
      const result = await active.terminal.promise;
      await active.interrupt;
      await active.order;
      await Promise.allSettled([...active.calls.values()].map((call) => call.promise));
      await this.cleanupTurn(active, result.stopReason !== "stop");
      return result;
    } catch (error) {
      active.ended = true;
      active.abort.abort(error);
      await active.interrupt?.catch(() => undefined);
      await Promise.allSettled([active.order, ...[...active.calls.values()].map((call) => call.promise)]);
      return {
        stopReason: active.interrupt && active.promptState !== "failed" ? "aborted" : "error",
        errorMessage: errorMessage(promptError ?? error),
      };
    } finally {
      this.active = undefined;
      this.transport.signal.removeEventListener("abort", onTransportAbort);
    }
  }

  async interrupt(): Promise<void> {
    const active = this.active;
    if (!active) return;
    // Mark interruption synchronously before any await so concurrent or newly arriving platform
    // tool calls never emit tool_start, invoke host tools, or tear down the transport.
    active.events.markInterrupted();
    active.interruptHttp ??= (async () => {
      if (active.promptState === "pending") {
        await active.promptSubmitted.promise;
      }
      if (active.promptState !== "admitted" || active.ended || this.transport.signal.aborted) return false;
      return this.sendInterrupt();
    })();
    active.interrupt ??= (async () => {
      await active.interruptHttp;
      active.abort.abort();
      if (active.promptState === "admitted" && !active.ended && !this.transport.signal.aborted) {
        await active.terminal.promise.catch(() => undefined);
      }
      await active.order;
      await Promise.allSettled([...active.calls.values()].map((call) => call.promise));
      if (active.promptState === "admitted") {
        await this.cleanupTurn(active, true);
      }
    })();
    await active.interrupt;
  }

  async close(): Promise<void> {
    this.process.kill();
    await this.process.exited;
  }

  receiveSse(event: OpenCodeSseEvent) {
    const active = this.active;
    if (!active) return;
    void this.ordered(active, async () => {
      if (active.ended) return;
      const terminal = await active.events.event(event);
      if (terminal) {
        active.ended = true;
        active.abort.abort();
        active.terminal.resolve(terminal);
      }
    });
  }

  receiveToolInvoke(call: OpenCodeToolInvoke) {
    const active = this.active;
    if (!active || active.ended || active.abort.signal.aborted || active.interrupt !== undefined) {
      if (active?.interruptHttp) {
        const cancelPromise = (async () => {
          await active.interruptHttp!.catch(() => undefined);
          if (!this.transport.signal.aborted && !active.ended) {
            this.transport.send({ type: "tool_cancel", id: call.id });
          }
        })().finally(() => active.calls.delete(call.id));
        active.calls.set(call.id, { abort: new AbortController(), promise: cancelPromise });
      } else if (!this.transport.signal.aborted) {
        this.transport.send({ type: "tool_cancel", id: call.id });
      }
      return;
    }
    const callAbort = new AbortController();
    const signal = AbortSignal.any([active.abort.signal, callAbort.signal]);
    let started = false;
    const ready = this.ordered(active, async () => {
      if (active.ended || signal.aborted || active.interrupt !== undefined) return;
      started = await active.events.startTool(call.callId, call.toolName, call.args, true);
    });
    const promise = (async () => {
      await ready;
      if (!started || active.ended || signal.aborted || active.interrupt !== undefined) {
        active.events.dropDeferredTool(call.callId);
        if (active.interruptHttp) await active.interruptHttp.catch(() => undefined);
        if (!this.transport.signal.aborted && !active.ended) {
          this.transport.send({ type: "tool_cancel", id: call.id });
        }
        return;
      }
      try {
        const outcome = await active.host.invokeTool({
          toolCallId: call.callId,
          toolName: call.toolName,
          args: call.args,
          signal,
          onUpdate: (partialResult) => {
            if (signal.aborted || active.interrupt !== undefined) return;
            if (!this.transport.signal.aborted) {
              this.transport.send({ type: "tool_progress", id: call.id, partialResult });
            }
            void this.ordered(active, () => active.events.progress(call.callId, partialResult));
          },
        });
        if (signal.aborted || active.interrupt !== undefined) {
          if (active.interruptHttp) await active.interruptHttp.catch(() => undefined);
          if (!this.transport.signal.aborted && !active.ended) {
            this.transport.send({ type: "tool_cancel", id: call.id });
          }
          return;
        }
        active.events.reply(call.callId, outcome);
        this.transport.send({
          type: "tool_result",
          id: call.id,
          isError: outcome.isError,
          content: outcome.result.content,
          details: outcome.result.details,
        });
      } catch (error) {
        // When the runtime aborts its whole-turn signal, the platform tool may reject on the
        // same tick as (or one microtask before) `interrupt()`. Let native interruption settle
        // OpenCode cleanly without closing the transport or killing the engine process.
        if (!signal.aborted && active.interrupt === undefined) {
          await Promise.resolve();
        }
        if (signal.aborted || active.interrupt !== undefined) {
          if (active.interruptHttp) await active.interruptHttp.catch(() => undefined);
          if (!this.transport.signal.aborted && !active.ended) {
            this.transport.send({ type: "tool_cancel", id: call.id });
          }
          return;
        }
        if (!this.transport.signal.aborted) this.transport.send({ type: "tool_cancel", id: call.id });
        throw error;
      }
    })().finally(() => active.calls.delete(call.id));
    active.calls.set(call.id, { abort: callAbort, promise });
    void promise.catch((error) => this.transport.fail(error));
  }

  receiveToolAbort(id: number) {
    this.active?.calls.get(id)?.abort.abort();
  }

  private ordered(active: ActiveTurn, operation: () => Promise<void>) {
    active.order = active.order.then(operation);
    void active.order.catch((error) => this.transport.fail(error));
    return active.order;
  }

  private async sendInterrupt(): Promise<boolean> {
    const reply = await this.transport.http(
      "POST",
      `/api/session/${encodeURIComponent(this.engineRef)}/interrupt?resume=false`,
    );
    if (reply.status < 200 || reply.status >= 300) {
      throw new OpenCodeHttpError(
        reply.status,
        reply.body,
        `OpenCode POST /api/session/${this.engineRef}/interrupt?resume=false failed (${reply.status})`,
      );
    }
    return interruptReplySchema.parse(reply.body).interrupted;
  }

  private cleanupTurn(active: ActiveTurn, cancelInbox: boolean): Promise<void> {
    active.cleanup ??= (async () => {
      if (cancelInbox) {
        await this.cancelUndeliveredInbox(active);
      }
      await this.cleanupBackgroundJobs();
    })();
    return active.cleanup;
  }

  private async cancelUndeliveredInbox(active: ActiveTurn) {
    if (this.transport.signal.aborted) return;
    for (const nativeId of active.events.undeliveredInboxIds()) {
      if (active.events.isDelivered(nativeId)) continue;
      const reply = await this.transport.http(
        "DELETE",
        `/api/session/${encodeURIComponent(this.engineRef)}/inbox/${encodeURIComponent(nativeId)}`,
      );
      if (reply.status < 200 || reply.status >= 300) {
        throw new OpenCodeHttpError(
          reply.status,
          reply.body,
          `OpenCode DELETE /api/session/${this.engineRef}/inbox/${nativeId} failed (${reply.status})`,
        );
      }
    }
  }

  private async cleanupBackgroundJobs() {
    if (this.transport.signal.aborted) return;
    const body = await this.transport.json(
      "GET",
      `/api/experimental/job?sessionID=${encodeURIComponent(this.engineRef)}&descendants=true`,
    );
    const parsed = jobsSchema.parse(body);
    for (const job of parsed.data) {
      if (job.status !== "running") continue;
      const reply = await this.transport.http("POST", `/api/experimental/job/${encodeURIComponent(job.id)}/cancel`);
      if (reply.status < 200 || reply.status >= 300) {
        throw new OpenCodeHttpError(
          reply.status,
          reply.body,
          `OpenCode POST /api/experimental/job/${job.id}/cancel failed (${reply.status})`,
        );
      }
    }
  }
}

export function createOpenCodePlugin(
  program = defaultBinary,
  entrypoint = defaultLauncher,
  pluginDirectory = defaultPluginDirectory,
): HarnessPlugin {
  return {
    id: "opencode",
    displayName: "OpenCode",
    installed: () =>
      access(program).then(
        () => true,
        (error: NodeJS.ErrnoException) => {
          if (error.code === "ENOENT") return false;
          throw error;
        },
      ),
    importsHistory: false,
    nativeTools: OPENCODE_NATIVE_TOOLS,
    describeTool: describeOpenCodeTool,
    async open(request: HarnessOpenRequest) {
      request.signal.throwIfAborted();
      const { directories, model, prompt, engineTools, engineRef, tools } = request;
      const sortedTools = sortToolDeclarations(tools);
      const child = request.sandbox.spawn("/usr/local/bin/node", [entrypoint], {});
      const abort = () => child.kill();
      request.signal.addEventListener("abort", abort, { once: true });

      let session: OpenCodeSession | undefined;
      const transport = new OpenCodeTransport(child, {
        onSse: (event) => session?.receiveSse(event),
        onToolInvoke: (call) => session?.receiveToolInvoke(call),
        onToolAbort: (id) => session?.receiveToolAbort(id),
      });

      try {
        const ready = await transport.init({
          binary: program,
          pluginDirectory,
          directories,
          model,
          prompt,
          tools: sortedTools,
          engineTools,
        });

        let sessionId: string;
        if (engineRef === null) {
          const created = sessionDataSchema.parse(
            await transport.json("POST", "/api/session", {
              title: "OntoPlato session",
              location: { directory: ready.workspace },
              model: { providerID: "ontomato", id: model.model },
            }),
          );
          sessionId = created.data.id;
        } else {
          const reply = await transport.http("GET", `/api/session/${encodeURIComponent(engineRef)}`);
          if (reply.status === 404) {
            throw new NativeSessionMissing();
          }
          if (reply.status < 200 || reply.status >= 300) {
            throw new OpenCodeHttpError(
              reply.status,
              reply.body,
              `OpenCode GET /api/session/${engineRef} failed (${reply.status})`,
            );
          }
          const loaded = sessionDataSchema.parse(reply.body);
          if (loaded.data.id !== engineRef) {
            throw new Error("OpenCode returned a different session ID");
          }
          if (loaded.data.model?.providerID !== "ontomato" || loaded.data.model?.id !== model.model) {
            await transport.json("POST", `/api/session/${encodeURIComponent(engineRef)}/model`, {
              model: { providerID: "ontomato", id: model.model },
            });
          }
          sessionId = loaded.data.id;
        }

        session = new OpenCodeSession(sessionId, child, transport);
        return session;
      } catch (error) {
        child.kill();
        await child.exited;
        throw error;
      } finally {
        request.signal.removeEventListener("abort", abort);
      }
    },
  };
}

export const openCodePlugin = createOpenCodePlugin();

export default openCodePlugin;
