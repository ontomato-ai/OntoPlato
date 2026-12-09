import type { z } from "zod";
import { assistantAgentPanelValuesSchema as inputSchema, assistantAgentPanelUpdateValuesSchema as updateSchema } from "@ontomato/contracts/assistant-chat";
import type { FormFieldError } from "@ontomato/contracts/form-fields";
import type { PanelFormDescription } from "@ontomato/contracts/panel-projection";
import type { PanelFormTarget } from "@ontomato/contracts/panel-manifest";
import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";

export const agentFormJsonSchema = (schema: z.ZodTypeAny) => cachedZodToRuntimeJsonSchema(
  schema,
  { $refStrategy: "none", effectStrategy: "input" },
);
const createBody = agentFormJsonSchema(inputSchema);
const updateBody = agentFormJsonSchema(updateSchema);
const formPath = "/assistant/agent-definitions";

export class AgentDefinitionFieldError extends HttpError {
  declare readonly code: string;

  constructor(status: number, message: string, code: string, readonly errors: FormFieldError[]) {
    super(status, message, code, { errors });
  }

  static fromOption(error: HttpError, field: string, code: FormFieldError["code"]) {
    return new AgentDefinitionFieldError(error.status, error.message, error.code ?? "INVALID_REQUEST", [
      { field, code, message: error.message },
    ]);
  }
}

export function agentDefinitionSave(target: PanelFormTarget): PanelFormDescription["save"] {
  return target.kind === "draft"
    ? { method: "POST", path: formPath, bodySchema: createBody }
    : { method: "PUT", path: `${formPath}/${target.primaryKey}`, bodySchema: updateBody };
}

export function parseAgentDefinitionForm(values: unknown, locale?: string) {
  if (values && typeof values === "object" && "publicationAccess" in values) {
    const access = values.publicationAccess;
    if (access && typeof access === "object" && "kind" in access && (access.kind === "private" || access.kind === "domain"))
      return parseForm(inputSchema, { ...values, publicationAccess: { kind: access.kind } }, locale);
  }
  return parseForm(inputSchema, values, locale);
}

export function parseAgentDefinitionUpdateForm(values: unknown, locale?: string) {
  return parseForm(updateSchema, values, locale);
}

function parseForm<T extends z.ZodTypeAny>(schema: T, values: unknown, locale?: string): z.output<T> {
  const parsed = schema.safeParse(values);
  if (parsed.success) return parsed.data;
  const errors = zodIssuesToFieldErrors(parsed.error.issues, { locale, input: values });
  const message = errors[0]?.message ?? tForLocale(locale, "panels.productCatalog.inputInvalid");
  throw new AgentDefinitionFieldError(400, message, "INVALID_REQUEST", errors);
}
