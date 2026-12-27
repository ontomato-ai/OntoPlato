import { applicationOperationText } from "./application-operation-text";
import { z } from "zod";
import { initialEntryCandidatesSchema, initialEntryOpeningResultSchema } from "@ontomato/contracts/entry-dependencies";
import type { ProductStorageBatchUpsertItem } from "@ontomato/contracts/java-product-storage";
import { runtimeJsonObjectSchema } from "@ontomato/contracts/agent-runtime-values";
import {
  applicationCatalogueCreateSchema, applicationCatalogueFormRequestSchema, applicationCatalogueQueryResultSchema,
  applicationCatalogueRecordSchema, applicationEntriesUpdateSchema, applicationEntryAdmissionSchema, applicationIdentityUpdateSchema,
  relocateApplicationSourceRequestSchema, relocateApplicationSourceResultSchema,
  type ApplicationCatalogueFormRequest, type RelocateApplicationSourceRequest,
} from "@ontomato/contracts/application-catalogue";
import type { PanelFormOption } from "@ontomato/contracts/form-fields";
import { panelFormDescriptionSchema, panelReadParameterSchemas, panelRecordFieldText, type PanelFormDescription, type PanelFormField, type PanelRecord, type PanelRecordQuery } from "@ontomato/contracts/panel-projection";
import { APPLICATION, APPLICATION_PANEL_USE, PRODUCT_PANEL } from "@ontomato/contracts/platform-object-types";
import { applicationCatalogSchema, applicationRootPath, isPlatformCatalogApplication } from "@ontomato/contracts/platform-identity";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import {
  applicationCandidateEntryResolutionSchema, applicationPanelUseSchema, isApplicationPanelUse,
  panelApplicationEntrySchema, panelApplicationEntryUseSchema,
  registerApplicationPanelUsesRequestSchema, type ApplicationPanelUse,
} from "@ontomato/contracts/product-panels";
import { applicationCatalogueSortSchema } from "@ontomato/contracts/product-catalog-query";
import { config } from "../../config/application";
import { resolveLocale, tForLocale } from "../../i18n";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { backendDelete, backendGet, backendPost, backendPut, buildBackendHeaders } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { listDefaultAgentOptions } from "../assistant/default-agents";
import { productDefinitionOwnerHeaders } from "../product-governance/service-authentication";
import { readScopedPanelNames, readScopedPanels, readScopedProjectionNames } from "./catalog";
import { definitionVisibleInRange, type DefinitionVisibilityRange } from "./access";
import { assetGraphNode, createAssetGraph, panelGraphMembers } from "./asset-graph";
import type { PanelReadVisibility } from "./java-panel-reads";
import { defaultReadRegistration, formParams, localReadRegistration, ownerReadRegistration, readyPayload, renderReadPayload, type RegisteredDataReadRegistration, type RegisteredLocalDataRead } from "./registered-data-read";

export function formatApplicationOpeningAccess(
  access: z.infer<typeof initialEntryOpeningResultSchema>, locale?: string,
): string | undefined {
  const paragraphs = [];
  if (access.granted.length) {
    paragraphs.push(applicationOperationText(locale, "panels.appBuilder.openingGranted", { objects: access.granted.join(", ") }));
  }
  if (access.notGranted.length) {
    paragraphs.push(applicationOperationText(locale, "panels.appBuilder.openingNotGranted", { objects: access.notGranted.join(", ") }));
  }
  return paragraphs.length ? paragraphs.join(" ") : undefined;
}

const applicationPath = "/platform/applications";
export const APPLICATION_NAVIGATION_READ = { type: APPLICATION, name: "navigation", parameters: {} } as const;
export const applicationNavigationFactsSchema = applicationCatalogSchema.transform(apps => apps.filter(isPlatformCatalogApplication));
const cataloguePath = `${applicationPath}/catalogue`;
export const applicationDraftIdSchema = z.string().regex(/^app-[a-z0-9-]+$/);
const createPath = /^\/platform\/applications\/(app-[a-z0-9-]+)\/panel-uses\?create=true$/;
type FormParams = Partial<Pick<ApplicationCatalogueFormRequest, "values" | "changedField">>;
type EditFormParams = FormParams & {
  section: ApplicationCatalogueFormRequest["section"];
  entryId?: string;
};
const ownerSuccessSchema = z.object({ success: z.literal(true) });
const ownerData = <T>(text: string, schema: z.ZodType<T>) =>
  schema.parse(ownerSuccessSchema.extend({ data: z.unknown() }).parse(JSON.parse(text)).data);
