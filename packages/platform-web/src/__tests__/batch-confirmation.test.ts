import { beforeEach, expect, it, vi } from "vitest";
import { mount } from "@vue/test-utils";
import type { VNode } from "vue";
import type { PanelHumanOperationConfirmation } from "@ontomato/contracts/panel-agent";
import { installWorkbenchI18n, workbenchI18n } from "@ontomato/platform-core/i18n";

const dialog = vi.hoisted(() => ({
  decide: async (_message: VNode): Promise<boolean> => true,
}));
vi.mock("@ontomato/platform-shell", async original => ({
  ...await original<object>(),
  confirmDanger: async (message: VNode) => dialog.decide(message),
}));
const requests = vi.hoisted(() => ({
  confirmation: { kind: "none" } as PanelHumanOperationConfirmation,
}));
vi.mock("@ontomato/platform-core", async original => ({
  ...await original<object>(),
  nodeApiRequest: async (path: string) => {
    if (path.includes("/dispatch")) {
      return Response.json({ kind: "dispatched", intentId, outcome: { kind: "success", data: {} } });
    }
    return Response.json({ intentId, operationId: "delete", label: "Delete", confirmation: requests.confirmation });
  },
}));

const { confirmPanelIntent } = await import("../app-host");
installWorkbenchI18n();
const intentId = "00000000-0000-4000-8000-000000000002";
const scope = { applicationId: "app", useId: "main", operationId: "delete", memberPath: [] } as never;

const targetA = {
  target: { objectType: "platform:BusinessKnowledge", primaryKey: "bk-1" },
  label: "Pricing Rule",
};
const targetB = {
  target: { objectType: "platform:BusinessKnowledge", primaryKey: "bk-2" },
  label: "Refund Policy",
};
const dependentC = {
  target: { objectType: "platform:MetricView", primaryKey: "mv-1" },
  label: "Revenue Metric",
};

beforeEach(() => {
  dialog.decide = async () => true;
});

it("renders batch targets and total once while preserving impact summary when targets and impact share the same objects", async () => {
  requests.confirmation = {
    kind: "batch",
    targets: { objects: [targetA, targetB], total: 2 },
    impact: {
      summary: "Deleting these business knowledge items cannot be undone.",
      objects: [targetA, targetB],
      total: 2,
    },
    skippedSummary: "1 item is already deleted and will be skipped.",
  };

  let items: string[] = [];
  let paragraphs: string[] = [];
  dialog.decide = async message => {
    const shown = mount({ render: () => message });
    items = shown.findAll("li").map(node => node.text());
    paragraphs = shown.findAll("p").map(node => node.text());
    return true;
  };

  await expect(confirmPanelIntent(scope, intentId)).resolves.toMatchObject({ decision: "confirm" });
  expect(items).toEqual(["Pricing Rule", "Refund Policy"]);
  const totalText = workbenchI18n().global.t("platform.confirmOperationTotal", { total: 2 });
  expect(paragraphs).toEqual([
    "1 item is already deleted and will be skipped.",
    "Deleting these business knowledge items cannot be undone.",
    totalText,
  ]);
  expect(paragraphs.filter(text => text === totalText)).toHaveLength(1);
});

it("deduplicates overlapping targets while keeping distinct dependent impact objects and a single total", async () => {
  requests.confirmation = {
    kind: "batch",
    targets: { objects: [targetA, targetB], total: 2 },
    impact: {
      summary: "Dependent metrics will also be updated.",
      objects: [targetA, targetB, dependentC],
      total: 3,
    },
  };

  let items: string[] = [];
  let paragraphs: string[] = [];
  dialog.decide = async message => {
    const shown = mount({ render: () => message });
    items = shown.findAll("li").map(node => node.text());
    paragraphs = shown.findAll("p").map(node => node.text());
    return true;
  };

  await expect(confirmPanelIntent(scope, intentId)).resolves.toMatchObject({ decision: "confirm" });
  expect(items).toEqual(["Pricing Rule", "Refund Policy", "Revenue Metric"]);
  const totalText = workbenchI18n().global.t("platform.confirmOperationTotal", { total: 3 });
  expect(paragraphs).toEqual([
    "Dependent metrics will also be updated.",
    totalText,
  ]);
});
