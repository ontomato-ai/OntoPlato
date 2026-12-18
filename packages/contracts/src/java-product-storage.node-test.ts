import assert from "node:assert/strict";
import test from "node:test";
import {
  JAVA_PERSONAL_PRODUCT_STORAGE_PATHS,
  JAVA_PRODUCT_STORAGE_PATHS,
  personalMetricPlaceholder,
  personalProductBatchUpsertRequestSchema,
  personalProductBatchUpsertResponseSchema,
  personalProductDeleteRequestSchema,
  personalProductDeleteResponseSchema,
  personalProductGetRequestSchema,
  personalProductGetResponseSchema,
  personalProductListRequestSchema,
  personalProductListResponseSchema,
  storedProductRecordSchema,
  productStorageBatchUpsertRequestSchema,
  productStorageBatchUpsertResponseSchema,
  productStorageDeleteRequestSchema,
  productStorageDeleteResponseSchema,
  productStorageGetRequestSchema,
  productStorageGetResponseSchema,
  productStorageListRequestSchema,
  productStorageListResponseSchema,
  productStorageObjectInUseErrorSchema,
  productStoragePolicyCatalogRequestSchema,
  productStoragePolicyCatalogResponseSchema,
  productStorageProductGraphRequestSchema,
  productStorageProductGraphResponseSchema,
  productStorageRevisionsRequestSchema,
  productStorageRevisionsResponseSchema,
  productStorageUpsertRequestSchema,
  productStorageUpsertResponseSchema,
  productStorageUsedByRequestSchema,
  productStorageUsedByResponseSchema,
} from "./java-product-storage";

const sampleRecord = {
  domainId: "univ_demo",
  kind: "PANEL" as const,
  id: "panel-1",
  ownerId: "user-1",
  name: "Sales panel",
  status: "ACTIVE",
  revision: 2,
  storageVersion: "123456",
  createdAt: "2026-12-01T00:00:00.000Z",
  updatedAt: "2026-12-02T00:00:00.000Z",
  scope: "domain" as const,
  definition: { name: "Sales panel", manifest: { state: {}, members: {} } },
  references: [
    { targetKind: "PROJECTION" as const, targetId: "proj-1", usage: "member.projection" as const },
  ],
};

const sampleUsedBy = {
  applications: [{ applicationId: "app-1", names: { en: "Sales" }, entryId: "entry-1", path: "/apps/sales/home" }],
  frames: [{ id: "app-2", names: { en: "Ops" } }],
  panels: [{ domainId: null, id: "builtin-product-home", name: "Home", builtin: true }],
  projections: [{ domainId: "univ_demo", id: "proj-1", name: "Orders", builtin: false }],
  objectDetails: [{ domainId: "univ_demo", className: "Order" }],
  components: [{ domainId: "univ_demo", id: "domain-component:card", name: "Card" }],
  agents: [{ domainId: "univ_demo", id: "agent-1", name: "Analyst" }],
  hiddenCounts: { panels: 0, projections: 1, components: 0, agents: 0 },
};

test("java-product-storage exposes the canonical internal endpoint paths", () => {
  assert.deepEqual(JAVA_PRODUCT_STORAGE_PATHS, {
    get: "/internal/product-storage/get",
    revisions: "/internal/product-storage/revisions",
    list: "/internal/product-storage/list",
    upsert: "/internal/product-storage/upsert",
    batchUpsert: "/internal/product-storage/batch-upsert",
    delete: "/internal/product-storage/delete",
    usedBy: "/internal/product-storage/references/used-by",
    policyCatalog: "/internal/product-storage/policy-catalog",
    productGraph: "/internal/product-storage/product-graph",
    migrateOwnerApps: "/internal/product-storage/migrate-owner-apps",
  });
});