const applicationExtendedScopeSchema = z.enum(["visible", "maintainable", "mine", "shared"]);
const pageParamSchema = z.union([
  z.number().int().min(1),
  z.object({ number: z.number().int().min(1), size: z.number().int().min(1).max(100) }).strict(),
]);
const querySchema = z.object({
  search: z.string().optional(),
  scope: applicationExtendedScopeSchema.optional(),
  sort: applicationCatalogueSortSchema.optional(),
  cursor: z.string().optional(),
  page: pageParamSchema.optional(),
  size: z.number().int().min(1).max(100).optional(),
}).strict();
const catalogueCountSchema = z.object({ total: z.number().int().nonnegative() }).strict();
const publishedPanelUsesSchema = z.object({
  applicationId: z.string().min(1),
  entry: panelApplicationEntrySchema,
  panelUses: z.array(panelApplicationEntryUseSchema),
  openingAccess: initialEntryOpeningResultSchema,
});

type ApplicationCataloguePage = z.infer<typeof applicationCatalogueQueryResultSchema>;
type ApplicationCatalogueRow = ApplicationCataloguePage["rows"][number];
type ApplicationCatalogueDetail = z.infer<typeof applicationCatalogueRecordSchema>;

/** Canonical hash-route external link (`#/...?standalone=1`) for an application that allows standalone opening. */
export function applicationStandaloneLink(
  row: Pick<ApplicationCatalogueDetail, "id" | "entry" | "allowStandalone">,
): string | undefined {
  if (!row.allowStandalone) return undefined;
  const { path, home } = row.entry;
  if (path.startsWith("/__external/")) return undefined;
  const landing = path.startsWith("/apps/") ? applicationRootPath(row.id) : (home ?? path);
  const [routePath, search = ""] = landing.split("?");
  const query = new URLSearchParams(search);
  query.set("standalone", "1");
  return `#${routePath}?${query}`;
}

export function applicationCatalogueQueryParameters(params: Record<string, unknown>) {
  const { page, ...rest } = querySchema.parse(params);
  return typeof page === "object"
    ? { ...rest, page: page.number, size: rest.size ?? page.size }
    : { ...rest, ...(page !== undefined && { page }) };
}

function summarizeThemeOverrides(theme: ApplicationCatalogueDetail["theme"] | undefined): string | undefined {
  if (!theme) return undefined;
  const parts: string[] = [];
  for (const [mode, bucket] of [["light", theme.light], ["dark", theme.dark]] as const) {
    const entries = Object.entries(bucket ?? {});
    if (entries.length > 0) {
      parts.push(`${mode}: ${entries.map(([key, value]) => `${key}=${value}`).join(", ")}`);
    }
  }
  return parts.length > 0 ? parts.join("\n") : undefined;
}

