import { describe, expect, it, vi } from "vitest";
import type { AssistantAgentDefinition } from "@ontomato/contracts/assistant-chat";
import { AGENT_DEFINITION } from "@ontomato/contracts/panel-client-requests";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { prepareAgentDefinitionFormFromFacts } from "../definition-form";
import { presetAgentDefinitions } from "../preset-definitions";
import { defaultSystemPrompt } from "../prompts";
import { assistantDescription, assistantName } from "../labels";

vi.mock("../skills", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../skills")>();
  return {
    ...actual,
    readAssistantSkillView: vi.fn(async () => ({
      options: [],
      hasSkill: () => true,
      isSkillSelectable: () => true,
    })),
  };
});

const owner = { domainId: "domain-a", userId: "user-1" };
const credentials = { token: "token", locale: "zh-CN" };
const facts = {
  editable: true,
  canSetExecutionUser: true,
  modelChoices: { options: [] },
  modelAllowed: true,
  reasoningAllowed: true,
};

function storedDefinition(overrides: Partial<AssistantAgentDefinition> = {}): AssistantAgentDefinition {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    executionUserId: null,
    name: "Custom name",
    description: "Custom description",
    icon: null,
    enabled: true,
    applicationId: "agents",
    engine: "pi",
    modelSelection: { modelId: "deepseek-chat" },
    skills: [],
    classNames: [],
    enabledMcpServiceIds: [],
    delegationTargets: null,
    sortOrder: 0,
    systemPrompt: "Custom prompt",
    ...overrides,
  };
}

describe("agent definition form defaultValue rules", () => {
  it("omits defaultValue from every field on the create form", async () => {
    const prepared = prepareAgentDefinitionFormFromFacts(
      { target: { kind: "draft" }, changedField: null },
      undefined,
      owner,
      credentials,
    );
    const form = await prepared.present(facts);

    expect(form.fields.some((field) => field.defaultValue !== undefined)).toBe(false);
  });

  it("declares only the real follow-domain-default modelSelection default when editing a custom agent", async () => {
    const definition = storedDefinition();
    const prepared = prepareAgentDefinitionFormFromFacts(
      { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: definition.id }, changedField: null },
      definition,
      owner,
      credentials,
      "custom",
    );
    const form = await prepared.present(facts);

    const defaultsByPath = Object.fromEntries(
      form.fields
        .filter((field) => field.defaultValue !== undefined)
        .map((field) => [field.path, field.defaultValue]),
    );
    expect(defaultsByPath).toEqual({
      "/modelSelection": { modelId: null },
    });
  });

  it.each(["regular", "analysis", "knowledge-governance"] as const)(
    "declares real shipped preset defaults and no empty defaults when editing preset agent %s",
    async (kind) => {
      const preset = presetAgentDefinitions[kind];
      const definition = storedDefinition({
        name: "Renamed preset",
        description: "Edited description",
        systemPrompt: "Edited prompt",
        enabled: false,
      });
      const prepared = prepareAgentDefinitionFormFromFacts(
        { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: definition.id }, changedField: null },
        definition,
        owner,
        credentials,
        kind,
      );
      const form = await prepared.present(facts);
      const byPath = new Map(form.fields.map((field) => [field.path, field]));

      expect(byPath.get("/name")?.defaultValue).toBe(assistantName({ kind, name: preset.name }, "zh-CN"));
      expect(byPath.get("/description")?.defaultValue).toBe(assistantDescription({ kind, description: preset.description }, "zh-CN"));
      expect(byPath.get("/enabled")?.defaultValue).toBe(true);
      expect(byPath.get("/engine")?.defaultValue).toBe("pi");
      expect(byPath.get("/modelSelection")?.defaultValue).toEqual({ modelId: null });
      expect(byPath.get("/systemPrompt")?.defaultValue).toBe(defaultSystemPrompt(kind, "zh-CN"));
      expect(byPath.get("/skills")?.defaultValue).toEqual(preset.skills);

      if (preset.delegationTargets.length > 0) {
        expect(byPath.get("/delegationTargets")?.defaultValue).toEqual([{ providerId: "ontology", agentId: RETRIEVAL_AGENT_ID }]);
      } else {
        expect(byPath.get("/delegationTargets")?.defaultValue).toBeUndefined();
      }

      for (const emptyPath of ["/icon", "/enabledMcpServiceIds", "/executionUserId", "/classNames"]) {
        expect(byPath.get(emptyPath)?.defaultValue).toBeUndefined();
      }
    },
  );
});
