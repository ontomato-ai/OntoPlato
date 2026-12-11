import { z } from "zod";

/**
 * Scalar template parameter values carried alongside a stable machine-readable error code
 * (tier 1 validation codes, tier 2 refusals, and diagnostics).
 */
export const errorBodyParamValueSchema = z.union([z.string(), z.number(), z.boolean(), z.null()]);
export type ErrorBodyParamValue = z.infer<typeof errorBodyParamValueSchema>;

export const errorBodyParamsSchema = z.record(z.string().min(1), errorBodyParamValueSchema);
export type ErrorBodyParams = z.infer<typeof errorBodyParamsSchema>;

/**
 * Typed field-level validation entry carried inside `PlatformErrorBody.fieldErrors` for both HTTP
 * responses and panel reads.
 * - `field`: field path (JSON Pointer like `/values/name` or dot path like `body.name`).
 * - `code`: stable machine-readable validation code (e.g. `required`, `value_too_long`, `invalid_format`).
 * - `message`: optional owner-supplied localized message; omitted when shared UI localizes `code` + `params`.
 * - `params`: optional scalar parameters for `code` (e.g. `{ max: 200 }`).
 */
export const platformFieldErrorSchema = z
  .object({
    field: z.string().min(1),
    code: z.string().min(1),
    message: z.string().min(1).optional(),
    params: errorBodyParamsSchema.optional(),
  })
  .strict();

export type PlatformFieldError = z.infer<typeof platformFieldErrorSchema>;

/**
 * Unified error body contract shared across Workbench HTTP responses, panel reads,
 * `MemberDataState`, `DataStateResult`, and `ErrorDisplay`.
 *
 * - `code`: stable machine-readable reason code (e.g. `MANAGEMENT_FORBIDDEN`, `UPSTREAM_UNAVAILABLE`).
 * - `message`: optional owner-supplied text in the caller's language; omitted when no localized message is
 *   available so shared UI components fall back to a localized generic sentence + `code` + `correlationId`.
 * - `params`: optional structured parameters associated with `code`.
 * - `correlationId`: request correlation identifier for log lookup.
 * - `detail`: optional technical/English diagnostic detail, collapsed and copyable in UI.
 * - `fieldErrors`: optional typed field-level validation failures.
 */
export const platformErrorBodySchema = z
  .object({
    code: z.string().min(1),
    message: z.string().min(1).optional(),
    params: errorBodyParamsSchema.optional(),
    correlationId: z.string().min(1).optional(),
    detail: z.string().min(1).optional(),
    fieldErrors: z.array(platformFieldErrorSchema).min(1).optional(),
  })
  .strict();

export type PlatformErrorBody = z.infer<typeof platformErrorBodySchema>;

export interface CreatePlatformErrorBodyInput {
  code: string;
  message?: string | null;
  params?: Record<string, ErrorBodyParamValue> | null;
  correlationId?: string | null;
  detail?: string | null;
  fieldErrors?: readonly PlatformFieldError[] | null;
}

/** Builds a validated unified error body, omitting blank optional fields. */
export function createPlatformErrorBody(input: CreatePlatformErrorBodyInput): PlatformErrorBody {
  const code = input.code.trim() || "INTERNAL_ERROR";
  const message = typeof input.message === "string" && input.message.trim() ? input.message.trim() : undefined;
  const correlationId =
    typeof input.correlationId === "string" && input.correlationId.trim() ? input.correlationId.trim() : undefined;
  const detail = typeof input.detail === "string" && input.detail.trim() ? input.detail.trim() : undefined;
  const params =
    input.params && Object.keys(input.params).length > 0 ? { ...input.params } : undefined;
  const fieldErrors =
    input.fieldErrors && input.fieldErrors.length > 0
      ? input.fieldErrors
          .map((item) => {
            const field = item.field.trim();
            const itemCode = item.code.trim();
            if (!field || !itemCode) return null;
            const itemMessage = typeof item.message === "string" && item.message.trim() ? item.message.trim() : undefined;
            const itemParams = item.params && Object.keys(item.params).length > 0 ? { ...item.params } : undefined;
            return {
              field,
              code: itemCode,
              ...(itemMessage !== undefined ? { message: itemMessage } : {}),
              ...(itemParams !== undefined ? { params: itemParams } : {}),
            };
          })
          .filter((item): item is PlatformFieldError => item !== null)
      : undefined;
  return platformErrorBodySchema.parse({
    code,
    ...(message !== undefined ? { message } : {}),
    ...(params !== undefined ? { params } : {}),
    ...(correlationId !== undefined ? { correlationId } : {}),
    ...(detail !== undefined ? { detail } : {}),
    ...(fieldErrors && fieldErrors.length > 0 ? { fieldErrors } : {}),
  });
}

/** Parses an unknown payload as a unified error body, returning null when it does not conform. */
export function parsePlatformErrorBody(value: unknown): PlatformErrorBody | null {
  const parsed = platformErrorBodySchema.safeParse(value);
  return parsed.success ? parsed.data : null;
}
