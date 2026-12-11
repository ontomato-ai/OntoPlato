import {
  createPlatformErrorBody,
  errorBodyParamsSchema,
  parsePlatformErrorBody,
  platformFieldErrorSchema,
  type ErrorBodyParams,
  type PlatformErrorBody,
  type PlatformFieldError,
} from "@ontomato/contracts/error-body";
import { getServiceLogContext } from "@ontomato/service-logging";
import { DatabaseError as PgDatabaseError } from "pg";
import { ZodError, type ZodIssue } from "zod";
import { getRequestId } from "../logging/log-context";
import { HttpError } from "./errors";

export type UpstreamErrorSource = "java" | "praxis" | "workbench";

export interface NormalizeErrorOptions {
  status?: number;
  correlationId?: string;
  source?: UpstreamErrorSource;
  /** When true, forces the message into `detail` and omits `message` (tier-3 fallback). */
  treatAsTechnical?: boolean;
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

function isLikelyTechnicalErrorText(text: string): boolean {
  const trimmed = text.trim();
  if (!trimmed) return false;
  return TECHNICAL_TEXT_PATTERNS.some((pattern) => pattern.test(trimmed));
}

const PG_SQLSTATE_PATTERN = /^[0-9A-Z]{5}$/;

/**
 * Type-based check for Workbench's own PostgreSQL (`pg`) driver exceptions (walking the `cause` chain).
 * Java owns redaction of its JDBC/DataAccess exceptions before they reach Workbench.
 */
export function isPgDatabaseError(error: unknown): boolean {
  const visited = new Set<unknown>();
  let current: unknown = error;
  while (current && typeof current === "object" && !visited.has(current)) {
    visited.add(current);
    if (current instanceof PgDatabaseError) return true;
    if (current instanceof Error) {
      const candidate = current as Error & Record<string, unknown>;
      if (
        typeof candidate.code === "string" &&
        PG_SQLSTATE_PATTERN.test(candidate.code) &&
        typeof candidate.severity === "string" &&
        (typeof candidate.routine === "string" ||
          typeof candidate.schema === "string" ||
          typeof candidate.table === "string" ||
          typeof candidate.column === "string" ||
          typeof candidate.constraint === "string" ||
          typeof candidate.file === "string" ||
          typeof candidate.position === "string")
      ) {
        return true;
      }
    }
    current = (current as { cause?: unknown }).cause;
  }
  return false;
}

/** Maps a Zod validation issue into the unified `PlatformFieldError` shape. */
export function zodIssuesToFieldErrors(issues: readonly ZodIssue[]): PlatformFieldError[] {
  return issues.map((issue) => ({
    field: issue.path.length > 0 ? issue.path.join(".") : "/",
    code: issue.code,
    ...(issue.message.trim() ? { message: issue.message.trim() } : {}),
  }));
}

/** Maps an HTTP status code to a stable machine-readable fallback code. */
export function defaultCodeForStatus(status: number, source?: UpstreamErrorSource): string {
  if (status === 401) return "UNAUTHORIZED";
  if (status === 403) return "FORBIDDEN";
  if (status === 404) return "NOT_FOUND";
  if (status === 409) return "CONFLICT";
  if (status === 422) return "VALIDATION_ERROR";
  if (status >= 400 && status < 500) return "BAD_REQUEST";
  if (status === 502 || status === 503 || status === 504) {
    return source === "praxis" ? "PRAXIS_UNAVAILABLE" : "UPSTREAM_UNAVAILABLE";
  }
  return "INTERNAL_ERROR";
}

function activeCorrelationId(explicit?: string): string | undefined {
  const candidates = [explicit, getRequestId(), getServiceLogContext().correlationId];
  for (const candidate of candidates) {
    if (typeof candidate === "string" && candidate.trim()) return candidate.trim();
  }
  return undefined;
}

function asNonEmptyString(value: unknown): string | undefined {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}

function asParams(value: unknown): ErrorBodyParams | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) return undefined;
  const parsed = errorBodyParamsSchema.safeParse(value);
  return parsed.success && Object.keys(parsed.data).length > 0 ? parsed.data : undefined;
}

