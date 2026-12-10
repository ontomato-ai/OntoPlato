import { expect, it, vi } from "vitest";
import { applicationEntryRootsChangedSchema, type EntryDependency } from "@ontomato/contracts/entry-dependencies";
import { METRIC_VIEW } from "@ontomato/contracts/platform-object-types";
import { syncApplicationEntryBoundDependencies } from "../entry-dependency-publication";

const mocks = vi.hoisted(() => ({
  compile: vi.fn(),
  saveBound: vi.fn(),
  deleteBound: vi.fn(),
  query: vi.fn(),
}));
vi.mock("../../../config/environment", () => ({
  environment: { pgSchema: () => "test", agentRuntime: () => ({ queryServiceToken: "workbench-service" }) },
}));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://ontology.test" } } }));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (action: (client: unknown) => Promise<void>) => action({ query: mocks.query }),
}));
vi.mock("../../../infrastructure/product-write-lock", () => ({ lockProducts: vi.fn() }));
vi.mock("../entry-dependency-compiler", async original => ({
  ...await original<typeof import("../entry-dependency-compiler")>(),
  entryDependencyCompiler: () => mocks.compile,
}));
vi.mock("../entry-dependency-store", async original => ({
  ...await original<typeof import("../entry-dependency-store")>(),
  saveBoundEntryDependencies: mocks.saveBound,
  deleteBoundEntryDependencies: mocks.deleteBound,
}));

const dependency = (objectType: EntryDependency["objectType"], objectKey: string): EntryDependency =>
  ({ objectType, objectKey, verb: "USE" });
const metric = (primaryKey: string) => ({ literal: { className: METRIC_VIEW, primaryKey } });

it("recompiles and saves bound entry dependencies when entry roots change", async () => {
  const panel = dependency("PANEL", "shared");
  const added = dependency("METRIC", "new-metric");
  const root = { panelIds: ["shared"], agentIds: [] };
  const before = { panelId: "shared", inputs: { metric: metric("old-metric") }, alsoUnbound: true };
  const after = { ...before, inputs: { metric: metric("new-metric") } };
  mocks.compile.mockResolvedValue({ dependencies: [panel, added] });

  await syncApplicationEntryBoundDependencies(applicationEntryRootsChangedSchema.parse({
    type: "application.entry-roots.changed", sequence: "2", occurredAt: "2026-11-26T00:00:00Z",
    domainId: "domain", actorId: "author", entryId: "app/orders",
    before: { ...root, boundPanelRoot: before }, after: { ...root, boundPanelRoot: after },
  }));

  expect(mocks.compile).toHaveBeenCalledTimes(1);
  expect(mocks.compile).toHaveBeenCalledWith("shared", after.inputs);
  expect(mocks.saveBound).toHaveBeenCalledWith(expect.anything(), "domain", "app/orders", after, { dependencies: [panel, added] });
  expect(mocks.deleteBound).not.toHaveBeenCalled();
});

it("deletes bound entry dependencies when a bound panel root is removed", async () => {
  mocks.compile.mockReset();
  mocks.saveBound.mockReset();
  mocks.deleteBound.mockReset();
  const root = { panelIds: ["shared"], agentIds: [] };
  const before = { panelId: "shared", inputs: { metric: metric("old-metric") }, alsoUnbound: false };

  await syncApplicationEntryBoundDependencies(applicationEntryRootsChangedSchema.parse({
    type: "application.entry-roots.changed", sequence: "3", occurredAt: "2026-11-26T00:00:00Z",
    domainId: "domain", actorId: "author", entryId: "app/orders",
    before: { ...root, boundPanelRoot: before }, after: root,
  }));

  expect(mocks.compile).not.toHaveBeenCalled();
  expect(mocks.saveBound).not.toHaveBeenCalled();
  expect(mocks.deleteBound).toHaveBeenCalledWith(expect.anything(), "domain", "app/orders");
});
