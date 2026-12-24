import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import type { PanelOperationIntent } from "@ontomato/contracts/panel-agent";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { agentUserQuestionRequestSchema } from "@ontomato/contracts/agent-user-questions";

// Keep the platform prepare, question callback, frozen-input checks, claim and GeWu handler real.
// Only storage transport, page admission, runtime notifications and the DataGov HTTP peer are synthetic.
const mocks = vi.hoisted(() => ({query:vi.fn(),run:vi.fn(),request:vi.fn(),resolve:vi.fn(),
  confirmBeforeExecute:true}));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool:() => ({query:mocks.query}), qualifiedTable:(name:string) => name,
}));
vi.mock("../../../infrastructure/agent-runtime/client", () => ({
  RuntimeClient:class {run=mocks.run; request=mocks.request;},
}));
vi.mock("../../assistant/execution", () => ({runForOwner:async () => mocks.run()}));
vi.mock("../../assistant/skills", () => ({readAssistantSkillView:async () => ({})}));
vi.mock("../../agent-host/presentation", () => ({publishObjectChanged:vi.fn(),isLivePresentationEligibleRun:() => false}));
vi.mock("../../product-panels/current", () => ({readCurrentPanelRecord:async () => ({id:"P-gewu"})}));
vi.mock("../../product-panels/application-use", () => ({requirePanelUseEntry:async () => ({
  use:{id:"datagov-workbench-main",panelId:"P-gewu",pageKey:"main",path:"/gewu",names:{en:"GeWu"}},
})}));
vi.mock("../../product-panels/direct-operations", async importOriginal => ({
  ...await importOriginal<typeof import("../../product-panels/direct-operations")>(),
  declaredOperation:mocks.resolve, operationForUse:mocks.resolve,
}));
vi.mock("../../data-sync/governance-session", () => ({
  governanceSession:async () => ({projectId:7,accessToken:"synthetic-only"}),
  governanceApiBase:() => "http://fixture.invalid", governanceErrorMessage:() => null,
}));
const platform = await import("../../product-panels/operations");
const { gewuOperations } = await import("../operations");
const { describeServerOperation } = await import("../../product-panels/server-operations");
const owner = {domainId:"fixture",userId:"reader"};
const credentials = {token:"synthetic-only",locale:"en"};
const sessionId = "00000000-0000-4000-8000-000000000001";
const runId = "00000000-0000-4000-8000-000000000002";
let intents:Map<string,PanelOperationIntent>;
let transport:Mock<[url:URL|string, options?:RequestInit], Promise<Response>>;
let boundParams:Record<string,unknown> | undefined;
let visibleDefinitions:typeof definition[];
const writeCalls=() => transport.mock.calls.filter(([,options]) => options?.method === "POST");
const definition = {id:"fixture_mapping",source:{datasource_id:12,table_name:"orders",field_name:"status"},
  target:{class_name:"Order",attribute_name:"status"},semantic_mapping:{mapping_type:"direct"}};
