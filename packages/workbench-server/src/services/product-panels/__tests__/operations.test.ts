import { mkdtempSync, rmSync } from "node:fs";
import { mkdir, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import { MARKET_OPERATIONS } from "@ontomato/contracts/market";
import { overrideContentPaths } from "../../../content/layout";
import { panelUploadStore, readPanelUploadedBytes, stagedUploadPath } from "../upload-store";
import { AUTOTEST_RUN, BUILD_TURN_EVIDENCE, DOWNLOAD_TURN_EVIDENCE, KEEP_AUTOTEST_RUN, TURN_EVIDENCE } from "@ontomato/contracts/platform-object-types";
import { workbenchManagement } from "@ontomato/contracts/workbench-management";
import AdmZip from "adm-zip";
import { CHECK_EXTERNAL_MCP_SERVICE, DELETE_EXTERNAL_MCP_SERVICE, EXTERNAL_MCP_SERVICE } from "@ontomato/contracts/platform-object-types";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { z } from "zod";
import { HttpError } from "../../../utils/errors";
import { AgentDefinitionFieldError } from "../../assistant/definition-form-schema";
import * as serverOperations from "../server-operations";
import rawExamples from "../../../../../contracts/examples/platform-schedules.json";
import {platformTaskSchema} from "@ontomato/contracts/platform-schedules";
import triggerEnglish from "../../../../../contracts/resources/schedule-run-lang/en.json";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { type CreatePanelHumanOperationIntentRequest, type PanelOperationIntent } from "@ontomato/contracts/panel-agent";
import { CREATE_AGENT_SESSION, AGENT_SESSION } from "@ontomato/contracts/platform-object-types";
import { assistantAgentDefinitionSchema } from "@ontomato/contracts/assistant-chat";
import { agentHostObjectChangedFrameSchema } from "@ontomato/contracts/agent-host";
import type { PanelOperationCall } from "@ontomato/contracts/panel-manifest";
import { ACTION, AGENT_DEFINITION, APPROVE_KNOWLEDGE, BUSINESS_KNOWLEDGE, DELETE_FUNCTION, EXPLAIN_FUNCTION_DRAFT, FUNCTION, IMPORT_SKILL, SKILL, TRIAL_ACTION } from "@ontomato/contracts/panel-client-requests";
import { EXECUTION_CONTEXT_HEADER } from "@ontomato/contracts/execution-context";
import { panelReadOperationInputSchema, panelReadOperationResultSchema } from "@ontomato/contracts/panel-operations";
import { runtimeJsonObjectSchema, type RuntimeJsonObject } from "@ontomato/contracts/agent-runtime-values";
import type { RuntimeRun } from "@ontomato/contracts/agent-runtime";
import { openPresentationView } from "../../agent-host/presentation";
import { workbenchLogging } from "../../../logging/logger";
const registeredOwner = serverOperations.registeredPanelOperation;
const skillImport = vi.hoisted(() => ({ inspectImport: vi.fn(), importSkill: vi.fn() }));
import { allowManagementRead } from "./registered-operations-fixture";
const mocks = vi.hoisted(() => ({createDefinition:vi.fn(), updateDefinition:vi.fn(), admitAgent:vi.fn(), assertPermission:vi.fn(),query:vi.fn(),backend:vi.fn(),run:vi.fn(),session:vi.fn(),request:vi.fn(),resolve:vi.fn(),panel:vi.fn(),projection:vi.fn(),pages:vi.fn(),restore:vi.fn(),sessionActor:vi.fn(),mcpServices:vi.fn(),saveMcpService:vi.fn(),mcpTools:vi.fn(),deleteMcpService:vi.fn(),channelAgents:vi.fn(),allowedAgents:vi.fn()}));
vi.mock("../../../i18n", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../i18n")>();
  const synthetic: Record<string, Record<string, string>> = {
    en: { "test.perform": "Perform", "test.batch": "Set status", "test.previewMetric": "Preview the metric results" },
    fr: { "test.previewMetric": "Aperçu des résultats" },
  };
  return {
    ...actual,
    tForLocale: (locale: string | undefined, key: string, params?: Record<string, unknown>) =>
      synthetic[actual.resolveLocale(locale)]?.[key] ?? synthetic.en[key] ?? actual.tForLocale(locale, key, params),
  };
});
vi.mock("../../../infrastructure/postgres",()=>({getPostgresPool:()=>({
  query:mocks.query,
  connect:async()=>({query:(sql:string,args?:unknown[]) =>
    ["BEGIN","COMMIT","ROLLBACK"].includes(sql) ? Promise.resolve({rows:[]}) : mocks.query(sql,args),release:()=>undefined}),
}),qualifiedTable:(name:string)=>name}));
vi.mock("../../../config/environment",()=>({environment:{
  agentRuntime:()=>({callbackUrl:"http://workbench.test",queryServiceToken:"fixture-service"}),
  workbenchInternalUrl:()=>"http://workbench.test",
}}));
vi.mock("../../../config/application",()=>({config:{dataQuery:{baseUrl:"http://owner.test"}}}));
vi.mock("../../../infrastructure/agent-runtime/client",()=>({RuntimeClient:class{run=mocks.run;session=mocks.session;request=mocks.request;mcpServices=mocks.mcpServices;saveMcpService=mocks.saveMcpService;mcpTools=mocks.mcpTools;deleteMcpService=mocks.deleteMcpService;}}));
vi.mock("../../assistant/store",()=>({assistantStore:{turn:async()=>({}),findAgent:async()=>undefined,channelAgents:mocks.channelAgents}}));
vi.mock("../../assistant/authorization", async original => ({
  ...await original<typeof import("../../assistant/authorization")>(), allowedAgents: mocks.allowedAgents,
}));
vi.mock("../../../identity/management", async original => ({
  ...await original<typeof import("../../../identity/management")>(), assertManagement: mocks.assertPermission,
}));
vi.mock("../../assistant/service",()=>({assistantService:{admitAgent:mocks.admitAgent}}));
vi.mock("../../skills/skill-manager",()=>({skillManager:skillImport}));
vi.mock("../../skills/view",()=>({readSkillView:vi.fn()}));
vi.mock("../../assistant/execution-setting",()=>({resolveAgentExecution:mocks.resolve}));
vi.mock("../../assistant/definitions", async original => ({
  ...await original<typeof import("../../assistant/definitions")>(),
  agentDefinitionPermissions: ["analysis-agent"],
  createAgentDefinitionSnapshot: mocks.createDefinition,
  saveAgentDefinitionSnapshot: mocks.updateDefinition,
}));

vi.mock("../../assistant/skills", async original => ({
  ...await original<typeof import("../../assistant/skills")>(),
  readAssistantSkillView: mocks.pages,
}));
vi.mock("../../../utils/backend-client", async importOriginal => ({
  BackendResponseError: (await importOriginal<typeof import("../../../utils/backend-client")>()).BackendResponseError,
  backendGet: mocks.backend, backendPost: mocks.backend,
  buildBackendHeaders: (token: string, _x: unknown, _l: unknown, key: string, headers: object) =>
    ({ ...headers, ...(token ? { tk: token } : {}), ...(key ? { "X-API-Key": key } : {}) }),
}));
vi.mock("../../agent-host/caller",()=>({restoreAgentCaller:mocks.restore,readAgentSessionActor:mocks.sessionActor}));
vi.mock("../current",()=>({
  readCurrentPanelRecord: mocks.panel,
  async requireDirectPanelMember(...[owner, credentials, panel, key]: Parameters<typeof import("../current").requireDirectPanelMember>) {
    const member = panel.manifest.members[key];
    if (!("projectionId" in member.target)) throw new Error("Expected a projection in this fixture");
    const { binding, ...projection } = await mocks.projection(owner, credentials, member.target.projectionId);
    const form = Object.keys(projection.inputs)[0];
    const action = binding.kind === "PlatformOperation" || binding.kind === "Action";
    const shortName = binding.kind === "Action" ? "execute" : binding.id.split(".").at(-1)!;
    const data = action ? {} : form
      ? { form: { source: { object: { input: form } }, read: "form", params: {} } }
      : { createForm: { source: { type: binding }, read: "createForm", params: {} } };
    const operations = {
      [action ? shortName : "save"]: {
        operation: action ? binding : { kind: "PlatformOperation", id: `${binding.id}.save` },
        ...(form && { target: { input: form } }),
      },
    };
    return { member, projection: { ...projection, data: projection.data ?? data, operations: projection.operations ?? operations } };
  },
}));
import {
  cancelHumanPanelOperation, dispatchHumanPanelOperation, inspectPanelOperationImpact, ownPanelSettings,
  prepareHumanPanelOperation, projectPanelOperationIntent, readPanelOperation, readPanelOperationDescriptor, stagePanelUpload,
} from "../operations";

import { resolveStagedUploads } from "../upload-store";
import { panelOperationStore } from "../operation-store";
import { readRegisteredProjectionOperations } from "./registered-operations-fixture";
import { requireDirectPanelMember } from "../current";
const uuid=(n:number)=>`00000000-0000-4000-8000-${String(n).padStart(12,"0")}`;
const owner={domainId:"d",userId:"U"},credentials={token:"U-token",locale:"en"};
const registeredFromCatalog = serverOperations.registeredPanelOperation;
const ontologyDeletion = serverOperations.registeredPanelOperation("objectTypes.delete")!.handler;
const session={providerId:"workbench",sessionId:uuid(1)},root={providerId:"ontology",sessionId:uuid(2)};
const skill={namespace:{kind:"domain" as const,domainId:"d"},name:"derived-panel"};
const use={id:"tasks", names: { en: "tasks" },pageKey:"tasks",path:"/applications/A/tasks",panelId:"P"};
let intents:Map<string,PanelOperationIntent>, automatic:boolean, current:RuntimeRun;
let tempRuntimeRoot: string;
beforeAll(() => {
  tempRuntimeRoot = mkdtempSync(path.join(tmpdir(), "ontoplato-panel-ops-"));
  overrideContentPaths({ runtimeRoot: tempRuntimeRoot });
});
afterAll(() => {
  overrideContentPaths(null);
  if (tempRuntimeRoot) rmSync(tempRuntimeRoot, { recursive: true, force: true });
});
const action=()=>({intentId:uuid(5),applicationId:"A",useId:"tasks",operationId:"run.runNow",call:{target:{kind:"object" as const,objectType:"platform:Trigger",primaryKey:uuid(9)},input:{}}});
function prepareLiveAction({ intentId, ...request }: CreatePanelHumanOperationIntentRequest & { intentId: string }, caller = credentials) {
  return prepareHumanPanelOperation(owner, caller, {
    ...request, agentRun: { runId: current.id, sessionId: current.sessionId, toolCallId: intentId },
  }, "Alice");
}

async function executeLiveAction(request: Parameters<typeof prepareLiveAction>[0]) {
  const { intentId } = await prepareLiveAction(request);
  return dispatchHumanPanelOperation(owner, credentials, intentId);
}
/** Availability from Node alone: each target's fact is the reason it is refused, if any. */
function localAvailability(reasonOf: (target: serverOperations.PanelOperationAvailabilityTarget) => string | undefined) {
  const local = vi.fn(async (targets: readonly serverOperations.PanelOperationAvailabilityTarget[]) => targets.map(reasonOf));
  const availability: serverOperations.PanelOperationAvailability<undefined, string | undefined> = {
    local, refuse: ({ facts }) => facts === undefined ? undefined : { reason: facts },
  };
  return { local, availability };
}

function mockRegisteredOperation(handler: serverOperations.PanelServerOperation) {
 return vi.spyOn(serverOperations, "registeredPanelOperation").mockReturnValue({
   handler, declaration: serverOperations.operationDeclaration(handler),
   targetType: handler.effect === "write" ? handler.targetType : undefined,
 });
}
beforeEach(()=>{
 vi.resetAllMocks();intents=new Map();automatic=false;
 current={id:uuid(3),sessionId:session.sessionId,status:"running",executionUserId:null,channel:{agent:{providerId:"workbench",agentId:"agent"},actor:{id:uuid(4),domainId:"d"},authority:{classNames:[],executionKind:"live"},root:{session:root,runId:uuid(10)},requestedBy:null,userRecipient:{session:root,actor:{id:uuid(4),domainId:"d"}}},resolvedSkills:[{skill,digest:"sha256:" + "a".repeat(64)}]} as unknown as RuntimeRun;
 mocks.run.mockImplementation(async()=>({run:current}));
 mocks.resolve.mockImplementation(async()=>({credentials:{apiKey:"V-key"}}));
 mocks.backend.mockImplementation(async(_name:string,url:string,bodyOrOptions:unknown,maybeOptions?:{headers:object})=>{
   const options=(maybeOptions??bodyOrOptions) as {headers:object};
   if (url.includes("/internal/product-storage/references/used-by")) {
     return { text: JSON.stringify({
       applications: [], frames: [], panels: [], projections: [], objectDetails: [], components: [], agents: [],
       hiddenCounts: { panels: 0, projections: 0, components: 0, agents: 0 },
     }) };
   }
   expect(options.headers).toMatchObject({tk:"U-token"});
   if (url.includes("/platform/agent-execution/options")) {
     const id=new URL(url).searchParams.get("selected");
     return {text:JSON.stringify({canSetExecutionUser:false,users:[],selected:{id,name:id==="U"?"Alice":"Victor",available:true}})};
   }
   if (new URL(url).searchParams.get("useId") !== use.id)
     throw new HttpError(404, "Unknown use", "NOT_FOUND");
   return {text:JSON.stringify({success:true,data:{applicationId:"A",use,menu:{singleEntry:true,groups:[],panelUses:[]}}})};
 });
 mocks.pages.mockResolvedValue({});
 mocks.assertPermission.mockResolvedValue(undefined);
 mocks.panel.mockResolvedValue({
   id: "P", manifest: {
     state: { task: { type: { kind: "object", objectType: "platform:Trigger" } } },
     members: {
       run: { target: { projectionId: "run" }, inputs: { task: { state: "task" } } },
       form: { target: { projectionId: "form" }, inputs: { task: { state: "task" } } },
     },
   },
 });
 mocks.projection.mockImplementation(async(_o:unknown,c:unknown,id:string)=>{expect(c).toBe(credentials);return {id,name:"Run now",componentId:id,binding:id==="run"?{kind:"PlatformOperation",id:"triggers.runNow"}:{kind:"PlatformObjectType",id:"platform:Trigger"},inputs:{task:{kind:"object",objectType:"platform:Trigger"}}};});
 mocks.restore.mockResolvedValue({owner});
 mocks.session.mockResolvedValue({messages:[]});
 mocks.request.mockResolvedValue({});
 mocks.query.mockImplementation(async(sql:string,args:unknown[])=>{
   const id=String(args[sql.startsWith("SELECT intent,owner_id")?1:2]);
   if(sql.startsWith("SELECT confirm_before"))return {rows:automatic?[{confirm_before_execute:false}]:[]};
   if(sql.startsWith("SELECT intent"))return {rows:intents.has(id)?[{intent:structuredClone(intents.get(id)),owner_id:owner.userId}]:[]};
   if(sql.startsWith("INSERT INTO panel_operation_intents")){if(!intents.has(String(args[1])))intents.set(String(args[1]),structuredClone(args[4] as PanelOperationIntent));return {rows:[]};}
   if(sql.includes("'{invalidated}'") && sql.includes("id<>$3")){
     const [domainId, userId, excludeId, targetsJson, reasonJson] = args;
     const targets = JSON.parse(String(targetsJson)) as { target: PanelOperationCall["target"] }[];
     const reason = JSON.parse(String(reasonJson));
     const rows = [];
     for (const [id, intent] of intents) {
       if (intent.initiator.domainId !== domainId || intent.initiator.userId !== userId || id === excludeId
         || intent.source.kind !== "agent-page" || intent.source.questionId === null || intent.dispatched || intent.invalidated) continue;
       const calls = "call" in intent ? [intent.call] : intent.calls;
       if (calls.some(({ target }) => target?.kind === "object" && targets.some(item =>
         item.target?.kind === "object" && target.objectType === item.target.objectType && target.primaryKey === item.target.primaryKey
       ))) { intent.invalidated = reason; rows.push({ id }); }
     }
     return { rows };
   }
   if(sql.includes("'{invalidated}'") && sql.includes("WHERE domain_id=$1 AND owner_id=$2 AND id=$3")){
     const val=intents.get(id);
     if(!val || val.dispatched || val.invalidated) return {rowCount:0};
     val.invalidated=JSON.parse(String(args[3]));
     return {rowCount:1};
   }
   if(sql.includes("AND intent->>'dispatched'='false'")){const value=intents.get(id)!;if(value.dispatched || value.invalidated)return {rowCount:0};intents.set(id,structuredClone(args[3] as PanelOperationIntent));return {rowCount:1};}
   if(sql.includes("jsonb_set")){intents.get(id)!.outcome=JSON.parse(String(args[3]));return {rowCount:1};}
   throw new Error(sql);
 });
 vi.stubGlobal("fetch",vi.fn(async(url:unknown,init:NonNullable<Parameters<typeof fetch>[1]>)=>{
   if (String(url).endsWith("/platform/triggers/panel-operation/record")) {
     expect(new Headers(init.headers).get("tk")).toBe("U-token");
     expect(new Headers(init.headers).get("X-API-Key")).toBeNull();
     return Response.json({success:true,data:{title:"Inventory summary"}});
   }
   expect(new Headers(init.headers).get("X-API-Key")).toBeNull();
   expect(new Headers(init.headers).get("tk")).toBe("U-token");
   return Response.json({kind:"refusal",code:"PERMISSION_DENIED",message:"User cannot update this task"},{status:403});
 }));
});
afterEach(()=>{vi.unstubAllGlobals();vi.restoreAllMocks();});
const ownerWrites=()=>vi.mocked(fetch).mock.calls.filter(([url,init])=>["POST","PUT"].includes(init?.method ?? "GET") && !String(url).endsWith("/platform/triggers/panel-operation/record"));
it.each([
  [false, "rebuildVectors", true, "en"],
  [false, "rebuildVectors", false, "en"],
  [false, "pauseVectorRebuild", false, "en"],
  [true, "rebuildVectors", true, "en"],
  [true, "rebuildVectors", false, "en"],
  [true, "pauseVectorRebuild", false, "en"],
  [false, "rebuildVectors", false, "zh-CN"],
  [true, "pauseVectorRebuild", false, "zh-CN"],
] as const)("dispatches vector operations (agent %s, %s, canRebuild %s, locale %s)", async (agent, name, canRebuild, locale) => {
  const object = { objectType: "platform:ModelUsage", primaryKey: "domain" };
  const call = { target: { kind: "object" as const, ...object }, input: {} };
  const request = { applicationId: "A", useId: "tasks", operationId: `run.${name}`, call };
  const rebuild = name === "rebuildVectors";
  const caller = { ...credentials, locale };
  const message = {
    en: { rebuildVectors: "Vector rebuild started.", pauseVectorRebuild: "Vector rebuild pause requested." },
    "zh-CN": { rebuildVectors: "已开始重建向量。", pauseVectorRebuild: "已请求暂停重建。" },
  }[locale][name];
  const impact = {
    summary: "Start rebuilding all domain vectors now? Vector search remains unavailable until the rebuild completes.",
    objects: [{ target: object, label: "Model usage" }], total: 1,
  };
  const refusal = rebuild ? "The vectors of this domain do not need rebuilding." : "No vector rebuild of this domain is running.";
  const panel = await mocks.panel();
  panel.manifest.state.task.type.objectType = object.objectType;
  panel.manifest.members.run.inputs = { usage: { state: "task" } };
  mocks.projection.mockResolvedValue({
    id: "run", name, componentId: "run", binding: { kind: "PlatformOperation", id: `modelUsage.${name}` },
    inputs: { usage: { kind: "object", objectType: object.objectType } },
  });
  let writeRefused = false;
  const put = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: RequestInit) => {
    expect(new Headers(init.headers).get("tk")).toBe("U-token");
    if (url.endsWith("/internal/panel/vector-rebuild/impact")) {
      expect(init.method).toBe("POST");
      expect(JSON.parse(String(init.body))).toEqual({ calls: [call] });
      return Response.json({ success: true, data: canRebuild ? impact : null });
    }
    expect(url).toBe(`http://owner.test/businessConfig/${name}`);
    expect(init.method).toBe("POST");
    expect(JSON.parse(String(init.body))).toEqual({});
    put();
    return Response.json(writeRefused
      ? { kind: "failure", code: rebuild ? "VECTOR_REBUILD_FAILED" : "VECTOR_REBUILD_PAUSE_FAILED", message: refusal }
      : { kind: "success", data: {}, message });
  }));
  const prepare = (n: number) => agent ? prepareLiveAction({ ...request, intentId: uuid(n) }, caller)
    : prepareHumanPanelOperation(owner, caller, request);
  const cancel = await prepare(111);
  expect(cancel.confirmation).toEqual(rebuild && canRebuild ? { kind: "impact", impact } : { kind: "none" });
  if (agent) expect(cancel.questionId).toEqual(expect.any(String));
  await cancelHumanPanelOperation(owner, cancel.intentId, { code: "USER_CANCELLED", message: "Cancelled" });
  expect(await dispatchHumanPanelOperation(owner, caller, cancel.intentId)).toMatchObject({ kind: "not-dispatched", code: "USER_CANCELLED" });
  expect(put).not.toHaveBeenCalled();
  const confirmed = await prepare(112);
  expect(await dispatchHumanPanelOperation(owner, caller, confirmed.intentId)).toMatchObject({
    kind: "dispatched", outcome: { kind: "success", data: {}, message, affected: { objects: [object], objectTypes: [object.objectType] } },
  });
  expect(put).toHaveBeenCalledTimes(1);
  writeRefused = true;
  const refused = await prepare(113);
  expect(await dispatchHumanPanelOperation(owner, caller, refused.intentId)).toMatchObject({
    kind: "dispatched", outcome: { kind: "failure", code: rebuild ? "VECTOR_REBUILD_FAILED" : "VECTOR_REBUILD_PAUSE_FAILED", message: refusal },
  });
  expect(intents.get(refused.intentId)?.outcome).not.toHaveProperty("affected");
});

