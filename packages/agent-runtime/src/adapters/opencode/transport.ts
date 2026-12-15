import { createInterface } from "node:readline";
import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import type { HarnessProcess } from "../contract";

const readyFrame = z.object({
  type: z.literal("ready"),
  version: z.string(),
  workspace: z.string(),
});
const httpResultFrame = z.object({
  type: z.literal("http_result"),
  id: z.number().int(),
  status: z.number().int(),
  body: z.unknown(),
});
const sseFrame = z.object({
  type: z.literal("sse"),
  event: z.object({
    type: z.string(),
    data: z.record(z.unknown()).optional(),
  }).passthrough(),
});
const toolInvokeFrame = z.object({
  type: z.literal("tool_invoke"),
  id: z.number().int(),
  callId: z.string(),
  toolName: z.string(),
  args: runtimeJsonObjectSchema,
});
const toolAbortFrame = z.object({
  type: z.literal("tool_abort"),
  id: z.number().int(),
});
const errorFrame = z.object({
  type: z.literal("error"),
  message: z.string(),
});

const inboundFrame = z.discriminatedUnion("type", [
  readyFrame,
  httpResultFrame,
  sseFrame,
  toolInvokeFrame,
  toolAbortFrame,
  errorFrame,
]);

export type OpenCodeSseEvent = z.infer<typeof sseFrame>["event"];
export type OpenCodeToolInvoke = z.infer<typeof toolInvokeFrame>;
export type OpenCodeReady = z.infer<typeof readyFrame>;

export interface OpenCodeHttpReply {
  readonly status: number;
  readonly body: unknown;
}

export class OpenCodeHttpError extends Error {
  constructor(
    readonly status: number,
    readonly body: unknown,
    message: string,
  ) {
    super(message);
    this.name = "OpenCodeHttpError";
  }
}

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason: unknown) => void;
  const promise = new Promise<T>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

export interface OpenCodeTransportHandlers {
  onSse(event: OpenCodeSseEvent): void;
  onToolInvoke(call: OpenCodeToolInvoke): void;
  onToolAbort(id: number): void;
}

/** NDJSON bridge over FD 3 to the sandbox-side OpenCode launcher. */
export class OpenCodeTransport {
  private readonly ended = new AbortController();
  readonly signal = this.ended.signal;
  private readonly pending = new Map<number, ReturnType<typeof deferred<OpenCodeHttpReply>>>();
  private readonly readyDeferred = deferred<OpenCodeReady>();
  private sequence = 0;

  constructor(
    private readonly process: HarnessProcess,
    handlers: OpenCodeTransportHandlers,
  ) {
    let stderr = "";
    process.stderr.setEncoding("utf8").on("data", (chunk: string) => {
      stderr = (stderr + chunk).slice(-4096);
    });
    const lines = createInterface({ input: process.channel });
    lines
      .on("line", (line) => {
        if (!line.trim()) return;
        try {
          const frame = inboundFrame.parse(JSON.parse(line));
          switch (frame.type) {
            case "ready":
              this.readyDeferred.resolve(frame);
              return;
            case "http_result": {
              const waiter = this.pending.get(frame.id);
              if (!waiter) throw new Error(`Unexpected OpenCode HTTP response ${frame.id}`);
              this.pending.delete(frame.id);
              waiter.resolve({ status: frame.status, body: frame.body });
              return;
            }
            case "sse":
              handlers.onSse(frame.event);
              return;
            case "tool_invoke":
              handlers.onToolInvoke(frame);
              return;
            case "tool_abort":
              handlers.onToolAbort(frame.id);
              return;
            case "error":
              this.fail(new Error(frame.message));
              return;
          }
        } catch (error) {
          this.fail(error);
        }
      })
      .on("error", (error) => this.fail(error));
    process.channel.on("error", (error) => this.fail(error));
    void process.exited.then(
      (code) => this.end(new Error(`OpenCode exited (${code ?? "signal"})${stderr.trim() ? `: ${stderr.trim()}` : ""}`)),
      (error) => this.end(error),
    );
  }

  private end(error: unknown) {
    if (this.signal.aborted) return;
    this.ended.abort(error);
    this.readyDeferred.reject(error);
    for (const waiter of this.pending.values()) waiter.reject(error);
    this.pending.clear();
  }

  fail(error: unknown) {
    this.end(error);
    this.process.kill();
  }

  send(frame: object) {
    this.signal.throwIfAborted();
    this.process.channel.write(JSON.stringify(frame) + "\n");
  }

  async init(data: object): Promise<OpenCodeReady> {
    this.send({ type: "init", data });
    return this.readyDeferred.promise;
  }

  async http(method: string, path: string, body?: unknown): Promise<OpenCodeHttpReply> {
    this.signal.throwIfAborted();
    const id = ++this.sequence;
    const waiter = deferred<OpenCodeHttpReply>();
    this.pending.set(id, waiter);
    this.send({ type: "http", id, method, path, ...(body !== undefined ? { body } : {}) });
    return waiter.promise;
  }

  async json<T>(method: string, path: string, body?: unknown): Promise<T> {
    const reply = await this.http(method, path, body);
    if (reply.status < 200 || reply.status >= 300) {
      const detail =
        reply.body && typeof reply.body === "object" && "message" in reply.body && typeof reply.body.message === "string"
          ? reply.body.message
          : JSON.stringify(reply.body);
      throw new OpenCodeHttpError(reply.status, reply.body, `OpenCode ${method} ${path} failed (${reply.status}): ${detail}`);
    }
    return reply.body as T;
  }
}
