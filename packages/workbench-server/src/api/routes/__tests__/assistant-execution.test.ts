import express from 'express';
import type {Server} from 'node:http';
import type {AddressInfo} from 'node:net';
import {afterAll,afterEach,beforeAll,beforeEach,expect,it,vi} from 'vitest';
const mocks=vi.hoisted(()=>({restore:vi.fn(),run:vi.fn(),ownedRun:vi.fn(),authoring:vi.fn(),adopt:vi.fn(),session:vi.fn(),agent:vi.fn(),runtimeRun:vi.fn(),knowledge:vi.fn()}));
vi.mock('../../../services/episteme/agent-tools',()=>({agentKnowledgeTools:mocks.knowledge}));
vi.mock('../../../services/assistant/store',()=>({
 assistantStore:{session:mocks.session,agent:mocks.agent,turn:vi.fn(async()=>({admitted:true,session_id:other,retrieval_scope_id:run,class_names:[]}))},
}));
vi.mock('../../../services/assistant/authoring',()=>({executeAuthoring:mocks.authoring,adoptAppBuilderDefinition:mocks.adopt}));
vi.mock('../../../services/skills/registry-manager',()=>({skillRegistryManager:{}}));
vi.mock('../../../services/assistant/execution',()=>({credentialsForRun:mocks.restore,runForOwner:mocks.run,ownedRun:mocks.ownedRun}));
vi.mock('../../../infrastructure/agent-runtime/client',()=>({RuntimeClient:class {run=mocks.runtimeRun;}}));
vi.mock('../../../config/environment',()=>({environment:{agentRuntime:()=>({token:'test-callback-secret',callbackUrl:'http://workbench.test',queryServiceToken:'host-service'}),queryBase:()=>'http://ontology.test',queryTimeout:()=>30000,queryKey:()=>''}}));
vi.mock('../../../config/application',()=>({config:{dataQuery:{baseUrl:'http://ontology.test'}}}));
vi.mock('../../../utils/request-identity',async original=>({...await original<typeof import('../../../utils/request-identity')>(),requireDomainId:(req:{domainId:string})=>req.domainId}));
import {assistantExecutionMountPath, assistantExecutionRouter, assistantOwnerCallbackPath} from '../assistant-execution';
import {callbackCredential,requireActiveRuntimeCallback,unwrapCallbackCredential,executionCallbackPurpose} from '../../../services/agent-runtime/callback-credential';
import {checkBackendResponse} from '../../../utils/backend-client';
import {platformSkillRef} from '@ontomato/contracts/agent-runtime-skills';
import * as panels from '../../../services/product-panels/java-panel-reads';
const run='11111111-1111-4111-8111-111111111111',other='22222222-2222-4222-8222-222222222222';
const nativeFetch=globalThis.fetch;
let server:Server,base:string;
beforeAll(async()=>{
 const app=express();
 app.all(assistantExecutionMountPath + assistantOwnerCallbackPath, express.raw({ type: () => true }));
 app.use(express.json());
 app.use(unwrapCallbackCredential);
 app.use((req,_res,next)=>{Object.assign(req,{userId:'U',userName:'Alice',domainId:'domain',token:req.header('tk'),locale:'en'});next();});
 app.use(requireActiveRuntimeCallback);
 app.use('/api/assistant/executions',assistantExecutionRouter);
 app.use((error:Error&{status?:number;code?:string},_req:express.Request,res:express.Response,_next:express.NextFunction)=>{res.status(error.status??500).json({error:error.message,code:error.code});});
 server=app.listen(0,'127.0.0.1');await new Promise<void>(resolve=>server.once('listening',resolve));base=`http://127.0.0.1:${(server.address() as AddressInfo).port}`;
});
afterAll(async()=>{await new Promise<void>((resolve,reject)=>server.close(error=>error?reject(error):resolve()));});
afterEach(()=>{vi.unstubAllGlobals();});
beforeEach(()=>{vi.clearAllMocks();const activeRun={id:run,status:"running",channel:{agent:{agentId:"agent"}}};mocks.runtimeRun.mockResolvedValue({run:activeRun});mocks.run.mockResolvedValue(activeRun);mocks.ownedRun.mockResolvedValue({turn:{id:run,retrieval_scope_id:run},run:activeRun});mocks.restore.mockResolvedValue({run:activeRun,executionUserId:'V',retrievalScopeId:run,credentials:{apiKey:'selected-user-key',locale:'en',headers:{'X-Ontomato-Retrieval-Caller-Id':run}}});});
function credential(path: string) {return callbackCredential({scope:{purpose:"execution",capability:executionCallbackPurpose.parse(path.split("/")[0])},runId:run,token:'initiator-token',apiKey:''}).value;}
async function call(path:string,extra:Record<string,string>={},method='POST',token=credential(path)) {
 return nativeFetch(base+`/api/assistant/executions/${run}/`+path,{method,headers:{'content-type':'application/json','X-Ontomato-Callback-Credential':token,'X-Ontomato-Run-Id':run,...extra},...(method==='GET'||method==='HEAD'?{}:{body:'{}'})});
}
it("decodes the raw skill callback and admits only the active scoped Gewu root", async () => {
 const session={providerId:"workbench",sessionId:other},actor={id:"caller",domainId:"domain"};
 const agent={providerId:"workbench",agentId:"gewu-agent"};
 const channel={agent,actor,userRecipient:{actor,session},root:{session,runId:run},
   authority:{executionKind:"live",classNames:[]},requestedBy:null};
 const active={id:run,status:"running",sessionId:other,channel,
   resolvedSkills:[{skill:platformSkillRef("gewu-ontology-modeling"),digest:"test"}]};
 mocks.runtimeRun.mockResolvedValue({run:active});
 const caller={run:active,executionUserId:null,retrievalScopeId:run,
   credentials:{headers:{"X-Ontomato-Retrieval-Caller-Id":run}}};
 mocks.restore.mockResolvedValue(caller);
 mocks.session.mockResolvedValue({agent_id:agent.agentId,application_id:"gewu"});
 mocks.agent.mockResolvedValue({id:agent.agentId,kind:"gewu-modeling",application_id:"gewu",enabled:true});
 const admit=vi.spyOn(panels,"admitEntryViaJava").mockResolvedValue({
   status:"ready",viewer:{domainId:"domain",userId:"U"},
 } as Awaited<ReturnType<typeof panels.admitEntryViaJava>>);
 const exchange=vi.fn(async(_url:string,_options:RequestInit)=>Response.json({operation:"read_session_draft",data:{revision:1}}));
 vi.stubGlobal("fetch",exchange);
 vi.stubEnv("DATAGOV_API_URL","https://fixture.invalid");
 vi.stubEnv("DATAGOV_ASSERTION_SECRET","fixture-only-operation-signing-test");
 const send=(body:object)=>nativeFetch(base+"/api/assistant/executions/"+run+"/workbench/api/gewu/modeling",{
   method:"POST",headers:{"Content-Type":"application/json","X-Ontomato-Run-Id":run,
   "X-Ontomato-Callback-Credential":credential("workbench")},body:JSON.stringify(body)});
 try {
   const input={operation:"read_session_draft"};
   expect((await send({...input,session_id:other})).status).toBe(400);
   for(const invalid of [{retrievalScopeId:null},{executionUserId:"other"},{run:{...active,resolvedSkills:[]}},
     {run:{...active,channel:{...channel,requestedBy:channel.root}}}]){
     mocks.restore.mockResolvedValueOnce({...caller,...invalid});
     expect((await send(input)).status).toBe(403);
   }
   expect(exchange).not.toHaveBeenCalled();
   const result=await send(input);
   expect(await result.json()).toEqual({operation:"read_session_draft",data:{revision:1}});
   expect(admit.mock.calls[0][1].headers?.["X-Ontomato-Retrieval-Caller-Id"]).toBe(run);
   const {assertion}=JSON.parse(String(exchange.mock.calls[0][1].body));
   expect(JSON.parse(Buffer.from(assertion.split(".")[0],"base64url").toString())).toMatchObject({
     domain:"domain",user:"U",execution:{run_id:run,session_id:other},input});
 } finally {admit.mockRestore();vi.unstubAllEnvs();}
});

