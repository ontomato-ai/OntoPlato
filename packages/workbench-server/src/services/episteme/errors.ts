import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";

const NODE_EPISTEME_ERROR_CODES = new Set([
  "KNOWLEDGE_UPLOAD_LIMIT",
  "KNOWLEDGE_INVALID_RESPONSE",
  "KNOWLEDGE_ACTION_FORBIDDEN",
  "KNOWLEDGE_UPLOAD_INVALID",
  "KNOWLEDGE_NEW_VERSION_SINGLE_FILE",
  "INGESTION_INCOMPLETE",
  "PARSER_FILE_LIMIT",
  "PARSER_FORMAT_UNSUPPORTED",
  "PARSER_EMPTY_DOCUMENT",
  "PARSER_DEPENDENCY_MISSING",
  "PARSER_FAILED",
] as const);

export type EpistemeErrorCode = typeof NODE_EPISTEME_ERROR_CODES extends Set<infer T> ? T : never;

export function epistemeMessage(code: EpistemeErrorCode, locale?: string | null): string {
  return tForLocale(locale ?? undefined, `episteme.errors.${code}`);
}

export function epistemeError(
  status: number,
  code: EpistemeErrorCode,
  locale?: string | null,
  details?: unknown,
): HttpError {
  return new HttpError(status, epistemeMessage(code, locale), code, details);
}

/**
 * Resolves the reader-language failure message for a version row:
 * - Java-owned EPISTEME_* codes arrive already localized in `processing_error` and are passed through verbatim.
 * - Node-owned PARSER_* / KNOWLEDGE_* codes stored in `processing_error_code` are translated here once.
 */
export function versionProcessingError(version: Record<string, unknown>, locale?: string | null): string | null {
  if (typeof version.processing_error === "string" && version.processing_error.trim()) {
    return version.processing_error;
  }
  const code = typeof version.processing_error_code === "string" ? version.processing_error_code.trim() : "";
  if (code && NODE_EPISTEME_ERROR_CODES.has(code as EpistemeErrorCode)) {
    return epistemeMessage(code as EpistemeErrorCode, locale);
  }
  return null;
}
