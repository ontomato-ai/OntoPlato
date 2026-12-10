import { z } from "zod";
import { applicationMetadataSchema, localizedApplicationText } from "@ontomato/contracts/application-metadata";
import {
  PRODUCT_IN_USE, productPanelUsedBySchema, type ProductPanelUsedBy, type ProductProjectionUsedBy,
} from "@ontomato/contracts/product-panels";
import { HttpError } from "../../utils/errors";
import type { PoolClient } from "pg";
import { config } from "../../config/application";
import { environment } from "../../config/environment";
import { findCurrentProducts, type CurrentProductKind } from "../../infrastructure/product-current";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { backendGet } from "../../utils/backend-client";
import { productCatalogOperationText } from "./catalog-operation-locales";
import { definitionVisibleInRange, usableCurrentIds, type DefinitionVisibilityRange } from "./access";
import { classesUsingDetailPanel } from "./object-detail";
import { findPanelUsers } from "./references";

async function panelsUsingTarget(
  domainId: string, kind: CurrentProductKind, id: string, visibleIds: (ids: string[]) => Promise<Set<string>>,
  client?: Pick<PoolClient, "query">, excluding?: string,
) {
  const rows = await findPanelUsers(domainId, kind, id, client, excluding);
  if (!rows.length) return { panels: [], hiddenCount: 0 };
  const visible = await visibleIds(rows.map(({ id }) => id));
  const panels = rows.filter(panel => visible.has(panel.id));
  return { panels, hiddenCount: rows.length - panels.length };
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
) {
  const [panels, applications, classNames] = await Promise.all([
    panelsUsingTarget(domainId, "panel", id, ids => usableCurrentIds("panel", domainId, ids, credentials, client), client, excluding),
    applicationsUsingPanel(domainId, id, credentials.locale),
    classesUsingDetailPanel(domainId, id, client),
  ]);
  return { ...panels, ...applications, classNames };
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