it("forwards a knowledge submission as the run's execution user with its conversation source", async () => {
 const upstream=vi.fn(async(_url:string,_init?:Parameters<typeof fetch>[1])=>Response.json({id:"knowledge_1",status:0,created:true}));
 vi.stubGlobal("fetch",upstream);
 mocks.restore.mockResolvedValue({run:{sessionId:other},executionUserId:"V",retrievalScopeId:null,credentials:{token:"execution-token",locale:"en"}});
 const response=await nativeFetch(base+`/api/assistant/executions/${run}/knowledge-submit`,{method:"POST",headers:{"content-type":"application/json","X-Ontomato-Callback-Credential":credential("knowledge-submit"),"X-Ontomato-Run-Id":run},body:JSON.stringify({title:"Title",text:"Text",quote:"原话"})});
 expect(response.status).toBe(200);
 expect(upstream.mock.calls[0]?.[0]).toBe("http://ontology.test/ontology/knowledge-submissions");
 expect(JSON.parse(String(upstream.mock.calls[0]?.[1]?.body))).toEqual({title:"Title",text:"Text",quote:"原话",source:{sessionId:other,runId:run}});
 expect(new Headers(upstream.mock.calls[0]?.[1]?.headers).get("tk")).toBe("execution-token");
});

it("resolves the workspace only for the active App Builder session", async () => {
 const path = "workbench/api/app-builder/workspace";
 mocks.run.mockResolvedValue({status:"running",sessionId:other});
 mocks.session.mockResolvedValue({workspace_id:run,agent_id:"regular-agent"});
 mocks.agent.mockResolvedValue({kind:"regular"});
 expect((await call(path, {}, "GET")).status).toBe(403);
 expect(mocks.agent).toHaveBeenCalledWith("regular-agent",{userId:"U",domainId:"domain"});
 vi.clearAllMocks();
 mocks.run.mockResolvedValue({status:"running",sessionId:other,channel:{authority:{executionKind:"live"}}});
 mocks.session.mockResolvedValue({workspace_id:run,agent_id:"builder"});
 mocks.agent.mockResolvedValue({kind:"app-builder"});
 const response = await call(path, {}, "GET");
 expect(await response.json()).toEqual({workspaceId:run});
 expect(mocks.session).toHaveBeenCalledWith(other,{userId:"U",domainId:"domain"});
 expect(mocks.agent).toHaveBeenCalledWith("builder",{userId:"U",domainId:"domain"});
 // A preview run of an ordinary agent is not an App Builder run.
 mocks.run.mockResolvedValue({status:"running",sessionId:other,channel:{authority:{executionKind:"preview"}}});
 mocks.agent.mockResolvedValue({kind:"regular"});
 expect((await call(path, {}, "GET")).status).toBe(403);
});
it("injects the exact preview execution header from the run authority", async () => {
 const upstream=vi.fn(async(_url: string,_init?:Parameters<typeof fetch>[1])=>Response.json({result:"test"}));
 vi.stubGlobal("fetch",upstream);
 mocks.restore.mockResolvedValue({run:{sessionId:other,channel:{authority:{executionKind:"preview"}}},credentials:{locale:"en"}});
 expect((await call("ontology/action/execute")).status).toBe(200);
 expect(new Headers(upstream.mock.calls[0]?.[1]?.headers).get("X-Ontomato-Execution-Context"))
   .toBe('preview');
});
it("forwards no execution context for a live run", async () => {
 const upstream=vi.fn(async(_url: string,_init?:Parameters<typeof fetch>[1])=>Response.json({result:"test"}));
 vi.stubGlobal("fetch",upstream);
 expect((await call("ontology/action/execute")).status).toBe(200);
 expect(new Headers(upstream.mock.calls[0]?.[1]?.headers).get("X-Ontomato-Execution-Context")).toBeNull();
});
it("ignores a caller-supplied execution context and forwards only the run authority", async () => {
 const upstream = vi.fn(async (_url: string, _request: NonNullable<Parameters<typeof fetch>[1]>) => Response.json({}));
 vi.stubGlobal("fetch", upstream);
 mocks.restore.mockResolvedValue({
   run: { channel: { authority: { executionKind: "preview" } } },
   credentials: { token: "initiator-token", locale: "en" },
 });
 for (const stated of ['preview', '{"kind":"live"}']) {
   upstream.mockClear();
   expect((await call("ontology/action/execute", { "X-Ontomato-Execution-Context": stated })).status).toBe(200);
   expect(new Headers(upstream.mock.calls[0]?.[1]?.headers).get("X-Ontomato-Execution-Context")).toBe('preview');
   upstream.mockClear();
   expect((await call("ontology/dsl/executeV1", { "X-Ontomato-Execution-Context": stated })).status).toBe(200);
   expect(new Headers(upstream.mock.calls[0]?.[1]?.headers).get("X-Ontomato-Execution-Context")).toBe('preview');
 }
});