function request(toolCallId="mapping", definitions:typeof definition[]=[definition]) {
  return {applicationId:"app-datagov-workbench",useId:"datagov-workbench-main",operationId:"modeling.gewu_writeOntology",
    agentRun:{sessionId,runId,toolCallId},call:{target:null,input:{args:[9,sessionId,{action:"field_mappings",
      payload:{scope_hash:"fixture",expected_revision:"a".repeat(64),field_mappings:definitions}}]}}};
}
beforeEach(async () => {
  vi.restoreAllMocks();
  vi.stubEnv("DATAGOV_ASSERTION_SECRET", "mapping-confirmation-fixture-only");
  mocks.query.mockReset(); mocks.run.mockReset(); mocks.request.mockReset(); mocks.resolve.mockReset();
  mocks.confirmBeforeExecute=true; intents=new Map(); boundParams=undefined;
  visibleDefinitions=[structuredClone(definition)];
  mocks.run.mockResolvedValue({id:runId,sessionId,status:"running",channel:{
    agent:{providerId:"workbench",agentId:"fixture"},authority:{executionKind:"live"},
    userRecipient:{session:{providerId:"workbench",sessionId}},
  }});
  mocks.request.mockResolvedValue({});
  const handler=gewuOperations.find(op => op.handlerRef === "gewu.writeOntology")!;
  const descriptor=await describeServerOperation(handler,credentials.locale,"modeling");
  mocks.resolve.mockImplementation(async () => ({effect:"write",handler,descriptor,
    rootPanelId:"P-gewu",projection:{id:"builtin-product-gewu-modeling-session",binding:handler.binding},
    operation:{...descriptor,id:"modeling.gewu_writeOntology",slot:"modeling"},
    isFormSave:false,acceptsDraftSecretFields:false,boundParams,
  }));
  mocks.query.mockImplementation(async (sql:string,args:unknown[]) => {
    if(sql.startsWith("SELECT confirm_before"))return {rows:[{confirm_before_execute:mocks.confirmBeforeExecute}]};
    if(sql.includes("toolCallId"))return {rows:[]};
    if(sql.startsWith("SELECT intent")) {
      const intent=sql.includes("question_id=$3")
        ? [...intents.values()].find(i => "questionId" in i.source && i.source.questionId === args[2])
        : intents.get(String(args[2]));
      return {rows:intent && intent.initiator.domainId === args[0] && intent.initiator.userId === args[1]
        ? [{intent:structuredClone(intent)}] : []};
    }
    if(sql.startsWith("INSERT INTO panel_operation_intents")) {
      intents.set(String(args[1]),structuredClone(args[4] as PanelOperationIntent));return {rows:[]};
    }
    if(sql.includes("'{invalidated}'") && sql.includes("question_id=$3")) {
      const intent=[...intents.values()].find(i => i.source.kind === "agent-page" && i.source.questionId === args[2]);
      if(!intent || intent.dispatched || intent.invalidated)return {rows:[]};
      intent.invalidated=JSON.parse(String(args[3]));
      return {rows:[{id:intent.intentId,intent:structuredClone(intent)}]};
    }
    if(sql.includes("AND intent->>'dispatched'='false'")) {
      const intent=intents.get(String(args[2]));
      if(!intent || intent.dispatched || intent.invalidated)return {rowCount:0};
      intents.set(String(args[2]),structuredClone(args[3] as PanelOperationIntent));return {rowCount:1};
    }
    if(sql.includes("'{outcome}'")) {
      intents.get(String(args[2]))!.outcome=JSON.parse(String(args[3]));return {rowCount:1};
    }
    throw Error("Unexpected fixture SQL");
  });
  transport=vi.fn(async (url:URL|string,options?:RequestInit) => {
    expect(new URL(url).hostname).toBe("fixture.invalid");
    if(options?.method === "GET") return Response.json({data:{project_id:7,ontology_id:9,
      expected_revision:"a".repeat(64),scope_hash:"fixture",metadata_only:true,items:visibleDefinitions.map(row => ({
        object_key:row.target.class_name,attribute_key:row.target.attribute_name,sources:[row.source],
      }))}});
    expect(options?.method).toBe("POST");
    return Response.json({data:{success:true,project_id:7,ontology_id:9,action:"field_mappings",saved_mapping_count:1,
      unchanged_mapping_keys:[],verification:{verified:true,requested_mapping_count:1,verified_mapping_keys:[definition.id]},
      deterministic_completion:{compile:{
        generated_count:0,rejected_count:1,rejected_items:[{reason:"UNTRUSTED_COMPILER_TEXT"}]}}}});
  });
  vi.stubGlobal("fetch",transport);
});

afterEach(() => { vi.unstubAllGlobals(); });

