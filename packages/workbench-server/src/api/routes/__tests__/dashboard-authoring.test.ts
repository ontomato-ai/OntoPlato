import express from "express";
import {createServer} from "node:http";
import {beforeEach,afterEach,expect,it,vi} from "vitest";
const mocks=vi.hoisted(()=>({rename:vi.fn(),chart:vi.fn(),metric:vi.fn(),group:vi.fn(),layout:vi.fn(),parameters:vi.fn(),createFromDataset:vi.fn(),addDataset:vi.fn(),addChartFile:vi.fn()}));
vi.mock("../../../services/dashboard/mutations",()=>({renameDashboard:mocks.rename,renameDashboardChart:mocks.chart,renameDashboardMetric:mocks.metric,renameDashboardDimension:mocks.group,replaceDashboardLayout:mocks.layout,addDashboardDataset:mocks.addDataset,addDashboardChartFile:mocks.addChartFile,createDashboardDimension:vi.fn(),createEmptyDashboard:vi.fn(),deleteDashboardById:vi.fn(),deleteDashboardChart:vi.fn(),deleteDashboardDimension:vi.fn(),deleteDashboardMetric:vi.fn()}));
vi.mock("../../../services/dashboard/store",()=>({getDashboard:vi.fn(),listDashboards:vi.fn()}));
vi.mock("../../../services/dashboard/create-from-analysis",()=>({createDashboardFromDataset:mocks.createFromDataset}));
vi.mock("../../../services/dashboard/metric-client",()=>({DashboardMetricClient:class{}}));
vi.mock("../../../services/dashboard/metric-data",()=>({queryMetricCard:vi.fn(),metricCardParameterForm:vi.fn(),saveMetricCardParameters:mocks.parameters}));
vi.mock("../../../identity/installed",()=>({workbenchIdentity:()=>({requireDomainId:(identity:{domainId:string})=>identity.domainId})}));
import router from "../dashboards";
let server:ReturnType<typeof createServer>,base:string;
beforeEach(async()=>{
  vi.clearAllMocks();const app=express();app.use(express.json());app.use((req,_res,next)=>{Object.assign(req,{userId:"reader",domainId:"domain",token:"caller"});next();});app.use("/api/dashboards",router);
  server=createServer(app);await new Promise<void>(resolve=>server.listen(0,"127.0.0.1",resolve));base=`http://127.0.0.1:${(server.address() as import("node:net").AddressInfo).port}/api/dashboards`;
});
afterEach(async()=>{await new Promise<void>(resolve=>server.close(()=>resolve()));});
function post(path:string,body:unknown){return fetch(base+path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});}
it("uses the shared rename body at the HTTP boundary before the writer",async()=>{
  const bad=await post("/modify",{id:"board",name:12});expect(bad.status).toBe(400);
  expect(await bad.json()).toMatchObject({code:"INVALID_REQUEST",details:{issues:[expect.objectContaining({path:["name"]})]}});expect(mocks.rename).not.toHaveBeenCalled();
  const good=await post("/modify",{id:"board",name:" New name "});expect(good.status).toBe(200);
  expect(mocks.rename).toHaveBeenCalledWith("reader","domain",{id:"board",name:"New name"});
});
it("keeps the original card, metric, group and parameter save endpoints",async()=>{
  const chart={id:"board",chartId:"card",resultSetName:"Chart"};expect((await post("/modifyResultSetName",chart)).status).toBe(200);expect(mocks.chart).toHaveBeenCalledWith("reader","domain",chart);
  const metric={id:"board",metricId:"number",metricName:"Number"};expect((await post("/modifyMetricName",metric)).status).toBe(200);expect(mocks.metric).toHaveBeenCalledWith("reader","domain",metric);
  const group={id:"board",groupId:"group",dimensionName:"Group"};expect((await post("/modifyDimensionName",group)).status).toBe(200);expect(mocks.group).toHaveBeenCalledWith("reader","domain",group);
  const parameters={dashboardId:"board",cardId:"card",revision:"r",values:{year:"2026"}};expect((await post("/save-card-parameters",parameters)).status).toBe(200);expect(mocks.parameters).toHaveBeenCalledWith({userId:"reader",domainId:"domain"},parameters,expect.anything());
});
it("exposes direct dataset routes and removes legacy planning routes",async()=>{
  const sessionId="11111111-1111-4111-8111-111111111111";
  const datasetArtifactId="22222222-2222-4222-8222-222222222222";
  mocks.createFromDataset.mockResolvedValue({id:"board",name:"Staff",groupId:"g1",cardIds:["t1"],settlementPath:"verified_source_reuse"});
  mocks.addDataset.mockResolvedValue({id:"board",name:"Staff",groupId:"g1",cardIds:["t2"],settlementPath:"candidate_reuse"});
  const created=await post("/create-from-dataset",{sessionId,datasetArtifactId,name:"Staff"});
  expect(created.status).toBe(200);
  expect(await created.json()).toMatchObject({success:true,data:{id:"board",cardIds:["t1"],settlementPath:"verified_source_reuse"}});
  expect(mocks.createFromDataset).toHaveBeenCalledWith("reader","domain",{sessionId,datasetArtifactId,name:"Staff"},expect.objectContaining({token:"caller"}));
  const added=await post("/add-dataset",{dashboardId:"board",groupId:"g1",sessionId,datasetArtifactId});
  expect(added.status).toBe(200);
  expect(await added.json()).toMatchObject({success:true,data:{id:"board",cardIds:["t2"],settlementPath:"candidate_reuse"}});
  expect(mocks.addDataset).toHaveBeenCalledWith("reader","domain",{dashboardId:"board",groupId:"g1",sessionId,datasetArtifactId},expect.objectContaining({token:"caller"}));
  expect((await post("/create-from-analysis",{})).status).toBe(404);
  expect((await post("/add-chart",{})).status).toBe(404);
});
it("enforces the ontoplato-dashboard skill contract on POST /add-chart-file",async()=>{
  const sessionId="11111111-1111-4111-8111-111111111111";
  const runId="22222222-2222-4222-8222-222222222222";
  const artifactId="33333333-3333-4333-8333-333333333333";
  mocks.addChartFile.mockResolvedValue({id:"board",name:"Staff",groupId:"g1",cardIds:["c1"]});

  const bad=await post("/add-chart-file",{source:{sessionId:"not-a-uuid",runId,artifactId},target:{dashboardId:"board",groupId:"g1"}});
  expect(bad.status).toBe(400);
  expect(await bad.json()).toMatchObject({code:"INVALID_REQUEST"});
  expect(mocks.addChartFile).not.toHaveBeenCalled();

  const existing=await post("/add-chart-file",{source:{sessionId,runId,artifactId},title:" Top 5 ",target:{dashboardId:"board",groupId:"g1"}});
  expect(existing.status).toBe(200);
  expect(await existing.json()).toEqual({success:true,data:{id:"board",name:"Staff",groupId:"g1",cardIds:["c1"]}});
  expect(mocks.addChartFile).toHaveBeenCalledWith("reader","domain",{source:{sessionId,runId,artifactId},title:"Top 5",target:{dashboardId:"board",groupId:"g1"}},expect.objectContaining({token:"caller"}));

  const created=await post("/add-chart-file",{source:{sessionId,runId,artifactId},target:{name:"New Board"}});
  expect(created.status).toBe(200);
  expect(mocks.addChartFile).toHaveBeenCalledWith("reader","domain",{source:{sessionId,runId,artifactId},target:{name:"New Board"}},expect.objectContaining({token:"caller"}));
});
it("enforces the ontoplato-dashboard skill contract on POST /add-dataset",async()=>{
  const bad=await post("/add-dataset",{dashboardId:"board",groupId:"g1",sessionId:"bad",datasetArtifactId:"22222222-2222-4222-8222-222222222222"});
  expect(bad.status).toBe(400);
  expect(await bad.json()).toMatchObject({code:"INVALID_REQUEST"});
  expect(mocks.addDataset).not.toHaveBeenCalled();

  const extra=await post("/add-dataset",{dashboardId:"board",groupId:"g1",sessionId:"11111111-1111-4111-8111-111111111111",datasetArtifactId:"22222222-2222-4222-8222-222222222222",unexpected:true});
  expect(extra.status).toBe(400);
  expect(mocks.addDataset).not.toHaveBeenCalled();
});
it("retires the independent analysis endpoint",async()=>{expect((await post("/ai/analyze",{})).status).toBe(404);});
