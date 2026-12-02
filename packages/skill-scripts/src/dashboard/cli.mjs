#!/usr/bin/env node
import {parseArgs} from "node:util";
import {readFile} from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";
import {dashboardAuthoring,dashboardOperationSchema,dashboardCardRequestSchema} from "@ontomato/contracts/dashboard";
import {dashboardAddChartFileSchema,dashboardAddDatasetSchema,dashboardCreateFromDatasetSchema} from "@ontomato/contracts/dashboard-artifacts";
import {resolveConnection} from "../shared/connection.mjs";

const {values,positionals}=parseArgs({allowPositionals:true,options:{
  "dashboard-id":{type:"string"},"group-id":{type:"string"},"card-id":{type:"string"},
  "session-id":{type:"string"},"run-id":{type:"string"},"artifact-id":{type:"string"},"dataset-artifact-id":{type:"string"},
  name:{type:"string"},title:{type:"string"},operation:{type:"string"},form:{type:"string"},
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
function dashboardLink(label,query){
  return `[${label}](#/dashboards?${query})`;
}
function readFormInput(raw){
  if(!raw)throw new Error("Provide --form <file|@file|json>");
  const trimmed=raw.trim();
  if(trimmed.startsWith("{"))return Promise.resolve(JSON.parse(trimmed));
  return readFile(trimmed.replace(/^@/,""),"utf8").then(text=>JSON.parse(text));
}
async function run(){
  if(command==="list")return call("");
  if(command==="read")return readDashboard(values["dashboard-id"]);
  if(command==="link"){
    const cardId=dashboardCardRequestSchema.shape.cardId.optional().parse(values["card-id"]);
    const {data:dashboard}=await readDashboard(values["dashboard-id"]);
    const query=new URLSearchParams({dashboardId:dashboard.id,dashboardName:dashboard.name});
    if(cardId!==undefined){
      const card=dashboard.groups.flatMap(group=>[...group.charts,...group.metrics,...(group.tables??[])]).find(item=>item.id===cardId);
      if(!card)throw new Error(`Card ${cardId} is not on dashboard ${dashboard.id}`);
      query.set("cardId",card.id);
      query.set("cardName",card.name);
    }
    return {link:dashboardLink("Open dashboard",query)};
  }
  if(command==="card"||command==="parameters"){
    const body=dashboardCardRequestSchema.parse({dashboardId:values["dashboard-id"],cardId:values["card-id"]});
    return call(command==="card"?"/query-card":"/card-parameter-form",body);
  }
  if(command==="create")return call("/create",{name:values.name});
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
  if(command!=="save")throw new Error("Use list, read, link, card, parameters, create, add-chart-file, add-dataset, create-from-dataset or save; see SKILL.md");
  const operation=dashboardOperationSchema.parse(values.operation);
  const input=await readFormInput(values.form);
  const action=dashboardAuthoring[operation],form=action.schema.parse(input);
  return call(action.path,form);
}
run().then(result=>console.log(JSON.stringify(result,null,2))).catch(error=>{console.error(error.message);process.exitCode=1;});
