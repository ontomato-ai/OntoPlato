import {
  objectPermissionDetailSchema,
  type ObjectPermissionDetail,
  type ObjectPermissionKind,
} from "@ontomato/contracts/object-policy-access";
import {
  ACTION, AGENT_DEFINITION, APPLICATION, FUNCTION, METRIC_VIEW, PERMISSION_POLICY,
  PRODUCT_PANEL, PRODUCT_PROJECTION, SDK_COMPONENT, TRIGGER, WORKFLOW,
} from "@ontomato/contracts/platform-object-types";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { isDomainComponentId } from "@ontomato/contracts/product-record-id";
import { getPostgresPool, qualifiedTable as t } from "../../infrastructure/postgres";
import { loadCurrentProduct } from "../product-panels/current";
import { HttpError } from "../../utils/errors";
import { validateAgentDefinitionId } from "../assistant/definition-target";
import { assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import { ownerReadRegistration, type RegisteredDataReadContext, type RegisteredDataReadRegistration } from "../product-panels/registered-data-read";
import { loadObjectEntriesByPolicy } from "./policy-access";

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

async function resolveWorkbenchTarget(
  context: RegisteredDataReadContext,
  kind: "PANEL" | "PROJECTION" | "COMPONENT" | "AGENT",
): Promise<ObjectPermissionTarget> {
  const { owner, credentials, selection } = context;
  const primaryKey = selection.primaryKey!;
  if (kind === "PANEL" || kind === "PROJECTION") {
    const row = await loadCurrentProduct(owner.domainId, kind === "PANEL" ? "panel" : "projection", primaryKey);
    const fixedDistribution = row.domainId === null;
    const def = row.definition && typeof row.definition === "object" ? row.definition as Record<string, unknown> : {};
    return {
      kind,
      id: primaryKey,
      name: localizedProductName(def, primaryKey, credentials.locale),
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
      name: localizedProductName(row.definition ?? {}, primaryKey, credentials.locale),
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
    name: assistantName(agent, credentials.locale) || primaryKey,
    ownerFacts: { ownerId: agent.owner_id, state: "PUBLISHED" },
    fixedDistribution: false,
  };
}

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
