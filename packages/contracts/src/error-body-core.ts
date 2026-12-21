import type { ErrorBodyParamValue, ErrorBodyParams, PlatformErrorBody, PlatformFieldError } from "./error-body";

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

const BROWSER_NETWORK_FAILURE_TEXTS = new Set([
  "failed to fetch",
  "load failed",
  "networkerror when attempting to fetch resource",
  "network error",
  "network failure",
]);

const TECHNICAL_TEXT_PATTERNS: readonly RegExp[] = [
  /^\s*[[{][\s\S]*[\]}]\s*$/,
  /^\s*(?:HTTP\s*)?[45]\d{2}\b(?:\s*[:-])/i,
  /\n\s*at\s+\S+\s*\(/,
  // Exception names and connection codes are diagnostic when they lead the text or pair with a syscall the way a
  // runtime prints them; a sentence that merely mentions one stays the owner's readable copy.
  /^(?:TypeError|ReferenceError|SyntaxError|RangeError|AbortError|AxiosError|FetchError|NullPointerException|IllegalStateException|IllegalArgumentException|ResponseStatusException)\b/,
  /^(?:Error:\s*)?(?:(?:read|write|connect|accept|socket|getaddrinfo|open|send)\s+)?(?:ECONNREFUSED|ECONNRESET|ETIMEDOUT|ENOTFOUND|EAI_AGAIN|ERR_INVALID_URL)\b/,
  /^\s*(?:<!doctype\s+html|<html[\s>]|<\/?(?:head|body|center|title)\b)/i,
  /^upstream connect error\b/i,
  /^disconnect\/reset before headers\b/i,
  /^no healthy upstream\b/i,
];

/** Whether response text is a technical diagnostic rather than reader-facing localized copy. */
export function isLikelyTechnicalPlatformErrorText(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed) return false;
  const lower = trimmed.toLowerCase();
  const withoutTerminalPunctuation = lower.replace(/[.!]+$/, "");
  // A bare status line is the transport's own words: "502 Bad Gateway", "HTTP 503 service unavailable".
  const statusLineRemainder = lower.replace(/^(?:http\s*)?[45]\d{2}\s+/, "");
  return TECHNICAL_TEXT_PATTERNS.some((pattern) => pattern.test(trimmed))
    || GENERIC_UPSTREAM_TITLES.has(lower)
    || GENERIC_UPSTREAM_TITLES.has(statusLineRemainder)
    || BROWSER_NETWORK_FAILURE_TEXTS.has(withoutTerminalPunctuation);
}

/** Maps an HTTP status code to the platform's stable machine-readable fallback error code. */
export function defaultPlatformErrorCodeForStatus(status: number): string {
  if (status === 401) return "UNAUTHORIZED";
  if (status === 403) return "FORBIDDEN";
  if (status === 404) return "NOT_FOUND";
  if (status === 409) return "CONFLICT";
  if (status === 422) return "VALIDATION_ERROR";
  if (status >= 400 && status < 500) return "BAD_REQUEST";
  if (status === 502 || status === 503) return "UPSTREAM_UNAVAILABLE";
  if (status === 504) return "GATEWAY_TIMEOUT";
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

function nonEmptyString(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  if (value === null || typeof value !== "object" || Array.isArray(value)
    || value instanceof Map || value instanceof Set || value instanceof Date) return false;
  const record = value as Record<string, unknown>;
  return !(typeof record.then === "function" && typeof record.catch === "function");
}

export const PLATFORM_FIELD_ERROR_SPEC = {
  field: "nonEmptyString",
  code: "nonEmptyString",
  message: "optionalNonEmptyString",
  params: "optionalParams",
} as const;

export const PLATFORM_ERROR_BODY_SPEC = {
  code: "nonEmptyString",
  message: "optionalNonEmptyString",
  params: "optionalParams",
  correlationId: "optionalNonEmptyString",
  detail: "optionalNonEmptyString",
  fieldErrors: "optionalFieldErrors",
} as const;

export type PlatformErrorFieldKind =
  | (typeof PLATFORM_FIELD_ERROR_SPEC)[keyof typeof PLATFORM_FIELD_ERROR_SPEC]
  | (typeof PLATFORM_ERROR_BODY_SPEC)[keyof typeof PLATFORM_ERROR_BODY_SPEC];

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.length > 0;
}

function parseParams(value: unknown): ErrorBodyParams | null {
  if (!isRecord(value)) return null;
  const params: ErrorBodyParams = {};
  for (const key in value) {
    const param = value[key];
    if (!key || !(param === null || typeof param === "string" || typeof param === "boolean"
      || (typeof param === "number" && !Number.isNaN(param)))) return null;
    if (key !== "__proto__") params[key] = param;
  }
  return params;
}