function asFieldErrors(value: unknown): PlatformFieldError[] | undefined {
  if (!Array.isArray(value) || value.length === 0) return undefined;
  const parsed: PlatformFieldError[] = [];
  for (const item of value) {
    const checked = platformFieldErrorSchema.safeParse(item);
    if (checked.success) parsed.push(checked.data);
  }
  return parsed.length > 0 ? parsed : undefined;
}

function extractRawCode(record: Record<string, unknown>, status?: number): string | undefined {
  const direct = asNonEmptyString(record.code);
  if (direct) return direct;
  if (record.error && typeof record.error === "object" && !Array.isArray(record.error)) {
    const nested = asNonEmptyString((record.error as Record<string, unknown>).code);
    if (nested) return nested;
  }
  if (typeof record.code === "number" && Number.isFinite(record.code) && record.code !== 0) {
    if (record.code === status) return undefined;
    return `HTTP_${record.code}`;
  }
  return undefined;
}

function extractRawMessage(record: Record<string, unknown>): string | undefined {
  if (record.error && typeof record.error === "object" && !Array.isArray(record.error)) {
    const nested = asNonEmptyString((record.error as Record<string, unknown>).message);
    if (nested) return nested;
  }
  return (
    asNonEmptyString(record.message) ??
    asNonEmptyString(record.msg) ??
    asNonEmptyString(record.reason) ??
    asNonEmptyString(record.error) ??
    asNonEmptyString(record.title)
  );
}

function extractRawDetail(record: Record<string, unknown>): string | undefined {
  const direct = asNonEmptyString(record.detail);
  if (direct) return direct;
  if (record.error && typeof record.error === "object" && !Array.isArray(record.error)) {
    const nested = asNonEmptyString((record.error as Record<string, unknown>).detail);
    if (nested) return nested;
  }
  return undefined;
}

function shouldDemoteToDetail(text: string | undefined, status: number, treatAsTechnical?: boolean): boolean {
  if (!text) return false;
  if (treatAsTechnical) return true;
  if (status >= 500) return true;
  if (isLikelyTechnicalErrorText(text)) return true;
  if (GENERIC_UPSTREAM_TITLES.has(text.toLowerCase())) return true;
  return false;
}

/**
 * Normalizes any Java DataEngine, Praxis, Zod, HttpError, `pg.DatabaseError`, or raw Error payload
 * into the unified `@ontomato/contracts/error-body` contract at the Workbench boundary.
 */
