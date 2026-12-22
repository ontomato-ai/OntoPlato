import { ApiRequestError } from "@ontomato/platform-core/utils/api";

/** Why an add-to-dashboard request failed: the server's code and its message, verbatim. */
export type CardError = { code: string | null; message: string };

export function cardError(error: unknown): CardError {
  if (error instanceof ApiRequestError) return { code: error.code ?? null, message: error.message };
  return { code: null, message: error instanceof Error ? error.message : String(error) };
}

const HEADLINED = new Set([
  "CARD_OUTPUT_MISMATCH",
  "METRIC_UNAVAILABLE",
  "METRIC_SPEC_CHANGED",
  "METRIC_REQUERY_REQUIRED",
  "UNSUPPORTED_DATASET_RECIPE",
  "DASHBOARD_PLAN_INVALID",
  "INVALID_METRIC_RESPONSE",
  "INVALID_CARD_DATA",
  "METRIC_REFERENCE_REQUIRED",
  "INVALID_CHART_FILE",
  "CREATE_FORBIDDEN",
]);

const SETTLEMENT_FAILURE_CODES = new Set([
  "INVALID_RESULT",
  "INVALID_RESULT_PATH",
  "MISSING_RESULT",
  "AGENT_STOPPED",
]);

/** What a known code means for the reader (e.g. ask the question again), shown above the server's own message. */
export function cardErrorHeadline(error: CardError, t: (key: string) => string): string | null {
  if (error.code === null) return null;
  if (HEADLINED.has(error.code)) return t(`dashboard.cardErrors.${error.code}`);
  if (SETTLEMENT_FAILURE_CODES.has(error.code)) return t("dashboard.cardErrors.METRIC_SETTLEMENT_FAILED");
  return null;
}

function isLocalizedUserMessage(message: string, locale: string): boolean {
  const trimmed = message.trim();
  if (!trimmed) return false;
  if (locale.toLowerCase().startsWith("en")) return true;
  // In non-English UIs, raw ASCII-only backend exceptions (e.g. "filePaths must list files under outputs/")
  // must not be exposed verbatim to users.
  return Array.from(trimmed).some((char) => char.charCodeAt(0) > 0x7f);
}

/** Localized headline and optional detail for Add-to-Dashboard dialogs; never dumps raw English in non-English UIs. */
export function dialogErrorSummary(
  error: CardError,
  t: (key: string) => string,
  locale: string,
): { headline: string; detail: string | null } {
  const headline = cardErrorHeadline(error, t);
  const message = error.message.trim();
  const localizedDetail = isLocalizedUserMessage(message, locale) ? message : null;
  if (headline) {
    return {
      headline,
      detail: localizedDetail && localizedDetail !== headline ? localizedDetail : null,
    };
  }
  return {
    headline: localizedDetail ?? t("dashboard.cardErrors.ADD_TO_DASHBOARD_FAILED"),
    detail: null,
  };
}
