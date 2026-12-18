import { z } from "zod";
import { normalizePlatformErrorBodyInput, type CreatePlatformErrorBodyInput } from "./error-body-core";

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

/** Builds a validated unified error body, omitting blank optional fields. */
export function createPlatformErrorBody(input: CreatePlatformErrorBodyInput): PlatformErrorBody {
  return platformErrorBodySchema.parse(normalizePlatformErrorBodyInput(input));
}

export {
  defaultPlatformErrorCodeForStatus,
  isLikelyTechnicalPlatformErrorText,
  normalizeGatewayTimeoutErrorBody,
  parsePlatformErrorBody,
  platformErrorBodyFromCaught,
  platformErrorBodyFromPayload,
  platformErrorBodyFromText,
  type CreatePlatformErrorBodyInput,
  type PlatformErrorBodyFromTextOptions,
} from "./error-body-core";
