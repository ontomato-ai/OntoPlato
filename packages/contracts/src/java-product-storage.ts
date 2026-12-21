import { z } from "zod";
import { entryDependencySchema } from "./entry-dependencies";
import {
  GOVERNED_PRODUCT_KINDS,
  REFERENCE_TARGET_KINDS,
  REFERENCE_USAGES,
  governedProductKindSchema,
  productReferenceEdgeSchema,
  referenceTargetKindSchema,
  referenceUsageSchema,
  type GovernedProductKind,
  type ProductReferenceEdge,
  type ReferenceTargetKind,
  type ReferenceUsage,
} from "./product-reference-edges";

export {
  GOVERNED_PRODUCT_KINDS,
  REFERENCE_TARGET_KINDS,
  REFERENCE_USAGES,
  governedProductKindSchema,
  productReferenceEdgeSchema,
  referenceTargetKindSchema,
  referenceUsageSchema,
  type GovernedProductKind,
  type ProductReferenceEdge,
  type ReferenceTargetKind,
  type ReferenceUsage,
};

export const JAVA_PRODUCT_STORAGE_BASE_PATH = "/internal/product-storage";

export const JAVA_PRODUCT_STORAGE_PATHS = {
  get: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/get`,
  revisions: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/revisions`,
  list: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/list`,
  upsert: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/upsert`,
  batchUpsert: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/batch-upsert`,
  delete: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/delete`,
  usedBy: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/references/used-by`,
  policyCatalog: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/policy-catalog`,
  productGraph: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/product-graph`,
  migrateOwnerApps: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/migrate-owner-apps`,
} as const;

/**
 * The caller's own personal panels and projections. Every call forwards the interactive login of the owner; Java takes the
 * owner and domain from that authenticated subject (the body's `domainId` must match it) and refuses shares, previews, API
 * keys, agent runs and service credentials. No request carries an owner, app owner, coauthors, first publication or scope.
 */
