import { randomUUID } from "node:crypto";
import { personalBoardPreferencesSchema, personalBoardsResponseSchema, type PersonalBoardPreferences,
  type PersonalBoardPinInput, type PersonalBoardSavePanelInput, type PersonalBoardSummary } from "@ontomato/contracts/platform-home";
import type { PersonalProductUpsertItem, StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import { extractPanelReferenceEdges, extractProjectionReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import { METRIC_CHART_COMPONENT, productPanelInputSchema, productProjectionInputSchema,
  type ProductPanelInput, type ProductProjectionInput } from "@ontomato/contracts/product-panels";
import { METRIC_VIEW } from "@ontomato/contracts/platform-object-types";
import { personalProductStorage, readPanelScopes } from "../../infrastructure/personal-product-storage-client";
import { HttpError } from "../../utils/errors";
import { tForLocale } from "../../i18n";
import { platformHomeStore } from "../platform-home/store";
import { readCurrentPanel } from "../product-panels/current";
import type { PanelOperationActor } from "../product-panels/server-operations";
import { getPersonalProducts, personalPanel, requirePersonalPanel } from "./records";
import { requirePersonalBoardLogin } from "./identity";
import { inspectBoardLayout, standardBoardTemplate, type BoardLayout } from "./standard-board-template";
import { prepareBoardItems } from "./artifacts";
import { BoardMetricClient } from "./metric-client";
import { validateBoardProjection } from "./validation";

const defaultGroup = "main";
const newPanelId = () => `panel-${randomUUID()}`;
const newProjectionId = () => `projection-${randomUUID()}`;

function boardError(actor: PanelOperationActor, status: number, key: string, code: string) {
  return new HttpError(status, tForLocale(actor.credentials.locale, `personalBoard.${key}`), code, undefined, { localized: true });
}

function panelItem(id: string, definition: ProductPanelInput, expectedRevision: number | null): PersonalProductUpsertItem {
  return { kind: "PANEL", id, name: definition.name, definition, expectedRevision,
    references: extractPanelReferenceEdges(definition) };
}

function projectionItem(id: string, definition: ProductProjectionInput, expectedRevision: number | null): PersonalProductUpsertItem {
  return { kind: "PROJECTION", id, name: definition.name, definition, expectedRevision,
    references: extractProjectionReferenceEdges(definition) };
}

function projectionReferences(definition: ProductPanelInput) {
  return [...new Set(extractPanelReferenceEdges(definition).filter(edge => edge.targetKind === "PROJECTION").map(edge => edge.targetId))];
}

async function personalProjections(actor: PanelOperationActor, ids: string[]) {
  if (!ids.length) return [];
  const { items } = await getPersonalProducts(actor.owner, actor.credentials, ids.map(id => ({ id, kind: "PROJECTION" })));
  return items.map(record => ({ id: record.id, revision: record.revision, definition: productProjectionInputSchema.parse(record.definition) }));
}

async function inspect(actor: PanelOperationActor, record: StoredProductRecord) {
  const panel = personalPanel(record);
  const target = panel.manifest.members.boardGrid?.target;
  const projections = await personalProjections(actor, target && "projectionId" in target ? [target.projectionId] : []);
  return inspectBoardLayout({ ...panel, scope: "personal" }, new Map(projections.map(projection => [projection.id, projection])));
}

async function readPublicBoard(actor: PanelOperationActor, id: string) {
  try {
    return await readCurrentPanel(actor.owner, actor.credentials, id);
  } catch (error) {
    if (error instanceof HttpError && (error.status === 403 || error.status === 404)) return undefined;
    throw error;
  }
}

async function presentBoards(actor: PanelOperationActor, { panelIds, selectedPanelId }: PersonalBoardPreferences) {
  const scopes = await readPanelScopes(actor.owner.domainId, panelIds, actor.credentials);
  const personalIds = panelIds.filter(id => scopes.get(id) === "personal");
  const owned = personalIds.length
    ? (await getPersonalProducts(actor.owner, actor.credentials, personalIds.map(id => ({ id, kind: "PANEL" })))).items : [];
  const byId = new Map(owned.map(record => [record.id, record]));
  const boards = await Promise.all(panelIds.map(async (panelId): Promise<PersonalBoardSummary> => {
    if (scopes.get(panelId) === "personal") {
      const record = byId.get(panelId);
      if (!record) throw boardError(actor, 404, "unavailable", "PERSONAL_BOARD_UNAVAILABLE");
      const { name, description, revision } = personalPanel(record);
      const layout = await inspect(actor, record);
      return { panelId, name, description, revision, scope: "personal", editable: true, available: true,
        layoutKind: layout.layoutKind, ...(layout.layoutKind === "standard" && { groups: layout.groups }) };
    }
    const panel = await readPublicBoard(actor, panelId);
    return { panelId, name: panel?.name ?? "", description: panel?.description ?? "", revision: panel?.revision ?? 1,
      scope: "domain", editable: false, available: Boolean(panel), layoutKind: "custom" };
  }));
  return personalBoardsResponseSchema.parse({ boards, selectedPanelId: selectedPanelId ?? null });
}

export async function readPersonalBoards(actor: PanelOperationActor) {
  requirePersonalBoardLogin(actor.credentials);
  return presentBoards(actor, await platformHomeStore.personalBoards(actor.owner));
}

export async function reorderPersonalBoards(actor: PanelOperationActor, input: PersonalBoardPreferences) {
  requirePersonalBoardLogin(actor.credentials);
  const next = await platformHomeStore.changePersonalBoards(actor.owner, current => {
    if (current.panelIds.length !== input.panelIds.length || input.panelIds.some(id => !current.panelIds.includes(id)))
      throw boardError(actor, 400, "reorderOnly", "PERSONAL_BOARD_REORDER_ONLY");
    return { ...input, selectedPanelId: input.selectedPanelId === undefined ? current.selectedPanelId ?? null : input.selectedPanelId };
  });
  return presentBoards(actor, next);
}

function appendTab(current: PersonalBoardPreferences, panelId: string): PersonalBoardPreferences {
  return personalBoardPreferencesSchema.parse({
    panelIds: current.panelIds.includes(panelId) ? current.panelIds : [...current.panelIds, panelId],
    selectedPanelId: panelId,
  });
}

function removeTab(current: PersonalBoardPreferences, panelId: string): PersonalBoardPreferences {
  const panelIds = current.panelIds.filter(id => id !== panelId);
  return { panelIds, selectedPanelId: current.selectedPanelId === panelId ? panelIds[0] ?? null : current.selectedPanelId };
}

const emptyLayout: BoardLayout = { groups: [{ id: defaultGroup, title: "" }], items: [] };

export async function createPersonalBoard(actor: PanelOperationActor, { name }: { name: string }) {
  requirePersonalBoardLogin(actor.credentials);
  const panelId = newPanelId();
  const gridId = newProjectionId();
  const { panel, grid } = standardBoardTemplate(name, gridId, emptyLayout);
  const next = await platformHomeStore.changePersonalBoards(actor.owner, async current => {
    const next = appendTab(current, panelId);
    await personalProductStorage.batchUpsert({ domainId: actor.owner.domainId,
      items: [projectionItem(gridId, grid, null), panelItem(panelId, panel, null)] }, actor.credentials);
    return next;
  });
  return { panelId, boards: await presentBoards(actor, next) };
}

export async function renamePersonalBoard(actor: PanelOperationActor, { panelId, name, expectedRevision }:
  { panelId: string; name: string; expectedRevision: number }) {
  const record = await requirePersonalPanel(actor.owner, actor.credentials, panelId);
  const definition = productPanelInputSchema.parse(record.definition);
  await personalProductStorage.batchUpsert({ domainId: actor.owner.domainId,
    items: [panelItem(panelId, { ...definition, name }, expectedRevision)] }, actor.credentials);
  return { panelId, boards: await readPersonalBoards(actor) };
}

export async function attachPersonalBoard(actor: PanelOperationActor, { panelId }: { panelId: string }) {
  requirePersonalBoardLogin(actor.credentials);
  const next = await platformHomeStore.changePersonalBoards(actor.owner, async current => {
    const scopes = await readPanelScopes(actor.owner.domainId, [panelId], actor.credentials);
    if (scopes.get(panelId) !== "personal") await readCurrentPanel(actor.owner, actor.credentials, panelId);
    return appendTab(current, panelId);
  });
  return { panelId, boards: await presentBoards(actor, next) };
}

export async function detachPersonalBoard(actor: PanelOperationActor, { panelId }: { panelId: string }) {
  requirePersonalBoardLogin(actor.credentials);
  const next = await platformHomeStore.changePersonalBoards(actor.owner, current => removeTab(current, panelId));
  return { panelId, boards: await presentBoards(actor, next) };
}

export async function deletePersonalBoard(actor: PanelOperationActor, { panelId, expectedRevision }:
  { panelId: string; expectedRevision: number }) {
  requirePersonalBoardLogin(actor.credentials);
  const next = await platformHomeStore.changePersonalBoards(actor.owner, async current => {
    await requirePersonalPanel(actor.owner, actor.credentials, panelId);
    await personalProductStorage.delete({ domainId: actor.owner.domainId, kind: "PANEL", id: panelId, expectedRevision }, actor.credentials);
    return removeTab(current, panelId);
  });
  return { panelId, boards: await presentBoards(actor, next) };
}

export async function readPersonalBoardSource(actor: PanelOperationActor, panelId: string) {
  const record = await requirePersonalPanel(actor.owner, actor.credentials, panelId);
  const { name, content, manifest, theme, template, revision } = personalPanel(record);
  const projections = await personalProjections(actor, projectionReferences(productPanelInputSchema.parse(record.definition)));
  return { panelId, name, revision, content, manifest, theme, template, projections };
}

export async function savePersonalBoard(actor: PanelOperationActor, { panelId, expectedRevision, projections, ...candidate }: PersonalBoardSavePanelInput) {
  const record = await requirePersonalPanel(actor.owner, actor.credentials, panelId);
  const definition = productPanelInputSchema.parse({ ...productPanelInputSchema.parse(record.definition), ...candidate });
  const references = new Set(projectionReferences(definition));
  const items = projections.map(projection => {
    if (!references.has(projection.id) || projection.definition.visibility !== "private")
      throw boardError(actor, 422, "invalidProjection", "PERSONAL_BOARD_INVALID_PROJECTION");
    return projectionItem(projection.id, validateBoardProjection(projection.definition), projection.expectedRevision || null);
  });
  if (new Set(items.map(item => item.id)).size !== items.length)
    throw boardError(actor, 422, "invalidProjection", "PERSONAL_BOARD_INVALID_PROJECTION");
  const result = await personalProductStorage.batchUpsert({ domainId: actor.owner.domainId,
    items: [...items, panelItem(panelId, definition, expectedRevision)] }, actor.credentials);
  return { panelId, revision: result.records.find(row => row.kind === "PANEL" && row.id === panelId)!.revision, projectionIds: items.map(item => item.id) };
}

export async function pinPersonalBoard(actor: PanelOperationActor, input: PersonalBoardPinInput) {
  requirePersonalBoardLogin(actor.credentials);
  const { owner, credentials } = actor;
  const prepared = await prepareBoardItems(owner, input, new BoardMetricClient(owner.domainId, credentials));
  const settled = new Map(prepared.flatMap(item => item.settlement ? [[item.settlement.metricRefKey, item.settlement] as const] : []));
  const additions = prepared.map((item, index) => {
    const id = newProjectionId();
    const title = index === 0 && input.title !== undefined ? input.title : item.name;
    const definition = validateBoardProjection({
      name: title, description: "", visibility: "private", inputs: {}, outputs: {},
      componentId: item.chartFile ? METRIC_CHART_COMPONENT : "@ontomato/sdk:MetricTable",
      config: item.chartFile ? { chartFile: item.chartFile } : {},
      data: { result: { source: { object: { literal: { className: METRIC_VIEW, primaryKey: item.query.metricId } } },
        read: "result", params: Object.fromEntries(Object.entries(item.query.parameters).map(([key, literal]) => [key, { literal }])) } },
    });
    return { projection: projectionItem(id, definition, null), item: { id: `item_${randomUUID().replaceAll("-", "")}`,
      projectionId: id, title, colSpan: 12, rowSpan: 2 } };
  });

  let result: { panelId: string; groupId: string; projectionIds: string[]; createdBoard: boolean } | undefined;
  await platformHomeStore.changePersonalBoards(owner, async current => {
    const target = input.boardPanelId ?? current.selectedPanelId;
    const scopes = target ? await readPanelScopes(owner.domainId, [target], credentials) : undefined;
    const record = target && scopes?.get(target) === "personal" ? await requirePersonalPanel(owner, credentials, target) : undefined;
    const layout = record ? await inspect(actor, record) : undefined;
    const existing = layout?.layoutKind === "standard" ? layout : undefined;
    const createdBoard = existing === undefined;
    const panelId = existing ? record!.id : newPanelId();
    const gridId = existing?.gridId ?? newProjectionId();
    const groups = existing?.groups ?? emptyLayout.groups;
    const groupId = existing && input.groupId !== undefined ? input.groupId : groups[0].id;
    if (!groups.some(group => group.id === groupId)) throw boardError(actor, 400, "groupUnavailable", "PERSONAL_BOARD_GROUP_UNAVAILABLE");
    const next = createdBoard ? appendTab(current, panelId) : current;
    const name = existing ? record!.name : input.boardName ?? tForLocale(credentials.locale, "personalBoard.defaultName");
    const { panel, grid } = standardBoardTemplate(name, gridId, {
      groups, items: [...(existing?.items ?? []), ...additions.map(({ item }) => ({ ...item, groupId }))],
    });
    const panelDefinition = existing ? productPanelInputSchema.parse(record!.definition) : panel;
    await personalProductStorage.batchUpsert({ domainId: owner.domainId,
      items: [...additions.map(({ projection }) => projection), projectionItem(gridId, grid, existing?.gridRevision ?? null),
        panelItem(panelId, { ...panelDefinition, manifest: panel.manifest, content: { ...panelDefinition.content,
          html: panel.content.html, module: panel.content.module } }, existing ? record!.revision : null)],
      personalMetrics: [...settled.values()],
    }, credentials);
    result = { panelId, groupId, projectionIds: additions.map(({ projection }) => projection.id), createdBoard };
    return next;
  });
  return result!;
}
