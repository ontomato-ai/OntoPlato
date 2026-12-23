// No network: real schemas, projection names, DataGov method adapters and UI
// readback code. Only the intent store, gateway and business data are simulated.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { readPanelOperationRequestSchema, createPanelHumanOperationIntentRequestSchema,
  dispatchPanelHumanOperationIntentRequestSchema } from '../../../../../packages/contracts/src/panel-agent.ts'
import { modelingMethods } from '../../../../../packages/workbench-server/src/services/gewu/methods.mjs'
import { execute } from '../../../../../skills/zh/ontoplato-gewu-modeling/scripts/modeling.mjs'
import { serviceReadbackKey } from './source-context.mjs'

const file = p => readFile(new URL('../../../../../' + p, import.meta.url), 'utf8')
test('reactive session dependencies initialize before eager watchers; no foreground requirement for service calls',async()=>{
  const source=await readFile(new URL('../build.mjs',import.meta.url),'utf8')
  const declaration=source.indexOf('switching=ref(false)')
  const observer=source.indexOf('watch([manualOpen,directMappingOpen,directPreview,switching]')
  assert.ok(declaration>=0&&observer>declaration)
  assert.doesNotMatch(source,/正在使用当前工作台，请保持此页面在前台/)
})

const projections = JSON.parse(await file('packages/builtin-panels/governance/datagov-workbench/projections.json'))
const operations = Object.assign({}, ...projections.map(p=>p.input.operations))
const create = {ontologyId:null, action:'batch_write',
  payload:{objects:[{class_name:'Order',source_refs:[{datasource_id:3,table_name:'orders'}]}]}}
function fixture(options={}) {
  const runId=randomUUID(), sessionId=randomUUID(), intentId=randomUUID()
  const base='http://fixture.invalid/v1/channel/hosts/workbench/domains/fixture/sessions/'+sessionId+'/business/workbench'
  const env={ONTOMATO_WORKBENCH_URL:base, ONTOMATO_EXECUTION_CALLBACK:'fixture', ONTOMATO_RUN_ID:runId, ONTOMATO_SESSION_ID:sessionId}
  if(options.language)env.ONTOMATO_LANGUAGE=options.language
  const log={calls:[],writes:0,keys:[],dispatch:0,languages:[]}
  let ontologyId=options.ontologyId??null, intent, result
  const methods=modelingMethods({projectId:7},async (path,req)=>{
    assert.match(path,/[?&]project_id=7\b/)
    if(path.startsWith('/v1/ontology/?'))return ontologyId?[{id:ontologyId}]:[]
    if(path.includes('/tables?'))return {tables:[{table_name:'orders',columns:[{name:'id',type:'integer',sample:'private'}]}]}
    if(path.includes('/sources?'))return {sources:[{id:3,name:'test',config:'private'}]}
    if(path.includes('modeling-scope'))return {items:[]}
    if(path.includes('modeling-prescan')){
      assert.deepEqual(JSON.parse(req.body),{project_id:7,datasource_ids:[3]})
      return {tested:true}
    }
    if(path.includes('write-ontology')){
      assert.equal(path,'/v1/ontology/'+(ontologyId??0)+'/write-ontology?project_id=7')
      const data=JSON.parse(req.body)
      assert.equal(data.session_id,sessionId)
      assert.deepEqual(Object.keys(data).sort(),['action','payload','session_id'])
      log.writes++
      ontologyId=12
      return {success:true,project_id:7,ontology_id:12,action:data.action,written:{entity_count:1},...options.receipt}
    }
    if(path.startsWith('/v1/ontology/12?'))return {id:12,project_id:options.readProject??7,model_json:{classes:[{class_name:'Order'}]}}
    throw Error('Unexpected request '+path)
  })
  const transport=async(url,req)=>{
    assert.ok(url.startsWith(base+'/api/panel-operations/'))
    assert.equal(req.method,'POST')
    assert.equal(req.redirect,'error')
    assert.equal(req.headers['X-Ontomato-Run-Id'],runId)
    log.languages.push(req.headers['Accept-Language'])
    const body=JSON.parse(req.body)
    const respond=value=>({ok:true,json:async()=>value})
    if(url.endsWith('/dispatch')){
      assert.ok(intent)
      assert.equal(url,base+'/api/panel-operations/intents/'+intentId+'/dispatch')
      dispatchPanelHumanOperationIntentRequestSchema.parse(body)
      assert.deepEqual(body,{})
      log.dispatch++
      // Like the platform store, replay an existing receipt instead of executing again.
      result??=await methods.writeOntology(...intent.call.input.args)
      if(options.lost)throw Error('SIMULATED_LOST_RECEIPT')
      return respond({kind:'dispatched',intentId,outcome:{kind:'success',data:{result}}})
    }
    assert.equal(body.applicationId,'app-datagov-workbench')
    assert.equal(body.useId,'datagov-workbench-main')
    assert.equal(body.agentRun.sessionId,sessionId)
    assert.equal(body.agentRun.runId,runId)
    assert.equal('viewId' in body,false)
    const [,name]=body.operationId.split('.')
    const method=operations[name].operation.id.slice('gewu.'.length)
    log.calls.push(method)
    if(url.endsWith('/read')){
      readPanelOperationRequestSchema.parse(body)
      if(options.denied)return {ok:false,status:403,json:async()=>({code:'FORBIDDEN'})}
      return respond({kind:'json',value:await methods[method](...body.call.input.args)})
    }
    assert.ok(url.endsWith('/intents'))
    createPanelHumanOperationIntentRequestSchema.parse(body)
    assert.equal(method,'writeOntology')
    assert.equal(body.call.input.args.length,3)
    assert.equal(body.call.input.args[0],ontologyId??0)
    assert.equal(body.call.input.args[1],sessionId)
    log.keys.push(body.agentRun.toolCallId)
    intent=body
    return respond({intentId,operationId:body.operationId,autoMode:!options.ask,
      ...(options.ask||options.ambiguous?{questionId:randomUUID()}:{})})
  }
  return {call:(name,input)=>execute(name,input,env,transport),log,runId}
}

