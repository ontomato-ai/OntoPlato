import { beforeEach, describe, expect, it, vi } from "vitest";
import type { StoredProductRecord } from "@ontomato/contracts/java-product-storage";

const mocks = vi.hoisted(() => ({
  listStoredProducts: vi.fn(),
  getStoredProducts: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", () => ({
  listStoredProducts: mocks.listStoredProducts,
  getStoredProducts: mocks.getStoredProducts,
  getStoredProduct: vi.fn(),
  getStoredProductRevisions: vi.fn(),
}));

const { assistantStore } = await import("../store");
const { createAgentDefinitionDirectory } = await import("../../product-panels/agent-definition-directory");

function storedAgent(
  id: string,
  ownerId: string | null,
  coauthorIds: string[] = [],
  overrides: Partial<StoredProductRecord> = {},
): StoredProductRecord {
  const now = "2026-12-18T00:00:00.000Z";
  return {
    domainId: "domain-1",
    kind: "AGENT",
    id,
    ownerId,
    coauthorIds,
    effectiveCoauthorIds: coauthorIds,
    name: id,
    status: "ACTIVE",
    revision: 1,
    scope: "domain" as const, storageVersion: "1",
    createdAt: now,
    updatedAt: now,
    definition: {
      kind: "custom",
      name: id,
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: null,
      engine: null,
      modelSelection: { modelId: null },
      skills: [],
      classNames: [],
      enabledMcpServiceIds: ["mcp-1"],
      delegationTargets: null,
      sortOrder: 0,
      applicationId: "agents",
      executionUserId: null,
    },
    ...overrides,
  };
}

describe("assistantStore coauthor visibility and editability", () => {
  const coauthoredId = "11111111-1111-4111-8111-111111111111";
  const privateOtherId = "22222222-2222-4222-8222-222222222222";

  beforeEach(() => {
    vi.clearAllMocks();
    mocks.listStoredProducts.mockResolvedValue({
      items: [
        storedAgent(coauthoredId, "alice", ["bob"]),
        storedAgent(privateOtherId, "alice", []),
      ],
      total: 2,
    });
  });

  it("includes coauthored agents in directory list, count, and relation reads with editable=true", async () => {
    const bobAuthorRange = { all: false, authorId: "bob", objectIds: [] };
    const noEditRange = { all: false, authorId: null, objectIds: [] };

    const summaries = await assistantStore.agentDefinitionSummaries("domain-1", bobAuthorRange, {
      includeSystem: true,
      editRange: bobAuthorRange,
    });
    expect(summaries).toHaveLength(1);
    expect(summaries[0]).toMatchObject({ id: coauthoredId, editable: true });

    const count = await assistantStore.countVisibleAgentDefinitions("domain-1", bobAuthorRange, {
      includeSystem: true,
    });
    expect(count).toBe(1);

    const relations = await assistantStore.agentDefinitionRelationRows("domain-1", bobAuthorRange, "enabled_mcp_service_ids");
    expect(relations.map(row => row.id)).toEqual([coauthoredId]);

    const directory = createAgentDefinitionDirectory({ domainId: "domain-1", userId: "bob" }, { token: "tok", locale: "en" });
    const rows = await directory.listFromBatch(
      { VIEW: bobAuthorRange, EDIT: bobAuthorRange },
      { applicationNames: { agents: "Agents" } },
    );
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({
      primaryKey: coauthoredId,
      outputs: { canEdit: true },
    });

    const readOnlyRows = await directory.listFromBatch(
      { VIEW: bobAuthorRange, EDIT: noEditRange },
      { applicationNames: { agents: "Agents" } },
    );
    expect(readOnlyRows[0]).toMatchObject({
      primaryKey: coauthoredId,
      outputs: { canEdit: false },
    });

    const outsiderRange = { all: false, authorId: "carol", objectIds: [] };
    expect(await assistantStore.countVisibleAgentDefinitions("domain-1", outsiderRange, { includeSystem: true })).toBe(0);
  });
});
