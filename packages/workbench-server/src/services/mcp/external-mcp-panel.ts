import { z } from "zod";
import {
  MCP_HEADER_MASK,
  mcpServiceWriteSchema,
  type McpServiceView,
  type McpServiceWrite,
} from "@ontomato/contracts/agent-runtime-mcp";
import { runtimeIdSchema, type RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import type { FormFieldError } from "@ontomato/contracts/form-fields";
import type { PanelReadOperationResult } from "@ontomato/contracts/panel-operations";
import {
  panelFormSaveInputSchema,
  type PanelFormDescription,
  type PanelFormField,
  type PanelFormRequest,
  type PanelOption,
  type PanelRecord,
} from "@ontomato/contracts/panel-projection";
import { CREATE_EXTERNAL_MCP_SERVICE, EXTERNAL_MCP_SERVICE } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import { assertManagement } from "../../identity/management";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import { tForLocale } from "../../i18n";
import { RuntimeClient } from "../../infrastructure/agent-runtime/client";
import { HttpError, toErrorMessage } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import type { AssistantOwner } from "../assistant/store";
import type { VisibleAgentMcpUsage } from "../product-panels/agent-definition-directory";
import { localReadRegistration, type RegisteredDataReadContext, type RegisteredDataReadRegistration, type RegisteredLocalDataRead } from "../product-panels/registered-data-read";
import { operationTextFor, type DeclaredOperation, type OperationOwner, type OwnerOperationCalls } from "../product-panels/owner-operation";
import type { PanelOperationHost, PanelRecordTarget } from "../product-panels/server-operations";
import catalog from "../../../../agent-runtime/src/mcp-operation-catalog.json" with { type: "json" };
import { mcpToolToPanelRecord } from "./panel-reads";

type FormInputs = Pick<PanelFormRequest, "values" | "changedField">;

interface HeaderDraftRow {
  name: string;
  value: string;
  storedName?: string;
}

const operationText = operationTextFor(catalog.locales);
const saveInputSchema = panelFormSaveInputSchema.omit({ revision: true }).strict();

const headerRowSchema = z.object({
  name: z.string(),
  value: z.string(),
  storedName: z.string().optional(),
});

const externalMcpFormValuesSchema = z.object({
  name: z.string().trim().min(1).max(100),
  url: z.string().trim().min(1),
  headers: z.array(headerRowSchema).optional(),
});

function createRuntime(owner: AssistantOwner) {
  return new RuntimeClient(owner.domainId, undefined, owner.userId);
}

function toServiceRecord(
  service: McpServiceView,
  usage: VisibleAgentMcpUsage,
  locale?: string,
): PanelRecord {
  const text = (key: string) => tForLocale(locale, `panels.externalMcp.${key}`);
  const headerKeys = Object.keys(service.headers);
  const headerNames = headerKeys.join(", ");
  const usedNames = usage.byServiceId.get(service.id) ?? [];

  return {
    primaryKey: service.id,
    className: EXTERNAL_MCP_SERVICE,
    label: service.name,
    subtitle: service.url,
    fields: {
      name: service.name,
      url: service.url,
      headerNames,
      headerCount: String(headerKeys.length),
      ...(usage.hasVisibleAgents && {
        usedBy: usedNames.length > 0 ? usedNames.join(", ") : text("unused"),
      }),
    },
    fieldLabels: {
      name: text("fields.name"),
      url: text("fields.url"),
      headerNames: text("fields.headers"),
      headerCount: text("fields.headerCount"),
      ...(usage.hasVisibleAgents && {
        usedBy: text("fields.usedBy"),
      }),
    },
  };
}

function toInitialFormValues(service: McpServiceView | null): {
  name: string;
  url: string;
  headers: HeaderDraftRow[];
} {
  if (!service) {
    return { name: "", url: "", headers: [] };
  }
  return {
    name: service.name,
    url: service.url,
    // Never return stored secret values or mask literals as input values.
    headers: Object.keys(service.headers).map((name) => ({
      name,
      value: "",
      storedName: name,
    })),
  };
}

function normalizeHeaderRows(raw: unknown): HeaderDraftRow[] {
  if (!Array.isArray(raw)) return [];
  return raw.map((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) {
      return { name: "", value: "" };
    }
    const row = item as Record<string, unknown>;
    const name = typeof row.name === "string" ? row.name : "";
    const value = typeof row.value === "string" ? row.value : "";
    const storedName = typeof row.storedName === "string" && row.storedName.trim()
      ? row.storedName.trim()
      : undefined;
    return storedName ? { name, value, storedName } : { name, value };
  });
}

