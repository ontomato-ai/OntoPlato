// Run with node --import ./packages/contracts/node_modules/tsx/dist/loader.mjs --test <file>
// In-process only. No browser login, model service, network or business database.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { randomUUID } from 'node:crypto'
import { checkedOntology, currentModelReadArgs, ontologyWriteArgs, checkOntologyReceipt, sourcePreview } from './source-context.mjs'
import { gewuSessionPort } from '../../../../../packages/apps-sdk/src/entries/gewu/modeling-session-feed.ts'
import { conversationStreamShell } from '../../../../../packages/agent-shell-ui/src/session-run-notices.ts'
import {
  openPresentationView, presentationCallback, requestPresentation, receivePresentation,
  releasePresentationRun, hasActivePresentationForRun,
} from '../../../../../packages/workbench-server/src/services/agent-host/presentation.ts'
import { presentationReceiptSchema } from '../../../../../packages/contracts/src/agent-presentation.ts'
import { browserConnectionHeader, browserSubscriptionHeader } from '../../../../../packages/contracts/src/browser-events.ts'

test('local only: live preview remains interactive but cannot invoke the server-only writer or prescan',async()=>{
  const script=await readFile(new URL('../build.mjs',import.meta.url),'utf8')
  const ref=value=>({value})
  const model={projectId:7,ontologyId:12,loaded:true,canEdit:true}
  const directPreview=ref(null),panels=[]
  let refreshes=0, visible=true
  const context={
    id:ref('synthetic'),nativeModelContext:ref(model),modelingSession:ref(true),
    manualTables:ref([{datasourceId:8,tableName:'mock',fields:[{name:'id'}]}]),
    switching:ref(false),manualOpen:ref(false),directMappingOpen:ref(false),
    directPreview,sourceViews:ref([]),graph:{get value(){return directPreview.value?.graph}},
    releaseLifecycleSummary:ref(null),notice:ref(''),selected:ref(null),detailKey:ref(''),
    relationDomainFilter:ref(''),treeExpanded:ref([]),graphViewMode:ref('semantic'),
    visibleModel:()=>visible,nextTick:async()=>{},handleSelectPanel:id=>panels.push(id),
    loadNativeModelContext:async()=>{refreshes++},ontologyWriteArgs,checkOntologyReceipt,sourcePreview,
  }
  const canvas=Function(...Object.keys(context),'let canvasEpoch=0,viewSequence=0;'+
    script.slice(script.indexOf('function displayView(view)'),script.indexOf('function returnToWorking()'))+
    script.slice(script.indexOf('const liveCanvas={'),script.indexOf('let detachCanvas'))+';return liveCanvas')(...Object.values(context))
  const proposal={success:true,datasource_id:8,ontology_id:12,project_id:7,domains:[],relationships:[],
    entities:[{class_name:'Mock',table_name:'mock',attributes:[{name_en:'id'}]}]}
  const preview=()=>canvas.prepare('directMappingProposal',[{datasource_id:8}]).receive(proposal)
  await preview()
  assert.equal(directPreview.value.graph.classes.length,1)
  assert.equal(canvas.ready('writeOntology'),false)
  visible=false
  await assert.rejects(preview(),/未确认预览/)
  directPreview.value=null
  visible=true
  const change={action:'batch_write',payload:{objects:[{class_name:'Synthetic'}]}}
  for(const name of ['writeOntology','modelingPrescan','readOntologyModel','readMappings']){
    assert.equal(canvas.ready(name),false)
    assert.throws(()=>canvas.prepare(name,[change]),/不支持/)
  }
  assert.equal(refreshes,0)
  assert.equal(panels.at(-1),'ontology.model')
})

