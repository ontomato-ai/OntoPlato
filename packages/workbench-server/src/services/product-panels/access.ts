import type { GovernedProductKind, ProductStorageTargetFilter } from "@ontomato/contracts/java-product-storage";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import { tForLocale } from "../../i18n";
import { listBuiltinProducts } from "../../infrastructure/builtin-product-registry";
import {
  findCurrentProducts,
  storedRecordToCurrentProductRow,
  toGovernedKind,
  type CurrentProductKind,
  type CurrentProductRow,
} from "../../infrastructure/product-current";
import { listStoredProducts } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import {
  decideObjects,
  readObjectRanges,
  requireAllowed,
  type ObjectDefinition,
  type ObjectVisibilityRange,
} from "../product-governance/authorization";

export type DefinitionKind = CurrentProductKind | "component";
export const definitionKinds = { panel: "PANEL", projection: "PROJECTION", component: "COMPONENT" } as const;
type DefinitionFacts = Pick<CurrentProductRow, "id" | "domainId" | "ownerId" | "coauthorIds" | "effectiveCoauthorIds" | "status">;

export type DefinitionVisibilityRange = ObjectVisibilityRange;
export type ProductUseRanges = { USE: DefinitionVisibilityRange; EDIT?: DefinitionVisibilityRange };

export interface CurrentProductVisibility {
  kind: CurrentProductKind;
  domainId: string;
  range: DefinitionVisibilityRange;
  editRange?: DefinitionVisibilityRange;
}

export async function readCurrentProductVisibility(
  kind: CurrentProductKind,
  domainId: string,
  credentials: AssistantCredentials,
  readEdits: boolean,
): Promise<CurrentProductVisibility> {
  if (readEdits && kind === "panel") {
    const { VIEW, EDIT } = await readObjectRanges("PANEL", ["VIEW", "EDIT"], credentials);
    return currentProductVisibility(kind, domainId, VIEW, EDIT);
  }
  const { USE, EDIT } = readEdits
    ? await readObjectRanges(definitionKinds[kind], ["USE", "EDIT"], credentials)
    : { ...await readObjectRanges(definitionKinds[kind], ["USE"], credentials), EDIT: undefined };
  return currentProductVisibility(kind, domainId, USE, EDIT);
}

export function currentProductVisibility(
  kind: CurrentProductKind,
  domainId: string,
  range: ObjectVisibilityRange,
  EDIT?: ObjectVisibilityRange,
): CurrentProductVisibility {
  return { kind, domainId, range, editRange: EDIT };
}

/** Query Java storage for domain rows visible in a range (`all`, or `ownerId === authorId OR id IN objectIds`). */
export async function listDomainRowsInRange(
  kind: GovernedProductKind,
  domainId: string,
  range: DefinitionVisibilityRange,
  options: {
    ids?: readonly string[];
    includeDefinition?: boolean;
    targetFilter?: ProductStorageTargetFilter;
  } = {},
): Promise<CurrentProductRow[]> {
  const { ids, includeDefinition = true, targetFilter } = options;
  const scopedIds = ids !== undefined ? ids.filter(id => !isBuiltinProductId(id)) : undefined;
  if (scopedIds !== undefined && scopedIds.length === 0) return [];

  if (range.all) {
    const response = await listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      ...(scopedIds !== undefined && { ids: scopedIds }),
      ...(targetFilter !== undefined && { targetFilter }),
      includeDefinition,
    });
    return response.items.map(storedRecordToCurrentProductRow);
  }

  const grantedIds = scopedIds !== undefined
    ? range.objectIds.filter(id => scopedIds.includes(id))
    : range.objectIds;
  const hasAuthor = range.authorId !== null;
  const hasIds = grantedIds.length > 0;
  if (!hasAuthor && !hasIds) return [];

  if (hasAuthor && !hasIds) {
    const response = await listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      ...(scopedIds !== undefined && { ids: scopedIds }),
      ownerIds: [range.authorId!],
      ...(targetFilter !== undefined && { targetFilter }),
      includeDefinition,
    });
    return response.items.map(storedRecordToCurrentProductRow);
  }

  if (!hasAuthor && hasIds) {
    const response = await listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      ids: grantedIds,
      ...(targetFilter !== undefined && { targetFilter }),
      includeDefinition,
    });
    return response.items.map(storedRecordToCurrentProductRow);
  }

  const [byOwner, byIds] = await Promise.all([
    listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      ...(scopedIds !== undefined && { ids: scopedIds }),
      ownerIds: [range.authorId!],
      ...(targetFilter !== undefined && { targetFilter }),
      includeDefinition,
    }),
    listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      ids: grantedIds,
      ...(targetFilter !== undefined && { targetFilter }),
      includeDefinition,
    }),
  ]);
  const merged = new Map<string, CurrentProductRow>();
  for (const item of byOwner.items) merged.set(item.id, storedRecordToCurrentProductRow(item));
  for (const item of byIds.items) {
    if (!merged.has(item.id)) merged.set(item.id, storedRecordToCurrentProductRow(item));
  }
  return [...merged.values()];
}

export async function countDomainRowsInRange(
  kind: GovernedProductKind,
  domainId: string,
  range: DefinitionVisibilityRange,
): Promise<number> {
  if (range.all) {
    const response = await listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      includeDefinition: false,
      limit: 1,
    });
    return response.total;
  }
  const hasAuthor = range.authorId !== null;
  const hasIds = range.objectIds.length > 0;
  if (!hasAuthor && !hasIds) return 0;
  if (hasAuthor && !hasIds) {
    const response = await listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      ownerIds: [range.authorId!],
      includeDefinition: false,
      limit: 1,
    });
    return response.total;
  }
  if (!hasAuthor && hasIds) {
    const response = await listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      ids: range.objectIds,
      includeDefinition: false,
      limit: 1,
    });
    return response.total;
  }
  const rows = await listDomainRowsInRange(kind, domainId, range, { includeDefinition: false });
  return rows.length;
}