it("marks every callback request of a preview run", async () => {
 const upstream = vi.fn(async (_url: string, _request?: Parameters<typeof fetch>[1]) => Response.json({ success: true }));
 vi.stubGlobal("fetch", upstream);
 mocks.restore.mockResolvedValue({
   run: { channel: { authority: { executionKind: "preview" } } },
   credentials: { token: "initiator-token", locale: "en" },
 });
 const marked = async (path: string, method = "POST") => {
   upstream.mockClear();
   expect((await call(path, {}, method)).status).toBe(200);
   return new Headers(upstream.mock.calls[0]?.[1]?.headers).get("X-Ontomato-Execution-Context");
 };
 expect(await marked("ontology/action/execute")).toBe('preview');
 expect(await marked("ontology/writeFunctionOperation/insert")).toBe('preview');
 expect(await marked("ontology/writeFunctionOperation/deleteVector")).toBe('preview');
 expect(await marked("ontology/vectorResource/upload")).toBe('preview');
 expect(await marked("ontology/vectorResource/delete")).toBe('preview');
 expect(await marked("ontology/platform/triggers/trigger-1/runs")).toBe('preview');
 // The workbench dispatch carries a prepared operation out as this run, so the Action it executes is refused too.
 expect(await marked("workbench/api/panel-operations/intents/8f5df4a4-e30b-48cb-831a-33b759144f76/dispatch")).toBe('preview');
 // Starting a workflow run, and a conversation with its runs, which then run as the preview.
 expect(await marked("workbench/api/praxis/runs")).toBe('preview');
 expect(await marked("workbench/api/assistant/sessions")).toBe('preview');
 expect(await marked("workbench/api/assistant/sessions/8f5df4a4-e30b-48cb-831a-33b759144f76/runs")).toBe('preview');
 // Platform work carries the same identity; its owners do not treat it as a business-write refusal.
 for (const entry of [
   "workbench/api/assistant/sessions/8f5df4a4-e30b-48cb-831a-33b759144f76/runs/8f5df4a4-e30b-48cb-831a-33b759144f76/cancel",
   "ontology/ontology/ai/sessions/8f5df4a4-e30b-48cb-831a-33b759144f76/runs/8f5df4a4-e30b-48cb-831a-33b759144f76/cancel",
   "workbench/api/observe/autotest/runs", "workbench/api/observe/autotest/runs/run-1/stop", "workbench/api/observe/autotest/case-sets",
 ]) expect(await marked(entry), entry).toBe('preview');
 for (const entry of ["workbench/api/observe/autotest/runs/run-1", "workbench/api/assistant/sessions/8f5df4a4-e30b-48cb-831a-33b759144f76",
   "workbench/api/workspaces/8f5df4a4-e30b-48cb-831a-33b759144f76", "ontology/ontology/ai/sessions/8f5df4a4-e30b-48cb-831a-33b759144f76"])
   expect(await marked(entry, "DELETE"), entry).toBe('preview');
 // Reads, definition writes and platform writes carry it too; their owners judge permission as they do live.
 expect(await marked("ontology/ontology/query/execute-dsl")).toBe('preview');
 expect(await marked("ontology/function/save")).toBe('preview');
 expect(await marked("ontology/action/setStatus")).toBe('preview');
 expect(await marked("ontology/metricView/save")).toBe('preview');
 expect(await marked("ontology/function/delete")).toBe('preview');
 expect(await marked("ontology/platform/triggers")).toBe('preview');
 expect(await marked("ontology/action/trial")).toBe('preview');
 expect(await marked("workbench/api/assistant/agent-definitions")).toBe('preview');
 expect(await marked("workbench/api/product-panels/read")).toBe('preview');
 // Preparing a page operation carries the identity so the operation is recorded as the preview's.
 expect(await marked("workbench/api/panel-operations/intents")).toBe('preview');
});

it('restores the initiator before resolving the executor and forwards only ordinary business authentication',async()=>{
 const upstream=vi.fn(async()=>Response.json({rows:[{count:3}]}));vi.stubGlobal('fetch',upstream);
 const response=await call('ontology/ontology/query/execute-dsl',{'X-Ontomato-Query-Service-Token':'model-forged-service-token'});
 expect(response.status).toBe(200);const body=await response.text();expect(body).not.toContain('selected-user-key');
 expect(mocks.restore).toHaveBeenCalledWith({userId:'U',domainId:'domain'},run,expect.objectContaining({token:'initiator-token'}),undefined,expect.objectContaining({id:run,status:"running"}));
 const [url,request]=upstream.mock.calls[0] as unknown as [string,NonNullable<Parameters<typeof fetch>[1]>];
 expect(url).toBe('http://ontology.test/ontology/query/execute-dsl');
 expect(request.headers).toMatchObject({'X-API-Key':'selected-user-key','X-Ontomato-Run-Id':run,'X-Ontomato-Retrieval-Caller-Id':run});
 expect(request.headers).not.toHaveProperty('X-Ontomato-Query-Service-Token');expect(request.redirect).toBe('manual');
});
it.each([
  "ontology/%2e%2e%2fuser/getCur",
  "ontology/%2e%2e;session/user/getCur",
  "ontology/%252e%252e/user/getCur",
  "ontology/%2foutside.test/key",
  "workbench/api%5c..%5csecret",
])("refuses an unsafe owner path %s before resolving a key", async path => {
 const upstream = vi.fn();
 vi.stubGlobal("fetch", upstream);
 expect((await call(path)).status).toBe(403);
 expect(upstream).not.toHaveBeenCalled();
 expect(mocks.restore).not.toHaveBeenCalled();
});
it('keeps an existing query Grant separate from callback authentication',async()=>{
 const upstream=vi.fn(async()=>Response.json({result:'ok'}));vi.stubGlobal('fetch',upstream);
 expect((await call('ontology/ontology/ai/knowledge-governance/record/runs/'+run+'/actions/read_work_record',{tk:'oq.existing.grant'})).status).toBe(200);
 expect((upstream.mock.calls[0] as unknown as [string,NonNullable<Parameters<typeof fetch>[1]>])[1].headers).toMatchObject({tk:'oq.existing.grant'});
});
it('keeps path, run, active-run lifecycle and HTTP method checks at the callback boundary',async()=>{
 const upstream=vi.fn(async()=>Response.json({ok:true}));vi.stubGlobal('fetch',upstream);
 expect((await call('workbench/api/assistant/agents',{},'PUT')).status).toBe(200);
 expect((await call('workbench/api/assistant/agents',{},'DELETE')).status).toBe(200);
 expect((await call('workbench/api/assistant/agents',{},'OPTIONS')).status).toBe(200);
 expect((await call('workbench/api/assistant/agents',{},'POST','wbc1.invalid')).status).toBe(401);
 expect((await call('workbench/api/assistant/agents',{},'GET',credential('ontology'))).status).toBe(401);
 expect((await call('workbench/api/assistant/agents',{},'GET')).status).toBe(200);
 expect((await call('ontology/ontology/query/overview',{'X-Ontomato-Run-Id':other})).status).toBe(401);
 mocks.runtimeRun.mockResolvedValueOnce({run:{id:run,status:"stopped"}});
 const stopped=await call('ontology/ontology/query/overview',{},'GET');
 expect(stopped.status).toBe(409);
 expect(await stopped.json()).toMatchObject({code:"RUN_CLOSED"});
});

