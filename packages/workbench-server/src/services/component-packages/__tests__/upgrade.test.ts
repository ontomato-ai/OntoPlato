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

it("protects the domain package's direct panel references without exposing hidden panels", async () => {
  const id = "domain-package:" + component.componentId;
  mocks.listStoredProducts.mockImplementation(async ({ kind, targetFilter, domainId, allDomains }) => {
    expect(targetFilter.targetIds).toEqual([id]);
    expect({ domainId, allDomains }).toEqual({ domainId: "alpha", allDomains: false });
    const items = kind === "PANEL" ? [alphaPanel, hiddenPanel].map(panel => ({
      ...panel, definition: {
        manifest: { components: { "status-pill": id } },
        content: { html: '<status-pill :value="value"></status-pill>' },
      },
    })) : [];
    return { items, total: items.length };
  });
  const changes = await checkComponentPackageUpgrade(previous, null, {
    ...caller, domainId: "alpha", diagnosticsScope: "domain",
  });
  expect(changes).toEqual([{
    component: id, field: "component", before: component.componentId,
    projections: [], projectionIds: [], panels: [alphaPanel], panelIds: [alphaPanel.id], hiddenPanelCount: 1,
  }]);
});

it("checks direct tag bindings while permitting unused prop changes", async () => {
  const id = component.componentId;
  const prop = (name: string, required = false) => ({ name, type: "string", required, description: name });
  const withPorts = (props: ReturnType<typeof prop>[]) => ({
    ...previous, components: [{ ...component, ports: { props, events: [], slots: [] } }] as [ComponentPackageComponent],
  });
  const before = withPorts([prop("value"), prop("unused")]);
  mocks.listStoredProducts.mockImplementation(async ({ kind }) => {
    const items = kind === "PANEL" ? [{
      ...alphaPanel, definition: {
        manifest: { components: { "status-pill": id } },
        content: { html: '<status-pill :value="value"></status-pill>' },
      },
    }] : [];
    return { items, total: items.length };
  });
  const actor = { ...caller, diagnosticsScope: "deployment" as const };
  expect(await checkComponentPackageUpgrade(before, withPorts([prop("value")]), actor)).toEqual([]);
  const changes = await checkComponentPackageUpgrade(before, withPorts([prop("status", true)]), actor);
  expect(changes.map(item => item.field)).toEqual(["ports.props.status", "ports.props.value"]);
  expect(changes.every(item => item.panels[0]?.id === alphaPanel.id)).toBe(true);
});

it("protects a default slot with direct text or interpolation but ignores empty markup", async () => {
  const id = component.componentId;
  const withSlot = { ...component, ports: { ...component.ports, slots: [{ name: "default", description: "Caption", type: "text" }] } };
  const old = { ...previous, components: [withSlot] as [ComponentPackageComponent] };
  const items = ["OK", "{{ status }}", " <!-- no caption --> "].map((content, i) => ({
    id: "label-" + i, domainId: "alpha",
    definition: {
      manifest: { components: { "status-pill": id } },
      content: { html: `<status-pill>${content}</status-pill>` },
    },
  }));
  mocks.listStoredProducts.mockImplementation(async ({ kind }) => ({ items: kind === "PANEL" ? items : [] }));
  const changes = await checkComponentPackageUpgrade(old, previous, { ...caller, diagnosticsScope: "deployment" });
  expect(changes).toMatchObject([{ field: "ports.slots.default", panelIds: ["label-0", "label-1"] }]);
});