export async function listVisibleCurrentProducts(
  visibility: CurrentProductVisibility,
  options: {
    ids?: readonly string[];
    includeDefinition?: boolean;
    targetFilter?: ProductStorageTargetFilter;
  } = {},
): Promise<CurrentProductRow[]> {
  const { kind, domainId, range } = visibility;
  const domainRows = await listDomainRowsInRange(toGovernedKind(kind), domainId, range, options);
  const idSet = options.ids ? new Set(options.ids) : null;
  const builtins = listBuiltinProducts(kind).filter(row => (!idSet || idSet.has(row.id)) && definitionVisibleInRange(row, range, domainId));
  return [...domainRows, ...builtins];
}

/** Apply the current Java range to one owner record, not to an ID supplied by a panel. */
export function definitionVisibleInRange(row: DefinitionFacts, range: DefinitionVisibilityRange, domainId: string): boolean {
  const coauthors = row.effectiveCoauthorIds ?? row.coauthorIds;
  return (row.domainId === null || row.domainId === domainId) && (
    range.all
    || range.objectIds.includes(row.id)
    || (range.authorId !== null && (row.ownerId === range.authorId || Boolean(coauthors?.includes(range.authorId))))
  );
}

export function definitionState(status?: string | null): "DRAFT" | "PUBLISHED" {
  return status?.toUpperCase() === "DRAFT" ? "DRAFT" : "PUBLISHED";
}

export function currentDefinition(kind: DefinitionKind, row: DefinitionFacts, domainId: string): ObjectDefinition {
  const coauthors = row.effectiveCoauthorIds ?? row.coauthorIds;
  return {
    target: { kind: definitionKinds[kind], id: row.id, domainId: row.domainId ?? domainId },
    ownerFacts: {
      ownerId: row.ownerId,
      state: definitionState(row.status),
      ...(coauthors?.length ? { coauthorIds: coauthors } : {}),
    },
  };
}

export async function currentDefinitionAccess(
  kind: DefinitionKind,
  rows: readonly DefinitionFacts[],
  domainId: string,
  credentials: AssistantCredentials,
  readEdits = true,
) {
  const objects = rows.map(row => currentDefinition(kind, row, domainId));
  const edits = readEdits ? objects.filter((_, index) => rows[index].domainId !== null) : [];
  const decisions = await decideObjects([
    ...objects.map(object => ({ ...object, verb: "USE" as const })),
    ...edits.map(object => ({ ...object, verb: "EDIT" as const })),
  ], credentials);
  const editable = new Set(edits.filter((_, index) => decisions[objects.length + index].allowed).map(({ target }) => target.id));
  return { decisions: decisions.slice(0, objects.length), editable };
}

export async function usableCurrentDefinitionIds(
  kind: CurrentProductKind,
  domainId: string,
  credentials: AssistantCredentials,
): Promise<string[]> {
  const domainRows = (await listStoredProducts({
    domainId,
    allDomains: false,
    kind: toGovernedKind(kind),
    includeDefinition: false,
  })).items.map(storedRecordToCurrentProductRow);
  const rows: DefinitionFacts[] = [...domainRows, ...listBuiltinProducts(kind)];
  const { decisions } = await currentDefinitionAccess(kind, rows, domainId, credentials, false);
  return rows.filter((_, index) => decisions[index].allowed).map(({ id }) => id);
}

export function countCurrentDefinitionsInRange(kind: CurrentProductKind, domainId: string, range: DefinitionVisibilityRange) {
  return countVisibleDefinitions(currentProductVisibility(kind, domainId, range));
}

export async function countUsableCurrentDefinitions(
  kind: CurrentProductKind,
  domainId: string,
  credentials: AssistantCredentials,
): Promise<number> {
  return countVisibleDefinitions(await readCurrentProductVisibility(kind, domainId, credentials, false));
}

async function countVisibleDefinitions({ kind, domainId, range }: CurrentProductVisibility): Promise<number> {
  const domainCount = await countDomainRowsInRange(toGovernedKind(kind), domainId, range);
  return domainCount + listBuiltinProducts(kind).filter(row => definitionVisibleInRange(row, range, domainId)).length;
}

export async function requireCurrentDefinitionUse(
  kind: DefinitionKind,
  row: DefinitionFacts,
  domainId: string,
  credentials: AssistantCredentials,
) {
  const { decisions } = await currentDefinitionAccess(kind, [row], domainId, credentials, false);
  requireCurrentUseAllowed(kind, decisions[0], credentials.locale);
}

export function panelUseForbidden(locale: AssistantCredentials["locale"]) {
  return new HttpError(403, tForLocale(locale, "panels.objectDetail.forbidden"), "OBJECT_FORBIDDEN");
}

export function requireCurrentUseAllowed(
  kind: DefinitionKind,
  decision: Parameters<typeof requireAllowed>[0],
  locale: AssistantCredentials["locale"],
) {
  if (kind === "panel" && !decision.allowed && decision.code === "OBJECT_FORBIDDEN") {
    requireAllowed(decision, { message: tForLocale(locale, "panels.objectDetail.forbidden") });
  } else {
    requireAllowed(decision);
  }
}

export async function usableCurrentIds(
  kind: CurrentProductKind,
  domainId: string,
  ids: readonly string[],
  credentials: AssistantCredentials,
) {
  const rows = [...(await findCurrentProducts(domainId, kind, ids)).values()];
  const { decisions } = await currentDefinitionAccess(kind, rows, domainId, credentials, false);
  return new Set(rows.filter((_, index) => decisions[index].allowed).map(row => row.id));
}
