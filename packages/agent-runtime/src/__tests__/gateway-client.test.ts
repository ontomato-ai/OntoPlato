import { afterAll, beforeAll, expect, it } from "vitest";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import {
  defaultApiBase,
  modelConnectionWriteSchema,
  modelProviderSchema,
  PROVIDER_DEFAULT_API_BASES,
  requiresApiBase,
} from "@ontomato/contracts/model-settings";
import { ModelGatewayClient } from "../gateway-client";
import { litellmEntry, resolvedModel } from "../model";

/** What the runtime sends a lease, and what the data plane answers it with. */
let leased: unknown;
let revoked: string[] = [];
let embeddings: unknown;
let reranks: unknown;
let discovery: unknown;
let base = "";
const read = async (req: IncomingMessage) => {
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(Buffer.from(chunk));
  return chunks.length ? JSON.parse(Buffer.concat(chunks).toString()) : null;
};
const json = (res: ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { "content-type": "application/json" });
  res.end(JSON.stringify(body));
};
const server = createServer(async (req, res) => {
  const body = await read(req);
  if (req.url === "/leases" && req.method === "POST") {
    leased = body;
    return json(res, 200, { id: "lease-1", token: "lease-token" });
  }
  if (req.url === "/leases/lease-1" && req.method === "DELETE") {
    if (req.headers.authorization) return json(res, 401, { error: { message: "The control plane takes no lease token" } });
    revoked.push("lease-1");
    res.writeHead(204);
    return res.end();
  }
  if (req.url === "/discover") {
    if (body?.connection?.apiKey === "bad-key") {
      return json(res, 502, {
        error: {
          code: "MODEL_PROVIDER_AUTH_REJECTED",
          message: "Model provider rejected authentication. Check the API key, API base URL, and model access in model settings.",
        },
      });
    }
    return json(res, 200, { models: [{ id: "qwen-chat" }, { id: "qwen-embed" }] });
  }
  if (body?.model === "provider-auth-rejected") {
    return json(res, 502, {
      error: {
        code: "MODEL_PROVIDER_AUTH_REJECTED",
        message: "Model provider rejected authentication. Check the API key, API base URL, and model access in model settings.",
      },
    });
  }
  if (body?.model === "invalid-key") return json(res, 401, { error: { message: "Incorrect API key provided" } });
  if (body?.model === "forbidden-model") return json(res, 403, { error: { message: "Access denied" } });
  if (req.url === "/v1/embeddings") {
    embeddings = body;
    const input = Array.isArray(body?.input) ? body.input : [body?.input];
    const data = input.length === 2
      ? [{ index: 1, embedding: [3, 4] }, { index: 0, embedding: [1, 2] }]
      : input.map((_: unknown, index: number) => ({ index, embedding: [index, index + 1] }));
    return json(res, 200, { data });
  }
  if (req.url === "/v1/rerank") {
    reranks = body;
    return json(res, 200, { results: [{ index: 1, relevance_score: 0.92 }, { index: 0, relevance_score: 0.12 }] });
  }
  if (req.url === "/v1/chat/completions") {
    const finish_reason = body.model === "limited" ? "length" : "stop";
    return json(res, 200, { choices: [{ finish_reason, message: { content: "ok" } }] });
  }
  json(res, 404, { error: { message: "no such route" } });
});
beforeAll(async () => {
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  base = `http://127.0.0.1:${(server.address() as { port: number }).port}`;
});
afterAll(async () => {
  server.closeAllConnections();
  await new Promise<void>(resolve => server.close(() => resolve()));
});
const client = () => new ModelGatewayClient(base, base);
const connection = { provider: "custom_openai" as const, apiBase: "https://gateway.example/v1", apiKey: "upstream-key" };
const chat = (name = "qwen-chat") => resolvedModel(name, "qwen",
  { ...connection, apiKey: "******-key" }, { connection: "qwen", model: "qwen-max", type: "chat",
  contextWindow: 32000, maxOutputTokens: 2048, timeoutSeconds: 90, maxRetries: 1, temperature: 0.2, topP: 0.9,
  overrides: { capabilities: ["vision", "reasoning"] },
  extraHeaders: { "X-Deployment": "fixture" }, additionalRequestParameters: { stop: ["stop", null] } });

