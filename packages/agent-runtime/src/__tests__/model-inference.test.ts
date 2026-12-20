import http from "node:http";
import type { AddressInfo } from "node:net";
import { afterEach, describe, expect, it } from "vitest";
import { RuntimeError } from "../errors";
import { createRuntimeHttp } from "../http";
import type { AgentRuntime } from "../runtime";

const servers: http.Server[] = [];

afterEach(async () => {
  const current = servers.splice(0, servers.length);
  await Promise.all(
    current.map(
      (server) =>
        new Promise<void>((resolve, reject) => {
          server.close((error) => (error ? reject(error) : resolve()));
        }),
    ),
  );
});

async function listenApp(runtime: AgentRuntime): Promise<string> {
  const app = createRuntimeHttp(runtime);
  const server = http.createServer(app);
  await new Promise<void>((resolve) => server.listen(0, "127.0.0.1", resolve));
  servers.push(server);
  const { port } = server.address() as AddressInfo;
  return `http://127.0.0.1:${port}`;
}

interface FakeModel {
  domain: string;
  name: string;
  upstream: string;
  connection: string;
  provider: string;
  apiBase: string;
  apiKey: string;
  type: "chat" | "embedding";
  contextWindow?: number;
  maxOutputTokens?: number;
  supportsVision?: boolean;
  supportsReasoning?: boolean;
  dimensions?: number;
}

interface FakeDomainConfig {
  chat?: FakeModel;
  embedding?: FakeModel;
}

