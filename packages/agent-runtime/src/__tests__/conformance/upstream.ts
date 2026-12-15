import { once } from "node:events";
import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import type { ModelToolCall } from "./adapter";

export type Reply =
  | { kind: "answer" | "length" | "error"; text: string }
  | { kind: "tools"; calls: ModelToolCall[] };

type RequestBody = {
  model: string;
  tools?: { name?: string; function?: { name: string } }[];
  messages?: { role: string; content: unknown }[];
  input?: { role?: string; content?: unknown }[];
  instructions?: string;
};

export interface ModelRequest {
  path: string | undefined;
  authorization: string | undefined;
  body: RequestBody;
}

interface WireProtocol {
  path: string;
  context(body: RequestBody): unknown;
  prompt(body: RequestBody): string;
  send(res: ServerResponse, id: number, model: string, reply: Exclude<Reply, { kind: "error" }>): void;
}

const callId = (request: number, index: number) => `fixture-call-${request}-${index}`;
const systemMessages = (messages: NonNullable<RequestBody["messages"] | RequestBody["input"]>) =>
  messages.filter(message => message.role === "system" || message.role === "developer").map(message => message.content);

const protocols = {
  chat: {
    path: "/v1/chat/completions",
    context: body => body.messages,
    prompt: body => JSON.stringify(systemMessages(body.messages!)),
    send(res, id, model, reply) {
      const usage = { prompt_tokens: 14, completion_tokens: 5, total_tokens: 19 };
      const frame = (choices: object[], counts?: typeof usage) => {
        res.write(`data: ${JSON.stringify({ id: `chat-${id}`, created: 1, model, object: "chat.completion.chunk", choices, usage: counts })}\n\n`);
      };
      const delta = reply.kind === "tools" ? {
        tool_calls: reply.calls.map(({ name, args }, index) => ({
          index, id: callId(id, index), type: "function", function: { name, arguments: JSON.stringify(args) },
        })),
      } : { content: reply.text };
      frame([{ index: 0, delta: { role: "assistant", ...delta }, finish_reason: null }]);
      frame([{ index: 0, delta: {}, finish_reason: reply.kind === "tools" ? "tool_calls" : reply.kind === "length" ? "length" : "stop" }]);
      frame([], usage);
      res.end("data: [DONE]\n\n");
    },
  },
  responses: {
    path: "/v1/responses",
    context: body => body.input,
    prompt: body => JSON.stringify([body.instructions, ...systemMessages(body.input!)]),
    send(res, id, model, reply) {
      const truncated = reply.kind === "length";
      const output = reply.kind === "tools" ? reply.calls.map(({ name, args }, index) => ({
        type: "function_call", id: `fc_${id}_${index}`, call_id: callId(id, index), name,
        arguments: JSON.stringify(args), status: "completed",
      })) : [{
        type: "message", id: `msg_${id}`, role: "assistant", phase: "final_answer",
        status: truncated ? "incomplete" : "completed",
        content: [{ type: "output_text", text: reply.text, annotations: [] }],
      }];
      const response = { id: `resp_${id}`, object: "response", created_at: 1, model, status: "in_progress", output: [] };
      const event = (type: string, data: object) =>
        res.write(`event: ${type}\ndata: ${JSON.stringify({ type, ...data })}\n\n`);
      event("response.created", { response });
      for (const [output_index, item] of output.entries()) {
        event("response.output_item.added", { output_index, item: { ...item, status: "in_progress" } });
        if (reply.kind !== "tools") {
          event("response.output_text.delta", { output_index, content_index: 0, item_id: item.id, delta: reply.text });
        }
        event("response.output_item.done", { output_index, item });
      }
      event(truncated ? "response.incomplete" : "response.completed", { response: {
        ...response, status: truncated ? "incomplete" : "completed", output,
        ...(truncated ? { incomplete_details: { reason: "max_output_tokens" } } : {}),
        usage: {
          input_tokens: 14, output_tokens: 5, total_tokens: 19,
          input_tokens_details: { cached_tokens: 0 }, output_tokens_details: { reasoning_tokens: 0 },
        },
      } });
      res.end();
    },
  },
} satisfies Record<string, WireProtocol>;

export type Protocol = keyof typeof protocols;

/** The test protocol is selected at the upstream boundary; scenarios speak only in replies. */
export async function startUpstream(protocol: Protocol) {
  const wire: WireProtocol = protocols[protocol];
  const requests: ModelRequest[] = [];
  const script: Reply[] = [];
  const server = createServer(async (req, res) => {
    const chunks: Buffer[] = [];
    for await (const chunk of req) chunks.push(chunk);
    const body: RequestBody = JSON.parse(Buffer.concat(chunks).toString());
    requests.push({ path: req.url, authorization: req.headers.authorization, body });
    const reply = script[requests.length - 1];
    if (!reply || req.url !== wire.path || reply.kind === "error") {
      res.writeHead(400, { "Content-Type": "application/json" }).end(JSON.stringify({
        error: { message: reply?.kind === "error" ? reply.text : `Unexpected request ${req.url} #${requests.length}` },
      }));
      return;
    }
    res.writeHead(200, { "Content-Type": "text/event-stream" });
    wire.send(res, requests.length, body.model, reply);
  });
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  return {
    script, requests, wire,
    url: `http://127.0.0.1:${(server.address() as AddressInfo).port}/v1`,
    async close() {
      const closed = once(server, "close");
      server.close();
      server.closeAllConnections();
      await closed;
    },
  };
}
