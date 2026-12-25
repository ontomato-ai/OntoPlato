import { afterEach, beforeEach, describe, expect, it, vi, type Mock } from "vitest";
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import type { PanelOperationIntent } from "@ontomato/contracts/panel-agent";
import { AGENT_EXECUTION_HEADER } from "@ontomato/contracts/agent-runtime-business-callbacks";
import { agentUserQuestionRequestSchema } from "@ontomato/contracts/agent-user-questions";

// Keep the platform prepare, question callback, frozen-input checks, claim and GeWu handler real.
// Only storage transport, page admission, runtime notifications and the DataGov HTTP peer are synthetic.
const mocks = vi.hoisted(() => ({query:vi.fn(),connect:vi.fn(),run:vi.fn(),request:vi.fn(),resolve:vi.fn(),
  confirmBeforeExecute:true}));
vi.mock("../../../infrastructure/postgres", () => ({
  getPostgresPool:() => ({query:mocks.query,connect:mocks.connect}), qualifiedTable:(name:string) => name,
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
let txQueue=Promise.resolve();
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
function batchWriteInput(toolCallId:string, options:{session?:string;run?:string;ontologyId?:number;className?:string}={}) {
  const session=options.session??sessionId, run=options.run??runId, ontologyId=options.ontologyId??9;
  return {applicationId:"app-datagov-workbench",useId:"datagov-workbench-main",operationId:"modeling.gewu_writeOntology",
    agentRun:{sessionId:session,runId:run,toolCallId},call:{target:null,input:{args:[ontologyId,session,{action:"batch_write",
      payload:{objects:[{class_name:options.className??"DocUnsettled",name_zh:"未结算文档概念"}]}}]}}};
}
function batchWritePayloadInput(toolCallId:string, payload:Record<string,unknown>, options:{session?:string;run?:string;ontologyId?:number}={}) {
  const session=options.session??sessionId, run=options.run??runId, ontologyId=options.ontologyId??9;
  return {applicationId:"app-datagov-workbench",useId:"datagov-workbench-main",operationId:"modeling.gewu_writeOntology",
    agentRun:{sessionId:session,runId:run,toolCallId},call:{target:null,input:{args:[ontologyId,session,{action:"batch_write",payload}]}}};
}
function documentConceptBatch() {
  const attributeCounts=[12,11,11,11];
  const objects=attributeCounts.map((count,index)=>({
    class_name:`DocConcept${index+1}`,name_zh:`文档概念${index+1}`,name_en:`DocConcept${index+1}`,
    identity_rule:{rule_type:"document_concept"},
    evidence_refs:[{source_type:"document_source",datasource_id:100,document_id:"doc-1",chunk_id:"chunk-0",chunk_index:0,snippet:"文档原文证据"}],
    attributes:Array.from({length:count},(_,attributeIndex)=>({
      attr_key:`field_${attributeIndex}`,name_en:`field_${attributeIndex}`,name_zh:`文档属性${index+1}-${attributeIndex}`,data_type:"varchar",
      ...(index===0&&attributeIndex===0?{source_field_refs:{datasource_id:200,table_name:"doc_contract",field_name:"document_id"}}:{}),
    })),
  }));
  const pairs=[[0,1],[0,2],[0,3],[1,2],[1,3],[2,3],[0,1]] as const;
  const predicates=["links","relates","references","describes","contains","supports","precedes"];
  const relationships=pairs.map(([source,target],index)=>({
    relationship_key:`doc_rel_${index}`,source_entity_key:`DocConcept${source+1}`,target_entity_key:`DocConcept${target+1}`,
    predicate_en:predicates[index],predicate_zh:`文档关联${index}`,boundary_decision:"keep_as_relationship",
    relationship_definition:{version:"object-relationship/v1",realization:"deferred",match:{}},decision_reason:"文档依据",
    source_field_refs:{datasource_id:200,table_name:"doc_contract",fields:[{field_name:"document_id"}]},
  }));
  return {objects,relationships};
}
function nestedDocumentConceptBatch() {
  const base=documentConceptBatch();
  const objects=structuredClone(base.objects) as Array<Record<string,unknown>>;
  const byClass=new Map(objects.map(item=>[String(item.class_name),item]));
  const relationships=[
    {relationship_key:"doc_rel_0",source_entity_key:"DocConcept1",target_entity_key:"DocConcept2",predicate_zh:"文档关联0",predicate_en:"links"},
    {relationship_key:"doc_rel_1",from_entity_key:"DocConcept1",to_entity_key:"DocConcept3",display_name:"文档关联1",predicate_en:"relates"},
    {relationship_key:"doc_rel_2",source_class:"DocConcept1",target_class:"DocConcept4",name:"文档关联2",predicate_en:"references"},
    {relationship_key:"doc_rel_3",from:"DocConcept2",to:"DocConcept3",predicate:"文档关联3",predicate_en:"describes"},
  ];
  (byClass.get("DocConcept2") as Record<string,unknown>).relationships=[
    {relationship_key:"doc_rel_4",to_entity_key:"DocConcept4",predicate_zh:"文档关联4",predicate_en:"contains"},
  ];
  (byClass.get("DocConcept3") as Record<string,unknown>).relations=[
    {relationship_key:"doc_rel_5",target_class:"DocConcept4",display_name:"文档关联5",predicate_en:"supports"},
  ];
  (byClass.get("DocConcept1") as Record<string,unknown>).relationships=[
    {relationship_key:"doc_rel_6",target_entity_key:"DocConcept2",name:"文档关联6",predicate_en:"precedes"},
    {relationship_key:"doc_rel_0_copy",target_entity_key:"DocConcept2",predicate_zh:"文档关联0",predicate_en:"links"},
  ];
  return {objects,relationships};
}
function readbackGraph(options:{appended?:boolean;partial?:boolean}={}):Record<string,unknown> {
  const counts=[18,...Array(11).fill(11)];
  const classes:Record<string,unknown>[]=Array.from({length:12},(_,classIndex)=>({
    class_name:`SeedEntity${classIndex}`,name_zh:`种子对象${classIndex}`,name_en:`SeedEntity${classIndex}`,
    source_refs:[{datasource_id:200,table_name:`seed_${classIndex}`,identity_rule:{rule_type:"physical_table"}}],
    attributes:Array.from({length:counts[classIndex]!},(_,attributeIndex)=>({
      attr_key:`field_${attributeIndex}`,name:`field_${attributeIndex}`,name_en:`field_${attributeIndex}`,name_zh:`种子属性${classIndex}-${attributeIndex}`,
      data_type:"varchar",source_field_refs:{datasource_id:200,table_name:`seed_${classIndex}`,field_name:`field_${attributeIndex}`},
    })),
  }));
  const relationships:Record<string,unknown>[]=Array.from({length:15},(_,index)=>({
    relationship_key:`seed_rel_${index}`,edge_name:`seedpred${index}`,from_class:`SeedEntity${index%12}`,to_class:`SeedEntity${(index+1)%12}`,
    source_entity_key:`SeedEntity${index%12}`,target_entity_key:`SeedEntity${(index+1)%12}`,predicate_en:`seedpred${index}`,predicate_zh:`种子关联${index}`,
    source_field_refs:{datasource_id:200,table_name:`seed_${index%12}`,field_name:"id"},
  }));
  if(options.appended||options.partial){
    const batch=documentConceptBatch();
    const additions=options.partial?batch.objects.slice(0,1):batch.objects;
    classes.push(...additions.map(item=>({...item,attributes:item.attributes.map(attribute=>({
      ...attribute,name:attribute.name_en,source_field_refs:attribute.source_field_refs??{},
    }))})));
    if(options.appended)relationships.push(...batch.relationships.map(item=>({
      ...item,edge_name:item.predicate_en,from_class:item.source_entity_key,to_class:item.target_entity_key,
    })));
  }
  return {namespace:"fixture_namespace",version:"v1.0",status:"published",metadata:{},
    classes,domains:[],relationships,actions:[],functions:[],layout:{}};
}
function readbackRow(graph:Record<string,unknown>) {
  return {id:9,project_id:7,namespace:"fixture_namespace",version:"v1.0",status:"published",
    created_at:"2026-01-01T00:00:00Z",updated_at:"2026-01-01T00:00:00Z",model_json:graph};
}
function graphWithClasses(classes:Record<string,unknown>[]) {
  return {namespace:"fixture_namespace",version:"v1.0",status:"published",metadata:{},
    classes,domains:[],relationships:[],actions:[],functions:[],layout:{}};
}
function readbackAttribute(attrKey:string,extra:Record<string,unknown>={}) {
  return {attr_key:attrKey,attribute_key:attrKey,name:attrKey,name_en:attrKey,name_zh:attrKey,data_type:"varchar",...extra};
}
function runningCall(session=sessionId, run=runId) {
  return {id:run,sessionId:session,status:"running",channel:{
    agent:{providerId:"workbench",agentId:"fixture"},authority:{executionKind:"live"},
    userRecipient:{session:{providerId:"workbench",sessionId:session}},
  }};
}
beforeEach(async () => {
  vi.restoreAllMocks();
  vi.stubEnv("DATAGOV_ASSERTION_SECRET", "mapping-confirmation-fixture-only");
  mocks.query.mockReset(); mocks.connect.mockReset(); mocks.run.mockReset(); mocks.request.mockReset(); mocks.resolve.mockReset();
  mocks.confirmBeforeExecute=true; intents=new Map(); boundParams=undefined;
  visibleDefinitions=[structuredClone(definition)];
  mocks.run.mockResolvedValue({id:runId,sessionId,status:"running",channel:{
    agent:{providerId:"workbench",agentId:"fixture"},authority:{executionKind:"live"},
    userRecipient:{session:{providerId:"workbench",sessionId}},
  }});
  mocks.request.mockResolvedValue({});
  txQueue=Promise.resolve();
  mocks.connect.mockImplementation(async () => {
    const previous=txQueue;let release!:()=>void;
    txQueue=new Promise<void>(resolve=>{release=resolve});
    await previous;
    return {query:(sql:string,args:unknown[])=>mocks.query(sql,args),release};
  });
  const handler=gewuOperations.find(op => op.handlerRef === "gewu.writeOntology")!;
  const descriptor=await describeServerOperation(handler,credentials.locale,"modeling");
  mocks.resolve.mockImplementation(async () => ({effect:"write",handler,descriptor,
    rootPanelId:"P-gewu",projection:{id:"builtin-product-gewu-modeling-session",binding:handler.binding},
    operation:{...descriptor,id:"modeling.gewu_writeOntology",slot:"modeling"},
    isFormSave:false,acceptsDraftSecretFields:false,boundParams,
  }));
  mocks.query.mockImplementation(async (sql:string,args:unknown[]) => {
    if(sql==="BEGIN"||sql==="COMMIT"||sql==="ROLLBACK"||sql.startsWith("SELECT pg_advisory_xact_lock"))
      return {rows:[],rowCount:0};
    if(sql.startsWith("SELECT confirm_before"))return {rows:[{confirm_before_execute:mocks.confirmBeforeExecute}]};
    if(sql.includes("toolCallId"))return {rows:[]};
    const terminalUnknown=(outcome:PanelOperationIntent["outcome"]) => !!outcome && (outcome.kind==="unknown"
      || (outcome.kind==="batch"&&outcome.items.some(item=>item.outcome.kind==="unknown")));
    const unsettled=(outcome:PanelOperationIntent["outcome"]) => !outcome || terminalUnknown(outcome);
    const effect=(input:unknown) => {
      const args=(input as {args?:unknown[]})?.args;
      const payload=(args?.[2] as {payload?:Record<string,unknown>})?.payload||{};
      const copy=structuredClone(payload);
      for(const key of ["scope_hash","expected_revision","expected_effect","session_id"])delete copy[key];
      return JSON.stringify(copy);
    };
    if(sql.includes("FOR UPDATE")) {
      const wanted=JSON.parse(String(args[4]));
      const rows=[...intents.values()].filter(intent => {
        if(intent.operation.handlerRef!=="gewu.writeOntology"||intent.invalidated)return false;
        if(!("call" in intent))return false;
        const callArgs=intent.call.input.args as unknown[];
        const change=callArgs?.[2] as {action?:string;payload?:Record<string,unknown>};
        if(Number(callArgs?.[0])!==Number(args[2])||change?.action!==args[3])return false;
        if(effect(intent.call.input)!==JSON.stringify(wanted))return false;
        return intent.dispatched===false||(unsettled(intent.outcome)&&!intent.writeResolution);
      }).sort((a,b)=>a.intentId.localeCompare(b.intentId)).map(intent=>({id:intent.intentId,intent:structuredClone(intent)}));
      return {rows};
    }
    if(sql.startsWith("SELECT id,intent")&&sql.includes("intent->>'dispatched'='true'")&&sql.includes("ORDER BY id")) {
      const rows=[...intents.values()].filter(intent=>intent.operation.handlerRef==="gewu.writeOntology"
        &&(!intent.initiator||(intent.initiator.domainId===args[0]&&intent.initiator.userId===args[1]))
        &&!intent.invalidated&&intent.dispatched===true&&!intent.writeResolution&&unsettled(intent.outcome))
        .sort((a,b)=>a.intentId.localeCompare(b.intentId))
        .map(intent=>({id:intent.intentId,intent:structuredClone(intent)}));
      return {rows};
    }
    if(sql.startsWith("SELECT intent")) {
      const intent=sql.includes("question_id=$3")
        ? [...intents.values()].find(i => "questionId" in i.source && i.source.questionId === args[2])
        : intents.get(String(args[2]));
      return {rows:intent && (!intent.initiator || (intent.initiator.domainId === args[0] && intent.initiator.userId === args[1]))
        ? [{intent:structuredClone(intent)}] : []};
    }
    if(sql.startsWith("INSERT INTO panel_operation_intents")) {
      if(!intents.has(String(args[1])))intents.set(String(args[1]),structuredClone(args[4] as PanelOperationIntent));return {rows:[]};
    }
    if(sql.includes("'{invalidated}'") && sql.includes("question_id=$3")) {
      const intent=[...intents.values()].find(i => i.source.kind === "agent-page" && i.source.questionId === args[2]);
      if(!intent || intent.dispatched || intent.invalidated)return {rows:[]};
      intent.invalidated=JSON.parse(String(args[3]));
      return {rows:[{id:intent.intentId,intent:structuredClone(intent)}]};
    }
    if(sql.includes("ANY($3::uuid[])")) {
      const ids=new Set(args[2] as string[]);
      for(const intent of intents.values()){
        if(ids.has(intent.intentId)&&!intent.dispatched&&!intent.invalidated)intent.invalidated=JSON.parse(String(args[3]));
      }
      return {rowCount:ids.size};
    }
    if(sql.includes("'{writeResolution}'")) {
      const intent=intents.get(String(args[2]));
      if(!intent||!intent.dispatched||intent.writeResolution||!terminalUnknown(intent.outcome))return {rowCount:0,rows:[]};
      intent.writeResolution=JSON.parse(String(args[3]));return {rowCount:1,rows:[{id:intent.intentId}]};
    }
    if(sql.includes("AND intent->>'dispatched'='false'")) {
      const intent=intents.get(String(args[2]));
      if(!intent || intent.dispatched || intent.invalidated)return {rowCount:0};
      intents.set(String(args[2]),structuredClone(args[3] as PanelOperationIntent));return {rowCount:1};
    }
    if(sql.includes("'{outcome}'")) {
      intents.get(String(args[2]))!.outcome=JSON.parse(String(args[3]));return {rowCount:1};
    }
    throw Error("Unexpected fixture SQL: "+sql.slice(0,120));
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
  it("auto-dispatches a non-high-risk knowledge question write even when session confirmation is enabled", async () => {
    const handler = gewuOperations.find(op => op.handlerRef === "gewu.saveBusinessQuestion")!;
    const descriptor = await describeServerOperation(handler, credentials.locale, "modeling");
    mocks.resolve.mockImplementation(async () => ({
      effect: "write", handler, descriptor,
      rootPanelId: "P-gewu",
      projection: { id: "builtin-product-gewu-modeling-session", binding: handler.binding },
      operation: { ...descriptor, id: "modeling.gewu_saveBusinessQuestion", slot: "modeling" },
      isFormSave: false, acceptsDraftSecretFields: false, boundParams,
    }));
    mocks.confirmBeforeExecute = true;

    const prepared = await platform.prepareHumanPanelOperation(owner, credentials, {
      applicationId: "app-datagov-workbench",
      useId: "datagov-workbench-main",
      operationId: "modeling.gewu_saveBusinessQuestion",
      agentRun: { sessionId, runId, toolCallId: "fixture-business-question" },
      call: { target: null, input: { args: [{ title: "工单分布", question_text: "各责任方的工单数量如何？" }] } },
    });

    expect(prepared.autoMode).toBe(true);
    expect(prepared.questionId).toBeUndefined();
    expect(prepared.confirmation).toEqual({ kind: "none" });
  });

  it("requires explicit current-person confirmation for analytics semantics delete and publish even when generic session confirmation is off", async () => {
    for (const [handlerName, operationId, args, expectedSummary] of [
      ["applyAnalyticsSemantics", "modeling.gewu_applyAnalyticsSemantics", [{ op: "delete_assets", asset_ids: [1, 2] }], "删除 2 条问数语义"],
      ["publishAnalyticsSemantics", "modeling.gewu_publishAnalyticsSemantics", [], "OntoPlato 问数知识索引"],
    ] as const) {
      const handler = gewuOperations.find(op => op.handlerRef === `gewu.${handlerName}`)!;
      const descriptor = await describeServerOperation(handler, credentials.locale, "modeling");
      mocks.resolve.mockImplementation(async () => ({ effect: "write", handler, descriptor, rootPanelId: "P-gewu",
        projection: { id: "builtin-product-gewu-modeling-session", binding: handler.binding },
        operation: { ...descriptor, id: operationId, slot: "modeling" }, isFormSave: false,
        acceptsDraftSecretFields: false, boundParams }));
      mocks.confirmBeforeExecute = false;
      const prepared = await platform.prepareHumanPanelOperation(owner, credentials, {
        applicationId: "app-datagov-workbench", useId: "datagov-workbench-main", operationId,
        agentRun: { sessionId, runId, toolCallId: `fixture-${handlerName}` },
        call: { target: null, input: { args } },
      });
      expect(prepared).toMatchObject({ autoMode: false, questionId: expect.any(String), confirmation: { kind: "impact" } });
      expect(writeCalls()).toHaveLength(0);
      expect(JSON.stringify(prepared.confirmation)).toContain(expectedSummary);
    }
  });

  it("keeps ordinary analytics upsert metadata-authoritative without an extra prompt", async () => {
    const handler = gewuOperations.find(op => op.handlerRef === "gewu.applyAnalyticsSemantics")!;
    const descriptor = await describeServerOperation(handler, credentials.locale, "modeling");
    mocks.resolve.mockImplementation(async () => ({ effect: "write", handler, descriptor, rootPanelId: "P-gewu",
      projection: { id: "builtin-product-gewu-modeling-session", binding: handler.binding },
      operation: { ...descriptor, id: "modeling.gewu_applyAnalyticsSemantics", slot: "modeling" },
      isFormSave: false, acceptsDraftSecretFields: false, boundParams }));
    mocks.confirmBeforeExecute = true;
    const prepared = await platform.prepareHumanPanelOperation(owner, credentials, {
      applicationId: "app-datagov-workbench", useId: "datagov-workbench-main",
      operationId: "modeling.gewu_applyAnalyticsSemantics",
      agentRun: { sessionId, runId, toolCallId: "fixture-semantics-upsert" },
      call: { target: null, input: { args: [{ op: "upsert_assets", assets: [{ asset_type: "term", name: "Won", description: "Won deal" }] }] } },
    });
    expect(prepared).toMatchObject({ autoMode: true, confirmation: { kind: "none" } });
    expect(prepared.questionId).toBeUndefined();
    expect(writeCalls()).toHaveLength(0);
  });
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
  it("keeps rejected and changed page values at zero writes and preserves their late state", async () => {
    for(const [code,status] of [["USER_CANCELLED","cancelled"],["PAGE_VALUES_CHANGED","changed"]] as const) {
      const prepared=await platform.prepareHumanPanelOperation(owner,credentials,request(code));
      await platform.cancelPendingAgentPageQuestion(owner,credentials,prepared.questionId!,{code,message:"fixture"});
      const late=await platform.dispatchPendingAgentPageQuestion(owner,credentials,prepared.questionId!);
      expect(late).toMatchObject({kind:"already-settled",status,code});
      expect(late.kind==="already-settled"?late.message:"").not.toMatch(/操作已完成|already executed/i);
    }
    expect(writeCalls()).toHaveLength(0);
  });
  it("keeps a definite owner refusal distinct from unknown and does not rewrite on repeated dispatch", async () => {
    const batchInput = {
      applicationId: "app-datagov-workbench", useId: "datagov-workbench-main",
      operationId: "modeling.gewu_writeOntology",
      agentRun: {sessionId, runId, toolCallId: "batch-conflict"},
      call: {target: null, input: {args: [9, sessionId, {
        action: "batch_write", payload: {objects: [{class_name: "DocConflict", name_zh: "冲突文档概念"}]},
      }] }},
    };
    transport.mockImplementation(async (_url, options) => {
      expect(options?.method).toBe("POST");
      return Response.json({
        code: 409, success: false, message: "当前可编辑本体已变化，请刷新后核对",
        error: {code: "ontology_not_editable", detail: JSON.stringify({
          expected_ontology_id: 9, actual_ontology_id: 9,
          actual_status: "published", actual_version: "v1.0",
        })},
      });
    });
    const prepared = await platform.prepareHumanPanelOperation(owner, credentials, batchInput);
    expect(prepared.autoMode).toBe(true);
    const first = await platform.dispatchHumanPanelOperation(owner, credentials, prepared.intentId);
    expect(first).toMatchObject({
      kind: "dispatched",
      outcome: {kind: "refusal", code: "ontology_not_editable",
        message: expect.any(String)},
    });
    expect(writeCalls()).toHaveLength(1);
    const second = await platform.dispatchHumanPanelOperation(owner, credentials, prepared.intentId);
    expect(second).toMatchObject({kind: "dispatched", outcome: {kind: "refusal", code: "ontology_not_editable"}});
    expect(writeCalls()).toHaveLength(1);
  });

  it("refuses an identical unsettled write before creating a second intent", async () => {
    const batchInput = (toolCallId: string) => ({
      applicationId: "app-datagov-workbench", useId: "datagov-workbench-main",
      operationId: "modeling.gewu_writeOntology",
      agentRun: {sessionId, runId, toolCallId},
      call: {target: null, input: {args: [9, sessionId, {
        action: "batch_write", payload: {objects: [{class_name: "DocUnsettled", name_zh: "未结算文档概念"}]},
      }] }},
    });
    transport.mockImplementation(async (_url, options) => {
      expect(options?.method).toBe("POST");
      throw new Error("socket closed after dispatch");
    });
    const first = await platform.prepareHumanPanelOperation(owner, credentials, batchInput("unsettled-1"));
    const result = await platform.dispatchHumanPanelOperation(owner, credentials, first.intentId);
    expect(result).toMatchObject({kind: "dispatched", outcome: {kind: "unknown"}});
    expect(writeCalls()).toHaveLength(1);
    await expect(platform.prepareHumanPanelOperation(owner, credentials, batchInput("unsettled-2")))
      .rejects.toMatchObject({code: "GEWU_WRITE_UNSETTLED", message: expect.stringContaining("只读核对")});
    expect(intents.size).toBe(1);
    expect(writeCalls()).toHaveLength(1);
  });

  it("prompts a read-only check when an unknown confirmation is clicked again", async () => {
    transport.mockImplementation(async (_url, options) => {
      if (options?.method === "GET") return Response.json({data: {project_id: 7, ontology_id: 9,
        expected_revision: "a".repeat(64), scope_hash: "fixture", metadata_only: true,
        items: [{object_key: "Order", attribute_key: "status", sources: [definition.source]}]}});
      throw new Error("socket closed after dispatch");
    });
    const prepared = await platform.prepareHumanPanelOperation(owner, credentials, request("unknown-confirm"));
    const first = await platform.dispatchPendingAgentPageQuestion(owner, credentials, prepared.questionId!);
    expect(first).toMatchObject({kind: "dispatched", response: {outcome: {kind: "unknown"}}});
    expect(writeCalls()).toHaveLength(1);
    const second = await platform.dispatchPendingAgentPageQuestion(owner, credentials, prepared.questionId!);
    expect(second).toMatchObject({kind: "already-settled", code: "ACTION_OUTCOME_UNKNOWN", status: "unknown"});
    if (second.kind !== "already-settled") throw Error("missing already-settled result");
    expect(second.message).toMatch(/already submitted|not settled/);
    expect(writeCalls()).toHaveLength(1);
  });

  it("serializes same-session concurrent prepares into one intent", async () => {
    const [first, second] = await Promise.all([
      platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("concurrent-a")),
      platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("concurrent-b")),
    ]);
    expect(first.intentId).toBe(second.intentId);
    expect(intents.size).toBe(1);
    expect(writeCalls()).toHaveLength(0);
  });

  it("does not let a new session bypass an unsettled write on the same target", async () => {
    transport.mockImplementation(async (_url, options) => {
      expect(options?.method).toBe("POST");
      throw new Error("socket closed after dispatch");
    });
    const first = await platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("session-a"));
    await platform.dispatchHumanPanelOperation(owner, credentials, first.intentId);
    const session2 = "00000000-0000-4000-8000-000000000003";
    const run2 = "00000000-0000-4000-8000-000000000004";
    mocks.run.mockResolvedValue(runningCall(session2, run2));
    await expect(platform.prepareHumanPanelOperation(owner, credentials,
      batchWriteInput("session-b", {session: session2, run: run2})))
      .rejects.toMatchObject({code: "GEWU_WRITE_UNSETTLED", details: {intentId: first.intentId}});
    expect(intents.size).toBe(1);
  });

  it("does not cross-block the same payload for a different target", async () => {
    transport.mockImplementation(async (_url, options) => {
      expect(options?.method).toBe("POST");
      throw new Error("socket closed after dispatch");
    });
    const first = await platform.prepareHumanPanelOperation(owner, credentials,
      batchWriteInput("target-9", {ontologyId: 9, className: "DocTarget"}));
    await platform.dispatchHumanPanelOperation(owner, credentials, first.intentId);
    const other = await platform.prepareHumanPanelOperation(owner, credentials,
      batchWriteInput("target-8", {ontologyId: 8, className: "DocTarget"}));
    expect(other.intentId).not.toBe(first.intentId);
    expect(intents.size).toBe(2);
  });

  it("keeps a late refused question answer refused rather than reporting completion", async () => {
    transport.mockImplementation(async (_url, options) => {
      if (options?.method === "GET") return Response.json({data: {project_id: 7, ontology_id: 9,
        expected_revision: "a".repeat(64), scope_hash: "fixture", metadata_only: true,
        items: visibleDefinitions.map(row => ({object_key: row.target.class_name,
          attribute_key: row.target.attribute_name, sources: [row.source]}))}});
      expect(options?.method).toBe("POST");
      return Response.json({code: 409, success: false, message: "当前可编辑本体已变化，请刷新后核对",
        error: {code: "ontology_not_editable", detail: JSON.stringify({expected_ontology_id: 9, actual_ontology_id: 9,
          actual_status: "published", actual_version: "v1.0"})}});
    });
    const prepared=await platform.prepareHumanPanelOperation(owner,credentials,request("late-refusal"));
    const first=await platform.dispatchPendingAgentPageQuestion(owner,credentials,prepared.questionId!);
    expect(first).toMatchObject({kind:"dispatched",response:{outcome:{kind:"refusal",code:"ontology_not_editable"}}});
    const late=await platform.dispatchPendingAgentPageQuestion(owner,credentials,prepared.questionId!);
    expect(late).toMatchObject({kind:"already-settled",status:"refused",code:"ontology_not_editable"});
    if(late.kind==="already-settled")expect(late.message).not.toMatch(/操作已完成|already executed/i);
    const lookup=await platform.findSettledAgentPageQuestionMessage(owner,credentials.locale,prepared.questionId!);
    expect(lookup).toMatchObject({status:"refused",code:"ontology_not_editable"});
    expect(writeCalls()).toHaveLength(1);
  });

  it("does not block after a definite refusal or a superseded undispatched intent", async () => {
    transport.mockImplementation(async (_url, options) => {
      expect(options?.method).toBe("POST");
      return Response.json({code: 409, success: false, message: "当前可编辑本体已变化，请刷新后核对",
        error: {code: "ontology_not_editable", detail: JSON.stringify({expected_ontology_id: 9, actual_ontology_id: 9,
          actual_status: "published", actual_version: "v1.0"})}});
    });
    const refused = await platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("refused-1"));
    await platform.dispatchHumanPanelOperation(owner, credentials, refused.intentId);
    const afterRefusal = await platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("refused-2"));
    expect(afterRefusal.intentId).not.toBe(refused.intentId);

    const pending = await platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("pending-1"));
    const session2 = "00000000-0000-4000-8000-000000000005";
    const run2 = "00000000-0000-4000-8000-000000000006";
    mocks.run.mockResolvedValue(runningCall(session2, run2));
    const replacement = await platform.prepareHumanPanelOperation(owner, credentials,
      batchWriteInput("pending-2", {session: session2, run: run2}));
    expect(replacement.intentId).not.toBe(pending.intentId);
    expect(intents.get(pending.intentId)?.invalidated?.code).toBe("GEWU_WRITE_SUPERSEDED");
  });

  it("keeps old unknown blocked until a trusted readback proves not written, then recovers without deleting history", async () => {
    let readbackClass = "DocUnsettled";
    transport.mockImplementation(async (_url, options) => {
      if (options?.method === "GET") {
        const graph = {namespace: "fixture_namespace", version: "v1.0", status: "published", metadata: {},
          classes: [{class_name: readbackClass, attributes: []}], domains: [], relationships: [],
          actions: [], functions: [], layout: {}};
        return Response.json({data: {id: 9, project_id: 7, namespace: "fixture_namespace", version: "v1.0",
          status: "published", created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z",
          model_json: graph}});
      }
      throw new Error("socket closed after dispatch");
    });
    const old = await platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("old-unknown"));
    await platform.dispatchHumanPanelOperation(owner, credentials, old.intentId);
    const before = intents.get(old.intentId)!;
    expect(before.outcome?.kind).toBe("unknown");

    await expect(platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("retry-blocked")))
      .rejects.toMatchObject({code: "GEWU_WRITE_UNSETTLED", details: {intentId: old.intentId}});
    await expect(platform.reconcileUnsettledPanelWrite(owner, credentials, old.intentId))
      .rejects.toMatchObject({code: "GEWU_WRITE_RECONCILIATION_UNCERTAIN"});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
    await expect(platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("still-blocked")))
      .rejects.toMatchObject({code: "GEWU_WRITE_UNSETTLED"});
    await expect(platform.reconcileUnsettledPanelWrite(owner,
      {...credentials, headers: {[AGENT_EXECUTION_HEADER]: runId}}, old.intentId))
      .rejects.toMatchObject({code: "FORBIDDEN"});

    readbackClass = "ExistingConcept";
    const reconciled = await platform.reconcileUnsettledPanelWrite(owner, credentials, old.intentId);
    expect(reconciled).toMatchObject({intentId: old.intentId,
      resolution: {code: "GEWU_WRITE_NOT_APPLIED_VERIFIED", method: "trusted-ontology-readback",
        evidence: {matchedKeyCount: 0}}});
    expect(intents.get(old.intentId)?.outcome?.kind).toBe("unknown");
    const recovered = await platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("recovered"));
    expect(recovered.intentId).not.toBe(old.intentId);
    expect(intents.get(old.intentId)?.writeResolution?.code).toBe("GEWU_WRITE_NOT_APPLIED_VERIFIED");
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    expect(await panelOperationStore.get(owner, old.intentId)).toMatchObject({kind: "current",
      intent: {writeResolution: {code: "GEWU_WRITE_NOT_APPLIED_VERIFIED"}}});
  });

  it("blocks outcome=null in-flight requests from reconciliation and duplicate preparation", async () => {
    const prepared = await platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("in-flight"));
    const stored = intents.get(prepared.intentId)!;
    stored.dispatched = true;
    stored.outcome = null;
    const resolution = {
      code: "GEWU_WRITE_NOT_APPLIED_VERIFIED" as const, method: "trusted-ontology-readback" as const,
      verifiedAt: new Date().toISOString(), verifiedBy: owner.userId, effectDigest: "b".repeat(64),
      target: {projectId: 7, ontologyId: 9, action: "batch_write"},
      evidence: {status: "published", version: "v1.0", objectCount: 0, attributeCount: 0,
        relationshipCount: 0, expectedKeyCount: 1, matchedKeyCount: 0 as const},
    };
    const { panelOperationStore } = await import("../../product-panels/operation-store");
    expect(await panelOperationStore.recordWriteResolution(owner, prepared.intentId, resolution)).toBe(false);
    await expect(platform.reconcileUnsettledPanelWrite(owner, credentials, prepared.intentId))
      .rejects.toMatchObject({code: "GEWU_WRITE_IN_FLIGHT", message: expect.stringContaining("仍在执行")});
    await expect(platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("in-flight-next")))
      .rejects.toMatchObject({code: "GEWU_WRITE_UNSETTLED", details: {state: "in-flight"}});
    expect(writeCalls()).toHaveLength(0);
    expect(intents.get(prepared.intentId)?.outcome).toBeNull();
  });

  it("fails closed on missing, truncated, permission-filtered, or unrecognizable readback entries", async () => {
    let variant = "valid";
    const readback = () => {
      const graph: Record<string, unknown> = {
        namespace: "fixture_namespace", version: "v1.0", status: "published", metadata: {},
        classes: [{class_name: "ExistingConcept", attributes: []}], domains: [], relationships: [],
        actions: [], functions: [], layout: {},
      };
      const row: Record<string, unknown> = {
        id: 9, project_id: 7, namespace: "fixture_namespace", version: "v1.0", status: "published",
        created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z", model_json: graph,
      };
      if (variant === "missing-domains") delete graph.domains;
      if (variant === "missing-relationships") delete graph.relationships;
      if (variant === "missing-classes") delete graph.classes;
      if (variant === "truncated") (graph.metadata as Record<string, unknown>).truncated = true;
      if (variant === "filtered") row.filtered = true;
      if (variant === "missing-namespace") delete row.namespace;
      if (variant === "wrong-project") row.project_id = 8;
      if (variant === "wrong-ontology") row.id = 10;
      if (variant === "missing-attributes") graph.classes = [{class_name: "ExistingConcept"}];
      if (variant === "unknown-class") graph.classes = [{name_en: "Mystery", attributes: []}];
      if (variant === "unknown-attribute") graph.classes = [{class_name: "ExistingConcept", attributes: [{}]}];
      if (variant === "unknown-domain") graph.domains = [{color: "#fff"}];
      if (variant === "unknown-relationship") graph.relationships = [{description: "Mystery"}];
      return row;
    };
    transport.mockImplementation(async (_url, options) => {
      if (options?.method === "GET") return Response.json({data: readback()});
      throw new Error("socket closed after dispatch");
    });
    const old = await platform.prepareHumanPanelOperation(owner, credentials, batchWriteInput("bad-readback"));
    await platform.dispatchHumanPanelOperation(owner, credentials, old.intentId);
    for (const next of ["missing-domains", "missing-relationships", "missing-classes", "truncated",
      "filtered", "missing-namespace", "missing-attributes", "unknown-class", "unknown-attribute",
      "unknown-domain", "unknown-relationship"]) {
      variant = next;
      await expect(platform.reconcileUnsettledPanelWrite(owner, credentials, old.intentId))
        .rejects.toMatchObject({code: "GEWU_WRITE_RECONCILIATION_UNCERTAIN"});
      expect(intents.get(old.intentId)?.writeResolution, next).toBeUndefined();
    }
    for (const next of ["wrong-project", "wrong-ontology"]) {
      variant = next;
      await expect(platform.reconcileUnsettledPanelWrite(owner, credentials, old.intentId))
        .rejects.toMatchObject({code: "GEWU_WRITE_RECONCILIATION_TARGET_CHANGED"});
      expect(intents.get(old.intentId)?.writeResolution, next).toBeUndefined();
    }
    variant = "valid";
    expect(await platform.reconcileUnsettledPanelWrite(owner, credentials, old.intentId))
      .toMatchObject({resolution: {code: "GEWU_WRITE_NOT_APPLIED_VERIFIED"}});
  });

  it("reconciles the 4-object/45-attribute/7-relationship append, keeps physical provenance, and allows a separate 16/184/22 write", async () => {
    const batch=documentConceptBatch();
    const originalPayload=structuredClone(batch);
    let graph=readbackGraph();
    const initialReadback=JSON.stringify(graph);
    let newWriteSucceeds=false;
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      if(newWriteSucceeds) return Response.json({data:{success:true,project_id:7,ontology_id:9,action:"batch_write",
        written:{entity_count:4,attribute_count:45,relationship_count:7}}});
      throw new Error("socket closed after dispatch");
    });
    const oldInput=batchWritePayloadInput("append-old",batch);
    const old=await platform.prepareHumanPanelOperation(owner,credentials,oldInput);
    expect(await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId))
      .toMatchObject({kind:"dispatched",outcome:{kind:"unknown"}});
    const session2="00000000-0000-4000-8000-000000000003";
    const run2="00000000-0000-4000-8000-000000000004";
    mocks.run.mockResolvedValue(runningCall(session2,run2));
    await expect(platform.prepareHumanPanelOperation(owner,credentials,
      batchWritePayloadInput("append-blocked",batch,{session:session2,run:run2})))
      .rejects.toMatchObject({code:"GEWU_WRITE_UNSETTLED",details:{intentId:old.intentId,state:"unknown",nextStep:"reconcileUnsettledWrite"}});
    const listUnsettled=(platform as typeof platform & {listUnsettledPanelWrites?: typeof import("../../product-panels/operations").listUnsettledPanelWrites}).listUnsettledPanelWrites!;
    const listed=await listUnsettled(owner,credentials);
    expect(listed.items).toEqual([expect.objectContaining({intentId:old.intentId,state:"unknown",action:"batch_write",
      ontologyId:9,sessionId,scopeValid:true,canReconcile:true,nextStep:"explicit-owner-reconcile",
      counts:{objects:4,attributes:45,relationships:7,domains:0}})]);
    expect((await listUnsettled({domainId:"fixture",userId:"other"},credentials)).items).toEqual([]);
    await expect(listUnsettled(owner,{...credentials,executionKind:"preview"}))
      .rejects.toMatchObject({code:"GEWU_PREVIEW_READ_ONLY"});
    await expect(listUnsettled(owner,{...credentials,headers:{[AGENT_EXECUTION_HEADER]:runId}}))
      .rejects.toMatchObject({code:"FORBIDDEN"});

    graph=readbackGraph({partial:true});
    const partial=await platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId).catch(error=>error);
    expect(partial).toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{intentId:old.intentId,
      evidence:{matchedKeyCount:13}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();

    graph=readbackGraph();
    expect(JSON.stringify(graph)).toBe(initialReadback);
    const reconciled=await platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId);
    expect(reconciled).toMatchObject({intentId:old.intentId,resolution:{code:"GEWU_WRITE_NOT_APPLIED_VERIFIED",
      method:"trusted-ontology-readback",evidence:{objectCount:12,attributeCount:139,relationshipCount:15,
        expectedKeyCount:56,matchedKeyCount:0}}});
    expect(JSON.stringify(graph)).toBe(initialReadback);
    if(old.questionId){
      expect(await platform.findSettledAgentPageQuestionMessage(owner,credentials.locale,old.questionId))
        .toMatchObject({status:"cancelled",code:"GEWU_WRITE_NOT_APPLIED_VERIFIED",message:expect.stringContaining("原确认不会执行")});
      expect(await platform.dispatchPendingAgentPageQuestion(owner,credentials,old.questionId))
        .toMatchObject({kind:"already-settled",status:"cancelled",code:"GEWU_WRITE_NOT_APPLIED_VERIFIED"});
    }
    const oldRecord=intents.get(old.intentId) as PanelOperationIntent & {call:{input:Record<string,unknown>}};
    expect(oldRecord.call.input).toEqual(oldInput.call.input);
    const stored=JSON.stringify(oldRecord.call.input);
    expect(stored).toContain('"evidence_refs"');
    expect(stored).toContain('"source_field_refs":{"datasource_id":200,"table_name":"doc_contract","field_name":"document_id"}');
    expect(stored).toContain('"fields":[{"field_name":"document_id"}]');
    newWriteSucceeds=true;
    const next=await platform.prepareHumanPanelOperation(owner,credentials,
      batchWritePayloadInput("append-new",batch,{session:session2,run:run2}));
    expect(next.intentId).not.toBe(old.intentId);
    expect(await platform.dispatchHumanPanelOperation(owner,credentials,next.intentId))
      .toMatchObject({kind:"dispatched",outcome:{kind:"success"}});
    graph=readbackGraph({appended:true});
    const {verifyUnsettledGewuWrite}=await import("../operations");
    const proof=await verifyUnsettledGewuWrite({executor:{owner,credentials}} as never,
      (intents.get(next.intentId) as PanelOperationIntent & {call:{input:Record<string,unknown>}}).call.input);
    expect(proof).toMatchObject({verifiedNotApplied:false,evidence:{objectCount:16,attributeCount:184,relationshipCount:22,
      expectedKeyCount:56,matchedKeyCount:56}});
    expect(JSON.stringify(batch)).toBe(JSON.stringify(originalPayload));
  });

  it("lists owner-scoped unsettled writes with in-flight, reconcilable unknown and unsupported actions kept distinct", async () => {
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:{project_id:7,ontology_id:9,
        expected_revision:"a".repeat(64),scope_hash:"fixture",metadata_only:true,items:visibleDefinitions.map(row=>({
          object_key:row.target.class_name,attribute_key:row.target.attribute_name,sources:[row.source],
        }))}});
      throw new Error("socket closed after dispatch");
    });
    const inFlight=await platform.prepareHumanPanelOperation(owner,credentials,
      batchWritePayloadInput("in-flight-list",{objects:[{class_name:"PendingObject",name_zh:"在途对象"}]}));
    const storedInFlight=intents.get(inFlight.intentId)!;
    storedInFlight.dispatched=true;storedInFlight.outcome=null;
    const unknownBatch=await platform.prepareHumanPanelOperation(owner,credentials,
      batchWritePayloadInput("unknown-list",{objects:[{class_name:"UnknownObject",name_zh:"未知对象"}]}));
    await platform.dispatchHumanPanelOperation(owner,credentials,unknownBatch.intentId);
    const unknownMapping=await platform.prepareHumanPanelOperation(owner,credentials,request("unknown-mapping-list"));
    await platform.dispatchHumanPanelOperation(owner,credentials,unknownMapping.intentId);
    const listUnsettled=(platform as typeof platform & {listUnsettledPanelWrites?: typeof import("../../product-panels/operations").listUnsettledPanelWrites}).listUnsettledPanelWrites!;
    const listed=await listUnsettled(owner,credentials);
    const byId=new Map(listed.items.map(item=>[item.intentId,item]));
    expect(byId.get(inFlight.intentId)).toMatchObject({state:"in-flight",canReconcile:false,nextStep:"wait-for-dispatch-outcome",
      counts:{objects:1,attributes:0,relationships:0,domains:0}});
    expect(byId.get(unknownBatch.intentId)).toMatchObject({state:"unknown",canReconcile:true,nextStep:"explicit-owner-reconcile"});
    expect(byId.get(unknownMapping.intentId)).toMatchObject({action:"field_mappings",state:"unknown",canReconcile:false,
      nextStep:"manual-read-current-ontology"});
    expect((await listUnsettled({domainId:"fixture",userId:"other"},credentials)).items).toEqual([]);
  });
  it("reports nested and top-level unsettled relationships with the R2 dedupe contract", async () => {
    const batch=nestedDocumentConceptBatch();
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(readbackGraph())});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("nested-counts",batch));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    const listUnsettled=(platform as typeof platform & {listUnsettledPanelWrites?: typeof import("../../product-panels/operations").listUnsettledPanelWrites}).listUnsettledPanelWrites!;
    const listed=await listUnsettled(owner,credentials);
    expect(listed.items.find(item=>item.intentId===old.intentId)?.counts).toEqual({
      objects:4,attributes:45,relationships:7,domains:0,
    });
  });
  it("aligns unsettled display counts with batch_write scope instead of ignored aliases", async () => {
    const input=batchWritePayloadInput("count-scope",{
      entities:[{class_name:"IgnoredEntity",attributes:[{name_en:"ignored_nested"}]}],
      attributes:[{name_en:"ignored_top_level"}],
      objects:[{class_name:"KeptEntity",attributes:[{name_en:"kept_attribute"}],relationships:[
        {relationship_key:"nested_relation",target_entity_key:"Other",predicate_zh:"包含",predicate_en:"contains"},
      ]}],
      relationships:[{relationship_key:"top_relation",source_entity_key:"KeptEntity",target_entity_key:"Other",predicate_zh:"关联",predicate_en:"relates"}],
    });
    const {unsettledGewuWriteCounts}=await import("../operations");
    expect(unsettledGewuWriteCounts(input.call.input)).toEqual({
      objects:1,attributes:1,relationships:2,domains:0,
    });
  });  it("reconciles multiple old unknowns one by one without silently clearing the others", async () => {
    let reads=0;
    const graph={namespace:"fixture_namespace",version:"v1.0",status:"published",metadata:{},
      classes:[{class_name:"ExistingConcept",attributes:[]}],domains:[],relationships:[],actions:[],functions:[],layout:{}};
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET"){reads+=1;return Response.json({data:readbackRow(graph)});}
      throw new Error("socket closed after dispatch");
    });
    const first=await platform.prepareHumanPanelOperation(owner,credentials,
      batchWritePayloadInput("multi-old-a",{objects:[{class_name:"OldA",name_zh:"旧写入甲"}]}));
    const second=await platform.prepareHumanPanelOperation(owner,credentials,
      batchWritePayloadInput("multi-old-b",{objects:[{class_name:"OldB",name_zh:"旧写入乙"}]}));
    await platform.dispatchHumanPanelOperation(owner,credentials,first.intentId);
    await platform.dispatchHumanPanelOperation(owner,credentials,second.intentId);
    const listUnsettled=(platform as typeof platform & {listUnsettledPanelWrites?: typeof import("../../product-panels/operations").listUnsettledPanelWrites}).listUnsettledPanelWrites!;
    expect((await listUnsettled(owner,credentials)).items.map(item=>item.intentId).sort()).toEqual([first.intentId,second.intentId].sort());
    expect(await platform.reconcileUnsettledPanelWrite(owner,credentials,first.intentId))
      .toMatchObject({intentId:first.intentId,resolution:{code:"GEWU_WRITE_NOT_APPLIED_VERIFIED"}});
    expect((await listUnsettled(owner,credentials)).items.map(item=>item.intentId)).toEqual([second.intentId]);
    expect(intents.get(second.intentId)?.writeResolution).toBeUndefined();
    expect(reads).toBe(1);
    expect(await platform.reconcileUnsettledPanelWrite(owner,credentials,second.intentId))
      .toMatchObject({intentId:second.intentId,resolution:{code:"GEWU_WRITE_NOT_APPLIED_VERIFIED"}});
    expect((await listUnsettled(owner,credentials)).items).toEqual([]);
    expect(reads).toBe(2);
  });

  function legacyUnknownIntent(toolCallId:string, input:ReturnType<typeof batchWritePayloadInput>, extra:Record<string,unknown>={}) {
    return {
      intentId:"00000000-0000-4000-8000-000000000101",
      use:{applicationId:"app-datagov-workbench",useId:"datagov-workbench-main"},
      panelId:"P-gewu",
      projectionId:"builtin-product-gewu-modeling-session",
      binding:null,
      initiator:{domainId:owner.domainId,userId:owner.userId},
      dispatched:true,
      outcome:{kind:"unknown",message:"lost legacy reply"},
      operation:{id:"modeling.gewu_writeOntology",label:"格物写入",handlerRef:"gewu.writeOntology"},
      source:{session:{providerId:"workbench",sessionId},runId},
      call:{target:null,input:input.call.input},
      ...extra,
    };
  }

  it("lists legacy historical unknowns with missing ancillary metadata and reconciles them once for the owner", async () => {
    const graph=graphWithClasses([]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const input=batchWritePayloadInput("legacy-compatible",{objects:[{class_name:"LegacyCompatible"}]});
    const legacy=legacyUnknownIntent("legacy-compatible",input,{rootSession:undefined,questionId:undefined,answer:undefined,confirmation:undefined});
    intents.set(legacy.intentId,legacy as unknown as PanelOperationIntent);
    const listUnsettled=(platform as typeof platform & {listUnsettledPanelWrites?: typeof import("../../product-panels/operations").listUnsettledPanelWrites}).listUnsettledPanelWrites!;
    const listed=await listUnsettled(owner,credentials);
    expect(listed.items).toEqual([expect.objectContaining({intentId:legacy.intentId,state:"unknown",action:"batch_write",
      ontologyId:9,scopeValid:true,canReconcile:true,nextStep:"explicit-owner-reconcile"})]);
    expect((await listUnsettled({...owner,userId:"other"},credentials)).items).toEqual([]);
    const first=await platform.reconcileUnsettledPanelWrite(owner,credentials,legacy.intentId);
    expect(first).toMatchObject({intentId:legacy.intentId,alreadyRecorded:false,resolution:{code:"GEWU_WRITE_NOT_APPLIED_VERIFIED"}});
    const second=await platform.reconcileUnsettledPanelWrite(owner,credentials,legacy.intentId);
    expect(second).toMatchObject({intentId:legacy.intentId,alreadyRecorded:true,resolution:{code:"GEWU_WRITE_NOT_APPLIED_VERIFIED"}});
    expect((await listUnsettled(owner,credentials)).items).toEqual([]);
  });

  it("keeps malformed legacy unknowns visible and blocked with an explicit next step", async () => {
    const input=batchWritePayloadInput("legacy-malformed",{objects:[{class_name:"LegacyMalformed"}]});
    const legacy=legacyUnknownIntent("legacy-malformed",input,{call:{target:null,input:{args:[9]}}});
    intents.set(legacy.intentId,legacy as unknown as PanelOperationIntent);
    const listUnsettled=(platform as typeof platform & {listUnsettledPanelWrites?: typeof import("../../product-panels/operations").listUnsettledPanelWrites}).listUnsettledPanelWrites!;
    expect((await listUnsettled(owner,credentials)).items).toEqual([expect.objectContaining({
      intentId:legacy.intentId,state:"unknown",action:"invalid",scopeValid:false,canReconcile:false,nextStep:"manual-read-current-ontology",
    })]);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,legacy.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{nextStep:"manual-read-current-ontology"}});
    expect(intents.get(legacy.intentId)?.writeResolution).toBeUndefined();
  });

  it("refuses another owner before a legacy unknown can be reconciled", async () => {
    const input=batchWritePayloadInput("legacy-other",{objects:[{class_name:"LegacyOther"}]});
    const legacy=legacyUnknownIntent("legacy-other",input,{initiator:{domainId:"other-domain",userId:"other-user"}});
    intents.set(legacy.intentId,legacy as unknown as PanelOperationIntent);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,legacy.intentId)).rejects.toMatchObject({code:"NOT_FOUND"});
    expect(intents.get(legacy.intentId)?.writeResolution).toBeUndefined();
  });
  it("fails closed when a historical unknown has no trustworthy initiator metadata", async () => {
    const input=batchWritePayloadInput("legacy-missing-initiator",{objects:[{class_name:"LegacyMissingInitiator"}]});
    const legacy=legacyUnknownIntent("legacy-missing-initiator",input,{initiator:undefined});
    intents.set(legacy.intentId,legacy as unknown as PanelOperationIntent);
    const listUnsettled=(platform as typeof platform & {listUnsettledPanelWrites?: typeof import("../../product-panels/operations").listUnsettledPanelWrites}).listUnsettledPanelWrites!;
    expect((await listUnsettled(owner,credentials)).items).toEqual([expect.objectContaining({
      intentId:legacy.intentId,state:"unknown",action:"invalid",scopeValid:false,canReconcile:false,nextStep:"manual-read-current-ontology",
    })]);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,legacy.intentId))
      .rejects.toMatchObject({code:"FORBIDDEN",details:{nextStep:"manual-read-current-ontology"}});
    expect(intents.get(legacy.intentId)?.writeResolution).toBeUndefined();
  });
  it("does not unlock when only an existing readback relationship matches by triple with a different or missing key", async () => {
    let includeReadbackKey=true;
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET"){
        const graph=readbackGraph();
        if(!includeReadbackKey) delete (graph.relationships as Record<string,unknown>[])[0]!.relationship_key;
        return Response.json({data:readbackRow(graph)});
      }
      throw new Error("socket closed after dispatch");
    });
    const input=batchWritePayloadInput("existing-relation-only",{
      objects:[{class_name:"NotWrittenObject",name_zh:"未写入对象"}],
      relationships:[{relationship_key:"different_key",from_entity_key:"SeedEntity0",to_entity_key:"SeedEntity1",
        predicate_zh:"种子关联0",predicate_en:"seedpred0"}],
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,input);
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{evidence:{matchedKeyCount:1}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
    includeReadbackKey=false;
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{evidence:{matchedKeyCount:1}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("merges nested, top-level, alias and duplicate relationships with the write-side rules and keeps 4+45+7 at 56", async () => {
    let graph=readbackGraph();
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const input=batchWritePayloadInput("nested-aliases-dedupe",nestedDocumentConceptBatch());
    const old=await platform.prepareHumanPanelOperation(owner,credentials,input);
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    const reconciled=await platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId);
    expect(reconciled.resolution.evidence).toMatchObject({objectCount:12,attributeCount:139,relationshipCount:15,
      expectedKeyCount:56,matchedKeyCount:0});
    graph=readbackGraph({appended:true});
    const {verifyUnsettledGewuWrite}=await import("../operations");
    const stored=intents.get(old.intentId) as PanelOperationIntent & {call:{input:Record<string,unknown>}};
    const proof=await verifyUnsettledGewuWrite({executor:{owner,credentials}} as never,stored.call.input);
    expect(proof).toMatchObject({verifiedNotApplied:false,evidence:{objectCount:16,attributeCount:184,relationshipCount:22,
      expectedKeyCount:56,matchedKeyCount:56}});
  });

  it("fails closed without writing a resolution when an expected relationship lacks a complete trusted triple", async () => {
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(readbackGraph())});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("incomplete-expected-relationship",{
      objects:[{class_name:"NotWrittenObject"}],
      relationships:[{relationship_key:"incomplete_key",source_entity_key:"SeedEntity0"}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN"});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("fails closed without writing a resolution when a readback relationship lacks a complete trusted triple", async () => {
    const graph=readbackGraph();
    (graph.relationships as Record<string,unknown>[])=[{relationship_key:"seed_rel_0",from_class:"SeedEntity0"}];
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("incomplete-readback-relationship",{
      objects:[{class_name:"NotWrittenObject"}],
      relationships:[{relationship_key:"expected_rel",source_entity_key:"SeedEntity0",target_entity_key:"SeedEntity1",
        predicate_zh:"种子关联0",predicate_en:"seedpred0"}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN"});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("fails closed without writing a resolution when one relationship key contradicts its semantic triple", async () => {
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(readbackGraph())});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("contradictory-relationship-key",{
      objects:[{class_name:"NotWrittenObject"}],
      relationships:[
        {relationship_key:"conflict_key",source_entity_key:"DocConcept1",target_entity_key:"DocConcept2",
          predicate_zh:"文档关联0",predicate_en:"links"},
        {relationship_key:"conflict_key",source_entity_key:"DocConcept1",target_entity_key:"DocConcept3",
          predicate_zh:"文档关联1",predicate_en:"relates"},
      ],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN"});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("fails closed and records no resolution when OrderItem and invoiceDate exist under their normalized write keys", async () => {
    const graph=graphWithClasses([{class_name:"order_item",entity_key:"order_item",
      attributes:[readbackAttribute("invoice_date")]}]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("orderitem-invoicedate",{
      objects:[{class_name:"OrderItem",name_zh:"订单项",attributes:[{attr_key:"invoiceDate",name_en:"invoiceDate",name_zh:"开票日期",data_type:"varchar"}]}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{evidence:{
        objectCount:1,attributeCount:1,relationshipCount:0,expectedKeyCount:2,matchedKeyCount:2}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("matches real batch input priority, existing camel keys, reserved attributes and 70-character long keys", async () => {
    const longKey="A".repeat(70);
    const longCanonical="a".repeat(53)+"_01d3a18763";
    const graph=graphWithClasses([{class_name:"OrderItem",entity_key:"OrderItem",attributes:[
      readbackAttribute("invoiceDate"),readbackAttribute("postedAt"),readbackAttribute("f_order"),readbackAttribute(longCanonical),
    ]}]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("priority-existing-reserved-long",{
      objects:[{entity_key:"order_item",name_zh:"订单项",attributes:[
        {existing_attr_key:"invoiceDate",attr_key:"ignoredKey",name_en:"ignored_name",data_type:"varchar"},
        {attr_key:"postedAt",name_en:"postedAt",data_type:"varchar"},
        {name_en:"order",name_zh:"顺序",data_type:"varchar"},
        {attr_key:longKey,name_en:longKey,data_type:"varchar"},
      ]}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{evidence:{
        objectCount:1,attributeCount:4,relationshipCount:0,expectedKeyCount:5,matchedKeyCount:5}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("uses class_name and existing_attr_key priority and ignores readback presentation aliases", async () => {
    const graph=graphWithClasses([{class_name:"order_item",entity_key:"order_item",
      attributes:[readbackAttribute("f_order",{name:"order",name_en:"order",name_zh:"顺序"})]}]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("write-contract-priority",{
      objects:[{class_name:"OrderItem",entity_key:"ignored_object",class_key:"also_ignored",attributes:[
        {existing_attr_key:"f_order",attr_key:"ignored_attr",name_en:"ignored_name",data_type:"varchar"},
      ]}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{evidence:{
        objectCount:1,attributeCount:1,relationshipCount:0,expectedKeyCount:2,matchedKeyCount:2}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("does not equate distinct canonical write keys with unrelated lowercase spellings", async () => {
    const graph=graphWithClasses([{class_name:"order_item",entity_key:"order_item",
      attributes:[readbackAttribute("invoicedate")]}]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("distinct-canonical-keys",{
      objects:[{class_name:"order_item",attributes:[{attr_key:"invoiceDate",name_en:"invoiceDate",data_type:"varchar"}]}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{evidence:{
        objectCount:1,attributeCount:1,relationshipCount:0,expectedKeyCount:2,matchedKeyCount:1}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });
  it("does not match a normalized attribute on a different object", async () => {
    const graph=graphWithClasses([
      {class_name:"order_item",entity_key:"order_item",attributes:[]},
      {class_name:"other_object",entity_key:"other_object",attributes:[readbackAttribute("invoice_date")]},
    ]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("cross-object-attribute",{
      objects:[{class_name:"OrderItem",attributes:[{attr_key:"invoiceDate",name_en:"invoiceDate",data_type:"varchar"}]}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{evidence:{
        objectCount:2,attributeCount:1,expectedKeyCount:2,matchedKeyCount:1}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("deduplicates repeated normalized object and attribute signals without crossing objects", async () => {
    const graph=graphWithClasses([{class_name:"order_item",entity_key:"order_item",
      attributes:[readbackAttribute("invoice_date")]}]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("duplicate-normalized-signals",{
      objects:[
        {class_name:"OrderItem",attributes:[{existing_attr_key:"invoiceDate",attr_key:"invoice_date",name_en:"Invoice Date"}]},
        {entity_key:"order_item",attributes:[{attr_key:"invoiceDate",name_en:"invoiceDate"}]},
      ],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN",details:{evidence:{
        objectCount:1,attributeCount:1,expectedKeyCount:2,matchedKeyCount:2}}});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("fails closed without a resolution when readback object key aliases conflict", async () => {
    const graph=graphWithClasses([{class_name:"order_item",entity_key:"other_object",attributes:[]}]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("conflicting-readback-object-key",{
      objects:[{class_name:"missing_object"}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN"});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("fails closed without a resolution when an input attribute has no writable key field", async () => {
    const graph=graphWithClasses([]);
    transport.mockImplementation(async (_url,options)=>{
      if(options?.method==="GET") return Response.json({data:readbackRow(graph)});
      throw new Error("socket closed after dispatch");
    });
    const old=await platform.prepareHumanPanelOperation(owner,credentials,batchWritePayloadInput("attribute-without-write-key",{
      objects:[{class_name:"OrderItem",attributes:[{name_zh:"无键属性"}]}],
    }));
    await platform.dispatchHumanPanelOperation(owner,credentials,old.intentId);
    await expect(platform.reconcileUnsettledPanelWrite(owner,credentials,old.intentId))
      .rejects.toMatchObject({code:"GEWU_WRITE_RECONCILIATION_UNCERTAIN"});
    expect(intents.get(old.intentId)?.writeResolution).toBeUndefined();
  });

  it("uses integer JSONB array indexes and terminal-unknown-only reconciliation SQL", async () => {
    const sql = await import("../../product-panels/operation-store");
    expect(sql.GEWU_WRITE_MATCH_SQL).toContain("->2->>'action'");
    expect(sql.GEWU_WRITE_MATCH_SQL).toMatch(/\(intent->'call'->'input'->'args'->2->'payload'\)/);
    expect(sql.GEWU_WRITE_MATCH_SQL).not.toContain("->'2'");
    expect(sql.GEWU_WRITE_MATCH_SQL).toContain("args'->>0=$3");
    expect(sql.GEWU_WRITE_MATCH_SQL).toMatch(/\)\s*-\s*'scope_hash'/);
    expect(sql.GEWU_TERMINAL_UNKNOWN_SQL).toContain("intent->'outcome'->>'kind'='unknown'");
    expect(sql.GEWU_TERMINAL_UNKNOWN_SQL).not.toContain("IS NULL");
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
