import { initializeStoredPresetAgents } from "../../infrastructure/product-storage-client";

/** Trigger Java unified storage preset agent initialization for a single domain. */
export async function initializeDomainPresetAgents(domainId: string): Promise<void> {
  await initializeStoredPresetAgents({ domainIds: [domainId] });
}

/** Trigger Java unified storage preset agent initialization across all existing domains. */
export async function initializeExistingDomainPresetAgents(): Promise<void> {
  await initializeStoredPresetAgents();
}
