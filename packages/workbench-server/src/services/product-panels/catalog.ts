import type { ProductPanelCatalogQuery, ProductProjectionCatalogQuery } from "@ontomato/contracts/product-catalog-query";
import { z } from "zod";
import { panelPlacementSchema } from "@ontomato/contracts/panel-manifest";
import {
  productCurrentIdParamsSchema,
  productPanelSchema, productPanelInputSchema, productProjectionInputSchema, projectionBoundObjectTypes,
  type ProductCatalogQuery, type ProductPanel, type ProductPanelUsedBy, type ProductProjectionUsedBy, type ProductVisibility,
} from "@ontomato/contracts/product-panels";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import {
  currentProductRecord,
  findCurrentProduct,
  findCurrentProducts,
  listCurrentProductRows,
  toGovernedKind,
  type CurrentProductKind,
  type CurrentProductRow,
} from "../../infrastructure/product-current";
import {
  deleteStoredProduct,
  parseProductStorageConflict,
  readStoredProductUsedBy,
} from "../../infrastructure/product-storage-client";
import { transaction } from "../../infrastructure/postgres-transaction";
import { lockProducts } from "../../infrastructure/product-write-lock";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import {
  currentDefinition,
  currentDefinitionAccess,
  currentProductVisibility,
  definitionVisibleInRange,
  listVisibleCurrentProducts,
  readCurrentProductVisibility,
  type CurrentProductVisibility,
  type DefinitionVisibilityRange,
  type ProductUseRanges,
} from "./access";
import { insertCurrentProduct, loadCurrentProduct, readPanelManagementAccess, requireCurrentProduct, requireOrdinaryProjection } from "./current";
import { panelDefinitionProblem } from "./definition-diagnostics";
import { closeDeletedDefinitionStreams, notifyProductDefinitionChanged } from "./definition-stream";
import { findPersonalPlacementPanelUsers, panelReferenceDefinitionSchema, standaloneProjectionFilter } from "./references";
import {
  panelsUsingProjection,
  panelUsers,
  presentStorageUsedByConflict,
  productInUse,
  productInUseRefusal,
} from "./used-by";
import { removePanelDependencies } from "./entry-dependency-store";

const cursorSchema = z.discriminatedUnion("sort", [
  z.object({ sort: z.literal("name"), key: z.string().nullable(), id: productCurrentIdParamsSchema.shape.id }).strict(),
  z.object({ sort: z.literal("updated"), key: z.string().datetime({ offset: true }), id: productCurrentIdParamsSchema.shape.id }).strict(),
]);

type ParsedCursor = z.infer<typeof cursorSchema>;

function readCursor(input: ProductCatalogQuery): ParsedCursor | null {
  if (input.cursor === undefined) return null;
  try {
    const cursor = cursorSchema.parse(JSON.parse(Buffer.from(input.cursor, "base64url").toString("utf8")));
    if (cursor.sort === input.sort) return cursor;
  } catch (error) {
    if (!(error instanceof SyntaxError || error instanceof z.ZodError)) throw error;
  }
  throw new HttpError(400, "Invalid catalog cursor", "INVALID_REQUEST");
}

