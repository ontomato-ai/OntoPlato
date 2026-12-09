import { afterEach, describe, expect, it } from "vitest";
import { cleanupPiRuns, startPiSession, startPresentationCallback } from "./fixtures/pi-runtime-run";

afterEach(cleanupPiRuns);

describe("runtime stops immediately on not_viewing_session without another model call", () => {
  it.each([
    {
      tool: "present" as const,
      args: { target: "/app-builder?app=example-app" },
      notViewingResponse: { status: "not_opened", reason: "not_viewing_session", current: { known: false, reason: "not_viewing_session" } },
      recoveredResponse: { status: "opened", reason: "target_selected", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
      language: "zh-CN",
      expectedError: "请回到页面再试",
    },
    {
      tool: "observe_display" as const,
      args: {},
      notViewingResponse: { status: "observed", reason: "not_viewing_session", current: { known: false, reason: "not_viewing_session" } },
      recoveredResponse: { status: "observed", reason: "current_display", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
      language: "en",
      expectedError: "Please return to the page and try again.",
    },
    {
      tool: "page_action" as const,
      args: { operation: "publishForm.save" },
      notViewingResponse: { status: "not_executed", reason: "not_viewing_session", operation: "publishForm.save", current: { known: false, reason: "not_viewing_session" } },
      recoveredResponse: { status: "executed", reason: "action_completed", operation: "publishForm.save", current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
      language: "zh-CN",
      expectedError: "请回到页面再试",
    },
    {
      tool: "fill_form" as const,
      args: { member: "publishForm", values: { "/notes": "v1" } },
      notViewingResponse: { status: "not_filled", reason: "not_viewing_session", member: "publishForm", current: { known: false, reason: "not_viewing_session" } },
      recoveredResponse: { status: "filled", reason: "form_updated", member: "publishForm", filledFields: ["/notes"], current: { known: true, observedAt: "2026-12-09T00:00:00.000Z", placement: "full-page", target: { kind: "page", url: "/app-builder?app=example-app", label: "App builder", selection: [] }, load: { status: "ready" } } },
      language: "en",
      expectedError: "Please return to the page and try again.",
    },
  ])(
    "stops $tool ($language) with localized run error, makes no further model call, and allows the next turn once back on page",
    async ({ tool, args, notViewingResponse, recoveredResponse, language, expectedError }) => {
      let viewingPage = false;
      const presentation = await startPresentationCallback(() => (viewingPage ? recoveredResponse : notViewingResponse));

      let runPhase: "first" | "second" = "first";
      const session = await startPiSession({
        language,
        presentationCallback: presentation.callback,
        gateway: (_request, index) => {
          if (runPhase === "first") {
            if (index === 0) return { kind: "tool", id: "call-1", name: tool, args };
            return { kind: "answer", text: "Should never be called after not_viewing_session" };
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
