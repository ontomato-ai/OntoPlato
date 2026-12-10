import { z } from "zod";
import {
  DEFAULT_CHAT_CONTEXT_WINDOW,
  DEFAULT_MODEL_MAX_RETRIES,
  DEFAULT_MODEL_TIMEOUT_SECONDS,
  modelCapabilitySchema,
  modelDescriptionResponseSchema,
  modelConnectionNameSchema,
  reasoningLevelSchema,
  modelConnectionWriteSchema,
  modelEntrySchema,
  modelNameSchema,
  modelProviderSchema,
  modelSettingsSchema,
  modelSettingsWriteSchema,
  defaultApiBase,
  requiresApiBase,
  supportsEmbeddings,
  type ModelDescription,
  type ModelDescriptionResponse,
  type ModelConnection,
  type ModelConnectionWrite,
  type ModelEntry,
  type ModelProvider,
  type ReasoningSelection,
  type ModelSettingsData,
} from "@ontomato/contracts/model-settings";
import { runtimeJsonObjectSchema, type RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { FormFieldError, PanelFormOption } from "@ontomato/contracts/form-fields";
import { DATA_QUERY_GATEWAY } from "@ontomato/contracts/panel-client-requests";
import {
  panelFormValuesSchema,
  type PanelFormDescription,
  type PanelFormField,
  type PanelFormRequest,
} from "@ontomato/contracts/panel-projection";
import {
  MODEL_CONNECTION,
  MODEL_ENTRY,
  MODEL_USAGE,
  PAUSE_VECTOR_REBUILD,
  REBUILD_VECTORS,
} from "@ontomato/contracts/platform-object-types";
import { tForLocale } from "../../i18n";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import {
  affected,
  ownerEnvelopeSchema,
  ownerWriteFailure,
  type DataQueryOperationHost,
} from "../product-panels/data-query-operations";
import type { JavaPanelRead } from "../product-panels/java-panel-reads";
import { defaultReadRegistration, ownerFactsRegistration, ownerReadRegistration, readyPayload, type RegisteredDataReadContext, type RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import type {
  PanelImpactInspector,
  PanelOperationHost,
  PanelServerOperation,
  SinglePanelOperationOutcome,
} from "../product-panels/server-operations";

/*
 * Model forms render the facts supplied by the Java settings owner.
 * Vector actions continue to call their existing owner.
 */

const DOMAIN_KEY = "domain";
const REQUIRED_API_BASE_PLACEHOLDERS: Partial<Record<ModelProvider, string>> = {
  azure: "https://<resource>.openai.azure.com",
  custom_openai: "https://api.example.com/v1",
};

/** Per-provider UI labels and base URL placeholders sourced from `@ontomato/contracts/model-settings`. */
export const PROVIDER_SPECS: Record<ModelProvider, {
  labelKey: string;
  apiBasePlaceholder: string;
}> = Object.fromEntries(modelProviderSchema.options.map((provider) => [
  provider,
  {
    labelKey: `panels.modelSettings.providers.${provider}`,
    apiBasePlaceholder: defaultApiBase(provider) ?? REQUIRED_API_BASE_PLACEHOLDERS[provider] ?? "",
  },
])) as Record<ModelProvider, { labelKey: string; apiBasePlaceholder: string }>;

const vectorRebuildAvailabilitySchema = z.object({ canRebuild: z.boolean() });

const headerRowSchema = z.object({ name: z.string(), value: z.string() }).strict();
const connectionFormValuesSchema = z.object({
  name: z.string(),
  provider: modelProviderSchema,
  apiBase: z.string().optional(),
  apiKey: z.string(),
}).strict();
const connectionEditFormValuesSchema = connectionFormValuesSchema.partial({ apiKey: true });
type ConnectionFormValues = z.infer<typeof connectionFormValuesSchema>;

const DIRECTORY_WIRE = "@directory";
const directoryValueFields = ["capabilities", "reasoningWire", "reasoningLevels"] as const;
const directoryValuesSchema = z.object({
  capabilities: z.array(modelCapabilitySchema),
  reasoningWire: z.string(),
  reasoningLevels: z.array(reasoningLevelSchema),
}).strict();

const modelFormValuesSchema = z.object({
  name: z.string(),
  model: z.string(),
  type: z.enum(["chat", "embedding"]),
  responseMode: z.enum(["stream", "complete"]).nullable().optional(),
  contextWindow: z.number().nullable().optional(),
  maxOutputTokens: z.number().nullable().optional(),
  capabilities: z.array(modelCapabilitySchema).nullish(),
  reasoningWire: z.string().nullish(),
  reasoningLevels: z.array(reasoningLevelSchema).nullish(),
  extraHeaders: z.array(headerRowSchema).optional(),
  additionalRequestParameters: z.string().optional(),
  modelMatch: z.string().optional(),
  reasoningPreview: z.string().optional(),
  directoryValues: directoryValuesSchema.optional(),
  directoryOverrides: z.array(z.enum(directoryValueFields)).optional(),
  temperature: z.number().nullable().optional(),
  topP: z.number().nullable().optional(),
  dimensions: z.number().nullable().optional(),
  sendDimensions: z.boolean().nullable().optional(),
  timeoutSeconds: z.number().nullable().optional(),
  maxRetries: z.number().nullable().optional(),
}).strict();
type ModelFormValues = z.infer<typeof modelFormValuesSchema>;

const emptyInputSchema = z.object({}).strict();
const usageTargetSchema = z.object({
  kind: z.literal("object"),
  objectType: z.literal(MODEL_USAGE),
  primaryKey: z.literal(DOMAIN_KEY),
}).strict();

async function requestOwnerEnvelope(
  host: DataQueryOperationHost,
  path: string,
  body?: unknown,
  method?: "GET" | "POST" | "PUT",
) {
  const init = body === undefined
    ? { method: method ?? "GET" }
    : { method: method ?? "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const response = await host.request(`${DATA_QUERY_GATEWAY}${path}`, init);
  const envelope = ownerEnvelopeSchema.parse(await response.json());
  const { status } = response;
  if (status === 401 || status === 403) {
    const code = typeof envelope.code === "string" ? envelope.code : (status === 401 ? "UNAUTHENTICATED" : "FORBIDDEN");
    throw new HttpError(status, envelope.message ?? `Owner request failed: ${path}`, code);
  }
  return { status, envelope };
}

async function ownerData<T>(
  host: DataQueryOperationHost,
  path: string,
  schema: z.ZodType<T, z.ZodTypeDef, unknown>,
  body?: unknown,
): Promise<T> {
  const { status, envelope } = await requestOwnerEnvelope(host, path, body);
  if (!envelope.success) {
    const failure = ownerWriteFailure(envelope, "MODEL_SETTINGS_UNAVAILABLE", `Owner request failed: ${path}`);
    throw new HttpError(status >= 400 ? status : 422, failure.message, failure.code);
  }
  return schema.parse(envelope.data);
}

async function ownerWrite(
  host: DataQueryOperationHost,
  path: string,
  body: unknown,
  failureCode: string,
  fallbackMessage: string,
): Promise<{ ok: true; data: unknown } | { ok: false; outcome: Extract<SinglePanelOperationOutcome, { kind: "refusal" | "failure" }> }> {
  const { envelope } = await requestOwnerEnvelope(host, path, body);
  if (!envelope.success) return { ok: false, outcome: ownerWriteFailure(envelope, failureCode, fallbackMessage) };
  return { ok: true, data: envelope.data };
}

function mapZodIssues(
  issues: readonly z.ZodIssue[],
  fieldFor: (path: readonly (string | number)[]) => string | undefined = (path) => `/${path.join("/")}`,
  locale?: string,
): FormFieldError[] {
  return zodIssuesToFieldErrors(issues, { locale, fieldFor, issueMessages: "panels.modelSettings.errors" });
}

/** A format error on a field this panel explains in its own words. */
function withFormatMessage(errors: readonly FormFieldError[], field: string, key: string, locale?: string): FormFieldError[] {
  return errors.map((error) => error.field === field && error.code === "invalid_format"
    ? { ...error, message: tForLocale(locale, `panels.modelSettings.errors.${key}`) }
    : error);
}

function parseExtraHeaders(rawHeaders: unknown, locale?: string): {
  extraHeaders?: Record<string, string>;
  headerIndexByName: Map<string, number>;
  errors: FormFieldError[];
} {
  const headerIndexByName = new Map<string, number>();
  if (rawHeaders === undefined) return { headerIndexByName, errors: [] };
  const rows = z.array(headerRowSchema).safeParse(rawHeaders);
  if (!rows.success) {
    return {
      headerIndexByName,
      errors: mapZodIssues(rows.error.issues, (path) => `/extraHeaders${path.length ? `/${path.join("/")}` : ""}`, locale),
    };
  }
  const errors: FormFieldError[] = [];
  const extraHeaders: Record<string, string> = {};
  for (let i = 0; i < rows.data.length; i++) {
    const row = rows.data[i]!;
    const headerName = row.name.trim();
    if (!headerName) {
      if (row.value.trim()) {
        errors.push({ field: `/extraHeaders/${i}/name`, code: "required", message: tForLocale(locale, "panels.modelSettings.errors.headerNameRequired") });
      }
      continue;
    }
    if (headerIndexByName.has(headerName)) {
      errors.push({ field: `/extraHeaders/${i}/name`, code: "already_exists", message: tForLocale(locale, "panels.modelSettings.errors.headerDuplicate", { name: headerName }) });
      continue;
    }
    headerIndexByName.set(headerName, i);
    extraHeaders[headerName] = row.value;
  }
  return {
    ...(Object.keys(extraHeaders).length > 0 ? { extraHeaders } : {}),
    headerIndexByName,
    errors,
  };
}

function providerLabel(provider: ModelProvider, locale?: string): string {
  return tForLocale(locale, PROVIDER_SPECS[provider].labelKey);
}

function modelsForConnection(settings: ModelSettingsData, connectionName: string): [string, ModelEntry][] {
  return Object.entries(settings.models).filter(([, entry]) => entry.connection === connectionName);
}

function toConnectionFormValues(name: string, connection: ModelConnection): ConnectionFormValues {
  return {
    name,
    provider: connection.provider,
    apiBase: connection.apiBase ?? "",
    apiKey: "",
  };
}

function connectionDraftApiKey(value: unknown, saved: ModelConnection | undefined): unknown {
  return saved && (value === "" || value === undefined) ? saved.apiKey : value;
}

function parseConnectionDraft(
  raw: Record<string, unknown>,
  creating: boolean,
  existingName: string | null,
  settings: ModelSettingsData,
  locale?: string,
): {
  values: Record<string, unknown>;
  connectionName: string;
  connection?: ModelConnectionWrite;
  errors: FormFieldError[];
} {
  const values: Record<string, unknown> = creating ? raw : { ...raw, name: existingName! };
  const errors: FormFieldError[] = [];

  let connectionName = existingName ?? "";
  if (creating) {
    const parsedName = modelConnectionNameSchema.safeParse(values.name);
    if (!parsedName.success) {
      errors.push(...withFormatMessage(mapZodIssues(parsedName.error.issues, () => "/name", locale), "/name", "connectionNameFormat", locale));
    } else if (Object.hasOwn(settings.connections, parsedName.data)) {
      errors.push({
        field: "/name",
        code: "already_exists",
        message: tForLocale(locale, "panels.modelSettings.errors.connectionNameTaken", { name: parsedName.data }),
      });
    } else {
      connectionName = parsedName.data;
    }
  }

  const apiBase = values.apiBase === "" || values.apiBase === null || values.apiBase === undefined
    ? undefined
    : values.apiBase;
  const parsed = modelConnectionWriteSchema.safeParse({
    provider: values.provider,
    ...(apiBase !== undefined ? { apiBase } : {}),
    apiKey: connectionDraftApiKey(values.apiKey, existingName === null ? undefined : settings.connections[existingName]),
  });
  if (!parsed.success) {
    errors.push(...withFormatMessage(mapZodIssues(
      parsed.error.issues,
      (path) => (path.length > 0 ? `/${path.join("/")}` : "/apiKey"),
      locale,
    ), "/apiBase", "invalidUrl", locale));
  }

  if (!creating && existingName && parsed.success && !supportsEmbeddings(parsed.data.provider)) {
    const hasEmbedding = modelsForConnection(settings, existingName).some(([, entry]) => entry.type === "embedding");
    if (hasEmbedding) {
      errors.push({ field: "/provider", code: "invalid_option", message: tForLocale(locale, "panels.modelSettings.errors.providerNoEmbeddings") });
    }
  }

  return {
    values,
    connectionName,
    ...(errors.length === 0 && parsed.success ? { connection: parsed.data } : {}),
    errors,
  };
}

function buildConnectionForm(
  creating: boolean,
  existingName: string | null,
  settings: ModelSettingsData,
  inputs: Partial<Pick<PanelFormRequest, "values" | "changedField">>,
  locale?: string,
): PanelFormDescription {
  const baseValues: ConnectionFormValues = creating
    ? { name: "", provider: "openai", apiBase: "", apiKey: "" }
    : toConnectionFormValues(existingName!, settings.connections[existingName!]!);
  const merged = { ...baseValues, ...(inputs.values ?? {}) };
  const evaluated = parseConnectionDraft(merged, creating, existingName, settings, locale);
  const parsedProvider = modelProviderSchema.safeParse(evaluated.values.provider);
  const apiBaseRequired = parsedProvider.success ? requiresApiBase(parsedProvider.data) : false;
  const apiBasePlaceholder = parsedProvider.success ? PROVIDER_SPECS[parsedProvider.data].apiBasePlaceholder : undefined;
  const hasExistingEmbedding = !creating
    && existingName !== null
    && modelsForConnection(settings, existingName).some(([, entry]) => entry.type === "embedding");
  const embeddingProviderMismatch = hasExistingEmbedding
    && parsedProvider.success
    && !supportsEmbeddings(parsedProvider.data);
  const t = (key: string, params?: Record<string, unknown>) => tForLocale(locale, key, params);

  const fields: PanelFormField[] = [
    {
      path: "/name",
      label: t("panels.modelSettings.fields.connectionName"),
      help: t("panels.modelSettings.fields.connectionNameHelp"),
      required: true,
      readOnly: !creating,
      valueSchema: cachedZodToRuntimeJsonSchema(modelConnectionNameSchema),
      control: { kind: "text", placeholder: "openai-main" },
    },
    {
      path: "/provider",
      label: t("panels.modelSettings.fields.provider"),
      help: t("panels.modelSettings.fields.providerHelp"),
      ...(embeddingProviderMismatch
        ? { warning: t("panels.modelSettings.errors.providerNoEmbeddings") }
        : {}),
      required: true,
      readOnly: false,
      refreshOnChange: true,
      valueSchema: cachedZodToRuntimeJsonSchema(modelProviderSchema),
      control: {
        kind: "select",
        options: modelProviderSchema.options.map((value) => ({
          value,
          label: providerLabel(value, locale),
          description: null,
          disabled: false,
          disabledReason: null,
        })),
      },
    },
    {
      path: "/apiBase",
      label: t("panels.modelSettings.fields.apiBase"),
      help: apiBaseRequired
        ? t("panels.modelSettings.fields.apiBaseHelpRequired")
        : t("panels.modelSettings.fields.apiBaseHelpOptional"),
      required: apiBaseRequired,
      readOnly: false,
      fullWidth: true,
      valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
      control: { kind: "text", ...(apiBasePlaceholder ? { placeholder: apiBasePlaceholder } : {}) },
    },
    {
      path: "/apiKey",
      label: t("panels.modelSettings.fields.apiKey"),
      help: creating
        ? t("panels.modelSettings.fields.apiKeyHelpCreate")
        : t("panels.modelSettings.fields.apiKeyHelpEdit"),
      required: creating,
      readOnly: false,
      fullWidth: true,
      valueSchema: cachedZodToRuntimeJsonSchema(creating ? z.string().min(1) : z.string()),
      control: { kind: "text", secret: true, placeholder: "sk-..." },
    },

  ];

  const errors = inputs.values ? [...evaluated.errors] : [];
  return {
    values: evaluated.values as Record<string, RuntimeJsonValue>,
    fields,
    errors,
    save: {
      method: "POST",
      path: "/api/data-query/model-settings/save",
      bodySchema: cachedZodToRuntimeJsonSchema(creating ? connectionFormValuesSchema : connectionEditFormValuesSchema),
    },
  };
}

function toModelFormValues(name: string, entry: ModelEntry): ModelFormValues {
  return {
    name,
    model: entry.model,
    type: entry.type,
    responseMode: entry.type === "chat" ? entry.responseMode ?? "stream" : null,
    contextWindow: entry.contextWindow ?? null,
    maxOutputTokens: entry.maxOutputTokens ?? null,
    capabilities: entry.type === "chat" ? entry.overrides?.capabilities ?? null : null,
    reasoningWire: entry.type === "chat" ? entry.overrides?.reasoningWire ?? null : null,
    reasoningLevels: entry.type === "chat" ? entry.overrides?.reasoningLevels ?? null : null,
    extraHeaders: Object.entries(entry.extraHeaders ?? {}).map(([headerName, value]) => ({ name: headerName, value })),
    additionalRequestParameters: entry.additionalRequestParameters ? JSON.stringify(entry.additionalRequestParameters, null, 2) : "",
    temperature: entry.temperature ?? null,
    topP: entry.topP ?? null,
    dimensions: entry.type === "embedding" ? entry.dimensions : null,
    sendDimensions: entry.type === "embedding" ? entry.sendDimensions !== false : true,
    timeoutSeconds: entry.timeoutSeconds ?? null,
    maxRetries: entry.maxRetries ?? null,
  };
}

function directoryValues(description: ModelDescription | undefined): z.infer<typeof directoryValuesSchema> {
  return {
    capabilities: description?.directoryCapabilities ?? [],
    reasoningWire: description?.directoryWire?.ref ?? DIRECTORY_WIRE,
    reasoningLevels: description?.directoryReasoningLevels ?? [],
  };
}

function sameDirectoryValue(value: unknown, baseline: unknown): boolean {
  if (Array.isArray(value) && Array.isArray(baseline))
    return value.length === baseline.length && baseline.every(item => value.includes(item));
  return value === baseline;
}

function normalizeDraftDirectoryValues(raw: Record<string, unknown>, changedField?: string | null): Record<string, unknown> {
  const previous = directoryValuesSchema.optional().parse(raw.directoryValues);
  if (!previous) return raw;
  const priorOverrides = z.array(z.enum(directoryValueFields)).optional().parse(raw.directoryOverrides);
  return { ...raw, ...Object.fromEntries(directoryValueFields
    .filter(field => sameDirectoryValue(raw[field], previous[field])
      && (changedField === `/${field}` || !priorOverrides?.includes(field)))
    .map(field => [field, null])) };
}

function parseModelEntryDraft(raw: Record<string, unknown>, connectionName: string, locale?: string) {
  const defined = (value: unknown) => value !== null && value !== undefined;
  const errors: FormFieldError[] = [];
  const headers = parseExtraHeaders(raw.extraHeaders, locale);
  errors.push(...headers.errors);
  let additionalRequestParameters: RuntimeJsonValue | undefined;
  const requestParameters = z.string().optional().safeParse(raw.additionalRequestParameters);
  if (!requestParameters.success) {
    errors.push(...mapZodIssues(requestParameters.error.issues, () => "/additionalRequestParameters", locale));
  } else if (requestParameters.data?.trim()) {
    try {
      additionalRequestParameters = JSON.parse(requestParameters.data);
    } catch {
      errors.push({
        field: "/additionalRequestParameters",
        code: "invalid_format",
        message: tForLocale(locale, "validation.field.invalidJson"),
      });
    }
  }
  const overrides = {
    ...(defined(raw.capabilities) && { capabilities: raw.capabilities }),
    ...(defined(raw.reasoningWire) && raw.reasoningWire !== DIRECTORY_WIRE && { reasoningWire: raw.reasoningWire }),
    ...(defined(raw.reasoningLevels) && { reasoningLevels: raw.reasoningLevels }),
  };
  const common = {
    connection: connectionName,
    model: raw.model,
    ...(headers.extraHeaders && { extraHeaders: headers.extraHeaders }),
    ...(additionalRequestParameters !== undefined && { additionalRequestParameters }),
    ...(defined(raw.timeoutSeconds) ? { timeoutSeconds: raw.timeoutSeconds } : {}),
    ...(defined(raw.maxRetries) ? { maxRetries: raw.maxRetries } : {}),
  };
  const candidate = raw.type === "embedding"
    ? {
      ...common,
      type: raw.type,
      dimensions: raw.dimensions === null ? undefined : raw.dimensions,
      ...(defined(raw.sendDimensions) ? { sendDimensions: raw.sendDimensions } : {}),
    }
    : {
      ...common,
      type: raw.type,
      ...(defined(raw.responseMode) ? { responseMode: raw.responseMode } : {}),
      ...(defined(raw.contextWindow) ? { contextWindow: raw.contextWindow } : {}),
      ...(defined(raw.maxOutputTokens) ? { maxOutputTokens: raw.maxOutputTokens } : {}),
      ...(Object.keys(overrides).length && { overrides }),
      ...(defined(raw.temperature) ? { temperature: raw.temperature } : {}),
      ...(defined(raw.topP) ? { topP: raw.topP } : {}),
    };

  const parsedEntry = modelEntrySchema.safeParse(candidate);
  if (!parsedEntry.success) {
    errors.push(...mapZodIssues(parsedEntry.error.issues, (path) => {
      const [first, second] = path;
      if (first === "extraHeaders" && typeof second === "string")
        return `/extraHeaders/${headers.headerIndexByName.get(second)}/value`;
      if (first === "overrides") return `/${second}`;
      return `/${path.length ? path.join("/") : "type"}`;
    }, locale));
  }

  return { parsedEntry, errors };
}

function parseModelDraft(
  raw: Record<string, unknown>,
  connectionName: string,
  existingModelName: string | null,
  settings: ModelSettingsData,
  locale?: string,
): {
  values: Record<string, unknown>;
  modelName: string;
  entry?: ModelEntry;
  errors: FormFieldError[];
} {
  const errors: FormFieldError[] = [];
  const parsedName = modelNameSchema.safeParse(raw.name);
  let modelName = "";
  if (!parsedName.success) {
    errors.push(...mapZodIssues(parsedName.error.issues, () => "/name", locale));
  } else if (parsedName.data !== existingModelName && Object.hasOwn(settings.models, parsedName.data)) {
    errors.push({
      field: "/name",
      code: "already_exists",
      message: tForLocale(locale, "panels.modelSettings.errors.modelNameTaken", { name: parsedName.data }),
    });
  } else {
    modelName = parsedName.data;
  }

  const { parsedEntry, errors: entryErrors } = parseModelEntryDraft(raw, connectionName, locale);
  errors.push(...entryErrors);

  if (parsedEntry.success && modelName) {
    const check = modelSettingsWriteSchema.safeParse({
      connections: settings.connections,
      models: { [modelName]: parsedEntry.data },
      defaultModel: null,
      embeddingModel: null,
    });
    if (!check.success) {
      errors.push(...mapZodIssues(check.error.issues, (path) => (
        path[0] === "models" && path[1] === modelName && path.length > 2 ? `/${path.slice(2).join("/")}` : undefined
      ), locale));
    }
  }

  return {
    values: raw,
    modelName,
    ...(errors.length === 0 && parsedEntry.success ? { entry: parsedEntry.data } : {}),
    errors,
  };
}

const MODEL_CAPABILITY_ICONS = { vision: "◉", reasoning: "✦", toolUse: "⚒" } as const;

function buildModelForm(
  connectionName: string,
  existingModelName: string | null,
  settings: ModelSettingsData,
  inputs: { values?: PanelFormRequest["values"]; changedField?: string | null },
  locale?: string,
  described?: ModelDescriptionResponse,
): PanelFormDescription {
  const connection = settings.connections[connectionName];
  if (!connection) throw new HttpError(404, `Connection '${connectionName}' not found`, "NOT_FOUND");
  const creating = existingModelName === null;
  const baseValues: ModelFormValues = creating
    ? {
      name: "",
      model: "",
      type: "chat",
      responseMode: "stream",
      contextWindow: null,
      maxOutputTokens: null,
      capabilities: null,
      reasoningWire: null,
      reasoningLevels: null,
      extraHeaders: [],
      additionalRequestParameters: "",
      temperature: null,
      topP: null,
      dimensions: null,
      sendDimensions: true,
      timeoutSeconds: null,
      maxRetries: null,
    }
    : toModelFormValues(existingModelName, settings.models[existingModelName]!);

  const merged = { ...baseValues, ...normalizeDraftDirectoryValues(inputs.values ?? {}, inputs.changedField) };
  const evaluated = parseModelDraft(merged, connectionName, existingModelName, settings, locale);
  const embeddingAllowed = supportsEmbeddings(connection.provider);
  const isEmbedding = evaluated.values.type === "embedding";
  const t = (key: string, params?: Record<string, unknown>) => tForLocale(locale, key, params);

  const directory = described?.description ?? (existingModelName !== null ? settings.descriptions?.[existingModelName] : undefined);
  const baseline = directoryValues(directory);
  const draftValues = evaluated.values as PanelFormDescription["values"];
  const current = {
    capabilities: draftValues.capabilities ?? baseline.capabilities,
    reasoningWire: draftValues.reasoningWire ?? baseline.reasoningWire,
    reasoningLevels: draftValues.reasoningLevels ?? baseline.reasoningLevels,
  };
  const overridden = directoryValueFields.filter(field => draftValues[field] != null && draftValues[field] !== DIRECTORY_WIRE);
  const followDirectory = t("panels.modelSettings.followDirectory");
  const directoryHelp = (field: typeof directoryValueFields[number], values: string) =>
    overridden.includes(field) ? t("panels.modelSettings.directoryBaseline", { values }) : followDirectory;
  const directoryProvider = modelProviderSchema.safeParse(directory?.providerId);
  const directoryWireLabel = directory?.directoryWire?.fields.length
    ? [
      directoryProvider.success ? providerLabel(directoryProvider.data, locale) : directory?.providerId,
      directory.directoryWire.fields.join(", "),
    ].filter(Boolean).join(" · ")
    : followDirectory;
  const options = (values: readonly string[], label: (value: string) => string): PanelFormOption[] =>
    values.map(value => ({ value, label: label(value), description: null, disabled: false, disabledReason: null }));
  const reasoningOptions = options(reasoningLevelSchema.options, value => t(`panels.modelSettings.reasoning.${value}`));
  const showReasoning = !isEmbedding && directory?.capabilities.includes("reasoning");
  const previewText = described?.preview.map(row => [
    `${row.endpoint} · ${row.selected ? t(`panels.modelSettings.reasoning.${row.selected}`) : "—"} → ${row.actual ? t(`panels.modelSettings.reasoning.${row.actual}`) : "—"}`,
    ...(row.max_tokens != null ? [t("panels.modelSettings.preview.limit", { n: row.max_tokens })] : []),
    row.error ?? (Object.keys(row.before ?? {}).length || Object.keys(row.after ?? {}).length
      ? JSON.stringify({ before: row.before, after: row.after }, null, 2)
      : t("panels.modelSettings.preview.omit")),
  ].join("\n")).join("\n\n") ?? "";
  const fields: PanelFormField[] = [
    {
      path: "/type",
      label: t("panels.modelSettings.fields.modelType"),
      required: true,
      readOnly: false,
      refreshOnChange: true,
      fullWidth: true,
      valueSchema: cachedZodToRuntimeJsonSchema(z.enum(["chat", "embedding"])),
      control: {
        kind: "select",
        presentation: "radio",
        options: [
          { value: "chat", label: t("panels.modelSettings.types.chat"), description: null, disabled: false, disabledReason: null },
          {
            value: "embedding",
            label: t("panels.modelSettings.types.embedding"),
            description: null,
            disabled: !embeddingAllowed,
            disabledReason: embeddingAllowed ? null : t("panels.modelSettings.errors.providerNoEmbeddings"),
          },
        ],
      },
    },
    {
      path: "/name",
      label: t("panels.modelSettings.fields.modelName"),
      help: t("panels.modelSettings.fields.modelNameHelp"),
      required: true,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(modelNameSchema),
      control: { kind: "text", placeholder: "gpt-4o" },
    },
    {
      path: "/model",
      refreshOnChange: true,
      label: t("panels.modelSettings.fields.upstreamModel"),
      help: t("panels.modelSettings.fields.upstreamModelHelp"),
      required: true,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(z.string().trim().min(1)),
      control: { kind: "text", placeholder: "gpt-4o" },
    },
    {
      path: "/modelMatch",
      ...(!showReasoning && directory?.wireError && { warning: directory.wireError }),
      label: t("panels.modelSettings.fields.modelMatch"),
      readOnly: true,
      required: false,
      fullWidth: true,
      valueSchema: { type: "string" },
      control: { kind: "text" },
    },
    ...(!isEmbedding ? [{
      path: "/capabilities",
      label: t("panels.modelSettings.fields.capabilities"),
      help: directoryHelp("capabilities", baseline.capabilities.map(value =>
        `${MODEL_CAPABILITY_ICONS[value]} ${t(`panels.modelSettings.capability.${value}`)}`).join(", ") || "—"),
      readOnly: false,
      required: false,
      fullWidth: true,
      section: "capabilities",
      refreshOnChange: true,
      valueSchema: cachedZodToRuntimeJsonSchema(z.array(modelCapabilitySchema).nullable()),
      control: {
        kind: "select" as const, multiple: true, collapseTags: false,
        placeholder: overridden.includes("capabilities") ? "—" : followDirectory,
        options: modelCapabilitySchema.options.map(value => ({
          value, label: `${MODEL_CAPABILITY_ICONS[value]} ${t(`panels.modelSettings.capability.${value}`)}`,
          description: t(`panels.modelSettings.capability.${value}.help`), disabled: false, disabledReason: null,
        })),
      },
    }] : []),
    ...(isEmbedding
      ? [{
        path: "/dimensions",
        label: t("panels.modelSettings.fields.dimensions"),
        help: t("panels.modelSettings.fields.dimensionsHelp"),
        section: "parameters",
          required: true,
        readOnly: false,
        fullWidth: true,
        valueSchema: cachedZodToRuntimeJsonSchema(z.number().int().positive()),
        control: { kind: "number" as const, presentation: "stepper" as const, min: 1, precision: 0 },
      }, {
        path: "/sendDimensions",
        label: t("panels.modelSettings.fields.sendDimensions"),
        help: t("panels.modelSettings.fields.sendDimensionsHelp"),
        section: "parameters",
        required: false,
        readOnly: false,
        fullWidth: true,
        valueSchema: cachedZodToRuntimeJsonSchema(z.boolean()),
        control: { kind: "switch" as const },
      }]
      : [
        {
          path: "/responseMode",
          label: t("panels.modelSettings.fields.responseMode"),
          help: t("panels.modelSettings.fields.responseModeHelp"),
          section: "parameters",
          required: false,
          readOnly: false,
          fullWidth: true,
          valueSchema: cachedZodToRuntimeJsonSchema(z.enum(["stream", "complete"])),
          control: {
            kind: "select" as const,
            options: ["stream", "complete"].map(value => ({
              value, label: t(`panels.modelSettings.responseMode.${value}`),
              description: null, disabled: false, disabledReason: null,
            })),
          },
        },
        {
          path: "/contextWindow",
          label: t("panels.modelSettings.fields.contextWindow"),
          help: t("panels.modelSettings.fields.contextWindowHelp", { defaultWindow: DEFAULT_CHAT_CONTEXT_WINDOW.toLocaleString() }),
          section: "parameters",
      required: false,
          readOnly: false,
          valueSchema: cachedZodToRuntimeJsonSchema(z.number().int().positive().nullable()),
          control: { kind: "number" as const, presentation: "stepper" as const, placeholder: String(DEFAULT_CHAT_CONTEXT_WINDOW), min: 1, precision: 0 },
        },
        {
          path: "/maxOutputTokens",
          refreshOnChange: true,
          label: t("panels.modelSettings.fields.maxOutputTokens"),
          help: t("panels.modelSettings.fields.maxOutputTokensHelp"),
          section: "parameters",
      required: false,
          readOnly: false,
          valueSchema: cachedZodToRuntimeJsonSchema(z.number().int().positive().nullable()),
          control: { kind: "number" as const, presentation: "stepper" as const, placeholder: t("panels.modelSettings.upstreamDefault"), min: 1, precision: 0 },
        },
        {
          path: "/temperature",
          label: t("panels.modelSettings.fields.temperature"),
          help: t("panels.modelSettings.fields.temperatureHelp"),
          section: "parameters",
      required: false,
          readOnly: false,
          valueSchema: cachedZodToRuntimeJsonSchema(z.number().min(0).max(2).nullable()),
          control: { kind: "number" as const, presentation: "stepper" as const, placeholder: t("panels.modelSettings.upstreamDefault"), min: 0, max: 2, step: 0.1 },
        },
        {
          path: "/topP",
          label: t("panels.modelSettings.fields.topP"),
          help: t("panels.modelSettings.fields.topPHelp"),
          section: "parameters",
      required: false,
          readOnly: false,
          valueSchema: cachedZodToRuntimeJsonSchema(z.number().min(0).max(1).nullable()),
          control: { kind: "number" as const, presentation: "stepper" as const, placeholder: t("panels.modelSettings.upstreamDefault"), min: 0, max: 1, step: 0.1 },
        },
      ]),
    {
      path: "/timeoutSeconds",
      label: t("panels.modelSettings.fields.timeoutSeconds"),
      help: t("panels.modelSettings.fields.timeoutSecondsHelp", { seconds: DEFAULT_MODEL_TIMEOUT_SECONDS }),
      section: "parameters",
      required: false,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(z.number().int().positive().nullable()),
      control: { kind: "number", presentation: "stepper", placeholder: String(DEFAULT_MODEL_TIMEOUT_SECONDS), min: 1, step: 10, precision: 0 },
    },
    {
      path: "/maxRetries",
      label: t("panels.modelSettings.fields.maxRetries"),
      help: t("panels.modelSettings.fields.maxRetriesHelp", { count: DEFAULT_MODEL_MAX_RETRIES }),
      section: "parameters",
      required: false,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(z.number().int().nonnegative().nullable()),
      control: { kind: "number", presentation: "stepper", placeholder: String(DEFAULT_MODEL_MAX_RETRIES), min: 0, precision: 0 },
    },
    ...(showReasoning ? [{
      path: "/reasoningWire",
      label: t("panels.modelSettings.fields.reasoningWire"),
      warning: directory?.wireError,
      help: directoryHelp("reasoningWire", directoryWireLabel),
      required: false,
      readOnly: false,
      fullWidth: true,
      section: "reasoning",
      refreshOnChange: true,
      valueSchema: cachedZodToRuntimeJsonSchema(z.string().nullable()),
      control: {
        kind: "select" as const, filterable: true,
        options: [
          { value: baseline.reasoningWire, label: directoryWireLabel, description: null, disabled: false, disabledReason: null },
          ...(directory?.wireOptions.filter(wire => wire.ref !== baseline.reasoningWire).map(wire => ({
            value: wire.ref, label: [wire.provider, wire.endpoints.join(", "), wire.fields.join(", ")].filter(Boolean).join(" · "),
            description: wire.fields.join(", "), disabled: false, disabledReason: null,
          })) ?? []),
        ],
      },
    }, {
      path: "/reasoningLevels",
      label: t("panels.modelSettings.fields.reasoningLevels"),
      help: directoryHelp("reasoningLevels", baseline.reasoningLevels.map(value =>
        t(`panels.modelSettings.reasoning.${value}`)).join(", ") || "—"),
      required: false,
      readOnly: false,
      fullWidth: true,
      section: "reasoning",
      refreshOnChange: true,
      valueSchema: cachedZodToRuntimeJsonSchema(z.array(reasoningLevelSchema).nullable()),
      control: {
        kind: "select" as const, multiple: true, collapseTags: false, options: reasoningOptions,
        placeholder: overridden.includes("reasoningLevels") ? "—" : followDirectory,
      },
    }, {
      path: "/reasoningPreview",
      label: t("panels.modelSettings.fields.reasoningPreview"),
      required: false,
      readOnly: true,
      fullWidth: true,
      section: "reasoning",
      valueSchema: { type: "string" } as const,
      control: { kind: "code" as const, language: "text" as const },
    }] : []),
    {
      path: "/extraHeaders",
      label: t("panels.modelSettings.fields.extraHeaders"),
      help: t("panels.modelSettings.fields.modelExtraHeadersHelp"),
      required: false,
      readOnly: false,
      fullWidth: true,
      section: "request",
      valueSchema: cachedZodToRuntimeJsonSchema(z.array(headerRowSchema)),
      control: {
        kind: "object-array",
        presentation: "inline",
        addLabel: t("panels.modelSettings.fields.addHeader"),
        itemFields: [
          {
            path: "/name",
            label: t("panels.modelSettings.fields.headerName"),
            required: true,
            readOnly: false,
            valueSchema: cachedZodToRuntimeJsonSchema(z.string().min(1)),
            control: { kind: "text", placeholder: "X-Custom-Header" },
          },
          {
            path: "/value",
            label: t("panels.modelSettings.fields.headerValue"),
            required: false,
            readOnly: false,
            valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
            control: { kind: "text", placeholder: "value" },
          },
        ],
      },
    },
    {
      path: "/additionalRequestParameters",
      label: t("panels.modelSettings.fields.additionalRequestParameters"),
      help: t("panels.modelSettings.fields.additionalRequestParametersHelp"),
      required: false,
      readOnly: false,
      fullWidth: true,
      section: "request",
      refreshOnChange: true,
      valueSchema: { type: "string" },
      control: { kind: "code", language: "json" },
    },
  ];

  const errors = inputs.values ? [...evaluated.errors] : [];
  return {
    values: {
      ...draftValues,
      ...(!isEmbedding && { ...current, directoryValues: baseline, directoryOverrides: overridden }),
      modelMatch: directory ? [t(`panels.modelSettings.match.${directory.match}`), directory.providerId, directory.modelId]
        .filter(Boolean).join(" · ") : "",
      reasoningPreview: previewText,
    },
    sections: [
      ...(!isEmbedding ? [{ key: "capabilities", title: t("panels.modelSettings.tabs.capabilities") }] : []),
      { key: "parameters", title: t("panels.modelSettings.tabs.parameters") },
      ...(showReasoning ? [{ key: "reasoning", title: t("panels.modelSettings.tabs.reasoning") }] : []),
      { key: "request", title: t("panels.modelSettings.tabs.request") },
    ],
    fields,
    errors,
    save: {
      method: "POST",
      path: "/api/data-query/model-settings/save",
      bodySchema: cachedZodToRuntimeJsonSchema(modelFormValuesSchema),
    },
  };
}

type ModelSettingsReadParams = Partial<Pick<PanelFormRequest, "values" | "changedField">> & { primaryKey: string };

function presentModelConnectionForms(locale?: string) {
  return {
    form(settings: ModelSettingsData, inputs: ModelSettingsReadParams): PanelFormDescription {
      const { primaryKey } = inputs;
      if (!settings.connections[primaryKey]) throw new HttpError(404, `Connection '${primaryKey}' not found`, "NOT_FOUND");
      return buildConnectionForm(false, primaryKey, settings, inputs, locale);
    },

    createForm(settings: ModelSettingsData, inputs: Partial<Pick<PanelFormRequest, "values" | "changedField">>): PanelFormDescription {
      return buildConnectionForm(true, null, settings, inputs, locale);
    },
  };
}

function modelSettingsFormInputs(params: Record<string, unknown>): Partial<Pick<PanelFormRequest, "values" | "changedField">> {
  const values = panelFormValuesSchema.optional().parse(params.values);
  const changedField = z.string().nullish().parse(params.changedField);
  return { values, changedField: changedField ?? null };
}

function prepareModelSettingsRead(
  { typeId, method, primaryKey }: { typeId: string; method: string; primaryKey?: string },
  params: Record<string, unknown>,
  locale?: string,
) {
  type Presenter = (settings: ModelSettingsData, inputs: ModelSettingsReadParams) => unknown;
  const presenters: Record<string, Presenter> | undefined = typeId === MODEL_CONNECTION ? presentModelConnectionForms(locale) : undefined;
  if (!presenters || !Object.hasOwn(presenters, method)) return;
  const render = presenters[method];
  const form = method === "form" || method === "createForm";
  const inputs = form ? modelSettingsFormInputs(params) : {};
  return {
    // The owner reads domain settings. Draft form values are used only for presentation in Node.
    call: { type: MODEL_CONNECTION, name: "settings", parameters: {} } satisfies NonNullable<JavaPanelRead["call"]>,
    present: (payload: unknown) => render(modelSettingsSchema.parse(payload), { primaryKey: primaryKey!, ...inputs }),
  };
}

const rebuildVectorsImpact: PanelImpactInspector = {
  handlerRef: `${REBUILD_VECTORS}.inspect-impact`,
  async inspect(host) {
    const availability = await ownerData(host, "/businessConfig/vectorRebuildStatus", vectorRebuildAvailabilitySchema);
    if (!availability.canRebuild) return null;
    return {
      summary: tForLocale(host.locale, "panels.modelSettings.impact.rebuildVectors"),
      objects: [{ target: { objectType: MODEL_USAGE, primaryKey: DOMAIN_KEY }, label: tForLocale(host.locale, "panels.modelSettings.usageTitle") }],
      total: 1,
    };
  },
};

export const modelSettingsServerOperations: readonly PanelServerOperation[] = [
  {
    handlerRef: REBUILD_VECTORS,
    labelKey: "panels.modelSettings.operations.rebuildVectors",
    kind: "action",
    effect: "write",
    batch: false,
    binding: { kind: "PlatformOperation", id: REBUILD_VECTORS },
    targetType: MODEL_USAGE,
    targetSchema: usageTargetSchema,
    inputSchema: emptyInputSchema,
    resultSchema: emptyInputSchema,
    targetInput: "usage",
    targetLabel: async (host) => tForLocale(host.locale, "panels.modelSettings.usageTitle"),
    inspectImpact: rebuildVectorsImpact,
    async execute(host: PanelOperationHost): Promise<SinglePanelOperationOutcome> {
      const result = await ownerWrite(host, "/businessConfig/rebuildVectors", {}, "VECTOR_REBUILD_FAILED", "Unable to start vector rebuild");
      if (!result.ok) return result.outcome;
      return { kind: "success", data: {}, affected: affected(MODEL_USAGE, DOMAIN_KEY, [MODEL_USAGE]) };
    },
  },
  {
    handlerRef: PAUSE_VECTOR_REBUILD,
    labelKey: "panels.modelSettings.operations.pauseVectorRebuild",
    kind: "action",
    effect: "write",
    batch: false,
    binding: { kind: "PlatformOperation", id: PAUSE_VECTOR_REBUILD },
    targetType: MODEL_USAGE,
    targetSchema: usageTargetSchema,
    inputSchema: emptyInputSchema,
    resultSchema: emptyInputSchema,
    targetInput: "usage",
    targetLabel: async (host) => tForLocale(host.locale, "panels.modelSettings.usageTitle"),
    async execute(host: PanelOperationHost): Promise<SinglePanelOperationOutcome> {
      const result = await ownerWrite(host, "/businessConfig/pauseVectorRebuild", {}, "VECTOR_REBUILD_PAUSE_FAILED", "Unable to pause vector rebuild");
      if (!result.ok) return result.outcome;
      return { kind: "success", data: {}, affected: affected(MODEL_USAGE, DOMAIN_KEY, [MODEL_USAGE]) };
    },
  },
];

function prepareRegisteredModelSettingsRead(context: RegisteredDataReadContext) {
  return prepareModelSettingsRead(context.selection, context.params, context.credentials.locale);
}

function prepareModelFormFacts(context: RegisteredDataReadContext, creating: boolean) {
  const name = context.selection.primaryKey!;
  const target = { kind: creating ? "connection" : "model", name };
  const inputs = modelSettingsFormInputs(context.params);
  const values = inputs.values;
  const changedField = z.string().nullish().parse(context.params.changedField);
  const locale = context.credentials.locale;
  const draft = values && parseModelEntryDraft(normalizeDraftDirectoryValues(values, changedField), creating ? name : "draft", locale);
  const parameters = draft?.parsedEntry.success && draft.errors.length === 0
    ? { target, model: draft.parsedEntry.data, preview: true }
    : (!creating && !values ? { target, preview: true } : undefined);
  return {
    facts: [
      { call: { type: MODEL_CONNECTION, name: "settings", parameters: {} } },
      ...(parameters ? [{ call: { type: MODEL_CONNECTION, name: "describe",
        parameters: runtimeJsonObjectSchema.parse(parameters) } }] : []),
    ],
    present(_viewer: unknown, results: readonly Parameters<typeof readyPayload>[0][]) {
      const settings = modelSettingsSchema.parse(readyPayload(results[0]!).payload);
      const model = creating ? undefined : settings.models[name];
      if (!creating && !model) throw new HttpError(404, `Model '${name}' not found`, "NOT_FOUND");
      const preview = parameters ? modelDescriptionResponseSchema.parse(readyPayload(results[1]!).payload) : undefined;
      return buildModelForm(creating ? name : model!.connection, creating ? null : name, settings, { ...inputs, changedField }, locale, preview);
    },
  };
}

export const modelSettingsDataReadRegistrations: RegisteredDataReadRegistration[] = [
  ownerFactsRegistration(MODEL_CONNECTION, "createModelForm", context => prepareModelFormFacts(context, true)),
  ownerFactsRegistration(MODEL_ENTRY, "form", context => prepareModelFormFacts(context, false)),
  ...(["form", "createForm"] as const).map(method =>
    ownerReadRegistration(MODEL_CONNECTION, method, prepareRegisteredModelSettingsRead)),
  defaultReadRegistration(MODEL_USAGE, "form", undefined, context => { modelSettingsFormInputs(context.params); }),
];
