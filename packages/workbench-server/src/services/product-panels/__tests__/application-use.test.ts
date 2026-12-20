import { expect, it, vi } from "vitest";
import { PLATFORM_CONVERSATION_PANEL_ID } from "@ontomato/contracts/product-panels";
import { BackendResponseError, backendGet } from "../../../utils/backend-client";
import { requirePanelEntry, withPanelReadRegistration } from "../application-use";

vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(),
  backendGet: vi.fn(),
}));

it("retains the owner refusal on an entry lookup", async () => {
  const problem = {
    code: "OBJECT_FORBIDDEN", message: "The panel cannot be used", correlationId: "corr-entry",
    params: { objectKind: "PANEL", objectKindLabel: "Panel", verb: "USE", verbLabel: "Use" },
  };
  const refusal = new BackendResponseError(403, JSON.stringify(problem));
  vi.mocked(backendGet).mockRejectedValueOnce(refusal);

  const lookup = requirePanelEntry({ token: "token" }, { applicationId: "app", useId: "use" });
  await expect(lookup).rejects.toMatchObject({
    status: 403, code: problem.code, message: problem.message, params: problem.params, problem,
  });
});

it("prepares frame conversation registration facts for the platform conversation host", () => {
  const entry = {
    applicationId: "operations",
    use: {
      id: "ops-diagnosis",
      pageKey: "ops-diagnosis",
      kind: "frame-conversation" as const,
      path: "/ops/diagnosis",
      names: { en: "New chat" },
      defaultAgent: { kind: "preset" as const, agentKind: "ops-diagnosis" },
    },
    menu: { singleEntry: false, groups: [], panelUses: [] },
  };

  expect(withPanelReadRegistration(entry).registration).toEqual({
    panelId: PLATFORM_CONVERSATION_PANEL_ID,
    framePanelId: null,
    inputs: { sessionApplicationId: { literal: "operations" } },
  });
});

it("keeps ordinary panel registration facts unchanged", () => {
  const inputs = { term: { literal: "x" } };
  const entry = {
    applicationId: "app",
    framePanelId: "frame",
    use: {
      id: "page",
      pageKey: "page",
      panelId: "panel",
      path: "/page",
      names: { en: "Page" },
      inputs,
    },
    menu: { singleEntry: false, groups: [], panelUses: [] },
  };

  expect(withPanelReadRegistration(entry).registration).toEqual({ panelId: "panel", framePanelId: "frame", inputs });
});
