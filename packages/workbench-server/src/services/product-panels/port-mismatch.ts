import { tForLocale } from "../../i18n";

export type PortMismatchIssue =
  | { code: "operationRequiresDomainAction"; params: { operation: string } }
  | { code: "operationUnavailable"; params: { operation: string; operationId: string } }
  | { code: "operationUnavailableReason"; params: { operation: string; operationId: string; reason: string } }
  | { code: "operationTargetType"; params: { operation: string; expectedType: string } }
  | { code: "operationNoTarget"; params: { operation: string } }
  | { code: "operationNeedsTargetOrCreateForm"; params: { operation: string } }
  | { code: "operationMissingInput"; params: { operation: string; input: string } }
  | { code: "operationParamMissingInput"; params: { operation: string; param: string; input: string } }
  | { code: "operationMissingDraftSlot"; params: { operation: string } }
  | { code: "candidateInputMissing"; params: { input: string } }
  | { code: "candidateInputUncovered"; params: { input: string; types: string } }
  | { code: "componentUnavailable"; params: { componentId: string } }
  | { code: "invalidReadParameterState"; params: { param: string } }
  | { code: "inputNotExposed"; params: { input: string } }
  | { code: "inputNoSource"; params: { input: string } }
  | { code: "inputTypeMismatch"; params: { input: string } }
  | { code: "outputTypeMismatch"; params: { output: string } }
  | { code: "dataMissingParam"; params: { data: string; param: string } };

export function formatPortMismatchIssue(issue: PortMismatchIssue, locale?: string): string {
  return tForLocale(locale, `panels.portMismatch.${issue.code}`, issue.params);
}

export function formatPanelMemberPortMismatch(slot: string, issue: PortMismatchIssue, locale?: string): string {
  return tForLocale(locale, "panels.portMismatch.panelMember", {
    slot,
    issue: formatPortMismatchIssue(issue, locale),
  });
}

export function formatPersonalPlacementPortMismatch(slot: string, issue: PortMismatchIssue, locale?: string): string {
  return tForLocale(locale, "panels.portMismatch.personalPlacement", {
    slot,
    issue: formatPortMismatchIssue(issue, locale),
  });
}

export function formatProjectionOperationMismatch(id: string, issue: PortMismatchIssue, locale?: string): string {
  return tForLocale(locale, "panels.portMismatch.projectionOperation", {
    id,
    issue: formatPortMismatchIssue(issue, locale),
  });
}

export function formatConnectedPortInUse(issue: PortMismatchIssue, locale?: string): string {
  return tForLocale(locale, "panels.portMismatch.connectedInUse", {
    issue: formatPortMismatchIssue(issue, locale),
  });
}
