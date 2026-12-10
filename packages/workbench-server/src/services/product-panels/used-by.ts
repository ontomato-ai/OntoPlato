import { z } from "zod";
import { applicationMetadataSchema, localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type { ProductStorageUsedBy } from "@ontomato/contracts/java-product-storage";
import {
  PRODUCT_IN_USE, productPanelUsedBySchema, type ProductPanelUsedBy, type ProductProjectionUsedBy,
} from "@ontomato/contracts/product-panels";
import { HttpError } from "../../utils/errors";
import type { PoolClient } from "pg";
import { config } from "../../config/application";
import { environment } from "../../config/environment";
import { findCurrentProducts, toGovernedKind, type CurrentProductKind } from "../../infrastructure/product-current";
import { readStoredProductUsedBy } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { backendGet } from "../../utils/backend-client";
import { productCatalogOperationText } from "./catalog-operation-locales";
import { definitionVisibleInRange, usableCurrentIds, type DefinitionVisibilityRange } from "./access";
import { classesUsingDetailPanel } from "./object-detail";
import { findPersonalPlacementPanelUsers } from "./references";

function mergePanelUsers(
  storagePanels: ProductStorageUsedBy["panels"],
  personalPanels: readonly { id: string; name: string }[],
  excluding?: string,
) {
  const byId = new Map<string, { id: string; name: string }>();
  for (const panel of storagePanels) {
    if (panel.id === excluding) continue;
    byId.set(panel.id, { id: panel.id, name: panel.name || panel.id });
  }
  for (const panel of personalPanels) {
    if (panel.id === excluding || byId.has(panel.id)) continue;
    byId.set(panel.id, { id: panel.id, name: panel.name || panel.id });
  }
  return [...byId.values()].sort((left, right) => left.name.localeCompare(right.name) || left.id.localeCompare(right.id));
}

async function filterVisiblePanels(
  rows: readonly { id: string; name: string }[],
  visibleIds: (ids: string[]) => Promise<Set<string>>,
) {
  if (!rows.length) return { panels: [], hiddenCount: 0 };
  const visible = await visibleIds(rows.map(({ id }) => id));
  const panels = rows.filter(panel => visible.has(panel.id));
  return { panels, hiddenCount: rows.length - panels.length };
}

async function panelsUsingTarget(
  domainId: string,
  kind: CurrentProductKind,
  id: string,
  visibleIds: (ids: string[]) => Promise<Set<string>>,
  client?: Pick<PoolClient, "query">,
  excluding?: string,
) {
  const [storageUsedBy, personalPanels] = await Promise.all([
    readStoredProductUsedBy({ domainId, targetKind: toGovernedKind(kind), targetId: id, allDomains: false }),
    findPersonalPlacementPanelUsers(domainId, kind, id, client, excluding),
  ]);
  const rows = mergePanelUsers(storageUsedBy.panels, personalPanels, excluding);
  return filterVisiblePanels(rows, visibleIds);
}

export function panelsUsingProjection(
  domainId: string, id: string, credentials: AssistantCredentials, client?: Pick<PoolClient, "query">,
) {
  return panelsUsingTarget(domainId, "projection", id, ids => usableCurrentIds("panel", domainId, ids, credentials, client), client);
}

function panelsUsingTargetInRange(
  domainId: string, kind: CurrentProductKind, id: string, range: DefinitionVisibilityRange, excluding?: string,
) {
  return panelsUsingTarget(domainId, kind, id, async ids => {
    const rows = await findCurrentProducts(domainId, "panel", ids);
    return new Set([...rows.values()].filter(row => definitionVisibleInRange(row, range, domainId)).map(row => row.id));
  }, undefined, excluding);
}

export function panelsUsingProjectionInRange(domainId: string, id: string, range: DefinitionVisibilityRange) {
  return panelsUsingTargetInRange(domainId, "projection", id, range);
}

export function panelsUsingPanelInRange(domainId: string, id: string, range: DefinitionVisibilityRange) {
  return panelsUsingTargetInRange(domainId, "panel", id, range, id);
}

export async function panelUsersInRange(domainId: string, id: string, range: DefinitionVisibilityRange, payload: unknown, locale?: string) {
  const applications = presentApplicationUsers(applicationUsersSchema.parse(payload), locale);
  const [panels, classNames] = await Promise.all([
    panelsUsingPanelInRange(domainId, id, range),
    classesUsingDetailPanel(domainId, id),
  ]);
  return { ...panels, ...applications, classNames };
}

export async function panelUsers(
  domainId: string, id: string, credentials: AssistantCredentials, client?: Pick<PoolClient, "query">, excluding?: string,
): Promise<ProductPanelUsedBy> {
  const [storageUsedBy, personalPanels] = await Promise.all([
    readStoredProductUsedBy({ domainId, targetKind: "PANEL", targetId: id, allDomains: false }),
    findPersonalPlacementPanelUsers(domainId, "panel", id, client, excluding),
  ]);
  const panelRows = mergePanelUsers(storageUsedBy.panels, personalPanels, excluding);
  const [panels, applications] = await Promise.all([
    filterVisiblePanels(panelRows, ids => usableCurrentIds("panel", domainId, ids, credentials, client)),
    storageUsedBy.applications.length > 0
      ? applicationsUsingPanel(domainId, id, credentials.locale)
      : Promise.resolve({
          applicationEntries: [] as ProductPanelUsedBy["applicationEntries"],
          applicationFrames: presentStorageFrames(storageUsedBy.frames, credentials.locale),
        }),
  ]);
  const classNames = storageUsedBy.objectDetails
    .map(detail => detail.className)
    .sort((left, right) => left.localeCompare(right));
  return { ...panels, ...applications, classNames };
}

export async function presentStorageUsedByConflict(
  domainId: string,
  kind: CurrentProductKind,
  id: string,
  usedBy: ProductStorageUsedBy,
  credentials: AssistantCredentials,
  excluding?: string,
): Promise<ProductPanelUsedBy | ProductProjectionUsedBy> {
  const panelRows = mergePanelUsers(usedBy.panels, [], excluding);
  const panels = await filterVisiblePanels(panelRows, ids => usableCurrentIds("panel", domainId, ids, credentials));
  if (kind === "projection") return panels;
  const applications = usedBy.applications.length > 0
    ? await applicationsUsingPanel(domainId, id, credentials.locale)
    : {
        applicationEntries: [] as ProductPanelUsedBy["applicationEntries"],
        applicationFrames: presentStorageFrames(usedBy.frames, credentials.locale),
      };
  const classNames = usedBy.objectDetails
    .map(detail => detail.className)
    .sort((left, right) => left.localeCompare(right));
  return { ...panels, ...applications, classNames };
}

function presentStorageFrames(frames: ProductStorageUsedBy["frames"], locale = "en") {
  return frames.map(frame => ({
    applicationId: frame.id,
    applicationName: localizedApplicationText(frame.names, locale) ?? frame.id,
  }));
}

const entrySchema = productPanelUsedBySchema.shape.applicationEntries.element;
const frameSchema = productPanelUsedBySchema.shape.applicationFrames.element;
const applicationNamesSchema = { names: applicationMetadataSchema.shape.names };
/** Java's answer to where a panel is used: the entries showing it and the applications framed by it. */
const applicationUsersSchema = z.object({
  entries: z.array(entrySchema.omit({ entryId: true, applicationName: true }).extend({
    ...applicationNamesSchema,
    useId: entrySchema.shape.entryId,
  }).strict()),
  frames: z.array(frameSchema.omit({ applicationName: true }).extend(applicationNamesSchema).strict()),
}).strict();
const applicationUsersResponseSchema = z.object({ success: z.literal(true), data: applicationUsersSchema });

function presentApplicationUsers({ entries, frames }: z.infer<typeof applicationUsersSchema>, locale = "en") {
  return {
    applicationEntries: entries.map(({ useId, names, ...entry }) => ({
      ...entry, entryId: useId, applicationName: localizedApplicationText(names, locale) ?? entry.applicationId,
    })),
    applicationFrames: frames.map(({ applicationId, names }) => ({
      applicationId, applicationName: localizedApplicationText(names, locale) ?? applicationId,
    })),
  };
}

async function applicationsUsingPanel(domainId: string, id: string, locale: string = "en") {
  const query = new URLSearchParams({ domainId, panelId: id });
  const response = await backendGet("application-entries-using-panel",
    `${config.dataQuery.baseUrl}/platform/applications/panel-uses/by-panel?${query}`,
    { headers: { "X-Ontomato-Query-Service-Token": environment.agentRuntime().queryServiceToken }, retries: 1 });
  const { data } = applicationUsersResponseSchema.parse(JSON.parse(response.text));
  return presentApplicationUsers(data, locale);
}

type ProductUsers = ProductPanelUsedBy | ProductProjectionUsedBy;

/** Whether anything still uses the panel or projection, counting the users the reader cannot see. */
export function productInUse(usage: ProductUsers) {
  return usage.panels.length > 0 || usage.hiddenCount > 0 || ("applicationEntries" in usage
    && (usage.applicationEntries.length > 0 || usage.applicationFrames.length > 0 || usage.classNames.length > 0));
}

/** Each user named in the reader's language; users the reader cannot see are only counted. */
export function productUserLabels(usage: ProductUsers, locale = "en") {
  const word = (key: string, params: Record<string, string | number>) => productCatalogOperationText(locale, `panels.productCatalog.usedBy.${key}`, params);
  return [
    ...("applicationEntries" in usage ? [
      ...usage.applicationEntries.map(entry => word("entry", { application: entry.applicationName, path: entry.path })),
      ...usage.applicationFrames.map(frame => word("frame", { application: frame.applicationName })),
    ] : []),
    ...usage.panels.map(panel => word("panel", { name: panel.name })),
    ...("classNames" in usage ? usage.classNames.map(className => word("class", { name: className })) : []),
    ...(usage.hiddenCount ? [word("hidden", { count: usage.hiddenCount })] : []),
  ];
}

/** The refusal of a delete whose target is still used, naming who uses it. */
export function productInUseRefusal(kind: CurrentProductKind, usage: ProductUsers, locale = "en") {
  const users = new Intl.ListFormat(locale, { type: "conjunction" }).format(productUserLabels(usage, locale));
  return new HttpError(409, productCatalogOperationText(locale, `panels.productCatalog.${kind}.inUseBy`, { users }), PRODUCT_IN_USE, usage);
}
