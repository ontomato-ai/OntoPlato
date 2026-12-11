import type { Express, Request, RequestHandler } from "express";
import {
  JAVA_PRODUCT_STORAGE_PATHS,
  productStorageBatchUpsertRequestSchema,
  productStorageDeleteRequestSchema,
  productStorageGetRequestSchema,
  productStorageInitializePresetAgentsRequestSchema,
  productStorageListRequestSchema,
  productStorageMigrateRequestSchema,
  productStorageProductGraphRequestSchema,
  productStorageRevisionsRequestSchema,
  productStorageUpsertRequestSchema,
  productStorageUsedByRequestSchema,
  type GovernedProductKind,
  type ProductReferenceEdge,
  type ProductStorageDeletedItem,
  type ProductStorageFirstPublication,
  type ProductStorageUsedBy,
  type StoredProductRecord,
  type StoredProductRevision,
} from "@ontomato/contracts/java-product-storage";
import {
  extractAgentReferenceEdges,
  extractDomainComponentReferenceEdges,
  extractDomainSkillReferenceEdges,
  extractObjectDetailReferenceEdges,
  extractPanelReferenceEdges,
  extractProjectionReferenceEdges,
} from "@ontomato/contracts/product-reference-edges";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import {
  clearProductStorageCache,
  evictProductStorageCacheEntry,
} from "../../infrastructure/product-storage-client";

const SHARED_ID_KINDS = new Set<GovernedProductKind>(["PANEL", "PROJECTION", "COMPONENT"]);

export interface SeedStoredProductInput {
  domainId: string;
  kind: GovernedProductKind;
  id: string;
  ownerId?: string | null;
  name?: string;
  status?: string;
  revision?: number;
  definition: Record<string, unknown>;
  references?: ProductReferenceEdge[];
  createdAt?: string;
  updatedAt?: string;
}

export interface FakeJavaProductStorageOptions {
  token?: string;
  onUpsert?: (
    req: Request,
    event: {
      created: boolean;
      record: StoredProductRecord;
      firstPublication?: ProductStorageFirstPublication | null;
    },
  ) => void;
  onDelete?: (req: Request, deleted: ProductStorageDeletedItem[], domainId: string) => void;
  canEdit?: (req: Request, record: StoredProductRecord) => boolean;
  getApplicationUses?: (
    domainId: string,
    panelId: string,
  ) => {
    applications: ProductStorageUsedBy["applications"];
    frames: ProductStorageUsedBy["frames"];
  };
}

function recordKey(domainId: string, kind: GovernedProductKind, id: string): string {
  return `${domainId}\0${kind}\0${id}`;
}

function deriveName(definition: Record<string, unknown>): string {
  return typeof definition.name === "string" ? definition.name : "";
}

/** Extract reference edges using the shared contract extractors (tolerant of damaged test fixtures). */
function extractStoredReferences(
  kind: GovernedProductKind,
  id: string,
  definition: Record<string, unknown>,
): ProductReferenceEdge[] {
  if (kind === "COMPONENT") return extractDomainComponentReferenceEdges(definition);
  if (kind === "AGENT") return extractAgentReferenceEdges(definition);
  if (kind === "SKILL") return extractDomainSkillReferenceEdges(definition);
  if (kind === "OBJECT_DETAIL") {
    const panelId = typeof definition.panelId === "string" ? definition.panelId : "";
    return extractObjectDetailReferenceEdges(id, panelId);
  }
  return kind === "PANEL"
    ? extractPanelReferenceEdges(definition)
    : extractProjectionReferenceEdges(definition);
}

function toRevisionOnly(record: StoredProductRecord): StoredProductRevision {
  return {
    domainId: record.domainId,
    kind: record.kind,
    id: record.id,
    ownerId: record.ownerId,
    name: record.name,
    status: record.status,
    revision: record.revision,
    storageVersion: record.storageVersion,
    createdAt: record.createdAt,
    updatedAt: record.updatedAt,
  };
}

function projectRecord(
  record: StoredProductRecord,
  options: { includeDefinition: boolean; includeReferences: boolean },
): StoredProductRecord {
  const result: StoredProductRecord = toRevisionOnly(record);
  if (options.includeDefinition) result.definition = structuredClone(record.definition ?? {});
  if (options.includeReferences) result.references = structuredClone(record.references ?? []);
  return result;
}

