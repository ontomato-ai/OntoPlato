import { policyConfigurationValuesSchema, policyEntryTreeSchema, type PolicyEntryTree } from "@ontomato/contracts/policy-configuration";
import { isBuiltinProductId } from "@ontomato/contracts/product-record-id";
import { z } from "zod";
import { panelFormDescriptionSchema, panelOptionListSchema, panelRecordQuerySchema, type PanelOptionList } from "@ontomato/contracts/panel-projection";
import type { RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { tForLocale } from "../../i18n";
import { config } from "../../config/application";
import type { AssistantCredentials } from "../../platform/agent-runtime/runtime";
import { backendPost, buildBackendHeaders } from "../../utils/backend-client";
import { HttpError } from "../../utils/errors";
import type { ProductOwner } from "../product-governance/service-authentication";
import { ownerEnvelopeSchema, ownerWriteFailure } from "../product-panels/data-query-operations";
import type { OwnerReadResult } from "../platform-ontology/owners";
import { entryDependenciesSchema, listPolicyEntriesWithAccess, policyFormEntryFacts, readPolicyListEntryGaps } from "./policy-access";

/*
 * The governance owner access that panel operations still need outside the registered reads: policy-form entry usage
 * and the role directory options of a member access check. Each owner answer keeps the viewer's credentials and locale,
 * preserves coded owner refusals, and is validated against the shared panel contract schema.
 */

function governanceReadStatus(code: string): number {
  if (code === "FORBIDDEN" || code.endsWith("_FORBIDDEN") || code.endsWith("_ADMIN_ONLY")) return 403;
  if (code.endsWith("_NOT_FOUND")) return 404;
  if (code.endsWith("_INVALID_KEY") || code.endsWith("_INVALID_TARGET") || code.endsWith("_INVALID_FORM")) return 400;
  return 409;
}

function governanceOwner(viewer: AssistantCredentials) {
  const options = { headers: buildBackendHeaders(viewer.token, undefined, viewer.locale, viewer.apiKey, viewer.headers) };
  const base = config.dataQuery.baseUrl.replace(/\/$/, "");
  return async function owner<T>(name: string, path: string, body: unknown, schema: z.ZodType<T>): Promise<T> {
    const response = await backendPost(name, base + path, body, options);
    const envelope = ownerEnvelopeSchema.parse(JSON.parse(response.text));
    if (!envelope.success) {
      const outcome = ownerWriteFailure(envelope, "GOVERNANCE_READ_FAILED", "The governance owner could not complete the read");
      throw new HttpError(
        outcome.kind === "failure" ? 500 : governanceReadStatus(outcome.code),
        outcome.message,
        outcome.code,
      );
    }
    return schema.parse(envelope.data);
  };
}

const policyFormFacts = z.object({
  form: panelFormDescriptionSchema,
  wildcardObjectGrants: z.unknown().optional(),
  entryRoots: z.unknown().optional(),
  entryDependencies: entryDependenciesSchema.optional(),
}).refine(
  data => (data.entryRoots === undefined) === (data.entryDependencies === undefined),
  "entryRoots and entryDependencies must be returned together from the same snapshot",
);
const grantVocabularySchema = z.array(z.object({
  kinds: z.array(z.object({ kind: z.string(), label: z.string() })),
}));

export async function presentPolicyForm(payload: unknown, locale?: string) {
  const { form, entryRoots, entryDependencies } = policyFormFacts.parse(payload);
  if (entryRoots === undefined || entryDependencies === undefined) return form;
  const { objectCatalog } = policyConfigurationValuesSchema.required({ objectCatalog: true }).parse(form.values);
  const grantVocabulary = grantVocabularySchema.parse(form.values.grantVocabulary);
  const { entryUsage, entryAccess } = policyFormEntryFacts(entryRoots, entryDependencies, objectCatalog, locale);
  const kindLabels = new Map(
    grantVocabulary.flatMap(tab => tab.kinds.map(item => [item.kind, item.label] as const)),
  );
  const catalog = new Map(objectCatalog.map(object => [JSON.stringify([object.kind, object.id]), object]));
  type EntryTreeApplication = Omit<PolicyEntryTree["applications"][number], "entries"> & { entries: unknown[] };
  const applications = new Map<string, EntryTreeApplication>();
  for (const entry of entryAccess.entries) {
    const application = applications.get(entry.appId) ?? { id: entry.appId, label: entry.appLabel, entries: [] };
    applications.set(entry.appId, application);
    application.entries.push({
      id: entry.entryId,
      label: entry.label,
      granted: entry.granted,
      objects: entry.objects.map(object => {
        const row = catalog.get(JSON.stringify([object.kind, object.id]));
        const missing = object.missingTarget && {
          layer: ["PANEL", "PROJECTION", "COMPONENT"].includes(object.kind) ? "PRODUCT" : "CAPABILITY",
          kind: object.kind,
          kindLabel: kindLabels.get(object.kind),
          id: object.id,
          label: object.label,
          builtin: isBuiltinProductId(object.id) || object.id.startsWith("preset:"),
          field: "",
          levels: [],
        };
        const restriction = object.missingTarget
          ? tForLocale(locale, "panels.favorite.objectUnavailable") : object.restriction;
        return {
          ...(missing || row),
          requiredVerb: object.verb,
          grantedTier: object.grantedTier,
          grantable: object.grantable,
          gap: !object.alreadyGranted,
          ...(restriction !== undefined && { restriction }),
          ...(object.existingScopes !== undefined && { existingScopes: object.existingScopes }),
          ...(object.targetClass !== undefined && { targetClass: object.targetClass }),
          ...(object.targetKeyField !== undefined && { targetKeyField: object.targetKeyField }),
        };
      }),

    });
  }
  const entryTree = policyEntryTreeSchema.parse({
    canManage: entryAccess.canManage,
    manageRefusal: entryAccess.manageRefusal,
    applications: [...applications.values()],
  });
  return { ...form, values: { ...form.values, entryUsage, entryTree } };
}

export async function presentPolicyQuery(payload: unknown, viewer: AssistantCredentials, domainId: string) {
  const page = panelRecordQuerySchema.parse(payload);
  const objectPolicyIds = page.rows
    .filter(row => row.fields.postType === ENTRY_AND_OBJECT_POLICY_TYPE)
    .map(row => row.primaryKey);
  if (!objectPolicyIds.length) return page;
  const gapsByPolicy = await readPolicyListEntryGaps(viewer, domainId, objectPolicyIds);
  return {
    ...page,
    rows: page.rows.map(row => {
      const entryGaps = gapsByPolicy.get(row.primaryKey);
      if (!entryGaps) return row;
      const existingSummary = row.fields.permissionSummary;
      const summaryValue = existingSummary && typeof existingSummary === "object" && "kind" in existingSummary && existingSummary.kind === "json"
        && existingSummary.value && typeof existingSummary.value === "object" && !Array.isArray(existingSummary.value)
        ? { ...existingSummary.value, entryGaps }
        : { entryGaps };
      return {
        ...row,
        fields: {
          ...row.fields,
          permissionSummary: { kind: "json" as const, value: summaryValue },
        },
      };
    }),
  };
}

export function createGovernanceReadAdapters(viewer: AssistantCredentials) {
  const owner = governanceOwner(viewer);
  return {
    roles: {
      options(): Promise<PanelOptionList> {
        return owner("governance-roles-options", "/panel/governance/roles/options", {}, panelOptionListSchema);
      },
    },
  };
}

/**
 * Stored policy type of `sys_post.post_type` for entries and the objects an entry brings out, i.e. `PolicyTypes.OBJECT`
 * on the Java side. 1 and 2 keep their released meaning (management operations, business data).
 */
const ENTRY_AND_OBJECT_POLICY_TYPE = 3;

function ownerData<T>(result: OwnerReadResult<T>): T {
  if (!result.ok) throw new HttpError(result.status === "refused" ? 403 : 502, result.reason);
  return result.data;
}

/**
 * What the member access tab needs before it asks about one entry: every entry of the domain, the entry-and-object
 * policies this member's own roles carry (filling a policy the member does not carry would not reach him), the roles and
 * people each of those policies reaches, and whether this viewer may change policies at all. A policy the person arrived
 * with is preselected only when it is one of his own.
 */
export async function readMemberAccessContext(
  owner: ProductOwner, viewer: AssistantCredentials, subjectId: string, inspectingPolicyId?: string,
): Promise<RuntimeJsonObject> {
  // The directory readers sit above the skills registry; load them when a member access check runs, not while a panel
  // is placed.
  const { PlatformOntologyOwnerReaders } = await import("../platform-ontology/owners");
  const readers = new PlatformOntologyOwnerReaders(owner, viewer);
  const [{ entries, canManage, scopes }, subjects, rolePolicies, policies, roleAccess, roleOptions] = await Promise.all([
    listPolicyEntriesWithAccess(viewer),
    readers.subjects().then(ownerData),
    readers.rolePolicies().then(ownerData),
    readers.permissionPolicies().then(ownerData),
    readers.platformAccess().then(ownerData),
    createGovernanceReadAdapters(viewer).roles.options(),
  ]);
  const ownRoleIds = new Set(subjects.find(subject => subject.id === subjectId)?.roleIds ?? []);
  const ownPolicyIds = new Set(rolePolicies.filter(link => ownRoleIds.has(link.roleId)).map(link => link.policyId));
  const roleNameById = new Map(roleAccess.map(access => [access.roleId ?? "", access.roleCode ?? ""]));
  // What the access check reports names its sources by id alone; the detail page shows the same words as the rows above
  // it, so the answer carries the domain's role and policy names.
  const roleLabels: RuntimeJsonObject = {
    // The reserved domain-member role keeps out of the role directory, so the code the platform-access read carries is
    // the only name such a role has — the same word the rows above the check already show.
    ...Object.fromEntries(roleAccess.flatMap(access => (access.roleId && access.roleCode ? [[access.roleId, access.roleCode]] : []))),
    ...Object.fromEntries(roleOptions.options.map(option => [String(option.value), option.label])),
  };
  const policyLabels: RuntimeJsonObject = Object.fromEntries(policies.map(policy => [policy.id, policy.name]));
  const candidates = policies.filter(policy => policy.type === ENTRY_AND_OBJECT_POLICY_TYPE && ownPolicyIds.has(policy.id));
  const fillPolicies: RuntimeJsonObject[] = candidates.map(policy => {
    const roleIds = [...new Set(rolePolicies.filter(link => link.policyId === policy.id).map(link => link.roleId))];
    const policyRoleIds = new Set(roleIds);
    const members = subjects.filter(subject => subject.roleIds.some(roleId => policyRoleIds.has(roleId)));
    return {
      policyId: policy.id,
      label: policy.name,
      roleIds,
      roleNames: roleIds.map(roleId => roleNameById.get(roleId) || roleId),
      memberIds: members.map(member => member.id),
      memberNames: members.map(member => member.displayName || member.loginCode || member.id),
    };
  });
  const preselected = candidates.some(policy => policy.id === inspectingPolicyId);
  return {
    subjectId,
    entries,
    scopes,
    fillPolicies,
    roleLabels,
    policyLabels,
    canManage: candidates.length > 0 && canManage,
    preselectedPolicyId: preselected ? inspectingPolicyId ?? null : null,
  };
}
