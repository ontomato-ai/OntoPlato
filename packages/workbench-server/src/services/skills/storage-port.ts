import {
  setDomainSkillStoragePort,
  type DomainSkillStoragePort,
} from "../../core/skills/registry/storage-port";
import {
  getStoredProductRevisions,
  getStoredProducts,
  listStoredProducts,
} from "../../infrastructure/product-storage-client";

export const javaDomainSkillStoragePort: DomainSkillStoragePort = {
  async listDomainSkillIds(domainId: string): Promise<string[]> {
    const { items } = await listStoredProducts({
      domainId,
      allDomains: false,
      kind: "SKILL",
      includeDefinition: false,
    });
    return items.map(item => item.id);
  },
  getDomainSkills(domainId: string, ids: readonly string[]) {
    return getStoredProducts(domainId, "SKILL", ids);
  },
  async getRegisteredDomainSkillIds(domainId: string, ids: readonly string[]): Promise<string[]> {
    const items = await getStoredProductRevisions(
      domainId,
      [...new Set(ids)].map(id => ({ kind: "SKILL" as const, id })),
    );
    return items.map(item => item.id);
  },
};

setDomainSkillStoragePort(javaDomainSkillStoragePort);
