import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { panelFormDescriptionSchema, panelRecordListSchema } from "@ontomato/contracts/panel-projection";
import { AGENT_DEFINITION, DELETE_AGENT, platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { en } from "../../../i18n/locales/en";
import type { ObjectDecisionRequest, ObjectVisibilityRange } from "../../product-governance/authorization";
import type { JavaPanelReadResult } from "../java-panel-reads";
import { operationHost } from "../operation-host";
import type { RegisteredDataReadContext } from "../registered-data-read";
import { refusalsOf } from "./availability-fixture";
import { RuntimeClient } from "../../../infrastructure/agent-runtime/client";

const mocks = vi.hoisted(() => ({
  summaries: vi.fn(), countVisible: vi.fn(), findAgent: vi.fn(),
  channelAgents: vi.fn(), favorites: vi.fn(), saveSnapshot: vi.fn(),
}));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://owner.test" } } }));
vi.mock("../../assistant/store", () => ({
  assistantStore: {
    agentDefinitionSummaries: mocks.summaries, countVisibleAgentDefinitions: mocks.countVisible,
    channelAgents: mocks.channelAgents,
    findAgent: mocks.findAgent, agent: mocks.findAgent,
  },
}));
vi.mock("../../assistant/definitions", async original => {
  const actual = await original<typeof import("../../assistant/definitions")>();
  return {
    ...actual,
    saveAgentDefinitionSnapshot: mocks.saveSnapshot,
  };
});
vi.mock("../../platform-home/service", async original => ({
  ...await original<typeof import("../../platform-home/service")>(),
  readFavorites: mocks.favorites,
}));

const { createAgentDefinitionDirectory } = await import("../agent-definition-directory");
const { APP_BUILDER_KIND, appBuilderSkills } = await import("../../app-builder/definition");
const { OPS_DIAGNOSIS, opsDiagnosisBasePrompt } = await import("../../ops-diagnosis/definition");
const { RETRIEVAL_BUILT_IN_SKILLS } = await import("../../assistant/preset-definitions");
const { defaultSystemPrompt } = await import("../../assistant/prompts");
const { registeredDataReads } = await import("../registered-data-reads");
const { panelServerOperation } = await import("../server-operations");
const { registeredRecordWrite } = await import("./registered-operations-fixture");

const owner = { domainId: "example", userId: "reader" };
const credentials = { token: "reader-token", locale: "en" };
const requester = { owner, credentials };
const builderId = "11111111-1111-4111-8111-111111111111";
const presetId = "22222222-2222-4222-8222-222222222222";
const customId = "33333333-3333-4333-8333-333333333333";
const diagnosisId = "64348621-8f48-4734-b498-a265598c19f0";
const retrievalId = RETRIEVAL_AGENT_ID;
const systemIds = [builderId, diagnosisId, retrievalId];
const modelSelection = { modelId: "chat-model", reasoningLevel: "low" } as const;
const baseDefaults = {
  icon: null,
  enabled: true,
  system_prompt: null,
  engine: "pi" as const,
  model_selection: modelSelection,
  skills: [],
  class_names: [],
  knowledge_space_ids: [],
  enabled_mcp_service_ids: [],
  delegation_targets: [],
  starter_prompts: [],
  sort_order: 0,
  execution_user_id: null,
};
const builder = {
  ...baseDefaults, id: builderId, domain_id: owner.domainId, owner_id: null, kind: "app-builder",
  name: "App builder", description: "Build and publish hosted applications", application_id: "app-builder",
};
const diagnosis = {
  ...baseDefaults, id: diagnosisId, domain_id: owner.domainId, owner_id: null, kind: "ops-diagnosis",
  name: "Quality diagnosis", description: "Diagnose platform issues", application_id: "operations",
};
const retrieval = {
  ...baseDefaults, id: retrievalId, domain_id: owner.domainId, owner_id: null, kind: "retrieval",
  name: "Data retrieval", description: "Answer a data question using the ontology", application_id: null,
};
const preset = {
  ...baseDefaults, id: presetId, domain_id: owner.domainId, owner_id: null, name: "Preset", description: "",
  kind: "regular", application_id: "agents", icon: '{"key":"Sparkles","color":"#EEF7FF"}',
  system_prompt: "Preset prompt", delegation_targets: null,
};
const custom = {
  ...baseDefaults, id: customId, domain_id: owner.domainId, owner_id: "original-author", name: "Custom", description: "",
  enabled: false, kind: customId, application_id: "agents", system_prompt: "Custom prompt", delegation_targets: null,
};
const local = [preset, custom, builder, diagnosis, retrieval];

const fetchOwner = vi.fn<Parameters<typeof fetch>, ReturnType<typeof fetch>>();
const target = (primaryKey: string) => ({ kind: "object" as const, objectType: AGENT_DEFINITION, primaryKey });
const save = panelServerOperation(`${AGENT_DEFINITION}.save`);
if (save.kind !== "form.save") throw new Error("Expected the agent definition form save");
const remove = registeredRecordWrite(DELETE_AGENT);
const cannotDeleteSystemAgent = "Built-in system agents cannot be deleted.";

/** A system agent's delete refusal reads nothing from Java. */
async function deleteRefusal(id: string) {
  const { refusals: [refusal], reads } = await refusalsOf(remove, [target(id)], () => {
    throw new Error("A system agent's delete reads no Java facts");
  }, { context: { ...requester, locale: "en" } });
  expect(reads).toEqual([]);
  return refusal;
}
const range = (...objectIds: string[]) => ({ all: false, authorId: null, objectIds });
const allLocal = range(...local.map(agent => agent.id));
const applicationNames = { agents: "Agents", "app-builder": "Builder" };
const decision = vi.fn<[ObjectDecisionRequest], boolean>();

function rpcCalls(path: string) {
  return fetchOwner.mock.calls.filter(([url]) => new URL(String(url)).pathname === `/authorization/objects/${path}`);
}
function rpcBodies(path: string): unknown[] {
  return rpcCalls(path).map(([, init]) => JSON.parse(String(init?.body)));
}
function nonStorageOwnerCalls() {
  return fetchOwner.mock.calls.filter(([url]) => !new URL(String(url)).pathname.startsWith("/internal/product-storage/"));
}

beforeEach(() => {
  vi.resetAllMocks();
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "workbench-test-token");
  vi.spyOn(RuntimeClient.prototype, "modelOptions").mockResolvedValue({ models: [], defaultModel: null, embeddingModel: null });
  vi.spyOn(RuntimeClient.prototype, "engines").mockResolvedValue({
    defaultEngine: "pi",
    engines: [
      { id: "pi", displayName: "PI" },
      { id: "codex", displayName: "Codex" },
    ],
  });
  decision.mockReturnValue(true);
  mocks.summaries.mockImplementation(async (_domainId, view: ObjectVisibilityRange, { editRange }: { editRange?: ObjectVisibilityRange } = {}) =>
    local.filter(agent => view.objectIds.includes(agent.id)).map(agent => ({ ...agent, editable: editRange ? editRange.objectIds.includes(agent.id) : false })));
  mocks.countVisible.mockImplementation(async (_domainId, view: ObjectVisibilityRange) =>
    local.filter(agent => view.objectIds.includes(agent.id)).length);
  mocks.findAgent.mockImplementation(async (id: string) => local.find(agent => agent.id === id));
  fetchOwner.mockImplementation(async (url, init) => {
    const path = new URL(String(url)).pathname;
    if (path === "/authorization/objects/decide-batch") {
      const { requests } = JSON.parse(String(init?.body)) as { requests: ObjectDecisionRequest[] };
      return Response.json({ decisions: requests.map(request => decision(request)
        ? { allowed: true, code: null, reason: null }
        : { allowed: false, code: "OBJECT_FORBIDDEN", reason: "Object permission required" }) });
    }
    if (path === "/authorization/objects/read-ranges") {
      const { verbs } = JSON.parse(String(init?.body)) as { verbs: ("VIEW" | "EDIT")[] };
      return Response.json({ ranges: Object.fromEntries(verbs.map(verb => [verb, {
        all: false, authorId: null,
        objectIds: local.filter(agent => decision({
          target: { domainId: owner.domainId, kind: "AGENT", id: agent.id },
          ownerFacts: { ownerId: agent.owner_id, state: "PUBLISHED" }, verb,
        })).map(agent => agent.id),
      }])) });
    }
    if (path === "/internal/product-storage/list") {
      return Response.json({ items: [], total: 0 });
    }
    if (path === "/internal/product-storage/references/used-by") {
      return Response.json({
        applications: [], frames: [], panels: [], projections: [], objectDetails: [], components: [], agents: [],
        hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
      });
    }
    throw new Error(`Unexpected owner request: ${init?.method} ${path}`);
  });
  vi.stubGlobal("fetch", fetchOwner);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

async function planDirectoryRead(
  method: "conversationCandidates" | "delegationCandidates" | "available" | "count",
  entryApplication?: RegisteredDataReadContext["entryApplication"],
  params: Record<string, unknown> = {},
) {
  const registration = registeredDataReads.find(read => read.typeId === AGENT_DEFINITION && read.method === method)!;
  const context: RegisteredDataReadContext = {
    ...requester, entryApplication, params, inputs: {},
    selection: { kind: "platform", typeId: AGENT_DEFINITION, method },
    projection: {} as RegisteredDataReadContext["projection"],
    cache: { read: (_key, load) => load() },
  };
  const plan = await registration.plan(context);
  return { plan, context };
}

async function presentDirectoryCount(objectIds: string[]) {
  const { plan, context } = await planDirectoryRead("count");
  expect(plan.reads).toEqual([{
    visibleKinds: [{ kind: "AGENT", verbs: ["VIEW"] }],
  }]);
  return plan.present([{
    status: "ready",
    visibility: { AGENT: { VIEW: { all: false, authorId: null, objectIds } } },
  }], context);
}

function candidateFacts() {
  const disabledId = "44444444-4444-4444-8444-444444444444";
  const deniedId = "55555555-5555-4555-8555-555555555555";
  const otherDomainId = "66666666-6666-4666-8666-666666666666";
  mocks.channelAgents.mockResolvedValue([
    { ...preset, skills: [platformSkillRef("ontoplato-report")] },
    { ...custom, enabled: true, description: "Explore accounts" },
    { ...custom, id: disabledId },
    { ...preset, id: deniedId },
    { ...preset, id: otherDomainId, domain_id: "another-domain" },
    { ...builder, name: "Builder", enabled: true, description: "", icon: null },
    { ...diagnosis, name: "Diagnosis", enabled: true, description: "", icon: null },
    retrieval,
  ]);
  return {
    status: "ready" as const,
    visibility: { AGENT: { USE: {
      all: false, authorId: null,
      objectIds: [presetId, customId, disabledId, otherDomainId, builderId, diagnosisId, retrievalId],
    } } },
  };
}

it("offers the same complete set as available at the agents platform entrance", async () => {
  const facts = candidateFacts();
  mocks.favorites.mockResolvedValue([{ kind: "agent", id: customId }, { kind: "agent", id: builderId }]);
  const entry = { applicationId: "agents" };
  const candidates = await planDirectoryRead("conversationCandidates", entry);
  const available = await planDirectoryRead("available", entry);

  expect(candidates.plan.reads).toEqual([{ visibleKinds: [{ kind: "AGENT", verbs: ["USE"] }] }]);
  expect(candidates.plan.reads).toEqual(available.plan.reads);
  expect(mocks.channelAgents).not.toHaveBeenCalled();
  const offered = panelRecordListSchema.parse(await candidates.plan.present([facts], candidates.context));
  const listed = panelRecordListSchema.parse(await available.plan.present([facts], available.context));
  expect(new Set(offered.map(row => row.primaryKey))).toEqual(new Set(listed.map(row => row.primaryKey)));
  expect(new Set(offered.map(row => row.primaryKey))).toEqual(new Set([presetId, customId]));
  expect(offered.find(row => row.primaryKey === presetId)).toMatchObject({
    className: AGENT_DEFINITION, label: preset.name, fields: { icon: preset.icon },
    outputs: { applicationId: "agents", kind: "regular", reportSkill: true },
  });
  expect(offered.find(row => row.primaryKey === customId)?.outputs).not.toHaveProperty("kind");
  expect(offered.find(row => row.primaryKey === presetId)?.fields).not.toHaveProperty("starterPrompts");
  expect(offered.find(row => row.primaryKey === customId)?.outputs).not.toHaveProperty("reportSkill");
  expect(nonStorageOwnerCalls()).toEqual([]);
});

it("keeps hidden agents in the authorized conversation candidates and marks them for the picker", async () => {
  const facts = candidateFacts();
  mocks.channelAgents.mockResolvedValueOnce([
    { ...preset, show_in_agent_picker: false },
    { ...custom, enabled: true },
  ]);
  const candidates = await planDirectoryRead("conversationCandidates", { applicationId: "agents" });
  const offered = panelRecordListSchema.parse(await candidates.plan.present([facts], candidates.context));
  expect(offered.find(row => row.primaryKey === presetId)?.outputs?.showInAgentPicker).toBe(false);
  expect(offered.find(row => row.primaryKey === customId)?.outputs).not.toHaveProperty("showInAgentPicker");
});

it("forwards non-empty starterPrompts on conversationCandidates rows", async () => {
  const facts = candidateFacts();
  const prevAgents = mocks.channelAgents.getMockImplementation();
  mocks.channelAgents.mockResolvedValueOnce([
    { ...preset, starter_prompts: ["Ask Q1 summary", "Show anomaly list"] },
    { ...custom, enabled: true, starter_prompts: [] },
  ]);
  const candidates = await planDirectoryRead("conversationCandidates", { applicationId: "agents" });
  const offered = panelRecordListSchema.parse(await candidates.plan.present([facts], candidates.context));
  if (prevAgents) mocks.channelAgents.mockImplementation(prevAgents);
  expect(offered.find(row => row.primaryKey === presetId)?.fields.starterPrompts).toEqual(["Ask Q1 summary", "Show anomaly list"]);
  expect(offered.find(row => row.primaryKey === customId)?.fields).not.toHaveProperty("starterPrompts");
});

it("reads delegationCandidates uniformly with AGENT/USE visibility and maps retrieval to ontology provider", async () => {
  const { plan, context } = await planDirectoryRead("delegationCandidates");
  expect(plan.reads).toEqual([{
    call: { type: AGENT_DEFINITION, name: "delegationCandidates", parameters: {} },
    visibleKinds: [{ kind: "AGENT", verbs: ["USE"] }],
  }]);
  const useRangeWithoutRetriever = range(presetId);
  const withoutRetriever = panelRecordListSchema.parse(await plan.present([{
    status: "ready",
    payload: { applicationNames: { agents: "Agents" } },
    visibility: { AGENT: { USE: useRangeWithoutRetriever } },
  }], context));
  expect(withoutRetriever.map(row => row.primaryKey)).toEqual([presetId]);
  expect(mocks.summaries).toHaveBeenCalledWith(requester.owner.domainId, useRangeWithoutRetriever, { includeSystem: true });

  const useRangeWithRetriever = range(presetId, retrievalId);
  const withRetriever = panelRecordListSchema.parse(await plan.present([{
    status: "ready",
    payload: { applicationNames: { agents: "Agents" } },
    visibility: { AGENT: { USE: useRangeWithRetriever } },
  }], context));
  expect(withRetriever.map(row => row.primaryKey)).toEqual([presetId, retrievalId]);
  expect(withRetriever.find(row => row.primaryKey === retrievalId)?.fields).toMatchObject({
    delegationProviderId: "ontology",
    delegationAgentId: retrievalId,
  });
});

it.each([{ search: " ACCOUNTS " }, { favoritesOnly: true }])("keeps the available directory's filtering with %j", async params => {
  const facts = candidateFacts();
  mocks.favorites.mockResolvedValue([{ kind: "agent", id: customId }, { kind: "agent", id: builderId }]);
  const { plan, context } = await planDirectoryRead("available", { applicationId: "agents" }, params);
  expect(await plan.present([facts], context)).toMatchObject([{
    primaryKey: customId, fields: { favorite: true },
    outputs: { openPath: `/agents/chat?agentId=${customId}` },
  }]);
});

it.each([
  { name: "app builder with an omitted declaration", entry: { applicationId: "app-builder" }, ids: [presetId, customId, builderId] },
  { name: "operations with a null declaration", entry: { applicationId: "operations", includePlatformAgentsInChat: null },
    ids: [presetId, customId, diagnosisId] },
  { name: "operations with a narrowed declaration", entry: { applicationId: "operations", includePlatformAgentsInChat: false },
    ids: [diagnosisId] },
  { name: "standalone preview without an application", entry: undefined, ids: [presetId, customId] },
])("uses the admitted application scope for $name", async ({ entry, ids }) => {
  const facts = candidateFacts();
  const { plan, context } = await planDirectoryRead("conversationCandidates", entry, {
    applicationId: "another-app", includePlatformAgentsInChat: false,
  });
  const offered = panelRecordListSchema.parse(await plan.present([facts], context));
  expect(new Set(offered.map(row => row.primaryKey))).toEqual(new Set(ids));
  expect(mocks.favorites).not.toHaveBeenCalled();
  expect(nonStorageOwnerCalls()).toEqual([]);
});

it("does not present candidates when this member's batch read is refused", async () => {
  const { plan, context } = await planDirectoryRead("conversationCandidates", { applicationId: "app-builder" });
  await expect(Promise.resolve().then(() => plan.present([{ status: "forbidden", error: "Denied" }], context)))
    .rejects.toMatchObject({ status: 403 });
  expect(mocks.channelAgents).not.toHaveBeenCalled();
});

it("lists all five agents from unified storage with localized category fields and stable outputs", async () => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  const rows = await directory.listFromBatch({ VIEW: allLocal, EDIT: allLocal }, { applicationNames });
  expect(rows.map(row => [row.primaryKey, row.outputs?.category, row.fields?.category])).toEqual([
    [presetId, "preset", "Preset"], [customId, "custom", "Custom"],
    [builderId, "system", "System"], [diagnosisId, "system", "System"], [retrievalId, "system", "System"],
  ]);
  expect(rows.map(row => row.fields?.applicationName)).toEqual([
    "Agents", "Agents", "Builder", "operations", en["panels.agentDefinition.systemLevel"],
  ]);
  expect(rows.slice(2).every(row => row.tones?.enabled === "success")).toBe(true);
  expect(rows.map(row => [row.primaryKey, row.fields?.icon, row.fields?.agentTitle])).toEqual([
    [presetId, '{"key":"Sparkles","color":"#EEF7FF"}', ["Preset", '{"key":"Sparkles","color":"#EEF7FF"}']],
    [customId, "", ["Custom", ""]],
    [builderId, "", ["App builder", ""]],
    [diagnosisId, "", ["Quality diagnosis", ""]],
    [retrievalId, "", ["Data retrieval", ""]],
  ]);
  expect(fetchOwner).not.toHaveBeenCalled();
  await expect(presentDirectoryCount(local.map(agent => agent.id))).resolves.toEqual({ rows: [], total: 5 });
});

it("projects delegation candidate owner references without a duplicate observe row", async () => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  const rows = await directory.listFromBatch({ VIEW: allLocal, EDIT: allLocal }, { applicationNames });
  const refs = rows.map(row => [row.primaryKey, row.fields?.delegationProviderId, row.fields?.delegationAgentId]);
  expect(refs).toEqual([
    [presetId, "workbench", presetId],
    [customId, "workbench", customId],
    [builderId, "workbench", builderId],
    [diagnosisId, "workbench", diagnosisId],
    [retrievalId, "ontology", retrievalId],
  ]);
  expect(refs.filter(([, providerId, agentId]) => providerId === "observe" || (agentId === diagnosisId && providerId !== "workbench"))).toEqual([]);
  expect(rows.find(row => row.primaryKey === customId)?.fields?.enabledValue).toBe(false);
});

