import { once } from "node:events";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { DELETE_AGENT } from "@ontomato/contracts/panel-client-requests";
import { PRODUCT_PROJECTION } from "@ontomato/contracts/platform-object-identifiers";
import type { ProductStorageFirstPublication } from "@ontomato/contracts/java-product-storage";
import { config } from "../../../config/application";
import { createFakeJavaProductStorage } from "../../../__tests__/fixtures/java-product-storage";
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

import {
  createAgentDefinition,
  deleteAgentDefinition,
  saveAgentDefinition,
} from "../definitions";
import { agentDefinitionOperations } from "../definition-operation-owner";

const owner = { domainId: "dom-1", userId: "user-1" };
const credentials = { token: "user-token", locale: "en" };

describe("agent definitions via Java unified storage", () => {
  const previousQueryUrl = config.dataQuery.baseUrl;
  const fakeStorage = createFakeJavaProductStorage();
  const recordedPublications: Array<{ id: string; firstPublication?: ProductStorageFirstPublication | null }> = [];
  let server: Server;

  beforeAll(async () => {
    const app = express();
    app.use(express.json());
    fakeStorage.mount(app, {
      token: "agent-def-token",
      onUpsert: (_req, event) => {
        recordedPublications.push({ id: event.record.id, firstPublication: event.firstPublication });
      },
    });
    server = app.listen(0, "127.0.0.1");
    await once(server, "listening");
    config.dataQuery.baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "agent-def-token");
  });

  afterAll(async () => {
    config.dataQuery.baseUrl = previousQueryUrl;
    vi.unstubAllEnvs();
    server.closeAllConnections();
    await new Promise<void>(resolve => server.close(() => resolve()));
  });

  beforeEach(() => {
    vi.clearAllMocks();
    fakeStorage.clear();
    recordedPublications.length = 0;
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
  });

  it("creates, idempotently replays, and updates agents with expectedRevision, firstPublication, and domain skill edges only", async () => {
    const id = "11111111-1111-4111-8111-111111111111";
    const delegateId = "22222222-2222-4222-8222-222222222222";
    fakeStorage.seed({
      domainId: owner.domainId,
      kind: "AGENT",
      id: delegateId,
      ownerId: null,
      name: "Delegate",
      status: "ACTIVE",
      definition: {
        kind: "regular",
        name: "Delegate",
        description: "",
        icon: null,
        enabled: true,
        systemPrompt: null,
        engine: "pi",
        modelSelection: { modelId: null },
        skills: [],
        classNames: [],
        enabledMcpServiceIds: [],
        delegationTargets: [],
        sortOrder: 0,
        applicationId: "agents",
        executionUserId: null,
        modelReferenceMigrated: true,
      },
    });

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
    expect(recordedPublications).toContainEqual({
      id,
      firstPublication: { access: "domain", policyId: null },
    });

    // Only domain skill edge is emitted; delegationTargets produces no reference edge.
    const stored = fakeStorage.get(owner.domainId, "AGENT", id)!;
    expect(stored.revision).toBe(1);
    expect(stored.ownerId).toBe(owner.userId);
    expect(stored.status).toBe("ACTIVE");
    expect(stored.references).toEqual([{ targetKind: "SKILL", targetId: "ops-runbook", usage: "agent.skill" }]);

    // Identical replay succeeds without incrementing revision; differing replay fails with 409 IDEMPOTENCY_CONFLICT.
    const replayed = await createAgentDefinition(id, input, owner, credentials);
    expect(replayed.id).toBe(id);
    expect(fakeStorage.get(owner.domainId, "AGENT", id)?.revision).toBe(1);
    await expect(createAgentDefinition(id, { ...input, name: "Different" }, owner, credentials))
      .rejects.toMatchObject({ status: 409, code: "IDEMPOTENCY_CONFLICT" });

    // Edit increments revision and updates status to DISABLED.
    const updated = await saveAgentDefinition(id, { ...input, name: "Ops Helper v2", enabled: false, skills: [] }, owner, credentials);
    expect(updated.name).toBe("Ops Helper v2");
    expect(updated.enabled).toBe(false);
    const updatedStored = fakeStorage.get(owner.domainId, "AGENT", id)!;
    expect(updatedStored.revision).toBe(2);
    expect(updatedStored.status).toBe("DISABLED");
    expect(updatedStored.references).toEqual([]);
  });

  it("blocks deleting an agent referenced by projections with localized 409 OBJECT_IN_USE and reflects it in operation owner", async () => {
    const agentId = "33333333-3333-4333-8333-333333333333";
    fakeStorage.seed({
      domainId: owner.domainId,
      kind: "AGENT",
      id: agentId,
      ownerId: owner.userId,
      name: "Sales Analyst",
      status: "ACTIVE",
      definition: {
        kind: agentId,
        name: "Sales Analyst",
        description: "",
        icon: null,
        enabled: true,
        systemPrompt: "Analyze sales",
        engine: "pi",
        modelSelection: { modelId: null },
        skills: [],
        classNames: [],
        enabledMcpServiceIds: [],
        delegationTargets: null,
        sortOrder: 10,
        applicationId: "agents",
        executionUserId: null,
        modelReferenceMigrated: true,
      },
    });
    fakeStorage.seed({
      domainId: owner.domainId,
      kind: "PROJECTION",
      id: "sales-overview-proj",
      ownerId: owner.userId,
      name: "Sales Overview",
      status: "ACTIVE",
      definition: {
        name: "Sales Overview",
        conversationEntry: { target: { kind: "id", id: agentId } },
      },
    });

    await expect(deleteAgentDefinition(agentId, owner, { ...credentials, locale: "en" }))
      .rejects.toMatchObject({
        status: 409,
        code: "OBJECT_IN_USE",
        message: expect.stringContaining("Sales Overview"),
        details: { projections: [{ id: "sales-overview-proj", name: "Sales Overview" }] },
      });

    await expect(deleteAgentDefinition(agentId, owner, { ...credentials, locale: "zh-CN" }))
      .rejects.toMatchObject({
        status: 409,
        code: "OBJECT_IN_USE",
        message: expect.stringContaining("Sales Overview"),
        details: { projections: [{ id: "sales-overview-proj", name: "Sales Overview" }] },
      });

    // Operation owner inspectDelete surfaces the referencing projection, and deleteDefinition passes through the refusal.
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

    const deleteOp = agentDefinitionOperations.find(op => op.handlerRef === DELETE_AGENT)!;
    const target = { kind: "object" as const, objectType: "platform:AgentDefinition", primaryKey: agentId };
    const impact = await deleteOp.inspectImpact!.inspect(host, [{ target, input: {} }]);
    expect(impact).toEqual({
      summary: "该智能体仍被以下投影引用，无法删除：Sales Overview。",
      objects: [{ target: { objectType: PRODUCT_PROJECTION, primaryKey: "sales-overview-proj" }, label: "Sales Overview" }],
      total: 1,
    });

    const receipt = await deleteOp.execute(host, target as never, {}, DELETE_AGENT);
    expect(receipt).toEqual({
      kind: "refusal",
      code: "OBJECT_IN_USE",
      message: "该智能体仍被以下投影引用，无法删除：Sales Overview。",
      details: { projections: [{ id: "sales-overview-proj", name: "Sales Overview" }] },
    });

    // Once the projection is removed, deletion succeeds.
    fakeStorage.deleteRaw(owner.domainId, "PROJECTION", "sales-overview-proj");
    await deleteAgentDefinition(agentId, owner, credentials);
    expect(fakeStorage.get(owner.domainId, "AGENT", agentId)).toBeUndefined();
  });
});