function isUsedByNonEmpty(usedBy: ProductStorageUsedBy): boolean {
  return usedBy.applications.length > 0
    || usedBy.frames.length > 0
    || usedBy.panels.length > 0
    || usedBy.projections.length > 0
    || usedBy.objectDetails.length > 0
    || usedBy.components.length > 0
    || usedBy.agents.length > 0;
}

/**
 * In-memory fake implementation of Java's `/internal/product-storage/**` HTTP surface
 * for `workbench-server` integration tests.
 */
export function createFakeJavaProductStorage(initialOptions: FakeJavaProductStorageOptions = {}) {
  const records = new Map<string, StoredProductRecord>();
  let versionSeq = 0;
  let timestampSeq = 0;

  const nextVersion = () => String(++versionSeq);
  const nextIsoTimestamp = () => new Date(Date.now() + ++timestampSeq).toISOString();

  function computeUsedBy(
    domainId: string | null,
    targetKind: string,
    targetId: string,
    allDomains: boolean,
    options: {
      ignoreReferrers?: readonly { kind: GovernedProductKind; id: string }[];
      excludeSelf?: { domainId: string; kind: GovernedProductKind; id: string };
      getApplicationUses?: FakeJavaProductStorageOptions["getApplicationUses"];
    } = {},
  ): ProductStorageUsedBy {
    const ignored = new Set(
      (options.ignoreReferrers ?? []).map(ref => `${ref.kind}\0${ref.id}`),
    );
    const appUses = targetKind === "PANEL" && domainId && options.getApplicationUses
      ? options.getApplicationUses(domainId, targetId)
      : { applications: [], frames: [] };

    const panels: ProductStorageUsedBy["panels"] = [];
    const projections: ProductStorageUsedBy["projections"] = [];
    const objectDetails: ProductStorageUsedBy["objectDetails"] = [];
    const components: ProductStorageUsedBy["components"] = [];
    const agents: ProductStorageUsedBy["agents"] = [];

    for (const record of records.values()) {
      if (!allDomains && domainId !== null && record.domainId !== domainId) continue;
      if (
        options.excludeSelf
        && record.domainId === options.excludeSelf.domainId
        && record.kind === options.excludeSelf.kind
        && record.id === options.excludeSelf.id
      ) {
        continue;
      }
      if (ignored.has(`${record.kind}\0${record.id}`)) continue;
      const refs = record.references ?? [];
      if (!refs.some(edge => edge.targetKind === targetKind && edge.targetId === targetId)) continue;

      if (record.kind === "PANEL") {
        panels.push({ domainId: record.domainId, id: record.id, name: record.name, builtin: false });
      } else if (record.kind === "PROJECTION") {
        projections.push({ domainId: record.domainId, id: record.id, name: record.name, builtin: false });
      } else if (record.kind === "OBJECT_DETAIL") {
        objectDetails.push({ domainId: record.domainId, className: record.id });
      } else if (record.kind === "COMPONENT") {
        components.push({ domainId: record.domainId, id: record.id, name: record.name });
      } else if (record.kind === "AGENT") {
        agents.push({ domainId: record.domainId, id: record.id, name: record.name });
      }
    }

    return {
      applications: appUses.applications,
      frames: appUses.frames,
      panels: panels.sort((a, b) => (a.domainId ?? "").localeCompare(b.domainId ?? "") || a.id.localeCompare(b.id)),
      projections: projections.sort((a, b) => (a.domainId ?? "").localeCompare(b.domainId ?? "") || a.id.localeCompare(b.id)),
      objectDetails: objectDetails.sort((a, b) => a.domainId.localeCompare(b.domainId) || a.className.localeCompare(b.className)),
      components: components.sort((a, b) => a.domainId.localeCompare(b.domainId) || a.id.localeCompare(b.id)),
      agents: agents.sort((a, b) => a.domainId.localeCompare(b.domainId) || a.id.localeCompare(b.id)),
    };
  }

  function hasSharedIdConflict(domainId: string, kind: GovernedProductKind, id: string): boolean {
    if (!SHARED_ID_KINDS.has(kind)) return false;
    for (const otherKind of SHARED_ID_KINDS) {
      if (otherKind === kind) continue;
      if (records.has(recordKey(domainId, otherKind, id))) return true;
    }
    return false;
  }

  function seed(input: SeedStoredProductInput): StoredProductRecord {
    const now = input.updatedAt ?? input.createdAt ?? nextIsoTimestamp();
    const definition = structuredClone(input.definition);
    const record: StoredProductRecord = {
      domainId: input.domainId,
      kind: input.kind,
      id: input.id,
      ownerId: input.ownerId === undefined ? "owner" : input.ownerId,
      name: input.name ?? deriveName(definition),
      status: input.status ?? "PUBLISHED",
      revision: input.revision ?? 1,
      storageVersion: nextVersion(),
      createdAt: input.createdAt ?? now,
      updatedAt: input.updatedAt ?? now,
      definition,
      references: input.references
        ? structuredClone(input.references)
        : extractStoredReferences(input.kind, input.id, definition),
    };
    records.set(recordKey(record.domainId, record.kind, record.id), record);
    evictProductStorageCacheEntry(record.domainId, record.kind, record.id);
    return structuredClone(record);
  }

  function get(domainId: string, kind: GovernedProductKind, id: string): StoredProductRecord | undefined {
    const existing = records.get(recordKey(domainId, kind, id));
    return existing ? structuredClone(existing) : undefined;
  }

  function list(filter?: { domainId?: string; kind?: GovernedProductKind }): StoredProductRecord[] {
    return [...records.values()]
      .filter(r => (!filter?.domainId || r.domainId === filter.domainId) && (!filter?.kind || r.kind === filter.kind))
      .map(r => structuredClone(r));
  }

  function updateRaw(
    domainId: string,
    kind: GovernedProductKind,
    id: string,
    updater: (current: StoredProductRecord) => Partial<StoredProductRecord>,
  ): StoredProductRecord | undefined {
    const key = recordKey(domainId, kind, id);
    const existing = records.get(key);
    if (!existing) return undefined;
    const patch = updater(structuredClone(existing));
    const nextDefinition = patch.definition !== undefined
      ? structuredClone(patch.definition)
      : existing.definition;
    const nextReferences = patch.references !== undefined
      ? structuredClone(patch.references)
      : patch.definition !== undefined && nextDefinition
        ? extractStoredReferences(kind, id, nextDefinition)
        : existing.references;
    const updated: StoredProductRecord = {
      ...existing,
      ...patch,
      domainId: existing.domainId,
      kind: existing.kind,
      id: existing.id,
      definition: nextDefinition,
      references: nextReferences,
      storageVersion: nextVersion(),
    };
    records.set(key, updated);
    evictProductStorageCacheEntry(domainId, kind, id);
    return structuredClone(updated);
  }

  function deleteRaw(domainId: string, kind: GovernedProductKind, id: string): boolean {
    const removed = records.delete(recordKey(domainId, kind, id));
    evictProductStorageCacheEntry(domainId, kind, id);
    return removed;
  }

  function clear(): void {
    records.clear();
    clearProductStorageCache();
  }

  function mount(app: Express, mountOptions: FakeJavaProductStorageOptions & { prefix?: string } = {}): void {
    const prefix = mountOptions.prefix ?? "";
    const opts: FakeJavaProductStorageOptions = { ...initialOptions, ...mountOptions };

    const checkToken: RequestHandler = (req, res, next) => {
      if (opts.token && req.header("X-Ontomato-Query-Service-Token") !== opts.token) {
        res.sendStatus(401);
        return;
      }
      next();
    };

    // 1. POST /internal/product-storage/get
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.get, checkToken, (req, res) => {
      const parsed = productStorageGetRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const { domainId, kind, ids, knownRevisions, includeReferences = false } = parsed.data;
      const items: StoredProductRecord[] = [];
      const unchangedIds: string[] = [];
      for (const id of ids) {
        const record = records.get(recordKey(domainId, kind, id));
        if (!record) continue;
        const known = knownRevisions?.[id];
        const versionMatches = known != null
          && known.revision === record.revision
          && (known.storageVersion == null || known.storageVersion === record.storageVersion);
        if (versionMatches) {
          unchangedIds.push(id);
        } else {
          items.push(projectRecord(record, { includeDefinition: true, includeReferences }));
        }
      }
      res.json({ items, unchangedIds });
    });

    // 2. POST /internal/product-storage/revisions
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.revisions, checkToken, (req, res) => {
      const parsed = productStorageRevisionsRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const { domainId, targets } = parsed.data;
      const items: StoredProductRevision[] = [];
      for (const target of targets) {
        const record = records.get(recordKey(domainId, target.kind, target.id));
        if (record) items.push(toRevisionOnly(record));
      }
      res.json({ items });
    });

    // 3. POST /internal/product-storage/list
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.list, checkToken, (req, res) => {
      const parsed = productStorageListRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const {
        domainId,
        allDomains = false,
        kind,
        ids,
        ownerIds,
        status,
        query,
        targetFilter,
        includeDefinition = false,
        includeReferences = false,
        sort = "updated",
        offset,
        limit,
      } = parsed.data;

      const idSet = ids ? new Set(ids) : undefined;
      const ownerSet = ownerIds ? new Set(ownerIds) : undefined;
      const targetIdSet = targetFilter ? new Set(targetFilter.targetIds) : undefined;
      const loweredQuery = query?.trim().toLowerCase() ?? "";

      let matched = [...records.values()].filter(record => {
        if (record.kind !== kind) return false;
        if (!allDomains && domainId && record.domainId !== domainId) return false;
        if (idSet && !idSet.has(record.id)) return false;
        if (ownerSet && (record.ownerId === null || !ownerSet.has(record.ownerId))) return false;
        if (status && record.status !== status) return false;
        if (targetFilter && targetIdSet) {
          const refs = record.references ?? [];
          const hasMatch = refs.some(edge =>
            edge.targetKind === targetFilter.targetKind
            && targetIdSet.has(edge.targetId)
            && (!targetFilter.usage || edge.usage === targetFilter.usage),
          );
          if (!hasMatch) return false;
        }
        if (loweredQuery) {
          const description = typeof record.definition?.description === "string" ? record.definition.description : "";
          const haystack = `${record.id}\n${record.name}\n${description}`.toLowerCase();
          if (!haystack.includes(loweredQuery)) return false;
        }
        return true;
      });

      matched = matched.sort((left, right) => {
        if (sort === "name") {
          return left.name.toLowerCase().localeCompare(right.name.toLowerCase()) || left.id.localeCompare(right.id);
        }
        return right.updatedAt.localeCompare(left.updatedAt) || right.id.localeCompare(left.id);
      });

      const total = matched.length;
      const start = offset ?? 0;
      const sliced = limit != null ? matched.slice(start, start + limit) : matched.slice(start);
      res.json({
        items: sliced.map(record => projectRecord(record, { includeDefinition, includeReferences })),
        total,
        nextCursor: null,
      });
    });

    // 4. POST /internal/product-storage/upsert
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.upsert, checkToken, (req, res) => {
      const parsed = productStorageUpsertRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const item = parsed.data;
      if (SHARED_ID_KINDS.has(item.kind) && isBuiltinProductId(item.id)) {
        res.status(409).json({ code: "ID_CONFLICT", message: "Platform built-in IDs are reserved" });
        return;
      }
      if (hasSharedIdConflict(item.domainId, item.kind, item.id)) {
        res.status(409).json({ code: "ID_CONFLICT", message: `ID '${item.id}' is already used by another product object` });
        return;
      }
      const key = recordKey(item.domainId, item.kind, item.id);
      const existing = records.get(key);
      if (item.expectedRevision !== null) {
        if (item.expectedRevision === 0 && existing) {
          res.status(409).json({ code: "REVISION_CONFLICT", message: "Definition already exists" });
          return;
        }
        if (item.expectedRevision > 0 && (!existing || existing.revision !== item.expectedRevision)) {
          res.status(409).json({ code: "REVISION_CONFLICT", message: "Revision mismatch" });
          return;
        }
      }
      const now = nextIsoTimestamp();
      const created = !existing;
      const saved: StoredProductRecord = {
        domainId: item.domainId,
        kind: item.kind,
        id: item.id,
        ownerId: existing ? existing.ownerId : item.ownerId,
        name: item.name,
        status: item.status ?? existing?.status ?? "PUBLISHED",
        revision: existing ? existing.revision + 1 : 1,
        storageVersion: nextVersion(),
        createdAt: existing ? existing.createdAt : now,
        updatedAt: now,
        definition: structuredClone(item.definition),
        references: structuredClone(item.references),
      };
      records.set(key, saved);
      opts.onUpsert?.(req, { created, record: structuredClone(saved), firstPublication: item.firstPublication });
      res.json({ created, record: projectRecord(saved, { includeDefinition: true, includeReferences: true }) });
    });

    // 5. POST /internal/product-storage/batch-upsert
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.batchUpsert, checkToken, (req, res) => {
      const parsed = productStorageBatchUpsertRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const { domainId: defaultDomainId, items } = parsed.data;
      // Atomic pre-validation before mutating state.
      for (const item of items) {
        const domainId = item.domainId ?? defaultDomainId;
        if (SHARED_ID_KINDS.has(item.kind) && isBuiltinProductId(item.id)) {
          res.status(409).json({ code: "ID_CONFLICT", message: "Platform built-in IDs are reserved" });
          return;
        }
        if (hasSharedIdConflict(domainId, item.kind, item.id)) {
          res.status(409).json({ code: "ID_CONFLICT", message: `ID '${item.id}' is already used` });
          return;
        }
        const existing = records.get(recordKey(domainId, item.kind, item.id));
        if (item.expectedRevision !== null) {
          if (item.expectedRevision === 0 && existing) {
            res.status(409).json({ code: "REVISION_CONFLICT", message: "Definition already exists" });
            return;
          }
          if (item.expectedRevision > 0 && (!existing || existing.revision !== item.expectedRevision)) {
            res.status(409).json({ code: "REVISION_CONFLICT", message: "Revision mismatch" });
            return;
          }
        }
      }

      const savedRecords: StoredProductRecord[] = [];
      for (const item of items) {
        const domainId = item.domainId ?? defaultDomainId;
        const key = recordKey(domainId, item.kind, item.id);
        const existing = records.get(key);
        const now = nextIsoTimestamp();
        const created = !existing;
        const saved: StoredProductRecord = {
          domainId,
          kind: item.kind,
          id: item.id,
          ownerId: existing ? existing.ownerId : item.ownerId,
          name: item.name,
          status: item.status ?? existing?.status ?? "PUBLISHED",
          revision: existing ? existing.revision + 1 : 1,
          storageVersion: nextVersion(),
          createdAt: existing ? existing.createdAt : now,
          updatedAt: now,
          definition: structuredClone(item.definition),
          references: structuredClone(item.references),
        };
        records.set(key, saved);
        opts.onUpsert?.(req, { created, record: structuredClone(saved), firstPublication: item.firstPublication });
        savedRecords.push(projectRecord(saved, { includeDefinition: true, includeReferences: true }));
      }
      res.json({ records: savedRecords });
    });

    // 6. POST /internal/product-storage/delete
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.delete, checkToken, (req, res) => {
      const parsed = productStorageDeleteRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const {
        domainId,
        kind,
        id,
        expectedRevision,
        cascadeExclusiveProjections = false,
        ignoreReferrers,
      } = parsed.data;
      const key = recordKey(domainId, kind, id);
      const existing = records.get(key);
      if (!existing) {
        res.status(404).json({ code: "OBJECT_NOT_FOUND", message: `${kind} '${id}' not found` });
        return;
      }
      if (expectedRevision != null && existing.revision !== expectedRevision) {
        res.status(409).json({ code: "REVISION_CONFLICT", message: "Revision mismatch" });
        return;
      }
      const usedBy = computeUsedBy(domainId, kind, id, false, {
        ignoreReferrers: ignoreReferrers ?? undefined,
        excludeSelf: { domainId, kind, id },
        getApplicationUses: opts.getApplicationUses,
      });
      if (isUsedByNonEmpty(usedBy)) {
        res.status(409).json({ code: "OBJECT_IN_USE", message: "Object is in use", usedBy });
        return;
      }

      const deleted: ProductStorageDeletedItem[] = [{ kind: existing.kind, id: existing.id, revision: existing.revision }];
      records.delete(key);

      if (kind === "PANEL" && cascadeExclusiveProjections) {
        const candidateIds = [...new Set(
          (existing.references ?? [])
            .filter(edge => edge.targetKind === "PROJECTION" && !isBuiltinProductId(edge.targetId))
            .map(edge => edge.targetId),
        )].sort();
        for (const projectionId of candidateIds) {
          const projKey = recordKey(domainId, "PROJECTION", projectionId);
          const proj = records.get(projKey);
          if (!proj) continue;
          if (opts.canEdit && !opts.canEdit(req, structuredClone(proj))) continue;
          const projUsedBy = computeUsedBy(domainId, "PROJECTION", projectionId, false, {
            excludeSelf: { domainId, kind: "PROJECTION", id: projectionId },
          });
          if (isUsedByNonEmpty(projUsedBy)) continue;
          records.delete(projKey);
          deleted.push({ kind: "PROJECTION", id: proj.id, revision: proj.revision });
        }
      }

      opts.onDelete?.(req, deleted, domainId);
      res.json({ deleted });
    });

    // 7. POST /internal/product-storage/references/used-by
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.usedBy, checkToken, (req, res) => {
      const parsed = productStorageUsedByRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const { domainId, targetKind, targetId, allDomains = false } = parsed.data;
      res.json(computeUsedBy(domainId, targetKind, targetId, allDomains, {
        getApplicationUses: opts.getApplicationUses,
      }));
    });

    // 8. POST /internal/product-storage/migrate
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.migrate, checkToken, (req, res) => {
      const parsed = productStorageMigrateRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      let inserted = 0;
      let skippedExisting = 0;
      for (const item of parsed.data.items) {
        const key = recordKey(item.domainId, item.kind, item.id);
        if (records.has(key)) {
          skippedExisting += 1;
          continue;
        }
        records.set(key, {
          domainId: item.domainId,
          kind: item.kind,
          id: item.id,
          ownerId: item.ownerId,
          name: item.name,
          status: item.status ?? "PUBLISHED",
          revision: item.revision,
          storageVersion: nextVersion(),
          createdAt: item.createdAt,
          updatedAt: item.updatedAt,
          definition: structuredClone(item.definition),
          references: structuredClone(item.references),
        });
        inserted += 1;
      }
      res.json({ inserted, skippedExisting, skippedMissingDomains: [] });
    });

    // 9. POST /internal/product-storage/product-graph
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.productGraph, checkToken, (req, res) => {
      const parsed = productStorageProductGraphRequestSchema.safeParse(req.body);
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const { domainId } = parsed.data;
      const domainRecords = [...records.values()].filter(r => r.domainId === domainId);
      res.json({
        panels: domainRecords.filter(r => r.kind === "PANEL").map(r => ({
          id: r.id,
          name: r.name,
          revision: r.revision,
          template: typeof r.definition?.template === "boolean" ? r.definition.template : null,
          builtin: false,
          references: structuredClone(r.references ?? []),
        })),
        projections: domainRecords.filter(r => r.kind === "PROJECTION").map(r => ({
          id: r.id,
          name: r.name,
          revision: r.revision,
          shared: r.definition?.visibility === "domain",
          builtin: false,
          references: structuredClone(r.references ?? []),
        })),
        objectDetailMappings: domainRecords
          .filter(r => r.kind === "OBJECT_DETAIL" && typeof r.definition?.panelId === "string")
          .map(r => ({ className: r.id, panelId: String(r.definition!.panelId) })),
        applications: [],
        authorization: null,
        objectTypes: {},
        actions: {},
        metrics: {},
      });
    });

    // 10. POST /internal/product-storage/initialize-preset-agents
    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.initializePresetAgents, checkToken, (req, res) => {
      const parsed = productStorageInitializePresetAgentsRequestSchema.safeParse(req.body ?? {});
      if (!parsed.success) {
        res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message });
        return;
      }
      const requestedDomains = parsed.data.domainIds ?? [...new Set([...records.values()].map(r => r.domainId))];
      res.json({ domainsProcessed: requestedDomains.length, insertedCount: 0, updatedCount: 0 });
    });
  }

  return {
    seed,
    get,
    list,
    updateRaw,
    deleteRaw,
    clear,
    mount,
  };
}
