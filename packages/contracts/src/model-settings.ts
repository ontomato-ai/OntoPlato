import { z } from "zod";
import modelProviderDefaults from "./model-provider-defaults.json";
import modelReasoningLevels from "./model-reasoning-levels.json";
import { runtimeHttpUrlSchema, runtimeJsonObjectSchema, type RuntimeJsonObject } from "./agent-runtime-values";
import { fieldIssue } from "./zod-field-rules";

export const SECRET_MASK_PREFIX = "******";
export function isMaskedSecret(value: string | null | undefined): boolean {
  return !!value && value.startsWith(SECRET_MASK_PREFIX);
}
export function maskModelKey(value: string): string {
  return value ? SECRET_MASK_PREFIX + (value.length > 8 ? value.slice(-4) : "") : value;
}

/** A connection's name is the key models reference it by; it never contains a slash. */
export const modelConnectionNameSchema = z.string().min(1).regex(/^[^/\s]+$/);
/** A model's public name: what callers name in requests, unique in the domain, and the only name stored elsewhere. */
export const modelNameSchema = z.string().trim().min(1);

/**
 * LiteLLM provider prefixes the platform offers. Each decides how LiteLLM reaches the upstream: its own native API, a
 * conversion from Chat (for upstreams that only speak Chat), or the Anthropic and Gemini APIs of migrated settings.
 */
export const modelProviderSchema = z.enum([
  "openai", "azure", "bigmodel", "volcengine", "deepseek", "dashscope", "moonshot",
  "custom_openai", "anthropic", "gemini",
]);
export type ModelProvider = z.output<typeof modelProviderSchema>;
export const modelTypeSchema = z.enum(["chat", "embedding", "rerank", "transcription"]);
export type ModelType = z.output<typeof modelTypeSchema>;

/** A chat model's context length when the connection's owner leaves it out; it is not the upstream's limit. */
export const DEFAULT_CHAT_CONTEXT_WINDOW = 262144;
/** What a model waits for its upstream when its owner configures no timeout. */
export const DEFAULT_MODEL_TIMEOUT_SECONDS = 300;
export const DEFAULT_MODEL_MAX_RETRIES = 2;

/** Providers whose gateway route supports text embeddings with a configured output dimension. */
export function supportsEmbeddings(provider: ModelProvider): boolean {
  return provider === "openai" || provider === "custom_openai" || provider === "azure"
    || provider === "dashscope" || provider === "gemini" || provider === "bigmodel";
}

/** Providers exposing the OpenAI-compatible audio transcription endpoint. */
export function supportsTranscription(provider: ModelProvider): boolean {
  return provider === "openai" || provider === "custom_openai";
}

/**
 * Default upstream API base URLs used when a provider connection leaves `apiBase` blank.
 * Providers absent from this map (`azure`, `custom_openai`) have no official default URL and require an explicit `apiBase`.
 */
export const PROVIDER_DEFAULT_API_BASES: Partial<Record<ModelProvider, string>> = modelProviderDefaults;

/** Default upstream API base URL for a provider when `apiBase` is left blank, or `undefined` if required. */
export function defaultApiBase(provider: ModelProvider): string | undefined {
  return PROVIDER_DEFAULT_API_BASES[provider];
}

/** Resolve the effective upstream API base URL for a connection, falling back to the provider's official default. */
export function resolveApiBase(provider: ModelProvider, apiBase?: string): string | undefined {
  const trimmed = apiBase?.trim();
  return trimmed ? trimmed : defaultApiBase(provider);
}

/** Azure and generic OpenAI-compatible connections have no default upstream URL. */
export function requiresApiBase(provider: ModelProvider): boolean {
  return defaultApiBase(provider) === undefined;
}

