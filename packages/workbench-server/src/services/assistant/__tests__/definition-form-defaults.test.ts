import { beforeEach, describe, expect, it, vi } from "vitest";
import type { AssistantAgentDefinition } from "@ontomato/contracts/assistant-chat";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { AGENT_DEFINITION } from "@ontomato/contracts/panel-client-requests";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { prepareAgentDefinitionFormFromFacts } from "../definition-form";
import { presetAgentDefinitions } from "../preset-definitions";
import { defaultSystemPrompt } from "../prompts";
import { readAssistantSkillView } from "../skills";
import { findPanelFormOption } from "@ontomato/contracts/form-fields";
import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { assistantDescription, assistantName, storedAssistantDescription, storedAssistantName } from "../labels";

const engineCatalogMock = vi.hoisted(() => ({
  readEngineCatalog: vi.fn(),
}));

vi.mock("../../../platform/agent-runtime/engine-selection", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../platform/agent-runtime/engine-selection")>();
  return {
    ...actual,
    readEngineCatalog: engineCatalogMock.readEngineCatalog,
  };
});

const mockPublicSkill = (name: string, config: { selectionScope: "all" | "system-only"; callbacks: readonly string[] }) => ({
  skill: platformSkillRef(name),
  source: { kind: "public" as const, path: `/skills/${name}` },
  config,
});

const defaultMockRegistryEntries = [
  mockPublicSkill("ontoplato-chart", { selectionScope: "all", callbacks: [] }),
  mockPublicSkill("ontoplato-analyst", { selectionScope: "all", callbacks: [] }),
  mockPublicSkill("ontoplato-capability-builder", { selectionScope: "all", callbacks: [] }),
  mockPublicSkill("ontoplato-ops-diagnosis", { selectionScope: "all", callbacks: ["diagnosis-evidence"] }),
  mockPublicSkill("ontoplato-app-builder", { selectionScope: "system-only", callbacks: [] }),
  mockPublicSkill("ontoplato-data-retrieval", { selectionScope: "all", callbacks: ["retrieval-session"] }),
  {
    skill: { namespace: { scope: "domain", domainId: "domain-a" }, name: "custom-domain-skill" },
    source: { kind: "domain" as const, revision: 1 },
    config: { selectionScope: "all" as const, callbacks: [] as const },
  },
];

const expectedRegularDefaultSkills = [
  { ...platformSkillRef("ontoplato-analyst"), preload: true },
  platformSkillRef("ontoplato-capability-builder"),
  platformSkillRef("ontoplato-chart"),
  platformSkillRef("ontoplato-ops-diagnosis"),
];

vi.mock("../skills", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../skills")>();
  return {
    ...actual,
    readAssistantSkillView: vi.fn(async () => ({
      options: [],
      hasSkill: () => true,
      isSkillSelectable: () => true,
      registry: { getSkills: () => defaultMockRegistryEntries },
    })),
  };
});

const owner = { domainId: "domain-a", userId: "user-1" };
const credentials = { token: "token", locale: "zh-CN" };
const facts = {
  editable: true,
  canSetExecutionUser: true,
  modelChoices: { options: [] },
  knowledgeSpaceOptions: [],
  modelAllowed: true,
  reasoningAllowed: true,
  firstPublicationOptions: {
    defaultKind: "self" as const,
    canSelectPolicy: false,
    fieldLabel: "首次发布访问范围",
    fieldHelp: "选择创建后允许谁使用",
    policyFieldLabel: "指定策略",
    policyFieldPlaceholder: "请选择策略",
    noPoliciesHelp: "暂无可选策略",
    options: [
      { kind: "self" as const, label: "仅自己", description: null, disabled: false, disabledReason: null },
      { kind: "domain" as const, label: "本域全员", description: null, disabled: false, disabledReason: null },
    ],
    policies: [],
  },
};

