import { z } from "zod";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import { entryDependencySchema } from "@ontomato/contracts/entry-dependencies";
import {
  objectCoauthorUpdateInputSchema,
  objectCoauthorUpdateResultSchema,
  objectPermissionChangeInputSchema,
  objectPermissionChangeResultSchema,
  objectPermissionDetailSchema,
  type ObjectPermissionDetail,
  type ObjectPermissionKind,
} from "@ontomato/contracts/object-policy-access";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import {
  ACTION, AGENT_DEFINITION, APPLICATION, CHANGE_OBJECT_PERMISSION, FILL_POLICY_ENTRY_GAPS, FUNCTION,
  GRANT_MEMBER_ACCESS, METRIC_VIEW, PERMISSION_POLICY, PRODUCT_PANEL, PRODUCT_PROJECTION, ROLE,
  SDK_COMPONENT, TRIGGER, UPDATE_OBJECT_COAUTHORS, USER, WORKFLOW,
} from "@ontomato/contracts/platform-object-types";
import { isDomainOwnedComponent } from "@ontomato/contracts/component-reference";
import { config } from "../../config/application";
import { backendPost } from "../../utils/backend-client";
import { findDomainComponent } from "../domain-components/store";
import { definitionState } from "../product-panels/access";
import { loadCurrentProduct } from "../product-panels/current";
import { HttpError } from "../../utils/errors";
import { validateAgentDefinitionId } from "../assistant/definition-target";
import { assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import { productDefinitionOwnerHeaders, type ProductOwner } from "../product-governance/service-authentication";
import { ownerReadPost, readOwnerReceipt, requestOwnerPost, valuesForTarget } from "../product-panels/data-query-operations";
import { catalogTextFor, COMMON_PANEL_ERROR_KEYS } from "../product-panels/owner-operation";
import { ownerOperationCatalog } from "../product-panels/owner-operation-catalog";
import {
  codeRefusal, defaultDraftInput, formTargetSchema, runWithHttpRefusal, selectedTargetSchema, targetIdentity,
} from "../product-panels/local-operations";
import { ownerReadRegistration, type RegisteredDataReadContext, type RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import type { PanelOperationHost, PanelRecordTarget, PanelWriteServerOperation } from "../product-panels/server-operations";
import { computePolicyEntryCompanionChanges, fillPolicyEntryGaps, loadObjectEntriesByPolicy } from "./policy-access";

interface ObjectPermissionTarget {
  kind: ObjectPermissionKind;
  id: string;
  name?: string;
  ownerFacts?: { ownerId: string | null; state: "DRAFT" | "PUBLISHED"; coauthorIds?: string[] };
}

function localizedProductName(definition: Record<string, unknown>, id: string, locale?: string): string {
  const names = definition.names;
  if (names && typeof names === "object" && !Array.isArray(names)) {
    const map = names as Record<string, unknown>;
    const preferred = locale && typeof map[locale] === "string" && map[locale].trim() ? map[locale].trim() : null;
    if (preferred) return preferred;
    if (typeof map.en === "string" && map.en.trim()) return map.en.trim();
  }
  const direct = typeof definition.name === "string" && definition.name.trim() ? definition.name.trim() : null;
  return direct ?? id;
}

async function resolveWorkbenchTargetForDomain(
  owner: ProductOwner,
  locale: string | undefined,
  kind: "PANEL" | "PROJECTION" | "COMPONENT" | "AGENT",
  primaryKey: string,
): Promise<ObjectPermissionTarget> {
  if (kind === "PANEL" || kind === "PROJECTION") {
    const row = await loadCurrentProduct(owner.domainId, kind === "PANEL" ? "panel" : "projection", primaryKey);
    const def = row.definition && typeof row.definition === "object" ? row.definition as Record<string, unknown> : {};
    const coauthorIds = row.effectiveCoauthorIds ?? row.coauthorIds;
    return {
      kind,
      id: primaryKey,
      name: localizedProductName(def, primaryKey, locale),
      ownerFacts: {
        ownerId: row.ownerId,
        state: definitionState(row.status),
        ...(coauthorIds?.length ? { coauthorIds } : {}),
      },
    };
  }
  if (kind === "COMPONENT") {
    if (!isDomainOwnedComponent(primaryKey)) {
      return {
        kind,
        id: primaryKey,
        name: primaryKey,
        ownerFacts: { ownerId: null, state: "PUBLISHED" },
      };
    }
    const row = await findDomainComponent(owner.domainId, primaryKey);
    if (!row) throw new HttpError(404, "Component not found", "NOT_FOUND");
    const coauthorIds = row.effectiveCoauthorIds ?? row.coauthorIds;
    return {
      kind,
      id: primaryKey,
      name: localizedProductName(row.definition ?? {}, primaryKey, locale),
      ownerFacts: {
        ownerId: row.ownerId,
        state: definitionState(row.status),
        ...(coauthorIds?.length ? { coauthorIds } : {}),
      },
    };
  }
  validateAgentDefinitionId(primaryKey);
  const agent = await assistantStore.agent(primaryKey, owner);
  return {
    kind: "AGENT",
    id: primaryKey,
    name: assistantName(agent, locale) || primaryKey,
    ownerFacts: {
      ownerId: agent.owner_id,
      state: "PUBLISHED",
      ...(agent.coauthor_ids?.length ? { coauthorIds: agent.coauthor_ids } : {}),
    },
  };
}

async function resolveWorkbenchTarget(
  context: RegisteredDataReadContext,
  kind: "PANEL" | "PROJECTION" | "COMPONENT" | "AGENT",
): Promise<ObjectPermissionTarget> {
  return resolveWorkbenchTargetForDomain(context.owner, context.credentials.locale, kind, context.selection.primaryKey!);
}

const WORKBENCH_OWNED_KINDS = new Set<ObjectPermissionKind>(["PANEL", "PROJECTION", "COMPONENT", "AGENT"]);

function targetObjectTypeForPermissionKind(kind: ObjectPermissionKind): string {
  switch (kind) {
    case "PANEL": return PRODUCT_PANEL;
    case "PROJECTION": return PRODUCT_PROJECTION;
    case "COMPONENT": return SDK_COMPONENT;
    case "AGENT": return AGENT_DEFINITION;
    case "METRIC": return METRIC_VIEW;
    case "READ_FUNCTION":
    case "WRITE_FUNCTION": return FUNCTION;
    case "ACTION": return ACTION;
    case "WORKFLOW": return WORKFLOW;
    case "TRIGGER": return TRIGGER;
    case "APPLICATION": return APPLICATION;
  }
}
const POLICY_DEPENDENTS = [PERMISSION_POLICY, ROLE, USER];
const OBJECT_PERMISSION_DEPENDENTS = [
  PERMISSION_POLICY, ROLE, USER, PRODUCT_PANEL, PRODUCT_PROJECTION, SDK_COMPONENT,
  AGENT_DEFINITION, METRIC_VIEW, FUNCTION, ACTION, WORKFLOW, TRIGGER, APPLICATION,
];

const nonEmptyId = z.string().min(1);
const nonNegativeCount = z.number().int().nonnegative();
const grantScopeSchema = entryDependencySchema.shape.scope.unwrap();
const grantObjectItemSchema = z.object({
  kind: nonEmptyId,
  id: z.string(),
  verb: nonEmptyId,
  scope: grantScopeSchema.nullable().optional(),
}).strict();

const savedPolicyIdSchema = z.object({ id: nonEmptyId }).passthrough();
const fillEntryGapsInputSchema = z.object({
  entryId: nonEmptyId,
  objects: z.array(grantObjectItemSchema).optional(),
}).strict();
const fillEntryGapsResultSchema = z.object({
  policyId: nonEmptyId,
  entryId: nonEmptyId,
  grantedObjectCount: nonNegativeCount,
}).strict();
const grantAccessInputSchema = z.object({
  policyId: nonEmptyId,
  entryIds: z.array(nonEmptyId),
  acceptedObjects: z.array(grantObjectItemSchema),
}).strict();
const grantAccessResultSchema = z.object({
  policyId: nonEmptyId,
  grantedEntryCount: nonNegativeCount,
  grantedObjectCount: nonNegativeCount,
}).strict();
const policyLabelSchema = z.object({ label: nonEmptyId });
const commonErrorText = catalogTextFor(ownerOperationCatalog.locales);

export const governanceCompositeWriteOperations: readonly PanelWriteServerOperation[] = [
  {
    handlerRef: `${PERMISSION_POLICY}.save`,
    binding: { kind: "PlatformObjectType", id: PERMISSION_POLICY },
    labelKey: "panels.governance.policy.operations.save",
    kind: "form.save",
    effect: "write",
    batch: false,
    create: true,
    targetType: PERMISSION_POLICY,
    targetSchema: formTargetSchema(PERMISSION_POLICY),
    managementPermissions: ["authorization.policies.change"],
    inputSchema: panelFormSaveInputSchema,
    resultSchema: savedPolicyIdSchema,
    draftInput: defaultDraftInput,
    execute(host, target, input) {
      return runWithHttpRefusal(async () => {
        const parsed = panelFormSaveInputSchema.parse(input);
        const {
          entryCompanionChoices,
          entryCompanionChanges: _ignoredClientChanges,
          ...cleanValues
        } = parsed.values as RuntimeJsonObject & {
          entryCompanionChoices?: unknown;
          entryCompanionChanges?: unknown;
        };
        const submittedFields = parsed.submittedFields?.filter(
          pointer => pointer !== "/entryCompanionChoices"
            && !pointer.startsWith("/entryCompanionChoices/")
            && pointer !== "/entryCompanionChanges"
            && !pointer.startsWith("/entryCompanionChanges/"),
        );
        const selectedValues = valuesForTarget(target, cleanValues as RuntimeJsonObject, {
          draft: commonErrorText(host.locale, COMMON_PANEL_ERROR_KEYS.draftIdPresent),
          existing: commonErrorText(host.locale, COMMON_PANEL_ERROR_KEYS.targetIdMismatch),
        });
        const body: Record<string, unknown> = {
          ...selectedValues,
          ...(submittedFields !== undefined && { submittedFields }),
        };
        const submitsEntries = target.kind === "object" && (
          submittedFields === undefined
            ? Object.hasOwn(cleanValues, "entryIds")
            : submittedFields.includes("/entryIds")
        );
        if (submitsEntries && Array.isArray(cleanValues.entryIds) && cleanValues.entryIds.every(item => typeof item === "string")) {
          const companionChanges = await computePolicyEntryCompanionChanges(
            host.executor.credentials,
            host.executor.owner.domainId,
            target.primaryKey,
            cleanValues.entryIds,
            entryCompanionChoices,
          );
          if (companionChanges.add.length > 0 || companionChanges.remove.length > 0) {
            body.entryCompanionChanges = companionChanges;
          }
        }
        const response = await requestOwnerPost(host, "/panel/governance/policies/save", body);
        const receipt = await readOwnerReceipt(response, "/panel/governance/policies/save");
        if (receipt.kind !== "success") {
          const acknowledgement = receipt.savedFields && Object.keys(receipt.savedFields).length > 0;
          if (acknowledgement && target.kind === "object") {
            return {
              ...receipt,
              affected: {
                objects: [{ objectType: PERMISSION_POLICY, primaryKey: target.primaryKey }],
                objectTypes: POLICY_DEPENDENTS,
              },
            };
          }
          return receipt;
        }
        if (!response.ok) throw new HttpError(response.status, "An unsuccessful owner response carried a success receipt", "OWNER_UNAVAILABLE");
        const data = runtimeJsonObjectSchema.parse(receipt.data);
        const { id } = savedPolicyIdSchema.parse(data);
        return {
          kind: "success",
          data,
          ...(receipt.message !== undefined && { message: receipt.message }),
          ...(target.kind === "draft" && { created: { objectType: PERMISSION_POLICY, primaryKey: id } }),
          affected: {
            objects: [{ objectType: PERMISSION_POLICY, primaryKey: id }],
            objectTypes: POLICY_DEPENDENTS,
          },
        };
      });
    },
  },
  {
    handlerRef: FILL_POLICY_ENTRY_GAPS,
    binding: { kind: "PlatformOperation", id: FILL_POLICY_ENTRY_GAPS },
    labelKey: "panels.governance.policy.operations.fillEntryGaps",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: PERMISSION_POLICY,
    targetInput: "policy",
    targetSchema: selectedTargetSchema(PERMISSION_POLICY),
    managementPermissions: ["authorization.policies.change"],
    async targetLabel(host, target) {
      const data = await ownerReadPost(host, "/panel/governance/policies/record", { id: target.primaryKey }, {
        code: "PERMISSION_POLICY_UNAVAILABLE",
        unavailable: commonErrorText(host.locale, COMMON_PANEL_ERROR_KEYS.targetReadFailed),
      });
      return policyLabelSchema.parse(data).label;
    },
    inputSchema: fillEntryGapsInputSchema,
    resultSchema: fillEntryGapsResultSchema,
    execute(host, target, input) {
      return runWithHttpRefusal(async () => {
        const recordTarget = target as PanelRecordTarget;
        const written = await fillPolicyEntryGaps(
          host.executor.credentials,
          host.executor.owner.domainId,
          recordTarget.primaryKey,
          fillEntryGapsInputSchema.parse(input),
        );
        const data = fillEntryGapsResultSchema.parse({
          policyId: written.policyId,
          entryId: written.entryId,
          grantedObjectCount: written.grantedObjectCount,
        });
        return {
          kind: "success",
          data,
          affected: {
            objects: [targetIdentity(recordTarget)],
            objectTypes: POLICY_DEPENDENTS,
          },
        };
      }, codeRefusal("POLICY_GRANT_WRITE_REFUSED"));
    },
  },
  {
    handlerRef: CHANGE_OBJECT_PERMISSION,
    binding: { kind: "PlatformOperation", id: CHANGE_OBJECT_PERMISSION },
    labelKey: "panels.governance.policy.operations.changeObjectPermission",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: PERMISSION_POLICY,
    targetSchema: z.null(),
    managementPermissions: ["authorization.policies.change"],
    inputSchema: objectPermissionChangeInputSchema,
    resultSchema: objectPermissionChangeResultSchema,
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const parsed = objectPermissionChangeInputSchema.parse(input);
        let body: Record<string, unknown> = { ...parsed };
        if (WORKBENCH_OWNED_KINDS.has(parsed.kind)) {
          const resolved = await resolveWorkbenchTargetForDomain(
            host.executor.owner,
            host.locale,
            parsed.kind as "PANEL" | "PROJECTION" | "COMPONENT" | "AGENT",
            parsed.id,
          );
          body = { ...parsed, ownerFacts: resolved.ownerFacts };
        }
        const response = await backendPost(
          CHANGE_OBJECT_PERMISSION,
          `${config.dataQuery.baseUrl}/authorization/objects/change`,
          body,
          { headers: productDefinitionOwnerHeaders(host.executor.credentials), retries: 1 },
        );
        const raw = objectPermissionChangeResultSchema.parse(JSON.parse(response.text));
        const data = objectPermissionChangeResultSchema.parse({
          kind: raw.kind,
          id: raw.id,
          policyId: raw.policyId,
          action: raw.action,
          changed: raw.changed,
        });
        return {
          kind: "success",
          data,
          affected: {
            objects: [{ objectType: PERMISSION_POLICY, primaryKey: data.policyId }],
            objectTypes: OBJECT_PERMISSION_DEPENDENTS,
          },
        };
      }, codeRefusal("OBJECT_PERMISSION_CHANGE_REFUSED"));
    },
  },
  {
    handlerRef: UPDATE_OBJECT_COAUTHORS,
    binding: { kind: "PlatformOperation", id: UPDATE_OBJECT_COAUTHORS },
    labelKey: "panels.governance.policy.operations.updateObjectCoauthors",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: PERMISSION_POLICY,
    targetSchema: z.null(),
    inputSchema: objectCoauthorUpdateInputSchema,
    resultSchema: objectCoauthorUpdateResultSchema,
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const parsed = objectCoauthorUpdateInputSchema.parse(input);
        const response = await backendPost(
          UPDATE_OBJECT_COAUTHORS,
          `${config.dataQuery.baseUrl}/platform/object-coauthors`,
          parsed,
          { headers: productDefinitionOwnerHeaders(host.executor.credentials), retries: 1 },
        );
        const data = objectCoauthorUpdateResultSchema.parse(JSON.parse(response.text));
        return {
          kind: "success",
          data,
          affected: {
            objects: [{ objectType: targetObjectTypeForPermissionKind(data.kind), primaryKey: data.id }],
            objectTypes: OBJECT_PERMISSION_DEPENDENTS,
          },
        };
      }, codeRefusal("OBJECT_COAUTHORS_UPDATE_REFUSED"));
    },
  },
  {
    handlerRef: GRANT_MEMBER_ACCESS,
    binding: { kind: "PlatformOperation", id: GRANT_MEMBER_ACCESS },
    labelKey: "panels.governance.user.operations.grantAccess",
    kind: "action",
    effect: "write",
    batch: false,
    targetType: USER,
    targetSchema: z.null(),
    managementPermissions: ["authorization.policies.change"],
    inputSchema: grantAccessInputSchema,
    resultSchema: grantAccessResultSchema,
    execute(host: PanelOperationHost, _target: null, input: Record<string, unknown>) {
      return runWithHttpRefusal(async () => {
        const parsed = grantAccessInputSchema.parse(input);
        const response = await backendPost(
          GRANT_MEMBER_ACCESS,
          `${config.dataQuery.baseUrl}/authorization/policies/entries:grant`,
          parsed,
          { headers: productDefinitionOwnerHeaders(host.executor.credentials), retries: 1 },
        );
        const raw = runtimeJsonObjectSchema.parse(JSON.parse(response.text));
        const data = grantAccessResultSchema.parse({
          policyId: raw.policyId,
          grantedEntryCount: raw.grantedEntryCount,
          grantedObjectCount: raw.grantedObjectCount,
        });
        return {
          kind: "success",
          data,
          affected: {
            objects: [{ objectType: PERMISSION_POLICY, primaryKey: parsed.policyId }],
            objectTypes: POLICY_DEPENDENTS,
          },
        };
      }, codeRefusal("POLICY_GRANT_WRITE_REFUSED"));
    },
  },
];

