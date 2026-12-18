import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { BackendResponseError } from "../../utils/backend-client";
import {
  batchUpsertStoredProducts,
  clearProductStorageCache,
  deleteStoredProduct,
  getProductStorageCacheSize,
  getStoredProduct,
  getStoredProducts,
  postStorage,
  upsertStoredProduct,
} from "../product-storage-client";

const mocks = vi.hoisted(() => ({
  backendPost: vi.fn(),
}));

vi.mock("../../utils/backend-client", async original => ({
  ...await original<typeof import("../../utils/backend-client")>(),
  backendPost: mocks.backendPost,
}));

function storedRecord(overrides: Partial<{
  domainId: string;
  kind: "PANEL" | "PROJECTION" | "COMPONENT" | "OBJECT_DETAIL";
  id: string;
  ownerId: string;
  name: string;
  revision: number;
  storageVersion: string;
  definition: Record<string, unknown>;
}> = {}) {
  return {
    domainId: overrides.domainId ?? "dom-1",
    scope: "domain",
    kind: overrides.kind ?? "PANEL",
    id: overrides.id ?? "panel-1",
    ownerId: overrides.ownerId ?? "user-1",
    name: overrides.name ?? "Panel 1",
    status: "ACTIVE",
    revision: overrides.revision ?? 1,
    storageVersion: overrides.storageVersion ?? "100",
    createdAt: "2026-12-01T00:00:00.000Z",
    updatedAt: "2026-12-01T00:00:00.000Z",
    definition: overrides.definition ?? { name: "Panel 1" },
  };
}

