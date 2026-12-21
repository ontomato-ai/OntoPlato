import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from 'node:child_process';
import { Client } from './lib/client.mjs';
const root=path.dirname(fileURLToPath(import.meta.url));
test('sample is repeatable, has valid joins, and reconciles order lines',()=>{
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'manufacturing-test-'));
  try {
    for(const name of ['a','b']) {
      const result=spawnSync('python3',[path.join(root,'generate.py'),'--output',path.join(dir,name)],{encoding:'utf8'});
      assert.equal(result.status,0,result.stderr);
    }
    for(const file of ['data.json','dataset.sql','ontomap.json','expected-results.json'])assert.deepEqual(fs.readFileSync(path.join(dir,'a',file)),fs.readFileSync(path.join(dir,'b',file)));
    const data=JSON.parse(fs.readFileSync(path.join(dir,'a/data.json')));
    const model=JSON.parse(fs.readFileSync(path.join(dir,'a/ontomap.json')));
    for(const [name,rows] of Object.entries(data))assert.equal(new Set(rows.map(x=>x.id)).size,rows.length,`duplicate ${name} identity`);
    for(const rel of Object.values(model.relationshipDefs)){
      const keys=new Set(data[rel.toClass].map(x=>x[rel.toField]));
      for(const row of data[rel.fromClass])assert.ok(keys.has(row[rel.fromField]),`broken ${rel.fromClass} join`);
    }
    const cents=v=>Math.round(Number(v)*100);
    for(const order of data.sales_order){
      const lines=data.order_line.filter(x=>x.order_id===order.id);
      assert.ok(lines.length>0);
      // Reconcile parent and child money instead of asserting generator constants.
      assert.ok(Math.abs(lines.reduce((sum,x)=>sum+cents(x.net_amount),0)-cents(order.amount))<=1);
    }
    assert.ok(data.sales_order.every(x=>x.order_date<='2026-12-06'));
    // A renamed business value must not silently empty a saved metric's filter.
    const metrics=JSON.parse(fs.readFileSync(path.join(root,'assets/metrics.json')));
    const checkObject=node=>{
      if(!node || typeof node!=='object')return;
      if(data[node.class] && node.conditions?.properties){
        const checkCondition=condition=>{
          if(['status','region','severity','alert_type'].includes(condition.field)){
            const values=Array.isArray(condition.value)?condition.value:[condition.value];
            for(const value of values)assert.ok(data[node.class].some(row=>row[condition.field]===value),`Unknown ${node.class}.${condition.field} filter: ${value}`);
          }
          for(const key of ['and','or'])for(const nested of condition[key]??[])checkCondition(nested);
        };
        checkCondition(node.conditions.properties);
      }
      for(const value of Object.values(node))if(value && typeof value==='object'){
        if(Array.isArray(value))value.forEach(checkObject);else checkObject(value);
      }
    };
    for(const metric of Object.values(metrics))for(const file of metric.function.files){
      if(file.path.endsWith('.json'))checkObject(JSON.parse(file.content));
    }

  } finally {fs.rmSync(dir,{recursive:true,force:true});}
});
test('client rejects embedded credentials and does not leak response bodies',async()=>{
  assert.throws(()=>new Client('https://user:secret@example.com'));
  const original=globalThis.fetch;
  globalThis.fetch=async()=>new Response(JSON.stringify({success:false,message:'private-secret'}),{status:200});
  try {await assert.rejects(new Client('https://example.com').api('/read'),e=>!e.message.includes('private-secret'));}
  finally {globalThis.fetch=original;}
});

test('experience pins the registered artifacts to personal boards through the registered pin operation',async()=>{
  const {runExperience}=await import('./lib/experience.mjs');
  const plans=['growth','supply','equipment'];
  const metrics={monthly_regions:'metric-monthly',inventory:'metric-stock',open_work:'metric-work'};
  const artifacts=[{id:'report',path:'outputs/reports/manufacturing/report.md'},{id:'ppt',path:'outputs/reports/manufacturing/report.pptx'},...plans.map(key=>({id:`registered-${key}`,path:`outputs/${key}.chart.json`})),...Object.values(metrics).map(id=>({id:`registered-${id}`,path:`outputs/metrics/random-${id}.dataset.json`}))];
  const boards=[];const pins=[];let lastPin=null;let order=null;
  const client={url:'https://example.com',async request(route,body,method){
    if(route.endsWith('/chain'))return {settled:true};
    if(route==='/api/assistant/sessions/session')return {latestRun:{run:{id:'actual-run'},artifacts}};
    if(route.includes('/artifacts/')){const id=route.split('/').at(-2);return {recipe:{kind:'metric',metricId:id.replace('registered-','')}};}
    if(route==='/api/platform/home/boards'&&method==='PUT'){order=body;return {boards,selectedPanelId:body.selectedPanelId};}
    if(route==='/api/platform/home/boards')return {boards,selectedPanelId:null};
    if(route==='/api/panel-operations/intents'){
      // Only the agent conversation's registered pin runs, with the artifact reference and the target alone.
      assert.deepEqual({applicationId:body.applicationId,useId:body.useId,operationId:body.operationId,target:body.call.target},{applicationId:'agents',useId:'agents',operationId:'chat.pinToBoard',target:null});
      lastPin=body.call.input;return {intentId:`intent-${pins.length}`};
    }
    if(route.endsWith('/dispatch')){
      const input=lastPin;pins.push(input);
      assert.ok(input.artifactId.startsWith('registered-'));
      assert.equal(input.runId,'actual-run');
      assert.deepEqual(Object.keys(input).filter(k=>!['sessionId','runId','artifactId','kind','boardPanelId','boardName'].includes(k)),[]);
      let panelId=input.boardPanelId;
      if(!panelId){panelId=`board-${boards.length}`;boards.push({panelId,name:input.boardName,description:'',scope:'personal',layoutKind:'standard',revision:1,editable:true,available:true});}
      return {kind:'dispatched',intentId:'x',outcome:{kind:'success',data:{panelId,groupId:'g',projectionIds:['p'],createdBoard:!input.boardPanelId}}};
    }
    if(route.startsWith('/api/platform/home/'))return {};
    throw Error(`Unexpected ${route}`);
  }};
  const state={agentId:'agent',metrics,experience:{sessionId:'session',runId:'requested-run',status:'submitted'}};
  await runExperience(client,state,()=>{});
  assert.equal(pins.length,6);
  assert.deepEqual(pins.map(p=>p.kind),['dataset','chart','dataset','chart','dataset','chart']);
  assert.equal(state.experience.status,'verified');
  assert.deepEqual(order,{panelIds:['board-0','board-1','board-2'],selectedPanelId:'board-0'});
});
