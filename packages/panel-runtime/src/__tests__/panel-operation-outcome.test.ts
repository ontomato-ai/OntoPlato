import { describe, expect, it } from "vitest";
import { createPlatformErrorBody } from "@ontomato/contracts/error-body";
import { errorBodyFromCaught } from "../core/member-data-state";
import { panelOperationOutcomeError } from "../core/panel-operation-outcome";

describe("panel operation outcome errors", () => {
  it("keeps an unknown outcome's diagnostic out of the reader-facing message", () => {
    const failure = panelOperationOutcomeError(
      { kind: "unknown", message: "SyntaxError: Unexpected token '<'" },
      "The message was not sent.",
      "Whether the message was sent is not known.",
    );

    const body = errorBodyFromCaught(failure, "SEND_FAILED");
    expect(body).toEqual({
      code: "ACTION_OUTCOME_UNKNOWN",
      message: "Whether the message was sent is not known.",
      detail: "SyntaxError: Unexpected token '<'",
    });
    expect(body.message).not.toContain("Unexpected token");

    const timedOut = panelOperationOutcomeError(
      { kind: "unknown", message: "<html>504 Gateway Time-out</html>\ncorrelationId: req-504" },
      "The message was not sent.",
      "Whether the message was sent is not known.",
    );
    expect(errorBodyFromCaught(timedOut, "SEND_FAILED")).toEqual({
      code: "ACTION_OUTCOME_UNKNOWN",
      message: "Whether the message was sent is not known.",
      correlationId: "req-504",
      detail: "<html>504 Gateway Time-out</html>",
    });
  });

  it("does not copy a failure outcome's diagnostic summary into a structured owner error", () => {
    const failure = panelOperationOutcomeError(
      {
        kind: "failure",
        code: "UPSTREAM_UNAVAILABLE",
        message: "502 Bad Gateway",
        error: createPlatformErrorBody({ code: "UPSTREAM_UNAVAILABLE", detail: "<html>nginx</html>" }),
      },
      "The message was not sent.",
      "Whether the message was sent is not known.",
    );

    expect(errorBodyFromCaught(failure, "SEND_FAILED")).toEqual({
      code: "UPSTREAM_UNAVAILABLE",
      detail: "<html>nginx</html>",
    });
  });

  it("keeps readable owner refusals visible and technical failure text collapsed", () => {
    const refusal = panelOperationOutcomeError(
      { kind: "refusal", code: "AGENT_BUSY", message: "The agent is still answering the previous message." },
      "The message was not sent.",
      "Whether the message was sent is not known.",
    );
    expect(errorBodyFromCaught(refusal, "SEND_FAILED")).toMatchObject({
      code: "AGENT_BUSY",
      message: "The agent is still answering the previous message.",
    });

    const technical = panelOperationOutcomeError(
      { kind: "failure", code: "SEND_FAILED", message: "TypeError: Failed to fetch" },
      "The message was not sent.",
      "Whether the message was sent is not known.",
    );
    expect(errorBodyFromCaught(technical, "SEND_FAILED")).toEqual({
      code: "SEND_FAILED",
      detail: "TypeError: Failed to fetch",
    });
  });
});
