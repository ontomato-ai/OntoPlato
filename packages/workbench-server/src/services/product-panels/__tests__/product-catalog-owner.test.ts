import { METRIC_CHART_COMPONENT } from "@ontomato/contracts/product-panels";
import { PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import { beforeEach, expect, it, vi } from "vitest";
import { BackendResponseError } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";
import { panelServerOperation, type PanelOperationHost } from "../server-operations";

const mocks = vi.hoisted(() => ({
  requireProduct: vi.fn(),
  load: vi.fn(), post: vi.fn(), savePanel: vi.fn(), saveProjection: vi.fn(), copy: vi.fn(), delete: vi.fn(),
}));
vi.mock("../../../config/environment", async original => {
  const { environment } = await original<typeof import("../../../config/environment")>();
  return { environment: { ...environment, agentRuntime: () => ({ ...environment.agentRuntime(), queryServiceToken: "fixture" }) } };
});
vi.mock("../../../utils/backend-client", async original => ({
  ...await original<typeof import("../../../utils/backend-client")>(), backendPost: mocks.post,
}));
vi.mock("../current", async original => ({
  ...await original<typeof import("../current")>(),
  requireCurrentProduct: mocks.requireProduct,
  loadCurrentProduct: mocks.load, saveCurrentPanel: mocks.savePanel, saveCurrentProjection: mocks.saveProjection,
}));
vi.mock("../catalog", async original => ({
  ...await original<typeof import("../catalog")>(), copyCurrentProduct: mocks.copy, deleteCurrentProduct: mocks.delete,
}));

const initiator = { owner: { domainId: "domain", userId: "reader" }, credentials: { token: "reader-token", locale: "en" } };
const executionUser = { owner: { domainId: "domain", userId: "writer" }, credentials: { token: "writer-token", locale: "en" } };
const unexpected = async () => { throw new Error("Unexpected operation transport"); };
const common = { name: "Orders", description: "", visibility: "private" };
const definitions = [
  { type: PRODUCT_PANEL, collection: "productPanels", kind: "PANEL", values: {
    ...common, content: { html: "<main></main>" }, manifest: { state: {}, members: {} },
  } },
  { type: PRODUCT_PROJECTION, collection: "productProjections", kind: "PROJECTION", values: {
    ...common, componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, config: {}, data: {},
  } },
] as const;

function host(executor: typeof initiator = initiator): PanelOperationHost {
  return { initiator, executor, request: unexpected, requestWorkbench: unexpected };
}

function storedProduct(domainId: string | null = "domain") {
  return { id: "orders", domainId, ownerId: "author", revision: 7, definition: common };
}

beforeEach(() => {
  vi.resetAllMocks();
  mocks.load.mockResolvedValue(storedProduct());
  mocks.post.mockResolvedValue({ text: "" });
  mocks.copy.mockResolvedValue({ id: "orders-copy" });
  mocks.delete.mockImplementation(async (_owner, _credentials, kind) => kind === "panel"
    ? { success: true, deletedProjectionIds: ["dependent"], retainedProjectionIdsWithoutEdit: ["retained"] }
    : { success: true });
});

it.each(definitions)("uses catalogue owner facts and the executing actor for $collection policy changes", async ({ type, collection, kind }) => {
  const target = { kind: "object", objectType: type, primaryKey: "orders" } as const;
  for (const [name, endpoint, input, mutation] of [
    ["grant", "product-grant", { policyId: " policy-1 ", verb: "EDIT" }, { policyId: "policy-1", verb: "EDIT", remove: false }],
    ["revoke", "product-grant", { policyId: "policy-1", verb: "USE" }, { policyId: "policy-1", verb: "USE", remove: true }],
    ["share", "product-domain-use", { shared: false }, { shared: false }],
  ] as const) {
    const operation = panelServerOperation(`${collection}.${name}`);
    if (operation.effect !== "write" || operation.kind !== "action" || !operation.targetInput) throw new Error("Expected a targeted action");
    const outcome = await operation.execute(host(executionUser), target, operation.inputSchema.parse(input), "intent");
    expect(mocks.post).toHaveBeenLastCalledWith(
      `object-authorization-${endpoint}`, expect.stringContaining(`/authorization/objects/${endpoint}`),
      { target: { domainId: "domain", kind, id: "orders" }, ownerFacts: { ownerId: "author", state: "PUBLISHED" }, ...mutation },
      expect.objectContaining({ headers: expect.objectContaining({ tk: "writer-token" }) }),
    );
    expect(outcome).toMatchObject({ kind: "success", affected: { objects: [{ objectType: type, primaryKey: "orders" }], objectTypes: [type] } });
  }
});

it("returns a policy refusal with the owner's field path relative to the form", async () => {
  const operation = panelServerOperation("productPanels.grant");
  if (operation.effect !== "write" || operation.kind !== "action" || !operation.targetInput) throw new Error("Expected a targeted action");
  const target = { kind: "object", objectType: PRODUCT_PANEL, primaryKey: "orders" } as const;
  const field = { field: "/values/policyId", code: "required", message: "Choose a policy" };
  mocks.post.mockRejectedValueOnce(new BackendResponseError(403, JSON.stringify({
    code: "OBJECT_FORBIDDEN", message: "The grant was refused", errors: [field],
  })));
  const input = { policyId: "policy-1", verb: "EDIT" };
  expect(await operation.execute(host(), target, input, "intent")).toMatchObject({
    kind: "refusal", code: "OBJECT_FORBIDDEN", errors: [{ ...field, field: "/policyId" }],
  });

  mocks.load.mockResolvedValueOnce(storedProduct(null));
  expect(await operation.execute(host(), target, input, "intent")).toMatchObject({ kind: "refusal", code: "OBJECT_FORBIDDEN" });
  expect(mocks.post).toHaveBeenCalledTimes(1);
});

it("returns the owner's conflict for revisioned deletes and exposes unexpected write failures", async () => {
  const operation = panelServerOperation("productProjections.delete");
  if (operation.effect !== "write" || operation.kind !== "action" || !operation.targetInput) throw new Error("Expected a targeted action");
  const target = { kind: "object", objectType: PRODUCT_PROJECTION, primaryKey: "orders" } as const;
  mocks.delete.mockRejectedValueOnce(new HttpError(409, "Definition changed; reload before deleting", "PRODUCT_CONFLICT"));
  expect(await operation.execute(host(), target, { revision: 6 }, "intent")).toMatchObject({ kind: "refusal", code: "PRODUCT_CONFLICT" });
  expect(mocks.delete).toHaveBeenCalledWith(initiator.owner, initiator.credentials, "projection", "orders", 6);
  const unavailable = new HttpError(503, "Reference lookup is unavailable");
  mocks.delete.mockRejectedValueOnce(unavailable);
  await expect(operation.execute(host(), target, { revision: 7 }, "intent")).rejects.toBe(unavailable);
});

it("uses the stored definition and revision for a partial panel save", async () => {
  const operation = panelServerOperation(`${PRODUCT_PANEL}.save`);
  if (operation.kind !== "form.save") throw new Error("Expected a form save");
  const target = { kind: "object", objectType: PRODUCT_PANEL, primaryKey: "orders" } as const;
  const stored = definitions[0].values;
  mocks.requireProduct.mockResolvedValue({ definition: stored, revision: 7 });
  const input = { values: { name: "New name", description: "Unsubmitted" }, submittedFields: ["/name"], revision: 7 };
  expect(await operation.execute(host(), target, input, "edit")).toMatchObject({
    kind: "success", data: { id: "orders" }, affected: { objects: [{ objectType: PRODUCT_PANEL, primaryKey: "orders" }] },
  });
  expect(mocks.requireProduct).toHaveBeenCalledWith(initiator.owner, initiator.credentials, "panel", "orders", "edit");
  expect(mocks.savePanel).toHaveBeenCalledWith(
    initiator.owner, initiator.credentials, "orders", expect.objectContaining({ ...stored, name: "New name" }), 7, undefined,
  );
});

it("edits only the metadata of a registered chart projection", async () => {
  const operation = panelServerOperation(`${PRODUCT_PROJECTION}.save`);
  if (operation.kind !== "form.save") throw new Error("Expected a form save");
  const target = { kind: "object", objectType: PRODUCT_PROJECTION, primaryKey: "orders-chart" } as const;
  mocks.requireProduct.mockResolvedValue({
    definition: {
      ...common, componentId: METRIC_CHART_COMPONENT, metricId: "stored-metric",
      data: { template: { source: "stored-card" } },
    },
    revision: 7,
  });
  const input = {
    values: { name: "Renamed chart", metricId: "submitted-metric" },
    submittedFields: ["/name"], revision: 7,
  };
  const outcome = await operation.execute(host(executionUser), target, input, "edit-chart");
  expect(mocks.saveProjection).toHaveBeenCalledWith(executionUser.owner, executionUser.credentials, "orders-chart", {
    ...common, name: "Renamed chart", componentId: METRIC_CHART_COMPONENT, revision: 7,
  });
  expect(outcome).toMatchObject({
    kind: "success", data: { id: "orders-chart" },
    affected: { objects: [{ objectType: PRODUCT_PROJECTION, primaryKey: "orders-chart" }] },
  });
});

it.each(definitions)("does not admit draft targets for $collection saves", ({ type }) => {
  const operation = panelServerOperation(`${type}.save`);
  expect(operation.targetSchema.safeParse({ kind: "draft", id: "orders" }).success).toBe(false);
});
