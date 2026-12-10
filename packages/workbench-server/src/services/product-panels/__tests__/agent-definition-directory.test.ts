import { tmpdir } from "node:os";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ARTIFACT_MARKDOWN_PROMPT } from "@ontomato/contracts/agent-artifact-markdown";
import { platformSkillRef } from "@ontomato/contracts/agent-runtime-skills";
import { RETRIEVAL_AGENT_ID } from "@ontomato/contracts/product-governance";
import { panelFormDescriptionSchema, panelRecordListSchema } from "@ontomato/contracts/panel-projection";
import { AGENT_DEFINITION, DELETE_AGENT, platformObjectTypes } from "@ontomato/contracts/platform-object-types";
import { en } from "../../../i18n/locales/en";
import { agentDefinitionOperationLocales } from "../../assistant/definition-operation-locales";
import type { ObjectDecisionRequest, ObjectVisibilityRange } from "../../product-governance/authorization";
import type { JavaPanelReadResult } from "../java-panel-reads";
import { operationHost } from "../operation-host";
import type { RegisteredDataReadContext } from "../registered-data-read";
import { refusalsOf } from "./availability-fixture";
import { RuntimeClient } from "../../../infrastructure/agent-runtime/client";

const mocks = vi.hoisted(() => ({
  summaries: vi.fn(), countVisible: vi.fn(), findAgent: vi.fn(),
  appBuilder: vi.fn(), opsDiagnosis: vi.fn(), saveDiagnosis: vi.fn(), saveBuilder: vi.fn(),
  channelAgents: vi.fn(), favorites: vi.fn(),
}));
vi.mock("../../../config/application", () => ({ config: { dataQuery: { baseUrl: "http://owner.test" } } }));
vi.mock("../../app-builder/agents", () => ({ saveBuilderModel: mocks.saveBuilder }));
vi.mock("../../ops-diagnosis/model-settings", () => ({
  saveOpsDiagnosisModel: mocks.saveDiagnosis,
}));
vi.mock("../../assistant/store", () => ({
  assistantStore: {
    agentDefinitionSummaries: mocks.summaries, countVisibleAgentDefinitions: mocks.countVisible,
    channelAgents: mocks.channelAgents,
    findAgent: mocks.findAgent, appBuilder: mocks.appBuilder,
    opsDiagnosis: mocks.opsDiagnosis, agent: mocks.findAgent,
  },
}));
vi.mock("../../platform-home/service", async original => ({
  ...await original<typeof import("../../platform-home/service")>(),
  readFavorites: mocks.favorites,
}));

const { createAgentDefinitionDirectory } = await import("../agent-definition-directory");
const { APP_BUILDER_KIND, appBuilderSkills } = await import("../../app-builder/definition");
const { OPS_DIAGNOSIS } = await import("../../ops-diagnosis/definition");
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
const retrieval = { id: retrievalId, kind: "retrieval", name: "Data retrieval", applicationId: null, modelSelection };
const builder = { id: builderId, domain_id: owner.domainId, owner_id: null, kind: "app-builder", application_id: "app-builder", model_selection: modelSelection, skills: [] };
const diagnosis = { id: diagnosisId, domain_id: owner.domainId, owner_id: null, kind: "ops-diagnosis", application_id: "operations", model_selection: modelSelection, skills: [] };
const preset = { id: presetId, domain_id: owner.domainId, owner_id: null, name: "Preset", description: "", enabled: true, kind: "regular", application_id: "agents", icon: '{"key":"Sparkles","color":"#EEF7FF"}', model_selection: modelSelection, skills: [] };
const custom = { id: customId, domain_id: owner.domainId, owner_id: "original-author", name: "Custom", description: "", enabled: false, kind: customId, application_id: "agents", icon: null, model_selection: modelSelection, skills: [] };
const fetchOwner = vi.fn<Parameters<typeof fetch>, ReturnType<typeof fetch>>();
const target = (primaryKey: string) => ({ kind: "object" as const, objectType: AGENT_DEFINITION, primaryKey });
const save = panelServerOperation(`${AGENT_DEFINITION}.save`);
if (save.kind !== "form.save") throw new Error("Expected the agent definition form save");
const [remove, grant, revoke, share] = [DELETE_AGENT, "agents.grant", "agents.revoke", "agents.share"].map(registeredRecordWrite);
const policy = { policyId: "analyst-policy" };
const storedGrants = [{ ...policy, name: "Analysts", level: "EDIT" }];
const cannotDeleteSystemAgent = "Built-in system agents cannot be deleted.";