function parseExternalMcpDraft(
  raw: Record<string, unknown>,
  creating: boolean,
  existingService: McpServiceView | null,
  locale?: string,
): {
  values: { name: string; url: string; headers: HeaderDraftRow[] };
  payload?: McpServiceWrite;
  errors: FormFieldError[];
} {
  const t = (key: string) => operationText(locale, `panels.externalMcp.errors.${key}`);
  const name = typeof raw.name === "string" ? raw.name : "";
  const url = typeof raw.url === "string" ? raw.url : "";
  const headers = normalizeHeaderRows(raw.headers);
  const values = { name, url, headers };
  const errors: FormFieldError[] = [];

  const trimmedName = name.trim();
  const trimmedUrl = url.trim();
  if (!trimmedName) {
    errors.push({ field: "/name", code: "required", message: t("nameRequired") });
  }

  if (!trimmedUrl) {
    errors.push({ field: "/url", code: "required", message: t("urlRequired") });
  } else {
    try {
      const parsed = new URL(trimmedUrl);
      if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
        errors.push({ field: "/url", code: "invalid_format", message: t("invalidUrl") });
      }
    } catch {
      errors.push({ field: "/url", code: "invalid_format", message: t("invalidUrl") });
    }
  }

  const existingHeaderKeys = new Set(
    Object.keys(existingService?.headers ?? {}).map((key) => key.toLowerCase()),
  );
  const headersPayload: Record<string, string | null> = {};
  const seenNames = new Set<string>();

  for (let i = 0; i < headers.length; i += 1) {
    const row = headers[i]!;
    const key = row.name.trim();
    const val = row.value;
    const stored = row.storedName?.toLowerCase();
    if (!key && !val) continue;

    if (!key) {
      errors.push({ field: `/headers/${i}/name`, code: "invalid_format", message: t("invalidHeaders") });
      continue;
    }

    const lowered = key.toLowerCase();
    if (seenNames.has(lowered)) {
      errors.push({ field: `/headers/${i}/name`, code: "already_exists", message: t("invalidHeaders") });
      continue;
    }

    if (val === MCP_HEADER_MASK) {
      errors.push({ field: `/headers/${i}/value`, code: "invalid_format", message: t("invalidHeaders") });
      continue;
    }

    // Validate HTTP header name/value syntax before forwarding to runtime.
    try {
      new Headers({ [key]: val });
    } catch {
      errors.push({ field: `/headers/${i}/name`, code: "invalid_format", message: t("invalidHeaders") });
      continue;
    }

    if (stored && !val) {
      // A stored header keeps its secret value when left blank; renaming requires entering a new value.
      if (stored !== lowered || !existingHeaderKeys.has(stored)) {
        errors.push({ field: `/headers/${i}/name`, code: "invalid_format", message: t("invalidHeaders") });
        continue;
      }
      seenNames.add(lowered);
      headersPayload[key] = null;
      continue;
    }

    if (!creating && !val && existingHeaderKeys.has(lowered)) {
      seenNames.add(lowered);
      headersPayload[key] = null;
      continue;
    }

    seenNames.add(lowered);
    headersPayload[key] = val;
  }

  if (errors.length > 0) {
    return { values, errors };
  }

  const checked = mcpServiceWriteSchema.safeParse({
    name: trimmedName,
    url: trimmedUrl,
    headers: headersPayload,
  });
  if (!checked.success) {
    errors.push(...zodIssuesToFieldErrors(checked.error.issues, { locale }));
    return { values, errors };
  }

  return { values, payload: checked.data, errors: [] };
}