test('removal review cannot perform a write, stale dialogs cannot be used, confirmed deletion reloads the tree',async()=>{
  const script=await readFile(new URL('../build.mjs',import.meta.url),'utf8')
  const ref=value=>({value})
  const ctx={projectId:7,ontologyId:12,canEditStructure:true,loaded:true}
  const impact={project_id:7,ontology_id:12,found:true,fingerprint:'fixture',cascade_counts:{domains:2,ontology_versions:3}}
  const dialogs=[],writes=[],messages=[]
  const context={id:ref('synthetic'),nativeModelContext:ref(ctx),modelingSession:ref(true),
    manualTables:ref([]),switching:ref(false),manualOpen:ref(false),directMappingOpen:ref(false),
    directPreview:ref(null),releaseLifecycleSummary:ref({}),antMessage:{warning:()=>{},error:assert.fail,success:v=>messages.push(v)},
    requireBridge:()=>({deleteOntologyModel:(...args)=>new Promise((resolve,reject)=>{
      dialogs.push({args,cancel:()=>reject(Error('已取消操作')),confirm:()=>{
        writes.push(args);resolve({project_id:7,ontology_id:12,deleted:1})
      }})
    })}),
    returnToWorking:()=>{},loadNativeModelContext:async()=>{context.nativeModelContext.value={projectId:7,ontologyId:0,emptyProject:true}}
  }
  const canvas=Function(...Object.keys(context),'let canvasEpoch=0;'+
    script.slice(script.indexOf('let removalTicket='),script.indexOf('async function runNativeRowAction'))+
    script.slice(script.indexOf('const liveCanvas={'),script.indexOf('let detachCanvas'))+';return liveCanvas')(...Object.values(context))
  const name='reviewOntologyRemoval'
  const request=(args=[12,'open_dialog'])=>canvas.prepare(name,args)
  assert.throws(()=>request([12,true]))
  assert.throws(()=>request([2]))
  assert.throws(()=>request([12,'open_dialog',true]))
  ctx.canEditStructure=false
  assert.equal(canvas.ready(name),false)
  ctx.canEditStructure=true
  context.directPreview.value={}
  assert.throws(()=>request())
  context.directPreview.value=null
  await request([12]).receive(impact)
  await assert.rejects(request([12]).receive({...impact,project_id:8}),/回执/)
  await assert.rejects(request([12]).receive(null),/回执/)
  assert.equal(dialogs.length,0)
  await assert.rejects(request().receive({...impact,ontology_id:3}))
  assert.deepEqual(request().args,[7,12])
  await request().receive(impact)
  await request().receive(impact)
  assert.equal(dialogs.length,1,'only one host intent, even on double-click')
  assert.deepEqual(dialogs[0].args,[7,12,'fixture'])
  dialogs[0].cancel()
  await new Promise(resolve=>setImmediate(resolve))
  assert.equal(writes.length,0)
  const stale=request()
  context.id.value='switched'
  await assert.rejects(stale.receive(impact),/切换/)
  await request().receive(impact)
  assert.equal(writes.length,0)
  dialogs[1].confirm()
  await new Promise(resolve=>setImmediate(resolve))
  assert.deepEqual(writes,[[7,12,'fixture']])
  assert.equal(context.nativeModelContext.value.emptyProject,true)
  assert.deepEqual(messages,['本体模型已删除'])
})