test("validates get, revisions, and list request/response contracts", () => {
  const getReq = {
    domainId: "univ_demo",
    kind: "PANEL" as const,
    ids: ["panel-1", "panel-2"],
    knownRevisions: { "panel-2": { revision: 3, storageVersion: "99" } },
    includeReferences: true,
  };
  assert.deepEqual(productStorageGetRequestSchema.parse(getReq), getReq);
  assert.deepEqual(
    productStorageGetResponseSchema.parse({ items: [sampleRecord], unchangedIds: ["panel-2"] }),
    { items: [sampleRecord], unchangedIds: ["panel-2"] },
  );

  const revReq = {
    domainId: "univ_demo",
    targets: [{ kind: "PANEL" as const, id: "panel-1" }, { kind: "OBJECT_DETAIL" as const, id: "Order" }],
  };
  assert.deepEqual(productStorageRevisionsRequestSchema.parse(revReq), revReq);
  const { definition: _def, references: _refs, ...revisionOnly } = sampleRecord;
  assert.deepEqual(productStorageRevisionsResponseSchema.parse({ items: [revisionOnly] }), { items: [revisionOnly] });

  const listReq = {
    domainId: "univ_demo",
    allDomains: false,
    kind: "PROJECTION" as const,
    ids: null,
    ownerIds: ["user-1"],
    targetFilter: { targetKind: "COMPONENT" as const, targetIds: ["@ontomato/sdk:ObjectList"], usage: null },
    includeDefinition: true,
    includeReferences: false,
    limit: 20,
  };
  assert.deepEqual(productStorageListRequestSchema.parse(listReq), listReq);
  assert.deepEqual(
    productStorageListResponseSchema.parse({
      items: [{ ...sampleRecord, definition: null, references: null }],
      total: 1,
    }),
    { items: [{ ...sampleRecord, definition: null, references: null }], total: 1 },
  );
  assert.equal(productStorageListRequestSchema.safeParse({ ...listReq, sort: "updated" }).success, false);
});

test("validates upsert, batch-upsert, delete, used-by, and conflict error contracts", () => {
  const upsertReq = {
    domainId: "univ_demo",
    kind: "PANEL" as const,
    id: "panel-1",
    ownerId: "user-1",
    name: "My Panel",
    status: "ACTIVE",
    expectedRevision: 0,
    definition: {},
    references: [],
    firstPublication: { access: "private" as const, policyId: null },
    enforceUserAuthorization: true,
  };
  assert.deepEqual(productStorageUpsertRequestSchema.parse(upsertReq), upsertReq);
  assert.equal(productStorageUpsertRequestSchema.safeParse({ ...upsertReq, ownerId: null }).success, true);
  assert.equal(productStorageUpsertRequestSchema.safeParse({ ...upsertReq, expectedRevision: null }).success, true);
  assert.equal(productStorageUpsertRequestSchema.safeParse({ ...upsertReq, expectedRevision: -1 }).success, false);
  assert.deepEqual(
    productStorageUpsertResponseSchema.parse({ record: sampleRecord, created: true }),
    { record: sampleRecord, created: true },
  );

  const batchReq = {
    domainId: "univ_demo",
    items: [
      {
        kind: "PROJECTION" as const,
        id: "proj-1",
        ownerId: "user-1",
        name: "Orders",
        expectedRevision: 0,
        definition: {},
        references: [{ targetKind: "COMPONENT" as const, targetId: "@ontomato/sdk:ObjectList", usage: "projection.component" as const }],
      },
    ],
    enforceUserAuthorization: true,
  };
  assert.deepEqual(productStorageBatchUpsertRequestSchema.parse(batchReq), batchReq);
  assert.deepEqual(productStorageBatchUpsertResponseSchema.parse({ records: [sampleRecord] }), { records: [sampleRecord] });

  const deleteReq = {
    domainId: "univ_demo",
    kind: "PANEL" as const,
    id: "panel-1",
    expectedRevision: 3,
    cascadeExclusiveProjections: true,
    cascadeAllowedProjectionIds: ["proj-1"],
    cascadeExcludedProjectionIds: ["proj-2"],
    ignoreReferrers: [{ kind: "PANEL" as const, id: "panel-parent" }],
    enforceUserAuthorization: true,
  };
  assert.deepEqual(productStorageDeleteRequestSchema.parse(deleteReq), deleteReq);
  assert.deepEqual(
    productStorageDeleteResponseSchema.parse({
      deleted: [{ kind: "PANEL", id: "panel-1", revision: 3 }],
      retainedProjectionIdsWithoutEdit: ["proj-locked"],
    }),
    {
      deleted: [{ kind: "PANEL", id: "panel-1", revision: 3 }],
      retainedProjectionIdsWithoutEdit: ["proj-locked"],
    },
  );

  const inUseError = { code: "OBJECT_IN_USE" as const, message: "Panel is referenced", usedBy: sampleUsedBy };
  assert.deepEqual(productStorageObjectInUseErrorSchema.parse(inUseError), inUseError);

  const usedByReq = {
    domainId: "univ_demo",
    targetKind: "COMPONENT" as const,
    targetId: "@ontomato/sdk:ObjectList",
    allDomains: false,
    filterByViewer: true,
  };
  assert.deepEqual(productStorageUsedByRequestSchema.parse(usedByReq), usedByReq);
  assert.deepEqual(productStorageUsedByResponseSchema.parse(sampleUsedBy), sampleUsedBy);
});

