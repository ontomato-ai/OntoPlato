import { z } from "zod";
import { applicationMetadataSchema, localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type { ProductStorageUsedBy } from "@ontomato/contracts/java-product-storage";
import {
  PRODUCT_IN_USE, productPanelUsedBySchema, type ProductPanelUsedBy, type ProductProjectionUsedBy,
} from "@ontomato/contracts/product-panels";
import { HttpError } from "../../utils/errors";
import type { PoolClient } from "pg";
import type { CurrentProductKind } from "../../infrastructure/product-current";
import { readStoredProductUsedBy } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { productCatalogOperationText } from "./catalog-operation-locales";
import { usableCurrentIds } from "./access";
import { findPersonalPlacementPanelUsers } from "./references";

async function mergePersonalPlacementPanels(
  domainId: string,
  storagePanels: ProductStorageUsedBy["panels"],
  storageHiddenCount: number,
  personalPanels: readonly { id: string; name: string }[],
  credentials: AssistantCredentials,
  excluding?: string,
) {
  const byId = new Map<string, { id: string; name: string }>();
  for (const panel of storagePanels) {
    if (panel.id === excluding) continue;
    byId.set(panel.id, { id: panel.id, name: panel.name || panel.id });
  }
  const extraPersonal = personalPanels.filter(panel => panel.id !== excluding && !byId.has(panel.id));
  let hiddenCount = storageHiddenCount;
  if (extraPersonal.length > 0) {
    const visible = await usableCurrentIds("panel", domainId, extraPersonal.map(({ id }) => id), credentials);
    for (const panel of extraPersonal) {
      if (visible.has(panel.id)) {
        byId.set(panel.id, { id: panel.id, name: panel.name || panel.id });
      } else {
        hiddenCount += 1;
      }
    }
  }
  const panels = [...byId.values()].sort((left, right) => left.name.localeCompare(right.name) || left.id.localeCompare(right.id));
  return { panels, hiddenCount };
}

function presentStorageApplications(usedBy: Pick<ProductStorageUsedBy, "applications" | "frames">, locale = "en") {
  return {
    applicationEntries: usedBy.applications.map(entry => ({
      applicationId: entry.applicationId,
      applicationName: localizedApplicationText(entry.names, locale) ?? entry.applicationId,
      entryId: entry.entryId,
      path: entry.path,
    })),
    applicationFrames: usedBy.frames.map(frame => ({
      applicationId: frame.id,
      applicationName: localizedApplicationText(frame.names, locale) ?? frame.id,
    })),
  };
}

const entrySchema = productPanelUsedBySchema.shape.applicationEntries.element;
const frameSchema = productPanelUsedBySchema.shape.applicationFrames.element;
const applicationNamesSchema = { names: applicationMetadataSchema.shape.names };
/** Java's answer to where a panel is used when pre-fetched by the registered panel read plan. */
const preloadedApplicationUsersSchema = z.object({
  entries: z.array(entrySchema.omit({ entryId: true, applicationName: true }).extend({
    ...applicationNamesSchema,
    useId: entrySchema.shape.entryId,
  }).strict()),
  frames: z.array(frameSchema.omit({ applicationName: true }).extend(applicationNamesSchema).strict()),
}).strict();

function presentPreloadedApplications(payload: unknown, locale = "en") {
  const { entries, frames } = preloadedApplicationUsersSchema.parse(payload);
  return presentStorageApplications({
    applications: entries.map(({ useId, ...entry }) => ({ ...entry, entryId: useId })),
    frames: frames.map(({ applicationId, names }) => ({ id: applicationId, names })),
  }, locale);
}

export async function panelsUsingProjection(
  domainId: string, id: string, credentials: AssistantCredentials, client?: Pick<PoolClient, "query">,
): Promise<ProductProjectionUsedBy> {
  const [storageUsedBy, personalPanels] = await Promise.all([
    readStoredProductUsedBy({ domainId, targetKind: "PROJECTION", targetId: id, allDomains: false, filterByViewer: true }, credentials),
    findPersonalPlacementPanelUsers(domainId, "projection", id, client),
  ]);
  return mergePersonalPlacementPanels(domainId, storageUsedBy.panels, storageUsedBy.hiddenCounts.panels, personalPanels, credentials);
}

export async function panelsUsingPanel(
  domainId: string, id: string, credentials: AssistantCredentials, client?: Pick<PoolClient, "query">,
): Promise<ProductProjectionUsedBy> {
  const [storageUsedBy, personalPanels] = await Promise.all([
    readStoredProductUsedBy({ domainId, targetKind: "PANEL", targetId: id, allDomains: false, filterByViewer: true }, credentials),
    findPersonalPlacementPanelUsers(domainId, "panel", id, client, id),
  ]);
  return mergePersonalPlacementPanels(domainId, storageUsedBy.panels, storageUsedBy.hiddenCounts.panels, personalPanels, credentials, id);
}

export async function panelUsers(
  domainId: string,
  id: string,
  credentials: AssistantCredentials,
  client?: Pick<PoolClient, "query">,
  excluding?: string,
  preloadedApplications?: unknown,
): Promise<ProductPanelUsedBy> {
  const [storageUsedBy, personalPanels] = await Promise.all([
    readStoredProductUsedBy({ domainId, targetKind: "PANEL", targetId: id, allDomains: false, filterByViewer: true }, credentials),
    findPersonalPlacementPanelUsers(domainId, "panel", id, client, excluding),
  ]);
  const panels = await mergePersonalPlacementPanels(
    domainId,
    storageUsedBy.panels,
    storageUsedBy.hiddenCounts.panels,
    personalPanels,
    credentials,
    excluding,
  );
  const applications = preloadedApplications !== undefined
    ? presentPreloadedApplications(preloadedApplications, credentials.locale)
    : presentStorageApplications(storageUsedBy, credentials.locale);
  const classNames = storageUsedBy.objectDetails
    .map(detail => detail.className)
    .sort((left, right) => left.localeCompare(right));
  return { ...panels, ...applications, classNames };
}

export function presentStorageUsedByConflict(
  kind: CurrentProductKind,
  usedBy: ProductStorageUsedBy,
  locale = "en",
  excluding?: string,
): ProductPanelUsedBy | ProductProjectionUsedBy {
  const panels = usedBy.panels
    .filter(panel => panel.id !== excluding)
    .map(panel => ({ id: panel.id, name: panel.name || panel.id }))
    .sort((left, right) => left.name.localeCompare(right.name) || left.id.localeCompare(right.id));
  const panelSummary = { panels, hiddenCount: usedBy.hiddenCounts.panels };
  if (kind === "projection") return panelSummary;
  const applications = presentStorageApplications(usedBy, locale);
  const classNames = usedBy.objectDetails
    .map(detail => detail.className)
    .sort((left, right) => left.localeCompare(right));
  return { ...panelSummary, ...applications, classNames };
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
