import type { ProductStoragePolicyCatalogItem } from "@ontomato/contracts/java-product-storage";
import { readStoredPolicyCatalog } from "../../infrastructure/product-storage-client";
import { assistantDescription, assistantName } from "../assistant/labels";
import { assistantStore } from "../assistant/store";

export interface PolicyCatalogOption {
  id: string;
  label: string;
  description?: string;
  ownerId?: string | null;
}

export interface PolicyWorkbenchCatalog {
  panels: PolicyCatalogOption[];
  projections: PolicyCatalogOption[];
  components: PolicyCatalogOption[];
  agents: PolicyCatalogOption[];
}

function toPolicyCatalogOptions(items: readonly ProductStoragePolicyCatalogItem[]): PolicyCatalogOption[] {
  return items.map(item => ({
    id: item.id,
    label: item.label,
    ...(item.description ? { description: item.description } : {}),
    ...(item.ownerId ? { ownerId: item.ownerId } : {}),
  }));
}

function toAgentCatalogOptions(
  agents: Awaited<ReturnType<typeof assistantStore.channelAgents>>,
  locale?: string,
): PolicyCatalogOption[] {
  return agents.map(agent => {
    const label = assistantName({ kind: agent.kind, name: agent.name ?? "" }, locale).trim() || agent.id;
    const description = assistantDescription({ kind: agent.kind, description: agent.description ?? "" }, locale).trim();
    return {
      id: agent.id,
      label,
      ...(description ? { description } : {}),
      ...(agent.owner_id ? { ownerId: agent.owner_id } : {}),
    };
  });
}

/**
 * Reads localized agent labels for a domain so Java's repeatable-read policy form snapshot
 * can merge Workbench agent names without pre-fetching product catalogs it reads directly.
 */
export async function loadPolicyAgentCatalog(
  domainId: string,
  locale?: string,
): Promise<PolicyCatalogOption[]> {
  return toAgentCatalogOptions(await assistantStore.channelAgents(domainId), locale);
}

/**
 * Reads the domain's policy object catalog from the single Java product-storage owner (domain
 * products, built-in catalog, and platform shared component packages) together with domain agents.
 */
export async function loadPolicyWorkbenchCatalog(
  domainId: string,
  locale?: string,
  includeDistribution = false,
): Promise<PolicyWorkbenchCatalog> {
  return (await readPolicyWorkbenchObjects(domainId, locale, includeDistribution)).catalog;
}

export async function readPolicyWorkbenchObjects(
  domainId: string,
  locale?: string,
  includeDistribution = false,
) {
  const [products, agents] = await Promise.all([
    readStoredPolicyCatalog({
      domainId,
      ...(locale ? { locale } : {}),
      includeDistribution,
    }),
    assistantStore.channelAgents(domainId),
  ]);

  const catalog: PolicyWorkbenchCatalog = {
    panels: toPolicyCatalogOptions(products.panels),
    projections: toPolicyCatalogOptions(products.projections),
    components: toPolicyCatalogOptions(products.components),
    agents: toAgentCatalogOptions(agents, locale),
  };
  const ownerIds = {
    PANEL: new Map(products.panels.map(row => [row.id, row.ownerId ?? null])),
    PROJECTION: new Map(products.projections.map(row => [row.id, row.ownerId ?? null])),
    COMPONENT: new Map(products.components.map(row => [row.id, row.ownerId ?? null])),
    AGENT: new Map(agents.map(agent => [agent.id, agent.owner_id])),
  };
  return { catalog, ownerIds };
}
