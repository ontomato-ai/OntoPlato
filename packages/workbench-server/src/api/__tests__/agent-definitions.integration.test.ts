import { once } from "node:events";
import { randomUUID } from "node:crypto";
import express from "express";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { assistantAgentDefinitionListSchema, assistantAgentInputSchema } from "@ontomato/contracts/assistant-chat";
import type { ProductStorageFirstPublication } from "@ontomato/contracts/java-product-storage";
import { AGENT_DEFINITION, DELETE_AGENT } from "@ontomato/contracts/panel-client-requests";
import { panelFormDescriptionSchema } from "@ontomato/contracts/panel-projection";
import { config } from "../../config/application";
import { createFakeJavaProductStorage } from "../../__tests__/fixtures/java-product-storage";

const state = vi.hoisted(() => ({
  skillView: vi.fn(),
  hiddenSkills: vi.fn(),
  visibleSkills: vi.fn(),
  validateSkills: vi.fn().mockResolvedValue([]),
  setting: vi.fn(),
  prepare: vi.fn(),
}));
vi.mock("../../config/environment", async original => {
  const { environment } = await original<typeof import("../../config/environment")>();
  return {
    environment: {
      ...environment,
      agentRuntime: () => ({
        ...environment.agentRuntime(),
        queryServiceToken: "fixture-service",
      }),
    },
  };
});
const certainSkillView = { requireCertainStoredSkill: () => undefined };
vi.mock("../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient: class {
    async engines() {
      return {
        defaultEngine: "pi",
        engines: [
          { id: "pi", displayName: "PI" },
          { id: "codex", displayName: "Codex" },
        ],
      };
    }
    async checkChatModelSelections(selections: { modelId: string | null; reasoningLevel?: string }[]) {
      return selections.map(({ modelId, reasoningLevel }) => ({
        modelAllowed: modelId === null || modelId === "configured",
        reasoningAllowed: modelId === null ? reasoningLevel === undefined : reasoningLevel !== "max",
      }));
    }
  },
}));
vi.mock("../../services/assistant/execution-setting", () => ({
  validateExecutionSetting: state.setting,
  prepareExecutionSetting: state.prepare,
  readExecutionOptions: async () => ({ canSetExecutionUser: false, users: [], selected: null }),
}));
vi.mock("../../services/assistant/skills", () => ({
  validateAssistantSkills: state.validateSkills,
  readAssistantSkillView: state.skillView,
  hasHiddenAssistantSkillRefs: state.hiddenSkills,
  visibleAssistantSkillRefs: state.visibleSkills,
}));
vi.mock("../../services/skills/operations", () => ({
  withDomainSkills: async (_domain: string, work: () => Promise<unknown>) => work(),
}));
// The model settings owner's choices for the form's model field come from the data engine, which this suite does not run.
vi.mock("../../services/assistant/model-panel-form", async original => ({
  ...await original<typeof import("../../services/assistant/model-panel-form")>(),
  readModelChoices: async () => ({ options: [] }),
  readKnowledgeSpaceOptions: async () => [],
}));

import assistantRouter from "../routes/assistant";
import { HttpError } from "../../utils/errors";
import {
  createAgentDefinition,
  filterReadableAgentDefinitions,
  saveAgentDefinition,
  saveAgentDefinitionSnapshot,
  validateAgentDefinition,
  type AgentDefinitionSkillSelection,
} from "../../services/assistant/definitions";
import { listAgentExecutionUserRelations, listAgentSkillRelations } from "../../services/assistant/definition-relations";
import { readAssistantSkillView } from "../../services/assistant/skills";
import { agentRowFromStoredRecord } from "../../services/assistant/store";
import type { PanelOperationHost } from "../../services/product-panels/server-operations";
import { tForLocale as agentDefinitionOperationText } from "../../i18n";
import { panelServerOperation } from "../../services/product-panels/server-operations";
import { registeredRecordWrite } from "../../services/product-panels/__tests__/registered-operations-fixture";
import { ready, refusalsOf } from "../../services/product-panels/__tests__/availability-fixture";