function buildFormDescription(
  creating: boolean,
  existingService: McpServiceView | null,
  inputs: FormInputs,
  locale?: string,
): PanelFormDescription {
  const t = (key: string) => tForLocale(locale, `panels.externalMcp.${key}`);
  const base = toInitialFormValues(existingService);
  const raw = inputs.values ? { ...base, ...inputs.values } : base;
  const evaluated = parseExternalMcpDraft(raw, creating, existingService, locale);

  const fields: PanelFormField[] = [
    {
      path: "/name",
      label: t("fields.name"),
      required: true,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(z.string().trim().min(1).max(100)),
      control: { kind: "text", placeholder: t("fields.namePlaceholder") },
    },
    {
      path: "/url",
      label: t("fields.url"),
      help: t("fields.urlHelp"),
      required: true,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(z.string().trim().min(1)),
      control: { kind: "text", placeholder: "https://example.com/mcp" },
    },
    {
      path: "/headers",
      label: t("fields.headers"),
      help: t("fields.headersHelp"),
      required: false,
      readOnly: false,
      valueSchema: cachedZodToRuntimeJsonSchema(z.array(headerRowSchema)),
      control: {
        kind: "object-array",
        presentation: "inline",
        reorderable: false,
        addLabel: t("fields.addHeader"),
        defaultItem: { name: "", value: "" },
        itemFields: [
          {
            path: "/name",
            label: t("fields.headerName"),
            required: true,
            readOnly: false,
            valueSchema: cachedZodToRuntimeJsonSchema(z.string().min(1)),
            control: { kind: "text", placeholder: "Authorization" },
          },
          {
            path: "/value",
            label: t("fields.headerValue"),
            required: false,
            readOnly: false,
            valueSchema: cachedZodToRuntimeJsonSchema(z.string()),
            control: {
              kind: "text",
              secret: true,
              placeholder: creating
                ? t("fields.headerValuePlaceholder")
                : t("fields.headerValueKeepPlaceholder"),
            },
          },
          {
            path: "/storedName",
            label: t("fields.headerName"),
            required: false,
            readOnly: true,
            valueSchema: cachedZodToRuntimeJsonSchema(z.string().optional()),
            control: { kind: "hidden" },
          },
        ],
      },
    },
  ];

  return {
    values: evaluated.values as unknown as Record<string, RuntimeJsonValue>,
    fields,
    errors: inputs.values ? evaluated.errors : [],
    save: {
      method: creating ? "POST" : "PUT",
      path: creating || !existingService
        ? "/api/mcp/services"
        : `/api/mcp/services/${encodeURIComponent(existingService.id)}`,
      bodySchema: cachedZodToRuntimeJsonSchema(externalMcpFormValuesSchema),
    },
  };
}

function validateServiceId(primaryKey: string): string {
  const parsed = runtimeIdSchema.safeParse(primaryKey);
  if (!parsed.success) {
    throw new HttpError(404, "External MCP service not found", "NOT_FOUND");
  }
  return parsed.data;
}

async function findService(runtime: RuntimeClient, primaryKey: string): Promise<McpServiceView> {
  const id = validateServiceId(primaryKey);
  const { services } = await runtime.mcpServices();
  const matched = services.find((service) => service.id === id);
  if (!matched) {
    throw new HttpError(404, "External MCP service not found", "NOT_FOUND");
  }
  return matched;
}

async function readMaskedServiceConfiguration<T>(read: () => Promise<T>): Promise<T> {
  try {
    return await read();
  } catch (error) {
    // Decoder errors can contain the received header value. Fail without publishing the payload.
    if (error instanceof z.ZodError || error instanceof SyntaxError)
      throw new HttpError(502, "Runtime did not return a valid masked MCP service configuration", "PANEL_READ_OWNER_RESPONSE_INVALID");
    throw error;
  }
}

const mcpServicesReadApproval = z.literal(workbenchManagement.mcpServicesRead.id);

async function externalMcpOptions(owner: AssistantOwner): Promise<PanelOption[]> {
  return (await createRuntime(owner).mcpOptions()).map(({ id, name }) => ({
    primaryKey: id,
    value: id,
    label: name,
  }));
}

const saveRefusal: NonNullable<OwnerOperationCalls["refusals"]>[string] = (error, { locale }) => {
  if (error.code === "INVALID_EXTERNAL_MCP") {
    return { kind: "refusal", code: error.code, message: error.message, errors: error.details as FormFieldError[] };
  }
  if (error.code === "MCP_NAME_EXISTS") {
    const message = operationText(locale, "panels.externalMcp.errors.nameExists");
    return { kind: "refusal", code: error.code, message, errors: [{ field: "/name", code: "already_exists", message }] };
  }
  if (error.status === 404) {
    return { kind: "refusal", code: "NOT_FOUND", message: operationText(locale, "panels.externalMcp.errors.notFound") };
  }
  if (error.status === 400 || error.status === 422) {
    return { kind: "refusal", code: error.code ?? "INVALID_REQUEST", message: error.message };
  }
  throw error;
};

function mergeSubmittedUpdate(
  base: { name: string; url: string; headers: HeaderDraftRow[] },
  values: Record<string, unknown>,
  submittedFields?: readonly string[],
): Record<string, unknown> {
  if (submittedFields === undefined) {
    return { ...base, ...values };
  }
  const merged: Record<string, unknown> = { ...base };
  if (submittedFields.includes("/name")) merged.name = values.name;
  if (submittedFields.includes("/url")) merged.url = values.url;
  if (submittedFields.some((field) => field === "/headers" || field.startsWith("/headers/"))) {
    merged.headers = values.headers;
  }
  return merged;
}