it("omits hidden agents uniformly by AGENT/VIEW range", async () => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  const rows = await directory.listFromBatch({ VIEW: range(customId, builderId), EDIT: range(customId) }, { applicationNames });
  expect(rows.map(row => row.primaryKey)).toEqual([customId, builderId]);
  expect(rows.find(row => row.primaryKey === builderId)?.outputs).toMatchObject({ category: "system", canEdit: false, canViewPermissions: false });
  await expect(presentDirectoryCount([customId, builderId])).resolves.toMatchObject({ total: 2 });
  await expect(directory.listFromBatch({ VIEW: range(), EDIT: range() }, { applicationNames })).resolves.toEqual([]);
  await expect(presentDirectoryCount([])).resolves.toMatchObject({ total: 0 });
  await expect(directory.listFromBatch({ VIEW: range(retrievalId), EDIT: range() }, { applicationNames }))
    .resolves.toMatchObject([{ primaryKey: retrievalId, outputs: { canEdit: false, canViewPermissions: false } }]);
  await expect(presentDirectoryCount([retrievalId])).resolves.toMatchObject({ total: 1 });
});

it("shows all system definitions with editable models in the administrator settings directory", async () => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  const scopes = { VIEW: allLocal, EDIT: range(customId, builderId, diagnosisId, retrievalId) };
  const rows = await directory.listFromBatch(scopes, { applicationNames });
  expect(rows.filter(row => row.outputs?.category === "system").map(row => [row.primaryKey, row.outputs?.canEdit]))
    .toEqual(expect.arrayContaining(systemIds.map(id => [id, true])));
  expect(mocks.summaries).toHaveBeenCalledWith(owner.domainId, scopes.VIEW, { includeSystem: true, editRange: scopes.EDIT });
  const restricted = await directory.listFromBatch({ VIEW: range(customId), EDIT: range() }, { applicationNames });
  expect(restricted.map(row => row.primaryKey)).toEqual([customId]);
  expect(fetchOwner).not.toHaveBeenCalled();
});

