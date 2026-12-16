import type { PanelOperationOutcome } from "@ontomato/contracts/panel-agent";
import { createPlatformErrorBody, isLikelyTechnicalPlatformErrorText, type PlatformErrorBody } from "@ontomato/contracts/error-body";

export type PanelOperationOutcomeError = Error & {
  code?: string;
  problem?: PlatformErrorBody;
};


/** Converts a preparation/confirmation refusal before dispatch, keeping its machine-readable code with its owner message. */
export function panelOperationNotDispatchedError(response: { code: string; message: string }): PanelOperationOutcomeError {
  const problem = createPlatformErrorBody({ code: response.code, message: response.message });
  return Object.assign(new Error(response.message), { code: response.code, problem });
}

/**
 * Converts a dispatched owner outcome into the error one caller can hand to `errorBodyFromCaught`.
 * A structured owner error keeps its own message semantics: when it omits `message`, shared UI uses its
 * localized fallback rather than treating the outcome's diagnostic summary as reader copy. An unknown outcome
 * is never described as safely unsent; its diagnostic goes to collapsed detail.
 */
function splitUnknownDiagnostic(message: string | undefined): { detail?: string; correlationId?: string } {
  const trimmed = message?.trim();
  if (!trimmed) return {};
  const match = /\ncorrelationId:\s*(\S+)\s*$/.exec(trimmed);
  if (!match) return { detail: trimmed };
  const detail = trimmed.slice(0, match.index).trim();
  return {
    ...(detail ? { detail } : {}),
    correlationId: match[1],
  };
}

export function panelOperationOutcomeError(
  outcome: PanelOperationOutcome | null | undefined,
  fallbackMessage: string,
  unknownMessage: string,
): PanelOperationOutcomeError {
  if (!outcome || outcome.kind === "unknown") {
    const diagnostic = outcome?.kind === "unknown" ? splitUnknownDiagnostic(outcome.message) : {};
    const problem = createPlatformErrorBody({
      code: "ACTION_OUTCOME_UNKNOWN",
      message: unknownMessage,
      correlationId: diagnostic.correlationId,
      detail: diagnostic.detail,
    });
    return Object.assign(new Error(unknownMessage), { code: problem.code, problem });
  }
  const text = "message" in outcome && typeof outcome.message === "string" ? outcome.message : fallbackMessage;
  const err = new Error(text) as PanelOperationOutcomeError;
  if ("code" in outcome && typeof outcome.code === "string") err.code = outcome.code;
  if (outcome.kind === "refusal" || outcome.kind === "failure") {
    err.problem = outcome.error ?? (isLikelyTechnicalPlatformErrorText(text)
      ? createPlatformErrorBody({ code: outcome.code, detail: text })
      : undefined);
  }
  return err;
}