it('does not restore V when reading governance records as U',async()=>{
 mocks.restore.mockRejectedValue(new Error('V is invalid'));
 const upstream=vi.fn(async()=>Response.json({work:'owned by U'}));vi.stubGlobal('fetch',upstream);
 expect((await call('ontology/ontology/ai/knowledge-governance/record/runs/'+run+'/actions/read_work_record',{tk:'oq.existing.grant'})).status).toBe(200);
 expect(mocks.restore).not.toHaveBeenCalled();
});

it('does not accept an upstream path or headers on the fixed retrieval business entrance',async()=>{
 const upstream=vi.fn();vi.stubGlobal('fetch',upstream);
 const response=await nativeFetch(base+`/api/assistant/executions/${run}/retrieval`,{method:'POST',headers:{'content-type':'application/json','X-Ontomato-Callback-Credential':credential("retrieval"),'X-Ontomato-Run-Id':run},body:JSON.stringify({operation:'begin',key:other,input:{question:'Question'},path:'/internal/agent-execution/resolve',headers:{'X-Ontomato-Query-Service-Token':'model'}})});
 expect(response.status).toBe(400);expect(upstream).not.toHaveBeenCalled();expect(mocks.restore).not.toHaveBeenCalled();
});

it.each([
  ["GET", "workbench/api/assistant/agent-definitions"],
  ["GET", `workbench/api/assistant/agent-definitions/${other}`],
  ["POST", "workbench/api/assistant/agent-definitions/form"],
  ["POST", "workbench/api/assistant/agent-definitions/validate"],
  ["GET", "workbench/api/assistant/agent-skills?agentTarget=draft"],
])("uses the initiator's visibility for %s %s", async (method, path) => {
 const upstream = vi.fn(async (_url: string, _request: NonNullable<Parameters<typeof fetch>[1]>) => Response.json({}));
 vi.stubGlobal("fetch", upstream);
 mocks.run.mockResolvedValue({ status: "running", channel: {} });
 expect((await call(path, { tk: "oq.business.grant" }, method)).status).toBe(200);
 expect(upstream.mock.calls[0]?.[1].headers).toMatchObject({ tk: "initiator-token" });
 expect(upstream.mock.calls[0]?.[1].headers).not.toHaveProperty("X-API-Key");
 expect(mocks.run).toHaveBeenCalledWith({ userId: "U", domainId: "domain" }, run, expect.objectContaining({ id: run, status: "running" }));
 expect(mocks.restore).not.toHaveBeenCalled();
});

it.each([
  ["GET", "workbench/api/assistant/agent-skills?agentTarget=draft"],
  ["GET", "workbench/api/platform-ontology/counts"],
  ["GET", "workbench/api/assistant/agents"],
  ["POST", "workbench/api/memories"],
  ["POST", "workbench/api/feedback"],
  ["POST", "workbench/api/panel-operation-intents"],
])("keeps the active-run requirement on %s %s", async (method, path) => {
 const upstream = vi.fn();
 vi.stubGlobal("fetch", upstream);
 mocks.runtimeRun.mockResolvedValueOnce({ run: { id: run, status: "stopped", channel: {} } });
 expect((await call(path, {}, method)).status).toBe(409);
 expect(upstream).not.toHaveBeenCalled();
 expect(mocks.restore).not.toHaveBeenCalled();
});

it("keeps the active-run requirement on governance business grant callbacks", async () => {
 const upstream = vi.fn();
 vi.stubGlobal("fetch", upstream);
 mocks.runtimeRun.mockResolvedValueOnce({
   run: { id: run, status: "stopped", channel: { agent: { agentId: "agent" } } },
 });
 expect((await call("ontology/ontology/ai/knowledge-governance/record/runs/" + run + "/actions/read_knowledge", { tk: "oq.business.grant" })).status).toBe(409);
 expect(upstream).not.toHaveBeenCalled();
 expect(mocks.restore).not.toHaveBeenCalled();
});

it.each([
  ["GET", "workbench/api/mcp/services/names"],
  ["GET", "ontology/model-options"],
  ["GET", "ontology/platform/agent-execution/options?selected=worker"],
  ["POST", "ontology/admin/getMetas"],
  ["POST", "ontology/metricView/queryList"],
  ["POST", "ontology/metricView/queryById"],
  ["POST", "ontology/metricView/form"],
  ["POST", "ontology/function/queryList"],
  ["POST", "ontology/function/queryById"],
  ["POST", "ontology/function/form"],
])("uses the executor for %s %s", async (method, path) => {
 const upstream = vi.fn(async (_url: string, _request: NonNullable<Parameters<typeof fetch>[1]>) => Response.json({}));
 vi.stubGlobal("fetch", upstream);
 expect((await call(path, { tk: "oq.business.grant" }, method)).status).toBe(200);
 expect(upstream.mock.calls[0]?.[1].headers).toMatchObject({"X-API-Key":"selected-user-key"});
 expect(upstream.mock.calls[0]?.[1].headers).not.toHaveProperty("tk");
});

