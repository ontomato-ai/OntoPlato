import {test} from 'node:test'
import assert from 'node:assert/strict'
import {sessionDraftView,sourcePreview,sessionDraftArgs} from './source-context.mjs'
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
  const ops=manualOperations({}, {...ctx,sessionDraft:view})
  assert.equal(view.sourceId,12)
  assert.throws(()=>ops.ontology.readModelingDraft(71,101,{draftKey:'remapping'}))
  assert.deepEqual(ops.ontology.getLayout(71,101,{}),{nodes:{}})
  const original={previewData:async()=>true,createAttribute:async()=>true,createSqlDataset:async()=>true,saveMapping:async()=>true}
  const child=canvasChildBridge(original,{sessionDraft:view})
  assert.equal(canvasChildBridge(original,{}),original)
  assert.equal(await child.previewData(),true)
  for(const name of ['createAttribute','saveMapping','createSqlDataset'])await assert.rejects(child[name](),/会话预览/)
  assert.throws(()=>ops.dataAccess.updateModelingScope({},71))
  await assert.rejects(ops.ontology.commitManualCanvas(71,{ontologyId:101}),/会话草稿/)
})
test('draft save binds scope and revision, rejects remaps, missing fields and denied access',()=>{
  const args=[draft.payload,2]
  const [id,body]=sessionDraftArgs('abc',ctx,tables,args)
  assert.equal(id,101)
  assert.equal(body.draft_key,'gewu-session-abc')
  assert.equal(body.expected_revision,2)
  assert.throws(()=>sessionDraftArgs('abc',ctx,[],args))
  assert.throws(()=>sessionDraftArgs('abc',{...ctx,canEdit:false},tables,args))
  assert.throws(()=>sessionDraftArgs('abc',ctx,tables,[{...draft.payload,remapping:{}},0]))
  assert.throws(()=>sessionDraftArgs('abc',ctx,tables,[draft.payload,-1]))
})

test('only backend draft rows become a session view',()=>{
  assert.throws(()=>sessionDraftView(receipt,71,1))
  assert.throws(()=>sessionDraftView({text:'订单'},71,101))
  assert.throws(()=>sessionDraftView({...receipt,draft:{...draft,payload:{objects:[object,object]}}},71,101))
  assert.equal(sessionDraftView({...receipt,draft:{...draft,status:'discarded'}},71,101),null)
})
test('tree and manual canvas share the same isolated model and mapping targets',async()=>{
  const sessionDraft=sessionDraftView(receipt,71,101)
  assert.equal(sessionDraft.graph.classes[0].class_alias,'订单')
  assert.equal(sessionDraft.graph.classes[0].attributes[0].alias,'订单编号')
  const ops=manualOperations({}, {projectId:71,ontologyId:101,sessionDraft}).ontology
  const model=await ops.getModel(71,101)
  assert.deepEqual(model.model_json.classes[0].attributes[0].source_field_refs,[source])
  const {mapping_definitions:[def]}=await ops.getMappingDefinitions(71,101)
  assert.deepEqual(def.source,source)
  assert.deepEqual(def.target,{class_name:'Order',attribute_name:'order_id'})
  assert.throws(()=>ops.getModel(71,1))
  await assert.rejects(ops.saveModelingDraft(71,101,{}),/会话草稿/)
  assert.throws(()=>ops.saveLayout(71,101,{},'manual-union-v1-Order'),/会话草稿/)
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