export function normalizeErrorBody(input: unknown, options: NormalizeErrorOptions = {}): PlatformErrorBody {
  const status =
    options.status ??
    (input instanceof HttpError
      ? input.status
      : input instanceof ZodError
        ? 400
        : typeof (input as { status?: unknown } | null)?.status === "number"
          ? ((input as { status: number }).status)
          : 500);
  const correlationId = activeCorrelationId(
    options.correlationId ??
      (input && typeof input === "object" ? asNonEmptyString((input as Record<string, unknown>).correlationId) : undefined),
  );

  // Redact Workbench's own PostgreSQL driver errors before any text can reach `message` or `detail`.
  if (isPgDatabaseError(input)) {
    return createPlatformErrorBody({
      code: "DATABASE_ERROR",
      correlationId,
    });
  }

  // Already conforms to the unified contract.
  const alreadyUnified = parsePlatformErrorBody(input);
  if (alreadyUnified) {
    const demote = shouldDemoteToDetail(alreadyUnified.message, status, options.treatAsTechnical);
    return createPlatformErrorBody({
      code: alreadyUnified.code,
      message: demote ? undefined : alreadyUnified.message,
      params: alreadyUnified.params,
      correlationId: alreadyUnified.correlationId ?? correlationId,
      detail: alreadyUnified.detail ?? (demote ? alreadyUnified.message : undefined),
      fieldErrors: alreadyUnified.fieldErrors,
    });
  }

  if (input instanceof ZodError) {
    return createPlatformErrorBody({
      code: "VALIDATION_ERROR",
      correlationId,
      fieldErrors: zodIssuesToFieldErrors(input.issues),
    });
  }

  if (input instanceof HttpError) {
    const attached = parsePlatformErrorBody((input as { problem?: unknown }).problem);
    if (attached) {
      return normalizeErrorBody(attached, { ...options, status, correlationId });
    }
    const code = input.code?.trim() || defaultCodeForStatus(status, options.source);
    const demote = shouldDemoteToDetail(input.message, status, options.treatAsTechnical);
    const extraDetail =
      typeof input.details === "string"
        ? input.details
        : input.details && typeof input.details === "object" && "detail" in input.details
          ? asNonEmptyString((input.details as Record<string, unknown>).detail)
          : undefined;
    const params =
      input.params ??
      (input.details && typeof input.details === "object" && "params" in input.details
        ? asParams((input.details as Record<string, unknown>).params)
        : undefined);
    const fieldErrors = input.fieldErrors ?? asFieldErrors(input.details);
    return createPlatformErrorBody({
      code,
      message: demote ? undefined : input.message,
      params,
      correlationId,
      detail: extraDetail ?? (demote ? input.message : undefined),
      fieldErrors,
    });
  }

  if (input instanceof Error) {
    const code =
      asNonEmptyString((input as { code?: unknown }).code) ?? defaultCodeForStatus(status, options.source);
    const demote = shouldDemoteToDetail(input.message, status, options.treatAsTechnical);
    return createPlatformErrorBody({
      code,
      message: demote ? undefined : input.message,
      correlationId,
      detail: demote ? input.message : undefined,
    });
  }

  if (input && typeof input === "object" && !Array.isArray(input)) {
    const record = input as Record<string, unknown>;
    const nestedUnified = parsePlatformErrorBody(record.error);
    if (nestedUnified) {
      return normalizeErrorBody(nestedUnified, { ...options, status, correlationId });
    }
    const code = extractRawCode(record, status) ?? defaultCodeForStatus(status, options.source);
    const rawMessage = extractRawMessage(record);
    const rawDetail = extractRawDetail(record);
    const params = asParams(record.params);
    const fieldErrors = asFieldErrors(record.fieldErrors);
    const demote = shouldDemoteToDetail(rawMessage, status, options.treatAsTechnical);
    const fallbackDetail =
      rawDetail ??
      (demote ? rawMessage : undefined) ??
      (!rawMessage && status >= 500 ? JSON.stringify(record) : undefined);
    return createPlatformErrorBody({
      code,
      message: demote ? undefined : rawMessage,
      params,
      correlationId,
      detail: fallbackDetail,
      fieldErrors,
    });
  }

  const rawText = typeof input === "string" ? input.trim() : String(input ?? "").trim();
  const demote = shouldDemoteToDetail(rawText, status, options.treatAsTechnical);
  return createPlatformErrorBody({
    code: defaultCodeForStatus(status, options.source),
    message: demote ? undefined : rawText || undefined,
    correlationId,
    detail: demote ? rawText : undefined,
  });
}

/**
 * Reads a non-2xx upstream Response (Java DataEngine or Praxis) and converts it into a unified
 * `PlatformErrorBody`, preserving reader-facing messages and moving raw/5xx diagnostics into `detail`.
 */
export async function normalizeUpstreamErrorResponse(
  upstreamRes: globalThis.Response,
  options: Omit<NormalizeErrorOptions, "status"> = {},
): Promise<PlatformErrorBody> {
  const status = upstreamRes.status;
  const headerCorrelation =
    upstreamRes.headers.get("x-correlation-id") ?? upstreamRes.headers.get("x-request-id") ?? undefined;
  const contentType = (upstreamRes.headers.get("content-type") || "").toLowerCase();
  const text = (await upstreamRes.text()).trim();
  if (contentType.includes("json") || text.startsWith("{")) {
    try {
      const parsed: unknown = JSON.parse(text);
      return normalizeErrorBody(parsed, {
        ...options,
        status,
        correlationId: options.correlationId ?? headerCorrelation,
      });
    } catch {
      // Fall through to raw text handling below.
    }
  }
  return normalizeErrorBody(text || `HTTP ${status}`, {
    ...options,
    status,
    correlationId: options.correlationId ?? headerCorrelation,
    treatAsTechnical: status >= 500 || isLikelyTechnicalErrorText(text) || text.startsWith("<"),
  });
}
