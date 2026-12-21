import type { Express, Request, RequestHandler } from "express";
import type { DomainPackageRelease } from "@ontomato/contracts/component-packages";
import {
  JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS,
  javaPlatformPackageDeleteRequestSchema,
  javaPlatformPackageGetRequestSchema,
  javaPlatformPackageSaveRequestSchema,
} from "@ontomato/contracts/java-component-packages";
import {
  JAVA_PRODUCT_STORAGE_PATHS,
  productStorageBatchUpsertRequestSchema,
  productStorageDeleteRequestSchema,
  productStorageGetRequestSchema,
  productStorageListRequestSchema,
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
  onPlatformPackageSave?: (req: Request, event: { added: string[]; removed: string[]; release: DomainPackageRelease }) => void;
  onPlatformPackageDelete?: (req: Request, event: { name: string; memberIds: string[] }) => void;
  canEdit?: (req: Request, record: StoredProductRecord) => boolean;
  canUse?: (req: Request, record: StoredProductRecord) => boolean;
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

function extractStoredReferences(
  kind: GovernedProductKind,
  id: string,
  definition: Record<string, unknown>,
): ProductReferenceEdge[] {
  if (kind === "COMPONENT" || kind === "SKILL") return [];
  if (kind === "AGENT") return extractAgentReferenceEdges(definition);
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
    scope: "domain" as const, storageVersion: record.storageVersion,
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

function hasAnyUse(usedBy: ProductStorageUsedBy): boolean {
  const h = usedBy.hiddenCounts;
  return usedBy.applications.length > 0
    || usedBy.frames.length > 0
    || usedBy.panels.length > 0
    || usedBy.projections.length > 0
    || usedBy.objectDetails.length > 0
    || usedBy.components.length > 0
    || usedBy.agents.length > 0
    || h.panels > 0 || h.projections > 0 || h.components > 0 || h.agents > 0;
}

/**
 * Minimal HTTP stub of Java's `/internal/product-storage/**` endpoints for `workbench-server`
 * HTTP integration tests. Unit tests should stub `product-storage-client` directly instead.
 */
export function createFakeJavaProductStorage(initialOptions: FakeJavaProductStorageOptions = {}) {
  const records = new Map<string, StoredProductRecord>();
  const platformPackages = new Map<string, DomainPackageRelease>();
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
      viewerReq?: Request;
      canUse?: FakeJavaProductStorageOptions["canUse"];
    } = {},
  ): ProductStorageUsedBy {
    const ignored = new Set((options.ignoreReferrers ?? []).map(ref => `${ref.kind}\0${ref.id}`));
    const appUses = targetKind === "PANEL" && domainId && options.getApplicationUses
      ? options.getApplicationUses(domainId, targetId)
      : { applications: [], frames: [] };

    const panelMap = new Map<string, StoredProductRecord>();
    const projectionMap = new Map<string, StoredProductRecord>();
    const objectDetails: ProductStorageUsedBy["objectDetails"] = [];
    const componentMap = new Map<string, StoredProductRecord>();
    const agentMap = new Map<string, StoredProductRecord>();

    for (const record of records.values()) {
      if (!allDomains && domainId !== null && record.domainId !== domainId) continue;
      if (
        options.excludeSelf
        && record.domainId === options.excludeSelf.domainId
        && record.kind === options.excludeSelf.kind
        && record.id === options.excludeSelf.id
      ) continue;
      if (ignored.has(`${record.kind}\0${record.id}`)) continue;
      if (!(record.references ?? []).some(edge => edge.targetKind === targetKind && edge.targetId === targetId)) continue;

      if (record.kind === "PANEL") panelMap.set(recordKey(record.domainId, record.kind, record.id), record);
      else if (record.kind === "PROJECTION") projectionMap.set(recordKey(record.domainId, record.kind, record.id), record);
      else if (record.kind === "OBJECT_DETAIL") objectDetails.push({ domainId: record.domainId, className: record.id });
      else if (record.kind === "COMPONENT") componentMap.set(recordKey(record.domainId, record.kind, record.id), record);
      else if (record.kind === "AGENT") agentMap.set(recordKey(record.domainId, record.kind, record.id), record);
    }

    if (targetKind === "COMPONENT") {
      const projectionIds = new Set([...projectionMap.values()].map(p => p.id));
      for (const record of records.values()) {
        if (record.kind !== "PANEL") continue;
        if (!allDomains && domainId !== null && record.domainId !== domainId) continue;
        if ((record.references ?? []).some(edge => edge.targetKind === "PROJECTION" && projectionIds.has(edge.targetId))) {
          panelMap.set(recordKey(record.domainId, record.kind, record.id), record);
        }
      }
    }

    const visible = (record: StoredProductRecord) =>
      !options.viewerReq || !options.canUse || options.canUse(options.viewerReq, structuredClone(record));

    const panels: ProductStorageUsedBy["panels"] = [];
    let hiddenPanels = 0;
    for (const record of panelMap.values()) {
      if (visible(record)) panels.push({ domainId: record.domainId, id: record.id, name: record.name, builtin: false });
      else hiddenPanels++;
    }
    const projections: ProductStorageUsedBy["projections"] = [];
    let hiddenProjections = 0;
    for (const record of projectionMap.values()) {
      if (visible(record)) projections.push({ domainId: record.domainId, id: record.id, name: record.name, builtin: false });
      else hiddenProjections++;
    }
    const components: ProductStorageUsedBy["components"] = [];
    let hiddenComponents = 0;
    for (const record of componentMap.values()) {
      if (visible(record)) components.push({ domainId: record.domainId, id: record.id, name: record.name });
      else hiddenComponents++;
    }
    const agents: ProductStorageUsedBy["agents"] = [];
    let hiddenAgents = 0;
    for (const record of agentMap.values()) {
      if (visible(record)) agents.push({ domainId: record.domainId, id: record.id, name: record.name });
      else hiddenAgents++;
    }

    return {
      applications: appUses.applications,
      frames: appUses.frames,
      panels: panels.sort((a, b) => (a.domainId ?? "").localeCompare(b.domainId ?? "") || a.id.localeCompare(b.id)),
      projections: projections.sort((a, b) => (a.domainId ?? "").localeCompare(b.domainId ?? "") || a.id.localeCompare(b.id)),
      objectDetails: objectDetails.sort((a, b) => a.domainId.localeCompare(b.domainId) || a.className.localeCompare(b.className)),
      components: components.sort((a, b) => a.domainId.localeCompare(b.domainId) || a.id.localeCompare(b.id)),
      agents: agents.sort((a, b) => a.domainId.localeCompare(b.domainId) || a.id.localeCompare(b.id)),
      hiddenCounts: { panels: hiddenPanels, projections: hiddenProjections, components: hiddenComponents, agents: hiddenAgents },
    };
  }

  function hasSharedIdConflict(domainId: string, kind: GovernedProductKind, id: string): boolean {
    if (!SHARED_ID_KINDS.has(kind)) return false;
    for (const otherKind of SHARED_ID_KINDS) {
      if (otherKind !== kind && records.has(recordKey(domainId, otherKind, id))) return true;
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
      scope: "domain" as const, storageVersion: nextVersion(),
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
    const nextDefinition = patch.definition !== undefined ? structuredClone(patch.definition) : existing.definition;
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
      scope: "domain" as const, storageVersion: nextVersion(),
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
    platformPackages.clear();
    clearProductStorageCache();
  }

  function listPlatformPackages(): DomainPackageRelease[] {
    return [...platformPackages.values()]
      .sort((left, right) => left.name.localeCompare(right.name))
      .map(release => structuredClone(release));
  }

  function getPlatformPackage(name: string): DomainPackageRelease | undefined {
    const release = platformPackages.get(name);
    return release ? structuredClone(release) : undefined;
  }

  function seedPlatformPackage(release: DomainPackageRelease): DomainPackageRelease {
    const copy = structuredClone(release);
    platformPackages.set(copy.name, copy);
    return structuredClone(copy);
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

    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.get, checkToken, (req, res) => {
      const parsed = productStorageGetRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const { domainId, kind, ids, knownRevisions, includeReferences = false } = parsed.data;
      const items: StoredProductRecord[] = [];
      const unchangedIds: string[] = [];
      for (const id of ids) {
        const record = records.get(recordKey(domainId, kind, id));
        if (!record) continue;
        const known = knownRevisions?.[id];
        if (known != null && known.revision === record.revision
          && (known.storageVersion == null || known.storageVersion === record.storageVersion)) {
          unchangedIds.push(id);
        } else {
          items.push(projectRecord(record, { includeDefinition: true, includeReferences }));
        }
      }
      res.json({ items, unchangedIds });
    });

    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.revisions, checkToken, (req, res) => {
      const parsed = productStorageRevisionsRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const items = parsed.data.targets.flatMap(target => {
        const record = records.get(recordKey(parsed.data.domainId, target.kind, target.id));
        return record ? [toRevisionOnly(record)] : [];
      });
      res.json({ items });
    });

    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.list, checkToken, (req, res) => {
      const parsed = productStorageListRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const { domainId, allDomains = false, kind, ids, ownerIds, targetFilter, includeDefinition = false, includeReferences = false, limit } = parsed.data;
      const idSet = ids ? new Set(ids) : undefined;
      const ownerSet = ownerIds ? new Set(ownerIds) : undefined;
      const targetIdSet = targetFilter ? new Set(targetFilter.targetIds) : undefined;

      const matched = [...records.values()]
        .filter(record => {
          if (record.kind !== kind) return false;
          if (!allDomains && domainId && record.domainId !== domainId) return false;
          if (idSet && !idSet.has(record.id)) return false;
          if (ownerSet && (record.ownerId === null || !ownerSet.has(record.ownerId))) return false;
          if (targetFilter && targetIdSet) {
            const hasMatch = (record.references ?? []).some(edge =>
              edge.targetKind === targetFilter.targetKind
              && targetIdSet.has(edge.targetId)
              && (!targetFilter.usage || edge.usage === targetFilter.usage));
            if (!hasMatch) return false;
          }
          return true;
        })
        .sort((left, right) => (allDomains ? left.domainId.localeCompare(right.domainId) : 0) || left.id.localeCompare(right.id));

      const sliced = limit != null ? matched.slice(0, limit) : matched;
      res.json({
        items: sliced.map(record => projectRecord(record, { includeDefinition, includeReferences })),
        total: matched.length,
      });
    });

    const validateUpsert = (domainId: string, item: { kind: GovernedProductKind; id: string; expectedRevision: number | null }) => {
      if (SHARED_ID_KINDS.has(item.kind) && isBuiltinProductId(item.id)) {
        return { code: "ID_CONFLICT", message: "Platform built-in IDs are reserved" };
      }
      if (hasSharedIdConflict(domainId, item.kind, item.id)) {
        return { code: "ID_CONFLICT", message: `ID '${item.id}' is already used by another product object` };
      }
      const existing = records.get(recordKey(domainId, item.kind, item.id));
      if (item.expectedRevision !== null) {
        if (item.expectedRevision === 0 && existing) return { code: "REVISION_CONFLICT", message: "Definition already exists" };
        if (item.expectedRevision > 0 && (!existing || existing.revision !== item.expectedRevision)) {
          return { code: "REVISION_CONFLICT", message: "Revision mismatch" };
        }
      }
      return undefined;
    };

    const writeItem = (req: Request, domainId: string, item: {
      kind: GovernedProductKind; id: string; ownerId: string | null; name: string; status?: string;
      definition: Record<string, unknown>; references: ProductReferenceEdge[]; firstPublication?: ProductStorageFirstPublication | null;
    }) => {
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
        scope: "domain" as const, storageVersion: nextVersion(),
        createdAt: existing ? existing.createdAt : now,
        updatedAt: now,
        definition: structuredClone(item.definition),
        references: structuredClone(item.references),
      };
      records.set(key, saved);
      opts.onUpsert?.(req, { created, record: structuredClone(saved), firstPublication: item.firstPublication });
      return { created, record: projectRecord(saved, { includeDefinition: true, includeReferences: true }) };
    };

    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.upsert, checkToken, (req, res) => {
      const parsed = productStorageUpsertRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const conflict = validateUpsert(parsed.data.domainId, parsed.data);
      if (conflict) { res.status(409).json(conflict); return; }
      res.json(writeItem(req, parsed.data.domainId, parsed.data));
    });

    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.batchUpsert, checkToken, (req, res) => {
      const parsed = productStorageBatchUpsertRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const { domainId: defaultDomainId, items } = parsed.data;
      for (const item of items) {
        const conflict = validateUpsert(item.domainId ?? defaultDomainId, item);
        if (conflict) { res.status(409).json(conflict); return; }
      }
      res.json({ records: items.map(item => writeItem(req, item.domainId ?? defaultDomainId, item).record) });
    });

    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.delete, checkToken, (req, res) => {
      const parsed = productStorageDeleteRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const {
        domainId, kind, id, expectedRevision, cascadeExclusiveProjections = false,
        cascadeAllowedProjectionIds, cascadeExcludedProjectionIds, ignoreReferrers, enforceUserAuthorization = false,
      } = parsed.data;
      const key = recordKey(domainId, kind, id);
      const existing = records.get(key);
      if (!existing) { res.status(404).json({ code: "OBJECT_NOT_FOUND", message: `${kind} '${id}' not found` }); return; }
      if (expectedRevision != null && existing.revision !== expectedRevision) {
        res.status(409).json({ code: "REVISION_CONFLICT", message: "Revision mismatch" });
        return;
      }
      const usedBy = computeUsedBy(domainId, kind, id, false, {
        ignoreReferrers: ignoreReferrers ?? undefined,
        excludeSelf: { domainId, kind, id },
        getApplicationUses: opts.getApplicationUses,
        viewerReq: enforceUserAuthorization ? req : undefined,
        canUse: opts.canUse,
      });
      if (hasAnyUse(usedBy)) {
        res.status(409).json({ code: "OBJECT_IN_USE", message: "Object is in use", usedBy });
        return;
      }

      const deleted: ProductStorageDeletedItem[] = [{ kind: existing.kind, id: existing.id, revision: existing.revision }];
      const retainedProjectionIdsWithoutEdit: string[] = [];
      records.delete(key);

      if (kind === "PANEL" && cascadeExclusiveProjections) {
        const allowed = cascadeAllowedProjectionIds ? new Set(cascadeAllowedProjectionIds) : null;
        const excluded = new Set(cascadeExcludedProjectionIds ?? []);
        const candidateIds = [...new Set(
          (existing.references ?? [])
            .filter(edge => edge.targetKind === "PROJECTION" && !isBuiltinProductId(edge.targetId))
            .map(edge => edge.targetId),
        )].sort();
        for (const projectionId of candidateIds) {
          if ((allowed && !allowed.has(projectionId)) || excluded.has(projectionId)) continue;
          const projKey = recordKey(domainId, "PROJECTION", projectionId);
          const proj = records.get(projKey);
          if (!proj) continue;
          const projUsedBy = computeUsedBy(domainId, "PROJECTION", projectionId, false, {
            excludeSelf: { domainId, kind: "PROJECTION", id: projectionId },
          });
          if (hasAnyUse(projUsedBy)) continue;
          if (opts.canEdit && !opts.canEdit(req, structuredClone(proj))) {
            retainedProjectionIdsWithoutEdit.push(projectionId);
            continue;
          }
          records.delete(projKey);
          deleted.push({ kind: "PROJECTION", id: proj.id, revision: proj.revision });
        }
      }

      opts.onDelete?.(req, deleted, domainId);
      res.json({ deleted, retainedProjectionIdsWithoutEdit });
    });

    app.post(prefix + JAVA_PRODUCT_STORAGE_PATHS.usedBy, checkToken, (req, res) => {
      const parsed = productStorageUsedByRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const { domainId, targetKind, targetId, allDomains = false, filterByViewer = false } = parsed.data;
      res.json(computeUsedBy(domainId, targetKind, targetId, allDomains, {
        excludeSelf: domainId && (targetKind === "PANEL" || targetKind === "PROJECTION" || targetKind === "COMPONENT" || targetKind === "AGENT" || targetKind === "SKILL")
          ? { domainId, kind: targetKind, id: targetId }
          : undefined,
        getApplicationUses: opts.getApplicationUses,
        viewerReq: filterByViewer ? req : undefined,
        canUse: opts.canUse,
      }));
    });

    const platformComponentInUse = (componentIds: readonly string[]): ProductStorageUsedBy | undefined => {
      for (const componentId of componentIds) {
        const usedBy = computeUsedBy(null, "COMPONENT", componentId, true, {
          getApplicationUses: opts.getApplicationUses,
        });
        if (hasAnyUse(usedBy)) return usedBy;
      }
      return undefined;
    };

    app.post(prefix + JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS.list, checkToken, (_req, res) => {
      res.json({ releases: listPlatformPackages() });
    });

    app.post(prefix + JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS.get, checkToken, (req, res) => {
      const parsed = javaPlatformPackageGetRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      res.json({ release: getPlatformPackage(parsed.data.name) ?? null });
    });

    app.post(prefix + JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS.save, checkToken, (req, res) => {
      const parsed = javaPlatformPackageSaveRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const { expectedDigest, release } = parsed.data;
      const existing = platformPackages.get(release.name);
      if (!existing && expectedDigest !== null) {
        res.status(409).json({ code: "REVISION_CONFLICT", message: `Platform component package does not exist: ${release.name}` });
        return;
      }
      if (existing && expectedDigest !== existing.digest) {
        res.status(409).json({ code: "REVISION_CONFLICT", message: `Platform component package digest has changed: ${release.name}` });
        return;
      }
      const existingMembers = new Set(existing?.components.map(c => c.componentId) ?? []);
      const nextMembers = new Set(release.components.map(c => c.componentId));
      const added = [...nextMembers].filter(id => !existingMembers.has(id));
      const removed = [...existingMembers].filter(id => !nextMembers.has(id));
      if (removed.length) {
        const usedBy = platformComponentInUse(removed);
        if (usedBy) {
          res.status(409).json({ code: "OBJECT_IN_USE", message: `Removed platform package component is still in use: ${removed.join(", ")}`, usedBy });
          return;
        }
      }
      const copy = structuredClone(release);
      platformPackages.set(copy.name, copy);
      opts.onPlatformPackageSave?.(req, { added, removed, release: structuredClone(copy) });
      res.json({ release: structuredClone(copy) });
    });

    app.post(prefix + JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS.delete, checkToken, (req, res) => {
      const parsed = javaPlatformPackageDeleteRequestSchema.safeParse(req.body);
      if (!parsed.success) { res.status(400).json({ code: "INVALID_REQUEST", message: parsed.error.message }); return; }
      const { name, expectedDigest } = parsed.data;
      const existing = platformPackages.get(name);
      if (!existing) {
        res.status(404).json({ code: "COMPONENT_PACKAGE_NOT_FOUND", message: `Component package '${name}' is not installed.` });
        return;
      }
      if (existing.digest !== expectedDigest) {
        res.status(409).json({ code: "REVISION_CONFLICT", message: `Platform component package digest has changed: ${name}` });
        return;
      }
      const memberIds = existing.components.map(c => c.componentId);
      const usedBy = platformComponentInUse(memberIds);
      if (usedBy) {
        res.status(409).json({ code: "OBJECT_IN_USE", message: `Platform component package is still in use: ${name}`, usedBy });
        return;
      }
      platformPackages.delete(name);
      opts.onPlatformPackageDelete?.(req, { name, memberIds });
      res.sendStatus(204);
    });
  }

  return {
    seed, get, list, updateRaw, deleteRaw, clear, mount,
    listPlatformPackages, getPlatformPackage, seedPlatformPackage,
  };
}
