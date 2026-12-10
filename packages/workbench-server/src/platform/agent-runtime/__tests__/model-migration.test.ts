import { beforeEach, expect, it, vi } from "vitest";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";
import { BackendResponseError } from "../../../utils/backend-client";

const mocks = vi.hoisted(() => ({
  request: vi.fn(),
  listStoredProducts: vi.fn(),
  upsertStoredProduct: vi.fn(),
}));

vi.mock("../../../infrastructure/agent-runtime/client", () => ({ RuntimeClient: class { request = mocks.request; } }));
vi.mock("../../../infrastructure/product-storage-client", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../infrastructure/product-storage-client")>();
  return {
    ...actual,
    listStoredProducts: mocks.listStoredProducts,
    upsertStoredProduct: mocks.upsertStoredProduct,
  };
});

import { migrateWorkbenchModels } from "../model-migration";

function agentRecord(id: string, modelId: string | null, revision: number, migrated = false): StoredProductRecord {
  return {
    domainId: "d",
    kind: "AGENT",
    id,
    ownerId: "u1",
    name: `Agent ${id}`,
    status: "ACTIVE",
    revision,
    storageVersion: `v${revision}`,
    createdAt: "2026-12-11T00:00:00.000Z",
    updatedAt: "2026-12-11T00:00:00.000Z",
    definition: {
      kind: id,
      name: `Agent ${id}`,
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "Prompt",
      engine: "pi",
      modelSelection: { modelId },
      skills: [],
      classNames: [],
      enabledMcpServiceIds: [],
      delegationTargets: null,
      sortOrder: 0,
      applicationId: "agents",
      executionUserId: null,
      modelReferenceMigrated: migrated,
    },
    references: [],
  };
}

beforeEach(() => {
  vi.clearAllMocks();
});

it("rewrites unmigrated AGENT records via expectedRevision CAS and preserves null, unmappable, and concurrently edited references", async () => {
  mocks.request.mockResolvedValue({
    references: { main: "chat", "old/name": "slashed" },
    unavailablePrefix: "legacy",
  });
  mocks.listStoredProducts.mockResolvedValue({
    items: [
      agentRecord("a-main", "main", 2, false),
      agentRecord("a-missing", "missing", 3, false),
      agentRecord("a-null", null, 4, false),
      agentRecord("a-slashed", "old/name", 5, false),
      agentRecord("a-conflict", "main", 6, false),
      agentRecord("a-done", "main", 7, true),
    ],
    total: 6,
    nextCursor: null,
  });
  mocks.upsertStoredProduct.mockImplementation(async (req: { id: string }) => {
    if (req.id === "a-conflict") {
      throw new BackendResponseError(
        409,
        JSON.stringify({ code: "REVISION_CONFLICT", message: "Revision mismatch" }),
      );
    }
    return { created: false, record: agentRecord(req.id, null, 99, true) };
  });

  await migrateWorkbenchModels();

  expect(mocks.listStoredProducts).toHaveBeenCalledWith({
    allDomains: true,
    kind: "AGENT",
    includeDefinition: true,
  });
  const written = mocks.upsertStoredProduct.mock.calls.map(([req]) => ({
    id: req.id,
    domainId: req.domainId,
    expectedRevision: req.expectedRevision,
    modelSelection: req.definition.modelSelection,
    modelReferenceMigrated: req.definition.modelReferenceMigrated,
  }));
  expect(written).toEqual([
    { id: "a-main", domainId: "d", expectedRevision: 2, modelSelection: { modelId: "chat" }, modelReferenceMigrated: true },
    { id: "a-missing", domainId: "d", expectedRevision: 3, modelSelection: { modelId: "legacy/missing" }, modelReferenceMigrated: true },
    { id: "a-null", domainId: "d", expectedRevision: 4, modelSelection: { modelId: null }, modelReferenceMigrated: true },
    { id: "a-slashed", domainId: "d", expectedRevision: 5, modelSelection: { modelId: "slashed" }, modelReferenceMigrated: true },
    { id: "a-conflict", domainId: "d", expectedRevision: 6, modelSelection: { modelId: "chat" }, modelReferenceMigrated: true },
  ]);
});
