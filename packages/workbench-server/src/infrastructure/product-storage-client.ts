import {
  JAVA_PRODUCT_STORAGE_PATHS,
  productStorageBatchUpsertResponseSchema,
  productStorageDeleteResponseSchema,
  productStorageErrorCodeSchema,
  productStorageGetResponseSchema,
  productStorageListResponseSchema,
  productStorageMigrateOwnerAppsResponseSchema,
  productStorageObjectInUseErrorSchema,
  productStoragePolicyCatalogResponseSchema,
  productStorageProductGraphResponseSchema,
  productStorageRevisionsResponseSchema,
  productStorageUpsertResponseSchema,
  productStorageUsedByResponseSchema,
  type GovernedProductKind,
  type ProductStorageBatchUpsertRequest,
  type ProductStorageBatchUpsertResponse,
  type ProductStorageDeleteRequest,
  type ProductStorageDeleteResponse,
  type ProductStorageFirstPublication,
  type ProductStorageKnownRevision,
  type ProductStorageListRequest,
  type ProductStorageListResponse,
  type ProductStorageMigrateOwnerAppsRequest,
  type ProductStorageMigrateOwnerAppsResponse,
  type ProductStorageObjectInUseError,
  type ProductStoragePolicyCatalogRequest,
  type ProductStoragePolicyCatalogResponse,
  type ProductStorageProductGraphRequest,
  type ProductStorageProductGraphResponse,
  type ProductStorageRevisionTarget,
  type ProductStorageUpsertRequest,
  type ProductStorageUpsertResponse,
  type ProductStorageUsedByRequest,
  type ProductStorageUsedByResponse,
  type StoredProductRecord,
  type StoredProductRevision,
} from "@ontomato/contracts/java-product-storage";
import type { FirstPublicationAccess } from "@ontomato/contracts/object-publication";
import { config } from "../config/application";
import { environment } from "../config/environment";
import { isQueryRuntimeGrant, type AssistantCredentials } from "../utils/assistant-credentials";
import { BackendResponseError, backendPost, backendPostStream, buildBackendHeaders } from "../utils/backend-client";
import { HttpError } from "../utils/errors";

const MAX_CACHE_ENTRIES = 1024;
const recordCache = new Map<string, StoredProductRecord>();

function cacheKey(domainId: string, kind: GovernedProductKind, id: string): string {
  return `${domainId}\0${kind}\0${id}`;
}

function cacheGet(domainId: string, kind: GovernedProductKind, id: string): StoredProductRecord | undefined {
  const key = cacheKey(domainId, kind, id);
  const existing = recordCache.get(key);
  if (!existing) return undefined;
  recordCache.delete(key);
  recordCache.set(key, existing);
  return existing;
}

function cacheSet(record: StoredProductRecord): void {
  if (record.definition === undefined || record.definition === null) return;
  const key = cacheKey(record.domainId, record.kind, record.id);
  recordCache.delete(key);
  recordCache.set(key, record);
  if (recordCache.size > MAX_CACHE_ENTRIES) {
    const oldest = recordCache.keys().next().value;
    if (oldest !== undefined) recordCache.delete(oldest);
  }
}

export function evictProductStorageCacheEntry(domainId: string, kind: GovernedProductKind, id: string): void {
  recordCache.delete(cacheKey(domainId, kind, id));
}

export function clearProductStorageCache(): void {
  recordCache.clear();
}

export function getProductStorageCacheSize(): number {
  return recordCache.size;
}

function serviceHeaders(): Record<string, string> {
  const token = environment.agentRuntime().queryServiceToken;
  if (!token) {
    throw new HttpError(503, "Product governance service credential is not configured", "PRODUCT_GOVERNANCE_UNAVAILABLE");
  }
  return { "Content-Type": "application/json", "X-Ontomato-Query-Service-Token": token };
}

function ownerHeaders(credentials: AssistantCredentials): Record<string, string> {
  if (isQueryRuntimeGrant(credentials.token || credentials.headers?.tk)) {
    throw new HttpError(401, "Normal user authentication is required.");
  }
  return buildBackendHeaders(credentials.token, undefined, credentials.locale, credentials.apiKey, {
    ...credentials.headers,
    ...serviceHeaders(),
  });
}