/** Project the Java owner's catalogue row or detail onto the generic record shown by panel components. */
export function toApplicationPanelRecord(
  row: ApplicationCatalogueRow | ApplicationCatalogueDetail,
  locale?: string,
  extra?: { framePanelLabel?: string },
): PanelRecord {
  const language = resolveLocale(locale);
  const word = (key: string) => tForLocale(language, `panels.productCatalog.application.${key}`);
  const names = { kind: "localized", values: row.names } as const;
  const descriptions = { kind: "localized", values: row.descriptions } as const;
  const subtitle = panelRecordFieldText(descriptions, language, "en");
  const domainWide = row.domainWide;
  const domainWideLabel = domainWide
    ? domainWide.state === "all"
      ? word("domainWideAll")
      : domainWide.state === "partial"
        ? tForLocale(language, "panels.productCatalog.application.domainWidePartial", {
            open: domainWide.openCount,
            total: domainWide.totalCount,
          })
        : word("domainWideNone")
    : undefined;
  const domainWideTone: "success" | "warning" | "default" = domainWide?.state === "all"
    ? "success"
    : domainWide?.state === "partial"
      ? "warning"
      : "default";
  const fields: PanelRecord["fields"] = {
    id: row.id,
    names,
    descriptions,
    icon: row.icon,
    entryCount: row.entryCount,
    canMaintain: row.canMaintain,
    ...(row.managed !== undefined && { managed: row.managed }),
    ...("managedReason" in row && row.managedReason !== undefined && { managedReason: row.managedReason }),
    canEditEntries: row.canEditEntries,
    canCopy: row.canCopy,
    allowStandalone: row.allowStandalone,
    allowSharing: row.allowSharing ?? false,
    sourceKind: row.source,
    source: word(row.source),
    myPermission: row.myPermissionLabel ?? "",
    owner: row.ownerName ?? (row.source === "builtin" ? word("platformOwner") : ""),
    ...(domainWideLabel !== undefined && { domainWide: domainWideLabel }),
    ...(domainWide !== undefined && { domainWideDetail: { kind: "json", value: domainWide } }),
    ...(row.updatedAt !== undefined && { updatedAt: row.updatedAt }),
  };
  const fieldLabels: NonNullable<PanelRecord["fieldLabels"]> = {
    id: word("id"),
    names: tForLocale(language, "panels.productCatalog.name"),
    descriptions: tForLocale(language, "panels.productCatalog.description"),
    icon: word("icon"),
    allowStandalone: word("allowStandalone"),
    allowSharing: word("allowSharing"),
    source: word("source"),
    myPermission: tForLocale(language, "panels.productCatalog.myPermission"),
    entryCount: word("entryCount"),
    owner: word("owner"),
    ...(domainWideLabel !== undefined && { domainWide: tForLocale(language, "panels.productCatalog.domainWide") }),
    ...(row.updatedAt !== undefined && { updatedAt: word("updatedAt") }),
  };
  if ("entry" in row) {
    const { path, home, renderer } = row.entry;
    fields.path = path;
    fields.openPath = home ?? path;
    fieldLabels.path = word("path");
    if (home !== undefined) {
      fields.home = home;
      fieldLabels.home = word("home");
    }
    if (renderer !== undefined) {
      fields.renderer = renderer;
      fieldLabels.renderer = word("renderer");
    }
    if (row.framePanelId !== undefined) {
      fields.framePanel = {
        kind: "reference",
        className: PRODUCT_PANEL,
        primaryKey: row.framePanelId,
        label: extra?.framePanelLabel || row.framePanelId,
      };
      fieldLabels.framePanel = word("framePanel");
    }
    const externalLink = applicationStandaloneLink(row);
    if (externalLink !== undefined) {
      fields.externalLink = externalLink;
      fieldLabels.externalLink = word("externalLink");
    }
    const themeSummary = summarizeThemeOverrides(row.theme);
    if (themeSummary !== undefined) {
      fields.themeSummary = themeSummary;
      fieldLabels.themeSummary = word("themeOverrides");
    }
    const publicDeclaration = {
      id: row.id,
      source: row.source,
      names: row.names,
      descriptions: row.descriptions,
      icon: row.icon,
      allowStandalone: row.allowStandalone,
      allowSharing: row.allowSharing,
      entry: row.entry,
      panelUses: row.panelUses,
      groups: row.groups,
      ...(row.framePanelId !== undefined && { framePanelId: row.framePanelId }),
      ...(row.theme !== undefined && { theme: row.theme }),
    };
    fields.declarationJson = JSON.stringify(publicDeclaration, null, 2);
    fieldLabels.declarationJson = tForLocale(language, "panels.productCatalog.projection.definitionJson");
  }
  const outputs: PanelRecord["outputs"] = "entry" in row
    ? {
        canMaintain: row.canMaintain,
        ...(row.managed !== undefined && { managed: row.managed }),
        ...(row.managedReason !== undefined && { managedReason: row.managedReason }),
        canEditEntries: row.canEditEntries,
        canCopy: row.canCopy,
        openPath: row.entry.home ?? row.entry.path,
        canReadPolicies: row.canReadPolicies ?? false,
        ...(row.domainPolicyId !== undefined && { domainPolicyId: row.domainPolicyId }),
      }
    : undefined;
  return {
    primaryKey: row.id,
    className: APPLICATION,
    label: panelRecordFieldText(names, language, "en") || row.id,
    ...(subtitle && { subtitle }),
    fields,
    fieldLabels,
    tones: {
      source: row.source === "builtin" ? "info" : "default",
      myPermission: row.canMaintain ? "success" : "default",
      ...(domainWideLabel !== undefined && { domainWide: domainWideTone }),
    },
    ...(outputs !== undefined && { outputs }),
  };
}