it("persists the saved draft and projects its skills for each reader", async () => {
  const primaryKey = uuid(91);
  const values = {
    name: "New agent", description: "", icon: null, enabled: true, skills: [], enabledMcpServiceIds: [], systemPrompt: "",
  };
  const definition = assistantAgentDefinitionSchema.parse({
    ...values, id: primaryKey, executionUserId: null, applicationId: "agents",
    modelSelection: { modelId: null }, delegationTargets: null, skills: [skill],
  });
  mocks.createDefinition.mockResolvedValueOnce({ definition });
  const firstView = { hasSkill: () => false };
  const secondView = { hasSkill: () => true };
  mocks.pages.mockResolvedValueOnce(firstView).mockResolvedValueOnce(secondView);
  mocks.panel.mockResolvedValue({
    id: "P", manifest: { state: {}, members: { form: { target: { projectionId: "form" } } } },
  });
  mocks.projection.mockResolvedValue({
    id: "form", binding: { kind: "PlatformObjectType", id: AGENT_DEFINITION }, inputs: {},
  });
  const { intentId } = await prepareHumanPanelOperation(owner, credentials, {
    applicationId: "A", useId: "tasks", operationId: "form.save", call: { target: { kind: "draft" }, input: { values } },
  });
  const identity = { objectType: AGENT_DEFINITION, primaryKey };
  const affected = { objects: [identity], objectTypes: [AGENT_DEFINITION] };
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toEqual({
    kind: "dispatched", intentId, outcome: { kind: "success", data: { ...definition, skills: [] }, created: identity, affected },
  });
  expect(mocks.createDefinition).toHaveBeenCalledWith(intentId, expect.objectContaining({ name: values.name }),
    owner, credentials, { credentials, view: firstView });
  const stored = { kind: "success", data: definition, created: identity, affected };
  expect(intents.get(intentId)?.outcome).toEqual(stored);
  expect(await projectPanelOperationIntent(owner, intentId, undefined, { ...credentials, token: "second-view" }))
    .toMatchObject({ outcome: stored });
  expect(mocks.pages).toHaveBeenCalledTimes(2);
  expect(mocks.pages).toHaveBeenLastCalledWith(owner.domainId, { ...credentials, token: "second-view" });
  expect(mocks.createDefinition).toHaveBeenCalledTimes(1);
});

it("keeps selections, stored values and field errors on registered definition saves", async () => {
  const primaryKey = uuid(91);
  const target = { kind: "object" as const, objectType: AGENT_DEFINITION, primaryKey };
  const values = { name: "Renamed", systemPrompt: "Unsubmitted", skills: [skill] };
  const input = { values, submittedFields: ["/name"] };
  const saved = assistantAgentDefinitionSchema.parse({
    id: primaryKey, name: values.name, description: "", icon: null, enabled: true,
    applicationId: "agents", executionUserId: null, modelSelection: { modelId: null },
    delegationTargets: null, systemPrompt: "Stored prompt", skills: [],
  });
  const actor = { owner, credentials };
  const executor = { owner: { ...owner, userId: "executor" }, credentials: { token: "executor-token", locale: "en" } };
  const skillView = {} as never;
  const host = { initiator: actor, executor, skillView, request: vi.fn(), requestWorkbench: vi.fn() };
  const handler = serverOperations.panelServerOperation(`${AGENT_DEFINITION}.save`);
  if (handler.kind !== "form.save") throw new Error("Expected the agent definition form save");
  expect(handler.draftInput(input, target)).toEqual({ name: values.name, systemPrompt: values.systemPrompt });
  mocks.updateDefinition.mockResolvedValueOnce({ definition: saved });
  expect(await handler.execute(host, target, input, uuid(92))).toEqual({
    kind: "success", data: saved,
    affected: { objects: [{ objectType: AGENT_DEFINITION, primaryKey }], objectTypes: [AGENT_DEFINITION] },
  });
  expect(mocks.updateDefinition).toHaveBeenCalledWith(primaryKey, input, executor.owner, executor.credentials, { credentials, view: skillView });
  const errors = [{ field: "/name", code: "invalid_format" as const, message: "Invalid name" }];
  mocks.updateDefinition.mockRejectedValueOnce(new AgentDefinitionFieldError(400, "Invalid name", "INVALID_REQUEST", errors));
  expect(await handler.execute(host, target, input, uuid(92))).toEqual({
    kind: "refusal", code: "INVALID_REQUEST", message: "Invalid name", errors,
  });

  // Creating an agent with a blank name must not fail draftInput in English during prepare; execute returns a localized field-level refusal on /name.
  const draftTarget = { kind: "draft" as const, objectType: AGENT_DEFINITION };
  const blankDraftInput = {
    values: {
      name: "   ", description: "", icon: null, enabled: true, modelSelection: { modelId: null },
      systemPrompt: "", skills: [], enabledMcpServiceIds: [],
    },
  };
  expect(handler.draftInput(blankDraftInput, draftTarget)).toEqual(blankDraftInput.values);
  const zhHost = { ...host, locale: "zh-CN" };
  expect(await handler.execute(zhHost, draftTarget, blankDraftInput, uuid(93))).toEqual({
    kind: "refusal",
    code: "INVALID_REQUEST",
    message: "此项必填。",
    errors: [{ field: "/name", code: "required", message: "此项必填。" }],
  });
});

it.each(["human", "agent confirmed", "agent automatic"] as const)("uses the frozen AgentDefinition creation intent for %s", async source => {
  automatic = source === "agent automatic";
  const handler = serverOperations.panelServerOperation(CREATE_AGENT_SESSION);
  expect(handler).toMatchObject({ candidatePreview: true, targetType: AGENT_DEFINITION, targetInput: "agent" });
  const panel = await mocks.panel();
  panel.manifest.state.task.type.objectType = AGENT_DEFINITION;
  panel.manifest.members.run.inputs = { agent: { state: "task" } };
  mocks.projection.mockResolvedValue({
    id: "run", componentId: "run", name: "Start a conversation", binding: handler.binding,
    inputs: { agent: { kind: "object", objectType: AGENT_DEFINITION } },
  });
  mocks.admitAgent.mockResolvedValue({ agent: { name: "Inventory analyst", kind: "custom" } });
  const agentId = uuid(9);
  const input = { workspaceId: uuid(86), context: { appId: "inventory" } };
  const request = { applicationId: "A", useId: "tasks", operationId: "run.createSession",
    call: { target: { kind: "object" as const, objectType: AGENT_DEFINITION, primaryKey: agentId }, input } };
  const prep = source === "human"
    ? await prepareHumanPanelOperation(owner, credentials, request)
    : await prepareLiveAction({ ...request, intentId: uuid(5) });
  const { intentId } = prep;
  if (automatic) {
    expect(prep.autoMode).toBe(true);
    expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
      kind: "dispatched", outcome: { kind: "refusal", code: "FORBIDDEN" },
    });
    expect(fetch).not.toHaveBeenCalled();
    return;
  }
  if (source === "agent confirmed") {
    expect(prep).toMatchObject({ autoMode: false, questionId: expect.any(String) });
    expect(mocks.admitAgent).toHaveBeenCalledWith(agentId, owner, credentials);
  }
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: RequestInit) => {
    const headers = new Headers(init.headers);
    expect(headers.get("Idempotency-Key")).toBe(intentId);
    expect(headers.get("tk")).toBe(credentials.token);
    expect(headers.get("X-API-Key")).toBeNull();
    expect(JSON.parse(String(init.body))).toEqual({ ...input, agentId });
    return Response.json({
      session: { id: intentId, agentId, applicationId: "agents", title: "", latestRun: null,
        createdAt: "2026-12-01T10:00:00Z", updatedAt: "2026-12-01T10:00:00Z" },
      replayed: false,
    }, { status: 201 });
  }));
  const receipt = { kind: "dispatched", intentId, outcome: {
    kind: "success", data: { sessionId: intentId }, created: { objectType: AGENT_SESSION, primaryKey: intentId },
  } };
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toEqual(receipt);
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toEqual(receipt);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith("http://workbench.test/api/assistant/sessions", expect.objectContaining({ method: "POST" }));
});

it.each([false, true])("protects generated secrets at dispatch and in the receipt (agent callback: %s)", async agentCallback => {
  const objectType = "platform:Trigger";
  const handlerRef = `${objectType}.save`;
  const created = { objectType, primaryKey: uuid(91) };
  const previous = { objectType, primaryKey: uuid(92) };
  const affected = { objects: [previous, created], objectTypes: [objectType], removed: [previous] };
  const secret = { items: [{ label: "Initial password", value: "generated-fixture-secret" }] };
  const humanValue = "entered-fixture-secret";
  const execute = vi.fn(async () => ({ kind: "success" as const, data: {}, created, affected, secret }));
  const inspect = vi.fn(async () => ({ summary: "Create task", total: 0, objects: [] }));
  mockRegisteredOperation({
    handlerRef, labelKey: "test.perform", binding: { kind: "PlatformOperation", id: handlerRef },
    kind: "form.save", effect: "write", batch: false, targetType: objectType, create: true,
    targetSchema: z.object({ kind: z.literal("draft") }).strict(),
    inputSchema: z.object({ values: z.record(z.unknown()) }), resultSchema: z.object({}),
    draftInput: input => input,
    inspectImpact: { handlerRef: "test.inspect", inspect },
    execute,
  });
  mocks.panel.mockResolvedValue({
    id: "P", manifest: { state: {}, members: { form: { target: { projectionId: "form" } } } },
  });
  mocks.projection.mockResolvedValue({
    id: "form", binding: { kind: "PlatformObjectType", id: objectType }, inputs: {},
  });
  const rootSession = { providerId: "workbench", sessionId: uuid(94) };
  current.channel!.userRecipient!.session = rootSession;
  const send = vi.fn();
  const unrelated = vi.fn();
  const view = new AbortController();
  openPresentationView("workbench", owner, uuid(95), send, view.signal);
  openPresentationView("workbench", { ...owner, userId: "other" }, uuid(96), unrelated, view.signal);
  try {
    automatic = agentCallback;
    const prepared = await prepareLiveAction({
      intentId: uuid(93), applicationId: "A", useId: "tasks", operationId: "form.save",
      secretFields: ["/settings/password"],
      call: { target: { kind: "draft" }, input: { values: { title: "New task", settings: { password: humanValue } } } },
    });
    expect(JSON.stringify([intents.get(prepared.intentId), prepared, mocks.request.mock.calls, inspect.mock.calls]))
      .not.toContain(humanValue);
    const caller = agentCallback
      ? { ...credentials, headers: { [AGENT_EXECUTION_HEADER]: uuid(97) } }
      : credentials;
    const result = await dispatchHumanPanelOperation(owner, caller, prepared.intentId);
    expect(result).toMatchObject({ kind: "dispatched", outcome: { kind: "success", created,
      ...(agentCallback ? { secretGenerated: true } : { secret }),
    } });
    if (agentCallback) expect(JSON.stringify(result)).not.toContain(secret.items[0]!.value);
    expect(execute).toHaveBeenCalledWith(expect.anything(), { kind: "draft" }, {
      values: { title: "New task", settings: { password: humanValue } },
    }, prepared.intentId);
    const replay = await dispatchHumanPanelOperation(owner, credentials, prepared.intentId);
    expect(replay).toMatchObject({ outcome: { secretGenerated: true } });
    const queried = await projectPanelOperationIntent(owner, prepared.intentId, undefined, credentials);
    const safe = JSON.stringify([intents.get(prepared.intentId), replay, queried, send.mock.calls]);
    expect(safe).not.toContain(humanValue);
    expect(safe).not.toContain(secret.items[0]!.value);
    expect(send).toHaveBeenCalledOnce();
    const frame = agentHostObjectChangedFrameSchema.parse(JSON.parse(JSON.stringify(send.mock.calls[0]![0])));
    expect(frame).toMatchObject({
      session: rootSession, target: null, affected,
      operation: { operationId: "form.save", panelId: "P", target: null, created, secretGenerated: true },
    });
    expect(unrelated).not.toHaveBeenCalled();
  } finally {
    view.abort();
  }
});

it("does not let a content page's loaded skill authorize a frame operation", async () => {
  await expect(prepareLiveAction({ ...action(), root: "frame" })).rejects.toMatchObject({
    status: 403, code: "PANEL_FRAME_SKILL_REQUIRED",
  });
  expect(intents.size).toBe(0);
});

const task=platformTaskSchema.parse({...rawExamples.creates.find(task=>task.name==="agents-instruction")!.response,id:uuid(9),revision:9});
it("session settings compare the authenticated owner even when a session is readable",async()=>{
 mocks.sessionActor.mockResolvedValue({id:uuid(4),domainId:"d"});mocks.restore.mockResolvedValue({owner:{...owner,userId:"someone-else"}});
 await expect(ownPanelSettings(owner,root)).rejects.toMatchObject({code:"FORBIDDEN"});
 expect((await panelOperationStore.settings(owner,root)).confirmBeforeExecute).toBe(true);
});
it("normalizes platform membership metadata before comparing session ownership",async()=>{
 mocks.sessionActor.mockResolvedValue({id:uuid(4),domainId:"d"});
 mocks.restore.mockResolvedValue({owner:{domainId:"d",userId:"U"}});
 await expect(ownPanelSettings({...owner,membershipId:"M1",membershipSeq:1} as typeof owner,root)).resolves.toBeUndefined();
 mocks.restore.mockResolvedValue({owner:{domainId:"other",userId:"U"}});
 await expect(ownPanelSettings({...owner,membershipId:"M1",membershipSeq:1} as typeof owner,root)).rejects.toMatchObject({code:"FORBIDDEN"});
});
it("requires the human root and confirmation for preview page operations",async()=>{
 current.channel!.authority.executionKind="preview";
 await expect(prepareLiveAction(action())).rejects.toMatchObject({code:"PREVIEW_WRITE_FORBIDDEN"});
 current.channel!.root = { session, runId: current.id };
 current.channel!.userRecipient = { session, actor: current.channel!.actor };
 automatic = true;
 const preparation = await prepareLiveAction(action());
 expect(preparation).toMatchObject({ autoMode: false, questionId: expect.any(String) });
 expect(ownerWrites()).toHaveLength(0);
});

it("carries a preview run's identity into the business write its page operation dispatches, whoever confirms it",async()=>{
 current.channel!.authority.executionKind="preview";
 current.channel!.root = { session, runId: current.id };
 current.channel!.userRecipient = { session, actor: current.channel!.actor };
 const { intentId } = await prepareLiveAction(action());
 expect(intents.get(intentId)).toMatchObject({ source: { kind: "agent-page", executionKind: "preview" } });
 const owner422 = vi.fn(async(url:string,init:NonNullable<Parameters<typeof fetch>[1]>)=>{
   const marked = new Headers(init.headers).get(EXECUTION_CONTEXT_HEADER);
   if ((init.method ?? "GET") === "GET") {
     expect(marked).toBeNull();
     return Response.json({...task,title:"Inventory summary"});
   }
   expect(url).toMatch(/\/platform\/triggers\/panel-operation\/run-now$/u);
   expect(marked).toBe('preview');
   return Response.json({kind:"refusal",code:"PREVIEW_WRITE_FORBIDDEN",message:"预览里不执行写操作，动作的对错用动作试跑验"},{status:422});
 });
 vi.stubGlobal("fetch",owner422);
 // The person confirming in the page dispatches with their own credentials, which carry no preview of their own.
 expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({ kind: "dispatched", outcome: {
   kind: "refusal", code: "PREVIEW_WRITE_FORBIDDEN", message: "预览里不执行写操作，动作的对错用动作试跑验",
 } });
 expect(ownerWrites()).toHaveLength(1);
});

it.each([
 { request: "preview", run: "live" },
 { request: "live", run: "preview" },
] as const)("records a $request request's page operation for a $run run as the preview's, so a live page's confirmation still reaches the write as the preview",async({ request, run })=>{
 current.channel!.authority.executionKind=run;
 current.channel!.root = { session, runId: current.id };
 current.channel!.userRecipient = { session, actor: current.channel!.actor };
 mocks.projection.mockImplementation(async(_o:unknown,_c:unknown,id:string)=>({id,name:"Run now",componentId:id,binding:id==="run"?{kind:"PlatformOperation",id:"triggers.runNow"}:{kind:"PlatformObjectType",id:"platform:Trigger"},inputs:{task:{kind:"object",objectType:"platform:Trigger"}}}));
 const { intentId: toolCallId, ...operation } = action();
 const caller = request === "preview" ? { ...credentials, executionKind: "preview" as const } : credentials;
 const { intentId } = await prepareHumanPanelOperation(owner, caller,
   { ...operation, agentRun: { runId: current.id, sessionId: current.sessionId, toolCallId } }, "Alice");
 expect(intents.get(intentId)).toMatchObject({ source: { kind: "agent-page", executionKind: "preview" } });
 vi.stubGlobal("fetch",vi.fn(async(url:string,init:NonNullable<Parameters<typeof fetch>[1]>)=>{
   const marked = new Headers(init.headers).get(EXECUTION_CONTEXT_HEADER);
   if ((init.method ?? "GET") === "GET") return Response.json({...task,title:"Inventory summary"});
   expect(url).toMatch(/\/platform\/triggers\/panel-operation\/run-now$/u);
   expect(marked).toBe('preview');
   return Response.json({kind:"refusal",code:"PREVIEW_WRITE_FORBIDDEN",message:"预览里不执行写操作，动作的对错用动作试跑验"},{status:422});
 }));
 // The person on the live page confirms with their own, unmarked credentials.
 expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({ kind: "dispatched", outcome: {
   kind: "refusal", code: "PREVIEW_WRITE_FORBIDDEN",
 } });
 expect(ownerWrites()).toHaveLength(1);
});

it("carries a preview's identity into the business write when it confirms a live run's page operation",async()=>{
 const { intentId } = await prepareLiveAction(action());
 expect(intents.get(intentId)!.source).not.toHaveProperty("executionKind");
 mocks.projection.mockImplementation(async(_o:unknown,_c:unknown,id:string)=>({id,name:"Run now",componentId:id,binding:{kind:"PlatformOperation",id:"triggers.runNow"},inputs:{task:{kind:"object",objectType:"platform:Trigger"}}}));
 const owner422 = vi.fn(async(url:string,init:NonNullable<Parameters<typeof fetch>[1]>)=>{
   const marked = new Headers(init.headers).get(EXECUTION_CONTEXT_HEADER);
   if ((init.method ?? "GET") === "GET") {
     expect(marked).toBeNull();
     return Response.json({...task,title:"Inventory summary"});
   }
   expect(url).toMatch(/\/platform\/triggers\/panel-operation\/run-now$/u);
   expect(marked).toBe('preview');
   return Response.json({kind:"refusal",code:"PREVIEW_WRITE_FORBIDDEN",message:"预览里不执行写操作，动作的对错用动作试跑验"},{status:422});
 });
 vi.stubGlobal("fetch",owner422);
 // Confirming a pending operation is platform state; the write it executes is refused at its entry, never let through live.
 expect(await dispatchHumanPanelOperation(owner, { ...credentials, executionKind: "preview" }, intentId)).toMatchObject({ kind: "dispatched", outcome: {
   kind: "refusal", code: "PREVIEW_WRITE_FORBIDDEN", message: "预览里不执行写操作，动作的对错用动作试跑验",
 } });
 expect(ownerWrites()).toHaveLength(1);
});

