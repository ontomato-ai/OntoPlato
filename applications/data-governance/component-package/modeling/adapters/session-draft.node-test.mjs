import {test} from 'node:test'
import assert from 'node:assert/strict'
import {sourcePreview} from './source-context.mjs'
import {manualOperations,canvasChildBridge} from './manual-operations.mjs'
import {invokeModeling} from '../builtin/modeling-tool.mjs'

const source = {datasource_id: 12, table_name: 'orders', field_name: 'order_id'}
const object = {class_name:'Order', name_zh:'订单', attributes:[
  {name_en:'order_id',name_zh:'订单编号',is_identity:true,source_field_refs:source},
]}
const draft = {project_id:71,ontology_id:101,status:'draft',revision:2,payload:{objects:[object]}}
const receipt = {success:true,draft_exists:true,draft}
const tables=[{datasourceId:'12',tableName:'orders',fields:[{name:'order_id'}]}]
const ctx={projectId:71,ontologyId:101,sourceId:12,canEdit:true,loaded:true}

test('live direct proposal is a read-only graph, never a persisted revision',async()=>{
  const data={success:true,project_id:71,ontology_id:101,datasource_id:12,entities:[{...object,table_name:'orders'}]}
  const view=sourcePreview(data,ctx,tables)
  assert.equal(view.preview,true)
  assert.equal(view.revision,undefined)
  assert.equal(view.graph.classes[0].attributes[0].alias,'订单编号')
  assert.equal(view.definitions[0].source.field_name,'order_id')
  assert.throws(()=>sourcePreview(data,{...ctx,sourceId:13},tables))
  assert.throws(()=>sourcePreview(data,ctx,[...tables,...tables]))
  assert.throws(()=>sourcePreview(data,ctx,[{...tables[0],fields:[]}]))
  const ops=manualOperations({}, {...ctx,directPreview:view})
  assert.equal(view.sourceId,12)
  assert.throws(()=>ops.ontology.readModelingDraft(71,101,{draftKey:'remapping'}))
  assert.deepEqual(ops.ontology.getLayout(71,101,{}),{nodes:{}})
  const original={previewData:async()=>true,createAttribute:async()=>true,createSqlDataset:async()=>true,saveMapping:async()=>true}
  const child=canvasChildBridge(original,{directPreview:view})
  assert.equal(canvasChildBridge(original,{}),original)
  assert.equal(await child.previewData(),true)
  for(const name of ['createAttribute','saveMapping','createSqlDataset'])await assert.rejects(child[name](),/直映预览/)
  assert.throws(()=>ops.dataAccess.updateModelingScope({},71))
  await assert.rejects(ops.ontology.commitManualCanvas(71,{ontologyId:101}),/直映预览/)
})
test('skill executes only via an admitted runtime callback and checks response identity',async()=>{
  const env={ONTOMATO_EXECUTION_CALLBACK:'fixture',ONTOMATO_WORKBENCH_URL:'http://localhost/runtime/business/workbench'}
  const input={operation:'read_session_draft'}
  await assert.rejects(invokeModeling(input,{}))
  await assert.rejects(invokeModeling(input,{...env,ONTOMATO_WORKBENCH_URL:'http://localhost/api'}))
  await assert.rejects(invokeModeling(input,env,async()=>Response.json({operation:'other',data:receipt})))
  assert.deepEqual(await invokeModeling(input,env,async(url,options)=>{
    assert.equal(url.pathname,'/runtime/business/workbench/api/gewu/modeling')
    assert.equal(options.redirect,'error')
    assert.deepEqual(JSON.parse(options.body),input)
    assert.equal(options.headers['X-Ontomato-Callback-Credential'],'fixture')
    return Response.json({...input,data:receipt})
  }),receipt)
})