test('Gewu: real host view -> scoped event feed -> current conversation -> panel read -> receipt', async t => {
  const visibility = new EventTarget()
  const old = process.env.AGENT_RUNTIME_SERVICE_TOKEN
  process.env.AGENT_RUNTIME_SERVICE_TOKEN = randomUUID()
  globalThis.document = Object.assign(visibility, {visibilityState:'visible'})
  globalThis.window = new EventTarget()
  t.after(() => {
    delete globalThis.document
    delete globalThis.window
    if(old === undefined) delete process.env.AGENT_RUNTIME_SERVICE_TOKEN
    else process.env.AGENT_RUNTIME_SERVICE_TOKEN = old
  })
  const host='workbench', owner={domainId:'fixture',userId:'tester'}
  const runId=randomUUID(), viewId=randomUUID(), sessionId=randomUUID()
  const session={providerId:host, sessionId}, actor={id:randomUUID(),domainId:owner.domainId}
  const initialPage={kind:'page', url:'/metron', label:'格物', selection:[], pageInstanceId:'page', panelInstanceId:'panel'}
  const channel={mode:'run',agent:{providerId:host,agentId:'fixture'},sessionId,runId,actor,
    root:{session,runId}, userRecipient:{actor,session},presentationBinding:{viewId,initialPage}}
  const connected=()=>!!presentationCallback(host,channel,owner,{})
  assert.equal(connected(),false)
  const operations=new Map(), reported=[]
  let api, active=sessionId, reads=0
  const code=await readFile(new URL('../../../../../packages/builtin-panels/governance/datagov-workbench/panel.mjs',import.meta.url),'utf8')
  const setup=Object.getPrototypeOf(async()=>{}).constructor
  await new setup('mountPanel','usePanelContext','usePanelOperation','provide','shallowRef',
    code.replace(/^import .*$/gm,''))(
    p=>p.setup(),()=>({instance:{state:{set:(...args)=>reported.push(args)}}}),(slot,name,options)=>operations.set(slot+'.'+name,options),
    (_,value)=>{api=value},value=>({value}))
  const model={projectId:7,ontologyId:12,loaded:true}
  const row={id:12,project_id:7,model_json:{classes:[],relationships:[]}}
  const canvas={ready:()=>active===sessionId,prepare(name,input){
    return {args:currentModelReadArgs(name,model,input),receive(data){checkedOntology(data,model);reads++}}
  }}
  const unmount=api.attachCanvas(canvas)
  api.reportCanvasDisplay({},'unrelated')
  api.reportCanvasDisplay(canvas,'current_ontology')
  assert.deepEqual(reported,[['canvasDisplay','current_ontology']])
  const operation='modeling.gewu_readOntologyModel', handler=operations.get(operation)
  assert.throws(()=>handler.prepareInput({args:[13]}))
  const wrong=handler.prepareInput({args:[12]})
  await assert.rejects(handler.onSettled({kind:'json',value:{...row,project_id:9}},{input:wrong}))
  const shell=conversationStreamShell({async present({target}){
    assert.equal(target.operation,operation)
    assert.equal(target.expectedPanelInstanceId,'panel')
    const input=handler.prepareInput(target.input)
    const outcome={kind:'json',value:row}
    await handler.onSettled(outcome,{input})
    return {status:'executed',reason:'action_completed',operation,outcome,current:{
      known:true,observedAt:new Date().toISOString(),placement:'side',target:initialPage,load:{status:'ready'}}}
  }},()=>active)
  const ready=Promise.withResolvers(), browserId=randomUUID()
  let writer, connectionId, disconnected=0
  const port=gewuSessionPort({
    async presentationResult(s,r,receipt){receivePresentation(host,owner,s,r,presentationReceiptSchema.parse(receipt))},
  },async(path,method,body,{headers,signal})=>{
    if(method==='GET'){
      assert.equal(path,'/browser-events')
      return new Response(new ReadableStream({start(c){writer=c;signal.addEventListener('abort',()=>c.close())}}),
        {headers:{[browserConnectionHeader]:browserId}})
    }
    assert.equal(method,'POST')
    assert.equal(path,'/assistant/sessions/run-events?viewId='+viewId)
    assert.equal(headers[browserConnectionHeader],browserId)
    const send=(data,subscriptionId=headers[browserSubscriptionHeader])=>writer.enqueue(new TextEncoder().encode(
      'data: '+JSON.stringify({type:'data',subscriptionId,data})+'\n\n'))
    connectionId=openPresentationView(host,owner,viewId,send,signal)
    send({type:'not-our-frame'},randomUUID())
    send({type:'ready',connectionId})
    return new Response(null,{status:204})
  },()=>{disconnected++})
  const detach=port.subscribe({
    frame:f=>ready.resolve(f),error:e=>ready.reject(e),
    view:{id:viewId,async frame(f){
      const result=await shell.present(f)
      await port.presentationResult(f.sessionId,f.runId,{connectionId,toolCallId:f.toolCallId,result})
    }},
  })
  t.after(()=>{releasePresentationRun(host,owner,runId)})
  assert.deepEqual(await ready.promise,{type:'ready',connectionId})
  assert.equal(connected(),true)
  const call=()=>requestPresentation({ownRun:async()=>{}},host,owner,{viewId,sessionId,runId,
    toolCallId:randomUUID(),input:{mode:'page_action',operation,input:{args:[12]}}},AbortSignal.timeout(1500))
  assert.equal((await call()).status,'executed')
  active=randomUUID()
  assert.equal((await call()).reason,'not_viewing_session')
  active=sessionId
  visibility.visibilityState='hidden'
  visibility.dispatchEvent(new Event('visibilitychange'))
  assert.equal((await call()).reason,'view_unavailable')
  assert.equal(reads,1)
  detach()
  unmount()
  api.reportCanvasDisplay(canvas,'old')
  assert.equal(reported.length,1)
  assert.equal(disconnected,1)
  assert.equal(hasActivePresentationForRun(host,owner,runId),false)
  assert.equal(connected(),false)
})
