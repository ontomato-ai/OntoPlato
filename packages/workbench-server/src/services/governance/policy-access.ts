import { z } from "zod";
import type { RuntimeJsonObject, RuntimeJsonValue } from "@ontomato/contracts/agent-runtime-values";
import { entryDependencySchema, entryRootsSchema, initialEntryCandidatesSchema, type InitialEntryRoot } from "@ontomato/contracts/entry-dependencies";
import { panelRecordSchema, type PanelRecord, type PanelRecordFieldValue } from "@ontomato/contracts/panel-projection";
import type { PolicyObjectCatalog } from "@ontomato/contracts/policy-configuration";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import { tForLocale } from "../../i18n";
import { config } from "../../config/application";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { backendPost } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import { productDefinitionOwnerHeaders } from "../product-governance/service-authentication";
import { readCandidateEntryDependencies, readRegisteredEntryDependencies } from "../product-panels/entry-dependencies";
import { assistantName } from "../assistant/labels";
import { presetAgentDefinitions } from "../assistant/preset-definitions";
import { readPolicyWorkbenchObjects, type PolicyWorkbenchCatalog } from "./policy-catalog";

const id = z.string().min(1);
const scope = entryDependencySchema.shape.scope.unwrap();
const itemKeySchema = z.object({ kind: id, id: z.string(), verb: id });
const policyGrantSchema = itemKeySchema.extend({ policyId: id, scope: scope.nullable() });
const publishedActionSchema = z.object({
  id, name: z.string(), targetClass: z.string().nullish(), targetKeyField: z.string().nullish(),
});
const workflowStepSchema = z.object({
  actionId: id, workflowId: id, workflowName: z.string(), version: z.number().int(),
  stepNo: z.number().int(), stepName: z.string().nullish(),
});
const entryRootsResultSchema = z.object({
  policyId: id.nullish(),
  entries: z.array(entryRootsSchema.extend({
    entryId: id, appId: id, appLabel: z.string(), useId: id, label: z.string(), entryEntitlement: z.boolean(),
  })),
  existingGrants: z.array(policyGrantSchema),
  targetPolicyRoleIds: z.array(id),
  grantRestrictions: z.record(id, z.string()),
  publishedActions: z.array(publishedActionSchema),
  workflowStepActions: z.array(workflowStepSchema),
  canManage: z.boolean(),
  manageRefusal: z.string().nullish(),
  grantsByPolicy: z.record(id, z.array(policyGrantSchema)),
  restrictionsByPolicy: z.record(id, z.record(id, z.string())),
  objectNames: z.record(id, z.record(id, z.string())).optional(),
  scopes: z.array(z.object({ id, label: z.string() })).optional(),
});

const inspectedItemSchema = itemKeySchema.extend({
  kindLabel: z.string().nullish(),
  levelLabel: z.string().nullish(),
  allowed: z.boolean(),
  code: z.string().nullish(),
  reason: z.string().nullish(),
  sources: z.array(z.object({
    type: z.enum(["policy", "ownership", "distribution", "workflow_step"]),
    policyId: id.nullish(),
    roleIds: z.array(id).optional(),
    ownerId: id.nullish(),
    rule: z.string().nullish(),
    scope: scope.nullish(),
    workflowId: id.nullish(),
    workflowName: z.string().nullish(),
    version: z.number().int().nullish(),
    stepNo: z.number().int().nullish(),
    label: z.string().nullish(),
    wildcardKey: z.string().nullish(),
  })),
  effectiveScopes: z.array(scope).optional(),
  effectiveScopeLabels: z.array(z.string()).optional(),
  targetDecisions: z.array(z.object({
    actionId: id.nullish(), className: id, objectId: id, allowed: z.boolean(),
    code: z.string().nullish(), reason: z.string().nullish(),
  })).optional(),
});
const inspectResultSchema = z.object({
  subjectId: id,
  entryId: id,
  targetPolicyId: id.nullish(),
  targetPolicyRoleIds: z.array(id),
  subjectRoleIds: z.array(id),
  entry: inspectedItemSchema,
  items: z.array(inspectedItemSchema),
});

