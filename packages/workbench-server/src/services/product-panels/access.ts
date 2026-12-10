import { fixedProductAllows } from "@ontomato/contracts/fixed-product-access";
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
  type Decision,
  type ObjectDefinition,
  type ObjectVisibilityRange,
} from "../product-governance/authorization";

export type DefinitionKind = CurrentProductKind | "component";
export const definitionKinds = { panel: "PANEL", projection: "PROJECTION", component: "COMPONENT" } as const;
type DefinitionFacts = Pick<CurrentProductRow, "id" | "domainId" | "ownerId">;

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
    sort?: "updated" | "name";
  } = {},
): Promise<CurrentProductRow[]> {
  const { ids, includeDefinition = true, targetFilter, sort = "name" } = options;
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
      sort,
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
      sort,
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
      sort,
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
      sort,
    }),
    listStoredProducts({
      domainId,
      allDomains: false,
      kind,
      ids: grantedIds,
      ...(targetFilter !== undefined && { targetFilter }),
      includeDefinition,
      sort,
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
    sort?: "updated" | "name";
  } = {},
): Promise<CurrentProductRow[]> {
  const { kind, domainId, range } = visibility;
  const domainRows = await listDomainRowsInRange(toGovernedKind(kind), domainId, range, options);
  if (!range.fixed) return domainRows;
  const idSet = options.ids ? new Set(options.ids) : null;
  const builtins = listBuiltinProducts(kind).filter(row => !idSet || idSet.has(row.id));
  return [...domainRows, ...builtins];
}

/** Apply the current Java range to one owner record, not to an ID supplied by a panel. */
export function definitionVisibleInRange(row: DefinitionFacts, range: DefinitionVisibilityRange, domainId: string): boolean {
  return row.domainId === null ? range.fixed : row.domainId === domainId && (
    range.all || range.objectIds.includes(row.id) || (range.authorId !== null && row.ownerId === range.authorId)
  );
}

export function currentDefinition(kind: DefinitionKind, row: DefinitionFacts, domainId: string): ObjectDefinition {
  return {
    target: { kind: definitionKinds[kind], id: row.id, domainId: row.domainId ?? domainId },
    ownerFacts: { ownerId: row.ownerId, state: "PUBLISHED" },
  };
}

export async function currentDefinitionAccess(
  kind: DefinitionKind,
  rows: readonly DefinitionFacts[],
  domainId: string,
  credentials: AssistantCredentials,
  readEdits = true,
) {
  const policyRows = kind === "component" ? rows : rows.filter(row => row.domainId !== null);
  const objects = policyRows.map(row => currentDefinition(kind, row, domainId));
  const edits = readEdits ? objects : [];
  const decisions = await decideObjects([
    ...objects.map(object => ({ ...object, verb: "USE" as const })),
    ...edits.map(object => ({ ...object, verb: "EDIT" as const })),
  ], credentials);
  const editable = new Set(edits.filter((_, index) => decisions[objects.length + index].allowed).map(({ target }) => target.id));
  let policyIndex = 0;
  return {
    decisions: rows.map((row): Decision => {
      if (kind === "component" || row.domainId !== null) return decisions[policyIndex++];
      return fixedProductAllows(definitionKinds[kind], "USE")
        ? { allowed: true }
        : { allowed: false, code: "OBJECT_FORBIDDEN", reason: "This platform definition cannot be used." };
    }),
    editable,
  };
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
  return domainCount + (range.fixed ? listBuiltinProducts(kind).length : 0);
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
    throw panelUseForbidden(locale);
  }
  requireAllowed(decision);
}

export async function usableCurrentIds(
  kind: CurrentProductKind,
  domainId: string,
  ids: readonly string[],
  credentials: AssistantCredentials,
  client?: Parameters<typeof findCurrentProducts>[3],
) {
  const rows = [...(await findCurrentProducts(domainId, kind, ids, client)).values()];
  const { decisions } = await currentDefinitionAccess(kind, rows, domainId, credentials, false);
  return new Set(rows.filter((_, index) => decisions[index].allowed).map(row => row.id));
}
