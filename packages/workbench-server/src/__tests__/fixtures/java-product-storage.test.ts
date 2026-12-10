import { once } from "node:events";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { config } from "../../config/application";
import {
  batchUpsertStoredProducts,
  clearProductStorageCache,
  deleteStoredProduct,
  getStoredProduct,
  getStoredProductRevisions,
  getStoredProducts,
  listStoredProducts,
  migrateStoredProducts,
  parseProductStorageConflict,
  readStoredProductGraph,
  readStoredProductUsedBy,
  upsertStoredProduct,
} from "../../infrastructure/product-storage-client";
import { createFakeJavaProductStorage } from "./java-product-storage";

describe("createFakeJavaProductStorage HTTP fixture", () => {
  const previousQueryUrl = config.dataQuery.baseUrl;
  const fakeStorage = createFakeJavaProductStorage();
  const upserts: string[] = [];
  const deletes: string[] = [];
  const appUses = new Set<string>();
  let server: Server;

  beforeAll(async () => {
    const app = express();
    app.use(express.json());
    fakeStorage.mount(app, {
      prefix: "/java",
      token: "fixture-token",
      onUpsert: (_req, { record }) => { upserts.push(`${record.kind}:${record.id}`); },
      onDelete: (_req, deleted) => {
        for (const item of deleted) deletes.push(`${item.kind}:${item.id}`);
      },
      canEdit: (req, record) => req.header("tk") === record.ownerId,
      getApplicationUses: (_domainId, panelId) => ({
        applications: appUses.has(panelId)
          ? [{ id: "app-1", names: { en: "App 1" }, entryIds: ["main"] }]
          : [],
        frames: [],
      }),
    });
    server = app.listen(0, "127.0.0.1");
    await once(server, "listening");
    config.dataQuery.baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}/java`;
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "fixture-token");
  });

  afterAll(async () => {
    config.dataQuery.baseUrl = previousQueryUrl;
    vi.unstubAllEnvs();
    server.closeAllConnections();
    await new Promise<void>(resolve => server.close(() => resolve()));
  });

  beforeEach(() => {
    fakeStorage.clear();
    upserts.length = 0;
    deletes.length = 0;
    appUses.clear();
  });

  it("serves get, revisions, list, upsert, batch-upsert, delete (cascade + conflict), used-by, migrate, and product-graph", async () => {
    // 1. Upsert projections & panel
    const proj1 = await upsertStoredProduct({
      domainId: "d1",
      kind: "PROJECTION",
      id: "proj-orphan",
      ownerId: "alice",
      name: "Orphan",
      expectedRevision: 0,
      definition: { name: "Orphan", componentId: "@ontomato/sdk:ObjectSummary" },
      references: [{ targetKind: "COMPONENT", targetId: "@ontomato/sdk:ObjectSummary", usage: "projection.component" }],
    });
    expect(proj1.created).toBe(true);
    expect(proj1.record.revision).toBe(1);

    const proj2 = await upsertStoredProduct({
      domainId: "d1",
      kind: "PROJECTION",
      id: "proj-bob",
      ownerId: "bob",
      name: "Bob projection",
      expectedRevision: 0,
      definition: { name: "Bob projection", componentId: "@ontomato/sdk:ObjectSummary" },
      references: [{ targetKind: "COMPONENT", targetId: "@ontomato/sdk:ObjectSummary", usage: "projection.component" }],
    });
    expect(proj2.record.ownerId).toBe("bob");

    // Cross-kind ID conflict check
    await expect(upsertStoredProduct({
      domainId: "d1",
      kind: "PANEL",
      id: "proj-orphan",
      ownerId: "alice",
      name: "Conflict",
      expectedRevision: 0,
      definition: { name: "Conflict" },
      references: [],
    })).rejects.toSatisfy(error => parseProductStorageConflict(error)?.kind === "ID_CONFLICT");

    // Batch upsert panel + object detail
    const batched = await batchUpsertStoredProducts({
      domainId: "d1",
      items: [
        {
          kind: "PANEL",
          id: "panel-1",
          ownerId: "alice",
          name: "Panel 1",
          expectedRevision: 0,
          definition: {
            name: "Panel 1",
            manifest: {
              state: {},
              members: {
                orphan: { target: { projectionId: "proj-orphan" } },
                bob: { target: { projectionId: "proj-bob" } },
              },
            },
          },
          references: [
            { targetKind: "PROJECTION", targetId: "proj-orphan", usage: "member.projection" },
            { targetKind: "PROJECTION", targetId: "proj-bob", usage: "member.projection" },
          ],
        },
        {
          kind: "OBJECT_DETAIL",
          id: "Customer",
          ownerId: "alice",
          name: "Customer",
          expectedRevision: null,
          definition: { panelId: "panel-1" },
          references: [
            { targetKind: "PANEL", targetId: "panel-1", usage: "object-detail.panel" },
            { targetKind: "OBJECT_TYPE", targetId: "Customer", usage: "object-detail.object-type" },
          ],
        },
      ],
    });
    expect(batched.records).toHaveLength(2);

    // 2. Get + cache hit + updateRaw cache invalidation
    const fetched = await getStoredProducts("d1", "PANEL", ["panel-1", "missing"]);
    expect([...fetched.keys()]).toEqual(["panel-1"]);
    fakeStorage.updateRaw("d1", "PANEL", "panel-1", current => ({
      definition: { ...current.definition!, mutated: true },
    }));
    const refetched = await getStoredProduct("d1", "PANEL", "panel-1");
    expect(refetched?.definition).toMatchObject({ mutated: true });

    // 3. Revisions + List with targetFilter + UsedBy + ProductGraph
    const revisions = await getStoredProductRevisions("d1", [{ kind: "PANEL", id: "panel-1" }]);
    expect(revisions).toMatchObject([{ id: "panel-1", revision: 1 }]);

    const listed = await listStoredProducts({
      domainId: "d1",
      kind: "PROJECTION",
      targetFilter: { targetKind: "COMPONENT", targetIds: ["@ontomato/sdk:ObjectSummary"] },
      sort: "name",
      includeDefinition: true,
    });
    expect(listed.items.map(i => i.id)).toEqual(["proj-bob", "proj-orphan"]);

    const usedBy = await readStoredProductUsedBy({
      domainId: "d1",
      targetKind: "PANEL",
      targetId: "panel-1",
      allDomains: false,
    });
    expect(usedBy.objectDetails).toEqual([{ domainId: "d1", className: "Customer" }]);

    const graph = await readStoredProductGraph({ domainId: "d1" }, { token: "alice" });
    expect(graph.panels.map(p => p.id)).toEqual(["panel-1"]);
    expect(graph.objectDetailMappings).toEqual([{ className: "Customer", panelId: "panel-1" }]);

    // 4. Delete blocked by OBJECT_DETAIL and appUses, then succeeds with cascade respecting canEdit
    await expect(deleteStoredProduct({
      domainId: "d1",
      kind: "PANEL",
      id: "panel-1",
      expectedRevision: 1,
      cascadeExclusiveProjections: true,
      enforceUserAuthorization: true,
    }, { token: "alice" })).rejects.toSatisfy(error => {
      const conflict = parseProductStorageConflict(error);
      return conflict?.kind === "OBJECT_IN_USE" && conflict.error.usedBy.objectDetails.length === 1;
    });

    await deleteStoredProduct({ domainId: "d1", kind: "OBJECT_DETAIL", id: "Customer" });
    appUses.add("panel-1");
    await expect(deleteStoredProduct({
      domainId: "d1",
      kind: "PANEL",
      id: "panel-1",
      expectedRevision: 1,
      cascadeExclusiveProjections: true,
      enforceUserAuthorization: true,
    }, { token: "alice" })).rejects.toSatisfy(error => {
      const conflict = parseProductStorageConflict(error);
      return conflict?.kind === "OBJECT_IN_USE" && conflict.error.usedBy.applications.length === 1;
    });

    appUses.delete("panel-1");
    const deleted = await deleteStoredProduct({
      domainId: "d1",
      kind: "PANEL",
      id: "panel-1",
      expectedRevision: 1,
      cascadeExclusiveProjections: true,
      enforceUserAuthorization: true,
    }, { token: "alice" });
    expect(deleted.deleted.map(d => `${d.kind}:${d.id}`)).toEqual(["PANEL:panel-1", "PROJECTION:proj-orphan"]);
    expect(fakeStorage.get("d1", "PROJECTION", "proj-bob")).toBeDefined();

    // 5. Migrate idempotently
    const migrated = await migrateStoredProducts({
      items: [{
        domainId: "d1",
        kind: "PROJECTION",
        id: "proj-bob",
        ownerId: "bob",
        name: "Bob projection",
        revision: 1,
        definition: { name: "Bob projection" },
        createdAt: "2026-01-01T00:00:00Z",
        updatedAt: "2026-01-01T00:00:00Z",
        references: [],
      }, {
        domainId: "d1",
        kind: "PANEL",
        id: "migrated-panel",
        ownerId: "alice",
        name: "Migrated",
        revision: 3,
        definition: { name: "Migrated" },
        createdAt: "2026-01-01T00:00:00Z",
        updatedAt: "2026-01-01T00:00:00Z",
        references: [],
      }],
    });
    expect(migrated).toEqual({ inserted: 1, skippedExisting: 1, skippedMissingDomains: [] });
    clearProductStorageCache();
    expect(await getStoredProduct("d1", "PANEL", "migrated-panel")).toMatchObject({ revision: 3 });
  });
});