export const graphPolicyGrantSchema = z.object({
  policyId: id, targetKind: id, targetKey: z.string(), verb: id, scope: scope.nullish(),
  levelLabel: z.string().min(1), scopeLabel: z.string().nullish(),
});
const graphFactsSchema = z.object({
  rolePolicies: z.array(z.object({ roleId: id, policyId: id, kind: z.enum(["MANAGEMENT", "OBJECT"]) })),
  domainPolicyId: id,
  policyNames: z.record(z.string(), z.string()).optional(),
  roleNames: z.record(z.string(), z.string()).optional(),
  kindLabels: z.record(z.string(), z.string()).optional(),
  verbLabels: z.record(z.string(), z.string()).optional(),
  scopeLabels: z.record(z.string(), z.string()).optional(),
  domainSharedByKind: z.record(z.string(), z.array(z.string())).optional(),
  domainWideLabel: z.string().optional(),
  entries: z.array(z.object({ id, applicationId: id, names: z.record(z.string()), pageKey: id })),
  policyGrants: z.array(graphPolicyGrantSchema),
});
export type AuthorizationGraphFacts = z.infer<typeof graphFactsSchema>;
export const productGraphAuthorizationFactsSchema = z.object({
  rolePolicies: z.array(z.object({ roleId: id, policyId: id, kind: z.enum(["MANAGEMENT", "OBJECT"]) })),
  domainPolicyId: id.optional(),
  policyNames: z.record(z.string(), z.string()).optional(),
  roleNames: z.record(z.string(), z.string()).optional(),
  domainSharedByKind: z.record(z.string(), z.array(z.string())).optional(),
  domainWideLabel: z.string().optional(),
  entries: z.array(z.object({ id, applicationId: id, names: z.record(z.string()), pageKey: id })),
  policyGrants: z.array(graphPolicyGrantSchema),
});
export type ProductGraphAuthorizationFacts = z.infer<typeof productGraphAuthorizationFactsSchema>;

const grantEntriesResultSchema = z.object({
  policyId: id,
  grantedEntryCount: z.number().int().nonnegative(),
  grantedObjectCount: z.number().int().nonnegative(),
});

export const fillEntryGapsInputSchema = z.object({
  entryId: id,
  objects: z.array(z.object({
    kind: id,
    id: z.string(),
    verb: id,
    scope: scope.nullish(),
  })).optional(),
});

async function policyPost<T>(viewer: AssistantCredentials, endpoint: string, body: unknown, schema: z.ZodType<T>): Promise<T> {
  const response = await backendPost(
    `policy-authorization-${endpoint}`, `${config.dataQuery.baseUrl}/authorization/policies/${endpoint}`,
    body, { headers: productDefinitionOwnerHeaders(viewer), retries: 1 },
  );
  return schema.parse(JSON.parse(response.text));
}

export function readAuthorizationGraphFacts(viewer: AssistantCredentials): Promise<AuthorizationGraphFacts> {
  return policyPost(viewer, "graph-facts", {}, graphFactsSchema);
}

type ItemKey = z.infer<typeof itemKeySchema> & { missingTarget?: boolean; presetKind?: string };
type PolicyGrant = z.infer<typeof policyGrantSchema>;
type EntryRootsResult = z.infer<typeof entryRootsResultSchema>;
type WorkbenchObjects = Awaited<ReturnType<typeof readPolicyWorkbenchObjects>>;
interface InspectionInput {
  subjectId: string;
  entryId: string;
  actionTargets?: { actionId: string; className: string; objectId: string; fields?: RuntimeJsonObject }[];
}

const objectDetailPrefix = "object-detail:";
const itemKey = ({ kind, id, verb }: ItemKey) => JSON.stringify([kind, id, verb]);
const executeAction = ({ kind, verb }: ItemKey) => kind === "ACTION" && verb === "EXECUTE";
const defaultActionGrantScope = { kind: "all" } as const;

export const WILDCARD_ALL = "*";

export function appIdOfEntryWildcard(key: string): string | null {
  const slash = key.indexOf("/");
  return slash > 0 && slash === key.length - 2 && key.endsWith("/*") && key.indexOf("*") === slash + 1
    ? key.slice(0, slash)
    : null;
}

export function isWildcardGrantKey(kind: string, key: string): boolean {
  return key === WILDCARD_ALL || (kind === "ENTRY" && appIdOfEntryWildcard(key) !== null);
}

export function isVirtualObjectDetailEntry(entryId: string): boolean {
  return entryId.startsWith(objectDetailPrefix);
}

export function entryKeyMatchesGrant(entryId: string, grantKey: string): boolean {
  if (grantKey === entryId) return true;
  if (isVirtualObjectDetailEntry(entryId)) return false;
  if (grantKey === WILDCARD_ALL) return true;
  const appId = appIdOfEntryWildcard(grantKey);
  if (!appId) return false;
  const slash = entryId.indexOf("/");
  return slash > 0 && entryId.slice(0, slash) === appId;
}

