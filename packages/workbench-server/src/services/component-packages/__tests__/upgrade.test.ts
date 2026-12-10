import { beforeEach, expect, it, vi } from "vitest";
import type { ComponentPackageComponent, ComponentPackageResponse } from "@ontomato/contracts/component-packages";
import { productReferenceKey } from "../../product-panels/references";
import { checkComponentPackageUpgrade } from "../upgrade";

const mocks = vi.hoisted(() => ({
  query: vi.fn(),
  listStoredProducts: vi.fn(),
  findProjectionPanelUsers: vi.fn(),
  usableCurrentIds: vi.fn(),
}));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (read: (client: { query: typeof mocks.query }) => unknown) => read({ query: mocks.query }),
}));
vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...await original<typeof import("../../../infrastructure/product-storage-client")>(),
  listStoredProducts: mocks.listStoredProducts,
}));
vi.mock("../../product-panels/references", async (original) => ({
  ...await original<typeof import("../../product-panels/references")>(),
  findProjectionPanelUsers: mocks.findProjectionPanelUsers,
}));
vi.mock("../../product-panels/access", () => ({ usableCurrentIds: mocks.usableCurrentIds }));

const name = "@example/upgrade";
const value = { kind: "scalar", type: "string" } as const;
const component: ComponentPackageComponent = {
  componentId: name + ":Example", module: name, exportName: "Example", role: "presentation", meaning: "Example",
  data: {}, inputs: { value }, ports: { props: [], events: [], slots: [] },
};
const previous: ComponentPackageResponse = {
  name, version: "1.0.0", author: "Example", digest: "a".repeat(64), artifactRoot: "/release/one/",
  entries: { [name]: "entry.js" }, components: [component],
};
const candidate: ComponentPackageResponse = { ...previous, version: "2.0.0", digest: "b".repeat(64), artifactRoot: "/release/two/",
  components: [{ ...component, inputs: {} }] };

const alpha = { domainId: "alpha", id: "projection" };
const beta = { domainId: "beta", id: "projection" };
const alphaPanel = { domainId: "alpha", id: "alpha-panel" };
const betaPanel = { domainId: "beta", id: "beta-panel" };
const hiddenPanel = { domainId: "alpha", id: "private-panel" };
const caller = { userId: "editor", userName: "Editor", roles: [], credentials: { token: "editor-token" } };
const panelUse = (record: typeof alphaPanel) =>
  [productReferenceKey(record), { ...record, inputs: new Set(["value"]), outputs: new Set() }] as const;

beforeEach(() => {
  vi.resetAllMocks();
  const now = new Date(0).toISOString();
  mocks.query.mockResolvedValue({ rows: [] });
  mocks.listStoredProducts.mockImplementation(async ({ kind }: { kind: string }) => {
    if (kind === "PROJECTION") {
      const items = [alpha, beta].map(ref => ({
        domainId: ref.domainId,
        kind: "PROJECTION" as const,
        id: ref.id,
        ownerId: "owner",
        name: ref.id,
        status: "ACTIVE",
        revision: 1,
        storageVersion: "1",
        createdAt: now,
        updatedAt: now,
        definition: { componentId: component.componentId, inputs: { value } },
      }));
      return { items, total: items.length, nextCursor: null };
    }
    return { items: [], total: 0, nextCursor: null };
  });
  mocks.findProjectionPanelUsers.mockResolvedValue(new Map([
    [productReferenceKey(alpha), new Map([panelUse(alphaPanel), panelUse(hiddenPanel)])],
    [productReferenceKey(beta), new Map([panelUse(betaPanel)])],
  ]));
  mocks.usableCurrentIds.mockImplementation(async kind => new Set(kind === "panel" ? [alphaPanel.id] : [alpha.id]));
});

it("shows a deployment maintainer every affected projection and panel with its domain", async () => {
  const changes = await checkComponentPackageUpgrade(previous, candidate, {
    ...caller, userId: "superAdmin", diagnosticsScope: "deployment",
  });
  expect(changes).toEqual([{
    component: component.componentId, field: "inputs.value", before: value, after: undefined,
    projectionIds: [alpha.id], panelIds: [alphaPanel.id, betaPanel.id, hiddenPanel.id],
    projections: [alpha, beta], panels: [alphaPanel, hiddenPanel, betaPanel],
  }]);
  expect(mocks.usableCurrentIds).not.toHaveBeenCalled();
});

it("limits an author's diagnostics to granted records in that domain", async () => {
  const changes = await checkComponentPackageUpgrade(previous, candidate, { ...caller, domainId: "alpha" });
  expect(changes).toEqual([{
    component: component.componentId, field: "inputs.value", before: value, after: undefined,
    projectionIds: [alpha.id], panelIds: [alphaPanel.id], projections: [alpha], panels: [alphaPanel],
  }]);
  expect(mocks.usableCurrentIds).toHaveBeenCalledWith("panel", "alpha", [alphaPanel.id, hiddenPanel.id], caller.credentials);
  expect(mocks.usableCurrentIds).toHaveBeenCalledWith("projection", "alpha", [alpha.id], caller.credentials);
});
