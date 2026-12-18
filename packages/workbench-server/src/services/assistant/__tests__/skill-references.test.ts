import { beforeEach, describe, expect, it, vi } from "vitest";
import { assistantSkillInputSchema } from "@ontomato/contracts/assistant-chat";
import { platformSkillRef, runtimeSkillRefSchema } from "@ontomato/contracts/agent-runtime-skills";
import type {
  ProductStorageUpsertRequest,
  ProductStorageUsedByRequest,
  StoredProductRecord,
} from "@ontomato/contracts/java-product-storage";
import { extractAgentReferenceEdges } from "@ontomato/contracts/product-reference-edges";
import { BackendResponseError } from "../../../utils/backend-client";

const mocks = vi.hoisted(() => ({
  getStoredProduct: vi.fn(),
  listStoredProducts: vi.fn(),
  upsertStoredProduct: vi.fn(),
  readStoredProductUsedBy: vi.fn(),
}));

vi.mock("../../../infrastructure/product-storage-client", async (importOriginal) => ({
  ...await importOriginal<typeof import("../../../infrastructure/product-storage-client")>(),
  getStoredProduct: mocks.getStoredProduct,
  listStoredProducts: mocks.listStoredProducts,
  upsertStoredProduct: mocks.upsertStoredProduct,
  readStoredProductUsedBy: mocks.readStoredProductUsedBy,
}));

import {
  AgentSkillReferenceCleanupError,
  listAnalysisAgentSkillReferences,
  removeAnalysisAgentSkillReferences,
  resolveAssistantSkillReferences,
} from "../skill-references";

const NOW = "2026-12-11T00:00:00.000Z";

describe("assistant skill ownership boundary", () => {
  it.each(["domain-a", "public"])(
    "resolves a domain-free input using the verified %s identity",
    (domainId) => {
      const input = assistantSkillInputSchema.parse({
        name: "local-analysis",
        namespace: { kind: "domain" },
      });
      const [resolved] = resolveAssistantSkillReferences([input], domainId);
      expect(runtimeSkillRefSchema.parse(resolved)).toEqual({
        name: "local-analysis",
        namespace: { kind: "domain", domainId },
      });
    },
  );

  it("preserves provider and matching full references from a definition read", () => {
    const skills = [
      { name: "assistant-report", namespace: { kind: "provider", provider: "workbench" } },
      { name: "local-analysis", namespace: { kind: "domain", domainId: "domain-a" } },
    ].map((skill) => assistantSkillInputSchema.parse(skill));
    expect(resolveAssistantSkillReferences(skills, "domain-a")).toEqual(skills);
  });

  it("rejects a foreign domain instead of letting the browser select it", () => {
    const foreign = assistantSkillInputSchema.parse({
      name: "local-analysis",
      namespace: { kind: "domain", domainId: "domain-b" },
    });
    expect(() => resolveAssistantSkillReferences([foreign], "domain-a"))
      .toThrow(expect.objectContaining({ status: 400, code: "SKILL_NOT_FOUND" }));
  });
});