it("hands the gateway one LiteLLM entry per model with the connection's resolved key", async () => {
  const model = chat();
  const lease = await client().lease({ [model.name]: litellmEntry(model) });
  expect(lease).toEqual({ id: "lease-1", token: "lease-token", url: base });
  expect(leased).toEqual({ models: { "qwen-chat": {
    litellm_params: { model: "custom_openai/qwen-max", api_base: "https://gateway.example/v1",
      api_key: "******-key", extra_headers: { "X-Deployment": "fixture" }, timeout: 90, max_retries: 1,
      temperature: 0.2, top_p: 0.9 },
    model_info: { mode: "chat", max_input_tokens: 32000, max_output_tokens: 2048,
      supports_vision: true, supports_reasoning: true, additional_request_parameters: { stop: ["stop", null] },
      reasoning_plan: { "openai-chat-completions": { kind: "omit" } } },
  } } });
  await client().release(lease);
  expect(revoked).toEqual(["lease-1"]);
});

it("leaves out the output limit a model does not set, and carries an embedding model's dimensions", () => {
  const unlimited = resolvedModel("chat", "qwen", { ...connection, apiKey: "k" },
    { connection: "qwen", model: "qwen-max", type: "chat" });
  expect(litellmEntry(unlimited).model_info).not.toHaveProperty("max_output_tokens");
  const embedding = resolvedModel("embed", "qwen", { ...connection, apiKey: "k" },
    { connection: "qwen", model: "qwen-embed", type: "embedding", dimensions: 1024 });
  expect(litellmEntry(embedding).model_info).toEqual({ mode: "embedding", dimensions: 1024 });
  const reranker = resolvedModel("reranker", "qwen", { ...connection, apiKey: "k" },
    { connection: "qwen", model: "qwen3-rerank", type: "rerank" });
  expect(litellmEntry(reranker).model_info).toEqual({ mode: "rerank" });
});

it("tests a draft with one call and orders the batch's vectors by the input's own indexes", async () => {
  const model = chat();
  expect(await client().chat({ id: "l", token: "t", url: base }, model.name, "draft probe", "correlation", new AbortController().signal))
    .toEqual({ type: "chat", content: "ok" });
  const vectors = await client().embeddings({ id: "l", token: "t", url: base }, "qwen-embed", ["first", "second"], 2,
    new AbortController().signal);
  expect(vectors).toEqual({ modelId: "qwen-embed", dimensions: 2, vectors: [[1, 2], [3, 4]] });
  expect(embeddings).toEqual({ model: "qwen-embed", input: ["first", "second"] });
  await expect(client().embeddings({ id: "l", token: "t", url: base }, "qwen-embed", ["first", "second"], 3,
    new AbortController().signal)).rejects.toMatchObject({ code: "MODEL_EMBEDDING_FAILED" });
});

it("splits embedding batches at the MaaS limit and restores the original order", async () => {
  const texts = Array.from({ length: 11 }, (_, index) => `text-${index}`);
  const vectors = await client().embeddings({ id: "l", token: "t", url: base }, "qwen-embed", texts, 2,
    new AbortController().signal);
  expect(vectors.vectors).toEqual([...texts.slice(0, 10).map((_, index) => [index, index + 1]), [0, 1]]);
  expect(embeddings).toEqual({ model: "qwen-embed", input: ["text-10"] });
});

it("sends rerank candidates to the dedicated route and returns scores in relevance order", async () => {
  const result = await client().rerank({ id: "l", token: "t", url: base }, "qwen3-rerank", "value",
    ["irrelevant", "relevant"], new AbortController().signal);
  expect(result).toEqual({ order: [1, 0], relevance: { "0": 0.12, "1": 0.92 } });
  expect(reranks).toEqual({ model: "qwen3-rerank", query: "value", documents: ["irrelevant", "relevant"] });
});

it("lists a connection's models through the gateway", async () => {
  discovery = await client().discover({ connectionName: "qwen", connection: { ...connection, apiKey: "upstream-key" } },
    new AbortController().signal);
  expect(discovery).toEqual({ models: [{ id: "qwen-chat" }, { id: "qwen-embed" }] });
});