export function postStorageAsset(path: string, body: unknown, credentials: AssistantCredentials) {
  return backendPostStream("product-storage-asset", config.dataQuery.baseUrl + path, body, {
    headers: ownerHeaders(credentials), retries: 1,
  });
}

export async function postStorage(
  operation: string,
  path: string,
  body: unknown,
  credentials?: AssistantCredentials,
): Promise<unknown> {
  const headers = credentials ? ownerHeaders(credentials) : serviceHeaders();
  try {
    const response = await backendPost(
      `product-storage-${operation}`,
      `${config.dataQuery.baseUrl}${path}`,
      body,
      { headers, retries: 1 },
    );
    return response.text.length ? JSON.parse(response.text) : undefined;
  } catch (error) {
    if (error instanceof BackendResponseError && error.status === 403) {
      let message = error.message;
      let code = "OBJECT_FORBIDDEN";
      try {
        const parsed = error.detail ? JSON.parse(error.detail) as Record<string, unknown> : undefined;
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          if (typeof parsed.message === "string" && parsed.message.trim()) message = parsed.message;
          if (typeof parsed.code === "string" && parsed.code.trim()) code = parsed.code;
        }
      } catch {
        // Keep BackendResponseError message when detail is not JSON.
      }
      throw new HttpError(403, message, code);
    }
    throw error;
  }
}

export type ParsedProductStorageConflict =
  | { kind: "OBJECT_IN_USE"; error: ProductStorageObjectInUseError }
  | { kind: "ID_CONFLICT"; message: string }
  | { kind: "REVISION_CONFLICT"; message: string }
  | { kind: "RESOURCE_OWNED_BY_ANOTHER_APP"; message: string }
  | { kind: "RESOURCE_NOT_OWNED_BY_APP"; message: string }
  | { kind: "OBJECT_NOT_FOUND"; message: string };

export function parseProductStorageConflict(error: unknown): ParsedProductStorageConflict | undefined {
  if (!(error instanceof BackendResponseError)) return undefined;
  if (error.status !== 409 && error.status !== 404) return undefined;
  let parsed: unknown;
  try {
    parsed = error.detail ? JSON.parse(error.detail) : undefined;
  } catch {
    return error.status === 404 ? { kind: "OBJECT_NOT_FOUND", message: error.message } : undefined;
  }
  if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
    return error.status === 404 ? { kind: "OBJECT_NOT_FOUND", message: error.message } : undefined;
  }
  const body = parsed as Record<string, unknown>;
  if (error.status === 404 || body.code === "OBJECT_NOT_FOUND") {
    return {
      kind: "OBJECT_NOT_FOUND",
      message: typeof body.message === "string" && body.message.trim() ? body.message : error.message,
    };
  }
  const inUse = productStorageObjectInUseErrorSchema.safeParse(body);
  if (inUse.success) return { kind: "OBJECT_IN_USE", error: inUse.data };
  const code = productStorageErrorCodeSchema.safeParse(body.code);
  if (
    code.success &&
    (code.data === "ID_CONFLICT" ||
      code.data === "REVISION_CONFLICT" ||
      code.data === "RESOURCE_OWNED_BY_ANOTHER_APP" ||
      code.data === "RESOURCE_NOT_OWNED_BY_APP")
  ) {
    return {
      kind: code.data,
      message: typeof body.message === "string" && body.message.trim() ? body.message : error.message,
    };
  }
  return undefined;
}

export function toStorageFirstPublication(
  publicationAccess?: FirstPublicationAccess,
): ProductStorageFirstPublication {
  if (!publicationAccess || publicationAccess.kind === "self") {
    return { access: "private", policyId: null };
  }
  if (publicationAccess.kind === "policy") {
    return { access: "policy", policyId: publicationAccess.policyId };
  }
  return { access: "domain", policyId: null };
}

