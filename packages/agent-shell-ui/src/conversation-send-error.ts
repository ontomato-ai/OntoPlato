import type { PlatformErrorBody } from "@ontomato/contracts/error-body";
import type { ErrorDisplayLabels } from "@ontomato/foundation-ui/data-state";
import type { ShellLabels } from "./types";

type ConversationSendErrorLabels = Pick<ShellLabels, "sendFailed" | "sendOutcomeUnknown" | "sendNetworkUnreachable" | "errorDetails">;

/** The reader-facing headline for a conversation send failure, localized by the failure's machine-readable kind. */
export function conversationSendErrorHeadline(error: PlatformErrorBody, labels: ConversationSendErrorLabels): string {
  if (error.message) return error.message;
  if (error.code === "NETWORK_UNREACHABLE" && labels.sendNetworkUnreachable) return labels.sendNetworkUnreachable;
  if (error.code === "ACTION_OUTCOME_UNKNOWN" && labels.sendOutcomeUnknown) return labels.sendOutcomeUnknown;
  return labels.sendFailed ?? labels.errorDetails?.genericMessage ?? "Request failed. Please try again.";
}

/** Labels for the shared error details component showing one conversation send failure. */
export function conversationSendErrorDisplayLabels(
  error: PlatformErrorBody,
  labels: ConversationSendErrorLabels,
): Partial<ErrorDisplayLabels> {
  return {
    ...labels.errorDetails,
    genericMessage: conversationSendErrorHeadline(error, labels),
  };
}

const callerOwnedSendInputs = new WeakSet<object>();

export function claimConversationSendError(input: Record<string, unknown>) {
  callerOwnedSendInputs.add(input);
}

export function conversationSendErrorOwnedByCaller(input: Readonly<Record<string, unknown>>) {
  return callerOwnedSendInputs.has(input);
}
