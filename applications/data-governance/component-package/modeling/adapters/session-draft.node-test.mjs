import {test} from 'node:test'
import assert from 'node:assert/strict'
import {sessionDraftView} from './source-context.mjs'
import {manualOperations} from './manual-operations.mjs'
import {invokeModeling} from '../builtin/modeling-tool.mjs'

const source = {datasource_id: 12, table_name: 'orders', field_name: 'order_id'}
const object = {class_name:'Order', name_zh:'订单', attributes:[
  {name_en:'order_id',name_zh:'订单编号',is_identity:true,source_field_refs:source},
]}
const draft = {project_id:71,ontology_id:101,status:'draft',revision:2,payload:{objects:[object]}}
const receipt = {success:true,draft_exists:true,draft}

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
