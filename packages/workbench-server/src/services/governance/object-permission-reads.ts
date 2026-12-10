import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import {
  objectPermissionChangeInputSchema,
  objectPermissionChangeResultSchema,
  objectPermissionDetailSchema,
  type ObjectPermissionDetail,
  type ObjectPermissionKind,
} from "@ontomato/contracts/object-policy-access";
import { panelFormSaveInputSchema } from "@ontomato/contracts/panel-projection";
import {
  ACTION, AGENT_DEFINITION, APPLICATION, FUNCTION, METRIC_VIEW, PERMISSION_POLICY,
  PRODUCT_PANEL, PRODUCT_PROJECTION, SDK_COMPONENT, TRIGGER, WORKFLOW,
} from "@ontomato/contracts/platform-object-types";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { isDomainComponentId } from "@ontomato/contracts/product-record-id";
import { config } from "../../config/application";
import { getPostgresPool, qualifiedTable as t } from "../../infrastructure/postgres";
import { backendPost } from "../../utils/backend-client";
import { loadCurrentProduct } from "../product-panels/current";
import { HttpError } from "../../utils/errors";
import { validateAgentDefinitionId } from "../assistant/definition-target";
import { assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import { productDefinitionOwnerHeaders, type ProductOwner } from "../product-governance/service-authentication";
import { ownerEnvelopeSchema, ownerPost, ownerWriteFailure, valuesForTarget } from "../product-panels/data-query-operations";
import type { OwnerOperationCalls, PanelOwnerReceipt } from "../product-panels/owner-operation";
import { ownerReadRegistration, type RegisteredDataReadContext, type RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { computePolicyEntryCompanionChanges, fillPolicyEntryGaps, loadObjectEntriesByPolicy } from "./policy-access";

interface ObjectPermissionTarget {
  kind: ObjectPermissionKind;
  id: string;
  name?: string;
  ownerFacts?: { ownerId: string | null; state: "DRAFT" | "PUBLISHED" };
  fixedDistribution: boolean;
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
    const fixedDistribution = row.domainId === null;
    const def = row.definition && typeof row.definition === "object" ? row.definition as Record<string, unknown> : {};
    return {
      kind,
      id: primaryKey,
      name: localizedProductName(def, primaryKey, locale),
      ownerFacts: { ownerId: row.ownerId, state: "PUBLISHED" },
      fixedDistribution,
    };
  }
  if (kind === "COMPONENT") {
    if (!isDomainComponentId(primaryKey)) {
      return {
        kind,
        id: primaryKey,
        name: primaryKey,
        ownerFacts: { ownerId: null, state: "PUBLISHED" },
        fixedDistribution: true,
      };
    }
    const { rows } = await getPostgresPool().query<{ id: string; owner_id: string | null; definition: Record<string, unknown> }>(
      `SELECT id, owner_id, definition FROM ${t("domain_components")} WHERE domain_id = $1 AND id = $2 LIMIT 1`,
      [owner.domainId, primaryKey],
    );
    const row = rows[0];
    if (!row) throw new HttpError(404, "Component not found", "NOT_FOUND");
    return {
      kind,
      id: primaryKey,
      name: localizedProductName(row.definition ?? {}, primaryKey, locale),
      ownerFacts: { ownerId: row.owner_id, state: "PUBLISHED" },
      fixedDistribution: false,
    };
  }
  validateAgentDefinitionId(primaryKey);
  if (primaryKey === RETRIEVAL_AGENT_ID) {
    return {
      kind: "AGENT",
      id: primaryKey,
      ownerFacts: { ownerId: null, state: "PUBLISHED" },
      fixedDistribution: false,
    };
  }
  const agent = await assistantStore.agent(primaryKey, owner);
  return {
    kind: "AGENT",
    id: primaryKey,
    name: assistantName(agent, locale) || primaryKey,
    ownerFacts: { ownerId: agent.owner_id, state: "PUBLISHED" },
    fixedDistribution: false,
  };
}

async function resolveWorkbenchTarget(
  context: RegisteredDataReadContext,
  kind: "PANEL" | "PROJECTION" | "COMPONENT" | "AGENT",
): Promise<ObjectPermissionTarget> {
  return resolveWorkbenchTargetForDomain(context.owner, context.credentials.locale, kind, context.selection.primaryKey!);
}

const WORKBENCH_OWNED_KINDS = new Set<ObjectPermissionKind>(["PANEL", "PROJECTION", "COMPONENT", "AGENT"]);

export const governanceCompositeWrites: OwnerOperationCalls["writes"] = {
  async "permissionPolicies.changeObjectPermission"(host, _target, input) {
    const parsed = objectPermissionChangeInputSchema.parse(input);
    let body: Record<string, unknown> = { ...parsed };
    if (WORKBENCH_OWNED_KINDS.has(parsed.kind)) {
      const resolved = await resolveWorkbenchTargetForDomain(
        host.executor.owner,
        host.locale,
        parsed.kind as "PANEL" | "PROJECTION" | "COMPONENT" | "AGENT",
        parsed.id,
      );
      if (resolved.fixedDistribution) {
        throw new HttpError(
          400,
          "Platform built-in definitions have fixed distribution and cannot be changed.",
          "OBJECT_PERMISSION_CHANGE_REFUSED",
        );
      }
      body = { ...parsed, ownerFacts: resolved.ownerFacts, fixedDistribution: resolved.fixedDistribution };
    }
    const response = await backendPost(
      "permissionPolicies.changeObjectPermission",
      `${config.dataQuery.baseUrl}/authorization/objects/change`,
      body,
      { headers: productDefinitionOwnerHeaders(host.executor.credentials), retries: 1 },
    );
    return objectPermissionChangeResultSchema.parse(JSON.parse(response.text));
  },
  async "permissionPolicies.save"(host, target, input): Promise<PanelOwnerReceipt> {
    if (!target) throw new HttpError(400, "Policy target is required", "INVALID_REQUEST");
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
      draft: "A new object cannot carry an id.",
      existing: "Submitted values name a different object.",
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
    const envelope = await ownerPost(host, "/panel/governance/policies/save", body, ownerEnvelopeSchema);
    if (!envelope.success) {
      return ownerWriteFailure(envelope, "PERMISSION_POLICY_SAVE_FAILED", "Could not save permission policy.");
    }
    return { kind: "success", data: runtimeJsonObjectSchema.parse(envelope.data) };
  },
  async "permissionPolicies.fillEntryGaps"(host, target, input) {
    if (!target?.primaryKey) throw new HttpError(400, "Policy target is required", "INVALID_REQUEST");
    return fillPolicyEntryGaps(host.executor.credentials, host.executor.owner.domainId, target.primaryKey, input);
  },
};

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
          fixedDistribution: target.fixedDistribution,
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
    fixedDistribution: false,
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