/** Configuration values are literals, never environment interpolation or commands. */
const literalValueSchema = z.string().refine(value =>
  !/^[!$]/.test(value.trimStart()) && !/\$(?:\{|[A-Za-z_])/.test(value),
{ message: "Environment interpolation and commands are not supported", ...fieldIssue("literalValueInvalid", "invalidFormat") });
export const modelApiKeyWriteSchema = literalValueSchema
  .refine(value => value.trim().length > 0, { message: "An API key is required", ...fieldIssue("apiKeyRequired", "required") })
  .refine(value => !value.trimStart().startsWith("enc:v1:"), { message: "Enter an API key, not ciphertext", ...fieldIssue("apiKeyCiphertext", "invalidFormat") });

/**
 * A named connection: everything that belongs to the upstream service, stored once and shared by its models. The key
 * never leaves the runtime in clear text and is written as a masked value on reads.
 */
const connectionFields = {
  provider: modelProviderSchema,
  apiBase: runtimeHttpUrlSchema.optional(),
};
export const modelConnectionWriteSchema = z.object({ ...connectionFields, apiKey: modelApiKeyWriteSchema }).strict()
  .superRefine((connection, ctx) => {
    if (requiresApiBase(connection.provider) && !connection.apiBase) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ["apiBase"],
        message: "An API base URL is required for this provider", ...fieldIssue("apiBaseRequired", "required"),
      });
    }
  });
export const modelConnectionSchema = z.object({
  ...connectionFields,
  apiKey: z.string().refine(isMaskedSecret, "Model reads must contain masked keys"),
}).strict();
export type ModelConnectionWrite = z.input<typeof modelConnectionWriteSchema>;
export type ModelConnection = z.output<typeof modelConnectionSchema>;

export const modelCapabilitySchema = z.enum(["vision", "reasoning", "toolUse"]);
type ConfiguredReasoningLevel = Exclude<keyof typeof modelReasoningLevels, "default">;
const configuredReasoningLevels = Object.keys(modelReasoningLevels).filter(level => level !== "default") as
  [ConfiguredReasoningLevel, ...ConfiguredReasoningLevel[]];
export const reasoningLevelSchema = z.enum(configuredReasoningLevels);
export const reasoningSelectionSchema = z.enum(["default", ...reasoningLevelSchema.options]);
export const modelOverridesSchema = z.object({
  capabilities: z.array(modelCapabilitySchema).optional(),
  reasoningWire: z.string().min(1).optional(),
  reasoningLevels: z.array(reasoningLevelSchema).optional(),
}).strict();
export type ReasoningSelection = z.output<typeof reasoningSelectionSchema>;
export type ModelOverrides = z.output<typeof modelOverridesSchema>;

export const modelDescriptionSchema = z.object({
  match: z.enum(["exact", "family", "unmatched"]),
  providerId: z.string().optional(),
  modelId: z.string().optional(),
  directoryCapabilities: z.array(modelCapabilitySchema),
  directoryReasoningLevels: z.array(reasoningLevelSchema).optional(),
  directoryWire: z.object({ ref: z.string().optional(), fields: z.array(z.string()) }).strict().optional(),
  capabilities: z.array(modelCapabilitySchema),
  levels: z.array(reasoningLevelSchema),
  endpoints: z.array(z.object({
    endpoint: z.string(), directoryLevels: z.array(reasoningLevelSchema), levels: z.array(reasoningLevelSchema),
  }).strict()),
  wireOptions: z.array(z.object({
    ref: z.string(), provider: z.string().optional(), endpoints: z.array(z.string()), fields: z.array(z.string()),
  }).strict()),
  wireError: z.string().optional(),
}).strict();
export type ModelDescription = z.output<typeof modelDescriptionSchema>;

/** Validate JSON at the boundary without rebuilding the administrator's object keys. */
export const additionalRequestParametersSchema = z.custom<RuntimeJsonObject>(
  value => runtimeJsonObjectSchema.safeParse(value).success, { message: "Expected a JSON object", ...fieldIssue("jsonObjectExpected", "invalidObject") },
).refine(value => !Object.prototype.hasOwnProperty.call(value, "stream"),
  { message: "stream is determined by the model response mode", ...fieldIssue("streamReserved", "invalidOption") });