/** 1. POST /internal/product-storage/get with revision + storageVersion LRU read cache. */
export async function getStoredProducts(
  domainId: string,
  kind: GovernedProductKind,
  ids: readonly string[],
  options?: { includeReferences?: boolean },
): Promise<Map<string, StoredProductRecord>> {
  const uniqueIds = [...new Set(ids)];
  const result = new Map<string, StoredProductRecord>();
  if (!uniqueIds.length) return result;

  const includeReferences = options?.includeReferences ?? false;
  const cachedById = new Map<string, StoredProductRecord>();
  const knownRevisions: Record<string, ProductStorageKnownRevision> = {};

  for (const id of uniqueIds) {
    const cached = cacheGet(domainId, kind, id);
    if (!cached) continue;
    if (includeReferences && (cached.references === undefined || cached.references === null)) continue;
    cachedById.set(id, cached);
    knownRevisions[id] = { revision: cached.revision, storageVersion: cached.storageVersion };
  }

  const raw = await postStorage("get", JAVA_PRODUCT_STORAGE_PATHS.get, {
    domainId,
    kind,
    ids: uniqueIds,
    ...(Object.keys(knownRevisions).length > 0 ? { knownRevisions } : {}),
    includeReferences,
  });
  const response = productStorageGetResponseSchema.parse(raw);

  const unchanged = new Set(response.unchangedIds);
  const returned = new Map<string, StoredProductRecord>();
  for (const item of response.items) {
    cacheSet(item);
    returned.set(item.id, item);
  }

  for (const id of uniqueIds) {
    const fresh = returned.get(id);
    if (fresh) {
      result.set(id, fresh);
      continue;
    }
    if (unchanged.has(id)) {
      const cached = cachedById.get(id);
      if (cached) {
        // Refresh LRU position on cache hit.
        cacheGet(domainId, kind, id);
        result.set(id, cached);
        continue;
      }
    }
    // Requested ID no longer exists in Java storage; evict any stale cached entry.
    evictProductStorageCacheEntry(domainId, kind, id);
  }

  return result;
}

export async function getStoredProduct(
  domainId: string,
  kind: GovernedProductKind,
  id: string,
  options?: { includeReferences?: boolean },
): Promise<StoredProductRecord | undefined> {
  const rows = await getStoredProducts(domainId, kind, [id], options);
  return rows.get(id);
}

/** 2. POST /internal/product-storage/revisions */
export async function getStoredProductRevisions(
  domainId: string,
  targets: readonly ProductStorageRevisionTarget[],
): Promise<StoredProductRevision[]> {
  if (!targets.length) return [];
  const raw = await postStorage("revisions", JAVA_PRODUCT_STORAGE_PATHS.revisions, {
    domainId,
    targets: [...targets],
  });
  const response = productStorageRevisionsResponseSchema.parse(raw);
  const returnedKeys = new Set<string>();
  for (const item of response.items) {
    returnedKeys.add(cacheKey(item.domainId, item.kind, item.id));
    const cached = recordCache.get(cacheKey(item.domainId, item.kind, item.id));
    if (cached && (cached.revision !== item.revision || cached.storageVersion !== item.storageVersion)) {
      evictProductStorageCacheEntry(item.domainId, item.kind, item.id);
    }
  }
  for (const target of targets) {
    if (!returnedKeys.has(cacheKey(domainId, target.kind, target.id))) {
      evictProductStorageCacheEntry(domainId, target.kind, target.id);
    }
  }
  return response.items;
}

/** 3. POST /internal/product-storage/list */
export async function listStoredProducts(
  request: ProductStorageListRequest,
): Promise<ProductStorageListResponse> {
  const raw = await postStorage("list", JAVA_PRODUCT_STORAGE_PATHS.list, request);
  const response = productStorageListResponseSchema.parse(raw);
  if (request.includeDefinition) {
    for (const item of response.items) {
      if (item.definition !== undefined && item.definition !== null) {
        cacheSet(item);
      }
    }
  }
  return response;
}

