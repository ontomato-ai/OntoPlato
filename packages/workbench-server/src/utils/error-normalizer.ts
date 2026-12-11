import {
  createPlatformErrorBody,
  errorBodyParamsSchema,
  isLikelyTechnicalErrorText,
  parsePlatformErrorBody,
  type ErrorBodyParams,
  type PlatformErrorBody,
} from "@ontomato/contracts/error-body";
import { getServiceLogContext } from "@ontomato/service-logging";
import { ZodError } from "zod";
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

const DATABASE_DIAGNOSTIC_PATTERNS: readonly RegExp[] = [
  /\bSELECT\b[\s\S]{1,300}\bFROM\b/,
  /\bselect\s+(?:distinct\s+)?(?:\*|[\w."`]+\s*,|[\w."`]+\s*\([^)]*\)|"[^"]+"|[\w."`]+\s+from\s+["`\w.]+\s+(?:where|join|left|right|inner|order|group|limit|as\b))/i,
  /\bINSERT\s+INTO\b/i,
  /\bUPDATE\s+(?:ONLY\s+)?["`\w.]+\s+SET\b/i,
  /\bDELETE\s+FROM\b/i,
  /\bSQLState\b/i,
  /\b(?:PSQLException|SQLException|SQLSyntaxErrorException|SQLIntegrityConstraintViolationException|PersistenceException)\b/,
  /\b(?:DataAccessException|BadSqlGrammarException|DataIntegrityViolationException|DuplicateKeyException|UncategorizedSQLException|JdbcSQL\w*Exception)\b/,
  /\b(?:PreparedStatementCallback|StatementCallback|JdbcTemplate)\b/,
  /\bvalue\s+too\s+long\s+for\s+type\b/i,
  /\bcharacter\s+varying\s*\(/i,
  /\bviolates\s+(?:unique|foreign\s+key|not-null|check)\s+constraint\b/i,
  /\brelation\s+"[^"]+"/i,
  /\bcolumn\s+"[^"]+"\s+(?:of\s+relation|does\s+not\s+exist)/i,
];

const GENERIC_DATABASE_OVERRIDE_CODES = new Set([
  "INTERNAL_ERROR",
  "BAD_REQUEST",
  "UPSTREAM_UNAVAILABLE",
  "PRAXIS_UNAVAILABLE",
  "CONFLICT",
  "UNPROCESSABLE_ENTITY",
  "UNKNOWN_ERROR",
  "ONTOLOGY_QUERY_FAILED",
]);

/**
 * Returns true when an error text contains SQL statements, JDBC/DAO exception names, or
 * database schema/constraint diagnostics that must never be surfaced in `message` or `detail`.
 */
export function containsDatabaseDiagnosticText(text: string | undefined): boolean {
  if (!text) return false;
  const trimmed = text.trim();
  if (!trimmed) return false;
  return DATABASE_DIAGNOSTIC_PATTERNS.some((pattern) => pattern.test(trimmed));
}

function resolveDatabaseErrorCode(code: string | undefined): string {
  const trimmed = code?.trim();
  if (!trimmed || GENERIC_DATABASE_OVERRIDE_CODES.has(trimmed) || /^HTTP_\d{3}$/.test(trimmed)) {
    return "DATABASE_ERROR";
  }
  return trimmed;
}

function finalizeErrorBody(
  body: PlatformErrorBody,
  ...diagnosticCandidates: readonly (string | undefined)[]
): PlatformErrorBody {
  if ([body.message, body.detail, ...diagnosticCandidates].some((text) => containsDatabaseDiagnosticText(text))) {
    return createPlatformErrorBody({
      code: resolveDatabaseErrorCode(body.code),
      correlationId: body.correlationId,
    });
  }
  return body;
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
 * Normalizes any Java DataEngine, Praxis, Zod, HttpError, or raw Error payload into the unified
 * `@ontomato/contracts/error-body` contract at the Workbench boundary.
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

  // Already conforms to the unified contract.
  const alreadyUnified = parsePlatformErrorBody(input);
  if (alreadyUnified) {
    const demote = shouldDemoteToDetail(alreadyUnified.message, status, options.treatAsTechnical);
    return finalizeErrorBody(
      createPlatformErrorBody({
        code: alreadyUnified.code,
        message: demote ? undefined : alreadyUnified.message,
        params: alreadyUnified.params,
        correlationId: alreadyUnified.correlationId ?? correlationId,
        detail: alreadyUnified.detail ?? (demote ? alreadyUnified.message : undefined),
      }),
      alreadyUnified.message,
      alreadyUnified.detail,
    );
  }

  if (input instanceof ZodError) {
    const issueSummary = input.issues
      .map((issue) => `${issue.path.length ? `/${issue.path.join("/")}` : "/"}: ${issue.message}`)
      .join("; ");
    return createPlatformErrorBody({
      code: "INVALID_REQUEST",
      correlationId,
      detail: issueSummary || input.message,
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
      input.details && typeof input.details === "object" && "params" in input.details
        ? asParams((input.details as Record<string, unknown>).params)
        : undefined;
    return finalizeErrorBody(
      createPlatformErrorBody({
        code,
        message: demote ? undefined : input.message,
        params,
        correlationId,
        detail: extraDetail ?? (demote ? input.message : undefined),
      }),
      input.message,
      extraDetail,
    );
  }

  if (input instanceof Error) {
    const code =
      asNonEmptyString((input as { code?: unknown }).code) ?? defaultCodeForStatus(status, options.source);
    const demote = shouldDemoteToDetail(input.message, status, options.treatAsTechnical);
    return finalizeErrorBody(
      createPlatformErrorBody({
        code,
        message: demote ? undefined : input.message,
        correlationId,
        detail: demote ? input.message : undefined,
      }),
      input.message,
    );
  }

  if (input && typeof input === "object" && !Array.isArray(input)) {
    const record = input as Record<string, unknown>;
    const nestedProblem = parsePlatformErrorBody(record.problem);
    if (nestedProblem) {
      return normalizeErrorBody(nestedProblem, { ...options, status, correlationId });
    }
    const code = extractRawCode(record, status) ?? defaultCodeForStatus(status, options.source);
    const rawMessage = extractRawMessage(record);
    const rawDetail = extractRawDetail(record);
    const params = asParams(record.params);
    const demote = shouldDemoteToDetail(rawMessage, status, options.treatAsTechnical);
    const fallbackDetail =
      rawDetail ??
      (demote ? rawMessage : undefined) ??
      (!rawMessage && status >= 500 ? JSON.stringify(record) : undefined);
    return finalizeErrorBody(
      createPlatformErrorBody({
        code,
        message: demote ? undefined : rawMessage,
        params,
        correlationId,
        detail: fallbackDetail,
      }),
      rawMessage,
      rawDetail,
      fallbackDetail,
    );
  }

  const rawText = typeof input === "string" ? input.trim() : String(input ?? "").trim();
  const demote = shouldDemoteToDetail(rawText, status, options.treatAsTechnical);
  return finalizeErrorBody(
    createPlatformErrorBody({
      code: defaultCodeForStatus(status, options.source),
      message: demote ? undefined : rawText || undefined,
      correlationId,
      detail: demote ? rawText : undefined,
    }),
    rawText,
  );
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
