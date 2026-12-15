import { createInterface } from "node:readline";
import { z } from "zod";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import type { HarnessProcess } from "../contract";

const call = z.object({
  toolCallId: z.string(),
  toolName: z.string(),
  args: runtimeJsonObjectSchema,
});
const bridgeFrame = z.discriminatedUnion("type", [
  z.object({
    type: z.literal("event"),
    sessionId: z.string(),
    event: z.object({ seq: z.number(), type: z.string(), data: z.unknown() }),
  }),
  z.object({
    type: z.literal("stream"),
    sessionId: z.string(),
    frame: z.object({
      type: z.string(),
      attemptId: z.string(),
      chunk: z.unknown(),
    }),
  }),
  call.extend({ type: z.literal("start") }),
  call.extend({ type: z.literal("invoke") }),
  z.object({ type: z.literal("cancel"), id: z.string() }),
]);
const rpcReply = z.object({
  id: z.number(),
  result: z.unknown(),
  error: z.object({ code: z.number(), message: z.string() }).optional(),
});

export type DshFrame = z.infer<typeof bridgeFrame>;
export type DshSessionEvent = Extract<DshFrame, { type: "event" }>["event"];

export function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: unknown) => void;
  const promise = new Promise<T>((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

export class DshTransport {
  private readonly exit = new AbortController();
  readonly signal = this.exit.signal;
  private readonly pending = new Map<number, ReturnType<typeof deferred<unknown>>>();
  private sequence = 0;
  interrupted = false;

  constructor(private readonly process: HarnessProcess, receive: (frame: DshFrame) => void) {
    let stderr = "";
    process.stderr.setEncoding("utf8").on("data", (chunk: string) => { stderr = (stderr + chunk).slice(-4096); });
    this.read(process.stdout, data => {
      // The bridge relays session events in the same stream as tool execution.
      if ("method" in data) return;
      const reply = rpcReply.parse(data);
      const request = this.pending.get(reply.id)!;
      this.pending.delete(reply.id);
      if (reply.error) request.reject(new Error(reply.error.message));
      else request.resolve(reply.result);
    });
    this.read(process.channel, data => receive(bridgeFrame.parse(data)));
    process.stdin.on("error", error => this.fail(error));
    process.channel.on("error", error => this.fail(error));
    void process.exited.then(code => {
      this.interrupted = !this.signal.aborted && code === null;
      this.end(new Error(`DSH exited (${code ?? "signal"})${stderr.trim() ? `: ${stderr.trim()}` : ""}`));
    }, error => this.end(error));
  }

  private read(input: HarnessProcess["stdout"], receive: (data: z.infer<typeof runtimeJsonObjectSchema>) => void) {
    createInterface({ input }).on("line", line => {
      try {
        receive(runtimeJsonObjectSchema.parse(JSON.parse(line)));
      } catch (error) {
        this.fail(error);
      }
    });
  }

  private end(error: unknown) {
    this.exit.abort(error);
    for (const request of this.pending.values()) request.reject(error);
    this.pending.clear();
  }

  fail(error: unknown) {
    this.end(error);
    this.process.kill();
  }

  request(method: string, params?: object) {
    this.signal.throwIfAborted();
    const id = ++this.sequence;
    const request = deferred<unknown>();
    this.pending.set(id, request);
    this.process.stdin.write(JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n");
    return request.promise;
  }

  send(id: string, outcome: object) {
    this.signal.throwIfAborted();
    this.process.channel.write(JSON.stringify({ id, outcome }) + "\n");
  }
}