async function readSystemAgentForm(id: string, facts: JavaPanelReadResult) {
  const registration = registeredDataReads.find(read => read.typeId === AGENT_DEFINITION && read.method === "form")!;
  const context: RegisteredDataReadContext = {
    ...requester, params: { changedField: null }, inputs: {},
    selection: { kind: "platform", typeId: AGENT_DEFINITION, method: "form", primaryKey: id },
    projection: {} as RegisteredDataReadContext["projection"],
    cache: { read: (_key, load) => load() },
  };
  const plan = await registration.plan(context);
  return panelFormDescriptionSchema.parse(await plan.present([facts], context));
}

const modelChoices = { options: [{
  value: { modelId: null }, label: "Follow domain default", description: null, disabled: false, disabledReason: null,
}] };
const retrieverSystemPrompt = "Retrieve datasets";

function systemFormFacts(id: string, editable: boolean): JavaPanelReadResult {
  return {
    status: "ready",
    payload: {
      editable,
      canSetExecutionUser: false,
      modelChoices,
      knowledgeSpaceOptions: [],
      ...(id === retrievalId ? { systemPrompt: retrieverSystemPrompt } : {}),
    },
  };
}

it.each(systemIds)("checks view and edit uniformly for system agent %s", async id => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  const agent = local.find(item => item.id === id)!;
  const record = directory.localRecordFromBatch(agent as unknown as Parameters<typeof directory.localRecordFromBatch>[0], {
    editable: false,
    ...(agent.application_id !== null ? { applicationName: "Linked application" } : {}),
  });
  const expectedApplicationId = id === builderId ? "app-builder" : id === diagnosisId ? "operations" : null;
  expect(record.outputs).toEqual({ category: "system", canEdit: false, canViewPermissions: false, applicationId: expectedApplicationId });
  expect(record.fields?.domainShared).toBeUndefined();
  expect(rpcBodies("detail")).toEqual([]);
  const form = await readSystemAgentForm(id, systemFormFacts(id, false));
  expect(form.fields.find(field => field.path === "/modelSelection")).toMatchObject({
    readOnly: true, readOnlyReason: en["panels.agentForm.editReadOnly"],
  });
  expect(await deleteRefusal(id)).toEqual({ reason: cannotDeleteSystemAgent });
  await expect(readSystemAgentForm(id, { status: "forbidden", error: "Agent VIEW required" })).rejects.toMatchObject({ status: 403 });
});