describe("product-storage-client revision & storageVersion read cache", () => {
  beforeEach(() => {
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "test-service-token");
    clearProductStorageCache();
    mocks.backendPost.mockReset();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
    clearProductStorageCache();
  });

  it("preserves a Java storage refusal and its full problem", async () => {
    const problem = {
      code: "MANAGEMENT_FORBIDDEN", message: "Permission required",
      params: { operation: "authorization.policies.change", operationLabel: "Change policies" },
      correlationId: "corr-storage", detail: "Policy operation denied",
    };
    mocks.backendPost.mockRejectedValueOnce(new BackendResponseError(403, JSON.stringify(problem)));

    await expect(postStorage("save", "/internal/product-storage/test", {})).rejects.toMatchObject({
      status: 403, code: problem.code, message: problem.message, source: "java", params: problem.params, problem,
    });
  });

  it("keeps the default storage code for a legacy numeric 403 envelope", async () => {
    const message = "Edit access denied";
    const params = { objectKind: "PANEL", verb: "EDIT" };
    mocks.backendPost.mockRejectedValueOnce(new BackendResponseError(403, JSON.stringify({ code: 403, message, params })));

    await expect(postStorage("save", "/internal/product-storage/test", {})).rejects.toMatchObject({
      status: 403, code: "OBJECT_FORBIDDEN", message, source: "java", params,
      problem: { code: "OBJECT_FORBIDDEN", message, params },
    });
  });

  it("keeps the default storage code for a refusal without a structured problem", async () => {
    mocks.backendPost.mockRejectedValueOnce(new BackendResponseError(403, "Forbidden"));
    await expect(postStorage("save", "/internal/product-storage/test", {})).rejects.toMatchObject({
      status: 403, code: "OBJECT_FORBIDDEN", source: "java",
    });
  });

  it("caches fetched records and sends knownRevisions on subsequent reads, serving unchangedIds from cache", async () => {
    const initial = storedRecord({ id: "panel-1", revision: 2, storageVersion: "501" });
    mocks.backendPost
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [initial], unchangedIds: [] }) })
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [], unchangedIds: ["panel-1"] }) });

    const first = await getStoredProducts("dom-1", "PANEL", ["panel-1"]);
    expect(first.get("panel-1")).toEqual(initial);
    expect(getProductStorageCacheSize()).toBe(1);
    expect(mocks.backendPost.mock.calls[0]![2]).toEqual({
      domainId: "dom-1",
      kind: "PANEL",
      ids: ["panel-1"],
      includeReferences: false,
    });

    const second = await getStoredProducts("dom-1", "PANEL", ["panel-1"]);
    expect(second.get("panel-1")).toEqual(initial);
    expect(mocks.backendPost.mock.calls[1]![2]).toEqual({
      domainId: "dom-1",
      kind: "PANEL",
      ids: ["panel-1"],
      knownRevisions: { "panel-1": { revision: 2, storageVersion: "501" } },
      includeReferences: false,
    });
  });

  it("refreshes cached entry when Java returns a newer revision or storageVersion", async () => {
    const v1 = storedRecord({ id: "panel-1", revision: 1, storageVersion: "100", definition: { name: "V1" } });
    const v2 = storedRecord({ id: "panel-1", revision: 2, storageVersion: "101", definition: { name: "V2" } });
    mocks.backendPost
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [v1], unchangedIds: [] }) })
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [v2], unchangedIds: [] }) })
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [], unchangedIds: ["panel-1"] }) });

    await getStoredProduct("dom-1", "PANEL", "panel-1");
    const updated = await getStoredProduct("dom-1", "PANEL", "panel-1");
    expect(updated?.revision).toBe(2);
    expect(updated?.definition).toEqual({ name: "V2" });

    const cached = await getStoredProduct("dom-1", "PANEL", "panel-1");
    expect(cached).toEqual(v2);
    expect(mocks.backendPost.mock.calls[2]![2].knownRevisions).toEqual({
      "panel-1": { revision: 2, storageVersion: "101" },
    });
  });

  it("updates cache immediately after upsert and batchUpsert", async () => {
    const upserted = storedRecord({ id: "panel-2", revision: 1, storageVersion: "200" });
    const batched = storedRecord({ kind: "PROJECTION", id: "proj-1", revision: 3, storageVersion: "300" });
    mocks.backendPost
      .mockResolvedValueOnce({ text: JSON.stringify({ record: upserted, created: true }) })
      .mockResolvedValueOnce({ text: JSON.stringify({ records: [batched] }) })
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [], unchangedIds: ["panel-2"] }) })
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [], unchangedIds: ["proj-1"] }) });

    await upsertStoredProduct({
      domainId: "dom-1",
      kind: "PANEL",
      id: "panel-2",
      ownerId: "user-1",
      name: "Panel 2",
      expectedRevision: 0,
      definition: { name: "Panel 2" },
      references: [],
      enforceUserAuthorization: false,
    });
    await batchUpsertStoredProducts({
      domainId: "dom-1",
      items: [{
        kind: "PROJECTION",
        id: "proj-1",
        ownerId: "user-1",
        name: "Proj 1",
        expectedRevision: 2,
        definition: { name: "Proj 1" },
        references: [],
      }],
      enforceUserAuthorization: false,
    });

    expect(getProductStorageCacheSize()).toBe(2);
    expect(await getStoredProduct("dom-1", "PANEL", "panel-2")).toEqual(upserted);
    expect(await getStoredProduct("dom-1", "PROJECTION", "proj-1")).toEqual(batched);
  });

  it("evicts both deleted panel and cascaded exclusive projections from cache on delete", async () => {
    const panel = storedRecord({ kind: "PANEL", id: "panel-1", revision: 1, storageVersion: "10" });
    const proj = storedRecord({ kind: "PROJECTION", id: "proj-1", revision: 1, storageVersion: "11" });
    mocks.backendPost
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [panel], unchangedIds: [] }) })
      .mockResolvedValueOnce({ text: JSON.stringify({ items: [proj], unchangedIds: [] }) })
      .mockResolvedValueOnce({
        text: JSON.stringify({
          deleted: [
            { kind: "PROJECTION", id: "proj-1", revision: 1 },
            { kind: "PANEL", id: "panel-1", revision: 1 },
          ],
          retainedProjectionIdsWithoutEdit: [],
        }),
      });

    await getStoredProduct("dom-1", "PANEL", "panel-1");
    await getStoredProduct("dom-1", "PROJECTION", "proj-1");
    expect(getProductStorageCacheSize()).toBe(2);

    await deleteStoredProduct({
      domainId: "dom-1",
      kind: "PANEL",
      id: "panel-1",
      expectedRevision: 1,
      cascadeExclusiveProjections: true,
      enforceUserAuthorization: false,
    });

    expect(getProductStorageCacheSize()).toBe(0);
  });

  it("never caches failed, timeout, or 5xx responses as missing or empty", async () => {
    mocks.backendPost
      .mockRejectedValueOnce(new BackendResponseError(503, JSON.stringify({ message: "unavailable" })))
      .mockResolvedValueOnce({
        text: JSON.stringify({
          items: [storedRecord({ id: "panel-1", revision: 1, storageVersion: "42" })],
          unchangedIds: [],
        }),
      });

    await expect(getStoredProduct("dom-1", "PANEL", "panel-1")).rejects.toThrow();
    expect(getProductStorageCacheSize()).toBe(0);

    const recovered = await getStoredProduct("dom-1", "PANEL", "panel-1");
    expect(recovered?.id).toBe("panel-1");
    expect(mocks.backendPost.mock.calls[1]![2].knownRevisions).toBeUndefined();
  });
});