test('both bundled scripts match; no default credentials, command injection or arbitrary operations',async()=>{
  assert.equal(await file('skills/zh/ontoplato-gewu-modeling/scripts/modeling.mjs'),
    await file('skills/en/ontoplato-gewu-modeling/scripts/modeling.mjs'))
  await assert.rejects(execute('overview',{},{}),/MANAGED_RUN_REQUIRED/)
  const {call,log}=fixture()
  for(const v of ['deleteOntologyModel','publishCurrent','constructor','saveMapping'])await assert.rejects(call(v),/UNKNOWN_COMMAND/)
  assert.equal(log.calls.length,0)
})
test('prescan and table schema use registered reads; no invalid calls when no ontology',async()=>{
  const {call,log}=fixture()
  for(const v of ['model','mappings','coverage','checks','todos'])assert.equal((await call(v)).state,'no_ontology')
  assert.deepEqual([...new Set(log.calls)],['sourceOverview'])
  assert.ok((await call('prescan',{sourceIds:[3,3]})).prescan.tested)
  const data=await call('table',{sourceId:3,tableName:'orders'})
  assert.equal(data.table.columns[0].name,'id')
  assert.doesNotMatch(JSON.stringify(data),/private/)
  await assert.rejects(call('prescan',{sourceIds:[45]}),/INVALID_SOURCE/)
  await assert.rejects(call('table',{sourceId:3,tableName:'other'}),/TABLE_NOT_UNIQUE/)
  assert.equal(log.writes,0)
})
test('no view: verified first write reads the model, stale creation cannot become an update',async()=>{
  const {call,log,runId}=fixture()
  const receipt=await call('write',create)
  assert.equal(receipt.status,'applied')
  assert.equal(receipt.readback.objects,1)
  assert.deepEqual(log.calls,['sourceOverview','writeOntology','sourceOverview','readOntologyModel'])
  await assert.rejects(call('write',create),/TARGET_CHANGED/)
  assert.equal(log.writes,1)
  const tool={kind:'tool',toolName:'bash',status:'completed',runId,toolCallId:'t',output:JSON.stringify(receipt)}
  const detect=(patch,project=7,model)=>serviceReadbackKey({id:runId,process:[{...tool,...patch}]},project,model)
  assert.equal('projectId' in receipt,false)
  assert.equal(detect({}),runId+':t')
  assert.equal(detect({},7,12),runId+':t')
  assert.equal(detect({},7,13),null)
  assert.equal(detect({},null),null)
  assert.equal(detect({output:JSON.stringify({...receipt,readback:undefined})}),null)
  assert.equal(detect({output:JSON.stringify({...receipt,status:'pending_confirmation'})}),null)
  for(const patch of [{output:'applied'},{runId:'previous'},{kind:'message'},{status:'failed'}])assert.equal(detect(patch),null)
  const legacy={output:JSON.stringify({...receipt,projectId:7})}
  assert.equal(detect(legacy),runId+':t')
  assert.equal(detect(legacy,8),null)
})
test('same run + same update in different key order resolves to one persisted intent',async()=>{
  const {call,log}=fixture({ontologyId:12})
  const payload={attributes:[{entity_key:'Order',attr_key:'id'}]}
  await call('write',{...create,ontologyId:12,action:'attributes',payload})
  await call('write',{...create,ontologyId:12,action:'attributes',payload:{attributes:[{attr_key:'id',entity_key:'Order'}]}})
  assert.equal(log.keys.length,2)
  assert.equal(log.keys[0],log.keys[1])
  assert.equal(log.writes,1)
})
test('managed callback passes the run language to the host confirmation and never confirms on its own',async()=>{
  for(const [language,want] of [['zh_CN','zh-CN'],['en-US','en-US'],['zh-TW','zh-TW'],['en\r\nTamper: x','zh-CN'],[undefined,'zh-CN']]){
    const {call,log}=fixture({ask:true,language})
    assert.equal((await call('write',create)).status,'pending_confirmation')
    assert.deepEqual(log.languages,[want,want])
    assert.equal(log.dispatch,0)
  }
})
test('pending, ambiguous confirmation, permission refusal, bad scope and bad contracts never dispatch',async()=>{
  const a=fixture({ask:true}),b=fixture({ambiguous:true}),c=fixture({denied:true}),d=fixture()
  assert.equal((await a.call('write',create)).status,'pending_confirmation')
  await assert.rejects(b.call('write',create),/CONFIRMATION_REQUIRED/)
  await assert.rejects(c.call('write',create),/403/)
  for(const patch of [{projectId:9},{ontologyId:1},{sessionId:'s'},{payload:{...create.payload,human_confirmed:true}},
    {payload:{objects:[{source_refs:[{datasource_id:44}]}]}},{payload:{...create.payload,relationships:[{}]}}])
    await assert.rejects(d.call('write',{...create,...patch}))
  for(const f of [a,b,c,d])assert.equal(f.log.dispatch,0)
})
test('loss after dispatch, invalid receipt or wrong readback never produce a replay or applied status',async()=>{
  for(const o of [{lost:true},{receipt:{project_id:9}},{receipt:{outcome:'not_applied'}},{readProject:9}]){
    const {call,log}=fixture(o)
    await assert.rejects(call('write',create),/LOST_RECEIPT|WRITE_UNVERIFIED|MODEL_CHANGED/)
    assert.equal(log.dispatch,1)
    assert.equal(log.writes,1)
  }
})