it.each(systemIds)("opens all ordinary fields for editing on %s while locking only prompt, enabled, built-in skills, and deletion", async id => {
  const form = await readSystemAgentForm(id, systemFormFacts(id, true));
  expect(form.sections?.map(section => section.key)).toEqual(["basics", "model", "prompt", "capabilities", "execution", "data"]);
  expect(form.fields.find(field => field.path === "/name")).toMatchObject({ readOnly: false });
  expect(form.fields.find(field => field.path === "/description")).toMatchObject({ readOnly: false });
  expect(form.fields.find(field => field.path === "/modelSelection")).toMatchObject({ readOnly: false });
  expect(form.fields.find(field => field.path === "/skills")).toMatchObject({ readOnly: false });
  expect(form.fields.find(field => field.path === "/delegationTargets")).toMatchObject({ readOnly: false });
  expect(form.fields.find(field => field.path === "/enabled")).toMatchObject({
    readOnly: true,
    readOnlyReason: en["panels.agentForm.systemCannotDisable"],
  });
  expect(form.fields.find(field => field.path === "/systemPrompt")).toMatchObject({
    readOnly: true,
    readOnlyReason: en["panels.agentForm.systemPromptReadOnly"],
  });

  if (id === builderId) expect(form.values.systemPrompt).toEqual(defaultSystemPrompt(APP_BUILDER_KIND, "en"));
  else if (id === diagnosisId) expect(form.values.systemPrompt).toEqual(opsDiagnosisBasePrompt());
  else expect(form.values.systemPrompt).toBe(retrieverSystemPrompt);

  expect(form.values.skills).toEqual(id === builderId
    ? (await appBuilderSkills("en")).filter(skill => skill.name !== "ontoplato-data-retrieval")
    : id === diagnosisId ? [...OPS_DIAGNOSIS.skills] : [...RETRIEVAL_BUILT_IN_SKILLS]);
  expect(form.values.delegationTargets).toEqual([]);

  const host = operationHost(requester);
  expect(await deleteRefusal(id)).toEqual({ reason: cannotDeleteSystemAgent });
  await expect(remove.execute(host, target(id), {}, "intent")).resolves.toEqual({
    kind: "refusal", code: "SYSTEM_AGENT_READ_ONLY", message: cannotDeleteSystemAgent,
  });
});