function applicationPanelQuery({ rows, total, nextCursor }: ApplicationCataloguePage, locale?: string): PanelRecordQuery {
  return {
    rows: rows.map(row => toApplicationPanelRecord(row, locale)),
    ...(total !== undefined && { total }),
    ...(nextCursor !== undefined && { nextCursor }),
  };
}

export async function presentRegisteredApplicationRecord(
  domainId: string, locale: string | undefined, payload: unknown, view: DefinitionVisibilityRange,
): Promise<PanelRecord> {
  const detail = applicationCatalogueRecordSchema.parse(payload);
  const framePanelLabel = detail.framePanelId
    ? (await readScopedPanelNames(domainId, [detail.framePanelId], view)).get(detail.framePanelId)
    : undefined;
  return toApplicationPanelRecord(detail, locale, { framePanelLabel });
}

const applicationEntryRowsFactsSchema = applicationCatalogueRecordSchema.pick({
  panelUses: true, groups: true, canEditEntries: true,
}).extend({
  entryAdmissions: z.record(z.string(), applicationEntryAdmissionSchema),
});

export async function presentRegisteredApplicationEntryRows(
  domainId: string, locale: string | undefined, payload: unknown, view: DefinitionVisibilityRange,
): Promise<PanelRecord[]> {
  const detail = applicationEntryRowsFactsSchema.parse(payload);
  const language = resolveLocale(locale);
  const word = (key: string) => tForLocale(language, `panels.productCatalog.application.${key}`);
  const panelIds = [...new Set(detail.panelUses.filter(isApplicationPanelUse).map(use => use.panelId))];
  const [panels, agentOptions] = await Promise.all([
    readScopedPanelNames(domainId, panelIds, view),
    listDefaultAgentOptions(domainId, locale),
  ]);
  const agents = new Map(agentOptions.map(({ value, label }) => [
    value.kind === "id" ? `id:${value.id}` : `preset:${value.agentKind}`, label,
  ]));
  const groupName = (key?: string) => {
    if (!key) return "—";
    const found = detail.groups.find(group => group.key === key);
    if (!found) return key;
    return panelRecordFieldText({ kind: "localized", values: found.names }, language, "en") || key;
  };
  const agentLabel = (agent: ApplicationPanelUse["defaultAgent"]) => {
    if (!agent) return word("defaultAgentFallback");
    return agent.kind === "id"
      ? agents.get(`id:${agent.id}`) ?? agent.id
      : agents.get(`preset:${agent.agentKind}`) ?? agent.agentKind;
  };
  return detail.panelUses.map((use): PanelRecord => {
    const displayName = panelRecordFieldText({ kind: "localized", values: use.names }, language, "en");
    const panelEntry = isApplicationPanelUse(use);
    const admission = detail.entryAdmissions[use.id];
    if (!admission) {
      throw new HttpError(502, `Missing entry admission for '${use.id}' from application owner.`, "OWNER_RESPONSE_INVALID");
    }
    const accessTone: "success" | "info" | "default" = admission.state === "domain"
      ? "success"
      : admission.state === "policy"
        ? "info"
        : "default";
    return {
      primaryKey: use.id,
      className: APPLICATION_PANEL_USE,
      label: displayName,
      fields: {
        path: use.path,
        panelId: panelEntry ? use.panelId : "",
        panel: panelEntry
          ? { kind: "reference", className: PRODUCT_PANEL, primaryKey: use.panelId, label: panels.get(use.panelId) ?? use.panelId }
          : "—",
        group: groupName(use.groupKey),
        access: admission.label,
        accessState: admission.state,
        accessPolicies: admission.policyNames.join(", "),
        defaultAgent: panelEntry ? agentLabel(use.defaultAgent) : "—",
        canEdit: detail.canEditEntries,
      },
      fieldLabels: {
        path: word("entryPath"),
        panel: word("entryPanel"),
        group: word("entryGroup"),
        access: word("entryAccess"),
        defaultAgent: word("entryAgent"),
      },
      ...(admission && { tones: { access: accessTone } }),
    };
  });
}