function grantMatchesTarget(
  kind: string,
  targetId: string,
  requiredVerb: string | null,
  grant: Pick<PolicyGrant, "kind" | "id" | "verb" | "scope">,
): boolean {
  if (grant.kind !== kind) return false;
  if (kind === "ENTRY") return entryKeyMatchesGrant(targetId, grant.id);
  if (grant.id === targetId) return true;
  if (grant.id !== WILDCARD_ALL) return false;
  if (kind === "ACTION" && grant.verb === "EXECUTE" && grant.scope?.kind !== "all") return false;
  if (requiredVerb === "EDIT" && grant.verb === "EDIT" && isBuiltinProductId(targetId)) return false;
  return true;
}

export const entryDependenciesSchema = z.array(z.object({
  entryKey: z.string(),
  dependencies: z.array(entryDependencySchema),
}));
export type EntryDependencies = z.infer<typeof entryDependenciesSchema>;

function entryDependencyItems(entries: EntryDependencies) {
  const direct = new Map<string, ItemKey>();
  const entryObjects = new Map<string, Map<string, ItemKey>>();
  for (const { entryKey, dependencies } of entries) {
    const objects = new Map<string, ItemKey>();
    entryObjects.set(entryKey, objects);
    for (const dep of dependencies) {
      const item: ItemKey = {
        kind: dep.objectType, id: dep.objectKey, verb: dep.verb,
        ...(dep.missingTarget && { missingTarget: true, presetKind: dep.presetKind }),
      };
      const key = itemKey(item);
      direct.set(key, item);
      objects.set(key, item);
    }
  }
  return { direct, entryObjects };
}

function buildEntryContext(roots: EntryRootsResult, dependencies: EntryDependencies, entryIds: string[], locale?: string) {
  const selected = new Set(entryIds);
  const entries = roots.entries.filter(entry => !selected.size || selected.has(entry.entryId));
  for (const { entryKey } of dependencies) {
    if (!entryKey.startsWith(objectDetailPrefix)) continue;
    const className = entryKey.slice(objectDetailPrefix.length);
    entries.push({
      entryId: entryKey, appId: "object-detail", appLabel: tForLocale(locale, "panels.productCatalog.panel.usageClass"), useId: className, label: className,
      panelIds: [], agentIds: [], entryEntitlement: false,
    });
  }
  const { direct, entryObjects } = entryDependencyItems(dependencies);
  return { ...roots, entries, items: direct, direct, entryObjects, locale };
}

async function loadEntryContext(viewer: AssistantCredentials, domainId: string, policyId: string | undefined, entryIds: string[], policyIds?: string[]) {
  const roots = await policyPost(viewer, "entry-roots", { policyId, policyIds, entryIds }, entryRootsResultSchema);
  return entryContext(domainId, roots, entryIds, viewer.locale);
}

async function entryContext(domainId: string, roots: EntryRootsResult, entryIds: string[], locale?: string) {
  const dependencies = await readRegisteredEntryDependencies(domainId, entryIds);
  return buildEntryContext(roots, dependencies, entryIds, locale);
}

type LabelLookup = (kind: string, id: string) => string;

function labelFor(
  catalog: PolicyWorkbenchCatalog,
  actions: EntryRootsResult["publishedActions"] = [],
  objectNames: EntryRootsResult["objectNames"] = {},
): LabelLookup {
  const byId = (options: { id: string; label: string }[]) => new Map(options.map(option => [option.id, option.label]));
  const labels: Partial<Record<string, Map<string, string>>> = {
    PANEL: byId(catalog.panels),
    PROJECTION: byId(catalog.projections),
    COMPONENT: byId(catalog.components),
    AGENT: byId(catalog.agents),
    ACTION: byId(actions.map(({ id, name }) => ({ id, label: name }))),
  };
  for (const [kind, names] of Object.entries(objectNames ?? {})) {
    if (!labels[kind]) labels[kind] = new Map(Object.entries(names));
  }
  return (kind: string, id: string) => labels[kind]?.get(id) ?? id;
}

function labelForObjectCatalog(
  objectCatalog: PolicyObjectCatalog,
  actions: EntryRootsResult["publishedActions"] = [],
  objectNames: EntryRootsResult["objectNames"] = {},
): LabelLookup {
  const labels = new Map<string, Map<string, string>>();
  for (const item of objectCatalog) {
    let map = labels.get(item.kind);
    if (!map) {
      map = new Map();
      labels.set(item.kind, map);
    }
    map.set(item.id, item.label);
  }
  for (const action of actions) {
    let map = labels.get("ACTION");
    if (!map) {
      map = new Map();
      labels.set("ACTION", map);
    }
    if (!map.has(action.id)) map.set(action.id, action.name);
  }
  for (const [kind, names] of Object.entries(objectNames ?? {})) {
    let map = labels.get(kind);
    if (!map) {
      map = new Map();
      labels.set(kind, map);
    }
    for (const [objectId, name] of Object.entries(names)) {
      if (!map.has(objectId)) map.set(objectId, name);
    }
  }
  return (kind: string, id: string) => labels.get(kind)?.get(id) ?? id;
}

