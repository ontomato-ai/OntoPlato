import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";

export interface DomainSkillStoragePort {
  listDomainSkillIds(domainId: string): Promise<string[]>;
  getDomainSkills(domainId: string, ids: readonly string[]): Promise<Map<string, StoredProductRecord>>;
  getRegisteredDomainSkillIds(domainId: string, ids: readonly string[]): Promise<string[]>;
}

const unconfiguredStoragePort: DomainSkillStoragePort = {
  listDomainSkillIds() {
    throw new Error("Domain skill storage port is not configured");
  },
  getDomainSkills() {
    throw new Error("Domain skill storage port is not configured");
  },
  getRegisteredDomainSkillIds() {
    throw new Error("Domain skill storage port is not configured");
  },
};

let activeStoragePort: DomainSkillStoragePort = unconfiguredStoragePort;

export function setDomainSkillStoragePort(port: DomainSkillStoragePort): void {
  activeStoragePort = port;
}

export function getDomainSkillStoragePort(): DomainSkillStoragePort {
  return activeStoragePort;
}