function applicationUsedPanelRows(ids: readonly string[], names: ReadonlyMap<string, string>, locale?: string): PanelRecord[] {
  const fieldLabels = { id: tForLocale(resolveLocale(locale), "panels.productCatalog.application.entryPanel") };
  return ids.map(panelId => {
    const label = names.get(panelId) ?? panelId;
    return {
      primaryKey: panelId, className: PRODUCT_PANEL, label,
      ...(label !== panelId && { subtitle: panelId }),
      fields: { id: panelId, accessible: names.has(panelId) },
      fieldLabels,
    };
  });
}

const usedPanelFactsSchema = z.object({ panelIds: z.array(z.string().min(1)) });
const referenceGraphFactsSchema = applicationCatalogueRecordSchema.pick({
  id: true, names: true, framePanelId: true,
}).merge(usedPanelFactsSchema);
type ReferenceGraphFacts = z.infer<typeof referenceGraphFactsSchema>;
type ApplicationGraphMember = ReturnType<typeof panelGraphMembers>[number] & { panelId: string };

function applicationGraphRootIds({ framePanelId, panelIds }: ReferenceGraphFacts) {
  return [...new Set([...(framePanelId ? [framePanelId] : []), ...panelIds])];
}

function applicationGraphMembers(panel: Parameters<typeof panelGraphMembers>[0]): ApplicationGraphMember[] {
  return panelGraphMembers(panel).map(member => ({ ...member, panelId: panel.id }));
}

function applicationReferenceGraph(
  detail: ReferenceGraphFacts, rootIds: readonly string[], members: readonly ApplicationGraphMember[],
  panelNames: ReadonlyMap<string, string>, projectionNames: ReadonlyMap<string, string>, locale?: string,
): PanelRecord {
  const graph = createAssetGraph();
  const label = localizedApplicationText(detail.names, resolveLocale(locale)) ?? detail.id;
  const app = assetGraphNode("application", { id: detail.id, name: label });
  graph.addNode(app);
  for (const id of rootIds) {
    const node = assetGraphNode("panel", { id, name: panelNames.get(id) ?? id });
    graph.addNode(node);
    graph.addEdge(app.id, node.id, "navigates");
  }
  for (const { kind, id, panelId } of members) {
    const names = kind === "projection" ? projectionNames : panelNames;
    const node = assetGraphNode(kind, { id, name: names.get(id) ?? id });
    graph.addNode(node);
    graph.addEdge(`asset:${panelId}`, node.id, "contains");
  }
  return { primaryKey: detail.id, className: APPLICATION, label, fields: { graph: { kind: "json", value: graph.build() } } };
}

export async function presentRegisteredApplicationUsedPanels(
  domainId: string, locale: string | undefined, payload: unknown, view: DefinitionVisibilityRange,
) {
  const { panelIds } = usedPanelFactsSchema.parse(payload);
  return applicationUsedPanelRows(panelIds, await readScopedPanelNames(domainId, panelIds, view), locale);
}

export async function presentRegisteredApplicationReferenceGraph(
  domainId: string, locale: string | undefined, payload: unknown, view: DefinitionVisibilityRange,
  use: DefinitionVisibilityRange, projectionUse: DefinitionVisibilityRange,
) {
  const detail = referenceGraphFactsSchema.parse(payload);
  const rootIds = applicationGraphRootIds(detail);
  const roots = await readScopedPanels(domainId, rootIds, view);
  const members = rootIds.flatMap(id => {
    const root = roots.get(id);
    return root && definitionVisibleInRange(root, use, domainId) ? applicationGraphMembers(root) : [];
  });
  const panelIds = new Set<string>(), projectionIds = new Set<string>();
  for (const { kind, id } of members) {
    if (kind === "projection") projectionIds.add(id);
    else if (!rootIds.includes(id)) panelIds.add(id);
  }
  const [memberNames, projectionNames] = await Promise.all([
    readScopedPanelNames(domainId, [...panelIds], view),
    readScopedProjectionNames(domainId, [...projectionIds], projectionUse),
  ]);
  for (const [id, panel] of roots) memberNames.set(id, panel.name || id);
  return applicationReferenceGraph(detail, rootIds, members, memberNames, projectionNames, locale);
}