async function saveService(host: PanelOperationHost, input: z.infer<typeof saveInputSchema>, target?: PanelRecordTarget) {
  const { owner, credentials } = host.executor;
  await assertManagement(target ? workbenchManagement.mcpServicesChange : workbenchManagement.mcpServicesCreate, owner, credentials);
  const runtime = createRuntime(owner);
  const existing = target ? await findService(runtime, target.primaryKey) : null;
  const values = existing ? mergeSubmittedUpdate(toInitialFormValues(existing), input.values, input.submittedFields) : input.values;
  const { payload, errors } = parseExternalMcpDraft(values, !target, existing, host.locale);
  if (!payload) throw new HttpError(422, errors[0]!.message, "INVALID_EXTERNAL_MCP", errors);

  const { service } = target
    ? await runtime.saveMcpService(payload, target.primaryKey)
    : await runtime.saveMcpService(payload);
  return { id: service.id };
}

const calls: OwnerOperationCalls = {
  writes: {
    create: (host, _target, input) => saveService(host, input as z.infer<typeof saveInputSchema>),
    save: (host, target, input) => saveService(host, input as z.infer<typeof saveInputSchema>, target),
    async delete(host, target) {
      const { owner, credentials } = host.executor;
      await assertManagement(workbenchManagement.mcpServicesDelete, owner, credentials);
      await createRuntime(owner).deleteMcpService(target.primaryKey);
    },
  },
  refusals: {
    save: saveRefusal,
    delete(error, host) {
      if (error.status !== 404) throw error;
      return { kind: "refusal", code: "NOT_FOUND", message: operationText(host.locale, "panels.externalMcp.errors.notFound") };
    },
  },
  reads: {
    async check(host, call): Promise<Extract<PanelReadOperationResult, { kind: "json" }>> {
      const { owner, credentials } = host.executor;
      await assertManagement(workbenchManagement.mcpServicesRead, owner, credentials);
      const id = (call.target as PanelRecordTarget).primaryKey;
      const t = (key: string, params?: Record<string, unknown>) => operationText(host.locale, `panels.externalMcp.${key}`, params);
      try {
        const { tools } = await createRuntime(owner).mcpTools(id, new AbortController().signal);
        return {
          kind: "json",
          value: {
            reachable: true,
            toolCount: tools.length,
            status: { label: t("status.available"), tone: "success" },
          },
          message: t("check.ok", { count: tools.length }),
        };
      } catch (error) {
        const reason = error instanceof Error && error.message.trim()
          ? error.message.trim()
          : t("status.unreachable");
        return {
          kind: "json",
          value: {
            reachable: false,
            toolCount: 0,
            error: reason,
            status: { label: t("status.unreachable"), tone: "danger" },
          },
          message: t("check.failed", { reason }),
        };
      }
    },
  },
  labels: {
    async service(host, target) {
      const { services } = await createRuntime(host.executor.owner).mcpServices();
      return services.find(service => service.id === target.primaryKey)?.name ?? target.primaryKey;
    },
  },
  impacts: {
    async delete(host, [call]) {
      const { owner, credentials } = host.executor;
      await assertManagement(workbenchManagement.mcpServicesDelete, owner, credentials);
      const target = call.target as PanelRecordTarget;
      const { primaryKey } = target;
      const { readVisibleAgentMcpUsages } = await import("../product-panels/agent-definition-directory");
      const [label, usage] = await Promise.all([
        calls.labels.service(host, target),
        readVisibleAgentMcpUsages(owner, credentials).catch((error: unknown) => {
          const message = operationText(host.locale, "panels.externalMcp.impact.referencesUnavailable", { reason: toErrorMessage(error) });
          const failure = error instanceof HttpError ? error : undefined;
          throw new HttpError(failure?.status ?? 500, message, failure?.code);
        }),
      ]);
      const usedNames = usage.byServiceId.get(primaryKey) ?? [];
      const base = operationText(host.locale, "panels.externalMcp.impact.deleteService", { name: label });
      const summary = usedNames.length > 0
        ? `${base} ${operationText(host.locale, "panels.externalMcp.impact.affectedAgents", { names: usedNames.join(", ") })}`
        : base;
      return { summary, objects: [{ target: { objectType: EXTERNAL_MCP_SERVICE, primaryKey }, label }], total: 1 };
    },
  },
};