function satisfiesRequiredVerb(kind: string, requiredVerb: string, grantedVerb: string): boolean {
  if (grantedVerb === requiredVerb) return true;
  if (kind === "ACTION") return false;
  if (requiredVerb === "USE") return grantedVerb === "VIEW" || grantedVerb === "EDIT";
  if (requiredVerb === "VIEW") return grantedVerb === "EDIT";
  return false;
}

function matchingExistingGrants(existingGrants: readonly PolicyGrant[], item: ItemKey): PolicyGrant[] {
  return existingGrants.filter(grant =>
    grantMatchesTarget(item.kind, item.id, item.verb, grant)
    && satisfiesRequiredVerb(item.kind, item.verb, grant.verb),
  );
}

export interface PolicyEntryAccessObject {
  kind: string;
  id: string;
  verb: string;
  label: string;
  alreadyGranted: boolean;
  grantedTier: "USE" | "VIEW" | "EDIT" | "EXECUTE" | null;
  grantable: boolean;
  missing: boolean;
  restriction?: string;
  missingTarget?: boolean;
  existingScopes?: z.infer<typeof scope>[];
  requiresScope?: boolean;
  defaultScope?: typeof defaultActionGrantScope;
  targetClass?: string | null;
  targetKeyField?: string | null;
}

export interface PolicyEntryAccessItem {
  entryId: string;
  appId: string;
  appLabel: string;
  useId: string;
  label: string;
  granted: boolean;
  usedCount: number;
  missingCount: number;
  objects: PolicyEntryAccessObject[];
  missingObjects: PolicyEntryAccessObject[];
}

export interface PolicyEntryAccess {
  policyId: string | null;
  canManage: boolean;
  manageRefusal: string | null;
  targetPolicyRoleIds: string[];
  entries: PolicyEntryAccessItem[];
}

export interface PolicyEntryGapSummary {
  entryId: string;
  entryLabel: string;
  usedCount: number;
  missingCount: number;
  missingLabels: string[];
}

function computePolicyEntryAccess(
  context: ReturnType<typeof buildEntryContext>,
  label: LabelLookup,
  policyId: string | null,
  existingGrants: readonly PolicyGrant[],
  grantRestrictions: Readonly<Record<string, string>>,
  canManage: boolean,
  manageRefusal: string | null,
): PolicyEntryAccess {
  const actions = new Map(context.publishedActions.map(action => [action.id, action]));
  const entryGrantKeys = existingGrants
    .filter(grant => grant.kind === "ENTRY" && grant.verb === "ENTER")
    .map(grant => grant.id);
  const isEntryGranted = (entryId: string) => entryGrantKeys.some(key => entryKeyMatchesGrant(entryId, key));

  const entries: PolicyEntryAccessItem[] = context.entries.map(entry => {
    const direct = context.entryObjects.get(entry.entryId) ?? new Map<string, ItemKey>();
    const entryObjects: PolicyEntryAccessObject[] = [...direct.values()].map(item => {
      const existing = item.missingTarget ? [] : matchingExistingGrants(existingGrants, item);
      const alreadyGranted = existing.length > 0;
      const tiers = ["EDIT", "VIEW", "USE", "EXECUTE"] as const;
      const grantedTier = item.missingTarget ? null : tiers.find(verb => existingGrants.some(grant =>
        grantMatchesTarget(item.kind, item.id, verb, grant)
          && grant.verb === verb
          && (item.kind !== "ACTION" || verb === "EXECUTE"),
      )) ?? null;
      const restriction = grantRestrictions[item.verb];
      const grantable = !item.missingTarget && !restriction;
      const missing = !alreadyGranted && (grantable || Boolean(item.missingTarget));
      const action = executeAction(item) ? actions.get(item.id) : undefined;
      const missingPreset = item.missingTarget && Object.values(presetAgentDefinitions).find(agent => agent.kind === item.presetKind);
      return {
        ...item,
        label: missingPreset ? assistantName(missingPreset, context.locale) : label(item.kind, item.id),
        alreadyGranted,
        grantedTier,
        grantable,
        missing,
        ...(restriction ? { restriction } : {}),
        ...(executeAction(item) ? { existingScopes: existing.flatMap(grant => grant.scope ? [grant.scope] : []) } : {}),
        ...(grantable && executeAction(item) ? {
          requiresScope: true,
          defaultScope: defaultActionGrantScope,
          targetClass: action?.targetClass ?? null,
          targetKeyField: action?.targetKeyField ?? null,
        } : {}),
      };
    });
    const usedCount = entryObjects.length;
    const missingObjects = entryObjects.filter(obj => obj.missing);
    return {
      entryId: entry.entryId,
      appId: entry.appId,
      appLabel: entry.appLabel,
      useId: entry.useId,
      label: entry.label,
      granted: isEntryGranted(entry.entryId),
      usedCount,
      missingCount: missingObjects.length,
      objects: entryObjects,
      missingObjects,
    };
  });

  return {
    policyId,
    canManage,
    manageRefusal,
    targetPolicyRoleIds: context.targetPolicyRoleIds,
    entries,
  };
}