test("validates product-graph request/response contracts", () => {
  const graphReq = { domainId: "univ_demo", locale: "zh-CN" };
  assert.deepEqual(productStorageProductGraphRequestSchema.parse(graphReq), graphReq);
  const graphRes = {
    panels: [
      {
        id: "panel-1",
        name: "Sales panel",
        revision: 2,
        template: false,
        builtin: false,
        references: [{ targetKind: "PROJECTION" as const, targetId: "proj-1", usage: "member.projection" as const }],
      },
    ],
    projections: [
      {
        id: "proj-1",
        name: "Orders",
        revision: 1,
        shared: true,
        builtin: false,
        references: [{ targetKind: "OBJECT_TYPE" as const, targetId: "Order", usage: "projection.object-type" as const }],
      },
    ],
    objectDetailMappings: [{ className: "Order", panelId: "panel-1" }],
    applications: [
      {
        id: "app-1",
        names: { en: "Sales" },
        canMaintain: true,
        framePanelId: "builtin-product-platform-frame",
        panelIds: ["panel-1"],
        defaultAgentIds: ["agent-1"],
      },
    ],
    authorization: {
      rolePolicies: [{ roleId: "role-1", policyId: "pol-1", kind: "OBJECT" as const }],
      domainPolicyId: "pol-domain",
      domainSharedByKind: { PROJECTION: ["proj-1"] },
      entries: [{ id: "entry-1", applicationId: "app-1", names: { en: "Orders" }, pageKey: "orders" }],
      policyGrants: [{ policyId: "pol-1", targetKind: "PANEL", targetKey: "panel-1", verb: "USE", scope: null, levelLabel: "Use" }],
    },
    objectTypes: { Order: "Order" },
    interfaces: { Facility: "Facility" },
    actions: { "order.approve": "Approve order" },
    metrics: { "metric-1": "Revenue" },
  };
  assert.deepEqual(productStorageProductGraphResponseSchema.parse(graphRes), graphRes);
});

test("validates policy-catalog request/response contracts", () => {
  const req = { domainId: "univ_demo", locale: "zh-CN", includeDistribution: true };
  assert.deepEqual(productStoragePolicyCatalogRequestSchema.parse(req), req);
  assert.equal(productStoragePolicyCatalogRequestSchema.safeParse({ ...req, extra: 1 }).success, false);

  const res = {
    panels: [{ id: "panel-1", label: "Orders", description: "Order panel", ownerId: "user-1" }],
    projections: [{ id: "builtin-product-list", label: "List" }],
    components: [{ id: "@ontomato/sdk:ObjectList", label: "ObjectList", description: null, ownerId: null }],
  };
  assert.deepEqual(productStoragePolicyCatalogResponseSchema.parse(res), res);
  assert.equal(productStoragePolicyCatalogResponseSchema.safeParse({ ...res, agents: [] }).success, false);
});

test("stored records read their scope, defaulting to domain, while public writes cannot send one", () => {
  const { scope: _scope, ...withoutScope } = sampleRecord;
  assert.equal(storedProductRecordSchema.parse(withoutScope).scope, "domain");
  assert.equal(storedProductRecordSchema.parse({ ...sampleRecord, scope: "personal" }).scope, "personal");
  assert.equal(storedProductRecordSchema.safeParse({ ...sampleRecord, scope: "shared" }).success, false);
  const upsert = {
    domainId: "univ_demo", kind: "PANEL", id: "panel-1", ownerId: "user-1", name: "Sales panel",
    expectedRevision: null, definition: {}, references: [],
  };
  assert.equal(productStorageUpsertRequestSchema.safeParse(upsert).success, true);
  assert.equal(productStorageUpsertRequestSchema.safeParse({ ...upsert, scope: "personal" }).success, false);
  const { domainId: _domainId, ...item } = upsert;
  assert.equal(productStorageBatchUpsertRequestSchema.safeParse({ domainId: "univ_demo", items: [{ ...item, scope: "personal" }] }).success, false);
});

