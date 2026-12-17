import { beforeEach, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import type { VNode } from "vue";
import type { PanelHumanOperationConfirmation } from "@ontomato/contracts/panel-agent";
import { installWorkbenchI18n } from "@ontomato/platform-core/i18n";

const dialog = vi.hoisted(() => ({
  message: undefined as VNode | undefined,
  decide: async (_message: VNode): Promise<boolean> => true,
}));
vi.mock("@ontomato/platform-shell", async original => ({
  ...await original<object>(),
  confirmDanger: async (message: VNode) => {
    dialog.message = message;
    return dialog.decide(message);
  },
}));
const requests = vi.hoisted(() => ({
  bodies: [] as unknown[],
  confirmation: { kind: "none" } as PanelHumanOperationConfirmation,
  outcome: { kind: "success", data: {} } as Record<string, unknown>,
  dispatchError: undefined as unknown,
}));
vi.mock("@ontomato/platform-core", async original => ({
  ...await original<object>(),
  nodeApiRequest: async (path: string, init?: RequestInit) => {
    if (path.includes("/dispatch")) {
      requests.bodies.push(JSON.parse(String(init?.body)));
      if (requests.dispatchError !== undefined) throw requests.dispatchError;
      return Response.json({ kind: "dispatched", intentId, outcome: requests.outcome });
    }
    return Response.json({ intentId, operationId: "delete", label: "Delete", confirmation: requests.confirmation });
  },
}));

const { ApiRequestError } = await import("@ontomato/platform-core");
const { confirmPanelIntent } = await import("../app-host");
installWorkbenchI18n();
const intentId = "00000000-0000-4000-8000-000000000001";
const scope = { applicationId: "app", useId: "main", operationId: "delete", memberPath: [] } as never;
const option = { label: "Also delete these panels and projections", checked: true };
const withOption: PanelHumanOperationConfirmation = {
  kind: "impact",
  impact: { summary: "Deletes the application.", total: 2, objects: [], option },
};

beforeEach(() => {
  requests.bodies.length = 0;
  requests.outcome = { kind: "success", data: {} };
  requests.dispatchError = undefined;
  dialog.message = undefined;
  dialog.decide = async () => true;
});

it("shows the owner's option as a checkbox, starting checked, and sends the starting value when left alone", async () => {
  requests.confirmation = withOption;
  dialog.decide = async message => {
    const shown = mount({ render: () => message });
    const checkbox = shown.find("input[type=checkbox]");
    expect((checkbox.element as HTMLInputElement).checked).toBe(true);
    expect(shown.text()).toContain(option.label);
    return true;
  };
  await expect(confirmPanelIntent(scope, intentId)).resolves.toMatchObject({ decision: "confirm" });
  expect(requests.bodies).toEqual([{ option: true }]);
});

it("sends the person's answer when they uncheck the option", async () => {
  requests.confirmation = withOption;
  dialog.decide = async message => {
    await mount({ render: () => message }).find("input[type=checkbox]").setValue(false);
    return true;
  };
  await confirmPanelIntent(scope, intentId);
  expect(requests.bodies).toEqual([{ option: false }]);
});

it("sends nothing when the person cancels", async () => {
  requests.confirmation = withOption;
  dialog.decide = async () => false;
  await expect(confirmPanelIntent(scope, intentId)).resolves.toEqual({ decision: "cancel" });
  expect(requests.bodies).toEqual([]);
});

it("sends no answer for a confirmation without an option, and shows no checkbox", async () => {
  requests.confirmation = { kind: "impact", impact: { summary: "Deletes the panel.", total: 1, objects: [] } };
  dialog.decide = async message => {
    expect(mount({ render: () => message }).find("input[type=checkbox]").exists()).toBe(false);
    return true;
  };
  await confirmPanelIntent(scope, intentId);
  expect(requests.bodies).toEqual([{}]);
});

it("hands the dispatched answer to the page before the changes it reports reach the page", async () => {
  requests.confirmation = { kind: "none" };
  const removed = { objectType: "platform:Role", primaryKey: "role-a" };
  requests.outcome = { kind: "success", data: {}, affected: { objects: [removed], objectTypes: ["platform:Role"], removed: [removed] } };
  const heard: string[] = [];
  await confirmPanelIntent(scope, intentId, () => heard.push("changed"), undefined, {
    onDispatched: (response) => heard.push(`dispatched:${response.kind}`),
  });
  expect(heard).toEqual(["dispatched:dispatched", "changed"]);
});

it("classifies a browser-facing HTTP 504 on dispatch POST as an unknown outcome with upstream diagnostics", async () => {
  requests.confirmation = { kind: "none" };
  requests.dispatchError = new ApiRequestError(
    "Gateway timeout",
    504,
    {},
    {
      code: "GATEWAY_TIMEOUT",
      detail: "<html><body>504 Gateway Time-out</body></html>",
      correlationId: "req-dispatch-504",
    },
  );
  const dispatched: unknown[] = [];
  const result = await confirmPanelIntent(scope, intentId, undefined, undefined, {
    onDispatched: (response) => dispatched.push(response),
  });
  expect(result).toEqual({
    decision: "confirm",
    response: {
      kind: "dispatched",
      intentId,
      outcome: {
        kind: "unknown",
        message: "<html><body>504 Gateway Time-out</body></html>\ncorrelationId: req-dispatch-504",
      },
    },
  });
  expect(dispatched).toEqual([result.decision === "confirm" ? result.response : null]);
});
