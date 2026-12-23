import type {
  ProductStorageTargetFilter,
  StoredProductRecord,
} from "@ontomato/contracts/java-product-storage";
import type { ProductDefinitionChangedEvent } from "@ontomato/contracts/product-panels";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import {
  getBuiltinProduct,
  getBuiltinProducts,
  listBuiltinProducts,
} from "./builtin-product-registry";
import {
  getStoredProduct,
  getStoredProducts,
  listStoredProducts,
} from "./product-storage-client";

export type CurrentProductKind = ProductDefinitionChangedEvent["target"]["kind"];

export interface CurrentProductRow {
  id: string;
  domainId: string | null;
  ownerId: string | null;
  coauthorIds?: string[];
  effectiveCoauthorIds?: string[];
  ownerAppId?: string | null;
  status?: string;
  definition: Record<string, unknown>;
  revision: number;
  createdAt: Date;
  updatedAt: Date;
  storageVersion?: string;
}

export function toGovernedKind(kind: CurrentProductKind): "PANEL" | "PROJECTION" {
  return kind === "panel" ? "PANEL" : "PROJECTION";
}

export function storedRecordToCurrentProductRow(record: StoredProductRecord): CurrentProductRow {
  return {
    id: record.id,
    domainId: record.domainId,
    ownerId: record.ownerId || null,
    ...(record.coauthorIds !== undefined && { coauthorIds: record.coauthorIds }),
    ...(record.effectiveCoauthorIds !== undefined && { effectiveCoauthorIds: record.effectiveCoauthorIds }),
    ...(record.ownerAppId !== undefined && { ownerAppId: record.ownerAppId }),
    ...(record.status !== undefined && { status: record.status }),
    definition: (record.definition ?? {}) as Record<string, unknown>,
    revision: record.revision,
    createdAt: new Date(record.createdAt),
    updatedAt: new Date(record.updatedAt),
    storageVersion: record.storageVersion,
  };
}

export async function findCurrentProduct(
  domain: string | null,
  kind: CurrentProductKind,
  id: string,
): Promise<CurrentProductRow | undefined> {
  if (isBuiltinProductId(id)) {
    return getBuiltinProduct(kind, id);
  }
  if (domain === null) return undefined;
  const record = await getStoredProduct(domain, toGovernedKind(kind), id);
  return record ? storedRecordToCurrentProductRow(record) : undefined;
}

export async function findCurrentProducts(
  domain: string | null,
  kind: CurrentProductKind,
  ids: readonly string[],
): Promise<Map<string, CurrentProductRow>> {
  const builtinIds: string[] = [];
  const domainIds: string[] = [];
  for (const id of new Set(ids)) {
    (isBuiltinProductId(id) ? builtinIds : domainIds).push(id);
  }
  const result = new Map<string, CurrentProductRow>();
  if (builtinIds.length) {
    for (const [id, row] of getBuiltinProducts(kind, builtinIds)) {
      result.set(id, row);
    }
  }
  if (domain !== null && domainIds.length) {
    const records = await getStoredProducts(domain, toGovernedKind(kind), domainIds);
    for (const [id, record] of records) {
      result.set(id, storedRecordToCurrentProductRow(record));
    }
  }
  return result;
}

export interface ListCurrentProductRowsOptions {
  includeBuiltins?: boolean;
  ids?: readonly string[];
  ownerIds?: readonly string[];
  targetFilter?: ProductStorageTargetFilter;
  includeDefinition?: boolean;
  includeReferences?: boolean;
}

export async function listCurrentProductRows(
  domain: string | null,
  kind: CurrentProductKind,
  options: ListCurrentProductRowsOptions = {},
): Promise<CurrentProductRow[]> {
  const {
    includeBuiltins = true,
    ids,
    ownerIds,
    targetFilter,
    includeDefinition = true,
    includeReferences = false,
  } = options;

  const idSet = ids ? new Set(ids) : null;
  const domainIds = ids ? ids.filter(id => !isBuiltinProductId(id)) : undefined;

  const domainRows = domain !== null && (domainIds === undefined || domainIds.length > 0)
    ? (await listStoredProducts({
        domainId: domain,
        allDomains: false,
        kind: toGovernedKind(kind),
        ...(domainIds !== undefined && { ids: domainIds }),
        ...(ownerIds !== undefined && { ownerIds: [...ownerIds] }),
        ...(targetFilter !== undefined && { targetFilter }),
        includeDefinition,
        includeReferences,
      })).items.map(storedRecordToCurrentProductRow)
    : [];

  const builtinRows = includeBuiltins && ownerIds === undefined
    ? listBuiltinProducts(kind).filter(row => !idSet || idSet.has(row.id))
    : [];

  return [...domainRows, ...builtinRows];
}

export function currentProductRecord(row: CurrentProductRow, editable: boolean) {
  const def = row.definition;
  const normalized = def && typeof def === "object" && !Array.isArray(def) && "manifest" in def
    && def.manifest && typeof def.manifest === "object" && !Array.isArray(def.manifest) && "commands" in def.manifest
    ? (() => {
        const { commands: _legacy, ...restManifest } = def.manifest as Record<string, unknown>;
        return { ...def, manifest: restManifest };
      })()
    : def;
  return {
    ...normalized,
    id: row.id,
    domainId: row.domainId,
    ownerId: row.ownerId,
    revision: row.revision,
    createdAt: row.createdAt.toISOString(),
    updatedAt: row.updatedAt.toISOString(),
    editable: row.domainId !== null && editable,
  };
}