it.each([
  "/api/skills",
  "/api/skills/reporting/references",
  "/api/skills/reporting/files",
  "/api/skills/reporting/file?path=references%2Freadme.md",
])("forwards the declared skill read %s with the initiator credential", async path => {
 const upstream = vi.fn(async (_url: string, _request: NonNullable<Parameters<typeof fetch>[1]>) => Response.json({}));
 vi.stubGlobal("fetch", upstream);
 mocks.run.mockResolvedValue({ status: "running", channel: {} });
 expect((await call("workbench" + path, { tk: "oq.business.grant" }, "GET")).status).toBe(200);
 const [url, request] = upstream.mock.calls[0]!;
 expect(url).toBe("http://workbench.test" + path);
 expect(request).toMatchObject({ method: "GET", headers: { tk: "initiator-token" } });
 expect(request.headers).not.toHaveProperty("X-API-Key");
 expect(mocks.restore).not.toHaveBeenCalled();
});

it.each([
  ["GET", "/api/platform-ontology/schema", undefined],
  ["GET", "/api/platform-ontology/counts", undefined],
  ["GET", "/api/platform-ontology/start", undefined],
  ["POST", "/api/platform-ontology/neighbors", { node: { className: "platform:User", primaryKey: "V" }, relationKinds: ["owns"] }],
  ["POST", "/api/platform-ontology/objects", { type: "platform:User", keyword: "V", page: 1 }],
])("forwards the platform ontology read %s %s with the initiator credential", async (method, path, body) => {
 const upstream = vi.fn(async (_url: string, _request: NonNullable<Parameters<typeof fetch>[1]>) => Response.json({}));
 vi.stubGlobal("fetch", upstream);
 mocks.run.mockResolvedValue({ status: "running", channel: {} });
 const response = await nativeFetch(base+`/api/assistant/executions/${run}/workbench`+path, {
   method, headers: { "content-type": "application/json", "X-Ontomato-Callback-Credential": credential("workbench"), "X-Ontomato-Run-Id": run, tk: "oq.business.grant" },
   body: body === undefined ? undefined : JSON.stringify(body),
 });
 expect(response.status).toBe(200);
 expect(upstream.mock.calls[0]?.[0]).toBe("http://workbench.test" + path);
 expect(upstream.mock.calls[0]?.[1]).toMatchObject({ method, body: body === undefined ? undefined : Buffer.from(JSON.stringify(body)), headers: { tk: "initiator-token" } });
 expect(upstream.mock.calls[0]?.[1].headers).not.toHaveProperty("X-API-Key");
 expect(mocks.run).toHaveBeenCalledWith({ userId: "U", domainId: "domain" }, run, expect.objectContaining({ id: run, status: "running" }));
 expect(mocks.restore).not.toHaveBeenCalled();
});

it("lets Java restore V for governance business Grants without a Node key exchange",async()=>{
 mocks.restore.mockRejectedValue(new Error('V lookup must stay in Java'));
 const upstream=vi.fn(async()=>Response.json({items:[]}));vi.stubGlobal('fetch',upstream);
 expect((await call('ontology/ontology/ai/knowledge-governance/record/runs/'+run+'/actions/read_knowledge',{tk:'oq.business.grant'})).status).toBe(200);
 expect(mocks.restore).not.toHaveBeenCalled();
 expect((upstream.mock.calls[0] as unknown as [string,NonNullable<Parameters<typeof fetch>[1]>])[1].headers).toMatchObject({tk:'oq.business.grant'});
});
it("the platform knowledge page read outside the governance Grant uses V",async()=>{
 const upstream=vi.fn(async()=>Response.json({success:true,data:{}}));vi.stubGlobal('fetch',upstream);
 expect((await call('ontology/admin/getBussinessKnowledge')).status).toBe(200);
 expect((upstream.mock.calls[0] as unknown as [string,NonNullable<Parameters<typeof fetch>[1]>])[1].headers).toMatchObject({'X-API-Key':'selected-user-key'});
});

it.each([
  ["GET", "/platform/triggers"],
  ["GET", `/platform/triggers/${other}`],
  ["POST", "/platform/triggers/applications/agents/form"],
  ["POST", "/ontology/query/metrics/describe"],
  ["POST", "/ontology/query/metrics/execute"],
])("forwards %s %s with the executor credential", async (method, path) => {
  const upstream = vi.fn(async (_url: string, _request?: Parameters<typeof fetch>[1]) => Response.json({}));
  vi.stubGlobal("fetch", upstream);
  const response = await call("ontology" + path, { tk: "oq.existing.grant" }, method);
  expect(response.status).toBe(200);
  expect(mocks.restore).toHaveBeenCalledWith({ userId: "U", domainId: "domain" }, run,
    expect.objectContaining({ token: "initiator-token" }), undefined, expect.objectContaining({ id: run, status: "running" }));
  const [url, request] = upstream.mock.calls[0]!;
  expect(url).toBe("http://ontology.test" + path);
  expect(request).toMatchObject({ method, headers: { "X-API-Key": "selected-user-key" } });
  expect(request?.headers).not.toHaveProperty("tk");
});

