import { z } from "zod";
import { isLikelyTechnicalPlatformErrorText, type PlatformErrorBody } from "@ontomato/contracts/error-body";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { panelFormTargetSchema, panelObjectIdentitySchema } from "@ontomato/contracts/panel-manifest";
import { tApp, tForLocale } from "../../i18n";
import { normalizeErrorBody } from "../../utils/error-normalizer";
import { HttpError } from "../../utils/errors";
import { zodIssuesToFieldErrors } from "../../utils/zod-field-errors";
import { cachedZodToRuntimeJsonSchema } from "../../utils/zod-json-schema";
import type {
  PanelImpactInspector,
  PanelOperationHost,
  PanelRecordTarget,
  SinglePanelOperationOutcome,
} from "./server-operations";

export const identitySchema = panelObjectIdentitySchema.shape.primaryKey;
export const draftTargetSchema = panelFormTargetSchema.options[1];

export function selectedTargetSchema(objectType: string, primaryKey: z.ZodType<string> = identitySchema) {
  return z.object({ kind: z.literal("object"), objectType: z.literal(objectType), primaryKey }).strict();
}

export function formTargetSchema(objectType: string, primaryKey: z.ZodType<string> = identitySchema) {
  return z.discriminatedUnion("kind", [selectedTargetSchema(objectType, primaryKey), draftTargetSchema]);
}

export function inspectImpact(operationId: string, inspect: PanelImpactInspector["inspect"]): PanelImpactInspector {
  return { handlerRef: `${operationId}.inspect-impact`, inspect };
}

export function doneMessage(key: string) {
  return (host: PanelOperationHost, name: string) => tForLocale(host.locale, key, { name });
}

export function defaultDraftInput(input: Record<string, unknown>) {
  return input.values as RuntimeJsonObject;
}

export type LocalSchemaFieldCopy = Record<string, { titleKey: string; descriptionKey?: string; format?: string }>;

export function describeSchemaFields(
  inputSchema: z.ZodTypeAny,
  fields: LocalSchemaFieldCopy,
  locale?: string,
  secretFields?: readonly string[],
): RuntimeJsonObject {
  const { $schema: _dialect, properties, ...shape } = cachedZodToRuntimeJsonSchema(inputSchema, { effectStrategy: "input" });
  const annotated = Object.entries(properties as Record<string, RuntimeJsonObject>).map(([name, property]) => {
    const copy = fields[name];
    return [name, copy ? {
      ...property,
      title: tForLocale(locale, copy.titleKey),
      ...(copy.descriptionKey && { description: tForLocale(locale, copy.descriptionKey) }),
      ...(copy.format && { format: copy.format }),
      ...(secretFields?.includes("/" + name) && { "x-secret": true }),
    } : property];
  });
  return { ...shape, properties: Object.fromEntries(annotated) };
}

export function targetIdentity(target: PanelRecordTarget) {
  return { objectType: target.objectType, primaryKey: target.primaryKey };
}

export async function runWithHttpRefusal(
  run: () => Promise<SinglePanelOperationOutcome>,
  onRefusal?: (error: HttpError) => Extract<SinglePanelOperationOutcome, { kind: "refusal" }>,
  options?: { handleManagementForbidden?: boolean },
): Promise<SinglePanelOperationOutcome> {
  try {
    return await run();
  } catch (error) {
    if (!(error instanceof HttpError) || error.status < 400 || error.status >= 500) throw error;
    if (error.status === 403 && error.code === "MANAGEMENT_FORBIDDEN" && !(onRefusal && options?.handleManagementForbidden)) {
      return httpRefusal(error, error.code);
    }
    if (onRefusal) return onRefusal(error);
    throw error;
  }
}

export function safeRefusalProblem(problem: PlatformErrorBody): PlatformErrorBody {
  const { detail, ...publicProblem } = problem;
  return detail && isLikelyTechnicalPlatformErrorText(detail) ? publicProblem : problem;
}

export function refusalProblem(error: HttpError): PlatformErrorBody | undefined {
  if (error.problem || error.params || error.fieldErrors?.length || error.technicalDetail
    || (error.status === 403 && error.source === "java" && error.code)) {
    return safeRefusalProblem(normalizeErrorBody(error, { status: error.status, source: error.source }));
  }
  return undefined;
}

export function httpRefusal(error: HttpError, code: string): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  const problem = refusalProblem(error);
  const unsafeMessage = problem && (isLikelyTechnicalPlatformErrorText(error.message) || error.message === error.problem?.detail);
  const message = problem?.message ?? (unsafeMessage
    ? tApp("foundation.backend.httpError", { status: error.status, detail: "" })
    : error.message);
  return { kind: "refusal", code, message, ...(problem && { error: problem }) };
}

export function codeRefusal(fallbackCode: string) {
  return (error: HttpError) => httpRefusal(error, error.code ?? fallbackCode);
}

export function parseLocalInput<T>(
  schema: z.ZodType<T>,
  input: unknown,
  locale?: string,
): { ok: true; data: T } | { ok: false; refusal: Extract<SinglePanelOperationOutcome, { kind: "refusal" }> } {
  const parsed = schema.safeParse(input);
  if (parsed.success) return { ok: true, data: parsed.data };
  const isFieldConstraintOnly = parsed.error.issues.length > 0 && parsed.error.issues.every((issue) =>
    issue.path.length > 0
    && (issue.code === z.ZodIssueCode.too_small
      || issue.code === z.ZodIssueCode.too_big
      || issue.code === z.ZodIssueCode.invalid_string),
  );
  if (isFieldConstraintOnly) {
    const errors = zodIssuesToFieldErrors(parsed.error.issues, { locale, input });
    if (errors.length > 0) {
      return { ok: false, refusal: { kind: "refusal", code: "FIELD_VALIDATION_FAILED", message: errors[0]!.message, errors } };
    }
  }
  throw parsed.error;
}