export function createApplicationPanelReadPresenter(locale?: string) {
  return {
    query: (payload: unknown) => applicationPanelQuery(applicationCatalogueQueryResultSchema.parse(payload), locale),
  };
}

export function applicationCatalogueClient(viewer: AssistantCredentials) {
  const options = () => ({
    headers: buildBackendHeaders(viewer.token, undefined, viewer.locale, viewer.apiKey, viewer.headers), retries: 1,
  });
  const url = (path: string) => config.dataQuery.baseUrl + path;
  const entryPath = (id: string) => `${applicationPath}/${encodeURIComponent(id)}`;
  const sourcePath = (id: string, create: boolean) =>
    url(`/internal${entryPath(id)}/source-publication?create=${create}`);
  const sourceOptions = () => ({ headers: productDefinitionOwnerHeaders(viewer), retries: 1 });

  return {
    async navigation() {
      const response = await backendGet("application-navigation", url(`${applicationPath}?purpose=navigation`), options());
      return ownerData(response.text, applicationNavigationFactsSchema);
    },
    async query(params: Record<string, unknown>) {
      const query = new URLSearchParams();
      for (const [key, value] of Object.entries(applicationCatalogueQueryParameters(params))) {
        if (value !== undefined) query.set(key, String(value));
      }
      const response = await backendGet("application-catalogue", url(`${cataloguePath}?${query}`), options());
      return ownerData(response.text, applicationCatalogueQueryResultSchema);
    },
    async count() {
      const query = new URLSearchParams({ countOnly: "true" });
      const response = await backendGet("application-catalogue-count", url(`${cataloguePath}?${query}`), options());
      return ownerData(response.text, catalogueCountSchema);
    },
    async record(primaryKey: string) {
      const response = await backendGet("application-catalogue-record", url(`${cataloguePath}/${encodeURIComponent(primaryKey)}`), options());
      return ownerData(response.text, applicationCatalogueRecordSchema);
    },
    async saveIdentity(id: string, values: unknown) {
      const response = await backendPut("application-catalogue-identity", url(`${entryPath(id)}/identity`),
        applicationIdentityUpdateSchema.parse(values), options());
      ownerSuccessSchema.parse(JSON.parse(response.text));
    },
    async candidateEntryResolution(id: string, values: unknown, entryId?: string) {
      const registration = registerApplicationPanelUsesRequestSchema.parse(values);
      const query = new URLSearchParams();
      if (entryId) query.set("entryId", entryId);
      const response = await backendPost(
        "application-candidate-entry-resolution",
        url(`/internal${entryPath(id)}/entry-resolution?${query}`),
        registration,
        sourceOptions(),
      );
      return ownerData(response.text, applicationCandidateEntryResolutionSchema);
    },
    async requireLocalWrite(id: string) {
      await backendPost("application-catalogue-local-write", url(`/internal${entryPath(id)}/local-write`), {}, sourceOptions());
    },
    async relocateSource(id: string, request: RelocateApplicationSourceRequest) {
      const payload = relocateApplicationSourceRequestSchema.parse(request);
      const response = await backendPost(
        "application-catalogue-relocate-source",
        url(`/internal${entryPath(id)}/relocate`),
        payload,
        sourceOptions(),
      );
      return ownerData(response.text, relocateApplicationSourceResultSchema);
    },
    async prepareSourcePublication(
      id: string,
      values: unknown,
      create: boolean,
      draftOwnership?: { draftOwnerUserId?: string; draftCoauthorIds?: string[] },
    ) {
      const parsed = (create ? applicationCatalogueCreateSchema : registerApplicationPanelUsesRequestSchema).parse(values);
      const registration = create && draftOwnership
        ? {
            ...parsed,
            ...(draftOwnership.draftOwnerUserId !== undefined && { draftOwnerUserId: draftOwnership.draftOwnerUserId }),
            ...(draftOwnership.draftCoauthorIds !== undefined && { draftCoauthorIds: draftOwnership.draftCoauthorIds }),
          }
        : parsed;
      const response = await backendPost("application-catalogue-prepare-source", sourcePath(id, create), registration, sourceOptions());
      const { references } = ownerData(response.text, z.object({ references: z.record(z.unknown()) }));
      return { registration, references, create };
    },
    async publishPanelUses(id: string, prepared: { registration: unknown; references: unknown; create: boolean },
      candidates: z.infer<typeof initialEntryCandidatesSchema>,
    ) {
      const { registration, references, create } = prepared;
      const response = await backendPut("application-catalogue-publish-source", sourcePath(id, create),
        { registration, validation: { references, candidates } }, sourceOptions());
      return ownerData(response.text, publishedPanelUsesSchema);
    },
    async publishSource(
      id: string,
      prepared: { registration: unknown; references: unknown; create: boolean },
      candidates: z.infer<typeof initialEntryCandidatesSchema>,
      products?: readonly ProductStorageBatchUpsertItem[],
      declaredOwnedTargets?: readonly { kind: "PANEL" | "PROJECTION"; id: string }[],
    ) {
      const { registration, references, create } = prepared;
      const body = {
        registration,
        validation: { references, candidates },
        ...(products !== undefined && { products }),
        ...(declaredOwnedTargets !== undefined && { declaredOwnedTargets }),
      };
      const response = await backendPut("application-catalogue-publish-source", sourcePath(id, create),
        body, sourceOptions());
      return ownerData(response.text, z.object({ openingAccess: initialEntryOpeningResultSchema })).openingAccess;
    },
    async remove(id: string) {
      await backendDelete("application-catalogue-delete", url(entryPath(id)), options());
    },
  };
}

