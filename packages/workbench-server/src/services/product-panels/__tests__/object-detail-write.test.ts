import { beforeEach, expect, it, vi } from "vitest";
import { HttpError } from "../../../utils/errors";
import { clearObjectDetail, setObjectDetail } from "../object-detail-write";

const state = vi.hoisted(() => ({
  assertPermission: vi.fn(),
  requireGrant: vi.fn(),
  requirePanel: vi.fn(),
  validate: vi.fn(),
  query: vi.fn(),
  upsertStoredProduct: vi.fn(),
  deleteStoredProduct: vi.fn(),
}));
vi.mock("../../../identity/management", () => ({ assertManagement: state.assertPermission }));
vi.mock("../../../infrastructure/postgres-transaction", () => ({
  transaction: (callback: (client: { query: typeof state.query }) => Promise<void>) => callback({ query: state.query }),
}));
vi.mock("../../../infrastructure/product-storage-client", async original => ({
  ...await original<typeof import("../../../infrastructure/product-storage-client")>(),
  upsertStoredProduct: state.upsertStoredProduct,
  deleteStoredProduct: state.deleteStoredProduct,
}));
vi.mock("../../../infrastructure/product-write-lock", () => ({ lockProducts: vi.fn() }));
vi.mock("../../product-governance/authorization", async original => ({
  ...await original<typeof import("../../product-governance/authorization")>(),
  decideObjects: state.requireGrant,
}));
vi.mock("../object-detail", () => ({ requireDetailPanel: state.requirePanel, findObjectDetailPanelId: async () => "old" }));
vi.mock("../references", () => ({ validateObjectDetailPanelMapping: state.validate }));
vi.mock("../entry-dependency-store", () => ({ compileRegisteredPanelRoots: vi.fn(), queueDependencyPublication: vi.fn() }));
vi.mock("../entry-dependency-publication", () => ({ deliverEntryDependencyPublications: vi.fn() }));

const owner = { domainId: "domain", userId: "modeler" };
const viewer = { token: "modeling-token" };

beforeEach(() => {
  vi.resetAllMocks();
  state.requirePanel.mockResolvedValue({ id: "new", domainId: owner.domainId, ownerId: "panel-owner" });
  state.upsertStoredProduct.mockResolvedValue({ record: {}, created: false });
  state.deleteStoredProduct.mockResolvedValue({ deleted: [{ kind: "OBJECT_DETAIL", id: "Customer", revision: 1 }] });
});

it("authorizes only the new panel when replacing a binding and needs no panel grant to clear it", async () => {
  state.requireGrant.mockResolvedValue([{ allowed: true }]);
  await setObjectDetail(owner, viewer, "Customer", "new");
  await clearObjectDetail(owner, viewer, "Customer");

  expect(state.assertPermission).toHaveBeenCalledWith(expect.objectContaining({ id: "object-details.mapping.change" }), owner, viewer);
  expect(state.requireGrant.mock.calls).toEqual([[[{
    target: { id: "new", domainId: owner.domainId, kind: "PANEL" },
    ownerFacts: { ownerId: "panel-owner", state: "PUBLISHED" }, verb: "USE",
  }], viewer]]);
  expect(state.validate).toHaveBeenCalledWith(owner.domainId, "Customer", "new", expect.anything(), undefined);
  expect(state.upsertStoredProduct).toHaveBeenCalledWith(expect.objectContaining({
    domainId: owner.domainId,
    kind: "OBJECT_DETAIL",
    id: "Customer",
    ownerId: owner.userId,
    expectedRevision: null,
    definition: { panelId: "new" },
    references: [
      { targetKind: "OBJECT_TYPE", targetId: "Customer", usage: "object-detail.object-type" },
      { targetKind: "PANEL", targetId: "new", usage: "object-detail.panel" },
    ],
  }), viewer);
  expect(state.deleteStoredProduct).toHaveBeenCalledWith(expect.objectContaining({
    domainId: owner.domainId,
    kind: "OBJECT_DETAIL",
    id: "Customer",
    expectedRevision: null,
  }), viewer);
});

it("performs no mapping write after a modeling or new panel permission refusal", async () => {
  state.assertPermission.mockRejectedValueOnce(new HttpError(403, "Denied", "PERMISSION_DENIED"));
  await expect(clearObjectDetail(owner, viewer, "Customer")).rejects.toMatchObject({ code: "PERMISSION_DENIED" });
  state.requireGrant.mockRejectedValueOnce(new HttpError(403, "Denied", "PRODUCT_FORBIDDEN"));
  await expect(setObjectDetail(owner, viewer, "Customer", "new")).rejects.toMatchObject({ code: "PRODUCT_FORBIDDEN" });
  expect(state.upsertStoredProduct).not.toHaveBeenCalled();
  expect(state.deleteStoredProduct).not.toHaveBeenCalled();
  expect(state.validate).not.toHaveBeenCalled();
});