export async function readInitialEntryCandidates(domainId: string, entries: InitialEntryRoot[], locale?: string) {
  const { entryObjects } = entryDependencyItems(await readCandidateEntryDependencies(domainId, entries));
  const objects = await readPolicyWorkbenchObjects(domainId, locale, true);
  const label = labelFor(objects.catalog);
  return initialEntryCandidatesSchema.parse([...entryObjects].map(([entryId, candidates]) => ({
    entryId,
    objects: [...candidates.values()].filter(item => !item.missingTarget)
      .map(item => ({
        ...item,
        scope: executeAction(item) ? defaultActionGrantScope : null,
        ownerId: objects.ownerIds[item.kind as keyof WorkbenchObjects["ownerIds"]]?.get(item.id) ?? null,
        label: label(item.kind, item.id),
      })),
  })));
}

function policyRecord(id: string, fields: Record<string, RuntimeJsonValue | undefined>): PanelRecord {
  const recordFields: Record<string, PanelRecordFieldValue> = {};
  for (const [key, value] of Object.entries(fields)) {
    if (value == null) continue;
    recordFields[key] = typeof value === "object" ? { kind: "json", value } : value;
  }
  return panelRecordSchema.parse({ primaryKey: id, label: id, fields: recordFields });
}

function objectUsageKey(kind: string, objectId: string) {
  return JSON.stringify([kind, objectId]);
}

function grantedEntryGrantKeys(context: EntryRootsResult) {
  return context.existingGrants
    .filter(grant => grant.kind === "ENTRY" && grant.verb === "ENTER")
    .map(grant => grant.id);
}

function entryUsageByObject(context: Awaited<ReturnType<typeof entryContext>>) {
  const grantedKeys = grantedEntryGrantKeys(context);
  const usage = new Map<string, Array<{ id: string; label: string }>>();
  for (const [entryId, objects] of context.entryObjects) {
    if (!grantedKeys.some(key => entryKeyMatchesGrant(entryId, key))) continue;
    const label = context.entries.find(entry => entry.entryId === entryId)!.label;
    for (const item of objects.values()) {
      const key = objectUsageKey(item.kind, item.id);
      const entries = usage.get(key) ?? [];
      if (!entries.some(entry => entry.id === entryId)) entries.push({ id: entryId, label });
      usage.set(key, entries);
    }
  }
  return usage;
}

/** For a single object across the given policies, returns which granted entries in each policy bring this object. */
export async function loadObjectEntriesByPolicy(
  viewer: AssistantCredentials,
  domainId: string,
  kind: string,
  objectId: string,
  policyIds: readonly string[],
): Promise<Map<string, Array<{ id: string; label: string }>>> {
  const result = new Map<string, Array<{ id: string; label: string }>>();
  if (policyIds.length === 0) return result;
  const roots = await policyPost(viewer, "entry-roots", { entryIds: [] }, entryRootsResultSchema);
  const context = await entryContext(domainId, roots, [], viewer.locale);
  const targetKey = objectUsageKey(kind, objectId);
  const entriesUsingObject = new Map<string, string>();
  for (const [entryId, objects] of context.entryObjects) {
    for (const item of objects.values()) {
      if (objectUsageKey(item.kind, item.id) === targetKey) {
        const entry = context.entries.find(e => e.entryId === entryId);
        if (entry) entriesUsingObject.set(entryId, entry.label);
        break;
      }
    }
  }
  if (entriesUsingObject.size === 0) return result;
  const facts = await readAuthorizationGraphFacts(viewer);
  const allowedPolicies = new Set(policyIds);
  for (const grant of facts.policyGrants) {
    if (grant.targetKind !== "ENTRY" || grant.verb !== "ENTER" || !allowedPolicies.has(grant.policyId)) continue;
    for (const [entryId, label] of entriesUsingObject) {
      if (!entryKeyMatchesGrant(entryId, grant.targetKey)) continue;
      const list = result.get(grant.policyId) ?? [];
      if (!list.some(entry => entry.id === entryId)) list.push({ id: entryId, label });
      result.set(grant.policyId, list);
    }
  }
  return result;
}

