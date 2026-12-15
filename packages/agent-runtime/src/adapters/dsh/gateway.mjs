import { randomUUID } from "node:crypto";
import { DeepSeekAdapter, DeepSeekFileStore, resolveAdapterOptions } from "@deepseek-ai/dsh-llm-deepseek";

const bridgeId = randomUUID();

class InlineImages extends DeepSeekFileStore {
  async ensureUploaded() {
    // The leased Messages endpoint provides inline images only. The native
    // adapter projects these attachments to inline blocks when Files is unavailable.
    throw new Error("The platform gateway accepts inline images");
  }
}

export function registerGateway(ctx, model, token) {
  const connection = resolveAdapterOptions({
    baseURL: model.baseUrl,
    models: [{
      id: model.model,
      contextWindow: model.contextWindow,
      maxTokens: model.maxOutputTokens ?? undefined,
      inputModalities: ["text", "image"],
    }],
    defaultContextWindow: model.contextWindow,
    maxTokens: model.maxOutputTokens ?? undefined,
  });
  ctx.llm.registerAdapter(["ontoplato"], new DeepSeekAdapter({
    options: () => connection,
    resolveUserId: () => bridgeId,
    resolveAuth: async () => ({ headers: { authorization: `Bearer ${token}` } }),
    resolveAttachments: () => ctx.attachments,
    resolveFiles: () => new InlineImages(),
    prepareExtensions: async () => ({ fields: {}, accept: async () => {} }),
  }));
}