const modelFields = {
  /** The connection this model calls through; the key is the connection it references. */
  connection: modelConnectionNameSchema,
  /** The upstream's own model name, sent after the provider prefix. */
  model: z.string().trim().min(1),
  contextWindow: z.number().int().positive().optional(),
  /** Unset sends no output limit, leaving the upstream's own default. */
  maxOutputTokens: z.number().int().positive().optional(),
  timeoutSeconds: z.number().int().positive().optional(),
  maxRetries: z.number().int().nonnegative().optional(),
  temperature: z.number().min(0).max(2).optional(),
  topP: z.number().min(0).max(1).optional(),
  extraHeaders: z.record(literalValueSchema).optional(),
  additionalRequestParameters: additionalRequestParametersSchema.optional(),
};
export const modelEntrySchema = z.discriminatedUnion("type", [
  z.object({
    ...modelFields,
    overrides: modelOverridesSchema.optional(),
    type: z.literal("chat"),
    /** How this chat model is called; omitted means streaming. */
    responseMode: z.enum(["stream", "complete"]).optional(),
  }).strict(),
  z.object({
    ...modelFields,
    type: z.literal("embedding"),
    dimensions: z.number().int().positive(),
    /** Whether the gateway sends dimensions upstream; omitted means true. */
    sendDimensions: z.boolean().optional(),
  }).strict(),
  z.object({ ...modelFields, type: z.literal("rerank") }).strict(),
  z.object({ ...modelFields, type: z.literal("transcription") }).strict(),
]);
export type ModelEntry = z.output<typeof modelEntrySchema>;
export type ModelEntryChat = Extract<ModelEntry, { type: "chat" }>;
export type ModelEntryEmbedding = Extract<ModelEntry, { type: "embedding" }>;
export type ModelEntryRerank = Extract<ModelEntry, { type: "rerank" }>;

export const modelDescriptionRequestSchema = z.object({
  target: z.object({ kind: z.enum(["connection", "model"]), name: modelNameSchema }).strict(),
  model: modelEntrySchema.optional(),
  preview: z.boolean().optional(),
}).strict();

export const modelDescriptionResponseSchema = z.object({
  description: modelDescriptionSchema.optional(),
  preview: z.array(z.object({
    endpoint: z.string(),
    selected: reasoningSelectionSchema.nullable(),
    actual: reasoningLevelSchema.nullable(),
    before: additionalRequestParametersSchema.optional(),
    after: additionalRequestParametersSchema.optional(),
    max_tokens: z.number().nullable().optional(),
    error: z.string().optional(),
  }).strict()),
}).strict();
export type ModelDescriptionResponse = z.output<typeof modelDescriptionResponseSchema>;

const defaults = {
  defaultReasoningLevel: reasoningSelectionSchema.optional(),
  defaultModel: modelNameSchema.nullable(),
  embeddingModel: modelNameSchema.nullable(),
  transcriptionModel: modelNameSchema.nullish(),
  knowledgeVisionModel: modelNameSchema.nullish(),
};

function checkModels(settings: {
  connections: Record<string, { provider: ModelProvider }>;
  models: Record<string, ModelEntry>;
  defaultModel: string | null;
  embeddingModel: string | null;
  transcriptionModel?: string | null;
  knowledgeVisionModel?: string | null;
}, ctx: z.RefinementCtx) {
  const rerankEntries = Object.entries(settings.models).filter(([, model]) => model.type === "rerank");
  if (rerankEntries.length > 1) {
    for (const [name] of rerankEntries.slice(1)) ctx.addIssue({ code: z.ZodIssueCode.custom,
      path: ["models", name, "type"], message: "Only one rerank model may be configured" });
  }
  for (const [name, model] of Object.entries(settings.models)) {
    const connection = settings.connections[model.connection];
    if (!connection) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["models", name, "connection"],
        message: "A model must reference a configured connection", ...fieldIssue("connectionMissing", "invalidOption") });
      continue;
    }
    if (model.type === "transcription" && !supportsTranscription(connection.provider))
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["models", name, "type"],
        message: "Transcription requires an OpenAI-compatible provider", ...fieldIssue("providerNoTranscription", "invalidOption") });
    if (model.type === "embedding" && !supportsEmbeddings(connection.provider))
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["models", name, "type"],
        message: "This provider serves no embeddings", ...fieldIssue("providerNoEmbeddings", "invalidOption") });
  }
  for (const [field, type, error] of [
    ["defaultModel", "chat", "modelReferenceChat"],
    ["embeddingModel", "embedding", "modelReferenceEmbedding"],
    ["transcriptionModel", "transcription", "modelReferenceTranscription"],
    ["knowledgeVisionModel", "chat", "modelReferenceVision"],
  ] as const) {
    const name = settings[field];
    if (name == null) continue;
    const model = settings.models[name];
    if (!model || model.type !== type)
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: [field],
        message: `Selection must reference a configured ${type} model`, ...fieldIssue(error, "invalidOption") });
  }
}