/** 4. POST /internal/product-storage/upsert */
export async function upsertStoredProduct(
  request: ProductStorageUpsertRequest,
  credentials?: AssistantCredentials,
): Promise<ProductStorageUpsertResponse> {
  const needsUserHeaders =
    request.enforceUserAuthorization === true
    || (request.firstPublication != null && request.firstPublication.access !== "private");
  const raw = await postStorage(
    "upsert",
    JAVA_PRODUCT_STORAGE_PATHS.upsert,
    request,
    needsUserHeaders ? credentials : undefined,
  );
  const response = productStorageUpsertResponseSchema.parse(raw);
  cacheSet(response.record);
  return response;
}

/** 5. POST /internal/product-storage/batch-upsert */
export async function batchUpsertStoredProducts(
  request: ProductStorageBatchUpsertRequest,
  credentials?: AssistantCredentials,
): Promise<ProductStorageBatchUpsertResponse> {
  const needsUserHeaders =
    request.enforceUserAuthorization === true
    || request.items.some(
      item => item.enforceUserAuthorization === true
        || (item.firstPublication != null && item.firstPublication.access !== "private"),
    );
  const raw = await postStorage(
    "batch-upsert",
    JAVA_PRODUCT_STORAGE_PATHS.batchUpsert,
    request,
    needsUserHeaders ? credentials : undefined,
  );
  const response = productStorageBatchUpsertResponseSchema.parse(raw);
  for (const record of response.records) {
    cacheSet(record);
  }
  return response;
}

/** 6. POST /internal/product-storage/delete */
export async function deleteStoredProduct(
  request: ProductStorageDeleteRequest,
  credentials?: AssistantCredentials,
): Promise<ProductStorageDeleteResponse> {
  const raw = await postStorage(
    "delete",
    JAVA_PRODUCT_STORAGE_PATHS.delete,
    request,
    request.enforceUserAuthorization ? credentials : undefined,
  );
  const response = productStorageDeleteResponseSchema.parse(raw);
  evictProductStorageCacheEntry(request.domainId, request.kind, request.id);
  for (const deleted of response.deleted) {
    evictProductStorageCacheEntry(request.domainId, deleted.kind, deleted.id);
  }
  return response;
}

/** 7. POST /internal/product-storage/references/used-by */
export async function readStoredProductUsedBy(
  request: ProductStorageUsedByRequest,
  credentials?: AssistantCredentials,
): Promise<ProductStorageUsedByResponse> {
  const raw = await postStorage(
    "used-by",
    JAVA_PRODUCT_STORAGE_PATHS.usedBy,
    request,
    request.filterByViewer ? credentials : undefined,
  );
  return productStorageUsedByResponseSchema.parse(raw);
}

/** 8. POST /internal/product-storage/product-graph */
export async function readStoredProductGraph(
  request: ProductStorageProductGraphRequest,
  credentials: AssistantCredentials,
): Promise<ProductStorageProductGraphResponse> {
  const raw = await postStorage("product-graph", JAVA_PRODUCT_STORAGE_PATHS.productGraph, request, credentials);
  return productStorageProductGraphResponseSchema.parse(raw);
}

/** 9. POST /internal/product-storage/policy-catalog */
export async function readStoredPolicyCatalog(
  request: ProductStoragePolicyCatalogRequest,
): Promise<ProductStoragePolicyCatalogResponse> {
  const raw = await postStorage("policy-catalog", JAVA_PRODUCT_STORAGE_PATHS.policyCatalog, request);
  return productStoragePolicyCatalogResponseSchema.parse(raw);
}

/** 10. POST /internal/product-storage/migrate-owner-apps */
export async function migrateStoredProductOwnerApps(
  request: ProductStorageMigrateOwnerAppsRequest,
): Promise<ProductStorageMigrateOwnerAppsResponse> {
  const raw = await postStorage("migrate-owner-apps", JAVA_PRODUCT_STORAGE_PATHS.migrateOwnerApps, request);
  const response = productStorageMigrateOwnerAppsResponseSchema.parse(raw);
  for (const outcome of response.outcomes) {
    if (outcome.status === "MIGRATED") {
      evictProductStorageCacheEntry(request.domainId, outcome.kind, outcome.id);
    }
  }
  return response;
}