function compareCodePoint(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

function stringField(def: Record<string, unknown>, key: string): string | null {
  return typeof def[key] === "string" ? (def[key] as string) : null;
}

function templateField(def: Record<string, unknown>): boolean | null {
  return typeof def.template === "boolean" ? def.template : null;
}

function sortKeyOf(row: CurrentProductRow, sort: ProductCatalogQuery["sort"]): string | null {
  if (sort === "updated") return row.updatedAt.toISOString();
  const name = stringField(row.definition, "name");
  return name === null ? null : name.toLowerCase();
}

function compareCatalogRows(left: CurrentProductRow, right: CurrentProductRow, sort: ProductCatalogQuery["sort"]): number {
  if (sort === "updated") {
    return (right.updatedAt.getTime() - left.updatedAt.getTime()) || compareCodePoint(right.id, left.id);
  }
  const leftKey = sortKeyOf(left, "name");
  const rightKey = sortKeyOf(right, "name");
  const nullDiff = (leftKey === null ? 1 : 0) - (rightKey === null ? 1 : 0);
  if (nullDiff !== 0) return nullDiff;
  return compareCodePoint(leftKey ?? "", rightKey ?? "") || compareCodePoint(left.id, right.id);
}

function isAfterCursor(row: CurrentProductRow, cursor: ParsedCursor | null): boolean {
  if (cursor === null) return true;
  if (cursor.sort === "updated") {
    const cursorTime = Date.parse(cursor.key);
    const rowTime = row.updatedAt.getTime();
    if (rowTime !== cursorTime) return rowTime < cursorTime;
    return compareCodePoint(row.id, cursor.id) < 0;
  }
  const rowKey = sortKeyOf(row, "name");
  const rowNull = rowKey === null ? 1 : 0;
  const cursorNull = cursor.key === null ? 1 : 0;
  if (rowNull !== cursorNull) return rowNull > cursorNull;
  const keyDiff = compareCodePoint(rowKey ?? "", cursor.key ?? "");
  if (keyDiff !== 0) return keyDiff > 0;
  return compareCodePoint(row.id, cursor.id) > 0;
}

type CatalogueInput = ProductPanelCatalogQuery & Pick<ProductProjectionCatalogQuery, "componentId" | "objectType" | "standaloneOnly">;
type AuthorSearch = readonly string[] | "pending";

function matchesCatalogueFilters(
  row: CurrentProductRow,
  kind: CurrentProductKind,
  ownerId: string,
  input: CatalogueInput,
  matchingAuthors?: AuthorSearch,
): boolean {
  const def = row.definition;
  if (kind === "panel" && input.template !== undefined) {
    if (Boolean(def.template) !== input.template) return false;
  }
  if (input.scope !== "all") {
    const isMine = row.ownerId === ownerId;
    if (input.scope === "mine" ? !isMine : isMine) return false;
  }
  if (matchingAuthors !== "pending" && input.q.length > 0) {
    const needle = input.q.toLowerCase();
    const name = stringField(def, "name")?.toLowerCase() ?? "";
    const description = stringField(def, "description")?.toLowerCase() ?? "";
    const authorMatch = matchingAuthors !== undefined && row.ownerId !== null && matchingAuthors.includes(row.ownerId);
    if (!name.includes(needle) && !description.includes(needle) && !authorMatch) return false;
  }
  if (kind === "projection") {
    if (input.componentId !== undefined && stringField(def, "componentId") !== input.componentId) return false;
    if (input.objectType !== undefined && !projectionBoundObjectTypes(def).includes(input.objectType)) return false;
  }
  return true;
}

export function cataloguePanel(row: CurrentProductRow, editable: boolean) {
  const result = productPanelSchema.safeParse(currentProductRecord(row, editable));
  if (result.success) return { panel: result.data };
  return {
    unavailable: {
      id: row.id,
      reason: panelDefinitionProblem(result.error),
      ...(editable && { revision: row.revision }),
    },
  };
}

async function loadCataloguePanel(owner: ProductOwner, credentials: AssistantCredentials, id: string) {
  const row = await loadCurrentProduct(owner.domainId, "panel", id);
  const { allowed, editable } = await readPanelManagementAccess(owner, credentials, row);
  if (!allowed) throw new HttpError(403, "Product use Grant required", "PRODUCT_FORBIDDEN");
  return { row, editable };
}

export async function readCataloguePanel(owner: ProductOwner, credentials: AssistantCredentials, id: string) {
  const { row, editable } = await loadCataloguePanel(owner, credentials, id);
  return cataloguePanel(row, editable);
}

type PanelManagementRanges = { VIEW: DefinitionVisibilityRange; EDIT: DefinitionVisibilityRange };

function panelCatalogueEditable(row: CurrentProductRow, domainId: string, range: DefinitionVisibilityRange) {
  return row.domainId !== null && definitionVisibleInRange(row, range, domainId);
}

export async function requireCataloguePanelInRanges(domainId: string, id: string, ranges: PanelManagementRanges) {
  const row = await loadCurrentProduct(domainId, "panel", id);
  if (!definitionVisibleInRange(row, ranges.VIEW, domainId))
    throw new HttpError(403, "Product use Grant required", "PRODUCT_FORBIDDEN");
  return cataloguePanel(row, panelCatalogueEditable(row, domainId, ranges.EDIT));
}

export async function readCataloguePanelInRanges(domainId: string, id: string, ranges: PanelManagementRanges) {
  const row = await findCurrentProduct(domainId, "panel", id);
  if (!row || !definitionVisibleInRange(row, ranges.VIEW, domainId)) return;
  return cataloguePanel(row, panelCatalogueEditable(row, domainId, ranges.EDIT));
}

export async function listUnavailablePanels(owner: ProductOwner, credentials: AssistantCredentials) {
  return readUnavailablePanels(await readCurrentProductVisibility("panel", owner.domainId, credentials, true));
}

export async function readUnavailablePanels(visibility: CurrentProductVisibility) {
  const rows = await listVisibleCurrentProducts(visibility, { includeDefinition: true });
  rows.sort((left, right) => compareCodePoint(left.id, right.id));
  return rows.flatMap(row => {
    const editable = visibility.editRange !== undefined
      && row.domainId !== null
      && definitionVisibleInRange(row, visibility.editRange, visibility.domainId);
    const { unavailable } = cataloguePanel(row, editable);
    return unavailable ? [unavailable] : [];
  });
}

export async function listProjectionFilterFacets(owner: ProductOwner, credentials: AssistantCredentials) {
  return readProjectionFilterFacets(await readCurrentProductVisibility("projection", owner.domainId, credentials, false));
}

export async function readProjectionFilterFacets(visibility: CurrentProductVisibility) {
  const rows = await listVisibleCurrentProducts(visibility, { includeDefinition: true });
  const componentIds = new Set<string>();
  const objectTypes = new Set<string>();
  for (const row of rows) {
    const componentId = stringField(row.definition, "componentId");
    if (componentId) componentIds.add(componentId);
    for (const objectType of projectionBoundObjectTypes(row.definition)) objectTypes.add(objectType);
  }
  return { componentIds: [...componentIds].sort(), objectTypes: [...objectTypes].sort() };
}

/** Every readable current record of a kind: the whole catalogue, not its first page. */
export async function listCurrentProductRecords(
  owner: ProductOwner, credentials: AssistantCredentials, kind: CurrentProductKind,
) {
  const records = new Map<string, Awaited<ReturnType<typeof listCurrentProducts>>["items"][number]>();
  let cursor: string | undefined;
  do {
    const page = await listCurrentProducts(owner, credentials, kind, { q: "", scope: "all", sort: "name", limit: 100, cursor });
    for (const item of page.items) records.set(item.id, item);
    cursor = page.nextCursor ?? undefined;
  } while (cursor !== undefined);
  return records;
}

/** Names of every readable current record of a kind, keyed by id. */
export async function listCurrentProductNames(
  owner: ProductOwner, credentials: AssistantCredentials, kind: CurrentProductKind,
): Promise<Map<string, string>> {
  const records = await listCurrentProductRecords(owner, credentials, kind);
  return new Map([...records].map(([id, item]) => [id, item.name || id]));
}

/** Load valid referenced panels visible in the management catalogue. */
export async function readScopedPanels(
  domainId: string, ids: readonly string[], view: DefinitionVisibilityRange,
) {
  const panels = new Map<string, ProductPanel>();
  if (!ids.length) return panels;
  const rows = await findCurrentProducts(domainId, "panel", ids);
  for (const row of rows.values()) {
    if (!definitionVisibleInRange(row, view, domainId)) continue;
    const { panel } = cataloguePanel(row, false);
    if (panel) panels.set(row.id, panel);
  }
  return panels;
}

export async function readScopedPanelNames(
  domainId: string, ids: readonly string[], view: DefinitionVisibilityRange,
): Promise<Map<string, string>> {
  const panels = await readScopedPanels(domainId, ids, view);
  return new Map([...panels].map(([id, panel]) => [id, panel.name || id]));
}

/** Use the projection catalogue's USE scope and label columns for the requested references. */
export async function readScopedProjectionNames(
  domainId: string, ids: readonly string[], range: DefinitionVisibilityRange,
): Promise<Map<string, string>> {
  const summaries = await readScopedProjectionSummaries(domainId, ids, range);
  return new Map([...summaries].map(([id, { name }]) => [id, name]));
}

export async function readScopedProjectionSummaries(
  domainId: string, ids: readonly string[], range: DefinitionVisibilityRange,
): Promise<Map<string, { name: string; description: string | null; componentId: string | null }>> {
  if (!ids.length) return new Map();
  const rows = await findCurrentProducts(domainId, "projection", ids);
  const summaries = new Map<string, { name: string; description: string | null; componentId: string | null }>();
  for (const row of rows.values()) {
    if (!definitionVisibleInRange(row, range, domainId)) continue;
    const name = stringField(row.definition, "name");
    const description = stringField(row.definition, "description");
    if (name === null && description === null) continue;
    const componentId = stringField(row.definition, "componentId");
    summaries.set(row.id, { name: name || row.id, description, componentId });
  }
  return summaries;
}

export async function catalogueAuthorCandidates(owner: ProductOwner, kind: CurrentProductKind, input: CatalogueInput, includeAuthorSearch: boolean) {
  const cursor = readCursor(input);
  const rows = await listCurrentProductRows(owner.domainId, kind, { includeBuiltins: false, includeDefinition: true });
  const authors = new Set<string>();
  for (const row of rows) {
    if (!row.ownerId) continue;
    if (!matchesCatalogueFilters(row, kind, owner.userId, input, includeAuthorSearch ? "pending" : undefined)) continue;
    if (!isAfterCursor(row, cursor)) continue;
    authors.add(row.ownerId);
  }
  return [...authors];
}

export async function listCurrentProducts(owner: ProductOwner, credentials: AssistantCredentials,
  kind: CurrentProductKind, input: CatalogueInput, picker?: { offset: number }) {
  const cursor = readCursor(input);
  const visibility = await readCurrentProductVisibility(kind, owner.domainId, credentials, !picker);
  return cataloguePage(owner, kind, input, visibility, cursor, undefined, picker, standaloneFilter(owner, credentials, input));
}

function standaloneFilter(owner: ProductOwner, credentials: AssistantCredentials, input: CatalogueInput) {
  return input.standaloneOnly ? standaloneProjectionFilter(owner, credentials) : undefined;
}

export function listCurrentProjectionsInRanges(
  owner: ProductOwner, credentials: AssistantCredentials, input: CatalogueInput, ranges: ProductUseRanges,
) {
  const visibility = currentProductVisibility("projection", owner.domainId, ranges.USE, ranges.EDIT);
  return cataloguePage(owner, "projection", input, visibility, readCursor(input), undefined, undefined, standaloneFilter(owner, credentials, input));
}

export function listCurrentPanelsInRanges(
  owner: ProductOwner, input: ProductPanelCatalogQuery, { VIEW, EDIT }: PanelManagementRanges, matchingAuthors?: readonly string[],
) {
  const visibility = currentProductVisibility("panel", owner.domainId, VIEW, EDIT);
  return cataloguePage(owner, "panel", input, visibility, readCursor(input), matchingAuthors);
}

export function listPanelPickerInRange(
  owner: ProductOwner, input: ProductPanelCatalogQuery, picker: { offset: number }, use: DefinitionVisibilityRange,
) {
  const visibility = currentProductVisibility("panel", owner.domainId, use);
  return cataloguePage(owner, "panel", input, visibility, readCursor(input), undefined, picker);
}

async function cataloguePage(
  owner: ProductOwner,
  kind: CurrentProductKind,
  input: CatalogueInput,
  visibility: CurrentProductVisibility,
  cursor: ParsedCursor | null,
  matchingAuthors?: readonly string[],
  picker?: { offset: number },
  standalone?: (id: string, definition: unknown) => Promise<boolean>,
) {
  const panelCatalog = kind === "panel";
  const projectionCatalog = kind === "projection";
  const allRows = await listVisibleCurrentProducts(visibility, { includeDefinition: true });
  const filtered = allRows
    .filter(row => matchesCatalogueFilters(row, kind, owner.userId, input, matchingAuthors))
    .sort((left, right) => compareCatalogRows(left, right, input.sort));

  let matched: CurrentProductRow[];
  if (standalone) {
    matched = [];
    for (const row of filtered) {
      if (await standalone(row.id, row.definition)) matched.push(row);
    }
  } else {
    matched = filtered;
  }

  const total = matched.length;
  const offset = picker?.offset ?? 0;
  const rows = matched
    .filter(row => isAfterCursor(row, cursor))
    .slice(offset, offset + input.limit + 1);

  const unavailableItems: { id: string; reason: string; revision?: number }[] = [];
  type ListedProductItem = {
    id: string;
    ownerId: string | null;
    name: string;
    description: string;
    visibility: ProductVisibility;
    revision: number;
    updatedAt: string;
    editable: boolean;
    componentId?: string;
    template?: boolean;
    objectTypes?: string[];
    memberCount?: number;
  };
  const items = rows.slice(0, input.limit).flatMap<ListedProductItem>(row => {
    const editable = visibility.editRange !== undefined
      && row.domainId !== null
      && definitionVisibleInRange(row, visibility.editRange, visibility.domainId);
    const def = row.definition;
    const template = panelCatalog ? templateField(def) : null;
    const componentId = projectionCatalog ? (stringField(def, "componentId") ?? undefined) : undefined;
    const summary: ListedProductItem = {
      id: row.id,
      ownerId: row.ownerId,
      name: stringField(def, "name") ?? "",
      description: stringField(def, "description") ?? "",
      visibility: (stringField(def, "visibility") ?? "private") as ProductVisibility,
      revision: row.revision,
      updatedAt: row.updatedAt.toISOString(),
      editable,
      ...(componentId !== undefined ? { componentId } : {}),
      ...(template === null ? {} : { template }),
    };
    if (!panelCatalog) {
      return [{ ...summary, objectTypes: projectionBoundObjectTypes(def) }];
    }
    const { panel, unavailable } = cataloguePanel(row, editable);
    if (!unavailable && panel) return [{ ...summary, memberCount: Object.keys(panel.manifest.members).length }];
    if (unavailable) unavailableItems.push(unavailable);
    return [];
  });
  const last = rows[input.limit - 1];
  const nextCursor = rows.length > input.limit
    ? Buffer.from(JSON.stringify({ sort: input.sort, key: sortKeyOf(last, input.sort), id: last.id })).toString("base64url")
    : null;
  return { items, nextCursor, total, ...(unavailableItems.length > 0 && { unavailableItems }) };
}

export async function currentProductUsedBy(owner: ProductOwner, credentials: AssistantCredentials,
  kind: CurrentProductKind, id: string): Promise<ProductPanelUsedBy | ProductProjectionUsedBy> {
  if (kind === "projection") {
    await requireCurrentProduct(owner, credentials, "projection", id, "use");
    return panelsUsingProjection(owner.domainId, id, credentials);
  }
  await loadCataloguePanel(owner, credentials, id);
  return panelUsers(owner.domainId, id, credentials, undefined, id);
}

function panelProjectionIds(definition: unknown) {
  const parsed = panelReferenceDefinitionSchema.safeParse(definition);
  // An unreadable outbound binding is insufficient evidence to delete its projection.
  if (!parsed.success) return [];
  const { manifest } = parsed.data;
  const ids = new Set(Object.values(manifest.members).flatMap(({ target }) =>
    "projectionId" in target ? [target.projectionId] : []));
  for (const { type, default: value } of Object.values(manifest.state)) {
    if (type.kind !== "placement" || value == null) continue;
    const { target } = panelPlacementSchema.parse(value);
    if ("projectionId" in target) ids.add(target.projectionId);
  }
  return [...ids];
}

async function deleteThroughJavaStorage(
  owner: ProductOwner,
  credentials: AssistantCredentials,
  kind: CurrentProductKind,
  id: string,
  expectedRevision: number | undefined,
  cascadeExclusiveProjections: boolean,
) {
  try {
    return await deleteStoredProduct({
      domainId: owner.domainId,
      kind: toGovernedKind(kind),
      id,
      expectedRevision: expectedRevision ?? null,
      cascadeExclusiveProjections,
      enforceUserAuthorization: true,
    }, credentials);
  } catch (error) {
    const conflict = parseProductStorageConflict(error);
    if (conflict?.kind === "OBJECT_NOT_FOUND") {
      throw new HttpError(404, "Current product definition not found", "PRODUCT_UNAVAILABLE");
    }
    if (conflict?.kind === "REVISION_CONFLICT") {
      throw new HttpError(409, "Definition changed; reload before deleting", "PRODUCT_CONFLICT");
    }
    if (conflict?.kind === "OBJECT_IN_USE") {
      const usage = await presentStorageUsedByConflict(
        owner.domainId, kind, id, conflict.error.usedBy, credentials, kind === "panel" ? id : undefined,
      );
      throw productInUseRefusal(kind, usage, credentials.locale);
    }
    throw error;
  }
}

export type DeleteCurrentProductResult =
  | { success: true }
  | { success: true; deletedProjectionIds: string[]; retainedProjectionIdsWithoutEdit: string[] };

export async function deleteCurrentProduct(
  owner: ProductOwner, credentials: AssistantCredentials, kind: CurrentProductKind, id: string,
  revision: number | undefined, confirmedProjectionIds?: ReadonlySet<string>,
): Promise<DeleteCurrentProductResult> {
  const { domainId } = owner;
  if (isBuiltinProductId(id)) {
    await loadCurrentProduct(domainId, kind, id);
    throw new HttpError(403, "Platform definitions are read-only", "OBJECT_FORBIDDEN");
  }
  const current = await requireCurrentProduct(owner, credentials, kind, id, "edit");
  if (revision !== undefined && current.revision !== revision) {
    throw new HttpError(409, "Definition changed; reload before deleting", "PRODUCT_CONFLICT");
  }

  // Personal placements stay in Node `user_preferences`, so check them before delegating delete to Java.
  const personalUsers = await findPersonalPlacementPanelUsers(domainId, kind, id, undefined, kind === "panel" ? id : undefined);
  if (personalUsers.length > 0) {
    const usage = kind === "projection"
      ? await panelsUsingProjection(domainId, id, credentials)
      : await panelUsers(domainId, id, credentials, undefined, id);
    if (productInUse(usage)) throw productInUseRefusal(kind, usage, credentials.locale);
  }

  const candidateProjectionIds = kind === "panel"
    ? panelProjectionIds(current.definition).filter(projectionId =>
        !isBuiltinProductId(projectionId) && (confirmedProjectionIds === undefined || confirmedProjectionIds.has(projectionId)))
    : [];

  // Personal placements live in Node `user_preferences`, outside Java's reference graph.
  // Avoid Java blind-cascading any projection that is still referenced by another panel's personal placement.
  const personallyUsedProjectionIds = new Set<string>();
  if (candidateProjectionIds.length > 0) {
    const personalChecks = await Promise.all(
      candidateProjectionIds.map(async projectionId => ({
        projectionId,
        users: await findPersonalPlacementPanelUsers(domainId, "projection", projectionId, undefined, id),
      })),
    );
    for (const check of personalChecks) {
      if (check.users.length > 0) personallyUsedProjectionIds.add(check.projectionId);
    }
  }
  const cascadeInJava = kind === "panel" && confirmedProjectionIds === undefined && personallyUsedProjectionIds.size === 0;

  const deleted = await deleteThroughJavaStorage(
    owner,
    credentials,
    kind,
    id,
    revision,
    cascadeInJava,
  );

  if (kind === "projection") {
    closeDeletedDefinitionStreams(domainId, { kind, id });
    return { success: true as const };
  }

  const deletedProjectionIds = deleted.deleted
    .filter(item => item.kind === "PROJECTION")
    .map(item => item.id);
  const deletedSet = new Set(deletedProjectionIds);
  const retainedProjectionIdsWithoutEdit: string[] = [];

  // Identify exclusive candidate projections that remained because either caller lacked EDIT,
  // application deletion gated confirmation, or another panel's personal placement required Node-side filtering.
  const remainingCandidates = candidateProjectionIds
    .filter(projectionId => !deletedSet.has(projectionId) && !personallyUsedProjectionIds.has(projectionId))
    .sort();
  if (remainingCandidates.length > 0) {
    const remainingRows = await findCurrentProducts(domainId, "projection", remainingCandidates);
    const available = [...remainingRows.values()];
    const { editable } = available.length
      ? await currentDefinitionAccess("projection", available, domainId, credentials)
      : { editable: new Set<string>() };

    for (const projectionId of remainingCandidates) {
      if (!remainingRows.has(projectionId)) continue;
      if (!cascadeInJava && editable.has(projectionId)) {
        // Cascade was deferred to Node; try deleting this candidate projection now that the panel is gone.
        try {
          await deleteStoredProduct({
            domainId,
            kind: "PROJECTION",
            id: projectionId,
            expectedRevision: null,
            enforceUserAuthorization: true,
          }, credentials);
          deletedProjectionIds.push(projectionId);
          continue;
        } catch (error) {
          const conflict = parseProductStorageConflict(error);
          if (conflict?.kind === "OBJECT_IN_USE" || conflict?.kind === "OBJECT_NOT_FOUND") continue;
          throw error;
        }
      }
      if (!editable.has(projectionId)) {
        const usedBy = await readStoredProductUsedBy({ domainId, targetKind: "PROJECTION", targetId: projectionId, allDomains: false });
        if (usedBy.panels.length === 0) {
          retainedProjectionIdsWithoutEdit.push(projectionId);
        }
      }
    }
  }

  await transaction(async client => {
    await lockProducts(client, owner);
    await removePanelDependencies(client, domainId, id);
  });
  closeDeletedDefinitionStreams(domainId, { kind, id });
  for (const projectionId of deletedProjectionIds) {
    closeDeletedDefinitionStreams(domainId, { kind: "projection", id: projectionId });
  }
  return { success: true as const, deletedProjectionIds, retainedProjectionIdsWithoutEdit };
}

export async function copyCurrentProduct(owner: ProductOwner, credentials: AssistantCredentials, kind: CurrentProductKind, sourceId: string,
  copy: { id: string; name: string; template?: boolean }) {
  const row = await transaction(async client => {
    await lockProducts(client, owner);
    const source = await requireCurrentProduct(owner, credentials, kind, sourceId, "use", client);
    const definition = {
      ...source.definition,
      name: copy.name,
      visibility: "private",
      ...(kind === "panel" && copy.template !== undefined ? { template: copy.template } : {}),
    };
    const input = kind === "projection" ? productProjectionInputSchema.parse(definition) : productPanelInputSchema.parse(definition);
    if ("componentId" in input) requireOrdinaryProjection(input);
    if (await findCurrentProduct(owner.domainId, kind, copy.id, client))
      throw new HttpError(409, "Product identity already exists", "PRODUCT_ID_CONFLICT");
    return insertCurrentProduct(client, owner, credentials, kind, copy.id, input);
  });
  await notifyProductDefinitionChanged({ kind: "definition-changed", domainId: owner.domainId, target: { kind, id: copy.id } });
  return currentProductRecord(row, true);
}

export async function catalogueObject(owner: ProductOwner, kind: CurrentProductKind, id: string) {
  const row = await loadCurrentProduct(owner.domainId, kind, id);
  if (row.domainId === null) throw new HttpError(403, "Platform definitions are read-only", "OBJECT_FORBIDDEN");
  return currentDefinition(kind, row, owner.domainId);
}
