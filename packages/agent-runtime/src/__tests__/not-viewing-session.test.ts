import { afterEach, describe, expect, it } from "vitest";
import { cleanupPiRuns, startPiSession, startPresentationCallback } from "./fixtures/pi-runtime-run";

afterEach(cleanupPiRuns);

describe("runtime stops immediately on not_viewing_session or view_unavailable without another model call", () => {
  it.each([
    ...(
      [
        {
          tool: "present" as const,
          args: { target: "/app-builder?app=example-app" },
          unavailable: (reason: "not_viewing_session" | "view_unavailable") => ({
            status: "not_opened",
            reason,
            current: { known: false, reason },
          }),
          recoveredResponse: { status: "opened", reason: "target_selected", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
          language: "zh-CN",
          expectedError: "请回到页面再试",
        },
        {
          tool: "observe_display" as const,
          args: {},
          unavailable: (reason: "not_viewing_session" | "view_unavailable") => ({
            status: "observed",
            reason,
            current: { known: false, reason },
          }),
          recoveredResponse: { status: "observed", reason: "current_display", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
          language: "en",
          expectedError: "Please return to the page and try again.",
        },
        {
          tool: "page_action" as const,
          args: { operation: "publishForm.save" },
          unavailable: (reason: "not_viewing_session" | "view_unavailable") => ({
            status: "not_executed",
            reason,
            operation: "publishForm.save",
            current: { known: false, reason },
          }),
          recoveredResponse: { status: "executed", reason: "action_completed", operation: "publishForm.save", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
          language: "zh-CN",
          expectedError: "请回到页面再试",
        },
        {
          tool: "fill_form" as const,
          args: { member: "publishForm", values: { "/notes": "v1" } },
          unavailable: (reason: "not_viewing_session" | "view_unavailable") => ({
            status: "not_filled",
            reason,
            member: "publishForm",
            current: { known: false, reason },
          }),
          recoveredResponse: { status: "filled", reason: "form_updated", member: "publishForm", filledFields: ["/notes"], current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
          language: "en",
          expectedError: "Please return to the page and try again.",
        },
      ] as const
    ).flatMap((spec) =>
      (["not_viewing_session", "view_unavailable"] as const).map((reason) => ({
        tool: spec.tool,
        reason,
        args: spec.args,
        unavailableResponse: spec.unavailable(reason),
        recoveredResponse: spec.recoveredResponse,
        language: spec.language,
        expectedError: spec.expectedError,
      })),
    ),
  ])(
    "stops $tool on $reason ($language) with localized run error, makes no further model call, and allows the next turn once back on page",
    async ({ tool, reason, args, unavailableResponse, recoveredResponse, language, expectedError }) => {
      let viewingPage = false;
      const presentation = await startPresentationCallback(() => (viewingPage ? recoveredResponse : unavailableResponse));

      let runPhase: "first" | "second" = "first";
      const session = await startPiSession({
        language,
        presentationCallback: presentation.callback,
        gateway: (_request, index) => {
          if (runPhase === "first") {
            if (index === 0) return { kind: "tool", id: "call-1", name: tool, args };
            return { kind: "answer", text: `Should never be called after ${reason}` };
          }
          if (index === 1) return { kind: "tool", id: "call-2", name: tool, args };
          return { kind: "answer", text: "Recovered after returning to the page." };
        },
      });

      // 1. First turn while user is not viewing the session: stops with localized error and makes ZERO extra model calls.
      await session.runTurn("Check the page");
      expect(presentation.calls).toHaveLength(1);
      expect(session.requests).toHaveLength(1);
      expect(session.finishes[0]).toMatchObject({
        reason: "error",
        errorMessage: expectedError,
      });

      // 2. User returns to the page and starts a next turn on the same session: completes cleanly.
      viewingPage = true;
      runPhase = "second";
      await session.runTurn("Now check the page again");
      expect(presentation.calls).toHaveLength(2);
      expect(session.requests).toHaveLength(3);
      expect(session.finishes[1]).toMatchObject({
        reason: "stop",
        errorMessage: null,
      });
    },
    20_000,
  );
});
