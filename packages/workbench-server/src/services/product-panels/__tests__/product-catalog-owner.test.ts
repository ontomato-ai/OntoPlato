import { METRIC_CHART_COMPONENT } from "@ontomato/contracts/product-panels";
import { PRODUCT_PANEL, PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-types";
import { beforeEach, expect, it, vi } from "vitest";
import { checkBackendResponse } from "../../../utils/backend-client";
import { HttpError } from "../../../utils/errors";
import { panelServerOperation, registeredPanelOperation, type PanelOperationHost } from "../server-operations";

const mocks = vi.hoisted(() => ({
  requireProduct: vi.fn(),
  savePanel: vi.fn(), saveProjection: vi.fn(), delete: vi.fn(),
}));
vi.mock("../current", async original => ({
  ...await original<typeof import("../current")>(),
  requireCurrentProduct: mocks.requireProduct,
  saveCurrentPanel: mocks.savePanel, saveCurrentProjection: mocks.saveProjection,
}));
vi.mock("../catalog", async original => ({
  ...await original<typeof import("../catalog")>(), deleteCurrentProduct: mocks.delete,
}));

const initiator = { owner: { domainId: "domain", userId: "reader" }, credentials: { token: "reader-token", locale: "en" } };
const executionUser = { owner: { domainId: "domain", userId: "writer" }, credentials: { token: "writer-token", locale: "en" } };
const unexpected = async () => { throw new Error("Unexpected operation transport"); };
const common = { name: "Orders", description: "", visibility: "private" };
const definitions = [
  { type: PRODUCT_PANEL, collection: "productPanels", values: {
    ...common, content: { html: "<main></main>" }, manifest: { state: {}, members: {} },
  } },
  { type: PRODUCT_PROJECTION, collection: "productProjections", values: {
    ...common, componentId: "@ontomato/sdk:ObjectList", inputs: {}, outputs: {}, config: {}, data: {},
  } },
] as const;

function host(executor: typeof initiator = initiator): PanelOperationHost {
  return { initiator, executor, request: unexpected, requestWorkbench: unexpected };
}

beforeEach(() => {
  vi.resetAllMocks();
});

it.each(definitions)("leaves retired $collection permission writes out of the registry", ({ collection }) => {
  for (const action of ["grant", "revoke", "share"]) {
    expect(registeredPanelOperation(`${collection}.${action}`)).toBeUndefined();
  }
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

const ownerPermission = {
  code: "OBJECT_FORBIDDEN", message: "Edit permission is required",
  params: { objectKind: "PANEL", objectKindLabel: "Panel", verb: "EDIT", verbLabel: "Edit" },
};
const fieldError = { field: "/values/name", code: "invalid_format", message: "Enter a valid name." };
it.each([
  { label: "plain refusal", body: JSON.stringify(ownerPermission), code: ownerPermission.code },
  { label: "form refusal", body: JSON.stringify({ ...ownerPermission, errors: [fieldError] }), code: ownerPermission.code,
    errors: [{ ...fieldError, field: "/name" }] },
  { label: "unreadable refusal", body: "<html>Private owner diagnostic</html>", code: "OWNER_REFUSAL_UNREADABLE" },
])("keeps the business receipt for a catalogue $label", async ({ body, code, errors }) => {
  const operation = panelServerOperation("productPanels.delete");
  if (operation.effect !== "write" || operation.kind !== "action" || !operation.targetInput) throw new Error("Expected a targeted action");
  mocks.delete.mockImplementationOnce(() => checkBackendResponse(new Response(body, {
    status: 403, headers: { "x-correlation-id": "corr-catalog" },
  })));
  const result = await operation.execute(host(), { kind: "object", objectType: PRODUCT_PANEL, primaryKey: "orders" },
    { revision: 1 }, "intent");
  expect(result).toMatchObject({
    kind: "refusal", code,
    ...(code === ownerPermission.code && {
      message: ownerPermission.message,
      error: { ...ownerPermission, correlationId: "corr-catalog" },
    }),
    ...(errors && { errors }),
  });
  if (code === "OWNER_REFUSAL_UNREADABLE") {
    expect(result).not.toHaveProperty("error");
    expect(JSON.stringify(result)).not.toContain(body);
  }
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