/** The default agents an entry may name: the agent owner's list for this domain, in the reader's language. */
async function defaultAgentChoices(domainId: string, locale?: string): Promise<PanelFormOption[]> {
  return (await listDefaultAgentOptions(domainId, locale))
    .map(({ value, label }) => ({ value, label, description: null, disabled: false, disabledReason: null }));
}

/** The application owner declares each entry's default agent as a select without options; its options are the agent owner's. */
async function withDefaultAgentChoices(description: PanelFormDescription, choices: () => Promise<PanelFormOption[]>) {
  const isAgent = (field: PanelFormField) => field.path === "/defaultAgent" && field.control.kind === "select";
  const topAgent = description.fields.find(isAgent);
  if (topAgent) {
    const options = await choices();
    return {
      ...description,
      fields: description.fields.map((field): PanelFormField =>
        isAgent(field) && field.control.kind === "select" ? { ...field, control: { ...field.control, options } } : field),
    };
  }
  const entries = description.fields.find(field => field.path === "/panelUses");
  if (entries?.control.kind !== "object-array") return description;
  const control = entries.control;
  if (!control.itemFields.some(isAgent)) return description;
  const options = await choices();
  const itemFields = control.itemFields.map((field): PanelFormField =>
    isAgent(field) && field.control.kind === "select" ? { ...field, control: { ...field.control, options } } : field);
  return { ...description, fields: description.fields.map(field => field === entries ? { ...entries, control: { ...control, itemFields } } : field) };
}

type CatalogueFormRead = {
  input: ApplicationCatalogueFormRequest;
  mergeCurrentValues: boolean;
  draftId?: string;
};

function prepareCatalogueDraftForm(
  { values, changedField = null }: FormParams,
  source: Extract<ApplicationCatalogueFormRequest["target"], { kind: "object" }>,
): CatalogueFormRead {
  const { id, ...formValues } = values ?? {};
  const draftId = applicationDraftIdSchema.optional().parse(id);
  return {
    input: {
      section: "create",
      target: source,
      ...(values !== undefined && { values: formValues }),
      changedField,
    },
    mergeCurrentValues: false,
    draftId,
  };
}

function prepareCatalogueEditForm(
  primaryKey: string, { section, entryId, values, changedField = null }: EditFormParams,
): CatalogueFormRead {
  const target = { kind: "object", objectType: APPLICATION, primaryKey } as const;
  if (section === "create" || (section === "entry" && entryId === "__copy__")) {
    return prepareCatalogueDraftForm({ values, changedField }, target);
  }
  const schema = section === "identity"
    ? applicationIdentityUpdateSchema
    : section === "entry"
      ? applicationPanelUseSchema
      : applicationEntriesUpdateSchema;
  return {
    input: { section, target, ...(entryId !== undefined && { entryId }), ...(values !== undefined && { values }), changedField },
    mergeCurrentValues: values !== undefined && !schema.safeParse(values).success,
  };
}