function parseBySpec(
  value: unknown,
  spec: Record<string, PlatformErrorFieldKind>,
): Record<string, unknown> | null {
  if (!isRecord(value)) return null;
  for (const key in value) {
    if (!Object.prototype.hasOwnProperty.call(spec, key)) return null;
  }
  const out: Record<string, unknown> = {};
  for (const key of Object.keys(spec)) {
    const kind = spec[key]!;
    const raw = value[key];
    if (kind === "nonEmptyString") {
      if (!isNonEmptyString(raw)) return null;
      out[key] = raw;
      continue;
    }
    if (!(key in value)) continue;
    if (raw === undefined) {
      out[key] = undefined;
      continue;
    }
    if (kind === "optionalNonEmptyString") {
      if (!isNonEmptyString(raw)) return null;
      out[key] = raw;
    } else if (kind === "optionalParams") {
      const parsed = parseParams(raw);
      if (parsed === null) return null;
      out[key] = parsed;
    } else if (kind === "optionalFieldErrors") {
      if (!Array.isArray(raw) || raw.length === 0) return null;
      const fields: PlatformFieldError[] = [];
      for (const entry of raw) {
        const field = parseFieldError(entry);
        if (!field) return null;
        fields.push(field);
      }
      out[key] = fields;
    }
  }
  return out;
}

function parseFieldError(value: unknown): PlatformFieldError | null {
  return parseBySpec(value, PLATFORM_FIELD_ERROR_SPEC) as PlatformFieldError | null;
}

function validParams(value: unknown): ErrorBodyParams | undefined {
  const parsed = parseParams(value);
  return parsed && Object.keys(parsed).length > 0 ? parsed : undefined;
}

function validFieldErrors(value: unknown): PlatformFieldError[] | undefined {
  if (!Array.isArray(value)) return undefined;
  const parsed: PlatformFieldError[] = [];
  for (const item of value) {
    const checked = parseFieldError(item);
    if (checked) parsed.push(checked);
  }
  return parsed.length > 0 ? parsed : undefined;
}

function nestedError(record: Record<string, unknown>): Record<string, unknown> | undefined {
  return record.error && typeof record.error === "object" && !Array.isArray(record.error)
    ? record.error as Record<string, unknown>
    : undefined;
}

function rawCode(record: Record<string, unknown>, status: number): string | undefined {
  const direct = nonEmptyString(record.code);
  if (direct) return direct;
  const nested = nonEmptyString(nestedError(record)?.code);
  if (nested) return nested;
  if (typeof record.code === "number" && Number.isFinite(record.code) && record.code !== 0 && record.code !== status) {
    return `HTTP_${record.code}`;
  }
  return undefined;
}

function rawMessage(record: Record<string, unknown>): { text?: string } {
  const nested = nonEmptyString(nestedError(record)?.message);
  if (nested) return { text: nested };
  return {
    text: nonEmptyString(record.message)
      ?? nonEmptyString(record.msg)
      ?? nonEmptyString(record.reason)
      ?? nonEmptyString(record.error)
      ?? nonEmptyString(record.title),
  };
}

function rawDetail(record: Record<string, unknown>): string | undefined {
  return nonEmptyString(record.detail) ?? nonEmptyString(nestedError(record)?.detail);
}

/**
 * Converts a parsed HTTP error payload into the unified error body. A valid `PlatformErrorBody` keeps the
 * owner-facing message it explicitly carries — whether it arrives as the payload itself or inside the platform's
 * formal error envelope `{ success: false, error }`, whose producer already classified it. The legacy agent-host
 * envelope `{ error: { code, message }, correlationId }` only shape-matches that contract: its text is extracted
 * as legacy payload text, and at 5xx it stays collapsed with raw strings, gateway pages, and technical diagnostics
 * as technical detail.
 */
export function platformErrorBodyFromPayload(input: unknown, options: PlatformErrorBodyFromTextOptions = {}): PlatformErrorBody {
  if (!input || typeof input !== "object" || Array.isArray(input)) {
    return platformErrorBodyFromText(input, options);
  }
  const record = input as Record<string, unknown>;
  const status = options.status ?? (typeof record.status === "number" ? record.status : 500);
  const correlationId = nonEmptyString(record.correlationId) ?? nonEmptyString(nestedError(record)?.correlationId) ?? options.correlationId;
  const unified = parsePlatformErrorBody(record)
    ?? (record.success === false ? parsePlatformErrorBody(nestedError(record)) : null);
  if (unified) {
    const demote = Boolean(unified.message)
      && (options.treatAsTechnical === true || isLikelyTechnicalPlatformErrorText(unified.message!));
    return createPlatformErrorBody({
      code: unified.code,
      message: demote ? undefined : unified.message,
      params: unified.params,
      correlationId: unified.correlationId ?? correlationId,
      detail: demote ? combineErrorDetails(unified.message, unified.detail) : unified.detail,
      fieldErrors: unified.fieldErrors,
    });
  }

  const message = rawMessage(record);
  const demote = Boolean(message.text)
    && (options.treatAsTechnical === true || status >= 500 || isLikelyTechnicalPlatformErrorText(message.text!));
  const detail = (demote ? combineErrorDetails(message.text, rawDetail(record)) : rawDetail(record))
    ?? (!message.text && status >= 500 ? JSON.stringify(record) : undefined);
  return createPlatformErrorBody({
    code: rawCode(record, status) ?? (options.code?.trim() || defaultPlatformErrorCodeForStatus(status)),
    message: demote ? undefined : message.text,
    params: validParams(record.params) ?? validParams(nestedError(record)?.params),
    correlationId,
    detail,
    fieldErrors: validFieldErrors(record.fieldErrors) ?? validFieldErrors(nestedError(record)?.fieldErrors),
  });
}