/** Computes entry-to-object usage and PolicyEntryAccess from one Java repeatable-read form snapshot. */
export function policyFormEntryFacts(
  roots: unknown,
  dependencies: EntryDependencies,
  objectCatalog: PolicyObjectCatalog,
  locale?: string,
) {
  const parsed = entryRootsResultSchema.parse(roots);
  const context = buildEntryContext(parsed, dependencies, [], locale);
  const usage = entryUsageByObject(context);
  const seen = new Set<string>();
  const entryUsage = [];
  for (const grant of context.existingGrants) {
    if (grant.kind === "ENTRY" || isWildcardGrantKey(grant.kind, grant.id)) continue;
    const key = objectUsageKey(grant.kind, grant.id);
    if (seen.has(key)) continue;
    seen.add(key);
    entryUsage.push({ kind: grant.kind, id: grant.id, entries: usage.get(key) ?? [] });
  }
  const entryAccess = computePolicyEntryAccess(
    context,
    labelForObjectCatalog(objectCatalog, parsed.publishedActions, parsed.objectNames),
    parsed.policyId ?? null,
    parsed.existingGrants,
    parsed.grantRestrictions,
    parsed.canManage,
    parsed.manageRefusal ?? null,
  );
  return { entryUsage, entryAccess };
}

/** Batch live entry gap summaries across multiple object policies, for the policy list page. */
export async function readPolicyListEntryGaps(
  viewer: AssistantCredentials, domainId: string, policyIds: readonly string[],
): Promise<Map<string, PolicyEntryGapSummary[]>> {
  const result = new Map<string, PolicyEntryGapSummary[]>();
  if (!policyIds.length) return result;
  const [context, objects] = await Promise.all([
    loadEntryContext(viewer, domainId, undefined, [], [...policyIds]),
    readPolicyWorkbenchObjects(domainId, viewer.locale, true),
  ]);
  const label = labelFor(objects.catalog, context.publishedActions, context.objectNames);
  for (const policyId of policyIds) {
    if (!Object.hasOwn(context.grantsByPolicy, policyId)) {
      throw new HttpError(502, `Missing policy grants for '${policyId}' from entry-roots owner.`, "OWNER_RESPONSE_INVALID");
    }
    const access = computePolicyEntryAccess(
      context, label, policyId,
      context.grantsByPolicy[policyId]!,
      context.restrictionsByPolicy[policyId] ?? {},
      context.canManage,
      context.manageRefusal ?? null,
    );
    const gaps: PolicyEntryGapSummary[] = access.entries
      .filter(entry => entry.granted && entry.missingCount > 0)
      .map(entry => ({
        entryId: entry.entryId,
        entryLabel: entry.label,
        usedCount: entry.usedCount,
        missingCount: entry.missingCount,
        missingLabels: entry.missingObjects.map(obj => obj.label),
      }));
    result.set(policyId, gaps);
  }
  return result;
}

/** Re-verifies current dependencies, restrictions, and missing grants for one entry on one policy and writes them immediately. */
export async function fillPolicyEntryGaps(
  viewer: AssistantCredentials, domainId: string, policyId: string, rawInput: unknown,
): Promise<{ policyId: string; entryId: string; grantedObjectCount: number }> {
  const input = fillEntryGapsInputSchema.parse(rawInput);
  const [context, objects] = await Promise.all([
    loadEntryContext(viewer, domainId, policyId, [input.entryId]),
    readPolicyWorkbenchObjects(domainId, viewer.locale, true),
  ]);
  const access = computePolicyEntryAccess(
    context, labelFor(objects.catalog, context.publishedActions, context.objectNames),
    policyId, context.existingGrants, context.grantRestrictions,
    context.canManage, context.manageRefusal ?? null,
  );
  if (!access.canManage) {
    throw new HttpError(403, access.manageRefusal || "Permission policy management permission is required.", "FORBIDDEN");
  }
  const entry = access.entries.find(item => item.entryId === input.entryId);
  if (!entry || !entry.granted) {
    throw new HttpError(400, `Entry '${input.entryId}' is not granted on this policy.`, "ENTRY_NOT_GRANTED");
  }
  const missingByKey = new Map(entry.missingObjects.filter(item => item.grantable).map(item => [itemKey(item), item]));
  const acceptedObjects: Array<{ kind: string; id: string; verb: string; scope?: z.infer<typeof scope> }> = [];
  if (input.objects !== undefined) {
    if (input.objects.length === 0) {
      return { policyId, entryId: input.entryId, grantedObjectCount: 0 };
    }
    for (const requested of input.objects) {
      const candidate = missingByKey.get(itemKey(requested));
      if (!candidate) {
        throw new HttpError(
          400,
          `Object ${requested.kind}:${requested.id}:${requested.verb} is not a current missing grant for entry '${input.entryId}'.`,
          "ENTRY_GAP_OBJECT_INVALID",
        );
      }
      acceptedObjects.push({
        kind: candidate.kind,
        id: candidate.id,
        verb: candidate.verb,
        ...(executeAction(candidate) ? { scope: requested.scope ?? defaultActionGrantScope } : {}),
      });
    }
  } else {
    for (const candidate of missingByKey.values()) {
      acceptedObjects.push({
        kind: candidate.kind,
        id: candidate.id,
        verb: candidate.verb,
        ...(executeAction(candidate) ? { scope: defaultActionGrantScope } : {}),
      });
    }
  }
  if (!acceptedObjects.length) {
    return { policyId, entryId: input.entryId, grantedObjectCount: 0 };
  }
  const written = await policyPost(viewer, "entries:grant", {
    policyId,
    entryIds: [],
    acceptedObjects,
    requireGrantedEntryId: input.entryId,
  }, grantEntriesResultSchema);
  return { policyId: written.policyId, entryId: input.entryId, grantedObjectCount: written.grantedObjectCount };
}