it.each([
  ["refusal", new Response(JSON.stringify({ kind: "refusal", code: "FIELD_VALIDATION_FAILED", message: "Check the field",
    errors: [{ field: "/task/frequency/every", code: "invalid_format", message: "Too large" }] }), { status: 422 }),
    { errors: [{ field: "/task/frequency/every", code: "invalid_format" }] }],
  ["failure", Response.json({ kind: "failure", code: "DEPENDENCY_UNAVAILABLE", message: "Owner unavailable" }, { status: 503 }),
    { code: "DEPENDENCY_UNAVAILABLE" }],
  ["unknown", Response.json({ kind: "failure", code: "DEPENDENCY_UNAVAILABLE" }, { status: 503 }), {}],
  ["unknown", new Response("Upstream unavailable", { status: 503 }), {}],
  ["unknown", Response.json({ kind: "success", data: {} }, { status: 503 }), {}],
  ["unknown", new Error("Network error"), {}],
] as const)("records the owner's dispatch outcome as %s (%#)", async (kind, reply, fields) => {
  const { intentId } = await prepareLiveAction(action());
  vi.stubGlobal("fetch", vi.fn(async () => {
    if (reply instanceof Error) throw reply;
    return reply;
  }));
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({ outcome: { kind, ...fields } });
  expect(intents.get(intentId)?.outcome).toMatchObject({ kind, ...fields });
  expect(ownerWrites()).toHaveLength(1);
});

it.each([
  { actor: "human", reply: "partial" },
  { actor: "agent", reply: "partial" },
  { actor: "human", reply: "network error" },
  { actor: "human", reply: "malformed receipt" },
])("projects the Java model usage $reply in the $actor dispatch", async ({ actor, reply }) => {
  const objectType = "platform:ModelUsage";
  const target = { kind: "object", objectType, primaryKey: "domain" } as const;
  const call = {
    target,
    input: { values: { defaultSelection: { modelId: "alternate" },
      taskSelections: { quality: { modelId: "alternate" }, retrieval: { modelId: null } } },
    submittedFields: ["/defaultSelection", "/taskSelections/quality", "/taskSelections/retrieval"] },
  };
  const request = { applicationId: "A", useId: "tasks", operationId: "form.save", call };
  mocks.panel.mockResolvedValue({
    id: "P", manifest: { state: { usage: { type: { kind: "object", objectType } } },
      members: { form: { target: { projectionId: "form" }, inputs: { usage: { state: "usage" } } } } },
  });
  mocks.projection.mockResolvedValue({ id: "form", name: "Model usage", componentId: "ObjectForm",
    binding: { kind: "PlatformObjectType", id: objectType }, inputs: { usage: { kind: "object", objectType } } });
  const message = "Saved Domain default chat model, Question quality check. Could not save Data retrieval (Agent permission is required).";
  const receipt = {
    kind: "refusal", code: "OBJECT_FORBIDDEN", message,
    errors: [{ field: "/taskSelections/retrieval", code: "invalid_option", message }],
    savedFields: { "/defaultSelection": { modelId: "alternate" }, "/taskSelections/quality": { modelId: "alternate" } },
  };
  const outcome = { ...receipt, affected: {
    objects: [{ objectType, primaryKey: "domain" }],
    objectTypes: [objectType, "platform:ModelConnection", "platform:ModelEntry"],
  } };
  const write = vi.fn(() => {
    if (reply === "network error") throw new Error("Runtime connection lost");
    if (reply === "malformed receipt") return Response.json({ kind: "refusal", savedFields: receipt.savedFields });
    return Response.json(receipt);
  });
  vi.stubGlobal("fetch", vi.fn(async (url, init) => {
    const path = new URL(url).pathname;
    if (path === "/internal/panel/model-settings/impact/save-usage") {
      expect(JSON.parse(init.body)).toEqual({ calls: [call] });
      return Response.json({ success: true, data: {
        summary: "Set the domain default to alternate.", total: 1,
        objects: [{ target: { objectType, primaryKey: "domain" }, label: "Model usage" }],
      } });
    }
    expect(path).toBe("/internal/panel/model-settings/save-usage");
    expect(JSON.parse(init.body)).toEqual(call);
    return write();
  }));
  if (actor === "human" && reply === "partial") {
    const { intentId } = await prepareHumanPanelOperation(owner, credentials, request);
    expect(await cancelHumanPanelOperation(owner, intentId, { code: "CANCELLED", message: "Cancelled" }))
      .toMatchObject({ cancelled: true });
    expect(write).not.toHaveBeenCalled();
  }
  const preparation = actor === "agent"
    ? await prepareLiveAction({ ...request, intentId: uuid(94) })
    : await prepareHumanPanelOperation(owner, credentials, request);
  expect(preparation.confirmation.kind).toBe("impact");
  const dispatched = await dispatchHumanPanelOperation(owner, credentials, preparation.intentId);
  if (reply === "partial") {
    expect(dispatched).toMatchObject({ outcome });
    expect(intents.get(preparation.intentId)?.outcome).toEqual(outcome);
  } else {
    expect(dispatched).toMatchObject({ outcome: { kind: "unknown" } });
    expect(intents.get(preparation.intentId)?.outcome).not.toHaveProperty("savedFields");
    expect(intents.get(preparation.intentId)?.outcome).not.toHaveProperty("affected");
  }
  expect(write).toHaveBeenCalledTimes(1);
});

it("dispatches a manual trigger with the claimed intent UUID and propagates the owner completion", async () => {
  const { intentId } = await prepareLiveAction(action());
  const run = { ...rawExamples.runs[0].response, taskId: action().call.target.primaryKey };
  vi.stubGlobal("fetch", vi.fn(async (_url, init) => {
    expect(new Headers(init.headers).get("Idempotency-Key")).toBe(intentId);
    expect(JSON.parse(init.body)).toEqual(action().call);
    return Response.json({ kind: "success", data: run, message: "The run has started." }, { status: 202 });
  }));
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
    outcome: { kind: "success", data: run, message: "The run has started.",
      affected: { objects: [{ objectType: "platform:Trigger", primaryKey: run.taskId }] } },
  });
});

it("names the trigger in the delete confirmation and confirms removal of the same text identity", async () => {
  const id = "legacy:correct status";
  const target = { ...action().call.target, primaryKey: id };
  mocks.projection.mockResolvedValue({ id: "run", name: "Delete", componentId: "run",
    binding: { kind: "PlatformOperation", id: "triggers.delete" }, inputs: { task: { kind: "object", objectType: "platform:Trigger" } } });
  const request = { applicationId: "A", useId: "tasks", operationId: "run.delete", call: { target, input: { revision: 7 } } };
  vi.stubGlobal("fetch", vi.fn(async (url, init) => {
    if (String(url).endsWith("/platform/triggers/panel-operation/record")) {
      expect(JSON.parse(String(init.body))).toEqual({ id });
      return Response.json({ success: true, data: { title: task.title } });
    }
    expect(new Headers(init.headers).get("Idempotency-Key")).toEqual(expect.any(String));
    expect(JSON.parse(init.body)).toEqual(request.call);
    return Response.json({ kind: "success", data: { id } });
  }));
  expect(await inspectPanelOperationImpact(owner, credentials, request)).toMatchObject({
    total: 1, objects: [{ target: { objectType: target.objectType, primaryKey: id }, label: task.title }],
  });
  const { intentId } = await prepareHumanPanelOperation(owner, credentials, request);
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
    outcome: { kind: "success", data: { id }, affected: { removed: [{ objectType: target.objectType, primaryKey: id }] } },
  });
});

describe("external MCP operation entry points", () => {
  const service = { id: uuid(46), name: "Orders MCP", url: "https://mcp.example.com/mcp", headers: {} };
  const target = { kind: "object" as const, objectType: EXTERNAL_MCP_SERVICE, primaryKey: service.id };
  const request = { applicationId: "A", useId: "tasks", operationId: "run.delete", call: { target, input: {} } };

  beforeEach(() => {
    mocks.panel.mockResolvedValue({ id: "P", manifest: {
      state: { service: { type: { kind: "object", objectType: EXTERNAL_MCP_SERVICE } } },
      members: { run: { target: { projectionId: "run" }, inputs: { service: { state: "service" } } } },
    } });
    mocks.projection.mockResolvedValue({ id: "run", name: "Delete", componentId: "run",
      binding: { kind: "PlatformOperation", id: DELETE_EXTERNAL_MCP_SERVICE },
      inputs: { service: { kind: "object", objectType: EXTERNAL_MCP_SERVICE } } });
    mocks.mcpServices.mockResolvedValue({ services: [service] });
    mocks.channelAgents.mockResolvedValue([]);
    mocks.allowedAgents.mockResolvedValue([]);
  });

  it.each([
    { name: "save", handler: EXTERNAL_MCP_SERVICE, kind: "PlatformObjectType" },
    { name: "check", handler: CHECK_EXTERNAL_MCP_SERVICE, kind: "PlatformOperation" },
    { name: "delete", handler: DELETE_EXTERNAL_MCP_SERVICE, kind: "PlatformOperation" },
  ])("rejects a non-UUID target before $name permissions or Runtime I/O", async ({ name, handler, kind }) => {
    mocks.projection.mockResolvedValue({ id: "run", name, componentId: "run",
      binding: { kind, id: handler }, inputs: { service: { kind: "object", objectType: EXTERNAL_MCP_SERVICE } } });
    const input: RuntimeJsonObject = name === "save" ? { values: { name: service.name } } : {};
    const call = { target: { ...target, primaryKey: "legacy:correct status" }, input };
    const invocation = { ...request, operationId: `run.${name}`, call };
    const invoke = name === "check" ? readPanelOperation : prepareHumanPanelOperation;
    await expect(invoke(owner, credentials, invocation)).rejects.toMatchObject({
      issues: [expect.objectContaining({ path: ["primaryKey"], validation: "uuid" })],
    });
    for (const boundary of [
      mocks.assertPermission, mocks.channelAgents, mocks.allowedAgents, mocks.request, mocks.mcpServices,
      mocks.saveMcpService, mocks.mcpTools, mocks.deleteMcpService,
    ]) expect(boundary).not.toHaveBeenCalled();
    expect(intents.size).toBe(0);
  });

  it("keeps the management problem when permission to save is revoked after preparation", async () => {
    mocks.projection.mockResolvedValue({ id: "run", name: "Save", componentId: "run",
      binding: { kind: "PlatformObjectType", id: EXTERNAL_MCP_SERVICE },
      inputs: { service: { kind: "object", objectType: EXTERNAL_MCP_SERVICE } } });
    const { intentId } = await prepareHumanPanelOperation(owner, credentials, {
      ...request, operationId: "run.save", call: { target, input: { values: { name: service.name } } },
    });
    const problem = {
      code: "MANAGEMENT_FORBIDDEN",
      message: "请向域管理员申请权限",
      params: { operation: workbenchManagement.mcpServicesChange.id, operationLabel: "保存 MCP 服务" },
      correlationId: "mcp-save-fixture",
      detail: "Missing management grant",
    };
    mocks.assertPermission.mockRejectedValueOnce(new HttpError(403, problem.message, problem.code, undefined, { problem }));

    await expect(dispatchHumanPanelOperation(owner, credentials, intentId)).resolves.toMatchObject({
      outcome: { kind: "refusal", code: problem.code, error: problem },
    });
    expect(mocks.saveMcpService).not.toHaveBeenCalled();
  });

  it("offers the basic confirmation and deletes after consent when no visible agent references the service", async () => {
    const { intentId, confirmation } = await prepareHumanPanelOperation(owner, credentials, request);
    expect(confirmation).toMatchObject({ kind: "impact", impact: { summary: 'Delete external MCP service “Orders MCP”?' } });
    expect(mocks.deleteMcpService).not.toHaveBeenCalled();
    expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
      outcome: { kind: "success", data: {}, affected: { removed: [{ objectType: EXTERNAL_MCP_SERVICE, primaryKey: service.id }] } },
    });
    expect(mocks.deleteMcpService).toHaveBeenCalledWith(service.id);
  });

  it("lists only visible agents that reference the service", async () => {
    const visible = { id: uuid(47), kind: "custom", name: "Sales Agent", enabled_mcp_service_ids: [service.id] };
    const hidden = { ...visible, id: uuid(48), name: "Private Agent" };
    const unrelated = { ...visible, id: uuid(49), name: "Unrelated Agent", enabled_mcp_service_ids: [] };
    const agents = [hidden, visible, unrelated];
    mocks.channelAgents.mockResolvedValue(agents);
    mocks.allowedAgents.mockResolvedValue([visible, unrelated]);

    const { confirmation } = await prepareHumanPanelOperation(owner, credentials, request);
    expect(confirmation).toMatchObject({ kind: "impact", impact: { summary: expect.stringContaining("Sales Agent") } });
    expect(JSON.stringify(confirmation)).not.toMatch(/Private Agent|Unrelated Agent/u);
    expect(mocks.allowedAgents).toHaveBeenCalledWith(agents, "VIEW", credentials);
    expect(mocks.deleteMcpService).not.toHaveBeenCalled();
  });

  it("blocks confirmation on reference read failure and preserves the reason in the interface language", async () => {
    const french = { ...credentials, locale: "fr" };
    mocks.allowedAgents.mockRejectedValue(new HttpError(503, "Le service d’autorisation est indisponible.", "FIXTURE_UNAVAILABLE"));

    await expect(prepareHumanPanelOperation(owner, french, request)).rejects.toMatchObject({
      status: 503, code: "FIXTURE_UNAVAILABLE",
      message: expect.stringMatching(/Impossible de vérifier les références.*Le service d’autorisation est indisponible\./u),
    });
    expect(intents.size).toBe(0);
    expect(mocks.deleteMcpService).not.toHaveBeenCalled();
  });
});

it.each([
  ["platform:Trigger.save", "form.save", triggerEnglish.panelManagement.save, ["values", "revision"], ["id"]],
  ["triggers.create", "form.save", triggerEnglish.panelManagement.create, ["values"], ["id"]],
  ["triggers.runNow", "run.runNow", triggerEnglish.action.runNow, [], ["id", "taskId", "status"]],
  ["triggers.setEnabled", "run.setEnabled", triggerEnglish.panelManagement.setEnabled, ["enabled", "revision"], ["id"]],
  ["triggers.setStatus", "run.setStatus", triggerEnglish.panelManagement.setStatus, ["status", "revision"], ["id"]],
  ["triggers.delete", "run.delete", triggerEnglish.panelManagement.delete, ["revision"], ["id"]],
] as const)("publishes the formal description of %s", async (id, operationId, label, requiredInput, requiredResult) => {
  const create = id === "triggers.create";
  const form = operationId === "form.save";
  const binding = form ? { kind: "PlatformObjectType", id: "platform:Trigger" } : { kind: "PlatformOperation", id };
  mocks.projection.mockResolvedValue({
    id: form ? "form" : "run", name: label, componentId: "form", binding,
    inputs: create ? {} : { task: { kind: "object", objectType: "platform:Trigger" } },
    ...(create && { operations: { save: { operation: { kind: "PlatformOperation", id } } } }),
  });
  const ref = { applicationId: "A", useId: "tasks", operationId };
  let descriptor;
  if (form && !create) {
    const { intentId } = await prepareHumanPanelOperation(owner, credentials, { ...ref,
      call: { target: action().call.target, input: { revision: 7, values: { task: { title: "Updated" } } } } });
    descriptor = intents.get(intentId)!.operation;
  } else {
    descriptor = await readPanelOperationDescriptor(owner, credentials, ref);
  }
  expect(descriptor).toMatchObject({ handlerRef: id, label, effect: "write", batch: false });
  expect(descriptor.inputSchema).toMatchObject({ type: "object", ...(requiredInput.length > 0 && { required: [...requiredInput] }) });
  expect(descriptor.resultSchema).toMatchObject({ type: "object", required: [...requiredResult] });
  expect(descriptor.inspectImpact !== undefined).toBe(id === "triggers.delete");
  expect(descriptor).not.toHaveProperty("formInstructions");
  const handler = serverOperations.registeredPanelOperation(id)!.handler;
  expect(handler.targetSchema.safeParse({ kind: "draft", id: "draft" }).success).toBe(create);
  expect(handler.targetSchema.safeParse(action().call.target).success).toBe(!create);
});

it("rejects a declaration whose target type does not match its platform operation",async()=>{
 const panel=await mocks.panel();panel.manifest.state.task.type.objectType="customer:Account";
 await expect(prepareLiveAction(action())).rejects.toMatchObject({
   status: 422, code: "PANEL_OPERATION_TARGET_MISMATCH",
   message: expect.stringContaining("connect input 'task' to an object of type 'platform:Trigger'"),
 });
 expect(ownerWrites()).toHaveLength(0);
});

it("uses the initiator's display name in self mode",async()=>{
 current={...current,executionUserId:null};
 await prepareLiveAction(action());
 expect(mocks.request.mock.calls[0][2].message).toBe('Run “Run now” on “Inventory summary” as Alice?');
 expect(mocks.backend.mock.calls.some(([,url])=>url.includes("/platform/agent-execution/options"))).toBe(false);
});
it.each([
 ["UNAUTHENTICATED", 401], ["PERMISSION_DENIED", 403], ["TASK_NOT_FOUND", 404], ["DEPENDENCY_UNAVAILABLE", 503],
] as const)("surfaces a Trigger label read's %s status before dispatch", async (code, status) => {
 const read=vi.fn(async(url:string,init:NonNullable<Parameters<typeof fetch>[1]>)=>{
   expect(url).toMatch(/\/platform\/triggers\/panel-operation\/record$/u);
   expect(init.method).toBe("POST");
   expect(new Headers(init.headers).get("tk")).toBe("U-token");
   expect(new Headers(init.headers).get("X-API-Key")).toBeNull();
   return Response.json({ error: { code, message: "Unavailable" }, correlationId: "test" }, { status });
 });vi.stubGlobal("fetch",read);
 await expect(prepareLiveAction(action())).rejects.toMatchObject({ status, code, message: "Unavailable" });
 expect(read).toHaveBeenCalledTimes(1);
 expect(mocks.request).not.toHaveBeenCalled();
});

it("exposes a Trigger label response's JSON decoding error before creating an intent", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>Unavailable</html>", { status: 503 })));
  await expect(prepareLiveAction(action())).rejects.toBeInstanceOf(SyntaxError);
  expect(intents.size).toBe(0);
  expect(ownerWrites()).toHaveLength(0);
});

it("propagates a Trigger label read's transport error before creating an intent", async () => {
  const failure = new Error("Connection interrupted");
  vi.stubGlobal("fetch", vi.fn(async () => { throw failure; }));
  await expect(prepareLiveAction(action())).rejects.toBe(failure);
  expect(intents.size).toBe(0);
  expect(ownerWrites()).toHaveLength(0);
});

it("rejects an unregistered server handler before any question or dispatch",async()=>{
 mocks.projection.mockResolvedValue({id:"run",name:"Other",componentId:"run",binding:{kind:"PlatformOperation",id:"not.registered"},inputs:{task:{kind:"object",objectType:"platform:Trigger"}}});
 await expect(prepareLiveAction({...action(),operationId:"run.registered"})).rejects.toMatchObject({status:422,code:"OPERATION_UNAVAILABLE"});
 expect(mocks.request).not.toHaveBeenCalled();expect(fetch).not.toHaveBeenCalled();
});
it("dispatches through the registered owner without a resource-specific coordinator branch",async()=>{
 automatic=true;
 const handler={handlerRef:"test.perform",labelKey:"test.perform",kind:"action" as const,binding:{kind:"PlatformOperation" as const,id:"test.perform"},effect:"write" as const,batch:false as const,targetInput:"task",targetType:"test:Thing",
   targetSchema:z.object({kind:z.literal("object"),objectType:z.literal("test:Thing"),primaryKey:z.string()}),inputSchema:z.object({value:z.number()}),resultSchema:z.object({done:z.boolean()}),
   targetLabel:vi.fn(),execute:vi.fn(async()=>({kind:"success" as const,data:{done:true}}))};
 mockRegisteredOperation(handler);
 const panel=await mocks.panel();panel.manifest.state.task.type.objectType="test:Thing";
 mocks.projection.mockResolvedValue({id:"run",name:"Perform",componentId:"run",binding:handler.binding,inputs:{task:{kind:"object",objectType:handler.targetType}}});
 const input={...action(),operationId:"run.perform",call:{target:{kind:"object" as const,objectType:handler.targetType,primaryKey:"opaque-key"},input:{value:7}}};
 const { intentId, autoMode } = await prepareLiveAction(input);
 expect(autoMode).toBe(true);
 expect(mocks.request).not.toHaveBeenCalled();
 expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({kind:"dispatched",outcome:{kind:"success",data:{done:true}}});
 expect(handler.execute).toHaveBeenCalledWith(expect.objectContaining({executor:{owner,credentials}}),input.call.target,input.call.input,intentId);
 expect(fetch).not.toHaveBeenCalled();
});

