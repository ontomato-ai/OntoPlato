import { beforeEach, describe, expect, it, vi } from "vitest";
import { DELETE_AGENT } from "@ontomato/contracts/panel-client-requests";
import { PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-identifiers";
import type {
  ProductStorageDeleteRequest,
  ProductStorageUpsertRequest,
  ProductStorageUsedBy,
  ProductStorageUsedByRequest,
  StoredProductRecord,
} from "@ontomato/contracts/java-product-storage";
import { BackendResponseError } from "../../../utils/backend-client";
import type { PanelOperationHost } from "../../product-panels/server-operations";

const mocks = vi.hoisted(() => ({
  validateModelSelection: vi.fn(),
  validateExecutionSetting: vi.fn(),
  prepareExecutionSetting: vi.fn(),
  readAssistantSkillView: vi.fn(),
  requireAgent: vi.fn(),
  requireAgentCreation: vi.fn(),
  allowedAgents: vi.fn(),
  decideObjects: vi.fn(),
  readObjectRanges: vi.fn(),
  getStoredProduct: vi.fn(),
  upsertStoredProduct: vi.fn(),
  deleteStoredProduct: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
}));

vi.mock("../../../platform/agent-runtime/model-selection", () => ({
  validateModelSelection: mocks.validateModelSelection,
}));
vi.mock("../execution-setting", () => ({
  validateExecutionSetting: mocks.validateExecutionSetting,
  prepareExecutionSetting: mocks.prepareExecutionSetting,
}));
vi.mock("../skills", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../skills")>();
  return {
    ...actual,
    readAssistantSkillView: mocks.readAssistantSkillView,
  };
});
vi.mock("../authorization", () => ({
  agentObject: (agent: { domain_id: string; id: string; owner_id: string | null }) => ({
    target: { domainId: agent.domain_id, kind: "AGENT", id: agent.id },
    ownerFacts: { ownerId: agent.owner_id, state: "PUBLISHED" },
  }),
  requireAgent: mocks.requireAgent,
  requireAgentCreation: mocks.requireAgentCreation,
  allowedAgents: mocks.allowedAgents,
}));
vi.mock("../../product-governance/authorization", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../product-governance/authorization")>(),
  decideObjects: mocks.decideObjects,
  readObjectRanges: mocks.readObjectRanges,
}));
vi.mock("../../../infrastructure/product-storage-client", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../../infrastructure/product-storage-client")>(),
  getStoredProduct: mocks.getStoredProduct,
  upsertStoredProduct: mocks.upsertStoredProduct,
  deleteStoredProduct: mocks.deleteStoredProduct,
  readStoredProductUsedBy: mocks.readStoredProductUsedBy,
}));

import {
  createAgentDefinition,
  deleteAgentDefinition,
  saveAgentDefinition,
} from "../definitions";
import { agentDefinitionOperationOwner } from "../definition-operation-owner";

const owner = { domainId: "dom-1", userId: "user-1" };
const credentials = { token: "user-token", locale: "en" };
const NOW = "2026-12-11T00:00:00.000Z";

function agentRecord(id: string, name: string, overrides: Partial<StoredProductRecord> = {}): StoredProductRecord {
  return {
    domainId: owner.domainId,
    kind: "AGENT",
    id,
    ownerId: owner.userId,
    name,
    status: "ACTIVE",
    revision: 1,
    storageVersion: "1",
    createdAt: NOW,
    updatedAt: NOW,
    definition: {
      kind: id,
      name,
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "Assist operators",
      engine: "pi",
      modelSelection: { modelId: null },
      skills: [],
      classNames: [],
      enabledMcpServiceIds: [],
      delegationTargets: null,
      sortOrder: 0,
      applicationId: "agents",
      executionUserId: null,
      modelReferenceMigrated: true,
    },
    references: [],
    ...overrides,
  };
}

function emptyUsedBy(overrides: Partial<ProductStorageUsedBy> = {}): ProductStorageUsedBy {
  return {
    applications: [],
    frames: [],
    panels: [],
    projections: [],
    objectDetails: [],
    components: [],
    agents: [],
    hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
    ...overrides,
  };
}