/** A system agent's delete refusal reads nothing from Java. */
async function deleteRefusal(id: string) {
  const { refusals: [refusal], reads } = await refusalsOf(remove, [target(id)], () => {
    throw new Error("A system agent's delete reads no Java facts");
  }, { context: { ...requester, locale: "en" } });
  expect(reads).toEqual([]);
  return refusal;
}
const local = [preset, custom, builder, diagnosis];
const range = (...objectIds: string[]) => ({ fixed: false, all: false, authorId: null, objectIds });
const allLocal = range(...local.map(agent => agent.id));
const applicationNames = { agents: "Agents", "app-builder": "Builder" };
const definition = (id: string, ownerId: string | null = null) => ({
  target: { domainId: owner.domainId, kind: "AGENT", id },
  ownerFacts: { ownerId, state: "PUBLISHED" },
});
const retrievalPath = `/ontology/ai/agent-models/${retrievalId}`;
const decision = vi.fn<[ObjectDecisionRequest], boolean>();
const retrievalRead = vi.fn<[], Response>();
const retrievalWrite = vi.fn<[], Response>();
let canManage: boolean;

function rpcCalls(path: string) {
  return fetchOwner.mock.calls.filter(([url]) => new URL(String(url)).pathname === `/authorization/objects/${path}`);
}
function rpcBodies(path: string): unknown[] {
  return rpcCalls(path).map(([, init]) => JSON.parse(String(init?.body)));
}