function registerObjectPermissionRead(
  typeId: string,
  resolve: (context: RegisteredDataReadContext) => Promise<ObjectPermissionTarget> | ObjectPermissionTarget,
): RegisteredDataReadRegistration {
  return ownerReadRegistration(typeId, "objectPermissions", async context => {
    const target = await resolve(context);
    return {
      call: {
        type: PERMISSION_POLICY,
        name: "objectPermissions",
        parameters: {
          kind: target.kind,
          id: target.id,
          ...(target.name !== undefined && { name: target.name }),
          ...(target.ownerFacts !== undefined && { ownerFacts: target.ownerFacts }),
        },
      },
      async present(payload): Promise<ObjectPermissionDetail> {
        const detail = objectPermissionDetailSchema.parse(payload);
        if (!detail.canManage || detail.policies.length === 0) return detail;
        const entriesByPolicy = await loadObjectEntriesByPolicy(
          context.credentials,
          context.owner.domainId,
          detail.kind,
          detail.id,
          detail.policies.map(p => p.policyId),
        );
        if (entriesByPolicy.size === 0) return detail;
        return {
          ...detail,
          policies: detail.policies.map(policy => ({
            ...policy,
            entries: entriesByPolicy.get(policy.policyId) ?? policy.entries,
          })),
        };
      },
    };
  });
}