it("keeps an owner's confirmation basis in the intent, off the preparation, and hands it back to execute", async () => {
  const basis = { discard: ["notes/wip.md"] };
  const impact = { summary: "Discards notes/wip.md", total: 1, objects: [] };
  const handler = {
    handlerRef: "test.perform", labelKey: "test.perform", kind: "action" as const,
    binding: { kind: "PlatformOperation" as const, id: "test.perform" }, effect: "write" as const, batch: false as const,
    targetInput: "task", targetType: "test:Thing",
    targetSchema: z.object({ kind: z.literal("object"), objectType: z.literal("test:Thing"), primaryKey: z.string() }),
    inputSchema: z.object({ value: z.number() }), resultSchema: z.object({ done: z.boolean() }),
    targetLabel: vi.fn(async () => "Thing"),
    inspectImpact: { handlerRef: "test.perform.impact", inspect: vi.fn(async () => ({ ...impact, basis })) },
    execute: vi.fn(async () => ({ kind: "success" as const, data: { done: true } })),
  };
  mockRegisteredOperation(handler);
  const panel = await mocks.panel(); panel.manifest.state.task.type.objectType = "test:Thing";
  mocks.projection.mockResolvedValue({ id: "run", name: "Perform", componentId: "run", binding: handler.binding,
    inputs: { task: { kind: "object", objectType: handler.targetType } } });
  const { intentId: _unused, ...request } = { ...action(), operationId: "run.perform",
    call: { target: { kind: "object" as const, objectType: handler.targetType, primaryKey: "opaque-key" }, input: { value: 7 } } };
  const prepared = await prepareHumanPanelOperation(owner, credentials, request);
  expect(prepared.confirmation).toEqual({ kind: "impact", impact });
  expect(JSON.stringify(prepared)).not.toContain("basis");
  expect(intents.get(prepared.intentId)).toMatchObject({ basis });
  expect(await dispatchHumanPanelOperation(owner, credentials, prepared.intentId))
    .toMatchObject({ kind: "dispatched", outcome: { kind: "success" } });
  expect(handler.execute).toHaveBeenCalledWith(expect.anything(), request.call.target, request.call.input, prepared.intentId, basis);
});

function optionOwner(option?: { label: string; checked: boolean }) {
  const basis = { products: [] };
  const handler = {
    handlerRef: "test.perform", labelKey: "test.perform", kind: "action" as const,
    binding: { kind: "PlatformOperation" as const, id: "test.perform" }, effect: "write" as const, batch: false as const,
    targetInput: "task", targetType: "test:Thing",
    targetSchema: z.object({ kind: z.literal("object"), objectType: z.literal("test:Thing"), primaryKey: z.string() }),
    inputSchema: z.object({ value: z.number() }), resultSchema: z.object({ done: z.boolean() }),
    targetLabel: vi.fn(async () => "Thing"),
    inspectImpact: { handlerRef: "test.perform.impact", inspect: vi.fn(async () => ({
      summary: "Deletes the thing", total: 1, objects: [], ...(option && { option }), basis,
    })) },
    execute: vi.fn(async () => ({ kind: "success" as const, data: { done: true } })),
  };
  mockRegisteredOperation(handler);
  return { handler, basis };
}

async function optionRequest(handler: { binding: { kind: "PlatformOperation"; id: string }; targetType: string }, projectionId = "run") {
  const panel = await mocks.panel(); panel.manifest.state.task.type.objectType = "test:Thing";
  mocks.projection.mockResolvedValue({ id: projectionId, name: "Perform", componentId: "run", binding: handler.binding,
    inputs: { task: { kind: "object", objectType: handler.targetType } } });
  const { intentId: _unused, ...request } = { ...action(), operationId: "run.perform",
    call: { target: { kind: "object" as const, objectType: handler.targetType, primaryKey: "opaque-key" }, input: { value: 7 } } };
  return request;
}

it("keeps the frozen publish basis without another prompt only on a live direct ontology action", async () => {
  const { handler, basis } = optionOwner();
  handler.handlerRef = "gewu.publishPlatformOntology";
  const additive = { summary: "Create", total: 0, objects: [], basis, directHumanAction: true as const };
  handler.inspectImpact.inspect.mockResolvedValue(additive);
  const other = await optionRequest(handler);
  expect((await prepareHumanPanelOperation(owner, credentials, other)).confirmation.kind).toBe("impact");
  const request = await optionRequest(handler, "builtin-product-gewu-data-sync-state");
  const prepared = await prepareHumanPanelOperation(owner, credentials, request);
  expect(prepared.confirmation).toEqual({ kind: "none" });
  expect(prepared).not.toHaveProperty("basis");
  expect(intents.get(prepared.intentId)).toMatchObject({ basis, dispatched: false });
  await dispatchHumanPanelOperation(owner, credentials, prepared.intentId);
  expect(handler.execute).toHaveBeenCalledWith(expect.anything(), request.call.target, request.call.input, prepared.intentId, basis);
  const preview = await prepareHumanPanelOperation(owner, { ...credentials, executionKind: "preview" }, request);
  expect(preview.confirmation.kind).toBe("impact");
  const agent = await prepareLiveAction({ ...request, intentId: uuid(44) });
  expect(agent.confirmation.kind).toBe("impact");
  expect(agent.autoMode).toBe(false);
  handler.handlerRef = "test.perform";
  expect((await prepareHumanPanelOperation(owner, credentials, request)).confirmation.kind).toBe("impact");
});

it("hands the person's answer to the owner's option to execute, or the option's starting value when none is given", async () => {
  const option = { label: "Also delete these panels and projections", checked: true };
  const { handler, basis } = optionOwner(option);
  const request = await optionRequest(handler);
  const unchecked = await prepareHumanPanelOperation(owner, credentials, request);
  expect(unchecked.confirmation).toEqual({ kind: "impact", impact: { summary: "Deletes the thing", total: 1, objects: [], option } });
  await dispatchHumanPanelOperation(owner, credentials, unchecked.intentId, undefined, false);
  expect(handler.execute).toHaveBeenLastCalledWith(expect.anything(), request.call.target, request.call.input, unchecked.intentId, basis, false);

  const unanswered = await prepareHumanPanelOperation(owner, credentials, request);
  await dispatchHumanPanelOperation(owner, credentials, unanswered.intentId);
  expect(handler.execute).toHaveBeenLastCalledWith(expect.anything(), request.call.target, request.call.input, unanswered.intentId, basis, true);
});

it("asks a conversation's confirmation question with the option's starting value and runs with it", async () => {
  const { handler, basis } = optionOwner({ label: "Also delete these panels and projections", checked: true });
  const request = await optionRequest(handler);
  const prepared = await prepareLiveAction({ ...request, intentId: uuid(61) });
  const question = mocks.request.mock.calls.find(([path]) => path === "/v1/channel/user-questions")?.[2] as { message: string };
  expect(question.message).toContain("Checked: Also delete these panels and projections");
  await dispatchHumanPanelOperation(owner, credentials, prepared.intentId);
  expect(handler.execute).toHaveBeenLastCalledWith(expect.anything(), request.call.target, request.call.input, prepared.intentId, basis, true);
});

it("refuses an answer to a confirmation that offers no option, before anything runs", async () => {
  const { handler } = optionOwner();
  const prepared = await prepareHumanPanelOperation(owner, credentials, await optionRequest(handler));
  await expect(dispatchHumanPanelOperation(owner, credentials, prepared.intentId, undefined, false))
    .rejects.toMatchObject({ status: 400, code: "INVALID_REQUEST" });
  expect(handler.execute).not.toHaveBeenCalled();
});

it("freezes the owner write description with a named target and a result schema", async () => {
  const input = action();
  const { intentId } = await prepareLiveAction(input);
  expect(intents.get(intentId)).toMatchObject({
    call: input.call,
    operation: { effect: "write", target: { source: "input", input: "task" }, resultSchema: { type: "object" }, batch: false },
  });
});

it("rejects a batch when the registered owner does not declare batch support", async () => {
  const { call, ...intent } = action();
  await expect(prepareLiveAction({ ...intent, calls: [call] }))
    .rejects.toMatchObject({ code: "OPERATION_BATCH_UNSUPPORTED" });
  expect(intents.size).toBe(0);
  expect(ownerWrites()).toHaveLength(0);
});

it.each([
  { status: 403, kind: "refusal", code: "FORBIDDEN" },
  { status: 502, kind: "failure", code: "DEPENDENCY_UNAVAILABLE" },
])("keeps an agent delete response with status $status as $kind", async ({ status, kind, code }) => {
  automatic = true;
  const objectType = "platform:AgentDefinition";
  const panel = await mocks.panel();
  panel.manifest.state.task.type.objectType = objectType;
  panel.manifest.members.run.inputs = { agent: { state: "task" } };
  mocks.projection.mockResolvedValue({
    id: "run", componentId: "run", name: "Delete agent", binding: { kind: "PlatformOperation", id: "agents.delete" },
    inputs: { agent: { kind: "object", objectType } },
  });
  const input = { ...action(), operationId: "run.delete", call: {
    target: { kind: "object" as const, objectType, primaryKey: uuid(9) }, input: {},
  } };
  // The agent's name is read before the write; the delete itself answers with the status.
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init: NonNullable<Parameters<typeof fetch>[1]>) => init.method === "GET"
    ? Response.json({
      id: uuid(9), name: "Inventory analyst", description: "", icon: null, enabled: true,
      executionUserId: null, applicationId: "agents", modelSelection: { modelId: null }, skills: [], systemPrompt: "",
      delegationTargets: null,
    })
    : Response.json({ error: { code, message: "Owner response" }, correlationId: "test" }, { status })));
  expect(await executeLiveAction(input)).toMatchObject({
    kind: "dispatched", outcome: { kind, code },
  });
});

it.each([
  {
    name: "a complete 503 with the reference owner's reason",
    response: () => Response.json({ message: "Panel reference owner unavailable" }, { status: 503 }),
    outcome: { kind: "unknown", message: "Panel reference owner unavailable" },
  },
  {
    name: "a 503 that carries a refusal-shaped body",
    response: () => Response.json({ kind: "refusal", code: "PRODUCT_WRITE_REFUSED", message: "Panel reference owner unavailable" }, { status: 503 }),
    outcome: { kind: "unknown", message: "Panel reference owner unavailable" },
  },
  {
    name: "a gateway error",
    response: () => Response.json({ error: { message: "Application owner gateway unavailable" } }, { status: 502 }),
    outcome: { kind: "unknown", message: "Application owner gateway unavailable" },
  },
  {
    name: "a complete but invalid 409",
    response: () => new Response("<html>Bad response</html>", { status: 409 }),
    outcome: { kind: "unknown", message: expect.any(String) },
  },
  {
    name: "a 409 interrupted during body read",
    response: () => new Response(new ReadableStream<Uint8Array>({
      start(controller) { controller.enqueue(new TextEncoder().encode('{"kind":')); },
      pull(controller) { controller.error(new Error("Connection lost reading owner receipt")); },
    }), { status: 409 }),
    outcome: { kind: "unknown", message: "Connection lost reading owner receipt" },
  },
  {
    name: "a successful create with its internal createdId",
    response: () => Response.json({ kind: "completed", receipt: { kind: "success", data: { id: "app-orders", createdId: "app-orders" } } }),
    outcome: { kind: "success", data: { id: "app-orders" },
      created: { objectType: "platform:Application", primaryKey: "app-orders" } },
  },
])("preserves the application intent outcome for $name", async ({ response, outcome }) => {
  const objectType = "platform:Application";
  mocks.panel.mockResolvedValue({
    id: "P", manifest: { state: {}, members: { form: { target: { projectionId: "form" } } } },
  });
  mocks.projection.mockResolvedValue({ id: "form", binding: { kind: "PlatformObjectType", id: objectType }, inputs: {} });
  const write = vi.fn(async (url: string, init: RequestInit) => {
    expect(url).toBe("http://owner.test/internal/platform/applications/panel-operation/save/prepare");
    expect(new Headers(init.headers).get("tk")).toBe(credentials.token);
    expect(new Headers(init.headers).get("X-Ontomato-Query-Service-Token")).toBe("fixture-service");
    return response();
  });
  vi.stubGlobal("fetch", write);
  const request = {
    applicationId: "A", useId: "tasks", operationId: "form.save",
    call: { target: { kind: "draft" as const }, input: { values: {
      declaration: { names: { en: "Orders" }, descriptions: {}, icon: "folder", groups: [] },
      entry: { path: "/applications/app-orders", renderer: "panels" }, panelUses: [], initialOpenEntryIds: [],
    } } },
  };
  automatic = outcome.kind !== "refusal";
  const prepared = automatic
    ? await prepareLiveAction({ ...request, intentId: uuid(105) })
    : await prepareHumanPanelOperation(owner, credentials, request);
  await expect(dispatchHumanPanelOperation(owner, credentials, prepared.intentId))
    .resolves.toMatchObject({ kind: "dispatched", outcome });
  expect(intents.get(prepared.intentId)).toMatchObject({ dispatched: true, outcome });
  expect(intents.get(prepared.intentId)?.outcome).not.toHaveProperty("data.createdId");
  expect(write).toHaveBeenCalledOnce();
});

it.each(["addEntry", "updateEntry", "deleteEntry"] as const)("dispatches the registered application %s for a person and for an agent", async name => {
  const objectType = "platform:Application";
  const target = { kind: "object" as const, objectType, primaryKey: "app-orders" };
  const entry = { id: "orders", pageKey: "orders", panelId: "p-orders", path: "/applications/app-orders/orders", names: { en: "Order List" } };
  const input = {
    ...(name !== "deleteEntry" && { entry }),
    ...(name !== "addEntry" && { entryId: entry.id }),
  };
  const request = { applicationId: "A", useId: "tasks", operationId: `run.${name}`, call: { target, input } };
  mocks.panel.mockResolvedValue({ id: "P", manifest: {
    state: { application: { type: { kind: "object", objectType } } },
    members: { run: { target: { projectionId: "run" }, inputs: { application: { state: "application" } } } },
  } });
  mocks.projection.mockResolvedValue({ id: "run", binding: { kind: "PlatformOperation", id: `applications.${name}` },
    inputs: { application: { kind: "object", objectType } } });
  const labelPath = `http://owner.test/platform/applications/panel-operation/${name}/label`;
  const preparePath = `http://owner.test/internal/platform/applications/panel-operation/${name}/prepare`;
  const response = vi.fn(async (url: string, init: RequestInit) => {
    expect(new Headers(init.headers).get("tk")).toBe(credentials.token);
    expect(JSON.parse(String(init.body))).toEqual(request.call);
    if (url === labelPath) return Response.json({ success: true, data: { label: "Orders / Order List" } });
    expect(url).toBe(preparePath);
    expect(new Headers(init.headers).get("X-Ontomato-Query-Service-Token")).toBe("fixture-service");
    return Response.json({ kind: "completed", receipt: { kind: "success", data: {} } });
  });
  vi.stubGlobal("fetch", response);
  const agentIntent = await prepareLiveAction({ ...request, intentId: uuid(106) });
  expect(mocks.request.mock.calls.find(([url]) => url === "/v1/channel/user-questions")?.[2])
    .toMatchObject({ message: expect.stringContaining("Orders / Order List") });
  const humanIntent = await prepareHumanPanelOperation(owner, credentials, request);
  for (const { intentId } of [agentIntent, humanIntent]) {
    expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
      kind: "dispatched", outcome: { kind: "success", data: {},
        affected: { objects: [{ objectType, primaryKey: target.primaryKey }], objectTypes: [objectType] } },
    });
  }
  expect(response.mock.calls.filter(([url]) => url === preparePath)).toHaveLength(2);
});

it.each([false, true])("dispatches the registered application delete with its frozen option (agent: %s)", async agent => {
  const objectType = "platform:Application";
  const primaryKey = "app-orders";
  const target = { kind: "object" as const, objectType, primaryKey };
  const request = { applicationId: "A", useId: "tasks", operationId: "run.delete", call: { target, input: {} } };
  mocks.panel.mockResolvedValue({ id: "P", manifest: {
    state: { application: { type: { kind: "object", objectType } } },
    members: { run: { target: { projectionId: "run" }, inputs: { application: { state: "application" } } } },
  } });
  mocks.projection.mockResolvedValue({ id: "run", binding: { kind: "PlatformOperation", id: "applications.delete" },
    inputs: { application: { kind: "object", objectType } } });
  const backend = mocks.backend.getMockImplementation()!;
  mocks.backend.mockImplementation(async (name: string, url: string, ...args: unknown[]) => {
    if (name === "workbench-panel-reads") {
      return { text: JSON.stringify({ viewer: owner, results: [{ status: "ready", payload: { canMaintain: true } }] }) };
    }
    if (name === "application-catalogue-record") {
      return { text: JSON.stringify({ success: true, data: {
        id: primaryKey, source: "domain", names: { en: "Orders" }, descriptions: {}, icon: "app", groups: [],
        canMaintain: true, canEditEntries: true, canCopy: true, entryCount: 0, allowStandalone: true,
        entry: { path: "/applications/app-orders", renderer: "panels" }, panelUses: [],
      } }) };
    }
    return backend(name, url, ...args);
  });
  const { appBuilderProjectStore } = await import("../../app-builder/project-store");
  vi.spyOn(appBuilderProjectStore, "findByAppId").mockResolvedValue(null);
  const deleteApp = vi.spyOn(await import("../../app-builder/project-service"), "deletePublishedApplication").mockResolvedValue(undefined);
  const products = await import("../application-products");
  const candidates = [{ kind: "panel" as const, id: "p", name: "Orders" }, { kind: "projection" as const, id: "q", name: "Order List" }];
  const inspect = vi.spyOn(products, "applicationOnlyProducts").mockResolvedValue(candidates);
  const cleanup = vi.spyOn(products, "deleteApplicationProducts").mockResolvedValue({ deleted: candidates, kept: [] });

  const prepared = agent
    ? await prepareLiveAction({ ...request, intentId: uuid(107) })
    : await prepareHumanPanelOperation(owner, credentials, request);
  expect(prepared).not.toHaveProperty("basis");
  expect(intents.get(prepared.intentId)).toMatchObject({ basis: { products: candidates } });
  expect(deleteApp).not.toHaveBeenCalled();
  expect(await dispatchHumanPanelOperation(owner, credentials, prepared.intentId, undefined, agent ? undefined : false))
    .toMatchObject({ kind: "dispatched", outcome: { kind: "success", data: {}, message: "Application deleted." } });
  expect(deleteApp).toHaveBeenCalledWith(owner, credentials, primaryKey);
  expect(inspect).toHaveBeenCalledOnce();
  if (agent) {
    expect(cleanup).toHaveBeenCalledWith(owner, credentials, candidates);
    expect(deleteApp.mock.invocationCallOrder[0]).toBeLessThan(cleanup.mock.invocationCallOrder[0]);
  } else {
    expect(cleanup).not.toHaveBeenCalled();
  }
});

function installBatchOwner(
  availability: Pick<serverOperations.PanelWriteServerOperation, "availability" | "secretFields"> = {},
) {
  const objectType = "platform:Trigger";
  const binding = { kind: "PlatformOperation" as const, id: "test.batch" };
  const handler = {
    handlerRef: binding.id, labelKey: "test.batch", kind: "action" as const, binding, effect: "write" as const, batch: true as const,
    targetType: objectType, targetInput: "task",
    targetSchema: z.object({ kind: z.literal("object"), objectType: z.literal(objectType), primaryKey: z.string() }),
    inputSchema: z.object({ status: z.number() }), resultSchema: z.object({ done: z.boolean() }),
    targetLabel: vi.fn(async (_host, target: { primaryKey: string }) => target.primaryKey),
    inspectImpact: { handlerRef: "test.batch.impact", inspect: vi.fn() },
    execute: vi.fn(),
    executeBatch: vi.fn(),
    ...availability,
  };
  mockRegisteredOperation(handler);
  mocks.projection.mockResolvedValue({
    id: "run", name: "Set status", componentId: "run", binding, inputs: { task: { kind: "object", objectType } },
  });
  const call = (n: number, status: number) => ({
    target: { kind: "object" as const, objectType, primaryKey: uuid(n) },
    input: { status },
  });
  const calls: serverOperations.PanelBatchCalls = [call(9, 1), call(10, 2), call(11, 3), call(12, 4), call(13, 5)];
  const impact = {
    summary: "The owner will change these status records.",
    total: 12,
    objects: calls.map(({ target }, index) => ({
      target: { objectType: target.objectType, primaryKey: target.primaryKey }, label: `Task ${index + 1}`,
    })),
  };
  handler.inspectImpact.inspect.mockResolvedValue(impact);
  const request = { intentId: uuid(5), applicationId: "A", useId: "tasks", operationId: "run.batch", calls };
  return { handler, request, impact };
}

it("restores each human batch input and expires a batch whose secrets are gone", async () => {
  const { handler, request } = installBatchOwner({ secretFields: ["password"] });
  const [first, second] = request.calls;
  const calls: serverOperations.PanelBatchCalls = [
    { ...first, input: { ...first.input, password: "first-fixture-secret" } },
    { ...second!, input: { ...second!.input, password: "second-fixture-secret" } },
  ];
  handler.executeBatch.mockImplementation(async (_host, calls: serverOperations.PanelBatchCalls) => ({
    kind: "batch",
    items: calls.map(({ target }, index) => ({
      target: { objectType: target.objectType, primaryKey: target.primaryKey },
      outcome: { kind: "success", data: {}, secret: { items: [{ label: "Key", value: `fixture-output-${index}` }] } },
    })),
  }));
  const { intentId: _unused, ...input } = request;
  const prepared = await prepareHumanPanelOperation(owner, credentials, { ...input, calls });
  expect(JSON.stringify([intents.get(prepared.intentId), prepared])).not.toContain("fixture-secret");
  const done = await dispatchHumanPanelOperation(owner, credentials, prepared.intentId);
  expect(handler.executeBatch).toHaveBeenCalledWith(expect.anything(), calls, prepared.intentId);
  expect(JSON.stringify(done)).toContain("fixture-output-1");
  expect(JSON.stringify(intents.get(prepared.intentId))).not.toContain("fixture-output-");
  expect(await dispatchHumanPanelOperation(owner, credentials, prepared.intentId)).toMatchObject({
    outcome: { items: [{ outcome: { secretGenerated: true } }, { outcome: { secretGenerated: true } }] },
  });
  vi.useFakeTimers();
  try {
    const pending = await prepareHumanPanelOperation(owner, credentials, { ...input, calls });
    vi.runOnlyPendingTimers();
    expect(await dispatchHumanPanelOperation(owner, credentials, pending.intentId)).toMatchObject({
      kind: "not-dispatched", code: "PANEL_SECRET_EXPIRED",
    });
    expect(intents.get(pending.intentId)?.dispatched).toBe(false);
  } finally {
    vi.useRealTimers();
  }
});