beforeEach(() => {
  vi.resetAllMocks();
  vi.stubEnv("ONTOMATO_QUERY_SERVICE_TOKEN", "workbench-test-token");
  vi.spyOn(RuntimeClient.prototype, "modelOptions").mockResolvedValue({ models: [], defaultModel: null, embeddingModel: null });
  canManage = true;
  decision.mockReturnValue(true);
  mocks.summaries.mockImplementation(async (_domainId, view: ObjectVisibilityRange, { editRange }: { editRange: ObjectVisibilityRange }) =>
    local.filter(agent => view.objectIds.includes(agent.id)).map(agent => ({ ...agent, editable: editRange.objectIds.includes(agent.id) })));
  mocks.countVisible.mockImplementation(async (_domainId, view: ObjectVisibilityRange) =>
    local.filter(agent => view.objectIds.includes(agent.id)).length);
  mocks.appBuilder.mockResolvedValue(builder);
  mocks.opsDiagnosis.mockResolvedValue(diagnosis);
  mocks.findAgent.mockImplementation(async (id: string) => local.find(agent => agent.id === id));
  mocks.saveBuilder.mockResolvedValue({ modelSelection });
  mocks.saveDiagnosis.mockResolvedValue({ modelSelection });
  retrievalRead.mockImplementation(() => Response.json({ success: true, data: { ...retrieval, editable: true } }));
  retrievalWrite.mockImplementation(() => Response.json({ success: true, data: retrieval }));
  fetchOwner.mockImplementation(async (url, init) => {
    const path = new URL(String(url)).pathname;
    if (path === retrievalPath && init?.method === "GET") return retrievalRead();
    if (path === retrievalPath && init?.method === "PUT") return retrievalWrite();
    if (path === "/authorization/objects/decide-batch") {
      const { requests } = JSON.parse(String(init?.body)) as { requests: ObjectDecisionRequest[] };
      return Response.json({ decisions: requests.map(request => decision(request)
        ? { allowed: true, code: null, reason: null }
        : { allowed: false, code: "OBJECT_FORBIDDEN", reason: "Object permission required" }) });
    }
    if (path === "/authorization/objects/read-ranges") {
      const { verbs } = JSON.parse(String(init?.body)) as { verbs: ("VIEW" | "EDIT")[] };
      return Response.json({ ranges: Object.fromEntries(verbs.map(verb => [verb, {
        fixed: false, all: false, authorId: null,
        objectIds: local.filter(agent => decision({
          target: { domainId: owner.domainId, kind: "AGENT", id: agent.id },
          ownerFacts: { ownerId: agent.owner_id, state: "PUBLISHED" }, verb,
        })).map(agent => agent.id),
      }])) });
    }
    if (["agent-access", "agent-level", "domain-use"].some(name => path === `/authorization/objects/${name}`)) {
      if (!canManage) return Response.json({ success: false, code: 403, message: "Policy permission required" }, { status: 403 });
      return path.endsWith("/agent-access")
        ? Response.json({ grants: storedGrants, shared: true })
        : new Response(null, { status: 204 });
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

async function presentDirectoryCount(objectIds: string[], payload: 0 | 1) {
  const { plan, context } = await planDirectoryRead("count");
  expect(plan.reads).toEqual([{
    call: { type: AGENT_DEFINITION, name: "count", parameters: {} },
    visibleKinds: [{ kind: "AGENT", verbs: ["VIEW"] }],
  }]);
  return plan.present([{
    status: "ready",
    payload,
    visibility: { AGENT: { VIEW: { fixed: false, all: false, authorId: null, objectIds } } },
  }], context);
}

function candidateFacts() {
  const disabledId = "44444444-4444-4444-8444-444444444444";
  const deniedId = "55555555-5555-4555-8555-555555555555";
  const otherDomainId = "66666666-6666-4666-8666-666666666666";
  mocks.channelAgents.mockResolvedValue([
    preset,
    { ...custom, enabled: true, description: "Explore accounts" },
    { ...custom, id: disabledId },
    { ...preset, id: deniedId },
    { ...preset, id: otherDomainId, domain_id: "another-domain" },
    { ...builder, name: "Builder", enabled: true, description: "", icon: null },
    { ...diagnosis, name: "Diagnosis", enabled: true, description: "", icon: null },
    { ...preset, id: retrievalId, kind: "retrieval", application_id: null },
  ]);
  return {
    status: "ready" as const,
    visibility: { AGENT: { USE: {
      fixed: false, all: false, authorId: null,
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
    outputs: { applicationId: "agents", kind: "regular" },
  });
  expect(offered.find(row => row.primaryKey === customId)?.outputs).not.toHaveProperty("kind");
  expect(fetchOwner).not.toHaveBeenCalled();
});

it("reads delegationCandidates with AGENT/USE visibility and includes retriever only when Java returns it", async () => {
  const { plan, context } = await planDirectoryRead("delegationCandidates");
  expect(plan.reads).toEqual([{
    call: { type: AGENT_DEFINITION, name: "delegationCandidates", parameters: {} },
    visibleKinds: [{ kind: "AGENT", verbs: ["USE"] }],
  }]);
  mocks.summaries.mockResolvedValue([
    { ...preset, editable: false },
  ]);
  const useRange = { fixed: false, all: false, authorId: null, objectIds: [presetId] };
  const withoutRetriever = panelRecordListSchema.parse(await plan.present([{
    status: "ready",
    payload: { retriever: null, applicationNames: { agents: "Agents" } },
    visibility: { AGENT: { USE: useRange } },
  }], context));
  expect(withoutRetriever.map(row => row.primaryKey)).toEqual([presetId]);
  expect(mocks.summaries).toHaveBeenCalledWith(requester.owner.domainId, useRange, { includeSystem: true });

  const withRetriever = panelRecordListSchema.parse(await plan.present([{
    status: "ready",
    payload: {
      retriever: { ...retrieval, editable: false },
      applicationNames: { agents: "Agents" },
    },
    visibility: { AGENT: { USE: useRange } },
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
  expect(fetchOwner).not.toHaveBeenCalled();
});

it("does not present candidates when this member's batch read is refused", async () => {
  const { plan, context } = await planDirectoryRead("conversationCandidates", { applicationId: "app-builder" });
  await expect(Promise.resolve().then(() => plan.present([{ status: "forbidden", error: "Denied" }], context)))
    .rejects.toMatchObject({ status: 403 });
  expect(mocks.channelAgents).not.toHaveBeenCalled();
});

it("combines four sources with localized category fields and stable outputs", async () => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  const rows = await directory.listFromBatch({ VIEW: allLocal, EDIT: allLocal }, {
    retriever: { ...retrieval, editable: true }, applicationNames,
  });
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
    [diagnosisId, "", ["Operations diagnosis", ""]],
    [retrievalId, "", ["Data retrieval", ""]],
  ]);
  expect(fetchOwner).not.toHaveBeenCalled();
  await expect(presentDirectoryCount(local.map(agent => agent.id), 1)).resolves.toEqual({ rows: [], total: 5 });
});

it("projects delegation candidate owner references without a duplicate observe row", async () => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  const rows = await directory.listFromBatch({ VIEW: allLocal, EDIT: allLocal }, {
    retriever: { ...retrieval, editable: true }, applicationNames,
  });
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

it("omits hidden local system agents without loading their model settings and keeps the other sources", async () => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  decision.mockImplementation(request => "target" in request &&
    (request.target.id === customId || (request.target.id === builderId && request.verb === "VIEW")));
  retrievalRead.mockImplementation(() => Response.json({ success: false, code: 403 }, { status: 403 }));
  const rows = await directory.listFromBatch({ VIEW: range(customId, builderId), EDIT: range(customId) }, {
    retriever: null, applicationNames,
  });
  expect(rows.map(row => row.primaryKey)).toEqual([customId, builderId]);
  expect(rows.find(row => row.primaryKey === builderId)?.outputs).toMatchObject({ category: "system", canEdit: false, canGrant: false });
  await expect(presentDirectoryCount([customId, builderId], 0)).resolves.toMatchObject({ total: 2 });
  expect(mocks.opsDiagnosis).not.toHaveBeenCalled();
  decision.mockReturnValue(false);
  await expect(directory.listFromBatch({ VIEW: range(), EDIT: range() }, { retriever: null, applicationNames })).resolves.toEqual([]);
  await expect(presentDirectoryCount([], 0)).resolves.toMatchObject({ total: 0 });
  await expect(directory.listFromBatch({ VIEW: range(), EDIT: range() }, {
    retriever: { ...retrieval, editable: false }, applicationNames,
  })).resolves.toMatchObject([{ primaryKey: retrievalId, outputs: { canEdit: false, canGrant: false } }]);
  await expect(presentDirectoryCount([], 1)).resolves.toMatchObject({ total: 1 });
});

it("shows all system definitions with editable models in the administrator settings directory", async () => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  const scopes = { VIEW: range(presetId, customId, builderId, diagnosisId), EDIT: range(customId, builderId, diagnosisId) };
  const rows = await directory.listFromBatch(scopes, { retriever: { ...retrieval, editable: true }, applicationNames });
  expect(rows.filter(row => row.outputs?.category === "system").map(row => [row.primaryKey, row.outputs?.canEdit]))
    .toEqual(expect.arrayContaining(systemIds.map(id => [id, true])));
  expect(mocks.summaries).toHaveBeenCalledWith(owner.domainId, scopes.VIEW, { includeSystem: true, editRange: scopes.EDIT });
  mocks.opsDiagnosis.mockClear();
  const restricted = await directory.listFromBatch({ VIEW: range(customId), EDIT: range() }, { retriever: null, applicationNames });
  expect(restricted.map(row => row.primaryKey)).toEqual([customId]);
  expect(mocks.opsDiagnosis).not.toHaveBeenCalled();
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

/** What the ontology service answers for the retriever it defines. */
const retrieverDefinition = {
  systemPrompt: "Retrieve datasets",
  skills: [{ ...platformSkillRef("ontoplato-query"), preload: true }, { ...platformSkillRef("ontoplato-data-retrieval"), preload: true }],
  delegationTargets: [],
};

function systemFormFacts(id: string, editable: boolean): JavaPanelReadResult {
  return { status: "ready", payload: id === retrievalId
    ? { retriever: { ...retrieval, editable }, modelChoices, definition: retrieverDefinition } : { editable, modelChoices } };
}

it.each(systemIds)("checks view and edit separately for system agent %s", async id => {
  const directory = createAgentDefinitionDirectory(owner, credentials);
  decision.mockImplementation(request => "verb" in request && request.verb === "VIEW");
  canManage = false;
  retrievalRead.mockImplementation(() => Response.json({ success: true, data: { ...retrieval, editable: false } }));
  retrievalWrite.mockImplementation(() => Response.json({ success: false, code: 403 }, { status: 403 }));
  const agent = local.find(agent => agent.id === id)!;
  const record = id === retrievalId
    ? directory.retrievalRecordFromBatch({ retriever: { ...retrieval, editable: false } })
    : await directory.localRecordFromBatch(agent as unknown as Parameters<typeof directory.localRecordFromBatch>[0], {
      editable: false, applicationName: "Linked application",
    });
  const expectedApplicationId = id === builderId ? "app-builder" : id === diagnosisId ? "operations" : null;
  expect(record.outputs).toEqual({ category: "system", canEdit: false, canGrant: false, applicationId: expectedApplicationId });
  expect(record.fields?.domainShared).toBeUndefined();
  expect(rpcBodies("agent-access")).toEqual([]);
  const form = await readSystemAgentForm(id, systemFormFacts(id, false));
  expect(form.fields.find(field => field.path === "/modelSelection")).toMatchObject({
    readOnly: true, readOnlyReason: agentDefinitionOperationLocales.en["panels.agentForm.editReadOnly"],
  });
  const host = operationHost(requester);
  const input = { values: { modelSelection }, submittedFields: ["/modelSelection"] };
  const saveCode = id === retrievalId ? "FORBIDDEN" : "OBJECT_FORBIDDEN";
  await expect(save.execute(host, target(id), input, "intent")).resolves.toMatchObject({ kind: "refusal", code: saveCode });
  await expect(grant.execute(host, target(id), { ...policy, verb: "edit" }, "intent")).resolves.toMatchObject({ kind: "refusal", code: "FORBIDDEN" });
  expect(await deleteRefusal(id)).toEqual({ reason: cannotDeleteSystemAgent });
  expect(mocks.saveBuilder).not.toHaveBeenCalled();
  expect(mocks.saveDiagnosis).not.toHaveBeenCalled();
  if (id === retrievalId) {
    expect(rpcBodies("decide-batch")).toEqual([]);
    expect(retrievalWrite).toHaveBeenCalledTimes(1);
  } else {
    expect(retrievalWrite).not.toHaveBeenCalled();
  }
  decision.mockReturnValue(false);
  retrievalRead.mockImplementation(() => Response.json({ success: false, code: 403 }, { status: 403 }));
  await expect(readSystemAgentForm(id, { status: "forbidden", error: "Agent VIEW required" })).rejects.toMatchObject({ status: 403 });
});

it.each(systemIds)("allows editors to change grants for system agent %s", async id => {
  const host = operationHost(requester);
  await expect(grant.execute(host, target(id), { ...policy, verb: "view" }, "intent")).resolves.toMatchObject({ kind: "success" });
  await expect(revoke.execute(host, target(id), policy, "intent")).resolves.toMatchObject({ kind: "success" });
  await expect(share.execute(host, target(id), { shared: false }, "intent")).resolves.toMatchObject({ kind: "success" });
  expect(rpcBodies("agent-level")).toEqual([
    { ...definition(id), ...policy, level: "VIEW" },
    { ...definition(id), ...policy, level: null },
  ]);
  expect(rpcBodies("domain-use")).toEqual([{ ...definition(id), shared: false }]);
});

it.each(systemIds)("exposes only the model as an editable field for %s", async id => {
  const form = await readSystemAgentForm(id, systemFormFacts(id, true));
  // Each system agent also shows what it runs with, read-only, as its owner defines it.
  expect(form.sections?.map(section => section.key)).toEqual(["basics", "model", "prompt", "capabilities"]);
  expect(form.fields.map(field => [field.path, field.readOnly, field.section])).toEqual([
    ["/name", true, "basics"], ["/description", true, "basics"], ["/modelSelection", false, "model"],
    ["/systemPrompt", true, "prompt"], ["/skills", true, "capabilities"], ["/delegationTargets", true, "capabilities"],
  ]);
  expect(form.fields[2].control).toEqual({ kind: "select", presentation: "cascade", options: modelChoices.options });
  expect(form.fields.slice(3).map(field => field.readOnlyReason)).toEqual(Array(3).fill(en["panels.agentForm.systemReadOnly"]));
  // The diagnosis prompt carries the server time, so it is compared by the parts the run puts in.
  if (id === builderId) expect(form.values.systemPrompt).toEqual(defaultSystemPrompt(APP_BUILDER_KIND, "en"));
  else if (id === diagnosisId) expect(form.values.systemPrompt).toEqual(expect.stringContaining(ARTIFACT_MARKDOWN_PROMPT));
  else expect(form.values.systemPrompt).toBe(retrieverDefinition.systemPrompt);
  // The retriever's session skill is not one the app builder's run can serve, so its page does not list it.
  expect(form.values.skills).toEqual(id === builderId
    ? (await appBuilderSkills("en")).filter(skill => skill.name !== "ontoplato-data-retrieval")
    : id === diagnosisId ? [...OPS_DIAGNOSIS.skills] : retrieverDefinition.skills);
  expect(form.values.delegationTargets).toEqual([]);
  const host = operationHost(requester);
  expect(await deleteRefusal(id)).toEqual({ reason: cannotDeleteSystemAgent });
  await expect(remove.execute(host, target(id), {}, "intent")).resolves.toEqual({
    kind: "refusal", code: "SYSTEM_AGENT_READ_ONLY", message: cannotDeleteSystemAgent,
  });
});

it("routes model saves to the three owners with the initiator's credentials", async () => {
  const host = operationHost(requester, undefined, { owner, credentials: { token: "executor-token" } });
  // The form sends back the read-only values it shows; only the model is written.
  const input = { values: {
    name: "Read-only name", modelSelection, systemPrompt: "Read-only prompt", skills: [...OPS_DIAGNOSIS.skills], delegationTargets: [],
  }, submittedFields: ["/modelSelection"] };
  for (const id of [builderId, diagnosisId, retrievalId]) {
    expect(save.draftInput(input, target(id))).toEqual({ modelSelection });
    await expect(save.execute(host, target(id), input, "intent")).resolves.toMatchObject({
      kind: "success", data: { modelSelection }, affected: { objects: [{ objectType: AGENT_DEFINITION, primaryKey: id }] },
    });
  }
  expect(rpcBodies("decide-batch")).toEqual([builderId, diagnosisId].map(id => ({
    requests: [{ ...definition(id), verb: "EDIT" }],
  })));
  for (const [, init] of rpcCalls("decide-batch")) {
    expect(new Headers(init?.headers).get("tk")).toBe("reader-token");
  }
  expect(mocks.saveBuilder).toHaveBeenCalledWith(owner, builderId, modelSelection);
  expect(mocks.saveDiagnosis).toHaveBeenCalledWith(owner, diagnosisId, modelSelection);
  expect(fetchOwner).toHaveBeenCalledWith(`http://owner.test/ontology/ai/agent-models/${retrievalId}`, expect.objectContaining({
    method: "PUT", body: JSON.stringify({ modelSelection }), headers: expect.any(Headers),
  }));
  const retrievalPut = fetchOwner.mock.calls.find(([, init]) => init?.method === "PUT");
  expect(new Headers(retrievalPut?.[1]?.headers).get("tk")).toBe("reader-token");
  expect(save.projectResult!({ modelSelection }, {} as never)).toEqual({ modelSelection });

  retrievalWrite.mockReturnValueOnce(Response.json({ success: false, code: 403, message: "Grant denied by owner" }, { status: 403 }));
  await expect(save.execute(host, target(retrievalId), input, "intent")).resolves.toEqual({
    kind: "refusal", code: "FORBIDDEN", message: "Grant denied by owner",
  });
});

it("reads the stored retriever model for an empty selection", async () => {
  const host = operationHost(requester);
  const values = { modelSelection: { modelId: "unsaved-model" }, name: "Unsaved name" };
  await expect(save.execute(host, target(retrievalId), { values, submittedFields: [] }, "intent")).resolves.toEqual({
    kind: "success", data: { modelSelection },
    affected: { objects: [{ objectType: AGENT_DEFINITION, primaryKey: retrievalId }], objectTypes: [AGENT_DEFINITION] },
  });
  expect(retrievalRead).toHaveBeenCalledTimes(1);
  expect(retrievalWrite).not.toHaveBeenCalled();
});

it.each([
  {
    locale: "en", hostLocale: undefined,
    invalid: "Invalid system agent model selection", selectionOnly: "Only the model selection can be changed",
  },
  {
    locale: "zh-CN", hostLocale: "zh-CN",
    invalid: "系统智能体的模型选择无效", selectionOnly: "只能修改模型选择",
  },
])("uses the request locale for system model save refusals and writes valid selections in $locale", async ({ hostLocale, invalid, selectionOnly }) => {
  const initiator = { owner, credentials: { ...credentials, locale: hostLocale ? "en" : "zh-CN" } };
  const executor = { owner, credentials: { token: "executor-token", locale: "en" } };
  const host = { ...operationHost(initiator, undefined, executor), locale: hostLocale };
  const selected = target(retrievalId);
  const values = { modelSelection, name: "Read-only name" };
  await expect(save.execute(host, selected, { values, submittedFields: ["/name"] }, "intent")).resolves.toEqual({
    kind: "refusal", code: "INVALID_REQUEST", message: selectionOnly,
  });
  await expect(save.execute(host, selected, {
    values: { modelSelection: { modelId: 42 } }, submittedFields: ["/modelSelection"],
  }, "intent")).resolves.toEqual({ kind: "refusal", code: "INVALID_REQUEST", message: invalid });
  expect(fetchOwner).not.toHaveBeenCalled();

  await expect(save.execute(host, selected, { values, submittedFields: ["/modelSelection"] }, "intent")).resolves.toEqual({
    kind: "success", data: { modelSelection },
    affected: { objects: [{ objectType: AGENT_DEFINITION, primaryKey: retrievalId }], objectTypes: [AGENT_DEFINITION] },
  });
  expect(retrievalWrite).toHaveBeenCalledTimes(1);
  const [[, request]] = fetchOwner.mock.calls;
  expect(request).toMatchObject({ method: "PUT", body: JSON.stringify({ modelSelection }) });
  expect(new Headers(request?.headers).get("tk")).toBe(initiator.credentials.token);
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

it.each(Object.entries(agentDefinitionOperationLocales))("provides all agent operation messages in %s", (_locale, messages) => {
  expect(Object.keys(messages).sort()).toEqual(Object.keys(agentDefinitionOperationLocales.en).sort());
  for (const message of Object.values(messages)) expect(message.trim()).not.toBe("");
});