function presentCatalogueForm(
  form: PanelFormDescription, { input, draftId }: CatalogueFormRead, domainId: string, locale?: string,
) {
  if (input.section === "create") {
    const allocatedId = createPath.exec(form.save.path)?.[1];
    if (!allocatedId || (draftId !== undefined && draftId !== allocatedId))
      throw new HttpError(502, "The application owner returned an invalid draft save path", "APPLICATION_DRAFT_INVALID");
    form = { ...form, values: { ...form.values, id: allocatedId } };
  }
  return withDefaultAgentChoices(form, () => defaultAgentChoices(domainId, locale));
}

function applicationFormRead(
  read: CatalogueFormRead, domainId: string, locale?: string,
) {
  return {
    call: {
      type: APPLICATION, name: "form",
      parameters: runtimeJsonObjectSchema.parse({
        ...applicationCatalogueFormRequestSchema.parse(read.input), mergeCurrentValues: read.mergeCurrentValues,
      }),
    },
    present: (payload: unknown) => presentCatalogueForm(panelFormDescriptionSchema.parse(payload), read, domainId, locale),
  };
}

const applicationRegisteredPanelVisibility = [{ kind: "PANEL", verbs: ["VIEW"] }] as const;

function applicationRegisteredLocalRead(
  visibility: readonly PanelReadVisibility[],
  read: (
    domainId: string, locale: string | undefined, facts: unknown,
    view: DefinitionVisibilityRange, use?: DefinitionVisibilityRange, projectionUse?: DefinitionVisibilityRange,
  ) => unknown | Promise<unknown>,
): RegisteredLocalDataRead {
  return {
    visibility,
    readJavaFacts: true,
    read(owner, ranges, facts, credentials) {
      const { USE, VIEW } = ranges!.PANEL;
      return read(owner.domainId, credentials.locale, facts, VIEW, USE, ranges!.PROJECTION?.USE);
    },
  };
}

export const applicationCatalogueDataReadRegistrations: RegisteredDataReadRegistration[] = [
  defaultReadRegistration(APPLICATION, "entries"),
  defaultReadRegistration(APPLICATION_PANEL_USE, "visible"),
  ownerReadRegistration(APPLICATION, "form", ({ selection, params, owner, credentials }) =>
    applicationFormRead(prepareCatalogueEditForm(selection.primaryKey!, {
      ...formParams(params),
      section: panelReadParameterSchemas.applicationFormSection.parse(params.section),
      entryId: panelReadParameterSchemas.applicationEntryId.optional().parse(params.entryId),
    }), owner.domainId, credentials.locale)),
  {
    typeId: APPLICATION, method: "query",
    plan: context => ({
      reads: [{ call: { type: APPLICATION, name: "query", parameters: applicationCatalogueQueryParameters(context.params) } }],
      present: results => renderReadPayload(readyPayload(results[0]).payload,
        value => createApplicationPanelReadPresenter(context.credentials.locale).query(value)),
    }),
  },
  localReadRegistration(APPLICATION, "record", applicationRegisteredLocalRead(applicationRegisteredPanelVisibility,
    (domainId, locale, facts, view) => presentRegisteredApplicationRecord(domainId, locale, facts, view))),
  localReadRegistration(APPLICATION, "entryRows", applicationRegisteredLocalRead(applicationRegisteredPanelVisibility,
    (domainId, locale, facts, view) => presentRegisteredApplicationEntryRows(domainId, locale, facts, view))),
  localReadRegistration(APPLICATION, "usedPanels", applicationRegisteredLocalRead(applicationRegisteredPanelVisibility,
    (domainId, locale, facts, view) => presentRegisteredApplicationUsedPanels(domainId, locale, facts, view))),
  localReadRegistration(APPLICATION, "referenceGraph", applicationRegisteredLocalRead(
    [{ kind: "PANEL", verbs: ["USE", "VIEW"] }, { kind: "PROJECTION", verbs: ["USE"] }],
    (domainId, locale, facts, view, use, projectionUse) =>
      presentRegisteredApplicationReferenceGraph(domainId, locale, facts, view, use!, projectionUse!),
  )),
];
