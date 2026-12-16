import { tForLocale } from "../../i18n";
import { HttpError } from "../../utils/errors";

export type EpistemeErrorCode =
  | "KNOWLEDGE_EDITOR_CONFIGURATION"
  | "KNOWLEDGE_EDITOR_UNAVAILABLE"
  | "KNOWLEDGE_EDITOR_FORMAT"
  | "KNOWLEDGE_EDITOR_LIMIT"
  | "KNOWLEDGE_EDITOR_INCOMPATIBLE"
  | "KNOWLEDGE_UPLOAD_LIMIT"
  | "KNOWLEDGE_INVALID_RESPONSE"
  | "KNOWLEDGE_ACTION_FORBIDDEN"
  | "KNOWLEDGE_UPLOAD_INVALID"
  | "KNOWLEDGE_NEW_VERSION_SINGLE_FILE"
  | "INGESTION_INCOMPLETE"
  | "PARSER_FILE_LIMIT"
  | "PARSER_FORMAT_UNSUPPORTED"
  | "PARSER_EMPTY_DOCUMENT"
  | "PARSER_DEPENDENCY_MISSING"
  | "PARSER_FAILED"
  | "KNOWLEDGE_RETRY_UNAVAILABLE"
  | "KNOWLEDGE_ACCESS_UNAVAILABLE"
  | "RERANK_INVALID";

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
  const code = version.processing_error_code as string | null;
  if (!code || code.startsWith("EPISTEME_")) return (version.processing_error as string | undefined) ?? null;
  return epistemeMessage(code as EpistemeErrorCode, locale);
}

/** Translate known refusals without changing authorization or hiding unrelated failures. */
export function localizedKnowledgeError(error: unknown, locale?: string): unknown {
  if (!(error instanceof Error)) return error;
  if (/Ontology class not found in the current query scope: episteme_/.test(error.message))
    return epistemeError(error instanceof HttpError ? error.status : 404, "KNOWLEDGE_ACCESS_UNAVAILABLE", locale);
  if ((error instanceof HttpError && error.code === "RERANK_INVALID") || error.message === "Invalid relevance scores")
    return epistemeError(422, "RERANK_INVALID", locale);
  return error;
}