it.each([
  ["GET", "workbench/apps-sdk/current/sdk.json", "http://workbench.test/apps-sdk/current/sdk.json"],
  ["GET", "workbench/api/apps-sdk/current", "http://workbench.test/api/apps-sdk/current"],
  ["GET", "workbench/api/app-builder/type-table", "http://workbench.test/api/app-builder/type-table"],
  ["GET", "workbench/api/component-packages/my-pkg", "http://workbench.test/api/component-packages/my-pkg"],
  ["GET", "workbench/api/component-packages/%40scope%2Fpkg", "http://workbench.test/api/component-packages/%40scope%2Fpkg"],
  ["GET", "workbench/api/domain-components", "http://workbench.test/api/domain-components"],
  ["POST", "workbench/api/domain-components", "http://workbench.test/api/domain-components"],
  ["GET", "workbench/api/domain-components/domain-component%3Acard", "http://workbench.test/api/domain-components/domain-component%3Acard"],
  ["PUT", "workbench/api/domain-components/domain-component%3Acard", "http://workbench.test/api/domain-components/domain-component%3Acard"],
  ["GET", "workbench/api/workspaces?page=1", "http://workbench.test/api/workspaces?page=1"],
  ["POST", "workbench/api/workspaces", "http://workbench.test/api/workspaces"],
  ["GET", `workbench/api/workspaces/${other}`, `http://workbench.test/api/workspaces/${other}`],
  ["PATCH", `workbench/api/workspaces/${other}`, `http://workbench.test/api/workspaces/${other}`],
  ["DELETE", `workbench/api/workspaces/${other}`, `http://workbench.test/api/workspaces/${other}`],
  ["GET", `workbench/api/workspaces/${other}/tree`, `http://workbench.test/api/workspaces/${other}/tree`],
  ["GET", `workbench/api/workspaces/${other}/files/content?path=panel.json`, `http://workbench.test/api/workspaces/${other}/files/content?path=panel.json`],
  ["GET", `workbench/api/workspaces/${other}/panel-candidate?ref=working`, `http://workbench.test/api/workspaces/${other}/panel-candidate?ref=working`],
  ["POST", `workbench/api/workspaces/${other}/import`, `http://workbench.test/api/workspaces/${other}/import`],
  ["POST", `workbench/api/workspaces/${other}/publish`, `http://workbench.test/api/workspaces/${other}/publish`],
  ["GET", "workbench/api/product-panels/panel-1", "http://workbench.test/api/product-panels/panel-1"],
  ["PUT", "workbench/api/product-panels/panel-1", "http://workbench.test/api/product-panels/panel-1"],
  ["DELETE", "workbench/api/product-panels/panel-1", "http://workbench.test/api/product-panels/panel-1"],
  ["GET", "workbench/api/product-projections/proj-1", "http://workbench.test/api/product-projections/proj-1"],
  ["PUT", "workbench/api/product-projections/proj-1", "http://workbench.test/api/product-projections/proj-1"],
  ["PUT", "workbench/api/business-definitions/members", "http://workbench.test/api/business-definitions/members"],
  ["PUT", "workbench/api/business-definition-triggers/change", "http://workbench.test/api/business-definition-triggers/change"],
  ["POST", "workbench/api/dashboards/create", "http://workbench.test/api/dashboards/create"],
  ["GET", "ontology/admin/getDatasetDesc", "http://ontology.test/admin/getDatasetDesc"],
  ["GET", "ontology/admin/getAllClassNames", "http://ontology.test/admin/getAllClassNames"],
  ["POST", "ontology/admin/getSchemaByClassName", "http://ontology.test/admin/getSchemaByClassName"],
  ["POST", "ontology/admin/getRelationshipByClassNames", "http://ontology.test/admin/getRelationshipByClassNames"],
  ["POST", "ontology/vectorResource/upload", "http://ontology.test/vectorResource/upload"],
  ["POST", "ontology/vectorResource/delete", "http://ontology.test/vectorResource/delete"],
  ["POST", "ontology/action/setStatus", "http://ontology.test/action/setStatus"],
  ["POST", "ontology/workflow/save", "http://ontology.test/workflow/save"],
  ["POST", "ontology/workflow/activate", "http://ontology.test/workflow/activate"],
  ["POST", "ontology/role/saveOrUpdate", "http://ontology.test/role/saveOrUpdate"],
  ["POST", "ontology/organization/unit/save", "http://ontology.test/organization/unit/save"],
  ["POST", "ontology/post/saveOrUpdate", "http://ontology.test/post/saveOrUpdate"],
  ["GET", "ontology/platform/governance/policy-configuration/management-catalog", "http://ontology.test/platform/governance/policy-configuration/management-catalog"],
  ["POST", "ontology/action/save", "http://ontology.test/action/save"],
  ["POST", "ontology/action/delete", "http://ontology.test/action/delete"],
  ["POST", "ontology/metricView/save", "http://ontology.test/metricView/save"],
  ["POST", "ontology/metricView/delete", "http://ontology.test/metricView/delete"],
  ["POST", "ontology/function/save", "http://ontology.test/function/save"],
  ["POST", "ontology/function/delete", "http://ontology.test/function/delete"],
  ["GET", "ontology/platform/applications?purpose=navigation", "http://ontology.test/platform/applications?purpose=navigation"],
  ["GET", "ontology/platform/applications/catalogue/app-1", "http://ontology.test/platform/applications/catalogue/app-1"],
  ["GET", "ontology/platform/applications/app-1/panel-uses", "http://ontology.test/platform/applications/app-1/panel-uses"],
  ["PUT", "ontology/platform/applications/app-1/panel-uses", "http://ontology.test/platform/applications/app-1/panel-uses"],
  ["PUT", "ontology/platform/applications/app-1/identity", "http://ontology.test/platform/applications/app-1/identity"],
  ["DELETE", "ontology/platform/applications/app-1", "http://ontology.test/platform/applications/app-1"],
  ["GET", "ontology/user/getCur", "http://ontology.test/user/getCur"],
  ["POST", "ontology/platform/governance/members", "http://ontology.test/platform/governance/members"],
  ["POST", "ontology/workflow/grants", "http://ontology.test/workflow/grants"],
])("forwards owner callback %s %s to %s", async (method, path, expectedUrl) => {
  const upstream = vi.fn(async () => method === "DELETE" ? new Response(null, { status: 204 }) : Response.json({ ok: true }));
  vi.stubGlobal("fetch", upstream);
  const response = await call(path, {}, method);
  expect(response.status).toBe(method === "DELETE" ? 204 : 200);
  expect(upstream).toHaveBeenCalledWith(expectedUrl, expect.objectContaining({ method, redirect: "manual" }));
});

it("forwards projection catalog list queries with componentId and objectType filters", async () => {
  const upstream = vi.fn(async (_url: string, _request?: Parameters<typeof fetch>[1]) =>
    Response.json({ items: [], total: 0, nextCursor: null }));
  vi.stubGlobal("fetch", upstream);
  const response = await call(
    "workbench/api/product-projections?componentId=%40ontomato%2Fsdk%3AObjectList&objectType=Student",
    {},
    "GET",
  );
  expect(response.status).toBe(200);
  expect(upstream).toHaveBeenCalledTimes(1);
  expect(upstream.mock.calls[0]?.[0]).toContain(
    "/api/product-projections?componentId=%40ontomato%2Fsdk%3AObjectList&objectType=Student",
  );
});

it("forwards the reuse-panel header", async () => {
  const upstream = vi.fn(async (_url: string, _request?: Parameters<typeof fetch>[1]) => Response.json({ ok: true }));
  vi.stubGlobal("fetch", upstream);
  const response = await call("workbench/api/product-projections/proj-1", {
    "X-Ontomato-Projection-Reuse-Panel": "panel-1",
  }, "PUT");
  expect(response.status).toBe(200);
  expect(upstream.mock.calls[0]?.[1]?.headers).toMatchObject({
    "X-Ontomato-Projection-Reuse-Panel": "panel-1",
  });
});