it("saves all three system agents through the unified saveAgentDefinitionSnapshot path with initiator credentials", async () => {
  const host = operationHost(requester, undefined, { owner, credentials: { token: "executor-token" } });
  const input = {
    values: { name: "Renamed system agent", modelSelection },
    submittedFields: ["/name", "/modelSelection"],
  };
  for (const id of [builderId, diagnosisId, retrievalId]) {
    mocks.saveSnapshot.mockResolvedValueOnce({
      definition: {
        id, name: "Renamed system agent", description: "", icon: null, enabled: true,
        systemPrompt: "Prompt", engine: "pi", modelSelection, skills: [], classNames: [],
        knowledgeSpaceIds: [], enabledMcpServiceIds: [], delegationTargets: [], starterPrompts: [],
        executionUserId: null, applicationId: null, sortOrder: 0,
      },
      skillView: { skills: [], byKey: new Map() },
    });
    await expect(save.execute(host, target(id), input, "intent")).resolves.toMatchObject({
      kind: "success",
      data: expect.objectContaining({ id, name: "Renamed system agent", modelSelection }),
      affected: { objects: [{ objectType: AGENT_DEFINITION, primaryKey: id }] },
    });
    expect(mocks.saveSnapshot).toHaveBeenLastCalledWith(
      id,
      { values: input.values, submittedFields: input.submittedFields },
      owner,
      { token: "executor-token" },
      expect.objectContaining({ credentials: expect.objectContaining({ token: "reader-token" }) }),
    );
  }
  // No calls to legacy /ontology/ai/agent-models endpoints.
  expect(fetchOwner).not.toHaveBeenCalled();
});

it("removes the transitional types from the platform contract", () => {
  expect(platformObjectTypes).not.toHaveProperty("platform:DiagnosisModel");
  expect(platformObjectTypes).not.toHaveProperty("platform:BuilderAgent");
});

it("keeps the history-preservation notice in the delete confirmation impact", async () => {
  const host = operationHost(requester);
  vi.spyOn(host, "requestWorkbench").mockResolvedValueOnce(Response.json({
    id: customId,
    name: "Custom",
    description: "",
    icon: null,
    enabled: false,
    systemPrompt: "",
    engine: "pi",
    modelSelection,
    skills: [],
    classNames: [],
    enabledMcpServiceIds: [],
    delegationTargets: null,
    executionUserId: null,
    applicationId: "agents",
    sortOrder: 0,
  }));
  const impact = await remove.inspectImpact!.inspect(host, [{ target: target(customId), input: {} }]);
  expect(impact?.summary).toBe("This deletes the selected agent definition. Existing conversations remain in history.");
  expect(impact?.objects).toEqual([{ target: { objectType: AGENT_DEFINITION, primaryKey: customId }, label: "Custom" }]);
});
