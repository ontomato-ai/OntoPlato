import { Agent } from "undici";
import { z } from "zod";
import { modelDescriptionResponseSchema } from "@ontomato/contracts/model-settings";
import { runtimeEmbeddingsResponseSchema, type RuntimeEmbeddingsResponse } from "@ontomato/contracts/runtime-embeddings";
import type { RuntimeModelDiscoveryRequest, RuntimeModelDiscoveryResponse } from "@ontomato/contracts/runtime-model-test";
import { RuntimeError } from "./errors";
import type { LitellmEntry, ModelLease } from "./model";

const gatewayDispatcher = new Agent({ headersTimeout: 0, bodyTimeout: 0 });

/** MaaS accepts at most ten embedding inputs in one request. */
export const EMBEDDING_MAX_BATCH_SIZE = 10;

/**
 * The runtime's side of the model gateway. Every model call of a domain goes through it: a lease names the models the
 * caller may use and holds their resolved parameters, and the gateway answers OpenAI's Chat, Responses and Embeddings
 * APIs plus Anthropic's Messages API with them. Nothing here retries or times out — the gateway does both from each
 * model's own settings.
 */
export class ModelGatewayClient {
  constructor(private readonly controlUrl: string, private readonly dataUrl: string) {}

  /** One lease for one caller; it is revoked when the caller is done, cancelled calls included. */
  async lease(models: Record<string, LitellmEntry>): Promise<ModelLease> {
    const body = await this.reply(await fetch(`${this.controlUrl}/leases`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ models }),
    }), "MODEL_GATEWAY_FAILED") as { id: string; token: string };
    return { id: body.id, token: body.token, url: this.dataUrl };
  }

  async replace(lease: ModelLease, models: Record<string, LitellmEntry>): Promise<void> {
    const response = await fetch(`${this.controlUrl}/leases/${lease.id}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ models }),
    });
    if (!response.ok) await this.reply(response, "MODEL_GATEWAY_FAILED");
  }

  async preview(entry: LitellmEntry, api: "chat" | "responses" | "embeddings", signal: AbortSignal) {
    const response = await fetch(`${this.controlUrl}/preview`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ entry, api }),
      signal,
    });
    return modelDescriptionResponseSchema.shape.preview.element.omit({ endpoint: true })
      .parse(await this.reply(response, "MODEL_PREVIEW_FAILED"));
  }

  async release(lease: ModelLease): Promise<void> {
    const response = await fetch(`${this.controlUrl}/leases/${lease.id}`, { method: "DELETE" });
    if (!response.ok) throw new RuntimeError(502, "MODEL_GATEWAY_FAILED", `Model gateway returned HTTP ${response.status}`);
  }

  /** One minimal Chat call; the answer is the model's reply text. */
  async chat(lease: ModelLease, model: string, prompt: string, correlationId: string, signal: AbortSignal) {
    return this.chatMessages(lease, model, [{ role: "user", content: prompt }], correlationId, signal, "MODEL_TEST_FAILED");
  }

  /** One direct Chat completion without tools or session overhead. */
  async chatMessages(
    lease: ModelLease,
    model: string,
    messages: Array<{ role: "system" | "user" | "assistant"; content: string | (
      { type: "text"; text: string } | { type: "image_url"; image_url: { url: string } }
    )[] }>,
    correlationId: string,
    signal: AbortSignal,
    code = "MODEL_CHAT_FAILED",
  ) {
    const body = await this.reply(await this.call(lease, "/v1/chat/completions",
      { model, messages }, correlationId, signal), code) as {
      choices?: { finish_reason?: string; message?: { content?: string | null } }[];
    };
    if (body.choices?.some(choice => choice.finish_reason === "length"))
      throw new RuntimeError(422, "MODEL_OUTPUT_TOO_LONG", "Model output reached its length limit");
    return { type: "chat" as const, content: body.choices?.map(choice => choice.message?.content ?? "").join("\n") ?? "" };
  }

  async embeddings(lease: ModelLease, model: string, texts: string[], dimensions: number,
    signal: AbortSignal, code = "MODEL_EMBEDDING_FAILED"): Promise<RuntimeEmbeddingsResponse> {
    const rows: { index?: number; embedding?: number[] }[] = [];
    for (let offset = 0; offset < texts.length; offset += EMBEDDING_MAX_BATCH_SIZE) {
      const batch = texts.slice(offset, offset + EMBEDDING_MAX_BATCH_SIZE);
      const body = await this.reply(await this.call(lease, "/v1/embeddings", { model, input: batch }, "", signal), code) as {
        data?: { index?: number; embedding?: number[] }[];
      };
      rows.push(...(body.data ?? []).map(row => ({ ...row, index: row.index === undefined ? undefined : row.index + offset })));
    }
    const orderedRows = [...rows].sort((a, b) => a.index! - b.index!);
    if (orderedRows.length !== texts.length || orderedRows.some((row, index) => row.index !== index))
      throw new RuntimeError(502, code, "Embedding response does not match the input batch");
    if (orderedRows.some(row => row.embedding?.length !== dimensions))
      throw new RuntimeError(502, code, "Embedding dimensions do not match the configuration");
    return runtimeEmbeddingsResponseSchema.parse({ modelId: model, dimensions, vectors: orderedRows.map(row => row.embedding) });
  }

  async rerank(lease: ModelLease, model: string, query: string, documents: string[], signal: AbortSignal,
    code = "MODEL_RERANK_FAILED"): Promise<{ order: number[]; relevance: Record<string, number> }> {
    const body = await this.reply(await this.call(lease, "/v1/rerank", { model, query, documents }, "", signal), code) as {
      results?: { index?: number; relevance_score?: number }[];
    };
    if (!Array.isArray(body.results) || body.results.some(row => !Number.isInteger(row.index)
      || row.index! < 0 || row.index! >= documents.length || !Number.isFinite(row.relevance_score)
      || row.relevance_score! < 0 || row.relevance_score! > 1)
      || new Set(body.results.map(row => row.index)).size !== body.results.length)
      throw new RuntimeError(502, code, "Rerank response does not match the input candidates");
    const ranked = [...body.results].sort((a, b) => (b.relevance_score ?? 0) - (a.relevance_score ?? 0));
    return { order: ranked.map(row => row.index!), relevance: Object.fromEntries(ranked.map(row => [row.index!, row.relevance_score ?? 0])) };
  }

  /** Transcribe one bounded WAV chunk using a transcription-only lease. */
  async transcribe(lease: ModelLease, model: string, wav: string, correlationId: string, signal: AbortSignal,
    code = "MODEL_TRANSCRIPTION_FAILED") {
    const reply = await this.reply(await this.call(lease, "/v1/audio/transcriptions", { model, wav }, correlationId, signal), code);
    return z.object({ text: z.string().max(16_000) }).parse(reply);
  }

  /** The connection's own model list, for the administrator to pick from. */
  async discover(draft: RuntimeModelDiscoveryRequest, signal: AbortSignal): Promise<RuntimeModelDiscoveryResponse> {
    return await this.reply(await fetch(`${this.controlUrl}/discover`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ connection: draft.connection }),
      signal,
    }), "MODEL_DISCOVERY_FAILED") as RuntimeModelDiscoveryResponse;
  }

  /** Forward an OpenAI-compatible chat/embeddings request to the leased gateway data plane as-is (streaming or JSON). */
  rawCall(
    lease: ModelLease,
    path: "/v1/chat/completions" | "/v1/embeddings",
    body: unknown,
    correlationId: string,
    signal: AbortSignal,
  ): Promise<Response> {
    return this.call(lease, path, body, correlationId, signal);
  }

  private call(lease: ModelLease, path: string, body: unknown, correlationId: string, signal: AbortSignal) {
    return fetch(`${lease.url}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${lease.token}`, "X-Correlation-Id": correlationId },
      body: JSON.stringify(body),
      signal,
      dispatcher: gatewayDispatcher,
    } as NonNullable<Parameters<typeof fetch>[1]> & { dispatcher: Agent });
  }

  /**
   * Decode gateway responses. Upstream provider auth rejections are normalized by the model gateway
   * to HTTP 502 (`MODEL_PROVIDER_AUTH_REJECTED`); never forward any gateway 401/403 status as
   * platform authentication or authorization failure.
   */
  private async reply(response: Response, code: string): Promise<unknown> {
    if (response.ok) return await response.json();
    const body = await response.json().catch(() => null) as { error?: { code?: string; message?: string } } | null;
    const status = response.status === 401 || response.status === 403 ? 502 : response.status;
    const errorCode = body?.error?.code === "MODEL_PROVIDER_AUTH_REJECTED" && code !== "MODEL_TEST_FAILED"
      ? "MODEL_PROVIDER_AUTH_REJECTED"
      : code;
    throw new RuntimeError(status, errorCode, body?.error?.message ?? `Model gateway returned HTTP ${response.status}`);
  }
}
