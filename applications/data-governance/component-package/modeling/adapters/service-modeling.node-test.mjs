// No network: real schemas, projection names, DataGov method adapters and UI
// readback code. Only the intent store, gateway and business data are simulated.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { readPanelOperationRequestSchema, createPanelHumanOperationIntentRequestSchema,
  dispatchPanelHumanOperationIntentRequestSchema } from '../../../../../packages/contracts/src/panel-agent.ts'
import { modelingMethods } from '../../../../../packages/workbench-server/src/services/gewu/methods.mjs'
import { execute } from '../../../../../skills/zh/ontoplato-gewu-modeling/scripts/modeling.mjs'
import { serviceReadbackKey, sourceReadbackKey } from './source-context.mjs'
import { questionSaveReceiptOutcome } from './question-import.mjs'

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
  const log={calls:[],writes:0,keys:[],dispatch:0,languages:[],created:[],tests:[]}
  let ontologyId=options.ontologyId??null, intent, intentMethod, sources=[{id:3,name:'test',config:'private'}]
  const results=new Map()
  const knowledgeStore={objects:[],terms:[],rules:[],relations:[],flows:[],'interview-notes':[]}
  let knowledgeNext=200
  const questionStore=[]
  let questionNext=0
  const semanticStore=[]
  let semanticNext=0
  const qualityFindings=[{finding_id:'qf_1',status:'open',severity:'high',table_name:'orders',field_name:'id',description:'fixture finding'}]
  let qualityNext=0
  const extractionLedger={sections:{}}
  let extractionCandidates=0
  const methods=modelingMethods({projectId:7},async (path,req)=>{
    if(path.includes('/sources/test-database-connection'))assert.equal(JSON.parse(req.body).project_id,7)
    else if(path==='/v1/data-access/sources/upload-file')assert.equal((req.method||'GET'),'POST')
    else if(path.startsWith('/v1/file-onboarding/')){}
    else assert.match(path,/[?&]project_id=7\b/)
    if(path.startsWith('/v1/data-access/sources/upload-file')){
      assert.equal(req.method,'POST')
      const file=req.body.get('file')
      assert.ok(file&&typeof file.name==='string')
      return {file_id:'file_1',filename:file.name,file_path:'uploads/'+file.name,size:file.size||1,detected_type:/\.sql$/i.test(file.name)?'sql':/\.csv$/i.test(file.name)?'csv':'excel'}
    }
    if(path.startsWith('/v1/data-access/prepared-tables/import')){
      assert.equal(req.method,'POST')
      const data=JSON.parse(req.body)
      const receipts=data.tables.map(table=>{
        if(table.table_name==='reject')return {success:false,table_name:'reject',error:'字段 id 只支持业务名称和说明；字段类型以文件为准'}
        const dsId=table.datasource_id||10
        if(!sources.some(source=>source.id===dsId))sources=[...sources,{id:dsId,name:table.datasource_name||table.table_name,type:'staging'}]
        return {success:true,reused:false,datasource_id:dsId,table_name:table.table_name,row_count:table.expected_rows??2,column_count:2}
      })
      const success=receipts.every(item=>item.success)
      return {success,receipts,failed_tables:receipts.filter(item=>!item.success).map(item=>item.table_name),verified_rows:receipts.filter(item=>item.success).reduce((n,item)=>n+item.row_count,0),datasource_ids:[...new Set(receipts.filter(item=>item.success).map(item=>item.datasource_id))]}
    }
    if(path.startsWith('/v1/file-onboarding/template-layout-suggestion')){
      const file=req.body.get('file');assert.ok(file)
      return {suggested_layout:{rows:[{row:1,role:'field_name'}],data_start_row:2},reason:'fixture suggestion',preview_rows:[['id','name']]}
    }
    if(path.startsWith('/v1/file-onboarding/template-ingest')){
      const data=JSON.parse(req.body);assert.equal(data.project_id,7);assert.ok(data.datasource_id)
      return {job:{job_id:'job_fixture',status:'completed',datasource_id:data.datasource_id,...(data.template_layout?{template_layout:data.template_layout}:{})}}
    }
    if(path.startsWith('/v1/ontology/?'))return ontologyId?[{id:ontologyId}]:[]
    if(path.includes('/tables?'))return {tables:[{table_name:'orders',columns:[{name:'id',type:'integer',sample:'private'}]}]}
    if(path.startsWith('/v1/quality/')){
      const url=new URL(path,'http://fixture.invalid'), method=req?.method||'GET'
      if(url.pathname==='/v1/quality/reports/latest')return {quality_run_id:'qr_report',datasource_id:3,overall_score:88,coverage_complete:true,findings:qualityFindings}
      if(url.pathname==='/v1/quality/findings')return {items:qualityFindings,total:qualityFindings.length}
      if(url.pathname==='/v1/quality/investigate'&&method==='POST'){
        const data=JSON.parse(req.body)
        return {success:true,completed:true,investigation_count:(data.investigations||[]).length,coverage_complete:true,source_access_failures:[]}
      }
      if(url.pathname==='/v1/quality/runs/start'&&method==='POST'){
        const data=JSON.parse(req.body);assert.equal(data.project_id,7);assert.ok(data.datasource_id)
        return {run_id:'qr_'+(++qualityNext),status:'queued',datasource_id:data.datasource_id,scan_scope:data.scan_scope}
      }
      if(url.pathname==='/v1/quality/identity-keys'&&method==='PUT'){
        const data=JSON.parse(req.body);assert.equal(data.project_id,7)
        return {configured:{[data.table_name]:{fields:data.field_names}},identity_verification:{status:'not_verified'}}
      }
      const statusMatch=url.pathname.match(/^\/v1\/quality\/findings\/([^/]+)\/status$/)
      if(statusMatch&&method==='PATCH'){
        const data=JSON.parse(req.body);const finding=qualityFindings.find(row=>row.finding_id===decodeURIComponent(statusMatch[1]));assert.ok(finding)
        finding.status=data.status==='reopen'?'open':data.status;if(data.note)finding.disposition_note=data.note;return finding
      }
      throw Error('Unexpected quality request '+method+' '+path)
    }
    if(path.startsWith('/v1/analytics-semantics')){
      const url=new URL(path,'http://fixture.invalid'), method=req?.method||'GET', tail=url.pathname.slice('/v1/analytics-semantics'.length)
      if(method==='GET'&&tail===''){
        const type=url.searchParams.get('asset_type'), query=(url.searchParams.get('query')||'').toLowerCase()
        const items=semanticStore.filter(row=>(!type||row.asset_type===type)&&(!query||`${row.name} ${row.description||''}`.toLowerCase().includes(query)))
        return {items,total:items.length}
      }
      if(method==='POST'&&tail==='/context')return {summary:'问数语义上下文已读取',data:{analytics_semantics:semanticStore,business_questions:[],schema_tables:[],modeling_evidence:{},modeling_evidence_counts:{}}}
      if(method==='POST'&&tail==='/validate')return {summary:'问数语义校验完成',question_text:'订单金额',matched_assets:semanticStore,issues:[],status:'answerable'}
      if(method==='POST'&&tail==='/publish-native')return {destination:'ontoplato',project_id:7,published_count:semanticStore.filter(row=>['term','rule'].includes(row.asset_type)).length,skipped_count:0}
      if(method==='POST'&&tail==='/apply'){
        const data=JSON.parse(req.body);assert.equal(url.searchParams.get('project_id'),'7')
        if(data.op==='upsert_assets'){
          let created=0,updated=0;const assets=[]
          for(const asset of data.assets||[]){
            let row=asset.id?semanticStore.find(item=>Number(item.id)===Number(asset.id)):semanticStore.find(item=>item.asset_type===asset.asset_type&&item.name===(asset.name||asset.term||asset.title))
            if(!row){row={id:++semanticNext,status:'confirmed'};semanticStore.push(row);created++}else updated++
            Object.assign(row,{...asset,id:row.id,asset_type:asset.asset_type,name:asset.name||asset.term||asset.title,description:asset.description||asset.definition||'',status:'confirmed'})
            assets.push(row)
          }
          return {summary:'问数语义已保存',created_count:created,updated_count:updated,skipped:[],assets,unresolved_ontology_refs:[],overlap_candidates:{counts:{with_overlap:0}},business_refresh_events:['analytics_semantics_updated']}
        }
        if(data.op==='delete_assets'){
          const ids=new Set((data.asset_ids||[]).map(Number));const before=semanticStore.length
          for(let i=semanticStore.length-1;i>=0;i--)if(ids.has(Number(semanticStore[i].id)))semanticStore.splice(i,1)
          return {summary:'问数语义已删除',deleted_count:before-semanticStore.length}
        }
        throw Error('Unexpected semantics apply '+JSON.stringify(data))
      }
      throw Error('Unexpected analytics semantics request '+method+' '+path)
    }
    if(path.startsWith('/v1/knowledge/questions')){
      const url=new URL(path,'http://fixture.invalid'), method=req?.method||'GET'
      if(url.pathname==='/v1/knowledge/questions'){
        if(method==='GET')return {items:questionStore,total:questionStore.length}
        if(method==='POST'){
          const data=JSON.parse(req.body);assert.equal(data.project_id,7)
          const created={id:++questionNext,question_id:'q_'+questionNext,status:'candidate',...data}
          questionStore.push(created);return created
        }
      }
      const questionId=decodeURIComponent(url.pathname.slice('/v1/knowledge/questions/'.length))
      const question=questionStore.find(row=>row.question_id===questionId)
      if(method==='GET')return question||{}
      if(method==='PUT'){
        assert.ok(question,'question exists');const data=JSON.parse(req.body);assert.equal(data.project_id,7);Object.assign(question,data);return question
      }
      throw Error('Unexpected question request '+method+' '+path)
    }
    if(path.startsWith('/v1/ontology/questions/support-paths')){
      const url=new URL(path,'http://fixture.invalid')
      return {success:true,project_id:7,source_entity:url.searchParams.get('source_entity'),target_entity:url.searchParams.get('target_entity'),connected:true,path_count:1,paths:[{entities:['A','B'],relationships:['r']}]}
    }
    if(path.startsWith('/v1/ontology/questions/validate')&&req?.method==='POST'){
      const data=JSON.parse(req.body);assert.equal(data.project_id,7)
      const items=Array.isArray(data.validation_items)?data.validation_items:[]
      return {summary:{total:items.length,answerable:items.filter(item=>item.validation_status==='answerable').length},items:items.map((item,index)=>({...item,validation_id:'v_'+index}))}
    }
    if(path.startsWith('/v1/knowledge/documents')){
      const url=new URL(path,'http://fixture.invalid')
      if(url.pathname==='/v1/knowledge/documents')return {documents:[{source_id:12,source_name:'流程制度.md',status:'ready'}],total:1}
      if(/^\/v1\/knowledge\/documents\/\d+\/chunks$/.test(url.pathname))return {found:true,source_id:12,chunks:[{chunk_index:0,text:'销售线索从创建到赢单的流程。'}]}
      throw Error('Unexpected documents request '+path)
    }
    if(path.startsWith('/v1/knowledge/extraction/read/')&&req?.method==='POST'){
      const kind=path.split('/')[5].split('?')[0], data=JSON.parse(req.body||'{}')
      if(kind==='input')return {success:true,summary:'提取输入已读取',data:{sources:[{source_id:12}]}}
      if(kind==='structure')return {success:true,documents:[{source_id:12,chunks:1}]}
      if(kind==='candidates')return {success:true,candidates:[]}
      if(kind==='ledger')return {success:true,action:'read',sections:extractionLedger.sections,gaps:['仍有未解释分片']}
      if(kind==='facts')return {success:true,items:[]}
      throw Error('Unexpected extraction read '+kind)
    }
    if(path.startsWith('/v1/knowledge/extraction/write/')&&req?.method==='POST'){
      const kind=path.split('/')[5].split('?')[0], data=JSON.parse(req.body||'{}')
      if(kind==='ledger'){Object.assign(extractionLedger.sections,data.sections||{});return {success:true,action:'update',sections:extractionLedger.sections}}
      if(kind==='candidates'){const payload=data.extracted_knowledge||{};const count=['candidate_entities','candidate_relations','candidate_terms','candidate_rules','candidate_flows'].reduce((n,key)=>n+(Array.isArray(payload[key])?payload[key].length:0),0);extractionCandidates+=count;return {success:true,saved_count:count,rejected_evidence_total:0,required_actions:[]}}
      if(kind==='finalize')return {success:true,mode:data.mode,accepted_candidates:extractionCandidates}
      throw Error('Unexpected extraction write '+kind)
    }
    if(path.startsWith('/v1/knowledge/')){
      const url=new URL(path,'http://fixture.invalid'), method=req?.method||'GET', collection=url.pathname.split('/').pop()
      const rows=knowledgeStore[collection]
      if(!rows)throw Error('Unexpected knowledge collection '+collection)
      if(method==='GET')return {items:rows,total:rows.length}
      if(method==='POST'){
        const data=JSON.parse(req.body)
        if(collection==='interview-notes'){
          const previous=rows.find(row=>row.title===data.title)
          if(previous){previous.content=data.content;previous.evidence_refs=data.evidence_refs||[];return {...previous,created:false}}
          const created={id:++knowledgeNext,title:data.title,content:data.content,evidence_refs:data.evidence_refs||[]}
          rows.push(created);return {...created,created:true}
        }
        const created={id:++knowledgeNext,...data};rows.push(created);return created
      }
      throw Error('Unexpected knowledge request '+method+' '+path)
    }
    if(path.includes('/sources/test-database-connection')){
      assert.equal(req.method,'POST');const data=JSON.parse(req.body);assert.equal(data.project_id,7)
      log.tests.push(data);return {connected:true,status:'connected',message:'连接成功',elapsed_ms:12}
    }
    if(path.includes('/sources?')){
      if((req?.method||'GET')==='POST'){
        const values=JSON.parse(req.body);assert.equal('project_id' in values,false)
        const created={id:10,project_id:7,name:values.name,type:values.type,status:'pending',...options.created}
        sources=[...sources,created];log.created.push(values);return created
      }
      return {sources}
    }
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
      // Like the platform store, replay a receipt for the same tool call instead of executing again.
      const toolCallId=intent.agentRun.toolCallId
      if(!results.has(toolCallId))results.set(toolCallId,await (intentMethod==='saveDatasource'?methods.saveDatasource(...intent.call.input.args)
        :intentMethod==='saveKnowledgeAsset'?methods.saveKnowledgeAsset(...intent.call.input.args)
        :intentMethod==='saveBusinessQuestion'?methods.saveBusinessQuestion(...intent.call.input.args)
        :intentMethod==='deleteBusinessQuestion'?methods.deleteBusinessQuestion(...intent.call.input.args)
        :intentMethod==='saveQuestionValidation'?methods.saveQuestionValidation(...intent.call.input.args)
        :intentMethod==='applyAnalyticsSemantics'?methods.applyAnalyticsSemantics(...intent.call.input.args)
        :intentMethod==='publishAnalyticsSemantics'?methods.publishAnalyticsSemantics(...intent.call.input.args)
        :intentMethod==='startQualityRun'?methods.startQualityRun(...intent.call.input.args)
        :intentMethod==='configureQualityIdentity'?methods.configureQualityIdentity(...intent.call.input.args)
        :intentMethod==='updateQualityFindingStatus'?methods.updateQualityFindingStatus(...intent.call.input.args)
        :intentMethod==='applyKnowledgeExtraction'?methods.applyKnowledgeExtraction(...intent.call.input.args)
        :intentMethod==='importLocalFile'?methods.importLocalFile(...intent.call.input.args)
        :intentMethod==='importPreparedTables'?methods.importPreparedTables(...intent.call.input.args)
        :methods.writeOntology(...intent.call.input.args)))
      if(options.dispatchRefusal)return respond({kind:'dispatched',intentId,outcome:{kind:'refusal',...options.dispatchRefusal}})
      const result=results.get(toolCallId)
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
    if(method==='saveDatasource'||method==='saveKnowledgeAsset'||method==='saveBusinessQuestion'||method==='deleteBusinessQuestion'||method==='saveQuestionValidation'||method==='applyAnalyticsSemantics'||method==='publishAnalyticsSemantics'){
      assert.equal(body.operationId,method==='saveDatasource'?'sources.gewu_saveDatasource':method==='saveKnowledgeAsset'?'modeling.gewu_saveKnowledgeAsset':method==='saveBusinessQuestion'?'modeling.gewu_saveBusinessQuestion':method==='deleteBusinessQuestion'?'modeling.gewu_deleteBusinessQuestion':method==='saveQuestionValidation'?'modeling.gewu_saveQuestionValidation':method==='applyAnalyticsSemantics'?'modeling.gewu_applyAnalyticsSemantics':'modeling.gewu_publishAnalyticsSemantics')
      assert.equal(body.call.target,null)
      assert.equal(body.call.input.args.length,method==='publishAnalyticsSemantics'?0:1)
    }else if(method==='startQualityRun'||method==='configureQualityIdentity'||method==='updateQualityFindingStatus'){
      assert.equal(body.operationId,method==='startQualityRun'?'modeling.gewu_startQualityRun':method==='configureQualityIdentity'?'modeling.gewu_configureQualityIdentity':'modeling.gewu_updateQualityFindingStatus')
      assert.equal(body.call.target,null)
      assert.ok(method==='updateQualityFindingStatus'?body.call.input.args.length>=2&&body.call.input.args.length<=3:body.call.input.args.length===1)
    }else if(method==='applyKnowledgeExtraction'){
      assert.equal(body.operationId,'modeling.gewu_applyKnowledgeExtraction')
      assert.equal(body.call.target,null)
      assert.equal(body.call.input.args.length,2)
    }else if(method==='importLocalFile'){
      assert.equal(body.operationId,'modeling.gewu_importLocalFile')
      assert.equal(body.call.target,null)
      assert.equal(body.call.input.args.length,1)
      assert.equal(typeof body.call.input.args[0].base64,'string')
      assert.equal('path' in body.call.input.args[0],false)
    }else if(method==='importPreparedTables'){
      assert.equal(body.operationId,'modeling.gewu_importPreparedTables')
      assert.equal(body.call.target,null)
      assert.equal(body.call.input.args.length,1)
      assert.ok(Array.isArray(body.call.input.args[0].tables)&&body.call.input.args[0].tables.length>0)
      for(const table of body.call.input.args[0].tables){assert.equal(typeof table.base64,'string');assert.equal('file_path' in table,false);assert.equal(typeof table.fileName,'string')}
    }else{
      assert.equal(method,'writeOntology')
      assert.equal(body.call.input.args.length,3)
      assert.equal(body.call.input.args[0],ontologyId??0)
      assert.equal(body.call.input.args[1],sessionId)
    }
    log.keys.push(body.agentRun.toolCallId)
    intent=body;intentMethod=method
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
test('a definite native write refusal is returned as refused, never as an unverified write',async()=>{
  const {call,log}=fixture({ontologyId:12,dispatchRefusal:{code:'ontology_not_editable',
    message:'当前可编辑本体已变化，请刷新后核对'}})
  const receipt=await call('write',{...create,ontologyId:12})
  assert.equal(receipt.status,'refused')
  assert.equal(receipt.code,'ontology_not_editable')
  assert.match(receipt.message,/当前可编辑本体已变化/)
  assert.doesNotMatch(JSON.stringify(receipt),/unverified|WRITE_UNVERIFIED/)
  assert.equal(log.dispatch,1)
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

test('native source browser wires empty-state actions and refreshes after pending writes',async()=>{
  const source=await file('applications/data-governance/component-package/modeling/build.mjs')
  assert.match(source,/function handleTreeAction\(action\)\{if\(action==='create'\)openCreate\(\);else handleModuleAction\(action\)\}/)
  assert.match(source,/@tree-action="handleTreeAction"/)
assert.match(source,/@upload-file-datasource="handleModuleAction\('upload-file-datasource'\)"/)
assert.match(source,/type="file" accept="[^"]*\.sql/)
  assert.doesNotMatch(source,/async function refresh\(keepKey=''\)\{\r?\n\s*if\(pending\.value\)return/)
  assert.match(source,/sourceReadbackKey\(run\)/)
  assert.match(source,/if\(sourceReceipt&&lastSourceRead!==sourceReceipt\)\{lastSourceRead=sourceReceipt;void sourcePage\.value\?\.refresh\(\)\}/)
})
const datasourceInput={name:'mokua_test_admin',type:'PostgreSQL',description:'agent created source',tags:['ops'],config:{host:'192.0.2.10',port:5432,database:'mokua_test',schema:'public',username:'root',user:'root',password:'fixture-secret',charset:'utf8mb4',connect_timeout:30,timeout:30,remark:''}}
test('datasource uses the same confirmed native write, verifies readback and never returns its secret',async()=>{
  const {call,log,runId}=fixture()
  const receipt=await call('datasource',datasourceInput)
  assert.equal(receipt.kind,'gewu.datasource.receipt')
  assert.equal(receipt.status,'applied')
  assert.equal(receipt.sourceId,10)
  assert.equal(receipt.name,datasourceInput.name)
  assert.equal(receipt.sourceType,'postgresql')
  assert.equal('config' in receipt,false)
  assert.equal(JSON.stringify(receipt).includes('fixture-secret'),false)
  assert.deepEqual(log.calls,['sourceOverview','saveDatasource','sourceOverview'])
  assert.equal(log.created.length,1)
  assert.equal(log.created[0].type,'postgresql')
  assert.deepEqual(log.created[0],{...datasourceInput,type:'postgresql'})
  const tool={kind:'tool',toolName:'bash',status:'completed',runId,toolCallId:'source-1',output:JSON.stringify(receipt)}
  assert.equal(sourceReadbackKey({id:runId,process:[tool]}),runId+':source-1')
  for(const patch of [{output:'created'},{runId:'previous'},{status:'failed'},{output:JSON.stringify({...receipt,status:'pending_confirmation'})},{output:JSON.stringify({...receipt,sourceId:0})}])
    assert.equal(sourceReadbackKey({id:runId,process:[{...tool,...patch}]}),null)
})
test('datasource waits for native confirmation, rejects bad input and never trusts a mismatched readback',async()=>{
  const ask=fixture({ask:true})
  const receipt=await ask.call('datasource',datasourceInput)
  assert.equal(receipt.status,'pending_confirmation')
  assert.equal(ask.log.dispatch,0)
  assert.equal(ask.log.created.length,0)
  assert.equal(JSON.stringify(receipt).includes('fixture-secret'),false)
  for(const patch of [{name:''},{type:'post gres'},{config:{}},{project_id:7},{config:{},extra:true}])
    await assert.rejects(ask.call('datasource',{...datasourceInput,...patch}),/INVALID_ARGUMENTS|INVALID_DATASOURCE/)
  assert.equal(ask.log.keys.length,1)
  await assert.rejects(fixture({ambiguous:true}).call('datasource',datasourceInput),/CONFIRMATION_REQUIRED/)
  await assert.rejects(fixture({created:{project_id:9}}).call('datasource',datasourceInput),/WRITE_UNVERIFIED/)
  await assert.rejects(fixture({created:{name:'other'}}).call('datasource',datasourceInput),/WRITE_UNVERIFIED/)
})
test('connection-test is a read scoped by the server project and exposes only the result',async()=>{
  const {call,log}=fixture()
  const res=await call('connection-test',{type:'PostgreSQL',config:datasourceInput.config})
  assert.equal(res.connection.connected,true)
  assert.equal(log.tests.length,1)
  assert.equal(log.tests[0].connector_type,'postgresql')
  assert.equal(log.tests[0].config.password,'fixture-secret')
  assert.equal(log.created.length,0)
  assert.equal(log.dispatch,0)
  for(const patch of [{type:''},{config:{}},{type:'postgresql',config:{},extra:true}])
    await assert.rejects(call('connection-test',{type:'postgresql',config:datasourceInput.config,...patch}),/INVALID_ARGUMENTS|INVALID_DATASOURCE/)
})

test('composer options load separately for model chip and skills catalog without changing the full default read', async () => {
  const calls = []
  const ns = { kind: 'provider', provider: 'platform' }
  const form = {
    values: { modelSelection: { modelId: 'model-a' }, skills: [{ namespace: ns, name: 'ontoplato-gewu-modeling' }] },
    fields: [{ path: '/modelSelection', control: { options: [
      { disabled: false, value: { modelId: 'model-a' }, label: 'Model A' },
      { disabled: false, value: { modelId: 'model-b' }, label: 'Model B' },
      { disabled: true, value: { modelId: 'hidden' }, label: 'Hidden' },
      { disabled: false, value: {}, label: 'Domain default' },
    ] } }],
  }
  const catalog = { skills: [
    { skill: { namespace: ns, name: 'ontoplato-gewu-modeling' }, title: 'GeWu tools', description: 'Native GeWu tools' },
    { skill: { namespace: ns, name: 'not-enabled' }, title: 'Not enabled', description: '' },
  ] }
  const assistant = async path => {
    calls.push(path)
    if (path === 'agent-definitions/form') return form
    if (path === 'agent-skills?agentTarget=agent-1') return catalog
    throw Error('Unexpected assistant read ' + path)
  }
  const methods = modelingMethods({ projectId: 7 }, async () => { throw Error('Unexpected governance request') }, assistant)
  const models = await methods.composerOptions('agent-1', 'models')
  assert.deepEqual(calls, ['agent-definitions/form'])
  assert.deepEqual(models, { models: ['model-a', 'model-b'], domainDefault: 'Domain default', selection: 'model-a', loaded: true })
  const skills = await methods.composerOptions('agent-1', 'skills')
  assert.deepEqual(calls, ['agent-definitions/form', 'agent-definitions/form', 'agent-skills?agentTarget=agent-1'])
  assert.deepEqual(skills, { skills: [{ type: 'skill', key: 'skill:' + JSON.stringify([ns, 'ontoplato-gewu-modeling']), id: 'ontoplato-gewu-modeling', label: 'GeWu tools', subtitle: 'Native GeWu tools', metadata: { skill: { namespace: ns, name: 'ontoplato-gewu-modeling' } } }], skillError: false })
  const all = await methods.composerOptions('agent-1')
  assert.deepEqual(Object.keys(all).sort(), ['domainDefault', 'loaded', 'models', 'selection', 'skillError', 'skills'])
  assert.deepEqual(all.models, models.models)
  assert.deepEqual(all.skills, skills.skills)
  await assert.rejects(methods.composerOptions('agent-1', 'unknown'), /未知的模型配置读取类型/)
  const unavailable = modelingMethods({ projectId: 7 }, async () => { throw Error('Unexpected governance request') }, async path => {
    if (path === 'agent-definitions/form') return form
    throw Error('skill catalog offline')
  })
  assert.deepEqual(await unavailable.composerOptions('agent-1', 'skills'), { skills: [], skillError: true })
})
test('native composer never clears its last model while refreshing and loads skills after the model', async () => {
  const source = await file('applications/data-governance/component-package/modeling/build.mjs')
  assert.match(source, /const chipLabel=computed\(\(\)=>activeName\.value\|\|\(!config\.value\?'读取模型配置…'/)
  assert.doesNotMatch(source, /读取模型中…/)
  assert.match(source, /const composerCache=new Map\(\)/)
  assert.match(source, /const model=await requireBridge\(\)\.composerOptions\(agentId,'models'\)/)
  assert.match(source, /const skills=await requireBridge\(\)\.composerOptions\(agentId,'skills'\)/)
  assert.doesNotMatch(source, /composerConfig\.value=null/)
  assert.match(source, /if\(cached\)composerConfig\.value=cached/)
  assert.match(source, /applyComposerOptions\(agentId,\{error:error\?\.message\|\|String\(error\)\}\)/)
})

test('field profile is read-only and returns bounded enum/top values from existing DataGov column profiles', async () => {
  const calls = []
  const methods = modelingMethods({ projectId: 7 }, async (path, options) => {
    calls.push({ path, options })
    if (path.startsWith('/v1/data-access/sources/3/tables?')) return { tables: [{
      table_name: 'crm_lead', schema_name: 'public', table_comment: '销售线索', primary_key: ['id'],
      columns: [
        { name: 'id', type: 'bigint', nullable: false, value_profile: { basis: 'controlled_sample', sampled_rows: 200, distinct_count: 200, distinct_count_capped: true } },
        { name: 'status', type: 'varchar', nullable: true, value_profile: {
          basis: 'controlled_sample', sampled_rows: 200, distinct_count: 4, distinct_ratio: 0.02,
          sample_values: ['new', 'won', 'lost'], enum: { suspected: true, values: ['new', 'won', 'lost'] },
          top_values: [{ value: 'new', count: 100, share: 0.5, internal_note: 'do not expose' }],
          range: { min: 'a', max: 'z' },
        } },
      ],
    }] }
    throw Error('Unexpected request ' + path)
  })
  const profile = await methods.fieldProfile(3, 'crm_lead', undefined, ['status'])
  assert.equal(calls.length, 1)
  assert.equal(calls[0].options, undefined)
  assert.match(calls[0].path, /^\/v1\/data-access\/sources\/3\/tables\?project_id=7&table_name=crm_lead$/)
  assert.equal(profile.columns.length, 1)
  assert.equal(profile.columns[0].name, 'status')
  assert.equal(profile.columns[0].primaryKey, false)
  assert.deepEqual(profile.columns[0].profile.enumValues, ['new', 'won', 'lost'])
  assert.equal(profile.columns[0].profile.enumSuspected, true)
  assert.deepEqual(profile.columns[0].profile.topValues, [{ value: 'new', count: 100, share: 0.5 }])
  assert.deepEqual(profile.columns[0].profile.sampleValues, ['new', 'won', 'lost'])
  assert.deepEqual(profile.columns[0].profile.range, { min: 'a', max: 'z' })
  assert.equal('internal_note' in profile.columns[0].profile.topValues[0], false)
})

test('knowledge assets save through project-scoped APIs and are verified by readback; interview notes upsert by title', async () => {
  const store = { objects: [], terms: [], rules: [], relations: [], flows: [], interviewNotes: [] }
  const calls = []
  let sequence = 100
  const sourcePath = { object: 'objects', term: 'terms', rule: 'rules', relation: 'relations', flow: 'flows' }
  const dgRequest = async (path, options = {}) => {
    const url = new URL(path, 'http://fixture.invalid')
    assert.equal(url.searchParams.get('project_id'), '7')
    const method = options.method || 'GET'
    const segments = url.pathname.split('/').filter(Boolean)
    calls.push(method + ' ' + url.pathname)
    if (method === 'GET') {
      if (url.pathname === '/v1/knowledge/interview-notes') return { items: store.interviewNotes, total: store.interviewNotes.length }
      const resource = url.pathname.split('/').pop()
      return { items: store[resource] || [], total: (store[resource] || []).length }
    }
    const data = options.body ? JSON.parse(options.body) : {}
    if (method === 'POST') {
      if (url.pathname === '/v1/knowledge/interview-notes') {
        const previous = store.interviewNotes.find(row => row.title === data.title)
        if (previous) { previous.content = data.content; previous.evidence_refs = data.evidence_refs || []; return { id: previous.id, title: previous.title, content: previous.content, created: false } }
        const created = { id: ++sequence, title: data.title, content: data.content, evidence_refs: data.evidence_refs || [] }
        store.interviewNotes.push(created)
        return { ...created, created: true }
      }
      const kind = segments[2]
      const created = { id: ++sequence, ...data }
      store[kind].push(created)
      return created
    }
    if (method === 'PUT') {
      const id = Number(segments.at(-1))
      const kind = segments[2]
      const row = store[kind].find(item => item.id === id)
      assert.ok(row, 'PUT target exists')
      Object.assign(row, data)
      return { ok: true }
    }
    throw Error('Unexpected request ' + method + ' ' + path)
  }
  const methods = modelingMethods({ projectId: 7 }, dgRequest)

  const object = await methods.saveKnowledgeAsset({ kind: 'object', name: '销售线索', definition: '待跟进的客户机会', attributes: [{ name: 'status', data_type: 'String' }] })
  assert.equal(object.changed, 'created')
  assert.equal(object.id, 101)
  assert.equal(object.asset.name, '销售线索')
  assert.equal(object.asset.attributes[0].name, 'status')
  assert.equal(calls[0], 'POST /v1/knowledge/objects')
  assert.equal(calls.at(-1), 'GET /v1/knowledge/objects')

  const term = await methods.saveKnowledgeAsset({ kind: 'term', name: '线索', definition: '销售线索简称', aliases: ['潜客'] })
  assert.equal(term.id, 102)
  const relation = await methods.saveKnowledgeAsset({ kind: 'relation', subject_object_id: 101, predicate: '拥有', object_object_id: 101, description: '自关联示例' })
  assert.equal(relation.id, 103)
  assert.equal(relation.asset.predicate, '拥有')
  const rule = await methods.saveKnowledgeAsset({ kind: 'rule', name: '赢单金额口径', description: '按确认收入统计', business_formula: 'sum(amount)' })
  assert.equal(rule.id, 104)
  const flow = await methods.saveKnowledgeAsset({ kind: 'flow', name: '线索转化流程', participants: ['销售'], nodes: [{ id: 'start', name: '创建' }] })
  assert.equal(flow.id, 105)
  assert.equal(flow.asset.nodes[0].name, '创建')
  assert.ok(calls.includes('PUT /v1/knowledge/flows/105'))

  const updated = await methods.saveKnowledgeAsset({ id: 101, kind: 'object', definition: '更新后的定义' })
  assert.equal(updated.changed, 'updated')
  assert.equal(updated.asset.definition, '更新后的定义')
  assert.ok(calls.includes('PUT /v1/knowledge/objects/101'))

  const all = await methods.readKnowledge()
  assert.deepEqual(Object.keys(all).sort(), ['flows', 'interview_notes', 'objects', 'projectId', 'relations', 'rules', 'terms'])
  assert.equal(all.objects.length, 1)
  assert.equal(all.objects[0].evidences, undefined)
  assert.equal((await methods.readKnowledge({ kind: 'term', query: '潜客' })).terms.length, 1)

  const note = await methods.saveKnowledgeAsset({ kind: 'interview_note', title: '业务需求访谈纪要', content: '# 纪要\n已确认线索状态', evidence_refs: [{ source: '用户口述', summary: '状态有四种' }] })
  assert.equal(note.changed, 'created')
  assert.equal(note.asset.title, '业务需求访谈纪要')
  const noteAgain = await methods.saveKnowledgeAsset({ kind: 'interview_note', title: '业务需求访谈纪要', content: '# 纪要\n更新' })
  assert.equal(noteAgain.changed, 'updated')
  assert.equal(noteAgain.id, note.id)
  assert.equal(store.interviewNotes.length, 1)
  assert.equal(noteAgain.asset.content, '# 纪要\n更新')
  await assert.rejects(methods.saveKnowledgeAsset({ kind: 'unknown', name: 'x' }), /UNKNOWN_KNOWLEDGE_KIND/)
  await assert.rejects(methods.saveKnowledgeAsset({ kind: 'term', name: 'x', unsupported: true }), /INVALID_KNOWLEDGE_FIELDS/)
})

test('native quick actions resolve interview and knowledge work to gewu-knowledge while generic tasks use the platform assistants', async () => {
  const source = await file('applications/data-governance/component-package/modeling/build.mjs')
  assert.match(source, /function nativeAgentKindForTask\(task=\{\}\)/)
  assert.match(source, /module==='business_interview'\|\|module==='knowledge_extraction'/)
  assert.match(source, /module==='general_ai'\|\|module==='skill_creator'\|\|module==='platform_navigation_assistant'/)
  assert.match(source, /const resolved=await requireBridge\(\)\.conversationAgentId\(kind\)/)
  assert.match(source, /preferredId:preferredAgentId/)
  assert.match(source, /const nativeSession=computed\(\(\)=>/)
  assert.match(source, /if\(!id\.value&&!await selectPreferredAgent\(nativeAgentKindForTask\(task\)\)\)return/)
  assert.match(source, /void selectPreferredAgent\(nativeAgentKindForTask\(task\),\{quiet:true\}\)/)
})
test('platform conversation agent ids resolve by preset kind and the knowledge preset preloads its dedicated method', async () => {
  const requested = []
  const assistant = async path => {
    requested.push(path)
    return { presetAgentIds: { 'gewu-modeling': 'modeling-id', 'gewu-knowledge': 'knowledge-id', regular: 'regular-id' } }
  }
  const methods = modelingMethods({ projectId: 7 }, async () => { throw Error('Unexpected governance request') }, assistant)
  assert.equal(await methods.conversationAgentId(), 'modeling-id')
  assert.equal(await methods.conversationAgentId('gewu-knowledge'), 'knowledge-id')
  assert.equal(await methods.conversationAgentId('regular'), 'regular-id')
  assert.equal(requested.length, 3)
  const presets = await file('packages/workbench-server/src/services/assistant/preset-definitions.ts')
  assert.match(presets, /"gewu-knowledge":\s*\{/)
  assert.match(presets, /platformSkillRef\("ontoplato-gewu-knowledge"\), preload: true/)
  const knowledge = await file('skills/zh/ontoplato-gewu-knowledge/SKILL.md')
  assert.match(knowledge, /profile/)
  assert.match(knowledge, /knowledge-save/)
  assert.match(knowledge, /最多 12 轮/)
})

test('knowledge-save waits for native confirmation and reports only the applied readback receipt; knowledge and profile commands stay project scoped', async () => {
  const objectFixture = fixture()
  const object = await objectFixture.call('knowledge-save', { kind: 'object', name: '销售线索', definition: '待跟进的客户机会', attributes: [{ name: '状态', data_type: 'String' }] })
  assert.equal(object.kind, 'gewu.knowledge.receipt')
  assert.equal(object.status, 'applied')
  assert.equal(object.assetKind, 'object')
  assert.equal(object.assetName, '销售线索')
  assert.equal(object.assetId, 201)
  assert.equal(object.readback.name, '销售线索')
  assert.equal('asset' in object, false)
  assert.equal('definition' in object, false)

  const all = await objectFixture.call('knowledge')
  assert.equal(all.knowledge.objects.length, 1)
  assert.equal(all.knowledge.objects[0].kind, 'object')
  const termFixture = fixture()
  const term = await termFixture.call('knowledge-save', { kind: 'term', name: '线索', definition: '销售线索的简称', aliases: ['潜客'] })
  assert.equal(term.status, 'applied')
  const termReadback = await termFixture.call('knowledge', { kind: 'term', id: term.assetId })
  assert.deepEqual(termReadback.knowledge.terms.map(row => row.name), ['线索'])

  const noteFixture = fixture()
  const note = await noteFixture.call('knowledge-save', { kind: 'interview_note', title: '业务需求访谈纪要', content: '# 纪要\n已确认线索状态', evidence_refs: [{ source: '用户口述', summary: '状态需要确认' }] })
  assert.equal(note.status, 'applied')
  assert.equal(note.readback.kind, 'interview_note')
  assert.equal(note.readback.name, '业务需求访谈纪要')
  assert.equal(JSON.stringify(note).includes('已确认线索状态'), false)

  const profile = await objectFixture.call('profile', { sourceId: 3, tableName: 'orders', fields: ['id'] })
  assert.equal(profile.profile.columns[0].name, 'id')
  assert.equal(profile.profile.columns[0].profile, null)
  assert.doesNotMatch(JSON.stringify(profile), /private/)

  await assert.rejects(objectFixture.call('knowledge-save', { kind: 'term', name: 'x', bad: true }), /INVALID_ARGUMENTS/)
  await assert.rejects(objectFixture.call('knowledge-save', { kind: 'term', name: '' }), /INVALID_KNOWLEDGE_ASSET/)
  await assert.rejects(objectFixture.call('knowledge', { kind: 'nope' }), /INVALID_KNOWLEDGE_FILTER/)

  const pending = fixture({ ask: true })
  const waiting = await pending.call('knowledge-save', { kind: 'flow', name: '线索转化流程' })
  assert.equal(waiting.status, 'pending_confirmation')
  assert.equal(pending.log.dispatch, 0)
})

test('business questions save/update, deterministic paths and validation receipts work through native managed commands', async () => {
  const { call } = fixture()
  const created = await call('question-save', { title: '工单责任方分布', question_text: '近半年各责任方的工单数量分布如何？', question_type: 'analysis', priority: 'high', expected_entities: ['服务工单', '责任方'], notes: '访谈第 7 阶段' })
  assert.equal(created.kind, 'gewu.question.receipt')
  assert.equal(created.status, 'applied')
  assert.equal(created.questionId, 'q_1')
  assert.equal(created.readback.title, '工单责任方分布')
  assert.equal('question_text' in created, false)
  const all = await call('questions')
  assert.equal(all.questions.total, 1)
  assert.equal(all.questions.items[0].question_id, 'q_1')
  const updated = await call('question-save', { question_id: 'q_1', title: '近半年工单责任方分布', priority: 'medium' })
  assert.equal(updated.status, 'applied')
  assert.equal(updated.changed, 'updated')
  assert.equal(updated.readback.title, '近半年工单责任方分布')
  assert.equal((await call('questions', { question_id: 'q_1' })).questions.items[0].priority, 'medium')

  const paths = await call('question-paths', { source_entity: '服务工单', target_entity: '责任方', max_depth: 3, max_paths: 2 })
  assert.equal(paths.paths.connected, true)
  assert.equal(paths.paths.path_count, 1)

  const validated = await call('question-validate', { ontology_version_id: 12, target_question_ids: ['q_1'], validation_items: [{ question_id: 'q_1', validation_status: 'answerable', answerability_score: 1, evidence_path: [{ entity: 'ServiceTicket' }] }] })
  assert.equal(validated.kind, 'gewu.question-validation.receipt')
  assert.equal(validated.status, 'applied')
  assert.equal(validated.validated, 1)
  assert.equal(validated.summary.total, 1)

  await assert.rejects(call('question-save', { title: '', question_text: '' }), /INVALID_QUESTION$/)
  await assert.rejects(call('question-save', { question_id: 'bad id', title: 'x' }), /INVALID_QUESTION_ID/)
  await assert.rejects(call('question-validate', { ontology_version_id: 0 }), /INVALID_QUESTION_VALIDATION/)
  await assert.rejects(call('question-paths', { source_entity: '', target_entity: 'B' }), /INVALID_QUESTION_PATH_INPUT/)
  await assert.rejects(call('questions', { unknown: true }), /INVALID_ARGUMENTS/)

  const pending = fixture({ ask: true })
  const waiting = await pending.call('question-save', { title: '待确认问题', question_text: '订单按时交付率是多少？' })
  assert.equal(waiting.status, 'pending_confirmation')
  assert.equal(pending.log.dispatch, 0)
})

test('business question delete uses the named bridge method and verifies the list readback', async () => {
  let store = [{ question_id: 'q_delete', title: '待删除问题', question_text: '删除后不应再出现在清单' }]
  const calls = []
  const methods = modelingMethods({ projectId: 7 }, async (path, options = {}) => {
    const method = options.method || 'GET'
    calls.push([path, method])
    if (path.startsWith('/v1/knowledge/questions') && method === 'DELETE') {
      const id = decodeURIComponent(new URL(path, 'http://fixture.invalid').pathname.split('/').pop())
      if (id === 'q_sticky') return { question_id: id, deleted: 1 }
      const existed = store.some(row => row.question_id === id)
      store = store.filter(row => row.question_id !== id)
      return existed ? { question_id: id, deleted: 1 } : { question_id: '' }
    }
    if (path.startsWith('/v1/knowledge/questions') && method === 'GET') {
      return { items: store, total: store.length, offset: 0, limit: 200, truncated: false, next_offset: null }
    }
    throw new Error('Unexpected request ' + method + ' ' + path)
  })
  const deleted = await methods.deleteBusinessQuestion('q_delete')
  assert.deepEqual(deleted, { question_id: 'q_delete', deleted: true })
  assert.equal(store.length, 0)
  assert.match(calls[0][0], /\/v1\/knowledge\/questions\/q_delete\?project_id=7/)
  assert.equal(calls[0][1], 'DELETE')
  await assert.rejects(methods.deleteBusinessQuestion('bad id'), /INVALID_QUESTION_ID/)
  store = [{ question_id: 'q_sticky', title: '仍在', question_text: '回读仍存在' }]
  await assert.rejects(methods.deleteBusinessQuestion('q_sticky'), /QUESTION_DELETE_UNVERIFIED/)
})
test('analytics semantics context, validation, save/update/delete and native publish receipts work in the native Agent bridge', async () => {
  const { call } = fixture()
  const context = await call('semantic-context', { limit: 20 })
  assert.equal(context.semanticContext.summary, '问数语义上下文已读取')
  assert.equal((await call('semantics')).semantics.total, 0)
  const saved = await call('semantic-save', { assets: [
    { asset_type: 'term', name: '赢单', description: '销售已成交的业务口径', aliases: ['成交'], evidence_refs: [{ source: '用户口述' }] },
    { asset_type: 'rule', name: '赢单金额口径', description: '仅当赢单时按订单金额汇总', metadata: { smartqa: { knowledgeTags: ['销售'] } } },
  ] })
  assert.equal(saved.kind, 'gewu.analytics-semantics.receipt')
  assert.equal(saved.status, 'applied')
  assert.equal(saved.createdCount, 2)
  assert.equal(saved.savedAssets.length, 2)
  assert.equal('description' in saved.savedAssets[0], false)
  assert.deepEqual(saved.unresolvedOntologyRefs, [])
  assert.equal((await call('semantics')).semantics.total, 2)
  const matched = await call('semantic-validate', { question_text: '本季度赢单金额是多少？' })
  assert.equal(matched.validation.status, 'answerable')
  assert.equal(matched.validation.summary, '问数语义校验完成')

  const updated = await call('semantic-save', { id: 1, asset_type: 'term', name: '赢单', description: '更新后的定义', aliases: ['成交'] })
  assert.equal(updated.status, 'applied')
  assert.equal(updated.updatedCount, 1)
  assert.equal((await call('semantics', { query: '赢单' })).semantics.items.find(row => row.id === 1).description, '更新后的定义')

  const published = await call('semantic-publish')
  assert.equal(published.kind, 'gewu.analytics-semantics-publish.receipt')
  assert.equal(published.status, 'applied')
  assert.equal(published.destination, 'ontoplato')
  assert.equal(published.publishedCount, 2)
  const deleted = await call('semantic-delete', { asset_ids: [1] })
  assert.equal(deleted.status, 'applied')
  assert.equal(deleted.deletedCount, 1)
  assert.equal((await call('semantics')).semantics.total, 1)

  await assert.rejects(call('semantic-save', { asset_type: 'term', name: '' }), /INVALID_SEMANTICS_ASSET/)
  await assert.rejects(call('semantic-save', { asset_type: 'metric', name: '赢单率', description: '缺少表达式' }), /INVALID_SEMANTICS_ASSET/)
  await assert.rejects(call('semantic-publish', { unexpected: true }), /INVALID_ARGUMENTS/)
  await assert.rejects(call('semantic-delete', { asset_ids: [] }), /INVALID_SEMANTICS_OPERATION/)

  const pending = fixture({ ask: true })
  const waiting = await pending.call('semantic-save', { asset_type: 'term', name: '线索', description: '待确认术语' })
  assert.equal(waiting.status, 'pending_confirmation')
  assert.equal(pending.log.dispatch, 0)
})

test('data-quality report/findings/investigation and governed start/identity/finding-status commands work through native receipts', async () => {
  const { call } = fixture()
  const report = await call('quality-report', { datasource_id: 3 })
  assert.equal(report.report.overall_score, 88)
  assert.equal(report.report.coverage_complete, true)
  const findings = await call('quality-findings', { datasource_id: 3, status: 'open', limit: 20 })
  assert.equal(findings.findings.total, 1)
  assert.equal(findings.findings.items[0].finding_id, 'qf_1')
  const investigated = await call('quality-investigate', { datasource_id: 3, investigations: [{ type: 'key_candidate', table_name: 'orders', fields: ['id'] }] })
  assert.equal(investigated.investigation.success, true)
  assert.equal(investigated.investigation.investigation_count, 1)

  const started = await call('quality-start', { datasource_id: 3, scan_scope: 'sample' })
  assert.equal(started.kind, 'gewu.quality-run.receipt')
  assert.equal(started.status, 'applied')
  assert.equal(started.runId, 'qr_1')
  assert.equal(started.runStatus, 'queued')

  const identity = await call('quality-identity', { datasource_id: 3, table_name: 'orders', field_names: ['id'], note: '用户确认' })
  assert.equal(identity.kind, 'gewu.quality-identity.receipt')
  assert.equal(identity.status, 'applied')
  assert.equal(identity.verification.status, 'not_verified')

  const marked = await call('quality-finding', { finding_id: 'qf_1', status: 'acknowledged', note: '用户决定仅标记' })
  assert.equal(marked.kind, 'gewu.quality-finding.receipt')
  assert.equal(marked.status, 'applied')
  assert.equal(marked.findingStatus, 'acknowledged')
  const reopened = await call('quality-finding', { finding_id: 'qf_1', status: 'reopen' })
  assert.equal(reopened.findingStatus, 'open')

  await assert.rejects(call('quality-investigate', { datasource_id: 3 }), /INVALID_QUALITY_INVESTIGATION/)
  await assert.rejects(call('quality-start', { datasource_id: 0 }), /INVALID_QUALITY_RUN/)
  await assert.rejects(call('quality-identity', { datasource_id: 3, table_name: 'orders', field_names: [] }), /INVALID_QUALITY_IDENTITY/)
  await assert.rejects(call('quality-finding', { finding_id: 'qf_1', status: 'done' }), /INVALID_QUALITY_FINDING/)
  await assert.rejects(call('quality-report', { unexpected: true }), /INVALID_ARGUMENTS/)

  const pending = fixture({ ask: true })
  const waiting = await pending.call('quality-start', { datasource_id: 3 })
  assert.equal(waiting.status, 'pending_confirmation')
  assert.equal(pending.log.dispatch, 0)
})

test('knowledge-extraction documents/context/candidates/ledger/facts reads and evidence-linked save/finalize receipts work natively', async () => {
  const { call } = fixture()
  const listed = await call('documents', { limit: 20 })
  assert.equal(listed.documents.total, 1)
  assert.equal(listed.documents.documents[0].source_id, 12)
  const chunks = await call('document-chunks', { sourceId: 12, chunk_offset: 0, chunk_limit: 5 })
  assert.equal(chunks.chunks.found, true)
  assert.equal(chunks.chunks.chunks[0].chunk_index, 0)

  for (const [verb, input] of [['extraction-input', { chunk_limit: 20 }], ['document-structure', { source_id: 12 }], ['document-candidates', { source_id: 12 }], ['structured-facts', { source_id: 12 }], ['mining-ledger', {}]]) {
    const result = await call(verb, input)
    assert.equal(result.extraction.success, true, verb)
  }
  const ledger = await call('mining-ledger-update', { sections: { gaps: ['缺少状态枚举证据'] } })
  assert.equal(ledger.kind, 'gewu.knowledge-extraction.receipt')
  assert.equal(ledger.status, 'applied')
  assert.deepEqual(ledger.result.sections.gaps, ['缺少状态枚举证据'])

  const saved = await call('knowledge-save-candidates', { extracted_knowledge: { candidate_entities: [{ name: '销售线索', definition: '待跟进的客户机会', evidence_refs: [{ source_id: 12, chunk_index: 0, snippet: '销售线索从创建到赢单的流程。' }] }] } })
  assert.equal(saved.kind, 'gewu.knowledge-extraction.receipt')
  assert.equal(saved.operation, 'candidates')
  assert.equal(saved.status, 'applied')
  assert.equal(saved.result.saved_count, 1)
  const finalized = await call('knowledge-finalize', { mode: 'completed' })
  assert.equal(finalized.status, 'applied')
  assert.equal(finalized.operation, 'finalize')
  assert.equal(finalized.result.mode, 'completed')

  await assert.rejects(call('knowledge-save-candidates', { candidate_entities: [] }), /INVALID_EXTRACTION_INPUT/)
  await assert.rejects(call('knowledge-finalize', { mode: 'completed', project_id: 9 }), /INVALID_EXTRACTION_INPUT|INVALID_EXTRACTION/)
  await assert.rejects(call('mining-ledger-update', { project_id: 7 }), /INVALID_EXTRACTION_INPUT/)
  await assert.rejects(call('documents', { limit: 0 }), /INVALID_DOCUMENT_FILTER/)
  await assert.rejects(call('document-chunks', { sourceId: 0 }), /INVALID_DOCUMENT_FILTER/)

  const pending = fixture({ ask: true })
  const waiting = await pending.call('knowledge-save-candidates', { extracted_knowledge: { candidate_terms: [{ term: '线索', definition: '待确认' }] } })
  assert.equal(waiting.status, 'pending_confirmation')
  assert.equal(pending.log.dispatch, 0)
})

test('knowledge document catalog paginates to the final page and returns authorized full chunk text', async () => {
  const documents = Array.from({ length: 3 }, (_, index) => ({ source_id: 12 + index, source_name: `资料${index + 1}.md` }))
  const calls = []
  const methods = modelingMethods({ projectId: 7 }, async (path, req) => {
    calls.push(path)
    const url = new URL(path, 'http://fixture.invalid')
    if (url.pathname === '/v1/knowledge/documents') {
      const limit = Number(url.searchParams.get('limit') || 100)
      const offset = Number(url.searchParams.get('offset') || 0)
      const page = documents.slice(offset, offset + limit)
      return { documents: page, total: documents.length, offset, limit,
        truncated: offset + page.length < documents.length,
        next_offset: offset + page.length < documents.length ? offset + page.length : null }
    }
    if (url.pathname === '/v1/knowledge/documents/12/chunks') {
      const content = '授权正文：' + '口径说明'.repeat(2000)
      return { found: true, source_id: 12, chunk_total: 1, chunk_returned: 1, chunk_offset: 0, chunk_limit: 20,
        truncated: false, next_offset: null, chunks: [{ chunk_index: 0, content, content_truncated: false }] }
    }
    if (url.pathname === '/v1/knowledge/documents/13/chunks') throw Error('FORBIDDEN')
    if (url.pathname === '/v1/knowledge/documents/14/chunks') return { found: false, source_id: 14 }
    if (url.pathname === '/v1/knowledge/documents/15/chunks') return { found: true, source_id: 15, chunks: [{ chunk_index: 0, content: '被截断正文', content_truncated: true }] }
    throw Error('Unexpected document request ' + path)
  })
  const all = await methods.readKnowledgeDocuments()
  assert.equal(all.total, 3)
  assert.equal(all.documents.length, 3)
  assert.equal(all.truncated, false)
  const last = await methods.readKnowledgeDocuments({ limit: 2, offset: 2 })
  assert.equal(last.documents.length, 1)
  assert.equal(last.documents[0].source_id, 14)
  assert.equal(last.truncated, false)
  assert.equal(last.next_offset, null)
  const chunks = await methods.readKnowledgeDocumentChunks(12, { chunk_offset: 0, chunk_limit: 20 })
  assert.equal(chunks.chunks[0].content.startsWith('授权正文：'), true)
  assert.equal(chunks.chunks[0].content.length, '授权正文：'.length + '口径说明'.length * 2000)
  assert.equal(chunks.chunks[0].content_truncated, false)
  await assert.rejects(methods.readKnowledgeDocumentChunks(13, {}), /FORBIDDEN/)
  await assert.rejects(methods.readKnowledgeDocumentChunks(14, {}), /KNOWLEDGE_DOCUMENT_NOT_FOUND/)
  await assert.rejects(methods.readKnowledgeDocumentChunks(15, {}), /KNOWLEDGE_CHUNK_TRUNCATED/)
  const incomplete = modelingMethods({ projectId: 7 }, async () => ({ documents: [{ source_id: 1 }], total: 2, next_offset: null, truncated: true }))
  await assert.rejects(incomplete.readKnowledgeDocuments(), /KNOWLEDGE_DOCUMENT_LIST_INCOMPLETE/)
  await assert.rejects(methods.readKnowledgeDocuments({ limit: 501 }), /INVALID_DOCUMENT_FILTER/)
  await assert.rejects(methods.readKnowledgeDocumentChunks(12, { chunk_limit: 201 }), /INVALID_DOCUMENT_FILTER/)
})
test('native local file quick import reads workspace files for layout suggestion and validated source import, with explicit unsupported formats', async () => {
  const dir=mkdtempSync(join(tmpdir(),'gewu-import-'))
  try {
    const csvPath=join(dir,'orders.csv'), excelPath=join(dir,'template.xlsx'), jsonPath=join(dir,'notes.json')
    writeFileSync(csvPath,'id,name\n1,A\n');writeFileSync(excelPath,'fake-workbook');writeFileSync(jsonPath,'[]')
    const { call } = fixture()
    const layout=await call('import-layout',{path:excelPath})
    assert.equal(layout.layout.suggested_layout.data_start_row,2)
    assert.deepEqual(layout.layout.suggested_layout.rows,[{row:1,role:'field_name'}])
    const imported=await call('import-file',{path:csvPath})
    assert.equal(imported.kind,'gewu.file-import.receipt')
    assert.equal(imported.status,'applied')
    assert.equal(imported.fileName,'orders.csv')
    assert.equal(imported.datasourceId,10)
    assert.equal(imported.datasourceName,'orders')
    assert.equal(imported.sourceType,'csv')
    assert.equal(imported.onboardingStatus,'completed')
    assert.equal(JSON.stringify(imported).includes('base64'),false)
    await assert.rejects(call('import-layout',{path:csvPath}),/IMPORT_LAYOUT_FORMAT_UNSUPPORTED/)
    await assert.rejects(call('import-file',{path:jsonPath}),/IMPORT_FORMAT_UNSUPPORTED/)
    await assert.rejects(call('import-file',{path:join(dir,'missing.csv')}),/IMPORT_FILE_NOT_FOUND/)
    const pending=fixture({ask:true})
    const waiting=await pending.call('import-file',{path:csvPath})
    assert.equal(waiting.status,'pending_confirmation')
    assert.equal(pending.log.dispatch,0)
  } finally { rmSync(dir,{recursive:true,force:true}) }
})

test('native import-tables ingests Agent-prepared Parquet/CSV from a legacy JSON manifest with governed streaming receipts', async () => {
  const dir=mkdtempSync(join(tmpdir(),'gewu-prepared-'))
  try {
    const parquetPath=join(dir,'orders.parquet'), csvPath=join(dir,'customers.csv'), manifestPath=join(dir,'import.json'), jsonPath=join(dir,'raw.json')
    writeFileSync(parquetPath,Buffer.from('PAR1-fixture-parquet-bytes'));writeFileSync(csvPath,'id,name\n1,A\n');writeFileSync(jsonPath,'[]')
    writeFileSync(manifestPath,JSON.stringify({tables:[
      {table_name:'orders',file_path:parquetPath,datasource_name:'订单数据',source_group:'orders-extraction',expected_rows:3,column_metadata:{order_id:{display_name:'订单编号',description:'业务订单主键'}},source_paths:['/inputs/turn/orders.xlsx']},
      {table_name:'customers',file_path:csvPath,datasource_name:'订单数据',source_group:'orders-extraction'},
    ]}))
    const pending=fixture({ask:true})
    const waiting=await pending.call('import-tables',{manifest_path:manifestPath})
    assert.equal(waiting.kind,'gewu.prepared-tables-import.receipt')
    assert.equal(waiting.status,'pending_confirmation')
    assert.equal(waiting.tableCount,2)
    assert.equal(pending.log.dispatch,0)
    const { call } = fixture()
    const result=await call('import-tables',{manifest_path:manifestPath})
    assert.equal(result.kind,'gewu.prepared-tables-import.receipt')
    assert.equal(result.status,'applied')
    assert.equal(result.tableCount,2)
    assert.equal(result.verifiedRows,5)
    assert.equal(result.receipts.length,2)
    assert.deepEqual(result.failedTables,[])
    assert.equal(result.receipts[0].datasource_id,10)
    assert.equal(JSON.stringify(result).includes('base64'),false)
    assert.equal(JSON.stringify(result).includes('PAR1-fixture'),false)
    await assert.rejects(call('import-tables',{tables:[{table_name:'raw',file_path:jsonPath}]}),/INVALID_PREPARED_IMPORT/)
    await assert.rejects(call('import-tables',{tables:[{table_name:'missing',file_path:join(dir,'missing.parquet')}]}),/PREPARED_FILE_NOT_FOUND/)
    await assert.rejects(call('import-tables',{manifest_path:join(dir,'missing.json')}),/INVALID_PREPARED_MANIFEST/)
    await assert.rejects(call('import-tables',{tables:[{table_name:'reject',file_path:csvPath}]}),/字段 id 只支持业务名称和说明/)
  } finally { rmSync(dir,{recursive:true,force:true}) }
})

test('GeWu chat attachments accept arbitrary safe file types and never get implicitly imported as data sources', async () => {
  const candidate=await file('applications/data-governance/component-package/modeling-candidate/modeling-session.mjs')
  const build=await file('applications/data-governance/component-package/modeling/build.mjs')
  assert.match(candidate,/Attachments stay conversation inputs/)
  assert.doesNotMatch(candidate,/host\.importAttachment/)
  assert.doesNotMatch(build,/host\.importAttachment\s*=/)
  assert.match(candidate,/const receipt=await host\.upload\(key,x\.file\)/)
  assert.doesNotMatch(candidate,/请选择常用文档、表格、文本或图片文件/)
  assert.doesNotMatch(candidate,/txt\|csv\|tsv\|json\|md\|xml\|sql/)
  assert.match(candidate,/不能包含路径分隔符或控制字符/)
  assert.doesNotMatch(candidate,/每次最多发送 12 个附件|请选用非空且不超过 50 MB 的文件|已跳过重复附件/)
  const panel=await file('applications/data-governance/component-package/modeling/builtin/panel.mjs')
  assert.doesNotMatch(panel,/52428800|file\.size/)
  assert.match(panel,/if \(!key \|\| !file\) throw new Error\('附件或会话无效'\)/)
})

test('new datasource watches deterministic recognition and refreshes without relying on the optional modal', async () => {
  const source=await file('applications/data-governance/ui/src/views/project-workbench/workbenchDatasourceActions.js')
  const canvas=await file('applications/data-governance/ui/src/views/project-workbench/manual-canvas/ManualCanvasPage.vue')
  assert.match(source,/getStructureRecognitionStatus/)
  assert.match(source,/watchStructureRecognition\(sourceId\)/)
  assert.match(source,/stage === 'completed' \|\| stage === 'failed'/)
  assert.doesNotMatch(source,/setTimeout\(\(\) => \{\s*void loadWorkbenchResources\(\)\.catch\(\(\) => \{\}\)\s*\}, 8000\)/)
  assert.match(canvas,/getStructureRecognitionStatus/)
  assert.match(canvas,/watchStructureRecognition\(sourceId\)/)
  assert.match(canvas,/try \{ await load\(\{ keepView: true \}\) \} catch \{\}/)
})

test('business question list follows server pagination, deduplicates overlaps and reaches item 201', async () => {
  const rows = Array.from({ length: 201 }, (_, index) => ({
    question_id: `q_${String(index + 1).padStart(3, '0')}`,
    title: `问题 ${index + 1}`,
    question_text: `问题正文 ${index + 1}`,
  }))
  const calls = []
  const methods = modelingMethods({ projectId: 7 }, async path => {
    calls.push(path)
    const url = new URL(path, 'http://fixture.invalid')
    const offset = Number(url.searchParams.get('offset') || 0)
    const limit = Number(url.searchParams.get('limit') || 50)
    const items = rows.slice(offset, offset + limit)
    if (offset === 0) items.push({ ...rows[0] })
    const next = offset + limit < rows.length ? offset + limit : null
    return { items, total: rows.length, offset, limit, truncated: next !== null, next_offset: next }
  })
  const all = await methods.readBusinessQuestions()
  assert.equal(all.total, 201)
  assert.equal(all.items.length, 201)
  assert.equal(new Set(all.items.map(row => row.question_id)).size, 201)
  assert.equal(all.items[0].question_id, 'q_001')
  assert.equal(all.items.at(-1).question_id, 'q_201')
  assert.ok(calls.length >= 2)
  const last = await methods.readBusinessQuestions({ limit: 20, offset: 200 })
  assert.equal(last.items.length, 1)
  assert.equal(last.total, 201)
  assert.equal(last.truncated, false)
  assert.equal(last.next_offset, null)
  await assert.rejects(methods.readBusinessQuestions({ limit: 201 }), /INVALID_QUESTION_FILTER/)
  await assert.rejects(methods.readBusinessQuestions({ offset: -1 }), /INVALID_QUESTION_FILTER/)
})
test('business question bridge returns complete save receipts and rejects incomplete validation readback', async () => {
  let readback = {
    question_id: 'q_bridge', project_id: 7, title: '桥接问题', question_text: '桥接正文',
    question_type: 'analysis', complexity_level: 'professional', scenario_type: '运营', priority: 'medium',
    expected_entities: [], expected_relations: [], expected_attributes: [], expected_datasources: [],
  }
  const calls = []
  const methods = modelingMethods({ projectId: 7 }, async (path, init = {}) => {
    const method = String(init.method || 'GET').toUpperCase()
    calls.push([path, method])
    if (path.startsWith('/v1/knowledge/questions?') && method === 'POST') {
      const body = JSON.parse(init.body)
      assert.equal(body.project_id, 7)
      assert.equal(body.origin, 'user_created')
      return { ...readback }
    }
    if (path.startsWith('/v1/knowledge/questions/q_bridge?') && method === 'PUT') {
      const body = JSON.parse(init.body)
      assert.equal(body.project_id, 7)
      readback = { ...readback, title: body.title, question_text: body.question_text }
      return { ...readback }
    }
    if (path.startsWith('/v1/knowledge/questions/q_bridge?') && method === 'GET') return { ...readback }
    throw new Error('Unexpected request ' + method + ' ' + path)
  })
  const createdInput = { title: '桥接问题', question_text: '桥接正文' }
  const created = await methods.saveBusinessQuestion(createdInput)
  assert.deepEqual(created, { question_id: 'q_bridge', changed: 'created', question: readback })
  assert.equal(questionSaveReceiptOutcome(createdInput, created, { projectId: 7 }).state, 'saved')
  assert.equal(questionSaveReceiptOutcome(createdInput, { question_id: 'q_bridge', changed: 'created' }, { projectId: 7 }).state, 'unknown')
  const updatedInput = { question_id: 'q_bridge', title: '更新标题', question_text: '更新正文' }
  const updated = await methods.saveBusinessQuestion(updatedInput)
  assert.equal(updated.changed, 'updated')
  assert.equal(updated.question.title, '更新标题')
  assert.equal(questionSaveReceiptOutcome(updatedInput, updated, { projectId: 7 }).state, 'saved')
  assert.ok(calls.some(([path, method]) => method === 'POST' && path.startsWith('/v1/knowledge/questions?')))
  assert.ok(calls.some(([path, method]) => method === 'PUT' && path.startsWith('/v1/knowledge/questions/q_bridge?')))
  assert.ok(calls.filter(([path, method]) => method === 'GET' && path.startsWith('/v1/knowledge/questions/q_bridge?')).length >= 2)

  const emptyMethods = modelingMethods({ projectId: 7 }, async () => ({ items: [], total: 0, summary: { total: 0 } }))
  const legalEmpty = await emptyMethods.readQuestionValidations({ ontology_version_id: 12 })
  assert.deepEqual(legalEmpty.items, [])
  assert.equal(legalEmpty.total, 0)
  for (const [name, payload] of [['missing items', {}], ['null items', { items: null, total: 0 }], ['missing property', { total: 0 }]]) {
    const incomplete = modelingMethods({ projectId: 7 }, async () => payload)
    await assert.rejects(incomplete.readQuestionValidations({ ontology_version_id: 12 }), /QUESTION_VALIDATION_READBACK_INCOMPLETE/, name)
  }
})
test('business question validation results read back by ontology for the UI', async () => {
  const calls = []
  const methods = modelingMethods({ projectId: 7 }, async (path) => {
    calls.push(path)
    if (path.startsWith('/v1/ontology/questions/validations?')) {
      return {
        items: [{ question_id: 'q_1', validation_status: 'answerable', answerability_score: 1 }],
        total: 1,
        summary: { total: 1, answerable: 1, partially_answerable: 0, not_answerable: 0, ambiguous: 0 },
      }
    }
    throw new Error('Unexpected request ' + path)
  })
  const result = await methods.readQuestionValidations({ ontology_version_id: 12 })
  assert.equal(calls.length, 1)
  assert.match(calls[0], /project_id=7/)
  assert.match(calls[0], /ontology_version_id=12/)
  assert.equal(result.total, 1)
  assert.equal(result.items[0].validation_status, 'answerable')
  assert.equal(result.summary.answerable, 1)
  await assert.rejects(methods.readQuestionValidations({ ontology_version_id: 0 }), /INVALID_QUESTION_VALIDATION_FILTER/)
  await assert.rejects(methods.readQuestionValidations({ unknown: true }), /INVALID_QUESTION_VALIDATION_FILTER/)
})