function storedDefinition(overrides: Partial<AssistantAgentDefinition> = {}): AssistantAgentDefinition {
  return {
    id: "11111111-1111-4111-8111-111111111111",
    executionUserId: null,
    name: "Custom name",
    description: "Custom description",
    icon: null,
    enabled: true,
    showInAgentPicker: true,
    applicationId: "agents",
    engine: "pi",
    modelSelection: { modelId: "deepseek-chat" },
    skills: [],
    classNames: [],
    knowledgeSpaceIds: [],
    enabledMcpServiceIds: [],
    delegationTargets: null,
    starterPrompts: [],
    sortOrder: 0,
    systemPrompt: "Custom prompt",
    ...overrides,
  };
}

describe("agent definition form defaultValue rules", () => {
  beforeEach(() => {
    engineCatalogMock.readEngineCatalog.mockResolvedValue({
      defaultEngine: "pi",
      engines: [
        { id: "pi", displayName: "PI" },
        { id: "codex", displayName: "Codex" },
      ],
    });
  });

  it("declares only defaults the form contract admits on the create form", async () => {
    const prepared = prepareAgentDefinitionFormFromFacts(
      { target: { kind: "draft" }, changedField: null },
      undefined,
      owner,
      credentials,
    );
    const form = await prepared.present(facts);

    // Whether a create form offers "Reset to default" is the platform form's decision, not this owner's.
    expect(panelFormDescriptionSchema.parse(form)).toEqual(form);
    expect(form.values.showInAgentPicker).toBe(true);
    expect(form.fields.find(field => field.path === "/showInAgentPicker")?.control.kind).toBe("switch");
    expect(Object.fromEntries(form.fields.filter((field) => field.defaultValue !== undefined).map((field) => [field.path, field.defaultValue])))
      .toEqual({ "/modelSelection": { modelId: null }, "/publicationAccess/kind": "self" });
  });

  it("matches the initial follow-domain-default modelSelection against owner options with and without a domain default", async () => {
    const prepared = prepareAgentDefinitionFormFromFacts(
      { target: { kind: "draft" }, changedField: null },
      undefined,
      owner,
      credentials,
    );
    expect(prepared.parameters.modelSelection).toEqual({ modelId: null });

    const configuredForm = await prepared.present({
      ...facts,
      modelChoices: {
        options: [
          { value: { modelId: null }, label: "跟随域默认（deepseek-flash · 低）", description: null, disabled: false, disabledReason: null },
          { value: { modelId: "deepseek-flash" }, label: "默认（不发送）", description: null, disabled: false, disabledReason: null, groupPath: ["deepseek-flash"] },
        ],
      },
    });
    const configuredField = configuredForm.fields.find((field) => field.path === "/modelSelection");
    expect(configuredField?.control.kind).toBe("select");
    if (configuredField?.control.kind === "select") {
      const matched = findPanelFormOption(configuredField.control.options, configuredForm.values.modelSelection);
      expect(matched?.label).toBe("跟随域默认（deepseek-flash · 低）");
      expect(matched?.disabled).toBe(false);
    }
    expect(configuredField?.warning).toBeUndefined();

    const unsetForm = await prepared.present({
      ...facts,
      modelChoices: {
        options: [
          { value: { modelId: null }, label: "跟随域默认（本域尚未设置默认模型）", description: null, disabled: false, disabledReason: null },
        ],
        warning: "本域尚未设置默认模型，请前往「系统设置 → 模型」设置，或在此直接选择具体模型。",
      },
    });
    const unsetField = unsetForm.fields.find((field) => field.path === "/modelSelection");
    expect(unsetField?.refreshOnChange).toBe(true);
    expect(unsetField?.control.kind).toBe("select");
    if (unsetField?.control.kind === "select") {
      const matched = findPanelFormOption(unsetField.control.options, unsetForm.values.modelSelection);
      expect(matched?.label).toBe("跟随域默认（本域尚未设置默认模型）");
      expect(matched?.disabled).toBe(false);
    }
    expect(unsetField?.warning).toContain("系统设置 → 模型");

    // Switching from follow-default to an explicit model and back re-reads owner choices and toggles the unset hint.
    const switchedExplicit = prepareAgentDefinitionFormFromFacts(
      {
        target: { kind: "draft" },
        values: { ...unsetForm.values, modelSelection: { modelId: "deepseek-flash" } },
        changedField: "/modelSelection",
      },
      undefined,
      owner,
      credentials,
    );
    expect(switchedExplicit.parameters.modelSelection).toEqual({ modelId: "deepseek-flash" });
    const explicitForm = await switchedExplicit.present({
      ...facts,
      modelChoices: {
        options: [
          { value: { modelId: null }, label: "跟随域默认（本域尚未设置默认模型）", description: null, disabled: false, disabledReason: null },
          { value: { modelId: "deepseek-flash" }, label: "deepseek-flash", description: null, disabled: false, disabledReason: null },
        ],
      },
    });
    expect(explicitForm.fields.find((field) => field.path === "/modelSelection")?.warning).toBeUndefined();

    const switchedBack = prepareAgentDefinitionFormFromFacts(
      {
        target: { kind: "draft" },
        values: { ...explicitForm.values, modelSelection: { modelId: null } },
        changedField: "/modelSelection",
      },
      undefined,
      owner,
      credentials,
    );
    expect(switchedBack.parameters.modelSelection).toEqual({ modelId: null });
    const restoredForm = await switchedBack.present({
      ...facts,
      modelChoices: {
        options: [
          { value: { modelId: null }, label: "跟随域默认（本域尚未设置默认模型）", description: null, disabled: false, disabledReason: null },
          { value: { modelId: "deepseek-flash" }, label: "deepseek-flash", description: null, disabled: false, disabledReason: null },
        ],
        warning: "本域尚未设置默认模型，请前往「系统设置 → 模型」设置，或在此直接选择具体模型。",
      },
    });
    expect(restoredForm.fields.find((field) => field.path === "/modelSelection")?.warning).toContain("系统设置 → 模型");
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
      expect(panelFormDescriptionSchema.parse(form)).toEqual(form);
      const byPath = new Map(form.fields.map((field) => [field.path, field]));

      expect(byPath.get("/name")?.defaultValue).toBe(assistantName({ kind, name: preset.name }, "zh-CN"));
      expect(byPath.get("/description")?.defaultValue).toBe(assistantDescription({ kind, description: preset.description }, "zh-CN"));
      expect(byPath.get("/modelSelection")?.defaultValue).toEqual({ modelId: null });
      expect(byPath.get("/systemPrompt")?.defaultValue).toBe(defaultSystemPrompt(kind, "zh-CN"));
      expect(byPath.get("/skills")?.defaultValue).toEqual(
        kind === "regular" ? expectedRegularDefaultSkills : preset.skills,
      );
      expect(form.values.skills).toEqual([]);

      if (preset.delegationTargets.length > 0) {
        expect(byPath.get("/delegationTargets")?.defaultValue).toEqual([{ providerId: "ontology", agentId: RETRIEVAL_AGENT_ID }]);
      } else {
        expect(byPath.get("/delegationTargets")?.defaultValue).toBeUndefined();
      }

      // The shipped preset sets neither switch nor engine, so the form does not invent defaults for them.
      for (const emptyPath of ["/icon", "/starterPrompts", "/enabled", "/engine", "/enabledMcpServiceIds", "/executionUserId", "/classNames"]) {
        expect(byPath.get(emptyPath)?.defaultValue).toBeUndefined();
      }
      expect(byPath.get("/starterPrompts")).toMatchObject({
        section: "basics",
        control: { kind: "string-array" },
        required: false,
      });
    },
  );

  it("keeps a saved regular preset's custom skill selection and derives the same /skills defaultValue on open and model refresh", async () => {
    const skills = [platformSkillRef("ontoplato-chart")];
    const definition = storedDefinition({ skills });
    const opened = await prepareAgentDefinitionFormFromFacts(
      { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: definition.id }, changedField: null },
      definition, owner, credentials, "regular",
    ).present(facts);
    expect(opened.values.skills).toEqual(skills);
    expect(opened.fields.find((field) => field.path === "/skills")?.defaultValue).toEqual(expectedRegularDefaultSkills);

    const refreshed = await prepareAgentDefinitionFormFromFacts(
      {
        target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: definition.id },
        values: { ...opened.values, modelSelection: { modelId: "deepseek-chat" } },
        changedField: "/modelSelection",
      },
      definition, owner, credentials, "regular",
    ).present(facts);
    expect(refreshed.fields.find((field) => field.path === "/skills")?.defaultValue).toEqual(expectedRegularDefaultSkills);

    vi.mocked(readAssistantSkillView).mockResolvedValueOnce({
      options: [],
      hasSkill: (ref: { name: string }) => ref.name !== "ontoplato-ops-diagnosis",
      isSkillSelectable: () => true,
      registry: { getSkills: () => defaultMockRegistryEntries },
    } as never);
    const restrictedRefresh = await prepareAgentDefinitionFormFromFacts(
      {
        target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: definition.id },
        values: { ...opened.values, modelSelection: { modelId: "deepseek-chat" } },
        changedField: "/modelSelection",
      },
      definition, owner, credentials, "regular",
    ).present(facts);
    expect(restrictedRefresh.fields.find((field) => field.path === "/skills")?.defaultValue).toEqual([
      { ...platformSkillRef("ontoplato-analyst"), preload: true },
      platformSkillRef("ontoplato-capability-builder"),
      platformSkillRef("ontoplato-chart"),
    ]);

    vi.mocked(readAssistantSkillView).mockClear();
    const analysisRefresh = await prepareAgentDefinitionFormFromFacts(
      {
        target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: definition.id },
        values: { ...opened.values, modelSelection: { modelId: "deepseek-chat" } },
        changedField: "/modelSelection",
      },
      definition, owner, credentials, "analysis",
    ).present(facts);
    expect(readAssistantSkillView).not.toHaveBeenCalled();
    expect(analysisRefresh.fields.find((field) => field.path === "/skills")?.defaultValue)
      .toEqual(presetAgentDefinitions.analysis.skills);
  });

  it.each(["regular", "analysis", "knowledge-governance"] as const)(
    "stores the shipped name and description when a renamed preset %s is reset and saved, so they follow the reader's language",
    async (kind) => {
      const preset = presetAgentDefinitions[kind];
      const renamed = { kind, name: "我的助手", description: "我改过的描述" };
      const definition = storedDefinition({ name: renamed.name, description: renamed.description });
      const prepared = prepareAgentDefinitionFormFromFacts(
        { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: definition.id }, changedField: null },
        definition,
        owner,
        credentials,
        kind,
      );
      const byPath = new Map((await prepared.present(facts)).fields.map((field) => [field.path, field.defaultValue]));
      // "Reset to default" writes the declared defaults (Chinese for this reader); saving stores the originals.
      const savedName = storedAssistantName(renamed, byPath.get("/name") as string, "zh-CN");
      const savedDescription = storedAssistantDescription(renamed, byPath.get("/description") as string, "zh-CN");

      expect(savedName).toBe(preset.name);
      expect(savedDescription).toBe(preset.description);
      expect(assistantName({ kind, name: savedName }, "en")).toBe(assistantName({ kind, name: preset.name }, "en"));
      if (kind !== "analysis") expect(assistantName({ kind, name: savedName }, "en")).not.toBe(byPath.get("/name"));
      expect(assistantDescription({ kind, description: savedDescription }, "en"))
        .not.toBe(byPath.get("/description"));
    },
  );

  it("preserves null engine while showing the runtime default display name, and flags unavailable held engines", async () => {
    engineCatalogMock.readEngineCatalog.mockResolvedValue({
      defaultEngine: "pi",
      engines: [
        { id: "pi", displayName: "PI" },
        { id: "dsh", displayName: "DSH" },
      ],
    });
    const created = await prepareAgentDefinitionFormFromFacts(
      { target: { kind: "draft" }, changedField: null },
      undefined,
      owner,
      credentials,
    ).present(facts);
    expect(created.values.engine).toBeNull();
    expect(created.fields.find((field) => field.path === "/engine")).toMatchObject({
      control: {
        kind: "select",
        clearable: true,
        placeholder: "跟随运行时默认（当前：PI）",
        options: [
          { value: "pi", label: "PI", disabled: false },
          { value: "dsh", label: "DSH", disabled: false },
        ],
      },
    });

    const storedFollowDefault = storedDefinition({ engine: null });
    const openedFollowDefault = await prepareAgentDefinitionFormFromFacts(
      { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: storedFollowDefault.id }, changedField: null },
      storedFollowDefault,
      owner,
      { ...credentials, locale: "en" },
      "regular",
    ).present(facts);
    expect(openedFollowDefault.values.engine).toBeNull();
    expect(openedFollowDefault.fields.find((field) => field.path === "/engine")).toMatchObject({
      control: {
        kind: "select",
        clearable: true,
        placeholder: "Follow runtime default (current: PI)",
      },
    });
    const editedPromptOnly = await prepareAgentDefinitionFormFromFacts(
      {
        target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: storedFollowDefault.id },
        changedField: null,
        values: { systemPrompt: "Updated prompt" },
      },
      storedFollowDefault,
      owner,
      credentials,
      "regular",
    ).present(facts);
    expect(editedPromptOnly.errors).toEqual([]);
    expect(editedPromptOnly.values.engine).toBeNull();

    engineCatalogMock.readEngineCatalog.mockResolvedValueOnce({
      defaultEngine: "pi",
      engines: [{ id: "dsh", displayName: "DSH" }],
    });
    const openedWithoutDefaultInstalled = await prepareAgentDefinitionFormFromFacts(
      { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: storedFollowDefault.id }, changedField: null },
      storedFollowDefault,
      owner,
      credentials,
      "regular",
    ).present(facts);
    expect(openedWithoutDefaultInstalled.fields.find((field) => field.path === "/engine")).toMatchObject({
      control: {
        kind: "select",
        clearable: true,
        placeholder: "跟随运行时默认",
      },
    });

    const heldUnavailable = storedDefinition({ engine: "codex" });
    const opened = await prepareAgentDefinitionFormFromFacts(
      { target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: heldUnavailable.id }, changedField: null },
      heldUnavailable,
      owner,
      credentials,
      "custom",
    ).present(facts);
    const engineField = opened.fields.find((field) => field.path === "/engine");
    expect(engineField?.warning).toBeTruthy();
    expect(engineField?.control).toMatchObject({
      kind: "select",
      clearable: true,
      placeholder: "跟随运行时默认（当前：PI）",
      options: [
        { value: "pi", label: "PI", disabled: false },
        { value: "dsh", label: "DSH", disabled: false },
        { value: "codex", label: "codex", disabled: true },
      ],
    });

    const unchangedEdit = await prepareAgentDefinitionFormFromFacts(
      {
        target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: heldUnavailable.id },
        changedField: null,
        values: { name: "Renamed", engine: "codex" },
      },
      heldUnavailable,
      owner,
      credentials,
      "custom",
    ).present(facts);
    expect(unchangedEdit.errors).toEqual([]);

    engineCatalogMock.readEngineCatalog.mockClear();
    const changedToUninstalled = await prepareAgentDefinitionFormFromFacts(
      {
        target: { kind: "object", objectType: AGENT_DEFINITION, primaryKey: heldUnavailable.id },
        changedField: null,
        values: { name: "Renamed", engine: "missing-engine" },
      },
      heldUnavailable,
      owner,
      credentials,
      "custom",
    ).present(facts);
    expect(engineCatalogMock.readEngineCatalog).toHaveBeenCalledTimes(1);
    expect(changedToUninstalled.errors).toEqual([
      expect.objectContaining({ field: "/engine", code: "target_unavailable" }),
    ]);
  });

  it("keeps a reader's own text and an unchanged name as they are stored", () => {
    expect(storedAssistantName({ kind: "regular", name: "我的助手" }, "另一个名字", "zh-CN")).toBe("另一个名字");
    expect(storedAssistantName({ kind: "regular", name: "我的助手" }, "我的助手", "zh-CN")).toBe("我的助手");
    const shipped = presetAgentDefinitions.regular.name;
    expect(storedAssistantName({ kind: "regular", name: shipped }, assistantName({ kind: "regular", name: shipped }, "zh-CN"), "zh-CN"))
      .toBe(shipped);
    expect(storedAssistantName({ kind: "custom", name: "Mine" }, "Mine", "zh-CN")).toBe("Mine");
  });
});