export const entryCompanionChoicesSchema = z.object({
  excluded: z.array(itemKeySchema).optional(),
  actionScopes: z.record(id, scope).optional(),
}).strict();
export type EntryCompanionChoices = z.infer<typeof entryCompanionChoicesSchema>;

export interface PolicyEntryCompanionChanges {
  add: Array<{ kind: string; id: string; verb: string; scope?: z.infer<typeof scope> }>;
  remove: Array<{ kind: string; id: string; verb: string; scope?: z.infer<typeof scope> | null }>;
}

/**
 * Computes authoritative companion object additions and exclusive revocations from the final entry set,
 * current compiled entry dependencies (including boundPanelRoot), saved policy grants, and explicit user choices.
 */
export async function computePolicyEntryCompanionChanges(
  viewer: AssistantCredentials,
  domainId: string,
  policyId: string,
  finalEntryIds: readonly string[],
  rawChoices?: unknown,
): Promise<PolicyEntryCompanionChanges> {
  const choices = rawChoices == null ? {} : entryCompanionChoicesSchema.parse(rawChoices);
  const [context, objects] = await Promise.all([
    loadEntryContext(viewer, domainId, policyId, []),
    readPolicyWorkbenchObjects(domainId, viewer.locale, true),
  ]);
  const access = computePolicyEntryAccess(
    context, labelFor(objects.catalog, context.publishedActions, context.objectNames),
    policyId, context.existingGrants, context.grantRestrictions,
    context.canManage, context.manageRefusal ?? null,
  );
  const savedGrantKeys = context.existingGrants
    .filter(g => g.kind === "ENTRY" && g.verb === "ENTER")
    .map(g => g.id);
  const savedConcrete = new Set(
    access.entries
      .filter(entry => savedGrantKeys.some(key => entryKeyMatchesGrant(entry.entryId, key)))
      .map(entry => entry.entryId),
  );
  const finalConcrete = new Set(
    access.entries
      .filter(entry => finalEntryIds.some(key => entryKeyMatchesGrant(entry.entryId, key)))
      .map(entry => entry.entryId),
  );
  const addedEntries = [...finalConcrete].filter(entryId => !savedConcrete.has(entryId));
  const removedEntries = [...savedConcrete].filter(entryId => !finalConcrete.has(entryId));
  if (!addedEntries.length && !removedEntries.length) {
    return { add: [], remove: [] };
  }

  const accessByEntry = new Map(access.entries.map(entry => [entry.entryId, entry]));
  const excludedKeys = new Set((choices.excluded ?? []).map(itemKey));
  const actionScopes = choices.actionScopes ?? {};

  const addByKey = new Map<string, PolicyEntryCompanionChanges["add"][number]>();
  for (const entryId of addedEntries) {
    const entry = accessByEntry.get(entryId);
    if (!entry) continue;
    for (const obj of entry.objects) {
      if (!obj.grantable || obj.alreadyGranted) continue;
      const key = itemKey(obj);
      if (excludedKeys.has(key) || addByKey.has(key)) continue;
      addByKey.set(key, {
        kind: obj.kind,
        id: obj.id,
        verb: obj.verb,
        ...(executeAction(obj) ? { scope: actionScopes[obj.id] ?? defaultActionGrantScope } : {}),
      });
    }
  }

  const remainingUsedKeys = new Set<string>();
  for (const entryId of finalConcrete) {
    const entry = accessByEntry.get(entryId);
    if (!entry) continue;
    for (const obj of entry.objects) {
      if (obj.grantable) remainingUsedKeys.add(itemKey(obj));
    }
  }

  const removeByGrant = new Map<string, PolicyEntryCompanionChanges["remove"][number]>();
  for (const entryId of removedEntries) {
    const entry = accessByEntry.get(entryId);
    if (!entry) continue;
    for (const obj of entry.objects) {
      if (!obj.grantable) continue;
      const key = itemKey(obj);
      if (remainingUsedKeys.has(key)) continue;
      for (const existing of context.existingGrants) {
        if (isWildcardGrantKey(existing.kind, existing.id)) continue;
        if (existing.kind !== obj.kind || existing.id !== obj.id) continue;
        if (executeAction(obj)) {
          if (existing.verb !== "EXECUTE") continue;
          const grantKey = JSON.stringify([existing.kind, existing.id, existing.verb, existing.scope ?? null]);
          removeByGrant.set(grantKey, {
            kind: existing.kind,
            id: existing.id,
            verb: existing.verb,
            scope: existing.scope ?? null,
          });
        } else if (existing.verb === obj.verb) {
          const grantKey = JSON.stringify([existing.kind, existing.id, existing.verb, null]);
          removeByGrant.set(grantKey, {
            kind: existing.kind,
            id: existing.id,
            verb: existing.verb,
            scope: null,
          });
        }
      }
    }
  }

  return { add: [...addByKey.values()], remove: [...removeByGrant.values()] };
}

