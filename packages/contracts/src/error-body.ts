import { z } from "zod";

/**
 * Scalar template parameter values carried alongside a stable machine-readable error code
 * (tier 2 refusals and diagnostics).
 */
export const errorBodyParamValueSchema = z.union([z.string(), z.number(), z.boolean(), z.null()]);
export type ErrorBodyParamValue = z.infer<typeof errorBodyParamValueSchema>;

export const errorBodyParamsSchema = z.record(z.string().min(1), errorBodyParamValueSchema);
export type ErrorBodyParams = z.infer<typeof errorBodyParamsSchema>;

/**
 * Unified error body contract shared across Workbench ingress/egress, domain owners, and UI error display.
 *
 * Field names follow RFC 9457 Problem Details conventions (`code`, `detail`, `params`, `correlationId`) while
 * keeping JSON media type unchanged:
 * - `code`: stable machine-readable reason code (e.g. `MANAGEMENT_FORBIDDEN`, `UPSTREAM_UNAVAILABLE`).
 * - `message`: optional owner-supplied text in the caller's language; omitted when no localized message is
 *   available so shared UI components fall back to a localized generic sentence + `code` + `correlationId`.
 * - `params`: optional structured parameters associated with `code`.
 * - `correlationId`: request correlation identifier for log lookup.
 * - `detail`: optional technical/English diagnostic detail, collapsed and copyable in UI.
 */
export const platformErrorBodySchema = z
  .object({
    code: z.string().min(1),
    message: z.string().min(1).optional(),
    params: errorBodyParamsSchema.optional(),
    correlationId: z.string().min(1).optional(),
    detail: z.string().min(1).optional(),
  })
  .strict();

export type PlatformErrorBody = z.infer<typeof platformErrorBodySchema>;
export const errorBodySchema = platformErrorBodySchema;
export type ErrorBody = PlatformErrorBody;

/**
 * Optional unified error fields attached by Workbench's HTTP error boundary (`sendError`)
 * alongside structured `success: false` refusal envelopes.
 */
export const platformErrorEnvelopeFields = {
  params: errorBodyParamsSchema.optional(),
  correlationId: z.string().min(1).optional(),
  detail: z.string().min(1).optional(),
  problem: platformErrorBodySchema.optional(),
} as const;

const TECHNICAL_TEXT_PATTERNS: readonly RegExp[] = [
  /^\s*[[{][\s\S]*[\]}]\s*$/,
  /^\s*(?:HTTP\s*)?[45]\d{2}\b(?:\s*[:-])/i,
  /\n\s*at\s+\S+\s*\(/,
  /\b(?:TypeError|ReferenceError|SyntaxError|RangeError|AxiosError|FetchError|NullPointerException|IllegalStateException|IllegalArgumentException|ResponseStatusException)\b/,
  /\b(?:ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ERR_INVALID_URL)\b/,
];

/**
 * Returns true when a raw error string looks like JSON, an HTTP status prefix, a stack trace,
 * or a low-level runtime/network exception that must never be shown as the reader's first sentence.
 */
export function isLikelyTechnicalErrorText(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed) return false;
  return TECHNICAL_TEXT_PATTERNS.some((pattern) => pattern.test(trimmed));
}

export interface CreatePlatformErrorBodyInput {
  code: string;
  message?: string | null;
  params?: Record<string, ErrorBodyParamValue> | null;
  correlationId?: string | null;
  detail?: string | null;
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
  return platformErrorBodySchema.parse({
    code,
    ...(message !== undefined ? { message } : {}),
    ...(params !== undefined ? { params } : {}),
    ...(correlationId !== undefined ? { correlationId } : {}),
    ...(detail !== undefined ? { detail } : {}),
  });
}

/** Parses an unknown payload as a unified error body, returning null when it does not conform. */
export function parsePlatformErrorBody(value: unknown): PlatformErrorBody | null {
  const parsed = platformErrorBodySchema.safeParse(value);
  return parsed.success ? parsed.data : null;
}
