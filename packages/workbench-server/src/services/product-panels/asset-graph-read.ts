import type { ProductStorageGraphAuthorization } from "@ontomato/contracts/java-product-storage";
import type { PanelRecord } from "@ontomato/contracts/panel-projection";
import { OBJECT_TYPE } from "@ontomato/contracts/platform-object-types";
import { localizedApplicationText } from "@ontomato/contracts/application-metadata";
import type { ProductGraph } from "@ontomato/contracts/product-graph";
import { resolveLocale } from "../../i18n";
import { readStoredProductGraph } from "../../infrastructure/product-storage-client";
import type { AssistantCredentials } from "../../utils/assistant-credentials";
import { assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";
import { readDefinition } from "../business-definitions/definitions";
import { type ProductGraphAuthorizationFacts } from "../governance/policy-access";
import { presentAuthorizationEdges } from "../product-assets/ontology";
import type { ProductOwner } from "../product-governance/service-authentication";
import { buildProductAssetGraph, resolveObjectTypeLabel } from "./asset-graph";
import { localReadRegistration, type PanelReadSelection, type RegisteredDataReadRegistration } from "./registered-data-read";

async function resolveDefinitionGraphName(owner: ProductOwner, id: string, locale: string) {
  const definition = await readDefinition(owner, id);
  return resolveObjectTypeLabel(definition.objectType, locale) ?? definition.name;
}

async function resolveDefinitionNodeNames(owner: ProductOwner, graph: ProductGraph, locale: string) {
  await Promise.all(graph.nodes.map(async node => {
    if (node.kind !== "definition") return;
    try {
      const name = await resolveDefinitionGraphName(owner, node.name, locale);
      if (name) node.name = name;
    } catch {
      // Keep the source ID when display metadata is unavailable.
    }
  }));
}

function normalizeAuthorizationFacts(
  auth: ProductStorageGraphAuthorization | null | undefined,
): ProductGraphAuthorizationFacts | undefined {
  if (!auth) return undefined;
  return {
    rolePolicies: auth.rolePolicies,
    ...(auth.domainPolicyId != null && { domainPolicyId: auth.domainPolicyId }),
    ...(auth.policyNames != null && { policyNames: auth.policyNames }),
    ...(auth.roleNames != null && { roleNames: auth.roleNames }),
    ...(auth.domainSharedByKind != null && { domainSharedByKind: auth.domainSharedByKind }),
    ...(auth.domainWideLabel != null && { domainWideLabel: auth.domainWideLabel }),
    entries: auth.entries,
    policyGrants: auth.policyGrants.map(grant => ({
      policyId: grant.policyId,
      targetKind: grant.targetKind,
      targetKey: grant.targetKey,
      verb: grant.verb,
      ...(grant.scope != null && { scope: grant.scope }),
      levelLabel: grant.levelLabel,
      ...(grant.scopeLabel != null && { scopeLabel: grant.scopeLabel }),
    })),
  };
}

function presentProductAssetGraph(graph: ProductGraph): PanelRecord {
  return {
    className: OBJECT_TYPE,
    primaryKey: "product-graph",
    label: "Product graph",
    fields: { graph: { kind: "json", value: graph } },
  };
}

export function isProductAssetGraphRead(selection: PanelReadSelection) {
  return selection.typeId === OBJECT_TYPE && selection.method === "productGraph";
}

export async function readProductAssetGraph(
  owner: ProductOwner,
  credentials: AssistantCredentials,
): Promise<PanelRecord> {
  const locale = credentials.locale;
  const language = resolveLocale(locale);
  const { domainId } = owner;

  const [facts, agents] = await Promise.all([
    readStoredProductGraph({ domainId, locale: language }, credentials),
    assistantStore.agents(domainId),
  ]);

  const graph = buildProductAssetGraph({
    panels: facts.panels.map(panel => ({
      id: panel.id,
      name: panel.name,
      ...(panel.revision != null && { revision: panel.revision }),
      ...(panel.template != null && { template: panel.template }),
      references: panel.references,
    })),
    projections: facts.projections.map(projection => ({
      id: projection.id,
      name: projection.name,
      ...(projection.revision != null && { revision: projection.revision }),
      ...(projection.shared !== undefined && { shared: projection.shared }),
      references: projection.references,
    })),
    applications: facts.applications.map(app => ({
      id: app.id,
      name: localizedApplicationText(app.names, language) ?? app.id,
      ...(app.framePanelId != null && { framePanelId: app.framePanelId }),
      panelIds: app.panelIds,
      defaultAgentIds: app.defaultAgentIds,
    })),
    agents: agents
      .filter(agent => agent.enabled)
      .map(agent => ({ id: agent.id, name: assistantName(agent, language) })),
    objectDetailMappings: facts.objectDetailMappings,
    objectTypeLabel: className => resolveObjectTypeLabel(className, language) ?? facts.objectTypes[className] ?? className,
    interfaceLabel: interfaceName => facts.interfaces?.[interfaceName] ?? interfaceName,
    actionLabel: actionId => facts.actions[actionId] ?? actionId,
    metricLabel: metricId => facts.metrics[metricId] ?? metricId,
  });

  await resolveDefinitionNodeNames(owner, graph, language);
  const maintainableApplicationIds = new Set(
    facts.applications.filter(app => app.canMaintain).map(app => app.id),
  );
  const authFacts = normalizeAuthorizationFacts(facts.authorization);
  return presentProductAssetGraph(presentAuthorizationEdges({ graph, maintainableApplicationIds }, authFacts, locale));
}

export const assetGraphDataReadRegistrations: RegisteredDataReadRegistration[] = [
  localReadRegistration(OBJECT_TYPE, "productGraph", {
    read: (owner, _ranges, _facts, credentials) => readProductAssetGraph(owner, credentials),
  }),
];
