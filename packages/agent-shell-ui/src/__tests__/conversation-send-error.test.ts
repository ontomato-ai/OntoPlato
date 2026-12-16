import { describe, expect, it } from "vitest";
import { createPlatformErrorBody } from "@ontomato/contracts/error-body";
import { conversationSendErrorDisplayLabels, conversationSendErrorHeadline } from "../conversation-send-error";

const labels = {
  sendFailed: "Message was not sent.",
  sendNetworkUnreachable: "Could not connect to the service. Try again later.",
  sendOutcomeUnknown: "The message outcome is unknown.",
  errorDetails: {
    genericMessage: "Request failed.",
    codeLabel: "Error code",
    correlationIdLabel: "Correlation ID",
    showDetails: "Technical details",
    hideDetails: "Hide technical details",
    copyDetails: "Copy details",
    copied: "Copied",
  },
};

describe("conversation send error display", () => {
  it("uses the localized network headline and never exposes the raw network exception as the message", () => {
    const body = createPlatformErrorBody({ code: "NETWORK_UNREACHABLE", detail: "Failed to fetch" });
    expect(conversationSendErrorHeadline(body, labels)).toBe(labels.sendNetworkUnreachable);
    expect(body.message).toBeUndefined();
    expect(conversationSendErrorDisplayLabels(body, labels).genericMessage).toBe(labels.sendNetworkUnreachable);
    expect(conversationSendErrorHeadline(body, labels)).not.toContain("Failed to fetch");
  });

  it("keeps explicit owner messages and otherwise falls back to the localized outcome headline", () => {
    const owner = createPlatformErrorBody({ code: "UPSTREAM_UNAVAILABLE", message: "Assistant service is temporarily unavailable." });
    expect(conversationSendErrorHeadline(owner, labels)).toBe(owner.message);
    expect(conversationSendErrorHeadline(createPlatformErrorBody({ code: "SEND_FAILED" }), labels)).toBe(labels.sendFailed);
    expect(conversationSendErrorHeadline(createPlatformErrorBody({ code: "ACTION_OUTCOME_UNKNOWN" }), labels)).toBe(labels.sendOutcomeUnknown);
    expect(conversationSendErrorHeadline(createPlatformErrorBody({ code: "GATEWAY_TIMEOUT", detail: "<html>504</html>" }), labels)).toBe(labels.sendOutcomeUnknown);
  });
});
