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

const GENERIC_UPSTREAM_TITLES = new Set([
  "bad request",
  "unauthorized",
  "forbidden",
  "not found",
  "conflict",
  "unprocessable entity",
  "internal server error",
  "bad gateway",
  "service unavailable",
  "gateway timeout",
  "unknown error",
]);

const TECHNICAL_TEXT_PATTERNS: readonly RegExp[] = [
  /^\s*[[{][\s\S]*[\]}]\s*$/,
  /^\s*(?:HTTP\s*)?[45]\d{2}\b(?:\s*[:-])/i,
  /\n\s*at\s+\S+\s*\(/,
  /\b(?:TypeError|ReferenceError|SyntaxError|RangeError|AxiosError|FetchError|NullPointerException|IllegalStateException|IllegalArgumentException|ResponseStatusException)\b/,
  /\b(?:ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ERR_INVALID_URL)\b/,
];

/** Whether response text is a technical diagnostic rather than reader-facing localized copy. */
export function isLikelyTechnicalPlatformErrorText(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed) return false;
  return TECHNICAL_TEXT_PATTERNS.some((pattern) => pattern.test(trimmed)) || GENERIC_UPSTREAM_TITLES.has(trimmed.toLowerCase());
}

/** Maps an HTTP status code to the platform's stable machine-readable fallback error code. */
export function defaultPlatformErrorCodeForStatus(status: number): string {
  if (status === 401) return "UNAUTHORIZED";
  if (status === 403) return "FORBIDDEN";
  if (status === 404) return "NOT_FOUND";
  if (status === 409) return "CONFLICT";
  if (status === 422) return "VALIDATION_ERROR";
  if (status >= 400 && status < 500) return "BAD_REQUEST";
  if (status === 502 || status === 503 || status === 504) return "UPSTREAM_UNAVAILABLE";
  return "INTERNAL_ERROR";
}

export interface PlatformErrorBodyFromTextOptions {
  readonly status?: number;
  readonly correlationId?: string | null;
  readonly code?: string;
  /** When true, forces the text into `detail` and omits `message` (tier-3 fallback). */
  readonly treatAsTechnical?: boolean;
}

/**
 * Converts unstructured response text into the unified error body: readable owner text can be shown,
 * while gateway HTML, status pages, stack traces, and 5xx diagnostics stay collapsed as technical detail.
 */
export function platformErrorBodyFromText(input: unknown, options: PlatformErrorBodyFromTextOptions = {}): PlatformErrorBody {
  const status = options.status ?? 500;
  const rawText = typeof input === "string" ? input.trim() : String(input ?? "").trim();
  const demote = Boolean(rawText)
    && (options.treatAsTechnical === true || status >= 500 || isLikelyTechnicalPlatformErrorText(rawText));
  return createPlatformErrorBody({
    code: options.code?.trim() || defaultPlatformErrorCodeForStatus(status),
    message: demote ? undefined : rawText || undefined,
    correlationId: options.correlationId,
    detail: demote ? rawText : undefined,
  });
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