it("carries a preview into the panel operation dispatch, which executes the Action at its owner", async () => {
  const upstream = vi.fn(async (_url: string, _request?: Parameters<typeof fetch>[1]) => Response.json({ ok: true }));
  vi.stubGlobal("fetch", upstream);
  mocks.restore.mockResolvedValue({
    run: { channel: { authority: { executionKind: "preview" } } },
    credentials: { token: "initiator-token", locale: "en" },
  });
  expect((await call("workbench/api/panel-operations/intents/8f5df4a4-e30b-48cb-831a-33b759144f76/dispatch")).status).toBe(200);
  expect(upstream.mock.calls[0]?.[1]?.headers).toMatchObject({
    "X-Ontomato-Execution-Context": 'preview',
  });
});

it("accepts author parameters only through the registered method and the run's callback", async () => {
 const context={ontology:[],knowledge:[],helpers:{markdown:""}};
 mocks.authoring.mockResolvedValue(context);
 expect((await call("authoring/metric-view/context",{},"GET")).status).toBe(200);
 expect(mocks.authoring).toHaveBeenCalledWith({userId:"U",domainId:"domain"},expect.objectContaining({token:"initiator-token"}),
   run,"metric-view","context",{},undefined,expect.objectContaining({id:run,status:"running"}));
 mocks.authoring.mockClear();
 // Authoring read-test through a callback credential is also rejected once the run stops.
 mocks.runtimeRun.mockResolvedValueOnce({run:{id:run,status:"stopped"}});
 expect((await call(`authoring/metric-view/tests/${other}`,{},"GET")).status).toBe(409);
 expect(mocks.authoring).not.toHaveBeenCalled();
 expect((await call("authoring/metric-view/context",{},"POST")).status).toBeGreaterThanOrEqual(400);
 expect((await call("authoring/action/context",{},"GET","")).status).toBe(403);
 expect(mocks.authoring).not.toHaveBeenCalled();
});

it("returns the data engine's vector readiness refusal to the authoring caller", async () => {
  const error = { code: "VECTOR_NOT_READY", message: "Start or resume vector rebuilding in Model Configuration." };
  mocks.authoring.mockImplementationOnce(() => checkBackendResponse(Response.json({ error }, { status: 409 })));

  const response = await call("authoring/metric-view/context", {}, "GET");
  expect(response.status).toBe(409);
  expect(await response.json()).toMatchObject({ error });
});

it("lets only the current callback submit the App Builder definition for adoption", async () => {
 const url=base+`/api/assistant/executions/${run}/authoring/action/adopt`;
 const definition={function:{code:"program"}};
 const adopted={definition,executionId:other,digest:"a".repeat(64)};
 mocks.adopt.mockResolvedValue(adopted);
 const headers={"content-type":"application/json","X-Ontomato-Callback-Credential":credential("authoring"),"X-Ontomato-Run-Id":run};
 const response=await nativeFetch(url,{method:"POST",headers,body:JSON.stringify({definition})});
 expect(response.status).toBe(200);
 expect(await response.json()).toEqual(adopted);
 expect(mocks.adopt).toHaveBeenCalledWith({userId:"U",domainId:"domain"},expect.objectContaining({token:"initiator-token"}),run,"action",definition,expect.objectContaining({id:run,status:"running"}));
 mocks.adopt.mockClear();
 for (const [auth,body,expected] of [
   [{"content-type":"application/json"},{definition},403],
   [headers,{definition,testPassed:true},400],
 ] as const) {
   expect((await nativeFetch(url,{method:"POST",headers:auth,body:JSON.stringify(body)})).status).toBe(expected);
 }
 expect(mocks.adopt).not.toHaveBeenCalled();
});

it("resolves retrieval_scope_id from the server turn on retrieval and ontology calls instead of trusting caller headers",async()=>{
 const scope="33333333-3333-4333-8333-333333333333";
 const upstream=vi.fn(async (_url: string, _request?: Parameters<typeof fetch>[1])=>Response.json({ok:true}));vi.stubGlobal('fetch',upstream);
 mocks.ownedRun.mockResolvedValue({turn:{id:run,retrieval_scope_id:scope},run:{status:"running",channel:{agent:{agentId:"agent"}}}});
 mocks.restore.mockResolvedValue({run:{},executionUserId:null,retrievalScopeId:scope,credentials:{token:'initiator-token',locale:'en',headers:{'X-Ontomato-Retrieval-Caller-Id':scope}}});

 // Status/close retrieval operations look up the turn's retrieval_scope_id via ownedRun.
 const statusRes=await nativeFetch(base+`/api/assistant/executions/${run}/retrieval`,{method:'POST',headers:{'content-type':'application/json','X-Ontomato-Callback-Credential':credential("retrieval"),'X-Ontomato-Run-Id':run,'X-Ontomato-Retrieval-Caller-Id':other},body:JSON.stringify({operation:'status',retrievalId:other,retrievalRunId:other,key:other})});
 expect(statusRes.status).toBe(200);
 expect(new Headers(upstream.mock.calls[0]![1]?.headers).get('X-Ontomato-Retrieval-Caller-Id')).toBe(scope);

 // Ontology proxy forwards the resolved retrievalScopeId and never caller-supplied IDs.
 const ontoRes=await call('ontology/ontology/query/execute-dsl',{'X-Ontomato-Retrieval-Caller-Id':other});
 expect(ontoRes.status).toBe(200);
 expect(new Headers(upstream.mock.calls[1]![1]?.headers).get('X-Ontomato-Retrieval-Caller-Id')).toBe(scope);

 // When the turn has no retrieval scope (e.g. app-builder), no X-Ontomato-Retrieval-Caller-Id header is sent.
 mocks.restore.mockResolvedValue({run:{},executionUserId:null,retrievalScopeId:null,credentials:{token:'initiator-token',locale:'en'}});
 const appBuilderRes=await call('ontology/ontology/query/overview',{},'GET');
 expect(appBuilderRes.status).toBe(200);
 expect(new Headers(upstream.mock.calls[2]![1]?.headers).has('X-Ontomato-Retrieval-Caller-Id')).toBe(false);
});

