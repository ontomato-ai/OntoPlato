import { z } from "zod";
import {
  PLATFORM_ERROR_BODY_SPEC,
  PLATFORM_FIELD_ERROR_SPEC,
  type PlatformErrorFieldKind,
} from "./error-body-core";

/**
 * Scalar template parameter values carried alongside a stable machine-readable error code
 * (tier 1 validation codes, tier 2 refusals, and diagnostics).
 */
export const errorBodyParamValueSchema = z.union([z.string(), z.number(), z.boolean(), z.null()]);
export type ErrorBodyParamValue = z.infer<typeof errorBodyParamValueSchema>;

export const errorBodyParamsSchema = z.record(z.string().min(1), errorBodyParamValueSchema);
export type ErrorBodyParams = z.infer<typeof errorBodyParamsSchema>;

function buildStrictObjectSchema<
  Spec extends Record<string, PlatformErrorFieldKind>,
  Resolvers extends Record<Spec[keyof Spec], () => z.ZodTypeAny>,
>(
  spec: Spec,
  resolvers: Resolvers,
): z.ZodObject<{ [K in keyof Spec]: ReturnType<Resolvers[Spec[K]]> }, "strict"> {
  const shape: Record<string, z.ZodTypeAny> = {};
  for (const key of Object.keys(spec) as Array<keyof Spec & string>) {
    shape[key] = resolvers[spec[key]]();
  }
  return z.object(shape).strict() as z.ZodObject<{ [K in keyof Spec]: ReturnType<Resolvers[Spec[K]]> }, "strict">;
}

/**
 * Typed field-level validation entry carried inside `PlatformErrorBody.fieldErrors` for both HTTP
 * responses and panel reads.
 * - `field`: field path (JSON Pointer like `/values/name` or dot path like `body.name`).
 * - `code`: stable machine-readable validation code (e.g. `required`, `value_too_long`, `invalid_format`).
 * - `message`: optional owner-supplied localized message; omitted when shared UI localizes `code` + `params`.
 * - `params`: optional scalar parameters for `code` (e.g. `{ max: 200 }`).
 */
export const platformFieldErrorSchema = buildStrictObjectSchema(PLATFORM_FIELD_ERROR_SPEC, {
  nonEmptyString: () => z.string().min(1),
  optionalNonEmptyString: () => z.string().min(1).optional(),
  optionalParams: () => errorBodyParamsSchema.optional(),
});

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
export const platformErrorBodySchema = buildStrictObjectSchema(PLATFORM_ERROR_BODY_SPEC, {
  nonEmptyString: () => z.string().min(1),
  optionalNonEmptyString: () => z.string().min(1).optional(),
  optionalParams: () => errorBodyParamsSchema.optional(),
  optionalFieldErrors: () => z.array(platformFieldErrorSchema).min(1).optional(),
});

export type PlatformErrorBody = z.infer<typeof platformErrorBodySchema>;

export {
  createPlatformErrorBody,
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
