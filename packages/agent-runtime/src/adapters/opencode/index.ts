import { access } from "node:fs/promises";
import { z } from "zod";
import type {
  HarnessOpenRequest,
  HarnessPlugin,
  HarnessProcess,
  HarnessSession,
  HarnessSteerResult,
  HarnessTurnInput,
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
const activeSessionsSchema = z.object({
  data: z.record(z.unknown()),
});
const shellJobsSchema = z.object({
  data: z.array(
    z.object({
      id: z.string().optional(),
      shellID: z.string().optional(),
      status: z.string().optional(),
    }).passthrough(),
  ),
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
  readonly calls: Map<number, ActiveToolCall>;
  readonly abort: AbortController;
  order: Promise<void>;
  interrupt?: Promise<void>;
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
      calls: new Map(),
      abort: new AbortController(),
      order: Promise.resolve(),
      ended: false,
    };
    this.active = active;
    const openingNativeId = nativeMessageId(turn.input.id, ++this.inputSequence);
    active.events.registerInput(openingNativeId, turn.input.id);

    const onTransportAbort = () => active.terminal.reject(this.transport.signal.reason);
    this.transport.signal.addEventListener("abort", onTransportAbort, { once: true });

    try {
      await this.transport.json("POST", `/api/session/${encodeURIComponent(this.engineRef)}/prompt`, {
        id: openingNativeId,
        ...promptPayload(turn.input, turn.context),
      });
      const result = await active.terminal.promise;
      await active.interrupt;
      await active.order;
      await Promise.allSettled([...active.calls.values()].map((call) => call.promise));
      if (result.stopReason !== "stop") {
        await this.cancelUndeliveredInbox(active);
      }
      await this.cleanupBackgroundShells();
      return result;
    } catch (error) {
      active.ended = true;
      active.abort.abort(error);
      await Promise.allSettled([active.order, ...[...active.calls.values()].map((call) => call.promise)]);
      return {
        stopReason: active.interrupt ? "aborted" : "error",
        errorMessage: errorMessage(error),
      };
    } finally {
      this.active = undefined;
      this.transport.signal.removeEventListener("abort", onTransportAbort);
    }
  }

  async steer(input: HarnessTurnInput): Promise<HarnessSteerResult> {
    const active = this.active;
    const ended = { accepted: false, reason: "OpenCode turn has ended" } as const;
    if (!active || active.ended || active.abort.signal.aborted) return ended;

    const nativeId = nativeMessageId(input.id, ++this.inputSequence);
    active.events.registerInput(nativeId, input.id);
    try {
      // `resume: false` enqueues into the live turn without ever waking an already-idle session.
      await this.transport.json("POST", `/api/session/${encodeURIComponent(this.engineRef)}/prompt`, {
        id: nativeId,
        ...promptPayload(input),
        delivery: "steer",
        resume: false,
      });
    } catch (error) {
      active.events.unregisterInput(nativeId);
      if (error instanceof OpenCodeHttpError && error.status === 409) {
        return { accepted: false, reason: error.message };
      }
      throw error;
    }

    if (!active.ended && !active.abort.signal.aborted) {
      const running = await this.isSessionActive();
      if (running && !active.ended && !active.abort.signal.aborted) {
        return { accepted: true };
      }
    }

    // The turn ended around enqueue time: cancel the inbox entry so a refused input never lingers.
    const removed = await this.cancelInboxItem(nativeId);
    if (removed) {
      active.events.unregisterInput(nativeId);
      return ended;
    }
    // 409 InboxConflictError means OpenCode already promoted & delivered it into the finishing turn.
    return { accepted: true };
  }

  async interrupt(): Promise<void> {
    const active = this.active;
    if (!active) return;
    active.events.markInterrupted();
    active.interrupt ??= (async () => {
      // Interrupt OpenCode first while any platform tool is still held, so OpenCode does not
      // treat a cancelled tool reply as a normal tool error and start another model call.
      if (!active.ended) {
        await this.transport
          .http("POST", `/api/session/${encodeURIComponent(this.engineRef)}/interrupt`, { resume: false })
          .catch(() => undefined);
      }
      active.abort.abort();
      await active.terminal.promise.catch(() => undefined);
      await Promise.allSettled([...active.calls.values()].map((call) => call.promise));
      await this.cancelUndeliveredInbox(active);
      await this.cleanupBackgroundShells();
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
    if (!active) {
      this.transport.send({ type: "tool_cancel", id: call.id });
      return;
    }
    const callAbort = new AbortController();
    const signal = AbortSignal.any([active.abort.signal, callAbort.signal]);
    const ready = this.ordered(active, () =>
      active.events.startTool(call.callId, call.toolName, call.args, true),
    );
    const promise = (async () => {
      await ready;
      if (signal.aborted) {
        if (!this.transport.signal.aborted) this.transport.send({ type: "tool_cancel", id: call.id });
        return;
      }
      try {
        const outcome = await active.host.invokeTool({
          toolCallId: call.callId,
          toolName: call.toolName,
          args: call.args,
          signal,
          onUpdate: (partialResult) => {
            if (signal.aborted) return;
            if (!this.transport.signal.aborted) {
              this.transport.send({ type: "tool_progress", id: call.id, partialResult });
            }
            void this.ordered(active, () => active.events.progress(call.callId, partialResult));
          },
        });
        if (signal.aborted) {
          if (!this.transport.signal.aborted) this.transport.send({ type: "tool_cancel", id: call.id });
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
        if (signal.aborted) {
          if (!this.transport.signal.aborted) this.transport.send({ type: "tool_cancel", id: call.id });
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

  private async isSessionActive(): Promise<boolean> {
    if (this.transport.signal.aborted) return false;
    try {
      const reply = activeSessionsSchema.parse(await this.transport.json("GET", "/api/session/active"));
      return this.engineRef in reply.data;
    } catch {
      return false;
    }
  }

  private async cancelInboxItem(nativeId: string): Promise<boolean> {
    if (this.transport.signal.aborted) return false;
    try {
      const reply = await this.transport.http(
        "DELETE",
        `/api/session/${encodeURIComponent(this.engineRef)}/inbox/${encodeURIComponent(nativeId)}`,
      );
      return reply.status >= 200 && reply.status < 300;
    } catch {
      return false;
    }
  }

  private async cancelUndeliveredInbox(active: ActiveTurn) {
    for (const nativeId of active.events.undeliveredInboxIds()) {
      await this.cancelInboxItem(nativeId);
    }
  }

  private async cleanupBackgroundShells() {
    if (this.transport.signal.aborted) return;
    try {
      const reply = await this.transport.http(
        "GET",
        `/api/experimental/job?sessionID=${encodeURIComponent(this.engineRef)}&kind=shell&descendants=true`,
      );
      if (reply.status < 200 || reply.status >= 300) return;
      const parsed = shellJobsSchema.safeParse(reply.body);
      if (!parsed.success) return;
      for (const job of parsed.data.data) {
        if (job.status !== "running") continue;
        const id = job.id ?? job.shellID;
        if (!id) continue;
        await this.transport.http("DELETE", `/api/experimental/job/${encodeURIComponent(id)}`).catch(() => undefined);
      }
    } catch {
      /* ignore cleanup errors on shutdown */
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
