import { domainComponentRecordSchema, domainComponentSummarySchema } from "@ontomato/contracts/domain-components";
import {
  currentProductRecord,
  storedRecordToCurrentProductRow,
  type CurrentProductRow,
} from "../../infrastructure/product-current";
import {
  getStoredProduct,
  getStoredProductRevisions,
  listStoredProducts,
} from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import {
  countDomainRowsInRange,
  currentDefinitionAccess,
  listDomainRowsInRange,
  type DefinitionVisibilityRange,
} from "../product-panels/access";

function compareComponentRows(left: CurrentProductRow, right: CurrentProductRow): number {
  const leftName = typeof left.definition.name === "string" ? left.definition.name : "";
  const rightName = typeof right.definition.name === "string" ? right.definition.name : "";
  return leftName.localeCompare(rightName) || left.id.localeCompare(right.id);
}

export async function findDomainComponent(domainId: string, id: string, _client?: unknown): Promise<CurrentProductRow | undefined> {
  const record = await getStoredProduct(domainId, "COMPONENT", id);
  return record ? storedRecordToCurrentProductRow(record) : undefined;
}

export async function registeredDomainComponentIds(domainId: string, ids: readonly string[]): Promise<string[]> {
  if (!ids.length) return [];
  const items = await getStoredProductRevisions(
    domainId,
    [...new Set(ids)].map(id => ({ kind: "COMPONENT" as const, id })),
  );
  return items.map(item => item.id);
}

export function domainComponentRecord(row: CurrentProductRow, editable: boolean) {
  const { visibility: _legacyVisibility, ...definition } = row.definition;
  const { id: _id, ...record } = currentProductRecord({ ...row, definition }, editable);
  return domainComponentRecordSchema.parse(record);
}

export function domainComponentForProjection(domainId: string | null, id: string, _client?: unknown) {
  return domainId === null ? undefined : findDomainComponent(domainId, id);
}

export async function countVisibleDomainComponents(domainId: string, credentials: AssistantCredentials): Promise<number> {
  const response = await listStoredProducts({
    domainId,
    allDomains: false,
    kind: "COMPONENT",
    includeDefinition: false,
  });
  const rows = response.items.map(storedRecordToCurrentProductRow);
  const { decisions } = await currentDefinitionAccess("component", rows, domainId, credentials, false);
  return rows.filter((_, index) => decisions[index].allowed).length;
}

export async function countDomainComponentsInRange(domainId: string, range: DefinitionVisibilityRange): Promise<number> {
  return countDomainRowsInRange("COMPONENT", domainId, range);
}

export async function listDomainComponentsInRange(domainId: string, range: DefinitionVisibilityRange) {
  const rows = await listDomainRowsInRange("COMPONENT", domainId, range, { includeDefinition: true, sort: "name" });
  rows.sort(compareComponentRows);
  return rows.map(row => domainComponentSummarySchema.strip().parse(domainComponentRecord(row, false)));
}

export async function listVisibleDomainComponents(domainId: string, credentials: AssistantCredentials, readEdits = true) {
  const response = await listStoredProducts({
    domainId,
    allDomains: false,
    kind: "COMPONENT",
    includeDefinition: true,
    sort: "name",
  });
  const rows = response.items.map(storedRecordToCurrentProductRow).sort(compareComponentRows);
  const { decisions, editable } = await currentDefinitionAccess("component", rows, domainId, credentials, readEdits);
  return rows.flatMap((row, index) => decisions[index].allowed
    ? [domainComponentSummarySchema.strip().parse(domainComponentRecord(row, editable.has(row.id)))]
    : []);
}