it("uses the same owner impact for the human read and agent confirmation of the frozen batch", async () => {
  const { handler, request, impact } = installBatchOwner();
  const { intentId: _intentId, ...inspect } = request;
  expect(await inspectPanelOperationImpact(owner, credentials, inspect)).toEqual(impact);
  expect(intents.size).toBe(0);
  const { intentId } = await prepareLiveAction(request);
  expect(intents.get(intentId)?.source).toMatchObject({ kind: "agent-page", autoMode: false });
  expect(handler.inspectImpact.inspect).toHaveBeenCalledTimes(2);
  for (const [host, calls] of handler.inspectImpact.inspect.mock.calls) {
    expect(host).toMatchObject({ request: expect.any(Function) });
    expect(calls).toEqual(request.calls);
  }
  const question = mocks.request.mock.calls[0]![2];
  expect(question.message).toContain("Task 1");
  expect(question.message).toContain("(12)");
  expect(question.message).toContain(impact.summary);
  expect(intents.get(intentId)).toMatchObject({
    calls: request.calls, operation: { batch: true, inspectImpact: { handlerRef: "test.batch.impact" } },
  });
  expect(handler.executeBatch).not.toHaveBeenCalled();
});

it("previews only executable calls in the agent's confirmation and owner impact", async () => {
  const { handler, request, impact } = installBatchOwner({
    availability: localAvailability(target => target!.primaryKey === uuid(9) ? "Already processed" : undefined).availability,
  });
  const [skipped, executable] = request.calls;
  handler.targetLabel.mockImplementation(async (_host, target) => target.primaryKey === skipped.target.primaryKey
    ? "Already processed task" : "Pending task");
  handler.inspectImpact.inspect.mockResolvedValue({ ...impact, objects: [], total: 1 });

  await prepareLiveAction({ ...request, calls: [skipped, executable!] });
  expect(handler.inspectImpact.inspect).toHaveBeenCalledWith(expect.anything(), [executable]);
  const { message } = mocks.request.mock.calls[0]![2];
  expect(message).toContain("Pending task (1)");
  expect(message).not.toContain("Already processed task");
  expect(message).toMatch(/\b1\b.*will be skipped/i);
});

it("reads the registered owner descriptor for an admitted human panel use", async () => {
  const { request } = installBatchOwner();
  const input = { applicationId: request.applicationId, useId: request.useId, operationId: request.operationId };
  expect(await readPanelOperationDescriptor(owner, credentials, input)).toMatchObject({
    handlerRef: "test.batch", label: "Set status", effect: "write", target: { source: "input", input: "task" },
    inputSchema: { properties: { status: { type: "number" } } },
    resultSchema: { properties: { done: { type: "boolean" } } },
    batch: true, inspectImpact: { handlerRef: "test.batch.impact" },
  });
  await expect(readPanelOperationDescriptor(owner, credentials, { ...input, useId: "other" }))
    .rejects.toMatchObject({ status: 404 });
  expect(mocks.pages).not.toHaveBeenCalled();
  expect(intents.size).toBe(0);
});

it("rejects an owner declaring a staged file on a batch operation", () => {
  const { handler } = serverOperations.registeredPanelOperation("agentSessions.stageFile")!;
  const invalidBatch = { ...handler, batch: true } as serverOperations.PanelServerOperation;
  expect(() => serverOperations.operationDeclaration(invalidBatch)).toThrow(/cannot declare an upload for a batch/);
});

it("validates skill ZIP handles before staging is resolved and gives the declared write the same bytes after confirmation", async () => {
  const operation = { applicationId: "A", useId: "tasks", operationId: "run.import" };
  const binding = { kind: "PlatformOperation", id: IMPORT_SKILL };
  mocks.projection.mockResolvedValue({
    id: "run", name: "Import skill", componentId: "run", binding, inputs: {}, data: {},
    operations: { import: { operation: binding }, other: { operation: binding } },
  });
  const fixtureQuery = mocks.query.getMockImplementation()!;
  let staged: { domainId: string; userId: string; id: string; operation: unknown; name: string; mime: string; size: number } | undefined;
  let expired = false;
  mocks.query.mockImplementation(async (sql: string, args: unknown[]) => {
    if (sql.includes("DELETE FROM panel_operation_uploads") && sql.includes("expires_at <= now()")) return { rows: [] };
    if (sql.startsWith("INSERT INTO panel_operation_uploads")) {
      const [domainId, id, userId, operation, name, mime, size, ttl] = args;
      expect(ttl).toBe(15);
      staged = { domainId, userId, id, operation, name, mime, size } as NonNullable<typeof staged>;
      return { rows: [] };
    }
    if (sql.startsWith("SELECT operation,name,mime,size FROM panel_operation_uploads")) {
      expect(sql).toContain("WHERE domain_id=$1 AND owner_id=$2 AND id=$3 AND expires_at > now()");
      const [domainId, userId, id] = args;
      return { rows: !expired && staged?.id === id && staged?.domainId === domainId && staged?.userId === userId ? [staged] : [] };
    }
    if (sql.startsWith("DELETE FROM panel_operation_uploads WHERE domain_id")) {
      expect(args).toEqual([owner.domainId, owner.userId, staged!.id]);
      const deleted = staged ? [{ domain_id: staged.domainId, id: staged.id }] : [];
      staged = undefined;
      return { rows: deleted };
    }
    return fixtureQuery(sql, args);
  });
  const archive = new AdmZip();
  archive.addFile("SKILL.md", Buffer.from("---\nname: synthetic-skill\ndescription: Test skill\n---\n"));
  const bytes = archive.toBuffer();
  skillImport.inspectImport.mockResolvedValueOnce(null).mockResolvedValue({ id: "synthetic-skill", title: "Synthetic skill" });
  skillImport.importSkill.mockRejectedValueOnce(new HttpError(409, "Skill exists", "SKILL_EXISTS", { skillId: "synthetic-skill" }))
    .mockResolvedValue({ id: "synthetic-skill", title: "Synthetic skill" });

  await expect(stagePanelUpload(owner, credentials, operation, { name: "skill.txt", bytes }))
    .rejects.toMatchObject({ code: "UPLOAD_TYPE_UNSUPPORTED" });
  await expect(stagePanelUpload(owner, credentials, operation, { name: "empty.zip", bytes: Buffer.alloc(0) }))
    .rejects.toMatchObject({ code: "UPLOAD_FILE_EMPTY" });
  await expect(stagePanelUpload(owner, credentials, operation, { name: "large.zip", bytes: Buffer.alloc(20 * 1024 * 1024 + 1) }))
    .rejects.toMatchObject({ code: "UPLOAD_TOO_LARGE" });
  await expect(stagePanelUpload(owner, credentials, operation, { name: "skill.zip", bytes }, { input: "/other" }))
    .rejects.toMatchObject({ code: "OPERATION_UPLOAD_UNSUPPORTED" });
  const receipt = await stagePanelUpload(owner, credentials, operation, { name: "skill.zip", bytes });
  if ("files" in receipt) throw new Error("Expected one staged file");
  expect(staged?.operation).toEqual({ ...operation, input: "/file" });
  const request = (overwrite?: boolean) => ({
    ...operation, call: { target: null, input: { file: { kind: "upload", uploadId: receipt.uploadId }, overwrite } },
  });
  await expect(prepareHumanPanelOperation(owner, credentials, {
    ...operation, call: { target: null, input: { file: { ...receipt, bytes } } },
  })).rejects.toThrow();
  await expect(prepareHumanPanelOperation({ ...owner, userId: "other" }, credentials, request()))
    .rejects.toMatchObject({ code: "UPLOAD_NOT_FOUND" });
  await expect(prepareHumanPanelOperation(owner, credentials, { ...request(), operationId: "run.other" }))
    .rejects.toMatchObject({ code: "UPLOAD_NOT_FOUND" });
  await expect(prepareLiveAction({ ...request(), intentId: uuid(80) }))
    .rejects.toMatchObject({ code: "AGENT_UPLOAD_UNSUPPORTED" });
  expect(skillImport.inspectImport).not.toHaveBeenCalled();

  const first = await prepareHumanPanelOperation(owner, credentials, request());
  expect(first.confirmation).toEqual({ kind: "none" });
  expect(await dispatchHumanPanelOperation(owner, credentials, first.intentId)).toMatchObject({
    outcome: { kind: "refusal", code: "SKILL_EXISTS", details: { skillId: "synthetic-skill" } },
  });
  expect(staged?.id).toBe(receipt.uploadId);

  const overwrite = await prepareHumanPanelOperation(owner, credentials, request(true));
  expect(overwrite.confirmation).toEqual({
    kind: "impact",
    impact: {
      summary: "This replaces the existing skill Synthetic skill with the uploaded package.",
      objects: [{ target: { objectType: SKILL, primaryKey: "synthetic-skill" }, label: "Synthetic skill" }],
      total: 1,
    },
    uploads: [{ name: "skill.zip", mime: "application/zip", size: bytes.length }],
  });
  expect(intents.get(overwrite.intentId)).toMatchObject({ call: request(true).call });
  expired = true;
  await expect(dispatchHumanPanelOperation(owner, credentials, overwrite.intentId))
    .rejects.toMatchObject({ code: "UPLOAD_NOT_FOUND" });
  expect(intents.get(overwrite.intentId)?.dispatched).toBe(false);
  expired = false;
  expect(await dispatchHumanPanelOperation(owner, credentials, overwrite.intentId)).toMatchObject({
    outcome: { kind: "success", data: { id: "synthetic-skill", title: "Synthetic skill" } },
  });
  expect(skillImport.inspectImport.mock.calls).toEqual([
    [owner.domainId, bytes, credentials, false], [owner.domainId, bytes, credentials, true],
  ]);
  expect(skillImport.importSkill.mock.calls).toEqual([
    [owner.domainId, bytes, credentials, false, owner.userId], [owner.domainId, bytes, credentials, true, owner.userId],
  ]);
  expect(staged).toBeUndefined();
});

it("adds owner availability only to a live descriptor for the selected record", async () => {
  const registration = serverOperations.registeredPanelOperation("triggers.runNow");
  if (registration?.handler.effect !== "write") throw new Error("Expected the runtime task write handler");
  const reason = { reason: "The task is not available to run." };
  const { local: unavailable, availability } = localAvailability(() => reason.reason);
  mockRegisteredOperation({ ...registration.handler, availability });
  const panel = await mocks.panel();
  const placement = { ...await requireDirectPanelMember(owner, credentials, panel, "run"), panel, slot: "run" };
  const actor = { owner, credentials };
  expect((await readRegisteredProjectionOperations(actor, placement, {})).runNow).not.toHaveProperty("unavailable");
  expect(unavailable).not.toHaveBeenCalled();

  const { call, intentId: _intentId, ...operation } = action();
  const target = call.target;
  const read = await readRegisteredProjectionOperations(actor, placement,
    { task: { className: target.objectType, primaryKey: target.primaryKey } });
  expect(read.runNow).toMatchObject({ unavailable: reason });
  expect(unavailable).toHaveBeenCalledWith([target], { ...actor, locale: "en" }, undefined);
  expect(intents.size).toBe(0);

  const prepared = await prepareHumanPanelOperation(owner, credentials, { ...operation, call });
  expect(intents.get(prepared.intentId)?.operation).not.toHaveProperty("unavailable");
  expect(unavailable).toHaveBeenCalledTimes(1);
});

it("dispatches one frozen batch once and merges affected evidence from successful items only", async () => {
  const { handler, request, impact } = installBatchOwner();
  const first = impact.objects[0]!.target, refused = impact.objects[1]!.target;
  const pending = await prepareLiveAction({ ...request, intentId: uuid(55), calls: [request.calls[4]!] });
  const unchanged = await prepareLiveAction({ ...request, intentId: uuid(56), calls: [request.calls[1]!] });
  const statuses = [
    { kind: "success", data: { done: true }, affected: { objects: [first], objectTypes: [first.objectType] } },
    { kind: "refusal", code: "REVISION_CONFLICT", message: "The task changed" },
    { kind: "failure", code: "DEPENDENCY_UNAVAILABLE", message: "Owner failure" },
    { kind: "unknown", message: "No receipt" },
    { kind: "success", data: { done: true }, affected: { objects: [first], objectTypes: [first.objectType] } },
  ];
  const items = impact.objects.map(({ target }, index) => ({ target, outcome: statuses[index] }));
  handler.executeBatch.mockResolvedValue({ kind: "batch", items, affected: { objects: [refused], objectTypes: ["ignored"] } });
  const { intentId } = await prepareLiveAction(request);
  const results = await Promise.all([
    dispatchHumanPanelOperation(owner, credentials, intentId),
    dispatchHumanPanelOperation(owner, credentials, intentId),
  ]);
  expect(results).toContainEqual(expect.objectContaining({
    kind: "dispatched", outcome: { kind: "batch", items, affected: { objects: [first], objectTypes: [first.objectType] } },
  }));
  expect(handler.executeBatch).toHaveBeenCalledTimes(1);
  expect(handler.executeBatch).toHaveBeenCalledWith(expect.objectContaining({ request: expect.any(Function) }), request.calls, intentId);
  expect(handler.execute).not.toHaveBeenCalled();
  expect(await dispatchHumanPanelOperation(owner, credentials, pending.intentId)).toMatchObject({
    kind: "not-dispatched", code: "FORM_CONFIRMATION_STALE",
  });
  expect(intents.get(unchanged.intentId)?.invalidated).toBeUndefined();
});


it.each([
  {
    name: "structured 403 refusal",
    result: () => Response.json({ kind: "refusal", code: "PERMISSION_DENIED", message: "Fixture run denied" }, { status: 403 }),
    outcome: { kind: "refusal", code: "PERMISSION_DENIED", message: "Fixture run denied" },
  },
  {
    name: "malformed 5xx receipt",
    result: () => new Response("invalid receipt", { status: 502 }),
    outcome: { kind: "unknown" },
  },
  {
    name: "lost owner response",
    result: () => Promise.reject(new Error("Fixture connection lost")),
    outcome: { kind: "unknown" },
  },
])("dispatches the registered scheduler operation with a $name", async ({ result, outcome }) => {
  automatic = true;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init: NonNullable<Parameters<typeof fetch>[1]>) => {
    if ((init.method ?? "GET") === "GET") return Response.json(task);
    expect(url).toMatch(/\/platform\/triggers\/.*\/run-now$/u);
    return result();
  }));
  await expect(executeLiveAction(action())).resolves.toMatchObject({ kind: "dispatched", outcome });
  expect(ownerWrites()).toHaveLength(1);
});

it("keeps an uncertain owner batch terminal", async () => {
  const { handler, request } = installBatchOwner();
  automatic = true;
  handler.executeBatch.mockRejectedValue(new Error("Connection lost after dispatch"));
  const { intentId } = await prepareLiveAction(request);
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
    kind: "dispatched", outcome: { kind: "unknown", message: "Connection lost after dispatch" },
  });
  await dispatchHumanPanelOperation(owner, credentials, intentId);
  expect(handler.executeBatch).toHaveBeenCalledTimes(1);
});

it("keeps a definitive atomic batch receipt without inventing per-item receipts", async () => {
  const { handler, request, impact } = installBatchOwner();
  automatic = true;
  const objects = impact.objects.map(item => item.target);
  const outcome = { kind: "success", data: { updated: objects.length }, affected: {
    objects, objectTypes: ["platform:Trigger"],
  } };
  handler.executeBatch.mockResolvedValue(outcome);
  expect(await executeLiveAction(request)).toMatchObject({ kind: "dispatched", outcome });
  expect(handler.executeBatch).toHaveBeenCalledTimes(1);
});

it("reads availability for all targets at once at dispatch and restores skipped targets in the frozen order", async () => {
  const reason = "Already approved";
  const refused = new Set<string>();
  const { local, availability } = localAvailability(target => refused.has(target!.primaryKey) ? reason : undefined);
  const { handler, request, impact } = installBatchOwner({ availability });
  automatic = true;
  const { intentId } = await prepareLiveAction(request);
  refused.add(request.calls[1].target.primaryKey);
  refused.add(request.calls[4]!.target.primaryKey);
  const executable = [request.calls[0], request.calls[2], request.calls[3]];
  const targets = impact.objects.map(({ target }) => target);
  const affected = { objects: [targets[0]!], objectTypes: [targets[0]!.objectType] };
  const success = { kind: "success", data: {}, affected };
  const failure = { kind: "failure", code: "STORE_ERROR", message: "Write failed" };
  const skipped = { kind: "skipped", reason };
  handler.executeBatch.mockResolvedValue({
    kind: "batch", items: [
      { target: targets[0], outcome: success },
      { target: targets[2], outcome: failure },
      { target: targets[3], outcome: failure },
    ],
  });
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
    kind: "dispatched",
    outcome: {
      kind: "batch",
      items: targets.map((target, index) => ({ target, outcome: [success, skipped, failure, failure, skipped][index] })),
      affected,
    },
  });
  expect(handler.executeBatch).toHaveBeenCalledWith(expect.anything(), executable, intentId);
  expect(local).toHaveBeenLastCalledWith(request.calls.map(({ target }) => target), expect.anything(), undefined);
});

it("maps an atomic result only to the executable items", async () => {
  const reason = { reason: "Already approved" };
  const { handler, request, impact } = installBatchOwner({ availability: localAvailability(target =>
    [request.calls[1].target.primaryKey, request.calls[3].target.primaryKey].includes(target!.primaryKey) ? reason.reason : undefined,
  ).availability });
  automatic = true;
  const ids = [request.calls[1].target.primaryKey, request.calls[3].target.primaryKey];
  const success = { kind: "success", data: { updated: 3 }, affected: {
    objects: impact.objects.filter(({ target }) => !ids.includes(target.primaryKey)).map(({ target }) => target),
    objectTypes: [request.calls[0].target.objectType],
  } };
  handler.executeBatch.mockResolvedValue(success);
  const { intentId } = await prepareLiveAction(request);
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
    kind: "dispatched",
    outcome: {
      kind: "batch",
      items: impact.objects.map(({ target }) => ({
        target, outcome: ids.includes(target.primaryKey) ? { kind: "skipped", ...reason } : success,
      })),
      affected: success.affected,
    },
  });
  expect(handler.executeBatch).toHaveBeenCalledWith(expect.anything(),
    request.calls.filter(({ target }) => !ids.includes(target.primaryKey)), intentId);
});

it("records an all-skipped batch without calling the owner write or invalidating pending writes", async () => {
  const reason = { reason: "Already approved" };
  const { handler, request, impact } = installBatchOwner({ availability: localAvailability(() => reason.reason).availability });
  automatic = true;
  const pending = await prepareLiveAction({ ...request, intentId: uuid(57), calls: [request.calls[0]] });
  const { intentId } = await prepareLiveAction(request);
  const outcome = {
    kind: "batch",
    items: impact.objects.map(({ target }) => ({ target, outcome: { kind: "skipped", ...reason } })),
  };
  expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toEqual({ kind: "dispatched", intentId, outcome });
  expect(handler.executeBatch).not.toHaveBeenCalled();
  expect(handler.inspectImpact.inspect).not.toHaveBeenCalled();
  expect(intents.get(pending.intentId)?.invalidated).toBeUndefined();
});

it("returns type-only changes from a successful single write", async () => {
  const { handler, request: { calls, ...request } } = installBatchOwner();
  automatic = true;
  const affected = { objects: [], objectTypes: ["platform:Trigger"] };
  handler.execute.mockResolvedValue({ kind: "success", data: { done: true }, affected });
  expect(await executeLiveAction({ ...request, call: calls[0] })).toMatchObject({ outcome: { affected } });
});

it("says what a single write did by its target's name, read before the write, unless the owner said it", async () => {
  const { handler, request: { calls, ...request } } = installBatchOwner();
  automatic = true;
  const order: string[] = [];
  handler.targetLabel.mockImplementation(async (_host, target: { primaryKey: string }) => {
    order.push("name");
    return `Task ${target.primaryKey}`;
  });
  handler.execute.mockImplementation(async () => {
    order.push("write");
    return { kind: "success", data: { done: true } };
  });
  Object.assign(handler, { done: (_host: unknown, name: string) => `${name} deleted` });
  expect(await executeLiveAction({ ...request, call: calls[0] })).toMatchObject({
    kind: "dispatched", outcome: { kind: "success", message: `Task ${calls[0].target.primaryKey} deleted` },
  });
  // The name is read while the target is still there.
  expect(order.slice(-2)).toEqual(["name", "write"]);

  handler.execute.mockResolvedValue({ kind: "success", data: { done: true }, message: "The owner's own words" });
  expect(await executeLiveAction({ ...request, intentId: uuid(6), call: calls[1] })).toMatchObject({
    kind: "dispatched", outcome: { kind: "success", message: "The owner's own words" },
  });
});