export const externalMcpOperationOwner: OperationOwner = {
  operations: catalog.operations as unknown as DeclaredOperation[],
  text: operationText,
  calls,
  targetPrimaryKeySchema: runtimeIdSchema,
  inputSchemas: {
    [CREATE_EXTERNAL_MCP_SERVICE]: saveInputSchema,
    [`${EXTERNAL_MCP_SERVICE}.save`]: saveInputSchema,
  },
};

function externalMcpDirectoryRegisteredRead(
  read: (
    runtime: RuntimeClient, locale: string | undefined, readUsage: () => Promise<VisibleAgentMcpUsage>, key: string,
  ) => Promise<PanelRecord[] | PanelRecord>,
): RegisteredLocalDataRead {
  return {
    visibility: [{ kind: "AGENT", verbs: ["VIEW"] }],
    readJavaFacts: true,
    read(owner, ranges, facts, credentials, key) {
      const view = ranges?.AGENT?.VIEW;
      if (!view) throw new HttpError(502, "The panel read owner did not provide AGENT/VIEW visibility", "PANEL_READ_OWNER_RESPONSE_INVALID");
      mcpServicesReadApproval.parse(facts);
      const locale = credentials.locale;
      const readUsage = async () => {
        const { readVisibleAgentMcpUsagesInRange } = await import("../product-panels/agent-definition-directory");
        return readVisibleAgentMcpUsagesInRange(owner.domainId, locale, view);
      };
      return read(createRuntime(owner), locale, readUsage, key!);
    },
  };
}

function externalMcpFormApprovalCall({ selection }: RegisteredDataReadContext) {
  return {
    type: EXTERNAL_MCP_SERVICE, name: selection.method,
    parameters: selection.primaryKey === undefined ? {} : { primaryKey: selection.primaryKey },
  };
}

export const externalMcpDataReadRegistrations: RegisteredDataReadRegistration[] = [
  localReadRegistration(EXTERNAL_MCP_SERVICE, "list", externalMcpDirectoryRegisteredRead(async (runtime, locale, readUsage) => {
    const [{ services }, usage] = await Promise.all([
      readMaskedServiceConfiguration(() => runtime.mcpServices()), readUsage(),
    ]);
    return services.map(service => toServiceRecord(service, usage, locale));
  })),
  localReadRegistration(EXTERNAL_MCP_SERVICE, "record", externalMcpDirectoryRegisteredRead(async (runtime, locale, readUsage, key) => {
    const [service, usage] = await Promise.all([
      readMaskedServiceConfiguration(() => findService(runtime, key)), readUsage(),
    ]);
    return toServiceRecord(service, usage, locale);
  })),
  localReadRegistration(EXTERNAL_MCP_SERVICE, "tools", {
    readJavaFacts: true,
    async read(owner, _ranges, facts, credentials, key) {
      mcpServicesReadApproval.parse(facts);
      const id = validateServiceId(key!);
      const { tools } = await createRuntime(owner).mcpTools(id, new AbortController().signal);
      return tools.map(tool => mcpToolToPanelRecord(tool, credentials.locale));
    },
  }),
  localReadRegistration(EXTERNAL_MCP_SERVICE, "options", {
    async read(owner) {
      return { options: await externalMcpOptions(owner) };
    },
  }),
  localReadRegistration(EXTERNAL_MCP_SERVICE, "resolve", {
    async read(owner, _ranges, _facts, credentials, _key, params) {
      const ids = (params.values as readonly unknown[]).map(value => runtimeIdSchema.parse(value));
      const options = new Map((await externalMcpOptions(owner)).map(option => [option.primaryKey, option]));
      const reason = tForLocale(credentials.locale, "panels.agentOptions.unavailable");
      return {
        options: ids.map(id => options.get(id) ?? { primaryKey: id, value: id, label: id, unavailable: { reason } }),
      };
    },
  }),
  localReadRegistration(EXTERNAL_MCP_SERVICE, "form", {
    async read(owner, _ranges, facts, credentials, key, params) {
      mcpServicesReadApproval.parse(facts);
      const service = await readMaskedServiceConfiguration(() => findService(createRuntime(owner), key!));
      return buildFormDescription(false, service, params as FormInputs, credentials.locale);
    },
  }, externalMcpFormApprovalCall),
  localReadRegistration(EXTERNAL_MCP_SERVICE, "createForm", {
    read(_owner, _ranges, facts, credentials, _key, params) {
      mcpServicesReadApproval.parse(facts);
      return buildFormDescription(true, null, params as FormInputs, credentials.locale);
    },
  }, externalMcpFormApprovalCall),
];