describe("native field mapping platform confirmation", () => {
  it("shows all 86 rows in the actual native question and binds conversion parameters without sample values", async () => {
    const definitions=Array.from({length:86},(_,index) => ({
      ...structuredClone(definition),id:"fixture_mapping_" + index,
      source:{...definition.source,field_name:"field_" + index},
      target:{class_name:"Order",attribute_name:"attr_" + index},
      semantic_mapping:{mapping_type:"type_cast",target_type:"integer",default_value:"PRIVATE_SAMPLE_VALUE"},
    }));
    visibleDefinitions=definitions;
    const input=request("complete-86",definitions);
    const prepared=await platform.prepareHumanPanelOperation(owner,credentials,input);
    const intent=intents.get(prepared.intentId)!;
    expect(intent.confirmation.kind).toBe("impact");
    if(intent.confirmation.kind !== "impact") throw Error("missing impact");
    expect(intent.confirmation.impact.total).toBe(86);
    const lines=intent.confirmation.impact.summary.split("\n").filter(line => line.startsWith("{"));
    expect(lines).toHaveLength(86);
    expect(lines.map(line => JSON.parse(line).mapping_id)).toEqual(definitions.map(row => row.id));
    const question=JSON.stringify(mocks.request.mock.calls);
    const published=mocks.request.mock.calls.find(call => call[0] === "/v1/channel/user-questions");
    expect(published).toBeDefined();
    expect(agentUserQuestionRequestSchema.safeParse(published![2]).success).toBe(true);
    for(const row of definitions) {
      expect(question).toContain(row.id);
      expect(question).toContain(row.target.attribute_name);
    }
    expect(question).toContain("parameters_sha256");
    expect(question).toContain("type_cast");
    expect(question).toContain("试算");
    expect(question).not.toContain("PRIVATE_SAMPLE_VALUE");
    expect(writeCalls()).toHaveLength(0);
  });

  it.each([8,85])("requires renewed confirmation when mapping row %i changes after preparation", async index => {
    const definitions=Array.from({length:86},(_,i) => ({
      ...structuredClone(definition),id:"fixture_mapping_" + i,
      source:{...definition.source,field_name:"field_" + i},
      target:{class_name:"Order",attribute_name:"attr_" + i},
    }));
    visibleDefinitions=definitions;
    const input=request("changed-" + index,structuredClone(definitions));
    const prepared=await platform.prepareHumanPanelOperation(owner,credentials,input);
    const intent=intents.get(prepared.intentId)!;
    if(!("call" in intent)) throw Error("missing native call");
    // A tampered persisted call still has the original confirmed effect. Neither a late row nor its parameters may drift.
    const args=intent.call.input.args as [number,string,{payload:{field_mappings:typeof definitions}}];
    Object.assign(args[2].payload.field_mappings[index]!.semantic_mapping,{trim:true});
    await expect(platform.dispatchPendingAgentPageQuestion(owner,credentials,prepared.questionId!)).resolves.toMatchObject({
      kind:"dispatched",response:{outcome:{kind:"refusal",code:"GEWU_MAPPING_CONFIRMATION_CHANGED",
        message:expect.stringContaining("重新诊断")}},
    });
    expect(writeCalls()).toHaveLength(0);
  });

  it("refuses an unproven source before creating any native question", async () => {
    visibleDefinitions=[];
    await expect(platform.prepareHumanPanelOperation(owner,credentials,request())).rejects.toMatchObject({
      code:"GEWU_MAPPING_SCOPE_UNVERIFIED",
    });
    expect(intents.size).toBe(0);
    expect(mocks.request).not.toHaveBeenCalled();
    expect(writeCalls()).toHaveLength(0);
  });

  it.skipIf(!process.env.GEWU_FIXTURE_PYTHON)("saves and compiles 86 additions from native CLI through the trusted human callback", async () => {
    const root = new URL("../../../../../../", import.meta.url);
    const backend = fileURLToPath(new URL("services/data-gov-api/backend/", root));
    const child = spawn(process.env.GEWU_FIXTURE_PYTHON!, ["-B", "-X", "utf8", "tests/test_gewu_native_mappings.py"], {
      cwd: backend, windowsHide: true, stdio: ["pipe", "pipe", "inherit"],
      env: { ...process.env, PYTHONPATH: [backend, process.env.GEWU_FIXTURE_PATH].filter(Boolean)
        .join(process.platform === "win32" ? ";" : ":") },
    });
    const lines = createInterface({ input: child.stdout })[Symbol.asyncIterator]();
    let writes = 0;
    vi.stubGlobal("fetch", async (url: URL, options: RequestInit) => {
      expect(url.hostname).toBe("fixture.invalid");
      if (options.method === "POST") writes++;
      child.stdin.write(JSON.stringify([url.pathname.split("/").at(-1)! + url.search,
        JSON.parse(String(options.body ?? "{}"))]) + "\n");
      const line = await lines.next();
      if (line.done) throw Error("synthetic DataGov stopped");
      return Response.json({data: JSON.parse(line.value)});
    });
    try {
      const { execute } = await import(/* @vite-ignore */ fileURLToPath(
        new URL("skills/zh/ontoplato-gewu-modeling/scripts/modeling.mjs", root)).replaceAll("\\", "/"));
      const { invokeGeWu } = await import("../operations");
      const actor = { owner, credentials };
      const host = { initiator: actor, executor: actor } as Parameters<typeof invokeGeWu>[0];
      const callback = async (url: string, options: RequestInit) => {
        const body = JSON.parse(String(options.body));
        if (url.endsWith("/read")) {
          const name = body.operationId.split("gewu_")[1];
          return Response.json({kind: "json", value: name === "sourceOverview"
            ? {projectId: 7, ontologyId: 9, sources: [{sourceId:12,tables:[{name:"orders"}]}]}
            : await invokeGeWu(host, name, body.call.input)});
        }
        return Response.json(await platform.prepareHumanPanelOperation(owner, credentials, body));
      };
      const env = { ONTOMATO_SESSION_ID: sessionId, ONTOMATO_RUN_ID: runId,
        ONTOMATO_EXECUTION_CALLBACK: "fixture", ONTOMATO_WORKBENCH_URL: `https://fixture.invalid/sessions/${sessionId}/business/workbench` };
      const first = await execute("mapping-diagnose", {limit:100}, env, callback);
      const second = await execute("mapping-diagnose", {offset:100,limit:100,
        expected_revision:first.diagnostic.expected_revision}, env, callback);
      const diagnostic = first.diagnostic;
      expect(diagnostic.totals).toMatchObject({attributes:134,definition_present:34,deterministic_candidates:86});
      const definitions = [...diagnostic.items,...second.diagnostic.items]
        .filter((item: {proposal:unknown}) => item.proposal).map((item: {proposal:unknown}) => item.proposal);
      expect(definitions).toHaveLength(86);
      const result = await execute("write", {ontologyId:9,action:"field_mappings",payload:{
        scope_hash:diagnostic.scope_hash,expected_revision:diagnostic.expected_revision,field_mappings:definitions,
      }}, env, callback);
      expect(result.status).toBe("pending_confirmation");
      expect(writes).toBe(0);
      const intent = [...intents.values()].at(-1)!;
      if (intent.source.kind !== "agent-page") throw Error("expected a trusted question");
      const dispatched = await platform.dispatchPendingAgentPageQuestion(owner, credentials, intent.source.questionId!);
      expect(dispatched).toMatchObject({kind:"dispatched",response:{outcome:{kind:"success"}}});
      expect(writes).toBe(1);
      const after = await execute("mapping-diagnose", {}, env, callback);
      expect(after.diagnostic.totals).toMatchObject({attributes:134,definition_present:120,rule_executable:86});
      expect(after.diagnostic.totals.reason_counts.no_source_reference).toBe(14);
      await platform.dispatchPendingAgentPageQuestion(owner, credentials, intent.source.questionId!);
      expect(writes).toBe(1);
    } finally { child.stdin.end(); }
  }, 60000);
  it("prepares a question and executes exactly once through the human callback", async () => {
    const prepared=await platform.prepareHumanPanelOperation(owner,credentials,request());
    expect(prepared.autoMode).toBe(false);
    expect(prepared.questionId).toEqual(expect.any(String));
    expect(writeCalls()).toHaveLength(0);
    const result=await platform.dispatchPendingAgentPageQuestion(owner,credentials,prepared.questionId!);
    expect(result).toMatchObject({kind:"dispatched",response:{outcome:{kind:"success"}}});
    expect(writeCalls()).toHaveLength(1);
    const stored=intents.get(prepared.intentId)!;
    expect(stored.source).toMatchObject({confirmedBy:owner.userId});
    if(stored.outcome?.kind !== "success") throw Error("missing successful mapping receipt");
    expect(stored.outcome.message).not.toContain("UNTRUSTED_COMPILER_TEXT");
    await platform.dispatchPendingAgentPageQuestion(owner,credentials,prepared.questionId!);
    expect(writeCalls()).toHaveLength(1);
  });
  it("rejects an agent trying to answer its own pending question", async () => {
    const prepared=await platform.prepareHumanPanelOperation(owner,credentials,request());
    await expect(platform.dispatchPendingAgentPageQuestion(owner,{...credentials,
      headers:{[AGENT_EXECUTION_HEADER]:runId}},prepared.questionId!)).rejects.toMatchObject({code:"FORBIDDEN"});
    expect(writeCalls()).toHaveLength(0);
  });
  it("refuses auto mode even when dispatch is attempted outside the CLI", async () => {
    mocks.confirmBeforeExecute=false;
    const prepared=await platform.prepareHumanPanelOperation(owner,credentials,request());
    expect(prepared.autoMode).toBe(true);
    const result=await platform.dispatchHumanPanelOperation(owner,credentials,prepared.intentId);
    expect(result).toMatchObject({kind:"dispatched",outcome:{kind:"refusal",code:"GEWU_MAPPING_CONFIRMATION_REQUIRED"}});
    if(result.kind !== "dispatched" || result.outcome?.kind !== "refusal") throw Error("missing refusal outcome");
    expect(result.outcome.message).toEqual(expect.any(String));
    expect(writeCalls()).toHaveLength(0);
  });
  it("rejects a stored legacy confirmation through the actual store parser", async () => {
    const prepared=await platform.prepareHumanPanelOperation(owner,credentials,request());
    const current=intents.get(prepared.intentId)!;
    if(current.source.kind !== "agent-page" || !("call" in current)) throw Error("missing fixture intent");
    if (!("use" in current)) throw Error("missing registered fixture intent");
    const rootSession={providerId:"workbench",sessionId};
    const legacy={intentId:current.intentId,use:current.use,root:current.root,
      panelId:current.panelId,projectionId:current.projectionId,binding:current.binding,
      initiator:current.initiator,dispatched:false,operation:current.operation,outcome:null,
      source:{session:rootSession,runId},rootSession,executionUserId:null,
      confirmation:"required",questionId:prepared.questionId,answer:null,
      call:{target:null,input:{args:current.call.input.args}}};
    intents.set(prepared.intentId,legacy as unknown as PanelOperationIntent);
    // Legacy rows are addressed by intent id. The question index only admits current agent-page rows.
    const { panelOperationStore }=await import("../../product-panels/operation-store");
    expect(await panelOperationStore.get(owner,prepared.intentId))
      .toMatchObject({kind:"confirmation-expired",code:"PANEL_CONFIRMATION_EXPIRED"});
    await expect(platform.dispatchHumanPanelOperation(owner,credentials,prepared.intentId))
      .rejects.toMatchObject({code:"FORBIDDEN"});
    expect(writeCalls()).toHaveLength(0);
  });
  it("keeps rejected and changed page values at zero writes", async () => {
    for(const code of ["USER_CANCELLED","PAGE_VALUES_CHANGED"]) {
      const prepared=await platform.prepareHumanPanelOperation(owner,credentials,request(code));
      await platform.cancelPendingAgentPageQuestion(owner,credentials,prepared.questionId!,{code,message:"fixture"});
      await platform.dispatchPendingAgentPageQuestion(owner,credentials,prepared.questionId!);
    }
    expect(writeCalls()).toHaveLength(0);
  });
  it("rejects a different identity and changed bound batch before claiming", async () => {
    const prepared=await platform.prepareHumanPanelOperation(owner,credentials,request());
    for (const changed of [{...owner,userId:"other"},{...owner,domainId:"other"}]) {
      expect(await platform.dispatchPendingAgentPageQuestion(changed,credentials,prepared.questionId!))
        .toMatchObject({kind:"not-panel-operation"});
    }
    boundParams={args:[9,sessionId,{action:"field_mappings",payload:{changed:true}}]};
    await expect(platform.dispatchPendingAgentPageQuestion(owner,credentials,prepared.questionId!))
      .rejects.toMatchObject({code:"INTENT_CHANGED"});
    expect(intents.get(prepared.intentId)?.dispatched).toBe(false);
    expect(writeCalls()).toHaveLength(0);
  });
});