function javaObjectTarget(kind: ObjectPermissionKind) {
  return ({ selection }: RegisteredDataReadContext): ObjectPermissionTarget => ({
    kind,
    id: selection.primaryKey!,
  });
}

export const objectPermissionDataReadRegistrations: RegisteredDataReadRegistration[] = [
  registerObjectPermissionRead(PRODUCT_PANEL, ctx => resolveWorkbenchTarget(ctx, "PANEL")),
  registerObjectPermissionRead(PRODUCT_PROJECTION, ctx => resolveWorkbenchTarget(ctx, "PROJECTION")),
  registerObjectPermissionRead(SDK_COMPONENT, ctx => resolveWorkbenchTarget(ctx, "COMPONENT")),
  registerObjectPermissionRead(AGENT_DEFINITION, ctx => resolveWorkbenchTarget(ctx, "AGENT")),
  registerObjectPermissionRead(METRIC_VIEW, javaObjectTarget("METRIC")),
  registerObjectPermissionRead(FUNCTION, javaObjectTarget("READ_FUNCTION")),
  registerObjectPermissionRead(ACTION, javaObjectTarget("ACTION")),
  registerObjectPermissionRead(WORKFLOW, javaObjectTarget("WORKFLOW")),
  registerObjectPermissionRead(TRIGGER, javaObjectTarget("TRIGGER")),
  registerObjectPermissionRead(APPLICATION, javaObjectTarget("APPLICATION")),
];
