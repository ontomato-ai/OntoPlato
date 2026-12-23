import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanupPiRuns, startPiSession, startPresentationCallback } from "./fixtures/pi-runtime-run";

afterEach(cleanupPiRuns);

describe("runtime waits for the page without another model call and resumes the same run", () => {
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
      })),
    ),
  ])(
    "resumes $tool after $reason ($language) without restarting the run",
    async ({ tool, args, unavailableResponse, recoveredResponse, language }) => {
      let viewingPage = false;
      const presentation = await startPresentationCallback(() => (viewingPage ? recoveredResponse : unavailableResponse));
      const session = await startPiSession({
        language,
        presentationCallback: presentation.callback,
        gateway: (_request, index) => index === 0
          ? { kind: "tool", id: "call-1", name: tool, args }
          : { kind: "answer", text: "Continued after reopening the conversation." },
      });
      const running = session.runTurn("Check the page");
      await vi.waitFor(() => expect(presentation.calls).toHaveLength(1), { timeout: 10000 });
      expect(session.finishes).toHaveLength(0);
      expect(session.requests).toHaveLength(1);
      viewingPage = true;
      const result = await running;
      expect(presentation.calls.length).toBeGreaterThanOrEqual(2);
      expect(session.requests).toHaveLength(2);
      expect(session.finishes).toHaveLength(1);
      expect(session.finishes[0]).toMatchObject({ reason: "stop", errorMessage: null });
      const details = result.persisted.flatMap(entry => entry.event.type === "run_detail" ? [entry.event.detail] : []);
      expect(details.some(detail => detail.category === "performance")).toBe(true);
    },
    20000,
  );
});