it("relays multipart bytes, the query and the owner's response status and headers", async () => {
 const upstream = vi.fn(async (_url: string, _request: NonNullable<Parameters<typeof fetch>[1]>) => new Response("owner response", {
   status: 422, headers: { "Content-Type": "text/plain", "X-Owner-Result": "rejected", "Cache-Control": "no-store" },
 }));
 vi.stubGlobal("fetch", upstream);
 const body = "--fixture\r\nContent-Disposition: form-data; name=\"file\"\r\n\r\ncontents\r\n--fixture--\r\n";
 const contentType = "multipart/form-data; boundary=fixture";
 const response = await nativeFetch(base + `/api/assistant/executions/${run}/ontology/new-owner/import?x=a%2Fb&x=c`, {
   method: "PATCH", body,
   headers: {
     "Content-Type": contentType, "X-Ontomato-Callback-Credential": credential("ontology"), "X-Ontomato-Run-Id": run,
     "X-Ontomato-Agent-Execution": "caller-supplied",
   },
 });
 expect(upstream).toHaveBeenCalledWith("http://ontology.test/new-owner/import?x=a%2Fb&x=c", expect.objectContaining({
   method: "PATCH", body: Buffer.from(body), headers: expect.objectContaining({
     "Content-Type": contentType, "X-API-Key": "selected-user-key", "X-Ontomato-Agent-Execution": run,
   }),
 }));
 expect(response.status).toBe(422);
 expect(response.headers.get("X-Owner-Result")).toBe("rejected");
 expect(response.headers.get("Cache-Control")).toBe("no-store");
 expect(await response.text()).toBe("owner response");
});

it("carries the verified execution marker to the credential owner and returns its refusal", async () => {
 const upstream = vi.fn(async (_url: string, request: NonNullable<Parameters<typeof fetch>[1]>) =>
   new Headers(request.headers).get("X-Ontomato-Agent-Execution") === run
     ? Response.json({ code: "FORBIDDEN" }, { status: 403 })
     : Response.json({ data: "fixture-generated-key" }));
 vi.stubGlobal("fetch", upstream);
 const response = await call("ontology/user/apiKeys/create");
 expect(upstream).toHaveBeenCalledWith("http://ontology.test/user/apiKeys/create", expect.anything());
 expect(response.status).toBe(403);
 expect(await response.json()).toEqual({ code: "FORBIDDEN" });
});

it("discovers knowledge tools using the active run's scoped execution identity", async () => {
 const upstream = vi.fn(async (_url: string, _init?: Parameters<typeof fetch>[1]) => Response.json({ spaceIds: ["space-1"] }));
 vi.stubGlobal("fetch", upstream);
 mocks.knowledge.mockResolvedValue([]);
 const response=await nativeFetch(base+`/api/assistant/executions/${run}/knowledge`,{method:'POST',headers:{'content-type':'application/json',accept:'application/json, text/event-stream','X-Ontomato-Callback-Credential':credential('knowledge'),'X-Ontomato-Run-Id':run},body:JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list',params:{}})});
 expect(response.status).toBe(200);
 expect(await response.text()).toContain('"tools":[]');
 expect(upstream.mock.calls[0]?.[0]).toBe(`http://ontology.test/ontology/retrieval-callers/${run}/knowledge-scope`);
 expect(upstream.mock.calls[0]?.[1]?.method).toBe("GET");
 const scopeHeaders = new Headers(upstream.mock.calls[0]?.[1]?.headers);
 expect(scopeHeaders.get("X-Ontomato-Query-Service-Token")).toBe("host-service");
 expect(scopeHeaders.get("X-Domain-Id")).toBe("domain");
 expect(scopeHeaders.get("X-Ontomato-Retrieval-Caller-Id")).toBe(run);
 expect(mocks.knowledge).toHaveBeenCalledWith({domainId:'domain',userId:'V',credentials:{apiKey:'selected-user-key',locale:'en',headers:{'X-Ontomato-Retrieval-Caller-Id':run}}}, ["space-1"]);
});
it("surfaces an upstream knowledge-scope failure instead of swallowing it", async () => {
 const upstream = vi.fn(async () => new Response("upstream failure", { status: 502 }));
 vi.stubGlobal("fetch", upstream);
 const response = await nativeFetch(base + `/api/assistant/executions/${run}/knowledge`, {
   method: "POST",
   headers: { "content-type": "application/json", accept: "application/json, text/event-stream", "X-Ontomato-Callback-Credential": credential("knowledge"), "X-Ontomato-Run-Id": run },
   body: JSON.stringify({ jsonrpc: "2.0", id: 1, method: "tools/list", params: {} }),
 });
 expect(response.status).toBe(502);
 expect(mocks.knowledge).not.toHaveBeenCalled();
});
it("rejects a completed run before knowledge discovery", async () => {
 mocks.runtimeRun.mockResolvedValue({run:{id:run,status:'stopped'}});
 expect((await call('knowledge')).status).toBe(409);
 expect(mocks.knowledge).not.toHaveBeenCalled();
});

it("forwards workbench Praxis inbox GET and work-item decide POST with body and execution credentials", async () => {
 const upstream = vi.fn(async (_url: string, _init?: Parameters<typeof fetch>[1]) =>
   Response.json({ ok: true }));
 vi.stubGlobal("fetch", upstream);
 const inboxRes = await call("workbench/api/praxis/inbox?assignee=alice", {}, "GET");
 expect(inboxRes.status).toBe(200);
 expect(upstream).toHaveBeenNthCalledWith(
   1,
   "http://workbench.test/api/praxis/inbox?assignee=alice",
   expect.objectContaining({
     method: "GET",
     headers: expect.objectContaining({
       "X-API-Key": "selected-user-key",
       "X-Ontomato-Agent-Execution": run,
     }),
   }),
 );

 const payload = JSON.stringify({ verdict: "approve", decider: "alice", comment: "approved" });
 const decideRes = await nativeFetch(base + `/api/assistant/executions/${run}/workbench/api/praxis/runs/r-1/work-items/wi-1/decide`, {
   method: "POST",
   headers: {
     "Content-Type": "application/json",
     "X-Ontomato-Callback-Credential": credential("workbench"),
     "X-Ontomato-Run-Id": run,
   },
   body: payload,
 });
 expect(decideRes.status).toBe(200);
 expect(upstream).toHaveBeenNthCalledWith(
   2,
   "http://workbench.test/api/praxis/runs/r-1/work-items/wi-1/decide",
   expect.objectContaining({
     method: "POST",
     body: Buffer.from(payload),
     headers: expect.objectContaining({
       "Content-Type": "application/json",
       "X-API-Key": "selected-user-key",
       "X-Ontomato-Agent-Execution": run,
     }),
   }),
 );
});
