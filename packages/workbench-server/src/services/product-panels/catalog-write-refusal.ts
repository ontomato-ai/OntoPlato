import { tForLocale } from "../../i18n";
import { createLogger } from "../../logging/logger";
import { BackendResponseError } from "../../utils/backend-client";
import type { HttpError } from "../../utils/errors";
import { ownerEnvelopeSchema, ownerWriteFailure } from "./data-query-operations";
import { httpRefusal } from "./local-operations";
import type { SinglePanelOperationOutcome } from "./server-operations";

const logger = createLogger("product-catalog-operations");

/**
 * A Java owner's refusal keeps the fields it names, at the panel form's own paths. A refusal body that cannot be read as
 * the owner's refusal is reported as such, with the raw body logged, rather than passing for an ordinary refusal.
 */
function ownerRefusal(error: BackendResponseError, locale?: string): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  let body: unknown;
  try { body = JSON.parse(error.detail); } catch { return unreadable(error, locale); }
  if (typeof body !== "object" || body === null) return unreadable(error, locale);
  if (!("errors" in body)) return httpRefusal(error, error.code ?? "PRODUCT_WRITE_REFUSED");
  const envelope = ownerEnvelopeSchema.safeParse({ ...body, success: false });
  if (!envelope.success) return unreadable(error, locale);
  try {
    const outcome = ownerWriteFailure(envelope.data, "PRODUCT_WRITE_REFUSED", error.message, error);
    if (outcome.kind !== "refusal") return unreadable(error, locale);
    if (!outcome.errors) return outcome;
    // The owner names a field under its form values (/values/...); the panel form addresses the field itself.
    const errors = outcome.errors.map(item => ({ ...item, field: item.field.replace(/^\/values(?=\/)/, "") }));
    return { ...outcome, errors };
  } catch {
    return unreadable(error, locale);
  }
}

function unreadable(error: BackendResponseError, locale?: string): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  logger.warn(
    `An application owner refused a write with an unreadable refusal body status=${error.status} code=${error.code ?? "none"} bodyBytes=${Buffer.byteLength(error.detail, "utf8")}`,
    error,
  );
  // The reader is told in their language; technical details stay out of the UI response.
  return { kind: "refusal", code: "OWNER_REFUSAL_UNREADABLE", message: tForLocale(locale, "panels.productCatalog.ownerRefusalUnreadable") };
}

export function catalogWriteRefusal(error: HttpError, locale?: string): Extract<SinglePanelOperationOutcome, { kind: "refusal" }> {
  if (error instanceof BackendResponseError) return ownerRefusal(error, locale);
  const refusal = httpRefusal(error, error.code ?? "PRODUCT_WRITE_REFUSED");
  return {
    ...refusal,
    ...(error.code === "PANEL_PORT_MISMATCH" && {
      errors: [{ field: "/manifest/members", code: "invalid_format", message: refusal.message }],
    }),
  };
}
