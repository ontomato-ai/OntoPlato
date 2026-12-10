import { beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  initializeStoredPresetAgents: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", () => ({
  initializeStoredPresetAgents: mocks.initializeStoredPresetAgents,
}));

import { initializeDomainPresetAgents, initializeExistingDomainPresetAgents } from "../preset-initialization";

beforeEach(() => {
  vi.clearAllMocks();
  mocks.initializeStoredPresetAgents.mockResolvedValue({
    domainsProcessed: 1,
    insertedCount: 5,
    updatedCount: 0,
  });
});

it("delegates single-domain and all-domain preset initialization directly to Java unified storage", async () => {
  await initializeDomainPresetAgents("fresh");
  expect(mocks.initializeStoredPresetAgents).toHaveBeenCalledWith({ domainIds: ["fresh"] });

  await initializeExistingDomainPresetAgents();
  expect(mocks.initializeStoredPresetAgents).toHaveBeenLastCalledWith();
});

it("propagates Java preset initialization errors without swallowing them", async () => {
  const failure = new Error("Java preset initialization failed");
  mocks.initializeStoredPresetAgents.mockRejectedValueOnce(failure);
  await expect(initializeExistingDomainPresetAgents()).rejects.toBe(failure);
});