describe("agent definitions on Java unified storage", () => {
  const previousQueryUrl = config.dataQuery.baseUrl;
  const fakeStorage = createFakeJavaProductStorage();
  let workbenchServer: Server;
  let javaServer: Server;
  let base: string;
  const owner = { userId: "owner", domainId: "skill-selection" };
  const savedSkill = { namespace: { kind: "domain" as const, domainId: owner.domainId }, name: "stored-page-skill" };
  let viewedKeys: string[] = [];
  let nextDecideResponse: { status: number; body: unknown } | null = null;
  const authCalls: Array<{ path: string; body: unknown; tk?: string }> = [];
  const upsertEvents: Array<{
    id: string;
    domainId: string;
    created: boolean;
    firstPublication?: ProductStorageFirstPublication | null;
    skills: unknown;
  }> = [];
  const form = { name: "Agent", description: "", icon: null, enabled: true, systemPrompt: "Before" };
  const write = (method: string, id: string, input: object) => fetch(base + (method === "POST" ? "" : "/" + id), {
    method,
    headers: { "Content-Type": "application/json", "Idempotency-Key": id },
    body: JSON.stringify(input),
  });
  const stored = (id: string, domainId = owner.domainId) => {
    const rec = fakeStorage.get(domainId, "AGENT", id);
    return rec ? agentRowFromStoredRecord(rec) : undefined;
  };
  const seedAgent = (
    id: string,
    domainId: string,
    overrides: Partial<{
      kind: string;
      ownerId: string | null;
      sortOrder: number;
      applicationId: string;
      name: string;
      description: string;
      enabled: boolean;
      systemPrompt: string | null;
      skills: unknown[];
      executionUserId: string | null;
      modelSelection: { modelId: string | null };
    }> = {},
  ) => {
    const name = overrides.name ?? "Agent";
    const enabled = overrides.enabled ?? true;
    fakeStorage.seed({
      domainId,
      kind: "AGENT",
      id,
      ownerId: overrides.ownerId === undefined ? null : overrides.ownerId,
      name,
      status: enabled ? "ACTIVE" : "DISABLED",
      definition: {
        kind: overrides.kind ?? id,
        name,
        description: overrides.description ?? "",
        icon: null,
        enabled,
        systemPrompt: overrides.systemPrompt === undefined ? "" : overrides.systemPrompt,
        engine: "pi",
        modelSelection: overrides.modelSelection ?? { modelId: null },
        skills: overrides.skills ?? [],
        classNames: [],
        enabledMcpServiceIds: [],
        delegationTargets: null,
        sortOrder: overrides.sortOrder ?? 0,
        applicationId: overrides.applicationId ?? "agents",
        executionUserId: overrides.executionUserId ?? null,
      },
    });
  };

  beforeAll(async () => {
    const javaApp = express();
    javaApp.use(express.json());
    javaApp.post("/authorization/objects/decide-batch", (req, res) => {
      authCalls.push({ path: "decide-batch", body: req.body, tk: req.header("tk") });
      if (nextDecideResponse) {
        const current = nextDecideResponse;
        nextDecideResponse = null;
        res.status(current.status).json(current.body);
        return;
      }
      const { requests } = req.body as { requests: unknown[] };
      res.json({ decisions: requests.map(() => ({ allowed: true })) });
    });
    javaApp.post("/authorization/objects/read-ranges", (req, res) => {
      authCalls.push({ path: "read-ranges", body: req.body, tk: req.header("tk") });
      res.json({
        ranges: { VIEW: { authorId: owner.userId, all: false, objectIds: viewedKeys } },
      });
    });
    fakeStorage.mount(javaApp, {
      token: "fixture-service",
      onUpsert: (_req, event) => {
        if (event.record.kind === "AGENT") {
          upsertEvents.push({
            id: event.record.id,
            domainId: event.record.domainId,
            created: event.created,
            firstPublication: event.firstPublication,
            skills: event.record.definition?.skills,
          });
        }
      },
    });
    javaServer = createServer(javaApp);
    javaServer.listen(0, "127.0.0.1");
    await once(javaServer, "listening");
    config.dataQuery.baseUrl = `http://127.0.0.1:${(javaServer.address() as AddressInfo).port}`;

    const app = express();
    app.use(express.json());
    app.use((req, _res, next) => {
      Object.assign(req, owner, { token: "editor", locale: req.header("Accept-Language") ?? "en" });
      next();
    });
    app.use("/api/assistant", assistantRouter);
    workbenchServer = createServer(app);
    await new Promise<void>(resolve => workbenchServer.listen(0, "127.0.0.1", resolve));
    base = `http://127.0.0.1:${(workbenchServer.address() as AddressInfo).port}/api/assistant/agent-definitions`;
  });

  beforeEach(() => {
    fakeStorage.clear();
    authCalls.length = 0;
    upsertEvents.length = 0;
    viewedKeys = [];
    nextDecideResponse = null;
    state.skillView.mockReset().mockResolvedValue(certainSkillView);
    state.hiddenSkills.mockReset().mockImplementation((_refs, skillView: { hidden?: boolean }) => skillView.hidden === true);
    state.visibleSkills.mockReset().mockImplementation((refs, skillView: { hidden?: boolean }) => skillView.hidden ? [] : refs);
    state.validateSkills.mockReset().mockResolvedValue([]);
    state.setting.mockReset();
    state.prepare.mockReset();
  });

  afterAll(async () => {
    config.dataQuery.baseUrl = previousQueryUrl;
    if (workbenchServer) await new Promise<void>((resolve, reject) => workbenchServer.close(error => error ? reject(error) : resolve()));
    if (javaServer) {
      javaServer.closeAllConnections();
      await new Promise<void>((resolve, reject) => javaServer.close(error => error ? reject(error) : resolve()));
    }
  });

  it("paginates only visible definition summaries, including a disabled author or VIEW grant", async () => {
    const ids = Array.from({ length: 7 }, (_, i) => `00000000-0000-4000-8000-${String(i + 1).padStart(12, "0")}`);
    const [author, granted, hidden, foreign, builder, diagnosis, after] = ids;
    viewedKeys = [granted, foreign, builder, diagnosis];
    const samples = [
      [author, owner.domainId, "author", owner.userId, 0, "agents"],
      [granted, owner.domainId, "granted", null, 0, "agents"],
      [hidden, owner.domainId, "hidden", "another", 0, "agents"],
      [foreign, "foreign-domain", "foreign", owner.userId, 0, "agents"],
      [builder, owner.domainId, "app-builder", owner.userId, 0, "app-builder"],
      [diagnosis, owner.domainId, "ops-diagnosis", owner.userId, 0, "operations"],
      [after, owner.domainId, "later", owner.userId, 1, "agents"],
    ] as const;
    for (const [id, domainId, kind, ownerId, sortOrder, applicationId] of samples) {
      seedAgent(id, domainId, {
        kind,
        ownerId,
        sortOrder,
        applicationId,
        name: "Same name",
        description: "Summary",
        enabled: false,
        systemPrompt: "Hidden prompt",
        skills: [savedSkill],
        executionUserId: "hidden-user",
      });
    }
    state.skillView.mockClear();
    authCalls.length = 0;

    const first = await fetch(`${base}?limit=1`);
    expect(first.status).toBe(200);
    const page = assistantAgentDefinitionListSchema.parse(await first.json());
    expect(page.agents).toEqual([{ id: author, name: "Same name", description: "Summary", enabled: false, icon: null, applicationId: "agents" }]);
    expect(page.nextCursor).not.toBeNull();

    const next = await fetch(`${base}?limit=4&cursor=${encodeURIComponent(page.nextCursor!)}`);
    expect(next.status).toBe(200);
    const last = assistantAgentDefinitionListSchema.parse(await next.json());
    expect(last.agents.map(agent => agent.id)).toEqual([granted, builder, diagnosis, after]);
    expect(last.nextCursor).toBeNull();
    expect((await fetch(`${base}?cursor=invalid`)).status).toBe(400);
    expect(authCalls.map(({ path, body }) => [path, body])).toEqual([
      ["read-ranges", { kind: "AGENT", verbs: ["VIEW"] }],
      ["read-ranges", { kind: "AGENT", verbs: ["VIEW"] }],
    ]);
    expect(state.skillView).not.toHaveBeenCalled();

    const viewer = { token: "editor" };
    await expect(listAgentExecutionUserRelations(owner, viewer, granted)).resolves.toEqual([
      { id: granted, name: "Same name", executionUserId: "hidden-user" },
    ]);
    expect(state.skillView).not.toHaveBeenCalled();
    state.skillView.mockResolvedValueOnce({ hidden: true });
    await expect(listAgentSkillRelations(owner, viewer, granted)).resolves.toEqual([{ id: granted, name: "Same name", skills: [] }]);
    await expect(listAgentSkillRelations(owner, viewer, granted)).resolves.toEqual([{ id: granted, name: "Same name", skills: [savedSkill] }]);
    await expect(listAgentSkillRelations(owner, viewer, hidden)).resolves.toEqual([]);
  });

  it("uses the same localized refusal for the delete button, agent operation and REST request, and blocks deletion when referenced by projections", async () => {
    const remove = registeredRecordWrite(DELETE_AGENT);
    expect(remove.handlerRef).toBe(DELETE_AGENT);
    const locale = "zh-CN";
    const actor = { owner, credentials: { token: "editor", locale } };
    const host: PanelOperationHost = {
      initiator: actor,
      executor: actor,
      locale,
      request: async () => { throw new Error("The definition owner is the Workbench Server"); },
      requestWorkbench: (path, init) => fetch(base.slice(0, -"/assistant/agent-definitions".length) + path, {
        ...init,
        headers: { "Accept-Language": locale },
      }),
    };
    const target = (id: string) => ({ kind: "object" as const, objectType: AGENT_DEFINITION, primaryKey: id });
    const refusal = async (id: string) => (await refusalsOf(remove, [target(id)], () => ready(true),
      { context: { ...actor, locale } })).refusals[0];
    const reason = agentDefinitionOperationText(locale, "panels.agentDefinition.presetCannotDelete");
    expect(reason).not.toBe(agentDefinitionOperationText("en", "panels.agentDefinition.presetCannotDelete"));

    for (const kind of ["regular", "analysis", "knowledge-governance"]) {
      const id = randomUUID();
      seedAgent(id, owner.domainId, { kind });
      expect(await refusal(id)).toEqual({ reason });
      const response = await fetch(base + "/" + id, { method: "DELETE", headers: { "Accept-Language": locale } });
      expect(response.status).toBe(403);
      expect((await response.json()).error).toEqual({ code: "PRESET_AGENT_READ_ONLY", message: reason });
      expect(await remove.execute(host, target(id), {}, id)).toEqual({
        kind: "refusal",
        code: "PRESET_AGENT_READ_ONLY",
        message: reason,
      });
      expect(stored(id)).toMatchObject({ kind });
    }

    const custom = randomUUID();
    seedAgent(custom, owner.domainId, { kind: custom, ownerId: owner.userId, name: "Custom Agent" });
    fakeStorage.seed({
      domainId: owner.domainId,
      kind: "PROJECTION",
      id: "order-table-proj",
      ownerId: owner.userId,
      name: "Order Table",
      status: "ACTIVE",
      definition: {
        name: "Order Table",
        conversationEntry: { target: { kind: "id", id: custom } },
      },
    });
    const blockedResponse = await fetch(base + "/" + custom, { method: "DELETE", headers: { "Accept-Language": locale } });
    expect(blockedResponse.status).toBe(409);
    const blockedBody = await blockedResponse.json();
    expect(blockedBody.error).toEqual({
      code: "OBJECT_IN_USE",
      message: "该智能体仍被以下投影引用，无法删除：Order Table。",
    });
    expect(blockedBody.details).toEqual({
      projections: [{ id: "order-table-proj", name: "Order Table" }],
    });
    expect(await remove.execute(host, target(custom), {}, custom)).toEqual({
      kind: "refusal",
      code: "OBJECT_IN_USE",
      message: "该智能体仍被以下投影引用，无法删除：Order Table。",
      details: { projections: [{ id: "order-table-proj", name: "Order Table" }] },
    });

    // After removing the projection reference, deletion succeeds.
    fakeStorage.deleteRaw(owner.domainId, "PROJECTION", "order-table-proj");
    expect(await refusal(custom)).toBeUndefined();
    expect(await remove.execute(host, target(custom), {}, custom)).toMatchObject({ kind: "success" });
    expect(stored(custom)).toBeUndefined();
    await expect(refusal(custom)).rejects.toMatchObject({ status: 404 });
    expect((await fetch(base + "/" + custom, { method: "DELETE" })).status).toBe(404);
  });

  it("creates and replays a UUID definition with its selected class range", async () => {
    const id = randomUUID();
    const input = assistantAgentInputSchema.parse({
      name: "Scoped agent",
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "Analyze the selected classes",
      skills: [],
      classNames: ["org"],
      enabledMcpServiceIds: [],
      sortOrder: 0,
    });
    const scopedOwner = { userId: "owner", domainId: "domain" };
    authCalls.length = 0;
    const result = await createAgentDefinition(id, input, scopedOwner, {});
    expect(result.id).toBe(id);
    expect(result.classNames).toEqual(["org"]);
    expect(await createAgentDefinition(id, input, scopedOwner, {})).toEqual(result);
    expect(stored(id, scopedOwner.domainId)?.kind).toBe(id);
    expect(authCalls.map(({ path, body }) => [path, body])).toEqual([
      ["decide-batch", { requests: [{ save: "AGENT" }] }],
      ["decide-batch", { requests: [{ save: "AGENT" }] }],
    ]);
  });

  it("sends firstPublication in the upsert transaction once for domain or policy access and private for self", async () => {
    const id = randomUUID();
    const input = assistantAgentInputSchema.parse({ ...form, skills: [], publicationAccess: { kind: "domain" } });
    const created = await createAgentDefinition(id, input, owner, { token: "editor" });
    expect(await createAgentDefinition(id, input, owner, { token: "editor" })).toEqual(created);
    expect(upsertEvents.filter(event => event.id === id)).toEqual([
      expect.objectContaining({
        id,
        created: true,
        firstPublication: { access: "domain", policyId: null },
      }),
    ]);

    const selfId = randomUUID();
    const selfInput = assistantAgentInputSchema.parse({ ...form, skills: [], publicationAccess: { kind: "self" } });
    await createAgentDefinition(selfId, selfInput, owner, { token: "editor" });
    expect(upsertEvents.filter(event => event.id === selfId)).toEqual([
      expect.objectContaining({
        id: selfId,
        created: true,
        firstPublication: { access: "private", policyId: null },
      }),
    ]);
    expect(assistantAgentInputSchema.safeParse({
      ...form,
      skills: [],
      publicationAccess: { kind: "policy", policyId: "analyst-policy" },
    }).success).toBe(true);
    expect(assistantAgentInputSchema.safeParse({
      ...form,
      skills: [],
      publicationAccess: { kind: "policy", policyId: "" },
    }).success).toBe(false);
  });

  it("leaves unconfigured engine null for the runtime default, validates installed engines, and preserves engine on an omitted update", async () => {
    const id = randomUUID();
    const input = assistantAgentInputSchema.parse({ ...form, skills: [] });
    expect((await createAgentDefinition(id, input, owner, {})).engine).toBeNull();
    expect((await saveAgentDefinition(id, { ...input, engine: "codex" }, owner, {})).engine).toBe("codex");
    const { engine: _engine, ...unchanged } = input;
    expect((await saveAgentDefinition(id, { ...unchanged, name: "Renamed" }, owner, {})).engine).toBe("codex");
    await expect(saveAgentDefinition(id, { ...input, engine: "uninstalled" }, owner, {})).rejects.toMatchObject({
      status: 400,
      errors: [{ field: "/engine", code: "target_unavailable" }],
    });
    expect((await saveAgentDefinition(id, { ...input, engine: null }, owner, {})).engine).toBeNull();
  });

  it("keeps stored order on an omitted update and accepts explicit order", async () => {
    const id = randomUUID();
    const orderOwner = { userId: "owner", domainId: "ordering" };
    const input = assistantAgentInputSchema.parse({
      name: "Ordered",
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "",
      skills: [],
    });
    expect((await createAgentDefinition(id, input, orderOwner, {})).sortOrder).toBe(0);
    expect((await saveAgentDefinition(id, { ...input, sortOrder: 7 }, orderOwner, {})).sortOrder).toBe(7);
    expect((await saveAgentDefinition(id, { ...input, name: "Renamed" }, orderOwner, {})).sortOrder).toBe(7);
    expect((await saveAgentDefinition(id, { ...input, sortOrder: 0 }, orderOwner, {})).sortOrder).toBe(0);
  });

  it("round-trips delegation target null, empty, and configured lists through full and panel partial saves", async () => {
    const id = randomUUID();
    const targetWorkbenchId = randomUUID();
    await createAgentDefinition(targetWorkbenchId, assistantAgentInputSchema.parse({ ...form, name: "Delegated target", skills: [] }), owner, {});
    const targets = [
      { providerId: "workbench", agentId: targetWorkbenchId },
      { providerId: "ontology", agentId: "dd3b91b9-9214-4aa6-9937-fb07fd37b232" },
    ];
    const input = assistantAgentInputSchema.parse({ ...form, skills: [] });
    expect((await createAgentDefinition(id, input, owner, {})).delegationTargets).toBeNull();
    expect(stored(id)?.delegation_targets).toBeNull();

    const configured = { ...input, delegationTargets: targets };
    expect((await saveAgentDefinition(id, configured, owner, {})).delegationTargets).toEqual(targets);
    expect(stored(id)?.delegation_targets).toEqual(targets);

    const { delegationTargets: _delegationTargets, ...omitted } = configured;
    expect((await saveAgentDefinition(id, omitted, owner, {})).delegationTargets).toEqual(targets);
    expect(stored(id)?.delegation_targets).toEqual(targets);

    const selection = { credentials: { token: "editor" }, view: certainSkillView as unknown as AgentDefinitionSkillSelection["view"] };
    const { delegationTargets: _panelTargets, ...valuesWithoutTargets } = configured;
    await saveAgentDefinitionSnapshot(id, {
      values: { ...valuesWithoutTargets, name: "Panel rename" },
      submittedFields: ["/name"],
    }, owner, { token: "editor" }, selection);
    expect(stored(id)?.delegation_targets).toEqual(targets);

    const cleared = await saveAgentDefinitionSnapshot(id, {
      values: { ...configured, delegationTargets: null },
      submittedFields: ["/delegationTargets"],
    }, owner, { token: "editor" }, selection);
    expect(cleared.definition.delegationTargets).toBeNull();
    expect(stored(id)?.delegation_targets).toBeNull();

    const empty = await saveAgentDefinitionSnapshot(id, {
      values: { ...configured, delegationTargets: [] },
      submittedFields: ["/delegationTargets"],
    }, owner, { token: "editor" }, selection);
    expect(empty.definition.delegationTargets).toEqual([]);
    expect(stored(id)?.delegation_targets).toEqual([]);
  });

  it("updates other fields without validating or altering the absent skills list", async () => {
    const id = randomUUID();
    expect((await write("POST", id, { ...form, skills: [savedSkill] })).status).toBe(201);
    state.validateSkills.mockClear();
    state.skillView.mockClear();
    state.hiddenSkills.mockClear();
    state.skillView.mockResolvedValueOnce({ hidden: true });
    const updated = await write("PUT", id, { ...form, name: "Renamed", systemPrompt: "After", modelSelection: { modelId: "configured" } });
    expect(updated.status).toBe(200);
    expect(await updated.json()).toMatchObject({ skills: [] });
    expect(stored(id)).toMatchObject({
      name: "Renamed",
      system_prompt: "After",
      model_selection: { modelId: "configured" },
      skills: [savedSkill],
    });
    expect(state.validateSkills).not.toHaveBeenCalled();
    expect(state.hiddenSkills).not.toHaveBeenCalled();
    expect(state.skillView).toHaveBeenCalledTimes(1);
    expect((await write("POST", randomUUID(), form)).status).toBe(400);
  });

  it("keeps rejected draft values in a form result and returns field errors when saving", async () => {
    const id = randomUUID();
    expect((await write("POST", id, { ...form, skills: [] })).status).toBe(201);
    const target = { kind: "object" as const, objectType: AGENT_DEFINITION, primaryKey: id };
    const values = {
      ...form,
      name: "Unsaved name",
      modelSelection: { modelId: "test/missing" },
      skills: [],
      classNames: [],
      enabledMcpServiceIds: [],
    };
    const errors = [{
      field: "/modelSelection",
      code: "target_unavailable",
      message: "The selected model does not exist in this domain",
    }];
    const describeForm = (draft?: typeof values) => fetch(base + "/form", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ target, values: draft, changedField: null }),
    });

    const draft = await describeForm(values);
    expect(draft.status).toBe(200);
    const draftForm = panelFormDescriptionSchema.parse(await draft.json());
    expect(draftForm).toMatchObject({ values, errors });
    expect(draftForm.fields.find(field => field.path === "/delegationTargets")).toMatchObject({
      section: "capabilities",
      control: { kind: "reference", objectType: AGENT_DEFINITION, multiple: true },
    });
    expect(panelFormDescriptionSchema.parse(await (await describeForm()).json()).errors).toEqual([]);

    const credentials = { token: "editor", locale: "en" };
    const actor = { owner, credentials };
    const host = {
      initiator: actor,
      executor: actor,
      skillView: await readAssistantSkillView(owner.domainId, credentials),
      requestWorkbench: (path: string, init: NonNullable<Parameters<typeof fetch>[1]>) =>
        fetch(new URL(`/api${path}`, base), { ...init, headers: { "Content-Type": "application/json" } }),
      request: async () => { throw new Error("The definition owner is the Workbench Server"); },
    };
    const save = panelServerOperation(`${AGENT_DEFINITION}.save`);
    if (save.kind !== "form.save") throw new Error("Expected the agent definition form save");
    const receipt = await save.execute(host, target, { values }, id);
    expect(receipt).toMatchObject({ kind: "refusal", code: "INVALID_REQUEST", errors });
    expect(stored(id)?.name).toBe(form.name);
  });

  it("keeps visible skills in the display of an update draft that omits skills", async () => {
    const id = randomUUID();
    const hiddenSkill = { ...savedSkill, name: "hidden-page-skill" };
    expect((await write("POST", id, { ...form, skills: [savedSkill, hiddenSkill] })).status).toBe(201);
    state.validateSkills.mockClear();
    state.hiddenSkills.mockClear();

    const target = { kind: "object", objectType: AGENT_DEFINITION, primaryKey: id };
    const values = {
      ...form,
      name: "Draft name",
      modelSelection: { modelId: null },
      classNames: [],
      enabledMcpServiceIds: [],
      executionUserId: null,
    };
    const describeForm = async (draft?: typeof values) => {
      state.skillView.mockResolvedValueOnce({ hidden: true });
      state.visibleSkills.mockImplementationOnce((refs: typeof savedSkill[]) => refs.filter(ref => ref.name !== hiddenSkill.name));
      const response = await fetch(base + "/form", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ target, values: draft, changedField: null }),
      });
      expect(response.status).toBe(200);
      return panelFormDescriptionSchema.parse(await response.json());
    };
    const baseline = await describeForm();
    const draft = await describeForm(values);
    expect(draft.values.name).toBe(values.name);
    expect(baseline.values.skills).toEqual([savedSkill]);
    expect(draft.values.skills).toEqual(baseline.values.skills);
    expect(state.validateSkills).not.toHaveBeenCalled();
    expect(state.hiddenSkills).not.toHaveBeenCalled();
    expect(stored(id)?.skills).toEqual([savedSkill, hiddenSkill]);
  });

  it("clears an explicitly submitted empty skill array through the existing validator", async () => {
    const id = randomUUID();
    expect((await write("POST", id, { ...form, skills: [savedSkill] })).status).toBe(201);
    expect((await write("PUT", id, { ...form, skills: [] })).status).toBe(200);
    expect(state.validateSkills).toHaveBeenLastCalledWith(owner.domainId, [], expect.objectContaining({ token: "editor" }), expect.anything());
    expect(stored(id)?.skills).toEqual([]);
  });

  it.each([
    { skills: [] },
    { skills: [{ namespace: { kind: "domain", domainId: owner.domainId }, name: "other-skill" }] },
  ])(
    "rejects an explicit change with a valid hidden reference before writing or preparing a Key",
    async ({ skills }) => {
      const id = randomUUID();
      expect((await write("POST", id, { ...form, skills: [savedSkill] })).status).toBe(201);
      const before = stored(id);
      state.prepare.mockClear();
      state.skillView.mockResolvedValueOnce({ hidden: true });
      const refusal = await write("PUT", id, { ...form, name: "Must not persist", executionUserId: "other", skills });
      expect(refusal.status).toBe(403);
      expect(await refusal.text()).not.toContain(savedSkill.name);
      expect(stored(id)).toEqual(before);
      expect(state.prepare).not.toHaveBeenCalled();
    },
  );

  it("defaults execution to self and preserves a selected user on an omitted update", async () => {
    const id = randomUUID();
    const execOwner = { userId: "owner", domainId: "execution" };
    const input = assistantAgentInputSchema.parse({
      name: "Execution",
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "Prompt",
      skills: [],
    });
    expect((await createAgentDefinition(id, input, execOwner, {})).executionUserId).toBeNull();
    expect((await saveAgentDefinition(id, { ...input, executionUserId: "target" }, execOwner, {})).executionUserId).toBe("target");
    expect((await saveAgentDefinition(id, { ...input, name: "Updated" }, execOwner, {})).executionUserId).toBe("target");
  });

  it("rejects unauthorized execution changes before either the definition or Key changes", async () => {
    const id = randomUUID();
    const deniedOwner = { userId: "operator", domainId: "denied" };
    const input = assistantAgentInputSchema.parse({
      name: "Protected",
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "Prompt",
      skills: [],
      executionUserId: "selected",
    });
    await createAgentDefinition(id, input, deniedOwner, { token: "original" });
    const before = stored(id, deniedOwner.domainId);
    state.prepare.mockClear();
    state.setting.mockImplementation(async (_owner, oldId, newId) => {
      if (oldId !== newId) throw new HttpError(403, "Denied", "FORBIDDEN");
    });
    for (const executionUserId of [null, "other"]) {
      await expect(saveAgentDefinition(id, { ...input, executionUserId }, deniedOwner, { token: "original" }))
        .rejects.toMatchObject({ status: 403 });
    }
    expect(stored(id, deniedOwner.domainId)).toEqual(before);
    expect(state.prepare).not.toHaveBeenCalled();
    const { executionUserId: _omitted, ...otherFields } = input;
    await validateAgentDefinition({ target: { objectType: AGENT_DEFINITION, id }, form: otherFields }, deniedOwner, { token: "original" });
    expect(state.prepare).not.toHaveBeenCalled();
  });

  it("persists selection, accepts default and rejects a missing reference before writing", async () => {
    const id = randomUUID();
    const selOwner = { userId: "owner", domainId: "selection" };
    const input = assistantAgentInputSchema.parse({
      name: "Selected",
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "Test",
      skills: [],
      modelSelection: { modelId: "configured" },
    });
    expect((await createAgentDefinition(id, input, selOwner, {})).modelSelection).toEqual({ modelId: "configured" });
    await expect(saveAgentDefinition(id, { ...input, modelSelection: { modelId: "test/missing" } }, selOwner, {})).rejects.toMatchObject({ status: 400 });
    expect((await saveAgentDefinition(id, { ...input, modelSelection: { modelId: null } }, selOwner, {})).modelSelection).toEqual({ modelId: null });
    const thinking = { modelId: "configured", reasoningLevel: "low" } as const;
    expect((await saveAgentDefinition(id, { ...input, modelSelection: thinking }, selOwner, {})).modelSelection).toEqual(thinking);
    await expect(saveAgentDefinition(id, { ...input, modelSelection: { modelId: "configured", reasoningLevel: "max" } }, selOwner, {}))
      .rejects.toMatchObject({ status: 400 });
    // Following the domain default takes its level too: a level of its own is refused.
    await expect(saveAgentDefinition(id, { ...input, modelSelection: { modelId: null, reasoningLevel: "low" } }, selOwner, {}))
      .rejects.toMatchObject({ status: 400 });
  });

  it("checks an agent operation's skill selection as the initiator and its execution settings as the executor", async () => {
    const id = randomUUID();
    expect((await write("POST", id, { ...form, skills: [savedSkill] })).status).toBe(201);
    const before = stored(id);
    const executor = { ...owner, userId: "executor" };
    const executorCredentials = { apiKey: "executor-key", locale: "en" };
    const initiatorCredentials = { token: "initiator-token", locale: "en" };
    const selection = { credentials: initiatorCredentials, view: { hidden: true } as unknown as AgentDefinitionSkillSelection["view"] };
    const update = assistantAgentInputSchema.parse({ ...form, skills: [], executionUserId: "other" });
    state.prepare.mockClear();
    await expect(saveAgentDefinitionSnapshot(id, update, executor, executorCredentials, selection))
      .rejects.toMatchObject({ code: "SKILL_SELECTION_INCOMPLETE" });
    expect(state.setting).toHaveBeenLastCalledWith(executor, null, "other", executorCredentials);
    expect(state.prepare).not.toHaveBeenCalled();
    expect(stored(id)).toEqual(before);

    const visible = { ...selection, view: certainSkillView as unknown as AgentDefinitionSkillSelection["view"] };
    await saveAgentDefinitionSnapshot(id, update, executor, executorCredentials, visible);
    expect(state.validateSkills).toHaveBeenLastCalledWith(owner.domainId, [], initiatorCredentials, visible.view);
    expect(state.prepare).toHaveBeenLastCalledWith(executor, null, "other", executorCredentials);
    expect(stored(id)?.skills).toEqual([]);
  });

  it("filters reference candidates with the definition's read permission including system agents", async () => {
    const readable = randomUUID(), builder = randomUUID(), foreign = randomUUID();
    seedAgent(readable, owner.domainId, { kind: "custom", applicationId: "agents", ownerId: owner.userId });
    seedAgent(builder, owner.domainId, { kind: "app-builder", applicationId: "app-builder" });
    seedAgent(foreign, "foreign", { kind: "custom", applicationId: "agents" });
    authCalls.length = 0;

    const candidates = [readable, builder, foreign, randomUUID()];
    const credentials = { token: "editor" };
    expect(await filterReadableAgentDefinitions(owner, credentials, candidates)).toEqual(new Set([readable, builder]));
    expect(authCalls).toEqual([
      {
        path: "decide-batch",
        body: {
          requests: [
            {
              target: { domainId: owner.domainId, kind: "AGENT", id: readable },
              ownerFacts: { ownerId: owner.userId, state: "PUBLISHED" },
              verb: "VIEW",
            },
            {
              target: { domainId: owner.domainId, kind: "AGENT", id: builder },
              ownerFacts: { ownerId: null, state: "PUBLISHED" },
              verb: "VIEW",
            },
          ],
        },
        tk: "editor",
      },
    ]);

    nextDecideResponse = { status: 200, body: { decisions: [
      { allowed: false, code: "FORBIDDEN", reason: "Access denied" },
      { allowed: false, code: "FORBIDDEN", reason: "Access denied" },
    ] } };
    expect(await filterReadableAgentDefinitions(owner, credentials, candidates)).toEqual(new Set());
    nextDecideResponse = { status: 502, body: { message: "Permission service unavailable" } };
    await expect(filterReadableAgentDefinitions(owner, credentials, candidates)).rejects.toMatchObject({ status: 502 });
  });

  it("edits ops-diagnosis per domain via unified saveAgentDefinition while enforcing system locks", async () => {
    const diagA = randomUUID(), diagB = randomUUID();
    seedAgent(diagA, "diagnosis-a", {
      kind: "ops-diagnosis",
      name: "Quality diagnosis",
      modelSelection: { modelId: null },
      applicationId: "operations",
      skills: [],
    });
    seedAgent(diagB, "diagnosis-b", {
      kind: "ops-diagnosis",
      name: "Quality diagnosis",
      modelSelection: { modelId: null },
      applicationId: "operations",
      skills: [],
    });
    const { definition: saved } = await saveAgentDefinitionSnapshot(
      diagA,
      {
        values: { name: "Domain A Diagnosis", modelSelection: { modelId: "configured" } },
        submittedFields: ["/name", "/modelSelection"],
      },
      { domainId: "diagnosis-a", userId: "admin" },
      { token: "admin-token", locale: "en" },
    );
    expect(saved.name).toBe("Domain A Diagnosis");
    expect(saved.modelSelection).toEqual({ modelId: "configured" });
    expect(stored(diagA, "diagnosis-a")?.model_selection).toEqual({ modelId: "configured" });
    expect(stored(diagA, "diagnosis-a")?.system_prompt).toBeNull();
    expect(stored(diagB, "diagnosis-b")?.model_selection).toEqual({ modelId: null });

    await expect(saveAgentDefinitionSnapshot(
      diagA,
      { values: { enabled: false }, submittedFields: ["/enabled"] },
      { domainId: "diagnosis-a", userId: "admin" },
      { token: "admin-token", locale: "en" },
    )).rejects.toMatchObject({ status: 400, code: "SYSTEM_AGENT_FIELD_LOCKED" });
    await expect(saveAgentDefinitionSnapshot(
      diagA,
      { values: { systemPrompt: "Attempted override" }, submittedFields: ["/systemPrompt"] },
      { domainId: "diagnosis-a", userId: "admin" },
      { token: "admin-token", locale: "en" },
    )).rejects.toMatchObject({ status: 400, code: "SYSTEM_AGENT_FIELD_LOCKED" });
    await expect(saveAgentDefinitionSnapshot(
      diagA,
      { values: { modelSelection: { modelId: "test/missing" } }, submittedFields: ["/modelSelection"] },
      { domainId: "diagnosis-a", userId: "admin" },
      { token: "admin-token", locale: "en" },
    )).rejects.toMatchObject({ status: 400 });
    await expect(saveAgentDefinitionSnapshot(
      diagB,
      { values: { modelSelection: { modelId: "configured" } }, submittedFields: ["/modelSelection"] },
      { domainId: "diagnosis-a", userId: "admin" },
      { token: "admin-token", locale: "en" },
    )).rejects.toMatchObject({ status: 404 });
  });

  it("replays the same definition and refuses conflicting idempotency reuse by another user or payload", async () => {
    const id = randomUUID();
    const input = assistantAgentInputSchema.parse({
      name: "Shared id",
      description: "",
      icon: null,
      enabled: true,
      systemPrompt: "Scoped",
      skills: [],
      classNames: [],
      enabledMcpServiceIds: [],
      sortOrder: 0,
    });
    await createAgentDefinition(id, input, { userId: "owner", domainId: "domain-a" }, {});
    const replayed = await createAgentDefinition(id, input, { userId: "owner", domainId: "domain-a" }, {});
    expect(replayed.id).toBe(id);
    await expect(createAgentDefinition(id, input, { userId: "other", domainId: "domain-a" }, {}))
      .rejects.toMatchObject({ status: 409, code: "IDEMPOTENCY_CONFLICT" });
    await expect(createAgentDefinition(id, { ...input, name: "Different" }, { userId: "owner", domainId: "domain-a" }, {}))
      .rejects.toMatchObject({ status: 409, code: "IDEMPOTENCY_CONFLICT" });
  });
});