it("fails before claiming a write whose target's name cannot be read, so the write is not left unknown", async () => {
  const { handler, request: { calls, ...request } } = installBatchOwner();
  automatic = true;
  Object.assign(handler, { done: (_host: unknown, name: string) => `${name} deleted` });
  handler.targetLabel.mockRejectedValueOnce(new Error("The task is gone"));
  const { intentId } = await prepareLiveAction({ ...request, call: calls[0] });
  await expect(dispatchHumanPanelOperation(owner, credentials, intentId)).rejects.toThrow("The task is gone");
  expect(handler.execute).not.toHaveBeenCalled();
  expect(intents.get(intentId)).toMatchObject({ dispatched: false });
});

it("gathers what a batch removed from its successful items once", async () => {
  const { handler, request, impact } = installBatchOwner();
  automatic = true;
  const [first, second] = impact.objects.map(({ target }) => target);
  const gone = (target: typeof first) => ({ kind: "success", data: { done: true }, affected: {
    objects: [target], objectTypes: [target!.objectType], removed: [target],
  } });
  const items = impact.objects.map(({ target }, index) => ({
    target, outcome: index === 0 ? gone(first) : index === 1 ? gone(second) : { kind: "refusal", code: "IN_USE", message: "In use" },
  }));
  handler.executeBatch.mockResolvedValue({ kind: "batch", items });
  expect(await executeLiveAction(request)).toMatchObject({ kind: "dispatched", outcome: {
    kind: "batch", affected: { objects: [first, second], objectTypes: [first!.objectType], removed: [first, second] },
  } });
});

it("freezes a human batch and its impact, then claims once with the reader's credentials", async () => {
  const { handler, request, impact } = installBatchOwner();
  const { intentId: _intentId, ...input } = request;
  const outcome = { kind: "batch", items: impact.objects.map(({ target }) => ({
    target, outcome: { kind: "success", data: { done: true }, affected: { objects: [target], objectTypes: [target.objectType] } },
  })) };
  handler.executeBatch.mockImplementation(async (host: serverOperations.PanelOperationHost) => {
    await host.requestWorkbench("/test-owner", { method: "POST" });
    return outcome;
  });
  const ownerWrite = vi.fn(async (_url, init) => {
    expect(new Headers(init.headers).get("tk")).toBe("U-token");
    expect(new Headers(init.headers).get("X-API-Key")).toBeNull();
    return Response.json({});
  });
  vi.stubGlobal("fetch", ownerWrite);
  const preparation = await prepareHumanPanelOperation(owner, credentials, input);
  const id = preparation.intentId;
  expect(preparation.confirmation).toEqual({
    kind: "batch", impact, targets: { total: input.calls.length, objects: input.calls.map(({ target }) => ({
      target: { primaryKey: target.primaryKey, objectType: target.objectType }, label: target.primaryKey,
    })) },
  });
  expect(intents.get(id)).toMatchObject({
    source: { kind: "human" }, initiator: owner, calls: input.calls, confirmation: preparation.confirmation, dispatched: false,
  });
  const useRef = { applicationId: input.applicationId, useId: input.useId };
  expect(await projectPanelOperationIntent(owner, id, useRef, credentials)).toEqual(preparation);
  await expect(projectPanelOperationIntent(owner, id, { ...useRef, useId: "other" }, credentials)).rejects.toMatchObject({ status: 404 });
  expect(ownerWrite).not.toHaveBeenCalled();
  const results = await Promise.all([dispatchHumanPanelOperation(owner, credentials, id), dispatchHumanPanelOperation(owner, credentials, id)]);
  expect(results).toContainEqual({ kind: "dispatched", intentId: id, outcome: {
    ...outcome, affected: { objects: impact.objects.map(item => item.target), objectTypes: [input.calls[0].target.objectType] },
  } });
  expect(handler.inspectImpact.inspect).toHaveBeenCalledTimes(1);
  expect(handler.executeBatch).toHaveBeenCalledOnce();
  expect(handler.execute).not.toHaveBeenCalled();
  expect(ownerWrite).toHaveBeenCalledOnce();
  expect(mocks.resolve).not.toHaveBeenCalled();
});

it("requires confirmation for a batch without an impact inspector", async () => {
  const { handler, request } = installBatchOwner();
  const { inspectImpact: _inspector, ...withoutInspector } = handler;
  mockRegisteredOperation(withoutInspector);
  const { intentId: _id, ...input } = request;
  const { confirmation } = await prepareHumanPanelOperation(owner, credentials, input);
  expect(confirmation).toEqual({ kind: "batch", targets: {
    total: input.calls.length, objects: input.calls.map(({ target }) => ({
      target: { primaryKey: target.primaryKey, objectType: target.objectType }, label: target.primaryKey,
    })),
  } });
  expect(handler.executeBatch).not.toHaveBeenCalled();
});

it("freezes a localized input schema read from its owner facts and dispatches the batch in the same locale", async () => {
  const { handler, request } = installBatchOwner();
  const inputForm: serverOperations.PanelOperationInputForm = {
    reads: [{ call: { type: "platform:Trigger", name: "statusForm", parameters: {} } }],
    schema: (_results, { locale }) => ({
      type: "object",
      properties: { status: { type: "number", title: locale === "fr" ? "Statut" : "Status" } },
    }),
  };
  mockRegisteredOperation({ ...handler, inputForm });
  const backend = mocks.backend.getMockImplementation()!;
  const formReads: unknown[] = [];
  mocks.backend.mockImplementation(async (name: string, url: string, ...rest: unknown[]) => {
    if (!url.endsWith("/internal/workbench-panel-reads")) return backend(name, url, ...rest);
    formReads.push(...(rest[0] as { reads: unknown[] }).reads);
    return { text: JSON.stringify({ viewer: owner, results: [{ status: "ready", payload: {} }] }) };
  });
  handler.executeBatch.mockResolvedValue({
    kind: "batch",
    items: request.calls.map(({ target: { objectType, primaryKey } }) => ({
      target: { objectType, primaryKey }, outcome: { kind: "success", data: { done: true } },
    })),
  });
  const viewer = { ...credentials, locale: "fr" };
  const { intentId: _id, ...input } = request;

  const descriptor = await readPanelOperationDescriptor(owner, viewer, input);
  expect(descriptor.inputSchema).toHaveProperty("properties.status.title", "Statut");
  const { intentId } = await prepareHumanPanelOperation(owner, viewer, input);
  expect(intents.get(intentId)?.operation.inputSchema).toEqual(descriptor.inputSchema);
  await expect(dispatchHumanPanelOperation(owner, viewer, intentId)).resolves.toMatchObject({
    kind: "dispatched", outcome: { kind: "batch" },
  });
  expect(handler.executeBatch).toHaveBeenCalledWith(expect.objectContaining({ locale: "fr" }), input.calls, intentId);
  expect(formReads[0]).toEqual({ source: { kind: "direct" }, ...inputForm.reads[0] });
});

it("prepares a registered Action trial with only its upload reference and sends the bytes on dispatch", async () => {
  mockRegisteredOperation(serverOperations.panelServerOperation(TRIAL_ACTION));
  const target = { kind: "object" as const, objectType: ACTION, primaryKey: "saved-action" };
  const ref = { applicationId: "A", useId: "tasks", operationId: "run.trial" };
  const upload = { kind: "upload", uploadId: uuid(30) };
  const request = { ...ref, call: { target, input: { files: { doc: upload } } } };
  const bytes = Buffer.from("trial-file-fixture");
  const file = { name: "trial-private-fixture.pdf", mime: "application/pdf", size: bytes.length, bytes };
  const logs: unknown[] = [];
  const stop = workbenchLogging.subscribe(record => logs.push(record));
  const backend = mocks.backend.getMockImplementation()!;
  const query = mocks.query.getMockImplementation()!;
  const reads: string[] = [];
  const form = { inputSchema: { type: "object", properties: {
    files: { type: "object", properties: { doc: { type: "object" } } },
  } }, uploads: [{ input: "/files/doc", maxBytes: 1024 }] };
  mocks.panel.mockResolvedValue({ id: "P", manifest: { members: { run: {
    target: { projectionId: "run" }, inputs: { action: { literal: { className: ACTION, primaryKey: target.primaryKey } } },
  } } } });
  mocks.projection.mockResolvedValue({
    id: "run", name: "Trial", componentId: "run",
    binding: { kind: "PlatformOperation", id: TRIAL_ACTION },
    inputs: { action: { kind: "object", objectType: ACTION } },
  });
  mocks.backend.mockImplementation(async (name: string, url: string, ...rest: unknown[]) => {
    if (!url.endsWith("/internal/workbench-panel-reads")) return backend(name, url, ...rest);
    expect(rest[0]).toMatchObject({ viewer: owner, reads: [{ call: {
      type: ACTION, name: "trialInputDescription", parameters: { primaryKey: target.primaryKey },
    } }] });
    return { text: JSON.stringify({ viewer: owner, results: [{ status: "ready", payload: form }] }) };
  });
  const stagedPath = stagedUploadPath(owner.domainId, upload.uploadId);
  await mkdir(path.dirname(stagedPath), { recursive: true });
  await writeFile(stagedPath, bytes);
  mocks.query.mockImplementation(async (sql: string, args: unknown[]) => {
    if (!sql.includes("panel_operation_uploads")) return query(sql, args);
    if (!sql.startsWith("SELECT ")) return { rows: [] };
    expect(sql).toContain("expires_at > now()");
    expect(args).toEqual([owner.domainId, owner.userId, upload.uploadId]);
    reads.push(sql);
    const operation = { ...ref, input: "/files/doc" };
    return { rows: [{ operation, name: file.name, mime: file.mime, size: file.size }] };
  });
  const receipt = { trialId: "trial", actionId: target.primaryKey, digest: "digest", status: "PASSED",
    passed: true, result: "OK", error: null, spendTime: 1, testedAt: "2026-12-10T00:00:00Z",
    trialStatus: "passed", trialStatusLabel: "Passed" };
  vi.mocked(fetch).mockImplementation(async (url, init) => {
    expect(url).toBe("http://owner.test/action/trial");
    expect(new Headers(init?.headers).get("tk")).toBe(credentials.token);
    const body = init?.body as FormData;
    expect(body.get("fileMap")).toBe('{"doc":0}');
    expect(await (body.get("file") as File).text()).toBe(bytes.toString());
    return Response.json({ success: true, data: receipt });
  });

  try {
    const { intentId, confirmation } = await prepareHumanPanelOperation(owner, credentials, request);
    expect(confirmation).toEqual({ kind: "none" });
    expect(reads).toEqual([expect.stringContaining("SELECT operation,name,mime,size FROM")]);
    expect(intents.get(intentId)).toMatchObject({ call: { input: { files: { doc: upload } } } });
    expect(fetch).not.toHaveBeenCalled();

    await expect(dispatchHumanPanelOperation(owner, credentials, intentId)).resolves.toMatchObject({
      kind: "dispatched", outcome: { kind: "success", data: receipt },
    });
    expect(reads[1]).toContain("SELECT operation,name,mime,size FROM");
    for (const privateValue of [credentials.token, file.name, bytes.toString(), bytes.toString("base64"), JSON.stringify([...bytes])]) {
      expect(JSON.stringify(logs)).not.toContain(privateValue);
      expect(JSON.stringify(intents.get(intentId))).not.toContain(privateValue);
    }
  } finally {
    stop();
  }
});

it.each([
  ["en", "Turn workspace not found", "Test batch not found.", "Workspace access denied"],
  ["zh-CN", "未找到对应的 Turn 证据工作区。", "未找到对应的测试批次。", "无权访问该工作区"],
])("keeps diagnosis 404 and 403 responses at the registered entry in %s", async (locale, missingTurn, hiddenRun, denied) => {
  vi.spyOn(serverOperations, "registeredPanelOperation").mockImplementation(registeredOwner);
  const reader = { ...credentials, locale };
  const turnKey = "turn.syntheticThread.1";
  const manifestStore = await import("../../../platform/diagnosis/observe/workspaces/store");
  const runStore = await import("../../../platform/diagnosis/autotest/results/store");
  const loadTurn = vi.spyOn(manifestStore, "loadManifest").mockReturnValue(null);
  vi.spyOn(runStore, "loadRunMetaForDomain").mockReturnValue(null);
  const panel = await mocks.panel();
  panel.manifest.state.turn = { type: { kind: "object", objectType: TURN_EVIDENCE } };
  panel.manifest.members.run.inputs = { turn: { state: "turn" } };
  mocks.projection.mockResolvedValue({
    id: "run", componentId: "run", binding: { kind: "PlatformOperation", id: DOWNLOAD_TURN_EVIDENCE },
    inputs: { turn: { kind: "object", objectType: TURN_EVIDENCE } },
  });
  await expect(readPanelOperation(owner, reader, {
    applicationId: "A", useId: "tasks", operationId: "run.download",
    call: { target: { kind: "object", objectType: TURN_EVIDENCE, primaryKey: turnKey }, input: {} },
  })).rejects.toMatchObject({ status: 404, message: missingTurn });
  expect(mocks.assertPermission).toHaveBeenCalledWith(workbenchManagement.opsTurnEvidenceRead, owner, reader);

  const backend = mocks.backend.getMockImplementation()!;
  mocks.backend.mockImplementation(async (name: string, url: string, body: { reads: { call?: Parameters<typeof allowManagementRead>[0] }[] }, ...args: unknown[]) => {
    if (!url.endsWith("/internal/workbench-panel-reads")) return backend(name, url, body, ...args);
    const results = body.reads.map(({ call }) => allowManagementRead(call) ?? { status: "ready", payload: workbenchManagement.opsRunsRead.id });
    return { text: JSON.stringify({ viewer: owner, results }) };
  });
  const actor = { owner, credentials: reader };
  panel.manifest.state.run = { type: { kind: "object", objectType: AUTOTEST_RUN } };
  panel.manifest.members.run.inputs = { run: { state: "run" } };
  mocks.projection.mockResolvedValue({
    id: "run", componentId: "run", binding: { kind: "PlatformOperation", id: KEEP_AUTOTEST_RUN },
    inputs: { run: { kind: "object", objectType: AUTOTEST_RUN } },
  });
  const placement = { ...await requireDirectPanelMember(owner, reader, panel, "run"), panel, slot: "run" };
  await expect(readRegisteredProjectionOperations(actor, placement, {
    run: { className: AUTOTEST_RUN, primaryKey: "synthetic-hidden-run" },
  })).rejects.toMatchObject({ status: 403, message: hiddenRun });

  loadTurn.mockReturnValue({ workspaceId: turnKey, domainId: "another-domain", status: "completed", createdAt: "2026-12-10T00:00:00Z" });
  panel.manifest.members.run.inputs = {};
  mocks.projection.mockResolvedValue({
    id: "run", componentId: "run", binding: { kind: "PlatformOperation", id: BUILD_TURN_EVIDENCE }, inputs: {},
  });
  const prepared = await prepareHumanPanelOperation(owner, reader, {
    applicationId: "A", useId: "tasks", operationId: "run.build", call: { target: null, input: { turnKey } },
  });
  await expect(dispatchHumanPanelOperation(owner, reader, prepared.intentId)).resolves.toMatchObject({
    outcome: { kind: "refusal", code: "TURN_BUILD_REFUSED", message: denied },
  });
  expect(mocks.assertPermission).toHaveBeenCalledWith(workbenchManagement.opsTurnEvidenceBuild, owner, reader);
});

it("runs a registered read for a preview reader with the preview identity, without creating an intent", async () => {
  const binding = { kind: "PlatformOperation" as const, id: "metricViews.testExecute" };
  mockRegisteredOperation(serverOperations.panelServerOperation(binding.id));
  const input = { applicationId: "A", useId: "tasks", operationId: "run.testExecute", call: {
    target: { kind: "draft" as const },
    input: { draft: { name: "Unsaved metric" }, parameters: { amount: 3 }, bindingId: "sample" },
  } };
  const preview = { ...credentials, executionKind: "preview" as const };
  mocks.projection.mockResolvedValue({ id: "run", name: "Metric trial projection", componentId: "run", binding, inputs: {} });
  await expect(readPanelOperationDescriptor(owner, credentials, input)).rejects.toMatchObject({
    code: "PANEL_OPERATION_DRAFT_UNBOUND",
    message: expect.stringContaining("Member 'run', operation 'testExecute'"),
  });
  const panel = await mocks.panel();
  panel.manifest.members.metricEditor = panel.manifest.members.form;
  panel.manifest.members.run.readOperationInputs = {
    testExecute: { draft: { slot: "metricEditor" }, parameters: { fields: {} } },
  };
  const ownerRead = vi.fn(async (url, init) => {
    expect(url).toBe("http://owner.test/metricView/panel/testExecute");
    expect(new Headers(init.headers).get("tk")).toBe("U-token");
    // A read carries the caller's preview identity; its owner does not treat the identity as a write refusal.
    expect(new Headers(init.headers).get(EXECUTION_CONTEXT_HEADER)).toBe('preview');
    expect(JSON.parse(init.body)).toEqual(input.call);
    return Response.json({ kind: "success", data: { kind: "json", value: [{ amount: 3 }] } });
  });
  vi.stubGlobal("fetch", ownerRead);
  expect(await readPanelOperationDescriptor(owner, credentials, input)).toMatchObject({
    effect: "read", batch: false, target: { source: "draft", slot: "metricEditor" },
  });
  expect(await readPanelOperationDescriptor(owner, { ...credentials, locale: "fr" }, input)).toMatchObject({
    label: serverOperations.panelServerOperationLabel(serverOperations.panelServerOperation(binding.id), "fr"),
  });
  expect(await readPanelOperation(owner, preview, input)).toEqual({ kind: "json", value: [{ amount: 3 }] });
  await expect(prepareHumanPanelOperation(owner, credentials, input)).rejects.toMatchObject({ code: "OPERATION_WRITE_REQUIRED" });
  expect(ownerRead).toHaveBeenCalledOnce();
  expect(intents.size).toBe(0);
});


it.each([false, true])("handles an Action-backed form with another tab saving first = %s", async (humanSavesFirst) => {
 const order = { kind: "object" as const, objectType: "Order", primaryKey: "o1" };
 const identity = { kind: "object", objectType: "Order" };
 const binding = { kind: "Action", id: "approve-order" };
 const token = "private-customer-action-token";
 mocks.panel.mockResolvedValue({ id: "P", manifest: {
   state: { order: { type: identity } },
   members: { form: { target: { projectionId: "approval" }, inputs: { target: { state: "order" } } } },
 } });
 mocks.projection.mockResolvedValue({ id: "approval", name: "Approve order",
   binding, inputs: { target: identity },
   data: { form: { source: { object: { input: "target" } }, read: "form", params: {} } },
   operations: {
     save: { operation: binding, target: { input: "target" } },
     run: { operation: binding, target: { input: "target" } },
   },
 });
 const originalBackend = mocks.backend.getMockImplementation()!;
 mocks.backend.mockImplementation(async (...args) => {
   const url = new URL(args[1]);
   if (url.pathname === "/internal/workbench-panel-reads") {
     expect(args[3].headers.tk).toBe("U-token");
     expect(args[2]).toMatchObject({ kind: "read", viewer: owner, reads: [{
       source: { kind: "direct" }, call: { type: "customer:ObjectType", name: "record", parameters: { className: "Order", primaryKey: "o1" } },
     }] });
     return { text: JSON.stringify({ viewer: owner, results: [{ status: "ready", payload: {
       className: "Order", primaryKey: "o1", label: "Purchase order", fields: { name: "Purchase order" },
     } }] }) };
   }
   return originalBackend(...args);
 });
 const ownerCalls: string[] = [];
 vi.stubGlobal("fetch", vi.fn(async (url: string, init: NonNullable<Parameters<typeof fetch>[1]>) => {
   const headers = new Headers(init.headers);
   const path = new URL(url).pathname;
   if (path === "/action/queryById") {
     expect(headers.get("tk")).toBe("U-token");
     ownerCalls.push("definition");
     return Response.json({ success: true, data: {
       id: "approve-order", name: "Approve order", codeHash: "a".repeat(64),
       target: { className: "Order", keyParameter: "key" },
       function: { parameters: [{ name: "key", type: "TYPE_STRING" }, { name: "token", type: "TYPE_STRING" }] },
     } });
   }
   if (path === "/action/form") {
     const submitted = JSON.parse(String(init.body));
     if (submitted.values === undefined) {
       expect(headers.get("tk")).toBe("U-token");
       ownerCalls.push("open");
     } else {
       expect(headers.get("X-API-Key")).toBeNull();
       expect(headers.get("tk")).toBe("U-token");
       expect(submitted.values).toMatchObject({ token });
       ownerCalls.push("submit");
     }
     return Response.json({ success: true, data: {
       fields: [{ key: "key", label: "Key", required: false, defaultValue: null, help: null,
         type: "text", multiline: false, placeholder: null, maxLength: 200 }],
       values: { key: "o1" }, errors: [], parameters: submitted.values === undefined ? null : { key: "o1", token },
     } });
   }
   expect(path).toBe("/action/execute");
   expect(headers.get("X-API-Key")).toBeNull();
   expect(headers.get("tk")).toBe("U-token");
   expect((init.body as FormData).get("param")).toBe(JSON.stringify({ key: "o1", token }));
   ownerCalls.push("execute");
   return Response.json({ success: true, data: { result: "{}", affects: ["Order"] } });
 }));
 const input = {
   ...action(), operationId: "form.save", secretFields: ["/values/token"],
   call: { target: order, input: { values: { token } } },
 };
 await expect(prepareLiveAction({ ...input, operationId: "form.run", intentId: uuid(96) })).rejects.toMatchObject({
   code: "PANEL_SECRET_HUMAN_INPUT_REQUIRED",
 });
 const prepared = await prepareLiveAction(input);
 const { intentId } = prepared;
 expect(JSON.stringify([prepared, intents.get(intentId)])).not.toContain(token);
 const { message } = mocks.request.mock.calls[0]![2] as { message: string };
 expect(message).toContain("Purchase order");
 expect(message).not.toContain(token);
 expect(ownerCalls.slice(-2)).toEqual(["definition", "open"]);
 if (humanSavesFirst) {
   const manual = await prepareHumanPanelOperation(owner, credentials, input);
   expect(await dispatchHumanPanelOperation(owner, credentials, manual.intentId)).toMatchObject({
     kind: "dispatched", outcome: { kind: "success" },
   });
   expect(await dispatchHumanPanelOperation(owner, credentials, intentId)).toMatchObject({
     kind: "not-dispatched", code: "FORM_CONFIRMATION_STALE",
   });
   expect(ownerCalls.filter(call => call === "execute")).toHaveLength(1);
   return;
 }
 const outcome = await dispatchHumanPanelOperation(owner, credentials, intentId);
 expect(outcome).toMatchObject({ kind: "dispatched", outcome: { kind: "success" } });
 expect(JSON.stringify([outcome, intents.get(intentId)])).not.toContain(token);
});