function ownerIdFor(item: ItemKey, { ownerIds }: WorkbenchObjects) {
  switch (item.kind) {
    case "PANEL": case "PROJECTION": case "COMPONENT": case "AGENT":
      return ownerIds[item.kind].get(item.id);
  }
}

export async function inspectPolicyAccessPayload(
  viewer: AssistantCredentials, domainId: string, targetPolicyId: string | null | undefined,
  { subjectId, entryId, actionTargets }: InspectionInput,
): Promise<RuntimeJsonObject> {
  const context = await loadEntryContext(viewer, domainId, targetPolicyId ?? undefined, [entryId]);
  const objects = await readPolicyWorkbenchObjects(domainId, viewer.locale, true);
  const result = await policyPost(viewer, "access:inspect", {
    subjectId, entryId, targetPolicyId, optionalActionTargets: actionTargets,
    items: [...context.items.values()].filter(item => !item.missingTarget).map(item => {
      const ownerId = ownerIdFor(item, objects);
      return ownerId ? { ...item, ownerFacts: { ownerId, state: "PUBLISHED" } } : item;
    }),
  }, inspectResultSchema);

  const label = labelFor(objects.catalog, context.publishedActions, context.objectNames);
  const actions = new Map(context.publishedActions.map(action => [action.id, action]));
  const items = result.items.map(item => ({ ...item, label: label(item.kind, item.id) }));
  const missingGrantableItems = items.filter(item =>
    !item.allowed && context.direct.has(itemKey(item))
      && !item.sources.some(source => source.type === "distribution"),
  ).map(({ kind, id, verb, label, kindLabel, levelLabel }) => {
    const action = actions.get(id);
    return {
      kind, id, verb, label,
      ...(kindLabel ? { kindLabel } : {}),
      ...(levelLabel ? { levelLabel } : {}),
      ...(executeAction({ kind, id, verb }) ? {
        requiresScope: true, targetClass: action?.targetClass ?? null, targetKeyField: action?.targetKeyField ?? null,
      } : {}),
    };
  });
  const entry = context.entries.find(entry => entry.entryId === entryId);
  return {
    ...result, targetPolicyId: result.targetPolicyId ?? targetPolicyId ?? null,
    entry: { ...result.entry, ...(entry && { label: entry.label }) },
    items, missingGrantableItems,
  };
}

export async function inspectPolicyAccess(
  viewer: AssistantCredentials, domainId: string, targetPolicyId: string | null | undefined,
  input: InspectionInput,
) {
  return policyRecord(input.entryId, await inspectPolicyAccessPayload(viewer, domainId, targetPolicyId, input));
}

/** Every entry the domain publishes, along with whether this viewer may change permission policies. */
export async function listPolicyEntriesWithAccess(viewer: AssistantCredentials) {
  const roots = await policyPost(viewer, "entry-roots", { entryIds: [] }, entryRootsResultSchema);
  return {
    entries: roots.entries.map(({ entryId, appId, label, entryEntitlement }) => ({ entryId, appId, label, entryEntitlement })),
    canManage: roots.canManage,
    scopes: roots.scopes ?? [],
  };
}