/** Builds a validated unified error body, omitting blank optional fields. */
export function createPlatformErrorBody(input: CreatePlatformErrorBodyInput): PlatformErrorBody {
  const body = parsePlatformErrorBody(normalizePlatformErrorBodyInput(input));
  if (!body) throw new TypeError("Invalid platform error body");
  return body;
}

function normalizePlatformErrorBodyInput(input: CreatePlatformErrorBodyInput): PlatformErrorBody {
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
  return {
    code,
    ...(message !== undefined ? { message } : {}),
    ...(params !== undefined ? { params } : {}),
    ...(correlationId !== undefined ? { correlationId } : {}),
    ...(detail !== undefined ? { detail } : {}),
    ...(fieldErrors && fieldErrors.length > 0 ? { fieldErrors } : {}),
  };
}

/** Parses an unknown payload as a unified error body, returning null when it does not conform. */
export function parsePlatformErrorBody(value: unknown): PlatformErrorBody | null {
  return parseBySpec(value, PLATFORM_ERROR_BODY_SPEC) as PlatformErrorBody | null;
}

function combineErrorDetails(primary: string | undefined, secondary: string | undefined): string | undefined {
  const parts = [primary, secondary]
    .map((part) => (typeof part === "string" ? part.trim() : ""))
    .filter(Boolean);
  if (parts.length === 0) return undefined;
  if (parts.length === 2 && parts[0] === parts[1]) return parts[0];
  return parts.join("\n");
}

/**
 * Normalizes any HTTP 504 error body at the HTTP boundary: a gateway timeout never proves the upstream
 * did not accept the request, so any untrusted body message is demoted into collapsed detail and the code
 * is always `GATEWAY_TIMEOUT`.
 */
export function normalizeGatewayTimeoutErrorBody(problem: PlatformErrorBody): PlatformErrorBody {
  return createPlatformErrorBody({
    ...problem,
    code: "GATEWAY_TIMEOUT",
    message: undefined,
    detail: combineErrorDetails(problem.message, problem.detail),
  });
}

/**
 * Converts a caught client/transport failure into the unified error-body contract without depending on a host's
 * concrete HTTP error class. Attached or payload-carried unified bodies win; technical 5xx exception text stays in
 * collapsed detail.
 */
export function platformErrorBodyFromCaught(reason: unknown, fallbackCode = "READ_FAILED"): PlatformErrorBody {
  const object = reason && typeof reason === "object" ? reason as {
    problem?: unknown;
    payload?: { error?: unknown };
    code?: unknown;
    status?: unknown;
    name?: unknown;
  } : undefined;
  const attached = object ? parsePlatformErrorBody(object.problem) ?? parsePlatformErrorBody(object.payload?.error) : null;
  if (attached) {
    return object?.status === 504 ? normalizeGatewayTimeoutErrorBody(attached) : attached;
  }
  const parsed = parsePlatformErrorBody(reason);
  if (parsed) return parsed;
  const exceptionName = typeof object?.name === "string" ? object.name : undefined;
  if (reason instanceof TypeError || reason instanceof SyntaxError
    || exceptionName === "TypeError" || exceptionName === "SyntaxError" || exceptionName === "AbortError") {
    const detail = reason instanceof Error ? reason.message : String((reason as { message?: unknown })?.message ?? reason);
    return createPlatformErrorBody({ code: "NETWORK_UNREACHABLE", detail });
  }
  const status = typeof object?.status === "number" ? object.status : undefined;
  const code = status === 504
    ? "GATEWAY_TIMEOUT"
    : typeof object?.code === "string" && object.code.trim()
      ? object.code.trim()
      : status === 409
        ? "GRAPH_VERSION_CHANGED"
        : fallbackCode;
  const text = reason instanceof Error ? reason.message : String(reason);
  if (status !== undefined && status >= 500) {
    return createPlatformErrorBody({ code, detail: text });
  }
  return createPlatformErrorBody({ code, message: text });
}