it.each(["invalid-key", "forbidden-model"])("never forwards gateway 401/403 status as platform auth errors for %s", async (model) => {
  const gateway = client();
  const lease = { id: "l", token: "t", url: base };
  const { signal } = new AbortController();
  await expect(gateway.embeddings(lease, model, ["draft probe"], 2, signal, "MODEL_TEST_FAILED"))
    .rejects.toMatchObject({ status: 502, code: "MODEL_TEST_FAILED" });
  await expect(gateway.chat(lease, model, "draft probe", "correlation", signal))
    .rejects.toMatchObject({ status: 502, code: "MODEL_TEST_FAILED" });
  await expect(gateway.chatMessages(lease, model, [{ role: "user", content: "qa" }], "correlation", signal))
    .rejects.toMatchObject({ status: 502, code: "MODEL_CHAT_FAILED" });
  await expect(gateway.embeddings(lease, model, ["doc"], 2, signal))
    .rejects.toMatchObject({ status: 502, code: "MODEL_EMBEDDING_FAILED" });
});

it("preserves MODEL_PROVIDER_AUTH_REJECTED for chat/embedding/discover while keeping MODEL_TEST_FAILED on tests", async () => {
  const gateway = client();
  const lease = { id: "l", token: "t", url: base };
  const { signal } = new AbortController();
  const expectedMessage = expect.stringContaining("model settings");
  await expect(gateway.chatMessages(lease, "provider-auth-rejected", [{ role: "user", content: "qa" }], "correlation", signal))
    .rejects.toMatchObject({ status: 502, code: "MODEL_PROVIDER_AUTH_REJECTED", message: expectedMessage });
  await expect(gateway.embeddings(lease, "provider-auth-rejected", ["doc"], 2, signal))
    .rejects.toMatchObject({ status: 502, code: "MODEL_PROVIDER_AUTH_REJECTED", message: expectedMessage });
  await expect(gateway.discover({ connectionName: "qwen", connection: { ...connection, apiKey: "bad-key" } }, signal))
    .rejects.toMatchObject({ status: 502, code: "MODEL_PROVIDER_AUTH_REJECTED", message: expectedMessage });
  await expect(gateway.chat(lease, "provider-auth-rejected", "draft probe", "correlation", signal))
    .rejects.toMatchObject({ status: 502, code: "MODEL_TEST_FAILED", message: expectedMessage });
});

it("resolves blank apiBase from the single-source provider defaults without making default providers required", () => {
  for (const provider of modelProviderSchema.options) {
    const defaultUrl = defaultApiBase(provider);
    if (provider === "azure" || provider === "custom_openai") {
      expect(defaultUrl).toBeUndefined();
      expect(requiresApiBase(provider)).toBe(true);
      expect(modelConnectionWriteSchema.safeParse({ provider, apiKey: "sk-test" }).success).toBe(false);
    } else {
      expect(defaultUrl).toBe(PROVIDER_DEFAULT_API_BASES[provider]);
      expect(requiresApiBase(provider)).toBe(false);
      expect(modelConnectionWriteSchema.safeParse({ provider, apiKey: "sk-test" }).success).toBe(true);
      const model = resolvedModel("m", provider, { provider, apiKey: "sk-test" },
        { connection: provider, model: "test-model", type: "chat" });
      expect(model.apiBase).toBe(defaultUrl);
      expect(litellmEntry(model).litellm_params.api_base).toBe(defaultUrl);
    }
  }
  expect(defaultApiBase("moonshot")).toBe("https://api.moonshot.cn/v1");
  const overridden = resolvedModel("m", "moonshot",
    { provider: "moonshot", apiBase: "https://api.moonshot.ai/v1", apiKey: "sk-test" },
    { connection: "moonshot", model: "kimi-k2", type: "chat" });
  expect(litellmEntry(overridden).litellm_params.api_base).toBe("https://api.moonshot.ai/v1");
});

it("rejects a completion at the output length limit", async () => {
  await expect(client().chatMessages({ id: "l", token: "t", url: base }, "limited",
    [{ role: "user", content: "whole package" }], "correlation", new AbortController().signal))
    .rejects.toMatchObject({ code: "MODEL_OUTPUT_TOO_LONG" });
});