test("personal storage has its own four endpoints and never takes owner, app owner, coauthors, publication or scope", () => {
  assert.deepEqual(JAVA_PERSONAL_PRODUCT_STORAGE_PATHS, {
    get: "/internal/product-storage/personal/get",
    list: "/internal/product-storage/personal/list",
    batchUpsert: "/internal/product-storage/personal/batch-upsert",
    delete: "/internal/product-storage/personal/delete",
  });
  const personal = { ...sampleRecord, scope: "personal" as const };

  assert.ok(personalProductGetRequestSchema.safeParse({
    domainId: "univ_demo", keys: [{ kind: "PANEL", id: "panel-1" }, { kind: "PROJECTION", id: "proj-1" }], includeDependencies: true,
  }).success);
  for (const keys of [[], [{ kind: "COMPONENT", id: "c" }]])
    assert.equal(personalProductGetRequestSchema.safeParse({ domainId: "univ_demo", keys }).success, false);
  assert.deepEqual(personalProductGetResponseSchema.parse({
    items: [{ ...personal, personalDependencies: [{ kind: "METRIC", id: "metric-1", name: "Revenue" }] }],
  }).items[0].personalDependencies, [{ kind: "METRIC", id: "metric-1", name: "Revenue" }]);

  assert.ok(personalProductListRequestSchema.safeParse({ domainId: "univ_demo", kind: "PROJECTION", includeDefinition: true }).success);
  assert.equal(personalProductListRequestSchema.safeParse({ domainId: "univ_demo", kind: "PANEL", ownerIds: ["other"] }).success, false);
  assert.equal(personalProductListResponseSchema.parse({ items: [personal], total: 1 }).items[0].scope, "personal");

  const placeholder = personalMetricPlaceholder("revenue");
  const item = {
    kind: "PROJECTION", id: "proj-1", name: "Revenue", expectedRevision: null,
    definition: { data: { result: { source: { object: { literal: { className: "platform:MetricView", primaryKey: placeholder } } } } } },
    references: [{ targetKind: "METRIC", targetId: placeholder, usage: "projection.metric" }],
  };
  const settlement = {
    metricRefKey: "revenue",
    source: { sessionId: "session-1", runId: "run-1", artifactId: "artifact-1" },
    question: "Revenue by region", recipe: { kind: "dsl" },
  };
  const batch = { domainId: "univ_demo", items: [item], personalMetrics: [settlement] };
  assert.ok(personalProductBatchUpsertRequestSchema.safeParse(batch).success);
  for (const forbidden of [
    { ownerId: "user-1" }, { ownerAppId: "app-1" }, { coauthorIds: [] }, { firstPublication: { access: "private" } }, { scope: "personal" },
  ]) assert.equal(personalProductBatchUpsertRequestSchema.safeParse({ ...batch, items: [{ ...item, ...forbidden }] }).success, false);
  assert.equal(personalProductBatchUpsertRequestSchema.safeParse({ ...batch, personalMetrics: [settlement, settlement] }).success, false);
  assert.equal(personalProductBatchUpsertRequestSchema.safeParse({ ...batch, items: [{ ...item, kind: "COMPONENT" }] }).success, false);
  assert.equal(personalProductBatchUpsertRequestSchema.safeParse({ ...batch, items: [] }).success, false);
  assert.deepEqual(personalProductBatchUpsertResponseSchema.parse({
    records: [personal], metricIds: { revenue: "metric-1" },
  }).metricIds, { revenue: "metric-1" });

  assert.ok(personalProductDeleteRequestSchema.safeParse({ domainId: "univ_demo", kind: "PANEL", id: "panel-1", expectedRevision: 2 }).success);
  assert.equal(personalProductDeleteRequestSchema.safeParse({ domainId: "univ_demo", kind: "PANEL", id: "panel-1", ownerId: "u" }).success, false);
  assert.deepEqual(personalProductDeleteResponseSchema.parse({
    deleted: [{ kind: "PANEL", id: "panel-1" }, { kind: "PROJECTION", id: "proj-1" }, { kind: "METRIC", id: "metric-1" }],
  }).deleted.length, 3);
});
