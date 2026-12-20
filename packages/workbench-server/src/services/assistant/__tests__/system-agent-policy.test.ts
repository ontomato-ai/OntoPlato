import { describe, expect, it } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import {
  agentDefinitionCategory,
  agentDelegationProviderId,
  enforceSystemAgentUpdateLocks,
  isSystemAgentKind,
  mergeSystemAgentSkills,
  supportedCallbacksForAgent,
  systemAgentDeletionRestriction,
  systemAgentFieldLock,
  systemAgentPrompt,
  systemAgentBuiltInSkills,
} from "../system-agent-policy";
import { RETRIEVAL_BUILT_IN_SKILLS, RETRIEVAL_KIND } from "../preset-definitions";
import { assistantDescription, assistantName, storedAssistantDescription, storedAssistantName } from "../labels";

describe("system-agent-policy", () => {
  it("keeps the optional modeling agent distinct from shared and retrieval agents", async () => {
    expect(agentDefinitionCategory("gewu-modeling")).toBe("system");
    expect(agentDelegationProviderId("gewu-modeling")).toBe("workbench");
    const builtIns = await systemAgentBuiltInSkills("gewu-modeling");
    expect(builtIns.map(skill => skill.name)).toEqual([
      "ontoplato-page-operator", "gewu-ontology-modeling", "gewu-ontology-direct-mapping",
      "gewu-ontology-incremental-modeling", "gewu-mapping-rule-design", "gewu-ontology-modeling-report",
    ]);
    expect(builtIns.filter(skill => skill.preload).map(skill => skill.name)).toEqual(["gewu-ontology-modeling"]);
  });

  it("recognizes system agent kinds and maps category and provider", () => {
    expect(isSystemAgentKind("app-builder")).toBe(true);
    expect(isSystemAgentKind("ops-diagnosis")).toBe(true);
    expect(isSystemAgentKind(RETRIEVAL_KIND)).toBe(true);
    expect(isSystemAgentKind("regular")).toBe(false);
    expect(isSystemAgentKind("custom-uuid")).toBe(false);

    expect(agentDefinitionCategory("app-builder")).toBe("system");
    expect(agentDefinitionCategory("ops-diagnosis")).toBe("system");
    expect(agentDefinitionCategory(RETRIEVAL_KIND)).toBe("system");
    expect(agentDefinitionCategory("regular")).toBe("preset");
    expect(agentDefinitionCategory("custom")).toBe("custom");

    expect(agentDelegationProviderId(RETRIEVAL_KIND)).toBe("ontology");
    expect(agentDelegationProviderId("app-builder")).toBe("workbench");
    expect(agentDelegationProviderId("ops-diagnosis")).toBe("workbench");
    expect(agentDelegationProviderId("regular")).toBe("workbench");
  });

  it("locks only enabled and systemPrompt fields and deletion", () => {
    expect(systemAgentFieldLock("retrieval", "enabled", "en")).toMatchObject({ readOnly: true });
    expect(systemAgentFieldLock("retrieval", "systemPrompt", "en")).toMatchObject({ readOnly: true });
    expect(systemAgentFieldLock("retrieval", "name", "en")).toBeUndefined();
    expect(systemAgentFieldLock("retrieval", "skills", "en")).toBeUndefined();
    expect(systemAgentFieldLock("regular", "enabled", "en")).toBeUndefined();

    expect(systemAgentDeletionRestriction("retrieval", "en")).toBeTruthy();
    expect(systemAgentDeletionRestriction("app-builder", "en")).toBeTruthy();
    expect(systemAgentDeletionRestriction("ops-diagnosis", "en")).toBeTruthy();
    expect(systemAgentDeletionRestriction("regular", "en")).toBeUndefined();
  });

  it("rejects disabling, prompt edits, and removing built-in skills while storing only extra skills", () => {
    const builtIn = [...RETRIEVAL_BUILT_IN_SKILLS];
    const domainExtra = { namespace: { kind: "domain" as const, domainId: "d1" }, name: "sales-rules", preload: true };
    const platformExtra = { ...platformSkillRef("ontoplato-chart"), preload: false };

    expect(() => enforceSystemAgentUpdateLocks("retrieval", {
      enabled: false,
      currentSystemPrompt: "Platform prompt",
      builtInSkills: builtIn,
    }, "en")).toThrow(/cannot be disabled/i);

    expect(() => enforceSystemAgentUpdateLocks("retrieval", {
      systemPrompt: "User edited prompt",
      currentSystemPrompt: "Platform prompt",
      builtInSkills: builtIn,
    }, "en")).toThrow(/managed by the platform/i);

    expect(() => enforceSystemAgentUpdateLocks("retrieval", {
      skills: [builtIn[0]!, domainExtra],
      currentSystemPrompt: "Platform prompt",
      builtInSkills: builtIn,
    }, "en")).toThrow(/built-in skills/i);

    const { extraSkills } = enforceSystemAgentUpdateLocks("retrieval", {
      enabled: true,
      systemPrompt: "Platform prompt",
      skills: [...builtIn, domainExtra, platformExtra],
      currentSystemPrompt: "Platform prompt",
      builtInSkills: builtIn,
    }, "en");
    expect(extraSkills).toEqual([domainExtra, platformExtra]);

    // When a future release adds a new built-in skill, merging keeps domain extras intact.
    const nextReleaseBuiltIns = [...builtIn, { ...platformSkillRef("ontoplato-next-release"), preload: true }];
    const merged = mergeSystemAgentSkills(nextReleaseBuiltIns, extraSkills!);
    expect(merged).toEqual([...nextReleaseBuiltIns, domainExtra, platformExtra]);
  });

  it("localizes presets and system agents only when stored values match shipped defaults", () => {
    const shippedRetrieval = {
      id: RETRIEVAL_AGENT_ID,
      kind: "retrieval",
      name: "Data retrieval",
      description: "Answer a data question using the ontology",
    };
    expect(assistantName(shippedRetrieval, "zh-CN")).toBe("取数员");
    expect(assistantDescription(shippedRetrieval, "zh-CN")).toBe("为问数和分析检索域内数据。");

    const renamedRetrieval = {
      ...shippedRetrieval,
      name: "财务取数助手",
      description: "只查财务域核心报表",
    };
    expect(assistantName(renamedRetrieval, "zh-CN")).toBe("财务取数助手");
    expect(assistantName(renamedRetrieval, "en")).toBe("财务取数助手");
    expect(assistantDescription(renamedRetrieval, "en")).toBe("只查财务域核心报表");

    // Submitting back the displayed localized default normalizes back to the shipped English default.
    expect(storedAssistantName(shippedRetrieval, "取数员", "zh-CN")).toBe("Data retrieval");
    expect(storedAssistantName(shippedRetrieval, "财务取数助手", "zh-CN")).toBe("财务取数助手");
    const regularShipped = {
      kind: "regular",
      description: "General-purpose assistant for everyday questions, writing, and analysis",
    };
    expect(storedAssistantDescription(regularShipped, assistantDescription(regularShipped, "zh-CN"), "zh-CN"))
      .toBe("General-purpose assistant for everyday questions, writing, and analysis");
  });

  it("restricts retrieval agent supported callbacks to ontology-host capabilities", () => {
    const retrievalCallbacks = supportedCallbacksForAgent(RETRIEVAL_KIND);
    expect(retrievalCallbacks.has("retrieval")).toBe(true);
    expect(retrievalCallbacks.has("retrieval-session")).toBe(true);
    expect(retrievalCallbacks.has("page-control")).toBe(false);
    expect(retrievalCallbacks.has("knowledge-submit")).toBe(false);
    expect(retrievalCallbacks.has("governance")).toBe(false);
    expect(retrievalCallbacks.has("diagnosis-evidence")).toBe(false);

    const workbenchCallbacks = supportedCallbacksForAgent("ops-diagnosis");
    expect(workbenchCallbacks.has("page-control")).toBe(true);
    expect(workbenchCallbacks.has("diagnosis-evidence")).toBe(true);
    expect(workbenchCallbacks.has("retrieval-session")).toBe(false);
  });

  it("returns a static platform prompt for ops-diagnosis without runtime timestamps", async () => {
    const prompt = await systemAgentPrompt("ops-diagnosis", "zh-CN", async () => "");
    expect(prompt).toContain("ontoplato-ops-diagnosis");
    expect(prompt).not.toContain("Current server time");
    expect(prompt).not.toContain("ISO time:");
    expect(await systemAgentPrompt("ops-diagnosis", "en", async () => "")).toBe(prompt);
  });
});