export const JAVA_PERSONAL_PRODUCT_STORAGE_PATHS = {
  get: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/personal/get`,
  list: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/personal/list`,
  batchUpsert: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/personal/batch-upsert`,
  delete: `${JAVA_PRODUCT_STORAGE_BASE_PATH}/personal/delete`,
} as const;

export const PRODUCT_STORAGE_ERROR_CODES = [
  "ID_CONFLICT",
  "REVISION_CONFLICT",
  "OBJECT_IN_USE",
  "RESOURCE_OWNED_BY_ANOTHER_APP",
  "RESOURCE_NOT_OWNED_BY_APP",
] as const;

export const productStorageErrorCodeSchema = z.enum(PRODUCT_STORAGE_ERROR_CODES);
export type ProductStorageErrorCode = z.infer<typeof productStorageErrorCodeSchema>;

const id = z.string().min(1);
const jsonObjectSchema = z.record(z.unknown());
const dependencyScopeSchema = entryDependencySchema.shape.scope.unwrap();

/** Revision-only metadata returned by `/revisions` and embedded in full stored records. */
export const storedProductRevisionSchema = z.object({
  domainId: id,
  kind: governedProductKindSchema,
  id,
  ownerId: z.string().nullable(),
  coauthorIds: z.array(z.string()).optional(),
  effectiveCoauthorIds: z.array(z.string()).optional(),
  ownerAppId: z.string().nullable().optional(),
  name: z.string(),
  status: z.string().min(1),
  revision: z.number().int().positive(),
  storageVersion: z.string().min(1),
  createdAt: z.string().min(1),
  updatedAt: z.string().min(1),
  /**
   * Read side only: `personal` rows belong to their owner alone and never appear in domain reads. Public writes never send
   * a scope; personal rows are written only through the personal endpoints below.
   */
  scope: z.enum(["domain", "personal"]).default("domain"),
}).strict();

export type StoredProductRevision = z.infer<typeof storedProductRevisionSchema>;

/** Stored governed product object record returned by Java product storage endpoints. */
export const storedProductRecordSchema = storedProductRevisionSchema.extend({
  definition: jsonObjectSchema.nullish(),
  references: z.array(productReferenceEdgeSchema).nullish(),
}).strict();

export type StoredProductRecord = z.infer<typeof storedProductRecordSchema>;

export const productStorageKnownRevisionSchema = z.object({
  revision: z.number().int().positive(),
  storageVersion: z.string().min(1).nullish(),
}).strict();

export type ProductStorageKnownRevision = z.infer<typeof productStorageKnownRevisionSchema>;

export const productStorageTargetFilterSchema = z.object({
  targetKind: referenceTargetKindSchema,
  targetIds: z.array(id),
  usage: referenceUsageSchema.nullish(),
}).strict();

export type ProductStorageTargetFilter = z.infer<typeof productStorageTargetFilterSchema>;

export const productStorageFirstPublicationSchema = z.object({
  access: z.enum(["private", "domain", "policy"]),
  policyId: id.nullish(),
}).strict();

export type ProductStorageFirstPublication = z.infer<typeof productStorageFirstPublicationSchema>;

export const productStorageHiddenCountsSchema = z.object({
  panels: z.number().int().nonnegative(),
  projections: z.number().int().nonnegative(),
  components: z.number().int().nonnegative(),
  agents: z.number().int().nonnegative(),
}).strict();

export type ProductStorageHiddenCounts = z.infer<typeof productStorageHiddenCountsSchema>;

export const productStorageUsedBySchema = z.object({
  applications: z.array(z.object({
    applicationId: id,
    names: z.record(z.string(), z.string()),
    entryId: id,
    path: z.string(),
  }).strict()),
  frames: z.array(z.object({
    id,
    names: z.record(z.string(), z.string()),
  }).strict()),
  panels: z.array(z.object({
    domainId: id.nullable(),
    id,
    name: z.string(),
    builtin: z.boolean(),
  }).strict()),
  projections: z.array(z.object({
    domainId: id.nullable(),
    id,
    name: z.string(),
    builtin: z.boolean(),
  }).strict()),
  objectDetails: z.array(z.object({
    domainId: id,
    className: id,
  }).strict()),
  components: z.array(z.object({
    domainId: id,
    id,
    name: z.string(),
  }).strict()),
  agents: z.array(z.object({
    domainId: id,
    id,
    name: z.string(),
  }).strict()),
  hiddenCounts: productStorageHiddenCountsSchema,
}).strict();

export type ProductStorageUsedBy = z.infer<typeof productStorageUsedBySchema>;

export const productStorageObjectInUseErrorSchema = z.object({
  code: z.literal("OBJECT_IN_USE"),
  message: z.string(),
  usedBy: productStorageUsedBySchema,
}).strict();

export type ProductStorageObjectInUseError = z.infer<typeof productStorageObjectInUseErrorSchema>;

// 1. POST /internal/product-storage/get
export const productStorageGetRequestSchema = z.object({
  domainId: id,
  kind: governedProductKindSchema,
  ids: z.array(id),
  knownRevisions: z.record(id, productStorageKnownRevisionSchema).nullish(),
  includeReferences: z.boolean().optional(),
}).strict();

export type ProductStorageGetRequest = z.infer<typeof productStorageGetRequestSchema>;

export const productStorageGetResponseSchema = z.object({
  items: z.array(storedProductRecordSchema),
  unchangedIds: z.array(id),
}).strict();

export type ProductStorageGetResponse = z.infer<typeof productStorageGetResponseSchema>;

// 2. POST /internal/product-storage/revisions
export const productStorageRevisionTargetSchema = z.object({
  kind: governedProductKindSchema,
  id,
}).strict();

export type ProductStorageRevisionTarget = z.infer<typeof productStorageRevisionTargetSchema>;

export const productStorageRevisionsRequestSchema = z.object({
  domainId: id,
  targets: z.array(productStorageRevisionTargetSchema),
  includePersonal: z.boolean().optional(),
}).strict();

export type ProductStorageRevisionsRequest = z.infer<typeof productStorageRevisionsRequestSchema>;

export const productStorageRevisionsResponseSchema = z.object({
  items: z.array(storedProductRevisionSchema),
}).strict();

export type ProductStorageRevisionsResponse = z.infer<typeof productStorageRevisionsResponseSchema>;

// 3. POST /internal/product-storage/list
export const productStorageListRequestSchema = z.object({
  domainId: id.nullish(),
  allDomains: z.boolean().optional(),
  kind: governedProductKindSchema,
  ids: z.array(id).nullish(),
  ownerIds: z.array(id).nullish(),
  targetFilter: productStorageTargetFilterSchema.nullish(),
  includeDefinition: z.boolean().optional(),
  includeReferences: z.boolean().optional(),
  limit: z.number().int().positive().nullish(),
}).strict();

export type ProductStorageListRequest = z.infer<typeof productStorageListRequestSchema>;

export const productStorageListResponseSchema = z.object({
  items: z.array(storedProductRecordSchema),
  total: z.number().int().nonnegative(),
}).strict();

export type ProductStorageListResponse = z.infer<typeof productStorageListResponseSchema>;

// 4. POST /internal/product-storage/upsert
export const productStorageUpsertRequestSchema = z.object({
  domainId: id,
  kind: governedProductKindSchema,
  id,
  ownerId: z.string().min(1).nullable(),
  ownerAppId: id.nullable().optional(),
  name: z.string(),
  status: z.string().min(1).optional(),
  expectedRevision: z.number().int().nonnegative().nullable(),
  definition: jsonObjectSchema,
  references: z.array(productReferenceEdgeSchema),
  firstPublication: productStorageFirstPublicationSchema.nullish(),
  enforceUserAuthorization: z.boolean().optional(),
}).strict();

export type ProductStorageUpsertRequest = z.infer<typeof productStorageUpsertRequestSchema>;

export const productStorageUpsertResponseSchema = z.object({
  record: storedProductRecordSchema,
  created: z.boolean(),
}).strict();

export type ProductStorageUpsertResponse = z.infer<typeof productStorageUpsertResponseSchema>;

// 5. POST /internal/product-storage/batch-upsert
export const productStorageBatchUpsertItemSchema = productStorageUpsertRequestSchema
  .omit({ domainId: true })
  .extend({ domainId: id.optional() })
  .strict();

export type ProductStorageBatchUpsertItem = z.infer<typeof productStorageBatchUpsertItemSchema>;

export const productStorageBatchUpsertRequestSchema = z.object({
  domainId: id,
  items: z.array(productStorageBatchUpsertItemSchema),
  enforceUserAuthorization: z.boolean().optional(),
}).strict();

export type ProductStorageBatchUpsertRequest = z.infer<typeof productStorageBatchUpsertRequestSchema>;

export const productStorageBatchUpsertResponseSchema = z.object({
  records: z.array(storedProductRecordSchema),
}).strict();

export type ProductStorageBatchUpsertResponse = z.infer<typeof productStorageBatchUpsertResponseSchema>;

// 6. POST /internal/product-storage/delete
export const productStorageDeleteRequestSchema = z.object({
  domainId: id,
  kind: governedProductKindSchema,
  id,
  expectedRevision: z.number().int().positive().nullish(),
  cascadeExclusiveProjections: z.boolean().optional(),
  cascadeAllowedProjectionIds: z.array(id).nullish(),
  cascadeExcludedProjectionIds: z.array(id).nullish(),
  ignoreReferrers: z.array(productStorageRevisionTargetSchema).nullish(),
  enforceUserAuthorization: z.boolean().optional(),
}).strict();

export type ProductStorageDeleteRequest = z.infer<typeof productStorageDeleteRequestSchema>;

export const productStorageDeletedItemSchema = z.object({
  kind: governedProductKindSchema,
  id,
  revision: z.number().int().positive(),
}).strict();

export type ProductStorageDeletedItem = z.infer<typeof productStorageDeletedItemSchema>;

export const productStorageDeleteResponseSchema = z.object({
  deleted: z.array(productStorageDeletedItemSchema),
  retainedProjectionIdsWithoutEdit: z.array(id),
}).strict();

export type ProductStorageDeleteResponse = z.infer<typeof productStorageDeleteResponseSchema>;

// 7. POST /internal/product-storage/references/used-by
export const productStorageUsedByRequestSchema = z.object({
  domainId: id.nullable(),
  targetKind: referenceTargetKindSchema,
  targetId: id,
  allDomains: z.boolean().optional(),
  filterByViewer: z.boolean().optional(),
}).strict();

export type ProductStorageUsedByRequest = z.infer<typeof productStorageUsedByRequestSchema>;

export const productStorageUsedByResponseSchema = productStorageUsedBySchema;
export type ProductStorageUsedByResponse = ProductStorageUsedBy;

// 8. POST /internal/product-storage/product-graph
export const productStorageProductGraphRequestSchema = z.object({
  domainId: id,
  locale: z.string().min(1).nullish(),
}).strict();

export type ProductStorageProductGraphRequest = z.infer<typeof productStorageProductGraphRequestSchema>;

export const productStorageGraphPolicyGrantSchema = z.object({
  policyId: id,
  targetKind: id,
  targetKey: z.string(),
  verb: id,
  scope: dependencyScopeSchema.nullish(),
  levelLabel: z.string().min(1),
  scopeLabel: z.string().nullish(),
});

export const productStorageGraphAuthorizationSchema = z.object({
  rolePolicies: z.array(z.object({
    roleId: id,
    policyId: id,
    kind: z.enum(["MANAGEMENT", "OBJECT"]),
  })),
  domainPolicyId: id.nullish(),
  policyNames: z.record(z.string(), z.string()).nullish(),
  roleNames: z.record(z.string(), z.string()).nullish(),
  domainSharedByKind: z.record(z.string(), z.array(z.string())).nullish(),
  domainWideLabel: z.string().nullish(),
  entries: z.array(z.object({
    id,
    applicationId: id,
    names: z.record(z.string(), z.string()),
    pageKey: id,
  })),
  policyGrants: z.array(productStorageGraphPolicyGrantSchema),
});

export type ProductStorageGraphAuthorization = z.infer<typeof productStorageGraphAuthorizationSchema>;

export const productStorageGraphPanelSchema = z.object({
  id,
  name: z.string(),
  revision: z.number().int().positive().nullish(),
  template: z.boolean().nullish(),
  builtin: z.boolean().optional(),
  references: z.array(productReferenceEdgeSchema),
}).strict();

export type ProductStorageGraphPanel = z.infer<typeof productStorageGraphPanelSchema>;

export const productStorageGraphProjectionSchema = z.object({
  id,
  name: z.string(),
  revision: z.number().int().positive().nullish(),
  shared: z.boolean().optional(),
  builtin: z.boolean().optional(),
  references: z.array(productReferenceEdgeSchema),
}).strict();

export type ProductStorageGraphProjection = z.infer<typeof productStorageGraphProjectionSchema>;

export const productStorageGraphApplicationSchema = z.object({
  id,
  names: z.record(z.string(), z.string()),
  canMaintain: z.boolean(),
  framePanelId: id.nullish(),
  panelIds: z.array(id),
  defaultAgentIds: z.array(id),
}).strict();

export type ProductStorageGraphApplication = z.infer<typeof productStorageGraphApplicationSchema>;

export const productStorageProductGraphResponseSchema = z.object({
  panels: z.array(productStorageGraphPanelSchema),
  projections: z.array(productStorageGraphProjectionSchema),
  objectDetailMappings: z.array(z.object({
    className: id,
    panelId: id,
  }).strict()),
  applications: z.array(productStorageGraphApplicationSchema),
  authorization: productStorageGraphAuthorizationSchema.nullish(),
  objectTypes: z.record(z.string(), z.string()),
  interfaces: z.record(z.string(), z.string()).optional(),
  actions: z.record(z.string(), z.string()),
  metrics: z.record(z.string(), z.string()),
}).strict();

export type ProductStorageProductGraphResponse = z.infer<typeof productStorageProductGraphResponseSchema>;

// 9. POST /internal/product-storage/policy-catalog
export const productStoragePolicyCatalogRequestSchema = z.object({
  domainId: id,
  locale: z.string().min(1).nullish(),
  includeDistribution: z.boolean().optional(),
}).strict();

export type ProductStoragePolicyCatalogRequest = z.infer<typeof productStoragePolicyCatalogRequestSchema>;

export const productStoragePolicyCatalogItemSchema = z.object({
  id,
  label: z.string().min(1),
  description: z.string().nullish(),
  ownerId: z.string().nullish(),
}).strict();

export type ProductStoragePolicyCatalogItem = z.infer<typeof productStoragePolicyCatalogItemSchema>;

export const productStoragePolicyCatalogResponseSchema = z.object({
  panels: z.array(productStoragePolicyCatalogItemSchema),
  projections: z.array(productStoragePolicyCatalogItemSchema),
  components: z.array(productStoragePolicyCatalogItemSchema),
}).strict();

export type ProductStoragePolicyCatalogResponse = z.infer<typeof productStoragePolicyCatalogResponseSchema>;

// 10. POST /internal/product-storage/migrate-owner-apps
export const ownerAppMigrationStatusSchema = z.enum(["MIGRATED", "ALREADY_MATCHED", "ORPHANED", "CONFLICT"]);
export type OwnerAppMigrationStatus = z.infer<typeof ownerAppMigrationStatusSchema>;

export const productStorageMigrateOwnerAppsItemSchema = z.object({
  kind: governedProductKindSchema,
  id,
  appId: id,
}).strict();
export type ProductStorageMigrateOwnerAppsItem = z.infer<typeof productStorageMigrateOwnerAppsItemSchema>;

export const productStorageMigrateOwnerAppsRequestSchema = z.object({
  domainId: id,
  items: z.array(productStorageMigrateOwnerAppsItemSchema),
}).strict();
export type ProductStorageMigrateOwnerAppsRequest = z.infer<typeof productStorageMigrateOwnerAppsRequestSchema>;

export const productStorageMigrateOwnerAppsOutcomeSchema = z.object({
  kind: governedProductKindSchema,
  id,
  appId: id,
  status: ownerAppMigrationStatusSchema,
  existingOwnerAppId: z.string().nullable().optional(),
  reason: z.string().nullable().optional(),
}).strict();
export type ProductStorageMigrateOwnerAppsOutcome = z.infer<typeof productStorageMigrateOwnerAppsOutcomeSchema>;

export const productStorageMigrateOwnerAppsResponseSchema = z.object({
  outcomes: z.array(productStorageMigrateOwnerAppsOutcomeSchema),
}).strict();
export type ProductStorageMigrateOwnerAppsResponse = z.infer<typeof productStorageMigrateOwnerAppsResponseSchema>;

// 11. Personal storage: POST /internal/product-storage/personal/{get,list,batch-upsert,delete}
export const personalProductKindSchema = z.enum(["PANEL", "PROJECTION"]);
export type PersonalProductKind = z.infer<typeof personalProductKindSchema>;

export const personalProductKeySchema = z.object({ kind: personalProductKindSchema, id }).strict();
export type PersonalProductKey = z.infer<typeof personalProductKeySchema>;

/** A dependency only its owner can use (personal panel, projection, metric or read function), named for the reader. */
export const personalProductDependencySchema = z.object({
  kind: z.enum(["PANEL", "PROJECTION", "METRIC", "READ_FUNCTION"]),
  id,
  name: z.string(),
}).strict();
export type PersonalProductDependency = z.infer<typeof personalProductDependencySchema>;

/** A personal record; with `includeDependencies`, the personal dependencies reachable from it (for promotion checks). */
export const personalProductRecordSchema = storedProductRecordSchema.extend({
  personalDependencies: z.array(personalProductDependencySchema).optional(),
}).strict();
export type PersonalProductRecord = z.infer<typeof personalProductRecordSchema>;

// 11a. POST /internal/product-storage/personal/get — keys the caller does not own as personal records are omitted.
export const personalProductGetRequestSchema = z.object({
  domainId: id,
  keys: z.array(personalProductKeySchema).min(1).max(500),
  includeReferences: z.boolean().optional(),
  includeDependencies: z.boolean().optional(),
}).strict();
export type PersonalProductGetRequest = z.infer<typeof personalProductGetRequestSchema>;
export const personalProductGetResponseSchema = z.object({
  items: z.array(personalProductRecordSchema),
}).strict();
export type PersonalProductGetResponse = z.infer<typeof personalProductGetResponseSchema>;

// 11b. POST /internal/product-storage/personal/list — the caller's own personal records of one kind.
export const personalProductListRequestSchema = z.object({
  domainId: id,
  kind: personalProductKindSchema,
  includeDefinition: z.boolean().optional(),
  includeReferences: z.boolean().optional(),
}).strict();
export type PersonalProductListRequest = z.infer<typeof personalProductListRequestSchema>;
export const personalProductListResponseSchema = z.object({
  items: z.array(storedProductRecordSchema),
  total: z.number().int().nonnegative(),
}).strict();
export type PersonalProductListResponse = z.infer<typeof personalProductListResponseSchema>;

/**
 * A personal metric settled in the same transaction as the records that use it. The evidence is the caller's own
 * conversation artifact, re-read and verified by the server; Java reuses a published metric the caller may read, or a
 * personal metric with the same code hash, normalized parameters and output columns, before creating one.
 * Definitions and references written in the same batch name it by `personalMetricPlaceholder(metricRefKey)`; Java replaces
 * every exact occurrence with the settled metric ID before storing.
 */
export const personalMetricSettlementSchema = z.object({
  metricRefKey: z.string().regex(/^[A-Za-z0-9_.-]{1,100}$/u),
  source: z.object({ sessionId: id, runId: id, artifactId: id }).strict(),
  question: z.string().min(1),
  recipe: z.unknown(),
  calculation: z.string().optional(),
  receiptId: id.optional(),
  title: z.string().min(1).max(200).optional(),
  outputShape: jsonObjectSchema.optional(),
}).strict();
export type PersonalMetricSettlement = z.infer<typeof personalMetricSettlementSchema>;

const PERSONAL_METRIC_PLACEHOLDER_PREFIX = "personal-metric-ref:";
/** The stand-in metric ID used in a batch until its settlement assigns the real one. */
export function personalMetricPlaceholder(metricRefKey: string): string {
  return `${PERSONAL_METRIC_PLACEHOLDER_PREFIX}${metricRefKey}`;
}

// 11c. POST /internal/product-storage/personal/batch-upsert — single and batch writes share this endpoint.
export const personalProductUpsertItemSchema = z.object({
  kind: personalProductKindSchema,
  id,
  name: z.string(),
  status: z.string().min(1).optional(),
  /** `null` creates; a number must equal the stored revision. */
  expectedRevision: z.number().int().nonnegative().nullable(),
  definition: jsonObjectSchema,
  references: z.array(productReferenceEdgeSchema),
}).strict();
export type PersonalProductUpsertItem = z.infer<typeof personalProductUpsertItemSchema>;
export const personalProductBatchUpsertRequestSchema = z.object({
  domainId: id,
  items: z.array(personalProductUpsertItemSchema).min(1).max(200),
  personalMetrics: z.array(personalMetricSettlementSchema).max(50).optional(),
}).strict().superRefine((request, ctx) => {
  const keys = new Set<string>();
  request.personalMetrics?.forEach((metric, index) => {
    if (keys.has(metric.metricRefKey))
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ["personalMetrics", index, "metricRefKey"], message: "Duplicate metricRefKey" });
    keys.add(metric.metricRefKey);
  });
});
export type PersonalProductBatchUpsertRequest = z.infer<typeof personalProductBatchUpsertRequestSchema>;
export const personalProductBatchUpsertResponseSchema = z.object({
  records: z.array(storedProductRecordSchema),
  /** `metricRefKey` → the metric ID each settlement resolved to (reused or created). */
  metricIds: z.record(z.string(), id),
}).strict();
export type PersonalProductBatchUpsertResponse = z.infer<typeof personalProductBatchUpsertResponseSchema>;

// 11d. POST /internal/product-storage/personal/delete — also removes personal projections, metrics and read functions
// that no remaining personal asset of the caller uses; public assets are never deleted.
export const personalProductDeleteRequestSchema = z.object({
  domainId: id,
  kind: personalProductKindSchema,
  id,
  expectedRevision: z.number().int().positive().nullish(),
}).strict();
export type PersonalProductDeleteRequest = z.infer<typeof personalProductDeleteRequestSchema>;
export const personalProductDeleteResponseSchema = z.object({
  deleted: z.array(z.object({ kind: personalProductDependencySchema.shape.kind, id }).strict()),
}).strict();
export type PersonalProductDeleteResponse = z.infer<typeof personalProductDeleteResponseSchema>;