describe("skill reference lookup and removal via thin product-storage-client stubs", () => {
  const agents = new Map<string, StoredProductRecord>();
  let failUpsertForAgentId: string | null = null;

  beforeEach(() => {
    vi.clearAllMocks();
    agents.clear();
    failUpsertForAgentId = null;

    mocks.getStoredProduct.mockImplementation(async (_domain: string, _kind: string, id: string) => agents.get(id));
    mocks.listStoredProducts.mockImplementation(async () => {
      const items = [...agents.values()];
      return { items, total: items.length };
    });
    mocks.readStoredProductUsedBy.mockImplementation(async (req: ProductStorageUsedByRequest) => ({
      applications: [],
      frames: [],
      panels: [],
      projections: [],
      objectDetails: [],
      components: [],
      agents: [...agents.values()]
        .filter(record => (record.references ?? []).some(e => e.targetKind === req.targetKind && e.targetId === req.targetId))
        .map(record => ({ domainId: record.domainId, id: record.id, name: record.name }))
        .sort((a, b) => a.id.localeCompare(b.id)),
      hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
    }));
    mocks.upsertStoredProduct.mockImplementation(async (req: ProductStorageUpsertRequest) => {
      if (failUpsertForAgentId === req.id) {
        throw new BackendResponseError(409, JSON.stringify({ code: "REVISION_CONFLICT", message: "Concurrent edit" }));
      }
      const prev = agents.get(req.id)!;
      const updated: StoredProductRecord = {
        ...prev,
        name: req.name,
        status: req.status ?? prev.status,
        revision: prev.revision + 1,
        scope: "domain" as const, storageVersion: String(prev.revision + 1),
        definition: structuredClone(req.definition),
        references: structuredClone(req.references),
      };
      agents.set(req.id, updated);
      return { record: updated, created: false };
    });
  });

  function seedAgent(id: string, name: string, skills: unknown[]) {
    const definition = {
      kind: id,
      name,
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "Prompt",
      engine: "pi",
      modelSelection: { modelId: null },
      skills,
      classNames: [],
      enabledMcpServiceIds: [],
      delegationTargets: null,
      sortOrder: 0,
      applicationId: "agents",
      executionUserId: null,
    };
    agents.set(id, {
      domainId: "dom-1",
      kind: "AGENT",
      id,
      ownerId: "user-1",
      name,
      status: "ACTIVE",
      revision: 1,
      scope: "domain" as const, storageVersion: "1",
      createdAt: NOW,
      updatedAt: NOW,
      definition,
      references: extractAgentReferenceEdges(definition),
    });
  }

  it("lists domain skill references via used-by and platform skill references via channel agents", async () => {
    const a1 = "11111111-1111-4111-8111-111111111111";
    const a2 = "22222222-2222-4222-8222-222222222222";
    const domainSkill = { namespace: { kind: "domain" as const, domainId: "dom-1" }, name: "sales-helper" };
    const platformSkill = platformSkillRef("ontoplato-chart");
    seedAgent(a1, "Sales Bot", [domainSkill, platformSkill]);
    seedAgent(a2, "Chart Bot", [platformSkill]);

    expect(await listAnalysisAgentSkillReferences("dom-1", domainSkill)).toEqual([
      { id: a1, name: "Sales Bot", usesAnalysis: true, usesVisualization: false },
    ]);
    expect(await listAnalysisAgentSkillReferences("dom-1", platformSkill)).toEqual([
      { id: a2, name: "Chart Bot", usesAnalysis: true, usesVisualization: false },
      { id: a1, name: "Sales Bot", usesAnalysis: true, usesVisualization: false },
    ]);
  });

  it("removes domain skill references and recomputes reference edges, stopping immediately on first failure", async () => {
    const a1 = "11111111-1111-4111-8111-111111111111";
    const a2 = "22222222-2222-4222-8222-222222222222";
    const a3 = "33333333-3333-4333-8333-333333333333";
    const targetSkill = { namespace: { kind: "domain" as const, domainId: "dom-1" }, name: "doomed-skill" };
    const keptSkill = { namespace: { kind: "domain" as const, domainId: "dom-1" }, name: "kept-skill" };
    seedAgent(a1, "Alpha", [targetSkill, keptSkill]);
    seedAgent(a2, "Beta", [targetSkill]);
    seedAgent(a3, "Gamma", [targetSkill]);

    failUpsertForAgentId = a2;
    let caught: unknown;
    try {
      await removeAnalysisAgentSkillReferences("dom-1", "doomed-skill");
    } catch (error) {
      caught = error;
    }
    expect(caught).toBeInstanceOf(AgentSkillReferenceCleanupError);
    const cleanupError = caught as AgentSkillReferenceCleanupError;
    expect(cleanupError.cleanedAgents).toEqual([{ id: a1, name: "Alpha" }]);
    expect(cleanupError.failedAgent).toEqual({ id: a2, name: "Beta" });
    expect(cleanupError.reason).toContain("Concurrent edit");

    // Alpha was cleaned and its references recomputed; Gamma was NOT touched after Beta failed.
    expect(agents.get(a1)?.references).toEqual([
      { targetKind: "SKILL", targetId: "kept-skill", usage: "agent.skill" },
    ]);
    expect(agents.get(a3)?.references).toEqual([
      { targetKind: "SKILL", targetId: "doomed-skill", usage: "agent.skill" },
    ]);

    // Clearing the failure allows finishing the remaining agents.
    failUpsertForAgentId = null;
    expect(await removeAnalysisAgentSkillReferences("dom-1", "doomed-skill")).toBe(2);
    expect(agents.get(a2)?.references).toEqual([]);
    expect(agents.get(a3)?.references).toEqual([]);
  });
});