describe("agent definitions via thin product-storage-client stubs", () => {
  const stored = new Map<string, StoredProductRecord>();

  beforeEach(() => {
    vi.clearAllMocks();
    stored.clear();
    mocks.validateModelSelection.mockResolvedValue(undefined);
    mocks.validateExecutionSetting.mockResolvedValue(undefined);
    mocks.prepareExecutionSetting.mockResolvedValue(undefined);
    mocks.requireAgent.mockResolvedValue(undefined);
    mocks.requireAgentCreation.mockResolvedValue(undefined);
    mocks.allowedAgents.mockImplementation(async agents => agents);
    mocks.decideObjects.mockResolvedValue([{ allowed: true }, { allowed: true }]);
    mocks.readAssistantSkillView.mockResolvedValue({
      options: [],
      hasSkill: () => true,
      isSkillSelectable: () => true,
    });
    mocks.getStoredProduct.mockImplementation(async (_domain: string, _kind: string, id: string) => stored.get(id));
    mocks.upsertStoredProduct.mockImplementation(async (req: ProductStorageUpsertRequest) => {
      const prev = stored.get(req.id);
      const record: StoredProductRecord = {
        domainId: req.domainId,
        kind: req.kind,
        id: req.id,
        ownerId: prev ? prev.ownerId : req.ownerId,
        name: req.name,
        status: req.status ?? "ACTIVE",
        revision: prev ? prev.revision + 1 : 1,
        storageVersion: String(prev ? prev.revision + 1 : 1),
        createdAt: prev?.createdAt ?? NOW,
        updatedAt: NOW,
        definition: structuredClone(req.definition),
        references: structuredClone(req.references),
      };
      stored.set(req.id, record);
      return { record, created: !prev };
    });
  });

  it("creates, idempotently replays, and updates agents with expectedRevision, firstPublication, and domain skill edges only", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const delegateId = "22222222-2222-4222-8222-222222222222";
    stored.set(delegateId, agentRecord(delegateId, "Delegate", { ownerId: null }));

    const input = {
      name: "Ops Helper",
      description: "Helps ops",
      icon: null,
      enabled: true,
      systemPrompt: "Assist operators",
      engine: "pi" as const,
      modelSelection: { modelId: null },
      skills: [{ namespace: { kind: "domain" as const, domainId: owner.domainId }, name: "ops-runbook" }],
      classNames: [],
      enabledMcpServiceIds: [],
      delegationTargets: [{ providerId: "workbench", agentId: delegateId }],
      sortOrder: 5,
      executionUserId: null,
      publicationAccess: { kind: "domain" as const },
    };

    const created = await createAgentDefinition(id, input, owner, credentials);
    expect(created.id).toBe(id);
    expect(created.name).toBe("Ops Helper");
    expect(mocks.upsertStoredProduct).toHaveBeenCalledWith(expect.objectContaining({
      domainId: owner.domainId,
      kind: "AGENT",
      id,
      expectedRevision: 0,
      firstPublication: { access: "domain", policyId: null },
      references: [{ targetKind: "SKILL", targetId: "ops-runbook", usage: "agent.skill" }],
      enforceUserAuthorization: true,
    }), credentials);

    // Identical replay succeeds without another upsert; differing replay fails with 409 IDEMPOTENCY_CONFLICT.
    const replayed = await createAgentDefinition(id, input, owner, credentials);
    expect(replayed.id).toBe(id);
    expect(mocks.upsertStoredProduct).toHaveBeenCalledTimes(1);
    await expect(createAgentDefinition(id, { ...input, name: "Different" }, owner, credentials))
      .rejects.toMatchObject({ status: 409, code: "IDEMPOTENCY_CONFLICT" });

    // Edit increments revision and updates status to DISABLED.
    const updated = await saveAgentDefinition(id, { ...input, name: "Ops Helper v2", enabled: false, skills: [] }, owner, credentials);
    expect(updated.name).toBe("Ops Helper v2");
    expect(updated.enabled).toBe(false);
    expect(stored.get(id)).toMatchObject({ revision: 2, status: "DISABLED", references: [] });
  });

  it("blocks deleting an agent referenced by visible and hidden projections without leaking unauthorized projection names", async () => {
    const agentId = "33333333-3333-4333-8333-333333333333";
    stored.set(agentId, agentRecord(agentId, "Sales Analyst"));

    const mixedUsedBy = emptyUsedBy({
      projections: [{ domainId: owner.domainId, id: "sales-overview-proj", name: "Sales Overview", builtin: false }],
      hiddenCounts: { panels: 0, projections: 1, components: 0, agents: 0 },
    });
    const hiddenOnlyUsedBy = emptyUsedBy({
      projections: [],
      hiddenCounts: { panels: 0, projections: 2, components: 0, agents: 0 },
    });

    mocks.deleteStoredProduct.mockImplementation(async (req: ProductStorageDeleteRequest) => {
      expect(req.enforceUserAuthorization).toBe(true);
      throw new BackendResponseError(409, JSON.stringify({
        code: "OBJECT_IN_USE",
        message: "Product is in use",
        usedBy: mixedUsedBy,
      }));
    });
    mocks.readStoredProductUsedBy.mockImplementation(async (req: ProductStorageUsedByRequest, creds: unknown) => {
      expect(req).toEqual({
        domainId: owner.domainId,
        targetKind: "AGENT",
        targetId: agentId,
        allDomains: false,
        filterByViewer: true,
      });
      expect(creds).toBeDefined();
      return mixedUsedBy;
    });

    await expect(deleteAgentDefinition(agentId, owner, { ...credentials, locale: "en" }))
      .rejects.toMatchObject({
        status: 409,
        code: "OBJECT_IN_USE",
        message: expect.stringContaining("Sales Overview"),
        details: {
          projections: [{ id: "sales-overview-proj", name: "Sales Overview" }],
          hiddenCount: 1,
        },
      });

    const host: PanelOperationHost = {
      locale: "zh-CN",
      initiator: { owner, credentials: { ...credentials, locale: "zh-CN" } },
      executor: { owner, credentials: { ...credentials, locale: "zh-CN" } },
      async request() { throw new Error("unexpected data-query call"); },
      async requestWorkbench(path, init) {
        if (init.method === "GET") {
          return Response.json({
            id: agentId,
            executionUserId: null,
            name: "Sales Analyst",
            description: "",
            icon: null,
            enabled: true,
            applicationId: "agents",
            engine: "pi",
            modelSelection: { modelId: null },
            skills: [],
            classNames: [],
            enabledMcpServiceIds: [],
            delegationTargets: null,
            sortOrder: 10,
            systemPrompt: "Analyze sales",
          });
        }
        if (init.method === "DELETE" && path.endsWith(agentId)) {
          try {
            await deleteAgentDefinition(agentId, owner, { ...credentials, locale: "zh-CN" });
            return new Response(null, { status: 204 });
          } catch (error) {
            const err = error as { status: number; code: string; message: string; details?: unknown };
            return Response.json(
              {
                error: { code: err.code, message: err.message },
                details: err.details,
                correlationId: "corr-1",
              },
              { status: err.status },
            );
          }
        }
        throw new Error(`Unexpected workbench call: ${init.method} ${path}`);
      },
    };

    const target = { kind: "object" as const, objectType: "platform:AgentDefinition", primaryKey: agentId };
    const impact = await agentDefinitionOperationOwner.calls!.impacts!.deleteDefinition!(host, [{ target, input: {} }]);
    expect(impact).toEqual({
      summary: "该智能体仍被以下投影引用，无法删除：Sales Overview和另外 1 处你看不到的引用。",
      objects: [{ target: { objectType: PRODUCT_PROJECTION, primaryKey: "sales-overview-proj" }, label: "Sales Overview" }],
      total: 2,
    });

    const receipt = await agentDefinitionOperationOwner.calls!.writes.deleteDefinition(host, target, {}, DELETE_AGENT);
    expect(receipt).toEqual({
      kind: "refusal",
      code: "OBJECT_IN_USE",
      message: "该智能体仍被以下投影引用，无法删除：Sales Overview和另外 1 处你看不到的引用。",
      details: {
        projections: [{ id: "sales-overview-proj", name: "Sales Overview" }],
        hiddenCount: 1,
      },
    });

    // When all referencing projections are hidden from the viewer, no names or object IDs are surfaced.
    mocks.deleteStoredProduct.mockRejectedValueOnce(new BackendResponseError(409, JSON.stringify({
      code: "OBJECT_IN_USE",
      message: "Product is in use",
      usedBy: hiddenOnlyUsedBy,
    })));
    mocks.readStoredProductUsedBy.mockResolvedValueOnce(hiddenOnlyUsedBy);

    await expect(deleteAgentDefinition(agentId, owner, { ...credentials, locale: "zh-CN" }))
      .rejects.toMatchObject({
        status: 409,
        code: "OBJECT_IN_USE",
        message: "该智能体仍被引用，无法删除。",
        details: { projections: [], hiddenCount: 2 },
      });

    const hiddenImpact = await agentDefinitionOperationOwner.calls!.impacts!.deleteDefinition!(host, [{ target, input: {} }]);
    expect(hiddenImpact).toEqual({
      summary: "该智能体仍被引用，无法删除。",
      objects: [],
      total: 2,
    });
  });
});
