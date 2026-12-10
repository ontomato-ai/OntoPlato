import { once } from "node:events";
import type { Server } from "node:http";
import type { AddressInfo } from "node:net";
import express from "express";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { assistantSkillInputSchema } from "@ontomato/contracts/assistant-chat";
import { platformSkillRef, runtimeSkillRefSchema } from "@ontomato/contracts/agent-runtime-skills";
import { config } from "../../../config/application";
import { createFakeJavaProductStorage } from "../../../__tests__/fixtures/java-product-storage";
import {
  AgentSkillReferenceCleanupError,
  listAnalysisAgentSkillReferences,
  removeAnalysisAgentSkillReferences,
  resolveAssistantSkillReferences,
} from "../skill-references";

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

describe("skill reference lookup and removal via Java unified storage", () => {
  const previousQueryUrl = config.dataQuery.baseUrl;
  const fakeStorage = createFakeJavaProductStorage();
  let server: Server;
  let failUpsertForAgentId: string | null = null;

  beforeAll(async () => {
    const app = express();
    app.use(express.json());
    app.post("/internal/product-storage/upsert", (req, res, next) => {
      if (failUpsertForAgentId && (req.body as { id?: string }).id === failUpsertForAgentId) {
        res.status(409).json({ code: "REVISION_CONFLICT", message: "Concurrent edit" });
        return;
      }
      next();
    });
    fakeStorage.mount(app, { token: "skill-ref-token" });
    server = app.listen(0, "127.0.0.1");
    await once(server, "listening");
    config.dataQuery.baseUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
    vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "skill-ref-token");
  });

  afterAll(async () => {
    config.dataQuery.baseUrl = previousQueryUrl;
    vi.unstubAllEnvs();
    server.closeAllConnections();
    await new Promise<void>(resolve => server.close(() => resolve()));
  });

  beforeEach(() => {
    fakeStorage.clear();
    failUpsertForAgentId = null;
  });

  function seedAgent(id: string, name: string, skills: unknown[]) {
    fakeStorage.seed({
      domainId: "dom-1",
      kind: "AGENT",
      id,
      ownerId: "user-1",
      name,
      status: "ACTIVE",
      definition: {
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
        modelReferenceMigrated: true,
      },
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
    expect(fakeStorage.get("dom-1", "AGENT", a1)?.references).toEqual([
      { targetKind: "SKILL", targetId: "kept-skill", usage: "agent.skill" },
    ]);
    expect(fakeStorage.get("dom-1", "AGENT", a3)?.references).toEqual([
      { targetKind: "SKILL", targetId: "doomed-skill", usage: "agent.skill" },
    ]);

    // Clearing the failure allows finishing the remaining agents.
    failUpsertForAgentId = null;
    expect(await removeAnalysisAgentSkillReferences("dom-1", "doomed-skill")).toBe(2);
    expect(fakeStorage.get("dom-1", "AGENT", a2)?.references).toEqual([]);
    expect(fakeStorage.get("dom-1", "AGENT", a3)?.references).toEqual([]);
  });
});
