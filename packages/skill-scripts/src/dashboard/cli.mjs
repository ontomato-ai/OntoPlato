#!/usr/bin/env node
import {parseArgs} from "node:util";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";
import {dashboardAuthoring,dashboardOperationSchema,dashboardCardRequestSchema} from "@ontomato/contracts/dashboard";
import {dashboardAddChartFileSchema,dashboardAddDatasetSchema,dashboardCreateFromDatasetSchema} from "@ontomato/contracts/dashboard-artifacts";
import {splitChartFileForStorage} from "@ontomato/contracts/chart-data";
import {resolveConnection} from "../shared/connection.mjs";

const {values,positionals}=parseArgs({allowPositionals:true,options:{
  "dashboard-id":{type:"string"},"group-id":{type:"string"},"card-id":{type:"string"},
  "session-id":{type:"string"},"run-id":{type:"string"},"artifact-id":{type:"string"},"dataset-artifact-id":{type:"string"},
  name:{type:"string"},title:{type:"string"},operation:{type:"string"},form:{type:"string"},"chart-file":{type:"string"},
}});
const [command]=positionals;
const skillDir=path.resolve(path.dirname(fileURLToPath(import.meta.url)),"..");
let connectionPromise;
function getConnection(){
  if(!connectionPromise){
    connectionPromise=resolveConnection("workbench",{
      cwd:process.cwd(),
      skillDir,
      defaultLanguage:null,
      requireAuth:false,
    });
  }
  return connectionPromise;
}
async function call(endpoint,body){
  const conn=await getConnection();
  const url=conn.baseUrl+"/api/dashboards"+endpoint;
  const headers={"Content-Type":"application/json",...conn.headers};
  const response=await fetch(url,{method:body===undefined?"GET":"POST",headers,body:body===undefined?undefined:JSON.stringify(body),redirect:"error"});
  const text=await response.text();
  if(!response.ok)throw new Error(`HTTP ${response.status}: ${text}`);
  return JSON.parse(text);
}
function readDashboard(dashboardId){
  return call("/"+encodeURIComponent(dashboardCardRequestSchema.shape.dashboardId.parse(dashboardId)));
}
function dashboardLink(dashboard,card){
  const query=new URLSearchParams({dashboardId:dashboard.id,dashboardName:dashboard.name});
  if(card){
    query.set("cardId",card.id);
    query.set("cardName",card.name);
  }
  return `[Open dashboard](#/dashboards?${query})`;
}
function readFormInput(raw){
  if(!raw)throw new Error("Provide --form <file|@file|json>");
  const trimmed=raw.trim();
  if(trimmed.startsWith("{"))return Promise.resolve(JSON.parse(trimmed));
  return readFile(trimmed.replace(/^@/,""),"utf8").then(text=>JSON.parse(text));
}
async function restyleChart(){
  const {dashboardId,cardId}=dashboardCardRequestSchema.parse({dashboardId:values["dashboard-id"],cardId:values["card-id"]});
  const file=values["chart-file"];
  if(!file)throw new Error("Provide --chart-file <path>");
  const drawing=splitChartFileForStorage(JSON.parse(await readFile(file,"utf8")));
  if(!drawing.ok)throw new Error(JSON.stringify(drawing.issues));
  const {data:dashboard}=await readDashboard(dashboardId);
  const target=dashboard.groups.flatMap(group=>group.charts).find(chart=>chart.id===cardId);
  if(!target)throw new Error(`Chart ${cardId} is not on dashboard ${dashboardId}`);
  // The layout endpoint replaces group membership and merges each card patch with its saved query.
  const keep=({id})=>({id});
  const groups=dashboard.groups.map(group=>({
    id:group.id,title:group.title,
    charts:group.charts.map(chart=>chart.id===cardId
      ?{id:cardId,chartFile:{name:target.chartFile.name,content:drawing.file}}
      :keep(chart)),
    metrics:group.metrics.map(keep),tables:(group.tables??[]).map(keep),
  }));
  const action=dashboardAuthoring["dashboard.layout"];
  const receipt=await call(action.path,action.schema.parse({id:dashboardId,groups}));
  return {...receipt,link:dashboardLink(dashboard,target)};
}
async function run(){
  if(command==="list")return call("");
  if(command==="read")return readDashboard(values["dashboard-id"]);
  if(command==="link"){
    const cardId=dashboardCardRequestSchema.shape.cardId.optional().parse(values["card-id"]);
    const {data:dashboard}=await readDashboard(values["dashboard-id"]);
    let card;
    if(cardId!==undefined){
      card=dashboard.groups.flatMap(group=>[...group.charts,...group.metrics,...(group.tables??[])]).find(item=>item.id===cardId);
      if(!card)throw new Error(`Card ${cardId} is not on dashboard ${dashboard.id}`);
    }
    return {link:dashboardLink(dashboard,card)};
  }
  if(command==="card"||command==="parameters"){
    const body=dashboardCardRequestSchema.parse({dashboardId:values["dashboard-id"],cardId:values["card-id"]});
    return call(command==="card"?"/query-card":"/card-parameter-form",body);
  }
  if(command==="create")return call("/create",{name:values.name});
  if(command==="create-group")return call("/createDimension",{id:values["dashboard-id"],dimensionName:values.name});
  if(command==="restyle-chart")return restyleChart();
  if(command==="add-chart-file"){
    const rawInput=values.form?await readFormInput(values.form):{
      source:{
        sessionId:values["session-id"]??process.env.ONTOMATO_SESSION_ID,
        runId:values["run-id"]??process.env.ONTOMATO_RUN_ID,
        artifactId:values["artifact-id"],
      },
      ...(values.title!==undefined?{title:values.title}:{}),
      target:values["dashboard-id"]||values["group-id"]
        ?{dashboardId:values["dashboard-id"],groupId:values["group-id"]}
        :{name:values.name},
    };
    return call("/add-chart-file",dashboardAddChartFileSchema.parse(rawInput));
  }
  if(command==="add-dataset"){
    const rawInput=values.form?await readFormInput(values.form):{
      sessionId:values["session-id"]??process.env.ONTOMATO_SESSION_ID,
      datasetArtifactId:values["dataset-artifact-id"],
      dashboardId:values["dashboard-id"],
      groupId:values["group-id"],
      ...(values.name!==undefined?{name:values.name}:{}),
    };
    return call("/add-dataset",dashboardAddDatasetSchema.parse(rawInput));
  }
  if(command==="create-from-dataset"){
    const rawInput=values.form?await readFormInput(values.form):{
      sessionId:values["session-id"]??process.env.ONTOMATO_SESSION_ID,
      datasetArtifactId:values["dataset-artifact-id"],
      ...(values.name!==undefined?{name:values.name}:{}),
    };
    return call("/create-from-dataset",dashboardCreateFromDatasetSchema.parse(rawInput));
  }
  if(command!=="save")throw new Error("Use list, read, link, card, parameters, create, create-group, restyle-chart, add-chart-file, add-dataset, create-from-dataset or save. See SKILL.md");
  const operation=dashboardOperationSchema.parse(values.operation);
  const input=await readFormInput(values.form);
  const action=dashboardAuthoring[operation],form=action.schema.parse(input);
  return call(action.path,form);
}
run().then(result=>console.log(JSON.stringify(result,null,2))).catch(error=>{console.error(error.message);process.exitCode=1;});