it("uses the owner form's display labels in the confirmation input summary", async () => {
  const originalBackend = mocks.backend.getMockImplementation()!;
  mocks.panel.mockResolvedValue({
    id: "P", manifest: { state: {}, members: { form: { target: { projectionId: "form" } } } },
  });
  mocks.projection.mockResolvedValue({
    id: "form", binding: { kind: "PlatformObjectType", id: "platform:ObjectType" }, inputs: {},
  });
  mockRegisteredOperation({
    handlerRef: "platform:ObjectType.save", labelKey: "test.perform", binding: { kind: "PlatformObjectType", id: "platform:ObjectType" },
    kind: "form.save", effect: "write", batch: false, targetType: "platform:ObjectType", create: true,
    targetSchema: z.object({ kind: z.literal("draft") }).strict(),
    inputSchema: z.object({ values: z.record(z.unknown()) }), resultSchema: z.object({}),
    draftInput: input => input,
    execute: async () => ({ kind: "success", data: {}, affected: { objects: [], objectTypes: ["platform:ObjectType"] } }),
  });
  const textField = (path: string, label: string, required: boolean) => ({
    path, label, control: { kind: "text" }, valueSchema: { type: "string" }, required, readOnly: false,
  });
  mocks.backend.mockImplementation(async (...args) => {
    const url = new URL(args[1]);
    if (url.pathname === "/ontology/model/object-type/form")
      throw new Error("The confirmation form must join the registered panel-read batch");
    if (url.pathname === "/internal/workbench-panel-reads") {
      const [read] = (args[2] as { reads: { call: { type: string; name: string } }[] }).reads;
      expect(read.call).toMatchObject({ type: "platform:ObjectType", name: "createForm" });
      return { text: JSON.stringify({ viewer: owner, results: [{ status: "ready", payload: {
        fields: [
          textField("/className", "API name", true),
          textField("/primaryKeyName", "Primary key name", true),
          textField("/showName", "Display name", true),
          textField("/classDesc", "Description", false),
        ],
        values: { className: "", primaryKeyName: "", showName: "", classDesc: "" },
        errors: [],
        save: { method: "POST", path: "/ontology/model/object-type/create", bodySchema: { type: "object" } },
      } }] }) };
    }
    return originalBackend(...args);
  });

  await prepareLiveAction({
    intentId: uuid(98), applicationId: "A", useId: "tasks", operationId: "form.save",
    call: { target: { kind: "draft" }, input: { values: {
      className: "Order", primaryKeyName: "id", showName: "Order", classDesc: "Orders",
    } } },
  });
  const { message } = mocks.request.mock.calls[0]![2] as { message: string };
  expect(message).toContain("API name, Primary key name, Display name, Description");
  expect(message).not.toContain("className, primaryKeyName, showName, classDesc");
});

it("admits a cross-member form.save write operation bound to another form member via operationDrafts", async () => {
  const saveId = "test.cross.save";
  mockRegisteredOperation({
    handlerRef: saveId,
    labelKey: "test.previewMetric",
    binding: { kind: "PlatformOperation", id: saveId },
    kind: "form.save",
    effect: "write",
    batch: false,
    targetType: "platform:Relationship",
    targetSchema: z.union([
      z.object({ kind: z.literal("object"), objectType: z.literal("platform:Relationship"), primaryKey: z.string() }).strict(),
      z.object({ kind: z.literal("draft") }).strict(),
    ]),
    inputSchema: z.object({ values: z.record(z.unknown()) }),
    resultSchema: z.object({}),
    draftInput: input => input,

    create: true,
    execute: async () => ({ kind: "success", data: {}, affected: { objects: [], objectTypes: ["platform:Relationship"] } }),
  });

  const panel = {
    id: "panel-cross-save",
    manifest: {
      state: {},
      members: {
        relationForm: { target: { projectionId: "rel-form" } },
        headerSave: {
          target: { projectionId: "header-save" },
          operationDrafts: { save: { slot: "relationForm" } },
        },
      },
    },
  };
  const headerProjection = {
    id: "header-save",
    name: "Header save",
    description: "",
    visibility: "domain" as const,
    componentId: "@ontomato/sdk:OperationButton",
    inputs: {},
    outputs: {},
    data: {},
    config: { operation: "save" },
    operations: {
      save: { operation: { kind: "PlatformOperation" as const, id: saveId } },
    },
  };
  const actor = {
    owner,
    credentials,
    use: { kind: "registered" as const, applicationId: "A", useId: "relations" },
  };

  const admitted = await readRegisteredProjectionOperations(actor as never, {
    panel: panel as never,
    projection: headerProjection as never,
    member: panel.manifest.members.headerSave,
    slot: "headerSave",
  }, {});
  expect(admitted.save).toMatchObject({
    kind: "form.save",
    effect: "write",
    target: { source: "draft", slot: "relationForm" },
  });
});