export const modelSettingsWriteSchema = z.object({
  connections: z.record(modelConnectionNameSchema, modelConnectionWriteSchema),
  models: z.record(modelNameSchema, modelEntrySchema),
  ...defaults,
}).strict().superRefine(checkModels);
export type ModelSettingsWrite = z.input<typeof modelSettingsWriteSchema>;
export const modelSettingsConfigurationSchema = z.object({
  connections: z.record(modelConnectionNameSchema, modelConnectionWriteSchema),
  models: z.record(modelNameSchema, modelEntrySchema),
  ...defaults,
}).strict();
export const modelSettingsSchema = z.object({
  connections: z.record(modelConnectionNameSchema, modelConnectionSchema),
  models: z.record(modelNameSchema, modelEntrySchema),
  descriptions: z.record(modelNameSchema, modelDescriptionSchema).optional(),
  providers: z.record(modelProviderSchema, z.object({
    supportsEmbeddings: z.boolean(),
    requiresApiBase: z.boolean(),
  }).strict()),
  defaultContextWindow: z.number().int().positive(),
  ...defaults,
}).strict();
export type ModelSettingsData = z.output<typeof modelSettingsSchema>;

export type ModelSettingsConfiguration = z.output<typeof modelSettingsConfigurationSchema>;

/** Null follows the domain chat default; an explicit missing reference never falls back. */
export const modelSelectionSchema = z.object({
  modelId: modelNameSchema.nullish().transform(value => value ?? null),
  reasoningLevel: reasoningSelectionSchema.optional(),
}).strict();
export type ModelSelection = z.output<typeof modelSelectionSchema>;

const optionFields = { name: modelNameSchema };
export const modelOptionSchema = z.discriminatedUnion("type", [
  z.object({ ...optionFields, type: z.literal("chat"), levels: z.array(reasoningSelectionSchema).optional(), vision: z.boolean() }).strict(),
  z.object({ ...optionFields, type: z.literal("embedding"), dimensions: z.number().int().positive() }).strict(),
  z.object({ ...optionFields, type: z.literal("rerank") }).strict(),
  z.object({ ...optionFields, type: z.literal("transcription") }).strict(),
]);
export type ModelOption = z.output<typeof modelOptionSchema>;
export const modelOptionsSchema = z.object({
  models: z.array(modelOptionSchema),
  ...defaults,
}).strict();
export type ModelOptions = z.output<typeof modelOptionsSchema>;

const chatModelSelectionInputSchema = z.object({
  modelId: modelNameSchema.nullable(),
  reasoningLevel: z.string().optional(),
}).strict();
export type ChatModelSelectionInput = z.output<typeof chatModelSelectionInputSchema>;
export const chatModelSelectionCheckRequestSchema = z.object({
  selections: z.array(chatModelSelectionInputSchema).min(1),
}).strict();
const chatModelSelectionCheckSchema = z.object({
  modelAllowed: z.boolean(),
  reasoningAllowed: z.boolean(),
}).strict();
export const chatModelSelectionCheckResponseSchema = z.object({
  results: z.array(chatModelSelectionCheckSchema).nonempty(),
}).strict();

/** The ontology host owns its agent catalog and selections, outside runtime model settings. */
export const ontologyAgentModelSchema = z.object({
  id: z.string().uuid(), kind: z.string().min(1), name: z.string().min(1), applicationId: z.string().nullable(), modelSelection: modelSelectionSchema,
}).strict();
export const ontologyAgentModelsSchema = z.object({ agents: z.array(ontologyAgentModelSchema) }).strict();
export const ontologyAgentModelWriteSchema = z.object({ modelSelection: modelSelectionSchema }).strict();
export type OntologyAgentModel = z.output<typeof ontologyAgentModelSchema>;
export type OntologyAgentModels = z.output<typeof ontologyAgentModelsSchema>;
export type OntologyAgentModelWrite = z.input<typeof ontologyAgentModelWriteSchema>;