function createFakeRuntime(
  domains: Record<string, FakeDomainConfig>,
  options: {
    modelInferenceToken?: string | null;
    rawCall?: (
      lease: { id: string },
      endpoint: string,
      body: Record<string, unknown>,
    ) => Promise<Response>;
  } = {},
) {
  const leased: Array<{ name: string; upstreamModel: string; apiKey: string; leaseId: string }> = [];
  const released: string[] = [];
  let leaseSeq = 0;

  const runtime = {
    modelInferenceToken:
      options.modelInferenceToken === undefined
        ? "inference-secret-token"
        : options.modelInferenceToken,
    options: {
      hosts: [
        { id: "workbench", token: "workbench-host-token", modelSettings: true },
      ],
    },
    models: {
      inferenceStatus: async (domain: string) => {
        const entry = domains[domain];
        return {
          chat: entry?.chat
            ? {
                configured: true,
                model: entry.chat.name,
                contextWindow: entry.chat.contextWindow,
                maxOutputTokens: entry.chat.maxOutputTokens,
                supportsVision: entry.chat.supportsVision,
                supportsReasoning: entry.chat.supportsReasoning,
              }
            : { configured: false },
          embedding: entry?.embedding
            ? {
                configured: true,
                model: entry.embedding.name,
                dimensions: entry.embedding.dimensions,
              }
            : { configured: false },
        };
      },
      resolveChat: async (domain: string) => {
        const chat = domains[domain]?.chat;
        if (!chat) {
          throw new RuntimeError(
            422,
            "MODEL_NOT_CONFIGURED",
            `No chat model configured for domain ${domain}`,
          );
        }
        return chat;
      },
      resolve: async (domain: string, _model: string | null, kind: "chat" | "embedding" = "chat") => {
        const target = kind === "embedding" ? domains[domain]?.embedding : domains[domain]?.chat;
        if (!target) {
          throw new RuntimeError(
            422,
            "MODEL_NOT_CONFIGURED",
            `No ${kind} model configured for domain ${domain}`,
          );
        }
        return target;
      },
      get: async () => ({ connections: {}, models: {} }),
    },
    gateway: {
      lease: async (entries: Record<string, { litellm_params: { model: string; api_key?: string } }>) => {
        leaseSeq += 1;
        const leaseId = `lease-${leaseSeq}`;
        const [name, entry] = Object.entries(entries)[0]!;
        leased.push({
          name,
          upstreamModel: entry.litellm_params.model,
          apiKey: entry.litellm_params.api_key ?? "",
          leaseId,
        });
        return { id: leaseId, token: `tok-${leaseSeq}`, model: name };
      },
      release: async (lease: { id: string }) => {
        released.push(lease.id);
      },
      rawCall: async (
        lease: { id: string },
        endpoint: string,
        body: Record<string, unknown>,
      ) => {
        if (options.rawCall) {
          return options.rawCall(lease, endpoint, body);
        }
        return new Response(
          JSON.stringify({
            id: "cmpl-1",
            model: body.model,
            choices: [{ index: 0, message: { role: "assistant", content: "ok" } }],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      },
    },
  } as unknown as AgentRuntime;

  return { runtime, leased, released };
}

function makeModel(domain: string, name: string, type: "chat" | "embedding"): FakeModel {
  return {
    domain,
    name,
    upstream: name,
    connection: `conn-${domain}`,
    provider: "custom_openai",
    apiBase: "https://upstream.invalid/v1",
    apiKey: `sk-secret-${domain}`,
    type,
    contextWindow: 128_000,
    maxOutputTokens: 8192,
    supportsVision: false,
    supportsReasoning: false,
    dimensions: type === "embedding" ? 1024 : undefined,
  };
}

describe("per-domain model inference routes", () => {
  it("enforces strict token isolation between inference token and host token", async () => {
    const { runtime } = createFakeRuntime({
      "domain-a": { chat: makeModel("domain-a", "model-a", "chat") },
    });
    const base = await listenApp(runtime);

    // Missing token -> 401
    expect((await fetch(`${base}/v1/model-inference/domains/domain-a/status`)).status).toBe(401);

    // Host token MUST NOT be accepted on inference routes
    const hostOnInference = await fetch(`${base}/v1/model-inference/domains/domain-a/status`, {
      headers: { authorization: "Bearer workbench-host-token" },
    });
    expect(hostOnInference.status).toBe(401);

    // Inference token MUST NOT be accepted on host model-settings routes
    const inferenceOnSettings = await fetch(`${base}/v1/models/settings`, {
      headers: {
        authorization: "Bearer inference-secret-token",
        "x-domain-id": "domain-a",
        "x-correlation-id": "test-corr",
      },
    });
    expect(inferenceOnSettings.status).toBe(401);

    // Disabled inference token -> 503
    const { runtime: disabledRuntime } = createFakeRuntime({}, { modelInferenceToken: null });
    const disabledBase = await listenApp(disabledRuntime);
    const disabledResp = await fetch(`${disabledBase}/v1/model-inference/domains/domain-a/status`, {
      headers: { authorization: "Bearer inference-secret-token" },
    });
    expect(disabledResp.status).toBe(503);
  });

  it("returns non-secret per-domain status and isolates domains on chat & embeddings", async () => {
    const domains: Record<string, FakeDomainConfig> = {
      "domain-a": {
        chat: makeModel("domain-a", "chat-a", "chat"),
        embedding: makeModel("domain-a", "embed-a", "embedding"),
      },
      "domain-b": {
        chat: makeModel("domain-b", "chat-b", "chat"),
      },
    };
    const seenBodies: Array<{ endpoint: string; body: Record<string, unknown> }> = [];
    const { runtime, leased, released } = createFakeRuntime(domains, {
      rawCall: async (_lease, endpoint, body) => {
        seenBodies.push({ endpoint, body });
        if (endpoint === "/v1/embeddings") {
          const input = Array.isArray(body.input) ? body.input : [body.input];
          return new Response(
            JSON.stringify({
              object: "list",
              model: body.model,
              data: input.map((_, index) => ({ object: "embedding", index, embedding: [0.1, 0.2, 0.3] })),
            }),
            { status: 200, headers: { "content-type": "application/json" } },
          );
        }
        return new Response(
          JSON.stringify({
            id: "chat-1",
            model: body.model,
            choices: [{ index: 0, message: { role: "assistant", content: `from-${body.model}` } }],
          }),
          { status: 200, headers: { "content-type": "application/json" } },
        );
      },
    });
    const base = await listenApp(runtime);
    const auth = {
      authorization: "Bearer inference-secret-token",
      "content-type": "application/json",
    };

    // Status exposes non-secret metadata only
    const statusA = await fetch(`${base}/v1/model-inference/domains/domain-a/status`, {
      headers: auth,
    });
    expect(statusA.status).toBe(200);
    const statusBodyA = await statusA.json();
    expect(statusBodyA).toEqual({
      chat: {
        configured: true,
        model: "chat-a",
        contextWindow: 128000,
        maxOutputTokens: 8192,
        supportsVision: false,
        supportsReasoning: false,
      },
      embedding: {
        configured: true,
        model: "embed-a",
        dimensions: 1024,
      },
    });
    expect(JSON.stringify(statusBodyA)).not.toContain("sk-secret");

    // Chat overwrites caller-supplied model name with domain default and forwards tools
    const chatA = await fetch(`${base}/v1/model-inference/domains/domain-a/v1/chat/completions`, {
      method: "POST",
      headers: auth,
      body: JSON.stringify({
        model: "attacker-override",
        messages: [{ role: "user", content: "hi" }],
        tools: [{ type: "function", function: { name: "ping", parameters: {} } }],
      }),
    });
    expect(chatA.status).toBe(200);
    expect(await chatA.json()).toMatchObject({
      model: "chat-a",
      choices: [{ message: { content: "from-chat-a" } }],
    });
    expect(seenBodies[0]?.body.model).toBe("chat-a");
    expect(seenBodies[0]?.body.tools).toHaveLength(1);

    // Domain B resolves chat-b, never domain-a
    const chatB = await fetch(`${base}/v1/model-inference/domains/domain-b/v1/chat/completions`, {
      method: "POST",
      headers: auth,
      body: JSON.stringify({ messages: [{ role: "user", content: "hi" }] }),
    });
    expect(chatB.status).toBe(200);
    expect(await chatB.json()).toMatchObject({ model: "chat-b" });

    // Rotation on domain-a takes effect immediately on next request
    domains["domain-a"]!.chat = makeModel("domain-a", "chat-a-v2", "chat");
    const chatARotated = await fetch(
      `${base}/v1/model-inference/domains/domain-a/v1/chat/completions`,
      {
        method: "POST",
        headers: auth,
        body: JSON.stringify({ messages: [{ role: "user", content: "hi" }] }),
      },
    );
    expect(await chatARotated.json()).toMatchObject({ model: "chat-a-v2" });

    // Embeddings succeed on domain-a and return 422 MODEL_NOT_CONFIGURED on domain-b
    const embedA = await fetch(`${base}/v1/model-inference/domains/domain-a/v1/embeddings`, {
      method: "POST",
      headers: auth,
      body: JSON.stringify({ input: ["hello"] }),
    });
    expect(embedA.status).toBe(200);
    expect(await embedA.json()).toMatchObject({
      model: "embed-a",
      data: [{ index: 0, embedding: [0.1, 0.2, 0.3] }],
    });

    const embedBatch = await fetch(`${base}/v1/model-inference/domains/domain-a/v1/embeddings`, {
      method: "POST",
      headers: auth,
      body: JSON.stringify({ input: Array.from({ length: 11 }, (_, index) => `text-${index}`) }),
    });
    expect(embedBatch.status).toBe(200);
    const embedBatchBody = await embedBatch.json();
    expect(embedBatchBody.data).toHaveLength(11);
    expect(embedBatchBody.data.map((row: { index: number }) => row.index)).toEqual([...Array(11).keys()]);
    expect(seenBodies.filter(({ endpoint }) => endpoint === "/v1/embeddings").map(({ body }) => (body.input as string[]).length))
      .toEqual([1, 10, 1]);

    const embedB = await fetch(`${base}/v1/model-inference/domains/domain-b/v1/embeddings`, {
      method: "POST",
      headers: auth,
      body: JSON.stringify({ input: ["hello"] }),
    });
    expect(embedB.status).toBe(422);
    expect(await embedB.json()).toMatchObject({
      error: { code: "MODEL_NOT_CONFIGURED" },
    });

    // Every lease acquired carried strictly its domain's own credentials and was released
    expect(leased.map((entry) => [entry.name, entry.apiKey])).toEqual([
      ["chat-a", "sk-secret-domain-a"],
      ["chat-b", "sk-secret-domain-b"],
      ["chat-a-v2", "sk-secret-domain-a"],
      ["embed-a", "sk-secret-domain-a"],
      ["embed-a", "sk-secret-domain-a"],
    ]);
    expect(released).toEqual(leased.map((entry) => entry.leaseId));
  });

  it("streams SSE responses and normalizes upstream 401/403 to 502 while releasing leases", async () => {
    let callCount = 0;
    const { runtime, leased, released } = createFakeRuntime(
      { "domain-a": { chat: makeModel("domain-a", "chat-a", "chat") } },
      {
        rawCall: async () => {
          callCount += 1;
          if (callCount === 1) {
            const encoder = new TextEncoder();
            return new Response(
              new ReadableStream({
                start(controller) {
                  controller.enqueue(encoder.encode('data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'));
                  controller.enqueue(encoder.encode("data: [DONE]\n\n"));
                  controller.close();
                },
              }),
              { status: 200, headers: { "content-type": "text/event-stream" } },
            );
          }
          return new Response(JSON.stringify({ error: { message: "bad upstream key" } }), {
            status: 401,
            headers: { "content-type": "application/json" },
          });
        },
      },
    );
    const base = await listenApp(runtime);
    const auth = {
      authorization: "Bearer inference-secret-token",
      "content-type": "application/json",
    };

    const sseResp = await fetch(`${base}/v1/model-inference/domains/domain-a/v1/chat/completions`, {
      method: "POST",
      headers: auth,
      body: JSON.stringify({ stream: true, messages: [{ role: "user", content: "hi" }] }),
    });
    expect(sseResp.status).toBe(200);
    expect(sseResp.headers.get("content-type")).toContain("text/event-stream");
    const sseText = await sseResp.text();
    expect(sseText).toContain('"content":"hi"');
    expect(sseText).toContain("[DONE]");

    const upstreamAuthResp = await fetch(
      `${base}/v1/model-inference/domains/domain-a/v1/chat/completions`,
      {
        method: "POST",
        headers: auth,
        body: JSON.stringify({ messages: [{ role: "user", content: "hi" }] }),
      },
    );
    expect(upstreamAuthResp.status).toBe(502);
    expect(released).toEqual(leased.map((entry) => entry.leaseId));
  });
});