it("marks a batch operation unavailable only when every item in a non-empty array target is unavailable", async () => {
  const { local, availability } = localAvailability(target =>
    target!.primaryKey === "k-draft" ? undefined : `Already approved: ${target!.primaryKey}`);

  const batchHandler: serverOperations.PanelWriteServerOperation = {
    handlerRef: APPROVE_KNOWLEDGE,
    labelKey: "test.batch",
    kind: "action",
    binding: { kind: "PlatformOperation", id: APPROVE_KNOWLEDGE },
    effect: "write",
    batch: true,
    targetType: BUSINESS_KNOWLEDGE,
    targetInput: "knowledge",
    targetSchema: z.object({ kind: z.literal("object"), objectType: z.literal(BUSINESS_KNOWLEDGE), primaryKey: z.string() }),
    inputSchema: z.object({}).strict(),
    resultSchema: z.object({ approved: z.boolean() }).strict(),
    targetLabel: async (_host, target) => target.primaryKey,
    execute: async () => ({ kind: "success", data: { approved: true } }),
    executeBatch: async () => ({ kind: "success", data: { approved: true } }),
    availability,
  };

  const panel = {
    id: "panel-batch-availability",
    manifest: {
      state: {
        checked: { type: { kind: "list", items: { kind: "object", objectType: BUSINESS_KNOWLEDGE } } },
      },
      members: {
        toolbar: {
          target: { projectionId: "toolbar-proj" },
          inputs: { checked: { state: "checked" } },
        },
      },
    },
  };
  const projection = {
    id: "toolbar-proj",
    name: "Toolbar",
    description: "",
    visibility: "domain" as const,
    componentId: "@ontomato/sdk:OperationButton",
    inputs: {
      checked: { kind: "list" as const, items: { kind: "object" as const, objectType: BUSINESS_KNOWLEDGE } },
    },
    outputs: {},
    data: {},
    config: { operation: "approveAll" },
    operations: {
      approveAll: {
        operation: { kind: "PlatformOperation" as const, id: APPROVE_KNOWLEDGE },
        target: { input: "checked" },
      },
    },
  };
  const actor = { owner, credentials };
  const placement = {
    panel: panel as never,
    projection: projection as never,
    member: panel.manifest.members.toolbar,
    slot: "toolbar",
  };
  const approved1 = { className: BUSINESS_KNOWLEDGE, primaryKey: "k-approved-1" };
  const approved2 = { className: BUSINESS_KNOWLEDGE, primaryKey: "k-approved-2" };
  const draft = { className: BUSINESS_KNOWLEDGE, primaryKey: "k-draft" };

  mockRegisteredOperation(batchHandler);

  // All selected items unavailable -> returns first target's unavailable reason, from one read of every target
  const allUnavailable = await readRegisteredProjectionOperations(actor, placement, { checked: [approved1, approved2] });
  expect(allUnavailable.approveAll).toMatchObject({ unavailable: { reason: "Already approved: k-approved-1" } });
  expect(local).toHaveBeenCalledTimes(1);
  expect(local).toHaveBeenCalledWith([
    { kind: "object", objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-approved-1" },
    { kind: "object", objectType: BUSINESS_KNOWLEDGE, primaryKey: "k-approved-2" },
  ], { ...actor, locale: "en" }, undefined);

  // Mixed selection (at least one available) -> remains available
  const mixed = await readRegisteredProjectionOperations(actor, placement, { checked: [approved1, draft] });
  expect(mixed.approveAll).not.toHaveProperty("unavailable");
  expect(local).toHaveBeenCalledTimes(2);

  // Empty array -> remains available without reading facts
  const empty = await readRegisteredProjectionOperations(actor, placement, { checked: [] });
  expect(empty.approveAll).not.toHaveProperty("unavailable");
  expect(local).toHaveBeenCalledTimes(2);

  // Pinned literal array input on member -> also checked
  const pinnedPlacement = {
    ...placement,
    member: {
      ...panel.manifest.members.toolbar,
      inputs: { checked: { literal: [approved2, approved1] } },
    },
  };
  const pinnedResult = await readRegisteredProjectionOperations(actor, pinnedPlacement as never, {});
  expect(pinnedResult.approveAll).toMatchObject({ unavailable: { reason: "Already approved: k-approved-2" } });

});

it.each([
  { scenario: "two tabs on one entry", crossEntry: false, targetKind: "same" },
  { scenario: "two different applications and entries", crossEntry: true, targetKind: "same" },
  { scenario: "two different objects", crossEntry: false, targetKind: "different" },
  { scenario: "two independent new drafts", crossEntry: false, targetKind: "draft" },
])("scopes pending form confirmation invalidation for $scenario", async ({ crossEntry, targetKind }) => {
  const objectType = "platform:Trigger";
  const objectTarget = { kind: "object" as const, objectType, primaryKey: uuid(9) };
  const target = targetKind === "draft" ? { kind: "draft" as const } : objectTarget;
  const manualTarget = targetKind === "different" ? { ...objectTarget, primaryKey: uuid(10) } : target;
  const execute = vi.fn(async () => ({
    kind: "success" as const,
    data: {},
    ...(targetKind === "draft" && { affected: { objects: [{ objectType, primaryKey: uuid(11) }], objectTypes: [objectType] } }),
  }));
  const saveHandlerRef = "platform:Trigger.save";
  mockRegisteredOperation({
    handlerRef: saveHandlerRef,
    labelKey: "test.perform",
    binding: { kind: "PlatformOperation", id: saveHandlerRef },
    kind: "form.save",
    effect: "write",
    batch: false,
    targetType: objectType,
    targetSchema: z.union([
      z.object({ kind: z.literal("object"), objectType: z.literal(objectType), primaryKey: z.string() }).strict(),
      z.object({ kind: z.literal("draft") }).strict(),
    ]),
    inputSchema: z.object({ values: z.record(z.unknown()), submittedFields: z.array(z.string()).optional() }),
    resultSchema: z.object({}),
    draftInput: input => input,
    create: true,
    execute,
  });
  if (targetKind === "draft") {
    mocks.panel.mockResolvedValue({
      id: "P", manifest: { state: {}, members: { form: { target: { projectionId: "form" } } } },
    });
    mocks.projection.mockResolvedValue({
      id: "form", binding: { kind: "PlatformObjectType", id: objectType }, inputs: {},
    });
  }
  if (crossEntry) {
    const read = mocks.backend.getMockImplementation()!;
    mocks.backend.mockImplementation(async (...args) => {
      const url = new URL(args[1]);
      if (url.searchParams.get("applicationId") !== "B" || url.searchParams.get("useId") !== "other-tasks") {
        return read(...args);
      }
      const otherUse = { ...use, id: "other-tasks", path: "/applications/B/other-tasks" };
      return { text: JSON.stringify({ success: true, data: {
        applicationId: "B", use: otherUse, menu: { singleEntry: true, groups: [], panelUses: [] },
      } }) };
    });
  }

  const values = { title: "private-title-value", password: "private-password-value", credentials: { token: "private-token-value" }, untouched: true };
  const agentPrepared = await prepareLiveAction({
    intentId: uuid(51),
    applicationId: "A",
    useId: "tasks",
    operationId: "form.save",
    call: { target, input: { values, submittedFields: ["/title", "/password", "/credentials/token"] } },
  });
  const { message } = mocks.request.mock.calls[0]![2] as { message: string };
  for (const field of ["title", "password", "credentials/token"]) expect(message).toContain(field);
  for (const secret of [values.title, values.password, values.credentials.token]) expect(message).not.toContain(secret);
  expect(message).not.toContain("untouched");

  const humanPrepared = await prepareHumanPanelOperation(owner, credentials, {
    applicationId: crossEntry ? "B" : "A",
    useId: crossEntry ? "other-tasks" : "tasks",
    operationId: "form.save",
    call: { target: manualTarget, input: { values: { title: "Manual title" }, submittedFields: ["/title"] } },
  });
  const humanDispatched = await dispatchHumanPanelOperation(owner, credentials, humanPrepared.intentId);
  expect(humanDispatched).toMatchObject({ kind: "dispatched", outcome: { kind: "success" } });

  const agentDispatched = await dispatchHumanPanelOperation(owner, credentials, agentPrepared.intentId);
  if (targetKind === "same") {
    expect(agentDispatched).toMatchObject({ kind: "not-dispatched", code: "FORM_CONFIRMATION_STALE" });
    expect(execute).toHaveBeenCalledTimes(1);
  } else {
    expect(agentDispatched).toMatchObject({ kind: "dispatched", outcome: { kind: "success" } });
  }
});

it("persists the agent-page intent before publishing the confirmation question and cancels it if publishing fails", async () => {
  const { request } = installBatchOwner();
  const order: string[] = [];
  const origQuery = mocks.query.getMockImplementation()!;
  mocks.query.mockImplementation(async (sql: string, args: unknown[]) => {
    if (sql.startsWith("INSERT INTO panel_operation_intents")) order.push("insert-intent");
    return origQuery(sql, args);
  });
  mocks.request.mockImplementation(async (path: string) => {
    if (path === "/v1/channel/user-questions") order.push("publish-question");
    return {};
  });

  await prepareLiveAction({ ...request, intentId: uuid(54) });
  expect(order).toEqual(["insert-intent", "publish-question"]);

  // If publishing the question fails after insert, the intent is cancelled rather than left pending.
  mocks.request.mockRejectedValueOnce(new Error("runtime unavailable"));
  await expect(prepareLiveAction({ ...request, intentId: uuid(52) })).rejects.toThrow("runtime unavailable");
  const inserted = [...intents.values()].find(item => item.source.kind === "agent-page" && item.source.toolCallId === uuid(52));
  expect(inserted?.invalidated).toMatchObject({ code: "CONFIRMATION_PUBLISH_FAILED" });
});

it("lists every target name in batch confirmation questions instead of truncating at four", async () => {
  const { request } = installBatchOwner();
  await prepareLiveAction({ ...request, intentId: uuid(53) });
  const questionBody = mocks.request.mock.calls.at(-1)?.[2] as { message: string };
  for (let index = 1; index <= 5; index += 1) {
    expect(questionBody.message).toContain(`Task ${index}`);
  }
});

it("names the specific application entry in deleteEntry confirmation prompts", async () => {
  const deleteEntry = (await import("../server-operations")).panelServerOperation("applications.deleteEntry");
  if (deleteEntry.effect !== "write" || deleteEntry.kind !== "action" || !deleteEntry.targetLabel) {
    throw new Error("Expected applications.deleteEntry write handler");
  }
  const request = vi.fn(async (_path: string, init: RequestInit, _as?: "initiator") => {
    const { input } = JSON.parse(String(init.body));
    const labels: Record<string, string> = { "entry-a": "Order List", "entry-b": "Order Settings" };
    return Response.json({ success: true, data: { label: `Orders App / ${labels[input.entryId]}` } });
  });
  const host = { initiator: { owner, credentials }, executor: { owner, credentials }, locale: "en",
    request, requestWorkbench: async () => new Response() };
  const labelA = await deleteEntry.targetLabel(host, { kind: "object", objectType: "platform:Application", primaryKey: "app-1" }, { entryId: "entry-a" });
  const labelB = await deleteEntry.targetLabel(host, { kind: "object", objectType: "platform:Application", primaryKey: "app-1" }, { entryId: "entry-b" });
  expect(labelA).toBe("Orders App / Order List");
  expect(labelB).toBe("Orders App / Order Settings");
  expect(labelA).not.toBe(labelB);
  expect(request.mock.calls[0]).toEqual([
    expect.stringContaining("/platform/applications/panel-operation/deleteEntry/label"),
    expect.objectContaining({ body: JSON.stringify({
      target: { kind: "object", objectType: "platform:Application", primaryKey: "app-1" }, input: { entryId: "entry-a" },
    }) }),
    "initiator",
  ]);
});

it("rejects an agent-page action that supplies a declared secret", async () => {
  const handlerRef = "test.setPassword";
  mockRegisteredOperation({
    handlerRef, labelKey: "test.perform", binding: { kind: "PlatformOperation", id: handlerRef },
    kind: "action", effect: "write", batch: false, secretFields: ["password"],
    targetSchema: z.null(), inputSchema: z.object({ password: z.string() }), resultSchema: z.object({}),
    execute: async () => ({ kind: "success" as const, data: {} }),
  });
  mocks.panel.mockResolvedValue({ id: "P", manifest: { state: {}, members: { action: { target: { projectionId: "action" } } } } });
  mocks.projection.mockResolvedValue({ id: "action", binding: { kind: "PlatformOperation", id: handlerRef }, inputs: {} });
  await expect(prepareLiveAction({
    intentId: uuid(93), applicationId: "A", useId: "tasks", operationId: "action.setPassword",
    call: { target: null, input: { password: "agent-fixture-secret" } },
  })).rejects.toMatchObject({ code: "PANEL_SECRET_HUMAN_INPUT_REQUIRED" });
  expect(intents.size).toBe(0);
});

it.each(["none", "draft"] as const)("restricts agent reads with target source %s to human-entered draft secrets", async source => {
  const handlerRef = "test.previewSecret";
  const execute = vi.fn(async () => ({ kind: "json" as const, value: "preview" }));
  mockRegisteredOperation({
    handlerRef, labelKey: "test.perform", binding: { kind: "PlatformOperation", id: handlerRef },
    kind: "action", effect: "read", batch: false, target: { source },
    targetSchema: z.undefined().optional().or(z.object({ kind: z.literal("draft") })),
    inputSchema: runtimeJsonObjectSchema,
    describeLocalInputSchema: () => ({
      properties: {
        draft: { properties: { password: { format: "password" } } },
        parameters: { properties: { pin: { "x-secret": true } } },
      },
    }),
    secretFields: ["/parameters/token"],
    resultSchema: panelReadOperationResultSchema, execute,
  });
  const panel = await mocks.panel();
  panel.manifest.members.run = {
    target: { projectionId: "preview" },
    readOperationInputs: { previewSecret: { draft: { slot: "form" }, parameters: { fields: {} } } },
  };
  mocks.projection.mockResolvedValue({ id: "preview", binding: { kind: "PlatformOperation", id: handlerRef }, inputs: {} });
  const request = { applicationId: "A", useId: "tasks", operationId: "run.previewSecret" };
  const agentRun = { runId: current.id, sessionId: current.sessionId, toolCallId: "preview" };
  const draft = { password: "human-fixture-secret" };
  const unsafe = { ...request, call: { input: { draft, parameters: { token: "agent-fixture-secret" } } } };

  await expect(readPanelOperation(owner, credentials, { ...unsafe, agentRun })).rejects.toMatchObject({
    code: "PANEL_SECRET_HUMAN_INPUT_REQUIRED",
  });
  const schemaMarked = { ...request, call: { input: { draft, parameters: { pin: "agent-fixture-pin" } } } };
  await expect(readPanelOperation(owner, credentials, { ...schemaMarked, agentRun })).rejects.toMatchObject({
    code: "PANEL_SECRET_HUMAN_INPUT_REQUIRED",
  });
  const draftOnly = { ...request, call: { input: { draft, parameters: {} } }, agentRun };
  if (source === "draft") {
    await expect(readPanelOperation(owner, credentials, draftOnly)).resolves.toMatchObject({ kind: "json" });
    expect(execute).toHaveBeenCalledWith(expect.anything(), expect.objectContaining({ input: draftOnly.call.input }));
  } else {
    await expect(readPanelOperation(owner, credentials, draftOnly)).rejects.toMatchObject({
      code: "PANEL_SECRET_HUMAN_INPUT_REQUIRED",
    });
    expect(execute).not.toHaveBeenCalled();
  }
  await expect(readPanelOperation(owner, credentials, { ...unsafe, agentRun: { ...agentRun, sessionId: uuid(99) } }))
    .rejects.toMatchObject({ code: "FORBIDDEN" });
  await expect(readPanelOperation(owner, credentials, unsafe)).resolves.toMatchObject({ kind: "json" });
});

it("asks the owner for availability of a targetless write operation", async () => {
  const handlerRef = "test.create";
  const reason = { reason: "Creation is closed" };
  const { local: unavailable, availability } = localAvailability(() => reason.reason);
  mockRegisteredOperation({
    handlerRef, labelKey: "test.perform", binding: { kind: "PlatformOperation", id: handlerRef },
    kind: "action", effect: "write", batch: false, availability,
    targetSchema: z.null(), inputSchema: z.object({}), resultSchema: z.object({}),
    execute: async () => ({ kind: "success" as const, data: {} }),
  });
  const panel = await mocks.panel();
  const member = { target: { projectionId: "create" } };
  mocks.projection.mockResolvedValue({ id: "create", binding: { kind: "PlatformOperation", id: handlerRef }, inputs: {} });
  panel.manifest.members.create = member;
  const { projection } = await requireDirectPanelMember(owner, credentials, panel, "create");
  const descriptors = await readRegisteredProjectionOperations({ owner, credentials }, {
    panel, member, projection, slot: "create",
  }, {});
  expect(unavailable).toHaveBeenCalledWith([null], expect.anything(), undefined);
  expect(descriptors.create?.unavailable).toEqual(reason);
});

it("describes mixed scoped Action buttons in one owner item and displays caller scope refusals", async () => {
  const handlerRef = "test.create";
  const { local: unavailable, availability } = localAvailability(() => "Creation is closed");
  mockRegisteredOperation({
    handlerRef, labelKey: "test.perform", binding: { kind: "PlatformOperation", id: handlerRef },
    kind: "action", effect: "write", batch: false, availability,
    targetSchema: z.null(), inputSchema: z.object({}), resultSchema: z.object({}),
    execute: async () => ({ kind: "success" as const, data: {} }),
  });
  const panel = await mocks.panel();
  const member = { target: { projectionId: "action-buttons" } };
  panel.manifest.members.buttons = member;
  const first = { className: "Order", primaryKey: "O1" };
  const second = { className: "Order", primaryKey: "O2" };
  const action = (id: string, object: typeof first) => ({
    operation: { kind: "Action", id }, target: { literal: object },
  });
  mocks.projection.mockResolvedValue({
    id: "action-buttons", inputs: {}, binding: { kind: "Action", id: "primary" }, operations: {
      approve: action("primary", first),
      create: { operation: { kind: "PlatformOperation", id: handlerRef } },
      denied: action("secondary", second),
      hidden: action("hidden", second),
    },
  });
  const { projection } = await requireDirectPanelMember(owner, credentials, panel, "buttons");
  const retrievalScopeId = uuid(39);
  const actor = { owner, credentials: {
    apiKey: "executor-key", locale: "en", headers: { "X-Ontomato-Retrieval-Caller-Id": retrievalScopeId },
  } };
  mocks.backend.mockImplementationOnce(async (_method, url, body, options) => {
    expect(new URL(url).pathname).toBe("/internal/workbench-panel-reads");
    expect(options.headers).toMatchObject({
      "X-API-Key": "executor-key", "X-Ontomato-Retrieval-Caller-Id": retrievalScopeId,
    });
    expect(body.reads).toEqual([{ source: { kind: "direct" }, call: {
      type: "platform:Action", name: "executionDefinitions", parameters: {
        actions: [
          { primaryKey: "primary", object: first }, { primaryKey: "secondary", object: second }, { primaryKey: "hidden", object: second },
        ],
      },
    } }]);
    expect(body.reads[0]).not.toHaveProperty("visibleKinds");
    return { text: JSON.stringify({ viewer: owner, results: [{ status: "ready", payload: [
      { status: "ready", payload: {
        id: "primary", name: "Approve", codeHash: "hash", target: { className: "Order", keyParameter: "order_id" },
        function: { parameters: [{ name: "order_id", type: "TYPE_STRING" }] },
      } },
      { status: "forbidden", code: "ACTION_TARGET_OUT_OF_SCOPE", error: "超出本轮数据范围", payload: {
        id: "secondary", name: "Complete order", target: { className: "Order", keyParameter: "order_id" },
        function: { parameters: [{ name: "order_id", type: "TYPE_STRING" }] },
      } },
      { status: "forbidden", code: "ACTION_TARGET_OUT_OF_SCOPE", error: "Outside action permission" },
    ] }] }) };
  });

  const result = await readRegisteredProjectionOperations(actor, { panel, member, projection, slot: "buttons" }, {});
  expect(result).toMatchObject({
    approve: { label: "Approve", handlerRef: "actions.execute" },
    create: { unavailable: { reason: "Creation is closed" } },
    denied: { label: "Complete order", handlerRef: "actions.execute", unavailable: { reason: "超出本轮数据范围" } },
  });
  expect(result.approve).not.toHaveProperty("unavailable");
  expect(Object.keys(result)).toEqual(["approve", "create", "denied"]);
  expect(unavailable).toHaveBeenCalledWith([null], { ...actor, locale: "en" }, undefined);
  expect(mocks.backend).toHaveBeenCalledTimes(1);
});

it.each([
  { caller: "human", target: { kind: "object", objectType: "platform:Function", primaryKey: "fn-1" } },
  { caller: "agent", target: { kind: "object", objectType: "platform:MetricView", primaryKey: "m-1" } },
  { caller: "human", target: { kind: "draft" } },
  { caller: "agent", target: undefined },
] as const)("dispatches the registered Function draft read for a $caller and $target", async ({ caller, target }) => {
  vi.spyOn(serverOperations, "registeredPanelOperation").mockImplementation(registeredFromCatalog);
  const binding = { kind: "PlatformOperation" as const, id: EXPLAIN_FUNCTION_DRAFT };
  mocks.projection.mockResolvedValue({ id: "explainDraft", name: "Explain draft", componentId: "explainDraft", binding, inputs: {} });
  const panel = await mocks.panel();
  panel.manifest.members.definition = panel.manifest.members.form;
  panel.manifest.members.explainDraft = {
    target: { projectionId: "explainDraft" },
    inputs: {},
    readOperationInputs: {
      explainDraft: { draft: { slot: "definition" }, parameters: { fields: {} } },
    },
  };
  const fn = {
    operation: "OPERATION_READ",
    files: [{ path: "main.py", content: "# ontomato-python:2\nprint(1)" }],
    parameters: [{ name: "x", type: "TYPE_STRING" }],
    returnDef: { columnLabels: { total: "Total" } },
  };
  const input = {
    draft: target?.kind === "object" && target.objectType === "platform:Function" ? fn : { name: "Revenue", function: fn },
    parameters: {},
  };
  const result = { kind: "json", value: { explanationRef: "ref-1", codeHash: "h1", explanationVersion: 2, codeSegments: [] } };
  const upstream = vi.mocked(fetch).mockImplementation(async (url, init) => {
    expect(url).toBe("http://owner.test/internal/panel/function/explain-draft");
    expect(JSON.parse(String(init?.body))).toEqual({ target: target ?? null, input });
    return Response.json({ kind: "success", data: result });
  });
  const request = {
    applicationId: "A",
    useId: "tasks",
    operationId: "explainDraft.explainDraft",
    ...(caller === "agent" && { agentRun: { runId: current.id, sessionId: current.sessionId, toolCallId: "explain" } }),
  };
  await expect(readPanelOperation(owner, credentials, { ...request, call: { target, input } })).resolves.toEqual(result);
  await expect(readPanelOperation(owner, credentials, {
    ...request,
    call: { target, input: fn },
  })).rejects.toThrow();
  expect(upstream).toHaveBeenCalledTimes(1);
});

it.each([false, true])("confirms or cancels a Function delete through its registered operation (agent: %s)", async agent => {
  vi.spyOn(serverOperations, "registeredPanelOperation").mockImplementation(registeredFromCatalog);
  const object = { objectType: FUNCTION, primaryKey: "fn-1" };
  const target = { kind: "object" as const, ...object };
  const type = { kind: "object", objectType: FUNCTION };
  mocks.panel.mockResolvedValue({ id: "P", manifest: {
    state: { function: { type } },
    members: { remove: { target: { projectionId: "remove" }, inputs: { function: { state: "function" } } } },
  } });
  mocks.projection.mockResolvedValue({ id: "remove", binding: { kind: "PlatformOperation", id: DELETE_FUNCTION }, inputs: { function: type } });
  const backend = mocks.backend.getMockImplementation()!;
  mocks.backend.mockImplementation(async (name: string, url: string, ...args: unknown[]) => {
    if (!url.endsWith("/internal/workbench-panel-reads")) return backend(name, url, ...args);
    expect(args[0]).toMatchObject({ reads: [{ call: { type: FUNCTION, name: "deleteRefusal", parameters: { operation: DELETE_FUNCTION, primaryKeys: ["fn-1"] } } }] });
    return { text: JSON.stringify({ viewer: owner, results: [{ status: "ready", payload: [null] }] }) };
  });
  const remove = vi.fn(() => Response.json({ success: true }));
  vi.mocked(fetch).mockImplementation(async (url, init) => {
    expect(new Headers(init?.headers).get("tk")).toBe("U-token");
    if (url === "http://owner.test/internal/panel/function/delete/inspect") {
      expect(JSON.parse(String(init?.body))).toEqual({ calls: [{ target, input: {} }] });
      return Response.json({ success: true, data: {
        summary: "Delete the selected function", objects: [{ target: object, label: "Revenue" }], total: 1,
      } });
    }
    expect(JSON.parse(String(init?.body))).toEqual({ id: "fn-1" });
    if (url === "http://owner.test/function/queryById") return Response.json({ success: true, data: { name: "Revenue" } });
    expect(url).toBe("http://owner.test/function/delete");
    return remove();
  });
  const request = { applicationId: "A", useId: "tasks", operationId: "remove.delete", call: { target, input: {} } };
  const prepare = (n: number) => agent ? prepareLiveAction({ ...request, intentId: uuid(n) })
    : prepareHumanPanelOperation(owner, credentials, request);
  const cancelled = await prepare(91);
  expect(cancelled.confirmation).toMatchObject({ kind: "impact", impact: { objects: [{ target: object, label: "Revenue" }] } });
  await expect(cancelHumanPanelOperation(owner, cancelled.intentId, { code: "CANCELLED", message: "Cancelled" }))
    .resolves.toMatchObject({ cancelled: true });
  await expect(dispatchHumanPanelOperation(owner, credentials, cancelled.intentId))
    .resolves.toMatchObject({ kind: "not-dispatched", code: "CANCELLED" });
  expect(remove).not.toHaveBeenCalled();

  const confirmed = await prepare(92);
  await expect(dispatchHumanPanelOperation(owner, credentials, confirmed.intentId)).resolves.toMatchObject({
    kind: "dispatched", outcome: { kind: "success", data: {}, message: "Function “Revenue” deleted",
      affected: { objects: [object], objectTypes: [FUNCTION], removed: [object] } },
  });
  expect(remove).toHaveBeenCalledOnce();
});

it.each([
  { agent: false, response: "success" },
  { agent: true, response: "success" },
  { agent: false, response: "network error" },
  { agent: true, response: "invalid receipt" },
  { agent: false, response: "referenced" },
])("dispatches a declared ontology deletion (agent: $agent, owner response: $response)", async ({ agent, response }) => {
  mockRegisteredOperation(ontologyDeletion);
  const type = "platform:ObjectType";
  const target = { kind: "object" as const, objectType: type, primaryKey: "Device" };
  const device = { objectType: type, primaryKey: target.primaryKey };
  const relationship = { objectType: "platform:Relationship", primaryKey: "owns" };
  const objects = [device, relationship];
  mocks.panel.mockResolvedValue({
    id: "P", manifest: {
      state: { device: { type: { kind: "object", objectType: type } } },
      members: { remove: { target: { projectionId: "remove" }, inputs: { objectType: { state: "device" } } } },
    },
  });
  mocks.projection.mockResolvedValue({
    id: "remove", binding: { kind: "PlatformOperation", id: "objectTypes.delete" },
    inputs: { objectType: { kind: "object", objectType: type } },
  });
  vi.mocked(fetch).mockImplementation(async (url, init) => {
    expect(new Headers(init?.headers).get("tk")).toBe("U-token");
    const route = String(url).split("/").at(-1);
    if (route === "label") return Response.json({ success: true, data: { label: "Device" } });
    if (route === "impact") {
      const impactObjects = [{ target: device, label: "Device" }, { target: relationship, label: "Owns" }];
      if (response === "referenced") impactObjects.push({
        target: { objectType: "platform:ProductPanel", primaryKey: "details" },
        label: "Object detail configuration · Details (details)",
      });
      const summary = response === "referenced" ? "Remove the binding in Object Detail Configuration first." : "Delete two objects";
      return Response.json({ success: true, data: { summary, total: impactObjects.length, objects: impactObjects } });
    }
    expect(route).toBe("write");
    expect(JSON.parse(String(init?.body))).toEqual({ target, input: {} });
    if (response === "network error") throw new TypeError("fetch failed");
    if (response === "referenced") return Response.json({
      kind: "refusal", code: "OBJECT_TYPE_IN_USE", message: "Remove the binding in Object Detail Configuration first.",
    }, { status: 409 });
    if (response === "invalid receipt") return Response.json({ message: "Unavailable" }, { status: 503 });
    return Response.json({ kind: "success", data: { value: { relationships: ["owns"] }, changed: objects, removed: objects } });
  });
  const request = { applicationId: "A", useId: "tasks", operationId: "remove.delete", call: { target, input: {} } };
  const prepared = agent ? await prepareLiveAction({ ...request, intentId: uuid(93) })
    : await prepareHumanPanelOperation(owner, credentials, request);
  expect(prepared.confirmation).toMatchObject({ kind: "impact", impact: { total: response === "referenced" ? 3 : 2 } });
  const result = await dispatchHumanPanelOperation(owner, credentials, prepared.intentId);
  if (response === "referenced") {
    expect(result).toMatchObject({ kind: "dispatched", outcome: {
      kind: "refusal", code: "OBJECT_TYPE_IN_USE", message: "Remove the binding in Object Detail Configuration first.",
    } });
  } else if (response === "success") {
    expect(result).toMatchObject({ kind: "dispatched", outcome: {
      kind: "success", data: { relationships: ["owns"] },
      affected: { objects, removed: objects, objectTypes: [type, "platform:Attribute", "platform:Relationship"] },
    } });
  } else {
    expect(result).toMatchObject({ kind: "dispatched", outcome: { kind: "unknown" } });
  }
});

it("reuses a multiselect for the declared operation group without accepting it in another placement", async () => {
  const rows = new Map();
  mocks.query.mockImplementation(async (sql: string, args: unknown[]) => {
    if (sql.startsWith("DELETE")) return { rows: [] };
    if (sql.startsWith("INSERT")) {
      const [domainId, id, userId, operation, name, mime, size] = args;
      rows.set(id, { domainId, userId, operation, name, mime, size });
      return { rows: [] };
    }
    const [domainId, userId, id] = args;
    const row = rows.get(id);
    return { rows: row?.domainId === domainId && row?.userId === userId ? [row] : [] };
  });
  const upload = registeredFromCatalog(MARKET_OPERATIONS.apply)!.declaration.uploads![0]!;
  expect(upload.maxBytes).toBe(256 * 1024 * 1024);
  const ref = { applicationId: "gallery", useId: "main", operationId: "market.apply" };
  const selected = ["app.zip", "dependency.zip"].map(name => ({
    name, bytes: Buffer.from(name), size: Buffer.byteLength(name), mime: "application/zip",
  }));
  const receipts = await panelUploadStore.stageMany(owner, ref, selected, upload.input, upload.group);
  const references = receipts.map(({ uploadId }) => ({ kind: "upload" as const, uploadId }));
  for (const operationId of ["market.prepare", "market.prepare", "market.apply"]) {
    const files = await resolveStagedUploads(owner, { ...ref, operationId }, upload, references, "en");
    expect(files.map(file => file.file)).toEqual(selected.map(({ name, size, mime }) => ({ name, size, mime })));
    expect(await Promise.all(files.map(file => readPanelUploadedBytes(file.staged)))).toEqual(selected.map(item => item.bytes));
  }
  expect(rows.size).toBe(selected.length);
  for (const { who, operation, declaration } of [
    { who: { ...owner, userId: "other" }, operation: ref, declaration: upload },
    { who: { ...owner, domainId: "other" }, operation: ref, declaration: upload },
    { who: owner, operation: { ...ref, operationId: "other.apply" }, declaration: upload },
    { who: owner, operation: { ...ref, useId: "other" }, declaration: upload },
    { who: owner, operation: ref, declaration: { ...upload, group: "other" } },
  ]) {
    for (const loadBytes of [true, false]) {
      await expect(resolveStagedUploads(who, operation, declaration, references, "en", loadBytes))
        .rejects.toMatchObject({ code: "UPLOAD_NOT_FOUND" });
    }
  }
});


it("resolves an unmapped input to a localized unavailable description and refuses execution", async () => {
  const member = { target: { projectionId: "run" } };
  const panel = { id: "P", manifest: { state: {}, members: { run: member } } };
  const projection = {
    id: "run", componentId: "run",
    binding: { kind: "Action", id: "source-domain-action" },
    inputs: {}, outputs: {}, data: {}, config: {},
    operations: { execute: { unmappedInput: "customer" } },
    marketInputNames: { customer: { title: "Customer", names: { fr: "Client" } } },
  };
  const french = { ...credentials, locale: "fr" };
  mocks.panel.mockResolvedValue(panel);
  mocks.projection.mockResolvedValue(projection);
  const { execute } = await readRegisteredProjectionOperations(
    { owner, credentials: french }, { panel, projection, member, slot: "run" } as never, {});
  const reason = "Associez l’entrée « Client » pour activer cette opération.";
  expect(execute?.unavailable).toEqual({ code: "MARKET_INPUT_UNMAPPED", reason });
  const ref = { applicationId: "A", useId: use.id, operationId: "run.execute" };
  await expect(readPanelOperationDescriptor(owner, french, ref)).resolves.toMatchObject({ unavailable: execute!.unavailable });
  await expect(prepareHumanPanelOperation(owner, french, { ...ref, call: { target: null, input: {} } }))
    .rejects.toMatchObject({ status: 422, code: "MARKET_INPUT_UNMAPPED", message: reason });
  expect(intents.size).toBe(0);
});

it.each(["gewu.materializeObjectComposition", "gewu.createCanvasCompositionDataset"])(
  "requires a person to confirm %s even with the session toggle off", async handlerRef => {
    automatic = true;
    const { handler } = optionOwner();
    handler.handlerRef = handlerRef;
    const registration = mockRegisteredOperation(handler);
    try {
      const request = await optionRequest(handler);
      const prepared = await prepareLiveAction({ ...request, intentId: uuid(62) });
      expect(intents.get(prepared.intentId)?.source).toMatchObject({ kind: "agent-page", autoMode: false });
      expect(mocks.request.mock.calls.some(([path]) => path === "/v1/channel/user-questions")).toBe(true);
      expect(handler.execute).not.toHaveBeenCalled();
      await dispatchHumanPanelOperation(owner, credentials, prepared.intentId);
      expect(handler.execute).toHaveBeenCalledTimes(1);
    } finally {
      registration.mockRestore();
    }
  },
);
